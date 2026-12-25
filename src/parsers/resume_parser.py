import re
import logging
from pathlib import Path
from typing import Dict, List, Optional

import fitz  # PyMuPDF
from docx import Document

logger = logging.getLogger(__name__)

# Master technical keyword dictionary for Performance Engineering & adjacent roles
# (Easily expandable later or moved to config/skills.yaml)
DEFAULT_SKILL_KEYWORDS = [
    # Load & Performance Testing Tools
    "jmeter", "k6", "gatling", "locust", "loadrunner", "neoload", "blazemeter",
    "artillery", "wrk", "ab", "jprofiler", "yourkit", "visualvm",
    # APM & Observability
    "dynatrace", "datadog", "appdynamics", "new relic", "prometheus", "grafana",
    "opentelemetry", "elastic", "elk", "kibana", "splunk", "jaeger", "zipkin",
    "cloudwatch", "azure monitor", "gcp monitoring", "apm", "observability",
    # Testing & Methodologies
    "performance testing", "load testing", "stress testing", "endurance testing",
    "soak testing", "scalability testing", "spike testing", "volume testing",
    "non-functional testing", "nfr", "capacity planning", "benchmarking",
    "chaos engineering", "profiling", "root cause analysis", "rca",
    # Programming & Scripting
    "python", "java", "javascript", "typescript", "groovy", "beanshell", "c#",
    "go", "golang", "bash", "shell", "powershell", "sql",
    # Backend, Infra & Cloud
    "aws", "azure", "gcp", "docker", "kubernetes", "helm", "terraform",
    "jenkins", "github actions", "gitlab ci", "ci/cd", "linux", "nginx",
    "kafka", "rabbitmq", "redis", "postgresql", "mysql", "mongodb", "oracle",
    # Performance Concepts
    "jvm tuning", "garbage collection", "heap dump", "thread dump",
    "latency", "throughput", "response time", "sla", "slo", "sli",
    "site reliability", "sre", "distributed systems", "microservices",
    # API & Protocols
    "rest api", "graphql", "grpc", "soap", "websocket", "http/2", "tcp/ip",
]

CERTIFICATION_PATTERNS = [
    r"\baws certified\b",
    r"\bazure\s*(?:fundamentals|administrator|solutions architect|devops)\b",
    r"\bistqb\b",
    r"\bcka\b",
    r"\bckad\b",
    r"\bdynatrace\s*(?:associate|professional)\b",
    r"\bdatadog\b.*certif",
    r"\bloadrunner\b.*certif",
    r"\bjmeter\b.*certif",
    r"\bpmp\b",
    r"\bgoogle cloud\b.*certif",
]


def extract_text_from_pdf(file_path: Path) -> str:
    """Extract plain text from a PDF file using PyMuPDF."""
    text_parts: List[str] = []
    with fitz.open(file_path) as doc:
        for page in doc:
            text_parts.append(page.get_text("text"))
    return "\n".join(text_parts)


def extract_text_from_docx(file_path: Path) -> str:
    """Extract plain text from paragraphs and tables in a DOCX file."""
    doc = Document(file_path)
    text_parts: List[str] = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            row_text = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
            if row_text:
                text_parts.append(row_text)
    return "\n".join(text_parts)


def extract_text(file_path: str | Path) -> str:
    """Route file to the appropriate parser based on extension."""
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"Resume file not found: {path}")

    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return extract_text_from_pdf(path)
    elif suffix == ".docx":
        return extract_text_from_docx(path)
    elif suffix == ".txt":
        return path.read_text(encoding="utf-8", errors="ignore")
    else:
        raise ValueError(f"Unsupported resume format: {suffix} (use .pdf, .docx, or .txt)")


def normalize_text(text: str) -> str:
    """Clean whitespace while keeping line structure readable."""
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_skills(text: str, skill_keywords: Optional[List[str]] = None) -> List[str]:
    """Match skill keywords using word boundaries so 'ab' or 'go' don't cause false hits."""
    keywords = skill_keywords or DEFAULT_SKILL_KEYWORDS
    text_lower = text.lower()
    found: List[str] = []

    for kw in keywords:
        pattern = r"(?<!\w)" + re.escape(kw.lower()) + r"(?!\w)"
        if re.search(pattern, text_lower):
            found.append(kw)

    return sorted(set(found))


def estimate_years_experience(text: str) -> Optional[float]:
    """Look for explicit statements like '7+ years of experience'."""
    patterns = [
        r"(\d+(?:\.\d+)?)\s*\+?\s*years?\s+of\s+(?:[a-z\s]{0,25})?experience",
        r"experience\s*[:\-]\s*(\d+(?:\.\d+)?)\s*\+?\s*years?",
        r"(\d+(?:\.\d+)?)\s*\+?\s*yrs?\s+(?:of\s+)?exp",
    ]
    matches: List[float] = []
    text_lower = text.lower()
    for pat in patterns:
        for m in re.finditer(pat, text_lower):
            try:
                val = float(m.group(1))
                if 0 < val <= 50:
                    matches.append(val)
            except ValueError:
                continue
    return max(matches) if matches else None


def extract_certifications(text: str) -> List[str]:
    """Identify common cloud/testing certifications mentioned in text."""
    text_lower = text.lower()
    found: List[str] = []
    for pat in CERTIFICATION_PATTERNS:
        m = re.search(pat, text_lower)
        if m:
            found.append(m.group(0).strip())
    return sorted(set(found))


def parse_resume(file_path: str | Path, resume_name: Optional[str] = None) -> Dict:
    """Parse a resume file and return a structured dictionary."""
    path = Path(file_path)
    logger.info(f"Parsing resume: {path.name}")
    raw_text = extract_text(path)
    cleaned_text = normalize_text(raw_text)

    return {
        "name": resume_name or path.stem,
        "file_path": str(path),
        "raw_text": cleaned_text,
        "skills": extract_skills(cleaned_text),
        "years_experience": estimate_years_experience(cleaned_text),
        "certifications": extract_certifications(cleaned_text),
    }


if __name__ == "__main__":
    import sys
    import json

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    if len(sys.argv) < 2:
        print("Usage: python -m src.parsers.resume_parser <path-to-resume>")
        sys.exit(1)

    result = parse_resume(sys.argv[1])
    # Hide full raw text for concise CLI preview
    preview = {k: v for k, v in result.items() if k != "raw_text"}
    preview["text_length"] = len(result["raw_text"])
    print(json.dumps(preview, indent=2))
