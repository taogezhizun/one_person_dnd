from __future__ import annotations

from dataclasses import dataclass

from one_person_dnd.adjudication import (
    AdjudicationStoreBusy,
    AdjudicationStoreCorrupt,
    AttemptConflict,
    InvalidAdjudicationInput,
)
from one_person_dnd.web.localization import Localizer, locale_for
from one_person_dnd.agents.reviewed_turn import ReviewedTurnError


TURN_DOMAIN_ERRORS = (
    ReviewedTurnError,
    InvalidAdjudicationInput,
    AttemptConflict,
    AdjudicationStoreBusy,
    AdjudicationStoreCorrupt,
)


@dataclass(frozen=True)
class PublicTurnError:
    status_code: int
    message: str
    retry_after: str | None = None


def public_turn_error(exc: Exception, *, ui: Localizer | None = None) -> PublicTurnError:
    """Map internal adjudication failures to stable, non-sensitive UI messages."""
    translate = ui or locale_for()
    if isinstance(exc, ReviewedTurnError):
        source_code = "stale" if exc.code == "state_changed" else exc.code
        code = source_code if source_code in {"stale", "needs_context", "review_failed", "call_budget", "deadline", "invalid_proposal", "combat_needs_confirmation"} else "semantic_unavailable"
        message = translate("game.error." + code)
        if code in {"review_failed", "needs_context"}:
            reasons = [reason.strip()[:240] for reason in exc.review_reasons[:3] if isinstance(reason, str) and reason.strip()]
            if reasons:
                message += "\n" + translate("game.error.review_reasons", reasons="; ".join(reasons))
        return PublicTurnError(409 if code in {"stale", "review_failed", "needs_context", "invalid_proposal"} else 503,
                               message)
    if isinstance(exc, InvalidAdjudicationInput):
        return PublicTurnError(422, translate("game.error.invalid_action"))
    if isinstance(exc, AttemptConflict):
        return PublicTurnError(409, translate("game.error.attempt_conflict"))
    if isinstance(exc, AdjudicationStoreBusy):
        return PublicTurnError(503, translate("game.error.store_busy"), retry_after="1")
    if isinstance(exc, AdjudicationStoreCorrupt):
        return PublicTurnError(409, translate("game.error.store_corrupt"))
    return PublicTurnError(500, translate("game.error.turn_failed"))
