import hashlib
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional

from dotenv import load_dotenv
from sqlalchemy import (
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    create_engine,
)
from sqlalchemy.orm import declarative_base, relationship, sessionmaker

load_dotenv()

DEFAULT_DB_URL = "sqlite:///data/job_agent.db"
DATABASE_URL = os.getenv("DATABASE_URL", DEFAULT_DB_URL)

# Ensure data/ folder exists when using local SQLite
if DATABASE_URL.startswith("sqlite:///"):
    db_file = Path(DATABASE_URL.replace("sqlite:///", ""))
    db_file.parent.mkdir(parents=True, exist_ok=True)

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args, echo=False)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def make_dedup_hash(company: str, title: str, location: str = "", external_id: str = "") -> str:
    """
    Generate a deterministic SHA-256 hash to prevent duplicate jobs.
    Uses external_id if provided; otherwise normalizes company + title + location.
    """
    if external_id:
        raw = f"id:{external_id.strip().lower()}"
    else:
        norm = "|".join(
            part.strip().lower() for part in (company or "", title or "", location or "")
        )
        raw = f"sig:{norm}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class Resume(Base):
    __tablename__ = "resumes"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(120), unique=True, nullable=False)
    file_path = Column(String(500), nullable=False)
    raw_text = Column(Text, nullable=False)
    skills = Column(JSON, default=list)
    years_experience = Column(Float, nullable=True)
    certifications = Column(JSON, default=list)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)


class Job(Base):
    __tablename__ = "jobs"

    id = Column(Integer, primary_key=True, index=True)
    dedup_hash = Column(String(64), unique=True, index=True, nullable=False)
    external_id = Column(String(200), nullable=True)
    source = Column(String(100), nullable=False)          # e.g., remotive, adzuna, manual
    title = Column(String(300), nullable=False)
    company = Column(String(200), nullable=False)
    location = Column(String(200), default="")
    country = Column(String(100), default="")
    work_mode = Column(String(50), default="unspecified") # remote, hybrid, onsite
    salary = Column(String(150), default="")
    url = Column(String(1000), nullable=False)
    description = Column(Text, nullable=False)

    # Matching & Visa Analysis
    is_eligible = Column(Integer, default=1)              # 1 = passed Stage A
    matched_keywords = Column(JSON, default=list)
    best_resume = Column(String(120), nullable=True)
    best_score = Column(Float, default=0.0)
    match_category = Column(String(100), nullable=True)
    matched_skills = Column(JSON, default=list)
    missing_skills = Column(JSON, default=list)
    resume_comparisons = Column(JSON, default=list)
    visa_status = Column(String(150), default="Sponsorship not mentioned")
    visa_evidence = Column(String(500), default="")

    posted_at = Column(String(100), nullable=True)
    first_discovered_at = Column(DateTime, default=utc_now)
    last_checked_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    applications = relationship("Application", back_populates="job", cascade="all, delete-orphan")


class Application(Base):
    __tablename__ = "applications"

    id = Column(Integer, primary_key=True, index=True)
    job_id = Column(Integer, ForeignKey("jobs.id"), nullable=False)
    resume_used = Column(String(120), nullable=True)
    status = Column(String(50), default="Awaiting Review")  # Awaiting Review, Applied, Interview, Rejected
    notes = Column(Text, default="")
    cover_letter = Column(Text, default="")
    applied_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now)

    job = relationship("Job", back_populates="applications")


def init_db() -> None:
    """Create all tables if they do not already exist."""
    Base.metadata.create_all(bind=engine)


def upsert_job(session, job_data: Dict, evaluation: Optional[Dict] = None) -> tuple[Job, bool]:
    """
    Insert a new job or update last_checked_at if duplicate.
    Returns (job_record, is_new).
    """
    dedup_hash = make_dedup_hash(
        company=job_data.get("company", ""),
        title=job_data.get("title", ""),
        location=job_data.get("location", ""),
        external_id=job_data.get("external_id", ""),
    )

    existing = session.query(Job).filter_by(dedup_hash=dedup_hash).first()
    if existing:
        existing.last_checked_at = utc_now()
        session.commit()
        return existing, False

    eval_data = evaluation or {}
    stage_a = eval_data.get("stage_a", {})
    comparisons = eval_data.get("resume_comparisons", [])
    best_comp = comparisons[0] if comparisons else {}

    job = Job(
        dedup_hash=dedup_hash,
        external_id=job_data.get("external_id"),
        source=job_data.get("source", "unknown"),
        title=job_data.get("title", "Untitled"),
        company=job_data.get("company", "Unknown"),
        location=job_data.get("location", ""),
        country=job_data.get("country", ""),
        work_mode=job_data.get("work_mode", "unspecified"),
        salary=job_data.get("salary", ""),
        url=job_data.get("url", ""),
        description=job_data.get("description", ""),
        is_eligible=1 if stage_a.get("eligible", True) else 0,
        matched_keywords=stage_a.get("matched_keywords", []),
        best_resume=eval_data.get("best_resume"),
        best_score=eval_data.get("best_score", 0.0),
        match_category=eval_data.get("match_category"),
        matched_skills=best_comp.get("matched_skills", []),
        missing_skills=best_comp.get("missing_skills", []),
        resume_comparisons=comparisons,
        visa_status=eval_data.get("visa_status", "Sponsorship not mentioned"),
        visa_evidence=eval_data.get("visa_evidence", ""),
        posted_at=job_data.get("posted_at"),
    )
    session.add(job)
    session.commit()
    session.refresh(job)
    return job, True


if __name__ == "__main__":
    init_db()
    print(f"Database initialized at: {DATABASE_URL}")

    # Quick smoke test for insert + duplicate detection
    session = SessionLocal()
    sample_job = {
        "source": "smoke_test",
        "title": "Senior Performance Engineer",
        "company": "Acme Global Tech",
        "location": "London, UK",
        "country": "United Kingdom",
        "work_mode": "hybrid",
        "url": "https://example.com/jobs/123",
        "description": "JMeter, k6, Dynatrace, visa sponsorship available.",
    }
    j1, is_new_1 = upsert_job(session, sample_job)
    j2, is_new_2 = upsert_job(session, sample_job)
    print(f"First insert  -> id={j1.id}, is_new={is_new_1}")
    print(f"Second insert -> id={j2.id}, is_new={is_new_2} (duplicate caught!)")
    session.close()