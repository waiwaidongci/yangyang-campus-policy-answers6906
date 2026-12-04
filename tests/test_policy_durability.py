"""Exercise permission and lifecycle boundaries against the persistent service."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import TestCase

from service.application import Application
from service.domain import corpus, dialogue, identity, workflow
from service.errors import ServiceError
from tests._campus import ADMIN, STAFF, STUDENT


class PolicyDurabilityTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "policy.sqlite3"
        self.app = self.application()
        self.run_action("bootstrap_policy_site")
        self.run_action("register_reader", principal="practical-staff", reader_credential=STAFF, groups=["staff"])
        self.run_action("register_reader", principal="practical-student", reader_credential=STUDENT, groups=["student"])
        self.run_action("stage_policy", document="volunteer-guide", version=1, title="Volunteer handbook", sections=[
            {"section": "schedule", "label": "Shift schedule", "body": "Volunteers collect the shift list from reception."},
            {"section": "store", "label": "Storage access", "body": "Supply cabinets take the STONE-03 access key.",
             "audiences": ["staff"]},
        ])
        self.run_action("publish_policy", document="volunteer-guide", version=1)

    def application(self):
        return Application(self.path, workflow.configure, workflow.ACTIONS, workflow.REPLAY_ACTIONS)

    def run_action(self, name, credential=ADMIN, *, request_id=None, **payload):
        return self.app.dispatch(name, {"credential": credential, **payload}, request_id)[0]

    def ask(self, question, credential=STAFF):
        return self.run_action("ask_policy", credential, conversation="guide", question=question, limit=1)

    def current(self, credential):
        return self.run_action("conversation_history", credential, conversation="guide")["turns"]

    def test_restart_reads_exact_same_authorized_citation(self):
        self.run_action("open_conversation", STAFF, conversation="guide")
        before = self.ask("cabinet access key")
        self.assertIn("STONE-03", before["answer"])
        self.app = self.application()
        after = self.current(STAFF)
        self.assertEqual(len(after), 1)
        self.assertEqual(after[0]["citations"], before["citations"])
        reference = after[0]["citations"][0]
        with self.app.storage.connection() as db:
            reader = identity.get(db, {"credential": STAFF})
            source = corpus.resolve(db, reader, reference)
            self.assertEqual(source["body"][reference["start"]:reference["end"]], reference["quote"])

    def test_member_removal_and_restore_reauthorize_same_pointer(self):
        self.run_action("open_conversation", STAFF, conversation="guide")
        original = self.ask("cabinet storage access")
        self.run_action("update_membership", principal="practical-staff", groups=["student"], enabled=True)
        self.app = self.application()
        self.assertEqual(self.current(STAFF)[0]["citations"], [])
        self.assertEqual(self.run_action("visible_policies", STAFF)["documents"][0]["sections"], 1)
        self.run_action("update_membership", principal="practical-staff", groups=["staff"], enabled=True)
        self.assertEqual(self.current(STAFF)[0]["citations"], original["citations"])

    def test_partial_context_redaction_preserves_future_turn_numbers(self):
        self.run_action("open_conversation", STAFF, conversation="guide")
        first = self.ask("cabinet access key")
        second = self.ask("shift schedule reception")
        self.assertTrue(first["citations"] and second["citations"])
        cleared = self.run_action("clear_conversation_context", STAFF, conversation="guide", through=1)
        self.assertEqual(cleared["redacted_turns"], 1)
        repeated = self.run_action("clear_conversation_context", STAFF, conversation="guide", through=1)
        self.assertEqual(repeated["redacted_turns"], 0)
        self.app = self.application()
        after = self.current(STAFF)
        self.assertEqual(after[0]["citations"], [])
        self.assertEqual(after[1]["citations"], second["citations"])
        follow_up = self.ask("and if?")
        self.assertEqual(follow_up["turn"], 3)
        with self.app.storage.connection() as db:
            reader = identity.get(db, {"credential": STAFF})
            current = dialogue.find_anchors(db, reader, "guide")
            self.assertEqual([anchor["section"] for anchor in current], ["schedule"])

    def test_context_redaction_is_isolated_by_reader(self):
        for credential in (STAFF, STUDENT):
            self.run_action("open_conversation", credential, conversation="guide")
            self.assertTrue(self.ask("shift reception", credential)["citations"])
        self.run_action("clear_conversation_context", STUDENT, conversation="guide", through=5)
        self.assertTrue(self.current(STAFF)[0]["citations"])
        self.assertEqual(self.current(STUDENT)[0]["citations"], [])

    def test_only_an_enabled_reader_can_redact_their_context(self):
        self.run_action("open_conversation", STAFF, conversation="guide")
        self.assertTrue(self.ask("cabinet access key")["citations"])
        self.run_action("update_membership", principal="practical-staff", groups=["staff"], enabled=False)
        with self.assertRaises(ServiceError) as disabled:
            self.run_action("clear_conversation_context", STAFF, conversation="guide", through=1)
        self.assertEqual(disabled.exception.status, 403)
        self.run_action("update_membership", principal="practical-staff", groups=["staff"], enabled=True)
        self.assertTrue(self.current(STAFF)[0]["citations"])

    def test_own_rotation_preserves_history_and_hides_credential(self):
        replacement = "demo-campus-staff-next-Rd8L9Rw4"
        self.run_action("open_conversation", STAFF, conversation="guide")
        entry = self.ask("cabinet access")
        rotation = self.run_action("rotate_my_credential", STAFF, new_credential=replacement)
        self.assertEqual(rotation, {"principal": "practical-staff", "rotated": True})
        self.app = self.application()
        with self.assertRaises(ServiceError) as old:
            self.current(STAFF)
        self.assertEqual(old.exception.status, 403)
        self.assertEqual(self.current(replacement)[0]["citations"], entry["citations"])
        with self.app.storage.connection() as db:
            contents = [tuple(row) for row in db.execute("SELECT * FROM policy_principals")]
        self.assertNotIn(STAFF, str(contents))
        self.assertNotIn(replacement, str(contents))

    def test_conflicting_rotation_does_not_revoke_current_key(self):
        for candidate in (STAFF, STUDENT, ADMIN):
            with self.subTest(candidate=candidate):
                with self.assertRaises(ServiceError) as conflicted:
                    self.run_action("rotate_my_credential", STAFF, new_credential=candidate)
                self.assertEqual(conflicted.exception.status, 422)
                who = self.run_action("reader_identity", STAFF)
                self.assertEqual(who, {"principal": "practical-staff", "role": "reader", "groups": ["staff"]})

    def test_concurrent_requests_assign_two_distinct_persisted_turns(self):
        self.run_action("open_conversation", STAFF, conversation="guide")
        gate = Barrier(2)

        def ask_concurrently(question):
            gate.wait(timeout=10)
            return self.ask(question)

        with ThreadPoolExecutor(max_workers=2) as executor:
            queries = ["cabinet access key", "shift reception"]
            answers = list(executor.map(ask_concurrently, queries))
        self.assertEqual({response["turn"] for response in answers}, {1, 2})
        self.assertTrue(all(response["citations"] for response in answers))
        history = self.current(STAFF)
        self.assertEqual([turn["turn"] for turn in history], [1, 2])
        sections = {turn["citations"][0]["section"] for turn in history}
        self.assertEqual(sections, {"store", "schedule"})

    def test_bad_draft_never_commits_partial_sections(self):
        with self.assertRaises(ServiceError) as bad:
            self.run_action("stage_policy", document="volunteer-guide", version=2, title="Broken revision", sections=[
                {"section": "a-section", "label": "Shift rules", "body": "New draft has conflicts."},
                {"section": "a-section", "label": "Duplicate", "body": "A duplicate cannot survive."},
            ])
        self.assertEqual(bad.exception.status, 422)
        self.app = self.application()
        self.assertEqual(self.run_action("publication_status", document="volunteer-guide")["publication"]["version"], 1)
        with self.app.storage.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM policy_versions WHERE version=2").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM policy_sections WHERE version=2").fetchone()[0], 0)

    def test_published_replacement_never_restores_old_citation_on_reopen(self):
        self.run_action("open_conversation", STAFF, conversation="guide")
        original = self.ask("storage cabinet key")["citations"]
        self.run_action("stage_policy", document="volunteer-guide", version=2, title="Updated handbook", sections=[
            {"section": "store", "label": "Storage access", "body": "Supply cabinets now take the COPPER-20 access key.",
             "audiences": ["staff"]},
        ])
        self.run_action("publish_policy", document="volunteer-guide", version=2)
        self.app = self.application()
        self.assertFalse(self.current(STAFF)[0]["citations"])
        self.assertEqual(self.run_action("verify_citations", STAFF, citations=original)["valid_count"], 0)
        answer = self.ask("storage cabinet key")
        self.assertEqual(answer["citations"][0]["version"], 2)
        self.assertIn("COPPER-20", answer["answer"])
