import asyncio
import json
from pathlib import Path
from csv_loader import load_prospects
from database import OutreachDB
from research_agent import run_research_step
from email_drafter import run_drafting_step

BASE_DIR = Path(__file__).resolve().parent.parent


async def main():
    # 1. Load & validate prospects
    csv_path = BASE_DIR / "data" / "prospects.csv"
    prospects = load_prospects(csv_path)
    prospects_by_company = {p["company"]: p for p in prospects}

    db = OutreachDB()
    run_id = "run_2026_001"

    # 2. Concurrent research step
    summary = await run_research_step(
        run_id=run_id,
        prospects=prospects,
        db=db,
        concurrency_limit=3,
    )
    print(
        f"Researched {summary['researched']}/{summary['total']} prospects "
        f"({summary['no_result']} no result)"
    )
    print(f"Run id: {summary['run_id']}")

    # 3. Draft personalised emails
    run_drafting_step(
        run_id=run_id,
        prospects_by_company=prospects_by_company,
        db=db,
    )

    # 4. Preview 3 drafts from the database
    with db._connect() as conn:
        rows = conn.execute(
            "SELECT company, contact_name, subject, body, personalisation_points, status "
            "FROM email_drafts WHERE run_id = ? LIMIT 3",
            (run_id,),
        ).fetchall()

    print("\n--- SAMPLE DRAFTS ---")
    for company, contact, subject, body, points, status in rows:
        print(f"\n[{status}] {contact} ({company})")
        print(f"Subject: {subject}")
        print(f"Personalisation Points: {json.loads(points)}")
        print(f"Body:\n{body}")
        print("-" * 40)


if __name__ == "__main__":
    asyncio.run(main())
