"""叶子服务基类。

本模块负责：连接网关、收技能请求、跑状态机、定期回报进度、处理取消。
本模块不管：具体"干活"的内容（子类用 sleep 代替）。

mock 不是空壳。每个叶子必须真实实现状态机和取消语义，只是"干活"的
部分用 sleep 代替。否则 12 条验收一条都过不了。
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, Optional

from protocol import schema
from protocol.schema import Envelope

# 各类技能的 mock 时长（秒）。真实实现里由算法耗时决定。
DEFAULT_DURATIONS = {
    "speak": 4.0,
    "navigate_to": 45.0,
    "gesture": 3.0,
    "vqa_query": 3.0,
    "desk_grasp": 12.0,
}

# 软打断后走到安全态所需的额外时长
SAFE_RETRACT_S = 5.0


class Leaf:
    name = "base"
    service_id = "leaf:base"

    def __init__(self, send, time_scale: float = 1.0, skill_meta: Optional[Dict] = None):
        self._send = send
        self.time_scale = float(time_scale)
        self.skill_meta = skill_meta or {}
        self._cancel: Dict[str, Dict[str, Any]] = {}
        self._tasks: Dict[str, asyncio.Task] = {}
        self.executed = 0
        self.aborted = 0

    # ---- 收消息 --------------------------------------------------------

    async def on_message(self, env: Envelope) -> None:
        if env.type == schema.MSG_SKILL_CALL:
            await self._on_skill_call(env)
        elif env.type == schema.MSG_CONV_SPEAK and self.handles_speak():
            await self._on_conv_speak(env)
        elif env.type == schema.MSG_SKILL_CANCEL:
            self._on_cancel(env)

    def handles_speak(self) -> bool:
        return False

    async def _on_conv_speak(self, env: Envelope) -> None:
        p = env.payload
        call_id = p.get("call_id") or ("speak-" + env.id[:6])
        self._cancel[call_id] = {"cancel": False, "reason": None}
        task = asyncio.ensure_future(
            self._execute_speak(call_id, p.get("text") or "", p.get("conv_id", ""))
        )
        self._tasks[call_id] = task

    async def _on_skill_call(self, env: Envelope) -> None:
        p = env.payload
        call_id = p["call_id"]
        self._cancel[call_id] = {"cancel": False, "reason": None}
        task = asyncio.ensure_future(
            self._execute(call_id, p["skill"], p.get("args") or {}, p.get("conv_id", ""))
        )
        self._tasks[call_id] = task

    def _on_cancel(self, env: Envelope) -> None:
        call_id = env.payload.get("call_id")
        entry = self._cancel.get(call_id)
        if entry is None:
            return
        entry["cancel"] = True
        entry["reason"] = env.payload.get("reason", "user_interrupt")

    # ---- 执行 ----------------------------------------------------------

    async def _execute(self, call_id: str, skill: str, args: Dict, conv_id: str) -> None:
        duration = self.duration_for(skill, args)
        cancel_safe = bool(self.skill_meta.get(skill, {}).get("cancel_safe", True))

        self._feedback(call_id, "accepted", 0.0, "已接受")
        self.executed += 1

        steps = max(4, int(duration / (0.15 * max(self.time_scale, 0.01))))
        steps = min(steps, 60)

        for i in range(1, steps + 1):
            await asyncio.sleep(duration / steps)
            entry = self._cancel.get(call_id) or {}
            if entry.get("cancel"):
                await self._handle_cancel(call_id, skill, cancel_safe, entry.get("reason"))
                return
            self._feedback(call_id, "running", i / float(steps), self.detail_for(skill, args))

        self._feedback(call_id, "completed", 1.0, "完成")
        self._cleanup(call_id)

    async def _execute_speak(self, call_id: str, text: str, conv_id: str) -> None:
        duration = max(0.3, min(6.0, len(text) * 0.06)) * max(self.time_scale, 0.01)
        self._feedback(call_id, "accepted", 0.0, "开始播报")
        chunks = 10

        for i in range(1, chunks + 1):
            await asyncio.sleep(duration / chunks)
            entry = self._cancel.get(call_id) or {}
            if entry.get("cancel"):
                await self._handle_cancel(call_id, "speak", True, entry.get("reason"))
                return
            self._feedback(call_id, "running", i / float(chunks), "播报中")

        self._feedback(call_id, "completed", 1.0, "播报完成")
        self._cleanup(call_id)

    async def _handle_cancel(self, call_id: str, skill: str, cancel_safe: bool,
                             reason: Optional[str]) -> None:
        if cancel_safe:
            # 立即掐断
            self.aborted += 1
            self._feedback(call_id, "aborted", 0.0, "已立即停止")
        else:
            # 物理接触中不能硬停：走完安全中止态再交还控制权
            soft = SAFE_RETRACT_S * max(self.time_scale, 0.01)
            await asyncio.sleep(soft)
            self.aborted += 1
            self._feedback(call_id, "aborted", 0.0, "SAFE_RETRACT 完成")
        self._cleanup(call_id)

    def _cleanup(self, call_id: str) -> None:
        self._cancel.pop(call_id, None)
        self._tasks.pop(call_id, None)

    # ---- 可覆写 --------------------------------------------------------

    def duration_for(self, skill: str, args: Dict) -> float:
        base = DEFAULT_DURATIONS.get(skill, 3.0)
        return base * max(self.time_scale, 0.01)

    def detail_for(self, skill: str, args: Dict) -> str:
        return "执行中"

    def _feedback(self, call_id: str, state: str, progress: float, detail: str) -> None:
        env = schema.skill_feedback(
            call_id=call_id, state=state, progress=progress,
            detail=detail, service_id=self.service_id,
        )
        self._emit(env)

    def _emit(self, env: Envelope) -> None:
        try:
            self._send(env)
        except Exception:
            pass

    def beat(self) -> None:
        self._emit(schema.health(self.service_id, True, len(self._tasks)))
