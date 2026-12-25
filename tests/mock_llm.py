# -*- coding: utf-8 -*-
"""本地假 OpenAI 兼容服务（支持 stream 流式），用于端到端测试，不联网。

合法 key：sk-good-*；合法模型：mock-model。
"""
import asyncio
import json
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI()


def make_text(name, sys_text, user_text):
    if "二选一" in user_text or "你被 @" in user_text:
        return "接受并修改：我承认样本有偏差，把结论收窄为「在成本敏感场景下成立」，并补一条边界条件。"
    if "从发言记录里挑" in user_text or "请质疑" in user_text:
        return ("质疑 #9（对方）：你把相关性当成了因果。样本里没有排除价格因素，"
                "同一时间段内的反例你怎么解释？")
    if "收敛" in user_text or "主持人" in sys_text:
        return "双方在成本可接受上达成一致，分歧在于长期效果是否可验证。现有证据不足以定论，建议补一组对照数据后再议。"
    variants = {
        "提议者": "我认为整体利大于弊：边际成本明显下降，且方案可复制性强。短期阵痛不应否定长期收益。",
        "质疑者": "我不认同这么乐观：你只看了成本，没算协调成本和隐性代价。收益是否被高估了？",
        "补充者": "补充一个维度：效果高度依赖执行力和场景，不能一概而论，应先做小范围试点再推广。",
    }
    return "我是%s。%s" % (name, variants.get(name, "我的立场是：这件事整体利大于弊，理由有两点：成本下降、可复制性强。"))


@app.get("/v1/models")
def models():
    return {"object": "list", "data": [{"id": "mock-model", "object": "model"}]}


@app.get("/v1/dashboard/billing/subscription")
def billing_subscription():
    return {"object": "billing_subscription", "has_payment_method": True,
            "soft_limit_usd": 20.0, "hard_limit_usd": 20.0}


@app.get("/v1/dashboard/billing/usage")
def billing_usage():
    # 单位：美分；500 美分 = 5 美元，配合 20 美元额度 → 剩余 15 美元
    return {"object": "list", "total_usage": 500.0}


@app.post("/v1/chat/completions")
async def chat(request: Request):
    auth = request.headers.get("authorization", "")
    key = auth.replace("Bearer ", "").strip()
    if not key.startswith("sk-good"):
        return JSONResponse(
            status_code=401,
            content={"error": {"message": "Incorrect API key provided: %s" % key[:12],
                               "type": "invalid_request_error", "code": "invalid_api_key"}},
        )
    body = await request.json()
    model = body.get("model", "")
    if model not in ("mock-model", "mock-no-usage"):
        return JSONResponse(
            status_code=404,
            content={"error": {"message": "The model `%s` does not exist" % model,
                               "type": "invalid_request_error", "code": "model_not_found"}},
        )
    # 模拟不认 stream_options 的老中转：带该字段就报 400，去掉后正常返回
    if model == "mock-no-usage" and body.get("stream") and "stream_options" in body:
        return JSONResponse(
            status_code=400,
            content={"error": {"message": "Unrecognized request argument supplied: stream_options",
                               "type": "invalid_request_error", "code": "invalid_request_error"}},
        )
    messages = body.get("messages") or []
    sys_text = messages[0].get("content", "") if messages else ""
    user_text = messages[-1].get("content", "") if messages else ""
    name = "角色"
    if "「" in sys_text and "」" in sys_text:
        name = sys_text.split("「", 1)[1].split("」", 1)[0]
    out = make_text(name, sys_text, user_text)
    slow_first = "延迟首字" in (user_text or "") or "延迟首字" in (sys_text or "")
    usage = {"prompt_tokens": 60, "completion_tokens": 40, "total_tokens": 100}

    if body.get("stream"):
        want_usage = bool((body.get("stream_options") or {}).get("include_usage")) and model != "mock-no-usage"

        async def gen():
            if slow_first:
                await asyncio.sleep(1.6)
            for i in range(0, len(out), 3):
                piece = out[i:i + 3]
                chunk = {"id": "chatcmpl-mock", "object": "chat.completion.chunk",
                         "choices": [{"index": 0, "delta": {"content": piece}}]}
                yield "data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n"
                await asyncio.sleep(0.025)
            if want_usage:
                chunk = {"id": "chatcmpl-mock", "object": "chat.completion.chunk",
                         "choices": [], "usage": usage}
                yield "data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n"
            yield "data: [DONE]\n\n"
        return StreamingResponse(gen(), media_type="text/event-stream")

    if slow_first:
        await asyncio.sleep(1.6)
    await asyncio.sleep(0.2)
    return {
        "id": "chatcmpl-mock", "object": "chat.completion", "created": int(time.time()), "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": out}, "finish_reason": "stop"}],
        "usage": usage,
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=18081, log_level="warning")
