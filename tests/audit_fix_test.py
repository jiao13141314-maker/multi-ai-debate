# -*- coding: utf-8 -*-
"""第二轮审计修复的回归测试（纯本地，不需要先起服务/浏览器）。

覆盖：reasoning_content 不当正文、SSE 无 charset 的 UTF-8、立论不泄题、
反驳否定不误判、交叉质询引用一致、Key 作用域/掩码、损坏配置备份、单位、
更新源关闭自动后只用选中源、sha256 不符回退下一个下载源、Host 校验。

用法：python tests/audit_fix_test.py
"""
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

_DATA_DIR = tempfile.mkdtemp(prefix="auditfix-data-")
os.environ["DEBATE_DATA_DIR"] = _DATA_DIR
for _k in ("DEBATE_TOKEN", "DEBATE_GITHUB_API", "DEBATE_MIRRORS"):
    os.environ.pop(_k, None)

from app import debate, export, llm, store as store_mod, update, usage  # noqa: E402
from app import server as srv  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

results = []


def check(name, cond, extra=""):
    results.append((name, bool(cond), extra))
    print(("PASS " if cond else "FAIL ") + name + ((" | " + str(extra)) if extra != "" else ""), flush=True)


class _StubStore(object):
    def __init__(self, session=None):
        self.session = session or {}

    def get_session(self, sid):
        return self.session if self.session.get("id") == sid else None

    def get_settings(self):
        return {"price_unit": "积分"}

    def get_role(self, rid):
        return None

    def get_roles_raw(self):
        return []


def test_llm_reasoning():
    data = {"choices": [{"delta": {"content": None, "reasoning_content": "这是思考，不是正文"}}]}
    check("reasoning_content 不会被当成可见正文", llm._extract_text(data) == "")
    check("正常 content 仍能取出",
          llm._extract_text({"choices": [{"delta": {"content": "正文"}}]}) == "正文")
    wb = "https://copilot.tencent.com/v2"
    check("WorkBuddy 登录令牌只走 Bearer，不硬带 ck_ 请求头",
          llm.extra_headers(wb, "eyJhbGciOi-not-a-ck-token") == {})
    check("WorkBuddy ck_ 访问密钥仍带 X-API-Key/X-Product",
          llm.extra_headers(wb, "ck_test-key") == {"X-API-Key": "ck_test-key", "X-Product": "CLI"})
    _u, _h, zp_payload = llm._build("https://open.bigmodel.cn/api/paas/v4", "k", "glm-4.5-flash",
                                    [{"role": "user", "content": "hi"}], 256, 0, True)
    check("智谱 GLM 请求显式关闭思考，避免只有 reasoning 没有正文",
          zp_payload.get("thinking") == {"type": "disabled"})


class _PingHandler(BaseHTTPRequestHandler):
    """模拟推理模型：token 预算太小时只返回 reasoning_content，不给 content。"""

    def do_POST(self):
        length = int(self.headers.get("content-length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            body = {}
        enough = int(body.get("max_tokens") or 0) > 32 and bool(body.get("stream"))
        msg = {"role": "assistant", "content": "ok" if enough else "",
               "finish_reason": "stop" if enough else "length"}
        if not enough:
            msg["reasoning_content"] = "先想一想"
        payload = json.dumps({"choices": [{"message": msg}], "usage": {"prompt_tokens": 5,
                               "completion_tokens": 3, "total_tokens": 8}}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


def test_check_connection_reasoning_budget():
    httpd = HTTPServer(("127.0.0.1", 0), _PingHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        url = "http://127.0.0.1:%d/v1" % httpd.server_address[1]
        ok, category, detail, _ms = llm.check_connection(url, "k", "m", timeout=(2, 5))
        check("连通检测给推理模型留足了回答 token", ok is True and not category, (ok, category, detail))
    finally:
        httpd.shutdown()
        httpd.server_close()


class _SSEHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("content-length") or 0)
        self.rfile.read(length)
        self.send_response(200)
        # 故意不带 charset：老实现会被 requests 当成 ISO-8859-1 解成乱码
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for piece in ("你好，世界", "，继续测试"):
            payload = json.dumps({"choices": [{"delta": {"content": piece}}]}, ensure_ascii=False)
            self.wfile.write(("data: " + payload + "\n\n").encode("utf-8"))
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")

    def log_message(self, *args):
        pass


def test_sse_utf8():
    httpd = HTTPServer(("127.0.0.1", 0), _SSEHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        url = "http://127.0.0.1:%d/v1" % httpd.server_address[1]
        text = "".join(llm.stream_chat(url, "", "m", [{"role": "user", "content": "hi"}],
                                       max_retries=0, timeout=(3, 8)))
        check("SSE 无 charset 时中文按 UTF-8 正常读出", text == "你好，世界，继续测试", repr(text))
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_debate_rules():
    eng = debate.DebateEngine(_StubStore())
    roles = [{"id": "r1", "name": "甲", "color": "#111111", "kind": "proposer"},
             {"id": "r2", "name": "乙", "color": "#222222", "kind": "proposer"}]
    sess = {"id": "s-test", "topic": "测试辩题", "rounds": 2, "max_chars": 200,
            "messages": [
                {"id": 1, "type": "user", "name": "我", "text": "测试辩题"},
                {"id": 2, "type": "ai", "role_id": "r1", "name": "甲", "phase": "opening", "text": "甲的开场白秘密"},
                {"id": 3, "type": "ai", "role_id": "r2", "name": "乙", "phase": "opening", "text": "乙的立论"},
            ]}
    step_open = {"kind": "speak", "phase": "opening", "round": 1, "role_id": "r2"}
    prompt_open = eng._manual_prompt(sess, step_open, roles[1])
    check("在线粘贴第一轮立论不带上一位的发言", "甲的开场白秘密" not in prompt_open
          and "【此前的发言记录】" not in prompt_open, prompt_open[:100])
    step_cross = {"kind": "cross", "phase": "cross", "round": 2, "role_id": "r2", "target_id": "r1"}
    prompt_cross = eng._manual_prompt(sess, step_cross, roles[1])
    check("在线粘贴后续阶段带此前发言记录", "甲的开场白秘密" in prompt_cross
          and "【此前的发言记录】" in prompt_cross)

    bad = eng._enforce_phase_rules({"messages": []}, {"phase": "rebuttal"}, roles[0],
                                   "我不接受这个质疑，理由如下。", None)
    check("“我不接受”不会被强制改成接受并修改", bad.startswith("反驳并说明理由：")
          and "接受并修改" not in bad, bad)
    bad2 = eng._enforce_phase_rules({"messages": []}, {"phase": "rebuttal"}, roles[0],
                                    "无法接受这一说法，我要补充证据。", None)
    check("“无法接受”不会被强制改成接受并修改", bad2.startswith("反驳并说明理由："), bad2)
    ok = eng._enforce_phase_rules({"messages": []}, {"phase": "rebuttal"}, roles[0],
                                  "接受并修改：我会收窄结论。", None)
    check("明确的接受仍保留原样", ok == "接受并修改：我会收窄结论。", ok)

    content, quote = eng._finalize(sess, {"kind": "cross", "phase": "cross", "target_id": "r2"},
                                   roles[0], "质疑 #2（甲）：你这个说法不对", None, "r2")
    check("交叉质询编号和作者名一起改成 target", "质疑 #3（乙）" in content and "（甲）" not in content, content)
    check("交叉质询 quote 的作者/引用一致", quote and quote.get("ref") == 3 and quote.get("author") == "乙", quote)

    usage_msg = usage.make_usage(1000000, 0, unit="积分", price_in=1)
    unit_sess = {"id": "s-unit", "messages": [{"id": 1, "type": "ai", "text": "x", "usage": usage_msg}]}
    snap = debate.DebateEngine(_StubStore(unit_sess)).snapshot("s-unit")
    check("会话用量汇总用当前设置的单位而不是固定元", snap["usage"]["unit"] == "积分", snap["usage"].get("unit"))
    md = export.build_markdown(unit_sess, "积分")
    check("导出费用的单位跟当前设置一致", "积分" in md and "估算费用" in md, md[:200])


def test_store_keys_and_corrupt():
    old = [{"id": "r-a", "name": "A", "color": "#3B82F6", "kind": "proposer",
            "base_url": "https://api.example.invalid/v1", "api_key": "sk-real-secret-2345",
            "model": "m"}]
    base = dict(old[0])
    masked = dict(base, api_key=store_mod.mask_key(old[0]["api_key"]))
    out = store_mod.clean_roles([masked], old)
    check("掩码 API Key 回传不会覆盖真实 Key", out[0]["api_key"] == "sk-real-secret-2345", out[0]["api_key"])
    changed = dict(base, api_key="", base_url="https://other.example.invalid/v1")
    out2 = store_mod.clean_roles([changed], old)
    check("base_url 换了且 Key 留空时不再沿用旧 Key", out2[0]["api_key"] == "", out2[0]["api_key"])
    blank_same = dict(base, api_key="")
    out3 = store_mod.clean_roles([blank_same], old)
    check("base_url 相同 Key 留空仍沿用旧 Key", out3[0]["api_key"] == "sk-real-secret-2345")

    d2 = tempfile.mkdtemp(prefix="auditfix-corrupt-")
    old_env = os.environ.get("DEBATE_DATA_DIR")
    os.environ["DEBATE_DATA_DIR"] = d2
    try:
        with open(os.path.join(d2, "config.json"), "w", encoding="utf-8") as fh:
            fh.write('{"roles": [ this is broken')
        st = store_mod.Store()
        backups = [x for x in os.listdir(d2) if x.startswith("config.json.corrupt-")]
        check("损坏的配置先备份成 .corrupt-*", len(backups) == 1, backups)
        if backups:
            with open(os.path.join(d2, backups[0]), "r", encoding="utf-8") as fh:
                check("备份保留原始损坏内容", "this is broken" in fh.read())
        check("损坏配置的警告被记录并可通过 state 看到", bool(st.data_warnings), st.data_warnings[:1])
        with open(os.path.join(d2, "config.json"), "r", encoding="utf-8") as fh:
            check("新配置是可用 JSON", isinstance(json.load(fh).get("roles"), list))
    finally:
        if old_env is not None:
            os.environ["DEBATE_DATA_DIR"] = old_env
        shutil.rmtree(d2, ignore_errors=True)


def test_update_auto_scope():
    old_settings = srv.store.get_settings()
    old_best, old_latest = srv.update.check_best, srv.update.check_latest
    calls = []
    try:
        srv.store.set_settings({"update_repo": "foo/selected", "update_sources": ["foo/other"],
                                "update_auto": False, "update_mirror": True})
        srv.update.check_best = lambda cands, force=False, mirrors=None: (
            calls.append((list(cands), bool(mirrors))) or {"ok": True})
        srv.update.check_latest = lambda *a, **k: {"ok": True}
        srv._resolve_update(force=False)
        check("关自动选源后只把选中的仓库交给 check_best",
              calls and calls[0][0] == ["foo/selected"] and calls[0][1] is True, calls[:1])
        calls.clear()
        srv.store.set_settings({"update_auto": True})
        srv._resolve_update(force=False)
        check("开自动选源后所有候选仓库参与",
              calls and calls[0][0] == ["foo/selected", "foo/other"], calls[:1])
    finally:
        srv.update.check_best, srv.update.check_latest = old_best, old_latest
        srv.store.set_settings(old_settings)


def test_download_digest_fallback():
    good = b"GOOD-BINARY-" * 64
    bad = b"broken"
    asset = {"name": "MultiAIDebate.exe", "size": len(good),
             "url": "https://github.com/o/r/releases/download/v9/x.exe",
             "digest": "sha256:" + hashlib.sha256(good).hexdigest()}
    tmp = tempfile.mkdtemp(prefix="auditfix-dl-")
    old_fetch, old_urls = update._fetch_file, update.download_urls
    calls = []

    def fake_fetch(url, tmpfile, total):
        calls.append(url)
        data = bad if len(calls) == 1 else good
        with open(tmpfile, "wb") as fh:
            fh.write(data)
        return len(data), len(good), hashlib.sha256(data).hexdigest()

    try:
        update.reset_download()
        update.download_urls = lambda a, mirror="": ["https://mirror.example/f", "https://github.com/f"]
        update._fetch_file = fake_fetch
        update._run_download(asset, "9.9.9", dest_dir=tmp)
        st = update.download_state()
        check("sha256 不符时自动试下一个下载源", len(calls) == 2 and st.get("state") == "done", (len(calls), st.get("state")))
        with open(st.get("path", ""), "rb") as fh:
            check("最终落盘的是通过校验的文件", fh.read() == good)
    finally:
        update._fetch_file, update.download_urls = old_fetch, old_urls
        update.reset_download()
        shutil.rmtree(tmp, ignore_errors=True)


def test_server_security():
    check("回环 Host 允许", srv._is_loopback_host("127.0.0.1:8000")
          and srv._is_loopback_host("localhost:8000") and srv._is_loopback_host("[::1]:8000"))
    check("非回环 Host 拒绝", not srv._is_loopback_host("evil.example:8000"))
    check("base_url 比较允许尾部斜杠/大写",
          srv._same_base_url("HTTPS://API.Example.com/v1/", "https://api.example.com/v1"))
    check("base_url 比较区分不同主机", not srv._same_base_url("https://a.example/v1", "https://b.example/v1"))
    c = TestClient(srv.app, base_url="http://127.0.0.1:8000")
    check("回环 Host 的 /api/state 正常", c.get("/api/state").status_code == 200)
    evil = TestClient(srv.app, base_url="http://evil.example:8000")
    check("DNS rebinding Host 被拒绝", evil.get("/api/state").status_code == 403)
    r = c.post("/api/settings", json={"theme": "dark"}, headers={"Origin": "http://evil.example"})
    check("跨站 Origin 的写请求被拒绝", r.status_code == 403, r.text[:80])
    old_roles = srv.store.get_roles_raw()
    try:
        srv.store.replace_roles([{"id": "r-audit1", "name": "A", "color": "#3B82F6", "kind": "proposer",
                                  "base_url": "https://api.example.invalid/v1",
                                  "api_key": "sk-test-secret-123456", "model": "m"}])
        r = c.post("/api/providers/models", json={"base_url": "https://evil.example.invalid/v1", "role_id": "r-audit1"})
        check("换了 API 地址后不会把旧 Key 发过去读模型", r.status_code == 400 and "API 地址" in r.json().get("error", ""),
              r.text[:120])
    finally:
        srv.store.replace_roles(old_roles)


def test_single_instance():
    import desktop
    first = desktop.acquire_single_instance()
    if not first:
        check("当前已有实例运行，跳过单实例锁测试", True)
        return
    second = desktop.acquire_single_instance()
    check("同一数据目录的第二个实例被拦住", second is False)


def main():
    try:
        test_llm_reasoning()
        test_check_connection_reasoning_budget()
        test_sse_utf8()
        test_debate_rules()
        test_store_keys_and_corrupt()
        test_update_auto_scope()
        test_download_digest_fallback()
        test_server_security()
        test_single_instance()
    finally:
        shutil.rmtree(_DATA_DIR, ignore_errors=True)
    bad = [r for r in results if not r[1]]
    ok = len(results) - len(bad)
    print("\n== 第二轮审计修复回归：%d 项通过 / %d 项失败 ==" % (ok, len(bad)))
    for name, _ok, extra in bad:
        print("  FAIL:", name, "|", extra)
    sys.exit(0 if not bad else 1)


if __name__ == "__main__":
    main()
