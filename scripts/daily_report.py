#!/usr/bin/env python3
"""Daily, evidence-based GitHub Actions report for REFUGEE-SYSTEM."""
from __future__ import annotations

import html
import io
import json
import os
import re
import smtplib
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from docx import Document
from docx.shared import Inches, Pt
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
)

TOKEN = os.environ["GH_TOKEN"].strip()
MAIL_USER = os.environ.get("GMAIL_USERNAME", "kumarangad91289@gmail.com").strip()
MAIL_PASS = os.environ["GMAIL_APP_PASSWORD"].strip()
TO = os.environ.get("REPORT_TO", "kumarangad91289@gmail.com")
TZ = ZoneInfo(os.environ.get("REPORT_TIMEZONE", "Asia/Kolkata"))
HOURS = int(os.environ.get("REPORT_HOURS", "24"))
REPOS = [x.strip() for x in os.environ["REPOSITORIES"].replace("\n", "").split(",") if x.strip()]
OUT = Path("output")
OUT.mkdir(exist_ok=True)

SESSION = requests.Session()
SESSION.headers.update({
    "Authorization": f"Bearer {TOKEN}",
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
    "User-Agent": "refugee-system-ci-reporter",
})

TEST_STEP_RE = re.compile(
    r"test|playwright|pytest|jest|vitest|lint|build|contract|smoke|e2e|coverage|"
    r"unittest|ruff|mypy|compile|validate|check",
    re.I,
)

FAILURE_RULES = [
    ("timeout_or_hang", re.compile(r"timed out|timeout|deadline exceeded", re.I)),
    ("container_image_or_registry", re.compile(r"manifest unknown|pull access denied|no matching manifest|failed to pull|image.*not found", re.I)),
    ("missing_configuration_or_secret", re.compile(r"required environment|missing (?:env|secret|variable)|not set|no such file or directory.*\.env|password.*required", re.I)),
    ("dependency_or_import", re.compile(r"ModuleNotFoundError|ImportError|No module named|npm ERR!|pip install.*failed|Cannot find module|test collection", re.I)),
    ("service_startup_or_readiness", re.compile(r"connection refused|connection reset|unhealthy|health check|service.*not ready|could not connect", re.I)),
    ("http_or_api_contract", re.compile(r"HTTP [45]\d\d|status code [45]\d\d|404 NOT FOUND|422.*400|unexpected response|non-json", re.I)),
    ("test_assertion_or_regression", re.compile(r"AssertionError|assert .*failed|expected .* (?:got|received)|FAILED \(", re.I)),
    ("compose_or_configuration", re.compile(r"docker compose config|yaml.*error|invalid compose|syntax error", re.I)),
    ("cache_or_artifact", re.compile(r"cache.*(miss|path|not found)|artifact.*not found", re.I)),
]

def parse_dt(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None

def branch_type(branch):
    branch = str(branch or "")
    if branch in ("main", "master", "develop"):
        return "primary"
    if branch.startswith(("ci/", "test/")):
        return "validation"
    return "other"

def clean(value, limit=500):
    value = str(value or "")
    value = re.sub(r"(?i)(token|password|secret|authorization)(\s*[:=]\s*)\S+", r"\1\2[REDACTED]", value)
    value = re.sub(r"gh[pousr]_[A-Za-z0-9_]{20,}", "[REDACTED_TOKEN]", value)
    value = re.sub(r"(?i)Bearer\s+\S+", "Bearer [REDACTED]", value)
    return value[:limit]

def api_get(url, params=None, raw=False):
    response = SESSION.get(url, params=params, timeout=60)
    if response.status_code >= 400:
        raise RuntimeError(f"GitHub API {response.status_code}: {clean(response.text, 300)}")
    return response.content if raw else response.json()

def list_runs(repo, start, end):
    found = []
    for page in range(1, 11):
        data = api_get(
            f"https://api.github.com/repos/{repo}/actions/runs",
            {"per_page": 100, "page": page, "created": f">={start.strftime('%Y-%m-%dT%H:%M:%SZ')}"},
        )
        batch = data.get("workflow_runs", [])
        for run in batch:
            created = parse_dt(run.get("created_at"))
            if created and start <= created <= end:
                found.append(run)
        oldest = min(
            (parse_dt(x.get("created_at")) for x in batch if x.get("created_at")),
            default=None,
        )
        if len(batch) < 100 or (oldest and oldest < start):
            break
    return found

def jobs_for(repo, run_id):
    return api_get(
        f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/jobs",
        {"per_page": 100},
    ).get("jobs", [])

def failed_log(repo, job_id):
    try:
        raw = api_get(
            f"https://api.github.com/repos/{repo}/actions/jobs/{job_id}/logs",
            raw=True,
        )
        if raw[:2] == b"PK":
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                raw = "\n".join(
                    archive.read(name).decode("utf-8", "replace")
                    for name in archive.namelist() if not name.endswith("/")
                ).encode()
        lines = raw.decode("utf-8", "replace").splitlines()
        pattern = re.compile(
            r"error|failed|failure|timed out|timeout|exception|denied|assert|"
            r"not found|connection refused|connection reset|expected",
            re.I,
        )
        excerpt = []
        for index, line in enumerate(lines):
            if pattern.search(line):
                for candidate in lines[max(0, index - 1):min(len(lines), index + 2)]:
                    candidate = clean(candidate, 320)
                    if candidate and candidate not in excerpt:
                        excerpt.append(candidate)
                if len(excerpt) >= 24:
                    break
        return excerpt[-24:] or [clean(line, 320) for line in lines[-8:]]
    except Exception as exc:
        return [f"Log retrieval warning: {clean(exc, 250)}"]

def classify_failure(run):
    text = " ".join(
        [run.get("name", ""), run.get("result", "")]
        + [step.get("name", "") for job in run.get("jobs", []) for step in job.get("steps", [])]
        + [line for _, _, lines in run.get("errors", []) for line in lines]
    )
    for category, pattern in FAILURE_RULES:
        if pattern.search(text):
            return category
    return "unclassified_failure"

def cancellation_reason(run):
    jobs = run.get("jobs", [])
    failed_jobs = [
        clean(job.get("name"), 100)
        for job in jobs
        if job.get("conclusion") in ("failure", "timed_out", "action_required")
    ]
    if failed_jobs:
        names = ", ".join(dict.fromkeys(failed_jobs[:3]))
        return (
            f"Run marked cancelled but contains failed job(s): {names}. "
            "The run-level cancellation does not erase these job failures; "
            "GitHub does not expose the cancellation initiator."
        )
    started_jobs = [job for job in jobs if job.get("started_at")]
    cancelled_steps = [
        step.get("name")
        for job in jobs for step in job.get("steps", [])
        if step.get("conclusion") == "cancelled"
    ]
    if not started_jobs:
        return "Cancelled before any job started; GitHub does not expose the initiator or exact reason."
    if cancelled_steps:
        return "Interrupted during step: " + ", ".join(dict.fromkeys(cancelled_steps[:3])) + "; GitHub does not expose the cancellation actor/reason."
    return "Job cancelled after starting; GitHub does not expose the cancellation actor/reason."

def collect():
    end = datetime.now(timezone.utc)
    start = end - timedelta(hours=HOURS)
    report = {
        "generated_at": end.astimezone(TZ),
        "start": start.astimezone(TZ),
        "end": end.astimezone(TZ),
        "hours": HOURS,
        "repos": [],
    }
    for repo in REPOS:
        section = {"name": repo, "runs": [], "error": None}
        try:
            runs = list_runs(repo, start, end)
            for source in runs:
                item = {
                    "id": source["id"],
                    "name": clean(source.get("name") or source.get("path"), 150),
                    "workflow_id": source.get("workflow_id"),
                    "workflow_path": clean(source.get("path"), 240),
                    "event": source.get("event", "?"),
                    "branch": clean(source.get("head_branch"), 90),
                    "branch_type": branch_type(source.get("head_branch")),
                    "sha": (source.get("head_sha") or "")[:8],
                    "status": source.get("status"),
                    "result": source.get("conclusion") or source.get("status") or "unknown",
                    "url": source.get("html_url", ""),
                    "created": parse_dt(source.get("created_at")),
                    "started": parse_dt(source.get("run_started_at")),
                    "updated": parse_dt(source.get("updated_at")),
                    "jobs": [],
                    "tests": [],
                    "errors": [],
                    "failure_category": None,
                    "cancellation_reason": None,
                }
                try:
                    item["jobs"] = jobs_for(repo, source["id"])
                    for job in item["jobs"]:
                        for step in job.get("steps", []):
                            step_name = clean(step.get("name"), 160)
                            if TEST_STEP_RE.search(step_name):
                                item["tests"].append((
                                    clean(job.get("name"), 100),
                                    step_name,
                                    step.get("conclusion") or step.get("status") or "?",
                                ))
                        if job.get("conclusion") in ("failure", "timed_out", "action_required"):
                            item["errors"].append((
                                clean(job.get("name"), 100),
                                job.get("conclusion"),
                                failed_log(repo, job["id"]),
                            ))
                except Exception as exc:
                    item["errors"].append((
                        "Job details unavailable", "collection_error", [clean(exc)]
                    ))
                if item["result"] in ("failure", "timed_out", "startup_failure", "action_required"):
                    item["failure_category"] = classify_failure(item)
                elif item["result"] == "cancelled":
                    item["cancellation_reason"] = cancellation_reason(item)
                section["runs"].append(item)
        except Exception as exc:
            section["error"] = clean(exc)
        section["runs"].sort(key=lambda run: run["created"] or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
        report["repos"].append(section)
    annotate_failure_resolution(report)
    return report

def counts(report):
    return Counter(run["result"] for repo in report["repos"] for run in repo["runs"])

def repo_counts(repo):
    return Counter(run["result"] for run in repo["runs"])

def latest_runs_by_repo(report):
    """Return the latest workflow execution per repository in this reporting window."""
    latest = []
    for repo in report["repos"]:
        runs = [run for run in repo["runs"] if run.get("created")]
        latest.append((repo, max(runs, key=lambda run: run["created"]) if runs else None))
    return latest

def is_failure_result(result):
    return result in ("failure", "timed_out", "startup_failure", "action_required")

def latest_repo_health(report):
    """Count the latest observed run per repository, including missing data."""
    health = Counter()
    for repo, run in latest_runs_by_repo(report):
        if repo.get("error"):
            health["collection_error"] += 1
        elif run is None:
            health["no_run"] += 1
        else:
            health[run.get("result") or "unknown"] += 1
    return health

def workflow_identity(run):
    """Stable workflow identity across display-name changes."""
    return run.get("workflow_id") or run.get("workflow_path") or run.get("name")

def annotate_failure_resolution(report):
    """A failure is resolved only by a later success on the same branch and workflow."""
    for repo in report["repos"]:
        for run in repo["runs"]:
            if not is_failure_result(run.get("result")):
                continue
            later_success = next((
                candidate for candidate in repo["runs"]
                if candidate.get("result") == "success"
                and workflow_identity(candidate) == workflow_identity(run)
                and candidate.get("branch") == run.get("branch")
                and candidate.get("created") and run.get("created")
                and candidate["created"] > run["created"]
            ), None)
            run["resolution_status"] = "resolved" if later_success else "unresolved"
            run["resolved_by_url"] = later_success.get("url") if later_success else None
            run["resolved_by_id"] = later_success.get("id") if later_success else None

def commit_validation_metrics(report):
    """Collapse push/PR executions for the same repo, workflow and commit."""
    groups = defaultdict(list)
    for repo in report["repos"]:
        for run in repo["runs"]:
            if run.get("sha"):
                groups[(repo["name"], workflow_identity(run), run["sha"])].append(run)
    return len(groups), sum(max(0, len(items) - 1) for items in groups.values())

def failure_disposition(report):
    result = Counter()
    for repo in report["repos"]:
        for run in repo["runs"]:
            if is_failure_result(run.get("result")):
                result[run.get("resolution_status", "unresolved")] += 1
    return result

def summary(report):
    c = counts(report)
    total = sum(c.values())
    failures = sum(c[x] for x in ("failure", "timed_out", "startup_failure", "action_required"))
    completed = c["success"] + failures
    test_steps = Counter(result for repo in report["repos"] for run in repo["runs"] for _, _, result in run["tests"])
    branch_counts = Counter(run["branch_type"] for repo in report["repos"] for run in repo["runs"])
    branch_results = {
        kind: Counter(
            run["result"]
            for repo in report["repos"]
            for run in repo["runs"]
            if run["branch_type"] == kind
        )
        for kind in ("primary", "validation", "other")
    }
    latest_health = latest_repo_health(report)
    latest_counts = Counter(run["result"] for _, run in latest_runs_by_repo(report) if run)
    unique_commits, duplicate_event_runs = commit_validation_metrics(report)
    dispositions = failure_disposition(report)
    latest_known = {"success", "failure", "timed_out", "startup_failure", "action_required",
                    "cancelled", "in_progress", "queued"}
    return {
        "total": total,
        "success": c["success"],
        "failure": failures,
        "failed": c["failure"],
        "timed_out": c["timed_out"],
        "startup_failure": c["startup_failure"],
        "action_required": c["action_required"],
        "cancelled": c["cancelled"],
        "cancelled_with_failed_jobs": sum(
            1 for repo in report["repos"] for run in repo["runs"]
            if run.get("result") == "cancelled"
            and any(job.get("conclusion") in ("failure", "timed_out", "action_required")
                    for job in run.get("jobs", []))
        ),
        "in_progress": c["in_progress"],
        "queued": c["queued"],
        "skipped": c["skipped"],
        "other": total - c["success"] - failures - c["cancelled"] - c["in_progress"] - c["queued"] - c["skipped"],
        "primary_branch_runs": branch_counts["primary"],
        "validation_branch_runs": branch_counts["validation"],
        "other_branch_runs": branch_counts["other"],
        "primary_branch_success": branch_results["primary"]["success"],
        "primary_branch_failure": sum(branch_results["primary"][x] for x in ("failure", "timed_out", "startup_failure", "action_required")),
        "primary_branch_cancelled": branch_results["primary"]["cancelled"],
        "validation_branch_success": branch_results["validation"]["success"],
        "validation_branch_failure": sum(branch_results["validation"][x] for x in ("failure", "timed_out", "startup_failure", "action_required")),
        "validation_branch_cancelled": branch_results["validation"]["cancelled"],
        "other_branch_success": branch_results["other"]["success"],
        "other_branch_failure": sum(branch_results["other"][x] for x in ("failure", "timed_out", "startup_failure", "action_required")),
        "other_branch_cancelled": branch_results["other"]["cancelled"],
        "success_rate": round(100 * c["success"] / completed, 1) if completed else 0.0,
        "unique_commit_validations": unique_commits,
        "duplicate_event_runs": duplicate_event_runs,
        "resolved_failures": dispositions["resolved"],
        "unresolved_failures": dispositions["unresolved"],
        "repositories_total": len(report["repos"]),
        "latest_repo_success": latest_counts["success"],
        "latest_repo_failure": sum(latest_counts[x] for x in ("failure", "timed_out", "startup_failure", "action_required")),
        "latest_repo_cancelled": latest_counts["cancelled"],
        "latest_repo_active": latest_counts["in_progress"] + latest_counts["queued"],
        "latest_repo_no_run": latest_health["no_run"],
        "latest_repo_collection_error": latest_health["collection_error"],
        "latest_repo_other": sum(v for k, v in latest_health.items() if k not in latest_known),
        "test_steps": test_steps,
    }

def failure_groups(report):
    """Group failure causes while preserving whether a later run resolved them."""
    groups = Counter()
    for repo in report["repos"]:
        for run in repo["runs"]:
            if run["failure_category"]:
                disposition = run.get("resolution_status", "unresolved")
                groups[(repo["name"], run["branch_type"], run["failure_category"], disposition)] += 1
    return sorted(groups.items(), key=lambda item: (-item[1], item[0]))

def cancellation_groups(report):
    groups = Counter()
    for repo in report["repos"]:
        for run in repo["runs"]:
            if run["result"] == "cancelled":
                reason = run["cancellation_reason"] or "Cancellation reason unavailable"
                if "failed job(s)" in reason:
                    label = "Cancelled with failed job"
                elif "before" in reason and "job started" in reason:
                    label = "Cancelled before job start"
                elif "Interrupted during step" in reason:
                    label = "Cancelled during a step"
                else:
                    label = "Cancelled after job start"
                groups[(run["branch_type"], label)] += 1
    return groups

def when(value):
    return value.astimezone(TZ).strftime("%d %b %Y %I:%M %p IST") if value else "Unknown"

def duration(run):
    if not run.get("started") or not run.get("updated"):
        return "—"
    seconds = max(0, int((run["updated"] - run["started"]).total_seconds()))
    return f"{seconds // 60}m {seconds % 60}s"

def build_docx(report, path):
    d = Document()
    sec = d.sections[0]
    sec.top_margin = Inches(.55)
    sec.bottom_margin = Inches(.55)
    d.styles["Normal"].font.name = "Aptos"
    d.styles["Normal"].font.size = Pt(9)

    heading = d.add_heading("Daily GitHub Actions Report", 0)
    heading.alignment = 1
    d.add_paragraph(f"Generated: {when(report['generated_at'])}")
    d.add_paragraph(f"Reporting window: {when(report['start'])} to {when(report['end'])}")
    d.add_paragraph(f"Repositories monitored: {len(report['repos'])}")

    s = summary(report)
    d.add_heading("1. Executive summary", 1)
    table = d.add_table(rows=1, cols=2)
    table.style = "Light Shading Accent 1"
    table.rows[0].cells[0].text = "Measure"
    table.rows[0].cells[1].text = "Value"
    d.add_paragraph(
        f"Latest observed run per repository: {s['latest_repo_success']}/{s['repositories_total']} passed; "
        f"{s['latest_repo_failure']} failed; {s['latest_repo_cancelled']} cancelled; "
        f"{s['latest_repo_active']} active; {s['latest_repo_no_run']} had no run in this window; "
        f"{s['latest_repo_collection_error']} had collection errors."
    )
    d.add_paragraph(
        f"Historical activity in this {report['hours']}-hour window: {s['total']} workflow executions, "
        f"{s['success']} successful, {s['failure']} failed/timeouts, {s['cancelled']} cancelled. "
        f"Of the historical failures, {s['resolved_failures']} were followed by a later success on the "
        f"same branch and workflow; {s['unresolved_failures']} remain unresolved."
    )
    values = [
        ("Historical workflow executions", s["total"]),
        ("Successful executions", s["success"]),
        ("Failed / timed-out / startup-failed executions (raw)", s["failure"]),
        ("Cancelled executions (separate from failures)", s["cancelled"]),
        ("Cancelled runs containing failed jobs", s["cancelled_with_failed_jobs"]),
        ("In progress", s["in_progress"]),
        ("Queued", s["queued"]),
        ("Skipped", s["skipped"]),
        ("Other / neutral / unclassified", s["other"]),
        ("Success rate of completed non-cancelled executions", f"{s['success_rate']}%"),
        ("Historical failures later followed by success", s["resolved_failures"]),
        ("Historical failures still unresolved", s["unresolved_failures"]),
        ("Unique repo/workflow/commit validations", s["unique_commit_validations"]),
        ("Additional same-commit event executions", s["duplicate_event_runs"]),
        ("Primary branch executions (develop/main)", s["primary_branch_runs"]),
        ("CI/test branch executions", s["validation_branch_runs"]),
        ("Other branch executions", s["other_branch_runs"]),
    ]
    for label, value in values:
        cells = table.add_row().cells
        cells[0].text = str(label)
        cells[1].text = str(value)

    d.add_heading("2. Latest repository health (one latest run per repository)", 1)
    latest_table = d.add_table(rows=1, cols=4)
    latest_table.style = "Light Shading Accent 1"
    for cell, label in zip(latest_table.rows[0].cells, ("Repository", "Latest result", "Branch / event", "Created")):
        cell.text = label
    for repo, run in latest_runs_by_repo(report):
        cells = latest_table.add_row().cells
        cells[0].text = repo["name"]
        cells[1].text = run["result"] if run else ("collection error" if repo["error"] else "no runs")
        cells[2].text = f"{run['branch']} / {run['event']}" if run else "—"
        cells[3].text = when(run["created"]) if run else "—"

    d.add_heading("3. Historical branch activity breakdown", 1)
    branch_table = d.add_table(rows=1, cols=5)
    branch_table.style = "Light Shading Accent 1"
    for cell, label in zip(branch_table.rows[0].cells, ("Branch class", "Runs", "Passed", "Failed", "Cancelled")):
        cell.text = label
    for label, prefix, count_key in (
        ("Primary (develop/main)", "primary_branch", "primary_branch_runs"),
        ("CI/test branches", "validation_branch", "validation_branch_runs"),
        ("Other branches", "other_branch", "other_branch_runs"),
    ):
        cells = branch_table.add_row().cells
        cells[0].text = label
        cells[1].text = str(s[count_key])
        cells[2].text = str(s[f"{prefix}_success"])
        cells[3].text = str(s[f"{prefix}_failure"])
        cells[4].text = str(s[f"{prefix}_cancelled"])

    d.add_heading("4. Historical repository run totals", 1)
    table = d.add_table(rows=1, cols=7)
    table.style = "Light Shading Accent 1"
    for cell, label in zip(table.rows[0].cells, ("Repository", "Runs", "CI/test", "Passed", "Failed", "Cancelled", "Latest result")):
        cell.text = label
    for repo in report["repos"]:
        c = repo_counts(repo)
        latest = repo["runs"][0]["result"] if repo["runs"] else ("collection error" if repo["error"] else "no runs")
        cells = table.add_row().cells
        cells[0].text = repo["name"]
        cells[1].text = str(sum(c.values()))
        cells[2].text = str(sum(run["branch_type"] == "validation" for run in repo["runs"]))
        cells[3].text = str(c["success"])
        cells[4].text = str(sum(c[x] for x in ("failure", "timed_out", "startup_failure", "action_required")))
        cells[5].text = str(c["cancelled"])
        cells[6].text = str(latest)

    d.add_heading("5. Historical failure analysis", 1)
    groups = failure_groups(report)
    if not groups:
        d.add_paragraph("No failed workflow runs were recorded in this reporting window.")
    else:
        table = d.add_table(rows=1, cols=5)
        table.style = "Light Shading Accent 1"
        for cell, label in zip(table.rows[0].cells, ("Repository", "Branch type", "Failure category", "Disposition", "Runs")):
            cell.text = label
        for (repo, branch_kind, category, disposition), count in groups:
            cells = table.add_row().cells
            cells[0].text, cells[1].text, cells[2].text, cells[3].text, cells[4].text = (
                repo, branch_kind, category.replace("_", " "), disposition, str(count)
            )

    d.add_heading("6. Cancellation analysis (separate from failures)", 1)
    cancelled = cancellation_groups(report)
    if not cancelled:
        d.add_paragraph("No cancelled runs were recorded.")
    else:
        d.add_paragraph("Cancellation is reported separately from test failure. GitHub's run API does not disclose who cancelled a run or the exact reason.")
        for (branch_kind, reason), count in cancelled.items():
            d.add_paragraph(f"{branch_kind} branch — {reason}: {count}", style="List Bullet")

    d.add_heading("7. Test and quality-step signals", 1)
    if s["test_steps"]:
        for result, count in sorted(s["test_steps"].items()):
            d.add_paragraph(f"{result}: {count} workflow steps", style="List Bullet")
    else:
        d.add_paragraph("No steps matching the test/quality naming rules were found.")

    d.add_heading("8. Run details and diagnostics", 1)
    for repo in report["repos"]:
        d.add_heading(repo["name"], 2)
        if repo["error"]:
            d.add_paragraph("Collection error: " + repo["error"])
            continue
        if not repo["runs"]:
            d.add_paragraph("No workflow runs created in this reporting window.")
            continue
        for run in repo["runs"]:
            d.add_heading(f"{run['name']} — {str(run['result']).upper()}", 3)
            d.add_paragraph(
                f"Run #{run['id']} | {run['event']} | {run['branch']} ({run['branch_type']}) | {run['sha']} | "
                f"{when(run['created'])} | Duration: {duration(run)}"
            )
            d.add_paragraph(run["url"])
            if run["tests"]:
                for job, step, result in run["tests"]:
                    d.add_paragraph(f"{job} — {step}: {result}", style="List Bullet")
            if run["failure_category"]:
                d.add_paragraph("Classified failure: " + run["failure_category"].replace("_", " "))
                d.add_paragraph("Disposition: " + run.get("resolution_status", "unresolved"))
                if run.get("resolved_by_url"):
                    d.add_paragraph("Later successful run: " + run["resolved_by_url"])
            if run["cancellation_reason"]:
                d.add_paragraph(run["cancellation_reason"])
            for job, result, lines in run["errors"]:
                d.add_paragraph(f"{job} — {result}", style="List Bullet")
                for line in lines[:12]:
                    d.add_paragraph(line)

    d.add_paragraph(
        "Important: workflow-step totals are not individual test-case totals. Exact test-case "
        "pass/fail counts require source repositories to publish JUnit, TRX, or Playwright result artifacts. "
        "Cancellation actors/reasons are not exposed by the GitHub Actions run API."
    )
    d.save(path)

def build_pdf(report, path):
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="TinyReport", parent=styles["BodyText"], fontSize=7, leading=9))
    styles.add(ParagraphStyle(name="SmallReport", parent=styles["BodyText"], fontSize=8, leading=10))
    story = [
        Paragraph("Daily GitHub Actions Report", styles["Title"]),
        Paragraph(f"Generated: {html.escape(when(report['generated_at']))}", styles["BodyText"]),
        Paragraph(f"Window: {html.escape(when(report['start']))} to {html.escape(when(report['end']))}", styles["BodyText"]),
        Paragraph(f"Repositories monitored: {len(report['repos'])}", styles["BodyText"]),
        Spacer(1, 4 * mm),
        Paragraph("1. Executive summary", styles["Heading1"]),
    ]
    s = summary(report)
    story += [
        Paragraph(
            html.escape(
                f"Latest observed run per repository: {s['latest_repo_success']}/{s['repositories_total']} passed; "
                f"{s['latest_repo_failure']} failed; {s['latest_repo_cancelled']} cancelled; "
                f"{s['latest_repo_active']} active; {s['latest_repo_no_run']} had no run in this window; "
                f"{s['latest_repo_collection_error']} collection errors."
            ), styles["BodyText"]
        ),
        Spacer(1, 2 * mm),
        Paragraph(
            html.escape(
                f"Historical activity in this {report['hours']}-hour window: {s['total']} workflow executions "
                f"({s['success']} successful, {s['failure']} failed/timeouts, {s['cancelled']} cancelled). "
                f"Historical failures later followed by success: {s['resolved_failures']}; "
                f"still unresolved: {s['unresolved_failures']}."
            ), styles["BodyText"]
        ),
        Spacer(1, 4 * mm),
    ]
    rows = [
        ["Historical activity measure", "Value"],
        ["Total workflow executions", str(s["total"])],
        ["Successful executions", str(s["success"])],
        ["Failed / timed-out / startup-failed executions (raw)", str(s["failure"])],
        ["Cancelled executions (separate from failures)", str(s["cancelled"])],
        ["Cancelled runs containing failed jobs", str(s["cancelled_with_failed_jobs"])],
        ["In progress", str(s["in_progress"])],
        ["Queued", str(s["queued"])],
        ["Skipped", str(s["skipped"])],
        ["Other / neutral / unclassified", str(s["other"])],
        ["Success rate of completed non-cancelled executions", f"{s['success_rate']}%"],
        ["Historical failures later followed by success", str(s["resolved_failures"])],
        ["Historical failures still unresolved", str(s["unresolved_failures"])],
        ["Unique repo/workflow/commit validations", str(s["unique_commit_validations"])],
        ["Additional same-commit event executions", str(s["duplicate_event_runs"])],
        ["Primary branch executions (develop/main)", str(s["primary_branch_runs"])],
        ["CI/test branch executions", str(s["validation_branch_runs"])],
        ["Other branch executions", str(s["other_branch_runs"])],
    ]
    table = Table(rows, colWidths=[115 * mm, 35 * mm], repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#243B53")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), .35, colors.grey),
        ("PADDING", (0, 0), (-1, -1), 5),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
    ]))
    story += [table, Spacer(1, 4 * mm), Paragraph("2. Latest repository health (one latest run per repository)", styles["Heading1"])]
    latest_rows = [["Repository", "Latest result", "Branch / event", "Created"]]
    for repo, run in latest_runs_by_repo(report):
        latest_rows.append([
            repo["name"].replace("REFUGEE-SYSTEM/", ""),
            run["result"] if run else ("collection error" if repo["error"] else "no runs"),
            f"{run['branch']} / {run['event']}" if run else "—",
            when(run["created"]) if run else "—",
        ])
    latest_table = Table(latest_rows, colWidths=[48 * mm, 30 * mm, 60 * mm, 35 * mm], repeatRows=1)
    latest_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#D9E2EC")),
        ("GRID", (0, 0), (-1, -1), .3, colors.grey),
        ("FONTSIZE", (0, 0), (-1, -1), 7),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    story += [latest_table, Spacer(1, 6), Paragraph("3. Historical branch activity breakdown", styles["Heading1"])]
    branch_rows = [["Branch class", "Runs", "Passed", "Failed", "Cancelled"]]
    for label, prefix, count_key in (
        ("Primary (develop/main)", "primary_branch", "primary_branch_runs"),
        ("CI/test branches", "validation_branch", "validation_branch_runs"),
        ("Other branches", "other_branch", "other_branch_runs"),
    ):
        branch_rows.append([
            label, str(s[count_key]), str(s[f"{prefix}_success"]),
            str(s[f"{prefix}_failure"]), str(s[f"{prefix}_cancelled"]),
        ])
    branch_table = Table(branch_rows, colWidths=[66 * mm, 22 * mm, 22 * mm, 22 * mm, 22 * mm], repeatRows=1)
    branch_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#243B53")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#CBD5E1")),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    story += [branch_table, Spacer(1, 8)]
    story.append(Paragraph("4. Historical repository run totals", styles["Heading1"]))

    rows = [["Repository", "Runs", "CI/test", "Pass", "Fail", "Cancel", "Latest"]]
    for repo in report["repos"]:
        c = repo_counts(repo)
        latest = repo["runs"][0]["result"] if repo["runs"] else ("collection error" if repo["error"] else "no runs")
        rows.append([
            repo["name"].replace("REFUGEE-SYSTEM/", ""),
            str(sum(c.values())),
            str(sum(run["branch_type"] == "validation" for run in repo["runs"])),
            str(c["success"]),
            str(sum(c[x] for x in ("failure", "timed_out", "startup_failure", "action_required"))),
            str(c["cancelled"]), str(latest),
        ])
    table = Table(rows, colWidths=[44 * mm, 12 * mm, 16 * mm, 12 * mm, 14 * mm, 16 * mm, 32 * mm], repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#D9E2EC")),
        ("GRID", (0, 0), (-1, -1), .3, colors.grey),
        ("FONTSIZE", (0, 0), (-1, -1), 7),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    story += [table, Spacer(1, 4 * mm), Paragraph("5. Historical failure analysis", styles["Heading1"])]

    groups = failure_groups(report)
    if groups:
        rows = [["Repository", "Branch type", "Category", "Disposition", "Runs"]]
        rows += [[repo.replace("REFUGEE-SYSTEM/", ""), branch_kind, category.replace("_", " "), disposition, str(count)]
                 for (repo, branch_kind, category, disposition), count in groups]
        table = Table(rows, colWidths=[42 * mm, 22 * mm, 48 * mm, 28 * mm, 14 * mm], repeatRows=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#D9E2EC")),
            ("GRID", (0, 0), (-1, -1), .3, colors.grey),
            ("FONTSIZE", (0, 0), (-1, -1), 7),
        ]))
        story.append(table)
    else:
        story.append(Paragraph("No failed workflow runs were recorded.", styles["BodyText"]))

    story += [Spacer(1, 3 * mm), Paragraph("6. Cancellation analysis (separate from failures)", styles["Heading1"])]
    cancelled = cancellation_groups(report)
    if cancelled:
        for (branch_kind, reason), count in cancelled.items():
            story.append(Paragraph(f"{html.escape(branch_kind)} branch — {html.escape(reason)}: {count}", styles["SmallReport"]))
        story.append(Paragraph(
            "GitHub's run API does not disclose the cancellation actor or exact reason. "
            "Cancelled runs are not counted as test failures.", styles["TinyReport"]
        ))
    else:
        story.append(Paragraph("No cancelled runs were recorded.", styles["BodyText"]))

    story += [Spacer(1, 3 * mm), Paragraph("7. Test and quality-step signals", styles["Heading1"])]
    if s["test_steps"]:
        for result, count in sorted(s["test_steps"].items()):
            story.append(Paragraph(f"{html.escape(result)}: {count} workflow steps", styles["SmallReport"]))
    else:
        story.append(Paragraph("No steps matching the test/quality naming rules were found.", styles["BodyText"]))

    story += [Spacer(1, 3 * mm), Paragraph("8. Run details and diagnostics", styles["Heading1"])]
    for repo in report["repos"]:
        story.append(Paragraph(html.escape(repo["name"]), styles["Heading2"]))
        if repo["error"]:
            story.append(Paragraph("Collection error: " + html.escape(repo["error"]), styles["SmallReport"]))
            continue
        if not repo["runs"]:
            story.append(Paragraph("No workflow runs created in this reporting window.", styles["SmallReport"]))
            continue
        for run in repo["runs"]:
            block = [
                Paragraph(html.escape(f"{run['name']} — {str(run['result']).upper()}"), styles["Heading3"]),
                Paragraph(html.escape(
                    f"Run #{run['id']} | {run['event']} | {run['branch']} ({run['branch_type']}) | {run['sha']} | "
                    f"{when(run['created'])} | Duration: {duration(run)}"
                ), styles["TinyReport"]),
                Paragraph(
                    f'<link href="{html.escape(run["url"], quote=True)}" color="blue">Open workflow run</link>',
                    styles["TinyReport"],
                ),
            ]
            if run["failure_category"]:
                block.append(Paragraph(
                    "Failure category: " + html.escape(run["failure_category"].replace("_", " ")),
                    styles["SmallReport"],
                ))
                block.append(Paragraph(
                    "Disposition: " + html.escape(run.get("resolution_status", "unresolved")),
                    styles["SmallReport"],
                ))
                if run.get("resolved_by_url"):
                    block.append(Paragraph(
                        f'<link href="{html.escape(run["resolved_by_url"], quote=True)}" color="blue">Later successful run</link>',
                        styles["TinyReport"],
                    ))
            if run["cancellation_reason"]:
                block.append(Paragraph(html.escape(run["cancellation_reason"]), styles["SmallReport"]))
            for job, step, result in run["tests"]:
                block.append(Paragraph(html.escape(f"Quality step: {job} — {step}: {result}"), styles["TinyReport"]))
            for job, result, lines in run["errors"]:
                block.append(Paragraph(html.escape(f"{job} — {result}"), styles["SmallReport"]))
                for line in lines[:10]:
                    block.append(Paragraph(html.escape(line), styles["TinyReport"]))
            story += block + [Spacer(1, 3 * mm)]

    story.append(Paragraph(
        "Workflow-step counts are not individual test-case counts. Exact test totals require JUnit, TRX, "
        "or Playwright result artifacts. Cancellation actors/reasons are not exposed by GitHub's run API.",
        styles["TinyReport"],
    ))
    SimpleDocTemplate(
        str(path), pagesize=A4, rightMargin=12 * mm, leftMargin=12 * mm,
        topMargin=12 * mm, bottomMargin=12 * mm,
    ).build(story)

def email_body(report):
    s = summary(report)
    return (
        "CURRENT HEALTH — latest observed run per repository in this reporting window\n"
        f"Repositories: {s['repositories_total']} | Passed: {s['latest_repo_success']} | "
        f"Failed: {s['latest_repo_failure']} | Cancelled: {s['latest_repo_cancelled']} | "
        f"Active: {s['latest_repo_active']} | No run: {s['latest_repo_no_run']} | "
        f"Collection errors: {s['latest_repo_collection_error']}\n\n"
        f"HISTORICAL ACTIVITY — last {report['hours']} hours\n"
        f"Workflow executions: {s['total']} | Success: {s['success']} | "
        f"Failed/timeouts: {s['failure']} | Cancelled: {s['cancelled']} "
        f"(including {s['cancelled_with_failed_jobs']} with failed jobs) | "
        f"In progress: {s['in_progress']} | Queued: {s['queued']} | Skipped: {s['skipped']}\n"
        f"Failure disposition: {s['resolved_failures']} historical failures were followed by a later "
        f"success on the same branch/workflow; {s['unresolved_failures']} remain unresolved.\n"
        f"Unique repo/workflow/commit validations: {s['unique_commit_validations']} | "
        f"Additional same-commit event executions: {s['duplicate_event_runs']}\n\n"
        "Interpretation: historical failed runs remain in activity totals even when a later run passes. "
        "Use the latest-repository section to assess the most recent observed CI result. "
        "Cancelled runs are separate from failures. Workflow-step totals are not individual test-case totals. "
        "GitHub does not expose the cancellation initiator or exact reason."
    )

def send(pdf, docx, report):
    s = summary(report)
    msg = EmailMessage()
    latest_health = (
        f"{s['latest_repo_success']}/{s['repositories_total']} latest repos passed; "
        f"{s['latest_repo_failure']} latest failures; {s['unresolved_failures']} unresolved historical failures"
    )
    msg["Subject"] = (
        f"Daily CI health — {latest_health} — {report['end'].strftime('%d %b %Y')} IST"
    )
    msg["From"] = MAIL_USER
    msg["To"] = TO
    msg.set_content(
        f"Window: {when(report['start'])} – {when(report['end'])}\n\n"
        + email_body(report)
        + "\n\nSee the attached PDF/DOCX for per-repository details, diagnostic excerpts and workflow links."
    )
    for file_path, subtype in (
        (pdf, "pdf"),
        (docx, "vnd.openxmlformats-officedocument.wordprocessingml.document"),
    ):
        msg.add_attachment(
            Path(file_path).read_bytes(), maintype="application", subtype=subtype,
            filename=Path(file_path).name,
        )
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as smtp:
        smtp.login(MAIL_USER, MAIL_PASS)
        smtp.send_message(msg)

def json_safe(report):
    def convert(value):
        if isinstance(value, datetime):
            return value.isoformat()
        if isinstance(value, dict):
            return {key: convert(item) for key, item in value.items()}
        if isinstance(value, list):
            return [convert(item) for item in value]
        if isinstance(value, tuple):
            return [convert(item) for item in value]
        return value
    return convert(report)

def main():
    report = collect()
    stamp = report["end"].strftime("%Y%m%d-%H%M%S")
    pdf = OUT / f"daily-ci-report-{stamp}.pdf"
    docx = OUT / f"daily-ci-report-{stamp}.docx"
    json_path = OUT / f"daily-ci-report-{stamp}.json"
    build_pdf(report, pdf)
    build_docx(report, docx)
    json_path.write_text(json.dumps(json_safe(report), indent=2), encoding="utf-8")
    send(pdf, docx, report)
    s = summary(report)
    print(
        f"EMAIL_SENT recipient={TO} repos={len(report['repos'])} runs={s['total']} "
        f"success={s['success']} failures={s['failed']} timeouts={s['timed_out']} "
        f"startup_failures={s['startup_failure']} cancelled={s['cancelled']} "
        f"primary_branch_runs={s['primary_branch_runs']} validation_branch_runs={s['validation_branch_runs']} "
        f"primary_pass={s['primary_branch_success']} primary_fail={s['primary_branch_failure']} "
        f"validation_pass={s['validation_branch_success']} validation_fail={s['validation_branch_failure']}"
    )
    for repo in report["repos"]:
        c = repo_counts(repo)
        print(
            f"REPO {repo['name']}: runs={sum(c.values())} success={c['success']} "
            f"failed={sum(c[x] for x in ('failure','timed_out','startup_failure','action_required'))} "
            f"cancelled={c['cancelled']}"
            + (f" ERROR={repo['error']}" if repo["error"] else "")
        )

if __name__ == "__main__":
    main()
