# -*- coding: utf-8 -*-
"""常用服务商预设（API 地址可选列表）与本机网关扫描的验收测试。

覆盖：预设接口结构、读取模型列表（成功/失败/复用已存密钥）、本机扫描接口、
前端选择面板（分组、搜索、选中回填、建议模型、读取模型、Esc/点外关闭、深色可读）。

用法：TEST_BASE=http://127.0.0.1:8000 MOCK_BASE=http://127.0.0.1:18081/v1 python3 tests/providers_test.py
（需先启动后端 8000 与假 LLM 18081；并已安装 playwright + chromium）
"""
import os
import sys

import requests
from playwright.sync_api import sync_playwright

BASE = os.environ.get("TEST_BASE", "http://127.0.0.1:8000")
MOCK = os.environ.get("MOCK_BASE", "http://127.0.0.1:18081/v1")
SHOTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shots")
os.makedirs(SHOTS, exist_ok=True)
results = []


def check(name, cond, extra=""):
    results.append((name, bool(cond), extra))
    print(("PASS " if cond else "FAIL ") + name + ((" | " + str(extra)) if extra != "" else ""), flush=True)


def shot(page, name):
    page.screenshot(path=os.path.join(SHOTS, name + ".png"), full_page=False)


def api_checks():
    r = requests.get(BASE + "/api/providers", timeout=10)
    check("预设接口 200", r.status_code == 200, r.status_code)
    presets = r.json().get("presets") or []
    ids = [p.get("id") for p in presets]
    urls = [p.get("base_url") for p in presets]
    check("预设数量不少于 12 个", len(presets) >= 12, len(presets))
    check("含 WorkBuddy 本机网关预设", "workbuddy" in ids and any(p["base_url"].startswith("http://127.0.0.1:") for p in presets if p["id"] == "workbuddy"))
    check("预设 id 不重复", len(ids) == len(set(ids)), ids)
    check("预设 base_url 不重复", len(urls) == len(set(urls)))
    check("每项都有名称/分组/说明", all(p.get("name") and p.get("group") and p.get("note") for p in presets))
    groups = sorted({p.get("group") for p in presets})
    check("分组含官方密钥、本机网关与国内外服务", set(groups) == {"官方密钥", "本机网关", "国内服务", "海外服务"}, groups)
    ck = [p for p in presets if p.get("id") == "workbuddy_ck"]
    check("含 WorkBuddy 访问密钥直连预设", bool(ck) and ck[0]["base_url"] == "https://copilot.tencent.com/v2" and ck[0]["group"] == "官方密钥",
          [p.get("id") for p in presets][:2])
    local = [p for p in presets if p.get("local")]
    check("本机预设标记 key_optional", all(p.get("key_optional") for p in local), len(local))
    remote = [p for p in presets if not p.get("local")]
    check("远程预设均为 https", all(p["base_url"].startswith("https://") for p in remote))
    check("预设不含密钥字段", not any(k for p in presets for k in p if "key" in k and k not in ("key_optional",)))

    # 读取模型列表：正常
    r = requests.post(BASE + "/api/providers/models", json={"base_url": MOCK}, timeout=15)
    d = r.json()
    check("读取模型列表成功", r.status_code == 200 and "mock-model" in (d.get("models") or []) and not d.get("error"), d)
    # 末尾斜杠 / 带 /chat/completions 也能识别
    r2 = requests.post(BASE + "/api/providers/models", json={"base_url": MOCK + "/chat/completions"}, timeout=15)
    check("带 /chat/completions 的地址也能读模型", r2.status_code == 200 and "mock-model" in (r2.json().get("models") or []), r2.json())
    r3 = requests.post(BASE + "/api/providers/models", json={"base_url": MOCK + "/"}, timeout=15)
    check("末尾多写斜杠也能读模型", r3.status_code == 200 and "mock-model" in (r3.json().get("models") or []), r3.json())
    # 地址为空
    r = requests.post(BASE + "/api/providers/models", json={"base_url": ""}, timeout=10)
    check("空地址被拒绝", r.status_code == 400 and "地址" in r.json().get("error", ""), r.status_code)
    # 不可达地址给出友好错误
    r = requests.post(BASE + "/api/providers/models", json={"base_url": "http://127.0.0.1:19999/v1"}, timeout=15)
    d = r.json()
    check("不可达地址返回错误文案", not d.get("models") and "无法连接" in (d.get("error") or ""), (d.get("error") or "")[:40])
    # 复用已保存密钥
    st = requests.get(BASE + "/api/state", timeout=10).json()
    rid = (st.get("roles") or [{}])[0].get("id")
    roles = []
    for i, role in enumerate(st.get("roles") or []):
        item = {k: role[k] for k in ("id", "name", "color", "kind") if k in role}
        item.update(base_url=MOCK, api_key="sk-good-%d" % i, model="mock-model", price_in=0, price_out=0, channel="api")
        roles.append(item)
    requests.put(BASE + "/api/roles", json={"roles": roles}, timeout=10)
    r = requests.post(BASE + "/api/providers/models", json={"base_url": MOCK, "role_id": rid}, timeout=15)
    check("密钥框留空时可复用已保存密钥读模型", r.status_code == 200 and "mock-model" in (r.json().get("models") or []), r.json())

    # 本机扫描：接口可用且结构正确（无网关时返回空列表也算正常）
    r = requests.post(BASE + "/api/providers/detect-local", json={}, timeout=30)
    d = r.json()
    found = d.get("found")
    check("本机扫描接口返回列表", r.status_code == 200 and isinstance(found, list), d)
    check("扫描结果字段完整", all(set(x) >= {"base_url", "label", "models", "auth_required"} for x in found), found)


def ui_checks():
    with sync_playwright() as p:
        exe = "/usr/bin/chromium" if os.path.exists("/usr/bin/chromium") else None
        browser = p.chromium.launch(executable_path=exe, args=["--no-sandbox"]) if exe else p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1280, "height": 860})
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append("pageerror: " + str(e)))
        page.on("console", lambda m: errors.append("console: " + m.text) if m.type == "error" else None)
        page.goto(BASE)
        page.wait_for_timeout(800)
        page.click("#btnConfig")
        page.wait_for_selector("#configList .role-card")

        page.click("#configList .role-card:first-child .prov-btn")
        page.wait_for_selector("#provPop:not(.hidden) .prov-item")
        n = page.eval_on_selector_all("#provPop .prov-item", "els => els.length")
        check("地址面板打开并列出全部预设 + 自定义项", n >= 13, n)
        txt = page.inner_text("#provPop")
        check("面板按分组展示", "本机网关" in txt and "国内服务" in txt and "海外服务" in txt)
        check("面板含扫描本机按钮", "扫描本机网关" in txt)
        shot(page, "prov_01_light")

        # 搜索：多关键词同时命中
        page.fill("#provPop .prov-search", "workbuddy")
        page.wait_for_timeout(150)
        t = page.inner_text("#provPop")
        check("搜索 workbuddy 只留本机网关项", "WorkBuddy" in t and "DeepSeek" not in t, t[:80])
        page.fill("#provPop .prov-search", "127.0.0.1")
        page.wait_for_timeout(150)
        n_local = page.eval_on_selector_all("#provPop .prov-item[data-id]", "els => els.length")
        check("按地址搜索可筛出本机预设", n_local >= 3, n_local)

        # 选中预设：回填地址、标签、说明、建议模型
        page.fill("#provPop .prov-search", "deepseek")
        page.wait_for_timeout(150)
        page.click("#provPop .prov-item:has-text('DeepSeek 官方')")
        page.wait_for_timeout(250)
        card = page.query_selector("#configList .role-card:first-child")
        check("选中预设回填 base_url", card.query_selector(".f-base").input_value() == "https://api.deepseek.com/v1", card.query_selector(".f-base").input_value())
        check("选中后自动带出建议模型", card.query_selector(".f-model").input_value() == "deepseek-chat", card.query_selector(".f-model").input_value())
        tag = page.eval_on_selector("#configList .role-card:first-child .prov-tag", "el => el.textContent")
        note = page.eval_on_selector("#configList .role-card:first-child .prov-note", "el => el.textContent")
        check("标题旁显示已选服务商", "DeepSeek" in tag, tag)
        check("说明区显示取密钥位置与建议模型", "platform.deepseek.com" in note and "deepseek-chat" in note, note[:60])
        check("面板选中后自动收起", page.eval_on_selector("#provPop", "el => el.classList.contains('hidden')"))
        shot(page, "prov_02_selected")

        # 建议模型 chip 可点击填入
        page.click("#configList .role-card:first-child .model-chip:has-text('deepseek-reasoner')")
        check("点建议模型 chip 填入模型名", card.query_selector(".f-model").input_value() == "deepseek-reasoner")

        # 手改模型名后换服务商：保留用户自填的模型名
        card.query_selector(".f-model").fill("my-custom-model")
        page.wait_for_timeout(150)
        page.click("#configList .role-card:first-child .prov-btn")
        page.wait_for_selector("#provPop:not(.hidden) .prov-item")
        page.click("#provPop .prov-item:has-text('OpenAI')")
        page.wait_for_timeout(200)
        check("手填过的模型名换服务商时不被覆盖", card.query_selector(".f-model").input_value() == "my-custom-model", card.query_selector(".f-model").input_value())
        check("换服务商后地址已更新", card.query_selector(".f-base").input_value() == "https://api.openai.com/v1", card.query_selector(".f-base").input_value())

        # 手动改地址：提示区隐藏（自定义地址不显示别家说明）
        card.query_selector(".f-base").fill(MOCK)
        page.wait_for_timeout(200)
        check("手改地址后隐藏预设说明", "hidden" in (card.query_selector(".prov-note").get_attribute("class") or ""))

        # 读取模型 → 下拉选择
        card.query_selector(".model-btn").click()
        page.wait_for_selector("#configList .role-card:first-child .model-select:not(.hidden)", timeout=10000)
        opts = page.eval_on_selector_all("#configList .role-card:first-child .model-select option", "els => els.map(e => e.value)")
        check("读取模型列出接口返回值", "mock-model" in opts, opts)
        page.select_option("#configList .role-card:first-child .model-select", "mock-model")
        check("从下拉选模型后写入输入框", card.query_selector(".f-model").input_value() == "mock-model")
        shot(page, "prov_03_models")

        # 扫描本机（没有网关时应给出明确提示，不报错）
        page.click("#configList .role-card:nth-child(2) .prov-btn")
        page.wait_for_selector("#provPop:not(.hidden)")
        page.click("#provPop .prov-scan-btn")
        page.wait_for_function("!/正在扫描/.test(document.querySelector('#provPop .prov-scan-hint').textContent)", timeout=15000)
        hint = page.inner_text("#provPop .prov-scan-hint")
        check("扫描结束后给出结果提示", ("没发现本机网关" in hint) or ("找到" in hint), hint)

        # 自定义项：关闭面板并聚焦输入框
        page.click("#provPop .prov-custom")
        page.wait_for_timeout(150)
        focused = page.evaluate("document.activeElement && document.activeElement.className")
        check("点自定义后收起面板并聚焦地址框", page.eval_on_selector("#provPop", "el => el.classList.contains('hidden')") and "f-base" in (focused or ""), focused)

        # Esc 关闭，且不会把角色设置弹窗一起关掉
        page.click("#configList .role-card:first-child .prov-btn")
        page.wait_for_selector("#provPop:not(.hidden)")
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)
        check("Esc 收起地址面板", page.eval_on_selector("#provPop", "el => el.classList.contains('hidden')"))
        check("Esc 不会连带关掉角色设置弹窗", not page.eval_on_selector("#configMask", "el => el.classList.contains('hidden')"))

        # 点面板外关闭
        page.click("#configList .role-card:first-child .prov-btn")
        page.wait_for_selector("#provPop:not(.hidden)")
        page.mouse.click(640, 120)
        page.wait_for_timeout(150)
        check("点空白处收起地址面板", page.eval_on_selector("#provPop", "el => el.classList.contains('hidden')"))

        # 深色模式
        page.evaluate("document.documentElement.setAttribute('data-theme', 'dark')")
        page.click("#configList .role-card:first-child .prov-btn")
        page.wait_for_selector("#provPop:not(.hidden)")
        shot(page, "prov_04_dark")
        page.keyboard.press("Escape")
        page.evaluate("document.documentElement.setAttribute('data-theme', 'light')")
        check("地址面板操作全程无 JS 报错", not errors, errors[:2])
        browser.close()


def main():
    api_checks()
    ui_checks()
    failed = [r for r in results if not r[1]]
    print("\n== 小结：%d 项通过 / %d 项失败 ==" % (len(results) - len(failed), len(failed)))
    if failed:
        for name, _, extra in failed:
            print("  FAIL:", name, extra)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
