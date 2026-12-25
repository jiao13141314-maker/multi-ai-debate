#!/bin/bash
# Linux 下验证桌面壳（不需要 Windows）：虚拟显示器里跑 desktop.py 的真实窗口并截图
# 依赖：xvfb-run（或 Xvfb）、scrot、xdotool、pywebview + Qt(PyQt5/PyQtWebEngine) 或 GTK+WebKit2
set -e
cd "$(dirname "$0")/.."
export DEBATE_DATA_DIR=${DEBATE_DATA_DIR:-/tmp/debate_desktop}
rm -rf "$DEBATE_DATA_DIR"
OUT=${OUT:-tests/shots/desktop_window.png}

python3 desktop.py --selftest

python3 desktop.py > /tmp/desktop_run.log 2>&1 &
DPID=$!
sleep 10
WID=$(xdotool search --name "多AI辩论" | head -1 || true)
echo "window id: ${WID:-未找到}"
[ -n "$WID" ] || { tail -20 /tmp/desktop_run.log; kill $DPID 2>/dev/null; exit 1; }
scrot -o "$OUT"
kill $DPID 2>/dev/null || true
echo "截图: $OUT"
