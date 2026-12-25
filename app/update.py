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
import shutil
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
STARTUP_GRACE = 5.0  # 新版启动后观察这段时间再删旧版备份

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
    if a != b:
        return a > b
    # 核心版本相同：按 semver 比较预发布后缀（没有后缀的稳定版 > 同核心的预发布版）
    pa, pb = _pre_parts(candidate), _pre_parts(current)
    if pa is None and pb is None:
        return False
    if pa is None:
        return True
    if pb is None:
        return False
    for x, y in zip(pa, pb):
        if x == y:
            continue
        xd, yd = x.isdigit(), y.isdigit()
        if xd and yd:
            return int(x) > int(y)
        if xd != yd:
            return xd  # 数字标识符在 semver 里低于字母标识符
        return x > y
    return len(pa) > len(pb)


def _pre_parts(text):
    """取 semver 预发布标识（'1.4.4-beta.1' -> ('beta','1')）；没有后缀返回 None。"""
    s = str(text or "").strip()
    if s[:1] in ("v", "V"):
        s = s[1:]
    s = s.split("+", 1)[0]  # build metadata 不参与优先级
    m = re.match(r"^\d+(?:[.\-_]\d+)*", s)
    if not m:
        return None
    rest = s[m.end():]
    if not rest.startswith("-"):
        return None
    pre = rest[1:]
    if not pre:
        return None
    return tuple(pre.split("."))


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
        digest = str(asset.get("digest") or "").strip().lower()
        expected_sha = digest.split(":", 1)[1].strip() if digest.startswith("sha256:") else ""
        received = 0
        sha_hex = ""
        last_err = ""
        for idx, url in enumerate(urls):
            try:
                received, total, sha_hex = _fetch_file(url, tmp, total)
                # 校验必须放在循环内：200 的错误页/截断体会走到这里失败，
                # 此时应当把它当成这个地址下载失败，继续试下一个源。
                if expected_sha:
                    if sha_hex != expected_sha:
                        raise RuntimeError("下载的文件校验失败（sha256 不一致），已丢弃，请重试")
                elif total and received != total:
                    raise RuntimeError("下载不完整（%d / %d 字节）" % (received, total))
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

LOG_NAME = "update.log"


def is_frozen():
    return bool(getattr(sys, "frozen", False))


def can_self_update():
    """只有打包后的 Windows exe 才能自己换自己；网页版/源码运行只能手动下载。"""
    return is_frozen() and sys.platform == "win32"


def log_path():
    """升级日志放在数据目录（%APPDATA%\\MultiAIDebate\\update.log），方便出问题时回看。"""
    try:
        from .store import data_dir

        return os.path.join(str(data_dir()), LOG_NAME)
    except Exception:
        return os.path.join(tempfile.gettempdir(), LOG_NAME)


def log_line(msg):
    try:
        path = log_path()
        d = os.path.dirname(path)
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except OSError:
        pass


def read_log(max_bytes=20000):
    """读升级日志尾部（界面「升级日志」用）。"""
    try:
        path = log_path()
        if not os.path.isfile(path):
            return ""
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            if size > max_bytes:
                fh.seek(size - max_bytes)
            data = fh.read()
        return data.decode("utf-8", errors="replace")
    except OSError:
        return ""


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(256 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _notify(text, error=True):
    """Windows 上弹系统提示框；其它平台只写日志/打印。"""
    if sys.platform == "win32":
        try:
            import ctypes

            flags = 0x10 if error else 0x40  # MB_ICONERROR / MB_ICONINFORMATION
            ctypes.windll.user32.MessageBoxW(0, str(text), "多AI辩论 升级", flags)
            return
        except Exception:
            pass
    print(str(text), file=sys.stderr)


def _pid_alive(pid):
    """旧进程是否还活着（Windows 用 OpenProcess；超时没权限时保守当活着）。"""
    try:
        pid = int(pid)
    except Exception:
        return False
    if pid <= 0:
        return False
    if sys.platform == "win32":
        try:
            import ctypes

            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            h = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not h:
                return False
            try:
                code = ctypes.c_ulong()
                ok = ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
                # STILL_ACTIVE = 259
                return bool(ok) and code.value == 259
            finally:
                ctypes.windll.kernel32.CloseHandle(h)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _can_write_target(path):
    """目标 exe（或它所在目录）现在能不能写：正在运行的 exe 会因为被占用而写不了。"""
    try:
        if os.path.exists(path):
            with open(path, "r+b"):
                pass
            return True
        d = os.path.dirname(path) or "."
        probe = os.path.join(d, ".wb_write_test_%d" % os.getpid())
        with open(probe, "wb") as fh:
            fh.write(b"x")
        os.remove(probe)
        return True
    except OSError:
        return False


def build_replace_script(new_exe, target_exe, pid=None, logfile=None):
    """回退方案：生成「等旧进程退出 → 覆盖 exe → 校验 → 启动新版」的 PowerShell 脚本。

    正常路径不再用它（改用新版 exe 自己的 --finish-update），只在无法启动新版进程时兜底。
    脚本会写日志、复制后校验大小，失败时不删除新版文件，也不乱启动旧程序。
    """
    pid = os.getpid() if pid is None else int(pid)
    new_exe = str(new_exe).replace("'", "''")
    target_exe = str(target_exe).replace("'", "''")
    logfile = str(logfile or log_path()).replace("'", "''")
    lines = [
        "$ErrorActionPreference = 'SilentlyContinue'",
        "$new = '%s'" % new_exe,
        "$dst = '%s'" % target_exe,
        "$log = '%s'" % logfile,
        "$old = %d" % pid,
        "function Write-Log($m) { Add-Content -LiteralPath $log -Value ('[' + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + '] ' + $m) -Encoding UTF8 }",
        "Write-Log ('回退脚本启动：目标 ' + $dst)",
        "# 等旧程序退出（最多 30 秒）",
        "for ($i = 0; $i -lt 60; $i++) {",
        "    if (-not (Get-Process -Id $old -ErrorAction SilentlyContinue)) { break }",
        "    Start-Sleep -Milliseconds 500",
        "}",
        "$ok = $false",
        "$size = (Get-Item -LiteralPath $new).Length",
        "# 覆盖时可能还被占用，重试 30 次（共 15 秒）",
        "for ($i = 0; $i -lt 30; $i++) {",
        "    Copy-Item -LiteralPath $new -Destination $dst -Force",
        "    if ($?) {",
        "        if ((Get-Item -LiteralPath $dst).Length -eq $size) { $ok = $true; break }",
        "    }",
        "    Start-Sleep -Milliseconds 500",
        "}",
        "if ($ok) {",
        "    Write-Log ('覆盖成功，启动新版 ' + $dst)",
        "    Start-Process -FilePath $dst",
        "    Remove-Item -LiteralPath $new -Force",
        "} else {",
        "    Write-Log '覆盖失败：目标仍被占用或没有写入权限（可能被杀毒软件拦截）'",
        "}",
        "",
    ]
    return "\r\n".join(lines)


def _spawn_finisher(new_exe, target_exe):
    """让下载好的新版 exe 自己完成替换（带 --finish-update 参数）。

    优点：不经过 PowerShell / cmd，少一层被杀软拦截的机会，也不需要批次脚本。
    返回 (ok, 错误说明)。
    """
    try:
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen(
            [new_exe, "--finish-update", target_exe, str(os.getpid())],
            creationflags=flags,
            close_fds=True,
            cwd=os.path.dirname(new_exe) or None,
        )
        return True, ""
    except Exception as exc:
        return False, str(exc)[:200]


def _spawn_ps_fallback(new_exe, target_exe):
    """回退：PowerShell 脚本。返回 (ok, 错误说明)。"""
    try:
        script = build_replace_script(new_exe, target_exe)
        path = os.path.join(tempfile.gettempdir(), "MultiAIDebate-update.ps1")
        with open(path, "w", encoding="utf-8-sig", newline="\r\n") as fh:
            fh.write(script)
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", path],
            creationflags=flags,
            close_fds=True,
        )
        return True, ""
    except Exception as exc:
        return False, str(exc)[:200]


def apply_downloaded(target_exe=None):
    """把已下载的新版覆盖到目标 exe 并重启。返回 (ok, 提示)。调用方随后应尽快退出进程。"""
    state = download_state()
    if state.get("state") != "done" or not state.get("path") or not os.path.isfile(str(state.get("path"))):
        return False, "还没有下载好新版本"
    if not can_self_update():
        return False, "网页版不能自动替换程序文件，请到 Release 页面下载新版"
    target = target_exe or sys.executable
    src = str(state["path"])
    log_line("准备升级：新版=%s（%s 字节）→ 目标=%s" % (src, os.path.getsize(src), target))

    # 先确认目标能写：写不了（装在 Program Files 或被杀软保护）就别白折腾，直接说清楚
    if os.path.exists(target) and not _can_write_target(target):
        # 旧程序自己还在跑，此时本来就会占用；只有连目录都新建不了才算真没权限
        d = os.path.dirname(target) or "."
        try:
            probe = os.path.join(d, ".wb_probe_%d" % os.getpid())
            with open(probe, "wb") as fh:
                fh.write(b"x")
            os.remove(probe)
        except OSError:
            msg = "程序所在目录没有写入权限，无法自动替换。请手动把新版覆盖过去：%s → %s" % (src, target)
            log_line(msg)
            return False, msg

    ok, err = _spawn_finisher(src, target)
    if ok:
        log_line("已让新版自己完成替换（--finish-update）")
        return True, ""
    log_line("启动新版替换进程失败：%s，改用 PowerShell 兜底" % err)
    ok2, err2 = _spawn_ps_fallback(src, target)
    if not ok2:
        msg = "启动升级程序失败：%s" % (err2 or err)
        log_line(msg)
        return False, msg
    log_line("已启动 Powershell 兜底脚本")
    return True, ""


def finish_update(target_exe, old_pid="", src=None):
    """由新版 exe 自己执行：等旧进程退出 → 覆盖目标 exe → 启动新版。

    返回 0 成功；非 0 失败（失败会弹系统提示框写清手动怎么处理，并保留文件不删）。
    src 默认是当前运行的程序文件（打包后就是新版 exe 自身），仅供测试指定。
    """
    dst = str(target_exe or "")
    src = str(src) if src else (sys.executable if is_frozen() else os.path.abspath(__file__))
    log_line("替换进程启动：新版=%s 目标=%s 旧pid=%s" % (src, dst, old_pid))
    if not dst:
        log_line("替换失败：没给目标路径")
        return 2
    try:
        pid = int(str(old_pid or "0"))
    except Exception:
        pid = 0

    # 1) 等旧进程退出、且目标文件不再被占用（最多 60 秒）
    deadline = time.time() + 60
    writable = False
    while time.time() < deadline:
        if pid and _pid_alive(pid):
            time.sleep(0.3)
            continue
        if _can_write_target(dst):
            writable = True
            break
        time.sleep(0.3)
    if not writable:
        log_line("替换失败：等旧程序退出/解除占用超时（60 秒）")
        _notify("自动升级没完成：旧程序还在占用，或没有写入权限。\n\n请先完全退出旧程序，再把下面这个文件：\n%s\n复制覆盖到：\n%s" % (src, dst))
        return 1

    # 2) 复制自身到同目录的 .new，校验后再换上去
    tmp = dst + ".new"
    bak = dst + ".bak"
    try:
        if os.path.exists(tmp):
            os.remove(tmp)
        shutil.copy2(src, tmp)
        if _sha256_file(tmp) != _sha256_file(src):
            raise RuntimeError("复制后校验不一致")
    except Exception as exc:
        log_line("替换失败（复制到临时文件）：%s" % exc)
        _notify("自动升级没完成：%s\n\n请手动把下面这个文件：\n%s\n复制覆盖到：\n%s" % (exc, src, dst))
        return 1

    try:
        if os.path.isfile(dst):
            try:
                if os.path.exists(bak):
                    os.remove(bak)
                shutil.copy2(dst, bak)  # 留一份旧版备份，新版起不来时可改名恢复
            except Exception:
                pass
        last = None
        for _ in range(30):
            try:
                os.replace(tmp, dst)
                last = None
                break
            except OSError as exc:
                last = exc
                time.sleep(0.5)
        if last is not None:
            raise last
    except Exception as exc:
        log_line("替换失败（覆盖目标）：%s" % exc)
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        _notify("自动升级没完成：目标文件写不进去（%s）。\n\n可能被安全软件拦截了。请手动把下面这个文件：\n%s\n复制覆盖到：\n%s" % (exc, src, dst))
        return 1

    log_line("已覆盖目标：%s" % dst)

    has_bak = os.path.isfile(bak)
    # 3) 启动新版
    try:
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        child = subprocess.Popen([dst], cwd=os.path.dirname(dst) or None, creationflags=flags, close_fds=True)
        log_line("已启动新版：%s" % dst)
    except Exception as exc:
        log_line("替换成功但启动新版失败：%s" % exc)
        if has_bak:
            try:
                os.replace(bak, dst)
                log_line("已把旧版恢复回去")
                _notify("自动打开新版失败（%s）。\n已自动恢复旧版本，请重新打开：\n%s" % (exc, dst))
                return 1
            except OSError as rexc:
                log_line("回滚旧版失败：%s" % rexc)
        _notify("已经更新到新版，但自动打开失败，请手动双击打开：\n%s" % dst)
        return 1

    # 4) 观察新版启动：若启动即非 0 退出就回滚旧版；活过启动抖动才删备份
    rc = child.poll()
    deadline = time.time() + STARTUP_GRACE
    while rc is None and time.time() < deadline:
        time.sleep(0.2)
        rc = child.poll()
    if rc is not None and rc != 0:
        log_line("新版启动异常退出（exit=%s），准备回滚" % rc)
        if has_bak:
            try:
                os.replace(bak, dst)
                log_line("已回滚到旧版：%s" % dst)
                _notify("新版启动失败（退出码 %s），已自动恢复旧版本。\n请重新双击打开：\n%s" % (rc, dst))
                return 1
            except OSError as rexc:
                log_line("回滚失败：%s" % rexc)
                _notify("新版启动失败（退出码 %s），且自动回滚失败。\n请手动把备份文件改回原名：\n%s → %s" % (rc, bak, dst))
                return 1
        log_line("新版启动失败且没有旧版备份可回滚")
        _notify("新版启动失败（退出码 %s），且没有旧版备份可回滚。\n请手动重新安装：\n%s" % (rc, dst))
        return 1

    # 5) 确认新版已经跑起来（仍在运行或正常退出）后才清理旧备份
    if has_bak:
        try:
            os.remove(bak)
        except OSError:
            pass
    return 0


def finish_update_from_args(argv):
    """desktop.py 的 --finish-update 入口。不是这个模式返回 None。"""
    args = list(argv or [])
    if "--finish-update" not in args:
        return None
    i = args.index("--finish-update")
    rest = args[i + 1:]
    dst = rest[0] if len(rest) > 0 else ""
    pid = rest[1] if len(rest) > 1 else ""
    return finish_update(dst, pid)


def cleanup_update_leftovers():
    """启动时收拾上一次升级留下的一次性下载文件（正在用的除外）。

    旧版 .bak 不在这里删：它可能是升级过程中还没确认新版的回滚备份，
    由 finish_update 确认新版启动成功后再清理。
    """
    try:
        exe = sys.executable if is_frozen() else ""
        update_dir = os.path.join(tempfile.gettempdir(), "MultiAIDebate-update")
        if os.path.isdir(update_dir):
            for name in os.listdir(update_dir):
                p = os.path.join(update_dir, name)
                if exe and os.path.normcase(os.path.abspath(p)) == os.path.normcase(os.path.abspath(exe)):
                    continue
                try:
                    if os.path.isfile(p):
                        os.remove(p)
                except OSError:
                    pass
    except Exception:
        pass


def reset_cache():
    """测试或切换仓库后清掉检测缓存。"""
    with _cache_lock:
        _cache.clear()


def reset_download():
    """把下载状态复位（取消/失败后重试用）。"""
    with _dl_lock:
        _dl.update(state="idle", pct=0.0, received=0, total=0, error="", path="", version="", mirror="")
