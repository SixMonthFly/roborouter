"""验收场景 9–12：去抖、自动恢复、trace 重放、协议版本。

对应任务书第 11 节。
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from gateway.reflex import Reflex                # noqa: E402
from gateway.trace import Tracer                 # noqa: E402
from tests.harness import Harness                # noqa: E402


class Scenario09Debounce(unittest.TestCase):
    """同一人 800ms 内连说 5 次"停"，只触发 1 次 cancel。"""

    def test_debounce_unit(self):
        reflex = Reflex(debounce_s=0.8)
        now = time.time()
        results = [reflex.check("p1", "p1", True, now + i * 0.01) for i in range(5)]
        fired = [r for r in results if r.should_interrupt()]
        self.assertEqual(len(fired), 1)
        self.assertEqual(reflex.fired_count, 1)
        self.assertEqual(reflex.suppressed_count, 4)

    def test_debounce_integration(self):
        async def run():
            h = Harness(resume_window_s=5.0)   # 拉长恢复窗口，避免干扰
            await h.start()
            try:
                await h.say("p1", "带我去打印间")
                await h.wait_for(
                    lambda: h.gateway.arbiter.current is not None,
                    timeout=2.0, label="导航已开始",
                )
                for _ in range(5):
                    await h.say("p1", "等一下")
                await h.settle(0.1)
                self.assertEqual(h.count("interrupt"), 1,
                                 "连说 5 次只应打断 1 次")
            finally:
                await h.stop()

        asyncio.run(run())


class Scenario10AutoResume(unittest.TestCase):
    """打断后 1.5s 无后续输入：自动恢复压栈任务并播提示。"""

    def test_auto_resume(self):
        async def run():
            h = Harness(resume_window_s=0.25)
            await h.start()
            try:
                await h.say("p1", "带我去打印间")
                await h.wait_for(
                    lambda: (h.gateway.arbiter.current or {}).get("skill") == "navigate_to"
                    if isinstance(h.gateway.arbiter.current, dict) else
                    (h.gateway.arbiter.current is not None and
                     h.gateway.arbiter.current.skill == "navigate_to"),
                    label="导航已开始",
                )
                await h.say("p1", "等一下")
                self.assertEqual(h.count("interrupt"), 1)

                # 不提供任何新输入，等自动恢复
                await h.wait_for(lambda: h.count("resume") >= 1, timeout=2.0,
                                 label="自动恢复")
                notices = [d["text"] for d in h.events("notice")]
                self.assertTrue(any("我们继续" in t for t in notices))
                self.assertEqual(len(h.gateway.stack), 0)
            finally:
                await h.stop()

        asyncio.run(run())


class Scenario11TraceReplay(unittest.TestCase):
    """trace replay：同一份交互重放结果一致。"""

    def test_replay(self):
        async def one_run(session_id: str) -> str:
            tmp = tempfile.mkdtemp()
            h = Harness(trace_enabled=True, trace_root=tmp, session_id=session_id)
            await h.start()
            try:
                await h.say("p1", "你好")
                await h.settle(0.4)
                await h.say("p1", "电梯在哪")
                await h.settle(0.4)
            finally:
                await h.stop()
            return h.gateway.trace.path

        async def run():
            a = await one_run("run-a")
            b = await one_run("run-b")

            utts = Tracer.utterances(a)
            self.assertEqual([u["text"] for u in utts], ["你好", "电梯在哪"])

            summary = Tracer.summary(a)
            self.assertGreater(summary["records"], 0)
            self.assertIn("conv.utterance", summary["by_type"])

            cmp = Tracer.compare(a, b)
            self.assertTrue(cmp["match"], "两次相同输入应产生相同的入站序列：%r" % (cmp,))
            return a

        path = asyncio.run(run())
        self.assertTrue(os.path.exists(path))


class Scenario12VersionMismatch(unittest.TestCase):
    """协议版本不匹配：报错并断开，不静默兼容。"""

    def test_envelope_rejects_v2(self):
        from protocol.schema import Envelope, ProtocolError

        bad = {
            "v": 2, "id": "x", "trace_id": "t", "ts": time.time(),
            "type": "conv.utterance", "from": "console", "to": "gateway",
            "payload": {},
        }
        with self.assertRaises(ProtocolError):
            Envelope.from_dict(bad)

    def test_envelope_accepts_v1(self):
        from protocol.schema import Envelope

        ok = {
            "v": 1, "id": "x", "trace_id": "t", "ts": time.time(),
            "type": "conv.utterance", "from": "console", "to": "gateway",
            "payload": {"speaker_id": "p1", "text": "hi"},
        }
        env = Envelope.from_dict(ok)
        self.assertEqual(env.type, "conv.utterance")


if __name__ == "__main__":
    unittest.main()
