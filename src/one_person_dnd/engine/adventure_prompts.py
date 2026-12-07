"""Canonical prompt templates and fallback labels for new-adventure generation."""

from __future__ import annotations

from collections.abc import Mapping

CANONICAL_ADVENTURE_DEFAULTS: dict[str, object] = {
    "adventure_brief": "",
    "genre": "奇幻",
    "tone": "冒险",
    "tech_level": "中世纪",
    "themes": "探索,谜团",
    "character_count": 1,
    "extra_constraints": "",
}

DEFAULT_ADVENTURE_NAME = "未命名冒险"
DEFAULT_CHAPTER_TITLE = "第一章·故事开场"
DEFAULT_OPENING_SCENE = "故事开场"


def build_adventure_proposal_prompts(prompt_values: Mapping[str, object]) -> tuple[str, str]:
    system = (
        "你是单人 TRPG 的冒险构思搭档。请严格输出一个 JSON 对象，不要解释，不要使用 Markdown。\n"
        "结构：{\"adventure_name\":\"冒险名\",\"chapter_title\":\"第一章标题\","
        "\"adventure_brief\":\"三到五句可编辑的冒险提案\",\"genre\":\"风格\","
        "\"tone\":\"基调\",\"tech_level\":\"时代或科技水平\",\"themes\":\"逗号分隔主题\","
        "\"character_count\":1,\"extra_constraints\":\"值得保留的限制或开场钩子\"}。\n"
        "提案要具体、可玩、有清晰冲突，但不要替玩家决定角色行动。"
    )
    user = (
        "请根据现有偏好补全并优化一套提案；若描述为空，就独立构思一套完整而有辨识度的提案。\n"
        f"我的想法：{prompt_values['adventure_brief'] or '（请你自由构思）'}\n"
        f"风格：{prompt_values['genre']}\n基调：{prompt_values['tone']}\n"
        f"时代或科技：{prompt_values['tech_level']}\n主题：{prompt_values['themes']}\n"
        f"角色数量：{prompt_values['character_count']}\n额外约束：{prompt_values['extra_constraints'] or '无'}"
    )
    return system, user


def build_adventure_generation_prompts(
    prompt_values: Mapping[str, object],
    proposal: Mapping[str, str],
    *,
    character_count: int,
) -> tuple[str, str]:
    system = (
        "你是一个单人 TRPG 冒险设计师。请严格输出一个 JSON 对象，不要解释，不要使用 Markdown。\n"
        "JSON 结构：\n"
        "{\n"
        '  "adventure_name":"简洁、有辨识度的冒险名",\n'
        '  "chapter_title":"第一章标题",\n'
        '  "opening_scene":"一句话开场地点或局面",\n'
        '  "world_bible_entries":[\n'
        '    {"type":"Rule|Location|NPC|Organization","title":"...","tags":"逗号分隔","content":"多行文本"}\n'
        "  ],\n"
        '  "character_sheet":{"party":[\n'
        '    {"name":"...","race":"...","class":"...","level":1,"background":"...","goal":"...",'
        '"hp":10,"gold":5,"inventory":["..."],'
        '"abilities":{"STR":10,"DEX":10,"CON":10,"INT":10,"WIS":10,"CHA":10},'
        '"skill_proficiencies":["Perception","Stealth"]}\n'
        '  ],"notes":"系统建议或开场钩子"}\n'
        "}\n"
        f"生成 {character_count} 名角色。世界设定建议 6-10 条，覆盖硬规则、关键地点、关键人物与至少一个势力。"
        "level 必须是 1-20 的整数；abilities 必须使用 STR、DEX、CON、INT、WIS、CHA 六个 canonical key；"
        "skill_proficiencies 使用英文技能名数组。内容使用中文，具体可玩，不替玩家决定行动。"
    )
    user = (
        f"冒险构想：{prompt_values['adventure_brief'] or '请根据以下偏好补全'}\n"
        f"建议冒险名：{proposal['adventure_name'] or '请生成'}\n"
        f"建议第一章：{proposal['chapter_title'] or '请生成'}\n"
        f"风格：{prompt_values['genre']}\n基调：{prompt_values['tone']}\n"
        f"时代或科技：{prompt_values['tech_level']}\n主题：{prompt_values['themes']}\n"
        f"额外约束：{prompt_values['extra_constraints'] or '无'}"
    )
    return system, user
