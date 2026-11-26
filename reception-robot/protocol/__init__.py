"""协议包：七类消息的唯一权威定义。"""

from .schema import (  # noqa: F401
    VERSION,
    ProtocolError,
    Envelope,
    MSG_CONV_UTTERANCE,
    MSG_CONV_SPEAK,
    MSG_SKILL_CALL,
    MSG_SKILL_FEEDBACK,
    MSG_SKILL_CANCEL,
    MSG_SCENE_UPDATE,
    MSG_HEALTH,
    VALID_TYPES,
    SKILL_STATES,
    CANCEL_REASONS,
    conv_utterance,
    conv_speak,
    skill_call,
    skill_feedback,
    skill_cancel,
    scene_update,
    health,
)
