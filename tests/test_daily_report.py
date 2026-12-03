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

    def test_cancelled_run_with_failed_job_is_reported_separately(self):
        cancelled = run("cancelled")
        cancelled["jobs"] = [{
            "name": "Python extension tests",
            "conclusion": "failure",
            "started_at": datetime(2026, 12, 3, 8, tzinfo=timezone.utc),
            "steps": [],
        }]
        cancelled["cancellation_reason"] = daily_report.cancellation_reason(cancelled)
        report = {"repos": [{"name": "REFUGEE-SYSTEM/Registry", "runs": [cancelled]}]}
        self.assertIn("failed job(s)", cancelled["cancellation_reason"])
        self.assertEqual(daily_report.summary(report)["cancelled_with_failed_jobs"], 1)
        groups = daily_report.cancellation_groups(report)
        self.assertEqual(groups[("primary", "Cancelled with failed job")], 1)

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

    def test_failure_resolution_survives_workflow_display_name_changes(self):
        failed = run("failure", "test_assertion_or_regression")
        failed.update({
            "id": 1001,
            "name": ".github/workflows/ci.yml",
            "workflow_path": ".github/workflows/ci.yml",
            "branch": "test/end-to-end-coverage",
            "created": datetime(2026, 12, 3, 10, tzinfo=timezone.utc),
        })
        passed = run("success")
        passed.update({
            "id": 1002,
            "name": "CI",
            "workflow_path": ".github/workflows/ci.yml",
            "branch": "test/end-to-end-coverage",
            "created": datetime(2026, 12, 3, 11, tzinfo=timezone.utc),
        })
        report = {"repos": [{"name": "REFUGEE-SYSTEM/Staff-Portal-Hub", "runs": [failed, passed]}]}
        daily_report.annotate_failure_resolution(report)
        self.assertEqual(failed["resolution_status"], "resolved")
        self.assertEqual(failed["resolved_by_id"], passed["id"])

    def test_failure_resolution_requires_a_later_success_on_same_branch_and_workflow(self):
        earlier = run("failure", "test_assertion_or_regression")
        earlier.update({"id": 1, "name": "CI", "branch": "test/e2e", "created": datetime(2026, 12, 3, 8, tzinfo=timezone.utc), "url": "https://example.test/1"})
        later = run("success")
        later.update({"id": 2, "name": "CI", "branch": "test/e2e", "created": datetime(2026, 12, 3, 9, tzinfo=timezone.utc), "url": "https://example.test/2"})
        unrelated = run("success")
        unrelated.update({"id": 3, "name": "CI", "branch": "develop", "created": datetime(2026, 12, 3, 10, tzinfo=timezone.utc)})
        report = {"repos": [{"name": "REFUGEE-SYSTEM/PBMS", "runs": [earlier, later, unrelated]}]}

        daily_report.annotate_failure_resolution(report)

        self.assertEqual(earlier["resolution_status"], "resolved")
        self.assertEqual(earlier["resolved_by_id"], 2)
        self.assertNotIn("resolution_status", later)

    def test_commit_metrics_collapse_push_and_pr_for_same_commit(self):
        push = run("success")
        push.update({"name": "CI", "sha": "abc12345", "event": "push"})
        pr = run("success")
        pr.update({"name": "CI", "sha": "abc12345", "event": "pull_request"})
        other_commit = run("failure", "test_assertion_or_regression")
        other_commit.update({"name": "CI", "sha": "def67890", "event": "push"})
        report = {"repos": [{"name": "REFUGEE-SYSTEM/PBMS", "runs": [push, pr, other_commit]}]}

        unique, duplicate_events = daily_report.commit_validation_metrics(report)

        self.assertEqual(unique, 2)
        self.assertEqual(duplicate_events, 1)

    def test_summary_separates_latest_repo_health_from_historical_run_totals(self):
        older = run("failure", "test_assertion_or_regression")
        older.update({"name": "CI", "branch": "test/e2e", "sha": "abc12345", "created": datetime(2026, 12, 3, 8, tzinfo=timezone.utc)})
        newer = run("success")
        newer.update({"name": "CI", "branch": "test/e2e", "sha": "def67890", "created": datetime(2026, 12, 3, 9, tzinfo=timezone.utc)})
        report = {"repos": [{"name": "REFUGEE-SYSTEM/PBMS", "runs": [older, newer]}]}
        daily_report.annotate_failure_resolution(report)

        result = daily_report.summary(report)

        self.assertEqual(result["total"], 2)
        self.assertEqual(result["failure"], 1)
        self.assertEqual(result["resolved_failures"], 1)
        self.assertEqual(result["unresolved_failures"], 0)
        self.assertEqual(result["latest_repo_success"], 1)
        self.assertEqual(result["latest_repo_failure"], 0)
        self.assertEqual(result["unique_commit_validations"], 2)

    def test_latest_health_counts_pass_fail_cancelled_and_missing_repositories(self):
        report = {
            "repos": [
                {"name": "REFUGEE-SYSTEM/A", "runs": [run("success")]},
                {"name": "REFUGEE-SYSTEM/B", "runs": [run("failure", "test_assertion_or_regression")]},
                {"name": "REFUGEE-SYSTEM/C", "runs": [run("cancelled")]},
                {"name": "REFUGEE-SYSTEM/D", "runs": [], "error": None},
                {"name": "REFUGEE-SYSTEM/E", "runs": [], "error": "API rate limit"},
            ]
        }
        result = daily_report.summary(report)
        self.assertEqual(result["repositories_total"], 5)
        self.assertEqual(result["latest_repo_success"], 1)
        self.assertEqual(result["latest_repo_failure"], 1)
        self.assertEqual(result["latest_repo_cancelled"], 1)
        self.assertEqual(result["latest_repo_no_run"], 1)
        self.assertEqual(result["latest_repo_collection_error"], 1)

    def test_email_body_separates_latest_health_from_historical_failures(self):
        failed = run("failure", "test_assertion_or_regression")
        failed.update({"name": "CI", "branch": "test/e2e", "sha": "abc12345",
                       "created": datetime(2026, 12, 3, 8, tzinfo=timezone.utc)})
        passed = run("success")
        passed.update({"name": "CI", "branch": "test/e2e", "sha": "def67890",
                       "created": datetime(2026, 12, 3, 9, tzinfo=timezone.utc)})
        report = {"hours": 24, "repos": [{"name": "REFUGEE-SYSTEM/PBMS", "runs": [failed, passed]}]}
        daily_report.annotate_failure_resolution(report)
        body = daily_report.email_body(report)
        self.assertIn("CURRENT HEALTH", body)
        self.assertIn("Repositories: 1 | Passed: 1", body)
        self.assertIn("\n", body)
        self.assertIn("HISTORICAL ACTIVITY", body)
        self.assertIn("1 historical failures were followed", body)
        self.assertIn("0 remain unresolved", body)

    def test_per_repository_failure_groups_preserve_resolution_disposition(self):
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
        self.assertEqual(groups[("REFUGEE-SYSTEM/PBMS", "primary", "dependency_or_import", "unresolved")], 2)
        self.assertEqual(groups[("REFUGEE-SYSTEM/PBMS", "primary", "service_startup_or_readiness", "unresolved")], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
