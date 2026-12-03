# REFUGEE-SYSTEM CI/CD Monitor

Central daily GitHub Actions reporting for six repositories:
- Refugee-Dashboard
- Staff-Portal-Hub
- Superset-Dashboard
- Refugee-Registry
- Refugee-SPAR
- Refugee-G2P-Bridge

REFUGEE_PBMS is intentionally excluded for now and can be added later.

## Schedule
Every day at 11:00 AM India time (Asia/Kolkata), using cron `30 5 * * *` UTC. A manual `workflow_dispatch` trigger is also enabled.

## Secrets
Configure organization Actions secrets and grant this repository access to them:
- `REPORT_GITHUB_TOKEN`: fine-grained PAT with Actions: Read-only and Metadata: Read-only on all six monitored repositories.
- `GMAIL_APP_PASSWORD`: Google App Password for the sender account.
- `GMAIL_USERNAME` is optional; if omitted, sender defaults to `kumarangad91289@gmail.com`.

The recipient is fixed as `kumarangad91289@gmail.com`.

## Contents
The workflow generates a combined PDF and DOCX, emails both, and uploads both as a 30-day artifact. Reports contain run-level status, branch, event, commit, job results, test/quality step results, and redacted failure/cancellation log excerpts. Exact individual test-case totals require source workflows to publish JUnit/TRX/Playwright result files.

This repository only reads GitHub Actions data. It does not change monitored repositories or merge PRs.
