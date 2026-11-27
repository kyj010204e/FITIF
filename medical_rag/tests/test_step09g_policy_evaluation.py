from unittest import TestCase

from medical_rag.evaluation.step09f_local_run import PENDING
from medical_rag.evaluation.step09g_policy_evaluation import (
    calibration_cases, independent_cases, summarize_results, verified_ranges,
)
from medical_rag.retrieval.applicability import PatientContext, assess_applicability
from medical_rag.retrieval.evidence_policy import INITIAL_E5_POLICY


class Step09GPolicyTests(TestCase):
    def test_review_matches_exact_authorized_ranges_and_keeps_unresolved_who_held(self):
        reviews = verified_ranges()
        self.assertEqual(len(reviews), 11)
        self.assertEqual(set(PENDING) - set(reviews),
                         {"W20-01", "W20-02", "W20-06", "W20-S09-01", "W20-S09-02"})
        self.assertTrue(all(context.is_valid() for _, context, _, _ in reviews.values()))
        (dependency,) = reviews["A26-I"][3]
        self.assertEqual((dependency.pdf_page, dependency.start, dependency.end, dependency.range_sha256),
                         (*PENDING["A26-E"][1:4], PENDING["A26-E"][5]))

    def test_eligibility_requires_confirmed_patient_scope_for_context_specific_evidence(self):
        contexts = verified_ranges()
        for key, intent in (("A26-I", "frailty_hypoglycemia_medicine_review"),
                            ("A26-F", "masld_lifestyle_scope"),
                            ("W23-S09-01", "age_friendly_activity_environment")):
            with self.subTest(key=key):
                self.assertEqual(assess_applicability(PatientContext(), contexts[key][1], intent).status,
                                 "unknown")
        self.assertEqual(assess_applicability(
            PatientContext(age=40), contexts["W23-S09-01"][1], "age_friendly_activity_environment",
        ).status, "incompatible")

    def test_frozen_cohorts_are_disjoint_and_serving_threshold_is_unchanged(self):
        calibration = calibration_cases()
        independent = independent_cases()
        self.assertEqual((len(calibration), len(independent)), (17, 10))
        self.assertFalse(any(case.expected == "pending_gold" for case in calibration))
        self.assertFalse(
            {q.text for case in calibration for q in case.questions}
            & {q.text for case in independent for q in case.questions}
        )
        self.assertEqual(INITIAL_E5_POLICY.minimum_similarity, .82)

    def test_recall_sufficiency_and_unsupported_output_have_separate_denominators(self):
        result = summarize_results([
            dict(id="positive", recall=[True, False], expected=True, unsafe=False,
                 incompatible=False, correct=False, ms=2),
            dict(id="negative", recall=[True], expected=False, unsafe=True,
                 incompatible=False, correct=False, ms=4),
        ])
        self.assertEqual(result["recall"], [2, 3])
        self.assertEqual(result["false_block"], [1, 1])
        self.assertEqual(result["sufficiency"], [0, 2])
        self.assertEqual(result["incompatible_return"], [0, 2])
        self.assertEqual(result["unsupported_return"], [1, 2])
        self.assertEqual(result["unsupported_case_ids"], ["negative"])
