# -*- coding: utf-8 -*-
"""卸载：清掉程序本体、快捷方式、卸载登记；用户数据默认保留，只有显式要求才删。

为什么不能直接删自己：Windows 不允许删除正在运行的 exe。所以主程序收到 --uninstall
后只做两件事——确认，然后写一个临时 PowerShell 脚本并启动它，自己立刻退出；脚本负责
等进程退出、删 exe（带重试）、删快捷方式、删注册表项，最后可选弹一个完成提示。

注册表登记（build/windows/register_app.ps1 写入）就是控制面板「程序和功能」和
360 软件管家「软件卸载」列表认的那个键：HKCU\\Software\\Microsoft\\Windows\\
CurrentVersion\\Uninstall\\MultiAIDebate。里面 UninstallString 指向 `MultiAIDebate.exe --uninstall`，
QuietUninstallString 指向 `--uninstall --silent`，所以软件管家点「卸载」就能走这里。
"""

import os
import subprocess
import sys
import tempfile

APP_NAME = "多AI辩论"
APP_ID = "MultiAIDebate"
SHORTCUT_NAME = "多AI辩论.lnk"
UNINSTALL_SUBKEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\MultiAIDebate"
APP_SUBKEY = r"Software\MultiAIDebate"


def _q(path):
    return str(path).replace("'", "''")


def build_ps1(exe_path, install_dir, data_path, pid, purge_data=False, silent=False):
    """生成卸载用的 PowerShell 脚本（路径按字面量内嵌，单引号转义）。"""
    lines = [
        "# 多AI辩论 卸载脚本：由 MultiAIDebate.exe --uninstall 生成，等主程序退出后执行",
        "$ErrorActionPreference = 'SilentlyContinue'",
        "$exe = '%s'" % _q(exe_path),
        "$dir = '%s'" % _q(install_dir),
        "$data = '%s'" % _q(data_path),
        "$old = %d" % int(pid),
        "$purge = $%s" % ("true" if purge_data else "false"),
        "$silent = $%s" % ("true" if silent else "false"),
        "",
        "# 1) 等主程序退出（运行中的 exe 删不掉）",
        "for ($i = 0; $i -lt 60; $i++) {",
        "    if (-not (Get-Process -Id $old -ErrorAction SilentlyContinue)) { break }",
        "    Start-Sleep -Milliseconds 500",
        "}",
        "",
        "# 2) 删程序本体（被占用时重试）",
        "for ($i = 0; $i -lt 20; $i++) {",
        "    if (-not (Test-Path -LiteralPath $exe)) { break }",
        "    Remove-Item -LiteralPath $exe -Force",
        "    Start-Sleep -Milliseconds 500",
        "}",
        "",
        "# 2b) 没删掉就别继续删登记/冒充成功",
        "if (Test-Path -LiteralPath $exe) {",
        "    $err = '卸载未完成：程序文件仍被占用或没有删除权限（' + $exe + '）。请先关闭正在运行的多AI辩论再重试。'",
        "    Add-Content -LiteralPath (Join-Path $env:TEMP 'MultiAIDebate-uninstall-failed.txt') -Value $err -Encoding UTF8",
        "    if (-not $silent) {",
        "        Add-Type -AssemblyName System.Windows.Forms",
        "        [System.Windows.Forms.MessageBox]::Show($err, '多AI辩论 卸载失败', 'OK', 'Error') | Out-Null",
        "    }",
        "    exit 1",
        "}",
        "",
        "# 3) 删桌面与开始菜单的快捷方式",
        "$desktop = [Environment]::GetFolderPath('Desktop')",
        "$programs = [Environment]::GetFolderPath('Programs')",
        "foreach ($n in @('%s')) {" % _q(SHORTCUT_NAME),
        "    Remove-Item -LiteralPath (Join-Path $desktop $n) -Force",
        "    Remove-Item -LiteralPath (Join-Path $programs $n) -Force",
        "}",
        "",
        "# 4) 删注册表登记（控制面板「程序和功能」/ 360 软件管家里的卸载项）",
        "Remove-Item -Path 'HKCU:\\%s' -Recurse -Force" % UNINSTALL_SUBKEY,
        "Remove-Item -Path 'HKCU:\\%s' -Recurse -Force" % APP_SUBKEY,
        "",
        "# 5) 顺手清掉升级留下的临时包",
        "Remove-Item -LiteralPath (Join-Path $env:TEMP 'MultiAIDebate-update') -Recurse -Force",
        "",
        "# 6) 安装目录只在为空时才删（默认装在 build\\windows，里面还有源码时绝不能碰）",
        "if ((Test-Path -LiteralPath $dir) -and -not (Get-ChildItem -LiteralPath $dir -Force | Select-Object -First 1)) {",
        "    Remove-Item -LiteralPath $dir -Force",
        "}",
        "",
        "# 7) 用户数据默认保留，只有明确要求才删",
        "if ($purge) {",
        "    Remove-Item -LiteralPath $data -Recurse -Force",
        "}",
        "",
        "# 8) 告知结果（静默卸载不打扰）",
        "if (-not $silent) {",
        "    Add-Type -AssemblyName System.Windows.Forms",
        "    $msg = '「%s」已卸载。'" % APP_NAME,
        "    if ($purge) {",
        "        $msg = $msg + \"`n配置、历史会话与用量记录也已删除。\"",
        "    } else {",
        "        $msg = $msg + \"`n配置与历史会话仍保留在：`n\" + $data",
        "    }",
        "    [System.Windows.Forms.MessageBox]::Show($msg, '%s', 'OK', 'Information') | Out-Null" % APP_NAME,
        "}",
        "",
        "# 9) 删掉自己这个临时脚本",
        "Remove-Item -LiteralPath $PSCommandPath -Force",
        "",
    ]
    return "\r\n".join(lines)


def schedule(exe_path=None, install_dir=None, data_path=None, purge_data=False, silent=False, pid=None, spawn=None):
    """写临时脚本并启动它，交给它在本进程退出后收尾。返回 (ok, 提示)。"""
    if sys.platform != "win32":
        return False, "自卸载只在 Windows 安装版里可用"
    exe_path = exe_path or sys.executable
    if not exe_path:
        return False, "找不到程序本体路径"
    exe_path = os.path.abspath(exe_path)
    install_dir = install_dir or os.path.dirname(exe_path)
    if data_path is None:
        from .store import data_dir

        data_path = str(data_dir())
    script = build_ps1(exe_path, install_dir, data_path, os.getpid() if pid is None else pid,
                       purge_data=purge_data, silent=silent)
    try:
        path = os.path.join(tempfile.gettempdir(), "MultiAIDebate-uninstall.ps1")
        with open(path, "w", encoding="utf-8-sig", newline="\r\n") as fh:
            fh.write(script)
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        runner = spawn or subprocess.Popen
        runner(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", path],
            creationflags=flags,
            close_fds=True,
        )
    except Exception as exc:
        return False, "启动卸载脚本失败：%s" % exc
    return True, ""


# ---------------------------------------------------------------- 交互


def _ask_windows(text, title):
    """弹一个 是/否/取消 的确认框，返回 "yes" / "no" / "cancel"。"""
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        MB_YESNOCANCEL = 0x03
        MB_ICONQUESTION = 0x20
        MB_SETFOREGROUND = 0x10000
        res = ctypes.windll.user32.MessageBoxW(0, text, title, MB_YESNOCANCEL | MB_ICONQUESTION | MB_SETFOREGROUND)
        if res == 6:
            return "yes"
        if res == 7:
            return "no"
        return "cancel"
    except Exception:
        return None


def _info_box(text, title, error=False):
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        flags = 0x10 if error else 0x40
        ctypes.windll.user32.MessageBoxW(0, text, title, flags | 0x10000)
        return True
    except Exception:
        return False


def build_confirm_text(data_path):
    return (
        "要从这台电脑卸载「%s」吗？\n\n"
        "将删除：程序本体、桌面与开始菜单的快捷方式、卸载登记信息。\n"
        "你的角色配置、历史会话和用量记录保存在：\n%s\n\n"
        "点「是」：连配置和历史一起删除\n"
        "点「否」：只卸载程序，保留数据\n"
        "点「取消」：不卸载"
    ) % (APP_NAME, data_path)


def run_cli(argv=None, confirm=None, write=None):
    """--uninstall 的入口。返回退出码（0 正常/取消，1 失败）。"""
    argv = list(sys.argv[1:] if argv is None else argv)
    silent = any(a.lower() in ("--silent", "-s", "/s") for a in argv)
    purge = "--purge-data" in argv
    out = write or (lambda s: print(s))
    from .store import data_dir

    data_path = os.environ.get("DEBATE_DATA_DIR") or str(data_dir())

    if not silent:
        if confirm is not None:
            choice = confirm(data_path)
        elif sys.platform == "win32":
            ans = _ask_windows(build_confirm_text(data_path), APP_NAME + " 卸载")
            choice = {"yes": "purge", "no": "keep", "cancel": "cancel"}.get(ans or "cancel", "cancel")
        else:
            out("要从这台电脑卸载「%s」吗？[y/N] " % APP_NAME)
            try:
                ans = input().strip().lower()
            except EOFError:
                ans = ""
            choice = "keep" if ans in ("y", "yes") else "cancel"
            if ans in ("y", "yes") and "--purge-data" in argv:
                choice = "purge"
        if choice == "cancel":
            out("已取消卸载，未做任何改动。")
            return 0
        # 三选确认框里已经明确承诺“否＝只卸程序、保留数据”；
        # 交互模式下必须以用户这次的选择为准，不能被命令行里的 --purge-data 覆盖。
        purge = (choice == "purge")

    ok, msg = schedule(purge_data=purge, silent=silent)
    if not ok:
        out("卸载失败：%s" % msg)
        if not silent:
            _info_box("卸载失败：%s" % msg, APP_NAME + " 卸载", error=True)
        return 1
    out("卸载程序已启动，程序文件将在几秒内删除。" + ("配置与历史记录保留。" if not purge else "配置与历史记录也会删除。"))
    return 0
