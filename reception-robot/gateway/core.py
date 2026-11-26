"""网关编排层：把仲裁器、发言权、任务栈、反射弧、降级、trace 装在一起。

本模块负责：收到消息之后按什么顺序做哪些判断，以及把结果路由出去。
本模块不管：具体的判定逻辑（都在各子模块里）、传输（由 transport 注入 send）。

注意一条纪律：这里的每个 _handle_* 都必须是"只影响相关技能"的。
任何一个叶子掉线，都不能让主循环停下来。
"""

from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any, Callable, Dict, List, Optional

from protocol import schema
from protocol.schema import Envelope

from .arbiter import Arbiter
from .degrade import Degrade
from .floor import Floor, POLICY_ATTENTION
from .reflex import Reflex
from .registry import Registry, load_registry
from .taskstack import TaskStack
from .trace import Tracer

# ---- 本阶段的意图路由规则 ----------------------------------------------
# 说明：意图路由本该在 dialogue 叶子里（L3 决策层）。本阶段网关代打，
# 用一个确定性的规则表，方便验收测试稳定复现。接真模型后整块删除。
LANDMARKS = (
    (("三屏", "屏幕", "桌子", "工位"), "three_monitor_desk"),
    (("打印", "3D"), "print_room"),
    (("电梯",), "elevator"),
    (("日落",), "sunset_window"),
    (("大厅", "接待"), "lobby"),
)

LANDMARK_NAMES = {
    "three_monitor_desk": "有三个屏幕的工位",
    "print_room": "3D 打印间",
    "elevator": "电梯厅",
    "sunset_window": "最适合看日落的窗边",
    "lobby": "一楼接待大厅",
}

GREET_WORDS = ("你好", "您好", "嗨", "hello", "Hello")
NAV_WORDS = ("带我去", "带我去一趟", "怎么走", "带路", "带我过去")
ASK_WORDS = ("在哪", "哪里", "怎么去")
WATER_WORDS = ("水", "递水", "喝水")
UMBRELLA_WORDS = ("伞", "雨伞")


def _now() -> float:
    return time.time()


class Gateway:
    def __init__(self, config: Dict[str, Any], send: Callable[[str, Envelope], None]):
        self.config = config
        self._send = send

        self.registry: Registry = load_registry(config.get("registry_path"))
        self.people: Dict[str, Dict] = {}
        self.group_facts: List[str] = []
        self.battery_pct: float = float(config.get("battery_pct", 82))

        self.floor = Floor(
            policy=config.get("floor_policy", POLICY_ATTENTION),
            people_provider=self._people_snapshot,
            max_conversations=int(config.get("max_conversations", 3)),
        )
        self.arbiter = Arbiter(self.registry, battery_provider=lambda: self.battery_pct)
        self.stack = TaskStack(max_depth=int(config.get("task_stack_depth", 5)))
        self.reflex = Reflex(
            keywords=config.get("stop_keywords"),
            debounce_s=float(config.get("debounce_s", 0.8)),
            resume_window_s=float(config.get("resume_window_s", 1.5)),
        )
        self.degrade = Degrade(
            timeout_s=float(config.get("heartbeat_timeout_s", 2.0)),
            services=config.get("services", []),
        )
        self.trace = Tracer(
            root=config.get("trace_root", "traces"),
            session_id=config.get("session_id"),
            enabled=bool(config.get("trace_enabled", True)),
        )

        self.events: List[Dict] = []
        self._resume_task: Optional[asyncio.Task] = None
        self._ticks = 0
        self._running = False

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------

    async def start(self) -> None:
        self._running = True
        asyncio.ensure_future(self._tick_loop())

    def stop(self) -> None:
        self._running = False
        if self._resume_task:
            self._resume_task.cancel()
            self._resume_task = None

    async def _tick_loop(self) -> None:
        interval = float(self.config.get("tick_s", 0.25))
        while self._running:
            await asyncio.sleep(interval)
            self._ticks += 1
            try:
                self._check_deadlines(_now())
                if self._ticks % 2 == 0:
                    self.broadcast_scene()
            except Exception as exc:      # 降级是正常路径，不能中断主循环
                self._record("tick_error", {"error": repr(exc)})

    # ------------------------------------------------------------------
    # 入站分发
    # ------------------------------------------------------------------

    async def on_message(self, source: str, env: Envelope) -> None:
        self.trace.write("in", source, env)
        handler = {
            schema.MSG_CONV_UTTERANCE: self._handle_utterance,
            schema.MSG_SKILL_FEEDBACK: self._handle_feedback,
            schema.MSG_HEALTH: self._handle_health,
        }.get(env.type)

        if handler is None:
            return
        try:
            await handler(env)
        except Exception as exc:
            self._record("handler_error", {"type": env.type, "error": repr(exc)})

    async def _handle_health(self, env: Envelope) -> None:
        service_id = env.payload.get("service_id") or env.from_
        self.degrade.beat(service_id, _now())

    # ------------------------------------------------------------------
    # 用户开口
    # ------------------------------------------------------------------

    async def _handle_utterance(self, env: Envelope) -> None:
        payload = env.payload
        speaker = payload.get("speaker_id") or "p1"
        text = (payload.get("text") or "").strip()
        trace_id = env.trace_id or uuid.uuid4().hex

        self._touch_person(speaker)
        conv = self.floor.ensure(speaker, _now())

        # 反射弧优先于一切：先判断是不是"叫我停"
        if self.reflex.is_stop(text):
            decision = self.reflex.check(
                speaker=speaker,
                addressee=self.floor.holder_addressee(),
                has_running=self.arbiter.is_busy(),
                now=_now(),
            )
            if decision.should_interrupt():
                self._do_interrupt(conv, decision.reason, trace_id)
                return
            self._record("interrupt_denied", {
                "speaker": speaker, "reason": decision.reason,
            })
            # 不 return：别人的"停"对他自己而言仍是一句正常发言

        conv = self.floor.utterance(speaker, text, _now())
        self._cancel_resume()

        if self.floor.holder() != conv.conv_id:
            self._record("queued_behind", {"speaker": speaker, "conv": conv.conv_id})
            self.broadcast_scene()
            return

        self._record("turn_start", {"speaker": speaker, "conv": conv.conv_id, "text": text})
        self._run_intent(conv, text, trace_id)

    def _do_interrupt(self, conv, reason: str, trace_id: str) -> None:
        call = self.arbiter.current
        if call is None:
            return

        self.stack.push({
            "skill": call.skill,
            "args": dict(call.args),
            "conv_id": call.conv_id,
            "addressee": call.addressee,
            "progress_at_abort": call.progress,
            "abort_time": _now(),
            "resume_from": call.progress,
        })

        leaf = call.spec.leaf
        if call.spec.cancel_safe:
            self._dispatch_env(
                schema.skill_cancel(call.call_id, "user_interrupt", trace_id, leaf=leaf))
            self.arbiter.mark_aborted(call.call_id)
            self._record("interrupt", {"call_id": call.call_id, "skill": call.skill, "mode": "hard"})
        else:
            # 物理接触中不能硬停，先播软停话术，再让它自己走到安全态
            self._notice(call.conv_id, call.addressee, Degrade.script("soft_stop"), trace_id)
            self._dispatch_env(
                schema.skill_cancel(call.call_id, "preempt", trace_id, leaf=leaf))
            self._record("interrupt", {"call_id": call.call_id, "skill": call.skill, "mode": "soft"})

        self._schedule_resume(trace_id)
        self.broadcast_scene()

    # ---- 恢复 ----------------------------------------------------------

    def _schedule_resume(self, trace_id: str) -> None:
        self._cancel_resume()

        async def _later():
            await asyncio.sleep(self.reflex.resume_window_s)
            frame = self.stack.pop()
            if not frame:
                return
            self._record("resume", {"skill": frame.get("skill")})
            conv = self.floor.conversation(frame.get("conv_id"))
            if conv is None:
                return
            args = dict(frame.get("args") or {})
            args["resume_from"] = frame.get("resume_from", 0.0)
            self._enqueue_skill(conv, frame["skill"], args, trace_id)
            self._notice(conv.conv_id, conv.addressee, Degrade.script("resume"), trace_id)
            self._advance(_now())

        self._resume_task = asyncio.ensure_future(_later())

    def _cancel_resume(self) -> None:
        if self._resume_task and not self._resume_task.done():
            self._resume_task.cancel()
        self._resume_task = None

    # ------------------------------------------------------------------
    # 意图 -> 技能
    # ------------------------------------------------------------------

    def _route(self, text: str) -> List[Dict[str, Any]]:
        """规则表：一句话 -> 一串动作。接真模型后整块替换。"""
        steps: List[Dict[str, Any]] = []

        landmark = None
        for keys, name in LANDMARKS:
            if any(k in text for k in keys):
                landmark = name
                break

        if any(w in text for w in WATER_WORDS):
            return [
                {"kind": "speak", "text": "好的，我给您倒杯水，稍等一下。"},
                {"kind": "skill", "skill": "desk_grasp", "args": {"action": "deliver_water"}},
            ]

        if any(w in text for w in UMBRELLA_WORDS):
            return [
                {"kind": "speak", "text": "我帮您把伞收着吧。"},
                {"kind": "skill", "skill": "desk_grasp", "args": {"action": "hold_umbrella"}},
            ]

        nav_intent = any(w in text for w in NAV_WORDS)
        ask_intent = any(w in text for w in ASK_WORDS)

        if landmark and (nav_intent or ask_intent):
            pretty = LANDMARK_NAMES.get(landmark, landmark)
            if nav_intent:
                steps.append({"kind": "speak",
                              "text": "好，%s在那边，跟我来。" % pretty})
                steps.append({"kind": "skill", "skill": "navigate_to",
                              "args": {"landmark": landmark}})
            else:
                steps.append({"kind": "gesture",
                              "skill": "gesture", "args": {"type": "POINT_DIR", "target": landmark}})
                steps.append({"kind": "speak",
                              "text": "%s在左手边，走过去就到了。" % pretty})
            return steps

        if any(w in text for w in GREET_WORDS):
            return [
                {"kind": "skill", "skill": "gesture", "args": {"type": "GREET"}},
                {"kind": "speak", "text": "你好，欢迎来到 MakerSpace，需要我帮忙吗？"},
            ]

        if "打印" in text:
            return [
                {"kind": "skill", "skill": "vqa_query",
                 "args": {"question": "描述当前视野内各方位有什么"}},
                {"kind": "speak", "text": "左边是一台 3D 打印机，右边是材料柜。"},
            ]

        return [{"kind": "speak", "text": "我可以帮你指路、带路，或者介绍一下这里。"}]

    def _run_intent(self, conv, text: str, trace_id: str) -> None:
        for step in self._route(text):
            if step["kind"] == "speak":
                self._enqueue_speak(conv, step.get("text", ""), trace_id)
            else:
                self._enqueue_skill(conv, step["skill"], step.get("args") or {}, trace_id)
        self._advance(_now())

    def _enqueue_skill(self, conv, skill: str, args: Dict, trace_id: str) -> None:
        blocked = self.degrade.blocked_skills(_now())
        if skill in blocked:
            line = {
                "navigate_to": Degrade.script("not_found"),
                "desk_grasp": Degrade.script("cannot_carry"),
            }.get(skill, Degrade.script("offline_reply"))
            self._record("skill_blocked", {"skill": skill, "reason": "leaf offline"})
            self._notice(conv.conv_id, conv.addressee, line, trace_id)
            return

        call, error = self.arbiter.submit(
            skill=skill, args=args, conv_id=conv.conv_id,
            addressee=conv.addressee, now=_now(),
        )
        if error:
            self._record("skill_rejected", {"skill": skill, "error": error})
            self._notice(conv.conv_id, conv.addressee, Degrade.script("handoff"), trace_id)

    def _enqueue_speak(self, conv, text: str, trace_id: str) -> None:
        if "speak" in self.degrade.blocked_skills(_now()):
            # dialogue 叶子掉线：网关自己念预置话术，主循环照常
            self._self_speak(Degrade.script("offline_reply"))
            return
        self.arbiter.submit(
            skill="speak", args={"text": text}, conv_id=conv.conv_id,
            addressee=conv.addressee, now=_now(),
        )

    def _advance(self, now: float) -> None:
        call = self.arbiter.next_to_start(now)
        if call is None:
            return
        self._dispatch(call)
        self.broadcast_scene()

    def _dispatch(self, call) -> None:
        if call.skill == "speak":
            env = schema.conv_speak(
                conv_id=call.conv_id,
                addressee=call.addressee or "",
                call_id=call.call_id,
                text=call.args.get("text", ""),
            )
        else:
            env = schema.skill_call(
                call_id=call.call_id,
                conv_id=call.conv_id,
                skill=call.skill,
                args=call.args,
                addressee=call.addressee,
                deadline_s=call.deadline_s,
                leaf=call.spec.leaf,
            )
        self._dispatch_env(env)

    # ------------------------------------------------------------------
    # 出站
    # ------------------------------------------------------------------

    def _dispatch_env(self, env: Envelope) -> None:
        """按 env.to 路由。未接的叶子也会收到，要不要响应是叶子的事。"""
        target = env.to
        if target == "*":
            # 广播给所有叶子
            for service in sorted(self.degrade.monitored):
                if service.startswith("leaf:"):
                    self._emit(service, env)
            return
        self._emit(target, env)

    def _emit(self, target: str, env: Envelope) -> None:
        self.trace.write("out", target, env)
        try:
            self._send(target, env)
        except Exception as exc:
            self._record("send_error", {"target": target, "error": repr(exc)})

    def _notice(self, conv_id: str, addressee: Optional[str], text: str,
                trace_id: str = "") -> None:
        """旁路播报：不进仲裁队列，用于打断话术、降级提示。"""
        if not text:
            return
        if "speak" in self.degrade.blocked_skills(_now()):
            self._self_speak(text)
            return
        env = schema.conv_speak(
            conv_id=conv_id or "notice",
            addressee=addressee or "",
            call_id="notice-" + uuid.uuid4().hex[:6],
            text=text,
            trace_id=trace_id,
        )
        self._dispatch_env(env)
        self._record("notice", {"text": text})

    def _self_speak(self, text: str) -> None:
        """dialogue 掉线时网关亲口说（本阶段只是记下来）。"""
        self._record("self_speak", {"text": text})

    # ------------------------------------------------------------------
    # 反馈
    # ------------------------------------------------------------------

    async def _handle_feedback(self, env: Envelope) -> None:
        payload = env.payload
        call = self.arbiter.on_feedback(
            payload.get("call_id", ""),
            payload.get("state", ""),
            payload.get("progress", 0.0),
            payload.get("detail", ""),
            _now(),
        )
        if call is None:
            return

        if call.state == "completed":
            self._on_completed(call)
        elif call.state in ("failed", "aborted"):
            self._record("skill_terminal", {
                "skill": call.skill, "state": call.state, "detail": call.detail,
            })

        if call.state in ("completed", "failed", "aborted"):
            self._advance(_now())

    def _on_completed(self, call) -> None:
        self._record("skill_completed", {"skill": call.skill, "call_id": call.call_id})
        if call.skill == "navigate_to":
            conv = self.floor.conversation(call.conv_id)
            if conv is not None:
                self._enqueue_speak(conv, "到了，这里就是。", "")
        elif call.skill == "desk_grasp":
            conv = self.floor.conversation(call.conv_id)
            if conv is not None:
                self._enqueue_speak(conv, "给您，拿好。", "")

    # ------------------------------------------------------------------
    # 超时与广播
    # ------------------------------------------------------------------

    def _check_deadlines(self, now: float) -> None:
        call = self.arbiter.current
        if call is None or call.started_at is None:
            return
        if (now - call.started_at) > call.deadline_s:
            self._record("deadline_exceeded", {"skill": call.skill})
            self._dispatch_env(
                schema.skill_cancel(call.call_id, "timeout", leaf=call.spec.leaf))
            self.arbiter.mark_aborted(call.call_id)
            self._advance(now)

    def broadcast_scene(self) -> None:
        now = _now()
        env = schema.scene_update(
            people=list(self.people.values()),
            group_facts=self.group_facts,
            body_mode=self.arbiter.body_mode,
            battery_pct=self.battery_pct,
            floor_owner=self.floor.holder(),
            task_stack=self.stack.snapshot(),
            leaves=self.degrade.online_map(now),
            conversations=self.floor.snapshot(),
        )
        self._emit("all", env)

    # ------------------------------------------------------------------
    # 场景
    # ------------------------------------------------------------------

    def _touch_person(self, speaker: str) -> None:
        for info in self.people.values():
            info["facing_robot"] = False
        info = self.people.setdefault(speaker, {
            "id": speaker,
            "bearing_deg": 0.0,
            "distance_m": 1.5,
            "facing_robot": True,
            "last_addressed_at": 0.0,
        })
        info["facing_robot"] = True

    def _people_snapshot(self) -> Dict[str, Dict]:
        return dict(self.people)

    # ------------------------------------------------------------------

    def _record(self, kind: str, data: Dict) -> None:
        self.events.append({"t": _now(), "kind": kind, "data": data})

    def snapshot(self) -> Dict:
        return {
            "floor": self.floor.snapshot(),
            "holder": self.floor.holder(),
            "arbiter": self.arbiter.snapshot(),
            "stack": self.stack.snapshot(),
            "leaves": self.degrade.online_map(_now()),
            "reflex": {"fired": self.reflex.fired_count, "suppressed": self.reflex.suppressed_count},
        }
