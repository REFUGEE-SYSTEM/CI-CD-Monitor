import os
import sys
import unittest
from collections import Counter
from datetime import datetime, timezone

os.environ.setdefault("GH_TOKEN", "unit-test-token")
os.environ.setdefault("GMAIL_APP_PASSWORD", "unit-test-password")
os.environ.setdefault("REPOSITORIES", "REFUGEE-SYSTEM/CI-CD-Monitor")
sys.path.insert(0, "scripts")

import daily_report


def run(result, category=None, cancelled_reason=None, errors=None, jobs=None, branch_type="primary"):
    return {
        "result": result,
        "branch_type": branch_type,
        "failure_category": category,
        "cancellation_reason": cancelled_reason,
        "errors": errors or [],
        "jobs": jobs or [],
        "tests": [],
        "created": datetime.now(timezone.utc),
    }


class DailyReportTests(unittest.TestCase):
    def test_summary_keeps_cancellations_out_of_failure_rate(self):
        report = {
            "repos": [
                {"runs": [
                    run("success"),
                    run("failure", "test_assertion_or_regression", branch_type="validation"),
                    run("cancelled", cancelled_reason="Cancelled before a job started", branch_type="validation"),
                ]}
            ]
        }
        result = daily_report.summary(report)
        self.assertEqual(result["total"], 3)
        self.assertEqual(result["success"], 1)
        self.assertEqual(result["failure"], 1)
        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["timed_out"], 0)
        self.assertEqual(result["cancelled"], 1)
        self.assertEqual(result["primary_branch_runs"], 1)
        self.assertEqual(result["validation_branch_runs"], 2)
        self.assertEqual(result["primary_branch_success"], 1)
        self.assertEqual(result["primary_branch_failure"], 0)
        self.assertEqual(result["validation_branch_failure"], 1)
        self.assertEqual(result["success_rate"], 50.0)

    def test_failure_classification_distinguishes_common_causes(self):
        cases = [
            ("ModuleNotFoundError: No module named pytest", "dependency_or_import"),
            ("Error: manifest unknown while pulling image", "container_image_or_registry"),
            ("curl: connection refused", "service_startup_or_readiness"),
            ("AssertionError: expected 422 got 400", "http_or_api_contract"),
            ("The step timed out after 10 minutes", "timeout_or_hang"),
        ]
        for message, expected in cases:
            with self.subTest(message=message):
                item = run("failure", errors=[("job", "failure", [message])])
                self.assertEqual(daily_report.classify_failure(item), expected)

    def test_cancelled_runs_are_separately_grouped(self):
        report = {
            "repos": [
                {"runs": [
                    run("cancelled", cancelled_reason="Cancelled before a job started"),
                    run("cancelled", cancelled_reason="Interrupted during step: Build"),
                ]}
            ]
        }
        result = daily_report.cancellation_groups(report)
        self.assertEqual(result[("primary", "Cancelled before job start")], 1)
        self.assertEqual(result[("primary", "Cancelled during a step")], 1)

    def test_per_repository_failure_groups_are_aggregated(self):
        report = {
            "repos": [
                {"name": "REFUGEE-SYSTEM/PBMS", "runs": [
                    run("failure", "dependency_or_import"),
                    run("failure", "dependency_or_import"),
                    run("failure", "service_startup_or_readiness"),
                ]}
            ]
        }
        groups = dict(daily_report.failure_groups(report))
        self.assertEqual(groups[("REFUGEE-SYSTEM/PBMS", "primary", "dependency_or_import")], 2)
        self.assertEqual(groups[("REFUGEE-SYSTEM/PBMS", "primary", "service_startup_or_readiness")], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
