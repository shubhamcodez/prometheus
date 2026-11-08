"""Grok realtime voice session phase machine (shared labels with the frontend)."""
from __future__ import annotations

from enum import StrEnum

from agents.lifecycles._base import parse_state, transition


class VoicePhase(StrEnum):
    IDLE = ""
    CONNECTING = "connecting"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"


_TRANSITIONS: dict[VoicePhase, frozenset[VoicePhase]] = {
    VoicePhase.IDLE: frozenset({VoicePhase.CONNECTING}),
    VoicePhase.CONNECTING: frozenset(
        {VoicePhase.LISTENING, VoicePhase.THINKING, VoicePhase.IDLE}
    ),
    VoicePhase.LISTENING: frozenset(
        {VoicePhase.THINKING, VoicePhase.SPEAKING, VoicePhase.IDLE}
    ),
    VoicePhase.THINKING: frozenset(
        {VoicePhase.SPEAKING, VoicePhase.LISTENING, VoicePhase.IDLE}
    ),
    VoicePhase.SPEAKING: frozenset(
        {VoicePhase.LISTENING, VoicePhase.THINKING, VoicePhase.IDLE}
    ),
}

VOICE_PHASE_LABELS = {
    VoicePhase.CONNECTING: "Connecting…",
    VoicePhase.LISTENING: "Listening…",
    VoicePhase.THINKING: "Thinking…",
    VoicePhase.SPEAKING: "Speaking…",
}


def parse_voice_phase(raw: object, *, default: VoicePhase = VoicePhase.IDLE) -> VoicePhase:
    text = str(raw or "").strip().lower()
    if not text:
        return VoicePhase.IDLE
    return parse_state(VoicePhase, text, default=default)


def set_voice_phase(current: object, next_phase: object, *, strict: bool = False) -> VoicePhase:
    cur = parse_voice_phase(current)
    nxt = parse_voice_phase(next_phase, default=cur)
    return transition(cur, nxt, _TRANSITIONS, strict=strict)


def voice_is_live(phase: object) -> bool:
    return parse_voice_phase(phase) in {
        VoicePhase.CONNECTING,
        VoicePhase.LISTENING,
        VoicePhase.THINKING,
        VoicePhase.SPEAKING,
    }
