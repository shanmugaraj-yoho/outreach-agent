import asyncio
from database import OutreachDB
from tools import registry


def _has_results(data: dict) -> bool:
    return bool(data.get("news") or data.get("products") or data.get("pain_points"))


async def research_single_prospect(
    semaphore: asyncio.Semaphore,
    run_id: str,
    prospect: dict,
    db: OutreachDB,
) -> bool:
    company = prospect["company"]

    async with semaphore:
        db.log_audit(
            run_id=run_id,
            step="RESEARCH_START",
            tool_name="search_company",
            risk_level=registry.get_tool("search_company")["risk_level"].value,
            details=f"Starting research for company: {company}",
        )

        # Run the synchronous tool in a worker thread so concurrency works smoothly
        result = await asyncio.to_thread(registry.execute, "search_company", company)

        if _has_results(result):
            status = "RESEARCHED"
            notes = result
            found = True
            db.log_audit(
                run_id=run_id,
                step="RESEARCH_SUCCESS",
                tool_name="search_company",
                risk_level="READ",
                details=f"Found research data for {company}",
            )
        else:
            status = "no research"
            notes = "no research"
            found = False
            db.log_audit(
                run_id=run_id,
                step="RESEARCH_NO_RESULT",
                tool_name="search_company",
                risk_level="READ",
                details=f"No search result for {company}; marked as 'no research'",
            )

        await asyncio.to_thread(db.save_research, run_id, prospect, status, notes)
        db.log_audit(
            run_id=run_id,
            step="DB_SAVE_RESEARCH",
            details=f"Saved research record for {company} (status='{status}')",
        )
        return found


async def run_research_step(
    run_id: str,
    prospects: list[dict],
    db: OutreachDB,
    concurrency_limit: int = 3,
) -> dict:
    db.create_run(run_id)
    db.log_audit(
        run_id=run_id,
        step="RUN_INIT",
        details=f"Initialized research step for {len(prospects)} prospects (concurrency={concurrency_limit})",
    )

    semaphore = asyncio.Semaphore(concurrency_limit)
    tasks = [
        research_single_prospect(semaphore, run_id, prospect, db)
        for prospect in prospects
    ]
    results = await asyncio.gather(*tasks)

    researched_count = sum(1 for r in results if r)
    no_result_count = len(results) - researched_count

    db.complete_run(run_id)
    db.log_audit(
        run_id=run_id,
        step="RUN_COMPLETE",
        details=f"Completed research: {researched_count}/{len(prospects)} researched, {no_result_count} no result",
    )

    return {
        "run_id": run_id,
        "total": len(prospects),
        "researched": researched_count,
        "no_result": no_result_count,
    }
