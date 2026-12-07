import json
import unittest

from one_person_dnd.domain.state_changes import merge_state_delta, preview_state_delta
from one_person_dnd.web.localization import Localizer


class TestStateChanges(unittest.TestCase):
    def test_merge_party_member_delta_preserves_existing_fields(self) -> None:
        base = {
            "party": [
                {
                    "name": "艾拉",
                    "race": "人类",
                    "class": "游侠",
                    "hp": 8,
                    "max_hp": 12,
                    "gold": 15,
                    "inventory": ["短弓"],
                }
            ],
            "notes": "害怕深水。",
        }
        delta = {"party": [{"hp": 6, "gold": 18}]}

        merged = merge_state_delta(base, delta)

        self.assertEqual(merged["party"][0]["name"], "艾拉")
        self.assertEqual(merged["party"][0]["class"], "游侠")
        self.assertEqual(merged["party"][0]["inventory"], ["短弓"])
        self.assertEqual(merged["party"][0]["hp"], 6)
        self.assertEqual(merged["party"][0]["gold"], 18)
        self.assertEqual(merged["notes"], "害怕深水。")

    def test_preview_summarizes_recognized_character_changes(self) -> None:
        base = {
            "party": [
                {
                    "name": "艾拉",
                    "hp": 8,
                    "max_hp": 12,
                    "gold": 15,
                    "inventory": ["短弓"],
                }
            ]
        }
        delta = {"party": [{"hp": 6, "gold": 18, "inventory": ["短弓", "银钥匙"]}]}

        preview = preview_state_delta(
            json.dumps(base, ensure_ascii=False),
            json.dumps(delta, ensure_ascii=False),
        )

        self.assertTrue(preview.ok)
        self.assertEqual(preview.summary, "将更新角色状态")
        self.assertIn("HP：8 -> 6", preview.lines)
        self.assertIn("金币：15 -> 18", preview.lines)
        self.assertIn("物品：短弓 -> 短弓、银钥匙", preview.lines)

    def test_preview_localizes_fixed_text_without_translating_character_values(self) -> None:
        base = {"party": [{"name": "艾拉", "hp": 8, "gold": 15, "inventory": ["短弓"]}]}
        delta = {"party": [{"hp": 6, "gold": 18, "inventory": ["短弓", "银钥匙"]}]}

        preview = preview_state_delta(
            json.dumps(base, ensure_ascii=False),
            json.dumps(delta, ensure_ascii=False),
            translator=Localizer("en"),
        )

        self.assertEqual(preview.summary, "Character state will be updated")
        self.assertEqual(
            preview.lines,
            [
                "HP: 8 → 6",
                "Gold: 15 → 18",
                "Inventory: 短弓 → 短弓, 银钥匙",
            ],
        )

    def test_preview_reports_invalid_delta(self) -> None:
        preview = preview_state_delta("{}", "{not json")

        self.assertFalse(preview.ok)
        self.assertEqual(preview.summary, "无法预览变更")
        self.assertTrue(preview.lines)
        self.assertIn("JSON", preview.lines[0])

    def test_preview_localizes_invalid_delta_without_leaking_parser_detail(self) -> None:
        preview = preview_state_delta("{}", "{not json", translator=Localizer("en"))

        self.assertFalse(preview.ok)
        self.assertEqual(preview.summary, "Unable to preview the character change")
        self.assertEqual(preview.lines, ["The proposed character change is invalid."])

    def test_preview_localizes_unrecognized_field_labels_and_separator(self) -> None:
        preview = preview_state_delta(
            "{}",
            '{"custom_note":"玩家原文","mood":"警惕"}',
            translator=Localizer("en"),
        )

        self.assertEqual(preview.summary, "Unrecognized character fields will be changed")
        self.assertEqual(preview.lines, ["JSON fields: custom_note, mood"])

    def test_merge_scalar_list_shrinks_to_remove_item(self) -> None:
        base = {"inventory": ["剑", "盾", "药水"]}
        delta = {"inventory": ["剑", "盾"]}

        merged = merge_state_delta(base, delta)

        self.assertEqual(merged["inventory"], ["剑", "盾"])

        preview = preview_state_delta(
            json.dumps(base, ensure_ascii=False),
            json.dumps(delta, ensure_ascii=False),
        )
        self.assertTrue(preview.ok)
        self.assertIn("物品：剑、盾、药水 -> 剑、盾", preview.lines)

    def test_merge_scalar_list_replaces_to_empty(self) -> None:
        base = {"inventory": ["剑", "盾", "药水"]}
        delta = {"inventory": []}

        merged = merge_state_delta(base, delta)

        self.assertEqual(merged["inventory"], [])

    def test_merge_party_dict_list_partial_update_preserves_other_fields(self) -> None:
        base = {"party": [{"name": "A", "hp": 10, "gold": 5}]}
        delta = {"party": [{"hp": 8}]}

        merged = merge_state_delta(base, delta)

        self.assertEqual(merged["party"][0], {"name": "A", "hp": 8, "gold": 5})

    def test_merge_ability_alias_replaces_canonical_entry_without_duplication(self) -> None:
        for field_name in ("abilities", "ability_scores"):
            for legacy in (False, True):
                for alias_key, delta_value, expected_value in (
                    ("strength", 16, 16),
                    ("strength", 14, 14),
                    ("力量", 18, 18),
                    ("力量", 14, 14),
                ):
                    with self.subTest(field=field_name, legacy=legacy, alias=alias_key, val=delta_value):
                        member = {"name": "Lyra", field_name: {"STR": 14, "DEX": 12}}
                        delta_member = {field_name: {alias_key: delta_value}}
                        base = member if legacy else {"party": [member]}
                        delta = delta_member if legacy else {"party": [delta_member]}

                        merged = merge_state_delta(base, delta)
                        merged_member = merged if legacy else merged["party"][0]

                        self.assertEqual(merged_member[field_name], {"STR": expected_value, "DEX": 12})
                        self.assertNotIn(alias_key, merged_member[field_name])
                        if delta_value == 14:
                            self.assertEqual(merged, base)

    def test_merge_canonical_ability_key_replaces_existing_alias_key(self) -> None:
        base = {"party": [{"abilities": {"力量": 14, "DEX": 12}}]}
        delta = {"party": [{"abilities": {"STR": 16}}]}

        merged = merge_state_delta(base, delta)

        self.assertEqual(merged["party"][0]["abilities"], {"STR": 16, "DEX": 12})
