import asyncio
from pathlib import Path
from csv_loader import load_prospects
from database import OutreachDB
from research_agent import run_research_step
from email_drafter import run_drafting_step
from tools import registry

BASE_DIR = Path(__file__).resolve().parent.parent

async def run_test():
    # Start fresh so counts are deterministic
    db_path = BASE_DIR / "data" / "outreach.db"
    outbox_path = BASE_DIR / "data" / "sent_emails.log"
    if db_path.exists():
        db_path.unlink()
    if outbox_path.exists():
        outbox_path.unlink()

    db = OutreachDB(db_path)
    run_id = "run_2026_001"

    # 1. Load, research, and draft
    prospects = load_prospects(BASE_DIR / "data" / "prospects.csv")
    prospects_by_company = {p["company"]: p for p in prospects}
    await run_research_step(run_id, prospects, db, concurrency_limit=3)
    run_drafting_step(run_id, prospects_by_company, db)

    drafts = db.get_drafts_by_status("DRAFT")
    # Pick first 4 drafts for testing:
    # drafts[0], drafts[1] -> Approve as-is
    # drafts[2]            -> Edit & Approve (counts as 3rd approved)
    # drafts[3]            -> Reject

    # Approve #1 and #2 as-is
    for d in [drafts[0], drafts[1]]:
        db.record_approval_decision(d["id"], "APPROVED", reviewer="Alex Rivera", reason="Looks good")
        registry.execute("send_email", d["id"])

    # Test Idempotency: Approve & send drafts[0] a second time -> must NOT create a duplicate CRM row
    db.record_approval_decision(drafts[0]["id"], "APPROVED", reviewer="Alex Rivera", reason="Duplicate click")
    registry.execute("send_email", drafts[0]["id"])

    # Edit & Approve #3 (3rd approved email)
    edited_draft = drafts[2]
    custom_body = f"Hi {edited_draft['contact_name'].split()[0]},\n\n[EDITED] Custom tailored outreach body for {edited_draft['company']}.\n\nBest,\nAlex"
    db.record_approval_decision(
        edited_draft["id"],
        "APPROVED",
        reviewer="Alex Rivera",
        reason="Edited body for clarity",
        edited_body=custom_body,
    )
    registry.execute("send_email", edited_draft["id"])

    # Reject #4
    rejected_draft = drafts[3]
    db.record_approval_decision(
        rejected_draft["id"],
        "REJECTED",
        reviewer="Alex Rivera",
        reason="Out of target ICP",
    )

    # Verify results in crm_activities
    with db._connect() as conn:
        conn.row_factory = __import__("sqlite3").Row
        crm_rows = conn.execute(
            "SELECT * FROM crm_activities WHERE run_id = ?", (run_id,)
        ).fetchall()
        rejected_crm = conn.execute(
            "SELECT * FROM crm_activities WHERE prospect_id = ?", (rejected_draft["id"],)
        ).fetchall()
        edited_crm = conn.execute(
            "SELECT * FROM crm_activities WHERE prospect_id = ?", (edited_draft["id"],)
        ).fetchone()

    print("\n--- CRM LOGGING VERIFICATION ---")
    print(f"Approved 3 -> sent + logged {len(crm_rows)} rows")
    print(f"Rejected 1 -> {'no CRM row' if len(rejected_crm) == 0 else 'ERROR: row found'}")
    print(f"Edited 1 -> {'logged with edited body' if edited_crm and '[EDITED]' in edited_crm['body'] else 'ERROR: body mismatch'}")

if __name__ == "__main__":
    asyncio.run(run_test())
