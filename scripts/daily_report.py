#!/usr/bin/env python3
"""Daily consolidated GitHub Actions report for the REFUGEE-SYSTEM repositories."""
from __future__ import annotations
import html, os, re, smtplib, zipfile, io
from collections import Counter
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
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, KeepTogether

TOKEN = os.environ["GH_TOKEN"].strip()
MAIL_USER = os.environ["GMAIL_USERNAME"].strip()
MAIL_PASS = os.environ["GMAIL_APP_PASSWORD"].strip()
TO = os.environ.get("REPORT_TO", "kumarangad91289@gmail.com")
TZ = ZoneInfo(os.environ.get("REPORT_TIMEZONE", "Asia/Kolkata"))
HOURS = int(os.environ.get("REPORT_HOURS", "24"))
REPOS = [x.strip() for x in os.environ["REPOSITORIES"].replace("\n", "").split(",") if x.strip()]
OUT = Path("output"); OUT.mkdir(exist_ok=True)
S = requests.Session()
S.headers.update({"Authorization": f"Bearer {TOKEN}", "Accept": "application/vnd.github+json",
                  "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "refugee-system-ci-reporter"})

def parse_dt(v):
    return datetime.fromisoformat(v.replace("Z", "+00:00")) if v else None

def clean(v, limit=500):
    v = str(v or "")
    v = re.sub(r"(?i)(token|password|secret|authorization)(\s*[:=]\s*)\S+", r"\1\2[REDACTED]", v)
    v = re.sub(r"gh[pousr]_[A-Za-z0-9_]{20,}", "[REDACTED_TOKEN]", v)
    v = re.sub(r"(?i)Bearer\s+\S+", "Bearer [REDACTED]", v)
    return v[:limit]

def get(url, params=None):
    r = S.get(url, params=params, timeout=45)
    if r.status_code >= 400:
        raise RuntimeError(f"GitHub API {r.status_code}: {clean(r.text, 300)}")
    return r

def list_runs(repo, start, end):
    found = []
    for page in range(1, 11):
        data = get(f"https://api.github.com/repos/{repo}/actions/runs",
                   {"per_page": 100, "page": page, "created": f">={start.strftime('%Y-%m-%dT%H:%M:%SZ')}"}).json()
        batch = data.get("workflow_runs", [])
        for run in batch:
            created = parse_dt(run.get("created_at"))
            if created and start <= created <= end:
                found.append(run)
        if len(batch) < 100 or any(parse_dt(x.get("created_at")) and parse_dt(x["created_at"]) < start for x in batch):
            break
    return found

def jobs_for(repo, run_id):
    return get(f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/jobs",
               {"per_page": 100}).json().get("jobs", [])

def failed_log(repo, job_id):
    try:
        raw = get(f"https://api.github.com/repos/{repo}/actions/jobs/{job_id}/logs").content
        if raw[:2] == b"PK":
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                raw = "\n".join(z.read(n).decode("utf-8", "replace") for n in z.namelist() if not n.endswith("/")).encode()
        lines = raw.decode("utf-8", "replace").splitlines()
        rx = re.compile(r"error|failed|failure|timed out|timeout|exception|denied|cancelled|canceled", re.I)
        excerpt = []
        for i, line in enumerate(lines):
            if rx.search(line):
                for x in lines[max(0, i-1):min(len(lines), i+2)]:
                    x = clean(x, 300)
                    if x not in excerpt: excerpt.append(x)
                if len(excerpt) >= 24: break
        return excerpt[-24:] or [clean(x, 300) for x in lines[-8:]]
    except Exception as e:
        return [f"Log retrieval warning: {clean(e, 250)}"]

def collect():
    end = datetime.now(timezone.utc); start = end - timedelta(hours=HOURS)
    report = {"start": start.astimezone(TZ), "end": end.astimezone(TZ), "repos": []}
    for repo in REPOS:
        section = {"name": repo, "runs": [], "error": None}
        try:
            for run in list_runs(repo, start, end):
                item = {"id": run["id"], "name": clean(run.get("name") or run.get("path"), 150),
                        "event": run.get("event", "?"), "branch": clean(run.get("head_branch"), 80),
                        "sha": (run.get("head_sha") or "")[:8], "status": run.get("status"),
                        "result": run.get("conclusion") or run.get("status"), "url": run.get("html_url", ""),
                        "created": parse_dt(run.get("created_at")), "jobs": [], "tests": [], "errors": []}
                try:
                    item["jobs"] = jobs_for(repo, run["id"])
                    for job in item["jobs"]:
                        for step in job.get("steps", []):
                            name = clean(step.get("name"), 160)
                            if re.search(r"test|playwright|pytest|jest|vitest|lint|build|contract|smoke|e2e|coverage", name, re.I):
                                item["tests"].append((clean(job.get("name"), 100), name, step.get("conclusion") or step.get("status") or "?"))
                        if job.get("conclusion") in ("failure", "timed_out", "cancelled", "action_required"):
                            item["errors"].append((clean(job.get("name"), 100), job.get("conclusion"), failed_log(repo, job["id"])))
                except Exception as e:
                    item["errors"].append(("Job details unavailable", "collection_error", [clean(e)]))
                section["runs"].append(item)
        except Exception as e:
            section["error"] = clean(e)
        report["repos"].append(section)
    return report

def counts(report):
    c = Counter(x["result"] for r in report["repos"] for x in r["runs"])
    return c

def when(v):
    return v.astimezone(TZ).strftime("%d %b %Y %I:%M %p IST") if v else "Unknown"

def build_docx(report, path):
    d = Document(); sec = d.sections[0]
    sec.top_margin = Inches(.55); sec.bottom_margin = Inches(.55)
    d.styles["Normal"].font.name = "Aptos"; d.styles["Normal"].font.size = Pt(9)
    h = d.add_heading("Daily GitHub Actions Report", 0); h.alignment = 1
    d.add_paragraph(f"Window: {when(report['start'])} to {when(report['end'])}")
    c = counts(report); total = sum(c.values())
    d.add_heading("Executive summary", 1)
    t = d.add_table(rows=1, cols=2); t.style = "Light Shading Accent 1"
    t.rows[0].cells[0].text = "Status"; t.rows[0].cells[1].text = "Runs"
    for label, n in [("Total", total), ("Success", c["success"]), ("Failure / timeout", c["failure"]+c["timed_out"]),
                     ("Cancelled", c["cancelled"]), ("In progress", c["in_progress"]), ("Skipped", c["skipped"])]:
        cells = t.add_row().cells; cells[0].text=label; cells[1].text=str(n)
    for repo in report["repos"]:
        d.add_heading(repo["name"], 1)
        if repo["error"]: d.add_paragraph("COLLECTION ERROR: "+repo["error"]); continue
        if not repo["runs"]: d.add_paragraph("No workflow runs created in this reporting window."); continue
        for run in sorted(repo["runs"], key=lambda x:x["created"] or datetime.min.replace(tzinfo=timezone.utc), reverse=True):
            d.add_heading(f"{run['name']} — {str(run['result']).upper()}", 2)
            d.add_paragraph(f"Run #{run['id']} | {run['event']} | {run['branch']} | {run['sha']} | {when(run['created'])}")
            d.add_paragraph(run["url"])
            if run["jobs"]:
                jt=d.add_table(rows=1, cols=2); jt.style="Light List Accent 1"
                jt.rows[0].cells[0].text="Job"; jt.rows[0].cells[1].text="Conclusion"
                for j in run["jobs"]:
                    cells=jt.add_row().cells; cells[0].text=clean(j.get("name"),120); cells[1].text=str(j.get("conclusion") or j.get("status"))
            if run["tests"]:
                d.add_paragraph("Test / quality steps:")
                for job, step, result in run["tests"]: d.add_paragraph(f"{job} — {step}: {result}", style="List Bullet")
            for job, result, lines in run["errors"]:
                d.add_paragraph(f"{job} — {result}", style="List Bullet")
                for line in lines[:15]: d.add_paragraph(line)
    d.add_paragraph("Individual test-case totals are shown only when source workflows publish machine-readable test results. Otherwise, this report lists test-related workflow steps and available log excerpts.")
    d.save(path)

def build_pdf(report, path):
    styles=getSampleStyleSheet()
    styles.add(ParagraphStyle(name="Tiny", parent=styles["BodyText"], fontSize=7, leading=9))
    story=[Paragraph("Daily GitHub Actions Report", styles["Title"]),
           Paragraph(f"Window: {html.escape(when(report['start']))} to {html.escape(when(report['end']))}", styles["BodyText"]),
           Spacer(1,5*mm), Paragraph("Executive summary", styles["Heading1"])]
    c=counts(report)
    rows=[["Status","Runs"],["Total",str(sum(c.values()))],["Success",str(c["success"])],
          ["Failure / timeout",str(c["failure"]+c["timed_out"])],["Cancelled",str(c["cancelled"])],
          ["In progress",str(c["in_progress"])],["Skipped",str(c["skipped"])]]
    tab=Table(rows,colWidths=[90*mm,30*mm]); tab.setStyle(TableStyle([
        ("BACKGROUND",(0,0),(-1,0),colors.HexColor("#243B53")),("TEXTCOLOR",(0,0),(-1,0),colors.white),
        ("GRID",(0,0),(-1,-1),.4,colors.grey),("PADDING",(0,0),(-1,-1),5)]))
    story += [tab,Spacer(1,5*mm)]
    for repo in report["repos"]:
        story.append(Paragraph(html.escape(repo["name"]),styles["Heading1"]))
        if repo["error"]: story.append(Paragraph("COLLECTION ERROR: "+html.escape(repo["error"]),styles["BodyText"])); continue
        if not repo["runs"]: story.append(Paragraph("No workflow runs created in this reporting window.",styles["BodyText"])); continue
        for run in repo["runs"]:
            block=[Paragraph(html.escape(f"{run['name']} — {str(run['result']).upper()}"),styles["Heading2"]),
                   Paragraph(html.escape(f"Run #{run['id']} | {run['event']} | {run['branch']} | {run['sha']} | {when(run['created'])}"),styles["Tiny"]),
                   Paragraph(f'<link href="{html.escape(run["url"],quote=True)}" color="blue">Open workflow run</link>',styles["Tiny"])]
            if run["jobs"]:
                jr=[["Job","Conclusion"]]+[[clean(j.get("name"),90),str(j.get("conclusion") or j.get("status"))] for j in run["jobs"]]
                jt=Table(jr,colWidths=[110*mm,40*mm],repeatRows=1)
                jt.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#D9E2EC")),("GRID",(0,0),(-1,-1),.3,colors.grey),("FONTSIZE",(0,0),(-1,-1),7)]))
                block += [jt,Spacer(1,2*mm)]
            for job,step,result in run["tests"]:
                block.append(Paragraph(html.escape(f"Test step: {job} — {step}: {result}"),styles["Tiny"]))
            for job,result,lines in run["errors"]:
                block.append(Paragraph(html.escape(f"Failure: {job} — {result}"),styles["Tiny"]))
                for line in lines[:12]: block.append(Paragraph(html.escape(line),styles["Tiny"]))
            story += [KeepTogether(block),Spacer(1,4*mm)]
    story.append(Paragraph("Exact test-case totals require machine-readable test results published by source workflows; otherwise, test steps and log excerpts are reported.",styles["Tiny"]))
    SimpleDocTemplate(str(path),pagesize=A4,rightMargin=14*mm,leftMargin=14*mm,topMargin=14*mm,bottomMargin=14*mm).build(story)

def send(pdf, docx, report):
    msg=EmailMessage(); msg["Subject"]=f"Daily GitHub Actions Report — {report['end'].strftime('%d %b %Y')} (IST)"
    msg["From"]=MAIL_USER; msg["To"]=TO
    c=counts(report)
    msg.set_content(f"Attached: consolidated PDF and DOCX reports for {len(REPOS)} repositories.\n"
                    f"Window: {when(report['start'])} – {when(report['end'])}\n"
                    f"Runs: {sum(c.values())}; success: {c['success']}; failure: {c['failure']+c['timed_out']}; cancelled: {c['cancelled']}.")
    for f, subtype in [(pdf,"pdf"),(docx,"vnd.openxmlformats-officedocument.wordprocessingml.document")]:
        msg.add_attachment(Path(f).read_bytes(),maintype="application",subtype=subtype,filename=Path(f).name)
    with smtplib.SMTP_SSL("smtp.gmail.com",465,timeout=30) as smtp:
        smtp.login(MAIL_USER,MAIL_PASS); smtp.send_message(msg)

def main():
    report=collect(); stamp=report["end"].strftime("%Y%m%d-%H%M%S")
    pdf=OUT/f"daily-ci-report-{stamp}.pdf"; docx=OUT/f"daily-ci-report-{stamp}.docx"
    build_pdf(report,pdf); build_docx(report,docx); send(pdf,docx,report)
    print(f"EMAIL_SENT recipient={TO} repos={len(REPOS)} runs={sum(len(x['runs']) for x in report['repos'])}")
    for r in report["repos"]:
        print(f"REPO {r['name']}: runs={len(r['runs'])}"+(f" ERROR={r['error']}" if r["error"] else ""))
if __name__=="__main__": main()
