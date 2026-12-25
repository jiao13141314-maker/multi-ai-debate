# -*- coding: utf-8 -*-
"""用量统计与余额查询。

- estimate_tokens：接口没返回 usage 时的本地估算（中文字符按 1 token，其余按 4 字符 1 token）。
- summarize_messages：汇总一个会话里所有 AI 消息的 token 与费用。
- query_balance：向各家 OpenAI 兼容服务/中转查询余额（失败不影响主流程，只提示）。
"""

import re
import threading
import time
from datetime import datetime

import requests

# 常见金额/积分显示单位，可在界面里改
DEFAULT_UNIT = "元"

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af\uff00-\uffef]")
_balance_lock = threading.Lock()


def estimate_tokens(text):
    text = str(text or "")
    if not text:
        return 0
    cjk = len(_CJK_RE.findall(text))
    other = max(0, len(text) - cjk)
    return int(round(cjk * 1.0 + other / 4.0)) or 1


def estimate_messages_tokens(messages):
    total = 0
    for m in messages or []:
        if isinstance(m, dict):
            total += estimate_tokens(m.get("content")) + 4
    return total


def make_usage(prompt_tokens, completion_tokens, unit="元", price_in=0.0, price_out=0.0, estimated=False):
    """组装单条消息的用量记录；单价为 0 时 cost 为 None（只显示 token 数）。"""
    prompt_tokens = max(0, int(prompt_tokens or 0))
    completion_tokens = max(0, int(completion_tokens or 0))
    total_tokens = prompt_tokens + completion_tokens
    try:
        price_in = float(price_in or 0)
    except (TypeError, ValueError):
        price_in = 0.0
    try:
        price_out = float(price_out or 0)
    except (TypeError, ValueError):
        price_out = 0.0
    cost = None
    if price_in > 0 or price_out > 0:
        cost = round(prompt_tokens / 1e6 * price_in + completion_tokens / 1e6 * price_out, 6)
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "cost": cost,
        "unit": unit or DEFAULT_UNIT,
        "estimated": bool(estimated),
    }


def summarize_messages(messages, unit=DEFAULT_UNIT):
    prompt = completion = total = 0
    calls = 0
    cost = 0.0
    has_cost = False
    estimated = False
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        u = m.get("usage")
        if not isinstance(u, dict):
            continue
        calls += 1
        prompt += int(u.get("prompt_tokens") or 0)
        completion += int(u.get("completion_tokens") or 0)
        total += int(u.get("total_tokens") or 0)
        if u.get("cost") is not None:
            cost += float(u.get("cost") or 0)
            has_cost = True
        if u.get("estimated"):
            estimated = True
    return {
        "calls": calls,
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": total,
        "cost": round(cost, 6) if has_cost else None,
        "unit": unit or DEFAULT_UNIT,
        "estimated": estimated,
    }


# ---------------- 余额查询 ----------------

class _BalanceMiss(Exception):
    """该服务没有这个余额接口（继续尝试下一个）。"""


def _get_json(url, key, timeout=6.0):
    headers = {"Accept": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    try:
        resp = requests.get(url, headers=headers, timeout=timeout)
    except requests.exceptions.Timeout:
        raise _BalanceMiss("超时")
    except requests.exceptions.RequestException as exc:
        raise _BalanceMiss(str(exc)[:80])
    try:
        status = resp.status_code
        try:
            data = resp.json()
        except ValueError:
            data = None
    finally:
        resp.close()
    if status in (401, 403):
        raise PermissionError("密钥无权查询余额（HTTP %d）" % status)
    if status >= 400 or not isinstance(data, dict):
        raise _BalanceMiss("HTTP %d" % status)
    if isinstance(data.get("error"), (dict, str)):
        msg = data["error"].get("message") if isinstance(data["error"], dict) else str(data["error"])
        if "key" in str(msg).lower() or "auth" in str(msg).lower():
            raise PermissionError("密钥无权查询余额：%s" % str(msg)[:80])
        raise _BalanceMiss(str(msg)[:80])
    return data


def _to_float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _try_deepseek(base, root, key):
    """DeepSeek：GET /user/balance。"""
    last = None
    for url in (root + "/user/balance", base + "/user/balance"):
        try:
            data = _get_json(url, key)
        except _BalanceMiss as exc:
            last = exc
            continue
        infos = data.get("balance_infos")
        if isinstance(infos, list) and infos:
            info = infos[0] or {}
            remaining = _to_float(info.get("total_balance"))
            if remaining is not None:
                return {
                    "ok": True, "remaining": remaining, "total": None,
                    "used": None, "currency": info.get("currency") or "CNY",
                    "source": "DeepSeek 余额接口",
                }
        raise _BalanceMiss("返回里没有余额字段")
    raise _BalanceMiss(str(last) if last else "无")


def _try_moonshot(base, root, key):
    """Moonshot/Kimi：GET /v1/users/me/balance。"""
    data = _get_json(base + "/users/me/balance", key)
    payload = data.get("data") if isinstance(data.get("data"), dict) else data
    remaining = _to_float(payload.get("available_balance"))
    if remaining is None:
        raise _BalanceMiss("返回里没有 available_balance")
    return {
        "ok": True, "remaining": remaining, "total": None, "used": None,
        "currency": "CNY", "source": "Moonshot 余额接口",
    }


def _try_openai_dashboard(base, root, key):
    """OpenAI 旧版/one-api/new-api 通用：subscription + usage（单位美分）。"""
    sub = _get_json(base + "/dashboard/billing/subscription", key)
    total = _to_float(sub.get("hard_limit_usd") or sub.get("soft_limit_usd") or sub.get("system_hard_limit_usd"))
    if total is None:
        raise _BalanceMiss("subscription 里没有额度字段")
    today = datetime.now().strftime("%Y-%m-%d")
    used = None
    try:
        usage_data = _get_json(
            base + "/dashboard/billing/usage?start_date=2020-01-01&end_date=" + today, key)
        cents = _to_float(usage_data.get("total_usage"))
        if cents is not None:
            used = round(cents / 100.0, 6)
    except (_BalanceMiss, PermissionError):
        used = None
    remaining = round(total - used, 6) if used is not None else None
    return {
        "ok": True, "remaining": remaining, "total": round(total, 6), "used": used,
        "currency": "USD", "source": "OpenAI 兼容计费接口",
    }


def _try_openrouter(base, root, key):
    """OpenRouter：/credits 或 /auth/key。"""
    last = None
    try:
        data = _get_json(base + "/credits", key)
        payload = data.get("data") if isinstance(data.get("data"), dict) else data
        total = _to_float(payload.get("total_credits"))
        used = _to_float(payload.get("total_usage"))
        if total is not None and used is not None:
            return {
                "ok": True, "remaining": round(total - used, 6), "total": total, "used": used,
                "currency": "USD", "source": "OpenRouter credits",
            }
    except (_BalanceMiss, PermissionError) as exc:
        last = exc
    try:
        data = _get_json(base + "/auth/key", key)
        payload = data.get("data") if isinstance(data.get("data"), dict) else data
        usage = _to_float(payload.get("usage"))
        limit = _to_float(payload.get("limit"))
        remain = _to_float(payload.get("limit_remaining"))
        if remain is not None:
            return {
                "ok": True, "remaining": remain, "total": limit, "used": usage,
                "currency": "USD", "source": "OpenRouter key",
            }
        if limit is not None and usage is not None:
            return {
                "ok": True, "remaining": round(limit - usage, 6), "total": limit, "used": usage,
                "currency": "USD", "source": "OpenRouter key",
            }
        raise _BalanceMiss("auth/key 里没有额度字段")
    except (_BalanceMiss, PermissionError) as exc:
        last = exc
    raise _BalanceMiss(str(last) if last else "无")


_PROBES = (_try_deepseek, _try_moonshot, _try_openai_dashboard, _try_openrouter)


def query_balance(base_url, api_key, timeout_note=None):
    """尽力查询余额/剩余额度；查不到就返回 {ok: False, error: ...}，不抛异常。

    返回：{ok, remaining, total, used, currency, source, error}
    """
    base = (base_url or "").strip().rstrip("/")
    key = (api_key or "").strip()
    result = {"ok": False, "remaining": None, "total": None, "used": None,
              "currency": "", "source": "", "error": ""}
    if not base:
        result["error"] = "未填写 API 地址"
        return result
    if base.endswith("/chat/completions"):
        base = base[: -len("/chat/completions")].rstrip("/")
    root = base[:-3].rstrip("/") if base.endswith("/v1") else base
    reasons = []
    with _balance_lock:
        for probe in _PROBES:
            try:
                info = probe(base, root, key)
                info["error"] = ""
                return info
            except PermissionError as exc:
                # 服务认出了接口但拒绝授权：不必再试其它，直接说明原因
                result["error"] = str(exc)[:120]
                return result
            except _BalanceMiss as exc:
                reasons.append(str(exc)[:60])
            except Exception as exc:  # 任何解析异常都算这个接口不可用
                reasons.append(str(exc)[:60])
    result["error"] = "该服务未提供余额查询接口"
    if timeout_note:
        result["error"] += "（%s）" % timeout_note
    return result


def now_stamp():
    return time.strftime("%Y-%m-%d %H:%M:%S")
