import logging
import os
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import yaml
from playwright.sync_api import Page, sync_playwright

logger = logging.getLogger(__name__)


def load_candidate_profile(path: str = "config/candidate_profile.yaml") -> Dict:
    """
    Load candidate profile from:
    1. CANDIDATE_PROFILE_YAML env var (used in GitHub Actions)
    2. Local config/candidate_profile.yaml (git-ignored)
    """
    env_yaml = os.getenv("CANDIDATE_PROFILE_YAML")
    if env_yaml:
        return yaml.safe_load(env_yaml) or {}

    profile_path = Path(path)
    if profile_path.exists():
        return yaml.safe_load(profile_path.read_text(encoding="utf-8")) or {}

    raise FileNotFoundError(
        "Candidate profile not found. Set CANDIDATE_PROFILE_YAML secret or create config/candidate_profile.yaml"
    )


def detect_ats(url: str) -> str:
    """Identify the ATS platform from the job URL."""
    u = (url or "").lower()
    if "greenhouse.io" in u:
        return "greenhouse"
    if "lever.co" in u:
        return "lever"
    return "unsupported"


def _has_captcha(page: Page) -> bool:
    """Check for common CAPTCHA / anti-bot widgets."""
    selectors = [
        "iframe[src*='recaptcha']",
        "iframe[src*='hcaptcha']",
        "iframe[src*='challenges.cloudflare.com']",
        ".g-recaptcha",
        ".h-captcha",
    ]
    for sel in selectors:
        if page.locator(sel).count() > 0:
            return True
    return False


def _fill_if_present(page: Page, selectors: List[str], value: str) -> bool:
    if not value:
        return False
    for sel in selectors:
        loc = page.locator(sel).first
        if loc.count() > 0 and loc.is_visible():
            loc.fill(value)
            return True
    return False


def _find_unfilled_required(page: Page) -> List[str]:
    """Return labels/names of visible required inputs that are still empty."""
    missing: List[str] = []
    required_inputs = page.locator("input[required], textarea[required], select[required]")
    count = required_inputs.count()
    for i in range(count):
        el = required_inputs.nth(i)
        try:
            if not el.is_visible():
                continue
            input_type = (el.get_attribute("type") or "").lower()
            if input_type in {"hidden", "submit", "button"}:
                continue
            val = el.input_value() if input_type not in {"checkbox", "radio", "file"} else ""
            if input_type == "file":
                continue
            if not val:
                label = el.get_attribute("aria-label") or el.get_attribute("name") or f"required_field_{i}"
                missing.append(label)
        except Exception:
            continue
    return missing


def apply_to_greenhouse(page: Page, profile: Dict, dry_run: bool = True) -> Tuple[str, str]:
    p = profile.get("personal", {})
    resume_path = profile.get("files", {}).get("resume_path", "")

    _fill_if_present(page, ["#first_name", "input[name='first_name']"], p.get("first_name", ""))
    _fill_if_present(page, ["#last_name", "input[name='last_name']"], p.get("last_name", ""))
    _fill_if_present(page, ["#email", "input[type='email']"], p.get("email", ""))
    _fill_if_present(page, ["#phone", "input[type='tel']"], p.get("phone", ""))

    # Upload resume if file exists
    if resume_path and Path(resume_path).exists():
        file_input = page.locator("input[type='file']").first
        if file_input.count() > 0:
            file_input.set_input_files(resume_path)

    if _has_captcha(page):
        return "needs_manual", "CAPTCHA detected on Greenhouse form"

    missing = _find_unfilled_required(page)
    if missing:
        return "needs_manual", f"Missing required field(s): {', '.join(missing[:5])}"

    if dry_run:
        return "ready_to_submit", "All detected required fields filled (dry run — not submitted)"

    submit_btn = page.locator("button[type='submit'], input[type='submit']").first
    if submit_btn.count() == 0:
        return "needs_manual", "Submit button not found on Greenhouse form"

    submit_btn.click()
    page.wait_for_timeout(3000)
    return "applied", "Submitted via Greenhouse"


def apply_to_lever(page: Page, profile: Dict, dry_run: bool = True) -> Tuple[str, str]:
    p = profile.get("personal", {})
    resume_path = profile.get("files", {}).get("resume_path", "")

    # Navigate to /apply page if on job description
    if not page.url.rstrip("/").endswith("/apply"):
        apply_link = page.locator("a[href*='/apply']").first
        if apply_link.count() > 0:
            apply_link.click()
            page.wait_for_load_state("domcontentloaded")

    _fill_if_present(page, ["input[name='name']"], p.get("full_name", ""))
    _fill_if_present(page, ["input[name='email']"], p.get("email", ""))
    _fill_if_present(page, ["input[name='phone']"], p.get("phone", ""))
    _fill_if_present(page, ["input[name='org']"], "")
    _fill_if_present(page, ["input[name='urls[LinkedIn]']"], p.get("linkedin_url", ""))
    _fill_if_present(page, ["input[name='urls[GitHub]']"], p.get("github_url", ""))

    if resume_path and Path(resume_path).exists():
        file_input = page.locator("input[name='resume'], input[type='file']").first
        if file_input.count() > 0:
            file_input.set_input_files(resume_path)

    if _has_captcha(page):
        return "needs_manual", "CAPTCHA detected on Lever form"

    missing = _find_unfilled_required(page)
    if missing:
        return "needs_manual", f"Missing required field(s): {', '.join(missing[:5])}"

    if dry_run:
        return "ready_to_submit", "All detected required fields filled (dry run — not submitted)"

    submit_btn = page.locator("#btn-submit, button[type='submit']").first
    if submit_btn.count() == 0:
        return "needs_manual", "Submit button not found on Lever form"

    submit_btn.click()
    page.wait_for_timeout(3000)
    return "applied", "Submitted via Lever"


def auto_apply_job(
    url: str,
    profile: Optional[Dict] = None,
    dry_run: bool = True,
    browser=None,
) -> Dict:
    """
    Attempt to auto-apply to a single job URL.
    Reuses `browser` if provided; otherwise launches a temporary Chromium instance.
    Returns: {"ats": str, "status": str, "reason": str, "url": str}
    """
    ats = detect_ats(url)
    if ats == "unsupported":
        return {
            "ats": ats,
            "status": "needs_manual",
            "reason": "Unsupported ATS (only Greenhouse and Lever are currently automated)",
            "url": url,
        }

    if profile is None:
        profile = load_candidate_profile()

    def _run_with_browser(active_browser) -> Tuple[str, str]:
        page = active_browser.new_page()
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(1500)
            if ats == "greenhouse":
                return apply_to_greenhouse(page, profile, dry_run=dry_run)
            return apply_to_lever(page, profile, dry_run=dry_run)
        except Exception as exc:
            return "failed", f"Browser error: {exc}"
        finally:
            page.close()

    if browser is not None:
        status, reason = _run_with_browser(browser)
    else:
        with sync_playwright() as p:
            temp_browser = p.chromium.launch(headless=True)
            try:
                status, reason = _run_with_browser(temp_browser)
            finally:
                temp_browser.close()

    return {"ats": ats, "status": status, "reason": reason, "url": url}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    print("Auto-applier module loaded successfully.")