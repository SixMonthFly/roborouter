"""验收场景 6–8：叶子掉线后的降级行为。

对应任务书第 11 节与 6.6 节的降级表。
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from tests.harness import Harness   # noqa: E402


class Scenario06DialogueOffline(unittest.TestCase):
    """杀掉 dialogue 叶子：网关切脚本话术，主循环无中断。"""

    def test_scripted_fallback(self):
        async def run():
            h = Harness()
            await h.start()
            try:
                h.kill("dialogue")
                await h.settle(0.6)     # 等心跳超时

                self.assertFalse(
                    h.gateway.degrade.is_online("leaf:dialogue", time.time())
                )

                await h.say("p1", "你好")
                await h.settle(0.3)

                self.assertGreaterEqual(h.count("self_speak"), 1,
                                        "dialogue 掉线后应由网关亲口念预置话术")
                # 主循环还活着：仍能继续处理新一轮
                await h.say("p1", "电梯在哪")
                await h.settle(0.3)
                self.assertEqual(h.count("handler_error"), 0, "降级不应产生异常")
            finally:
                await h.stop()

        asyncio.run(run())


class Scenario07NavigationOffline(unittest.TestCase):
    """杀掉 navigation 叶子：导航技能立即失败，播"找不到路"。"""

    def test_navigation_blocked(self):
        async def run():
            h = Harness()
            await h.start()
            try:
                h.kill("navigation")
                await h.settle(0.6)

                await h.say("p1", "带我去打印间")
                await h.settle(0.3)

                blocked = h.events("skill_blocked")
                self.assertEqual(len(blocked), 1)
                self.assertEqual(blocked[0]["skill"], "navigate_to")

                notices = [d["text"] for d in h.events("notice")]
                self.assertTrue(any("找不到路" in t for t in notices))

                # 没有任何 navigate_to 被执行
                completed = [d["skill"] for d in h.events("skill_completed")]
                self.assertNotIn("navigate_to", completed)
                self.assertEqual(h.count("handler_error"), 0)
            finally:
                await h.stop()

        asyncio.run(run())


class Scenario08HeartbeatTimeout(unittest.TestCase):
    """心跳丢失超时：判定离线并反映到广播里。"""

    def test_heartbeat_timeout(self):
        async def run():
            h = Harness()
            await h.start()
            try:
                self.assertTrue(
                    h.gateway.degrade.is_online("leaf:motion", time.time())
                )
                h.kill("motion")
                await h.settle(0.6)

                offline = h.gateway.degrade.offline_services(time.time())
                self.assertIn("leaf:motion", offline)

                h.gateway.broadcast_scene()
                scenes = [e for e in h.console if e.type == "scene.update"]
                self.assertTrue(scenes)
                leaves = scenes[-1].payload["leaves"]
                self.assertFalse(leaves["leaf:motion"])
                self.assertTrue(leaves["leaf:navigation"])
            finally:
                await h.stop()

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
