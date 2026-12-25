import html
import logging
import re
from typing import Dict, List

import requests
import requests
import truststore

truststore.inject_into_ssl()

logger = logging.getLogger(__name__)

REMOTIVE_API_URL = "https://remotive.com/api/remote-jobs"


def _strip_html(raw_html: str) -> str:
    """Convert basic HTML job descriptions into clean plain text."""
    if not raw_html:
        return ""
    text = re.sub(r"<br\s*/?>", "\n", raw_html, flags=re.IGNORECASE)
    text = re.sub(r"</p>|</li>|</div>|</h[1-6]>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def fetch_remotive_jobs(search_terms: List[str] | None = None, limit_per_term: int = 20) -> List[Dict]:
    """
    Fetch live remote jobs from Remotive's public API.
    Deduplicates within the same API batch by job ID before returning.
    """
    terms = search_terms or ["performance engineer", "site reliability", "sre", "observability"]
    seen_ids = set()
    jobs: List[Dict] = []

    for term in terms:
        try:
            resp = requests.get(
                REMOTIVE_API_URL,
                params={"search": term, "limit": limit_per_term},
                timeout=20,
            )
            resp.raise_for_status()
            payload = resp.json()
            raw_jobs = payload.get("jobs", [])
            logger.info(f"Remotive '{term}': returned {len(raw_jobs)} listings")

            for item in raw_jobs:
                ext_id = f"remotive_{item.get('id')}"
                if ext_id in seen_ids:
                    continue
                seen_ids.add(ext_id)

                location = (item.get("candidate_required_location") or "Worldwide").strip()
                jobs.append({
                    "external_id": ext_id,
                    "source": "remotive",
                    "title": (item.get("title") or "").strip(),
                    "company": (item.get("company_name") or "").strip(),
                    "location": location,
                    "country": location,
                    "work_mode": "remote",
                    "salary": (item.get("salary") or "").strip(),
                    "url": (item.get("url") or "").strip(),
                    "description": _strip_html(item.get("description", "")),
                    "posted_at": (item.get("publication_date") or "").strip(),
                })
        except requests.RequestException as exc:
            logger.warning(f"Remotive fetch failed for '{term}': {exc}")

    return jobs


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    results = fetch_remotive_jobs(limit_per_term=10)
    print(f"\nTotal unique jobs fetched from Remotive: {len(results)}")
    for j in results[:5]:
        print(f"- {j['title']} | {j['company']} | {j['location']} | {j['url']}")