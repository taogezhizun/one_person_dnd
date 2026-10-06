"""Safe bilingual notices for deterministic character-state operations."""

from one_person_dnd.web.localization import Localizer

ERROR_CODES = frozenset({
    "combat_invalid_input", "combat_pending", "combat_configuration_required",
    "combat_out_of_range", "combat_no_ammunition", "combat_no_potion",
    "combat_unsafe_rest", "combat_rest_too_short", "combat_rest_interval",
    "combat_missing_encounter", "combat_state_changed", "combat_encounter_active",
    "advancement_invalid_input", "advancement_pending", "advancement_active_combat",
    "advancement_milestone_unavailable", "advancement_at_cap",
    "advancement_attributes_required", "advancement_configuration_required",
    "advancement_configuration_mismatch", "advancement_already_claimed",
    "advancement_state_changed",
})


def state_error_notice(ui: Localizer, error: BaseException) -> str:
    code = getattr(error, "code", "")
    return ui("state_error." + code) if code in ERROR_CODES else ui("state_error.invalid")
