# -*- coding: utf-8 -*-
"""后端接口验收测试（需先启动后端与 tests/mock_llm.py）。

用法：TEST_BASE=http://127.0.0.1:8000 TEST_MOCK=http://127.0.0.1:18081/v1 python tests/api_test.py
"""
import json
import os
import sys
import time

import requests

B = os.environ.get("TEST_BASE", "http://127.0.0.1:8000")
MOCK = os.environ.get("TEST_MOCK", "http://127.0.0.1:18081/v1")
results = []


def check(name, cond, extra=""):
    results.append((name, bool(cond), extra))
    print(("PASS " if cond else "FAIL ") + name + ((" | " + str(extra)) if extra else ""))


def wait_session(sid, timeout=90, stop_when=None):
    t0 = time.time()
    s = None
    while time.time() - t0 < timeout:
        s = requests.get(B + "/api/state", params={"session_id": sid}).json()["session"]
        if stop_when and stop_when(s):
            return s
        if s["status"] == "finished" and not stop_when:
            return s
        time.sleep(0.1)
    return s


def set_roles(keys=None, base_urls=None):
    roles = requests.get(B + "/api/state").json()["roles"]
    for r in roles:
        r.pop("api_key", None)
        r["base_url"] = MOCK
        r["model"] = "mock-model"
    if base_urls:
        for r in roles:
            if r["name"] in base_urls:
                r["base_url"] = base_urls[r["name"]]
    if keys:
        for r in roles:
            if r["name"] in keys:
                r["api_key"] = keys[r["name"]]
    return requests.post(B + "/api/roles", json={"roles": roles})


def main():
    # 1) 角色校验
    roles = requests.get(B + "/api/state").json()["roles"]
    dup = [dict(r) for r in roles]
    dup[1]["name"] = dup[0]["name"]
    r = requests.post(B + "/api/roles", json={"roles": dup})
    check("角色重名被拒绝", r.status_code == 400 and "重复" in r.json().get("error", ""), r.json().get("error"))
    empty = [dict(r) for r in roles]
    empty[0]["name"] = "  "
    r = requests.post(B + "/api/roles", json={"roles": empty})
    check("角色空名被拒绝", r.status_code == 400, r.json().get("error"))

    # 2) 三连接已连接 + 跑完整两轮
    keys = {"提议者": "sk-good-0", "质疑者": "sk-good-1", "补充者": "sk-good-2"}
    r = set_roles(keys)
    check("保存角色成功", r.status_code == 200)
    saved = r.json()["roles"]
    check("返回的密钥是掩码", all("••" in x["api_key"] or "•" in x["api_key"] for x in saved), [x["api_key"] for x in saved])
    chk = requests.post(B + "/api/roles/check-all").json()["roles"]
    check("3 个角色全部已连接", all(x["conn_status"] == "connected" for x in chk), [(x["name"], x["conn_status"]) for x in chk])

    r = requests.post(B + "/api/sessions", json={"topic": "远程办公是否应该成为默认工作方式？", "rounds": 2, "max_chars": 150})
    sid = r.json()["current"]
    s = wait_session(sid, stop_when=lambda s: bool(s.get("live") and len(s["live"].get("text") or "") >= 6))
    check("流式生成中有 live 文本", bool(s.get("live") and s["live"]["text"]), (s.get("live") or {}).get("text", "")[:20])
    s = wait_session(sid)
    check("两轮辩论跑完", s["status"] == "finished" and len(s["messages"]) >= 18, "%s / %d 条" % (s["status"], len(s["messages"])))
    ai = [m for m in s["messages"] if m["type"] == "ai"]
    check("每条 AI 消息都带引用行", all(m.get("quote") for m in ai), len(ai))
    crosses = [m for m in ai if m.get("phase") == "cross"]
    check("质疑正文写明「质疑 #编号」", all("质疑 #" in m["text"] for m in crosses), len(crosses))
    check("引用编号与正文一致", all(("质疑 #%d" % m["quote"]["ref"]) in m["text"] for m in crosses))
    rebuttals = [m for m in ai if m.get("phase") == "rebuttal"]
    check("回应只能接受或反驳开头", all(m["text"].startswith("接受") or m["text"].startswith("反驳") for m in rebuttals),
          [m["text"][:6] for m in rebuttals])
    check("每轮按顺序发言且不抢（无并发交错）", [m["role_id"] for m in s["messages"] if m["type"] == "ai"][:3] == s["order"])
    check("单条不超过字数上限", all(len(m["text"]) <= 150 for m in ai), max(len(m["text"]) for m in ai))
    verdicts = [m for m in s["messages"] if m["type"] == "verdict"]
    check("生成规则版收敛卡片", len(verdicts) == 1 and len(verdicts[0]["sections"]) == 3)
    sys_msgs = [m["text"] for m in s["messages"] if m["type"] == "system"]
    check("系统消息宣布阶段并点名", any("立论阶段" in t and "@" in t for t in sys_msgs))

    # 3) 停止 → 保留已生成 → 继续跑完
    r = requests.post(B + "/api/sessions", json={"topic": "停止再继续测试", "rounds": 2, "max_chars": 120})
    sid2 = r.json()["current"]
    s = wait_session(sid2, stop_when=lambda s: bool(s.get("live") and len(s["live"].get("text") or "") >= 8))
    requests.post(B + "/api/sessions/%s/stop" % sid2)
    s = wait_session(sid2, 10, stop_when=lambda s: s["status"] == "paused")
    last = s["messages"][-1]
    check("停止后状态为 paused", s["status"] == "paused", s["status"])
    check("停止保留已生成的部分内容", last["type"] == "ai" and last.get("partial") and last["text"], last.get("text", "")[:18])
    n_before = len(s["messages"])
    requests.post(B + "/api/sessions/%s/resume" % sid2)
    s = wait_session(sid2, 60)
    check("继续后跑完并生成结论", s["status"] == "finished" and any(m["type"] == "verdict" for m in s["messages"]) and len(s["messages"]) > n_before)

    # 4) 错 Key：该角色未连接并给原因，其余照常
    set_roles({"提议者": "sk-good-0", "质疑者": "sk-bad-wrong-key", "补充者": "sk-good-2"})
    chk = requests.post(B + "/api/roles/check-all").json()["roles"]
    bad = [x for x in chk if x["name"] == "质疑者"][0]
    check("错 Key 显示未连接且原因为密钥错误", bad["conn_status"] == "disconnected" and bad["conn_reason"] == "密钥错误", (bad["conn_status"], bad["conn_reason"]))
    check("其余角色仍已连接", sum(1 for x in chk if x["conn_status"] == "connected") == 2)
    sid3 = requests.post(B + "/api/sessions", json={"topic": "错 Key 降级测试"}).json()["current"]
    s = wait_session(sid3, 90)
    names = [m["name"] for m in s["messages"] if m["type"] == "ai"]
    check("错 Key 角色被跳过、其余跑完", s["status"] == "finished" and "质疑者" not in names and len(names) >= 3 and any(m["type"] == "verdict" for m in s["messages"]), names)
    check("运行时立刻标记该角色未连接", [x for x in requests.get(B + "/api/state").json()["roles"] if x["name"] == "质疑者"][0]["conn_status"] == "disconnected")

    # 5) 不存在的域名：标未连接，其余走完，不卡死
    set_roles({"提议者": "sk-good-0", "质疑者": "sk-good-1", "补充者": "sk-good-2"},
              base_urls={"补充者": "http://no-such-host-abcxyz.invalid/v1"})
    t0 = time.time()
    chk = requests.post(B + "/api/roles/check-all").json()["roles"]
    bad = [x for x in chk if x["name"] == "补充者"][0]
    check("坏域名显示未连接（地址不通）", bad["conn_status"] == "disconnected" and bad["conn_reason"] == "地址不通", bad["conn_reason"])
    sid4 = requests.post(B + "/api/sessions", json={"topic": "坏域名降级测试"}).json()["current"]
    s = wait_session(sid4, 90)
    check("坏域名角色被跳过、其余跑完且未卡死", s["status"] == "finished" and any(m["type"] == "verdict" for m in s["messages"]), "耗时 %.1fs" % (time.time() - t0))

    # 6) 导出 Markdown 且不泄露密钥
    ex = requests.post(B + "/api/sessions/%s/export" % sid).json()
    md = ex["markdown"]
    check("导出含辩题与结论卡片", "远程办公" in md and "结论卡片" in md)
    check("导出不含密钥明文", "sk-good" not in md and "sk-bad" not in md)
    check("导出文件已写到磁盘", os.path.exists(ex["path"]), ex["path"])
    r = requests.get(B + "/api/sessions/%s/export.md" % sid)
    check("导出下载接口返回 Markdown", r.status_code == 200 and "attachment" in r.headers.get("Content-Disposition", ""))

    # 7) 会话重命名 / 删除 / 切换
    r = requests.patch(B + "/api/sessions/%s" % sid3, json={"title": "重命名后的辩题"})
    check("会话可重命名", r.status_code == 200 and r.json()["session"]["title"] == "重命名后的辩题")
    r = requests.delete(B + "/api/sessions/%s" % sid3)
    check("会话可删除", r.status_code == 200 and all(x["id"] != sid3 for x in r.json()["sessions"]))
    ids = [x["id"] for x in requests.get(B + "/api/state").json()["sessions"]]
    check("历史会话列表按时间倒序返回", ids[0] == sid4, ids[:3])

    # 8) 无角色时的空态数据
    # （不真的清空角色，只验证接口对空数组的处理）
    r = requests.post(B + "/api/roles", json={"roles": []})
    check("不允许把角色删空（返回 400）", r.status_code == 400, r.json().get("error"))

    failed = [x for x in results if not x[1]]
    print("\n== 小结：%d 项通过 / %d 项失败 ==" % (len(results) - len(failed), len(failed)))
    for n, _, e in failed:
        print("  FAIL:", n, e)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
