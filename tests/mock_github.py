# -*- coding: utf-8 -*-
"""假 GitHub Releases 服务（测试用，不用联网）。

用法：python tests/mock_github.py [port]      # 默认 18082
把 app 的 DEBATE_GITHUB_API 指向它，就能测「检查更新 / 下载 / 校验」。

支持的仓库名（owner 随意，只按 repo 名分支）：
  normal        v9.9.9，带 MultiAIDebate.exe 附件与 sha256 digest（默认）
  uptodate      版本号与当前程序相同，用来测「已是最新」
  noasset       有新版本但没有附件，用来测「只能手动下载」
  missing       404，模拟仓库不存在
  ratelimited   403，模拟接口限流
  badhash       附件 digest 故意写错，用来测下载校验失败
  slow          正常返回但故意慢 0.8 秒，用来测自动选最快源
"""

import hashlib
import os
import sys
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

APP = FastAPI(title="mock github")
VERSION = os.environ.get("MOCK_VERSION", "v9.9.9")
CURRENT = os.environ.get("MOCK_CURRENT", "1.2.0")
PAYLOAD_SIZE = 300 * 1024
PAYLOAD = b"MZ" + (b"MultiAIDebate-update-payload-" * 20000)[: PAYLOAD_SIZE - 2]
GOOD_SHA = hashlib.sha256(PAYLOAD).hexdigest()


@APP.get("/downloads/MultiAIDebate.exe")
def download():
    return Response(PAYLOAD, media_type="application/octet-stream",
                    headers={"Content-Length": str(len(PAYLOAD))})


@APP.get("/mirror/{rest:path}")
def mirror(rest: str):
    """假「GitHub 反代镜像」：/mirror/https://github.com/... 原样回同一份附件，用来测镜像下载。"""
    return Response(PAYLOAD, media_type="application/octet-stream",
                    headers={"Content-Length": str(len(PAYLOAD))})


@APP.get("/repos/{owner}/{repo}/releases/latest")
def latest(owner: str, repo: str, request: Request):
    key = repo.lower()
    if key == "missing":
        return JSONResponse({"message": "Not Found"}, status_code=404)
    if key == "ratelimited":
        return JSONResponse({"message": "API rate limit exceeded"}, status_code=403)
    if key == "slow":
        time.sleep(0.8)  # 慢源：用来测「自动挑最快的源」
    tag = "v" + CURRENT if key == "uptodate" else VERSION
    base = str(request.base_url).rstrip("/")
    assets = []
    if key != "noasset":
        digest = "sha256:" + ("0" * 64 if key == "badhash" else GOOD_SHA)
        assets.append({
            "name": "MultiAIDebate.exe",
            "size": len(PAYLOAD),
            "browser_download_url": base + "/downloads/MultiAIDebate.exe",
            "digest": digest,
        })
    return {
        "tag_name": tag,
        "name": "多AI辩论 %s" % tag,
        "body": "## %s\n\n- 新增卸载登记（360 软件管家/控制面板可卸载）\n- 新增版本检测与在线升级\n- 修复若干小问题" % tag,
        "published_at": "2026-01-01T12:00:00Z",
        "html_url": "https://github.com/%s/%s/releases/tag/%s" % (owner, repo, tag),
        "assets": assets,
    }


if __name__ == "__main__":
    import uvicorn

    port = int(sys.argv[1]) if len(sys.argv) > 1 else 18082
    uvicorn.run(APP, host="127.0.0.1", port=port, log_level="warning", access_log=False)
