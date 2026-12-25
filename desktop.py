#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Windows 程序版入口：内置后端（uvicorn）+ 原生窗口（pywebview）。

双击 exe 后：
- 不打开浏览器、不显示地址栏/网址；
- 后台只监听 127.0.0.1 的随机端口；
- 窗口由 WebView2（Windows 10/11 自带）渲染与网页版完全相同的页面。

启动顺序（前一个失败才退到下一个）：
1. pywebview 原生窗口（Windows 上用 EdgeChromium / WebView2）——正常路径；
2. 系统自带的 Edge / Chrome 以「应用窗口模式 --app=」打开，同样没有标签栏和地址栏；
3. 仍失败则在 Windows 上弹系统提示框（不静默失败）。

`python desktop.py --selftest` 只启动内置后端并自检，不开窗口，便于排查环境问题。
"""

import atexit
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

APP_TITLE = "多AI辩论"
_temp_profiles = []
_instance_mutex = None
_instance_lock_file = None


def _cleanup_profiles():
    for path in list(_temp_profiles):
        try:
            shutil.rmtree(path, ignore_errors=True)
        except Exception:
            pass
        try:
            _temp_profiles.remove(path)
        except ValueError:
            pass


atexit.register(_cleanup_profiles)


def make_stdio_safe():
    """控制台编码不是 UTF-8 时（例如英文 Windows 的 cp1252），中文 print 会抛
    UnicodeEncodeError；把错误策略改成 replace，宁可打问号也不能崩。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None:
                stream.reconfigure(errors="replace")
        except Exception:
            pass


def free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def resource_base():
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return sys._MEIPASS
    return os.path.dirname(os.path.abspath(__file__))


def wait_port(port, timeout=20.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            socket.create_connection(("127.0.0.1", port), 0.25).close()
            return True
        except OSError:
            time.sleep(0.1)
    return False


def http_ok(url, timeout=10.0):
    """不依赖第三方库的极简探活：GET /api/state 应返回 200。"""
    try:
        from urllib.request import urlopen

        with urlopen(url, timeout=timeout) as resp:
            return resp.status == 200 and len(resp.read()) > 2
    except Exception:
        return False


def set_windows_icon(ico_path):
    """尽量把窗口标题栏/任务栏图标换成我们的 ico（失败不影响使用）。"""
    if sys.platform != "win32" or not os.path.exists(ico_path):
        return
    try:
        import ctypes

        user32 = ctypes.windll.user32
        hwnd = 0
        for _ in range(20):
            hwnd = user32.FindWindowW(None, APP_TITLE)
            if hwnd:
                break
            time.sleep(0.2)
        if not hwnd:
            return
        IMAGE_ICON = 1
        LR_LOADFROMFILE = 0x00000010
        WM_SETICON = 0x0080
        for size in (0, 1):
            hicon = user32.LoadImageW(None, ico_path, IMAGE_ICON, 0, 0, LR_LOADFROMFILE)
            if hicon:
                user32.SendMessageW(hwnd, WM_SETICON, size, hicon)
    except Exception:
        pass


def message_box(text, title=APP_TITLE, error=True):
    """Windows 上弹一个系统提示框；非 Windows 只打印。"""
    if sys.platform == "win32":
        try:
            import ctypes

            flags = 0x10 if error else 0x40  # MB_ICONERROR / MB_ICONINFORMATION
            ctypes.windll.user32.MessageBoxW(0, text, title, flags)
            return
        except Exception:
            pass
    print("%s: %s" % (title, text), file=sys.stderr)


def _instance_key():
    """同一数据目录才算同一个实例（不同数据目录/测试实例可并行）。"""
    import hashlib

    base = os.environ.get("DEBATE_DATA_DIR") or os.environ.get("APPDATA") or os.path.expanduser("~")
    return hashlib.sha1(str(base).encode("utf-8", "ignore")).hexdigest()[:16]


def acquire_single_instance():
    """拿本机单实例锁；已有实例返回 False。

    两个桌面实例会各自把整份 sessions/settings 写回同一个数据目录（后写覆盖先写），
    还会互相清理对方刚下载的更新包，所以正常 GUI 启动前必须先拿到这把锁。
    """
    global _instance_mutex, _instance_lock_file
    key = _instance_key()
    if sys.platform == "win32":
        try:
            import ctypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
            kernel32.CreateMutexW.restype = ctypes.c_void_p
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.CloseHandle.restype = ctypes.c_int
            handle = kernel32.CreateMutexW(None, False, "Local\\MultiAIDebate-GUI-%s" % key)
            if not handle:
                return True  # 创建不了锁时不拦用户启动
            if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
                kernel32.CloseHandle(handle)
                try:
                    hwnd = ctypes.windll.user32.FindWindowW(None, APP_TITLE)
                    if hwnd:
                        ctypes.windll.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                        ctypes.windll.user32.SetForegroundWindow(hwnd)
                except Exception:
                    pass
                return False
            _instance_mutex = handle  # 进程存活期间必须保住句柄，退出时系统自动释放
            return True
        except Exception:
            return True
    try:
        import fcntl

        path = os.path.join(tempfile.gettempdir(), "MultiAIDebate-gui-%s.lock" % key)
        fh = open(path, "a+")
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        _instance_lock_file = fh
        return True
    except Exception:
        return True


def start_backend(app, port):
    import uvicorn

    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=port, log_level="warning", access_log=False,
    ))
    thread = threading.Thread(target=server.run, daemon=True, name="uvicorn")
    thread.start()
    return server


def find_app_browsers():
    """找可用于应用窗口模式的 Chromium 内核浏览器（不打开标签页/地址栏）。"""
    candidates = []
    if sys.platform == "win32":
        roots = [
            os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
            os.environ.get("PROGRAMFILES", r"C:\Program Files"),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        rels = [
            (r"Microsoft\Edge\Application\msedge.exe",),
            (r"Google\Chrome\Application\chrome.exe",),
        ]
        for root in roots:
            if not root:
                continue
            for (rel,) in rels:
                p = os.path.join(root, rel)
                if os.path.exists(p):
                    candidates.append(p)
    else:
        for name in ("chromium", "google-chrome", "microsoft-edge", "chromium-browser"):
            from shutil import which

            p = which(name)
            if p:
                candidates.append(p)
    return candidates


def open_app_window(url):
    """后备方案：用系统自带的 Chromium 内核浏览器，以 --app 应用窗口模式打开（无地址栏、无标签栏）。

    成功时返回 (Popen, profile_dir)；失败返回 None。
    """
    for exe in find_app_browsers():
        profile = None
        try:
            profile = tempfile.mkdtemp(prefix="debate-app-")
            args = [
                exe,
                "--app=" + url,
                "--window-size=1180,800",
                "--user-data-dir=" + profile,
                "--no-first-run",
                "--no-default-browser-check",
            ]
            proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            _temp_profiles.append(profile)
            return proc, profile
        except Exception:
            if profile:
                shutil.rmtree(profile, ignore_errors=True)
            continue
    return None


def run_app_window(url, server=None):
    """用系统浏览器应用窗口兜底，并阻塞到用户关闭该窗口；返回是否成功打开。"""
    opened = open_app_window(url)
    if not opened:
        return False
    proc, profile = opened
    try:
        while proc.poll() is None:
            # 浏览器还开着就保持本地服务存活；服务被外部叫停时也同步退出
            if server is not None and getattr(server, "should_exit", False):
                break
            time.sleep(0.4)
    except KeyboardInterrupt:
        pass
    finally:
        if server is not None:
            server.should_exit = True
        _temp_profiles.remove(profile) if profile in _temp_profiles else None
        shutil.rmtree(profile, ignore_errors=True)
    return True


def run_selftest():
    """只验证内置后端能起来（不开窗口），用于排查环境和 CI。

    使用临时数据目录，不会在用户目录里生成/改动任何配置。
    """
    tmp_dir = tempfile.mkdtemp(prefix="debate-selftest-")
    old_dir = os.environ.get("DEBATE_DATA_DIR")
    os.environ["DEBATE_DATA_DIR"] = tmp_dir
    try:
        from app.server import app

        port = free_port()
        server = start_backend(app, port)
        ok = wait_port(port, timeout=20.0) and http_ok("http://127.0.0.1:%d/api/state" % port)
        server.should_exit = True
        print("selftest: 内置后端 127.0.0.1:%d %s" % (port, "OK" if ok else "失败"))
        return 0 if ok else 1
    finally:
        if old_dir is None:
            os.environ.pop("DEBATE_DATA_DIR", None)
        else:
            os.environ["DEBATE_DATA_DIR"] = old_dir
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _hold_webview_fallback(url, server, exc):
    """原生窗口不可用时：先确保本地服务还活着，再用应用窗口模式兜底，最后才关服务。"""
    if run_app_window(url, server):
        return 0
    server.should_exit = True
    message_box("窗口无法打开：%s\n如为 Windows 10，请安装 Microsoft Edge WebView2 Runtime 后重试。" % exc)
    return 1


def main():
    make_stdio_safe()
    argv = sys.argv[1:]
    base = resource_base()
    project_root = base if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
    if project_root not in sys.path:
        sys.path.insert(0, project_root)

    if "--version" in argv or "-V" in argv:
        from app.version import VERSION

        print("%s %s" % (APP_TITLE, VERSION))
        return 0

    # 收拾上一次升级留下的旧版备份 / 临时下载文件（失败也不影响启动）
    try:
        from app import update as _upd

        _upd.cleanup_update_leftovers()
    except Exception:
        pass

    if "--uninstall" in argv:
        # 控制面板 / 360 软件管家的 UninstallString 走这里：
        # 确认 → 生成并启动清理脚本 → 本进程退出，由脚本删掉 exe/快捷方式/注册表
        if sys.platform == "win32" and not getattr(sys, "frozen", False):
            # 源码运行时 sys.executable 是 python.exe；不拦住会把 Python 当程序删掉。
            print("拒绝卸载：--uninstall 只支持打包后的 MultiAIDebate.exe，源码运行不会删除 Python。",
                  file=sys.stderr)
            return 1
        from app import uninstall

        return uninstall.run_cli(argv)

    if "--finish-update" in argv:
        # 新版 exe 被上一次升级拉起：等旧进程退出 → 覆盖旧 exe → 启动新版，不建窗口
        from app import update as updater

        return updater.finish_update_from_args(argv) or 0

    if "--selftest" in argv:
        return run_selftest()

    # 正常 GUI 启动：已有桌面实例时不再起第二个（避免数据互相覆盖/更新包互删）
    if not acquire_single_instance():
        message_box("「多AI辩论」已经在运行，请切换到已打开的窗口。", title=APP_TITLE, error=False)
        return 0

    try:
        import webview  # pywebview
    except ImportError:
        webview = None

    if webview is None:
        # 没装 pywebview（或打包异常）：不启用窗口库，直接用应用窗口模式兜底
        from app.server import app

        port = free_port()
        server = start_backend(app, port)
        if not wait_port(port):
            message_box("本地服务启动超时，程序无法打开。")
            return 1
        url = "http://127.0.0.1:%d/" % port
        if run_app_window(url, server):
            return 0
        server.should_exit = True
        message_box("缺少 pywebview，且系统里没有 Edge/Chrome 可用于窗口显示。请执行 pip install -r requirements-win.txt 后重试。")
        return 1

    from app.server import app

    port = free_port()
    server = start_backend(app, port)
    if not wait_port(port):
        message_box("本地服务启动超时，程序无法打开。")
        return 1

    url = "http://127.0.0.1:%d/" % port
    ico_path = os.path.join(base, "app", "static", "app.ico")

    def on_started():
        set_windows_icon(ico_path)

    window = webview.create_window(
        APP_TITLE,
        url,
        width=1180,
        height=800,
        min_size=(980, 640),
        background_color="#eef1f6",
        text_select=True,
    )

    try:
        gui = "edgechromium" if sys.platform == "win32" else None
        webview.start(func=on_started, gui=gui, debug=False)
        if window is None:
            raise RuntimeError("窗口创建失败")
    except Exception as exc:  # 例如系统缺 WebView2：保持后端运行，退到应用窗口模式
        return _hold_webview_fallback(url, server, exc)
    finally:
        server.should_exit = True
    return 0


if __name__ == "__main__":
    sys.exit(main())
