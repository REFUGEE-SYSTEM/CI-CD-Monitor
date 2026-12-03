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

1. Executive summary separates raw workflow executions from unique repository/workflow/commit validations and calls out same-commit push/PR duplicates.
2. Latest repository health shows the newest run for each repository in the reporting window, including branch, event, result and timestamp.
3. Historical run totals remain available by repository and branch class, so past failures do not masquerade as current health.
4. Failure analysis groups diagnostic causes and marks each failure as later-resolved only when a subsequent successful run exists on the same branch and workflow. Failures without a later success remain unresolved.
5. Cancellation analysis is separate from failures. The GitHub Actions API does not expose the cancellation actor or exact reason; the report states this limitation rather than guessing.
6. Test and quality workflow-step outcomes are reported as workflow-step signals, not individual test-case counts.
7. Run-level details include commit, branch, event, duration, links, failure disposition and redacted diagnostic excerpts.

Exact individual test-case totals require source workflows to publish JUnit, TRX or Playwright result artifacts. A count of workflow steps is not presented as a count of test cases.

## Safety

This repository only reads GitHub Actions data. It does not change monitored application repositories or merge pull requests.

## PBMS validation work

The comprehensive PBMS test suite and the fixes found during full-stack validation are tracked in [REFUGEE_PBMS PR #1](https://github.com/REFUGEE-SYSTEM/REFUGEE_PBMS/pull/1). The central report collects its workflow runs alongside the other six repositories.
