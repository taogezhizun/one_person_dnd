from __future__ import annotations

import json
from dataclasses import asdict, dataclass

from one_person_dnd.combat import CombatAction, CombatEvent, Combatant, FrozenRoll


@dataclass(frozen=True)
class CharacterRestTransition:
    attempt_id: str
    character_fingerprint: str
    before: Combatant
    after: Combatant
    action: CombatAction
    events: tuple[CombatEvent, ...]
    hours_since_long_rest: int
    encounter_before: dict | None = None

    def to_json(self):
        return json.dumps(asdict(self), ensure_ascii=False, sort_keys=True)

    @classmethod
    def from_json(cls, raw):
        data = json.loads(raw)
        data["before"] = Combatant.from_dict(data["before"])
        data["after"] = Combatant.from_dict(data["after"])
        data["action"] = CombatAction(**data["action"])
        for event in data["events"]:
            event["rolls"] = tuple(FrozenRoll(**dict(roll, faces=tuple(roll["faces"]))) for roll in event["rolls"])
        data["events"] = tuple(CombatEvent(**event) for event in data["events"])
        return cls(**data)
