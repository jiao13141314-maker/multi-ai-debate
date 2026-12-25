# -*- coding: utf-8 -*-
"""网页版 UI 自动化验收（Playwright + 本地 mock LLM）。

依赖：pip install playwright && playwright install chromium（或系统已装 chromium）
用法：python tests/ui_test.py  （需先启动后端 8000 与 mock 18081）
"""
import os
import sys
import time

from playwright.sync_api import sync_playwright
from pw_util import launch_browser

BASE = os.environ.get("TEST_BASE", "http://127.0.0.1:8000")
MOCK = os.environ.get("TEST_MOCK", "http://127.0.0.1:18081/v1")
SHOTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shots")
os.makedirs(SHOTS, exist_ok=True)

results = []


def check(name, cond, extra=""):
    results.append((name, bool(cond), extra))
    print(("PASS " if cond else "FAIL ") + name + ((" | " + str(extra)) if extra else ""))


def shot(page, name):
    page.screenshot(path=os.path.join(SHOTS, name + ".png"), full_page=False)


def main():
    with sync_playwright() as p:
        browser = launch_browser(p)
        ctx = browser.new_context(viewport={"width": 1280, "height": 840}, permissions=["clipboard-read", "clipboard-write"])
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append("pageerror: " + str(e)))
        page.on("console", lambda m: errors.append("console: " + m.text) if m.type == "error" else None)

        # 1) 空态：没有角色时提示去设置
        page.goto(BASE)
        page.wait_for_timeout(700)
        shot(page, "01_initial")
        check("初始页面无 JS 报错", not errors, errors[:2])

        # 2) 角色设置：填 3 个 mock 角色 → 保存并检测 → 全绿
        page.click("#btnConfig")
        page.wait_for_selector("#configList .role-card")
        cards = page.query_selector_all("#configList .role-card")
        check("默认 3 个角色", len(cards) == 3, len(cards))
        for i, card in enumerate(cards):
            card.query_selector(".f-base").fill(MOCK)
            card.query_selector(".f-model").fill("mock-model")
            card.query_selector(".f-key").fill("sk-good-%d" % i)
        # 检查密钥默认是 password + 可切换明文
        page.click("#configList .role-card .eye-btn")
        ktype = page.eval_on_selector("#configList .role-card .f-key", "el => el.type")
        check("密钥默认为圆点，点显示可变明文", ktype == "text", ktype)
        page.click("#configList .role-card .eye-btn")
        shot(page, "02_config_filled")
        page.click("#btnSaveRoles")
        page.wait_for_function("document.querySelectorAll('#configList .conn-chip .ok').length >= 3", timeout=20000)
        page.wait_for_timeout(400)
        shot(page, "03_config_connected")
        ok_count = page.eval_on_selector_all("#configList .conn-chip .ok", "els => els.length")
        check("3 个角色全部显示已连接", ok_count == 3, ok_count)

        # 3) 复制一份角色
        before = page.eval_on_selector_all("#configList .role-card", "els => els.length")
        page.click("#configList .role-card .dup-btn")
        page.wait_for_function("document.querySelectorAll('#configList .role-card').length === %d" % (before + 1), timeout=15000)
        page.wait_for_function("document.querySelectorAll('#configList .conn-chip .ok').length >= 4", timeout=20000)
        shot(page, "04_config_duplicated")
        # 删除刚复制的那个
        page.click("#configList .role-card:last-child .del-btn")
        page.click("#btnSaveRoles")
        page.wait_for_function("document.querySelectorAll('#configList .conn-chip .ok').length >= 3", timeout=20000)
        page.wait_for_timeout(300)
        page.click("#btnCloseConfig")
        page.wait_for_timeout(400)
        shot(page, "05_ready")

        # 4) 新建辩论 → 跑起来，观察逐字流式
        page.click("#btnNewDebate")
        page.wait_for_selector("#newMask:not(.hidden)")
        page.fill("#newTopic", "远程办公是否应该成为默认工作方式？")
        shot(page, "06_new_debate_dialog")
        page.click("#btnStartDebate")
        page.wait_for_selector("#messages .live-msg", timeout=8000)
        page.wait_for_function("(document.querySelector('#messages .live-msg .live-text')||{}).textContent.length > 4", timeout=8000)
        t1 = page.eval_on_selector("#messages .live-msg", "el => (el.querySelector('.live-text')||{}).textContent||''")
        typing_visible = page.eval_on_selector("#messages .live-msg .typing-row", "el => !!el")
        # 轮询等待气泡文字真的再长一点（不固定等 120ms：机器快时可能已经切到下一条了）
        grew = False
        try:
            page.wait_for_function(
                "(n) => { const el = document.querySelector('#messages .live-msg .live-text'); return el && el.textContent.length > n; }",
                arg=len(t1), timeout=3000)
            grew = True
        except Exception:
            pass
        t2 = page.eval_on_selector("#messages .live-msg", "el => (el.querySelector('.live-text')||{}).textContent||''")
        shot(page, "07_streaming")
        check("流式气泡逐字增长（非整段蹦出）", grew and len(t1) < 80, "%d -> %d" % (len(t1), len(t2)))
        check("流式气泡下方有「正在输入…」", typing_visible)

        # 5) 向上翻历史：新消息不强制拉到底 + 出现「有新消息 ↓」
        page.wait_for_function(
            """() => {
                const box = document.querySelector('#messages');
                return box.scrollHeight > box.clientHeight + 220 && box.scrollTop > 120 &&
                    document.querySelectorAll('#messages .msg-row.ai:not(.live-msg)').length >= 2;
            }""", timeout=25000)
        page.eval_on_selector("#messages", "el => { el.scrollTop = 0; el.dispatchEvent(new Event('scroll')); }")
        page.wait_for_function("!document.querySelector('#newMsgPill').classList.contains('hidden')", timeout=15000)
        shot(page, "08_new_message_pill")
        check("上翻历史时出现「有新消息 ↓」", True)
        page.click("#newMsgPill")
        page.wait_for_timeout(400)
        at_bottom = page.eval_on_selector("#messages", "el => el.scrollHeight - el.scrollTop - el.clientHeight < 60")
        check("点「有新消息」回到底部", at_bottom)

        # 6) 停止 / 继续（验收 6）
        page.wait_for_selector("#btnStop:not(.hidden)")
        page.wait_for_function("document.querySelectorAll('#messages .msg-row.ai:not(.live-msg)').length >= 2", timeout=15000)
        page.click("#btnStop")
        page.wait_for_selector("#btnResume:not(.hidden)", timeout=8000)
        page.wait_for_timeout(500)
        shot(page, "09_stopped")
        msgs_before = page.eval_on_selector_all("#messages .msg-row", "els => els.length")
        check("停止后出现「继续」按钮", page.is_visible("#btnResume"))
        # 重新打开页面：应提示「上次有一场未完成的辩论」，点继续接着跑
        page.reload()
        page.wait_for_selector("#unfinishedMask:not(.hidden)", timeout=8000)
        shot(page, "09b_unfinished_prompt")
        check("重开提示上次未完成辩论", "未完成" in page.inner_text("#unfinishedText"))
        page.click("#btnResumeUnfinished")
        page.wait_for_function("document.querySelector('#progress').textContent.indexOf('已结束') >= 0", timeout=90000)
        page.wait_for_timeout(600)
        shot(page, "10_finished")
        msgs_after = page.eval_on_selector_all("#messages .msg-row", "els => els.length")
        has_verdict = page.eval_on_selector_all("#messages .verdict-card", "els => els.length") >= 1
        check("停止后继续能跑完并生成结论卡片", has_verdict and msgs_after > msgs_before, "%d -> %d" % (msgs_before, msgs_after))
        quotes = page.eval_on_selector_all("#messages .quote", "els => els.map(e => e.textContent.trim())")
        check("消息带浅色引用行（回复 #id）", len(quotes) >= 5, quotes[:2])
        check("引用行包含编号", any("#" in q for q in quotes))
        sys_msgs = page.eval_on_selector_all("#messages .sys-row .sys-text", "els => els.map(e => e.textContent)")
        check("系统消息宣布阶段并点名", any("立论阶段" in s and "@" in s for s in sys_msgs), sys_msgs[:2])

        # 7) 点击消息复制
        page.eval_on_selector("#messages .msg-row.ai .bubble", "el => el.click()")
        page.wait_for_timeout(300)
        toast_txt = page.eval_on_selector("#toast", "el => el.textContent")
        check("点击消息可复制（toast 提示）", "已复制" in toast_txt, toast_txt)

        # 8) 改错一个 Key → 未连接 + 原因；其余照常（验收 2）
        page.click("#btnConfig")
        page.wait_for_selector("#configList .role-card")
        cards = page.query_selector_all("#configList .role-card")
        bad_idx = None
        for i, card in enumerate(cards):
            name = card.query_selector(".name-input").input_value()
            if name == "质疑者":
                bad_idx = i
                card.query_selector(".f-key").fill("sk-bad-wrong-key")
        check("找到「质疑者」角色", bad_idx is not None)
        page.click("#btnSaveRoles")
        page.wait_for_function(
            "document.querySelectorAll('#configList .conn-chip .reason').length >= 1", timeout=20000)
        page.wait_for_timeout(500)
        shot(page, "11_config_one_bad_key")
        reason = page.evaluate("""() => {
            const cards=[...document.querySelectorAll('#configList .role-card')];
            const bad=cards.find(c=>c.querySelector('.name-input').value==='质疑者');
            return bad ? bad.querySelector('.conn-chip .reason').textContent : '';
        }""")
        oks = page.eval_on_selector_all("#configList .conn-chip .ok", "els => els.length")
        check("错 Key 角色显示未连接并给出原因", ("密钥错误" in reason), reason)
        check("另外两个角色仍已连接", oks == 2, oks)
        page.click("#btnCloseConfig")
        page.wait_for_timeout(300)

        # 跑一轮，验证其余角色照常完成
        page.click("#btnNewDebate")
        page.fill("#newTopic", "错 Key 角色应被跳过，其余照常？")
        page.click("#btnStartDebate")
        page.wait_for_function("document.querySelector('#newMask').classList.contains('hidden')", timeout=8000)
        page.wait_for_function("document.querySelector('#progress').textContent.indexOf('第 1/2 轮') >= 0", timeout=8000)
        page.wait_for_function("document.querySelector('#progress').textContent.indexOf('已结束') >= 0", timeout=90000)
        page.wait_for_timeout(600)
        shot(page, "12_finished_with_bad_key")
        fail_msgs = page.eval_on_selector_all("#messages .sys-text", "els => els.map(e=>e.textContent).filter(t=>t.indexOf('请求失败')>=0)")
        verdict_ok = page.eval_on_selector_all("#messages .verdict-card", "els => els.length") >= 1
        check("错 Key 角色失败被跳过且其余跑完", bool(fail_msgs) and verdict_ok, fail_msgs[:1])

        # 9) 重命名 + 导出
        page.reload()
        page.wait_for_timeout(900)
        shot(page, "13_after_reload_sessions")
        sess_count = page.eval_on_selector_all("#sessionList .sess-item", "els => els.length")
        check("重开后历史会话仍在", sess_count >= 2, sess_count)
        page.hover("#sessionList .sess-item")
        page.click("#sessionList .sess-item .sess-more")
        page.wait_for_selector("#sessMenu:not(.hidden)")
        page.click("#sessMenu .ctx-item[data-act='rename']")
        page.fill("#renameInput", "改名后的辩题")
        page.click("#btnConfirmRename")
        page.wait_for_timeout(500)
        titles = page.eval_on_selector_all("#sessionList .sess-title", "els => els.map(e=>e.textContent)")
        check("会话可重命名", "改名后的辩题" in titles, titles[:2])

        # 10) 导出 Markdown
        page.click("#btnExport")
        page.wait_for_timeout(600)
        toast_txt = page.eval_on_selector("#toast", "el => el.textContent")
        check("导出 Markdown 提示路径", "已导出" in toast_txt, toast_txt)

        check("全程无 JS 报错", not errors, errors[:3])
        shot(page, "14_final")
        browser.close()

    failed = [r for r in results if not r[1]]
    print("\n== 小结：%d 项通过 / %d 项失败 ==" % (len(results) - len(failed), len(failed)))
    if failed:
        for name, _, extra in failed:
            print("  FAIL:", name, extra)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
