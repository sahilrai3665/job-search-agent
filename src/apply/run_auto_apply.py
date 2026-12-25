import logging
import os
import re

from src.apply.auto_applier import auto_apply_job, detect_ats, load_candidate_profile
from src.db.models import Job, SessionLocal
from src.scrapers.ats_fetcher import fetch_all_ats_jobs
from src.utils.notifier import send_application_summary

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)

# Must match at least ONE of these in the job title or description
REQUIRED_SKILLS_PATTERN = re.compile(
    r"\b("
    r"loadrunner|jmeter|gatling|k6|locust|lighthouse|"
    r"appdynamics|dynatrace|grafana|cloudwatch|prometheus|new\s*relic|opentelemetry|"
    r"kubernetes|k8s|eks|docker|"
    r"performance\s*test\w*|performance\s*engineer\w*|load\s*test\w*|stress\s*test\w*|"
    r"endurance\s*test\w*|benchmark\w*|scalability|bottleneck|"
    r"jvm|heap\s*dump|thread\s*dump|gc\s*tuning|awr"
    r")\b",
    re.IGNORECASE,
)


def _matches_your_skills(job: Job) -> bool:
    text = f"{job.title or ''} {job.description or ''}"
    return bool(REQUIRED_SKILLS_PATTERN.search(text))


def _sync_ats_jobs(db) -> int:
    """Fetch direct Greenhouse/Lever URLs and insert any new ones into Neon DB."""
    fetched = fetch_all_ats_jobs()
    inserted = 0
    for item in fetched:
        exists = db.query(Job).filter(Job.dedup_hash == item["dedup_hash"]).first()
        if exists:
            continue
        job = Job(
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
        db.add(job)
        inserted += 1
    if inserted:
        db.commit()
    logger.info("ATS sync: %d fetched, %d new saved", len(fetched), inserted)
    return inserted


def main() -> None:
    dry_run = os.getenv("AUTO_APPLY_DRY_RUN", "true").lower() == "true"
    max_jobs = int(os.getenv("AUTO_APPLY_LIMIT", "10"))

    profile = load_candidate_profile()
    db = SessionLocal()
    results = []

    try:
        # 1. Pull fresh direct Greenhouse/Lever URLs into Neon DB
        _sync_ats_jobs(db)

        # 2. Fetch eligible jobs and strictly keep only those matching at least 1 skill keyword
        eligible_jobs = (
            db.query(Job)
            .filter(Job.is_eligible == 1)
            .order_by(Job.best_score.desc())
            .all()
        )
        relevant_jobs = [j for j in eligible_jobs if _matches_your_skills(j)]
        logger.info(
            "Filtered %d eligible jobs -> %d match at least one skill keyword",
            len(eligible_jobs),
            len(relevant_jobs),
        )

        # 3. Prioritize direct Greenhouse/Lever URLs
        ats_jobs = [j for j in relevant_jobs if detect_ats(j.url) in {"greenhouse", "lever"}]
        targets = (ats_jobs if ats_jobs else relevant_jobs)[:max_jobs]

        logger.info("Running auto-applier on %d job(s) (dry_run=%s)...", len(targets), dry_run)

        for job in targets:
            res = auto_apply_job(job.url, profile=profile, dry_run=dry_run)
            results.append(res)
            logger.info("[%s] %s (%s) -> %s", res["ats"], job.title, res["status"], res["reason"])

        send_application_summary(results)
    finally:
        db.close()


if __name__ == "__main__":
    main()