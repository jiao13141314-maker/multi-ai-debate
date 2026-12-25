# -*- coding: utf-8 -*-
"""Playwright 启动小工具：优先用系统装好的 Chromium/Edge，不强制下载 Playwright 浏览器。"""
import os


def launch_browser(p):
    candidates = [
        os.environ.get("PW_CHROMIUM_EXE"),
        "/usr/bin/chromium",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for exe in candidates:
        if exe and os.path.exists(exe):
            return p.chromium.launch(executable_path=exe, args=["--no-sandbox"])
    return p.chromium.launch(args=["--no-sandbox"])
