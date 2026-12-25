import hashlib
import logging
import re
from typing import Dict, List

import requests

logger = logging.getLogger(__name__)

# Add any company board tokens you want to monitor (free public APIs — no key needed)
GREENHOUSE_BOARDS = [
    "stripe",
    "datadog",
    "figma",
    "vercel",
    "gitlab",
    "cloudflare",
    "twilio",
    "postman",
    "browserstack",
    "razorpay",
    "hashicorp",
    "elastic",
    "confluent",
    "newrelic",
    "pagerduty",
    "crowdstrike",
    "harness",
    "mongodb",
    "redis",
    "grafana",
]

LEVER_BOARDS = [
    "netflix",
    "atlassian",
    "palantir",
    "cred",
    "meesho",
    "plivo",
]

KEYWORDS = re.compile(
    r"performance|load\s*test|jmeter|loadrunner|gatling|sre|site\s*reliability|observability|scalability|reliability\s*engineer",
    re.IGNORECASE,
)


def _make_hash(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def fetch_greenhouse_jobs(boards: List[str] = None) -> List[Dict]:
    boards = boards or GREENHOUSE_BOARDS
    results: List[Dict] = []

    for token in boards:
        url = f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true"
        try:
            resp = requests.get(url, timeout=15)
            if resp.status_code != 200:
                continue
            jobs = resp.json().get("jobs", [])
            matched = 0
            for j in jobs:
                title = j.get("title", "")
                if not KEYWORDS.search(title):
                    continue
                job_url = j.get("absolute_url", "")
                if not job_url:
                    continue
                loc = (j.get("location") or {}).get("name", "")
                results.append(
                    {
                        "dedup_hash": _make_hash(job_url),
                        "external_id": str(j.get("id", "")),
                        "source": "greenhouse",
                        "title": title,
                        "company": token.title(),
                        "location": loc,
                        "work_mode": "remote" if "remote" in loc.lower() else "unspecified",
                        "url": job_url,
                        "description": j.get("content", "") or title,
                    }
                )
                matched += 1
            logger.info("Greenhouse '%s': %d matching role(s)", token, matched)
        except Exception as exc:
            logger.warning("Greenhouse '%s' failed: %s", token, exc)
    return results


def fetch_lever_jobs(boards: List[str] = None) -> List[Dict]:
    boards = boards or LEVER_BOARDS
    results: List[Dict] = []

    for token in boards:
        url = f"https://api.lever.co/v0/postings/{token}?mode=json"
        try:
            resp = requests.get(url, timeout=15)
            if resp.status_code != 200:
                continue
            jobs = resp.json() if isinstance(resp.json(), list) else []
            matched = 0
            for j in jobs:
                title = j.get("text", "")
                if not KEYWORDS.search(title):
                    continue
                job_url = j.get("hostedUrl", "")
                if not job_url:
                    continue
                loc = (j.get("categories") or {}).get("location", "")
                results.append(
                    {
                        "dedup_hash": _make_hash(job_url),
                        "external_id": str(j.get("id", "")),
                        "source": "lever",
                        "title": title,
                        "company": token.title(),
                        "location": loc,
                        "work_mode": "remote" if "remote" in loc.lower() else "unspecified",
                        "url": job_url,
                        "description": j.get("descriptionPlain", "") or title,
                    }
                )
                matched += 1
            logger.info("Lever '%s': %d matching role(s)", token, matched)
        except Exception as exc:
            logger.warning("Lever '%s' failed: %s", token, exc)
    return results


def fetch_all_ats_jobs() -> List[Dict]:
    return fetch_greenhouse_jobs() + fetch_lever_jobs()