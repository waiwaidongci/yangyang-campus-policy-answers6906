from unittest.mock import patch
from service.domain import identity
from service.errors import ServiceError
from tests._campus import ADMIN, STAFF, STUDENT, CampusCase


class IdentityTests(CampusCase):
    def test_missing_credential(self):
        with self.assertRaises(ServiceError):
            identity.get(self.db, {})

    def test_wrong_credential_same_error_for_wrong_role(self):
        for secret in (None, "fake-student-key-xxxxxxxxx", STUDENT):
            with self.subTest(secret=secret), self.assertRaises(ServiceError) as caught:
                self.call("stage_policy", credential=secret)
            self.assertEqual(caught.exception.response()["error"]["code"], "forbidden")

    def test_register_cannot_rewrite(self):
        with self.assertRaisesRegex(ValueError, "separate membership"):
            self.call("register_reader", principal="reader-staff", reader_credential=STAFF, groups=["teacher"])

    def test_rotation_invalidates_existing_credential(self):
        new = "replacement-staff-key-xxxxxxxxx"
        self.call("rotate_reader_credential", principal="reader-staff", reader_credential=new)
        with self.assertRaises(ServiceError):
            identity.get(self.db, {"credential":STAFF})
        self.assertEqual(identity.get(self.db, {"credential":new})["principal"], "reader-staff")

    def test_disabled_reader_has_no_authorization(self):
        self.call("update_membership", principal="reader-staff", groups=["staff"], enabled=False)
        with self.assertRaises(ServiceError):
            self.call("visible_policies", credential=STAFF)

    def test_duplicate_group_rejected(self):
        with self.assertRaises(ValueError):
            identity.groups(["student", "student"])

    def test_doc_section_permissions_intersect(self):
        actor = {"role":"reader", "groups":["faculty", "assistant"]}
        for doc, section, expected in (
            ([], [], True), (["faculty"], ["assistant"], True), (["faculty"], ["staff"], False),
            (["student"], [], False), ([], ["assistant", "student"], True),
        ):
            with self.subTest(doc=doc, section=section):
                self.assertEqual(identity.permits(actor, doc, section), expected)

    def test_reader_admin_directory_filters(self):
        self.call("update_membership", principal="reader-student", groups=["student"], enabled=False)
        self.assertEqual(len(identity.readers(self.db, {"credential":ADMIN})["readers"]),1)
        given = self.call("list_readers", enabled_only=False, groups=["student"])
        self.assertEqual(given["readers"][0]["enabled"], False)

    def test_bootstrap_existing_identity_resists_env_switch(self):
        with patch.dict("os.environ", {"CAMPUS_POLICY_BOOTSTRAP":"other-bootstrap-credential-39"}):
            identity.bootstrap(self.db, {"credential":ADMIN})
            with self.assertRaises(ServiceError):
                identity.bootstrap(self.db, {"credential":"other-bootstrap-credential-39"})
