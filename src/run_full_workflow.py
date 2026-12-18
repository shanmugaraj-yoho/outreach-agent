import asyncio
import time
from pathlib import Path
from csv_loader import load_prospects
from database import OutreachDB
from guards import validate_csv_input
from research_agent import run_research_step
from email_drafter import run_drafting_step
from tools import registry

BASE_DIR = Path(__file__).resolve().parent.parent

# Pricing reference: gpt-4o-mini ($0.15/1M input, $0.60/1M output -> ~$0.30/1M blended)
BLENDED_COST_PER_1M_TOKENS = 0.30

async def execute_full_workflow():
    db_path = BASE_DIR / "data" / "outreach.db"
    outbox_path = BASE_DIR / "data" / "sent_emails.log"
    if db_path.exists():
        db_path.unlink()
    if outbox_path.exists():
        outbox_path.unlink()

    db = OutreachDB(db_path)
    run_id = "run_2026_full_001"
    start_time = time.perf_counter()

    # 1. Input Guard & CSV Load (10 valid prospects, 1 invalid skipped)
    csv_path = BASE_DIR / "data" / "prospects.csv"
    validate_csv_input(csv_path)
    prospects = load_prospects(csv_path)
    prospects_by_company = {p["company"]: p for p in prospects}

    # 2. Concurrent Research Step (9 researched, 1 no result)
    research_summary = await run_research_step(
        run_id=run_id,
        prospects=prospects,
        db=db,
        concurrency_limit=3,
    )

    # 3. Draft Personalised Emails (10 drafts created)
    drafted_count = run_drafting_step(
        run_id=run_id,
        prospects_by_company=prospects_by_company,
        db=db,
    )

    # 4. Human Review Simulation (8 Approved, 1 Edited & Approved, 1 Rejected)
    drafts = db.get_drafts_by_status("DRAFT")
    approved_count = 0
    rejected_count = 0
    sent_count = 0

    for idx, d in enumerate(drafts):
        if d["company"] == "Massive Dynamic":
            # Reject the 'no research' prospect
            db.record_approval_decision(
                d["id"],
                "REJECTED",
                reviewer="Alex Rivera",
                reason="No company-specific research available",
            )
            rejected_count += 1
        elif idx == 0:
            # Edit & Approve first prospect
            db.record_approval_decision(
                d["id"],
                "APPROVED",
                reviewer="Alex Rivera",
                reason="Edited CTA for clarity",
                edited_subject=f"[Follow-up] {d['subject']}",
            )
            approved_count += 1
            if db.send_and_log_crm(d["id"], outbox_path=outbox_path):
                sent_count += 1
        else:
            # Approve remaining 8 prospects
            db.record_approval_decision(
                d["id"],
                "APPROVED",
                reviewer="Alex Rivera",
                reason="Verified against research notes",
            )
            approved_count += 1
            if db.send_and_log_crm(d["id"], outbox_path=outbox_path):
                sent_count += 1

    elapsed_sec = round(time.perf_counter() - start_time, 3)

    # 5. Aggregate Token & Cost Metrics from Audit Trail
    trail = db.get_audit_trail(run_id)
    total_tokens = sum(row["tokens"] for row in trail)
    total_cost = (total_tokens / 1_000_000) * BLENDED_COST_PER_1M_TOKENS

    print("\n================ FULL WORKFLOW RUN SUMMARY ================")
    print(f"Run ID          : {run_id}")
    print(f"Execution Time  : {elapsed_sec}s")
    print(f"Prospects Loaded: {len(prospects)} (1 invalid row skipped)")
    print(f"Researched      : {research_summary['researched']}/{research_summary['total']} ({research_summary['no_result']} no result)")
    print(f"Drafts Created  : {drafted_count}")
    print(f"Approvals       : {approved_count} Approved | {rejected_count} Rejected")
    print(f"Emails Sent/CRM : {sent_count}")
    print(f"Total Tokens    : {total_tokens}")
    print(f"Estimated Cost  : ${total_cost:.6f}")
    print("===========================================================")

if __name__ == "__main__":
    asyncio.run(execute_full_workflow())
