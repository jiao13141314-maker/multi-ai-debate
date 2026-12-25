# -*- coding: utf-8 -*-
"""本地数据层：角色配置、连接状态、历史会话（全部存本机用户目录）。"""

import json
import os
import re
import sys
import threading
import time
import uuid
from pathlib import Path

KINDS = ("proposer", "critic", "host")
KIND_LABEL = {"proposer": "提议", "critic": "质疑", "host": "主持人"}
DEFAULT_COLORS = ["#3B82F6", "#F59E0B", "#10B981", "#8B5CF6", "#EC4899", "#06B6D4", "#EF4444", "#14B8A6"]
ROLE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")

MAX_ROUNDS = 2
DEFAULT_CHARS = 150
DEFAULT_UNIT = "元"

CHANNELS = ("api", "prompt")          # api=Key 直连；prompt=提示词接入（网页对话手动粘贴）
THEMES = ("light", "dark", "auto")
FONTS = ("system", "yahei", "songti", "kaiti", "mono")
WALLPAPERS = ("none", "aurora", "sunset", "mint", "paper", "custom")
TEXT_COLOR_RE = COLOR_RE
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")

try:  # 更新源默认值放在 app/version.py，避免两处写死
    from .version import UPDATE_REPO as DEFAULT_UPDATE_REPO
except Exception:  # pragma: no cover - 单独拷某文件时也能跑
    DEFAULT_UPDATE_REPO = ""

DEFAULT_SETTINGS = {
    "price_unit": DEFAULT_UNIT,
    "theme": "light",
    "font_size": 14,
    "font_family": "system",
    "text_color": "",
    "wallpaper": "none",
    "wallpaper_dim": 55,
    "wallpaper_ver": 0,
    "update_repo": DEFAULT_UPDATE_REPO,
    "update_sources": [],
    "update_auto": True,
    "update_mirror": True,
}
AVATAR_MAX_BYTES = 2 * 1024 * 1024
WALLPAPER_MAX_BYTES = 6 * 1024 * 1024
DATA_URL_RE = re.compile(r"^data:image/(png|jpeg|jpg|webp|gif);base64,([A-Za-z0-9+/=\s]+)$")
MIME_EXT = {"png": "png", "jpeg": "jpg", "jpg": "jpg", "webp": "webp", "gif": "gif"}

_lock = threading.RLock()


def data_dir():
    env = os.environ.get("DEBATE_DATA_DIR")
    if env:
        p = Path(env).expanduser()
    elif sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home())
        p = Path(base) / "MultiAIDebate"
    elif sys.platform == "darwin":
        p = Path.home() / "Library" / "Application Support" / "MultiAIDebate"
    else:
        p = Path.home() / ".multi-ai-debate"
    p.mkdir(parents=True, exist_ok=True)
    return p


def config_path():
    return data_dir() / "config.json"


def sessions_path():
    return data_dir() / "sessions.json"


def usage_path():
    return data_dir() / "usage.json"


def exports_dir():
    p = data_dir() / "exports"
    p.mkdir(parents=True, exist_ok=True)
    return p


def avatars_dir():
    p = data_dir() / "avatars"
    p.mkdir(parents=True, exist_ok=True)
    return p


def wallpaper_file():
    """自定义壁纸文件（不存在返回 None）。"""
    for ext in ("jpg", "png", "webp", "gif"):
        f = data_dir() / ("wallpaper." + ext)
        if f.exists():
            return f
    return None


def now_iso():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _read_json(path, default, warnings=None):
    """读 JSON；文件不存在返回 default。

    文件存在但损坏时，先把它改名备份成 ``*.corrupt-<时间>``，再返回 default。
    绝不能把损坏文件当“首次运行”直接覆盖掉——否则一次截断/手改错就能让
    角色、设置和会话全部无声消失。
    """
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as exc:
        backup = None
        stamp = time.strftime("%Y%m%d-%H%M%S")
        candidate = "%s.corrupt-%s" % (path, stamp)
        idx = 1
        while os.path.exists(candidate):
            candidate = "%s.corrupt-%s-%d" % (path, stamp, idx)
            idx += 1
        try:
            os.replace(str(path), candidate)
            backup = candidate
        except OSError:
            pass
        if backup:
            msg = "数据文件读取失败，原文件已备份到 %s（原因：%s）" % (backup, str(exc)[:160])
        else:
            msg = "数据文件读取失败且无法备份：%s（原因：%s）" % (path, str(exc)[:160])
        if warnings is not None:
            warnings.append(msg)
        try:
            print("警告：" + msg, file=sys.stderr)
        except Exception:
            pass
        return default


def _write_json(path, data, pretty=True):
    """原子写入 JSON。pretty=False 时紧凑输出（会话/账本文件大且不需人读，写盘快很多）。"""
    tmp = str(path) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        if pretty:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        else:
            json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def _default_roles():
    base = "https://api.openai.com/v1"
    model = "gpt-4o-mini"
    return [
        {"id": "r-" + uuid.uuid4().hex[:8], "name": "提议者", "color": "#3B82F6", "kind": "proposer",
         "base_url": base, "api_key": "", "model": model},
        {"id": "r-" + uuid.uuid4().hex[:8], "name": "质疑者", "color": "#F59E0B", "kind": "critic",
         "base_url": base, "api_key": "", "model": model},
        {"id": "r-" + uuid.uuid4().hex[:8], "name": "补充者", "color": "#10B981", "kind": "proposer",
         "base_url": base, "api_key": "", "model": model},
    ]


def mask_key(key):
    key = key or ""
    if not key:
        return ""
    if len(key) <= 8:
        return "•" * 6
    return key[:3] + "••••••" + key[-4:]


def _base_key(url):
    """比较 base_url 用的宽松规范化（只用于判断“是否还是同一个地址”）。"""
    s = str(url or "").strip().rstrip("/")
    if s.endswith("/chat/completions"):
        s = s[: -len("/chat/completions")].rstrip("/")
    return s.lower()


def _price(value, fallback=0.0):
    try:
        num = float(value)
    except (TypeError, ValueError):
        num = float(fallback or 0)
    if num != num or num < 0:  # NaN / 负数
        num = 0.0
    return min(num, 1e7)


def clean_roles(incoming, old_roles):
    """校验并合并角色列表：名称必填且不可重复；api_key 为空时沿用旧值。"""
    if not isinstance(incoming, list):
        raise ValueError("roles 必须是数组")
    old_by_id = {r["id"]: r for r in old_roles}
    out = []
    names = set()
    for raw in incoming:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "").strip()
        if not name:
            raise ValueError("角色名称不能为空")
        if len(name) > 20:
            raise ValueError("角色名称不能超过 20 个字：%s" % name)
        if name in names:
            raise ValueError("角色名称不能重复：%s" % name)
        names.add(name)
        raw_id = str(raw.get("id") or "").strip()
        # id 只允许安全字符，防止拼进 HTML 属性/选择器时注入
        rid = raw_id if ROLE_ID_RE.match(raw_id) else "r-" + uuid.uuid4().hex[:8]
        old = old_by_id.get(raw_id) or old_by_id.get(rid) or {}
        kind = raw.get("kind") if raw.get("kind") in KINDS else "proposer"
        color = str(raw.get("color") or "").strip()
        if not COLOR_RE.match(color):
            color = DEFAULT_COLORS[len(out) % len(DEFAULT_COLORS)]
        key = str(raw.get("api_key") or "").strip()
        if "•" in key or key == "***":
            # 有些客户端会把 /api/state 返回的掩码原样 POST 回来；它只是显示值，
            # 绝不能当新 Key 存进去，否则真实密钥会被覆盖。
            key = ""
        if not key:
            old_key = old.get("api_key", "")
            # 地址都换了就不能再把旧 Key 发到新主机（“留空不修改”只适用于同一地址）。
            if old_key and _base_key(old.get("base_url")) == _base_key(raw.get("base_url")):
                key = old_key
        out.append({
            "id": rid,
            "name": name,
            "color": color,
            "kind": kind,
            "base_url": str(raw.get("base_url") or "").strip(),
            "api_key": key,
            "model": str(raw.get("model") or "").strip(),
            "price_in": _price(raw.get("price_in", old.get("price_in", 0))),
            "price_out": _price(raw.get("price_out", old.get("price_out", 0))),
            "channel": raw.get("channel") if raw.get("channel") in CHANNELS else old.get("channel", "api"),
        })
    # id 去重
    seen = set()
    for r in out:
        while r["id"] in seen:
            r["id"] = "r-" + uuid.uuid4().hex[:8]
        seen.add(r["id"])
    return out


def _decode_data_url(data_url):
    """解析 data:image/...;base64,... ，返回 (bytes, 扩展名)。"""
    m = DATA_URL_RE.match(str(data_url or "").strip())
    if not m:
        raise ValueError("图片格式不支持，请上传 png/jpg/webp/gif")
    import base64
    try:
        data = base64.b64decode(m.group(2), validate=False)
    except Exception:
        raise ValueError("图片数据损坏，请重新选择")
    if not data:
        raise ValueError("图片内容为空")
    return data, MIME_EXT.get(m.group(1), "png")


def clean_settings(incoming, base):
    """校验外观/计价设置；非法值抛 ValueError，缺省字段沿用 base。"""
    out = dict(base)
    if "price_unit" in incoming:
        unit = str(incoming.get("price_unit") or "").strip()
        if len(unit) > 8:
            raise ValueError("计价单位不能超过 8 个字")
        out["price_unit"] = unit or DEFAULT_UNIT
    if "theme" in incoming:
        theme = str(incoming.get("theme") or "").strip()
        if theme not in THEMES:
            raise ValueError("主题只能是 light / dark / auto")
        out["theme"] = theme
    if "font_size" in incoming:
        try:
            size = int(float(incoming.get("font_size")))
        except (TypeError, ValueError):
            size = DEFAULT_SETTINGS["font_size"]
        out["font_size"] = max(12, min(20, size))
    if "font_family" in incoming:
        fam = str(incoming.get("font_family") or "").strip()
        if fam not in FONTS:
            raise ValueError("字体只能是 " + " / ".join(FONTS))
        out["font_family"] = fam
    if "text_color" in incoming:
        color = str(incoming.get("text_color") or "").strip()
        if color and not TEXT_COLOR_RE.match(color):
            raise ValueError("文字颜色需为 #RGB 或 #RRGGBB")
        out["text_color"] = color
    if "wallpaper" in incoming:
        wp = str(incoming.get("wallpaper") or "").strip()
        if wp not in WALLPAPERS:
            raise ValueError("壁纸只能是 " + " / ".join(WALLPAPERS))
        out["wallpaper"] = wp
    if "wallpaper_dim" in incoming:
        try:
            dim = int(float(incoming.get("wallpaper_dim")))
        except (TypeError, ValueError):
            dim = DEFAULT_SETTINGS["wallpaper_dim"]
        out["wallpaper_dim"] = max(0, min(85, dim))
    if "update_repo" in incoming:
        repo = str(incoming.get("update_repo") or "").strip()
        repo = re.sub(r"^https?://(www\.)?github\.com/", "", repo, flags=re.I).strip("/")
        if repo.lower().endswith(".git"):
            repo = repo[:-4]
        if repo and not REPO_RE.match(repo):
            raise ValueError("更新源要填 GitHub 的 owner/repo，例如 someone/multi-ai-debate")
        out["update_repo"] = repo or DEFAULT_UPDATE_REPO
    if "update_auto" in incoming:
        val = incoming.get("update_auto")
        if isinstance(val, str):
            val = val.strip().lower() in ("1", "true", "yes", "on", "是")
        out["update_auto"] = bool(val)
    if "update_mirror" in incoming:
        val = incoming.get("update_mirror")
        if isinstance(val, str):
            val = val.strip().lower() in ("1", "true", "yes", "on", "是")
        out["update_mirror"] = bool(val)
    if "update_sources" in incoming:
        raw = incoming.get("update_sources")
        if raw is None:
            raw = []
        if isinstance(raw, str):
            raw = [x for x in re.split(r"[\s,;，；]+", raw) if x]
        if not isinstance(raw, list):
            raise ValueError("更新源列表格式不对")
        clean = []
        for item in raw:
            r = str(item or "").strip()
            r = re.sub(r"^https?://(www\.)?github\.com/", "", r, flags=re.I).strip("/")
            if r.lower().endswith(".git"):
                r = r[:-4]
            if not r:
                continue
            if not REPO_RE.match(r):
                raise ValueError("更新源要填 GitHub 的 owner/repo，例如 someone/multi-ai-debate")
            if r not in clean:
                clean.append(r)
        if len(clean) > 10:
            raise ValueError("自定义更新源最多 10 个")
        out["update_sources"] = clean
    if "wallpaper_ver" in incoming:
        try:
            out["wallpaper_ver"] = max(0, int(incoming.get("wallpaper_ver")))
        except (TypeError, ValueError):
            pass
    return out


class Store:
    """roles + 连接状态（内存）+ sessions。"""

    def __init__(self):
        self.lock = threading.RLock()
        self.roles = []
        self.connections = {}
        self.balances = {}
        self.settings = dict(DEFAULT_SETTINGS)
        self.usage = {"total": self._empty_bucket(), "by_role": {}, "by_day": {}}
        self.sessions = []
        self.current = None
        self.data_warnings = []
        self._load()

    # ---------------- 载入/落盘 ----------------

    def _load(self):
        with self.lock:
            cfg = _read_json(config_path(), None, self.data_warnings)
            if isinstance(cfg, dict) and isinstance(cfg.get("roles"), list) and cfg["roles"]:
                self.roles = cfg["roles"]
                for r in self.roles:
                    r.setdefault("price_in", 0.0)
                    r.setdefault("price_out", 0.0)
            else:
                self.roles = _default_roles()
            if isinstance(cfg, dict) and isinstance(cfg.get("settings"), dict):
                for key, val in cfg["settings"].items():
                    try:
                        self.settings = clean_settings({key: val}, self.settings)
                    except ValueError:
                        pass  # 旧配置里不合法的值直接忽略，用默认值
            if not (isinstance(cfg, dict) and isinstance(cfg.get("roles"), list) and cfg["roles"]):
                self._save_config()
            data = _read_json(sessions_path(), None, self.data_warnings)
            if isinstance(data, dict) and isinstance(data.get("sessions"), list):
                self.sessions = data["sessions"]
                self.current = data.get("current")
                # 上次进程退出时还在跑的会话按“已暂停”处理（重启后提示继续）
                for s in self.sessions:
                    if s.get("status") == "running":
                        s["status"] = "paused"
                    elif s.get("status") == "waiting" and not s.get("awaiting"):
                        s["status"] = "paused"
            else:
                self.sessions = []
                self.current = None
            usage = _read_json(usage_path(), None, self.data_warnings)
            if isinstance(usage, dict):
                total = usage.get("total")
                if isinstance(total, dict):
                    self.usage["total"] = self._merge_bucket(total)
                by_role = usage.get("by_role")
                if isinstance(by_role, dict):
                    self.usage["by_role"] = {k: self._merge_bucket(v) for k, v in by_role.items() if isinstance(v, dict)}
                by_day = usage.get("by_day")
                if isinstance(by_day, dict):
                    self.usage["by_day"] = {k: self._merge_bucket(v) for k, v in by_day.items() if isinstance(v, dict)}

    def _save_config(self):
        _write_json(config_path(), {"roles": self.roles, "settings": self.settings})

    def _save_usage(self):
        try:
            _write_json(usage_path(), self.usage, pretty=False)
        except OSError:
            pass

    @staticmethod
    def _empty_bucket():
        return {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0,
                "cost": 0.0, "has_cost": False, "estimated_calls": 0}

    @classmethod
    def _merge_bucket(cls, raw):
        b = cls._empty_bucket()
        for k in ("calls", "prompt_tokens", "completion_tokens", "total_tokens", "estimated_calls"):
            try:
                b[k] = max(0, int(raw.get(k) or 0))
            except (TypeError, ValueError):
                b[k] = 0
        try:
            b["cost"] = round(float(raw.get("cost") or 0), 6)
        except (TypeError, ValueError):
            b["cost"] = 0.0
        b["has_cost"] = bool(raw.get("has_cost"))
        for k in ("name", "model"):
            if raw.get(k):
                b[k] = str(raw[k])[:60]
        return b

    def persist_sessions(self):
        with self.lock:
            try:
                _write_json(sessions_path(), {"sessions": self.sessions, "current": self.current}, pretty=False)
            except OSError:
                pass

    # ---------------- 角色 ----------------

    def get_roles_raw(self):
        with self.lock:
            return [dict(r) for r in self.roles]

    def get_role(self, role_id):
        with self.lock:
            for r in self.roles:
                if r["id"] == role_id:
                    return dict(r)
        return None

    def replace_roles(self, incoming):
        with self.lock:
            cleaned = clean_roles(incoming, self.roles)
            if not cleaned:
                raise ValueError("至少保留 1 个角色")
            self.roles = cleaned
            self._save_config()
            ids = {r["id"] for r in self.roles}
            self.connections = {k: v for k, v in self.connections.items() if k in ids}
            return self.get_roles_raw()

    def duplicate_role(self, role_id):
        """复制一份角色配置（名称自动加“副本”，不复制连接状态）。"""
        with self.lock:
            src = self.get_role(role_id)
            if not src:
                raise ValueError("角色不存在")
            names = {r["name"] for r in self.roles}
            base = (src["name"] + "副本")[:18]
            name = base
            idx = 2
            while name in names:
                name = "%s%d" % (base[:16], idx)
                idx += 1
            new = dict(src)
            new["id"] = "r-" + uuid.uuid4().hex[:8]
            new["name"] = name
            new["color"] = DEFAULT_COLORS[len(self.roles) % len(DEFAULT_COLORS)]
            self.roles.append(new)
            self._save_config()
            return new

    def get_connection(self, role_id):
        with self.lock:
            c = self.connections.get(role_id)
            return dict(c) if c else {"status": "unknown", "reason": "", "detail": "", "checked_at": None}

    def set_connection(self, role_id, status, reason="", detail=""):
        with self.lock:
            self.connections[role_id] = {
                "status": status, "reason": reason, "detail": detail, "checked_at": now_iso(),
            }

    def public_roles(self):
        out = []
        for r in self.get_roles_raw():
            item = dict(r)
            item["api_key"] = mask_key(r.get("api_key", ""))
            item["has_key"] = bool(r.get("api_key"))
            item["kind_label"] = KIND_LABEL.get(r.get("kind"), "提议")
            item.update(self.get_connection(r["id"]))
            item["conn_status"] = item.pop("status", "unknown")
            item["conn_reason"] = item.pop("reason", "")
            item["conn_detail"] = item.pop("detail", "")
            item["conn_checked_at"] = item.pop("checked_at", None)
            item["balance"] = self.get_balance(r["id"])
            item["channel"] = r.get("channel") or "api"
            item["avatar_url"] = self.avatar_url(r["id"])
            item["has_avatar"] = bool(item["avatar_url"])
            out.append(item)
        return out

    # ---------------- 设置 / 用量账本 / 余额缓存 ----------------

    def get_settings(self):
        with self.lock:
            return dict(self.settings)

    def set_settings(self, incoming):
        if not isinstance(incoming, dict):
            raise ValueError("settings 必须是对象")
        with self.lock:
            self.settings = clean_settings(incoming, self.settings)
            self._save_config()
            return dict(self.settings)

    # ---------------- 头像 / 壁纸（图片存本机数据目录，不进 config.json） ----------------

    def avatar_file(self, role_id):
        if not ROLE_ID_RE.match(str(role_id or "")):
            return None
        for ext in ("png", "jpg", "webp", "gif"):
            f = avatars_dir() / ("%s.%s" % (role_id, ext))
            if f.exists():
                return f
        return None

    def avatar_url(self, role_id):
        f = self.avatar_file(role_id)
        if not f:
            return ""
        try:
            ver = int(f.stat().st_mtime)
        except OSError:
            ver = 0
        return "/api/avatars/%s?v=%d" % (role_id, ver)

    def save_avatar(self, role_id, data_url):
        if not self.get_role(role_id):
            raise ValueError("角色不存在")
        data, ext = _decode_data_url(data_url)
        if len(data) > AVATAR_MAX_BYTES:
            raise ValueError("头像图片太大（请小于 2MB）")
        self.clear_avatar(role_id)
        f = avatars_dir() / ("%s.%s" % (role_id, ext))
        f.write_bytes(data)
        return self.avatar_url(role_id)

    def clear_avatar(self, role_id):
        if not ROLE_ID_RE.match(str(role_id or "")):
            return
        for ext in ("png", "jpg", "webp", "gif"):
            f = avatars_dir() / ("%s.%s" % (role_id, ext))
            try:
                if f.exists():
                    f.unlink()
            except OSError:
                pass

    def save_wallpaper(self, data_url):
        data, ext = _decode_data_url(data_url)
        if len(data) > WALLPAPER_MAX_BYTES:
            raise ValueError("壁纸图片太大（请小于 6MB）")
        with self.lock:
            for old in data_dir().glob("wallpaper.*"):
                try:
                    old.unlink()
                except OSError:
                    pass
            (data_dir() / ("wallpaper." + ext)).write_bytes(data)
            self.settings["wallpaper"] = "custom"
            self.settings["wallpaper_ver"] = int(self.settings.get("wallpaper_ver") or 0) + 1
            self._save_config()
            return dict(self.settings)

    def clear_wallpaper(self):
        with self.lock:
            for old in data_dir().glob("wallpaper.*"):
                try:
                    old.unlink()
                except OSError:
                    pass
            if self.settings.get("wallpaper") == "custom":
                self.settings["wallpaper"] = "none"
            self.settings["wallpaper_ver"] = int(self.settings.get("wallpaper_ver") or 0) + 1
            self._save_config()
            return dict(self.settings)

    def add_usage(self, role_id, role_name, model, usage):
        """记一笔消耗（total / 按角色 / 按天），并落盘到 usage.json。"""
        try:
            prompt = max(0, int(usage.get("prompt_tokens") or 0))
            completion = max(0, int(usage.get("completion_tokens") or 0))
            total = max(0, int(usage.get("total_tokens") or (prompt + completion)))
        except (TypeError, ValueError, AttributeError):
            return
        cost = usage.get("cost")
        estimated = bool(usage.get("estimated"))
        day = time.strftime("%Y-%m-%d")
        with self.lock:
            def bump(bucket):
                bucket["calls"] = int(bucket.get("calls") or 0) + 1
                bucket["prompt_tokens"] = int(bucket.get("prompt_tokens") or 0) + prompt
                bucket["completion_tokens"] = int(bucket.get("completion_tokens") or 0) + completion
                bucket["total_tokens"] = int(bucket.get("total_tokens") or 0) + total
                if estimated:
                    bucket["estimated_calls"] = int(bucket.get("estimated_calls") or 0) + 1
                if cost is not None:
                    bucket["cost"] = round(float(bucket.get("cost") or 0) + float(cost), 6)
                    bucket["has_cost"] = True

            bump(self.usage["total"])
            role_bucket = self.usage["by_role"].setdefault(role_id, self._empty_bucket())
            role_bucket["name"] = (role_name or "")[:60]
            role_bucket["model"] = (model or "")[:60]
            bump(role_bucket)
            day_bucket = self.usage["by_day"].setdefault(day, self._empty_bucket())
            bump(day_bucket)
            # 只保留最近 60 天
            if len(self.usage["by_day"]) > 60:
                for old_day in sorted(self.usage["by_day"])[:-60]:
                    self.usage["by_day"].pop(old_day, None)
            self._save_usage()

    @staticmethod
    def _public_bucket(bucket, unit):
        return {
            "calls": int(bucket.get("calls") or 0),
            "prompt_tokens": int(bucket.get("prompt_tokens") or 0),
            "completion_tokens": int(bucket.get("completion_tokens") or 0),
            "total_tokens": int(bucket.get("total_tokens") or 0),
            "cost": bucket.get("cost") if bucket.get("has_cost") else None,
            "estimated_calls": int(bucket.get("estimated_calls") or 0),
            "unit": unit,
        }

    def usage_summary(self):
        with self.lock:
            unit = self.settings.get("price_unit") or DEFAULT_UNIT
            today = time.strftime("%Y-%m-%d")
            roles = []
            for rid, bucket in self.usage["by_role"].items():
                item = self._public_bucket(bucket, unit)
                item["role_id"] = rid
                item["name"] = bucket.get("name") or ""
                item["model"] = bucket.get("model") or ""
                live_role = next((r for r in self.roles if r["id"] == rid), None)
                item["exists"] = bool(live_role)
                if live_role:
                    item["name"] = live_role["name"]
                    item["model"] = live_role.get("model", "")
                roles.append(item)
            roles.sort(key=lambda x: (-x["total_tokens"], x["name"]))
            days = []
            for day in sorted(self.usage["by_day"].keys(), reverse=True)[:14]:
                item = self._public_bucket(self.usage["by_day"][day], unit)
                item["day"] = day
                days.append(item)
            return {
                "total": self._public_bucket(self.usage["total"], unit),
                "today": self._public_bucket(self.usage["by_day"].get(today, self._empty_bucket()), unit),
                "by_role": roles,
                "by_day": days,
                "unit": unit,
            }

    def set_balance(self, role_id, info):
        with self.lock:
            self.balances[role_id] = dict(info or {})

    def get_balance(self, role_id):
        with self.lock:
            info = self.balances.get(role_id)
            return dict(info) if info else None

    # ---------------- 会话 ----------------

    def list_sessions(self):
        with self.lock:
            out = []
            for s in self.sessions:
                out.append({
                    "id": s.get("id"),
                    "title": s.get("title") or "未命名辩论",
                    "updated_at": s.get("updated_at"),
                    "created_at": s.get("created_at"),
                    "role_count": s.get("role_count", 0),
                    "status": s.get("status", "idle"),
                    "rounds": s.get("rounds", MAX_ROUNDS),
                })
            out.sort(key=lambda x: x.get("updated_at") or "", reverse=True)
            return out

    def get_session(self, sid):
        with self.lock:
            for s in self.sessions:
                if s.get("id") == sid:
                    return s
        return None

    def new_session(self, title, settings):
        with self.lock:
            sid = "s-" + uuid.uuid4().hex[:10]
            s = {
                "id": sid,
                "title": title[:60],
                "topic": title,
                "created_at": now_iso(),
                "updated_at": now_iso(),
                "status": "idle",
                "phase": None,
                "rounds": settings.get("rounds", MAX_ROUNDS),
                "max_chars": settings.get("max_chars", DEFAULT_CHARS),
                "ai_host": bool(settings.get("ai_host")),
                "order": [],
                "role_count": 0,
                "plan": [],
                "step_index": 0,
                "fail_counts": {},
                "messages": [],
            }
            self.sessions.insert(0, s)
            self.current = sid
            self.persist_sessions()
            return s

    def delete_session(self, sid):
        with self.lock:
            self.sessions = [s for s in self.sessions if s.get("id") != sid]
            if self.current == sid:
                self.current = self.sessions[0]["id"] if self.sessions else None
            self.persist_sessions()

    def rename_session(self, sid, title):
        with self.lock:
            s = self.get_session(sid)
            if not s:
                raise ValueError("会话不存在")
            title = (title or "").strip()
            if not title:
                raise ValueError("标题不能为空")
            s["title"] = title[:60]
            s["updated_at"] = now_iso()
            self.persist_sessions()
            return s
