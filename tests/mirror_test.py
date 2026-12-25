# -*- coding: utf-8 -*-
"""更新「镜像加速」验收测试（v1.4.1）。

内容：
- 镜像配置表（gh-proxy.com / ghproxy.monkeyray.net 参与检测，ghproxy.net 只加速下载）
- （仓库 × 镜像）组合测速与自动选最快；官方直连全挂时自动落到镜像
- 下载地址顺序：选中镜像 → 其它镜像 → 官方直连；某个镜像失败自动换下一个（内容照旧 sha256 校验）
- /api/version、/api/settings 里的 update_mirror 开关

用法：python tests/mirror_test.py
不依赖外网：全部打到 tests/mock_github.py。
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
for p in (ROOT, HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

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


def unit_checks(mock_base):
    """直接调 app.update，把「镜像」指到本机 mock 上。"""
    os.environ["DEBATE_GITHUB_API"] = mock_base
    from app import update
    import mock_github

    payload = mock_github.PAYLOAD
    good_sha = hashlib.sha256(payload).hexdigest()

    # 1) 内置镜像配置
    ids = [m["id"] for m in update.MIRRORS]
    names = [m["name"] for m in update.MIRRORS]
    check("内置 3 个镜像（gh-proxy.com / monkeyray / ghproxy.net）",
          set(ids) >= {"ghproxy", "monkeyray", "ghproxy_net"} and any("gh-proxy.com" in n for n in names), ids)
    check("参与检测的镜像只保留能反代 API 的", update.mirror_ids(update.MIRRORS) == ["", "ghproxy", "monkeyray"],
          update.mirror_ids(update.MIRRORS))
    check("关闭镜像时只剩官方直连", update.mirror_ids(None) == [""], update.mirror_ids(None))
    check("按 id 取镜像名", update.mirror_name("ghproxy") == "gh-proxy.com" and update.mirror_name("") == "")

    # 2) 下载地址顺序
    gh_asset = {"url": "https://github.com/o/r/releases/download/v9/MultiAIDebate.exe"}
    urls = update.download_urls(gh_asset, "ghproxy")
    check("下载地址：选中镜像排第一",
          urls and urls[0] == "https://gh-proxy.com/https://github.com/o/r/releases/download/v9/MultiAIDebate.exe", urls[:1])
    check("下载地址：其它镜像随后、官方直连垫底",
          len(urls) == 4 and urls[-1] == gh_asset["url"] and "ghproxy.net" in urls[2], urls)
    check("非 github 附件不套镜像", update.download_urls({"url": mock_base + "/downloads/x.exe"}, "ghproxy")
          == [mock_base + "/downloads/x.exe"])
    check("非法地址返回空列表", update.download_urls({"url": ""}, "ghproxy") == [])

    # 3) 把「本机镜像」塞进配置表：检测走镜像 API、下载走镜像前缀
    update.MIRRORS.insert(0, {"id": "local", "name": "本机镜像", "api": mock_base, "dl": mock_base + "/mirror/"})
    try:
        info = update.check_latest("foo/normal", force=True, mirror="local")
        check("走镜像查版本能拿到版本号", info.get("latest") == "v9.9.9" and not info.get("error"), info.get("latest"))
        check("结果标注用了哪个镜像", info.get("mirror") == "local" and info.get("mirror_name") == "本机镜像",
              (info.get("mirror"), info.get("mirror_name")))

        # 4) 组合测速：2 个仓库 × 2 个源（直连 + 镜像）= 4 行
        tried = update.probe_sources(["foo/normal", "foo/slow"], [{"id": "local"}])
        check("测速按（仓库 × 镜像）展开", len(tried) == 4, [(t["repo"], t["mirror"]) for t in tried])
        check("每行带镜像信息", all("mirror_name" in t for t in tried)
              and any(t["mirror"] == "local" and t["mirror_name"] == "本机镜像" for t in tried), tried[0])
        check("测速结果可用优先、耗时升序",
              all(t["ok"] for t in tried) and tried[0]["ms"] <= tried[-1]["ms"], [t["ms"] for t in tried])

        # 5) 自动选源：能拿到版本的里面挑最快
        best = update.check_best(["foo/normal"], force=True, mirrors=[{"id": "local"}])
        check("自动选源同时试直连与镜像", len(best.get("tried") or []) == 2 and not best.get("error"),
              (best.get("mirror"), len(best.get("tried") or [])))
        check("自动选源结果带镜像字段", "mirror" in best and "mirror_name" in best, best.get("mirror"))

        # 6) 官方直连全挂时自动落到镜像
        os.environ["DEBATE_GITHUB_API"] = "http://127.0.0.1:1"
        for r in list(update._cache.keys()):
            update._cache.pop(r, None)
        best2 = update.check_best(["foo/normal"], force=True, mirrors=[{"id": "local"}])
        check("直连不可用时自动切到镜像", best2.get("mirror") == "local" and best2.get("latest") == "v9.9.9"
              and not best2.get("error"), (best2.get("mirror"), best2.get("error")))
        check("测速明细里直连失败、镜像可用",
              any(t["mirror"] == "" and not t["ok"] for t in best2.get("tried") or [])
              and any(t["mirror"] == "local" and t["ok"] for t in best2.get("tried") or []), best2.get("tried"))
        os.environ["DEBATE_GITHUB_API"] = mock_base
        for r in list(update._cache.keys()):
            update._cache.pop(r, None)

        # 7) 镜像下载 + 校验
        tmp_dir = tempfile.mkdtemp(prefix="debate_mirror_dl_")
        try:
            asset = {
                "name": "MultiAIDebate.exe",
                "size": len(payload),
                "url": "https://github.com/o/r/releases/download/v9.9.9/MultiAIDebate.exe",
                "digest": "sha256:" + good_sha,
            }
            update._run_download(asset, "v9.9.9", dest_dir=tmp_dir, mirror="local")
            st = update.download_state()
            ok = st.get("state") == "done" and st.get("path") and os.path.isfile(st["path"])
            got = hashlib.sha256(open(st["path"], "rb").read()).hexdigest() if ok else ""
            check("经镜像下载成功且内容一致", ok and got == good_sha, (st.get("state"), st.get("error"), got[:10]))

            # 8) 选中的镜像挂了 → 自动换下一个镜像（不碰官方直连）
            update.MIRRORS.insert(0, {"id": "dead", "name": "坏镜像", "api": "", "dl": "http://127.0.0.1:1/"})
            update._run_download(asset, "v9.9.9", dest_dir=tmp_dir, mirror="dead")
            st2 = update.download_state()
            ok2 = st2.get("state") == "done" and st2.get("path") and os.path.isfile(st2["path"])
            check("镜像失败自动换下一个镜像", ok2, (st2.get("state"), st2.get("error")))
            check("换源后内容仍通过 sha256 校验",
                  ok2 and hashlib.sha256(open(st2["path"], "rb").read()).hexdigest() == good_sha)

            # 9) 所有源拿到的都是与 digest 不符的文件 → 全部回退尝试完仍要报错拒收
            bad = dict(asset, digest="sha256:" + "0" * 64)
            update.reset_download()
            saved_mirrors = list(update.MIRRORS)
            try:
                # 只留本机镜像，避免测试去访问真实的外网反代
                update.MIRRORS[:] = [m for m in update.MIRRORS if m.get("id") in ("local", "dead")]
                update._run_download(bad, "v9.9.9", dest_dir=tmp_dir, mirror="local")
                st3 = update.download_state()
                check("校验不通过时不会安装（最终状态 error）",
                      st3.get("state") == "error", (st3.get("state"), st3.get("error")))
                check("校验不通过不会产出可安装路径",
                      not st3.get("path") or not os.path.exists(st3.get("path")))
            finally:
                update.MIRRORS[:] = saved_mirrors

            # 清理 dead 镜像
            update.MIRRORS[:] = [m for m in update.MIRRORS if m["id"] != "dead"]
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
    finally:
        update.MIRRORS[:] = [m for m in update.MIRRORS if m["id"] != "local"]
        update.reset_download()


def api_checks(base):
    from app import update as upd

    v = requests.get(base + "/api/version", timeout=5).json()
    check("版本接口返回镜像开关（默认开）", v.get("mirror") is True, v.get("mirror"))
    mirs = v.get("mirrors") or []
    check("版本接口返回内置镜像清单",
          len(mirs) == 3 and all({"id", "name", "api", "dl"} <= set(m) for m in mirs)
          and any(m["id"] == "ghproxy_net" and m["api"] is False and m["dl"] is True for m in mirs), mirs)

    r = requests.post(base + "/api/settings", json={"update_mirror": False}, timeout=5)
    check("可以关掉镜像加速", r.status_code == 200 and r.json()["settings"]["update_mirror"] is False, r.text[:120])
    v2 = requests.get(base + "/api/version", timeout=5).json()
    check("关掉后接口同步", v2.get("mirror") is False, v2.get("mirror"))
    r = requests.post(base + "/api/settings", json={"update_mirror": "true"}, timeout=5)
    check("镜像开关接受字符串 true", r.status_code == 200 and r.json()["settings"]["update_mirror"] is True)

    # 自定义了 GitHub API（测试环境）时不打外网镜像：测速行数应等于源数量
    requests.post(base + "/api/settings", timeout=5,
                  json={"update_repo": "foo/normal", "update_sources": ["foo/slow"], "update_auto": True})
    probe = requests.post(base + "/api/update/probe", json={}, timeout=20).json()
    tried = probe.get("tried") or []
    check("自定义 API 时不混入外网镜像", len(tried) == 2 and all(t.get("mirror") == "" for t in tried),
          [(t.get("repo"), t.get("mirror")) for t in tried])
    check("测速项仍带镜像字段", all("mirror_name" in t for t in tried), tried[:1])

    # 关掉自动选源但开着镜像时也要能走组合（这里只用单源、mock 接口，验证不报错）
    requests.post(base + "/api/settings", timeout=5,
                  json={"update_repo": "foo/normal", "update_sources": [], "update_auto": False, "update_mirror": True})
    info = requests.get(base + "/api/update/check", params={"force": 1}, timeout=20).json()
    check("单源 + 自动关闭时检查更新仍正常", info.get("latest") == "v9.9.9" and not info.get("error"), info.get("latest"))

    requests.post(base + "/api/settings", timeout=5, json={"update_auto": True, "update_mirror": True})


def main():
    tmp = tempfile.mkdtemp(prefix="debate_mirror_test_")
    mock_port, srv_port = free_port(), free_port()
    mock_base = "http://127.0.0.1:%d" % mock_port
    base = "http://127.0.0.1:%d" % srv_port
    procs = []
    try:
        from app import version as _ver
        mock_env = dict(os.environ)
        mock_env["MOCK_CURRENT"] = _ver.VERSION
        mock = subprocess.Popen([sys.executable, os.path.join(HERE, "mock_github.py"), str(mock_port)],
                                cwd=ROOT, env=mock_env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
        procs.append(mock)
        check("假 GitHub 服务启动", wait_http(mock_base + "/"), mock_port)

        unit_checks(mock_base)

        env = dict(os.environ)
        env["DEBATE_DATA_DIR"] = os.path.join(tmp, "data")
        env["DEBATE_GITHUB_API"] = mock_base
        srv = subprocess.Popen([sys.executable, "app/server.py", "--port", str(srv_port)],
                               cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
        procs.append(srv)
        check("测试用服务启动", wait_http(base + "/api/state"), base)
        api_checks(base)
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
    print("\n== 镜像加速测试：%d 项通过 / %d 项失败 ==" % (ok, bad), flush=True)
    raise SystemExit(0 if bad == 0 else 1)


if __name__ == "__main__":
    main()
