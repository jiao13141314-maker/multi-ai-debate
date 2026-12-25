# -*- mode: python ; coding: utf-8 -*-
# PyInstaller 打包配置：把 desktop.py + 后端 + 静态界面打成一个独立的 Windows 程序（单文件、无控制台）
import os

SPEC_DIR = SPECPATH
ROOT = os.path.abspath(os.path.join(SPEC_DIR, "..", ".."))

datas = [
    (os.path.join(ROOT, "app", "static"), os.path.join("app", "static")),
]

hiddenimports = [
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.loops.asyncio",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "anyio._backends._asyncio",
    "webview",
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
    "clr",
    "pythonnet",
    "clr_loader",
]

# pywebview 依赖 pythonnet/clr，用 collect_all 把它的数据文件与隐藏依赖一起收进来。
# 注意：collect_all 返回的 datas / binaries 是 (源, 目标) 二元组，必须作为 Analysis 的入参传入，
# 由 PyInstaller 统一转成内部三元组 TOC；若拿到后直接 a.datas += / a.binaries +=，
# PyInstaller 6.x 会在 EXE 阶段报 ValueError: not enough values to unpack (expected 3, got 2)。
extra_datas = []
extra_binaries = []
extra_hidden = []
try:
    from PyInstaller.utils.hooks import collect_all

    for _pkg in ("webview", "clr_loader", "pythonnet"):
        try:
            _d, _b, _h = collect_all(_pkg)
            extra_datas += list(_d)
            extra_binaries += list(_b)
            extra_hidden += list(_h)
        except Exception:
            pass
except Exception:
    pass

a = Analysis(
    [os.path.join(ROOT, "desktop.py")],
    pathex=[ROOT],
    binaries=extra_binaries,
    datas=datas + extra_datas,
    hiddenimports=hiddenimports + extra_hidden,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="MultiAIDebate",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=os.path.join(SPEC_DIR, "app.ico"),
)
