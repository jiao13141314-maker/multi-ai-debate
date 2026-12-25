# -*- coding: utf-8 -*-
"""版本检测 / 在线升级 / 卸载 回归测试。

自己起一个假 GitHub（tests/mock_github.py）和一个带 DEBATE_GITHUB_API 的程序实例，
不依赖外网、不依赖先跑别的测试脚本。

用法：python tests/update_test.py
"""
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

results = []


def check(name, cond, extra=""):
    results.append((name, bool(cond), extra))
    print(("PASS " if cond else "FAIL ") + name + ((" | " + str(extra)) if extra != "" else ""), flush=True)


def free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def wait_http(url, timeout=25.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = requests.get(url, timeout=2)
            if r.status_code < 500:
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


def wait_progress(base, timeout=25.0):
    deadline = time.time() + timeout
    st = {}
    while time.time() < deadline:
        st = requests.get(base + "/api/update/progress", timeout=5).json()
        if st.get("state") in ("done", "error"):
            return st
        time.sleep(0.15)
    return st


# ----------------------------------------------------------------- 单元


def unit_checks():
    from app import uninstall, update, version

    # 版本号解析与比较
    check("parse_version 常规", update.parse_version("v1.2.3") == (1, 2, 3))
    check("parse_version 两位", update.parse_version("1.2") == (1, 2))
    check("parse_version 带后缀", update.parse_version("V2.0.0-beta.1") == (2, 0, 0))
    check("parse_version 非法", update.parse_version("abc") == () and update.parse_version("") == ())
    check("is_newer 1.3.0 > 1.2.9", update.is_newer("1.3.0", "1.2.9"))
    check("is_newer 1.10.0 > 1.9.9（按数字不按字符串）", update.is_newer("1.10.0", "1.9.9"))
    check("is_newer 同版本不算新", not update.is_newer("1.2.0", "v1.2.0"))
    check("is_newer 1.2 与 1.2.0 等价", not update.is_newer("1.2", "1.2.0") and not update.is_newer("1.2.0", "1.2"))
    check("is_newer 非法输入不误报", not update.is_newer("", "1.2.0") and not update.is_newer("1.2.0", "x"))
    check("semver 稳定版比同核心预发布版新", update.is_newer("1.4.4", "1.4.4-beta"))
    check("semver 预发布版不比同核心稳定版新", not update.is_newer("1.4.4-beta", "1.4.4"))
    check("semver beta.10 > beta.2（数字段按数值比）", update.is_newer("1.4.4-beta.10", "1.4.4-beta.2"))
    check("semver beta > alpha", update.is_newer("1.4.4-beta", "1.4.4-alpha"))
    check("semver build metadata 不参与比较", not update.is_newer("1.4.4+abc", "1.4.4"))

    # 仓库名规范化
    check("normalize_repo 原样", update.normalize_repo("a/b") == "a/b")
    check("normalize_repo 去 URL", update.normalize_repo("https://github.com/foo/bar.git/") == "foo/bar")
    check("normalize_repo 拒绝非法", update.normalize_repo("bad repo") == "" and update.normalize_repo("no-slash") == "")
    check("默认更新源指向 GitHub 仓库", "/" in version.UPDATE_REPO and "github.com/%s" % version.UPDATE_REPO in version.release_page())

    # 附件挑选
    assets = [{"name": "readme.txt"}, {"name": "MultiAIDebate.exe", "size": 1}, {"name": "other.exe"}]
    check("pick_asset 优先同名 exe", update.pick_asset(assets)["name"] == "MultiAIDebate.exe")
    check("pick_asset 退而取任一 exe", update.pick_asset([{"name": "a.zip"}, {"name": "x.EXE"}])["name"] == "x.EXE")
    check("pick_asset 没有 exe 返回 None", update.pick_asset([{"name": "a.zip"}]) is None)

    # 自替换脚本
    script = update.build_replace_script("C:\\tmp\\new.exe", "D:\\Apps\\多AI辩论\\MultiAIDebate.exe", pid=4321)
    check("升级脚本等旧进程退出", "Get-Process -Id $old" in script and "$old = 4321" in script)
    check("升级脚本覆盖目标并重启", "Copy-Item -LiteralPath $new -Destination $dst" in script and "Start-Process -FilePath $dst" in script)
    check("升级脚本清理临时包", "Remove-Item -LiteralPath $new" in script)
    check("升级脚本转义单引号", "'" in update.build_replace_script("C:\\a'b\\x.exe", "C:\\d'e\\y.exe"))
    check("apply_downloaded 未下载时拒绝", update.apply_downloaded()[0] is False and "还没有下载" in update.apply_downloaded()[1])
    check("can_self_update 未打包时 False", update.can_self_update() is False)

    # 卸载脚本
    ps = uninstall.build_ps1("D:\\Apps\\X\\MultiAIDebate.exe", "D:\\Apps\\X", "C:\\Users\\u\\AppData\\Roaming\\MultiAIDebate", 99)
    check("卸载脚本等进程退出", "$old = 99" in ps and "Get-Process -Id $old" in ps)
    check("卸载脚本删 exe 并重试", "Remove-Item -LiteralPath $exe -Force" in ps and "for ($i = 0; $i -lt 20" in ps)
    check("卸载脚本删两个快捷方式位置", "GetFolderPath('Desktop')" in ps and "GetFolderPath('Programs')" in ps and "多AI辩论.lnk" in ps)
    check("卸载脚本删卸载登记键", "HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\MultiAIDebate" in ps)
    check("卸载脚本删程序自己的键", "HKCU:\\Software\\MultiAIDebate" in ps)
    check("卸载脚本只在目录空时删目录", "Get-ChildItem -LiteralPath $dir -Force" in ps and ps.count("Remove-Item -LiteralPath $dir") == 1)
    check("卸载脚本默认不删用户数据", "$purge = $false" in ps and "if ($purge) {" in ps)
    ps_purge = uninstall.build_ps1("x.exe", "d", "data", 1, purge_data=True, silent=True)
    check("--purge-data 时才删数据", "$purge = $true" in ps_purge)
    check("--silent 时不弹完成框", "$silent = $true" in ps_purge and "if (-not $silent) {" in ps)
    check("卸载脚本自清理", "Remove-Item -LiteralPath $PSCommandPath" in ps)
    check("确认文案说明三种选择", all(k in uninstall.build_confirm_text("C:\\data") for k in ("「是」", "「否」", "「取消」", "C:\\data")))
    check("卸载脚本在 exe 删不掉时不装成功", "if (Test-Path -LiteralPath $exe) {" in ps and "卸载失败" in ps)

    # 交互确认框的“否=保留数据”必须压过命令行 --purge-data
    old_schedule = uninstall.schedule
    old_data_env = os.environ.get("DEBATE_DATA_DIR")
    tmp_data = tempfile.mkdtemp(prefix="uninst-check-")
    os.environ["DEBATE_DATA_DIR"] = tmp_data
    try:
        captured = {}
        uninstall.schedule = lambda **kw: (captured.update(kw), (True, ""))[1]
        uninstall.run_cli(["--uninstall", "--purge-data"], confirm=lambda d: "keep", write=lambda s: None)
        check("交互确认选 keep 时带 --purge-data 也不删数据", captured.get("purge_data") is False, captured)
        uninstall.run_cli(["--uninstall"], confirm=lambda d: "purge", write=lambda s: None)
        check("交互确认选 purge 才删数据", captured.get("purge_data") is True, captured)
        captured.clear()
        uninstall.run_cli(["--uninstall", "--purge-data", "--silent"], write=lambda s: None)
        check("静默 --purge-data 仍按参数清数据", captured.get("purge_data") is True, captured)
    finally:
        uninstall.schedule = old_schedule
        if old_data_env is None:
            os.environ.pop("DEBATE_DATA_DIR", None)
        else:
            os.environ["DEBATE_DATA_DIR"] = old_data_env
        shutil.rmtree(tmp_data, ignore_errors=True)

    # 注册表脚本（Windows 上由安装器调用）
    reg = os.path.join(ROOT, "build", "windows", "register_app.ps1")
    raw = open(reg, "rb").read()
    text = raw.decode("utf-8-sig")
    check("register_app.ps1 存在且 UTF-8 BOM", raw[:3] == b"\xef\xbb\xbf")
    for prop in ("DisplayName", "DisplayVersion", "Publisher", "DisplayIcon", "InstallLocation",
                 "UninstallString", "QuietUninstallString", "EstimatedSize", "InstallDate",
                 "NoModify", "NoRepair", "URLInfoAbout"):
        check("注册表脚本写入 %s" % prop, prop in text)
    check("UninstallString 指向 --uninstall", "--uninstall" in text and "HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\MultiAIDebate" in text)
    check("注册表脚本支持 -Remove", "-Remove" in text or "$Remove" in text)
    check("注册表脚本用 quiet 参数支持静默卸载", "--uninstall --silent" in text)


# ----------------------------------------------------------------- 接口


def api_checks(base, tmp):
    from app import version

    st = requests.get(base + "/api/state", timeout=5).json()
    check("state 带版本号", st.get("version") == version.VERSION, st.get("version"))
    check("state 带 self_update 标记（源码运行=False）", st.get("self_update") is False)
    check("默认更新源写在 settings 里", st["settings"].get("update_repo") == version.UPDATE_REPO, st["settings"].get("update_repo"))

    v = requests.get(base + "/api/version", timeout=5).json()
    check("/api/version 返回仓库与发布页", v.get("repo") == version.UPDATE_REPO and v.get("release_page", "").endswith("/releases/latest"))

    # 检查更新
    info = requests.get(base + "/api/update/check", params={"force": 1}, timeout=15).json()
    check("检测到新版本", info.get("has_update") is True and info.get("latest") == "v9.9.9", info.get("latest"))
    check("检测返回当前版本", info.get("current") == version.VERSION)
    check("检测带更新说明", "卸载登记" in (info.get("notes") or ""))
    check("检测带 exe 附件信息", (info.get("asset") or {}).get("name") == "MultiAIDebate.exe" and info["asset"].get("size", 0) > 0)
    check("检测带发布时间与链接", bool(info.get("published_at")) and info.get("html_url", "").startswith("https://github.com/"))

    # 缓存：短时间内重复调用不再打 GitHub（checked_at 不变）
    again = requests.get(base + "/api/update/check", timeout=10).json()
    check("非强制检查走缓存", again.get("checked_at") == info.get("checked_at"))
    time.sleep(1.1)
    forced = requests.get(base + "/api/update/check", params={"force": 1}, timeout=15).json()
    check("force=1 绕过缓存重新查", forced.get("checked_at") != info.get("checked_at"))

    # 下载 + 进度 + 校验
    dl = requests.post(base + "/api/update/download", json={}, timeout=15)
    check("发起下载成功", dl.status_code == 200 and dl.json().get("ok") is True, dl.text[:120])
    prog = wait_progress(base)
    check("下载完成", prog.get("state") == "done", prog.get("state"))
    check("进度到 100%", float(prog.get("pct") or 0) == 100.0, prog.get("pct"))
    path = prog.get("path") or ""
    check("下载文件落盘且大小一致", os.path.isfile(path) and os.path.getsize(path) == prog.get("total"), path)
    if os.path.isfile(path):
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        import mock_github

        got = hashlib.sha256(open(path, "rb").read()).hexdigest()
        expect = hashlib.sha256(mock_github.PAYLOAD).hexdigest()
        check("下载内容与 Release 附件逐字节一致", got == expect, "%s vs %s" % (got[:12], expect[:12]))

    # 网页版不能自替换
    ap = requests.post(base + "/api/update/apply", json={}, timeout=10)
    check("源码/网页版 apply 被拒绝", ap.status_code == 400 and "网页版" in ap.json().get("error", ""), ap.text[:120])

    # 更新源校验与切换
    bad = requests.post(base + "/api/settings", json={"update_repo": "bad repo!"}, timeout=5)
    check("非法更新源被拒绝", bad.status_code == 400 and "owner/repo" in bad.json().get("error", ""))
    okr = requests.post(base + "/api/settings", json={"update_repo": "https://github.com/foo/noasset.git"}, timeout=5)
    check("URL 形式的更新源会被规范化", okr.status_code == 200 and okr.json()["settings"]["update_repo"] == "foo/noasset",
          okr.text[:120])

    noasset = requests.get(base + "/api/update/check", params={"force": 1}, timeout=15).json()
    check("无附件的新版本仍提示有新版本", noasset.get("has_update") is True and noasset.get("asset") is None)
    r = requests.post(base + "/api/update/download", json={}, timeout=15)
    check("无附件时下载给出明确提示", r.status_code == 409 and "Release 页面" in r.json().get("error", ""), r.text[:120])

    requests.post(base + "/api/settings", json={"update_repo": "foo/missing"}, timeout=5)
    miss = requests.get(base + "/api/update/check", params={"force": 1}, timeout=15).json()
    check("仓库不存在时给中文提示", "还没有发布版本" in (miss.get("error") or ""), miss.get("error"))

    requests.post(base + "/api/settings", json={"update_repo": "foo/ratelimited"}, timeout=5)
    lim = requests.get(base + "/api/update/check", params={"force": 1}, timeout=15).json()
    check("接口限流时给中文提示", "受限" in (lim.get("error") or ""), lim.get("error"))

    requests.post(base + "/api/settings", json={"update_repo": "foo/uptodate"}, timeout=5)
    up = requests.get(base + "/api/update/check", params={"force": 1}, timeout=15).json()
    check("同版本判定为已是最新", up.get("has_update") is False and up.get("latest") == "v" + version.VERSION)

    requests.post(base + "/api/settings", json={"update_repo": "foo/badhash"}, timeout=5)
    info2 = requests.get(base + "/api/update/check", params={"force": 1}, timeout=15).json()
    check("摘要错误的包也会被下载（先下后校验）", info2.get("has_update") is True)
    requests.post(base + "/api/update/download", json={}, timeout=15)
    bad_dl = wait_progress(base)
    check("sha256 对不上时报错并丢弃", bad_dl.get("state") == "error" and "校验" in (bad_dl.get("error") or ""), bad_dl.get("error"))

    # 恢复默认，方便后面的界面测试
    back = requests.post(base + "/api/settings", json={"update_repo": version.UPDATE_REPO}, timeout=5)
    check("恢复默认更新源", back.status_code == 200 and back.json()["settings"]["update_repo"] == version.UPDATE_REPO)


# ----------------------------------------------------------------- 界面


def ui_checks(base):
    from playwright.sync_api import sync_playwright
    from pw_util import launch_browser

    from app import version

    with sync_playwright() as p:
        browser = launch_browser(p)
        ctx = browser.new_context(viewport={"width": 1280, "height": 860})
        ctx.grant_permissions(["clipboard-read", "clipboard-write"])
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(base, wait_until="domcontentloaded")

        # 顶栏版本号 + 启动后的静默检测（mock 会返回新版本）
        page.wait_for_function("document.querySelector('#btnAbout').textContent.trim() !== 'v—'", timeout=8000)
        check("顶栏显示版本号", page.inner_text("#btnAbout").strip() == "v" + version.VERSION,
              page.inner_text("#btnAbout"))
        page.wait_for_timeout(2500)
        check("静默检测到新版后版本号带红点", page.eval_on_selector("#btnAbout", "e => e.classList.contains('has-new')"))

        # 打开「关于与更新」
        page.click("#btnAbout")
        page.wait_for_timeout(250)
        check("关于弹窗打开", not page.eval_on_selector("#aboutMask", "e => e.classList.contains('hidden')"))
        check("弹窗显示当前版本", page.inner_text("#aboutVersion").strip() == "v" + version.VERSION)
        check("弹窗说明网页版不能一键升级", "网页版" in page.inner_text("#aboutMode"))
        check("弹窗显示更新源", version.UPDATE_REPO in page.inner_text("#aboutRepo"))

        page.click("#btnCheckUpdate")
        page.wait_for_function("document.querySelector('#updateLine').textContent.indexOf('发现新版本') >= 0", timeout=8000)
        line = page.inner_text("#updateLine")
        check("检查更新后显示新版本信息", "v9.9.9" in line and "当前 v" + version.VERSION in line, line)
        check("显示更新说明", "卸载登记" in page.inner_text("#updateNotes"))
        check("非安装版按钮文案为「下载新版」", page.inner_text("#btnDownloadUpdate").strip() == "下载新版",
              page.inner_text("#btnDownloadUpdate"))
        check("有打开发布页面按钮", page.is_visible("#btnOpenRelease"))

        # 改更新源 → 保存 → 自动检查显示已是最新
        page.fill("#repoInput", "foo/uptodate")
        page.click("#btnSaveRepo")
        page.wait_for_function("document.querySelector('#updateLine').textContent.indexOf('已是最新版本') >= 0", timeout=8000)
        check("保存更新源后自动检查并显示已是最新", "已是最新版本" in page.inner_text("#updateLine"), page.inner_text("#updateLine"))
        st = requests.get(base + "/api/state", timeout=5).json()
        check("更新源写回设置", st["settings"].get("update_repo") == "foo/uptodate", st["settings"].get("update_repo"))
        check("无新版时隐藏下载按钮", not page.is_visible("#btnDownloadUpdate"))

        # 恢复默认更新源（顺带验证 UI 修改回原值）
        page.fill("#repoInput", version.UPDATE_REPO)
        page.click("#btnSaveRepo")
        page.wait_for_function("document.querySelector('#updateLine').textContent.indexOf('发现新版本') >= 0", timeout=8000)

        page.click("#btnCloseAbout")
        page.wait_for_timeout(200)
        check("关闭弹窗", page.eval_on_selector("#aboutMask", "e => e.classList.contains('hidden')"))

        # 深色主题下弹窗仍可读（只是确认没有样式崩坏，能打开即可）
        page.evaluate("document.documentElement.setAttribute('data-theme','dark')")
        page.click("#btnAbout")
        page.wait_for_timeout(200)
        page.screenshot(path=os.path.join(HERE, "shots", "about_dark.png"))
        page.click("#btnCloseAbout")
        page.evaluate("document.documentElement.setAttribute('data-theme','light')")
        page.click("#btnAbout")
        page.wait_for_timeout(200)
        page.screenshot(path=os.path.join(HERE, "shots", "about_light.png"))
        page.click("#btnCloseAbout")

        check("全程无 JS 报错", not errors, errors[:2])
        browser.close()


# ----------------------------------------------------------------- 卸载 CLI


def uninstall_checks(tmp):
    from app import uninstall, version

    env = dict(os.environ)
    env["DEBATE_DATA_DIR"] = os.path.join(tmp, "u_data")

    v = subprocess.run([sys.executable, "desktop.py", "--version"], cwd=ROOT, env=env,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    check("desktop.py --version 输出版本", v.returncode == 0 and version.VERSION in v.stdout.decode("utf-8", "replace"))

    u = subprocess.run([sys.executable, "desktop.py", "--uninstall", "--silent"], cwd=ROOT, env=env,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out = u.stdout.decode("utf-8", "replace")
    if sys.platform == "win32":
        # Windows 源码运行时 sys.executable 是 python.exe；桌面入口必须直接拒绝，
        # 否则测试会把真实的 Python 安装目录当“程序本体”交给卸载脚本。
        check("Windows 源码运行 --uninstall 明确拒绝（不碰 Python）",
              u.returncode == 1 and "只支持打包" in out, out.strip()[:120])
    else:
        check("非 Windows 下 --uninstall 明确拒绝", u.returncode == 1 and "Windows" in out, out.strip()[:120])

        # 确认框：取消 = 什么都不做
        lines = []
        rc = uninstall.run_cli(["--uninstall"], confirm=lambda d: "cancel", write=lines.append)
        check("确认框选取消则退出码 0", rc == 0 and any("已取消" in l for l in lines), lines)

        # 确认框：只卸程序（Linux 上 schedule 会失败并给出原因，但不应崩溃）
        lines2 = []
        rc2 = uninstall.run_cli(["--uninstall"], confirm=lambda d: "keep", write=lines2.append)
        check("确认后走卸载流程（非 Windows 报不可用）", rc2 == 1 and any("Windows" in l for l in lines2), lines2)

    # 安装了但 exe 不存在时，build_ps1 依然生成合法脚本（路径含空格与引号）
    ps = uninstall.build_ps1("C:\\Program Files\\O'Brien\\MultiAIDebate.exe", "C:\\Program Files\\O'Brien",
                             "C:\\Users\\a b\\AppData\\Roaming\\MultiAIDebate", 7)
    check("含空格/单引号路径被正确转义", "O''Brien" in ps and "Users\\a b\\" in ps)


def main():
    tmp = tempfile.mkdtemp(prefix="debate_update_test_")
    mock_port, srv_port = free_port(), free_port()
    base = "http://127.0.0.1:%d" % srv_port
    procs = []
    try:
        from app import version as _ver
        mock_env = dict(os.environ)
        # 「已是最新」分支的版本号跟随程序当前版本，升版本后不用改测试
        mock_env["MOCK_CURRENT"] = _ver.VERSION
        mock = subprocess.Popen([sys.executable, os.path.join(HERE, "mock_github.py"), str(mock_port)],
                                cwd=ROOT, env=mock_env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
        procs.append(mock)
        started_mock = wait_http("http://127.0.0.1:%d/" % mock_port)
        check("假 GitHub 服务启动", started_mock, mock_port)
        env = dict(os.environ)
        env["DEBATE_DATA_DIR"] = os.path.join(tmp, "data")
        env["DEBATE_GITHUB_API"] = "http://127.0.0.1:%d" % mock_port
        srv = subprocess.Popen([sys.executable, "app/server.py", "--port", str(srv_port)],
                               cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
        procs.append(srv)
        started = wait_http(base + "/api/state")
        check("测试用服务启动", started, base)

        unit_checks()
        api_checks(base, tmp)
        uninstall_checks(tmp)
        try:
            ui_checks(base)
        except Exception as exc:
            check("界面测试可运行", False, "%s: %s" % (type(exc).__name__, exc))
    finally:
        for pr in procs:
            try:
                pr.terminate()
                pr.wait(timeout=5)
            except Exception:
                try:
                    pr.kill()
                except Exception:
                    pass
        shutil.rmtree(tmp, ignore_errors=True)

    ok = sum(1 for _, passed, _ in results if passed)
    bad = len(results) - ok
    print("\n== 版本/升级/卸载测试：%d 项通过 / %d 项失败 ==" % (ok, bad), flush=True)
    raise SystemExit(0 if bad == 0 else 1)


if __name__ == "__main__":
    main()
