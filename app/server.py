# -*- coding: utf-8 -*-
"""FastAPI 后端（网页版与 Windows 程序版共用）。

安全：
- 默认只监听 127.0.0.1；如监听非本机地址，必须设置访问口令（--token 或环境变量 DEBATE_TOKEN）。
- API Key 只存在本机用户目录（config.json），接口只回传掩码；日志与错误信息都会抹掉密钥。
"""

import logging
import os
import re
import sys
import threading
import time
import ipaddress
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

from fastapi import FastAPI, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from app import llm, providers, update, usage, version as appver
    from app.debate import DebateEngine
    from app.export import build_markdown, safe_filename
    from app.store import DEFAULT_CHARS, MAX_ROUNDS, Store, data_dir, now_iso, wallpaper_file
else:
    from . import llm, providers, update, usage, version as appver
    from .debate import DebateEngine
    from .export import build_markdown, safe_filename
    from .store import DEFAULT_CHARS, MAX_ROUNDS, Store, data_dir, now_iso, wallpaper_file

app = FastAPI(title="Multi-AI Debate", docs_url=None, redoc_url=None, openapi_url=None)
# 压缩较大的响应（长会话状态、前端脚本/样式），小响应不压缩以免白费 CPU
app.add_middleware(GZipMiddleware, minimum_size=4096)
store = Store()
engine = DebateEngine(store)
ACCESS_TOKEN = (os.environ.get("DEBATE_TOKEN") or "").strip()
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
MUTATING_METHODS = ("POST", "PUT", "PATCH", "DELETE")


def static_dir():
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return os.path.join(sys._MEIPASS, "app", "static")
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


app.mount("/static", StaticFiles(directory=static_dir()), name="static")


def _same_origin(request):
    """浏览器跨站请求校验：Origin 必须与当前 Host 一致，或 Sec-Fetch-Site 为同源。

    命令行/脚本客户端通常不带这两个头，不做限制（它们本来就能直接访问本机）。
    """
    origin = request.headers.get("origin")
    if origin:
        try:
            netloc = urlparse(origin).netloc
        except ValueError:
            return False
        return netloc.lower() == (request.headers.get("host") or "").lower()
    site = (request.headers.get("sec-fetch-site") or "").lower()
    if site and site not in ("same-origin", "none"):
        return False
    return True


def _is_loopback_host(host_header):
    """Host 里的主机名是不是本机（用于无口令的默认本机模式）。"""
    host = (host_header or "").strip()
    if not host:
        return False
    try:
        name = urlparse("//" + host).hostname
    except ValueError:
        return False
    if not name:
        return False
    if name.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def _same_base_url(a, b):
    """两个 API 地址是否指向同一个入口（用于决定能否复用已保存的 Key）。"""
    def norm(u):
        s = str(u or "").strip().rstrip("/")
        if s.endswith("/chat/completions"):
            s = s[: -len("/chat/completions")].rstrip("/")
        return s.lower()

    na = norm(a)
    return bool(na) and na == norm(b)


async def read_json_object(request):
    """读取 JSON 请求体并保证是对象；否则抛 ValueError（由调用方转 400）。"""
    try:
        body = await request.json()
    except Exception:
        raise ValueError("请求体不是合法的 JSON")
    if not isinstance(body, dict):
        raise ValueError("请求体必须是 JSON 对象")
    return body


@app.middleware("http")
async def guard(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/"):
        # DNS rebinding：恶意域名重解析到 127.0.0.1 后，Origin 与 Host 都是它自己，
        # 仅比较 Origin/Host 不够。默认无口令的本机模式必须限制 Host 只能是回环地址。
        if not ACCESS_TOKEN and not _is_loopback_host(request.headers.get("host")):
            return JSONResponse({"error": "只允许通过本机地址访问"}, status_code=403)
        if request.method in MUTATING_METHODS and not _same_origin(request):
            return JSONResponse({"error": "跨站请求被拒绝"}, status_code=403)
        if ACCESS_TOKEN:
            supplied = (
                request.headers.get("x-debate-token")
                or request.query_params.get("token")
                or request.cookies.get("debate_token")
                or ""
            )
            if supplied != ACCESS_TOKEN:
                return JSONResponse({"error": "需要访问口令", "auth_required": True}, status_code=401)
    response = await call_next(request)
    if path.startswith("/static") or path in ("/", "/index.html"):
        response.headers["Cache-Control"] = "no-store"
    elif path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.get("/")
def index():
    return FileResponse(os.path.join(static_dir(), "index.html"))


def _session_payload(session_id=None, after=None):
    sid = session_id or store.current
    session = None
    if sid:
        snap = engine.snapshot(sid, after=after)
        if snap is not None:
            session = snap
    settings = store.get_settings()
    return {
        "roles": store.public_roles(),
        "sessions": store.list_sessions(),
        "session": session,
        "current": sid,
        "limits": {"max_rounds": MAX_ROUNDS, "default_chars": DEFAULT_CHARS},
        "unit": settings.get("price_unit"),
        "settings": settings,
        "data_dir": str(data_dir()),
        "auth_required": bool(ACCESS_TOKEN),
        "version": appver.VERSION,
        "self_update": update.can_self_update(),
        "data_warnings": list(getattr(store, "data_warnings", [])),
    }


# ---------------- 版本与更新 ----------------


def _update_repo():
    return (store.get_settings().get("update_repo") or appver.UPDATE_REPO).strip()


def _update_auto():
    return bool(store.get_settings().get("update_auto", True))


def _update_extra_sources():
    return list(store.get_settings().get("update_sources") or [])


def _update_mirror_on():
    return bool(store.get_settings().get("update_mirror", True))


def _update_mirror_list():
    """开启镜像加速时参与测速的反代镜像；自定义了 GitHub API（测试/自建反代）时只用直连。"""
    if not _update_mirror_on():
        return None
    if os.environ.get("DEBATE_GITHUB_API"):
        return None
    if (os.environ.get("DEBATE_MIRRORS") or "").strip().lower() in ("0", "false", "off", "no"):
        return None
    return list(update.MIRRORS)


def _update_candidates():
    """当前选中的源 + 自己加的多个源（去重）。"""
    return update.repo_candidates(_update_repo(), _update_extra_sources())


def _resolve_update(force=False):
    """按设置决定：自动模式或开了镜像加速时并发测速（仓库 × 镜像）挑最快的，否则只用当前选中的源。"""
    cands = _update_candidates()
    mirrors = _update_mirror_list()
    if not _update_auto():
        # 关掉“自动选最快的源”就只用当前选中的仓库；镜像仍可以在它自己的
        # 多个反代之间选最快的，但绝不能把其它自定义仓库拿来更新。
        cands = cands[:1]
    if (len(cands) > 1) or mirrors:
        res = update.check_best(cands, force=force, mirrors=mirrors)
    else:
        res = update.check_latest(cands[0] if cands else _update_repo(), force=force)
        res.setdefault("auto", False)
        res.setdefault("source_ms", 0)
        res.setdefault("tried", [])
    return res


def _source_payload():
    return {
        "selected": _update_repo(),
        "sources": _update_candidates(),
        "extra": _update_extra_sources(),
        "default_repo": appver.UPDATE_REPO,
        "auto": _update_auto(),
        "mirror": _update_mirror_on(),
        "mirrors": [{"id": m["id"], "name": m["name"], "api": bool(m.get("api")), "dl": bool(m.get("dl"))}
                    for m in update.MIRRORS],
    }


@app.get("/api/version")
def api_version():
    repo = _update_repo()
    out = {
        "version": appver.VERSION,
        "repo": repo,
        "self_update": update.can_self_update(),
        "frozen": update.is_frozen(),
        "release_page": appver.release_page(repo),
    }
    out.update(_source_payload())
    return out


@app.get("/api/update/sources")
def api_update_sources():
    return _source_payload()


@app.post("/api/update/probe")
async def api_update_probe(request: Request):
    """给所有更新源并发测速，返回每个源的状态与耗时（界面点「测速」用）。"""
    try:
        await read_json_object(request)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    cands = _update_candidates()
    tried = update.probe_sources(cands, _update_mirror_list())
    out = _source_payload()
    out["tried"] = tried
    out["fastest"] = tried[0]["repo"] if tried else ""
    return out


@app.get("/api/update/check")
def api_update_check(force: int = 0):
    res = _resolve_update(force=bool(force))
    res["self_update"] = update.can_self_update()
    used = res.get("repo") or _update_repo()
    res["release_page"] = appver.release_page(used)
    res["auto"] = bool(res.get("auto"))
    res["selected_repo"] = _update_repo()
    return res


@app.post("/api/update/download")
async def api_update_download(request: Request):
    try:
        await read_json_object(request)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    info = _resolve_update(force=True)
    if info.get("error"):
        return JSONResponse({"error": info["error"]}, status_code=400)
    if not info.get("has_update"):
        return JSONResponse({"error": "已经是最新版本（v%s）" % appver.VERSION}, status_code=400)
    asset = info.get("asset")
    if not asset:
        return JSONResponse({"error": "这个版本没有可下载的安装包，请到 Release 页面下载"}, status_code=409)
    if update.download_state().get("state") != "downloading":
        update.reset_download()
    ok, msg = update.start_download(asset, info.get("latest") or "", info.get("mirror") or "")
    if not ok:
        return JSONResponse({"error": msg}, status_code=409)
    return {"ok": True, "version": info.get("latest") or "", "asset": asset.get("name"), "size": asset.get("size")}


@app.get("/api/update/progress")
def api_update_progress():
    state = update.download_state()
    state["self_update"] = update.can_self_update()
    return state


@app.post("/api/update/apply")
async def api_update_apply(request: Request):
    try:
        await read_json_object(request)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    ok, msg = update.apply_downloaded()
    if not ok:
        update.log_line("升级请求被拒绝：%s" % msg)
        return JSONResponse({"error": msg}, status_code=400)
    if getattr(sys, "frozen", False):
        # 让响应先发出去，再退出进程；新版进程会等本进程退出后覆盖 exe 并启动新版
        threading.Timer(0.8, lambda: os._exit(0)).start()
    return {"ok": True, "restarting": True, "log": update.log_path()}


@app.get("/api/update/log")
def api_update_log():
    """最近一次升级的日志（界面「升级日志」按钮用）。"""
    return {"path": update.log_path(), "text": update.read_log()}


@app.get("/api/state")
def api_state(session_id: str = "", after: str = ""):
    """轮询用状态接口。after=最后一条消息 id 时只回传增量消息（客户端合并）。"""
    return _session_payload(session_id or None, after=after or None)


# ---------------- 服务商预设（API 地址下拉列表 / 本机网关扫描） ----------------


@app.get("/api/providers")
def api_providers():
    return {"presets": providers.presets()}


@app.post("/api/providers/detect-local")
def api_providers_detect_local():
    """扫描本机常见端口（WorkBuddy 网关 / Ollama / LM Studio），返回可用的 base_url。"""
    try:
        found = providers.scan_local()
    except Exception as exc:  # 扫描失败不影响手填
        return {"found": [], "error": str(exc)[:200]}
    return {"found": found}


@app.post("/api/providers/models")
async def api_providers_models(request: Request):
    """读取某个 base_url 下的模型列表（GET /models），用于填模型名。"""
    try:
        body = await read_json_object(request)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    base_url = str(body.get("base_url") or "").strip()
    api_key = str(body.get("api_key") or "").strip()
    if not api_key and body.get("role_id"):
        # 密钥框留空时用已保存的密钥去读模型列表（前端拿不到明文）
        saved = store.get_role(str(body.get("role_id")))
        if saved and (saved.get("api_key") or "").strip():
            if _same_base_url(base_url, saved.get("base_url")):
                api_key = (saved.get("api_key") or "").strip()
            else:
                return JSONResponse(
                    {"error": "API 地址和已保存的不一致，请先填写新的 API Key 再读取模型"},
                    status_code=400)
    if not base_url:
        return JSONResponse({"error": "先填写 API 地址"}, status_code=400)
    models, err = providers.list_models(base_url, api_key)
    if err:
        return {"models": [], "error": err}
    return {"models": models, "error": ""}


# ---------------- 角色 ----------------

@app.api_route("/api/roles", methods=["POST", "PUT"])
async def api_save_roles(request: Request):
    try:
        body = await read_json_object(request)
        store.replace_roles(body.get("roles"))
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return {"roles": store.public_roles()}


@app.post("/api/roles/{role_id}/duplicate")
def api_duplicate_role(role_id: str):
    try:
        new_role = store.duplicate_role(role_id)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    public = next((r for r in store.public_roles() if r["id"] == new_role["id"]), None)
    return {"role": public, "roles": store.public_roles()}


def _public_role(role_id):
    return next((r for r in store.public_roles() if r["id"] == role_id), None)


@app.post("/api/roles/{role_id}/balance")
def api_role_balance(role_id: str):
    role = store.get_role(role_id)
    if not role:
        return JSONResponse({"error": "角色不存在"}, status_code=404)
    info = usage.query_balance(role.get("base_url"), role.get("api_key"))
    info["checked_at"] = now_iso()
    store.set_balance(role_id, info)
    return {"balance": info, "role": _public_role(role_id)}


@app.get("/api/usage")
def api_usage():
    return {"usage": store.usage_summary(), "unit": store.get_settings().get("price_unit"),
            "roles": store.public_roles()}


@app.post("/api/settings")
async def api_save_settings(request: Request):
    try:
        body = await read_json_object(request)
        settings = store.set_settings(body)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return {"settings": settings, "unit": settings.get("price_unit"), "usage": store.usage_summary()}


# ---------------- 外观：角色头像 / 壁纸（图片存本机，接口按需读取） ----------------

@app.get("/api/avatars/{role_id}")
def api_get_avatar(role_id: str):
    f = store.avatar_file(role_id)
    if not f:
        return JSONResponse({"error": "该角色没有自定义头像"}, status_code=404)
    return FileResponse(str(f), headers={"Cache-Control": "no-store"})


@app.post("/api/avatars/{role_id}")
async def api_upload_avatar(role_id: str, request: Request):
    try:
        body = await read_json_object(request)
        url = store.save_avatar(role_id, body.get("data_url") or body.get("image") or "")
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return {"role": _public_role(role_id), "avatar_url": url}


@app.delete("/api/avatars/{role_id}")
def api_delete_avatar(role_id: str):
    if not store.get_role(role_id):
        return JSONResponse({"error": "角色不存在"}, status_code=404)
    store.clear_avatar(role_id)
    return {"role": _public_role(role_id)}


@app.get("/api/wallpaper")
def api_get_wallpaper():
    f = wallpaper_file()
    if not f:
        return JSONResponse({"error": "没有自定义壁纸"}, status_code=404)
    return FileResponse(str(f), headers={"Cache-Control": "no-store"})


@app.post("/api/settings/wallpaper")
async def api_upload_wallpaper(request: Request):
    try:
        body = await read_json_object(request)
        settings = store.save_wallpaper(body.get("data_url") or body.get("image") or "")
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return {"settings": settings}


@app.delete("/api/settings/wallpaper")
def api_delete_wallpaper():
    return {"settings": store.clear_wallpaper()}


def _do_check(role):
    rid = role["id"]
    if (role.get("channel") or "api") == "prompt":
        store.set_connection(rid, "connected", "", "在线接入（手动粘贴）")
        return
    missing = []
    if not (role.get("base_url") or "").strip():
        missing.append("API 地址")
    if not (role.get("model") or "").strip():
        missing.append("模型名")
    if missing:
        store.set_connection(rid, "disconnected", "配置不完整", "缺少：" + "、".join(missing))
        return
    store.set_connection(rid, "checking", "", "")
    ok, category, detail, ms = llm.check_connection(role.get("base_url"), role.get("api_key"), role.get("model"))
    if ok:
        store.set_connection(rid, "connected", "", "延迟 %d ms" % ms)
    else:
        store.set_connection(rid, "disconnected", category, detail)


@app.post("/api/roles/{role_id}/check")
def api_check_role(role_id: str):
    role = store.get_role(role_id)
    if not role:
        return JSONResponse({"error": "角色不存在"}, status_code=404)
    _do_check(role)
    return {"role": next((r for r in store.public_roles() if r["id"] == role_id), None)}


@app.post("/api/roles/check-all")
def api_check_all():
    roles = store.get_roles_raw()
    for r in roles:
        store.set_connection(r["id"], "checking", "", "")
    if roles:
        with ThreadPoolExecutor(max_workers=min(8, len(roles))) as pool:
            list(pool.map(_do_check, roles))
    return {"roles": store.public_roles()}


# ---------------- 会话 ----------------

@app.post("/api/sessions")
async def api_create_session(request: Request):
    try:
        body = await read_json_object(request)
        session = engine.start_new(
            body.get("topic"),
            rounds=body.get("rounds", MAX_ROUNDS),
            max_chars=body.get("max_chars", DEFAULT_CHARS),
            ai_host=bool(body.get("ai_host")),
        )
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return {"session": engine.snapshot(session["id"]), "sessions": store.list_sessions(),
            "current": session["id"], "roles": store.public_roles()}


def _require_session(sid):
    s = store.get_session(sid)
    if not s:
        return None, JSONResponse({"error": "会话不存在"}, status_code=404)
    return s, None


@app.get("/api/sessions/{sid}")
def api_get_session(sid: str):
    _, err = _require_session(sid)
    if err:
        return err
    return {"session": engine.snapshot(sid), "sessions": store.list_sessions(), "current": sid}


@app.patch("/api/sessions/{sid}")
async def api_rename_session(sid: str, request: Request):
    session, err = _require_session(sid)
    if err:
        return err
    if engine.is_running(sid):
        return JSONResponse({"error": "辩论进行中，先停止再重命名"}, status_code=409)
    try:
        body = await read_json_object(request)
        store.rename_session(sid, body.get("title"))
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return {"session": engine.snapshot(sid), "sessions": store.list_sessions(), "current": store.current}


@app.delete("/api/sessions/{sid}")
def api_delete_session(sid: str):
    session, err = _require_session(sid)
    if err:
        return err
    if engine.is_running(sid):
        return JSONResponse({"error": "辩论进行中，先停止再删除"}, status_code=409)
    store.delete_session(sid)
    return {"sessions": store.list_sessions(), "current": store.current,
            "session": engine.snapshot(store.current) if store.current else None}


@app.post("/api/sessions/{sid}/select")
def api_select_session(sid: str):
    _, err = _require_session(sid)
    if err:
        return err
    store.current = sid
    store.persist_sessions()
    return {"current": sid, "session": engine.snapshot(sid)}


@app.post("/api/sessions/{sid}/stop")
def api_stop_session(sid: str):
    _, err = _require_session(sid)
    if err:
        return err
    try:
        session = engine.stop(sid)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return {"session": engine.snapshot(sid)}


@app.post("/api/sessions/{sid}/resume")
def api_resume_session(sid: str):
    _, err = _require_session(sid)
    if err:
        return err
    try:
        engine.resume(sid)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return {"session": engine.snapshot(sid)}


@app.post("/api/sessions/{sid}/inject")
async def api_inject_answer(sid: str, request: Request):
    """提示词接入角色：把网页 AI 的回答贴回本会话（skip=true 则跳过此步）。"""
    _, err = _require_session(sid)
    if err:
        return err
    try:
        body = await read_json_object(request)
        engine.inject_answer(sid, body.get("text"), skip=bool(body.get("skip")))
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return {"session": engine.snapshot(sid), "sessions": store.list_sessions(),
            "current": sid, "roles": store.public_roles()}


@app.post("/api/sessions/{sid}/message")
async def api_session_message(sid: str, request: Request):
    _, err = _require_session(sid)
    if err:
        return err
    try:
        body = await read_json_object(request)
        engine.add_user_message(sid, body.get("text"))
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return {"session": engine.snapshot(sid)}


@app.post("/api/sessions/{sid}/export")
def api_export_session(sid: str):
    session, err = _require_session(sid)
    if err:
        return err
    md = build_markdown(session, unit=store.get_settings().get("price_unit"))
    filename = "%s_%s.md" % (safe_filename(session.get("title") or session.get("topic")), time.strftime("%Y%m%d-%H%M%S"))
    folder = os.path.join(str(data_dir()), "exports")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, filename)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(md)
    return {"path": path, "filename": filename, "markdown": md}


@app.get("/api/sessions/{sid}/export.md")
def api_export_markdown(sid: str):
    session, err = _require_session(sid)
    if err:
        return err
    md = build_markdown(session, unit=store.get_settings().get("price_unit"))
    filename = safe_filename(session.get("title") or session.get("topic")) + ".md"
    from urllib.parse import quote
    headers = {"Content-Disposition": "attachment; filename*=UTF-8''%s" % quote(filename)}
    return PlainTextResponse(md, media_type="text/markdown; charset=utf-8", headers=headers)


if __name__ == "__main__":
    import argparse

    import uvicorn

    parser = argparse.ArgumentParser(description="多AI辩论 网页版")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址，默认只监听本机 127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--token", default="", help="访问口令（监听非本机地址时必填，也可用环境变量 DEBATE_TOKEN）")
    args = parser.parse_args()

    token = (args.token or os.environ.get("DEBATE_TOKEN") or "").strip()
    if args.host not in LOCAL_HOSTS and not token:
        print("拒绝启动：监听 %s 不是本机地址，必须同时设置访问口令 --token / DEBATE_TOKEN。" % args.host, file=sys.stderr)
        sys.exit(2)
    if token:
        ACCESS_TOKEN = token
        os.environ["DEBATE_TOKEN"] = token

    # 访问日志里把查询参数中的口令打码（例如导出链接 ?token=...）
    class _TokenMaskFilter(logging.Filter):
        def filter(self, record):
            try:
                if isinstance(record.args, tuple):
                    record.args = tuple(
                        re.sub(r"(token=)[^&\s\"']+", r"\1***", a) if isinstance(a, str) else a
                        for a in record.args
                    )
                if isinstance(record.msg, str):
                    record.msg = re.sub(r"(token=)[^&\s\"']+", r"\1***", record.msg)
            except Exception:
                pass
            return True

    access_logger = logging.getLogger("uvicorn.access")
    access_logger.addFilter(_TokenMaskFilter())

    print("多AI辩论 网页版：http://%s:%d%s" % (args.host, args.port, ("/?token=" + token) if token else ""))
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
