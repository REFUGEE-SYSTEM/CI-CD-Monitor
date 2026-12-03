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

The workflow generates a combined PDF and DOCX, emails both, and uploads the reports plus a machine-readable JSON snapshot as a 30-day artifact. Pushes to this repository run validation only; the report is emailed by the daily schedule or a manual workflow dispatch. The report now follows a current-health-first structure:

1. **Current repository health first:** the latest observed run per repository in the reporting window, with passed, failed, cancelled, active, no-run and collection-error counts. This is the quickest signal for the latest CI state across the seven repositories.
2. **Historical activity separately:** total workflow executions and their outcomes for the full reporting window. Historical failed runs remain visible in the activity totals even when later fixed.
3. **Failure disposition:** failures are grouped by repository, branch and diagnostic category, with each marked as later-resolved only when a subsequent successful run exists on the same branch and workflow. Unresolved failures are called out separately.
4. **Cancellation analysis:** cancellations are separate from run failures. A cancelled run that contains a failed job is explicitly flagged as "cancelled with failed job" rather than hiding that job failure or double-counting the run. If no job started, the report says so; GitHub does not expose the cancellation initiator or exact reason, so the report does not guess.
5. **Validation volume:** unique repository/workflow/commit validations and additional same-commit event executions are shown to expose duplicate push/PR checks.
6. **Test and quality workflow-step outcomes:** these are workflow-step signals, not individual test-case counts. Exact case totals require JUnit, TRX or Playwright result artifacts.
7. **Run-level diagnostics:** commit, branch, event, duration, links, failure disposition and redacted diagnostic excerpts.

Exact individual test-case totals require source workflows to publish JUnit, TRX or Playwright result artifacts. A count of workflow steps is not presented as a count of test cases.

## Safety

This repository only reads GitHub Actions data. It does not change monitored application repositories or merge pull requests.

## PBMS validation work

The comprehensive PBMS test suite and the fixes found during full-stack validation are tracked in [REFUGEE_PBMS PR #1](https://github.com/REFUGEE-SYSTEM/REFUGEE_PBMS/pull/1). The central report collects its workflow runs alongside the other six repositories.
