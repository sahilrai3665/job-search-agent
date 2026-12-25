import html
import logging
import re
from datetime import datetime, timezone
from typing import Dict, List

import requests
import truststore

truststore.inject_into_ssl()

logger = logging.getLogger(__name__)

ARBEITNOW_API_URL = "https://www.arbeitnow.com/api/job-board-api"


def _strip_html(raw_html: str) -> str:
    """Convert HTML job descriptions into clean plain text."""
    if not raw_html:
        return ""
    text = re.sub(r"<br\s*/?>", "\n", raw_html, flags=re.IGNORECASE)
    text = re.sub(r"</p>|</li>|</div>|</h[1-6]>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _format_timestamp(unix_ts) -> str:
    if not unix_ts:
        return ""
    try:
        return datetime.fromtimestamp(int(unix_ts), tz=timezone.utc).strftime("%Y-%m-%d")
    except (ValueError, TypeError):
        return ""


def fetch_arbeitnow_jobs(max_pages: int = 2) -> List[Dict]:
    """
    Fetch fresh job listings from Arbeitnow's free public API.
    Each page returns up to ~100-300 jobs straight from employer ATS systems.
    """
    jobs: List[Dict] = []

    for page in range(1, max_pages + 1):
        try:
            resp = requests.get(
                ARBEITNOW_API_URL,
                params={"page": page},
                timeout=20,
            )
            resp.raise_for_status()
            payload = resp.json()
            raw_jobs = payload.get("data", [])
            logger.info(f"Arbeitnow page {page}: returned {len(raw_jobs)} listings")

            if not raw_jobs:
                break

            for item in raw_jobs:
                slug = (item.get("slug") or "").strip()
                location = (item.get("location") or "").strip()
                is_remote = bool(item.get("remote"))

                jobs.append({
                    "external_id": f"arbeitnow_{slug}" if slug else "",
                    "source": "arbeitnow",
                    "title": (item.get("title") or "").strip(),
                    "company": (item.get("company_name") or "").strip(),
                    "location": location or ("Remote" if is_remote else "Europe"),
                    "country": location or ("Remote" if is_remote else "Europe"),
                    "work_mode": "remote" if is_remote else "hybrid/onsite",
                    "salary": "",
                    "url": (item.get("url") or "").strip(),
                    "description": _strip_html(item.get("description", "")),
                    "posted_at": _format_timestamp(item.get("created_at")),
                })

            if not payload.get("links", {}).get("next"):
                break
        except requests.RequestException as exc:
            logger.warning(f"Arbeitnow fetch failed on page {page}: {exc}")
            break

    return jobs


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    results = fetch_arbeitnow_jobs(max_pages=1)
    print(f"\nTotal jobs fetched from Arbeitnow: {len(results)}")
    for j in results[:5]:
        print(f"- {j['title']} | {j['company']} | {j['location']} | {j['work_mode']}")