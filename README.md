# Multi-Step Sales Outreach Agent

An autonomous B2B sales research and outreach pipeline featuring concurrent prospect enrichment, Pydantic-validated email drafting, multi-layer security guardrails, a human-in-the-loop approval UI, idempotent CRM logging, and structured ReAct audit trails.

---

## System Architecture

```text
+------------------+     +-----------------------+     +------------------------+

|  prospects.csv   | --> |   Input & CSV Guard   | --> |   OutreachDB (SQLite)  |
+------------------+     +-----------------------+     +------------------------+
                                                                    |
                                                                    v
+------------------+     +-----------------------+     +------------------------+

|  Email Drafter   | <-- | Prompt Injection Guard| <-- | Concurrent Research    |
| (Pydantic+Guard) |     +-----------------------+     | (Semaphore=3, READ)    |
+------------------+                                   +------------------------+
         |
         v (status = DRAFT)
+------------------+     +-----------------------+     +------------------------+

|   Approval UI    | --> |   State Machine Gate  | --> | Mock Sender + CRM Log  |
|  (FastAPI+HTML)  |     |  (APPROVED required)  |     | (Idempotent, WRITE)    |
+------------------+     +-----------------------+     +------------------------+
```

### Core Pipeline Stages

1. **CSV Ingestion & Validation (`src/csv_loader.py`):** Validates `.csv` format, required headers (`company`, `contact_name`, `email`, `industry`, `size`), non-empty fields, and email syntax. Invalid rows are logged and skipped.
2. **Concurrent Research Agent (`src/research_agent.py`):** Executes the `search_company` tool (`RiskLevel.READ`) with `asyncio.Semaphore(3)` concurrency. Gracefully handles companies with no search hits by marking them `'no research'`.
3. **Grounded Email Drafting (`src/email_drafter.py`):** Uses a fixed company pitch and verified research notes to generate structured outputs (`subject`, `body`, `personalisation_points`) validated by **Pydantic**. Every draft starts with `status = 'DRAFT'`.
4. **Human-in-the-Loop Approval UI (`src/approval_server.py`, `src/templates/approval.html`):** Web dashboard to **Approve**, **Edit and Approve**, or **Reject** (with mandatory reason) pending drafts. All decisions are recorded in `approval_decisions`.
5. **Mock Sender & Idempotent CRM (`src/database.py`, `src/tools.py`):** Sends approved emails to `data/sent_emails.log` (`RiskLevel.WRITE`) and records an idempotent entry in `crm_activities` linked via `run_id`.

---

## Safety & Guardrail Rules

1. **Human-in-the-Loop State Machine (`DRAFT -> APPROVED -> SENT`)**
   - No email can transition to `SENT` or be logged in `crm_activities` unless its status is strictly `APPROVED`.
   - Direct calls to `send_and_log_crm()` or `POST /api/drafts/{id}/send` on `DRAFT` or `REJECTED` records are blocked with `PermissionError` / **HTTP 403 Forbidden**.
2. **Input Guard (`validate_csv_input`)**
   - Rejects non-`.csv` files, empty files, and files missing required columns before processing begins.
3. **Prompt Injection Defense (`scan_prompt_injection`)**
   - Scans untrusted external research text for adversarial override phrases (e.g., `ignore previous instructions`, `system prompt`, `exfiltrate`) prior to LLM drafting, blocking poisoned prospects and logging the attempt in `audit_logs`.
4. **Output Grounding & PII Guard (`validate_email_output`)**
   - Blocks sensitive PII beyond contact name and business email (phone numbers, SSNs, personal email domains such as `@gmail.com`).
   - Enforces zero unverified claims outside the prospect's saved `research_notes`.
5. **Crash-Restart Idempotency & CRM Failure Rollback**
   - `crm_activities` enforces `UNIQUE(prospect_id, run_id)` so restarting an interrupted batch never sends duplicate emails or creates duplicate CRM rows.
   - If the mock CRM is unavailable (`crm_available=False`), the transaction aborts cleanly without marking the draft as `SENT` or logged.
6. **Per-User Rate Limiting & Full ReAct Audit Trail**
   - Enforces a sliding-window per-user rate limit (`max_runs = 5` per hour).
   - Every agent action logs `run_id`, `timestamp`, `step`, `thought`, `action`, `action_input`, `observation`, and `tokens` to `audit_logs`.

---

## Project Structure

```text
outreach-agent/
├── data/
│   ├── company_info.json            # Mock web search knowledge base
│   ├── prospects.csv                # Input prospects (10 valid + 1 invalid test row)
│   ├── outreach.db                  # SQLite database (auto-generated)
│   └── sent_emails.log              # Mock email outbox log (auto-generated)
├── src/
│   ├── templates/
│   │   └── approval.html            # Human review & approval web UI
│   ├── approval_server.py           # FastAPI backend for review & sending
│   ├── csv_loader.py                # CSV reader & row-level validation
│   ├── database.py                  # SQLite schema, state machine, CRM & audit logs
│   ├── email_drafter.py             # Pydantic email generator + guardrails
│   ├── guards.py                    # Input, prompt injection & output PII/claim guards
│   ├── main.py                      # Initial pipeline runner
│   ├── research_agent.py            # Async concurrent prospect researcher
│   ├── run_full_workflow.py         # End-to-end 10-prospect runner & metrics report
│   ├── test_approval_enforcement.py # 403 bypass, restart & CRM failure tests
│   ├── test_crm_logging.py          # CRM logging & idempotency verification
│   ├── test_guards_and_audit.py     # Prompt injection, PII & rate-limit tests
│   ├── test_safety_suite.py         # Unit tests for CSV, risk levels & state machine
│   └── tools.py                     # Tool registry with READ / WRITE risk levels
└── README.md
```

---

## Setup & Run Instructions

### 1. Install Dependencies

```bash
pip install pydantic fastapi uvicorn httpx coverage
```

*(Optional: Set `OPENAI_API_KEY` in your environment to use `gpt-4o-mini` for live drafting; otherwise, a deterministic fact-grounded generator runs automatically.)*

### 2. Run the End-to-End 10-Prospect Workflow

Executes CSV validation, concurrent research (`concurrency=3`), email drafting, simulated human approvals/rejections, CRM logging, and prints the run metrics summary:

**Windows (PowerShell):**

```powershell
\$env:PYTHONPATH="src"
python src\run_full_workflow.py
```

**macOS / Linux:**

```bash
PYTHONPATH=src python src/run_full_workflow.py
```

### 3. Launch the Human Approval UI

Start the FastAPI web server and open **http://127.0.0.1:8000** in your browser to review, edit, approve, or reject `DRAFT` emails:

**Windows (PowerShell):**

```powershell
\$env:PYTHONPATH="src"
python src\main.py
uvicorn approval_server:app --reload --port 8000
```

**macOS / Linux:**

```bash
PYTHONPATH=src python src/main.py
PYTHONPATH=src uvicorn approval_server:app --reload --port 8000
```

### 4. Run Unit Tests & Safety Coverage Report

Runs all safety, approval enforcement, state machine, restart idempotency, and CRM failure tests, then prints code coverage across safety-critical modules:

```bash
coverage run --source=src -m unittest discover -s src -p "test_*.py" -v
coverage report -m src/csv_loader.py src/guards.py src/tools.py src/database.py src/approval_server.py
```
