from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from database import OutreachDB

app = FastAPI(title="Sales Outreach Approval UI")
db = OutreachDB()
UI_PATH = Path(__file__).resolve().parent / "templates" / "approval.html"


class DecisionPayload(BaseModel):
    decision: str = Field(..., pattern="^(APPROVED|REJECTED)$")
    reviewer: str = Field(..., min_length=1)
    reason: str = ""
    edited_subject: str | None = None
    edited_body: str | None = None


@app.get("/", response_class=HTMLResponse)
def serve_ui():
    return UI_PATH.read_text(encoding="utf-8")


@app.get("/api/drafts")
def list_drafts(status: str = "DRAFT"):
    return {"drafts": db.get_drafts_by_status(status)}


@app.get("/api/decisions")
def list_decisions():
    with db._connect() as conn:
        conn.row_factory = __import__("sqlite3").Row
        rows = conn.execute(
            "SELECT * FROM approval_decisions ORDER BY id DESC LIMIT 10"
        ).fetchall()
        return {"decisions": [dict(r) for r in rows]}


from tools import registry

@app.post("/api/drafts/{draft_id}/decide")
def decide_draft(draft_id: int, payload: DecisionPayload):
    if payload.decision == "REJECTED" and not payload.reason.strip():
        raise HTTPException(status_code=400, detail="A rejection reason is required.")
    try:
        db.record_approval_decision(
            draft_id=draft_id,
            decision=payload.decision,
            reviewer=payload.reviewer.strip(),
            reason=payload.reason.strip(),
            edited_subject=payload.edited_subject,
            edited_body=payload.edited_body,
        )
        # Automatically send & log to CRM if approved
        if payload.decision == "APPROVED":
            registry.execute("send_email", draft_id)

        return {"status": "ok", "draft_id": draft_id, "new_status": payload.decision}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.post("/api/drafts/{draft_id}/send")
def send_draft_endpoint(draft_id: int, crm_available: bool = True):
    try:
        sent = db.send_and_log_crm(draft_id=draft_id, crm_available=crm_available)
        return {"status": "SENT", "newly_sent": sent, "draft_id": draft_id}
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except ConnectionError as e:
        raise HTTPException(status_code=503, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
