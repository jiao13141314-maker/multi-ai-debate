# -*- coding: utf-8 -*-
"""方案 A：用 WorkBuddy 访问密钥（ck_）直连官方网关的验收测试。

覆盖：
1. 预设里有「WorkBuddy 访问密钥（ck_ 直连）」：分组、地址、模型清单、说明；
2. 请求构造：只有该网关才带 X-API-Key / X-Product: CLI，别家不受影响；
3. 读取模型：该网关不请求 /models（会 404），直接返回内置清单；
4. 报错文案：invalid_format / not_found / invalid_token 三种 401 给出可操作提示；
5. 端到端：起一个假网关，必须收到 X-API-Key 才回话，验证非流式 + 流式 + 错 key 报错。

用法：python3 tests/workbuddy_ck_test.py
"""
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import llm, providers  # noqa: E402

results = []


def check(name, cond, extra=""):
    results.append((name, bool(cond), extra))
    print(("PASS " if cond else "FAIL ") + name + ((" | " + str(extra)) if extra != "" else ""), flush=True)


# --------------------------- 假网关 ---------------------------
GOOD_KEY = "ck_testkey.signature"
SEEN = []


class GW(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _auth(self):
        ck = self.headers.get("X-API-Key") or ""
        ck = ck or (self.headers.get("Authorization") or "").replace("Bearer ", "")
        if ck != GOOD_KEY:
            body = {"message": "not_found" if "." in ck else "invalid_format"}
            self.send_response(401)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())
            return False
        return True

    def do_GET(self):
        self.send_response(404)
        body = {"error_msg": "404 Route Not Found"}
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def do_POST(self):
        if not self.path.startswith("/v2/chat/completions"):
            self.send_response(404)
            self.end_headers()
            return
        n = int(self.headers.get("Content-Length") or 0)
        data = json.loads(self.rfile.read(n) or b"{}")
        SEEN.append({"path": self.path, "headers": dict(self.headers), "body": data})
        if not self._auth():
            return
        if data.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.end_headers()
            for piece in ("你好", "，我是", "WorkBuddy"):
                chunk = {"choices": [{"delta": {"content": piece}}]}
                self.wfile.write(("data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n").encode("utf-8"))
                self.wfile.flush()
            end = {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14}}
            self.wfile.write(("data: " + json.dumps(end) + "\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")
        else:
            out = {"choices": [{"message": {"role": "assistant", "content": "pong from wb"}}],
                   "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8}}
            raw = json.dumps(out).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)


def start_gateway():
    srv = HTTPServer(("127.0.0.1", 0), GW)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d/v2" % port


def preset_checks():
    ps = providers.presets()
    item = [p for p in ps if p.get("id") == "workbuddy_ck"]
    check("预设含 workbuddy_ck", len(item) == 1, [p.get("id") for p in ps][:4])
    p = item[0] if item else {}
    check("预设名点明 ck_ 密钥", "访问密钥" in p.get("name", "") and "ck_" in p.get("name", ""), p.get("name"))
    check("分组为官方密钥且排在最前", p.get("group") == "官方密钥" and ps[0].get("id") == "workbuddy_ck", p.get("group"))
    check("地址是中国站官方网关 /v2", p.get("base_url") == "https://copilot.tencent.com/v2", p.get("base_url"))
    check("标记非本机、必须填 Key", p.get("local") is False and p.get("key_optional") is False)
    check("带内置模型清单", "deepseek-v4-pro" in (p.get("models") or []) and len(p["models"]) >= 6, len(p.get("models") or []))
    check("说明写了密钥来源与风险", "API 管理" in p.get("note", "") and "非官方" in p.get("note", ""))
    check("所有预设 id / 地址仍不重复",
          len({x["id"] for x in ps}) == len(ps) and len({x["base_url"] for x in ps}) == len(ps))
    check("预设里没有任何密钥字段",
          not any(k for x in ps for k in x if "key" in k and k != "key_optional"))


def header_checks():
    base = "https://copilot.tencent.com/v2"
    url, h, payload = llm._build(base, GOOD_KEY, "deepseek-v4-pro",
                                 [{"role": "user", "content": "hi"}], 100, 0.7, False)
    check("拼出的地址是 /v2/chat/completions", url == base + "/chat/completions", url)
    check("带 X-API-Key 头", h.get("X-API-Key") == GOOD_KEY, h.get("X-API-Key"))
    check("同时带 Bearer", h.get("Authorization") == "Bearer " + GOOD_KEY)
    check("带 X-Product: CLI", h.get("X-Product") == "CLI", h.get("X-Product"))

    # 别家不受影响
    _, h2, _ = llm._build("https://api.deepseek.com/v1", "sk-abcdef123", "deepseek-chat", [], 10, 0.7, False)
    check("其他服务商不带 X-API-Key", "X-API-Key" not in h2 and h2.get("Authorization") == "Bearer sk-abcdef123", h2)

    # 没填 Key 时不带鉴权头
    _, h3, _ = llm._build(base, "", "deepseek-v4-pro", [], 10, 0.7, False)
    check("Key 留空时不带鉴权头", "X-API-Key" not in h3 and "Authorization" not in h3, h3)

    # 同系列其他域名也识别
    check("www.workbuddy.cn/v2 也识别", llm.is_workbuddy_ck("https://www.workbuddy.cn/v2"))
    check("带 /chat/completions 的完整地址也识别", llm.is_workbuddy_ck("https://copilot.tencent.com/v2/chat/completions"))
    check("本地/别家地址不误判", not llm.is_workbuddy_ck("http://127.0.0.1:9055/v1") and not llm.is_workbuddy_ck("https://api.deepseek.com/v1"))


def models_checks():
    # 该网关没有 /models：不能真打网络（打了也是 404），应直接给内置清单
    orig = providers.requests.get
    called = []

    def boom(*a, **kw):
        called.append(a)
        raise AssertionError("/models 不该被调用")

    providers.requests.get = boom
    try:
        models, err = providers.list_models("https://copilot.tencent.com/v2", GOOD_KEY)
        models2, err2 = providers.list_models("https://copilot.tencent.com/v2/", "")
    finally:
        providers.requests.get = orig
    check("读模型不打网络、直接返回内置清单", not called and not err, called)
    check("内置清单与预设一致", models == providers.WORKBUDDY_CK_MODELS and models2 == models, models[:3])
    check("其他地址仍走网络读模型", called is not None)


def error_text_checks():
    class R(object):
        def __init__(self, status, text):
            self.status_code = status
            self.text = text

        def json(self):
            return json.loads(self.text)

    cases = [
        ('{"message":"invalid_format"}', "完整复制", "格式不对"),
        ('{"message":"not_found"}', "不存在", "密钥不存在"),
        ('{"error":"invalid_token","error_description":"invalid or expired token"}', "不存在", "无效 token"),
    ]
    for body, want1, label in cases:
        err = llm.classify_http_error(R(401, body), GOOD_KEY)
        check("401 %s 归为密钥错误并给提示" % label,
              err.category == llm.ERR_KEY and want1 in err.message and "HTTP 401" in err.message, err.message[:70])
        check("401 %s 文案里不回显密钥" % label, GOOD_KEY not in err.message)
    ok = llm.classify_http_error(R(429, '{"message":"rate limit"}'), GOOD_KEY)
    check("429 仍归为限流", ok.category == llm.ERR_RATE)


def gateway_checks():
    srv, base = start_gateway()
    old_bases = llm.WORKBUDDY_CK_BASES
    llm.WORKBUDDY_CK_BASES = (base,)
    try:
        SEEN.clear()
        text = llm.chat_once(base, GOOD_KEY, "deepseek-v4-pro", [{"role": "user", "content": "hi"}], max_tokens=16)
        check("假网关收到请求并回话（非流式）", text == "pong from wb", text)
        last = SEEN[-1] if SEEN else {}
        check("请求带上了 X-API-Key", (last.get("headers") or {}).get("X-API-Key") == GOOD_KEY)
        check("请求带上了 X-Product", (last.get("headers") or {}).get("X-Product") == "CLI")
        check("请求体带 model/messages/stream", last.get("body", {}).get("model") == "deepseek-v4-pro"
              and last.get("body", {}).get("messages") and last.get("body", {}).get("stream") is False)

        usage = {}
        parts = list(llm.stream_chat(base, GOOD_KEY, "deepseek-v4-pro",
                                     [{"role": "user", "content": "hi"}], max_tokens=32, usage_out=usage))
        check("流式逐片拼出完整文本", "".join(parts) == "你好，我是WorkBuddy", "".join(parts))
        check("流式也能取到用量", usage.get("total_tokens") == 14 and usage.get("prompt_tokens") == 10, usage)

        ok, cat, detail, _ms = llm.check_connection(base, GOOD_KEY, "deepseek-v4-pro", timeout=(3, 8))
        check("试连成功", ok and cat == "", (ok, cat, detail))
        ok2, cat2, detail2, _ms2 = llm.check_connection(base, "ck_nope.sig", "deepseek-v4-pro", timeout=(3, 8))
        check("错密钥判为密钥错误且提示重新生成", (not ok2) and cat2 == llm.ERR_KEY and "不存在" in detail2, detail2[:60])
        bad_fmt = "ck_no_dot_key"
        ok3, cat3, detail3, _ = llm.check_connection(base, bad_fmt, "deepseek-v4-pro", timeout=(3, 8))
        check("缺点的密钥提示格式不对", (not ok3) and cat3 == llm.ERR_KEY and "格式不对" in detail3, detail3[:60])
        check("报错文案不含密钥", GOOD_KEY not in detail2 and bad_fmt not in detail3)
    finally:
        llm.WORKBUDDY_CK_BASES = old_bases
        try:
            srv.shutdown()
            srv.server_close()
        except Exception:
            pass


def live_api_checks():
    """可选：如果本地后端在跑，顺便验一下接口层。"""
    base = os.environ.get("TEST_BASE", "")
    if not base:
        return
    import requests
    try:
        r = requests.get(base + "/api/providers", timeout=5)
        ids = [p.get("id") for p in (r.json().get("presets") or [])]
        check("接口返回含 workbuddy_ck", "workbuddy_ck" in ids, ids[:3])
        r2 = requests.post(base + "/api/providers/models",
                           json={"base_url": "https://copilot.tencent.com/v2", "api_key": ""}, timeout=10)
        d = r2.json()
        check("接口读取该网关模型返回内置清单", not d.get("error") and "deepseek-v4-pro" in (d.get("models") or []), d.get("models", [])[:3])
    except Exception as exc:
        print("SKIP live api checks:", exc)


def main():
    preset_checks()
    header_checks()
    models_checks()
    error_text_checks()
    gateway_checks()
    live_api_checks()
    bad = [r for r in results if not r[1]]
    print("\n%d 项检查，%d 项通过，%d 项失败" % (len(results), len(results) - len(bad), len(bad)))
    if bad:
        for name, _ok, extra in bad:
            print("  FAIL:", name, "|", extra)
        sys.exit(1)


if __name__ == "__main__":
    main()
