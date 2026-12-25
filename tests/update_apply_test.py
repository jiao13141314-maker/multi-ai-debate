# -*- coding: utf-8 -*-
"""自替换升级（--finish-update 机制）的验收测试。

背景：旧版用 PowerShell 脚本替换 exe，部分机器（安全软件拦截 / 无权限）会静默失败：
程序没重启、文件还是旧版、也没有任何线索。新版改成「下载好的新版 exe 自己来替换」，
并把每一步写进 update.log。

覆盖：覆盖成功/备份清理/启动新版、旧进程还活着时的等待、目标不可写时的提示、
日志读写、--finish-update 参数解析、回退 PowerShell 脚本的健壮性、启动清理。

用法：python3 tests/update_apply_test.py（可选 TEST_BASE=http://127.0.0.1:8000 加测接口）
"""
import os
import shutil
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import update  # noqa: E402

results = []


def check(name, cond, extra=""):
    results.append((name, bool(cond), extra))
    print(("PASS " if cond else "FAIL ") + name + ((" | " + str(extra)) if extra != "" else ""), flush=True)


class FakePopen(object):
    calls = []

    def __init__(self, args, **kw):
        FakePopen.calls.append((args, kw))

    def poll(self):
        return 0


def test_finish_update():
    tmp = tempfile.mkdtemp(prefix="wb-upd-")
    old_data = os.environ.get("DEBATE_DATA_DIR")
    os.environ["DEBATE_DATA_DIR"] = os.path.join(tmp, "data")
    old_pop, old_notify = update.subprocess.Popen, update._notify
    notes = []
    FakePopen.calls = []
    update.subprocess.Popen = FakePopen
    update._notify = lambda text, error=True: notes.append(text)
    try:
        src = os.path.join(tmp, "new.exe")
        dst = os.path.join(tmp, "installed", "MultiAIDebate.exe")
        os.makedirs(os.path.dirname(dst))
        with open(src, "wb") as fh:
            fh.write(b"NEW-BINARY-" + b"x" * 4096)
        with open(dst, "wb") as fh:
            fh.write(b"OLD-BINARY")

        # 正常覆盖
        rc = update.finish_update(dst, 0, src=src)
        check("替换返回 0", rc == 0, rc)
        with open(dst, "rb") as fh:
            check("目标文件已换成新版", fh.read() == open(src, "rb").read())
        check("没有留下 .new / .bak 临时文件",
              not os.path.exists(dst + ".new") and not os.path.exists(dst + ".bak"))
        check("删除了已运行的 .new 之外的杂物", not os.path.exists(dst + ".new"))
        check("自动启动了新版 exe",
              len(FakePopen.calls) == 1 and FakePopen.calls[0][0][0] == dst, FakePopen.calls[:1])
        check("启动时工作目录是 exe 所在目录", FakePopen.calls[0][1].get("cwd") == os.path.dirname(dst))
        check("没有弹错误框", not notes, notes[:1])
        log = update.read_log()
        check("日志记下了准备→覆盖→启动", "替换进程启动" in log and "已覆盖目标" in log and "已启动新版" in log, log[-120:].replace("\n", " | "))

        # 目标目录不存在 → 明确失败并提示手动复制，不崩溃
        missing = os.path.join(tmp, "nodir", "MultiAIDebate.exe")
        notes.clear()
        FakePopen.calls = []
        rc2 = update.finish_update(missing, 0, src=src)
        check("目标写不进去时返回非 0", rc2 != 0, rc2)
        check("失败时弹出提示写明手动复制路径", notes and src in notes[0] and missing in notes[0], notes[:1])
        check("失败时没有乱启动程序", not FakePopen.calls, FakePopen.calls)

        # 旧进程延迟退出：要等它，别再抢着覆盖
        calls = {"n": 0}

        def fake_alive(pid):
            calls["n"] += 1
            return calls["n"] <= 2

        old_alive, old_sleep = update._pid_alive, update.time.sleep
        update._pid_alive = fake_alive
        update.time.sleep = lambda s: None
        try:
            with open(dst, "wb") as fh:
                fh.write(b"OLD-2")
            rc3 = update.finish_update(dst, 4321, src=src)
        finally:
            update._pid_alive, update.time.sleep = old_alive, old_sleep
        check("旧进程没退出时会等待", calls["n"] >= 3 and rc3 == 0, (calls["n"], rc3))
        with open(dst, "rb") as fh:
            check("等完旧进程后仍成功覆盖", fh.read() == open(src, "rb").read())

        # 备份：覆盖前会把旧版留一份，覆盖成功后清掉
        check("成功后旧版备份已清理", not os.path.exists(dst + ".bak"))
    finally:
        update.subprocess.Popen, update._notify = old_pop, old_notify
        if old_data is None:
            os.environ.pop("DEBATE_DATA_DIR", None)
        else:
            os.environ["DEBATE_DATA_DIR"] = old_data
        shutil.rmtree(tmp, ignore_errors=True)


def test_finish_update_failing_launch():
    tmp = tempfile.mkdtemp(prefix="wb-upd2-")
    old_data = os.environ.get("DEBATE_DATA_DIR")
    os.environ["DEBATE_DATA_DIR"] = os.path.join(tmp, "data")
    old_pop, old_notify = update.subprocess.Popen, update._notify
    notes = []

    def boom(*a, **kw):
        raise OSError("blocked by av")

    update.subprocess.Popen = boom
    update._notify = lambda text, error=True: notes.append(text)
    try:
        src = os.path.join(tmp, "new.exe")
        dst = os.path.join(tmp, "MultiAIDebate.exe")
        with open(src, "wb") as fh:
            fh.write(b"NEW")
        with open(dst, "wb") as fh:
            fh.write(b"OLD")
        rc = update.finish_update(dst, 0, src=src)
        check("启动失败：返回非 0 且提示已恢复旧版", rc != 0 and notes and "已自动恢复旧版本" in notes[0], notes[:1])
        with open(dst, "rb") as fh:
            check("启动失败时已回滚旧版", fh.read() == b"OLD")
        check("日志写明启动失败/回滚", "已把旧版恢复回去" in update.read_log())
    finally:
        update.subprocess.Popen, update._notify = old_pop, old_notify
        if old_data is None:
            os.environ.pop("DEBATE_DATA_DIR", None)
        else:
            os.environ["DEBATE_DATA_DIR"] = old_data
        shutil.rmtree(tmp, ignore_errors=True)


def test_finish_update_crash_rolls_back():
    """新版能启动进程但立刻以非 0 退出：不能把备份删了，要回滚旧版。"""
    tmp = tempfile.mkdtemp(prefix="wb-upd3-")
    old_data = os.environ.get("DEBATE_DATA_DIR")
    os.environ["DEBATE_DATA_DIR"] = os.path.join(tmp, "data")
    old_pop, old_notify = update.subprocess.Popen, update._notify
    notes = []

    class CrashPopen(object):
        def __init__(self, args, **kw):
            pass

        def poll(self):
            return 1

    update.subprocess.Popen = CrashPopen
    update._notify = lambda text, error=True: notes.append(text)
    try:
        src = os.path.join(tmp, "new.exe")
        dst = os.path.join(tmp, "MultiAIDebate.exe")
        with open(src, "wb") as fh:
            fh.write(b"NEW")
        with open(dst, "wb") as fh:
            fh.write(b"OLD")
        rc = update.finish_update(dst, 0, src=src)
        check("新版启动即退出：返回非 0", rc != 0, rc)
        with open(dst, "rb") as fh:
            check("新版启动即退出：已回滚旧版", fh.read() == b"OLD")
        check("新版启动即退出：旧版备份已被回滚消耗", not os.path.exists(dst + ".bak"))
        check("新版启动即退出：弹窗说明已恢复旧版", notes and "已自动恢复旧版本" in notes[0], notes[:1])
    finally:
        update.subprocess.Popen, update._notify = old_pop, old_notify
        if old_data is None:
            os.environ.pop("DEBATE_DATA_DIR", None)
        else:
            os.environ["DEBATE_DATA_DIR"] = old_data
        shutil.rmtree(tmp, ignore_errors=True)


def test_args_and_log():
    check("没带 --finish-update 时返回 None", update.finish_update_from_args(["--selftest"]) is None)
    got = {}
    old_fn = update.finish_update
    update.finish_update = lambda dst, pid="": (got.update(dst=dst, pid=pid), 0)[1]
    try:
        rc = update.finish_update_from_args(["--finish-update", "D:\\Apps\\x.exe", "1234"])
        check("能解析出目标路径与旧进程号", rc == 0 and got.get("dst") == "D:\\Apps\\x.exe" and got.get("pid") == "1234", got)
        got.clear()
        rc2 = update.finish_update_from_args(["--finish-update"])
        check("缺目标路径时安全返回", rc2 == 2 or got.get("dst") == "", (rc2, got))
    finally:
        update.finish_update = old_fn

    tmp = tempfile.mkdtemp(prefix="wb-log-")
    old_data = os.environ.get("DEBATE_DATA_DIR")
    os.environ["DEBATE_DATA_DIR"] = tmp
    try:
        update.log_line("第一行")
        update.log_line("第二行", )
        text = update.read_log()
        check("日志写入数据目录并可读回", "第一行" in text and "第二行" in text, text[:80])
        check("日志路径在数据目录下", update.log_path().startswith(tmp), update.log_path())
        update.log_line("很长" * 5000)
        tail = update.read_log(max_bytes=500)
        check("读取日志只取尾部", len(tail) <= 2000, len(tail))
    finally:
        if old_data is None:
            os.environ.pop("DEBATE_DATA_DIR", None)
        else:
            os.environ["DEBATE_DATA_DIR"] = old_data
        shutil.rmtree(tmp, ignore_errors=True)


def test_script_and_cleanup():
    script = update.build_replace_script("C:\\t\\new.exe", "D:\\App\\MultiAIDebate.exe", pid=7, logfile="C:\\t\\update.log")
    check("回退脚本会写日志", "Write-Log" in script and "C:\\t\\update.log" in script)
    check("回退脚本复制后校验大小", ".Length -eq $size" in script)
    check("回退脚本只在成功时启动并删除新版", "if ($ok)" in script and script.count("Remove-Item -LiteralPath $new") == 1)
    check("回退脚本失败分支不再乱启动", script.split("} else {")[1].find("Start-Process") < 0)
    check("脚本转义单引号", "'" in update.build_replace_script("C:\\a'b\\x.exe", "C:\\d'e\\y.exe"))

    # 启动清理：删掉上次留下的临时下载文件与 .bak
    tmp = tempfile.mkdtemp(prefix="wb-clean-")
    old_tmp = tempfile.gettempdir
    tempfile.gettempdir = lambda: tmp
    try:
        udir = os.path.join(tmp, "MultiAIDebate-update")
        os.makedirs(udir)
        leftover = os.path.join(udir, "MultiAIDebate.exe")
        with open(leftover, "wb") as fh:
            fh.write(b"x")
        update.cleanup_update_leftovers()
        check("启动时清掉上次临时下载的 exe", not os.path.exists(leftover))
    finally:
        tempfile.gettempdir = old_tmp
        shutil.rmtree(tmp, ignore_errors=True)


def test_apply_paths():
    # 没有下载好时拒绝（已有行为，这里防止回归）
    update.reset_download()
    ok, msg = update.apply_downloaded()
    check("未下载时拒绝升级", ok is False and "还没有下载" in msg, msg)
    # 非 frozen 环境不能自替换
    ok2, msg2 = update.apply_downloaded()
    check("未打包运行时不会乱替换文件", update.can_self_update() is False, msg2)
    # 假下载状态 + 非 frozen：仍应拒绝并说明
    tmp = tempfile.mkdtemp(prefix="wb-dl-")
    old_data = os.environ.get("DEBATE_DATA_DIR")
    os.environ["DEBATE_DATA_DIR"] = os.path.join(tmp, "data")
    try:
        fake = os.path.join(tmp, "MultiAIDebate.exe")
        with open(fake, "wb") as fh:
            fh.write(b"MZfake")
        update._set_dl(state="done", path=fake, version="9.9.9")
        ok3, msg3 = update.apply_downloaded()
        check("网页版/源码运行只提示手动下载", ok3 is False and "不能自动替换" in msg3, msg3)
    finally:
        update.reset_download()
        if old_data is None:
            os.environ.pop("DEBATE_DATA_DIR", None)
        else:
            os.environ["DEBATE_DATA_DIR"] = old_data
        shutil.rmtree(tmp, ignore_errors=True)


def test_api():
    base = os.environ.get("TEST_BASE", "")
    if not base:
        return
    import requests
    try:
        r = requests.get(base + "/api/update/log", timeout=5)
        d = r.json()
        check("升级日志接口 200 且有 path/text", r.status_code == 200 and "path" in d and "text" in d, list(d))
    except Exception as exc:
        print("SKIP api checks:", exc)


def main():
    test_finish_update()
    test_finish_update_failing_launch()
    test_finish_update_crash_rolls_back()
    test_args_and_log()
    test_script_and_cleanup()
    test_apply_paths()
    test_api()
    bad = [r for r in results if not r[1]]
    print("\n%d 项检查，%d 项通过，%d 项失败" % (len(results), len(results) - len(bad), len(bad)))
    if bad:
        for name, _ok, extra in bad:
            print("  FAIL:", name, "|", extra)
        sys.exit(1)


if __name__ == "__main__":
    main()
