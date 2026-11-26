"""发言权（Floor）仲裁。

本模块负责：谁在说话、谁想说话、谁被打断；多人并发时决定下一个发言者。
本模块不管：身体怎么动（那是 arbiter 的事）、说什么话（那是 dialogue 叶子的事）。

借用 CSCW 的 floor 概念：对话是复数，但嘴只有一张。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

LISTENING = "LISTENING"
WANTING = "WANTING"
HOLDING = "HOLDING"

POLICY_ATTENTION = "attention_first"
POLICY_ROUND_ROBIN = "round_robin"
VALID_POLICIES = (POLICY_ATTENTION, POLICY_ROUND_ROBIN)


@dataclass
class Conversation:
    conv_id: str
    addressee: str
    state: str = LISTENING
    wants_since: float = 0.0
    last_addressed_at: float = 0.0
    queue_seq: int = 0          # 进 WANTING 的全局序号，round_robin 用
    history: List[Dict] = field(default_factory=list)

    def as_dict(self) -> Dict:
        return {
            "conv_id": self.conv_id,
            "addressee": self.addressee,
            "state": self.state,
            "last_addressed_at": self.last_addressed_at,
        }


class Floor:
    """发言权仲裁器。

    people_provider: 返回 {person_id: {"facing_robot": bool, ...}} 的回调，
                     由网关提供场景黑板里的当前快照。
    """

    def __init__(self, policy: str = POLICY_ATTENTION,
                 people_provider: Optional[Callable[[], Dict[str, Dict]]] = None,
                 max_conversations: int = 3):
        if policy not in VALID_POLICIES:
            raise ValueError("未知发言权策略：%r" % (policy,))
        self.policy = policy
        self._people_provider = people_provider or (lambda: {})
        self.max_conversations = max_conversations
        self._convs: Dict[str, Conversation] = {}
        self._by_speaker: Dict[str, str] = {}
        self._holder: Optional[str] = None
        self._seq = 0

    # ---- 查询 ----------------------------------------------------------

    def holder(self) -> Optional[str]:
        return self._holder

    def holder_addressee(self) -> Optional[str]:
        conv = self._convs.get(self._holder) if self._holder else None
        return conv.addressee if conv else None

    def conversation(self, conv_id: str) -> Optional[Conversation]:
        return self._convs.get(conv_id)

    def conversation_of(self, speaker_id: str) -> Optional[Conversation]:
        cid = self._by_speaker.get(speaker_id)
        return self._convs.get(cid) if cid else None

    def all_conversations(self) -> List[Conversation]:
        return list(self._convs.values())

    def snapshot(self) -> Dict[str, Dict]:
        return {c.conv_id: c.as_dict() for c in self._convs.values()}

    # ---- 变更 ----------------------------------------------------------

    def ensure(self, speaker_id: str, now: float) -> Conversation:
        """每个访客一份独立会话。超过上限则复用最早创建的那份。"""
        cid = self._by_speaker.get(speaker_id)
        if cid and cid in self._convs:
            return self._convs[cid]

        if len(self._convs) >= self.max_conversations:
            # 人数上限：最早创建的会话被复用（真实系统里应进入"排队"话术）
            oldest = min(self._convs.values(), key=lambda c: c.queue_seq)
            self._convs.pop(oldest.conv_id, None)
            self._by_speaker.pop(oldest.addressee, None)

        cid = "c%d" % (len(self._convs) + 1)
        conv = Conversation(conv_id=cid, addressee=speaker_id)
        self._convs[cid] = conv
        self._by_speaker[speaker_id] = cid
        return conv

    def utterance(self, speaker_id: str, text: str, now: float) -> Conversation:
        """有人开口。更新状态并在无人持有时立刻晋升。"""
        conv = self.ensure(speaker_id, now)
        conv.history.append({"t": now, "text": text})

        if conv.state != HOLDING:
            self._seq += 1
            conv.queue_seq = self._seq
            conv.state = WANTING
            conv.wants_since = now

        if self._holder is None:
            self.promote(now)
        return conv

    def promote(self, now: float) -> Optional[str]:
        """在 WANTING 里挑一个晋升为 HOLDING。无人可晋升则返回 None。"""
        candidates = [c for c in self._convs.values() if c.state == WANTING]
        if not candidates:
            return None

        if self.policy == POLICY_ATTENTION:
            chosen = self._pick_attention_first(candidates)
        else:
            chosen = self._pick_round_robin(candidates)

        for conv in self._convs.values():
            if conv.state == HOLDING:
                conv.state = LISTENING
        chosen.state = HOLDING
        self._holder = chosen.conv_id
        return chosen.conv_id

    def release(self, conv_id: str, now: float) -> Optional[str]:
        """释放发言权，并把下一个等待者提上来。"""
        conv = self._convs.get(conv_id)
        if conv is not None and conv.state == HOLDING:
            conv.state = LISTENING
        if self._holder == conv_id:
            self._holder = None
        return self.promote(now)

    def mark_addressed(self, conv_id: str, now: float) -> None:
        conv = self._convs.get(conv_id)
        if conv is not None:
            conv.last_addressed_at = now

    def drop(self, speaker_id: str) -> None:
        """访客离开。会话连同状态一起清掉，否则会对着空气说话。"""
        cid = self._by_speaker.pop(speaker_id, None)
        if cid:
            if self._holder == cid:
                self._holder = None
            self._convs.pop(cid, None)

    # ---- 两种策略 ------------------------------------------------------

    def _pick_attention_first(self, candidates: List[Conversation]) -> Conversation:
        people = self._people_provider() or {}

        def facing(conv: Conversation) -> bool:
            info = people.get(conv.addressee) or {}
            return bool(info.get("facing_robot"))

        facing_pool = [c for c in candidates if facing(c)]
        pool = facing_pool or candidates
        pool = self._starvation_guard(pool)
        # 正对者优先；同为正对时，最久没被回应的人优先（避免有人被一直跳过）
        return min(pool, key=self._attention_key)

    def _starvation_guard(self, pool: List[Conversation]) -> List[Conversation]:
        """防饿死：有人一直被跳过该怎么办。

        TODO(human): 实现这个公平性保护。

        现在直接返回 pool 原样，等于没有保护。问题出在
        attention_first 上：如果 p2 一直正对机器人、p1 一直侧着身子，
        p1 可以等很久都轮不到——在大厅里就是"我举了半天手它不理我"。

        返回的应当是一个候选子集，随后由 _attention_key 在里面挑最快被
        回应的那个（last_addressed_at 最小）。也就是说：这里负责"谁有资格
        插队"，_attention_key 负责"插队者之间怎么排"。

        可以参考的线索：
        - self._attention_key(conv) 能拿到 (last_addressed_at, wants_since)
        - conv.wants_since 是这个人开始想说话的绝对时间
        - conv.queue_seq 是进队序号，round_robin 用它
        - self.policy 说明当前策略，别把 round_robin 也改了

        要权衡的两件事：等太久的人必须能插队（否则体验崩），但插队不能
        太频繁（否则正对的人一直被打断，注意力机制形同虚设）。
        """
        return pool

    def _attention_key(self, conv: Conversation):
        return (conv.last_addressed_at, conv.wants_since)

    def _pick_round_robin(self, candidates: List[Conversation]) -> Conversation:
        return min(candidates, key=lambda c: c.queue_seq)
