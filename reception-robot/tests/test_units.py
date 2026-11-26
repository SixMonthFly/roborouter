"""单元测试：发言权、任务栈、仲裁器、注册表。

这些是纯逻辑，不碰网络也不碰叶子，跑得快且完全确定。
"""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gateway.arbiter import Arbiter, IDLE, LOCOMOTION, MANIPULATION   # noqa: E402
from gateway.floor import (                                          # noqa: E402
    Floor, POLICY_ATTENTION, POLICY_ROUND_ROBIN, HOLDING, WANTING, LISTENING,
)
from gateway.registry import load_registry, RegistryError             # noqa: E402
from gateway.taskstack import TaskStack                               # noqa: E402


class RegistryTest(unittest.TestCase):
    def test_six_skills_loaded(self):
        reg = load_registry()
        self.assertEqual(
            reg.names(),
            sorted(["speak", "navigate_to", "gesture", "vqa_query", "desk_grasp", "handoff"]),
        )

    def test_required_args_enforced(self):
        reg = load_registry()
        nav = reg.require("navigate_to")
        self.assertIsNotNone(nav.validate_args({}))
        self.assertIsNone(nav.validate_args({"landmark": "print_room"}))

    def test_unknown_arg_rejected(self):
        reg = load_registry()
        nav = reg.require("navigate_to")
        self.assertIsNotNone(nav.validate_args({"landmark": "x", "speed": 3}))

    def test_enum_checked(self):
        reg = load_registry()
        g = reg.require("gesture")
        self.assertIsNotNone(g.validate_args({"type": "WAVE"}))
        self.assertIsNone(g.validate_args({"type": "GREET"}))

    def test_grasp_is_not_cancel_safe(self):
        reg = load_registry()
        self.assertFalse(reg.require("desk_grasp").cancel_safe)
        self.assertTrue(reg.require("navigate_to").cancel_safe)


class FloorTest(unittest.TestCase):
    def _floor(self, policy, facing):
        people = {pid: {"facing_robot": f} for pid, f in facing.items()}
        return Floor(policy=policy, people_provider=lambda: people), people

    def test_attention_first_prefers_facing(self):
        floor, _ = self._floor(POLICY_ATTENTION, {"p1": False, "p2": True})
        floor.utterance("p1", "带我去电梯", 1.0)
        # p1 先到，但没人正对，先拿到
        self.assertEqual(floor.holder_addressee(), "p1")

    def test_attention_first_picks_facing_when_both_waiting(self):
        facing = {"p1": {"facing_robot": False}, "p2": {"facing_robot": True}}
        floor = Floor(policy=POLICY_ATTENTION, people_provider=lambda: facing)
        floor.ensure("p1", 1.0)
        floor.ensure("p2", 1.0)
        # 手动把两人置为 WANTING，不触发晋升
        floor._convs["c1"].state = WANTING
        floor._convs["c2"].state = WANTING
        chosen = floor.promote(2.0)
        self.assertEqual(chosen, "c2", "正对机器人的应优先")

    def test_round_robin_follows_arrival(self):
        facing = {"p1": {"facing_robot": False}, "p2": {"facing_robot": True}}
        floor = Floor(policy=POLICY_ROUND_ROBIN, people_provider=lambda: facing)
        floor.ensure("p1", 1.0)
        floor.ensure("p2", 1.0)
        floor._convs["c1"].queue_seq = 1
        floor._convs["c2"].queue_seq = 2
        floor._convs["c1"].state = WANTING
        floor._convs["c2"].state = WANTING
        self.assertEqual(floor.promote(2.0), "c1", "先到的先得，不看朝向")

    def test_only_one_holder(self):
        floor, _ = self._floor(POLICY_ATTENTION, {"p1": True, "p2": True})
        floor.utterance("p1", "a", 1.0)
        floor.utterance("p2", "b", 1.1)
        holding = [c for c in floor.all_conversations() if c.state == HOLDING]
        self.assertEqual(len(holding), 1)

    def test_release_promotes_next(self):
        floor, _ = self._floor(POLICY_ATTENTION, {"p1": True, "p2": True})
        c1 = floor.utterance("p1", "a", 1.0)
        floor.utterance("p2", "b", 1.1)
        nxt = floor.release(c1.conv_id, 1.2)
        self.assertEqual(nxt, "c2")

    def test_max_conversations(self):
        floor = Floor(policy=POLICY_ATTENTION, max_conversations=2)
        floor.utterance("p1", "a", 1.0)
        floor.utterance("p2", "b", 1.0)
        floor.utterance("p3", "c", 1.0)
        self.assertLessEqual(len(floor.all_conversations()), 2)

    def test_drop_clears_holder(self):
        floor, _ = self._floor(POLICY_ATTENTION, {"p1": True})
        floor.utterance("p1", "a", 1.0)
        floor.drop("p1")
        self.assertIsNone(floor.holder())
        self.assertEqual(floor.all_conversations(), [])


class TaskStackTest(unittest.TestCase):
    def test_push_pop(self):
        s = TaskStack(max_depth=3)
        s.push({"skill": "navigate_to", "progress_at_abort": 0.4})
        s.push({"skill": "speak"})
        self.assertEqual(len(s), 2)
        self.assertEqual(s.pop()["skill"], "speak")
        self.assertEqual(s.pop()["skill"], "navigate_to")
        self.assertIsNone(s.pop())

    def test_overflow_drops_oldest(self):
        s = TaskStack(max_depth=2)
        s.push({"skill": "a"})
        s.push({"skill": "b"})
        dropped = s.push({"skill": "c"})
        self.assertEqual(dropped["skill"], "a")
        self.assertEqual([f["skill"] for f in s.frames()], ["b", "c"])

    def test_snapshot_resumable(self):
        s = TaskStack()
        s.push({"skill": "navigate_to", "progress_at_abort": 0.3, "resume_from": 0.3})
        snap = s.snapshot()
        self.assertTrue(snap[0]["resumable"])
        self.assertAlmostEqual(snap[0]["progress"], 0.3)


class ArbiterTest(unittest.TestCase):
    def setUp(self):
        self.reg = load_registry()
        self.arb = Arbiter(self.reg, battery_provider=lambda: 80.0)

    def test_rejects_unknown_skill(self):
        call, err = self.arb.submit("fly", {}, "c1", "p1", 0.0)
        self.assertIsNone(call)
        self.assertIn("未注册", err)

    def test_rejects_bad_args(self):
        call, err = self.arb.submit("navigate_to", {}, "c1", "p1", 0.0)
        self.assertIsNone(call)
        self.assertIsNotNone(err)

    def test_respects_battery(self):
        arb = Arbiter(self.reg, battery_provider=lambda: 10.0)
        call, err = arb.submit("desk_grasp", {"action": "deliver_water"}, "c1", "p1", 0.0)
        self.assertIsNone(call)
        self.assertIn("电量", err)

    def test_one_running_at_a_time(self):
        self.arb.submit("navigate_to", {"landmark": "elevator"}, "c1", "p1", 0.0)
        self.arb.submit("gesture", {"type": "GREET"}, "c1", "p1", 0.0)
        first = self.arb.next_to_start(0.1)
        second = self.arb.next_to_start(0.1)
        self.assertIsNotNone(first)
        self.assertIsNone(second, "身体只能有一个代言人")

    def test_body_mode_goes_through_idle(self):
        self.arb.submit("navigate_to", {"landmark": "elevator"}, "c1", "p1", 0.0)
        self.arb.next_to_start(0.1)
        self.assertEqual(self.arb.body_mode, LOCOMOTION)
        self.arb.on_feedback(self.arb.current.call_id, "completed", 1.0, "", 0.2)
        self.assertEqual(self.arb.body_mode, IDLE)

    def test_completion_frees_body_and_starts_next(self):
        self.arb.submit("navigate_to", {"landmark": "elevator"}, "c1", "p1", 0.0)
        self.arb.submit("gesture", {"type": "GREET"}, "c1", "p1", 0.0)
        first = self.arb.next_to_start(0.1)
        self.arb.on_feedback(first.call_id, "completed", 1.0, "", 0.2)
        nxt = self.arb.next_to_start(0.2)
        self.assertEqual(nxt.skill, "gesture")
        self.assertEqual(self.arb.body_mode, IDLE)

    def test_manipulation_transition_relays_through_idle(self):
        self.arb.submit("navigate_to", {"landmark": "elevator"}, "c1", "p1", 0.0)
        self.arb.next_to_start(0.1)
        self.arb.on_feedback(self.arb.current.call_id, "completed", 1.0, "", 0.2)
        self.arb.submit("desk_grasp", {"action": "deliver_water"}, "c1", "p1", 0.3)
        self.arb.next_to_start(0.3)
        self.assertEqual(self.arb.body_mode, MANIPULATION)


if __name__ == "__main__":
    unittest.main()
