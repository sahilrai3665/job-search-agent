import logging
import os
import smtplib
from email.mime.text import MIMEText
from typing import Dict, List

logger = logging.getLogger(__name__)


def _format_entry(r: Dict) -> List[str]:
    company = r.get("company", "Unknown")
    title = r.get("title", "Unknown Role")
    ats = r.get("ats", "unknown").upper()
    match_pct = r.get("match_pct")
    tools = ", ".join(r.get("matched_tools", [])) or "N/A"
    match_str = f" | Match: {match_pct:.0f}%" if match_pct is not None else ""

    return [
        f"  - [{ats}] {company} — {title}{match_str}",
        f"    Matched Tools: {tools}",
        f"    Reason: {r.get('reason', '')}",
        f"    URL: {r.get('url', '')}",
    ]


def send_application_summary(results: List[Dict]) -> bool:
    """
    Send a summary email of auto-apply results via Gmail SMTP.
    Requires env vars: EMAIL_USER, EMAIL_PASS (Gmail App Password), ALERT_EMAIL.
    """
    email_user = os.getenv("EMAIL_USER")
    email_pass = os.getenv("EMAIL_PASS")
    alert_email = os.getenv("ALERT_EMAIL") or email_user

    if not email_user or not email_pass or not alert_email:
        logger.warning("Email credentials not set; skipping notification.")
        return False

    applied = [r for r in results if r.get("status") == "applied"]
    ready = [r for r in results if r.get("status") == "ready_to_submit"]
    manual = [r for r in results if r.get("status") in {"needs_manual", "failed"}]

    lines = [
        "Global Performance Engineering Job Agent — Daily Application Summary",
        "=" * 68,
        f"Applied automatically: {len(applied)}",
        f"Ready to submit (dry run): {len(ready)}",
        f"Needs manual action / failed: {len(manual)}",
        "",
    ]

    if applied:
        lines.append("AUTO-APPLIED:")
        for r in applied:
            lines.extend(_format_entry(r))
        lines.append("")

    if ready:
        lines.append("READY TO SUBMIT (DRY RUN):")
        for r in ready:
            lines.extend(_format_entry(r))
        lines.append("")

    if manual:
        lines.append("NEEDS MANUAL ACTION / ERRORS:")
        for r in manual:
            lines.extend(_format_entry(r))
        lines.append("")

    if not results:
        lines.append("No new matching jobs required processing today.")

    body = "\n".join(lines)
    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = f"Job Agent: {len(applied)} applied, {len(manual)} need action"
    msg["From"] = email_user
    msg["To"] = alert_email

    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
            server.login(email_user, email_pass)
            server.sendmail(email_user, [alert_email], msg.as_string())
        logger.info("Summary email sent to %s", alert_email)
        return True
    except Exception as exc:
        logger.error("Failed to send email: %s", exc)
        return False