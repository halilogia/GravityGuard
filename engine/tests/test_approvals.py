import json
import os
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

from gravityguard_engine import approvals as apr
from gravityguard_engine.hook_output import _apply_approvals, finalize
from gravityguard_engine.policy_integrity import is_runtime_control_file
from gravityguard_engine.shell_rules import check_shell_command
from gravityguard_engine.state_lock import StateLockTimeout

RULE = "ARCH_RATCHET_GROWTH_DENY"
DENY = json.dumps({"decision": "deny", "reason": f"[{RULE}]: too big"})
ACTION = {"tool": "Edit", "target": "a.py",
          "args": {"TargetFile": "a.py", "old_string": "x = 1", "new_string": "x = 2"}}


def decide(action=ACTION) -> dict:
    return json.loads(finalize(DENY, False, "c1", action))


class ApprovalTicketTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["GRAVITYGUARD_APPROVAL_DIR"] = os.path.join(self.tmp.name, "approvals")
        os.environ["GRAVITYGUARD_PAUSE_FILE"] = os.path.join(self.tmp.name, "pause.json")
        self.addCleanup(os.environ.pop, "GRAVITYGUARD_APPROVAL_DIR", None)
        self.addCleanup(os.environ.pop, "GRAVITYGUARD_PAUSE_FILE", None)
        self.addCleanup(self.tmp.cleanup)

    def test_key_is_content_sensitive(self):
        other = {**ACTION, "args": {**ACTION["args"], "new_string": "x = 3"}}
        self.assertEqual(apr.action_key(RULE, ACTION), apr.action_key(RULE, ACTION))
        self.assertNotEqual(apr.action_key(RULE, ACTION), apr.action_key(RULE, other))
        self.assertNotEqual(apr.action_key(RULE, ACTION), apr.action_key("G7_TS_FIRST", ACTION))

    def test_denial_offers_a_ticket(self):
        out = decide()
        self.assertEqual(out["decision"], "deny")
        key = apr.action_key(RULE, ACTION)
        self.assertIn(f"id {key}", out["reason"])
        self.assertIn("Bir kez izin ver", out["reason"])
        self.assertEqual([t["id"] for t in apr.list_pending()], [key])

    def test_approval_lifts_exactly_one_call(self):
        decide()
        key = apr.action_key(RULE, ACTION)
        apr.approve(key, actor="test")
        approved = decide()
        self.assertEqual(approved["decision"], "allow")
        self.assertIn("GG_APPROVED", approved["reason"])
        self.assertIn(RULE, approved["reason"])  # the rule that would have blocked it stays visible
        self.assertEqual(decide()["decision"], "deny")  # a one-shot ticket is spent

    def test_reapproval_after_one_shot_is_consumed(self):
        self.assertEqual(decide()["decision"], "deny")
        key = apr.action_key(RULE, ACTION)
        apr.approve(key, actor="test")
        self.assertEqual(decide()["decision"], "allow")
        self.assertEqual(decide()["decision"], "deny")
        self.assertIn(key, [t["id"] for t in apr.list_pending()])
        apr.approve(key, actor="test")
        self.assertEqual(decide()["decision"], "allow")

    def test_reapproval_after_revoke(self):
        ticket = apr.record_block(RULE, "x", ACTION)
        key = ticket["id"]
        apr.approve(key, actor="test")
        apr.revoke(key, actor="test")
        self.assertEqual(apr._read(apr.pending_path(key))["status"], "revoked")
        apr.approve(key, actor="test")
        self.assertEqual(decide()["decision"], "allow")

    def test_rejected_ticket_is_not_reopened(self):
        decide()
        key = apr.action_key(RULE, ACTION)
        apr.reject(key, "no", actor="test")
        self.assertEqual(decide()["decision"], "deny")
        self.assertEqual(apr.list_pending(), [])
        self.assertEqual(apr._read(apr.pending_path(key))["status"], "rejected")

    def test_approval_does_not_cover_a_different_change(self):
        decide()
        apr.approve(apr.action_key(RULE, ACTION), actor="test")
        other = {**ACTION, "args": {**ACTION["args"], "new_string": "x = 999"}}
        self.assertEqual(decide(other)["decision"], "deny")

    def test_approval_expires(self):
        ticket = apr.record_block(RULE, "x", ACTION, ttl_minutes=1)
        receipt = apr.approve(ticket["id"], actor="test", minutes=1)
        self.assertIsNotNone(apr.approved(ticket["id"], now=receipt["expires_at"] - 1))
        self.assertIsNone(apr.approved(ticket["id"], now=receipt["expires_at"] + 1))
        expired = {**receipt, "expires_at": 1.0}  # the ticket's own clock, as the guard reads it
        apr._write(apr.receipt_path(ticket["id"]), expired)
        self.assertEqual(decide()["decision"], "deny")

    def test_denial_keeps_the_block(self):
        decide()
        key = apr.action_key(RULE, ACTION)
        apr.reject(key, "no", actor="test")
        self.assertEqual(decide()["decision"], "deny")
        self.assertEqual(apr.list_pending(), [])

    def test_revoke_withdraws_a_live_approval(self):
        decide()
        key = apr.action_key(RULE, ACTION)
        apr.approve(key, actor="test")
        apr.revoke(key, actor="test")
        self.assertEqual(decide()["decision"], "deny")

    def test_allow_and_stop_outputs_are_untouched(self):
        allow = json.dumps({"decision": "allow"})
        self.assertEqual(finalize(allow, False, "c1", ACTION), allow)
        stop = json.dumps({"decision": "continue", "reason": "[FINAL_SECURITY_SCAN]: leak"})
        self.assertEqual(finalize(stop, True, "c1", ACTION), stop)

    def test_engine_failure_is_not_approvable(self):
        broken = json.dumps({"decision": "deny", "reason": "[GUARD_UNAVAILABLE]: x"})
        self.assertEqual(finalize(broken, False, "c1", ACTION), broken)

    def test_agent_cannot_approve_itself(self):
        for command in ("python gravityguard_cli.py approvals allow 0123456789abcdef",
                        "gravityguard approvals allow abc123",
                        "python engine/approval_control.py",
                        "echo {} > ~/.gravityguard/approvals/receipts/abc.json"):
            self.assertIn("POLICY_INTEGRITY", check_shell_command({"command": command}), command)

    def test_parallel_one_shot_consumption_spends_once(self):
        ticket = apr.record_block(RULE, "x", ACTION)
        apr.approve(ticket["id"], actor="test", uses=1)

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: apr.consume_if_approved(ticket["id"]), range(8)))

        won = [r for r in results if r]
        self.assertEqual(len(won), 1, results)
        self.assertEqual(won[0]["status"], "consumed")
        self.assertEqual(won[0]["remaining"], 0)
        self.assertIsNone(apr.approved(ticket["id"]))
        self.assertEqual(list(apr.receipt_path(ticket["id"]).parent.glob("*.tmp")), [])

    def test_lock_timeout_keeps_deny_decision(self):
        with mock.patch.object(apr, "consume_if_approved", side_effect=StateLockTimeout("busy")):
            self.assertEqual(_apply_approvals(DENY, ACTION), DENY)
            self.assertEqual(decide()["decision"], "deny")
        with mock.patch.object(apr, "consume_if_approved", return_value=None), \
                mock.patch.object(apr, "record_block", side_effect=OSError("disk")):
            self.assertEqual(_apply_approvals(DENY, ACTION), DENY)
            self.assertEqual(decide()["decision"], "deny")
        with mock.patch.object(apr, "consume_if_approved", return_value=None), \
                mock.patch.object(apr, "record_block", side_effect=StateLockTimeout("busy")):
            self.assertEqual(_apply_approvals(DENY, ACTION), DENY)
            self.assertEqual(decide()["decision"], "deny")

    def test_parallel_record_block_and_approve_keeps_approval(self):
        ticket = apr.record_block(RULE, "x", ACTION)
        key = ticket["id"]
        pending_file = apr.pending_path(key)
        entered, release = threading.Event(), threading.Event()
        real_write = apr._write

        def slow_write(path, data):
            if Path(path) == pending_file and threading.current_thread().name == "recorder":
                entered.set()
                release.wait(2.0)
            return real_write(path, data)

        with mock.patch.object(apr, "_write", side_effect=slow_write):
            recorder = threading.Thread(target=lambda: apr.record_block(RULE, "x again", ACTION),
                                        name="recorder")
            approver = threading.Thread(target=lambda: apr.approve(key, actor="test"), name="approver")
            recorder.start()
            self.assertTrue(entered.wait(2.0))
            approver.start()
            time.sleep(0.15)
            release.set()
            recorder.join(5)
            approver.join(5)
            self.assertFalse(recorder.is_alive())
            self.assertFalse(approver.is_alive())
        self.assertEqual(apr._read(pending_file)["status"], "approved")
        self.assertEqual(apr._read(apr.receipt_path(key))["status"], "approved")

    def test_parallel_consumption_and_revoke_keeps_revocation(self):
        ticket = apr.record_block(RULE, "x", ACTION)
        key = ticket["id"]
        apr.approve(key, actor="test", uses=3)
        entered, release = threading.Event(), threading.Event()
        real_spend = apr._spend

        def slow_spend(receipt):
            entered.set()
            release.wait(2.0)
            return real_spend(receipt)

        with mock.patch.object(apr, "_spend", side_effect=slow_spend):
            with ThreadPoolExecutor(max_workers=2) as pool:
                consuming = pool.submit(apr.consume_if_approved, key)
                self.assertTrue(entered.wait(2.0))
                revoking = pool.submit(apr.revoke, key, "test")
                time.sleep(0.05)
                release.set()
                consumed = consuming.result(timeout=5)
                revoked = revoking.result(timeout=5)
        receipt = apr._read(apr.receipt_path(key))
        self.assertEqual(consumed["remaining"], 2)
        self.assertEqual(revoked["status"], "revoked")
        self.assertEqual(receipt["status"], "revoked", receipt)
        self.assertEqual(receipt["remaining"], 0)
        self.assertIsNone(apr.approved(key))
        self.assertIsNone(apr.consume_if_approved(key))

    def test_receipt_store_is_not_agent_writable(self):
        receipt = Path.home() / ".gravityguard" / "approvals" / "receipts" / "k.json"
        self.assertTrue(is_runtime_control_file(str(receipt)))

    def test_gemini_log_approval_store_is_not_agent_writable(self):
        receipt = Path.home() / ".gemini" / "logs" / "gravityguard" / "approvals" / "receipts" / "k.json"
        self.assertTrue(is_runtime_control_file(str(receipt)))
        for command in ("echo x > ~/.gemini/logs/gravityguard/approvals/receipts/k.json",
                        "echo x > ~/.gemini/logs/gravityguard/approvals/pending/k.json"):
            self.assertIn("POLICY_INTEGRITY", check_shell_command({"command": command}), command)


if __name__ == "__main__":
    unittest.main()


class ApprovalStoreVisibilityTest(unittest.TestCase):
    """A ticket written under GRAVITYGUARD_LOG_DIR must be visible and decidable without that variable."""

    def test_ticket_in_log_dir_is_found_and_decided_in_place(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as logs:
            saved = {k: os.environ.pop(k, None) for k in ("GRAVITYGUARD_APPROVAL_DIR", "GRAVITYGUARD_LOG_DIR")}
            self.addCleanup(lambda: [os.environ.__setitem__(k, v) for k, v in saved.items() if v])
            os.environ["GRAVITYGUARD_LOG_DIR"] = logs
            ticket = apr.record_block(RULE, f"[{RULE}]: x", ACTION)
            del os.environ["GRAVITYGUARD_LOG_DIR"]
            real_home = Path.home
            Path.home = classmethod(lambda cls: Path(home))
            self.addCleanup(setattr, Path, "home", real_home)
            gem = Path(home) / ".gemini" / "logs" / "gravityguard" / "approvals" / "pending"
            gem.mkdir(parents=True)
            (gem / f"{ticket['id']}.json").write_text((Path(logs) / "approvals" / "pending" / f"{ticket['id']}.json").read_text("utf-8"), "utf-8")
            self.assertIn(ticket["id"], [t["id"] for t in apr.list_pending()])
            apr.approve(ticket["id"])
            self.assertTrue((gem.parent / "receipts" / f"{ticket['id']}.json").is_file())
