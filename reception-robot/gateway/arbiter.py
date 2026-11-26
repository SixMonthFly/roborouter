"""仲裁器：身体的唯一代言人。

本模块负责：同一时刻只让一个技能拥有身体；校验前置条件；管理排队。
本模块不管：技能内部怎么执行、消息怎么发出去。

规矩只有一条，但必须守死：
    每个模块都可以思考，只有仲裁者可以行动。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

from .registry import Registry, SkillSpec

IDLE = "IDLE"
LOCOMOTION = "LOCOMOTION"
MANIPULATION = "MANIPULATION"
PRESENTATION = "PRESENTATION"
VALID_MODES = (IDLE, LOCOMOTION, MANIPULATION, PRESENTATION)


@dataclass
class SkillCall:
    call_id: str
    conv_id: str
    skill: str
    args: Dict
    addressee: Optional[str]
    deadline_s: float
    spec: SkillSpec
    state: str = "queued"
    progress: float = 0.0
    detail: str = ""
    created_at: float = 0.0
    started_at: Optional[float] = None

    def as_dict(self) -> Dict:
        return {
            "call_id": self.call_id,
            "skill": self.skill,
            "state": self.state,
            "progress": round(self.progress, 3),
        }


class Arbiter:
    def __init__(self, registry: Registry,
                 battery_provider: Optional[Callable[[], float]] = None,
                 max_queue: int = 8):
        self.registry = registry
        self._battery = battery_provider or (lambda: 100.0)
        self.max_queue = max_queue
        self.current: Optional[SkillCall] = None
        self.queue: List[SkillCall] = []
        self.body_mode = IDLE
        self._mode_relays: List[str] = []   # 记录经过 IDLE 中转的模式切换，供测试与日志用

    # ---- 提交 ----------------------------------------------------------

    def submit(self, skill: str, args: Dict, conv_id: str, addressee: Optional[str],
               now: float, deadline_s: Optional[float] = None,
               call_id: Optional[str] = None) -> tuple:
        """返回 (call, error)。error 非空时不排队，直接失败。"""
        spec = self.registry.get(skill)
        if spec is None:
            return None, "未注册的技能：%s" % (skill,)

        err = spec.validate_args(args)
        if err:
            return None, err

        battery = float(self._battery())
        min_battery = float(spec.requires.get("battery_min_pct", 0))
        if battery < min_battery:
            return None, "电量不足（%.0f%% < %.0f%%）" % (battery, min_battery)

        if self.current is not None and len(self.queue) >= self.max_queue:
            return None, "队列已满"

        call = SkillCall(
            call_id=call_id or uuid.uuid4().hex[:8],
            conv_id=conv_id,
            skill=skill,
            args=dict(args),
            addressee=addressee,
            deadline_s=deadline_s if deadline_s is not None else spec.max_duration_s,
            spec=spec,
            created_at=now,
        )
        self.queue.append(call)
        return call, None

    # ---- 调度 ----------------------------------------------------------

    def next_to_start(self, now: float) -> Optional[SkillCall]:
        """若身体空闲且有排队，取下一个并置为 accepted。"""
        if self.current is not None:
            return None
        while self.queue:
            call = self.queue.pop(0)
            if call.state != "queued":
                continue
            self._set_body_mode(call.spec.requires.get("body_mode", "ANY"))
            call.state = "accepted"
            call.started_at = now
            self.current = call
            return call
        return None

    def on_feedback(self, call_id: str, state: str, progress: float, detail: str,
                    now: float) -> Optional[SkillCall]:
        """处理叶子回报。终态时释放身体，返回该 call。"""
        call = self.current if (self.current and self.current.call_id == call_id) else None
        if call is None:
            # 可能是队列里被取消的、或者是旁路播报的，忽略即可
            return None

        call.state = state
        call.progress = max(0.0, min(1.0, float(progress)))
        if detail:
            call.detail = detail

        if state in ("completed", "failed", "aborted"):
            self.current = None
            self._set_body_mode(IDLE)
        return call

    def cancel_current(self, now: float) -> Optional[SkillCall]:
        """标记当前 call 为取消中，由 core 负责下发 skill.cancel。"""
        if self.current is None:
            return None
        return self.current

    def mark_aborted(self, call_id: str) -> None:
        if self.current and self.current.call_id == call_id:
            self.current.state = "aborted"
        self.current = None
        self._set_body_mode(IDLE)

    def is_busy(self) -> bool:
        return self.current is not None

    # ---- 身体模式 ------------------------------------------------------

    def _set_body_mode(self, requested: str) -> None:
        if requested == "ANY":
            return
        if requested not in VALID_MODES:
            return
        if requested == self.body_mode:
            return
        # 移动 <-> 操作 必须经 IDLE 中转，避免机械臂在底盘运动时甩出去
        if self.body_mode != IDLE and requested != IDLE:
            self._mode_relays.append("%s->%s->%s" % (self.body_mode, IDLE, requested))
            self.body_mode = IDLE
        self.body_mode = requested

    # ---- 快照 ----------------------------------------------------------

    def snapshot(self) -> Dict:
        return {
            "body_mode": self.body_mode,
            "running": self.current.as_dict() if self.current else None,
            "queued": [c.as_dict() for c in self.queue],
        }
