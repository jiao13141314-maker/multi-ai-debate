# -*- coding: utf-8 -*-
"""版本检测与在线升级：版本来源是 GitHub Releases。

要点：
- 读的是公开接口，不需要 token；GitHub 要求带 User-Agent。
- 检测结果缓存 5 分钟（页面上点「检查更新」用 force 绕过），避免每次打开界面都打接口。
- 下载走流式，边下边算 sha256；Release 给了 digest 就校验，没给就比对大小。
- 自替换只对打包后的 Windows exe 有效（运行中的 exe 自己删不掉自己，所以要借助一个
  等进程退出后再覆盖的 PowerShell 脚本）；网页版只能提示去 Release 页面下载。
"""

import hashlib
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests

from . import version as ver

USER_AGENT = "MultiAIDebate-Updater/1.0"
API_TIMEOUT = 8
DOWNLOAD_TIMEOUT = (8, 30)
CACHE_TTL = 300
CHUNK = 256 * 1024

REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")

_cache = {}
_cache_lock = threading.Lock()

_dl = {"state": "idle", "pct": 0.0, "received": 0, "total": 0, "error": "", "path": "", "version": "", "mirror": ""}
_dl_lock = threading.Lock()


# ---------------------------------------------------------------- 版本号


def parse_version(text):
    """把 "v1.2.3" / "1.2" / "V2.0.0-beta" 解析成 (1, 2, 3)；解析不出返回 ()。"""
    if not text:
        return ()
    s = str(text).strip()
    if s[:1] in ("v", "V"):
        s = s[1:]
    parts = []
    for chunk in re.split(r"[.\-_+ ]+", s):
        digits = ""
        for ch in chunk:
            if ch.isdigit():
                digits += ch
            else:
                break
        if not digits:
            if parts:
                break
            return ()
        parts.append(int(digits))
        if len(parts) >= 4:
            break
    return tuple(parts)


def is_newer(candidate, current):
    """candidate 是否比 current 新（按数字段比较，缺位补 0）。"""
    a, b = parse_version(candidate), parse_version(current)
    if not a or not b:
        return False
    n = max(len(a), len(b))
    a = a + (0,) * (n - len(a))
    b = b + (0,) * (n - len(b))
    return a > b


def normalize_repo(text):
    """接受 owner/repo 或 https://github.com/owner/repo(.git)，返回规范形式或 ""。"""
    t = (text or "").strip()
    if not t:
        return ""
    t = re.sub(r"^https?://(www\.)?github\.com/", "", t, flags=re.I)
    t = t.strip("/")
    if t.lower().endswith(".git"):
        t = t[:-4]
    return t if REPO_RE.match(t) else ""


def _api_base():
    return (os.environ.get("DEBATE_GITHUB_API") or "https://api.github.com").rstrip("/")


# ---------------------------------------------------------------- 加速镜像
# GitHub 反代（第三方服务，随时可能失效）：用来在直连慢/被限流时兜底。
# 只是「候选」，每次并发测速、可用优先、失败自动回退官方直连，不会把下载锁死在某一家。
#   api —— 反代 api.github.com 的前缀；空串表示该镜像只加速下载、不参与版本检测
#   dl  —— 给 release 附件地址加的前缀（原地址原样拼在后面）
MIRRORS = [
    {"id": "ghproxy", "name": "gh-proxy.com", "api": "https://gh-proxy.com/https://api.github.com", "dl": "https://gh-proxy.com/"},
    {"id": "monkeyray", "name": "ghproxy.monkeyray.net", "api": "https://ghproxy.monkeyray.net/https://api.github.com", "dl": "https://ghproxy.monkeyray.net/"},
    {"id": "ghproxy_net", "name": "ghproxy.net（仅下载）", "api": "", "dl": "https://ghproxy.net/"},
]
OFFICIAL_MIRROR = {"id": "", "name": "GitHub 直连", "api": "", "dl": ""}


def mirror_get(mid):
    """按 id 取镜像配置；"" 或未知 id 返回 None（表示官方直连）。"""
    key = str(mid or "").strip()
    if not key:
        return None
    for m in MIRRORS:
        if m.get("id") == key:
            return m
    return None


def mirror_name(mid):
    m = mirror_get(mid)
    return str(m.get("name") or "") if m else ""


def mirror_ids(mirrors=None):
    """参与检测的镜像 id 列表，"" 永远排第一（官方直连）。只留配了 api 的镜像。"""
    out = [""]
    if mirrors is None:
        return out
    for item in mirrors:
        mid = item.get("id") if isinstance(item, dict) else item
        mid = str(mid or "").strip()
        if mid in out:
            continue
        m = mirror_get(mid)
        if m and m.get("api"):
            out.append(mid)
    return out


def _api_root(mid):
    m = mirror_get(mid)
    if m and m.get("api"):
        return str(m["api"]).rstrip("/")
    return _api_base()


def mirror_prefix(mid):
    m = mirror_get(mid)
    if m and m.get("dl"):
        return str(m["dl"]).rstrip("/") + "/"
    return ""


def download_urls(asset, mirror=""):
    """候选下载地址：选中的镜像 → 其它镜像 → 官方直连（都是同一份文件，靠 sha256 校验）。"""
    raw = str((asset or {}).get("url") or "")
    urls = []
    if raw.startswith(("http://", "https://")) and "github.com/" in raw and "/releases/download/" in raw:
        order = [mirror] + [m["id"] for m in MIRRORS if m.get("dl")]
        for mid in order:
            p = mirror_prefix(mid)
            if p and (p + raw) not in urls:
                urls.append(p + raw)
    if raw.startswith(("http://", "https://")):
        urls.append(raw)
    return urls


def _short(exc):
    text = str(exc)
    return text if len(text) <= 120 else text[:118] + "…"


# ---------------------------------------------------------------- 检测


def pick_asset(assets):
    """在 Release 附件里挑出可直接替换的 Windows exe（优先同名 exe）。"""
    fallback = None
    for asset in assets or []:
        name = str(asset.get("name") or "")
        low = name.lower()
        if low == (ver.APP_ID + ".exe").lower():
            return asset
        if low.endswith(".exe") and fallback is None:
            fallback = asset
    return fallback


def repo_candidates(selected=None, extra=None):
    """更新源候选列表：当前选中的源排第一，后面是自定义的多个源；去重、只留合法 owner/repo。"""
    out = []
    for item in [selected] + list(extra or []):
        repo = normalize_repo(item)
        if repo and repo not in out:
            out.append(repo)
    if not out:
        repo = normalize_repo(ver.UPDATE_REPO)
        if repo:
            out.append(repo)
    return out


def _timed_check(repo, force=True, timeout=API_TIMEOUT, mirror=""):
    """测一个源（仓库 × 镜像）：返回 {repo, mirror, ok, ms, latest, has_update, error}，不抛异常。"""
    t0 = time.time()
    mid = str(mirror or "")
    try:
        info = check_latest(repo, force=force, timeout=timeout, mirror=mid)
    except Exception as exc:  # pragma: no cover - check_latest 内部已兜底
        info = {"latest": "", "has_update": False, "error": _short(exc)}
    return {
        "repo": repo,
        "mirror": mid,
        "mirror_name": mirror_name(mid) or "GitHub 直连",
        "ok": not info.get("error"),
        "ms": int((time.time() - t0) * 1000),
        "latest": info.get("latest") or "",
        "has_update": bool(info.get("has_update")),
        "error": info.get("error") or "",
    }


def _source_combos(repos, mirrors):
    """仓库 × 镜像 展开成待测组合（去重）。"""
    items = []
    for r in repos or []:
        nr = normalize_repo(r)
        if nr and nr not in items:
            items.append(nr)
    if not items:
        items = repo_candidates()
    combos = [(r, m) for r in items for m in mirror_ids(mirrors)]
    return combos or [(items[0], "")]


def probe_sources(repos, mirrors=None, timeout=API_TIMEOUT):
    """并发测速：每个（仓库 × 镜像）查一次 releases/latest，按「可用优先、耗时升序」排序。"""
    combos = _source_combos(repos, mirrors)
    with ThreadPoolExecutor(max_workers=min(16, len(combos))) as pool:
        tried = list(pool.map(lambda c: _timed_check(c[0], force=True, timeout=timeout, mirror=c[1]), combos))
    tried.sort(key=lambda x: (not x["ok"], x["ms"]))
    return tried


def check_best(repos, force=False, mirrors=None):
    """自动选源：并发问所有（仓库 × 镜像），取「能拿到版本且最快」的那个，失败自动落到下一个。

    返回结构与 check_latest 相同，另带 tried（每个源的测速结果）、source_ms、auto、mirror。
    """
    combos = _source_combos(repos, mirrors)
    if len(combos) == 1:
        r, m = combos[0]
        res = check_latest(r, force=force, mirror=m)
        res["auto"] = False
        res["source_ms"] = 0
        res["repo"] = r
        res["mirror"] = m
        res["mirror_name"] = mirror_name(m) or "GitHub 直连"
        res["tried"] = [{
            "repo": r, "mirror": m, "mirror_name": res["mirror_name"],
            "ok": not res.get("error"), "ms": 0,
            "latest": res.get("latest") or "", "has_update": bool(res.get("has_update")),
            "error": res.get("error") or "",
        }]
        return res

    if force:
        tried = probe_sources([c[0] for c in combos], mirror_ids(mirrors))
        # probe_sources 会重新展开组合；若 repos 里有重复则与 combos 一致，这里按需截断到 combos 规模
    else:
        with ThreadPoolExecutor(max_workers=min(16, len(combos))) as pool:
            tried = list(pool.map(
                lambda c: _timed_check(c[0], force=False, mirror=c[1]), combos))
        tried.sort(key=lambda x: (not x["ok"], x["ms"]))

    with_latest = [t for t in tried if t["ok"] and t["latest"]]
    reachable = [t for t in tried if t["ok"]]
    pick = (with_latest or reachable or [None])[0]
    if pick is None:
        res = check_latest(combos[0][0], force=force, mirror=combos[0][1])
        brief = "；".join("%s%s：%s" % (t["repo"], ("@" + t["mirror_name"]) if t["mirror"] else "",
                                       t["error"] or "无响应") for t in tried[:4])
        res["error"] = "所有更新源都不可用（%s）" % brief
        res["auto"] = True
        res["source_ms"] = tried[0]["ms"] if tried else 0
        res["tried"] = tried
        res["mirror"] = combos[0][1]
        res["mirror_name"] = mirror_name(combos[0][1]) or "GitHub 直连"
        return res

    res = check_latest(pick["repo"], force=False, mirror=pick["mirror"])
    if res.get("error"):
        res = check_latest(pick["repo"], force=True, mirror=pick["mirror"])
    res["auto"] = True
    res["source_ms"] = pick["ms"]
    res["tried"] = tried
    res["repo"] = pick["repo"]
    res["mirror"] = pick["mirror"]
    res["mirror_name"] = pick.get("mirror_name") or mirror_name(pick["mirror"]) or "GitHub 直连"
    res["html_url"] = ver.release_page(pick["repo"])
    return res


def check_latest(repo=None, force=False, timeout=API_TIMEOUT, mirror=""):
    """查询最新 Release。返回字典，失败时 error 非空但不抛异常。mirror 为空表示官方直连。"""
    repo = normalize_repo(repo) or ver.UPDATE_REPO
    mid = str(mirror or "")
    key = repo if not mid else "%s@%s" % (repo, mid)
    now = time.time()
    if not force:
        with _cache_lock:
            hit = _cache.get(key)
            if hit and hit[0] > now:
                return dict(hit[1])
    out = {
        "current": ver.VERSION,
        "repo": repo,
        "mirror": mid,
        "mirror_name": mirror_name(mid) or "GitHub 直连",
        "latest": "",
        "has_update": False,
        "name": "",
        "notes": "",
        "published_at": "",
        "html_url": ver.release_page(repo),
        "asset": None,
        "error": "",
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    if not repo:
        out["error"] = "还没有设置更新源仓库（owner/repo）"
        return out
    url = "%s/repos/%s/releases/latest" % (_api_root(mid), repo)
    try:
        resp = requests.get(url, timeout=timeout, headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.github+json",
        })
    except requests.RequestException as exc:
        out["error"] = "连不上更新源（%s，检查网络或代理）：%s" % (mirror_name(mid) or "GitHub 直连", _short(exc))
        return out
    if resp.status_code == 404:
        out["error"] = "仓库 %s 还没有发布版本，或仓库不存在/不公开" % repo
        return out
    if resp.status_code in (403, 429):
        out["error"] = "GitHub 接口访问受限（匿名调用次数可能超限），稍后再试"
        return out
    if resp.status_code != 200:
        out["error"] = "GitHub 返回 HTTP %d，稍后再试" % resp.status_code
        return out
    try:
        data = resp.json()
    except ValueError:
        out["error"] = "GitHub 返回的内容无法解析"
        return out
    if not isinstance(data, dict):
        out["error"] = "GitHub 返回的内容无法解析"
        return out

    tag = str(data.get("tag_name") or data.get("name") or "")
    out["latest"] = tag
    out["name"] = str(data.get("name") or "")
    out["notes"] = str(data.get("body") or "")[:4000]
    out["published_at"] = str(data.get("published_at") or "")
    out["html_url"] = str(data.get("html_url") or out["html_url"])
    asset = pick_asset(data.get("assets"))
    if asset:
        out["asset"] = {
            "name": str(asset.get("name") or ""),
            "size": int(asset.get("size") or 0),
            "url": str(asset.get("browser_download_url") or ""),
            "digest": str(asset.get("digest") or ""),
        }
    out["has_update"] = is_newer(tag, ver.VERSION)

    with _cache_lock:
        _cache[key] = (now + CACHE_TTL, dict(out))
    return out


# ---------------------------------------------------------------- 下载


def download_state():
    with _dl_lock:
        return dict(_dl)


def _set_dl(**kw):
    with _dl_lock:
        _dl.update(kw)


def start_download(asset=None, version="", mirror=""):
    """后台线程下载 Release 附件；返回 (ok, 错误提示)。"""
    if not asset or not str(asset.get("url") or "").startswith(("http://", "https://")):
        return False, "这个版本没有可直接下载的安装包，请到 Release 页面手动下载"
    mid = str(mirror or "")
    with _dl_lock:
        if _dl.get("state") == "downloading":
            return False, "正在下载，请稍候"
        _dl.update(state="downloading", pct=0.0, received=0,
                   total=int(asset.get("size") or 0), error="", path="",
                   version=str(version or ver.VERSION), mirror=mid)
    thread = threading.Thread(target=_run_download,
                              args=(dict(asset), str(version or ver.VERSION), None, mid), daemon=True)
    thread.start()
    return True, ""


def _fetch_file(url, tmp, total):
    """下载到临时文件，边下边算 sha256；返回 (received, total, sha256hex)。"""
    received = 0
    sha = hashlib.sha256()
    with requests.get(url, stream=True, timeout=DOWNLOAD_TIMEOUT,
                      headers={"User-Agent": USER_AGENT}) as resp:
        if resp.status_code != 200:
            raise RuntimeError("下载失败：HTTP %d" % resp.status_code)
        if not total:
            total = int(resp.headers.get("Content-Length") or 0)
        with open(tmp, "wb") as fh:
            for chunk in resp.iter_content(CHUNK):
                if not chunk:
                    continue
                fh.write(chunk)
                sha.update(chunk)
                received += len(chunk)
                _set_dl(received=received, total=total,
                        pct=(received * 100.0 / total) if total else 0.0)
    return received, total, sha.hexdigest()


def _run_download(asset, version, dest_dir=None, mirror=""):
    tmp = ""
    try:
        dest_dir = dest_dir or os.path.join(tempfile.gettempdir(), "MultiAIDebate-update")
        os.makedirs(dest_dir, exist_ok=True)
        name = os.path.basename(str(asset.get("name") or (ver.APP_ID + ".exe"))) or (ver.APP_ID + ".exe")
        tmp = os.path.join(dest_dir, "download.part")
        final = os.path.join(dest_dir, name)
        total = int(asset.get("size") or 0)
        urls = download_urls(asset, mirror)
        if not urls:
            raise RuntimeError("这个版本没有可直接下载的安装包，请到 Release 页面手动下载")
        received = 0
        sha_hex = ""
        last_err = ""
        for idx, url in enumerate(urls):
            try:
                received, total, sha_hex = _fetch_file(url, tmp, total)
                break
            except Exception as exc:
                last_err = str(exc)
                try:
                    if os.path.exists(tmp):
                        os.remove(tmp)
                except OSError:
                    pass
                if idx == len(urls) - 1:
                    raise RuntimeError(last_err)
                _set_dl(received=0, pct=0.0, error="")  # 换下一个下载地址重试
        digest = str(asset.get("digest") or "").strip().lower()
        if digest.startswith("sha256:"):
            if sha_hex != digest.split(":", 1)[1].strip():
                raise RuntimeError("下载的文件校验失败（sha256 不一致），已丢弃，请重试")
        elif total and received != total:
            raise RuntimeError("下载不完整（%d / %d 字节）" % (received, total))
        try:
            if os.path.exists(final):
                os.remove(final)
        except OSError:
            pass
        os.replace(tmp, final)
        _set_dl(state="done", pct=100.0, path=final, received=received, total=total or received)
    except Exception as exc:
        try:
            if tmp and os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        _set_dl(state="error", error=str(exc))


# ---------------------------------------------------------------- 自替换


def is_frozen():
    return bool(getattr(sys, "frozen", False))


def can_self_update():
    """只有打包后的 Windows exe 才能自己换自己；网页版/源码运行只能手动下载。"""
    return is_frozen() and sys.platform == "win32"


def build_replace_script(new_exe, target_exe, pid=None):
    """生成「等旧进程退出 → 覆盖 exe → 启动新版 → 清理」的 PowerShell 脚本。"""
    pid = os.getpid() if pid is None else int(pid)
    new_exe = str(new_exe).replace("'", "''")
    target_exe = str(target_exe).replace("'", "''")
    lines = [
        "$ErrorActionPreference = 'SilentlyContinue'",
        "$new = '%s'" % new_exe,
        "$dst = '%s'" % target_exe,
        "$old = %d" % pid,
        "# 等旧程序退出（最多 30 秒）",
        "for ($i = 0; $i -lt 60; $i++) {",
        "    if (-not (Get-Process -Id $old -ErrorAction SilentlyContinue)) { break }",
        "    Start-Sleep -Milliseconds 500",
        "}",
        "# 覆盖时可能还被占用，重试几次",
        "for ($i = 0; $i -lt 20; $i++) {",
        "    Copy-Item -LiteralPath $new -Destination $dst -Force",
        "    if ($?) { break }",
        "    Start-Sleep -Milliseconds 500",
        "}",
        "Start-Process -FilePath $dst",
        "Remove-Item -LiteralPath $new -Force",
        "",
    ]
    return "\r\n".join(lines)


def apply_downloaded(target_exe=None):
    """把已下载的新版覆盖到目标 exe 并重启。返回 (ok, 提示)。调用方随后应尽快退出进程。"""
    state = download_state()
    if state.get("state") != "done" or not state.get("path") or not os.path.isfile(str(state.get("path"))):
        return False, "还没有下载好新版本"
    if not can_self_update():
        return False, "网页版不能自动替换程序文件，请到 Release 页面下载新版"
    target = target_exe or sys.executable
    try:
        script = build_replace_script(state["path"], target)
        path = os.path.join(tempfile.gettempdir(), "MultiAIDebate-update.ps1")
        with open(path, "w", encoding="utf-8-sig", newline="\r\n") as fh:
            fh.write(script)
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", path],
            creationflags=flags,
            close_fds=True,
        )
    except Exception as exc:
        return False, "启动升级脚本失败：%s" % exc
    return True, ""


def reset_cache():
    """测试或切换仓库后清掉检测缓存。"""
    with _cache_lock:
        _cache.clear()


def reset_download():
    """把下载状态复位（取消/失败后重试用）。"""
    with _dl_lock:
        _dl.update(state="idle", pct=0.0, received=0, total=0, error="", path="", version="", mirror="")
