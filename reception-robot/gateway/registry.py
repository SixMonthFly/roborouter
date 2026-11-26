"""技能注册表加载与校验。

本模块负责：从 registry.json 读出技能声明，校验字段齐全，提供查询。
本模块不管：技能怎么执行、什么时候执行。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

REGISTRY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "registry.json")

REQUIRED_FIELDS = (
    "name",
    "leaf",
    "description",
    "args",
    "requires",
    "typical_duration_s",
    "max_duration_s",
    "cancel_safe",
    "preempt_to",
    "success_criteria",
)


class RegistryError(Exception):
    """注册表不合法。宁可启动失败，也不要带着坏注册表跑。"""


@dataclass
class SkillSpec:
    name: str
    leaf: str
    description: str
    args: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    requires: Dict[str, Any] = field(default_factory=dict)
    typical_duration_s: float = 5.0
    max_duration_s: float = 30.0
    cancel_safe: bool = True
    preempt_to: str = "NONE"
    success_criteria: str = ""

    @property
    def required_args(self) -> List[str]:
        return [k for k, v in self.args.items() if v.get("required")]

    def validate_args(self, args: Dict[str, Any]) -> Optional[str]:
        """返回错误描述；合法则返回 None。"""
        if not isinstance(args, dict):
            return "args 必须是对象"
        for key in self.required_args:
            if key not in args or args[key] in (None, ""):
                return "缺少必填参数 %r" % (key,)
        for key, value in args.items():
            spec = self.args.get(key)
            if spec is None:
                return "未知参数 %r" % (key,)  # 宁严勿松：拼错的参数名要当场炸
            kind = spec.get("type")
            if kind == "string" and not isinstance(value, str):
                return "参数 %r 应为字符串" % (key,)
            if kind == "number" and not isinstance(value, (int, float)):
                return "参数 %r 应为数字" % (key,)
            if kind == "enum" and value not in spec.get("values", []):
                return "参数 %r 取值非法：%r" % (key, value)
        return None


class Registry:
    def __init__(self, skills: Dict[str, SkillSpec]):
        self._skills = skills

    def get(self, name: str) -> Optional[SkillSpec]:
        return self._skills.get(name)

    def require(self, name: str) -> SkillSpec:
        spec = self._skills.get(name)
        if spec is None:
            raise RegistryError("未注册的技能：%r" % (name,))
        return spec

    def names(self) -> List[str]:
        return sorted(self._skills)

    def all(self) -> List[SkillSpec]:
        return list(self._skills.values())

    def handles(self, leaf: str) -> List[SkillSpec]:
        return [s for s in self._skills.values() if s.leaf == leaf]


def load_registry(path: Optional[str] = None) -> Registry:
    path = path or REGISTRY_PATH
    with open(path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)

    entries = raw.get("skills")
    if not isinstance(entries, list) or not entries:
        raise RegistryError("registry.json 缺少 skills 列表")

    skills: Dict[str, SkillSpec] = {}
    for entry in entries:
        missing = [f for f in REQUIRED_FIELDS if f not in entry]
        if missing:
            raise RegistryError(
                "技能 %r 缺少字段：%s" % (entry.get("name", "<unnamed>"), missing)
            )
        spec = SkillSpec(
            name=entry["name"],
            leaf=entry["leaf"],
            description=entry["description"],
            args=entry.get("args") or {},
            requires=entry.get("requires") or {},
            typical_duration_s=float(entry["typical_duration_s"]),
            max_duration_s=float(entry["max_duration_s"]),
            cancel_safe=bool(entry["cancel_safe"]),
            preempt_to=str(entry["preempt_to"]),
            success_criteria=str(entry["success_criteria"]),
        )
        if spec.name in skills:
            raise RegistryError("技能重名：%r" % (spec.name,))
        skills[spec.name] = spec

    return Registry(skills)
