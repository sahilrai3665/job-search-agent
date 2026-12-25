import sys
from pathlib import Path

import pandas as pd
import streamlit as st

# Ensure project root is on sys.path so `src` imports work when running Streamlit
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.db.models import Application, Job, SessionLocal, init_db
from src.pipeline import run_pipeline

st.set_page_config(
    page_title="Performance Engineering Job Agent",
    page_icon="⚡",
    layout="wide",
)

init_db()


def load_jobs_df() -> pd.DataFrame:
    session = SessionLocal()
    try:
        jobs = session.query(Job).order_by(Job.best_score.desc(), Job.first_discovered_at.desc()).all()
        rows = []
        for j in jobs:
            rows.append({
                "id": j.id,
                "Title": j.title,
                "Company": j.company,
                "Country / Location": j.location or j.country or "Unspecified",
                "Work Mode": j.work_mode,
                "Salary": j.salary or "Not listed",
                "Score": j.best_score,
                "Category": j.match_category or "Unscored",
                "Best Resume": j.best_resume or "-",
                "Visa Status": j.visa_status,
                "Eligible": bool(j.is_eligible),
                "Source": j.source,
                "URL": j.url,
                "Matched Skills": ", ".join(j.matched_skills or []),
                "Missing Skills": ", ".join(j.missing_skills or []),
                "Matched Keywords": ", ".join(j.matched_keywords or []),
                "Visa Evidence": j.visa_evidence or "",
                "Description": j.description,
                "Posted": j.posted_at or "",
            })
        return pd.DataFrame(rows)
    finally:
        session.close()


def save_application(job_id: int, resume_used: str, status: str, notes: str) -> None:
    session = SessionLocal()
    try:
        existing = session.query(Application).filter_by(job_id=job_id).first()
        if existing:
            existing.status = status
            existing.resume_used = resume_used
            existing.notes = notes
        else:
            app = Application(
                job_id=job_id,
                resume_used=resume_used,
                status=status,
                notes=notes,
            )
            session.add(app)
        session.commit()
    finally:
        session.close()


def load_applications_df() -> pd.DataFrame:
    session = SessionLocal()
    try:
        apps = session.query(Application).all()
        rows = []
        for a in apps:
            job = a.job
            rows.append({
                "Company": job.company if job else "-",
                "Position": job.title if job else "-",
                "Location": job.location if job else "-",
                "Resume Used": a.resume_used or "-",
                "Status": a.status,
                "Notes": a.notes or "",
                "Link": job.url if job else "",
            })
        return pd.DataFrame(rows)
    finally:
        session.close()


# --- Sidebar Navigation ---
st.sidebar.title("⚡ Job Search Agent")
page = st.sidebar.radio(
    "Navigate",
    ["Dashboard", "Jobs & Details", "Application Tracker", "Settings & Run"],
)

if st.sidebar.button("🔄 Run Pipeline Now"):
    with st.spinner("Fetching global jobs & matching resumes..."):
        summary = run_pipeline()
    st.sidebar.success(
        f"Fetched: {summary['fetched']} | New: {summary['new_saved']} | "
        f"Dupes: {summary['duplicates_skipped']} | Eligible: {summary['stage_a_eligible']}"
    )

df = load_jobs_df()
apps_df = load_applications_df()

# --- A. Dashboard ---
if page == "Dashboard":
    st.title("Global Performance Engineering Job Agent")
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Total Jobs", len(df))
    col2.metric("Stage A Eligible", int(df["Eligible"].sum()) if not df.empty else 0)
    col3.metric("Strong Matches (≥70)", int((df["Score"] >= 70).sum()) if not df.empty else 0)
    col4.metric("Applications Tracked", len(apps_df))

    if not df.empty:
        st.subheader("Matches by Category")
        st.bar_chart(df["Category"].value_counts())

        st.subheader("Top Matching Jobs")
        display_cols = ["Title", "Company", "Country / Location", "Score", "Category", "Best Resume", "Visa Status"]
        st.dataframe(df[display_cols].head(10), use_container_width=True, hide_index=True)
    else:
        st.info("No jobs in database yet. Click **Run Pipeline Now** in the sidebar.")

# --- B & C. Jobs & Details ---
elif page == "Jobs & Details":
    st.title("Discovered Jobs")
    if df.empty:
        st.info("No jobs found yet.")
    else:
        c1, c2 = st.columns(2)
        only_eligible = c1.checkbox("Show Stage A Eligible only", value=True)
        min_score = c2.slider("Minimum Score", 0, 100, 0)

        filtered = df.copy()
        if only_eligible:
            filtered = filtered[filtered["Eligible"]]
        filtered = filtered[filtered["Score"] >= min_score]

        st.write(f"Showing **{len(filtered)}** job(s)")
        st.dataframe(
            filtered[["id", "Title", "Company", "Country / Location", "Score", "Best Resume", "Visa Status", "Source"]],
            use_container_width=True,
            hide_index=True,
        )

        if not filtered.empty:
            st.divider()
            st.subheader("Job Details & Save for Review")
            options = {
                f"[{row['Score']}] {row['Title']} — {row['Company']}": row["id"]
                for _, row in filtered.iterrows()
            }
            selected_label = st.selectbox("Select a job to inspect", list(options.keys()))
            selected_id = options[selected_label]
            job = filtered[filtered["id"] == selected_id].iloc[0]

            st.markdown(f"### {job['Title']} — {job['Company']}")
            st.markdown(f"**Location:** {job['Country / Location']} | **Work Mode:** {job['Work Mode']} | **Salary:** {job['Salary']}")
            st.markdown(f"**Score:** `{job['Score']}` ({job['Category']}) | **Best Resume:** `{job['Best Resume']}`")
            st.markdown(f"**Visa:** {job['Visa Status']} ({job['Visa Evidence']})")
            st.markdown(f"**Original Link:** [Open Job Posting]({job['URL']})")

            m1, m2 = st.columns(2)
            m1.success(f"**Matched Skills:** {job['Matched Skills'] or 'None detected'}")
            m2.warning(f"**Missing Skills:** {job['Missing Skills'] or 'None detected'}")

            with st.expander("Full Job Description"):
                st.write(job["Description"])

            with st.form(f"app_form_{selected_id}"):
                status = st.selectbox("Application Status", ["Awaiting Review", "Applied", "Interview", "Rejected"])
                notes = st.text_area("Notes", placeholder="Optional notes about salary, visa, or next steps...")
                if st.form_submit_button("💾 Save to Application Tracker"):
                    save_application(int(selected_id), job["Best Resume"], status, notes)
                    st.success("Saved to Application Tracker!")

# --- D. Application Tracker ---
elif page == "Application Tracker":
    st.title("Application Tracker")
    if apps_df.empty:
        st.info("No applications tracked yet. Save a job from **Jobs & Details**.")
    else:
        st.dataframe(apps_df, use_container_width=True, hide_index=True)

# --- E. Settings & Run ---
elif page == "Settings & Run":
    st.title("Settings & Automation Status")
    st.markdown("""
    * **Resumes Folder:** `data/resumes/` — Drop your 3 real PDF/DOCX resumes here anytime and click **Run Pipeline Now**.
    * **Search Dictionary:** `config/search_config.yaml` — Edit job titles, countries, and Stage A keywords without touching Python code.
    * **Database:** Currently using local SQLite (`data/job_agent.db`). Ready to switch to free-tier PostgreSQL (Neon/Supabase) when deploying to the cloud.
    * **Scheduled Run:** Ready to wire into **GitHub Actions** for daily **8:00 AM IST** execution.
    """)