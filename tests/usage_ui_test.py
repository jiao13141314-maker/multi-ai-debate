# -*- coding: utf-8 -*-
"""用量/余额界面 + 审计修复项（?token= 链接、单卡重新检测保存）的浏览器验收。

用法：TEST_BASE=http://127.0.0.1:8000 MOCK_BASE=http://127.0.0.1:18081/v1 python3 tests/usage_ui_test.py
"""
import os
import socket
import subprocess
import sys
import tempfile
import time

import requests
from playwright.sync_api import sync_playwright

BASE = os.environ.get("TEST_BASE", "http://127.0.0.1:8000")
MOCK = os.environ.get("MOCK_BASE", "http://127.0.0.1:18081/v1")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
results = []


def check(name, cond, extra=""):
    results.append((name, bool(cond), extra))
    print(("PASS " if cond else "FAIL ") + name + ((" | " + str(extra)) if extra != "" else ""), flush=True)


def seed_roles():
    roles = requests.get(BASE + "/api/state").json()["roles"]
    for i, r in enumerate(roles):
        r.pop("api_key", None)
        r.pop("balance", None)
        r["base_url"] = MOCK
        r["api_key"] = "sk-good-%d" % i
        r["model"] = "mock-model"
        r["price_in"] = 2
        r["price_out"] = 4
    resp = requests.post(BASE + "/api/roles", json={"roles": roles})
    assert resp.status_code == 200, resp.text
    requests.post(BASE + "/api/roles/check-all")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def wait_http(url, timeout=20):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            if requests.get(url, timeout=1).status_code == 200:
                return True
        except Exception:
            time.sleep(0.2)
    return False


def main():
    seed_roles()
    # 跑一场确保有本场消耗数据
    r = requests.post(BASE + "/api/sessions", json={"topic": "界面用量显示测试", "rounds": 1, "max_chars": 60})
    sid = r.json()["current"]
    t0 = time.time()
    while time.time() - t0 < 60:
        s = requests.get(BASE + "/api/state", params={"session_id": sid}).json()["session"]
        if s["status"] == "finished":
            break
        time.sleep(0.15)
    requests.post(BASE + "/api/settings", json={"price_unit": "元"})

    errors = []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path="/usr/bin/chromium", args=["--no-sandbox"])
        page = browser.new_context(viewport={"width": 1280, "height": 840}).new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.goto(BASE)
        page.wait_for_selector("#messages .msg-row.ai", timeout=15000)
        page.wait_for_timeout(600)

        # 本场消耗条 + 每条消息消耗标签
        chat_usage = page.inner_text("#chatUsage")
        check("聊天头部显示本场消耗", "tokens" in chat_usage and "本场消耗" in chat_usage, chat_usage)
        tags = page.eval_on_selector_all("#messages .msg-usage", "els => els.map(e => e.textContent)")
        check("每条 AI 消息显示 token/费用标签", len(tags) >= 3 and all("tok" in t for t in tags), tags[:2])
        check("标签里含估算费用", any(("元" in t) for t in tags), tags[:2])

        # 用量弹窗
        page.click("#btnUsage")
        page.wait_for_selector("#usageMask:not(.hidden)")
        page.wait_for_timeout(700)
        total_txt = page.inner_text("#uTotalTokens")
        sess_txt = page.inner_text("#uSessTokens")
        check("用量弹窗显示本场与累计 token", "tokens" in sess_txt and "tokens" in total_txt and total_txt != "0 tokens",
              (sess_txt, total_txt))
        rows = page.eval_on_selector_all("#usageRoles .usage-row", "els => els.length")
        check("用量弹窗列出角色消耗行（含已删除角色历史记录）", rows >= 3, rows)
        stats = page.eval_on_selector_all("#usageRoles .ur-stats", "els => els.map(e=>e.textContent)")
        check("当前角色行显示调用次数与费用", all("调用" in t and "费用" in t for t in stats[:3]), stats[:3])

        # 查询单个角色余额
        page.click("#usageRoles .usage-row:first-child .bal-btn")
        page.wait_for_function(
            "Array.from(document.querySelectorAll('#usageRoles .ur-bal')).some(e => e.textContent.indexOf('剩余 15') >= 0)",
            timeout=15000)
        bal_txt = page.eval_on_selector_all("#usageRoles .ur-bal", "els => els.map(e=>e.textContent)")
        check("点「查询余额」显示剩余额度", any("剩余 15" in t and "USD" in t for t in bal_txt), bal_txt[:1])

        # 修改计价单位为积分
        page.fill("#unitInput", "积分")
        page.click("#btnSaveUnit")
        page.wait_for_timeout(600)
        check("保存计价单位提示成功", "计价单位" in page.inner_text("#toast"), page.inner_text("#toast"))
        check("保存后单位输入框为积分", page.input_value("#unitInput") == "积分", page.input_value("#unitInput"))
        page.click("#btnCloseUsage2")
        page.wait_for_timeout(300)

        # 恢复单位
        requests.post(BASE + "/api/settings", json={"price_unit": "元"})

        # 角色设置：单价输入框 + 单卡重新检测会保存当前输入（#10）
        page.click("#btnConfig")
        page.wait_for_selector("#configList .role-card")
        pin = page.eval_on_selector("#configList .role-card:first-child .f-price-in", "el => el.value")
        pout = page.eval_on_selector("#configList .role-card:first-child .f-price-out", "el => el.value")
        check("角色卡片有输入/输出单价字段", pin in ("2", "2.0") and pout in ("4", "4.0"), (pin, pout))
        page.fill("#configList .role-card:first-child .f-model", "bad-model-xyz")
        page.click("#configList .role-card:first-child .recheck-btn")
        page.wait_for_function(
            """() => {
                const c = document.querySelector('#configList .role-card:first-child');
                return c && c.querySelector('.conn-chip .reason') && c.querySelector('.conn-chip .reason').textContent.indexOf('模型不存在') >= 0;
            }""", timeout=15000)
        saved_model = requests.get(BASE + "/api/state").json()["roles"][0]["model"]
        check("单卡「重新检测」先保存当前输入（新模型生效）", saved_model == "bad-model-xyz", saved_model)
        # 恢复
        page.fill("#configList .role-card:first-child .f-model", "mock-model")
        page.click("#btnSaveRoles")
        page.wait_for_function("document.querySelectorAll('#configList .conn-chip .ok').length >= 3", timeout=20000)
        page.click("#btnCloseConfig")

        check("用量/配置界面全程无 JS 报错", not errors, errors[:3])
        browser.close()

    # ---------- #9 启动打印的 ?token= 链接可直接进入 ----------
    port = free_port()
    tmp = tempfile.mkdtemp(prefix="debate-token-")
    env = dict(os.environ)
    env["DEBATE_DATA_DIR"] = tmp
    proc = subprocess.Popen([sys.executable, "-m", "app.server", "--port", str(port), "--token", "s3cret-tk"],
                            cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        url = "http://127.0.0.1:%d" % port
        check("带口令实例启动成功", wait_http(url + "/"), True)
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path="/usr/bin/chromium", args=["--no-sandbox"])
            page = browser.new_context(viewport={"width": 1280, "height": 840}).new_page()
            tok_errors = []
            page.on("pageerror", lambda e: tok_errors.append(str(e)))
            page.goto(url + "/?token=s3cret-tk")
            page.wait_for_selector("#membersBar .member", timeout=15000)
            page.wait_for_timeout(500)
            visible_mask = page.is_visible("#tokenMask:not(.hidden)")
            stored = page.evaluate("localStorage.getItem('debate_token')")
            current_url = page.url
            check("#9 带 ?token= 打开页面直接进入（不弹口令框）", not visible_mask, visible_mask)
            check("#9 口令写入本地并已从地址栏移除", stored == "s3cret-tk" and "token=" not in current_url, (stored, current_url))
            check("#9 带口令实例页面无 JS 报错", not tok_errors, tok_errors[:2])
            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()

    failed = [x for x in results if not x[1]]
    print("\n== 小结：%d 项通过 / %d 项失败 ==" % (len(results) - len(failed), len(failed)))
    for n, _, e in failed:
        print("  FAIL:", n, e)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
