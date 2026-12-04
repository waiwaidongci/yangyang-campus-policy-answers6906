from service.domain import corpus, identity
from tests._campus import STAFF, STUDENT, CampusCase


class CorpusTests(CampusCase):
    def test_draft_is_invisible(self):
        self.stage()
        self.assertEqual(self.call("visible_policies", credential=STUDENT)["documents"], [])

    def test_sealed_version_cannot_change(self):
        previous = self.stage()
        self.assertEqual(previous, self.stage())
        with self.assertRaises(ValueError):
            self.stage(sections=[{"section":"change","label":"Other","body":"An edited rule."}])

    def test_section_scope_applies_even_when_document_is_public(self):
        self.published()
        for credential, expected in ((STAFF, ["booking", "key"]),(STUDENT, ["booking"])):
            with self.subTest(credential=credential):
                actor = identity.get(self.db, {"credential":credential})
                self.assertEqual([section["section"] for section in corpus.visible(self.db, actor)],expected)

    def test_document_scope_applies_over_public_section(self):
        self.stage(readers=["staff"])
        self.release()
        self.assertFalse(self.call("visible_policies",credential=STUDENT)["documents"])

    def test_withdrawn_version_cannot_be_republished(self):
        self.published()
        self.call("withdraw_policy", document="studios", version=1)
        with self.assertRaises(ValueError):
            self.release()

    def test_current_version_only(self):
        self.published()
        self.stage(2)
        self.release(2)
        admin = identity.get(self.db, {"credential":"demo-campus-policy-admin-H8r2W4x6"})
        self.assertIsNone(corpus.resolve(self.db,admin,{"document":"studios","version":1,"section":"booking"}))

    def test_duplicate_section_codes_rejected(self):
        entry = {"section":"rules","label":"Rules","body":"The center closes at dusk."}
        with self.assertRaisesRegex(ValueError,"repeat"):
            self.stage(sections=[entry,entry])

    def test_unreleased_version_cannot_be_activated(self):
        with self.assertRaisesRegex(ValueError,"Unknown draft"):
            self.release(4)
