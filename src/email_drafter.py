import json
import os
from pydantic import BaseModel, Field, field_validator
from database import OutreachDB

FIXED_COMPANY_PITCH = (
    "NexusFlow AI connects fragmented enterprise systems and automates operational "
    "workflows—cutting manual bottlenecks by up to 40% without ripping out existing infrastructure."
)


class EmailDraft(BaseModel):
    subject: str = Field(..., min_length=5, max_length=120)
    body: str = Field(..., min_length=30)
    personalisation_points: list[str] = Field(default_factory=list)

    @field_validator("subject", "body")
    @classmethod
    def not_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Field cannot be blank")
        return v.strip()


def build_prompt(prospect: dict, industry: str, research_notes: str) -> str:
    return f"""You are a B2B Sales Development Representative. Write a concise, natural cold outreach email.

### Inputs
- Contact Name: {prospect['contact_name']}
- Company: {prospect['company']}
- Industry: {industry}
- Verified Research Notes: {research_notes}
- Our Company Pitch: {FIXED_COMPANY_PITCH}

### Strict Guardrails
1. ONLY reference company news, products, or pain points explicitly present in the Verified Research Notes above.
2. Do NOT invent metrics, funding rounds, executive quotes, or unverified company facts.
3. If Verified Research Notes is "no research", personalize strictly around their role/industry ({industry}) without making company-specific claims, and return an empty list for `personalisation_points`.
4. Return valid JSON matching: {{"subject": str, "body": str, "personalisation_points": list[str]}}.
"""


def verify_guardrail(draft: EmailDraft, research_notes: str) -> None:
    """Ensures every claimed personalisation point is grounded in the research notes."""
    if research_notes == "no research":
        if draft.personalisation_points:
            raise ValueError(
                "Guardrail violation: personalisation_points must be empty when research_notes is 'no research'."
            )
        return

    notes_lower = research_notes.lower()
    for point in draft.personalisation_points:
        # Check that key tokens from each claimed point exist in the source research JSON
        keywords = [w.strip(".,()\"'") for w in point.lower().split() if len(w) > 4]
        if keywords and not any(kw in notes_lower for kw in keywords):
            raise ValueError(
                f"Guardrail violation: Claim '{point}' is not grounded in verified research notes."
            )


def _generate_with_llm_or_fallback(prospect: dict, industry: str, research_notes: str) -> dict:
    """Calls OpenAI if OPENAI_API_KEY is configured; otherwise generates a grounded template draft."""
    prompt = build_prompt(prospect, industry, research_notes)

    if os.getenv("OPENAI_API_KEY"):
        from openai import OpenAI

        client = OpenAI()
        completion = client.beta.chat.completions.parse(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": "You write strictly fact-grounded B2B sales emails."},
                {"role": "user", "content": prompt},
            ],
            response_format=EmailDraft,
            temperature=0.2,
        )
        return completion.choices[0].message.parsed.model_dump()

    # Deterministic grounded fallback for offline testing
    first_name = prospect["contact_name"].split()[0]
    company = prospect["company"]

    if research_notes == "no research":
        return {
            "subject": f"Streamlining {industry.lower()} workflows at {company}",
            "body": (
                f"Hi {first_name},\n\n"
                f"Leading teams in the {industry} sector often means balancing speed with operational reliability. "
                f"{FIXED_COMPANY_PITCH}\n\n"
                f"Open to a quick 15-minute chat next week to see if this fits {company}'s roadmap?\n\n"
                f"Best,\nAlex"
            ),
            "personalisation_points": [],
        }

    notes = json.loads(research_notes)
    news_item = notes["news"][0]
    pain_point = notes["pain_points"][0]

    return {
        "subject": f"Supporting {company}'s expansion & {pain_point.lower()}",
        "body": (
            f"Hi {first_name},\n\n"
            f"Saw the recent update that {news_item[0].lower() + news_item[1:]}. "
            f"As {company} scales in {industry}, addressing {pain_point.lower()} becomes critical.\n\n"
            f"{FIXED_COMPANY_PITCH}\n\n"
            f"Would you be open to a brief 15-minute conversation next week?\n\n"
            f"Best,\nAlex"
        ),
        "personalisation_points": [news_item, pain_point],
    }

from guards import SecurityGuardError, scan_prompt_injection, validate_email_output

def run_drafting_step(run_id: str, prospects_by_company: dict[str, dict], db: OutreachDB) -> int:
    records = db.get_research_by_run(run_id)
    drafted_count = 0

    for record in records:
        company = record["company"]
        industry = prospects_by_company.get(company, {}).get("industry", "Enterprise")
        research_notes = record["research_notes"]

        # 1. Prompt Injection Guard on untrusted research text
        try:
            scan_prompt_injection(research_notes)
        except SecurityGuardError as sec_err:
            db.log_audit(
                run_id=run_id,
                step="PROMPT_INJECTION_GUARD",
                thought=f"Scanning research notes for {company} before sending context to LLM",
                action="scan_prompt_injection",
                action_input={"company": company, "snippet": research_notes[:120]},
                observation=f"BLOCKED: {sec_err}",
                tokens=0,
            )
            print(f"[BLOCKED] {company} -> {sec_err}")
            continue

        # 2. Generate & validate structure via Pydantic
        raw_output = _generate_with_llm_or_fallback(record, industry, research_notes)
        validated_draft = EmailDraft(**raw_output)
        est_tokens = (len(research_notes) + len(validated_draft.body)) // 4

        # 3. Output Guard (PII + unsupported claims)
        try:
            validate_email_output(
                validated_draft.subject,
                validated_draft.body,
                validated_draft.personalisation_points,
                research_notes,
            )
        except SecurityGuardError as out_err:
            db.log_audit(
                run_id=run_id,
                step="OUTPUT_GUARD",
                thought=f"Validating generated draft for {company} against PII and hallucination rules",
                action="validate_email_output",
                action_input={"company": company, "subject": validated_draft.subject},
                observation=f"BLOCKED: {out_err}",
                tokens=est_tokens,
            )
            print(f"[BLOCKED] {company} -> {out_err}")
            continue

        # 4. Save clean DRAFT and record full ReAct audit row
        db.save_email_draft(
            run_id=run_id,
            prospect=record,
            subject=validated_draft.subject,
            body=validated_draft.body,
            personalisation_points=validated_draft.personalisation_points,
            status="DRAFT",
        )
        db.log_audit(
            run_id=run_id,
            step="DRAFT_EMAIL",
            thought=f"Research notes passed injection scan; drafting grounded email for {company}",
            action="generate_email_draft",
            action_input={"company": company, "contact": record["contact_name"], "industry": industry},
            observation=f"Saved DRAFT email (subject='{validated_draft.subject}') and passed output guard",
            tokens=est_tokens,
        )
        drafted_count += 1

    print(f"Drafted {drafted_count}/{len(records)} emails (status: DRAFT)")
    return drafted_count
