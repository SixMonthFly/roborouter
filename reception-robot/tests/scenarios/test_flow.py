"""验收场景 1–5：正常链路、多人、打断、非打断插话、软停。

对应任务书第 11 节。
"""

from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from protocol import schema                     # noqa: E402
from tests.harness import Harness               # noqa: E402


class Scenario01FullChain(unittest.TestCase):
    """单人完整链路：问候 → 问答 → 带路 → 到达。"""

    def test_full_chain(self):
        async def run():
            h = Harness()
            await h.start()
            try:
                await h.say("p1", "你好")
                await h.wait_for(lambda: h.count("skill_completed") >= 2,
                                 label="问候链路完成")
                await h.say("p1", "电梯在哪")
                await h.wait_for(lambda: h.count("skill_completed") >= 4,
                                 label="问答链路完成")
                await h.say("p1", "带我去打印间")
                await h.wait_for(
                    lambda: any(d.get("skill") == "navigate_to"
                                for d in h.events("skill_completed")),
                    label="带路完成",
                )
                completed = [d["skill"] for d in h.events("skill_completed")]
                self.assertIn("gesture", completed)
                self.assertIn("speak", completed)
                self.assertIn("navigate_to", completed)
            finally:
                await h.stop()

        asyncio.run(run())


class Scenario02MultiPerson(unittest.TestCase):
    """三人同时发问：发言权按策略分配，连跑 10 次 ≥ 8 次不错乱。"""

    def test_no_tangling(self):
        async def once():
            h = Harness()
            await h.start()
            try:
                for speaker in ("p1", "p2", "p3"):
                    await h.say(speaker, "带我去电梯")
                await h.settle(0.15)
                # 同一时刻最多一个 HOLDING
                convs = h.gateway.floor.all_conversations()
                holding = [c for c in convs if c.state == "HOLDING"]
                if len(holding) > 1:
                    return False
                # 同一时刻最多一个技能在跑
                if h.gateway.arbiter.current is not None and len(h.gateway.arbiter.queue) > 8:
                    return False
                return True
            finally:
                await h.stop()

        async def run():
            results = []
            for _ in range(10):
                results.append(await once())
            return sum(1 for r in results if r)

        ok = asyncio.run(run())
        self.assertGreaterEqual(ok, 8, "10 次里有 %d 次发言权分配正常" % ok)


class Scenario03InterruptResume(unittest.TestCase):
    """带路途中，当前 addressee 说"等一下"。"""

    def test_interrupt_and_resume(self):
        async def run():
            h = Harness()
            await h.start()
            try:
                await h.say("p1", "带我去打印间")
                await h.wait_for(
                    lambda: h.gateway.arbiter.current
                    and h.gateway.arbiter.current.skill == "navigate_to",
                    label="导航已开始",
                )
                call = h.gateway.arbiter.current
                call_id = call.call_id

                await h.say("p1", "等一下")

                cancels = [d for d in h.events("interrupt")]
                self.assertEqual(len(cancels), 1)
                self.assertEqual(cancels[0]["call_id"], call_id)
                self.assertEqual(cancels[0]["mode"], "hard")

                # 线上只能有一条取消，且只发给该技能的叶子——广播会给所有叶子
                # 各发一条，日志会误导，也浪费。
                wire = h.wire("skill.cancel", reason="user_interrupt")
                self.assertEqual(len(wire), 1, "一次打断应只在线上发一条 skill.cancel")
                self.assertEqual(wire[0][0], "leaf:navigation")

                # 任务已压栈
                self.assertEqual(len(h.gateway.stack), 1)
                frame = h.gateway.stack.peek()
                self.assertEqual(frame["skill"], "navigate_to")

                # 恢复
                await h.wait_for(lambda: h.count("resume") >= 1, timeout=2.0,
                                 label="恢复发生")
                await h.wait_for(
                    lambda: any(d.get("skill") == "navigate_to"
                                for d in h.events("skill_completed")),
                    timeout=3.0, label="恢复后导航完成",
                )
                self.assertEqual(len(h.gateway.stack), 0)
            finally:
                await h.stop()

        asyncio.run(run())


class Scenario04NonAddresseeInterrupt(unittest.TestCase):
    """带路途中，非 addressee 插话，不产生任何 cancel。"""

    def test_bystander_does_not_interrupt(self):
        async def run():
            h = Harness()
            await h.start()
            try:
                await h.say("p1", "带我去打印间")
                await h.wait_for(
                    lambda: h.gateway.arbiter.current
                    and h.gateway.arbiter.current.skill == "navigate_to",
                    label="导航已开始",
                )
                calls_before = len(h.gateway.arbiter.queue)
                running_before = h.gateway.arbiter.current.call_id

                await h.say("p2", "等一下")

                self.assertEqual(h.count("interrupt"), 0, "非 addressee 不应打断")
                self.assertEqual(h.count("interrupt_denied"), 1)
                self.assertIsNotNone(h.gateway.arbiter.current)
                self.assertEqual(h.gateway.arbiter.current.call_id, running_before)
                # 只进队列，不动身体
                self.assertGreaterEqual(len(h.gateway.arbiter.queue), calls_before)
            finally:
                await h.stop()

        asyncio.run(run())


class Scenario05SoftStop(unittest.TestCase):
    """desk_grasp 执行中被取消：不硬停，走完安全中止态。"""

    def test_soft_stop(self):
        async def run():
            h = Harness()
            await h.start()
            try:
                await h.say("p1", "帮我拿杯水")
                await h.wait_for(
                    lambda: h.gateway.arbiter.current
                    and h.gateway.arbiter.current.skill == "desk_grasp",
                    timeout=2.0, label="抓取已开始",
                )
                call_id = h.gateway.arbiter.current.call_id

                await h.say("p1", "等一下")

                events = h.events("interrupt")
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0]["mode"], "soft", "接触中不能硬停")

                # 软停话术已播
                notices = [d["text"] for d in h.events("notice")]
                self.assertTrue(any("放下" in t for t in notices))

                # 叶子完成了安全中止态
                await h.wait_for(
                    lambda: any(
                        d.get("skill") == "desk_grasp" and d.get("state") == "aborted"
                        for d in h.events("skill_terminal")
                    ),
                    timeout=3.0, label="SAFE_RETRACT 完成",
                )
                term = [d for d in h.events("skill_terminal") if d["skill"] == "desk_grasp"]
                self.assertIn("SAFE_RETRACT", term[0]["detail"])
                self.assertEqual(call_id, h.events("interrupt")[0]["call_id"])
            finally:
                await h.stop()

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
