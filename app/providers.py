# -*- coding: utf-8 -*-
"""常用服务商预设：给「API 地址」提供可选项（类似电话区号列表），并支持扫描本机网关。

这里只存地址和说明文字，不存任何密钥；模型名只是常见示例，最终以服务商控制台为准。
"""

import json
from concurrent.futures import ThreadPoolExecutor

import requests

PROBE_TIMEOUT = (1.2, 1.8)
USER_AGENT = "MultiAIDebate/1.3"

# WorkBuddy 官方网关（Code CLI 用的那条），用 ck_ 访问密钥直连：
# 地址取自 WorkBuddy Code CLI 的 product.json（国内站为 copilot.tencent.com，/v2/chat/completions）。
# 这个网关没有 /models 接口，所以模型清单写在这里（取自 CLI 内置的 cli agent 模型表）。
WORKBUDDY_CK_BASE = "https://copilot.tencent.com/v2"
WORKBUDDY_CK_BASES = (
    "https://copilot.tencent.com/v2",
    "https://www.workbuddy.cn/v2",
    "https://www.codebuddy.cn/v2",
)
WORKBUDDY_CK_MODELS = [
    "deepseek-v4-pro",
    "deepseek-v4.1-flash",
    "glm-5.3",
    "glm-5.3-flash",
    "kimi-k3-2",
    "kimi-k2.7",
    "minimax-m3-pay",
    "hy4",
    "hy3",
]

# group 用于界面分组；key_optional=True 表示这类本地服务通常不校验 Key
PRESETS = [
    {
        "id": "workbuddy_ck",
        "name": "WorkBuddy 访问密钥（ck_ 直连）",
        "group": "官方密钥",
        "base_url": WORKBUDDY_CK_BASE,
        "local": False,
        "key_optional": False,
        "models": list(WORKBUDDY_CK_MODELS),
        "note": "填 WorkBuddy「API 管理」里生成的 ck_ 开头访问密钥，消耗的是 WorkBuddy 账号积分。"
                "平台按 Code CLI 的方式带 X-API-Key 请求头发到官方网关；"
                "该网关没有模型列表接口，点「读取模型」会列出常见可选模型。"
                "报 401/403 时可把地址换成 https://www.workbuddy.cn/v2 再试。"
                "属非官方用法，官方收紧时可能失效。",
    },
    {
        "id": "workbuddy",
        "name": "WorkBuddy 本机网关（DSH）",
        "group": "本机网关",
        "base_url": "http://127.0.0.1:9055/v1",
        "local": True,
        "key_optional": True,
        "models": [],
        "note": "需先在本机运行 DSH 的 WorkBuddy 网关插件（如 dsh-connect-workbuddy），端口以插件页面显示的 Base URL 为准；"
                "Key 填网关页面里的 API Key（常见 wbg- 开头，未开启校验时可留空）。消耗的是 WorkBuddy 账号积分。"
                "不确定端口就点「扫描本机」自动找。",
    },
    {
        "id": "ollama",
        "name": "Ollama（本机模型）",
        "group": "本机网关",
        "base_url": "http://127.0.0.1:11434/v1",
        "local": True,
        "key_optional": True,
        "models": [],
        "note": "本机先运行 ollama serve；模型名填 ollama list 里的完整名称（如 qwen2.5:7b）。Key 可留空或随便填。",
    },
    {
        "id": "lmstudio",
        "name": "LM Studio（本机模型）",
        "group": "本机网关",
        "base_url": "http://127.0.0.1:1234/v1",
        "local": True,
        "key_optional": True,
        "models": [],
        "note": "在 LM Studio 里开启 Local Server；模型名填当前加载的模型名。Key 可留空。",
    },
    {
        "id": "tokenhub",
        "name": "腾讯云 TokenHub（混元 / DeepSeek / GLM / Kimi 等）",
        "group": "国内服务",
        "base_url": "https://tokenhub.tencentmaas.com/v1",
        "local": False,
        "key_optional": False,
        "models": [],
        "note": "一个 Key 可调多家模型，和 WorkBuddy 内置模型同源；模型 ID 以 TokenHub 控制台「模型广场」为准。",
    },
    {
        "id": "hunyuan",
        "name": "腾讯混元（官方）",
        "group": "国内服务",
        "base_url": "https://api.hunyuan.cloud.tencent.com/v1",
        "local": False,
        "key_optional": False,
        "models": ["hunyuan-turbos-latest", "hunyuan-lite"],
        "note": "在腾讯云混元控制台创建 API Key；模型名以控制台为准。",
    },
    {
        "id": "deepseek",
        "name": "DeepSeek 官方",
        "group": "国内服务",
        "base_url": "https://api.deepseek.com/v1",
        "local": False,
        "key_optional": False,
        "models": ["deepseek-chat", "deepseek-reasoner"],
        "note": "在 platform.deepseek.com 创建 API Key。",
    },
    {
        "id": "moonshot",
        "name": "月之暗面 Kimi",
        "group": "国内服务",
        "base_url": "https://api.moonshot.cn/v1",
        "local": False,
        "key_optional": False,
        "models": ["kimi-latest"],
        "note": "在 platform.moonshot.cn 创建 API Key；模型名以控制台列表为准。",
    },
    {
        "id": "dashscope",
        "name": "阿里云百炼（通义千问）",
        "group": "国内服务",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "local": False,
        "key_optional": False,
        "models": ["qwen-plus", "qwen-max", "qwen-turbo"],
        "note": "用百炼的 API Key（sk- 开头）；注意地址要带 /compatible-mode/v1。",
    },
    {
        "id": "zhipu",
        "name": "智谱 GLM",
        "group": "国内服务",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "local": False,
        "key_optional": False,
        "models": ["glm-4-flash", "glm-4-plus"],
        "note": "在 open.bigmodel.cn 创建 API Key；模型名以控制台为准。",
    },
    {
        "id": "siliconflow",
        "name": "硅基流动 SiliconFlow",
        "group": "国内服务",
        "base_url": "https://api.siliconflow.cn/v1",
        "local": False,
        "key_optional": False,
        "models": ["deepseek-ai/DeepSeek-V3"],
        "note": "在 cloud.siliconflow.cn 创建 API Key；模型名带前缀（如 deepseek-ai/...）。",
    },
    {
        "id": "ark",
        "name": "火山引擎方舟（豆包）",
        "group": "国内服务",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "local": False,
        "key_optional": False,
        "models": [],
        "note": "模型名填方舟的推理接入点 ID（ep- 开头）或模型 ID，以方舟控制台为准。",
    },
    {
        "id": "minimax",
        "name": "MiniMax",
        "group": "国内服务",
        "base_url": "https://api.minimaxi.com/v1",
        "local": False,
        "key_optional": False,
        "models": [],
        "note": "在 MiniMax 开放平台创建 API Key；模型名以平台文档为准。",
    },
    {
        "id": "openai",
        "name": "OpenAI",
        "group": "海外服务",
        "base_url": "https://api.openai.com/v1",
        "local": False,
        "key_optional": False,
        "models": ["gpt-4o-mini", "gpt-4o"],
        "note": "需要能直连 api.openai.com 的网络环境。",
    },
    {
        "id": "openrouter",
        "name": "OpenRouter（一个 Key 调多家）",
        "group": "海外服务",
        "base_url": "https://openrouter.ai/api/v1",
        "local": False,
        "key_optional": False,
        "models": [],
        "note": "模型名是「厂商/模型」格式，如 openai/gpt-4o-mini；点「读取模型」可取到全部 ID。",
    },
    {
        "id": "groq",
        "name": "Groq",
        "group": "海外服务",
        "base_url": "https://api.groq.com/openai/v1",
        "local": False,
        "key_optional": False,
        "models": [],
        "note": "在 console.groq.com 创建 API Key。",
    },
]

# 本机网关扫描：常见端口 + 可能的路径前缀（顺序即优先顺序）
SCAN_TARGETS = [
    ("WorkBuddy 网关", 9055, ["/v1", "/workbuddy-gateway/v1"]),
    ("WorkBuddy 网关", 9056, ["/v1"]),
    ("WorkBuddy 网关", 8790, ["/v1"]),
    ("WorkBuddy 网关", 8787, ["/v1"]),
    ("WorkBuddy 网关", 8317, ["/v1"]),
    ("Ollama", 11434, ["/v1"]),
    ("LM Studio", 1234, ["/v1"]),
]


def presets():
    """返回给前端的预设列表（深拷贝，避免被改动）。"""
    return json.loads(json.dumps(PRESETS, ensure_ascii=False))


def is_workbuddy_ck_base(base_url):
    """是不是 WorkBuddy 官方网关（ck_ 密钥那条通道）。"""
    base = (base_url or "").strip().rstrip("/").lower()
    if not base:
        return False
    return any(base == b or base.startswith(b + "/") for b in WORKBUDDY_CK_BASES)


def preset_by_base(base_url):
    base = (base_url or "").strip().rstrip("/").lower()
    for p in PRESETS:
        if p["base_url"].lower() == base:
            return p
    return None


def list_models(base_url, api_key="", timeout=(3, 8)):
    """GET {base}/models，返回 (模型 ID 列表, 错误文案)。错误文案已抹掉密钥。"""
    from . import llm

    base = (base_url or "").strip().rstrip("/")
    if not base:
        return [], "未填写 API 地址"
    if base.endswith("/chat/completions"):
        base = base[: -len("/chat/completions")]
    if is_workbuddy_ck_base(base):
        # 官方网关只有 /v2/chat/completions，没有模型列表接口：直接给内置清单，省一次 404
        return list(WORKBUDDY_CK_MODELS), ""
    url = base + "/models"
    key = (api_key or "").strip()
    headers = {"User-Agent": USER_AGENT}
    if key:
        headers["Authorization"] = "Bearer " + key
        if is_workbuddy_ck_base(base):
            headers["X-API-Key"] = key
            headers["X-Product"] = "CLI"
    try:
        resp = requests.get(url, headers=headers, timeout=timeout)
    except requests.exceptions.Timeout:
        return [], "读取模型列表超时"
    except requests.exceptions.SSLError as exc:
        return [], "TLS/证书错误：%s" % llm.scrub(str(exc)[:160], key)
    except requests.exceptions.ConnectionError as exc:
        return [], "无法连接 %s（%s）" % (url, llm.scrub(str(exc)[:140], key))
    except requests.exceptions.RequestException as exc:
        return [], "请求失败：%s" % llm.scrub(str(exc)[:180], key)
    if resp.status_code >= 400:
        try:
            err = llm.classify_http_error(resp, key)
            return [], err.message
        except Exception:
            return [], "HTTP %d" % resp.status_code
    try:
        data = resp.json()
    except ValueError:
        return [], "返回内容不是 JSON，可能不是 OpenAI 兼容接口"
    ids = []
    seen = set()
    items = None
    if isinstance(data, dict):
        items = data.get("data") or data.get("models") or data.get("result")
    elif isinstance(data, list):
        items = data
    for it in items or []:
        mid = ""
        if isinstance(it, str):
            mid = it
        elif isinstance(it, dict):
            mid = it.get("id") or it.get("model") or it.get("name") or ""
        mid = str(mid).strip()
        if mid and mid not in seen:
            seen.add(mid)
            ids.append(mid)
    if not ids:
        return [], "接口返回了空的模型列表"
    return ids[:400], ""


def _probe(base, label, auth_required_hint=None):
    url = base.rstrip("/") + "/models"
    try:
        resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=PROBE_TIMEOUT)
    except requests.exceptions.RequestException:
        return None
    if resp.status_code == 200:
        models = []
        try:
            data = resp.json()
            items = data.get("data") if isinstance(data, dict) else data
            for it in items or []:
                mid = it.get("id") if isinstance(it, dict) else it
                if isinstance(mid, str) and mid.strip():
                    models.append(mid.strip())
        except ValueError:
            pass
        return {"base_url": base, "label": label, "models": models[:400], "auth_required": False}
    if resp.status_code in (401, 403):
        return {"base_url": base, "label": label, "models": [], "auth_required": True}
    return None


def scan_local():
    """并发探测本机常见网关端口，返回可用的 base_url 列表（按端口优先级排序）。"""
    jobs = []
    for label, port, paths in SCAN_TARGETS:
        for path in paths:
            jobs.append(("http://127.0.0.1:%d%s" % (port, path), label))
    found = []
    if jobs:
        with ThreadPoolExecutor(max_workers=min(16, len(jobs))) as pool:
            results = list(pool.map(lambda j: _probe(j[0], j[1]), jobs))
        for item in results:
            if item:
                # 同一个端口只保留第一个命中的路径
                port = item["base_url"].split("//", 1)[-1].split("/", 1)[0]
                if any(x["base_url"].split("//", 1)[-1].split("/", 1)[0] == port for x in found):
                    continue
                found.append(item)
    return found
