import unittest

from one_person_dnd.agents.reviewed_turn import ReviewedTurnError
from one_person_dnd.web.localization import Localizer
from one_person_dnd.web.turn_errors import public_turn_error


class TestTurnErrors(unittest.TestCase):
    def test_review_failure_explains_the_current_block_without_raw_provider_errors(self):
        error = ReviewedTurnError("review_failed", review_reasons=("当前背包没有提灯，不能消耗其灯油。",))
        public = public_turn_error(error)
        self.assertEqual(public.status_code, 409)
        self.assertIn("当前背包没有提灯", public.message)
        self.assertIn("新尝试", public.message)
        self.assertNotIn("Review reasons", public.message)

    def test_reason_text_is_bounded_and_only_exposed_for_semantic_rejections(self):
        reasons = tuple("x" * 1000 for _ in range(8))
        public = public_turn_error(ReviewedTurnError("needs_context", review_reasons=reasons))
        self.assertLess(len(public.message), 900)
        unavailable = public_turn_error(ReviewedTurnError("semantic_provider_error", review_reasons=("private provider details",)))
        self.assertNotIn("private", unavailable.message)

    def test_english_reason_label_uses_the_request_locale(self):
        public = public_turn_error(ReviewedTurnError("needs_context", review_reasons=("No confirmed distance",)), ui=Localizer("en"))
        self.assertIn("Review reasons: No confirmed distance", public.message)

    def test_publication_state_change_is_not_an_unchanged_retry_instruction(self):
        public = public_turn_error(ReviewedTurnError("state_changed"))
        self.assertEqual(public.status_code, 409)
        self.assertIn("状态发生了变化", public.message)
        self.assertNotIn("原样重试", public.message)
