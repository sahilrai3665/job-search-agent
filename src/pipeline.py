import logging
from pathlib import Path
from typing import Dict, List

import truststore

truststore.inject_into_ssl()

from src.connectors.arbeitnow_connector import fetch_arbeitnow_jobs
from src.connectors.remotive_connector import fetch_remotive_jobs
from src.db.models import SessionLocal, init_db, upsert_job
from src.matching.job_matcher import evaluate_job, load_search_config
from src.parsers.resume_parser import parse_resume

logger = logging.getLogger(__name__)

RESUMES_DIR = Path("data/resumes")
SUPPORTED_EXTS = {".pdf", ".docx", ".txt"}


def load_resumes(resumes_dir: Path = RESUMES_DIR) -> List[Dict]:
    """Load and parse all resume files from data/resumes/."""
    if not resumes_dir.exists():
        resumes_dir.mkdir(parents=True, exist_ok=True)
        return []

    parsed: List[Dict] = []
    for path in sorted(resumes_dir.iterdir()):
        if path.is_file() and path.suffix.lower() in SUPPORTED_EXTS:
            try:
                parsed.append(parse_resume(path))
            except Exception as exc:
                logger.error(f"Failed to parse {path.name}: {exc}")

    logger.info(f"Loaded {len(parsed)} resume(s): {[r['name'] for r in parsed]}")
    return parsed


def run_pipeline() -> Dict:
    """Execute one full discovery -> match -> deduplicate -> save cycle."""
    init_db()
    config = load_search_config()
    resumes = load_resumes()

    if not resumes:
        logger.warning("No resumes found in data/resumes/. Add PDF/DOCX/TXT files to enable scoring.")

    # 1. Discover jobs from compliant connectors
    remotive_jobs = fetch_remotive_jobs(limit_per_term=25)
    arbeitnow_jobs = fetch_arbeitnow_jobs(max_pages=2)
    raw_jobs = remotive_jobs + arbeitnow_jobs

    stats = {
        "fetched": len(raw_jobs),
        "new_saved": 0,
        "duplicates_skipped": 0,
        "stage_a_eligible": 0,
    }

    session = SessionLocal()
    try:
        for job_data in raw_jobs:
            # 2. Evaluate Stage A, Stage B (all resumes), and Visa status
            evaluation = evaluate_job(
                title=job_data.get("title", ""),
                description=job_data.get("description", ""),
                resumes=resumes,
                config=config,
            )

            if evaluation["stage_a"]["eligible"]:
                stats["stage_a_eligible"] += 1

            # 3. Save with automatic duplicate detection
            _, is_new = upsert_job(session, job_data, evaluation)
            if is_new:
                stats["new_saved"] += 1
            else:
                stats["duplicates_skipped"] += 1
    finally:
        session.close()

    return stats


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    summary = run_pipeline()
    print("\n=== Pipeline Summary ===")
    for k, v in summary.items():
        print(f"  {k}: {v}")