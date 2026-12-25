# -*- coding: utf-8 -*-
"""更新源自选 / 多个自定义源 / 自动选最快源 / 测速 的验收测试。

自己起一个假 GitHub（tests/mock_github.py，含 slow 慢源）和一个带 DEBATE_GITHUB_API 的程序实例，
不依赖外网、也不依赖先跑别的测试脚本。

用法：python tests/update_sources_test.py
"""
import hashlib
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

results = []


def check(name, cond, extra=""):
    results.append((name, bool(cond), extra))
    print(("PASS " if cond else "FAIL ") + name + ((" | " + str(extra)) if extra != "" else ""), flush=True)


def free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def wait_http(url, timeout=25.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = requests.get(url, timeout=2)
            if r.status_code < 500:
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


def wait_download(base, timeout=25.0):
    deadline = time.time() + timeout
    st = {}
    while time.time() < deadline:
        st = requests.get(base + "/api/update/progress", timeout=5).json()
        if st.get("state") in ("done", "error"):
            return st
        time.sleep(0.15)
    return st


def settings(base):
    return requests.get(base + "/api/state", timeout=5).json()["settings"]


def wait_setting(base, key, want, timeout=10.0):
    deadline = time.time() + timeout
    val = None
    while time.time() < deadline:
        val = settings(base).get(key)
        if val == want:
            return True
        time.sleep(0.2)
    return False


# ----------------------------------------------------------------- 接口


def api_checks(base):
    from app import version

    st = settings(base)
    check("默认开启自动选源", st.get("update_auto") is True, st.get("update_auto"))
    check("默认没有自定义源", st.get("update_sources") == [], st.get("update_sources"))

    v = requests.get(base + "/api/version", timeout=5).json()
    check("版本接口带默认源与候选列表",
          v.get("default_repo") == version.UPDATE_REPO and v.get("selected") == version.UPDATE_REPO
          and v.get("sources") == [version.UPDATE_REPO] and v.get("auto") is True, v)

    # 添加自定义源：URL 规范化 + 去重
    r = requests.post(base + "/api/settings", timeout=5,
                      json={"update_sources": ["foo/normal", "https://github.com/foo/uptodate.git", "foo/normal"]})
    check("自定义源支持链接形式并自动去重",
          r.status_code == 200 and r.json()["settings"]["update_sources"] == ["foo/normal", "foo/uptodate"], r.text[:160])
    r = requests.post(base + "/api/settings", json={"update_sources": "foo/normal, bar/lmstudio"}, timeout=5)
    check("自定义源也接受逗号分隔字符串",
          r.status_code == 200 and r.json()["settings"]["update_sources"] == ["foo/normal", "bar/lmstudio"], r.text[:160])

    bad = requests.post(base + "/api/settings", json={"update_sources": ["not a repo!"]}, timeout=5)
    check("非法自定义源被拒绝并给中文提示", bad.status_code == 400 and "owner/repo" in bad.json().get("error", ""), bad.text[:120])
    too_many = requests.post(base + "/api/settings", json={"update_sources": ["a/b%d" % i for i in range(11)]}, timeout=5)
    check("自定义源超过 10 个被拒绝", too_many.status_code == 400 and "最多" in too_many.json().get("error", ""), too_many.text[:120])

    r = requests.post(base + "/api/settings", json={"update_auto": False}, timeout=5)
    check("可以关闭自动选源", r.status_code == 200 and r.json()["settings"]["update_auto"] is False)
    r = requests.post(base + "/api/settings", json={"update_auto": "true"}, timeout=5)
    check("自动选源接受字符串 true", r.status_code == 200 and r.json()["settings"]["update_auto"] is True)

    # 准备三个源：选中的坏源 + 慢源 + 正常源
    requests.post(base + "/api/settings", timeout=5,
                  json={"update_repo": "foo/slow", "update_sources": ["foo/slow", "foo/normal"], "update_auto": True})
    src = requests.get(base + "/api/update/sources", timeout=5).json()
    check("源列表接口返回候选与自动标记",
          src.get("sources") == ["foo/slow", "foo/normal"] and src.get("selected") == "foo/slow"
          and src.get("extra") == ["foo/slow", "foo/normal"] and src.get("auto") is True
          and src.get("default_repo") == version.UPDATE_REPO, src)

    # 测速：可用优先、慢源排后、坏源垫底
    requests.post(base + "/api/settings", timeout=5,
                  json={"update_repo": "foo/normal", "update_sources": ["foo/slow", "foo/missing", "foo/ratelimited"], "update_auto": True})
    t0 = time.time()
    probe = requests.post(base + "/api/update/probe", json={}, timeout=20).json()
    elapsed = time.time() - t0
    tried = probe.get("tried") or []
    repos = [x.get("repo") for x in tried]
    check("测速覆盖全部候选源", set(repos) == {"foo/normal", "foo/slow", "foo/missing", "foo/ratelimited"}, repos)
    check("测速项字段完整且带耗时",
          all(set(x) >= {"repo", "ok", "ms", "latest", "error"} and isinstance(x.get("ms"), int) for x in tried), tried[:1])
    check("测速可用源排在前面", tried and tried[0].get("ok") is True and tried[0].get("repo") != "foo/slow", repos)
    check("最快源是正常源而不是慢源", probe.get("fastest") == "foo/normal", probe.get("fastest"))
    check("不可用的源排最后并带原因", tried and tried[-1].get("ok") is False and bool(tried[-1].get("error")), tried[-1] if tried else None)
    check("并发测速没串行等（4 个源 < 2.2 秒）", elapsed < 2.2, "%.2fs" % elapsed)

    # 自动选源：选中的是慢源，自动落到快的正常源
    requests.post(base + "/api/settings", timeout=5,
                  json={"update_repo": "foo/slow", "update_sources": ["foo/slow", "foo/normal"], "update_auto": True})
    info = requests.get(base + "/api/update/check", params={"force": 1}, timeout=20).json()
    check("自动选源改用最快的源", info.get("repo") == "foo/normal" and info.get("auto") is True, (info.get("repo"), info.get("auto")))
    check("自动选源结果仍正确（有新版本 + 附件）", info.get("has_update") is True and bool(info.get("asset")), info.get("latest"))
    check("结果里带每个源的测速明细", len(info.get("tried") or []) == 2 and info.get("source_ms") is not None, info.get("tried"))
    check("html_url 指向实际使用的源", "foo/normal" in (info.get("html_url") or ""), info.get("html_url"))

    # 自动选源：选中的源挂了自动换下一个
    requests.post(base + "/api/settings", timeout=5,
                  json={"update_repo": "foo/missing", "update_sources": ["foo/missing", "foo/uptodate"], "update_auto": True})
    info = requests.get(base + "/api/update/check", params={"force": 1}, timeout=20).json()
    check("选中源不可用时自动回退到可用源", info.get("repo") == "foo/uptodate" and not info.get("error"), (info.get("repo"), info.get("error")))

    # 自动选源：全部不可用 → 合并报错，列清每个源
    requests.post(base + "/api/settings", timeout=5,
                  json={"update_repo": "foo/missing", "update_sources": ["foo/missing", "foo/ratelimited"], "update_auto": True})
    info = requests.get(base + "/api/update/check", params={"force": 1}, timeout=20).json()
    err = info.get("error") or ""
    check("全部源不可用时给出合并报错", "所有更新源都不可用" in err and "foo/missing" in err and "foo/ratelimited" in err, err[:120])

    # 关闭自动：只用选中的源，不被其它源的结果掩盖
    requests.post(base + "/api/settings", timeout=5,
                  json={"update_repo": "foo/missing", "update_sources": ["foo/missing", "foo/normal"], "update_auto": False})
    info = requests.get(base + "/api/update/check", params={"force": 1}, timeout=20).json()
    check("关闭自动后只用选中的源（坏源报错不掩盖）",
          info.get("repo") == "foo/missing" and "还没有发布版本" in (info.get("error") or "") and info.get("auto") is False,
          (info.get("repo"), info.get("error")))

    # 下载也走自动选源：选中的是慢源，实际应从正常源下
    requests.post(base + "/api/settings", timeout=5,
                  json={"update_repo": "foo/slow", "update_sources": ["foo/slow", "foo/normal"], "update_auto": True})
    dl = requests.post(base + "/api/update/download", json={}, timeout=20)
    check("自动模式下可以启动下载", dl.status_code == 200 and dl.json().get("ok") is True, dl.text[:120])
    st2 = wait_download(base)
    check("自动模式下下载完成", st2.get("state") == "done", st2.get("state"))
    if st2.get("state") == "done":
        got = hashlib.sha256(open(st2["path"], "rb").read()).hexdigest()
        sys.path.insert(0, HERE)
        import mock_github
        expect = hashlib.sha256(mock_github.PAYLOAD).hexdigest()
        check("下载内容与附件一致（sha256）", got == expect, "%s vs %s" % (got[:10], expect[:10]))

    # 恢复默认设置，方便界面测试
    back = requests.post(base + "/api/settings", timeout=5,
                         json={"update_repo": version.UPDATE_REPO, "update_sources": [], "update_auto": True})
    check("可以恢复成默认单源", back.status_code == 200 and back.json()["settings"]["update_repo"] == version.UPDATE_REPO
          and back.json()["settings"]["update_sources"] == [], back.text[:120])


# ----------------------------------------------------------------- 界面


def ui_checks(base):
    from playwright.sync_api import sync_playwright

    from app import version

    # 先塞两个自定义源，界面才有的看
    requests.post(base + "/api/settings", timeout=5,
                  json={"update_repo": version.UPDATE_REPO, "update_sources": ["foo/normal", "foo/slow"], "update_auto": True})
    exe = "/usr/bin/chromium" if os.path.exists("/usr/bin/chromium") else None
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=exe, args=["--no-sandbox"]) if exe else p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1280, "height": 880})
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.goto(base, wait_until="domcontentloaded")
        page.wait_for_function("document.querySelector('#btnAbout').textContent.trim() !== 'v—'", timeout=8000)

        page.click("#btnAbout")
        page.wait_for_timeout(400)
        check("弹窗里有选源按钮", page.is_visible("#btnRepoPick"))
        check("自动选源默认勾选", page.is_checked("#autoSource"))
        check("提示当前源数量与自动状态", "共 3 个源" in page.inner_text("#repoHint") and "自动" in page.inner_text("#repoHint"),
              page.inner_text("#repoHint"))

        # 打开选源面板
        page.click("#btnRepoPick")
        page.wait_for_selector("#repoPop:not(.hidden) .prov-item")
        txt = page.inner_text("#repoPop")
        check("面板列出内置源", "内置源" in txt and version.UPDATE_REPO in txt)
        check("面板列出我的源与数量", "我的源（2）" in txt and "foo/normal" in txt and "foo/slow" in txt, txt[:120])
        check("面板有手动填写入口", "手动填写" in txt)
        page.screenshot(path=os.path.join(HERE, "shots", "update_sources_01.png"))

        # 搜索过滤
        page.fill("#repoPop .prov-search", "slow")
        page.wait_for_timeout(150)
        n = page.eval_on_selector_all("#repoPop .prov-item[data-repo]", "els => els.length")
        mtxt = page.inner_text("#repoPop")
        check("搜索能筛出对应源", n == 1 and "foo/slow" in mtxt and "foo/normal" not in mtxt, (n, mtxt[:80]))

        # 粘贴链接 → 出现「添加并使用」，点击后加入我的源并选中
        page.fill("#repoPop .prov-search", "https://github.com/foo/noasset.git")
        page.wait_for_timeout(150)
        check("粘贴 GitHub 链接出现添加入口", page.is_visible("#repoPop .repo-add") and "foo/noasset" in page.inner_text("#repoPop .repo-add"))
        page.click("#repoPop .repo-add")
        check("添加后已选中该源并加入我的源",
              wait_setting(base, "update_repo", "foo/noasset") and "foo/noasset" in settings(base).get("update_sources", []),
              (settings(base).get("update_repo"), settings(base).get("update_sources")))
        check("面板点选后自动收起", page.eval_on_selector("#repoPop", "el => el.classList.contains('hidden')"))
        check("输入框同步显示新源", page.input_value("#repoInput") == "foo/noasset", page.input_value("#repoInput"))
        page.wait_for_function("document.querySelector('#updateLine').textContent.indexOf('发现新版本') >= 0", timeout=10000)
        line = page.inner_text("#updateLine")
        check("检查结果标出实际用的源与测速信息",
              "来源 " in line and "自动选最快" in line and "共测 3 个源" in line
              and any(r in line for r in ("foo/noasset", "foo/normal", "foo/slow")), line[:110])

        # 删除我的源：能从面板里 × 掉，且选中项回落到默认源
        page.click("#btnRepoPick")
        page.wait_for_selector("#repoPop:not(.hidden) .repo-item")
        check("新增的源出现在我的源里", "我的源（3）" in page.inner_text("#repoPop"))
        page.click('#repoPop .repo-del[data-repo="foo/noasset"]')
        check("删除源后从我的源移除", "foo/noasset" not in (settings(base).get("update_sources") or []),
              settings(base).get("update_sources"))
        check("删除当前选中的源会回落到默认源", settings(base).get("update_repo") == version.UPDATE_REPO,
              settings(base).get("update_repo"))
        page.wait_for_timeout(300)
        check("删除后面板仍然打开并刷新列表", not page.eval_on_selector("#repoPop", "el => el.classList.contains('hidden')")
              and "我的源（2）" in page.inner_text("#repoPop"), page.inner_text("#repoPop")[:80])
        page.keyboard.press("Escape")
        page.wait_for_timeout(150)
        check("Esc 收起选源面板", page.eval_on_selector("#repoPop", "el => el.classList.contains('hidden')"))

        # 测速
        page.click("#btnProbeSources")
        page.wait_for_function("document.querySelectorAll('#repoProbe .rp-row').length >= 3", timeout=15000)
        page.wait_for_timeout(200)
        probe_txt = page.inner_text("#repoProbe")
        rows = page.eval_on_selector_all("#repoProbe .rp-row", "els => els.length")
        check("测速列出每个源", probe_txt.count(" ms") >= 3 and rows >= 3, rows)
        check("测速结果标出最快的源", "最快" in probe_txt and "foo/normal" in probe_txt, probe_txt[:100])
        check("测速行里能看到版本或错误", ("v9.9.9" in probe_txt) or ("最新" in probe_txt), probe_txt[:100])
        page.screenshot(path=os.path.join(HERE, "shots", "update_sources_02_probe.png"))

        # 取消 / 勾上自动选源
        page.uncheck("#autoSource")
        check("取消自动选源会写回设置", wait_setting(base, "update_auto", False))
        page.wait_for_timeout(300)
        check("提示文字同步为只用选中源", "只用选中的" in page.inner_text("#repoHint"), page.inner_text("#repoHint"))
        page.check("#autoSource")
        check("重新勾上自动选源会写回设置", wait_setting(base, "update_auto", True))

        # 深色模式截图
        page.evaluate("document.documentElement.setAttribute('data-theme','dark')")
        page.click("#btnRepoPick")
        page.wait_for_selector("#repoPop:not(.hidden)")
        page.screenshot(path=os.path.join(HERE, "shots", "update_sources_03_dark.png"))
        page.keyboard.press("Escape")
        page.evaluate("document.documentElement.setAttribute('data-theme','light')")
        page.click("#btnCloseAbout")
        page.wait_for_timeout(200)
        check("全程无 JS 报错", not errors, errors[:2])

        browser.close()

    # 清场：恢复默认单源
    requests.post(base + "/api/settings", timeout=5,
                  json={"update_repo": version.UPDATE_REPO, "update_sources": [], "update_auto": True})


def main():
    tmp = tempfile.mkdtemp(prefix="debate_upd_src_test_")
    mock_port, srv_port = free_port(), free_port()
    base = "http://127.0.0.1:%d" % srv_port
    procs = []
    try:
        from app import version as _ver
        mock_env = dict(os.environ)
        mock_env["MOCK_CURRENT"] = _ver.VERSION
        mock = subprocess.Popen([sys.executable, os.path.join(HERE, "mock_github.py"), str(mock_port)],
                                cwd=ROOT, env=mock_env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
        procs.append(mock)
        check("假 GitHub 服务启动", wait_http("http://127.0.0.1:%d/" % mock_port), mock_port)
        env = dict(os.environ)
        env["DEBATE_DATA_DIR"] = os.path.join(tmp, "data")
        env["DEBATE_GITHUB_API"] = "http://127.0.0.1:%d" % mock_port
        srv = subprocess.Popen([sys.executable, "app/server.py", "--port", str(srv_port)],
                               cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
        procs.append(srv)
        check("测试用服务启动", wait_http(base + "/api/state"), base)

        api_checks(base)
        try:
            ui_checks(base)
        except Exception as exc:
            check("界面测试可运行", False, "%s: %s" % (type(exc).__name__, exc))
    finally:
        for pr in procs:
            try:
                pr.terminate()
                pr.wait(timeout=5)
            except Exception:
                try:
                    pr.kill()
                except Exception:
                    pass
        shutil.rmtree(tmp, ignore_errors=True)

    ok = sum(1 for _, passed, _ in results if passed)
    bad = len(results) - ok
    print("\n== 更新源多选/自动选源测试：%d 项通过 / %d 项失败 ==" % (ok, bad), flush=True)
    raise SystemExit(0 if bad == 0 else 1)


if __name__ == "__main__":
    main()
