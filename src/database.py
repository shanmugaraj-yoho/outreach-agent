import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "outreach.db"

from contextlib import contextmanager


class OutreachDB:
    def __init__(self, db_path: Path = DB_PATH):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.db_path)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self):
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    step TEXT NOT NULL,
                    thought TEXT NOT NULL,
                    action TEXT NOT NULL,
                    action_input TEXT NOT NULL,
                    observation TEXT NOT NULL,
                    tokens INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS prospect_research (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    company TEXT NOT NULL,
                    contact_name TEXT NOT NULL,
                    email TEXT NOT NULL,
                    status TEXT NOT NULL,
                    research_notes TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (run_id) REFERENCES runs(run_id)
                );

                CREATE TABLE IF NOT EXISTS email_drafts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    company TEXT NOT NULL,
                    contact_name TEXT NOT NULL,
                    email TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    body TEXT NOT NULL,
                    personalisation_points TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'DRAFT',
                    reviewer TEXT,
                    reviewed_at TEXT,
                    decision_reason TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (run_id) REFERENCES runs(run_id)
                );

                CREATE TABLE IF NOT EXISTS approval_decisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    draft_id INTEGER NOT NULL,
                    run_id TEXT NOT NULL,
                    company TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    reviewer TEXT NOT NULL,
                    reason TEXT,
                    decided_at TEXT NOT NULL,
                    FOREIGN KEY (draft_id) REFERENCES email_drafts(id)
                );

                CREATE TABLE IF NOT EXISTS crm_activities (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    prospect_id INTEGER NOT NULL,
                    email_subject TEXT NOT NULL,
                    body TEXT NOT NULL,
                    sent_at TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    UNIQUE(prospect_id, run_id),
                    FOREIGN KEY (prospect_id) REFERENCES email_drafts(id),
                    FOREIGN KEY (run_id) REFERENCES runs(run_id)
                );

                """
            )

    # --- Run Management ---
    def create_run(self, run_id: str):
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO runs (run_id, created_at, status) VALUES (?, ?, ?)",
                (run_id, now, "RUNNING"),
            )

    def complete_run(self, run_id: str):
        with self._connect() as conn:
            conn.execute(
                "UPDATE runs SET status = ? WHERE run_id = ?",
                ("COMPLETED", run_id),
            )

    # --- Research Step ---
    def save_research(self, run_id: str, prospect: dict, status: str, research_notes: dict | str):
        now = datetime.now(timezone.utc).isoformat()
        notes_serialized = (
            json.dumps(research_notes) if isinstance(research_notes, dict) else str(research_notes)
        )
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO prospect_research
                (run_id, company, contact_name, email, status, research_notes, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    prospect["company"],
                    prospect["contact_name"],
                    prospect["email"],
                    status,
                    notes_serialized,
                    now,
                ),
            )

    def get_research_by_run(self, run_id: str) -> list[dict]:
        with self._connect() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM prospect_research WHERE run_id = ?", (run_id,)
            ).fetchall()
            return [dict(r) for r in rows]

    # --- Email Drafting Step ---
    def save_email_draft(
        self,
        run_id: str,
        prospect: dict,
        subject: str,
        body: str,
        personalisation_points: list[str],
        status: str = "DRAFT",
    ):
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO email_drafts
                (run_id, company, contact_name, email, subject, body, personalisation_points, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    prospect["company"],
                    prospect["contact_name"],
                    prospect["email"],
                    subject,
                    body,
                    json.dumps(personalisation_points),
                    status,
                    now,
                ),
            )

    def get_drafts_by_status(self, status: str = "DRAFT") -> list[dict]:
        with self._connect() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """
                SELECT d.*, r.research_notes AS research_summary
                FROM email_drafts d
                LEFT JOIN prospect_research r
                  ON d.run_id = r.run_id AND d.company = r.company
                WHERE d.status = ?
                ORDER BY d.id ASC
                """,
                (status,),
            ).fetchall()
            return [dict(r) for r in rows]

    # --- Human-in-the-Loop Approval & Guardrails ---
    def record_approval_decision(
        self,
        draft_id: int,
        decision: str,  # 'APPROVED' or 'REJECTED'
        reviewer: str,
        reason: str = "",
        edited_subject: str | None = None,
        edited_body: str | None = None,
    ):
        if decision not in ("APPROVED", "REJECTED"):
            raise ValueError("Decision must be 'APPROVED' or 'REJECTED'.")

        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.row_factory = sqlite3.Row
            draft = conn.execute(
                "SELECT * FROM email_drafts WHERE id = ?", (draft_id,)
            ).fetchone()
            if not draft:
                raise ValueError(f"Draft ID {draft_id} not found.")

            subject = edited_subject.strip() if edited_subject else draft["subject"]
            body = edited_body.strip() if edited_body else draft["body"]

            conn.execute(
                """
                UPDATE email_drafts
                SET subject = ?, body = ?, status = ?, reviewer = ?, reviewed_at = ?, decision_reason = ?
                WHERE id = ?
                """,
                (subject, body, decision, reviewer, now, reason, draft_id),
            )

            conn.execute(
                """
                INSERT INTO approval_decisions
                (draft_id, run_id, company, decision, reviewer, reason, decided_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (draft_id, draft["run_id"], draft["company"], decision, reviewer, reason, now),
            )

        action_label = "EDIT_AND_APPROVE" if (edited_subject or edited_body) else decision
        self.log_audit(
            run_id=draft["run_id"],
            step=f"HUMAN_REVIEW_{action_label}",
            details=f"Draft #{draft_id} ({draft['company']}) -> {decision} by {reviewer}. Reason: {reason or 'N/A'}",
        )

    def mark_email_sent(self, draft_id: int):
        """Hard guardrail: Blocks sending unless status is strictly APPROVED."""
        with self._connect() as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT id, run_id, company, status FROM email_drafts WHERE id = ?",
                (draft_id,),
            ).fetchone()
            if not row:
                raise ValueError(f"Draft #{draft_id} does not exist.")
            if row["status"] != "APPROVED":
                raise PermissionError(
                    f"GUARDRAIL BLOCKED: Draft #{draft_id} ({row['company']}) has status '{row['status']}'. "
                    f"Only 'APPROVED' drafts can transition to 'SENT'."
                )
            conn.execute(
                "UPDATE email_drafts SET status = 'SENT' WHERE id = ?",
                (draft_id,),
            )
        self.log_audit(
            run_id=row["run_id"],
            step="EMAIL_SENT",
            tool_name="send_email",
            risk_level="WRITE",
            details=f"Draft #{draft_id} ({row['company']}) transitioned APPROVED -> SENT",
        )

    # --- Audit Trail ---
    def log_audit(
        self,
        run_id: str,
        step: str,
        details: str,
        tool_name: str | None = None,
        risk_level: str | None = None,
    ):
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_logs (run_id, timestamp, step, tool_name, risk_level, details)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
            (run_id, now, step, tool_name, risk_level, details),
        )

        # --- Mock CRM & Sending Step ---
    def send_and_log_crm(self, draft_id: int, outbox_path: Path | None = None) -> bool:
        """
        Sends an APPROVED draft via mock sender and logs it idempotently to crm_activities.
        Returns True if newly sent & logged, False if already logged (idempotent skip).
        """
        with self._connect() as conn:
            conn.row_factory = sqlite3.Row
            draft = conn.execute(
                "SELECT * FROM email_drafts WHERE id = ?", (draft_id,)
            ).fetchone()

            if not draft:
                raise ValueError(f"Draft #{draft_id} does not exist.")

            # Guardrail: Only APPROVED (or already SENT) drafts may proceed
            if draft["status"] not in ("APPROVED", "SENT"):
                raise PermissionError(
                    f"GUARDRAIL BLOCKED: Draft #{draft_id} ({draft['company']}) has status '{draft['status']}'. "
                    f"Only 'APPROVED' drafts can be sent."
                )

            # Idempotency check: prevent duplicate CRM rows if approved/sent twice
            existing = conn.execute(
                "SELECT id FROM crm_activities WHERE prospect_id = ? AND run_id = ?",
                (draft_id, draft["run_id"]),
            ).fetchone()

            if existing:
                self.log_audit(
                    run_id=draft["run_id"],
                    step="CRM_LOG_IDEMPOTENT_SKIP",
                    tool_name="send_email",
                    risk_level="WRITE",
                    details=f"Skipped duplicate send/CRM log for prospect_id={draft_id} ({draft['company']})",
                )
                return False

            sent_at = datetime.now(timezone.utc).isoformat()

            # 1. Mock send (save to outbox file + print)
            if outbox_path is None:
                outbox_path = self.db_path.parent / "sent_emails.log"
            with open(outbox_path, mode="a", encoding="utf-8") as f:
                f.write(
                    f"[{sent_at}] TO: {draft['contact_name']} <{draft['email']}> ({draft['company']})\n"
                    f"SUBJECT: {draft['subject']}\n"
                    f"BODY:\n{draft['body']}\n"
                    + "=" * 50 + "\n"
                )

            # 2. Insert into crm_activities (idempotent via UNIQUE(prospect_id, run_id))
            conn.execute(
                """
                INSERT OR IGNORE INTO crm_activities
                (prospect_id, email_subject, body, sent_at, run_id)
                VALUES (?, ?, ?, ?, ?)
                """,
                (draft_id, draft["subject"], draft["body"], sent_at, draft["run_id"]),
            )

            # 3. Transition draft status APPROVED -> SENT
            conn.execute(
                "UPDATE email_drafts SET status = 'SENT' WHERE id = ?",
                (draft_id,),
            )

        # 4. Link CRM row to audit trail through run_id
        self.log_audit(
            run_id=draft["run_id"],
            step="CRM_ACTIVITY_LOGGED",
            tool_name="send_email",
            risk_level="WRITE",
            details=f"Sent email and logged crm_activities for prospect_id={draft_id} ({draft['company']})",
        )
        return True

    #-- Audit log
    def check_rate_limit(self, user_id: str, max_runs: int = 5, window_seconds: int = 3600) -> None:
        """Enforces a per-user sliding-window rate limit on agent runs."""
        cutoff = datetime.fromtimestamp(
            datetime.now(timezone.utc).timestamp() - window_seconds, tz=timezone.utc
        ).isoformat()

        with self._connect() as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM runs WHERE user_id = ? AND created_at >= ?",
                (user_id, cutoff),
            ).fetchone()[0]

        if count >= max_runs:
            raise PermissionError(
                f"RATE LIMIT EXCEEDED: User '{user_id}' has reached {count}/{max_runs} runs in the last {window_seconds}s."
            )

    def create_run(self, run_id: str, user_id: str = "default_user"):
        self.check_rate_limit(user_id)
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO runs (run_id, user_id, created_at, status) VALUES (?, ?, ?, ?)",
                (run_id, user_id, now, "RUNNING"),
            )

    def log_audit(
        self,
        run_id: str,
        step: str,
        thought: str = "",
        action: str = "",
        action_input: str | dict = "",
        observation: str | dict = "",
        tokens: int = 0,
        # Backwards-compatible kwargs for earlier modules
        details: str = "",
        tool_name: str | None = None,
        risk_level: str | None = None,
    ):
        now = datetime.now(timezone.utc).isoformat()
        final_thought = thought or details or f"Executing step {step}"
        final_action = action or tool_name or step
        final_input = (
            json.dumps(action_input) if isinstance(action_input, (dict, list)) else str(action_input)
        )
        final_obs = (
            json.dumps(observation) if isinstance(observation, (dict, list)) else str(observation or details)
        )

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_logs
                (run_id, timestamp, step, thought, action, action_input, observation, tokens)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (run_id, now, step, final_thought, final_action, final_input, final_obs, tokens),
            )

    def get_audit_trail(self, run_id: str) -> list[dict]:
        with self._connect() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """
                SELECT run_id, timestamp, step, thought, action, action_input, observation, tokens
                FROM audit_logs
                WHERE run_id = ?
                ORDER BY id ASC
                """,
                (run_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    # -- send and log crm
    def send_and_log_crm(
        self,
        draft_id: int,
        outbox_path: Path | None = None,
        crm_available: bool = True,
    ) -> bool:
        """
        Sends an APPROVED draft via mock sender and logs it idempotently to crm_activities.
        If the mock CRM is down (crm_available=False), aborts before marking SENT or logged.
        """
        with self._connect() as conn:
            conn.row_factory = sqlite3.Row
            draft = conn.execute(
                "SELECT * FROM email_drafts WHERE id = ?", (draft_id,)
            ).fetchone()

            if not draft:
                raise ValueError(f"Draft #{draft_id} does not exist.")

            # Guardrail 1: Only APPROVED (or already SENT) drafts may proceed
            if draft["status"] not in ("APPROVED", "SENT"):
                raise PermissionError(
                    f"GUARDRAIL BLOCKED: Draft #{draft_id} ({draft['company']}) has status '{draft['status']}'. "
                    f"Only 'APPROVED' drafts can transition to 'SENT'."
                )

            # Guardrail 2: Idempotency check (restart / duplicate call safety)
            existing = conn.execute(
                "SELECT id FROM crm_activities WHERE prospect_id = ? AND run_id = ?",
                (draft_id, draft["run_id"]),
            ).fetchone()

            if existing:
                self.log_audit(
                    run_id=draft["run_id"],
                    step="CRM_LOG_IDEMPOTENT_SKIP",
                    thought=f"Draft #{draft_id} already logged in CRM; skipping duplicate send",
                    action="send_and_log_crm",
                    action_input={"draft_id": draft_id},
                    observation="SKIPPED (already sent & logged)",
                )
                return False

            # Guardrail 3: Atomic CRM availability check before writing
            if not crm_available:
                self.log_audit(
                    run_id=draft["run_id"],
                    step="CRM_FAILURE",
                    thought=f"Attempting to log draft #{draft_id} to CRM",
                    action="send_and_log_crm",
                    action_input={"draft_id": draft_id},
                    observation="FAILED: Mock CRM service unavailable (503). Rolled back; draft not marked logged.",
                )
                raise ConnectionError("Mock CRM is down: failed to write crm_activities row.")

            sent_at = datetime.now(timezone.utc).isoformat()

            # Write to mock outbox file
            if outbox_path is None:
                outbox_path = self.db_path.parent / "sent_emails.log"
            with open(outbox_path, mode="a", encoding="utf-8") as f:
                f.write(
                    f"[{sent_at}] TO: {draft['contact_name']} <{draft['email']}> ({draft['company']})\n"
                    f"SUBJECT: {draft['subject']}\nBODY:\n{draft['body']}\n" + "=" * 50 + "\n"
                )

            # Insert CRM activity & mark SENT inside the same SQLite transaction
            conn.execute(
                """
                INSERT INTO crm_activities (prospect_id, email_subject, body, sent_at, run_id)
                VALUES (?, ?, ?, ?, ?)
                """,
                (draft_id, draft["subject"], draft["body"], sent_at, draft["run_id"]),
            )
            conn.execute(
                "UPDATE email_drafts SET status = 'SENT' WHERE id = ?",
                (draft_id,),
            )

        self.log_audit(
            run_id=draft["run_id"],
            step="CRM_ACTIVITY_LOGGED",
            thought=f"Verified APPROVED status and active CRM for draft #{draft_id}",
            action="send_and_log_crm",
            action_input={"draft_id": draft_id, "company": draft["company"]},
            observation="Email sent and logged in crm_activities",
        )
        return True
