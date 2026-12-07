"""Locale-neutral database persistence defaults and canonical storage formatters."""

from __future__ import annotations

from collections.abc import Mapping

DEFAULT_CAMPAIGN_NAME = "默认战役"
DEFAULT_SESSION_TITLE = "默认会话"
DEFAULT_SCENE = "起始"
DEFAULT_LLM_PROFILE_NAME = "默认配置"
DEFAULT_MANUAL_SNAPSHOT_NAME = "手动快照"
DEFAULT_UNNAMED_SNAPSHOT_NAME = "未命名快照"
DEFAULT_FORK_BASE_NAME = "分叉"

_EMPTY_WORLD_BIBLE_CONTENT = "（空）"

_WORLD_BIBLE_FIELD_SPECS: dict[str, tuple[tuple[str, str], ...]] = {
    "Location": (
        ("location_geo", "地理"),
        ("location_factions", "势力"),
        ("location_resources", "资源"),
        ("location_dangers", "危险"),
        ("location_points", "关键地点"),
    ),
    "NPC": (
        ("npc_appearance", "外观"),
        ("npc_motivation", "动机"),
        ("npc_secret", "秘密"),
        ("npc_relations", "关系"),
        ("npc_combat", "战斗倾向"),
    ),
    "Organization": (
        ("org_goal", "目标"),
        ("org_resources", "资源"),
        ("org_enemies", "敌对"),
        ("org_influence", "影响范围"),
    ),
    "Rule": (
        ("rule_hard_constraints", "硬约束"),
        ("rule_magic", "魔法规则"),
        ("rule_taboos", "禁忌"),
    ),
}


def format_safety_snapshot_name(target_name: str) -> str:
    return f"恢复前自动备份 · {target_name}"


def format_structured_world_bible_content(
    *,
    entry_type: str,
    content_free: str,
    fields: Mapping[str, str],
) -> str:
    lines: list[str] = []
    if content_free.strip():
        lines.append(content_free.strip())
    for field_key, label in _WORLD_BIBLE_FIELD_SPECS.get(entry_type, ()):
        cleaned = (fields.get(field_key) or "").strip()
        if cleaned:
            lines.append(f"{label}：{cleaned}")
    return "\n".join(lines).strip() or _EMPTY_WORLD_BIBLE_CONTENT
