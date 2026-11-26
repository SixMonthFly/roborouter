"""心跳监控与降级策略。

本模块负责：谁掉线了、掉线之后该说什么、该拒绝哪些技能。
本模块不管：怎么修（那是人的事）。

降级必须只影响相关技能，绝不能中断网关主循环。所以这里的每个方法
都只返回"该怎么办"，由 core 去执行，不自己抛异常。
"""

from __future__ import annotations

from typing import Dict, List, Optional

TIMEOUT_S = 2.0

# 掉线后的兜底话术（dialogue 掉线时由网关直接播这几句）
SCRIPTS = {
    "offline_reply": "我这边脑子有点转不过来，稍等一下。",
    "not_found": "我找不到路了。",
    "cannot_carry": "我现在端不了东西。",
    "handoff": "这个我不太清楚，可以问一下前台老师。",
    "soft_stop": "稍等一下，我先把东西放下。",
    "resume": "刚才有听到什么吗？我们继续。",
    "battery_low": "我快没电了，需要先充一会儿。",
}

# 掉线叶子 -> 必须禁止的技能
BLOCKED_SKILLS = {
    "navigation": {"navigate_to"},
    "perception": {"vqa_query"},
    "motion": {"gesture"},
    "manipulation": {"desk_grasp"},
    "dialogue": {"speak"},
}


class Degrade:
    def __init__(self, timeout_s: float = TIMEOUT_S,
                 services: Optional[List[str]] = None):
        self.timeout_s = timeout_s
        self.monitored = set(services or [])
        self._last_beat: Dict[str, float] = {}

    def register(self, service_id: str, now: float) -> None:
        self.monitored.add(service_id)
        self._last_beat[service_id] = now

    def beat(self, service_id: str, now: float) -> None:
        self.monitored.add(service_id)
        self._last_beat[service_id] = now

    def is_online(self, service_id: str, now: float) -> bool:
        if service_id not in self.monitored:
            return False
        last = self._last_beat.get(service_id)
        if last is None:
            return False
        return (now - last) <= self.timeout_s

    def offline_services(self, now: float) -> List[str]:
        return sorted(s for s in self.monitored if not self.is_online(s, now))

    def online_map(self, now: float) -> Dict[str, bool]:
        return {s: self.is_online(s, now) for s in sorted(self.monitored)}

    def blocked_skills(self, now: float) -> set:
        blocked = set()
        for service in self.offline_services(now):
            blocked |= BLOCKED_SKILLS.get(service.split(":", 1)[-1], set())
        return blocked

    @staticmethod
    def script(key: str) -> str:
        return SCRIPTS.get(key, "")
