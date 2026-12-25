# -*- coding: utf-8 -*-
"""审计问题回归测试（覆盖 #1-#11 与用量/余额后端接口）。

用法：TEST_BASE=http://127.0.0.1:8000 TEST_MOCK=http://127.0.0.1:18081/v1 python3 tests/fix_test.py
"""
import json
import os
import subprocess
import sys
import tempfile
import time

import requests

B = os.environ.get("TEST_BASE", "http://127.0.0.1:8000")
MOCK = os.environ.get("TEST_MOCK", "http://127.0.0.1:18081/v1")
HOST = B.replace("http://", "").replace("https://", "")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

results = []


def check(name, cond, extra=""):
    results.append((name, bool(cond), extra))
    print(("PASS " if cond else "FAIL ") + name + ((" | " + str(extra)) if extra != "" else ""), flush=True)


def state(sid=None):
    params = {"session_id": sid} if sid else None
    return requests.get(B + "/api/state", params=params).json()


def wait_until(fn, timeout=20, interval=0.1):
    t0 = time.time()
    last = None
    while time.time() - t0 < timeout:
        last = fn()
        if last:
            return last
        time.sleep(interval)
    return last


def wait_done(sid, timeout=90):
    def done():
        s = state(sid)["session"]
        return s if s and s["status"] == "finished" else None

    return wait_until(done, timeout) or state(sid)["session"]


def wait_paused(sid, timeout=15):
    def done():
        s = state(sid)["session"]
        return s if s and s["status"] == "paused" and not s.get("running") else None

    return wait_until(done, timeout) or state(sid)["session"]


def set_roles(price_in=0, price_out=0, base_url=None):
    roles = state()["roles"]
    for i, r in enumerate(roles):
        r.pop("api_key", None)
        r.pop("balance", None)
        r["base_url"] = base_url or MOCK
        r["api_key"] = "sk-good-%d" % i
        r["model"] = "mock-model"
        r["price_in"] = price_in
        r["price_out"] = price_out
    r = requests.post(B + "/api/roles", json={"roles": roles})
    assert r.status_code == 200, r.text
    return r.json()["roles"]


def main():
    set_roles()
    requests.post(B + "/api/roles/check-all")

    # ---------- #1 多个会话各自独立，停 A 不影响 B ----------
    r = requests.post(B + "/api/sessions", json={"topic": "延迟首字：A 会话", "rounds": 1, "max_chars": 80})
    sid_a = r.json()["current"]
    r = requests.post(B + "/api/sessions", json={"topic": "并发 B 会话", "rounds": 1, "max_chars": 80})
    sid_b = r.json()["current"]
    requests.post(B + "/api/sessions/%s/stop" % sid_a)
    a = wait_paused(sid_a, 15)
    check("#1 停 A 后 A 变为 paused（即便 B 正在跑）", a["status"] == "paused" and not a.get("running"), a["status"])
    b = wait_done(sid_b, 60)
    check("#1 B 不被 A 的停止影响，照常跑完", b["status"] == "finished" and any(m["type"] == "verdict" for m in b["messages"]), b["status"])

    # ---------- #2 首字未到就停止：不误判空响应/不标未连接/步数回滚 ----------
    before_roles = {x["id"]: x["conn_status"] for x in state()["roles"]}
    r = requests.post(B + "/api/sessions", json={"topic": "延迟首字：停在前头", "rounds": 2, "max_chars": 80})
    sid_s = r.json()["current"]
    time.sleep(0.15)
    requests.post(B + "/api/sessions/%s/stop" % sid_s)
    s = wait_paused(sid_s, 15)
    sys_texts = [m["text"] for m in s["messages"] if m["type"] == "system"]
    ai_msgs = [m for m in s["messages"] if m["type"] == "ai"]
    check("#2 首字前停止：状态 paused、无 AI 消息", s["status"] == "paused" and not ai_msgs, (s["status"], len(ai_msgs)))
    check("#2 首字前停止：不写「没有返回内容/请求失败」", not any("没有返回内容" in t or "请求失败" in t for t in sys_texts), sys_texts[-2:])
    check("#2 首字前停止：step_index 回滚到 0（继续时重跑这一步）", s["step_index"] == 0, s["step_index"])
    after_roles = {x["id"]: x["conn_status"] for x in state()["roles"]}
    check("#2 首字前停止：角色连接状态不被改成未连接", before_roles == after_roles, (before_roles, after_roles))
    requests.post(B + "/api/sessions/%s/resume" % sid_s)
    s = wait_done(sid_s, 60)
    plan_len = len(s["plan"])
    ai_n = len([m for m in s["messages"] if m["type"] == "ai"])
    # 最后一步是程序规则收敛卡片（不是 AI 消息），其余每步一条 AI 发言
    expect_ai = plan_len - (1 if any(st["kind"] == "verdict" and not st.get("role_id") for st in s["plan"]) else 0)
    check("#2 继续后从回滚的步骤跑完，不丢步", s["status"] == "finished" and ai_n == expect_ai,
          "%d/%d" % (ai_n, expect_ai))

    # ---------- #3 复制角色不回传明文 Key ----------
    role_id = state()["roles"][0]["id"]
    r = requests.post(B + "/api/roles/%s/duplicate" % role_id)
    body = r.json()
    leaked = ("sk-good" in json.dumps(body))
    check("#3 duplicate 不返回明文 Key", r.status_code == 200 and not leaked and "•" in (body["role"]["api_key"] or ""),
          body["role"]["api_key"])
    # 清理副本
    roles = [x for x in state()["roles"] if x["id"] != body["role"]["id"]]
    requests.post(B + "/api/roles", json={"roles": roles})

    # ---------- #4 跨站写请求被拒绝 ----------
    roles_payload = [dict(x) for x in state()["roles"]]
    for x in roles_payload:
        x.pop("api_key", None)
    r = requests.post(B + "/api/roles", json={"roles": roles_payload}, headers={"Origin": "http://evil.example"})
    check("#4 Origin 跨站写请求返回 403", r.status_code == 403, r.status_code)
    r = requests.post(B + "/api/roles", json={"roles": roles_payload}, headers={"Sec-Fetch-Site": "cross-site"})
    check("#4 Sec-Fetch-Site: cross-site 返回 403", r.status_code == 403, r.status_code)
    r = requests.post(B + "/api/roles", json={"roles": roles_payload}, headers={"Origin": "http://" + HOST})
    check("#4 同源写请求正常通过", r.status_code == 200, r.status_code)

    # ---------- #5 非对象 / 非法 JSON 请求体返回 400 而非 500 ----------
    h = {"Content-Type": "application/json"}
    r = requests.post(B + "/api/roles", data="[]", headers=h)
    check("#5 roles body 为数组返回 400", r.status_code == 400, r.status_code)
    r = requests.post(B + "/api/sessions", data="[]", headers=h)
    check("#5 sessions body 为数组返回 400", r.status_code == 400, r.status_code)
    r = requests.post(B + "/api/sessions", data="{bad json", headers=h)
    check("#5 非法 JSON 返回 400", r.status_code == 400, r.status_code)
    sid_any = state()["sessions"][0]["id"]
    r = requests.patch(B + "/api/sessions/%s" % sid_any, data="[]", headers=h)
    check("#5 rename body 为数组返回 400", r.status_code == 400, r.status_code)
    r = requests.post(B + "/api/sessions/%s/message" % sid_any, data="[]", headers=h)
    check("#5 message body 为数组返回 400", r.status_code == 400, r.status_code)

    # ---------- #6 重命名后导出标题一致 ----------
    r = requests.post(B + "/api/sessions", json={"topic": "原标题测试", "rounds": 1, "max_chars": 60})
    sid_r = r.json()["current"]
    time.sleep(0.1)
    requests.post(B + "/api/sessions/%s/stop" % sid_r)
    wait_paused(sid_r, 15)
    new_title = "重命名后的标题ABC"
    requests.patch(B + "/api/sessions/%s" % sid_r, json={"title": new_title})
    ex = requests.post(B + "/api/sessions/%s/export" % sid_r).json()
    first_line = ex["markdown"].splitlines()[0]
    check("#6 导出 Markdown 标题使用重命名后的会话名", first_line == "# " + new_title, first_line)
    check("#6 导出文件名也使用新标题", new_title in ex["filename"], ex["filename"])

    # ---------- #7 角色 id / color 注入被清理 ----------
    roles = [dict(x) for x in state()["roles"]]
    for x in roles:
        x.pop("api_key", None)
    roles[0]["id"] = 'r-x"] onclick="alert(1)'
    roles[0]["color"] = "red;background:url(javascript:alert(1))"
    r = requests.post(B + "/api/roles", json={"roles": roles})
    saved = r.json()["roles"]
    check("#7 非法 role id 被替换为安全 id", r.status_code == 200 and all(
        ch.isalnum() or ch in "-_" for ch in saved[0]["id"]) and '"' not in saved[0]["id"], saved[0]["id"])
    check("#7 非 #RRGGBB 的 color 回退为默认色", saved[0]["color"].startswith("#") and ";" not in saved[0]["color"], saved[0]["color"])
    set_roles()
    requests.post(B + "/api/roles/check-all")

    # ---------- #11 --selftest 不在用户目录产生数据 ----------
    tmp_home = tempfile.mkdtemp(prefix="selftest-home-")
    env = dict(os.environ)
    env.pop("DEBATE_DATA_DIR", None)
    env["HOME"] = tmp_home
    env["XDG_CONFIG_HOME"] = tmp_home
    proc = subprocess.run([sys.executable, os.path.join(ROOT, "desktop.py"), "--selftest"],
                          cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
    created = os.path.exists(os.path.join(tmp_home, ".multi-ai-debate"))
    check("#11 desktop --selftest 返回 0", proc.returncode == 0, (proc.returncode, proc.stderr[-120:]))
    check("#11 selftest 不创建 ~/.multi-ai-debate", not created, created)

    # ---------- #8 desktop 回退顺序：WebView 失败时后端仍存活 ----------
    probe = r'''
import os, sys, tempfile
os.environ["DEBATE_DATA_DIR"] = tempfile.mkdtemp(prefix="desk-fallback-")
sys.path.insert(0, %r)
import desktop

class FakeWin: pass
class FakeWebview:
    @staticmethod
    def create_window(*a, **k): return FakeWin()
    @staticmethod
    def start(*a, **k): raise RuntimeError("no webview2")

sys.modules["webview"] = FakeWebview
seen = {}
def fake_run_app_window(url, server=None):
    seen["alive"] = desktop.http_ok(url) and not getattr(server, "should_exit", False)
    seen["url"] = url
    return True
desktop.run_app_window = fake_run_app_window
code = desktop.main()
print("RESULT", code, seen.get("alive"))
''' % ROOT
    proc = subprocess.run([sys.executable, "-c", probe], cwd=ROOT, capture_output=True, text=True, timeout=60)
    check("#8 WebView 失败回退时后端仍在运行（先兜底再关服务）",
          "RESULT 0 True" in proc.stdout, (proc.stdout.strip()[-120:], proc.stderr[-120:]))

    # ---------- 用量 / 费用 / 余额 ----------
    set_roles(price_in=2.0, price_out=4.0)
    requests.post(B + "/api/roles/check-all")
    r = requests.post(B + "/api/sessions", json={"topic": "用量统计测试", "rounds": 2, "max_chars": 80})
    sid_u = r.json()["current"]
    s = wait_done(sid_u, 60)
    ai = [m for m in s["messages"] if m["type"] == "ai"]
    u0 = ai[0].get("usage") or {}
    check("每条 AI 消息带 usage", bool(u0) and u0.get("total_tokens") == 100, u0)
    check("使用接口返回的用量（非估算）", u0.get("estimated") is False and u0.get("prompt_tokens") == 60 and u0.get("completion_tokens") == 40, u0)
    # 60/1e6*2 + 40/1e6*4 = 0.00028
    check("按角色单价换算费用正确", abs((u0.get("cost") or 0) - 0.00028) < 1e-7, u0.get("cost"))
    su = s.get("usage") or {}
    check("会话汇总消耗正确", su.get("calls") == len(ai) and su.get("total_tokens") == 100 * len(ai),
          (su.get("calls"), su.get("total_tokens"), len(ai)))
    check("会话汇总费用为各条之和", abs((su.get("cost") or 0) - round(0.00028 * len(ai), 6)) < 1e-6, su.get("cost"))

    u = requests.get(B + "/api/usage").json()
    total_before = u["usage"]["total"]["total_tokens"]
    check("全局用量账本有累计 token", total_before >= 100 * len(ai), total_before)
    check("全局账本含按角色与按天统计", len(u["usage"]["by_role"]) >= 1 and len(u["usage"]["by_day"]) >= 1,
          (len(u["usage"]["by_role"]), len(u["usage"]["by_day"])))
    check("全局账本标注 estimated/费用", u["usage"]["total"].get("cost") is not None and u["usage"]["total"]["calls"] >= len(ai),
          u["usage"]["total"])

    # 计价单位切换
    r = requests.post(B + "/api/settings", json={"price_unit": "积分"})
    check("可修改计价单位", r.status_code == 200 and r.json()["unit"] == "积分", r.text[:80])
    r = requests.post(B + "/api/sessions", json={"topic": "积分单位测试", "rounds": 1, "max_chars": 60})
    s2 = wait_done(r.json()["current"], 60)
    u2 = [m for m in s2["messages"] if m["type"] == "ai"][0].get("usage") or {}
    check("新消息按新单位记录", u2.get("unit") == "积分", u2.get("unit"))
    requests.post(B + "/api/settings", json={"price_unit": "元"})

    # 余额查询（mock 提供 OpenAI 兼容 billing 接口：额度 20，已用 5 → 剩余 15）
    role_id = state()["roles"][0]["id"]
    r = requests.post(B + "/api/roles/%s/balance" % role_id)
    bal = r.json().get("balance") or {}
    check("余额查询成功并返回剩余额度", bal.get("ok") is True and abs(bal.get("remaining", -1) - 15.0) < 1e-6,
          bal)
    check("余额含总额/已用/币种", bal.get("total") == 20.0 and bal.get("used") == 5.0 and bal.get("currency") == "USD", bal)
    check("角色公开信息带上余额缓存", (r.json().get("role") or {}).get("balance", {}).get("ok") is True)
    # 不支持余额接口的服务 → 明确提示
    set_roles(base_url=B + "/v1")
    rid2 = state()["roles"][0]["id"]
    bal2 = requests.post(B + "/api/roles/%s/balance" % rid2).json().get("balance") or {}
    check("不支持余额接口时给出明确说明而非报错", bal2.get("ok") is False and "未提供余额" in (bal2.get("error") or ""), bal2)
    set_roles()
    requests.post(B + "/api/roles/check-all")

    # 中转不支持 stream_options：自动降级重试，并按字数估算用量
    roles = [dict(x) for x in state()["roles"]]
    for x in roles:
        x.pop("api_key", None); x.pop("balance", None)
        x["base_url"] = MOCK; x["model"] = "mock-no-usage"; x["api_key"] = "sk-good-0"
        x["price_in"] = 2; x["price_out"] = 4
    requests.post(B + "/api/roles", json={"roles": roles})
    r = requests.post(B + "/api/sessions", json={"topic": "不支持 stream_options 的中转", "rounds": 1, "max_chars": 60})
    s_nu = wait_done(r.json()["current"], 60)
    nu_ai = [m for m in s_nu["messages"] if m["type"] == "ai"]
    nu_u = (nu_ai[0].get("usage") if nu_ai else {}) or {}
    check("中转拒绝 stream_options 时自动降级并完成", s_nu["status"] == "finished" and len(nu_ai) == 3, len(nu_ai))
    check("降级后用量标记为估算且有数值", nu_u.get("estimated") is True and nu_u.get("total_tokens", 0) > 0 and nu_u.get("cost") is not None, nu_u)
    set_roles(price_in=2.0, price_out=4.0)
    requests.post(B + "/api/roles/check-all")

    # 导出里包含消耗信息
    requests.post(B + "/api/settings", json={"price_unit": "元"})
    r = requests.post(B + "/api/sessions", json={"topic": "导出用量测试", "rounds": 1, "max_chars": 60})
    s3 = wait_done(r.json()["current"], 60)
    md = requests.post(B + "/api/sessions/%s/export" % s3["id"]).json()["markdown"]
    check("导出 Markdown 含模型消耗行", "模型消耗：" in md and "tokens" in md, [l for l in md.splitlines() if "模型消耗" in l][:1])

    failed = [x for x in results if not x[1]]
    print("\n== 小结：%d 项通过 / %d 项失败 ==" % (len(results) - len(failed), len(failed)))
    for n, _, e in failed:
        print("  FAIL:", n, e)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
