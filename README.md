# REFUGEE-SYSTEM CI/CD Monitor

Central daily GitHub Actions reporting for seven repositories:

1. Refugee-Dashboard
2. Staff-Portal-Hub
3. Superset-Dashboard
4. Refugee-Registry
5. Refugee-SPAR
6. Refugee-G2P-Bridge
7. REFUGEE_PBMS

## Schedule

Every day at 11:00 AM India time (Asia/Kolkata), using cron `30 5 * * *` UTC. A manual `workflow_dispatch` trigger is also enabled.

## Secrets

Configure organization Actions secrets and grant this repository access to them:

- `REPORT_GITHUB_TOKEN`: fine-grained PAT with Actions: Read-only and Metadata: Read-only on all seven monitored repositories.
- `GMAIL_APP_PASSWORD`: Google App Password for the sender account.
- `GMAIL_USERNAME` is optional; if omitted, sender defaults to `kumarangad91289@gmail.com`.

The recipient is `kumarangad91289@gmail.com`.

## Report structure

The workflow generates a combined PDF and DOCX, emails both, and uploads the reports plus a machine-readable JSON snapshot as a 30-day artifact. Reports include:

1. Executive summary with total, success, failure/timeout, cancellation, queued, skipped and in-progress runs.
2. Per-repository health table and latest status.
3. Failure categories grouped by repository (dependency/import, configuration, image pull, service readiness, API contract, assertion, timeout, and other).
4. Cancellation analysis kept separate from failures. The GitHub Actions API does not expose the cancellation actor or exact reason; the report says so rather than guessing.
5. Test and quality workflow-step outcomes.
6. Run-level details, commit, branch, event, duration, links and redacted diagnostic excerpts.

Exact individual test-case totals require source workflows to publish JUnit, TRX or Playwright result artifacts. A count of workflow steps is not presented as a count of test cases.

## Safety

This repository only reads GitHub Actions data. It does not change monitored application repositories or merge pull requests.
