# -*- coding: utf-8 -*-
"""辩论引擎（按会话）：步骤化流程、流式输出、暂停/继续、重试与失败降级、程序规则收敛卡片。"""

import copy
import re
import threading
import time

from . import llm, usage
from .store import DEFAULT_CHARS, KIND_LABEL, MAX_ROUNDS, now_iso

KIND_DESC = {
    "proposer": "提出清晰立场并给出理由",
    "critic": "挑出对方论证的漏洞并追问",
    "host": "保持中立，归纳分歧并收敛结论",
}
PHASE_NAME = {
    "opening": "立论阶段",
    "cross": "交叉质询",
    "rebuttal": "回应阶段",
    "verdict": "收敛阶段",
}
PHASE_HINT = {
    "opening": "请独立陈述立场与理由",
    "cross": "请质疑他人并写明编号（如：质疑 #5）",
    "rebuttal": "被质疑方请选择「接受并修改」或「反驳并说明理由」",
    "verdict": "请归纳分歧并给出结论",
}


def snippet(text, limit=46):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def now_clock():
    return time.strftime("%H:%M:%S")


class DebateEngine:
    def __init__(self, store):
        self.store = store
        self.lock = threading.RLock()
        self.lives = {}           # sid -> 正在流式生成的临时消息
        self.runs = {}            # sid -> {"stop": Event, "thread": Thread}（每个会话独立，可同时跑多场）

    # ================= 对外控制 =================

    def is_running(self, sid):
        with self.lock:
            run = self.runs.get(sid)
            return bool(run and run["thread"].is_alive())

    def start_new(self, topic, rounds=MAX_ROUNDS, max_chars=DEFAULT_CHARS, ai_host=False):
        topic = (topic or "").strip()
        if not topic:
            raise ValueError("辩题不能为空")
        try:
            rounds = int(rounds)
        except (TypeError, ValueError):
            rounds = MAX_ROUNDS
        rounds = max(1, min(MAX_ROUNDS, rounds))
        try:
            max_chars = int(max_chars)
        except (TypeError, ValueError):
            max_chars = DEFAULT_CHARS
        max_chars = max(40, min(400, max_chars))

        roles = self.store.get_roles_raw()
        participants = [r for r in roles if r.get("kind") != "host"]
        hosts = [r for r in roles if r.get("kind") == "host"]
        host = hosts[0] if hosts else None
        if not roles:
            raise ValueError("还没有配置 AI 角色，去设置里添加")
        if not participants:
            raise ValueError("没有可发言的角色：请至少保留一个「提议」或「质疑」定位的角色")
        if ai_host and not host:
            raise ValueError("已勾选「AI 主持」，但没有定位为「主持人」的角色")

        session = self.store.new_session(topic, {"rounds": rounds, "max_chars": max_chars, "ai_host": bool(ai_host)})
        with self.lock:
            session["order"] = [r["id"] for r in participants]
            session["role_count"] = len(roles)
            session["role_snap"] = {
                r["id"]: {"name": r["name"], "color": r.get("color"), "kind": r.get("kind")} for r in roles
            }
            session["plan"] = self._build_plan([r["id"] for r in participants], rounds,
                                               bool(ai_host and host), host["id"] if host else None)
            session["step_index"] = 0
            session["fail_counts"] = {}
            session["disabled"] = []
            session["status"] = "running"
            session["phase"] = "opening"
            session["round"] = 1
            session["messages"] = []
            self._append_unlocked(session, {"type": "user", "name": "我", "text": topic})
            self.store.persist_sessions()
            self._spawn_unlocked(session["id"])
        return session

    def resume(self, sid):
        session = self.store.get_session(sid)
        if not session:
            raise ValueError("会话不存在")
        with self.lock:
            if self.is_running(sid):
                return session
            if session.get("status") == "finished":
                return session
            if session.get("awaiting"):
                session["status"] = "waiting"      # 正在等粘贴回答，不能跳过
                return session
            if not session.get("plan"):
                raise ValueError("这场辩论还没开始")
            session["status"] = "running"
            session["updated_at"] = now_iso()
            self.store.persist_sessions()
            self._spawn_unlocked(sid)
        return session

    def stop(self, sid):
        session = self.store.get_session(sid)
        if not session:
            raise ValueError("会话不存在")
        with self.lock:
            run = self.runs.get(sid)
            if run and run["thread"].is_alive():
                run["stop"].set()
            elif session.get("status") in ("running", "waiting"):
                aw = session.pop("awaiting", None)
                if aw is not None and aw.get("step_index") is not None:
                    session["step_index"] = aw["step_index"]   # 继续时重新走这一步
                session["status"] = "paused"
            self.store.persist_sessions()
        return session

    def add_user_message(self, sid, text):
        text = (text or "").strip()
        if not text:
            raise ValueError("内容不能为空")
        session = self.store.get_session(sid)
        if not session:
            raise ValueError("会话不存在")
        msg = self._append(session, {"type": "user", "name": "我", "text": text})
        return msg

    def snapshot(self, sid, after=None):
        """会话快照。after 为客户端已持有的最后一条消息 id 时只回传其后的增量消息。

        消息落库后不再修改，所以只需浅拷贝列表；可变的小结构（plan/disabled/awaiting 等）单独复制，
        避免锁外序列化时被子线程并发改动。
        """
        session = self.store.get_session(sid)
        if not session:
            return None
        with self.lock:
            msgs = session.get("messages") or []
            start = 0
            if after:
                try:
                    aid = int(after)
                except (TypeError, ValueError):
                    aid = 0
                if 0 < aid <= len(msgs) and msgs[aid - 1].get("id") == aid:
                    start = aid
            data = {k: v for k, v in session.items() if k != "messages"}
            data["plan"] = [dict(s) for s in (session.get("plan") or [])]
            data["disabled"] = list(session.get("disabled") or [])
            data["fail_counts"] = dict(session.get("fail_counts") or {})
            if session.get("awaiting"):
                data["awaiting"] = copy.deepcopy(session["awaiting"])
            if session.get("role_snap"):
                data["role_snap"] = {k: dict(v) for k, v in session["role_snap"].items()}
            data["messages"] = [dict(m) for m in msgs[start:]]
            data["messages_offset"] = start
            data["messages_total"] = len(msgs)
            live = self.lives.get(sid)
            data["live"] = dict(live) if live else None
            data["running"] = self.is_running(sid)
            data["usage"] = usage.summarize_messages(
                msgs, self.store.get_settings().get("price_unit") or usage.DEFAULT_UNIT)
        return data

    # ================= 计划 =================

    @staticmethod
    def _build_plan(participant_ids, rounds, ai_host, host_id):
        steps = []
        n = len(participant_ids)
        for rid in participant_ids:
            steps.append({"kind": "speak", "phase": "opening", "round": 1, "role_id": rid})
        if rounds >= 2 and n >= 2:
            order2 = participant_ids[1:] + participant_ids[:1]  # 第二轮轮换一位先发言
            for i, rid in enumerate(order2):
                target = order2[(i + 1) % n]
                steps.append({"kind": "cross", "phase": "cross", "round": 2, "role_id": rid, "target_id": target})
            for i, rid in enumerate(order2):
                questioner = order2[(i - 1) % n]
                steps.append({"kind": "rebuttal", "phase": "rebuttal", "round": 2, "role_id": rid,
                              "questioner_id": questioner})
        steps.append({"kind": "verdict", "phase": "verdict", "round": rounds,
                      "role_id": host_id if (ai_host and host_id) else None})
        return steps

    # ================= 线程主循环 =================

    def _spawn_unlocked(self, sid):
        """调用方需已持有 self.lock。每个会话一条独立线程 + 独立停止信号。"""
        run = {"stop": threading.Event()}
        thread = threading.Thread(target=self._run, args=(sid, run), name="debate-%s" % sid, daemon=True)
        run["thread"] = thread
        self.runs[sid] = run
        thread.start()

    def _run(self, sid, run):
        session = self.store.get_session(sid)
        stop = run["stop"]
        try:
            while True:
                with self.lock:
                    if stop.is_set():
                        session["status"] = "paused"
                        session["updated_at"] = now_iso()
                        break
                    idx = session.get("step_index", 0)
                    plan = session.get("plan") or []
                    if idx >= len(plan):
                        session["status"] = "finished"
                        session["phase"] = None
                        session["updated_at"] = now_iso()
                        break
                    step = plan[idx]
                    session["step_index"] = idx + 1
                    session["phase"] = step.get("phase")
                    session["round"] = step.get("round", 1)
                    session["updated_at"] = now_iso()
                    self.store.persist_sessions()
                completed = self._exec_step(session, step, idx, stop)
                if session.get("awaiting"):
                    # 提示词接入的角色：挂起，等用户把网页 AI 的回答贴回来再继续
                    # 若用户恰好在进入等待的瞬间点了停止，也以停止为准，
                    # 不能留下“线程已退出但状态还是 waiting”的僵尸等待条。
                    if stop.is_set():
                        with self.lock:
                            session.pop("awaiting", None)
                            session["step_index"] = idx
                            session["status"] = "paused"
                            session["updated_at"] = now_iso()
                    break
                if not completed:
                    # 还没产出任何内容就被停止：回滚步数，继续时重跑这一步
                    with self.lock:
                        session["step_index"] = idx
                        session["status"] = "paused"
                        session["updated_at"] = now_iso()
                    break
                if stop.is_set():
                    with self.lock:
                        session["status"] = "paused"
                        session["updated_at"] = now_iso()
                    break
        except Exception as exc:  # 引擎自身异常只暂停，不崩服务
            self._sys(session, "辩论异常中止：%s" % str(exc)[:140])
            with self.lock:
                session["status"] = "paused"
        finally:
            with self.lock:
                self.lives.pop(sid, None)
                if self.runs.get(sid) is run:
                    self.runs.pop(sid, None)
                session["updated_at"] = now_iso()
                self.store.persist_sessions()

    # ================= 单步执行 =================

    def _exec_step(self, session, step, idx, stop):
        """执行一步；返回 True 表示该步已处理完（含跳过/失败），False 表示被停止且尚未产出内容。"""
        kind = step["kind"]
        plan = session.get("plan") or []
        prev_phase = plan[idx - 1]["phase"] if idx > 0 else None

        if kind == "verdict" and not step.get("role_id"):
            self._announce_phase(session, step, None, prev_phase)
            self._program_verdict(session)
            return True

        role_id = step["role_id"]
        role = self.store.get_role(role_id)
        snap = (session.get("role_snap") or {}).get(role_id) or {}
        name = (role or snap).get("name") or "角色"

        if role is None:
            self._sys(session, "「%s」已被删除，跳过本步。" % name)
            return True
        if role_id in (session.get("disabled") or []):
            self._sys(session, "「%s」连续失败已达上限，已停止参与本轮。" % name)
            return True

        if (role.get("channel") or "api") == "prompt":
            if kind == "rebuttal" and self._find_question(session, role_id) is None:
                self._sys(session, "没有找到针对 @%s 的质疑，跳过回应。" % name)
                return True
            self._announce_phase(session, step, name, prev_phase)
            return self._await_manual(session, step, role, idx)

        if kind == "rebuttal":
            qmsg = self._find_question(session, role_id)
            if qmsg is None:
                self._sys(session, "没有找到针对 @%s 的质疑，跳过回应。" % name)
                return True
            self._announce_phase(session, step, name, prev_phase)
            return self._speak(session, step, role, stop, quote_msg=qmsg)
        if kind == "cross":
            self._announce_phase(session, step, name, prev_phase)
            return self._speak(session, step, role, stop, target_id=step.get("target_id"))
        self._announce_phase(session, step, name, prev_phase)
        return self._speak(session, step, role, stop)

    def _announce_phase(self, session, step, role_name, prev_phase):
        phase = step["phase"]
        rounds = session.get("rounds", 1)
        rnd = step.get("round", 1)
        if prev_phase != phase:
            label = PHASE_NAME.get(phase, "阶段")
            head = "【%s】第 %d/%d 轮" % (label, rnd, rounds)
            tail = "下一位：@%s → %s" % (role_name, PHASE_HINT.get(phase, "")) if role_name else ""
            text = (head + " · " + tail) if tail else head
        elif role_name:
            text = "下一位：@%s → %s" % (role_name, PHASE_HINT.get(phase, ""))
        else:
            return
        # 停止后继续会重放同一阶段提示：紧邻重复就不重复写
        msgs = session.get("messages") or []
        if msgs and msgs[-1].get("type") == "system" and msgs[-1].get("text") == text:
            return
        self._sys(session, text)

    def _find_question(self, session, role_id):
        """找到最近一条质疑该角色的消息。"""
        target_ids = set()
        for m in session.get("messages") or []:
            if m.get("type") == "ai" and m.get("role_id") == role_id:
                target_ids.add(m.get("id"))
        for m in reversed(session.get("messages") or []):
            if m.get("type") == "ai" and m.get("phase") == "cross":
                q = m.get("quote") or {}
                if q.get("ref") in target_ids:
                    return m
        return None

    # ================= 提示词 =================

    def _history(self, session, limit=200):
        lines = []
        for m in (session.get("messages") or [])[-limit:]:
            if m.get("type") == "ai":
                q = ""
                if m.get("quote"):
                    q = "（引用 #%s）" % m["quote"].get("ref")
                lines.append("[#%s] %s%s：%s" % (m.get("id"), m.get("name"), q, snippet(m.get("text", ""), 160)))
            elif m.get("type") == "user":
                lines.append("[#%s] 用户：%s" % (m.get("id"), snippet(m.get("text", ""), 120)))
        return "\n".join(lines)

    def _build_messages(self, session, step, role, quote_msg=None, target_id=None):
        kind = role.get("kind", "proposer")
        max_chars = session.get("max_chars", DEFAULT_CHARS)
        phase = step["phase"]
        system_parts = [
            "你是多 AI 辩论中的角色「%s」，角色定位：%s（%s）。" % (role.get("name"), KIND_LABEL.get(kind, "提议"), KIND_DESC.get(kind, "")),
            "辩题：%s" % session.get("topic"),
            "输出要求：中文口语，单条不超过 %d 字；不要 Markdown 标题、不要分点罗列、不要自称 AI 模型。" % max_chars,
        ]
        if phase == "opening":
            # 第一轮立论：只能看到辩题和自己的设定
            user_task = "请给出你的立论：明确立场 + 1~2 条理由。你看不到其他人的发言，请独立陈述，不要复述提示。"
        else:
            system_parts.append("全部发言记录：\n" + self._history(session))
            if phase == "cross":
                target_role = None
                if target_id:
                    target_role = self.store.get_role(target_id)
                tname = (target_role or {}).get("name") or "对方"
                user_task = (
                    "请从发言记录里挑一条你不同意或想追问的发言，第一句必须写成「质疑 #编号（对方名）：…」，"
                    "然后指出 1 个核心问题并追问。例如「质疑 #5（提议者）：…」。优先质疑 @%s。只输出发言内容。" % tname
                )
            elif phase == "rebuttal":
                q = quote_msg or {}
                qa = q.get("name") or "对方"
                user_task = (
                    "你被 @%s 质疑了（引用 #%s：%s）。你只能二选一开头："
                    "①「接受并修改：…」 ②「反驳并说明理由：…」。只输出发言内容。" % (qa, q.get("id"), snippet(q.get("text", ""), 60))
                )
            else:
                user_task = "请作为主持人收敛：归纳主要分歧、已达成的共识、未决点，给出结论或再议条件。保持中立，只输出结论正文。"
        return [
            {"role": "system", "content": "\n".join(system_parts)},
            {"role": "user", "content": user_task},
        ]

    def _finalize(self, session, step, role, content, pre_quote=None, target_id=None):
        """补引用/编号、截断；返回 (content, quote)。API 生成与手动粘贴共用。"""
        phase = step["phase"]
        content = self._enforce_phase_rules(session, step, role, content, target_id)
        if phase == "cross":
            # 按计划里的对象确定引用（保证每人都被指定对象质疑一次），并把正文编号改成一致
            target = self._last_ai_by(session, target_id) or self._last_other_ai(session, role["id"])
            quote = self._quote_of(target)
            if quote and quote.get("ref"):
                ref = quote["ref"]
                author = quote.get("author") or "对方"
                # 编号和括号里的作者名必须一起改，否则会出现“质疑 #3（甲）”
                # 但 quote 是乙的 #3 这种正文与引用错位。
                pat = r"质疑\s*#\s*\d+(?:\s*[（(][^）)\r\n]{0,30}[）)])?"
                m = re.search(pat, content)
                if m:
                    content = content[:m.start()] + "质疑 #%d（%s）" % (ref, author) + content[m.end():]
                else:
                    content = "质疑 #%d（%s）：%s" % (ref, author, content)
        else:
            quote = self._resolve_quote(session, step, role, content, pre_quote, target_id)
        max_chars = session.get("max_chars", DEFAULT_CHARS)
        if len(content) > max_chars:
            content = content[: max_chars - 1].rstrip() + "…"
        return content, quote

    # ================= 提示词接入（手动粘贴通道） =================

    def _manual_task(self, session, step, role):
        phase = step["phase"]
        if phase == "opening":
            return "请给出你的立论：明确立场 + 1~2 条理由。你看不到其他人的发言，请独立陈述，不要复述提示。"
        if phase == "cross":
            target_id = step.get("target_id")
            target_role = self.store.get_role(target_id) if target_id else None
            tname = (target_role or {}).get("name") or "对方"
            return ("请从发言记录里挑一条你不同意或想追问的发言，第一句必须写成「质疑 #编号（对方名）：…」，"
                    "然后指出 1 个核心问题并追问。例如「质疑 #5（提议者）：…」。优先质疑 @%s。只输出发言内容。" % tname)
        if phase == "rebuttal":
            qmsg = self._find_question(session, role["id"]) or {}
            return ("你被 @%s 质疑了（引用 #%s：%s）。你只能二选一开头："
                    "①「接受并修改：…」 ②「反驳并说明理由：…」。只输出发言内容。"
                    % (qmsg.get("name") or "对方", qmsg.get("id"), snippet(qmsg.get("text", ""), 60)))
        return "请作为主持人收敛：归纳主要分歧、已达成的共识、未决点，给出结论或再议条件。保持中立，只输出结论正文。"

    def _manual_prompt(self, session, step, role):
        """拼一段可直接粘到任意网页版 AI 的提示词。"""
        kind = role.get("kind", "proposer")
        max_chars = session.get("max_chars", DEFAULT_CHARS)
        lines = [
            "你现在要扮演多 AI 辩论里的角色「%s」，角色定位：%s（%s）。" % (
                role.get("name"), KIND_LABEL.get(kind, "提议"), KIND_DESC.get(kind, "")),
            "辩题：%s" % session.get("topic"),
            "输出要求：中文口语，只输出你的发言正文，不超过 %d 字；不要标题、不要分点、不要解释你是 AI。" % max_chars,
            "",
        ]
        # 第一轮立论是盲立论：API 通道的 _build_messages 不给 opening 注入历史，
        # 在线粘贴通道也一样，否则后面的角色能看到前面角色的立论。
        if step.get("phase") != "opening":
            history = self._history(session, limit=60)
            lines += [
                "【此前的发言记录】",
                history if history else "（暂时没有其他发言）",
                "",
            ]
        lines += [
            "【这一轮你的任务】",
            self._manual_task(session, step, role),
            "",
            "（收到后直接给出发言正文即可，不用复述设定。）",
        ]
        return "\n".join(lines)

    def _await_manual(self, session, step, role, idx):
        """挂起会话，等用户复制提示词到网页 AI 后把回答贴回来。"""
        prompt = self._manual_prompt(session, step, role)
        with self.lock:
            session["awaiting"] = {
                "role_id": role["id"],
                "name": role.get("name"),
                "color": role.get("color"),
                "kind": role.get("kind"),
                "phase": step.get("phase"),
                "round": step.get("round", 1),
                "step_index": idx,
                "step": {"kind": step.get("kind"), "phase": step.get("phase"),
                         "round": step.get("round", 1), "target_id": step.get("target_id")},
                "prompt": prompt,
                "ts": now_clock(),
            }
            session["status"] = "waiting"
            session["updated_at"] = now_iso()
            self.store.persist_sessions()
        return True

    def inject_answer(self, sid, text=None, skip=False):
        """把网页 AI 的回答贴回本会话，作为该角色这一步的发言；skip=True 跳过此步。"""
        session = self.store.get_session(sid)
        if not session:
            raise ValueError("会话不存在")
        with self.lock:
            aw = session.get("awaiting")
            if not aw:
                raise ValueError("当前没有等待粘贴的发言")
            if self.is_running(sid):
                raise ValueError("这一步还在运行，稍后再试")
            name = aw.get("name") or "角色"
            if skip:
                self._append_unlocked(session, {"type": "system",
                                                "text": "「%s」这一步已跳过（未粘贴回答）。" % name})
            else:
                content = (text or "").strip()
                if not content:
                    raise ValueError("粘贴的回答不能为空")
                if len(content) > 8000:
                    raise ValueError("内容太长（最多 8000 字）")
                step = aw.get("step") or {"phase": aw.get("phase"), "round": aw.get("round", 1)}
                role_obj = {"id": aw.get("role_id"), "name": name,
                            "color": aw.get("color"), "kind": aw.get("kind")}
                content, quote = self._finalize(session, step, role_obj, content, None, step.get("target_id"))
                self._append_unlocked(session, {
                    "type": "ai",
                    "role_id": aw.get("role_id"),
                    "name": name,
                    "color": aw.get("color"),
                    "kind": aw.get("kind"),
                    "phase": aw.get("phase"),
                    "round": aw.get("round", 1),
                    "text": content,
                    "quote": quote,
                    "partial": False,
                    "manual": True,
                    "usage": None,
                })
            session["awaiting"] = None
            session["status"] = "running"
            session["updated_at"] = now_iso()
            self.store.persist_sessions()
            self._spawn_unlocked(sid)
        return session

    # ================= 生成 ===================

    def _speak(self, session, step, role, stop, quote_msg=None, target_id=None):
        """生成一条发言；返回 False 表示被停止且尚未拿到任何内容（该步未完成，继续时重跑）。"""
        phase = step["phase"]
        role_id = role["id"]
        sid = session["id"]
        fails = session.setdefault("fail_counts", {})
        if quote_msg is not None:
            pre_quote = self._quote_of(quote_msg)
        elif phase in ("opening", "verdict"):
            first = session["messages"][0] if session["messages"] else None
            pre_quote = self._quote_of(first)
        else:
            pre_quote = None

        with self.lock:
            self.lives[sid] = {
                "session_id": sid,
                "role_id": role_id,
                "name": role.get("name"),
                "color": role.get("color"),
                "kind": role.get("kind"),
                "phase": phase,
                "text": "",
                "quote": pre_quote,
                "ts": now_clock(),
            }

        text = ""
        error = None
        raw_usage = {}
        messages = self._build_messages(session, step, role, quote_msg=quote_msg, target_id=target_id)
        try:
            for chunk in llm.stream_chat(
                role.get("base_url"), role.get("api_key"), role.get("model"),
                messages,
                max_tokens=700 if phase == "verdict" else 420,
                temperature=0.85,
                timeout=(10, 60),
                max_retries=2,
                wait_429=10.0,
                should_stop=stop.is_set,
                usage_out=raw_usage,
            ):
                text += chunk
                with self.lock:
                    live = self.lives.get(sid)
                    if live:
                        live["text"] = text
        except llm.Cancelled:
            pass
        except llm.LLMError as exc:
            error = exc
        except Exception as exc:  # 未知异常按接口错误处理
            error = llm.LLMError(llm.ERR_HTTP, llm.scrub(str(exc)[:200], role.get("api_key")))

        stopped = stop.is_set()
        text = (text or "").strip()
        max_chars = session.get("max_chars", DEFAULT_CHARS)

        with self.lock:
            self.lives.pop(sid, None)

        # 还没拿到任何内容就被停止：不算失败、不标未连接、不写系统消息，由上层回滚步数
        if stopped and not text:
            return False

        if raw_usage.get("total_tokens"):
            usage_info = usage.make_usage(
                raw_usage.get("prompt_tokens"), raw_usage.get("completion_tokens"),
                unit=self.store.get_settings().get("price_unit"),
                price_in=role.get("price_in"), price_out=role.get("price_out"),
                estimated=False,
            )
        else:
            usage_info = usage.make_usage(
                usage.estimate_messages_tokens(messages), usage.estimate_tokens(text),
                unit=self.store.get_settings().get("price_unit"),
                price_in=role.get("price_in"), price_out=role.get("price_out"),
                estimated=True,
            )

        def finish(content):
            """后处理：补引用/编号、截断、落消息、记用量。"""
            content, quote = self._finalize(session, step, role, content, pre_quote, target_id)
            msg = self._append(session, {
                "type": "ai",
                "role_id": role_id,
                "name": role.get("name"),
                "color": role.get("color"),
                "kind": role.get("kind"),
                "phase": phase,
                "round": step.get("round", 1),
                "text": content,
                "quote": quote,
                "partial": bool(stopped),
                "usage": usage_info,
            })
            self.store.add_usage(role_id, role.get("name"), role.get("model"), usage_info)
            return msg

        # 被用户停止：已生成的内容保留
        if stopped and text:
            finish(text)
            return True

        if error is not None:
            if text:
                finish(text)
            self.store.set_connection(role_id, "disconnected", error.category, error.message)
            count = int(fails.get(role_id, 0)) + 1
            fails[role_id] = count
            self._sys(session, "「%s」请求失败（%s），已重试 2 次，跳过本轮。" % (role.get("name"), error.category))
            if count >= 3 and role_id not in session.get("disabled", []):
                session.setdefault("disabled", []).append(role_id)
                self._sys(session, "「%s」连续失败 3 次，已停止参与本轮，其余角色继续。" % role.get("name"))
            return True

        if not text:
            # 空响应也当作失败（计次）
            self.store.set_connection(role_id, "disconnected", llm.ERR_EMPTY, "接口没有返回内容")
            count = int(fails.get(role_id, 0)) + 1
            fails[role_id] = count
            self._sys(session, "「%s」没有返回内容，跳过本轮。" % role.get("name"))
            if count >= 3 and role_id not in session.get("disabled", []):
                session.setdefault("disabled", []).append(role_id)
                self._sys(session, "「%s」连续失败 3 次，已停止参与本轮。" % role.get("name"))
            return True

        # 成功
        self.store.set_connection(role_id, "connected")
        fails[role_id] = 0
        finish(text)
        return True

    def _enforce_phase_rules(self, session, step, role, content, target_id):
        """交叉质询必须写明「质疑 #编号」；回应必须二选一开头。"""
        content = content.strip()
        if step["phase"] == "cross":
            m = re.search(r"质疑\s*#\s*(\d+)", content)
            if m:
                return content
            nums = re.findall(r"#\s*(\d+)", content)
            if nums:
                return "质疑 #%s：%s" % (nums[0], content)
            target = self._last_ai_by(session, target_id) or self._last_other_ai(session, role["id"])
            if target:
                return "质疑 #%d（%s）：%s" % (target["id"], target.get("name", "对方"), content)
            return content
        if step["phase"] == "rebuttal":
            if content.startswith("接受") or content.startswith("反驳"):
                return content
            # “我不接受/无法接受…”绝不是“接受并修改”。先排除否定说法，
            # 否则会被强加“接受并修改：”前缀并被收敛卡片算成接受。
            if re.search(r"(?:不|未|无法|不能|难以|拒绝|不同意).{0,6}接受", content[:30]):
                return "反驳并说明理由：" + content
            if "接受" in content[:24]:
                return "接受并修改：" + content
            return "反驳并说明理由：" + content
        return content

    def _resolve_quote(self, session, step, role, content, pre_quote, target_id):
        phase = step["phase"]
        if phase == "cross":
            m = re.search(r"质疑\s*#\s*(\d+)", content)
            if m:
                msg = self._find_msg(session, int(m.group(1)))
                if msg and msg.get("type") in ("ai", "user") and msg.get("role_id") != role["id"]:
                    return self._quote_of(msg)
            target = self._last_ai_by(session, target_id) or self._last_other_ai(session, role["id"])
            return self._quote_of(target) if target else pre_quote
        if phase == "rebuttal" and pre_quote:
            return pre_quote
        return pre_quote

    # ================= 规则版收敛卡片 =================

    def _program_verdict(self, session):
        msgs = session.get("messages") or []
        ai_msgs = [m for m in msgs if m.get("type") == "ai"]
        order = session.get("order") or []
        snap = session.get("role_snap") or {}
        openings = {}
        for m in ai_msgs:
            if m.get("phase") == "opening" and m["role_id"] not in openings:
                openings[m["role_id"]] = m
        cross = [m for m in ai_msgs if m.get("phase") == "cross"]
        rebuttals = [m for m in ai_msgs if m.get("phase") == "rebuttal"]
        accepts = [m for m in rebuttals if str(m.get("text", "")).startswith("接受")]
        rejects = [m for m in rebuttals if str(m.get("text", "")).startswith("反驳")]

        positions = []
        for rid in order:
            name = (snap.get(rid) or {}).get("name") or (openings.get(rid) or {}).get("name") or "角色"
            o = openings.get(rid)
            positions.append("%s：%s" % (name, snippet(o.get("text"), 44) if o else "（未发言）"))

        refs = []
        for m in cross:
            if m.get("quote") and ("#%s" % m["quote"].get("ref")) not in refs:
                refs.append("#%s" % m["quote"].get("ref"))
        focus = ("共 %d 次质疑，引用 %s" % (len(cross), "、".join(refs[:6]))) if cross else "本轮没有形成交叉质询"

        if accepts and not rejects:
            verdict = "回应阶段 %d 条接受并修改、%d 条反驳：各方愿意修正表述，分歧有所收敛。" % (len(accepts), len(rejects))
        elif rejects:
            verdict = "回应阶段接受并修改 %d 条、反驳 %d 条：核心分歧未消除，判定为「未决」，建议补充论据后再议。" % (len(accepts), len(rejects))
        elif accepts:
            verdict = "回应阶段接受并修改 %d 条：分歧有所收敛。" % len(accepts)
        else:
            verdict = "本轮未形成有效交锋，判定为「未决」。"

        msg = {
            "type": "verdict",
            "by": "主持人（系统规则）",
            "sections": [
                {"label": "各方立场", "items": positions},
                {"label": "质询焦点", "text": focus},
                {"label": "结论", "text": verdict},
            ],
        }
        self._append(session, msg)

    # ================= 小工具 =================

    def _quote_of(self, msg):
        if not msg:
            return None
        return {"ref": msg.get("id"), "author": msg.get("name") or "用户", "text": snippet(msg.get("text", ""))}

    def _find_msg(self, session, msg_id):
        for m in session.get("messages") or []:
            if m.get("id") == msg_id:
                return m
        return None

    def _last_ai_by(self, session, role_id):
        if not role_id:
            return None
        for m in reversed(session.get("messages") or []):
            if m.get("type") == "ai" and m.get("role_id") == role_id:
                return m
        return None

    def _last_other_ai(self, session, role_id):
        for m in reversed(session.get("messages") or []):
            if m.get("type") == "ai" and m.get("role_id") != role_id:
                return m
        return None

    def _sys(self, session, text):
        return self._append(session, {"type": "system", "text": text, "phase": session.get("phase")})

    def _append_unlocked(self, session, msg):
        """调用方需已持有 self.lock；不落盘。"""
        msg = dict(msg)
        msg["id"] = len(session["messages"]) + 1
        msg.setdefault("ts", now_clock())
        session["messages"].append(msg)
        session["updated_at"] = now_iso()
        return msg

    def _append(self, session, msg):
        with self.lock:
            msg = self._append_unlocked(session, msg)
            self.store.persist_sessions()
        return msg
