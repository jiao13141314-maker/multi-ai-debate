# -*- coding: utf-8 -*-
"""安装向导回归测试：核心逻辑自检、真实 GUI 走一遍三页、错误分支、布局不越界、CLI 模式。

用法：python tests/installer_test.py
无显示器时会自动用 xvfb-run 重新执行自己（Linux 服务器 / CI 场景）。
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
WIN_DIR = os.path.join(ROOT, "build", "windows")
INSTALLER = os.path.join(WIN_DIR, "installer_gui.py")
SHOTS = os.path.join(HERE, "shots")

results = []
skipped = []


def check(name, cond, extra=""):
    results.append((name, bool(cond), extra))
    print(("PASS " if cond else "FAIL ") + name + ((" | " + str(extra)) if extra != "" else ""), flush=True)


def make_fake_exe(base, size=2 * 1024 * 1024):
    os.makedirs(os.path.join(base, "dist"), exist_ok=True)
    path = os.path.join(base, "dist", "MultiAIDebate.exe")
    with open(path, "wb") as fh:
        fh.write(b"MZ" + os.urandom(1024) + b"\x00" * (size - 1026))
    return path


# ----------------------------------------------------------------- CLI 部分


def cli_checks(tmp):
    # 1) 核心逻辑自检
    proc = subprocess.run([sys.executable, INSTALLER, "--selftest"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out = proc.stdout.decode("utf-8", "replace")
    check("installer_gui.py --selftest 退出码 0", proc.returncode == 0, out[-300:])
    check("自检输出 SELFTEST OK", "SELFTEST OK" in out)
    check("自检无 FAIL 项", "FAIL" not in out)

    # 2) 静默安装
    src = make_fake_exe(tmp)
    dest = os.path.join(tmp, "silent_dest")
    proc = subprocess.run(
        [sys.executable, INSTALLER, "--silent", "--exe", src, "--dir", dest, "--no-desktop", "--no-startmenu"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    out = proc.stdout.decode("utf-8", "replace")
    check("--silent 退出码 0", proc.returncode == 0, out[-300:])
    check("--silent 落地 exe", os.path.isfile(os.path.join(dest, "MultiAIDebate.exe")))
    check("--silent 内容与原文件一致",
          open(os.path.join(dest, "MultiAIDebate.exe"), "rb").read() == open(src, "rb").read())
    check("--silent 跳过快捷方式时不报错", "[WARN]" not in out.split("[DONE]")[0])

    # 3) 缺程序 → 退出码 2 并有明确提示
    proc = subprocess.run(
        [sys.executable, INSTALLER, "--silent", "--exe", os.path.join(tmp, "nope.exe"), "--dir", dest],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    out = proc.stdout.decode("utf-8", "replace")
    check("缺程序返回 2", proc.returncode == 2, proc.returncode)
    check("缺程序提示先打包", "build_windows.bat" in out, out.strip()[:120])

    # 4) 控制台问答案（--cli，回车走默认目录）
    dest2 = os.path.join(tmp, "cli_dest")
    proc = subprocess.run(
        [sys.executable, INSTALLER, "--cli", "--exe", src, "--no-desktop", "--no-startmenu"],
        input=(dest2 + "\n").encode("utf-8"),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    out = proc.stdout.decode("utf-8", "replace")
    check("--cli 交互安装成功", proc.returncode == 0 and os.path.isfile(os.path.join(dest2, "MultiAIDebate.exe")), out[-200:])
    check("--cli 输出 DONE 行", "[DONE]" in out)

    # 5) 目录校验失败 → 退出码 1，不落地
    bad = os.path.join(tmp, "bad?dir")
    proc = subprocess.run(
        [sys.executable, INSTALLER, "--silent", "--exe", src, "--dir", bad],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    out = proc.stdout.decode("utf-8", "replace")
    check("非法目录返回 1", proc.returncode == 1, proc.returncode)
    check("非法目录不创建文件夹", not os.path.exists(bad))
    check("非法目录有中文提示", "不允许的字符" in out, out.strip()[:120])


# ----------------------------------------------------------------- GUI 部分


def _ensure_display():
    """能连上 X 就原地跑；连不上但有 xvfb-run 就带着虚拟显示器重新执行自己。
    （环境里可能残留一个指向已经关掉的 X 的 DISPLAY，所以要真连一下才算数。）"""
    if os.environ.get("DISPLAY"):
        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
            return True
        except Exception:
            pass
    xvfb = shutil.which("xvfb-run")
    if not xvfb:
        return False
    env = dict(os.environ)
    env.pop("DISPLAY", None)
    os.execvpe(
        xvfb,
        [xvfb, "-a", "-s", "-screen 0 1100x880x24", sys.executable, os.path.abspath(__file__)],
        env,
    )
    return False


def gui_checks(tmp):
    sys.path.insert(0, WIN_DIR)
    import tkinter as tk

    import installer_gui as ig

    try:
        root_probe = tk.Tk()
        root_probe.destroy()
    except Exception as exc:  # 没有显示器 / 没有 tkinter
        skipped.append("GUI（%s）" % exc)
        print("SKIP GUI 测试：%s" % exc, flush=True)
        return

    try:
        from PIL import ImageGrab

        can_shot = True
    except Exception:
        can_shot = False

    src = make_fake_exe(tmp)
    state = {"closed": 0, "launched": [], "opened": []}
    roots = []

    def alive(win):
        try:
            return bool(win.winfo_exists())
        except Exception:
            return False

    def new_app(initial=None, runner=None):
        root = tk.Tk()
        roots.append(root)
        app = ig.InstallerApp(
            root,
            src,
            default_dir=os.path.join(tmp, "default_dir"),
            shortcut_runner=runner or (lambda e, d, s: (True, "已创建快捷方式（多AI辩论）：桌面 + 开始菜单")),
            launcher=lambda p: state["launched"].append(p),
            opener=lambda p: state["opened"].append(p),
            on_close=lambda: state.__setitem__("closed", state["closed"] + 1) or root.destroy(),
        )
        app.prefill(initial or os.path.join(tmp, "inst_gui"))
        root.update()
        return root, app

    def wait_until(root, cond, timeout=20.0):
        t0 = time.time()
        while time.time() - t0 < timeout:
            root.update()
            if cond():
                return True
            time.sleep(0.01)
        return False

    def shot(root, name):
        if not can_shot:
            return
        root.update()
        time.sleep(0.15)
        root.update()
        try:
            img = ImageGrab.grab(xdisplay=os.environ.get("DISPLAY"))
            os.makedirs(SHOTS, exist_ok=True)
            img.save(os.path.join(SHOTS, name))
        except Exception as exc:
            print("  截图失败 %s: %s" % (name, exc), flush=True)

    def overflow_issues(root, page):
        W, H = root.winfo_width(), root.winfo_height()
        bad = []

        def walk(w):
            for c in w.winfo_children():
                walk(c)
                if not c.winfo_ismapped():
                    continue
                x = c.winfo_rootx() - root.winfo_rootx()
                y = c.winfo_rooty() - root.winfo_rooty()
                if x < 0 or y < 0 or x + c.winfo_width() > W + 1 or y + c.winfo_height() > H + 1:
                    bad.append(("越界", c.winfo_class(), x, y, c.winfo_width(), c.winfo_height()))
                if c.winfo_class() == "Label" and c.winfo_reqheight() > c.winfo_height() + 2:
                    bad.append(("文字被裁", c.cget("text")[:24], c.winfo_reqheight(), c.winfo_height()))

        walk(page)
        return bad

    # ---- 1) 初始状态 ----
    root, app = new_app(os.path.join(tmp, "inst_gui"))
    check("首屏停在第 1 步", app.page_name == "dir")
    check("安装路径预填为默认目录", app.dest_var.get().endswith("inst_gui"), app.dest_var.get())
    check("默认目录提示写的是 build_windows.bat 所在文件夹", "默认文件夹" in app.default_hint.get())
    check("显示安装包来源与大小", "MultiAIDebate.exe" in app.src_var.get() and "MB" in app.src_var.get(), app.src_var.get())
    check("显示目标磁盘剩余空间", "剩余空间" in app.space_var.get(), app.space_var.get())
    check("桌面/开始菜单选项默认勾选", app.desktop_var.get() and app.startmenu_var.get())
    check("开始安装按钮可用", str(app.btn_install["state"]) == "normal")
    check("首屏布局不越界不裁字", overflow_issues(root, app.pages["dir"]) == [], overflow_issues(root, app.pages["dir"])[:2])
    shot(root, "installer_01_dir.png")

    # ---- 2) 走完安装 ---- #
    root2, app2 = new_app(os.path.join(tmp, "inst_flow"),
                          runner=lambda e, d, s: (time.sleep(0.25), (True, "已创建快捷方式（多AI辩论）：桌面 + 开始菜单"))[1])
    app2._start_install()
    check("点开始安装后进入第 2 步", wait_until(root2, lambda: app2.page_name == "install", 3.0), app2.page_name)
    check("安装中窗口标记为 busy", app2.busy)
    shot(root2, "installer_02_installing.png")
    check("安装流程能跑完并翻到结果页", wait_until(root2, lambda: app2.page_name == "done", 20.0), app2.page_name)
    check("进度条到 100", abs(float(app2.bar["value"]) - 100.0) < 0.01, app2.bar["value"])
    dest_exe = os.path.join(tmp, "inst_flow", "MultiAIDebate.exe")
    check("exe 已落地", os.path.isfile(dest_exe))
    check("落地 exe 内容一致", os.path.isfile(dest_exe) and open(dest_exe, "rb").read() == open(src, "rb").read())
    check("结果页显示安装路径", dest_exe in app2.done_path.get(), app2.done_path.get())
    check("日志记录了复制与快捷方式",
          any("已复制到" in l for l in app2.log_lines) and any("已创建快捷方式" in l for l in app2.log_lines),
          app2.log_lines[-3:])
    check("没有警告时警告区为空", app2.done_warn.get() == "")
    check("结果页有立即启动/打开文件夹/完成三个按钮",
          all(w.winfo_exists() for w in (app2.btn_launch, app2.btn_open, app2.btn_finish)))
    check("安装中布局不越界不裁字", overflow_issues(root2, app2.pages["install"]) == [], overflow_issues(root2, app2.pages["install"])[:2])
    check("结果页布局不越界不裁字", overflow_issues(root2, app2.pages["done"]) == [], overflow_issues(root2, app2.pages["done"])[:2])
    shot(root2, "installer_03_done.png")
    before = state["closed"]
    app2.btn_launch.invoke()
    check("立即启动调用的是装好的 exe", state["launched"] == [dest_exe], state["launched"])
    check("启动后关闭安装窗口", state["closed"] == before + 1 and not alive(root2))

    # ---- 3) 选项透传 + 打开文件夹 ----
    got = {}
    root3, app3 = new_app(os.path.join(tmp, "inst_opt"),
                          runner=lambda e, d, s: (got.update(exe=e, desktop=d, startmenu=s), (True, ""))[1])
    app3.desktop_var.set(False)
    app3.startmenu_var.set(True)
    app3._start_install()
    check("只勾开始菜单也能装完", wait_until(root3, lambda: app3.page_name == "done", 20.0), app3.page_name)
    check("runner 收到 desktop=False / startmenu=True", got == {"exe": os.path.join(tmp, "inst_opt", "MultiAIDebate.exe"),
                                                              "desktop": False, "startmenu": True}, got)
    app3.btn_open.invoke()
    check("打开安装文件夹按钮生效", state["opened"] == [os.path.join(tmp, "inst_opt")], state["opened"])

    # ---- 4) 快捷键：回车开始安装 ----
    root4, app4 = new_app(os.path.join(tmp, "inst_enter"))
    check("回车绑定了开始安装", bool(root4.bind("<Return>")))
    app4._on_enter()
    check("回车触发安装并进入第 2 步", wait_until(root4, lambda: app4.page_name in ("install", "done"), 3.0), app4.page_name)
    wait_until(root4, lambda: app4.page_name == "done", 20.0)

    # ---- 5) 卸载按钮 / 取消 / 安装中不允许关闭 ----
    root5, app5 = new_app(os.path.join(tmp, "inst_cancel"))
    before = state["closed"]
    app5.busy = True
    app5._on_close_request()
    check("安装中关窗口会被拦下", state["closed"] == before and alive(root5))
    check("拦下时给出提示", "请稍" in app5.step_var.get() or "复制" in app5.step_var.get(), app5.step_var.get())
    app5.busy = False
    app5._on_close_request()
    check("空闲时关窗口会退出", state["closed"] == before + 1)

    # ---- 6) 错误分支：非法目录 / 目标是文件 / 覆盖失败 ----
    root6, app6 = new_app(os.path.join(tmp, "err_dir_case"))
    app6.dest_var.set(os.path.join(tmp, "bad?dir"))
    app6._start_install()
    root6.update()
    check("非法路径停在原页并给红字", app6.page_name == "dir" and "不允许的字符" in app6.err_var.get(), app6.err_var.get())
    afile = os.path.join(tmp, "afile.txt")
    open(afile, "w").write("x")
    app6.dest_var.set(afile)
    app6._start_install()
    root6.update()
    check("目标是文件时给红字", "不是文件夹" in app6.err_var.get(), app6.err_var.get())

    # 目标位置同名 exe 是目录 → 复制必然失败，应回到第 1 页给可读原因，而不是卡住
    blocked = os.path.join(tmp, "inst_blocked")
    os.makedirs(os.path.join(blocked, "MultiAIDebate.exe"), exist_ok=True)
    root7, app7 = new_app(blocked)
    app7._start_install()
    check("覆盖失败时不卡在安装中", wait_until(root7, lambda: (not app7.busy) and app7.page_name == "dir", 20.0),
          "%s %s" % (app7.busy, app7.page_name))
    check("覆盖失败给出可读原因", "复制失败" in app7.err_var.get(), app7.err_var.get()[:80])
    check("失败后没有半截临时文件", not os.path.exists(os.path.join(blocked, "MultiAIDebate.exe.installing")))
    check("失败后按钮仍可再次点击", str(app7.btn_install["state"]) == "normal")
    check("失败提示出现后布局仍不越界（按钮没被顶出窗口）", overflow_issues(root7, app7.pages["dir"]) == [],
          overflow_issues(root7, app7.pages["dir"])[:3])
    shot(root7, "installer_04_error.png")

    # 失败后改成正确目录应能成功（重试）
    app7.dest_var.set(os.path.join(tmp, "retry_ok"))
    app7._start_install()
    check("改好目录后重试成功", wait_until(root7, lambda: app7.page_name == "done", 20.0), app7.page_name)
    check("重试成功后红字已清空", app7.err_var.get() == "")

    # ---- 7) 快捷方式失败只提示，不算安装失败 ----
    root8, app8 = new_app(os.path.join(tmp, "inst_warn"), runner=lambda e, d, s: (False, "powershell 找不到"))
    app8._start_install()
    check("快捷方式失败仍能装完", wait_until(root8, lambda: app8.page_name == "done", 20.0), app8.page_name)
    check("结果页给出黄色警告", "快捷方式" in app8.done_warn.get() and "装好" in app8.done_warn.get(), app8.done_warn.get())
    check("警告文案含可手动打开的路径", os.path.join(tmp, "inst_warn", "MultiAIDebate.exe") in app8.done_warn.get())

    for win in roots:
        try:
            win.destroy()
        except Exception:
            pass


def main():
    if not _ensure_display():
        print("没有可用的 X 显示器，且找不到 xvfb-run：跳过 GUI 部分", flush=True)
    tmp = tempfile.mkdtemp(prefix="debate_installer_test_")
    try:
        cli_checks(tmp)
        gui_checks(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    ok = sum(1 for _, passed, _ in results if passed)
    bad = len(results) - ok
    print("\n== 安装向导测试：%d 项通过 / %d 项失败%s ==" % (
        ok, bad, (" / GUI 跳过" if skipped else "")), flush=True)
    raise SystemExit(0 if bad == 0 else 1)


if __name__ == "__main__":
    main()
