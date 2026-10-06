"""Player-selected milestone advancement, a bounded project policy, not XP.

Numerical advancement follows the SRD 5.2.1 fixed Hit Point table:
https://media.dndbeyond.com/compendium-images/srd/5.2/SRD_CC_v5.2.1.pdf
This module does not implement new class features, spells, feats, or multiclass.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Any


class AdvancementError(ValueError):
    def __init__(self, message: str, code: str = "advancement_invalid_input"):
        self.code = code
        super().__init__(message)


def proficiency_bonus(level: int) -> int:
    if type(level) is not int or not 1 <= level <= 20:
        raise AdvancementError("Level must be an integer from 1 to 20")
    return 2 + (level - 1) // 4


@dataclass(frozen=True)
class AdvancementProposal:
    character_fingerprint: str
    thread_fingerprint: str
    thread_key: str
    thread_id: int
    title: str
    from_level: int
    to_level: int
    hp_gain: int
    before_max_hp: int
    after_max_hp: int
    hp_unchanged: int
    before_pb: int
    after_pb: int
    hit_die_sides: int
    delta: dict[str, Any]
    combat_before: dict[str, Any] | None
    policy_version: str = "player_selected_milestone_srd_5_2_1_fixed_hp_v1"

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, sort_keys=True)

    @classmethod
    def from_json(cls, raw: str) -> AdvancementProposal:
        return cls(**json.loads(raw))
