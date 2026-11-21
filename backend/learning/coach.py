"""Coach assistance session — hint ladder only after enrollment (§15.5)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Optional

from learning.consent import ConsentStore
from learning.gates import LearningDenied, require_mode
from learning.modes import AssistanceMode, coach_hint_ladder, next_coach_level


@dataclass
class CoachSession:
    owner_id: str
    scope_id: str
    skill_target: str
    level: str = "question"
    paused: bool = False
    urgency: str = "normal"
    hints_given: list[str] = field(default_factory=list)
    solution_revealed: bool = False

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class CoachService:
    """Minimal Coach surface: escalate hints; never force quiz; bypass on urgency."""

    def __init__(self, consents: Optional[ConsentStore] = None):
        self.consents = consents or ConsentStore()

    def start(
        self,
        *,
        owner_id: str,
        scope_id: str,
        skill_target: str,
        urgency: str = "normal",
    ) -> CoachSession:
        enrolled = self.consents.get_active(owner_id, scope_id) is not None
        decision = require_mode(
            AssistanceMode.COACH,
            allowed={AssistanceMode.COACH},
            enrolled=enrolled,
        )
        if not decision.allowed:
            raise LearningDenied(decision.reason, code=decision.code)
        session = CoachSession(
            owner_id=owner_id,
            scope_id=scope_id,
            skill_target=skill_target,
            urgency=urgency,
        )
        if urgency in ("critical", "high", "time_critical"):
            session.paused = True
        return session

    def request_hint(self, session: CoachSession) -> dict[str, Any]:
        if session.paused:
            return {
                "ok": True,
                "bypassed": True,
                "reason": "Coach paused for urgency — complete the task without tutoring.",
                "level": session.level,
                "ladder": list(coach_hint_ladder()),
            }
        level = session.level
        session.hints_given.append(level)
        if level == "full_solution":
            session.solution_revealed = True
        nxt = next_coach_level(level)
        session.level = nxt
        return {
            "ok": True,
            "bypassed": False,
            "level": level,
            "next_level": nxt,
            "solution_revealed": session.solution_revealed,
            "assistance": level if level != "question" else "none",
            "ladder": list(coach_hint_ladder()),
        }

    def show_solution(self, session: CoachSession) -> dict[str, Any]:
        session.level = "full_solution"
        session.solution_revealed = True
        session.hints_given.append("full_solution")
        return {
            "ok": True,
            "level": "full_solution",
            "solution_revealed": True,
            "assistance": "full_solution",
        }

    def bypass(self, session: CoachSession) -> dict[str, Any]:
        session.paused = True
        return {
            "ok": True,
            "bypassed": True,
            "penalty": False,
            "reason": "User bypassed Coach without penalty.",
        }
