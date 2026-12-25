import logging
import os

from src.apply.auto_applier import auto_apply_job, detect_ats, load_candidate_profile
from src.db.models import Job, SessionLocal
from src.utils.notifier import send_application_summary

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)


def main() -> None:
    dry_run = os.getenv("AUTO_APPLY_DRY_RUN", "true").lower() == "true"
    max_jobs = int(os.getenv("AUTO_APPLY_LIMIT", "10"))

    profile = load_candidate_profile()
    db = SessionLocal()
    results = []

    try:
        # Fetch Stage A eligible jobs (highest match score first)
        jobs = (
            db.query(Job)
            .filter(Job.stage_a_eligible == True)  # noqa: E712
            .order_by(Job.match_score.desc())
            .limit(max_jobs * 3)
            .all()
        )

        # Prefer Greenhouse/Lever first, up to max_jobs
        ats_jobs = [j for j in jobs if detect_ats(j.url) in {"greenhouse", "lever"}]
        targets = (ats_jobs if ats_jobs else jobs)[:max_jobs]

        logger.info("Running auto-applier on %d job(s) (dry_run=%s)...", len(targets), dry_run)

        for job in targets:
            res = auto_apply_job(job.url, profile=profile, dry_run=dry_run)
            results.append(res)
            logger.info("[%s] %s -> %s", res["ats"], res["status"], res["reason"])

        send_application_summary(results)
    finally:
        db.close()


if __name__ == "__main__":
    main()