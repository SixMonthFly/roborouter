"""测试夹具：在进程内把网关和五个叶子接起来，不走网络。

本模块负责：给验收场景提供一个确定性的、快速的环境。
本模块不管：任何断言（断言在 scenarios 里）。

为什么不走 TCP：网络抖动会让测试不稳定，而这套测试要跑 12 条场景，
每条都要快、要能重复。传输层单独有一个 smoke 测试。
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from gateway.core import Gateway                      # noqa: E402
from gateway.registry import load_registry            # noqa: E402
from leaves.mock_leaves import LEAVES                 # noqa: E402
from protocol import schema                           # noqa: E402


DEFAULT_CONFIG = {
    "floor_policy": "attention_first",
    "max_conversations": 3,
    "heartbeat_timeout_s": 0.3,
    "tick_s": 0.02,
    "debounce_s": 0.8,
    "resume_window_s": 0.25,
    "task_stack_depth": 5,
    "battery_pct": 82,
    "trace_enabled": False,
    "trace_root": "traces",
    "time_scale": 0.004,
    "services": [
        "leaf:dialogue", "leaf:navigation", "leaf:perception",
        "leaf:motion", "leaf:manipulation",
    ],
}

TINY = 0.004


class Harness:
    def __init__(self, **overrides):
        self.config = dict(DEFAULT_CONFIG)
        self.config.update(overrides)
        self.time_scale = float(self.config.get("time_scale", TINY))
        self.console = []          # 网关发给非叶子目标的出站消息
        self.sent_log = []         # 线上真正发出去的每一条（含目标）
        self.dead = set()          # 被"杀掉"的叶子
        self._beat_task = None

        self.gateway = Gateway(self.config, send=self._send)

        registry = load_registry()
        meta = {n: {"cancel_safe": registry.require(n).cancel_safe} for n in registry.names()}

        self.leaves = {}
        for name, cls in LEAVES.items():
            service = "leaf:%s" % name
            leaf = cls(send=self._leaf_sender(service),
                       time_scale=self.time_scale, skill_meta=meta)
            self.leaves[service] = leaf

    # ---- 连线 ----------------------------------------------------------

    def _leaf_sender(self, service_id):
        def send(env):
            if service_id in self.dead:
                return
            asyncio.ensure_future(self.gateway.on_message(service_id, env))
        return send

    def _send(self, target, env):
        self.sent_log.append((target, env))
        if target == "all":
            for service_id, leaf in self.leaves.items():
                if service_id in self.dead:
                    continue
                asyncio.ensure_future(leaf.on_message(env))
            self.console.append(env)
            return
        if target in self.leaves:
            if target in self.dead:
                return
            asyncio.ensure_future(self.leaves[target].on_message(env))
            return
        self.console.append(env)

    # ---- 生命周期 ------------------------------------------------------

    async def start(self):
        now = asyncio.get_event_loop().time()
        import time
        for service_id in self.leaves:
            self.gateway.degrade.register(service_id, time.time())
        await self.gateway.start()
        self._beat_task = asyncio.ensure_future(self._beat_loop())

    async def _beat_loop(self):
        while True:
            await asyncio.sleep(self.config.get("heartbeat_timeout_s", 0.3) / 3.0)
            for service_id, leaf in self.leaves.items():
                if service_id in self.dead:
                    continue
                try:
                    leaf.beat()
                except Exception:
                    pass

    async def stop(self):
        if self._beat_task:
            self._beat_task.cancel()
        self.gateway.stop()
        for leaf in self.leaves.values():
            for task in list(leaf._tasks.values()):
                task.cancel()

    def kill(self, name: str):
        service = name if name.startswith("leaf:") else "leaf:%s" % name
        self.dead.add(service)

    # ---- 交互 ----------------------------------------------------------

    async def say(self, speaker: str, text: str):
        env = schema.conv_utterance(speaker_id=speaker, text=text)
        await self.gateway.on_message("console", env)
        await asyncio.sleep(0)

    async def wait_for(self, predicate, timeout=3.0, label=""):
        deadline = asyncio.get_event_loop().time() + timeout
        while asyncio.get_event_loop().time() < deadline:
            if predicate():
                return True
            await asyncio.sleep(0.005)
        raise AssertionError("等待超时：%s" % (label or predicate,))

    async def settle(self, seconds=0.3):
        await asyncio.sleep(seconds)

    # ---- 查询 ----------------------------------------------------------

    def events(self, kind):
        return [e["data"] for e in self.gateway.events if e["kind"] == kind]

    def count(self, kind):
        return len(self.events(kind))

    def sent(self, msg_type):
        return [e for e in self.console if e.type == msg_type]

    def all_out(self):
        return list(self.console)

    def wire(self, msg_type, reason=None):
        """线上真正发出去的消息（含目标），用来断言"发了几条、发给谁"。"""
        out = []
        for target, env in self.sent_log:
            if env.type != msg_type:
                continue
            if reason is not None and env.payload.get("reason") != reason:
                continue
            out.append((target, env))
        return out

    def pending_skill(self):
        call = self.gateway.arbiter.current
        return call

    def outs_from(self, service_id):
        return [e for e in self.console if e.from_ == service_id]
