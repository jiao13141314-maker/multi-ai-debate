#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""多AI辩论 · 安装向导（图形界面，tkinter，Python 自带，无需额外依赖）。

为什么用 tkinter：能跑 build_windows.bat 的电脑必然装了 Python，而官方 Python
自带 tkinter，安装向导不需要再下载任何东西。

由 build\\windows\\build_windows.bat（打包完成后的第 4 步）或 install_windows.bat 调用，
也可以直接运行：

  python build/windows/installer_gui.py                        图形界面（默认）
  python build/windows/installer_gui.py --dir D:\\Apps\\MultiAIDebate
  python build/windows/installer_gui.py --cli                  控制台问答（无 tkinter 时回退）
  python build/windows/installer_gui.py --silent --dir D:\\Apps\\MultiAIDebate
  python build/windows/installer_gui.py --selftest             自检核心逻辑，不弹窗

退出码：0 成功；1 失败；2 未找到要安装的程序；3 用户取消（关掉了窗口）。
"""

import argparse
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import traceback

APP_NAME = "多AI辩论"
EXE_NAME = "MultiAIDebate.exe"
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
DEFAULT_SRC = os.path.join(ROOT, "dist", EXE_NAME)
DEFAULT_DIR = HERE  # 默认装在 build_windows.bat 所在文件夹

try:  # 版本号与更新源和主程序共用一份（app/version.py）
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from app.version import UPDATE_REPO as APP_REPO, VERSION as APP_VERSION
except Exception:  # pragma: no cover
    APP_VERSION = "0.0.0"
    APP_REPO = ""

# 与主界面保持一致的配色
C_BG = "#f4f6fa"
C_PANEL = "#ffffff"
C_LINE = "#e4e9f0"
C_TEXT = "#1f2329"
C_SUB = "#4b5563"
C_MUTED = "#98a2b3"
C_BLUE = "#0099ff"
C_BLUE_D = "#0088e6"
C_BLUE_L = "#12b7f5"
C_GREEN = "#22c55e"
C_RED = "#ef4444"
C_AMBER = "#f59e0b"

BAD_CHARS = '<>"|?*'

try:
    import tkinter as tk
    from tkinter import filedialog
    from tkinter import font as tkfont
    from tkinter import ttk

    HAS_TK = True
except Exception:  # 极少数精简版 Python 没带 tkinter
    HAS_TK = False


# ---------------------------------------------------------------- 基础逻辑


class InstallError(Exception):
    """可读的安装失败原因 + 一句怎么办。"""

    def __init__(self, message, hint=""):
        Exception.__init__(self, message)
        self.message = message
        self.hint = hint


def normalize_dir(text):
    """把用户输入变成绝对路径：去空白、去引号、展开 ~ 与 %USERPROFILE% 之类的变量。"""
    t = (text or "").strip().strip('"').strip("'").strip()
    if not t:
        return ""
    t = os.path.expandvars(os.path.expanduser(t))
    return os.path.abspath(t)


def human_size(n):
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024.0 or unit == "TB":
            return ("%d B" % int(n)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0
    return "%.1f TB" % n


def validate_install_dir(path):
    """校验安装目录，返回 (ok, 提示文字)。"""
    if not path:
        return False, "请填写安装文件夹。"
    bad = [c for c in BAD_CHARS if c in path]
    if bad:
        return False, "路径里有文件夹名不允许的字符：%s" % " ".join(bad)
    if os.path.exists(path) and not os.path.isdir(path):
        return False, "这个路径已经是一个文件，不是文件夹：%s" % path
    # 找最近的已存在上级目录，检查能不能写
    probe = path
    while probe and not os.path.exists(probe):
        nxt = os.path.dirname(probe)
        if nxt == probe:
            break
        probe = nxt
    if probe and os.path.exists(probe) and not os.access(probe, os.W_OK):
        return False, "没有写入权限：%s\n请换一个文件夹（例如 D:\\Apps\\MultiAIDebate），或用管理员身份重新运行。"
    return True, ""


def free_space(path):
    """返回目标磁盘剩余字节数，取不到就返回 None。"""
    probe = path
    while probe and not os.path.exists(probe):
        nxt = os.path.dirname(probe)
        if nxt == probe:
            break
        probe = nxt
    try:
        return shutil.disk_usage(probe or ".").free
    except Exception:
        return None


def same_file(a, b):
    try:
        return os.path.exists(a) and os.path.exists(b) and os.path.samefile(a, b)
    except Exception:
        return os.path.abspath(a).lower() == os.path.abspath(b).lower()


def default_shortcut_runner(exe_path, desktop, startmenu):
    """调用同目录的 create_shortcuts.ps1 生成快捷方式，返回 (ok, 输出文本)。"""
    ps1 = os.path.join(HERE, "create_shortcuts.ps1")
    if not os.path.isfile(ps1):
        return False, "找不到 create_shortcuts.ps1"
    args = [
        "powershell",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        ps1,
        "-ExePath",
        exe_path,
    ]
    if not desktop:
        args.append("-NoDesktop")
    if not startmenu:
        args.append("-NoStartMenu")
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=60,
            **kwargs
        )
    except FileNotFoundError:
        return False, "系统里找不到 powershell，无法创建快捷方式"
    except Exception as exc:  # 超时等
        return False, "创建快捷方式出错：%s" % exc
    out = (proc.stdout or b"").decode("mbcs" if os.name == "nt" else "utf-8", "replace").strip()
    return proc.returncode == 0, out


def default_registry_runner(exe_path, install_dir, version, size_kb, repo):
    """写 HKCU 卸载登记（控制面板「程序和功能」/ 360 软件管家读的就是这个键）。"""
    ps1 = os.path.join(HERE, "register_app.ps1")
    if not os.path.isfile(ps1):
        return False, "找不到 register_app.ps1"
    args = [
        "powershell",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        ps1,
        "-ExePath",
        exe_path,
        "-InstallDir",
        install_dir,
        "-Version",
        version,
        "-SizeKB",
        str(max(0, int(size_kb))),
        "-Repo",
        repo or "",
    ]
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60, **kwargs
        )
    except FileNotFoundError:
        return False, "系统里找不到 powershell，无法写卸载登记"
    except Exception as exc:
        return False, "写卸载登记出错：%s" % exc
    out = (proc.stdout or b"").decode("mbcs" if os.name == "nt" else "utf-8", "replace").strip()
    return proc.returncode == 0, out


def _copy_with_progress(src, dst, on_progress, f0, f1):
    """分块复制（写到 .installing 临时文件再改名，避免半截文件顶掉好的 exe）。"""
    total = os.path.getsize(src) or 1
    tmp = dst + ".installing"
    done = 0
    chunk = 1024 * 1024
    try:
        with open(src, "rb") as fin, open(tmp, "wb") as fout:
            while True:
                buf = fin.read(chunk)
                if not buf:
                    break
                fout.write(buf)
                done += len(buf)
                if on_progress:
                    on_progress(f0 + (f1 - f0) * done / float(total), "正在复制程序… %d%%" % int(100.0 * done / total))
        if os.path.getsize(tmp) != total:
            raise IOError("复制后大小不一致")
        os.replace(tmp, dst)
    except Exception:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass
        raise


def install(
    src_exe,
    dest_dir,
    desktop=True,
    startmenu=True,
    progress=None,
    log=None,
    shortcut_runner=None,
    registry_runner=None,
):
    """把 exe 复制到 dest_dir，并按需创建快捷方式。

    返回 dict；非致命的快捷方式失败放在 warnings 里（程序本体已经装好）。
    """

    def step(frac, text):
        if progress:
            progress(frac, text)

    def say(line):
        if log:
            log(line)

    runner = shortcut_runner or default_shortcut_runner

    step(0.02, "检查安装包…")
    if not src_exe or not os.path.isfile(src_exe):
        raise InstallError(
            "找不到要安装的程序：%s" % (src_exe or "(未指定)"),
            "请先双击 build\\windows\\build_windows.bat 完成打包，再运行安装。",
        )
    src_size = os.path.getsize(src_exe)
    say("程序：%s（%s）" % (src_exe, human_size(src_size)))

    dest_dir = normalize_dir(dest_dir) or DEFAULT_DIR
    ok, msg = validate_install_dir(dest_dir)
    if not ok:
        raise InstallError(msg, "")
    say("安装到：%s" % dest_dir)

    step(0.06, "准备文件夹…")
    try:
        if not os.path.isdir(dest_dir):
            os.makedirs(dest_dir)
            say("已创建文件夹：%s" % dest_dir)
    except Exception as exc:
        raise InstallError(
            "无法创建文件夹：%s" % dest_dir,
            "原因：%s\n请换一个文件夹，或检查是否有写入权限。" % exc,
        )

    dest_exe = os.path.join(dest_dir, EXE_NAME)
    result = {
        "dest_dir": dest_dir,
        "dest_exe": dest_exe,
        "copied": False,
        "same": False,
        "shortcuts": {"desktop": None, "startmenu": None},
        "registry": {"skipped": True, "ok": False, "msg": ""},
        "warnings": [],
    }

    if same_file(src_exe, dest_exe):
        result["same"] = True
        step(0.75, "程序已在该文件夹，跳过复制")
        say("程序已经在目标文件夹里了，跳过复制（等于原地登记一次）。")
    else:
        need = src_size - (os.path.getsize(dest_exe) if os.path.isfile(dest_exe) else 0)
        free = free_space(dest_dir)
        if free is not None and need > free:
            raise InstallError(
                "磁盘空间不足：还需要 %s，该磁盘只剩 %s。" % (human_size(need), human_size(free)),
                "请清理磁盘或换一个文件夹。",
            )
        existed = os.path.isfile(dest_exe)
        try:
            _copy_with_progress(src_exe, dest_exe, step, 0.12, 0.78)
        except PermissionError:
            raise InstallError(
                "这个文件正在被占用，无法覆盖：%s" % dest_exe,
                "请先关掉正在运行的「多AI辩论」（窗口和托盘图标），再点「开始安装」。",
            )
        except Exception as exc:
            raise InstallError(
                "复制失败：写不进 %s" % dest_exe,
                "可能没有写入权限、磁盘满了，或文件被占用。换个文件夹或关掉程序后重试。（%s）" % exc,
            )
        result["copied"] = True
        try:
            shutil.copystat(src_exe, dest_exe)
        except Exception:
            pass
        say(("已覆盖旧版本：%s" if existed else "已复制到：%s") % dest_exe)

    if desktop or startmenu:
        step(0.82, "创建快捷方式…")
        try:
            ok2, out = runner(dest_exe, bool(desktop), bool(startmenu))
        except Exception as exc:
            ok2, out = False, str(exc)
        if out:
            for line in out.splitlines():
                if line.strip():
                    say("  " + line.strip())
        if ok2:
            result["shortcuts"]["desktop"] = bool(desktop)
            result["shortcuts"]["startmenu"] = bool(startmenu)
            names = []
            if desktop:
                names.append("桌面")
            if startmenu:
                names.append("开始菜单")
            say("已创建快捷方式：%s（多AI辩论）" % " + ".join(names))
        else:
            result["shortcuts"]["desktop"] = False
            result["shortcuts"]["startmenu"] = False
            warn = "快捷方式没建成，但程序本体已经装好了，可以直接双击 %s 打开。" % dest_exe
            result["warnings"].append(warn)
            say("警告：" + warn)
    else:
        say("已按选择跳过快捷方式。")

    # 卸载登记：写 HKCU 的 Uninstall 键，控制面板/360 软件管家据此显示「多AI辩论」并调 --uninstall
    if registry_runner is None:
        registry_runner = default_registry_runner if os.name == "nt" else None
    if registry_runner is None:
        result["registry"] = {"skipped": True, "ok": False, "msg": "当前系统不写注册表"}
        say("非 Windows 环境：跳过卸载登记（Windows 上会写入控制面板/360 软件管家可见的卸载项）")
    else:
        step(0.94, "登记卸载信息…")
        try:
            ok3, out3 = registry_runner(dest_exe, dest_dir, APP_VERSION, src_size // 1024, APP_REPO)
        except Exception as exc:
            ok3, out3 = False, str(exc)
        if out3:
            for line in str(out3).splitlines():
                if line.strip():
                    say("  " + line.strip())
        if ok3:
            result["registry"] = {"skipped": False, "ok": True, "msg": out3 or ""}
            say("已登记卸载信息：控制面板「程序和功能」与 360 软件管家都能卸载它")
        else:
            result["registry"] = {"skipped": False, "ok": False, "msg": out3 or ""}
            warn = "卸载登记没写成（不影响使用，但控制面板/360 里可能看不到卸载项）。"
            result["warnings"].append(warn)
            say("警告：" + warn)

    step(1.0, "完成")
    return result


def launch_app(exe_path):
    if os.name == "nt":
        os.startfile(exe_path)  # noqa: B606 - Windows 上最干净的方式
    else:
        subprocess.Popen([exe_path], cwd=os.path.dirname(exe_path))


def open_folder(path):
    if os.name == "nt":
        os.startfile(path)  # noqa: B606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


# ---------------------------------------------------------------- 命令行模式


def run_cli(src_exe, default_dir=DEFAULT_DIR, initial_dir=None, desktop=True, startmenu=True, silent=False,
            shortcut_runner=None, registry_runner=None):
    """无界面安装：--silent 全自动；否则在控制台问答。"""
    dest = initial_dir
    if not silent:
        print("")
        print("===== %s 安装 =====" % APP_NAME)
        print("程序：%s" % src_exe)
        print("直接回车 = 装到默认文件夹：%s" % default_dir)
        try:
            typed = input("安装文件夹（可留空）: ")
        except EOFError:
            typed = ""
        dest = typed.strip() or dest or default_dir
    dest = normalize_dir(dest) or normalize_dir(default_dir) or DEFAULT_DIR

    def progress(frac, text):
        if not silent:
            sys.stdout.write("\r  [%3d%%] %-40s" % (int(frac * 100), text[:40]))
            sys.stdout.flush()

    try:
        res = install(
            src_exe,
            dest,
            desktop=desktop,
            startmenu=startmenu,
            progress=progress,
            log=None if silent else (lambda line: sys.stdout.write("\n  " + line + "\n")),
            shortcut_runner=shortcut_runner,
            registry_runner=registry_runner,
        )
    except InstallError as exc:
        sys.stdout.write("\n")
        print("[ERROR] %s" % exc.message)
        if exc.hint:
            print("        %s" % exc.hint.replace("\n", "\n        "))
        return 1
    except Exception as exc:
        sys.stdout.write("\n")
        print("[ERROR] 安装失败：%s" % exc)
        return 1
    sys.stdout.write("\n")
    print("[DONE] 已安装到：%s" % res["dest_exe"])
    for warn in res["warnings"]:
        print("[WARN] %s" % warn)
    if not silent:
        print("可以从桌面 / 开始菜单的「%s」快捷方式打开。" % APP_NAME)
    return 0


# ---------------------------------------------------------------- 核心自检


def run_selftest(verbose=True):
    """不弹窗，跑一遍核心逻辑（真实读写临时目录，用假 exe）。"""
    problems = []
    # 自检绝不能碰真实桌面/开始菜单快捷方式和 HKCU 卸载登记；
    # 所有会走到这些副作用的调用都必须显式注入不会落盘的 runner。
    def stub_shortcuts(*args, **kwargs):
        return True, ""

    def stub_registry(*args, **kwargs):
        return True, ""

    def check(name, cond, detail=""):
        if verbose:
            print(("  PASS  " if cond else "  FAIL  ") + name + ((" :: " + detail) if detail and not cond else ""))
        if not cond:
            problems.append(name)

    tmp = tempfile.mkdtemp(prefix="debate_inst_selftest_")
    try:
        src = os.path.join(tmp, "dist", EXE_NAME)
        os.makedirs(os.path.dirname(src))
        payload = b"MZ" + os.urandom(1024 * 300)  # 300KB 假 exe
        with open(src, "wb") as fh:
            fh.write(payload)

        # 路径规范化
        check("normalize_dir 去空白与引号", normalize_dir('  "a b/c"  ').endswith(os.path.join("a b", "c").replace("/", os.sep)))
        check("normalize_dir 展开 ~", normalize_dir("~").startswith(os.path.expanduser("~")))
        check("normalize_dir 空输入", normalize_dir("   ") == "")
        check("normalize_dir 去引号后一致", normalize_dir('"%s"' % tmp) == os.path.abspath(tmp))

        # 校验
        ok, _ = validate_install_dir(os.path.join(tmp, "a", "b"))
        check("validate 接受不存在的可建目录", ok)
        ok, msg = validate_install_dir(os.path.join(tmp, "bad?dir"))
        check("validate 拒绝非法字符", (not ok) and "?" in msg)
        with open(os.path.join(tmp, "afile"), "wb") as fh:
            fh.write(b"x")
        ok, _ = validate_install_dir(os.path.join(tmp, "afile"))
        check("validate 拒绝「已存在的文件」", not ok)
        ok, _ = validate_install_dir("")
        check("validate 拒绝空路径", not ok)

        # 正常安装 + 进度单调
        calls = []
        dest = os.path.join(tmp, "installed")
        res = install(
            src,
            dest,
            desktop=True,
            startmenu=True,
            progress=lambda f, s: calls.append((f, s)),
            log=lambda l: None,
            shortcut_runner=lambda exe, d, s: (calls.append(("sc", (exe, d, s))), (True, "stub ok"))[1],
            registry_runner=stub_registry,
        )
        check("安装后 exe 存在", os.path.isfile(os.path.join(dest, EXE_NAME)))
        with open(os.path.join(dest, EXE_NAME), "rb") as fh:
            check("复制内容逐字节一致", fh.read() == payload)
        check("没有残留 .installing 临时文件", not os.path.exists(os.path.join(dest, EXE_NAME + ".installing")))
        fracs = [c[0] for c in calls if isinstance(c[0], float)]
        check("进度非递减", all(fracs[i] <= fracs[i + 1] + 1e-9 for i in range(len(fracs) - 1)))
        check("进度到 1.0", bool(fracs) and abs(fracs[-1] - 1.0) < 1e-9)
        check("拷贝走了分块进度", len(fracs) >= 3, "n=%d" % len(fracs))
        check("快捷方式 runner 收到正确目标", any(c[0] == "sc" and c[1][0].endswith(EXE_NAME) and c[1][1:] == (True, True) for c in calls if isinstance(c[0], str)))
        check("结果标记已复制", res["copied"] is True)
        check("无警告", res["warnings"] == [])

        # 卸载登记：参数正确、失败只警告、未注入时按平台决定是否跳过
        seen_reg = {}

        def fake_registry(exe, d, ver, kb, repo):
            seen_reg.update(exe=exe, d=d, ver=ver, kb=kb, repo=repo)
            return True, "已登记卸载信息"

        res_reg = install(src, dest, desktop=False, startmenu=False, registry_runner=fake_registry)
        check("登记 runner 收到版本与仓库",
              seen_reg.get("ver") == APP_VERSION and seen_reg.get("repo") == APP_REPO
              and seen_reg.get("exe", "").endswith(EXE_NAME) and seen_reg.get("kb") == 300, seen_reg)
        check("登记成功写进结果", res_reg["registry"] == {"skipped": False, "ok": True, "msg": "已登记卸载信息"}, res_reg["registry"])

        res_reg_fail = install(src, dest, desktop=False, startmenu=False,
                               registry_runner=lambda e, d, v, k, r: (False, "powershell 找不到"))
        check("登记失败降级为警告", res_reg_fail["registry"]["ok"] is False and len(res_reg_fail["warnings"]) == 1)

        # 源=目标 时跳过复制，不报错
        res2 = install(src, os.path.dirname(src), desktop=False, startmenu=False,
                       shortcut_runner=stub_shortcuts, registry_runner=stub_registry)
        check("源=目标 跳过复制", res2["same"] is True and res2["copied"] is False)

        # 快捷方式失败只给警告，不抛异常
        res3 = install(src, dest, shortcut_runner=lambda e, d, s: (False, "boom"),
                       registry_runner=stub_registry)
        check("快捷方式失败降级为警告", len(res3["warnings"]) == 1 and res3["copied"] is True)
        check("快捷方式失败时不误标成功", res3["shortcuts"]["desktop"] is False)

        # 只勾开始菜单时 runner 参数正确
        seen = {}
        install(src, dest, desktop=False, startmenu=True,
                shortcut_runner=lambda e, d, s: (seen.update(d=d, s=s), (True, ""))[1],
                registry_runner=stub_registry)
        check("选项透传给 runner", seen == {"d": False, "s": True})

        # 缺程序源
        try:
            install(os.path.join(tmp, "nope.exe"), dest)
            check("缺源程序应报错", False)
        except InstallError as exc:
            check("缺源程序应报错", "找不到" in exc.message)

        # 非法目标目录
        try:
            install(src, os.path.join(tmp, "afile"))
            check("目标是文件时应报错", False)
        except InstallError:
            check("目标是文件时应报错", True)

        # CLI 逻辑（静默安装）
        rc = run_cli(src, initial_dir=os.path.join(tmp, "cli_dest"), silent=True,
                     shortcut_runner=stub_shortcuts, registry_runner=stub_registry)
        check("run_cli 静默安装成功", rc == 0 and os.path.isfile(os.path.join(tmp, "cli_dest", EXE_NAME)))
        rc2 = run_cli(os.path.join(tmp, "nope.exe"), initial_dir=os.path.join(tmp, "cli_dest"), silent=True)
        check("run_cli 缺程序返回 1", rc2 == 1)

        # 磁盘空间函数
        check("free_space 返回正数", (free_space(tmp) or 0) > 0)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if problems:
        print("SELFTEST FAILED: %d 项 -> %s" % (len(problems), problems))
        return 1
    if verbose:
        print("SELFTEST OK")
    return 0


# ---------------------------------------------------------------- 图形界面


def _pick_font(root):
    try:
        fams = set(tkfont.families(root))
    except Exception:
        fams = set()
    for name in (
        "Microsoft YaHei UI",
        "微软雅黑",
        "Microsoft YaHei",
        "PingFang SC",
        "Noto Sans CJK SC",
        "Noto Serif CJK SC",
        "WenQuanYi Zen Hei",
        "DejaVu Sans",
    ):
        if name in fams:
            return name
    try:
        return tkfont.nametofont("TkDefaultFont").actual("family")
    except Exception:
        return "TkDefaultFont"


def _pick_mono(root):
    try:
        fams = set(tkfont.families(root))
    except Exception:
        fams = set()
    for name in ("Consolas", "Cascadia Mono", "DejaVu Sans Mono", "Menlo", "Courier New"):
        if name in fams:
            return name
    return "TkFixedFont"


class InstallerApp(object):
    """三页向导：选文件夹 → 安装中 → 完成。"""

    W = 680
    H = 600
    HEAD = 92

    def __init__(
        self,
        root,
        src_exe,
        default_dir=DEFAULT_DIR,
        initial_dir=None,
        shortcut_runner=None,
        launcher=None,
        opener=None,
        on_close=None,
    ):
        self.root = root
        self.src_exe = src_exe
        self.default_dir = default_dir
        self.shortcut_runner = shortcut_runner
        self.launcher = launcher or launch_app
        self.opener = opener or open_folder
        self.on_close = on_close
        self.busy = False
        self.result = None
        self.log_lines = []
        self.q = queue.Queue()
        self._after_id = None

        self.font = _pick_font(root)
        self.mono = _pick_mono(root)
        self._init_window()
        self._build_header()
        self._build_pages()
        self._show("dir")
        self._after_id = self.root.after(60, self._pump)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close_request)
        self.root.bind("<Escape>", lambda e: self._on_close_request())
        self.root.bind("<Return>", self._on_enter)

    # --- 窗口与头部 -------------------------------------------------

    def _init_window(self):
        r = self.root
        r.title("%s 安装" % APP_NAME)
        r.configure(bg=C_BG)
        r.resizable(False, False)
        sw = r.winfo_screenwidth()
        sh = r.winfo_screenheight()
        x = max(0, (sw - self.W) // 2)
        y = max(0, (sh - self.H) // 3)
        r.geometry("%dx%d+%d+%d" % (self.W, self.H, x, y))
        ico = os.path.join(HERE, "app.ico")
        if os.name == "nt" and os.path.isfile(ico):
            try:
                r.iconbitmap(default=ico)
            except Exception:
                pass
        if HAS_TK:
            try:
                style = ttk.Style(r)
                style.theme_use("clam")
                style.configure(
                    "Blue.Horizontal.TProgressbar",
                    troughcolor="#e8eef7",
                    background=C_BLUE,
                    bordercolor="#e8eef7",
                    lightcolor=C_BLUE,
                    darkcolor=C_BLUE,
                    thickness=10,
                )
            except Exception:
                pass

    def _build_header(self):
        w, h = self.W, self.HEAD
        c = tk.Canvas(self.root, width=w, height=h, highlightthickness=0, bd=0, bg=C_BLUE)
        c.pack(fill="x", side="top")
        # 自上而下渐变
        r1, g1, b1 = 0x00, 0x99, 0xFF
        r2, g2, b2 = 0x12, 0xB7, 0xF5
        for y in range(h):
            t = y / float(max(1, h - 1))
            color = "#%02x%02x%02x" % (
                int(r1 + (r2 - r1) * t),
                int(g1 + (g2 - g1) * t),
                int(b1 + (b2 - b1) * t),
            )
            c.create_line(0, y, w, y, fill=color)
        # 圆形 logo
        c.create_oval(24, h // 2 - 22, 68, h // 2 + 22, fill="#ffffff", outline="")
        c.create_text(46, h // 2, text="辩", fill=C_BLUE, font=(self.font, 19, "bold"))
        c.create_text(84, h // 2 - 13, text="%s 安装向导" % APP_NAME, anchor="w", fill="#ffffff", font=(self.font, 16, "bold"))
        self.head_sub_item = c.create_text(86, h // 2 + 14, text="", anchor="w", fill="#e6f6ff", font=(self.font, 9))
        c.create_text(
            w - 24, h // 2, text="v%s · 单文件程序" % APP_VERSION,
            anchor="e", fill="#d5f0ff", font=(self.font, 9),
        )
        self.header = c

    # --- 页面 -------------------------------------------------------

    def _build_pages(self):
        self.body = tk.Frame(self.root, bg=C_BG)
        self.body.pack(fill="both", expand=True)
        self.pages = {
            "dir": self._build_dir_page(),
            "install": self._build_install_page(),
            "done": self._build_done_page(),
        }
        for page in self.pages.values():
            page.place(relx=0, rely=0, relwidth=1, relheight=1)

    def _card(self, parent, pady=(14, 0)):
        wrap = tk.Frame(parent, bg=C_BG)
        wrap.pack(fill="x", padx=22, pady=pady)
        card = tk.Frame(wrap, bg=C_PANEL, highlightbackground=C_LINE, highlightthickness=1)
        card.pack(fill="x")
        inner = tk.Frame(card, bg=C_PANEL)
        inner.pack(fill="x", padx=18, pady=14)
        return inner

    def _label(self, parent, text, fg=C_TEXT, size=10, weight="normal", wrap=0, bg=C_PANEL, **kw):
        lbl = tk.Label(
            parent,
            text=text,
            fg=fg,
            bg=bg,
            font=(self.font, size, weight),
            anchor="w",
            justify="left",
            wraplength=wrap,
            **kw
        )
        return lbl

    def _primary(self, parent, text, cmd):
        return tk.Button(
            parent,
            text=text,
            command=cmd,
            bg=C_BLUE,
            fg="#ffffff",
            activebackground=C_BLUE_D,
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            highlightthickness=0,
            padx=20,
            pady=9,
            font=(self.font, 10, "bold"),
            cursor="hand2",
        )

    def _ghost(self, parent, text, cmd, bg=C_PANEL):
        return tk.Button(
            parent,
            text=text,
            command=cmd,
            bg=bg,
            fg=C_TEXT,
            activebackground="#eef1f6",
            activeforeground=C_TEXT,
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground=C_LINE,
            highlightcolor=C_LINE,
            padx=18,
            pady=9,
            font=(self.font, 10),
            cursor="hand2",
        )

    # --- 第 1 页：选择文件夹 ----------------------------------------

    def _build_dir_page(self):
        page = tk.Frame(self.body, bg=C_BG)

        # 先把底部按钮条钉在窗口底边，中间内容再占剩余空间：
        # 这样错误提示变长时只会挤压自己，不会把按钮顶出窗口。
        bar = tk.Frame(page, bg=C_BG)
        bar.pack(side="bottom", fill="x", padx=22, pady=(0, 18))
        tk.Label(
            bar,
            text="只复制 1 个 exe；配置与会话数据放在 %APPDATA%\\MultiAIDebate，重装不丢。",
            fg=C_MUTED,
            bg=C_BG,
            font=(self.font, 8),
        ).pack(side="left")
        self.btn_install = self._primary(bar, "开始安装", self._start_install)
        self.btn_install.pack(side="right")
        self.btn_cancel = self._ghost(bar, "取消", self._on_close_request, bg=C_BG)
        self.btn_cancel.pack(side="right", padx=(0, 8))

        content = tk.Frame(page, bg=C_BG)
        content.pack(side="top", fill="both", expand=True)

        inner = self._card(content, pady=(16, 0))
        self._label(inner, "安装到哪个文件夹？", size=11, weight="bold").pack(anchor="w")

        row = tk.Frame(inner, bg=C_PANEL)
        row.pack(fill="x", pady=(10, 0))
        self.dest_var = tk.StringVar(master=self.root, value="")
        self.entry = tk.Entry(
            row,
            textvariable=self.dest_var,
            font=(self.font, 10),
            bg="#fbfcfe",
            fg=C_TEXT,
            relief="flat",
            highlightthickness=1,
            highlightbackground=C_LINE,
            highlightcolor=C_BLUE,
            insertbackground=C_TEXT,
        )
        self.entry.pack(side="left", fill="x", expand=True, ipady=7)
        self.btn_browse = self._ghost(row, "浏览…", self._browse)
        self.btn_browse.pack(side="left", padx=(8, 0))

        self.default_hint = tk.StringVar(master=self.root, value="")
        tk.Label(
            inner,
            textvariable=self.default_hint,
            fg=C_MUTED,
            bg=C_PANEL,
            font=(self.font, 9),
            anchor="w",
            justify="left",
            wraplength=self.W - 110,
        ).pack(anchor="w", pady=(8, 0))
        self._label(
            inner,
            "默认就是 build_windows.bat 所在的文件夹；想换位置可以直接改上面的路径。",
            fg=C_MUTED,
            size=9,
            wrap=self.W - 110,
            bg=C_PANEL,
        ).pack(anchor="w", pady=(2, 0))

        info = tk.Frame(inner, bg="#f7f9fc")
        info.pack(fill="x", pady=(10, 0), ipady=7)
        self.src_var = tk.StringVar(master=self.root, value="")
        self.space_var = tk.StringVar(master=self.root, value="")
        tk.Label(
            info,
            textvariable=self.src_var,
            bg="#f7f9fc",
            fg=C_SUB,
            font=(self.font, 9),
            anchor="w",
            justify="left",
            wraplength=self.W - 120,
        ).pack(fill="x", padx=10)
        tk.Label(info, textvariable=self.space_var, bg="#f7f9fc", fg=C_SUB, font=(self.font, 9), anchor="w").pack(
            fill="x", padx=10, pady=(3, 0)
        )

        # 选项
        opt = self._card(content, pady=(10, 0))
        self._label(opt, "安装时顺便做这些事", fg=C_SUB, size=9).pack(anchor="w", pady=(0, 4))
        self.desktop_var = tk.BooleanVar(master=self.root, value=True)
        self.startmenu_var = tk.BooleanVar(master=self.root, value=True)
        for var, text in (
            (self.desktop_var, "在桌面创建「%s」快捷方式" % APP_NAME),
            (self.startmenu_var, "在开始菜单创建「%s」快捷方式" % APP_NAME),
        ):
            cb = tk.Checkbutton(
                opt,
                text=text,
                variable=var,
                bg=C_PANEL,
                fg=C_TEXT,
                activebackground=C_PANEL,
                activeforeground=C_TEXT,
                selectcolor="#ffffff",
                highlightthickness=0,
                bd=0,
                font=(self.font, 10),
                anchor="w",
                cursor="hand2",
            )
            cb.pack(anchor="w", pady=1)

        self.err_var = tk.StringVar(master=self.root, value="")
        self.err_label = tk.Label(
            content,
            textvariable=self.err_var,
            fg=C_RED,
            bg=C_BG,
            font=(self.font, 9),
            anchor="w",
            justify="left",
            wraplength=self.W - 96,
        )
        self.err_label.pack(anchor="w", padx=22, pady=(8, 0))
        return page

    # --- 第 2 页：安装中 --------------------------------------------

    def _build_install_page(self):
        page = tk.Frame(self.body, bg=C_BG)
        inner = self._card(page, pady=(18, 0))
        self.stage_var = tk.StringVar(master=self.root, value="正在安装…")
        tk.Label(inner, textvariable=self.stage_var, bg=C_PANEL, fg=C_TEXT, font=(self.font, 11, "bold"), anchor="w").pack(
            anchor="w"
        )
        self.bar = ttk.Progressbar(
            inner,
            style="Blue.Horizontal.TProgressbar",
            mode="determinate",
            maximum=100,
            length=self.W - 100,
        )
        self.bar.pack(fill="x", pady=(12, 0))
        self.step_var = tk.StringVar(master=self.root, value="准备中…")
        tk.Label(inner, textvariable=self.step_var, bg=C_PANEL, fg=C_SUB, font=(self.font, 9), anchor="w").pack(
            anchor="w", pady=(8, 0)
        )

        logwrap = tk.Frame(page, bg=C_BG)
        logwrap.pack(fill="both", expand=True, padx=22, pady=(12, 0))
        self.log_text = tk.Text(
            logwrap,
            height=8,
            bg="#fbfcfe",
            fg=C_SUB,
            relief="flat",
            highlightthickness=1,
            highlightbackground=C_LINE,
            font=(self.mono, 9),
            wrap="word",
            bd=0,
            padx=10,
            pady=8,
        )
        self.log_text.pack(side="left", fill="both", expand=True)
        self.log_text.configure(state="disabled")
        sb = tk.Scrollbar(logwrap, command=self.log_text.yview)
        sb.pack(side="right", fill="y")
        self.log_text.configure(yscrollcommand=sb.set)

        tk.Label(
            page,
            text="安装完成后这个窗口会自动翻到结果页。",
            fg=C_MUTED,
            bg=C_BG,
            font=(self.font, 8),
        ).pack(anchor="w", padx=22, pady=(10, 18), side="bottom")
        return page

    # --- 第 3 页：完成 ----------------------------------------------

    def _build_done_page(self):
        page = tk.Frame(self.body, bg=C_BG)
        top = tk.Frame(page, bg=C_BG)
        top.pack(fill="x", pady=(20, 0))

        self.done_canvas = tk.Canvas(top, width=74, height=74, bg=C_BG, highlightthickness=0, bd=0)
        self.done_canvas.pack()
        self.done_canvas.create_oval(6, 6, 68, 68, fill=C_GREEN, outline="")
        self.done_canvas.create_line(24, 39, 34, 49, 52, 28, fill="#ffffff", width=5, capstyle="round", joinstyle="round")

        tk.Label(top, text="安装完成", bg=C_BG, fg=C_TEXT, font=(self.font, 15, "bold")).pack(pady=(10, 0))
        self.done_path = tk.StringVar(master=self.root, value="")
        tk.Label(
            top,
            textvariable=self.done_path,
            bg=C_BG,
            fg=C_SUB,
            font=(self.font, 10),
            wraplength=self.W - 90,
            justify="center",
        ).pack(pady=(6, 0))
        self.done_warn = tk.StringVar(master=self.root, value="")
        self.done_warn_lbl = tk.Label(
            top,
            textvariable=self.done_warn,
            bg=C_BG,
            fg=C_AMBER,
            font=(self.font, 9),
            wraplength=self.W - 90,
            justify="center",
        )
        self.done_warn_lbl.pack(pady=(8, 0))

        tip = self._card(page, pady=(14, 0))
        self._label(tip, "接下来", fg=C_SUB, size=9).pack(anchor="w", pady=(0, 6))
        for line in (
            "· 从桌面或开始菜单的「%s」图标打开程序；" % APP_NAME,
            "· 你的角色配置、历史会话和用量记录存在 %APPDATA%\\MultiAIDebate，重装或升级都不会丢；",
            "· 想卸载：在「设置 → 应用」「控制面板 → 程序和功能」或 360 软件管家里卸载「%s」，" % APP_NAME,
            "  卸载时会自动删掉程序、快捷方式和卸载登记；配置与历史默认保留。",
        ):
            self._label(tip, line, fg=C_SUB, size=9, wrap=self.W - 110).pack(anchor="w", pady=1)

        bar = tk.Frame(page, bg=C_BG)
        bar.pack(side="bottom", fill="x", padx=22, pady=(0, 18))
        self.btn_launch = self._primary(bar, "立即启动", self._launch)
        self.btn_launch.pack(side="right")
        self.btn_open = self._ghost(bar, "打开安装文件夹", self._open_dir, bg=C_BG)
        self.btn_open.pack(side="right", padx=(0, 8))
        self.btn_finish = self._ghost(bar, "完成", self._finish_close, bg=C_BG)
        self.btn_finish.pack(side="right", padx=(0, 8))
        return page

    # --- 页面切换与内容同步 -----------------------------------------

    def _show(self, name):
        self.page_name = name
        self.pages[name].tkraise()
        self.header.itemconfigure(
            self.head_sub_item,
            text={
                "dir": "第 1 步 / 共 2 步 · 选择安装位置",
                "install": "第 2 步 / 共 2 步 · 正在复制程序",
                "done": "安装已完成",
            }.get(name, ""),
        )

    def prefill(self, path):
        self.dest_var.set(path)
        self._refresh_info()

    def _refresh_info(self):
        self.default_hint.set("默认文件夹：%s" % self.default_dir)
        try:
            size = os.path.getsize(self.src_exe)
        except Exception:
            size = 0
        self.src_var.set("安装包：%s（%s）" % (self.src_exe, human_size(size) if size else "未找到"))
        dest = normalize_dir(self.dest_var.get()) or self.default_dir
        free = free_space(dest)
        if free is None:
            self.space_var.set("目标磁盘剩余空间：—")
        else:
            self.space_var.set("目标磁盘剩余空间：%s　需要：%s" % (human_size(free), human_size(size) if size else "—"))

    def _browse(self):
        cur = normalize_dir(self.dest_var.get()) or self.default_dir
        start = cur if os.path.isdir(cur) else os.path.dirname(cur) or self.default_dir
        picked = filedialog.askdirectory(parent=self.root, title="选择安装文件夹", initialdir=start, mustexist=False)
        if picked:
            self.dest_var.set(os.path.abspath(picked))
            self.err_var.set("")
            self._refresh_info()

    def _on_enter(self, event=None):
        if self.page_name == "dir" and not self.busy:
            self._start_install()

    # --- 安装流程 ---------------------------------------------------

    def _start_install(self):
        if self.busy:
            return
        dest = normalize_dir(self.dest_var.get()) or self.default_dir
        ok, msg = validate_install_dir(dest)
        if not ok:
            self.err_var.set(msg)
            return
        self.err_var.set("")
        self.busy = True
        self.log_lines = []
        self.result = None
        self.bar["value"] = 0
        self.step_var.set("准备中…")
        self.stage_var.set("正在安装…")
        self._clear_log()
        self._show("install")
        args = (dest, bool(self.desktop_var.get()), bool(self.startmenu_var.get()))
        t = threading.Thread(target=self._worker, args=args)
        t.daemon = True
        t.start()

    def _worker(self, dest, desktop, startmenu):
        try:
            res = install(
                self.src_exe,
                dest,
                desktop=desktop,
                startmenu=startmenu,
                progress=lambda f, s: self.q.put(("progress", f, s)),
                log=lambda line: self.q.put(("log", line)),
                shortcut_runner=self.shortcut_runner,
            )
            self.q.put(("done", res))
        except InstallError as exc:
            self.q.put(("error", exc.message, exc.hint))
        except Exception as exc:  # 兜底：不让界面卡在「正在安装」
            self.q.put(("error", "安装失败：%s" % exc, traceback.format_exc()))

    def _pump(self):
        try:
            while True:
                item = self.q.get_nowait()
                kind = item[0]
                if kind == "progress":
                    self.bar["value"] = max(0.0, min(100.0, item[1] * 100.0))
                    self.step_var.set(item[2])
                elif kind == "log":
                    self._append_log(item[1])
                elif kind == "done":
                    self._finish(item[1])
                elif kind == "error":
                    self._fail(item[1], item[2] if len(item) > 2 else "")
        except queue.Empty:
            pass
        try:
            self._after_id = self.root.after(50, self._pump)
        except Exception:
            pass

    def _clear_log(self):
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _append_log(self, line):
        self.log_lines.append(line)
        try:
            self.log_text.configure(state="normal")
            self.log_text.insert("end", line + "\n")
            self.log_text.see("end")
            self.log_text.configure(state="disabled")
        except Exception:
            pass

    def _finish(self, res):
        self.busy = False
        self.result = res
        self.bar["value"] = 100
        self.stage_var.set("安装完成")
        self.step_var.set("已安装到：%s" % res["dest_exe"])
        self.done_path.set("已安装到：%s" % res["dest_exe"])
        self.done_warn.set("\n".join(res["warnings"]))
        self._show("done")
        try:
            self.btn_launch.focus_set()
        except Exception:
            pass

    def _fail(self, message, hint):
        self.busy = False
        self.text = message
        self._show("dir")
        text = message
        if hint and hint.strip() and hint.strip() != message:
            text = message + "\n" + hint.strip()
        if len(text) > 190:
            text = text[:188] + "…"
        self.err_var.set(text)
        try:
            self.btn_install.focus_set()
        except Exception:
            pass

    # --- 完成页按钮 -------------------------------------------------

    def _launch(self):
        if not self.result:
            return
        try:
            self.launcher(self.result["dest_exe"])
            self._finish_close()
        except Exception as exc:
            self.done_warn.set("启动失败：%s\n可以直接双击 %s 打开。" % (exc, self.result["dest_exe"]))

    def _open_dir(self):
        if not self.result:
            return
        try:
            self.opener(self.result["dest_dir"])
        except Exception as exc:
            self.done_warn.set("打开文件夹失败：%s" % exc)

    def _on_close_request(self):
        if self.busy:
            self.step_var.set("正在复制程序，请稍等几秒…")
            try:
                self.root.bell()
            except Exception:
                pass
            return
        self._finish_close()

    def _finish_close(self):
        # 先撤掉还在排队的轮询回调，否则窗口销毁后 Tk 会往控制台打印
        # 「invalid command name ..._pump」
        try:
            if self._after_id:
                self.root.after_cancel(self._after_id)
            self._after_id = None
        except Exception:
            pass
        if self.on_close:
            self.on_close()
        else:
            try:
                self.root.destroy()
            except Exception:
                pass


def run_gui(src_exe, default_dir=DEFAULT_DIR, initial_dir=None, shortcut_runner=None, launcher=None, opener=None, auto_install=False):
    """打开图形界面，返回退出码。

    这里特意不调用 SetProcessDpiAwareness：tkinter 的字体按点算会自动放大，但窗口尺寸
    与像素边距不会，开了反而在 125%/150% 缩放下把文字挤出按钮。交给系统整体缩放更稳。
    """
    root = tk.Tk()
    app = InstallerApp(
        root,
        src_exe,
        default_dir=default_dir,
        initial_dir=initial_dir,
        shortcut_runner=shortcut_runner,
        launcher=launcher,
        opener=opener,
    )
    app.prefill(initial_dir or default_dir)
    if auto_install:
        root.after(200, app._start_install)
    root.mainloop()
    if app.result is not None:
        return 0
    # 没装成又没报过错 = 用户自己关掉了窗口
    return 1 if getattr(app, "text", "") else 3


# ---------------------------------------------------------------- 入口


def main(argv=None):
    parser = argparse.ArgumentParser(description="%s 安装向导" % APP_NAME, add_help=True)
    parser.add_argument("--exe", default="", help="要安装的 MultiAIDebate.exe 路径（默认 dist/MultiAIDebate.exe）")
    parser.add_argument("--dir", default="", help="预填/直接使用的安装目录")
    parser.add_argument("--silent", action="store_true", help="不开窗口，直接安装")
    parser.add_argument("--cli", action="store_true", help="控制台问答模式")
    parser.add_argument("--selftest", action="store_true", help="自检核心逻辑，不弹窗")
    parser.add_argument("--no-desktop", action="store_true", help="不创建桌面快捷方式")
    parser.add_argument("--no-startmenu", action="store_true", help="不创建开始菜单快捷方式")
    parser.add_argument("--from-build", action="store_true", help="由 build_windows.bat 调用（兼容旧参数，无额外行为）")
    args, _unknown = parser.parse_known_args(argv)

    if args.selftest:
        return run_selftest()

    src_exe = os.path.abspath(args.exe) if args.exe else DEFAULT_SRC
    desktop = not args.no_desktop
    startmenu = not args.no_startmenu

    if not os.path.isfile(src_exe):
        msg = "找不到要安装的程序：%s" % src_exe
        tip = "请先双击 build\\windows\\build_windows.bat 完成打包，再运行安装。"
        if (args.cli or args.silent or not HAS_TK):
            print("[ERROR] " + msg)
            print("        " + tip)
        else:
            try:
                from tkinter import messagebox

                r = tk.Tk()
                r.withdraw()
                messagebox.showerror("%s 安装" % APP_NAME, msg + "\n\n" + tip, parent=r)
                r.destroy()
            except Exception:
                print("[ERROR] " + msg)
        return 2

    if args.silent or args.cli or not HAS_TK:
        return run_cli(src_exe, initial_dir=args.dir, desktop=desktop, startmenu=startmenu, silent=args.silent)

    return run_gui(src_exe, initial_dir=args.dir or "", auto_install=False)


if __name__ == "__main__":
    sys.exit(main())
