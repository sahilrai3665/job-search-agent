import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import yaml

from src.parsers.resume_parser import (
    DEFAULT_SKILL_KEYWORDS,
    estimate_years_experience,
    extract_certifications,
    extract_skills,
)

CONFIG_PATH = Path("config/search_config.yaml")


def load_search_config(config_path: Path = CONFIG_PATH) -> Dict:
    """Load configurable job titles, countries, and discovery keywords."""
    with open(config_path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def stage_a_eligibility(title: str, description: str, config: Optional[Dict] = None) -> Dict:
    """
    STAGE A: Inclusive Discovery Filter.
    Passes if title matches any configured title OR description/title has >= 1 keyword.
    """
    cfg = config or load_search_config()
    combined = f"{title}\n{description}".lower()
    title_lower = title.lower()

    all_titles = cfg.get("job_titles", {}).get("primary", []) + cfg.get("job_titles", {}).get("adjacent", [])
    discovery_keywords = cfg.get("discovery_keywords", [])

    matched_titles = [t for t in all_titles if t.lower() in title_lower]
    matched_keywords = []
    for kw in discovery_keywords:
        pattern = r"(?<!\w)" + re.escape(kw.lower()) + r"(?!\w)"
        if re.search(pattern, combined):
            matched_keywords.append(kw)

    is_eligible = bool(matched_titles or matched_keywords)
    return {
        "eligible": is_eligible,
        "matched_titles": matched_titles,
        "matched_keywords": sorted(set(matched_keywords)),
    }


def classify_visa_status(text: str) -> Tuple[str, str]:
    """
    Classify visa/relocation info into one of the 6 required categories.
    Never rejects a job when sponsorship is not mentioned.
    """
    t = text.lower()

    # Check explicit unavailability first
    no_sponsor_patterns = [
        r"no visa sponsorship",
        r"cannot sponsor",
        r"unable to sponsor",
        r"will not sponsor",
        r"sponsorship is not available",
        r"not able to provide sponsorship",
        r"without sponsorship",
    ]
    for pat in no_sponsor_patterns:
        if re.search(pat, t):
            return "Sponsorship explicitly unavailable", f"Matched phrase: '{re.search(pat, t).group(0)}'"

    # Check explicit sponsorship offered
    yes_sponsor_patterns = [
        r"visa sponsorship(?: is)? (?:available|offered|provided|supported)",
        r"will sponsor",
        r"relocation (?:assistance|package|support)",
        r"work permit sponsorship",
        r"sponsor(?:ing)? visas?",
    ]
    for pat in yes_sponsor_patterns:
        if re.search(pat, t):
            return "Sponsorship explicitly offered", f"Matched phrase: '{re.search(pat, t).group(0)}'"

    # Check local work authorization requirement
    auth_patterns = [
        r"must be (?:legally )?authorized to work",
        r"right to work in",
        r"valid work permit",
        r"citizenship required",
        r"security clearance required",
    ]
    for pat in auth_patterns:
        if re.search(pat, t):
            return "Local work authorisation required", f"Matched phrase: '{re.search(pat, t).group(0)}'"

    # Check remote / international possibility
    remote_patterns = [
        r"work from anywhere",
        r"global remote",
        r"fully remote",
        r"worldwide remote",
        r"hire globally",
        r"international contractors?",
    ]
    for pat in remote_patterns:
        if re.search(pat, t):
            return "Remote or international employment possible", f"Matched phrase: '{re.search(pat, t).group(0)}'"

    return "Sponsorship not mentioned", "No explicit visa or work authorization statement found."


def _score_resume_against_job(resume: Dict, job_title: str, job_skills: List[str], job_years: Optional[float], job_certs: List[str]) -> Dict:
    """Calculate weighted compatibility score (0-100) for a single resume."""
    resume_skills = set(resume.get("skills", []))
    resume_text_lower = resume.get("raw_text", "").lower()
    resume_years = resume.get("years_experience")
    resume_certs = set(resume.get("certifications", []))

    # 1. Skills & Tools (55%)
    if job_skills:
        matched_skills = sorted(s for s in job_skills if s in resume_skills)
        missing_skills = sorted(s for s in job_skills if s not in resume_skills)
        skill_score = (len(matched_skills) / len(job_skills)) * 55.0
    else:
        matched_skills, missing_skills = [], []
        skill_score = 27.5  # Neutral when JD lists no recognized tech skills

    # 2. Years of Experience (15%)
    if job_years is None:
        exp_score = 12.0  # Neutral-positive when JD omits years
    elif resume_years is None:
        exp_score = 7.5
    elif resume_years >= job_years:
        exp_score = 15.0
    else:
        exp_score = max(0.0, (resume_years / job_years) * 15.0)

    # 3. Title / Seniority alignment (15%)
    title_words = [w for w in re.findall(r"[a-z]+", job_title.lower()) if len(w) > 2]
    title_hits = sum(1 for w in title_words if w in resume_text_lower)
    title_score = (title_hits / len(title_words)) * 15.0 if title_words else 7.5

    # 4. Certifications (15%)
    if job_certs:
        cert_hits = sum(1 for c in job_certs if c in resume_certs)
        cert_score = (cert_hits / len(job_certs)) * 15.0
    else:
        cert_score = 12.0  # Most JDs don't mandate certifications

    total_score = round(min(100.0, skill_score + exp_score + title_score + cert_score), 1)

    return {
        "resume_name": resume["name"],
        "score": total_score,
        "matched_skills": matched_skills,
        "missing_skills": missing_skills,
        "breakdown": {
            "skills_55": round(skill_score, 1),
            "experience_15": round(exp_score, 1),
            "title_15": round(title_score, 1),
            "certifications_15": round(cert_score, 1),
        },
    }


def categorize_score(score: float) -> str:
    if score >= 70:
        return "Strong match"
    elif score >= 45:
        return "Moderate match"
    elif score >= 20:
        return "Weak match"
    return "Potentially relevant adjacent role"


def evaluate_job(title: str, description: str, resumes: List[Dict], config: Optional[Dict] = None) -> Dict:
    """Run Stage A, Stage B (all resumes), and Visa Classification on a job."""
    stage_a = stage_a_eligibility(title, description, config)
    visa_status, visa_evidence = classify_visa_status(f"{title}\n{description}")

    job_skills = extract_skills(f"{title}\n{description}", DEFAULT_SKILL_KEYWORDS)
    job_years = estimate_years_experience(description)
    job_certs = extract_certifications(description)

    comparisons = [
        _score_resume_against_job(r, title, job_skills, job_years, job_certs)
        for r in resumes
    ]
    comparisons.sort(key=lambda x: x["score"], reverse=True)
    best = comparisons[0] if comparisons else None

    return {
        "job_title": title,
        "stage_a": stage_a,
        "visa_status": visa_status,
        "visa_evidence": visa_evidence,
        "required_skills_detected": job_skills,
        "required_years_detected": job_years,
        "required_certs_detected": job_certs,
        "best_resume": best["resume_name"] if best else None,
        "best_score": best["score"] if best else 0.0,
        "match_category": categorize_score(best["score"]) if best else "Weak match",
        "resume_comparisons": comparisons,
    }


if __name__ == "__main__":
    import json
    from src.parsers.resume_parser import parse_resume

    # Quick demo using our sample resume + a mock global job description
    sample_resume = parse_resume("data/resumes/sample_perf_engineer.txt", resume_name="Resume_1_Perf_Test")
    mock_job_title = "Senior Performance Engineer"
    mock_jd = """
    We are looking for a Senior Performance Engineer with 5+ years of experience.
    Skills: JMeter, k6, Gatling, Dynatrace, Prometheus, Grafana, Kubernetes, Python, SQL.
    Responsibilities: Design load testing and stress testing frameworks, analyze JVM tuning and heap dump issues.
    Relocation assistance and visa sponsorship available for qualified international candidates.
    """
    result = evaluate_job(mock_job_title, mock_jd, [sample_resume])
    print(json.dumps(result, indent=2))