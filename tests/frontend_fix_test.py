# -*- coding: utf-8 -*-
"""前端修复的浏览器回归测试（需已启动后端 8000 与 mock LLM 18081）。

覆盖：重绘不丢未保存 API Key、关外观弹窗立即保存、@ 按钮候选不被 blur 定时器关掉、
双击开始辩论只创建一场、关闭“关于”弹窗后下载轮询仍会继续并触发安装。

用法：TEST_BASE=http://127.0.0.1:8000 MOCK_BASE=http://127.0.0.1:18081/v1 python tests/frontend_fix_test.py
"""
import json
import os
import sys
import time

import requests
from playwright.sync_api import sync_playwright

from pw_util import launch_browser

BASE = os.environ.get("TEST_BASE", "http://127.0.0.1:8000")
MOCK = os.environ.get("MOCK_BASE", "http://127.0.0.1:18081/v1")
results = []


def check(name, cond, extra=""):
    results.append((name, bool(cond), extra))
    print(("PASS " if cond else "FAIL ") + name + ((" | " + str(extra)) if extra != "" else ""), flush=True)


def seed_roles():
    st = requests.get(BASE + "/api/state", timeout=10).json()
    out = []
    for i, r in enumerate(st.get("roles") or []):
        y = {k: r[k] for k in ("id", "name", "color", "kind") if k in r}
        y.update(base_url=MOCK, api_key="sk-good-%d" % i, model="mock-model",
                 price_in=0, price_out=0, channel="api")
        out.append(y)
    r = requests.post(BASE + "/api/roles", json={"roles": out}, timeout=10)
    assert r.status_code == 200, r.text
    requests.post(BASE + "/api/roles/check-all", timeout=60)


def page_ready(page):
    page.wait_for_function("document.querySelector('#btnAbout').textContent.trim() !== 'v—'", timeout=10000)
    page.wait_for_selector("#input")
    page.wait_for_timeout(300)
    if page.is_visible("#unfinishedMask"):
        page.click("#btnDiscardUnfinished")
        page.wait_for_timeout(100)


def test_fixes(page, errors):
    # 1) 输入未保存的 API Key 后点“添加角色”引起重绘，输入框值不能丢
    page.click("#btnConfig")
    page.wait_for_selector("#configList .role-card")
    key_sel = "#configList .role-card:first-child .f-key"
    page.fill(key_sel, "sk-pending-key-test-123")
    page.click("#btnAddRole")
    page.wait_for_timeout(120)
    check("重绘后未保存 API Key 还在", page.input_value(key_sel) == "sk-pending-key-test-123",
          page.input_value(key_sel))
    page.click("#btnCloseConfig")
    page.wait_for_timeout(100)

    # 2) 改完外观 220ms 内点关闭：仍然要保存
    old_theme = requests.get(BASE + "/api/state", timeout=10).json()["settings"].get("theme", "light")
    target = "dark" if old_theme != "dark" else "light"
    page.click("#btnAppear")
    page.wait_for_selector("#appearMask:not(.hidden)")
    page.evaluate("""(theme) => {
        document.querySelector('#themeSeg button[data-theme="' + theme + '"]').click();
        document.querySelector('#btnCloseAppear2').click();
    }""", target)
    time.sleep(0.9)
    got_theme = requests.get(BASE + "/api/state", timeout=10).json()["settings"].get("theme")
    check("关闭外观弹窗会立刻补发未保存的修改", got_theme == target, (old_theme, target, got_theme))
    requests.post(BASE + "/api/settings", json={"theme": old_theme}, timeout=10)
    page.reload()
    page_ready(page)

    # 3) 点 @ 按钮弹出的候选列表，不能在 120ms 后被 blur 定时器关掉
    page.click("#input")
    page.click("#btnAt")
    page.wait_for_timeout(320)
    shown = page.eval_on_selector("#atPopup", "el => !el.classList.contains('hidden')")
    check("@ 按钮弹出的候选列表能留下来", shown)
    page.keyboard.press("Escape")
    page.fill("#input", "")

    # 4) 双击“开始辩论”只创建一场（用同一个同步 click 连续触发两次）
    before = requests.get(BASE + "/api/state", timeout=10).json().get("sessions") or []
    before_ids = {x["id"] for x in before}
    page.click("#btnNewDebate")
    page.wait_for_selector("#newMask:not(.hidden)")
    page.fill("#newTopic", "双击只开一场")
    page.select_option("#newRounds", "1")
    page.evaluate("""() => {
        const b = document.querySelector('#btnStartDebate');
        b.click(); b.click();
    }""")
    page.wait_for_function("document.querySelector('#newMask').classList.contains('hidden')", timeout=10000)
    time.sleep(0.4)
    after = requests.get(BASE + "/api/state", timeout=10).json().get("sessions") or []
    new_sessions = [x for x in after if x["id"] not in before_ids]
    check("双击开始辩论只创建了一场", len(new_sessions) == 1, [x["id"] for x in new_sessions])
    for x in new_sessions:
        try:
            requests.post(BASE + "/api/sessions/%s/stop" % x["id"], timeout=15)
        except Exception:
            pass


def test_download_after_close(browser):
    """关闭“关于”弹窗后，下载轮询必须继续，done 后仍会 POST /apply。"""
    calls = {"progress": 0, "download": 0, "apply": 0}
    info = {
        "current": "1.4.3", "latest": "v9.9.9", "has_update": True, "error": "",
        "name": "多AI辩论 v9.9.9", "notes": "测试用更新", "published_at": "2026-01-01T12:00:00Z",
        "html_url": "https://example.invalid/releases/v9.9.9",
        "asset": {"name": "MultiAIDebate.exe", "size": 100, "url": "https://example.invalid/x.exe"},
        "repo": "foo/bar", "mirror": "", "auto": False, "source_ms": 0, "tried": [],
    }
    ctx = browser.new_context(viewport={"width": 1280, "height": 860})
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))

    def on_state(route):
        resp = route.fetch()
        data = resp.json()
        data["self_update"] = True
        route.fulfill(status=200, content_type="application/json", body=json.dumps(data))

    def on_check(route):
        route.fulfill(status=200, content_type="application/json", body=json.dumps(info))

    def on_download(route):
        calls["download"] += 1
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"ok": True, "version": "v9.9.9", "asset": "MultiAIDebate.exe", "size": 100}))

    def on_progress(route):
        calls["progress"] += 1
        if calls["progress"] <= 2:
            body = {"state": "downloading", "pct": 50.0, "received": 50, "total": 100,
                    "error": "", "path": "", "version": "v9.9.9", "mirror": "", "self_update": True}
        else:
            body = {"state": "done", "pct": 100.0, "received": 100, "total": 100,
                    "error": "", "path": "C:/fake/new.exe", "version": "v9.9.9", "mirror": "", "self_update": True}
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

    def on_apply(route):
        calls["apply"] += 1
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"ok": True, "restarting": True, "log": ""}))

    page.route("**/api/state*", on_state)
    page.route("**/api/update/check*", on_check)
    page.route("**/api/update/download", on_download)
    page.route("**/api/update/progress", on_progress)
    page.route("**/api/update/apply", on_apply)
    page.goto(BASE)
    page_ready(page)
    page.click("#btnAbout")
    page.wait_for_selector("#aboutMask:not(.hidden)")
    page.click("#btnCheckUpdate")
    page.wait_for_function("document.querySelector('#updateLine').textContent.indexOf('发现新版本') >= 0", timeout=8000)
    check("（桩）版本号在安装版模式下显示下载并升级",
          page.inner_text("#btnDownloadUpdate").strip() == "下载并升级", page.inner_text("#btnDownloadUpdate"))
    page.click("#btnDownloadUpdate")
    page.wait_for_selector("#updateProgressWrap:not(.hidden)", timeout=3000)
    page.click("#btnCloseAbout")  # 关掉“关于”：轮询不能停
    page.wait_for_timeout(1600)
    check("关闭关于后仍在轮询下载进度", calls["progress"] >= 3, calls)
    check("下载 done 后仍触发了安装接口", calls["apply"] >= 1, calls)
    check("更新桩流程无 JS 报错", not errors, errors[:3])
    ctx.close()


def main():
    seed_roles()
    errors = []
    with sync_playwright() as p:
        browser = launch_browser(p)
        ctx = browser.new_context(viewport={"width": 1320, "height": 880})
        page = ctx.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.goto(BASE)
        page_ready(page)
        test_fixes(page, errors)
        check("前端修复流程无 JS 报错", not errors, errors[:3])
        ctx.close()
        test_download_after_close(browser)
        browser.close()
    bad = [r for r in results if not r[1]]
    print("\n== 前端修复回归：%d 项通过 / %d 项失败 ==" % (len(results) - len(bad), len(bad)))
    for name, _ok, extra in bad:
        print("  FAIL:", name, "|", extra)
    sys.exit(0 if not bad else 1)


if __name__ == "__main__":
    main()
