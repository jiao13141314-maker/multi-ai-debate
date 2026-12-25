# -*- coding: utf-8 -*-
"""外观设置（主题/字号/字体/文字色/壁纸）、角色头像、提示词接入两通道、在线接入等待条的验收。

用法：TEST_BASE=http://127.0.0.1:8000 MOCK_BASE=http://127.0.0.1:18081/v1 python3 tests/look_test.py
"""
import base64
import os
import tempfile
import time

import requests
from playwright.sync_api import sync_playwright
from pw_util import launch_browser

BASE = os.environ.get("TEST_BASE", "http://127.0.0.1:8000")
MOCK = os.environ.get("MOCK_BASE", "http://127.0.0.1:18081/v1")
results = []

PNG_B64 = ("iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAYAAADED76LAAAAHUlEQVQoz2NkYGD4z0AEYBxV"
           "SFDIqEKGhoaG/wEA8fQH/Rk4CqkAAAAASUVORK5CYII=")


def check(name, cond, extra=""):
    results.append((name, bool(cond), extra))
    print(("PASS " if cond else "FAIL ") + name + ((" | " + str(extra)) if extra != "" else ""), flush=True)


def mk_png():
    p = os.path.join(tempfile.gettempdir(), "look_test_avatar.png")
    with open(p, "wb") as f:
        f.write(base64.b64decode(PNG_B64))
    return p


def seed_roles(prompt_last=False):
    roles = requests.get(BASE + "/api/state").json()["roles"]
    out = []
    for i, r in enumerate(roles):
        y = {k: r[k] for k in ("id", "name", "color", "kind") if k in r}
        y.update(base_url=MOCK, api_key="sk-good-%d" % i, model="mock-model",
                 price_in=0, price_out=0, channel="api")
        out.append(y)
    if prompt_last and len(out) >= 3:
        out[-1]["channel"] = "prompt"
    resp = requests.post(BASE + "/api/roles", json={"roles": out})
    assert resp.status_code == 200, resp.text
    requests.post(BASE + "/api/roles/check-all")
    return out


def api_tests():
    # ---------- 设置校验 ----------
    r = requests.post(BASE + "/api/settings", json={"theme": "dark", "font_size": 17, "font_family": "kaiti",
                                                    "text_color": "#123456", "wallpaper": "aurora",
                                                    "wallpaper_dim": 35})
    st = r.json().get("settings") or {}
    check("设置接口保存外观字段", r.status_code == 200 and st.get("theme") == "dark" and st.get("font_size") == 17
          and st.get("font_family") == "kaiti" and st.get("text_color") == "#123456"
          and st.get("wallpaper") == "aurora" and st.get("wallpaper_dim") == 35, st)
    bad = requests.post(BASE + "/api/settings", json={"theme": "neon"})
    check("非法主题返回 400", bad.status_code == 400, bad.text[:60])
    bad = requests.post(BASE + "/api/settings", json={"text_color": "red;background:url(x)"})
    check("非法文字颜色返回 400", bad.status_code == 400, bad.text[:60])
    bad = requests.post(BASE + "/api/settings", json={"font_family": "comic"})
    check("非法字体返回 400", bad.status_code == 400, bad.text[:60])
    clamped = requests.post(BASE + "/api/settings", json={"font_size": 999}).json()["settings"]
    check("字号超范围被夹到 20", clamped.get("font_size") == 20, clamped.get("font_size"))
    clamped = requests.post(BASE + "/api/settings", json={"wallpaper_dim": -5}).json()["settings"]
    check("壁纸淡化负数被夹到 0", clamped.get("wallpaper_dim") == 0, clamped.get("wallpaper_dim"))
    requests.post(BASE + "/api/settings", json={"theme": "light", "font_size": 14, "font_family": "system",
                                                "text_color": "", "wallpaper": "none", "wallpaper_dim": 55})

    # ---------- 头像 ----------
    roles = seed_roles(False)
    rid = roles[0]["id"]
    data_url = "data:image/png;base64," + PNG_B64
    r = requests.post(BASE + "/api/avatars/%s" % rid, json={"data_url": data_url})
    check("上传头像成功并返回带版本号的地址", r.status_code == 200 and "/api/avatars/%s?v=" % rid in (r.json().get("avatar_url") or ""),
          r.json().get("avatar_url"))
    g = requests.get(BASE + "/api/avatars/%s" % rid)
    check("读取头像返回图片", g.status_code == 200 and g.headers.get("content-type", "").startswith("image/") and len(g.content) > 20,
          (g.status_code, g.headers.get("content-type")))
    bad = requests.post(BASE + "/api/avatars/%s" % rid, json={"data_url": "data:text/html;base64,PHNjcmlwdD"})
    check("非图片 data_url 被拒绝（400）", bad.status_code == 400, bad.text[:60])
    pub = [x for x in requests.get(BASE + "/api/state").json()["roles"] if x["id"] == rid][0]
    check("角色公开信息带 has_avatar/avatar_url", pub.get("has_avatar") is True and pub.get("avatar_url"), pub.get("avatar_url"))
    # 路径穿越尝试
    trav = requests.get(BASE + "/api/avatars/..%2F..%2Fconfig")
    check("头像接口拒绝路径穿越", trav.status_code in (404, 400), trav.status_code)
    d = requests.delete(BASE + "/api/avatars/%s" % rid)
    check("清除头像成功", d.status_code == 200 and not d.json()["role"].get("avatar_url"), d.json()["role"].get("avatar_url"))
    check("清除后头像接口 404", requests.get(BASE + "/api/avatars/%s" % rid).status_code == 404)

    # ---------- 壁纸 ----------
    r = requests.post(BASE + "/api/settings/wallpaper", json={"data_url": data_url})
    check("上传自定义壁纸后 wallpaper=custom", r.status_code == 200 and r.json()["settings"]["wallpaper"] == "custom",
          r.json().get("settings", {}).get("wallpaper"))
    g = requests.get(BASE + "/api/wallpaper")
    check("读取壁纸返回图片", g.status_code == 200 and len(g.content) > 20, g.status_code)
    bad = requests.post(BASE + "/api/settings/wallpaper", json={"data_url": "data:image/png;base64,@@@"})
    check("损坏的壁纸数据被拒绝", bad.status_code == 400, bad.text[:50])
    d = requests.delete(BASE + "/api/settings/wallpaper")
    check("删除壁纸回到 none", d.status_code == 200 and d.json()["settings"]["wallpaper"] == "none")

    # ---------- 提示词通道（后端流程） ----------
    roles = seed_roles(True)
    prompt_rid = roles[-1]["id"]
    conn = [x for x in requests.get(BASE + "/api/state").json()["roles"] if x["id"] == prompt_rid][0]
    check("在线接入角色检测结果为在线接入", conn.get("conn_status") == "connected" and "在线接入" in (conn.get("conn_detail") or ""),
          (conn.get("conn_status"), conn.get("conn_detail")))
    r = requests.post(BASE + "/api/sessions", json={"topic": "在线接入能不能用", "rounds": 2, "max_chars": 70})
    sid = r.json()["current"]

    def wait_status(sid_, wanted, timeout=60):
        t0 = time.time()
        s = None
        while time.time() - t0 < timeout:
            s = requests.get(BASE + "/api/sessions/%s" % sid_).json()["session"]
            if s["status"] in wanted:
                return s
            time.sleep(0.3)
        return s

    s = wait_status(sid, ("waiting", "finished"))
    aw = s.get("awaiting") or {}
    check("轮到在线接入角色时会话进入 waiting", s["status"] == "waiting" and aw.get("role_id") == prompt_rid,
          (s["status"], aw.get("name")))
    prompt = aw.get("prompt") or ""
    prev_ai_texts = [m.get("text", "") for m in s["messages"] if m.get("type") == "ai"]
    check("在线接入第一轮立论提示词含辩题/任务且不泄漏前文",
          all(k in prompt for k in ("在线接入能不能用", "【这一轮你的任务】", "只输出你的发言正文"))
          and "【此前的发言记录】" not in prompt
          and not any(len(t) >= 12 and t[:12] in prompt for t in prev_ai_texts),
          prompt[:120].replace("\n", " "))
    bad = requests.post(BASE + "/api/sessions/%s/inject" % sid, json={"text": ""})
    check("空回答被拒绝（400）", bad.status_code == 400, bad.text[:60])
    ok = requests.post(BASE + "/api/sessions/%s/inject" % sid, json={"text": "第一段被质疑了，我接受并修改：把在线接入作为兜底。"})
    check("提交粘贴回答返回 200", ok.status_code == 200, ok.status_code)

    # 第二轮会遇到 cross / rebuttal 的手动步骤，逐次提交直到结束
    guard = 0
    later_has_history = False
    while guard < 8:
        guard += 1
        s = wait_status(sid, ("waiting", "finished"), 60)
        if s["status"] == "finished":
            break
        aw2 = s.get("awaiting") or {}
        if aw2.get("phase") != "opening" and "【此前的发言记录】" in (aw2.get("prompt") or ""):
            later_has_history = True
        requests.post(BASE + "/api/sessions/%s/inject" % sid, json={"text": "质疑 #3（提议者）：你的方案在小团队里成本更高，怎么解释？"})
    ai = [m for m in s["messages"] if m["type"] == "ai"]
    manual = [m for m in ai if m.get("manual")]
    check("手动粘贴的发言全部落成 AI 消息并跑完", s["status"] == "finished" and len(manual) >= 3, (s["status"], len(manual)))
    check("手动消息带 manual 标记且无用量", all(m.get("manual") and not m.get("usage") for m in manual), len(manual))
    check("在线接入后续阶段的提示词才带此前发言记录", later_has_history)

    # waiting 时停止 → 回滚并暂停；继续 → 重新进入等待
    r = requests.post(BASE + "/api/sessions", json={"topic": "等待中停止", "rounds": 1, "max_chars": 60})
    sid2 = r.json()["current"]
    s = wait_status(sid2, ("waiting",))
    before = s.get("step_index")
    st = requests.post(BASE + "/api/sessions/%s/stop" % sid2)
    s = st.json()["session"]
    check("等待中停止会清掉 awaiting 并暂停", s["status"] == "paused" and not s.get("awaiting"), s["status"])
    check("停止后步数回滚到等待的那一步", s.get("step_index") == before - 1, (s.get("step_index"), before))
    r = requests.post(BASE + "/api/sessions/%s/inject" % sid2, json={"text": "迟到的回答"})
    check("暂停后不能再提交旧回答（400）", r.status_code == 400, r.text[:50])
    requests.post(BASE + "/api/sessions/%s/resume" % sid2)
    s = wait_status(sid2, ("waiting", "finished"))
    check("继续后重新进入等待同一角色", s["status"] == "waiting" and (s.get("awaiting") or {}).get("role_id") == prompt_rid,
          s["status"])
    r = requests.post(BASE + "/api/sessions/%s/inject" % sid2, json={"skip": True})
    check("跳过这一步行之有效", r.status_code == 200, r.status_code)
    s = wait_status(sid2, ("finished",), 60)
    sys_txt = " ".join(m.get("text", "") for m in s["messages"] if m["type"] == "system")
    check("跳过后写入系统提示并跑完", s["status"] == "finished" and "跳过" in sys_txt, sys_txt[-40:])


def ui_tests(png):
    errors = []
    with sync_playwright() as p:
        browser = launch_browser(p)
        ctx = browser.new_context(viewport={"width": 1320, "height": 880})
        page = ctx.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        base_roles = seed_roles(False)
        requests.post(BASE + "/api/settings", json={"theme": "light", "font_size": 14, "font_family": "system",
                                                    "text_color": "", "wallpaper": "none", "wallpaper_dim": 55})
        page.goto(BASE)
        page.wait_for_selector("#messages", timeout=15000)
        page.wait_for_timeout(500)

        # ---------- 外观弹窗 ----------
        page.click("#btnAppear")
        page.wait_for_selector("#appearMask:not(.hidden)")
        page.wait_for_timeout(200)
        check("顶栏「外观」能打开设置弹窗", page.is_visible("#appearMask"))
        check("默认主题为白天", page.evaluate("document.documentElement.getAttribute('data-theme')") == "light",
              page.evaluate("document.documentElement.getAttribute('data-theme')"))

        page.click("#themeSeg button[data-theme='dark']")
        page.wait_for_timeout(500)
        check("切黑夜主题立即生效", page.evaluate("document.documentElement.getAttribute('data-theme')") == "dark",
              page.evaluate("document.documentElement.getAttribute('data-theme')"))
        check("主题已写入后端设置", requests.get(BASE + "/api/state").json()["settings"]["theme"] == "dark")

        page.evaluate("""() => {
            const el = document.querySelector('#fsRange');
            el.value = '18';
            el.dispatchEvent(new Event('input', { bubbles: true }));
        }""")
        page.wait_for_timeout(450)
        scale = page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--fs-scale').trim()")
        check("拖动字号改变 --fs-scale", scale and abs(float(scale) - 18 / 14) < 0.02, scale)
        bubble_fs = page.evaluate("parseFloat(getComputedStyle(document.querySelector('.ap-pv-bubble')).fontSize)")
        check("预览气泡字号随设置变大", bubble_fs >= 17.5, bubble_fs)

        page.select_option("#fontFamily", "kaiti")
        page.wait_for_timeout(450)
        check("切换字体写入 data-font", page.evaluate("document.documentElement.getAttribute('data-font')") == "kaiti",
              page.evaluate("document.documentElement.getAttribute('data-font')"))
        css_font = page.evaluate("getComputedStyle(document.body).fontFamily")
        check("字体栈包含 KaiTi/楷体", ("KaiTi" in css_font or "Kaiti" in css_font or "楷体" in css_font), css_font[:60])

        page.evaluate("""() => {
            const el = document.querySelector('#textColor');
            el.value = '#ff5500';
            el.dispatchEvent(new Event('input', { bubbles: true }));
        }""")
        page.wait_for_timeout(450)
        tcol = page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--text').trim()")
        check("自定义文字颜色写入 --text", tcol.lower() == "#ff5500", tcol)

        page.click("#wpList .wp-item[data-wp='aurora']")
        page.wait_for_timeout(450)
        wpimg = page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--wp-image')")
        check("选择内置壁纸后 --wp-image 为渐变", "gradient" in wpimg, wpimg[:60])
        wpmask = page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--wp-mask')")
        check("壁纸遮罩随主题变色（深色）", "14,20,28" in wpmask, wpmask)

        # 自定义壁纸上传播放
        with page.expect_file_chooser() as fc:
            page.click("#wpList .wp-item[data-wp='custom']")
        fc.value.set_files(png)
        page.wait_for_function("getComputedStyle(document.documentElement).getPropertyValue('--wp-image').indexOf('/api/wallpaper') >= 0",
                               timeout=15000)
        check("上传自定义壁纸后 --wp-image 指向 /api/wallpaper",
              True, page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--wp-image')")[:70])
        check("后端 wallpaper=custom", requests.get(BASE + "/api/state").json()["settings"]["wallpaper"] == "custom")

        # 刷新后仍保持
        page.reload()
        page.wait_for_selector("#messages", timeout=15000)
        page.wait_for_timeout(600)
        check("刷新后主题保持黑夜", page.evaluate("document.documentElement.getAttribute('data-theme')") == "dark")
        check("刷新后字号保持 18", abs(float(page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--fs-scale')")) - 18 / 14) < 0.02)
        check("刷新后自定义壁纸仍在", "/api/wallpaper" in page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--wp-image')"))

        # 恢复默认
        page.click("#btnAppear")
        page.wait_for_selector("#appearMask:not(.hidden)")
        page.click("#btnResetAppear")
        page.wait_for_timeout(600)
        check("恢复默认外观回到白天/14px/无壁纸",
              page.evaluate("document.documentElement.getAttribute('data-theme')") == "light"
              and page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--wp-image')").strip() == "none"
              and page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--fs-scale')").strip() in ("1", "1.0"),
              (page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--wp-image')"),
               page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--fs-scale')")))
        page.click("#btnCloseAppear2")
        page.wait_for_timeout(200)

        # ---------- 角色头像 ----------
        page.click("#btnConfig")
        page.wait_for_selector("#configList .role-card")
        page.wait_for_timeout(200)
        with page.expect_file_chooser() as fc2:
            page.click("#configList .role-card:first-child .avatar")
        fc2.value.set_files(png)
        page.wait_for_selector("#configList .role-card:first-child .avatar.has-img img", timeout=15000)
        check("角色卡上传头像后显示图片头像", page.eval_on_selector("#configList .role-card:first-child .avatar", "el => !!el.querySelector('img')"))
        page.wait_for_timeout(400)
        check("成员条头像同步为图片", page.eval_on_selector_all("#membersBar .avatar img", "els => els.length") >= 1,
              page.eval_on_selector_all("#membersBar .avatar img", "els => els.length"))
        page.click("#configList .role-card:first-child .av-clear")
        page.wait_for_timeout(700)
        check("清除头像回到首字色块",
              page.eval_on_selector("#configList .role-card:first-child .avatar", "el => !el.classList.contains('has-img')"))

        # ---------- 接入新角色（两种通道） ----------
        page.click("#btnJoinRole")
        page.wait_for_selector("#promptMask:not(.hidden)")
        jp = page.input_value("#joinPrompt")
        check("通道一提示词含数据目录与配置文件名", "config.json" in jp and "roles" in jp and "api_key" in jp and "channel" in jp, jp[:60])
        check("通道一提示词列出当前角色", "提议者" in jp, jp[jp.find("现有角色"):][:80].replace("\n", " "))
        page.click("#promptTabs .tab[data-tab='online']")
        page.wait_for_timeout(150)
        check("切到通道二显示在线接入说明", page.is_visible("#paneOnline") and not page.is_visible("#paneAuto"))
        page.click("#btnAddOnlineRole")
        page.wait_for_timeout(400)
        check("通道二能新建在线接入角色卡片", page.eval_on_selector_all("#configList .role-card.prompt-role", "els => els.length") == 1,
              page.eval_on_selector_all("#configList .role-card.prompt-role", "els => els.length"))
        check("在线接入角色的 API 字段区被隐藏", page.eval_on_selector("#configList .role-card.prompt-role .role-fields", "el => el.classList.contains('hidden')"))

        # 通道一：粘贴 JSON 自动填入
        page.click("#btnJoinRole")
        page.wait_for_selector("#promptMask:not(.hidden)")
        page.fill("#joinJson", '```json\n{"roles":[{"name":"JSON角色","base_url":"%s","model":"mock-model","api_key":"sk-good-7","kind":"critic"}]}\n```' % MOCK)
        page.click("#btnParseJoinJson")
        page.wait_for_timeout(500)
        names = page.eval_on_selector_all("#configList .role-card .name-input", "els => els.map(e => e.value)")
        check("粘贴 JSON 后自动填入新角色", "JSON角色" in names, names)
        check("解析后回到角色设置弹窗", page.is_visible("#configMask") and not page.is_visible("#promptMask"))

        # 保存后后端生效（此时 5 个角色：3 原始 + 在线角色 + JSON角色）
        page.click("#btnSaveRoles")
        page.wait_for_timeout(2500)
        saved = requests.get(BASE + "/api/state").json()["roles"]
        check("保存后角色列表含两种通道的新角色",
              len(saved) == 5 and any(r["channel"] == "prompt" for r in saved) and any(r["name"] == "JSON角色" for r in saved),
              [(r["name"], r.get("channel")) for r in saved])
        page.click("#btnCloseConfig")
        page.wait_for_timeout(200)
        # 恢复成最初的 3 个角色（去掉刚才为测试通道新增的两个）
        requests.post(BASE + "/api/roles", json={"roles": base_roles})

        # ---------- 在线接入等待条（界面） ----------
        seed_roles(True)   # 第三个角色改为 prompt 通道
        r = requests.post(BASE + "/api/sessions", json={"topic": "界面上粘贴回答", "rounds": 1, "max_chars": 60})
        sid = r.json()["current"]
        page.evaluate("(sid) => fetch('/api/sessions/' + sid + '/select', {method: 'POST'})", sid)
        page.wait_for_timeout(500)
        page.reload()
        page.wait_for_selector("#awaitBar:not(.hidden)", timeout=30000)
        who = page.inner_text("#awaitWho")
        check("等待条出现并显示角色名", "等待 @" in who, who)
        check("等待条预览显示提示词开头", len(page.inner_text("#awaitPreview")) > 30, page.inner_text("#awaitPreview")[:50])
        page.click("#btnCopyAwait")
        page.wait_for_timeout(300)
        check("点「复制提示词」给出复制提示", "复制" in page.inner_text("#toast"), page.inner_text("#toast"))
        page.fill("#awaitText", "我把网页 AI 的回答贴回来了：这个方案在小团队里成本更高。")
        page.click("#btnSubmitAwait")
        page.wait_for_function("document.querySelector('#awaitBar').classList.contains('hidden')", timeout=20000)
        page.wait_for_timeout(900)
        texts = page.eval_on_selector_all("#messages .msg-row.ai .bubble", "els => els.map(e => e.textContent)")
        check("提交后回答出现在消息流里", any("贴回来了" in t for t in texts), len(texts))

        # 停止/继续按钮可见性：waiting 时不显示继续
        page.wait_for_timeout(600)
        check("等待状态下不显示「继续」按钮（由等待条接管）", not page.is_visible("#btnResume"))

        # 截图留档
        page.screenshot(path=os.path.join(os.path.dirname(os.path.abspath(__file__)), "shots", "16_await_bar.png"))
        page.click("#btnAppear")
        page.wait_for_selector("#appearMask:not(.hidden)")
        page.click("#themeSeg button[data-theme='dark']")
        page.wait_for_timeout(600)
        page.screenshot(path=os.path.join(os.path.dirname(os.path.abspath(__file__)), "shots", "17_appearance_dark.png"))
        page.click("#themeSeg button[data-theme='light']")
        page.wait_for_timeout(500)
        page.click("#btnCloseAppear2")

        check("全程无 JS 报错", not errors, errors[:3])
        browser.close()

    # 收尾：把在线接入的会话跑完，恢复 3 个 API 角色与默认外观，避免影响其它测试
    for _ in range(6):
        cur = requests.get(BASE + "/api/sessions/%s" % sid).json()["session"]
        if cur["status"] == "finished":
            break
        if cur["status"] == "waiting":
            requests.post(BASE + "/api/sessions/%s/inject" % sid, json={"skip": True})
        elif cur["status"] == "paused":
            requests.post(BASE + "/api/sessions/%s/resume" % sid)
        time.sleep(0.6)
    requests.post(BASE + "/api/settings", json={"theme": "light", "font_size": 14, "font_family": "system",
                                                "text_color": "", "wallpaper": "none", "wallpaper_dim": 55})
    seed_roles(False)


def main():
    png = mk_png()
    api_tests()
    ui_tests(png)
    ok = sum(1 for _, c, _ in results if c)
    print("\n== 小结：%d 项通过 / %d 项失败 ==" % (ok, len(results) - ok))
    raise SystemExit(0 if ok == len(results) else 1)


if __name__ == "__main__":
    main()
