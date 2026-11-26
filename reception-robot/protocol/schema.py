"""消息 schema —— 全仓库唯一的协议权威定义。

本模块负责：七类消息的字段形状、通用信封、版本校验。
本模块不管：传输（谁连谁）、路由、业务逻辑。

任何地方需要构造或解析消息，都必须 import 这里，不得自己拼 dict。
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

VERSION = 1

# ---- 七类消息（多一类都不许加）----
MSG_CONV_UTTERANCE = "conv.utterance"   # 叶子/控制台 -> 网关
MSG_CONV_SPEAK = "conv.speak"           # 网关 -> dialogue 叶子
MSG_SKILL_CALL = "skill.call"           # 网关 -> 叶子
MSG_SKILL_FEEDBACK = "skill.feedback"   # 叶子 -> 网关
MSG_SKILL_CANCEL = "skill.cancel"       # 网关 -> 叶子
MSG_SCENE_UPDATE = "scene.update"       # 网关 -> all
MSG_HEALTH = "health"                   # 全体 -> 网关

VALID_TYPES = {
    MSG_CONV_UTTERANCE,
    MSG_CONV_SPEAK,
    MSG_SKILL_CALL,
    MSG_SKILL_FEEDBACK,
    MSG_SKILL_CANCEL,
    MSG_SCENE_UPDATE,
    MSG_HEALTH,
}

# skill.feedback 的合法状态
SKILL_STATES = ("accepted", "running", "completed", "failed", "aborted")

# skill.cancel 的合法原因
CANCEL_REASONS = ("user_interrupt", "preempt", "timeout", "degraded")


class ProtocolError(Exception):
    """协议层错误：版本不符、类型未知、字段缺失。

    网关遇到这类错误必须报错，不得静默兼容。
    """


@dataclass
class Envelope:
    """通用信封。所有消息在线上都是一行 JSON。"""

    type: str
    payload: Dict[str, Any] = field(default_factory=dict)
    from_: str = "gateway"
    to: str = "all"
    v: int = VERSION
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    trace_id: str = ""
    ts: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "v": self.v,
            "id": self.id,
            "trace_id": self.trace_id,
            "ts": self.ts,
            "type": self.type,
            "from": self.from_,
            "to": self.to,
            "payload": self.payload,
        }

    def to_json(self) -> str:
        # ensure_ascii=False：中文在线上保持可读，方便 nc 直接看
        import json

        return json.dumps(self.to_dict(), ensure_ascii=False)

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "Envelope":
        if not isinstance(raw, dict):
            raise ProtocolError("消息体不是 JSON 对象")

        version = raw.get("v")
        if version != VERSION:
            raise ProtocolError(
                "协议版本不匹配：收到 v=%r，本端为 v=%r" % (version, VERSION)
            )

        msg_type = raw.get("type")
        if msg_type not in VALID_TYPES:
            raise ProtocolError("未知消息类型：%r" % (msg_type,))

        payload = raw.get("payload") or {}
        if not isinstance(payload, dict):
            raise ProtocolError("payload 必须是 JSON 对象")

        return cls(
            type=msg_type,
            payload=payload,
            from_=raw.get("from", "unknown"),
            to=raw.get("to", "all"),
            v=version,
            id=raw.get("id") or uuid.uuid4().hex,
            trace_id=raw.get("trace_id", ""),
            ts=raw.get("ts") or time.time(),
        )

    @classmethod
    def from_json(cls, line: str) -> "Envelope":
        import json

        try:
            raw = json.loads(line)
        except ValueError as exc:
            raise ProtocolError("JSON 解析失败：%s" % (exc,))
        return cls.from_dict(raw)


# --------------------------------------------------------------------------
# 各类消息的构造器。集中在这里，保证 payload 形状只写一次。
# --------------------------------------------------------------------------


def conv_utterance(speaker_id: str, text: str, trace_id: str = "",
                   t_start: Optional[float] = None,
                   t_end: Optional[float] = None) -> Envelope:
    now = time.time()
    return Envelope(
        type=MSG_CONV_UTTERANCE,
        payload={
            "speaker_id": speaker_id,
            "text": text,
            "is_final": True,
            "t_start": t_start if t_start is not None else now,
            "t_end": t_end if t_end is not None else now,
        },
        from_="console",
        to="gateway",
        trace_id=trace_id,
    )


def conv_speak(conv_id: str, addressee: str, call_id: str,
               text: Optional[str] = None,
               prompt: Optional[str] = None,
               gesture_hint: Optional[str] = None,
               ttl_s: float = 8.0,
               trace_id: str = "") -> Envelope:
    """网关 -> dialogue 叶子：播这段话。

    text 有值：照本宣科（降级时用）。
    text 为空：叶子自己根据 prompt 生成回复。
    call_id 让这段语音在仲裁器里和普通技能一样被取消、被追踪。
    """
    return Envelope(
        type=MSG_CONV_SPEAK,
        payload={
            "conv_id": conv_id,
            "addressee": addressee,
            "call_id": call_id,
            "text": text,
            "prompt": prompt,
            "gesture_hint": gesture_hint,
            "ttl_s": ttl_s,
        },
        from_="gateway",
        to="leaf:dialogue",
        trace_id=trace_id,
    )


def skill_call(call_id: str, conv_id: str, skill: str, args: Dict[str, Any],
               addressee: Optional[str], deadline_s: float,
               leaf: str, trace_id: str = "") -> Envelope:
    return Envelope(
        type=MSG_SKILL_CALL,
        payload={
            "call_id": call_id,
            "conv_id": conv_id,
            "skill": skill,
            "args": args,
            "addressee": addressee,
            "deadline_s": deadline_s,
        },
        from_="gateway",
        to="leaf:%s" % leaf,
        trace_id=trace_id,
    )


def skill_feedback(call_id: str, state: str, progress: float = 0.0,
                   detail: str = "", service_id: str = "leaf",
                   trace_id: str = "") -> Envelope:
    if state not in SKILL_STATES:
        raise ProtocolError("非法技能状态：%r" % (state,))
    return Envelope(
        type=MSG_SKILL_FEEDBACK,
        payload={
            "call_id": call_id,
            "state": state,
            "progress": max(0.0, min(1.0, float(progress))),
            "detail": detail,
        },
        from_=service_id,
        to="gateway",
        trace_id=trace_id,
    )


def skill_cancel(call_id: str, reason: str, trace_id: str = "",
                 leaf: Optional[str] = None) -> Envelope:
    """取消指令。

    leaf 有值就只发给那一片叶子——取消是针对具体技能的，广播给所有人
    除了浪费还会让日志误导。只有确实不知道归谁时（例如全局急停）才用 "*"。
    """
    if reason not in CANCEL_REASONS:
        raise ProtocolError("非法取消原因：%r" % (reason,))
    return Envelope(
        type=MSG_SKILL_CANCEL,
        payload={"call_id": call_id, "reason": reason},
        from_="gateway",
        to=("leaf:%s" % leaf) if leaf else "*",
        trace_id=trace_id,
    )


def scene_update(people, group_facts, body_mode, battery_pct,
                 floor_owner: Optional[str] = None,
                 task_stack=None, leaves=None, conversations=None,
                 trace_id: str = "") -> Envelope:
    """网关 -> all：场景黑板广播。

    task_stack / leaves / conversations 是本实现的扩展字段，
    仅供可视化面板使用，业务逻辑不得依赖它们。
    """
    return Envelope(
        type=MSG_SCENE_UPDATE,
        payload={
            "people": list(people),
            "group_facts": list(group_facts),
            "body_mode": body_mode,
            "battery_pct": battery_pct,
            "floor_owner": floor_owner,
            "task_stack": list(task_stack or []),
            "leaves": dict(leaves or {}),
            "conversations": dict(conversations or {}),
        },
        from_="gateway",
        to="all",
        trace_id=trace_id,
    )


def health(service_id: str, alive: bool = True, queue_depth: int = 0) -> Envelope:
    return Envelope(
        type=MSG_HEALTH,
        payload={
            "service_id": service_id,
            "alive": alive,
            "queue_depth": queue_depth,
        },
        from_=service_id,
        to="gateway",
    )
