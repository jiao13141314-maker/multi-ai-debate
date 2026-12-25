# -*- coding: utf-8 -*-
"""补充界面测试：复制角色、@ 候选、成员悬浮模型名、AI 主持勾选项。

用法：TEST_BASE=http://127.0.0.1:8030 python3 tests/ui_extra_test.py
（需要目标实例已配置好指向 mock 的角色；脚本自己会通过接口写入）
"""
import os
import sys
import time

import requests
from playwright.sync_api import sync_playwright

BASE = os.environ.get("TEST_BASE", "http://127.0.0.1:8030")
MOCK = os.environ.get("MOCK_BASE", "http://127.0.0.1:18081/v1")

results = []


def check(name, cond, extra=""):
    results.append((name, bool(cond), extra))
    print(("PASS " if cond else "FAIL ") + name + (" | " + str(extra) if extra != "" else ""), flush=True)


def seed_roles():
    roles = requests.get(BASE + "/api/state").json()["roles"]
    for i, r in enumerate(roles):
        r.pop("api_key", None)
        r["base_url"] = MOCK
        r["api_key"] = "sk-good-%d" % i
        r["model"] = "mock-model"
    resp = requests.put(BASE + "/api/roles", json={"roles": roles})
    assert resp.status_code == 200, resp.text


def main():
    seed_roles()
    errors = []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path="/usr/bin/chromium", args=["--no-sandbox"])
        page = browser.new_context(viewport={"width": 1280, "height": 840}).new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.goto(BASE)
        page.wait_for_selector("#configMask", state="attached")
        page.wait_for_timeout(600)

        # 1) 成员条：头像 + 状态点 + 悬浮显示模型名
        tips = page.eval_on_selector_all("#membersBar .member", "els => els.map(e => e.getAttribute('title') || '')")
        check("成员头像条渲染出 3 个角色", len(tips) == 3, tips)
        check("成员头像悬浮显示模型名", all("mock-model" in t for t in tips), tips[:1])
        dots = page.eval_on_selector_all("#membersBar .member .m-dot", "els => els.map(e => e.className)")
        check("成员头像带状态点且为已连接", len(dots) == 3 and all("connected" in c for c in dots), dots)

        # 2) 新建辩论弹窗：AI 主持勾选项、字数上限默认 150、轮数默认 2
        page.click("#btnNewDebate")
        page.wait_for_selector("#newMask:not(.hidden)")
        check("新建弹窗有「AI 主持」勾选项", page.is_visible("#newAiHost"))
        check("单条字数上限默认 150", page.input_value("#newChars") == "150", page.input_value("#newChars"))
        check("轮数默认 2 轮", page.input_value("#newRounds") == "2", page.input_value("#newRounds"))
        page.click("#btnCancelNew")
        page.wait_for_timeout(300)

        # 3) 输入框 @ 弹候选，点击后插入
        page.click("#input")
        page.type("#input", "@", delay=60)
        page.wait_for_selector("#atPopup:not(.hidden)")
        n_items = page.eval_on_selector_all("#atPopup .at-item", "els => els.length")
        check("@ 触发角色候选列表", n_items == 3, n_items)
        page.click("#atPopup .at-item")
        page.wait_for_timeout(200)
        val = page.input_value("#input")
        check("点击候选插入 @角色名", val.strip() == "@提议者", repr(val))
        # 清空输入
        page.fill("#input", "")

        # 4) 角色设置：弹窗卡片、复制一份
        page.click("#btnConfig")
        page.wait_for_selector("#configMask:not(.hidden)")
        cards = page.eval_on_selector_all("#configList .role-card", "els => els.length")
        check("角色设置显示 3 张卡片", cards == 3, cards)
        page.click("#configList .role-card[data-idx='0'] .dup-btn")
        page.wait_for_function("document.querySelectorAll('#configList .role-card').length === 4", timeout=8000)
        page.wait_for_timeout(500)
        names = page.eval_on_selector_all("#configList .role-card .name-input", "els => els.map(e => e.value)")
        check("「复制一份」新增第 4 个角色且名字不重复", len(names) == 4 and len(set(names)) == 4, names)
        check("复制后提示文案", "已复制" in page.inner_text("#toast"), page.inner_text("#toast"))

        # 5) 删除刚复制的第 4 个角色，回到 3 个
        page.click("#configList .role-card[data-idx='3'] .del-btn")
        page.wait_for_timeout(600)
        if page.is_visible("#configMask:not(.hidden)") and page.query_selector("#configList .role-card"):
            pass
        cards2 = page.eval_on_selector_all("#configList .role-card", "els => els.length")
        if cards2 == 4:
            # 可能需要确认框
            for sel in ["#btnConfirmDel", "#confirmOk", ".dialog .btn.primary"]:
                if page.is_visible(sel):
                    page.click(sel)
                    break
            page.wait_for_timeout(500)
            cards2 = page.eval_on_selector_all("#configList .role-card", "els => els.length")
        check("删除角色回到 3 个", cards2 == 3, cards2)

        # 6) 保存并检测后仍全绿
        page.click("#btnSaveRoles")
        page.wait_for_function(
            "document.querySelectorAll('#configList .conn-chip .ok').length === 3", timeout=30000)
        check("保存并检测后 3 个仍为已连接", True)

        check("全程无 JS 报错", not errors, errors[:3])
        browser.close()

    ok = sum(1 for _, c, _ in results if c)
    print("\n== 小结：%d 项通过 / %d 项失败 ==" % (ok, len(results) - ok))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
