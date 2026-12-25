import logging
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Set, Tuple

from playwright.sync_api import sync_playwright

from src.apply.auto_applier import auto_apply_job, detect_ats, load_candidate_profile
from src.db.models import Application, Job, SessionLocal, init_db
from src.scrapers.ats_fetcher import fetch_all_ats_jobs
from src.utils.notifier import send_application_summary

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)

# Minimum % of detected tools/technologies that must match YOUR stack
MIN_TOOL_MATCH_RATIO = 0.70
MIN_YOUR_TOOLS_COUNT = 2

YOUR_TOOLS = {
    "jmeter": r"\bjmeter\b",
    "loadrunner": r"\bloadrunner\b",
    "gatling": r"\bgatling\b",
    "k6": r"\bk6\b",
    "lighthouse": r"\blighthouse\b",
    "appdynamics": r"\bappdynamics\b",
    "dynatrace": r"\bdynatrace\b",
    "grafana": r"\bgrafana\b",
    "cloudwatch": r"\bcloudwatch\b",
    "kubernetes": r"\b(kubernetes|k8s|eks)\b",
    "docker": r"\bdocker\b",
    "aws": r"\baws\b",
    "azure": r"\bazure\b",
    "oci": r"\b(oci|oracle\s*cloud)\b",
    "oracle_db": r"\boracle\b",
    "awr": r"\bawr\b",
    "kafka": r"\bkafka\b",
    "jenkins": r"\bjenkins\b",
    "git": r"\bgit\b",
    "jira": r"\bjira\b",
    "appium": r"\bappium\b",
    "jvm": r"\b(jvm|jdk|heap\s*dump|thread\s*dump|gc\s*tuning|garbage\s*collection)\b",
    "rest_api": r"\brest\s*api\w*\b",
    "microservices": r"\bmicroservices\b",
}

OTHER_TOOLS = {
    "xdp": r"\bxdp\b",
    "ebpf": r"\bebpf\b",
    "dpdk": r"\bdpdk\b",
    "softirq": r"\bsoftirq\b",
    "nic_queues": r"\bnic\s*queues?\b",
    "numa": r"\bnuma\b",
    "core_isolation": r"\bcore\s*isolation\b",
    "rust": r"\brust\b",
    "golang": r"\b(golang|\bgo\b)\b",
    "cpp": r"\bc\+\+\b",
    "fpga": r"\bfpga\b",
    "verilog": r"\bverilog\b",
    "kernel": r"\b(linux\s*kernel|kernel\s*driver|kernel\s*space)\b",
}

EXCLUDE_PATTERN = re.compile(
    r"\b(xdp|ebpf|dpdk|softirq|nic\s*queues?|numa|core\s*isolation|packet\s*drop\w*|fpga|verilog|asic)\b",
    re.IGNORECASE,
)


def _evaluate_tool_match(job: Job) -> Tuple[bool, float, Set[str], Set[str]]:
    text = f"{job.title or ''} {job.description or ''}"
    if EXCLUDE_PATTERN.search(text):
        return False, 0.0, set(), set()

    matched_yours = {name for name, pat in YOUR_TOOLS.items() if re.search(pat, text, re.IGNORECASE)}
    matched_other = {name for name, pat in OTHER_TOOLS.items() if re.search(pat, text, re.IGNORECASE)}
    total_detected = len(matched_yours) + len(matched_other)

    if total_detected == 0 or len(matched_yours) < MIN_YOUR_TOOLS_COUNT:
        return False, 0.0, matched_yours, matched_other

    ratio = len(matched_yours) / total_detected
    return ratio >= MIN_TOOL_MATCH_RATIO, ratio, matched_yours, matched_other


def _pick_resume_path(job: Job, default_path: str) -> str:
    """
    Route each job to the best available tailored resume PDF.
    Falls back to `default_path` if a tailored variant isn't present yet.
    """
    text = f"{job.title or ''} {job.description or ''}".lower()

    sre_pdf = "data/resumes/sre_observability.pdf"
    load_pdf = "data/resumes/load_testing.pdf"

    if any(
        k in text
        for k in ("sre", "site reliability", "observability", "kubernetes", "eks", "dynatrace", "appdynamics")
    ):
        if Path(sre_pdf).exists():
            return sre_pdf

    if any(k in text for k in ("jmeter", "loadrunner", "gatling", "k6", "load test", "stress test")):
        if Path(load_pdf).exists():
            return load_pdf

    return default_path


def _sync_ats_jobs(db) -> int:
    fetched = fetch_all_ats_jobs()
    inserted = 0
    for item in fetched:
        if db.query(Job).filter(Job.dedup_hash == item["dedup_hash"]).first():
            continue
        db.add(
            Job(
                dedup_hash=item["dedup_hash"],
                external_id=item["external_id"],
                source=item["source"],
                title=item["title"],
                company=item["company"],
                location=item["location"],
                work_mode=item["work_mode"],
                url=item["url"],
                description=item["description"],
                is_eligible=1,
                best_score=0.0,
            )
        )
        inserted += 1
    if inserted:
        db.commit()
    logger.info("ATS sync: %d fetched, %d new saved", len(fetched), inserted)
    return inserted


def main() -> None:
    dry_run = os.getenv("AUTO_APPLY_DRY_RUN", "true").lower() == "true"
    max_jobs = int(os.getenv("AUTO_APPLY_LIMIT", "0"))
    lookback_hours = int(os.getenv("LOOKBACK_HOURS", "24"))
    cutoff = datetime.now(timezone.utc) - timedelta(hours=lookback_hours)

    init_db()
    profile = load_candidate_profile()
    default_resume = profile.get("files", {}).get("resume_path", "")
    db = SessionLocal()
    results = []

    try:
        _sync_ats_jobs(db)

        already_processed_ids = {row[0] for row in db.query(Application.job_id).all()}

        eligible_jobs = (
            db.query(Job)
            .filter(Job.is_eligible == 1)
            .filter(Job.first_discovered_at >= cutoff)
            .order_by(Job.best_score.desc())
            .all()
        )

        relevant_jobs = []
        for job in eligible_jobs:
            if job.id in already_processed_ids:
                continue
            passed, ratio, yours, others = _evaluate_tool_match(job)
            if passed:
                relevant_jobs.append((ratio, job, yours, others))

        relevant_jobs.sort(key=lambda x: (x[0], len(x[2])), reverse=True)
        logger.info(
            "Filtered %d eligible jobs (last %dh, excluding %d already processed) -> %d pass >=%.0f%% tool match",
            len(eligible_jobs),
            lookback_hours,
            len(already_processed_ids),
            len(relevant_jobs),
            MIN_TOOL_MATCH_RATIO * 100,
        )

        ats_jobs = [item for item in relevant_jobs if detect_ats(item[1].url) in {"greenhouse", "lever"}]
        targets = ats_jobs if ats_jobs else relevant_jobs
        if max_jobs > 0:
            targets = targets[:max_jobs]

        logger.info("Running auto-applier on %d job(s) (dry_run=%s)...", len(targets), dry_run)

        if targets:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                try:
                    for ratio, job, yours, others in targets:
                        chosen_resume = _pick_resume_path(job, default_resume)
                        job_profile = {
                            **profile,
                            "files": {**profile.get("files", {}), "resume_path": chosen_resume},
                        }
                        logger.info(
                            "Target: %s — %s | match=%.0f%% | resume=%s | your_tools=%s | other_tools=%s",
                            job.company,
                            job.title,
                            ratio * 100,
                            chosen_resume,
                            sorted(yours),
                            sorted(others),
                        )
                        res = auto_apply_job(job.url, profile=job_profile, dry_run=dry_run, browser=browser)
                        res.update(
                            {
                                "company": job.company,
                                "title": job.title,
                                "match_pct": ratio * 100,
                                "matched_tools": sorted(yours),
                            }
                        )
                        results.append(res)

                        # Save using your existing Application table columns
                        db.add(
                            Application(
                                job_id=job.id,
                                resume_used=chosen_resume or job.best_resume or "",
                                status=res["status"],
                                notes=f"[{res['ats']}] {res['reason']}",
                                applied_at=datetime.now(timezone.utc) if res["status"] == "applied" else None,
                            )
                        )
                        db.commit()
                        logger.info("[%s] %s (%s) -> %s", res["ats"], job.title, res["status"], res["reason"])
                finally:
                    browser.close()

        send_application_summary(results)
    finally:
        db.close()


if __name__ == "__main__":
    main()