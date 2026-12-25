# -*- coding: utf-8 -*-
"""版本号与更新来源（唯一来源：界面、安装器、卸载登记、打包脚本都从这里读）。"""

APP_NAME = "多AI辩论"
APP_ID = "MultiAIDebate"
VERSION = "1.2.0"

# 版本检测与升级包的来源仓库（GitHub 的 owner/repo）。
# 可在界面「关于与更新」里改成自己的仓库/fork，或用环境变量 DEBATE_UPDATE_REPO 覆盖。
UPDATE_REPO = "jiao13141314-maker/multi-ai-debate-app"


def repo_url(repo=None):
    return "https://github.com/%s" % (repo or UPDATE_REPO)


def release_page(repo=None):
    return repo_url(repo) + "/releases/latest"
