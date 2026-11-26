"""五个 mock 叶子。

本模块负责：每个叶子"干活"的部分用什么假数据代替。
本模块不管：状态机与取消（都在 base.Leaf 里，五个叶子共用）。

接真实现时，只需要覆写 duration_for / detail_for / 结果生成，
状态机、进度回报、取消语义一行都不用改。
"""

from __future__ import annotations

from typing import Dict

from .base import Leaf

LANDMARK_NAMES = {
    "three_monitor_desk": "有三个屏幕的工位",
    "print_room": "3D 打印间",
    "elevator": "电梯厅",
    "sunset_window": "最适合看日落的窗边",
    "lobby": "一楼接待大厅",
}


class DialogueLeaf(Leaf):
    name = "dialogue"
    service_id = "leaf:dialogue"

    def handles_speak(self) -> bool:
        return True


class NavigationLeaf(Leaf):
    name = "navigation"
    service_id = "leaf:navigation"

    def duration_for(self, skill: str, args: Dict) -> float:
        # resume_from 有值时，说明是恢复：只走剩下的路程
        remaining = 1.0 - float(args.get("resume_from", 0.0) or 0.0)
        return 45.0 * max(0.05, remaining) * max(self.time_scale, 0.01)

    def detail_for(self, skill: str, args: Dict) -> str:
        landmark = args.get("landmark", "?")
        return "前往 %s" % LANDMARK_NAMES.get(landmark, landmark)


class PerceptionLeaf(Leaf):
    name = "perception"
    service_id = "leaf:perception"

    def detail_for(self, skill: str, args: Dict) -> str:
        return "解析视野内三维方位关系"


class MotionLeaf(Leaf):
    name = "motion"
    service_id = "leaf:motion"

    def detail_for(self, skill: str, args: Dict) -> str:
        return "姿态：%s" % (args.get("type", "?"))


class ManipulationLeaf(Leaf):
    name = "manipulation"
    service_id = "leaf:manipulation"

    def detail_for(self, skill: str, args: Dict) -> str:
        action = args.get("action", "?")
        return "桌面操作：%s（接触中不可硬停）" % action


LEAVES = {
    "dialogue": DialogueLeaf,
    "navigation": NavigationLeaf,
    "perception": PerceptionLeaf,
    "motion": MotionLeaf,
    "manipulation": ManipulationLeaf,
}
