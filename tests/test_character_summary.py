import json
import unittest

from one_person_dnd.domain.characters import (
    CharacterSheetValidationError,
    describe_character_delta_contract,
    normalize_generated_character_sheet,
    parse_character_sheet,
    summarize_character_sheet,
)


class TestCharacterSummary(unittest.TestCase):
    def test_shared_proposal_contract_distinguishes_gp_from_copper_for_party_and_legacy(self) -> None:
        for character in ({"gold": 10, "inventory": ["绳索"]},
                          {"party": [{"gold": 10, "inventory": ["绳索"]}]}):
            with self.subTest(character=character):
                sheet = json.dumps(character, ensure_ascii=False)
                before = json.loads(sheet)
                contract = describe_character_delta_contract(sheet)
                self.assertIn("gold 的单位是整金币（GP）", contract)
                self.assertIn("一枚铜币或银币不能按1:1增加gold", contract)
                self.assertIn("带数量和面额的inventory物品", contract)
                self.assertIn("不新增零钱schema", contract)
                self.assertEqual(json.loads(sheet), before)
                self.assertEqual(summarize_character_sheet(sheet).gold, 10)

    def test_proposal_contract_identifies_canonical_layout_and_preserves_inventory(self) -> None:
        for sheet, path, example in (
            ('{"party":[{"inventory":["剑","绳索"]}]}', "party[0]", {"party": [{"inventory": ["剑", "绳索", "新获得的物品名称"]}]}),
            ('{"inventory":["剑","绳索"]}', "顶层角色对象", {"inventory": ["剑", "绳索", "新获得的物品名称"]}),
        ):
            with self.subTest(sheet=sheet):
                contract = describe_character_delta_contract(sheet)
                self.assertIn(path, contract)
                self.assertIn(json.dumps(example, ensure_ascii=False), contract)
                self.assertIn("完整替换数组", contract)
                self.assertIn("不能替代角色卡", contract)

    def test_generated_character_rejects_invalid_ability_score_values(self) -> None:
        for invalid_value in ("+2", True, 14.5, 0, 31):
            with self.subTest(invalid_value=invalid_value):
                with self.assertRaisesRegex(
                    CharacterSheetValidationError,
                    "DEX 必须是 1-30 的整数",
                ):
                    normalize_generated_character_sheet(
                        {
                            "party": [
                                {
                                    "name": "艾拉",
                                    "level": 1,
                                    "abilities": {
                                        "STR": 10,
                                        "DEX": invalid_value,
                                        "CON": 10,
                                        "INT": 10,
                                        "WIS": 10,
                                        "CHA": 10,
                                    },
                                    "skill_proficiencies": [],
                                }
                            ]
                        }
                    )

    def test_generated_character_requires_all_six_ability_scores(self) -> None:
        with self.assertRaisesRegex(
            CharacterSheetValidationError,
            "缺少 canonical 属性：CHA",
        ):
            normalize_generated_character_sheet(
                {
                    "party": [
                        {
                            "name": "艾拉",
                            "level": 1,
                            "abilities": {
                                "STR": 10,
                                "DEX": 14,
                                "CON": 12,
                                "INT": 11,
                                "WIS": 13,
                            },
                            "skill_proficiencies": [],
                        }
                    ]
                }
            )

    def test_generated_character_rejects_invalid_level_values(self) -> None:
        for invalid_value in ("+2", True, 3.5, 0, 21):
            with self.subTest(invalid_value=invalid_value):
                with self.assertRaisesRegex(
                    CharacterSheetValidationError,
                    "level 必须是 1-20 的整数",
                ):
                    normalize_generated_character_sheet(
                        {
                            "party": [
                                {
                                    "name": "艾拉",
                                    "level": invalid_value,
                                    "abilities": {
                                        "STR": 10,
                                        "DEX": 10,
                                        "CON": 10,
                                        "INT": 10,
                                        "WIS": 10,
                                        "CHA": 10,
                                    },
                                    "skill_proficiencies": [],
                                }
                            ]
                        }
                    )

    def test_generated_character_requires_level(self) -> None:
        with self.assertRaisesRegex(
            CharacterSheetValidationError,
            "必须提供 level",
        ):
            normalize_generated_character_sheet(
                {
                    "party": [
                        {
                            "name": "艾拉",
                            "abilities": {
                                "STR": 10,
                                "DEX": 10,
                                "CON": 10,
                                "INT": 10,
                                "WIS": 10,
                                "CHA": 10,
                            },
                            "skill_proficiencies": [],
                        }
                    ]
                }
            )

    def test_generated_character_rejects_unknown_skill_proficiencies(self) -> None:
        with self.assertRaisesRegex(
            CharacterSheetValidationError,
            "未知技能.*NotASkill",
        ):
            normalize_generated_character_sheet(
                {
                    "party": [
                        {
                            "name": "艾拉",
                            "level": 1,
                            "abilities": {
                                "STR": 10,
                                "DEX": 10,
                                "CON": 10,
                                "INT": 10,
                                "WIS": 10,
                                "CHA": 10,
                            },
                            "skill_proficiencies": ["Perception", "NotASkill"],
                        }
                    ]
                }
            )

    def test_generated_character_requires_skill_proficiencies_field(self) -> None:
        with self.assertRaisesRegex(
            CharacterSheetValidationError,
            "必须提供 skill_proficiencies",
        ):
            normalize_generated_character_sheet(
                {
                    "party": [
                        {
                            "name": "艾拉",
                            "level": 1,
                            "abilities": {
                                "STR": 10,
                                "DEX": 10,
                                "CON": 10,
                                "INT": 10,
                                "WIS": 10,
                                "CHA": 10,
                            },
                        }
                    ]
                }
            )

    def test_generated_character_rejects_invalid_skill_proficiency_container(self) -> None:
        with self.assertRaisesRegex(
            CharacterSheetValidationError,
            "skill_proficiencies 必须是数组或逗号分隔字符串",
        ):
            normalize_generated_character_sheet(
                {
                    "party": [
                        {
                            "name": "艾拉",
                            "level": 1,
                            "abilities": {
                                "STR": 10,
                                "DEX": 10,
                                "CON": 10,
                                "INT": 10,
                                "WIS": 10,
                                "CHA": 10,
                            },
                            "skill_proficiencies": {"Perception": True},
                        }
                    ]
                }
            )

    def test_summarizes_party_member_for_prompt(self) -> None:
        sheet = {
            "party": [
                {
                    "name": "艾拉",
                    "race": "人类",
                    "class": "游侠",
                    "background": "边境猎人",
                    "goal": "找到失踪的导师",
                    "hp": 8,
                    "max_hp": 12,
                    "gold": 15,
                    "level": 3,
                    "inventory": ["短弓", "绳索"],
                    "abilities": {"DEX": 14, "WIS": 13},
                    "skill_proficiencies": ["Acrobatics", "察觉"],
                    "conditions": ["中毒", "隐匿"],
                }
            ],
            "notes": "害怕深水。",
        }

        summary = summarize_character_sheet(json.dumps(sheet, ensure_ascii=False))
        prompt_text = summary.to_prompt_text()

        self.assertEqual(summary.name, "艾拉")
        self.assertEqual(summary.hp, 8)
        self.assertEqual(summary.max_hp, 12)
        self.assertEqual(summary.gold, 15)
        self.assertEqual(summary.level, 3)
        self.assertEqual(summary.ability_scores, {"DEX": 14, "WIS": 13})
        self.assertEqual(summary.skill_proficiencies, ["Acrobatics", "Perception"])
        self.assertEqual(summary.inventory, ["短弓", "绳索"])
        self.assertEqual(summary.conditions, ["中毒", "隐匿"])
        self.assertEqual(summary.notes, "害怕深水。")
        self.assertIn("艾拉", prompt_text)
        self.assertIn("人类 / 游侠", prompt_text)
        self.assertIn("HP：8/12", prompt_text)
        self.assertIn("金币：15", prompt_text)
        self.assertIn("物品：短弓、绳索", prompt_text)
        self.assertIn("状态：中毒、隐匿", prompt_text)
        self.assertIn("属性：DEX 14，WIS 13", prompt_text)
        self.assertIn("等级：3", prompt_text)
        self.assertIn("技能熟练：Acrobatics、Perception", prompt_text)
        self.assertIn("备注：害怕深水。", prompt_text)
        self.assertIn("目标：找到失踪的导师", prompt_text)

    def test_summarizes_top_level_legacy_sheet(self) -> None:
        sheet = {"name": "独行者", "hp": 6, "gold": 2, "inventory": "匕首,火把"}

        summary = summarize_character_sheet(json.dumps(sheet, ensure_ascii=False))

        self.assertEqual(summary.name, "独行者")
        self.assertEqual(summary.inventory, ["匕首", "火把"])

    def test_invalid_sheet_returns_empty_summary(self) -> None:
        summary = summarize_character_sheet("{not json")

        self.assertFalse(summary.has_content)
        self.assertEqual(summary.to_prompt_text(), "")
        self.assertEqual(
            set(summary.invalid_ability_scores),
            {"STR", "DEX", "CON", "INT", "WIS", "CHA"},
        )
        self.assertIn("invalid_character_sheet", summary.rule_warnings)

    def test_rule_fields_reject_ambiguous_scores_and_normalize_aliases(self) -> None:
        sheet = {
            "name": "旧角色",
            "level": "3",
            "ability_scores": {"敏捷": 14, "WIS": "+2", "STR": 31},
            "skill_proficiencies": ["隐匿", "unknown skill"],
            "check_advantages": {"Stealth": ["结构化隐蔽条件"]},
        }

        summary = summarize_character_sheet(json.dumps(sheet, ensure_ascii=False))

        self.assertEqual(summary.ability_scores, {"DEX": 14})
        self.assertEqual(summary.invalid_ability_scores, ["WIS", "STR"])
        self.assertTrue(summary.level_invalid)
        self.assertEqual(summary.skill_proficiencies, ["Stealth"])
        self.assertEqual(summary.check_advantages, {"Stealth": ["结构化隐蔽条件"]})
        self.assertIn("invalid_ability_scores", summary.rule_warnings)
        self.assertIn("invalid_level", summary.rule_warnings)
        self.assertIn("unknown_skill_proficiencies", summary.rule_warnings)

    def test_non_object_abilities_make_every_score_unusable(self) -> None:
        summary = summarize_character_sheet(
            json.dumps({"party": [{"name": "损坏角色", "abilities": ["DEX", 14]}]}, ensure_ascii=False)
        )

        self.assertEqual(summary.name, "损坏角色")
        self.assertEqual(summary.abilities, {})
        self.assertEqual(summary.ability_scores, {})
        self.assertEqual(
            set(summary.invalid_ability_scores),
            {"STR", "DEX", "CON", "INT", "WIS", "CHA"},
        )
        self.assertIn("invalid_ability_scores", summary.rule_warnings)

    def test_parse_character_sheet_rejects_nonfinite_json_constants(self) -> None:
        for raw in (
            '{"hp": NaN}',
            '{"hp": Infinity}',
            '{"hp": -Infinity}',
            '{"party": [{"abilities": {"STR": NaN}}]}',
        ):
            with self.subTest(raw=raw):
                with self.assertRaises(CharacterSheetValidationError):
                    parse_character_sheet(raw)
                summary = summarize_character_sheet(raw)
                self.assertIn("invalid_character_sheet", summary.rule_warnings)

    def test_parse_character_sheet_catches_deep_nesting_recursion_error(self) -> None:
        deeply_nested = '{"a":' * 20000 + '1' + '}' * 20000
        with self.assertRaises(CharacterSheetValidationError):
            parse_character_sheet(deeply_nested)
        summary = summarize_character_sheet(deeply_nested)
        self.assertIn("invalid_character_sheet", summary.rule_warnings)
