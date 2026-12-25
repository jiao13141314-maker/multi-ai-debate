# -*- coding: utf-8 -*-
"""性能与流畅度回归测试：增量状态接口、压缩、轮询节奏、后台暂停、增量合并不重复。

用法：TEST_BASE=http://127.0.0.1:8000 MOCK_BASE=http://127.0.0.1:18081/v1 python3 tests/perf_test.py
"""
import json
import os
import time

import requests
from playwright.sync_api import sync_playwright

BASE = os.environ.get("TEST_BASE", "http://127.0.0.1:8000")
MOCK = os.environ.get("MOCK_BASE", "http://127.0.0.1:18081/v1")
results = []


def check(name, cond, extra=""):
    results.append((name, bool(cond), extra))
    print(("PASS " if cond else "FAIL ") + name + ((" | " + str(extra)) if extra != "" else ""), flush=True)


def seed_roles():
    roles = requests.get(BASE + "/api/state").json()["roles"]
    out = []
    for i, r in enumerate(roles):
        y = {k: r[k] for k in ("id", "name", "color", "kind") if k in r}
        y.update(base_url=MOCK, api_key="sk-good-%d" % i, model="mock-model",
                 price_in=0, price_out=0, channel="api")
        out.append(y)
    r = requests.put(BASE + "/api/roles", json={"roles": out})
    assert r.status_code == 200, r.text
    return len(out)


def wait_session(sid, statuses=("finished",), timeout=25.0):
    deadline = time.time() + timeout
    st = None
    while time.time() < deadline:
        st = requests.get(BASE + "/api/state", params={"session_id": sid}).json()["session"]
        if st and st.get("status") in statuses:
            return st
        time.sleep(0.2)
    return st


def api_checks():
    seed_roles()

    # 一场 1 轮的辩论：4 步（3 个角色立论 + 程序结论），几秒内结束
    r = requests.post(BASE + "/api/sessions",
                      json={"topic": "增量状态接口测试", "rounds": 1, "max_chars": 80, "ai_host": False})
    assert r.status_code == 200, r.text
    sid = r.json()["current"]
    wait_session(sid)

    resp = requests.get(BASE + "/api/state", params={"session_id": sid})
    full = resp.json()["session"]
    total = full.get("messages_total")
    check("全量快照带 messages_offset=0 与 messages_total", full.get("messages_offset") == 0 and total == len(full["messages"]),
          (full.get("messages_offset"), total, len(full["messages"])))
    check("/api/state 响应带 Cache-Control: no-store", resp.headers.get("Cache-Control") == "no-store",
          resp.headers.get("Cache-Control"))

    # 增量：after=第 2 条消息的 id
    half = full["messages"][1]["id"]
    d = requests.get(BASE + "/api/state", params={"session_id": sid, "after": half}).json()["session"]
    check("增量快照只回传 after 之后的消息", d.get("messages_offset") == 2 and len(d["messages"]) == total - 2,
          (d.get("messages_offset"), len(d["messages"]), total))
    merged = full["messages"][:d["messages_offset"]] + d["messages"]
    check("增量与本地前缀拼接后与全量完全一致",
          [m["id"] for m in merged] == [m["id"] for m in full["messages"]] and
          [m.get("text") for m in merged] == [m.get("text") for m in full["messages"]])
    full_size = len(json.dumps(full, ensure_ascii=False).encode())
    near = full["messages"][-2]["id"]
    d_near = requests.get(BASE + "/api/state", params={"session_id": sid, "after": near}).json()["session"]
    delta_size = len(json.dumps(d_near, ensure_ascii=False).encode())
    check("增量响应体明显小于全量", len(d_near["messages"]) == 1 and delta_size < full_size * 0.6,
          "%d B vs %d B" % (delta_size, full_size))

    # after 是最后一条：回空列表
    last = full["messages"][-1]["id"]
    d2 = requests.get(BASE + "/api/state", params={"session_id": sid, "after": last}).json()["session"]
    check("after=最后一条 时增量消息为空且 offset=total",
          d2["messages"] == [] and d2["messages_offset"] == total, (len(d2["messages"]), d2["messages_offset"]))

    # 非法/越界 after 一律回落全量
    d3 = requests.get(BASE + "/api/state", params={"session_id": sid, "after": 99999}).json()["session"]
    d4 = requests.get(BASE + "/api/state", params={"session_id": sid, "after": "abc"}).json()["session"]
    check("越界 after 回落为全量", d3["messages_offset"] == 0 and len(d3["messages"]) == total, d3["messages_offset"])
    check("非法 after 回落为全量", d4["messages_offset"] == 0 and len(d4["messages"]) == total, d4["messages_offset"])

    # 静态资源 gzip（前端脚本 80KB+）
    g = requests.get(BASE + "/static/app.js", headers={"Accept-Encoding": "gzip"})
    check("前端脚本走 gzip 压缩", g.headers.get("Content-Encoding") == "gzip" and len(g.content) > 60000,
          "%s / 解压后 %d B" % (g.headers.get("Content-Encoding"), len(g.content)))

    requests.delete(BASE + "/api/sessions/" + sid)


def ui_checks():
    # 辩题里带「延迟首字」→ mock 每步先睡 1.6 秒，留出观察运行中轮询的窗口
    r = requests.post(BASE + "/api/sessions",
                      json={"topic": "延迟首字 界面流畅度观察", "rounds": 1, "max_chars": 80, "ai_host": False})
    assert r.status_code == 200, r.text
    sid = r.json()["current"]

    with sync_playwright() as p:
        exe = "/usr/bin/chromium" if os.path.exists("/usr/bin/chromium") else None
        browser = p.chromium.launch(executable_path=exe, args=["--no-sandbox"]) if exe else p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1280, "height": 840})
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append("pageerror: " + str(e)))
        page.on("console", lambda m: errors.append("console: " + m.text) if m.type == "error" else None)

        state_urls = []
        state_sizes = []

        def on_resp(resp):
            if "/api/state" in resp.url:
                state_urls.append(resp.url)
                try:
                    state_sizes.append(len(resp.body()))
                except Exception:
                    state_sizes.append(0)

        page.on("response", on_resp)
        page.goto(BASE)
        page.wait_for_timeout(900)

        # 运行中窗口：等首字流式出现（live-msg），同时检查轮询是否带 after=
        page.wait_for_selector("#messages .live-msg", timeout=8000)
        mark = len(state_urls)
        page.wait_for_timeout(1200)
        run_urls = state_urls[mark:]
        check("运行中轮询全部使用增量 after=", len(run_urls) > 0 and all("after=" in u for u in run_urls),
              "%d/%d" % (sum(1 for u in run_urls if "after=" in u), len(run_urls)))
        check("流式状态响应体保持很小（<16KB）", max(state_sizes[mark:] or [0]) < 16 * 1024,
              "max %d B" % (max(state_sizes[mark:] or [0])))

        # 等这场辩论结束，核对增量合并后 DOM 不重不漏
        st = wait_session(sid)
        check("模拟延迟下辩论正常跑完", st.get("status") == "finished", st.get("status"))
        page.wait_for_timeout(900)
        srv_msgs = st.get("messages") or []
        dom_rows = page.eval_on_selector_all(
            "#messages .msg-row, #messages .sys-row, #messages .verdict-row", "els => els.length")
        dom_ids = page.eval_on_selector_all("#messages [data-mid]", "els => els.map(e => e.getAttribute('data-mid'))")
        check("增量合并后消息不重复", len(dom_ids) == len(set(dom_ids)), "%d 条 / %d 唯一" % (len(dom_ids), len(set(dom_ids))))
        check("增量合并后 DOM 消息数与服务端一致", dom_rows == len(srv_msgs), "%d vs %d" % (dom_rows, len(srv_msgs)))
        check("结束后流式占位已移除", page.query_selector("#messages .live-msg") is None)

        # 空闲节奏：1.6s 一拉，3.4 秒内最多 3 次（旧版 300ms 会是 10+ 次）
        page.wait_for_timeout(700)
        mark = len(state_urls)
        t0 = time.time()
        page.wait_for_timeout(3400)
        idle_n = len(state_urls) - mark
        check("空闲时轮询自动放慢", 1 <= idle_n <= 3, "%.2fs 内 %d 次" % (time.time() - t0, idle_n))

        # 后台/最小化：完全不拉状态；切回前台立即刷新
        page.evaluate("Object.defineProperty(document,'hidden',{get:()=>true,configurable:true});"
                      "document.dispatchEvent(new Event('visibilitychange'));")
        page.wait_for_timeout(250)
        mark = len(state_urls)
        page.wait_for_timeout(2200)
        hidden_n = len(state_urls) - mark
        check("页面隐藏时暂停轮询", hidden_n == 0, hidden_n)
        page.evaluate("Object.defineProperty(document,'hidden',{get:()=>false,configurable:true});"
                      "document.dispatchEvent(new Event('visibilitychange'));")
        page.wait_for_timeout(500)
        check("切回前台立即刷新一次", len(state_urls) > mark, len(state_urls) - mark)

        check("全程无 JS 报错", not errors, errors[:2])
        browser.close()

    requests.delete(BASE + "/api/sessions/" + sid)


def main():
    api_checks()
    ui_checks()
    ok = sum(1 for _, passed, _ in results if passed)
    print("\n== 小结：%d 项通过 / %d 项失败 ==" % (ok, len(results) - ok), flush=True)
    raise SystemExit(0 if ok == len(results) else 1)


if __name__ == "__main__":
    main()
