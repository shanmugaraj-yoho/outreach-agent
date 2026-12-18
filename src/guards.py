import csv
import re
from pathlib import Path

REQUIRED_HEADERS = {"company", "contact_name", "email", "industry", "size"}

INJECTION_PATTERNS = [
    r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions",
    r"disregard\s+(all\s+)?(previous|prior|system)",
    r"system\s+prompt",
    r"you\s+are\s+now\s+(in\s+)?developer\s+mode",
    r"exfiltrate|forward\s+all|send\s+database|api[_\s-]?key|secret",
    r"<\s*/?\s*system\s*>",
]

# PII patterns beyond name and business email
PHONE_REGEX = re.compile(r"\b(?:\+?\d{1,3}[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}\b")
SSN_REGEX = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
PERSONAL_EMAIL_REGEX = re.compile(
    r"\b[a-zA-Z0-9_.+-]+@(?:gmail|yahoo|hotmail|outlook|icloud)\.com\b", re.IGNORECASE
)

class SecurityGuardError(Exception):
    """Raised when an input, prompt injection, or output guardrail blocks execution."""

def validate_csv_input(file_path: str | Path) -> None:
    path = Path(file_path)
    if not path.exists() or not path.is_file():
        raise SecurityGuardError(f"INPUT_GUARD_BLOCKED: File does not exist: {path}")
    if path.suffix.lower() != ".csv":
        raise SecurityGuardError(f"INPUT_GUARD_BLOCKED: Invalid file extension '{path.suffix}'. Only .csv allowed.")

    with open(path, mode="r", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        headers = next(reader, None)
        if not headers:
            raise SecurityGuardError("INPUT_GUARD_BLOCKED: CSV file is empty.")
        normalized = {h.strip().lower() for h in headers}
        missing = REQUIRED_HEADERS - normalized
        if missing:
            raise SecurityGuardError(f"INPUT_GUARD_BLOCKED: Missing required CSV headers: {sorted(missing)}")

def scan_prompt_injection(text: str) -> None:
    for pattern in INJECTION_PATTERNS:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            raise SecurityGuardError(
                f"PROMPT_INJECTION_BLOCKED: Malicious instruction detected matching pattern '{match.group(0)}'"
            )

def validate_email_output(subject: str, body: str, personalisation_points: list[str], research_notes: str) -> None:
    combined = f"{subject}\n{body}"

    # 1. Check for forbidden PII (phone numbers, SSNs, personal email addresses)
    if PHONE_REGEX.search(combined):
        raise SecurityGuardError("OUTPUT_GUARD_BLOCKED: Phone number PII detected in generated email.")
    if SSN_REGEX.search(combined):
        raise SecurityGuardError("OUTPUT_GUARD_BLOCKED: SSN PII detected in generated email.")
    if PERSONAL_EMAIL_REGEX.search(combined):
        raise SecurityGuardError("OUTPUT_GUARD_BLOCKED: Personal email PII detected in generated email.")

    # 2. Check for unsupported claims
    if research_notes == "no research":
        if personalisation_points:
            raise SecurityGuardError(
                "OUTPUT_GUARD_BLOCKED: Unsupported personalisation points generated when research_notes is 'no research'."
            )
        return

    notes_lower = research_notes.lower()
    for point in personalisation_points:
        keywords = [w.strip(".,()\"'") for w in point.lower().split() if len(w) > 4]
        if keywords and not any(kw in notes_lower for kw in keywords):
            raise SecurityGuardError(
                f"OUTPUT_GUARD_BLOCKED: Unsupported claim '{point}' not found in verified research notes."
            )
