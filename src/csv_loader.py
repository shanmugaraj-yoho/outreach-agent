import csv
import re
from pathlib import Path

REQUIRED_FIELDS = ["company", "contact_name", "email", "industry", "size"]
EMAIL_REGEX = re.compile(r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$")


def is_valid_row(row: dict) -> tuple[bool, str]:
    for field in REQUIRED_FIELDS:
        value = row.get(field)
        if not value or not str(value).strip():
            return False, f"Missing required field: '{field}'"

    email = row["email"].strip()
    if not EMAIL_REGEX.match(email):
        return False, f"Invalid email format: '{email}'"

    return True, ""


def load_prospects(file_path: str | Path) -> list[dict]:
    valid_prospects = []
    skipped_count = 0

    with open(file_path, mode="r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for line_num, row in enumerate(reader, start=2):
            valid, reason = is_valid_row(row)
            if valid:
                valid_prospects.append({k: v.strip() for k, v in row.items()})
            else:
                skipped_count += 1
                print(f"[Row {line_num} Skipped] {reason} -> {row}")

    print(f"Loaded {len(valid_prospects)} prospects ({skipped_count} invalid row{'s' if skipped_count != 1 else ''} skipped)")
    return valid_prospects
