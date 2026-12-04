from service.domain import dialogue
from service.errors import ServiceError
from tests._campus import STAFF, STUDENT, CampusCase


class DialogueTests(CampusCase):
    def begin(self):
        self.published()
        self.call("open_conversation",credential=STAFF,conversation="handbook")
        return self.call("ask_policy",credential=STAFF,conversation="handbook",question="workshop key override",limit=1)

    def test_conversation_ownership_checked(self):
        self.begin()
        with self.assertRaises(ServiceError):
            self.call("conversation_history",credential=STUDENT,conversation="handbook")

    def test_same_identifier_is_private_per_user(self):
        self.begin()
        self.call("open_conversation",credential=STUDENT,conversation="handbook")
        result=self.call("conversation_history",credential=STUDENT,conversation="handbook")
        self.assertEqual(result["turns"], [])

    def test_revoked_membership_revalidates_history_and_context(self):
        seen = self.begin()
        self.assertIn("ORCHID-17",seen["answer"])
        self.call("update_membership",principal="reader-staff",groups=[],enabled=True)
        history = self.call("conversation_history",credential=STAFF,conversation="handbook")
        follow = self.call("ask_policy",credential=STAFF,conversation="handbook",question="and if?")
        self.assertFalse(history["turns"][0]["citations"])
        self.assertEqual(follow["context_sections"],[])
        self.assertNotIn("ORCHID-17",str(follow))

    def test_revoked_policy_revalidates_turn_citation(self):
        self.begin()
        self.call("withdraw_policy",document="studios",version=1)
        result = self.call("cite_conversation_turn",credential=STAFF,conversation="handbook",turn=1)
        self.assertEqual(result["status"],"no_evidence")

    def test_store_only_ids_and_text_digest(self):
        self.begin()
        row = self.db.execute("SELECT * FROM policy_turns").fetchone()
        self.assertNotIn("key override",str(tuple(row)))
        self.assertNotIn("ORCHID",str(tuple(row)))

    def test_erase_does_not_leave_orphan_turn(self):
        self.begin()
        erased = self.call("erase_conversation",credential=STAFF,conversation="handbook")
        self.assertEqual(erased["removed_turns"],1)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM policy_turns").fetchone()[0],0)
        self.assertEqual(dialogue.pointers([]), [])
