# -*- coding: utf-8 -*-
"""OpenAI 兼容接口：流式/非流式调用、错误分类、重试与限流退避。所有报错文案都会抹掉密钥。"""

import json
import time
from urllib.parse import urlparse

import requests

ERR_KEY = "密钥错误"
ERR_ADDR = "地址不通"
ERR_MODEL = "模型不存在"
ERR_TIMEOUT = "超时"
ERR_RATE = "请求被限流"
ERR_CONFIG = "配置不完整"
ERR_HTTP = "接口错误"
ERR_FORMAT = "返回格式异常"
ERR_EMPTY = "空响应"

RETRYABLE = (ERR_TIMEOUT, ERR_ADDR, ERR_RATE, "服务端错误")


class LLMError(Exception):
    def __init__(self, category, message, status=None):
        super(LLMError, self).__init__(message)
        self.category = category
        self.message = message
        self.status = status


class Cancelled(Exception):
    """用户点了停止。"""


def scrub(text, key):
    text = str(text or "")
    if key and len(key) >= 6:
        text = text.replace(key, "***")
    return text


# WorkBuddy 官方网关（Code CLI 那条通道）：除了 Bearer，还要求 X-API-Key 请求头
WORKBUDDY_CK_BASES = (
    "https://copilot.tencent.com/v2",
    "https://www.workbuddy.cn/v2",
    "https://www.codebuddy.cn/v2",
)


def is_workbuddy_ck(base_url):
    """地址是不是 WorkBuddy 官方网关（/v2 路径或上述域名）。"""
    raw = (base_url or "").strip().rstrip("/").lower()
    if not raw:
        return False
    if any(raw == b or raw.startswith(b + "/") for b in WORKBUDDY_CK_BASES):
        return True
    try:
        u = urlparse(raw)
    except ValueError:
        return False
    host = (u.hostname or "").lower()
    return host in ("copilot.tencent.com", "www.workbuddy.cn", "www.codebuddy.cn") and "/v2" in (u.path or "")


def extra_headers(base_url, api_key):
    """个别服务商需要额外请求头：WorkBuddy 官方网关要 X-API-Key（+ X-Product: CLI）。"""
    key = (api_key or "").strip()
    # 只有 API 管理里签发的 ck_ 访问密钥需要 X-API-Key；WorkBuddy 登录 accessToken
    # 走纯 Bearer，再带 X-API-Key 会被网关拒绝（404/401）。
    if key.startswith("ck_") and is_workbuddy_ck(base_url):
        return {"X-API-Key": key, "X-Product": "CLI"}
    return {}


def chat_endpoint(base_url):
    base = (base_url or "").strip().rstrip("/")
    if not base:
        raise LLMError(ERR_CONFIG, "未填写 API 地址（base_url）")
    if base.endswith("/chat/completions"):
        return base
    return base + "/chat/completions"


def _error_snippet(resp, key=""):
    try:
        data = resp.json()
        err = data.get("error")
        if isinstance(err, dict):
            msg = err.get("message") or err.get("code") or json.dumps(err, ensure_ascii=False)
            return scrub(str(msg)[:300], key)
        if isinstance(err, str):
            return scrub(err[:300], key)
    except Exception:
        pass
    text = (resp.text or "").strip().replace("\n", " ")
    return scrub(text[:300], key)


def classify_http_error(resp, key=""):
    status = resp.status_code
    msg = _error_snippet(resp, key)
    low = msg.lower()
    raw = (resp.text or "").lower()
    if status == 401 and "invalid_format" in low + raw:
        return LLMError(ERR_KEY, "HTTP 401：密钥格式不对 —— 要填 WorkBuddy「API 管理」里 ck_ 开头的一整串访问密钥"
                                 "（完整复制，别漏字符），不是 sk- 那类通用 Key", status=status)
    if status in (401, 403) and ("not_found" in low + raw or "invalid_token" in low + raw
                                  or "invalid_credentials" in low + raw):
        return LLMError(ERR_KEY, "HTTP %d：访问密钥不存在、已删除或已过期，请到 WorkBuddy「API 管理」重新生成" % status,
                        status=status)
    if status == 429:
        return LLMError(ERR_RATE, "HTTP 429：%s" % (msg or "请求过于频繁或额度不足"), status=status)
    if status in (401, 403):
        return LLMError(ERR_KEY, "HTTP %d：%s" % (status, msg or "密钥无效或无权限"), status=status)
    if "invalid_api_key" in low or "incorrect api key" in low or ("api key" in low and "invalid" in low):
        return LLMError(ERR_KEY, "HTTP %d：%s" % (status, msg), status=status)
    if status == 404 or "model_not_found" in low or (
        "model" in low and any(w in low for w in ("does not exist", "not found", "not exist", "unknown", "invalid"))
    ):
        return LLMError(ERR_MODEL, "HTTP %d：%s" % (status, msg or "模型不存在"), status=status)
    if status >= 500:
        return LLMError("服务端错误", "HTTP %d：%s" % (status, msg or "服务端错误"), status=status)
    return LLMError(ERR_HTTP, "HTTP %d：%s" % (status, msg or "请求被拒绝"), status=status)


def _build(base_url, api_key, model, messages, max_tokens, temperature, stream):
    if not (base_url or "").strip():
        raise LLMError(ERR_CONFIG, "未填写 API 地址（base_url）")
    if not (model or "").strip():
        raise LLMError(ERR_CONFIG, "未填写模型名")
    url = chat_endpoint(base_url)
    headers = {"Content-Type": "application/json"}
    key = (api_key or "").strip()
    if key:
        headers["Authorization"] = "Bearer " + key
        headers.update(extra_headers(base_url, key))
    payload = {
        "model": model.strip(),
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": bool(stream),
    }
    # 智谱 GLM-4.5/4.7 Flash 等默认会先输出很长的 reasoning_content；本程序只消费
    # content，且 max_tokens 有限，不关思考时会“只有思考、没有正文”。显式关闭。
    if "bigmodel.cn" in (base_url or "").lower() and model.strip().startswith("glm-"):
        payload["thinking"] = {"type": "disabled"}
    if stream:
        # 让接口在流式最后一片返回 token 用量；不支持该字段的中转会在 stream_chat 里自动降级重试
        payload["stream_options"] = {"include_usage": True}
    return url, headers, payload


def _post(url, headers, payload, timeout, key):
    try:
        return requests.post(url, headers=headers, json=payload, timeout=timeout, stream=bool(payload.get("stream")))
    except requests.exceptions.Timeout:
        raise LLMError(ERR_TIMEOUT, "请求超过 %s 秒未返回" % (timeout[1] if isinstance(timeout, tuple) else timeout))
    except requests.exceptions.SSLError as exc:
        raise LLMError(ERR_ADDR, "TLS/证书错误：%s" % scrub(str(exc)[:200], key))
    except requests.exceptions.ConnectionError as exc:
        raise LLMError(ERR_ADDR, "无法连接 %s（%s）" % (url, scrub(str(exc)[:160], key)))
    except requests.exceptions.RequestException as exc:
        raise LLMError(ERR_ADDR, "请求失败：%s" % scrub(str(exc)[:200], key))


def _extract_text(data):
    """从非流式/流式分片 JSON 里取文本。"""
    if not isinstance(data, dict):
        return ""
    choices = data.get("choices") or []
    if not choices:
        return ""
    choice = choices[0] or {}
    msg = choice.get("message") or choice.get("delta") or {}
    content = msg.get("content")
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("text"):
                parts.append(str(item["text"]))
        content = "".join(parts)
    # 不要把 reasoning_content 当成可见回答：DeepSeek reasoner 等模型会先发
    # 思考分片、再发 content，混进正文会让“思考过程”被当发言并截掉真正的答案。
    if not content:
        return ""
    return str(content or "")


def _fill_usage(data, usage_out):
    """把接口返回的 usage 填进 usage_out（没有该字段则保持原样）。"""
    if not isinstance(usage_out, dict) or not isinstance(data, dict):
        return
    u = data.get("usage")
    if not isinstance(u, dict):
        return
    prompt = int(u.get("prompt_tokens") or u.get("input_tokens") or 0)
    completion = int(u.get("completion_tokens") or u.get("output_tokens") or 0)
    total = int(u.get("total_tokens") or (prompt + completion))
    if prompt or completion or total:
        usage_out["prompt_tokens"] = prompt
        usage_out["completion_tokens"] = completion
        usage_out["total_tokens"] = total


def chat_once(base_url, api_key, model, messages, max_tokens=600, temperature=0.7, timeout=(8, 45)):
    """非流式请求（用于连接检测/无流式需求）。"""
    url, headers, payload = _build(base_url, api_key, model, messages, max_tokens, temperature, False)
    key = api_key or ""
    resp = _post(url, headers, payload, timeout, key)
    try:
        if resp.status_code >= 400:
            raise classify_http_error(resp, key)
        try:
            data = resp.json()
        except ValueError:
            raise LLMError(ERR_FORMAT, "响应不是 JSON：%s" % scrub((resp.text or "")[:200], key))
    finally:
        resp.close()
    text = _extract_text(data).strip()
    if not text:
        raise LLMError(ERR_EMPTY, "接口返回了空内容")
    return text


def _stream_once(url, headers, payload, timeout, key, usage_out=None):
    resp = _post(url, headers, payload, timeout, key)
    try:
        if resp.status_code >= 400:
            raise classify_http_error(resp, key)

        ctype = (resp.headers.get("Content-Type") or "").lower()
        if "text/event-stream" not in ctype:
            # 有些平台无视 stream=true，直接返回完整 JSON
            try:
                data = resp.json()
            except ValueError:
                raise LLMError(ERR_FORMAT, "响应既不是流也不是 JSON：%s" % scrub((resp.text or "")[:160], key))
            _fill_usage(data, usage_out)
            text = _extract_text(data)
            if not text:
                raise LLMError(ERR_EMPTY, "接口返回了空内容")
            yield text
            return

        got = False
        try:
            # SSE 规范规定 UTF-8，但很多中转的 Content-Type 不带 charset。
            # 交给 requests 的 decode_unicode 会被当成 ISO-8859-1 解码出乱码，
            # 所以这里自己按字节读、显式用 UTF-8 解码。
            for raw in resp.iter_lines(decode_unicode=False):
                if raw is None:
                    continue
                line = raw.decode("utf-8", errors="replace").strip() if isinstance(raw, bytes) else str(raw).strip()
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    data = json.loads(data_str)
                except ValueError:
                    continue
                if isinstance(data, dict) and data.get("error"):
                    err = data["error"]
                    msg = err.get("message") if isinstance(err, dict) else str(err)
                    raise LLMError(ERR_HTTP, "流式返回错误：%s" % scrub(str(msg)[:200], key))
                _fill_usage(data, usage_out)
                piece = _extract_text(data)
                if piece:
                    got = True
                    yield piece
        except requests.exceptions.Timeout:
            raise LLMError(ERR_TIMEOUT, "流式读取超时")
        except requests.exceptions.RequestException as exc:
            raise LLMError(ERR_ADDR, "流式连接中断：%s" % scrub(str(exc)[:160], key))
        if not got:
            raise LLMError(ERR_EMPTY, "接口没有返回任何内容")
    finally:
        resp.close()


def _sleep(seconds, should_stop=None):
    end = time.time() + seconds
    while time.time() < end:
        if should_stop and should_stop():
            raise Cancelled()
        time.sleep(min(0.2, max(0.0, end - time.time())))


def _is_stream_options_rejected(exc):
    msg = (exc.message or "").lower()
    keys = ("stream_options", "include_usage", "extra fields", "unrecognized", "unknown field",
            "unknown parameter", "unsupported parameter", "not permitted")
    return exc.status in (400, 422) and any(k in msg for k in keys)


def stream_chat(base_url, api_key, model, messages, max_tokens=400, temperature=0.85,
                timeout=(10, 60), max_retries=2, wait_429=10.0, should_stop=None, usage_out=None):
    """流式生成文本片段。失败自动重试（首次拿到内容前），429 等待 10 秒再试。

    should_stop: 返回 True 表示用户已请求停止，会抛 Cancelled。
    usage_out: 传入 dict 时，接口返回了 token 用量会写进去（prompt_tokens/completion_tokens/total_tokens）。
    """
    url, headers, payload = _build(base_url, api_key, model, messages, max_tokens, temperature, True)
    key = api_key or ""
    attempt = 0
    while True:
        if should_stop and should_stop():
            raise Cancelled()
        got_any = False
        stream = _stream_once(url, headers, payload, timeout, key, usage_out=usage_out)
        try:
            for chunk in stream:
                if should_stop and should_stop():
                    raise Cancelled()
                got_any = True
                yield chunk
            return
        except LLMError as exc:
            if got_any:
                raise
            # 部分中转不认 stream_options：去掉该字段重试一次（不计入重试次数）
            if payload.get("stream_options") and _is_stream_options_rejected(exc):
                payload.pop("stream_options", None)
                continue
            retryable = exc.category in RETRYABLE or (exc.status is not None and exc.status >= 500)
            if not retryable or attempt >= max_retries:
                raise
            attempt += 1
            if exc.status == 429 or exc.category == ERR_RATE:
                _sleep(wait_429, should_stop)
            else:
                _sleep(1.0, should_stop)
        finally:
            try:
                stream.close()
            except Exception:
                pass


def check_connection(base_url, api_key, model, timeout=(8, 30)):
    """最小请求试连；返回 (ok, category, detail, latency_ms)。detail 已抹掉密钥。"""
    started = time.time()
    try:
        # 用真正的流式路径试连：① 辩论实际走的就是 stream_chat；② WorkBuddy
        # 网关不支持非流式请求；③ 推理模型要留足 token 才会产出可见 content。
        for _chunk in stream_chat(
            base_url, api_key, model,
            [{"role": "user", "content": "ping，请只回复 ok"}],
            max_tokens=256, temperature=0, timeout=timeout, max_retries=0,
        ):
            pass
        return True, "", "", int((time.time() - started) * 1000)
    except LLMError as exc:
        return False, exc.category, scrub(exc.message, api_key), int((time.time() - started) * 1000)
    except Exception as exc:  # 兜底：绝不把密钥带进报错
        return False, ERR_HTTP, scrub(str(exc)[:200], api_key), int((time.time() - started) * 1000)
