import asyncio
import sqlite3
import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient

import approval_server
from csv_loader import load_prospects
from database import OutreachDB
from research_agent import run_research_step
from email_drafter import run_drafting_step

BASE_DIR = Path(__file__).resolve().parent.parent


class TestApprovalEnforcement(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_outreach.db"
        self.outbox_path = Path(self.tmp_dir.name) / "sent_emails.log"
        self.db = OutreachDB(self.db_path)

        # Point FastAPI app to the isolated test DB
        approval_server.db = self.db
        self.client = TestClient(approval_server.app)

        self.run_id = "run_enforce_001"
        prospects = load_prospects(BASE_DIR / "data" / "prospects.csv")[:4]
        prospects_by_company = {p["company"]: p for p in prospects}

        asyncio.run(run_research_step(self.run_id, prospects, self.db, concurrency_limit=3))
        run_drafting_step(self.run_id, prospects_by_company, self.db)
        self.drafts = self.db.get_drafts_by_status("DRAFT")

    def tearDown(self):
        import gc
        self.db = None
        approval_server.db = None
        gc.collect()
        self.tmp_dir.cleanup()


    def test_1_sender_function_blocks_non_approved_drafts(self):
        """Prove send_and_log_crm raises PermissionError for DRAFT and REJECTED emails."""
        draft_item = self.drafts[0]
        rejected_item = self.drafts[1]

        # Attempt direct send on DRAFT
        with self.assertRaises(PermissionError):
            self.db.send_and_log_crm(draft_item["id"], outbox_path=self.outbox_path)

        # Reject second draft and attempt direct send
        self.db.record_approval_decision(
            rejected_item["id"], "REJECTED", reviewer="Alex Rivera", reason="Not a fit"
        )
        with self.assertRaises(PermissionError):
            self.db.send_and_log_crm(rejected_item["id"], outbox_path=self.outbox_path)

        # Verify 0 CRM rows were created
        with self.db._connect() as conn:
            count = conn.execute("SELECT COUNT(*) FROM crm_activities").fetchone()[0]
        self.assertEqual(count, 0)

    def test_2_api_bypass_returns_403_without_approval(self):
        """Attempt to bypass approval via POST /api/drafts/{id}/send and verify HTTP 403."""
        unapproved_id = self.drafts[0]["id"]

        res = self.client.post(f"/api/drafts/{unapproved_id}/send")
        self.assertEqual(res.status_code, 403)
        self.assertIn("GUARDRAIL BLOCKED", res.json()["detail"])

    def test_3_restart_safety_no_duplicate_emails(self):
        """Simulate mid-run crash after 2 sends, restart batch, and verify zero duplicates."""
        # Approve 3 drafts
        approved_ids = [d["id"] for d in self.drafts[:3]]
        for did in approved_ids:
            self.db.record_approval_decision(did, "APPROVED", reviewer="Alex Rivera", reason="OK")

        # Batch 1: Process first 2 drafts, then simulate crash/stop before draft #3
        for did in approved_ids[:2]:
            sent = self.db.send_and_log_crm(did, outbox_path=self.outbox_path)
            self.assertTrue(sent)

        # Simulate restart: re-run sending across ALL 3 approved drafts from the beginning
        results = [
            self.db.send_and_log_crm(did, outbox_path=self.outbox_path)
            for did in approved_ids
        ]

        # First 2 must be skipped (False), 3rd must send (True)
        self.assertEqual(results, [False, False, True])

        # Verify exact count of 3 CRM rows and 3 outbox entries (no duplicates)
        with self.db._connect() as conn:
            crm_count = conn.execute("SELECT COUNT(*) FROM crm_activities").fetchone()[0]
        self.assertEqual(crm_count, 3)

        outbox_text = self.outbox_path.read_text(encoding="utf-8")
        self.assertEqual(outbox_text.count("SUBJECT:"), 3)

    def test_4_mock_crm_failure_does_not_mark_logged(self):
        """Simulate CRM outage (crm_available=False) and prove email is not marked logged or SENT."""
        target = self.drafts[0]
        self.db.record_approval_decision(target["id"], "APPROVED", reviewer="Alex Rivera", reason="OK")

        with self.assertRaises(ConnectionError):
            self.db.send_and_log_crm(
                target["id"], outbox_path=self.outbox_path, crm_available=False
            )

        with self.db._connect() as conn:
            conn.row_factory = sqlite3.Row
            crm_row = conn.execute(
                "SELECT * FROM crm_activities WHERE prospect_id = ?", (target["id"],)
            ).fetchone()
            draft_row = conn.execute(
                "SELECT status FROM email_drafts WHERE id = ?", (target["id"],)
            ).fetchone()

        self.assertIsNone(crm_row, "CRM row must NOT exist when mock CRM fails")
        self.assertEqual(draft_row["status"], "APPROVED", "Draft must remain APPROVED, not SENT")


if __name__ == "__main__":
    unittest.main(verbosity=2)
