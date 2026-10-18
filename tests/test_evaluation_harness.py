from __future__ import annotations

import unittest

from evaluation.harness import _expected_display, evaluate_case_set


class EvaluationHarnessTests(unittest.TestCase):
    def test_expected_publication_states_map_to_display_modes(self):
        self.assertEqual(_expected_display("important_confirmed"), "detailed")
        self.assertEqual(_expected_display("important_unverified"), "detailed")
        self.assertEqual(_expected_display("normal"), "compact")
        self.assertEqual(_expected_display("hidden"), "hidden")

    def test_metrics_separate_recall_precision_and_duplicate_quality(self):
        case_set = {
            "event_cases": [
                {
                    "review_status": "已确认",
                    "expected_decision": "important_confirmed",
                    "current_display": "detailed",
                    "current_event_type": "capital",
                    "expected_event_type": "capital",
                    "current_company_id": "a",
                    "expected_company_id": "a",
                    "expected_importance_level": "高",
                    "expected_evidence_state": "充分",
                },
                {
                    "review_status": "已确认",
                    "expected_decision": "important_unverified",
                    "current_display": "compact",
                    "current_event_type": "general",
                    "expected_event_type": "capital",
                    "current_company_id": "b",
                    "expected_company_id": "b",
                    "expected_importance_level": "高",
                    "expected_evidence_state": "不足",
                },
                {
                    "review_status": "已确认",
                    "expected_decision": "normal",
                    "current_display": "detailed",
                    "current_event_type": "ai",
                    "expected_event_type": "ai",
                    "current_company_id": "c",
                    "expected_company_id": "d",
                    "expected_importance_level": "中",
                    "expected_evidence_state": "充分",
                },
            ],
            "duplicate_pairs": [
                {"review_status": "已确认", "expected_same_event": "是", "current_same_event": "否"},
                {"review_status": "已确认", "expected_same_event": "是", "current_same_event": "是"},
                {"review_status": "已确认", "expected_same_event": "否", "current_same_event": "否"},
            ],
        }
        metrics = evaluate_case_set(case_set)
        self.assertEqual(metrics["important_recall"], 0.5)
        self.assertEqual(metrics["important_precision"], 0.5)
        self.assertEqual(metrics["high_importance_low_evidence_missed"], 1)
        self.assertEqual(metrics["classification_accuracy"], 0.6667)
        self.assertEqual(metrics["primary_attribution_accuracy"], 0.6667)
        self.assertEqual(metrics["duplicate_pair_precision"], 1.0)
        self.assertEqual(metrics["duplicate_pair_recall"], 0.5)
        self.assertEqual(metrics["duplicate_pair_f1"], 0.6667)

    def test_pending_cases_are_excluded_until_explicitly_requested(self):
        case_set = {
            "event_cases": [{
                "review_status": "待确认",
                "expected_decision": "important_unverified",
                "current_display": "compact",
                "current_event_type": "general",
                "expected_event_type": "capital",
                "current_company_id": "bytedance",
                "expected_company_id": "bytedance",
                "expected_importance_level": "高",
                "expected_evidence_state": "不足",
            }],
            "duplicate_pairs": [],
        }
        self.assertEqual(evaluate_case_set(case_set)["event_cases_evaluated"], 0)
        provisional = evaluate_case_set(case_set, include_pending=True)
        self.assertEqual(provisional["event_cases_evaluated"], 1)
        self.assertEqual(provisional["important_false_negative"], 1)


if __name__ == "__main__":
    unittest.main()
