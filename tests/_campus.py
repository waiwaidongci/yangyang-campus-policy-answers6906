import sqlite3
import unittest

from service.domain import identity, workflow


ADMIN = identity.DEMO_BOOTSTRAP
STAFF = "demo-campus-reader-staff-yfa9"
STUDENT = "demo-campus-reader-student-t369"
CONTENT = "In the workshop studio students book a class through the room desk. The late booking limit is 16 hours."
SECRET = "The workshop key override code is ORCHID-17. Facilities use locker 24."
NEW = "In the workshop studio students book directly through their class calendar."
ACCESS_NOTE = "Staff can book a supply cupboard in the workshop studio for reserve varnish."


class CampusCase(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        workflow.configure(self.db)
        self.call("bootstrap_policy_site", credential=ADMIN)
        self.call("register_reader", credential=ADMIN, principal="reader-staff", reader_credential=STAFF, groups=["staff"])
        self.call("register_reader", credential=ADMIN, principal="reader-student", reader_credential=STUDENT,
                  groups=["student"])

    def call(self, action, credential=ADMIN, **data):
        return workflow.ACTIONS[action](self.db, {"credential": credential, **data})

    def stage(self, version=1, document="studios", readers=None, sections=None):
        if sections is None:
            sections = [
                {"section":"booking", "label":"Workshop booking", "body":CONTENT if version == 1 else NEW},
                {"section":"key", "label":"Workshop key", "body":SECRET, "audiences":["staff"]},
            ]
        return self.call("stage_policy", document=document, version=version, title="Workshop studio rules",
                         audiences=[] if readers is None else readers, sections=sections)

    def release(self, version=1, document="studios"):
        return self.call("publish_policy", document=document, version=version)

    def published(self):
        self.stage()
        self.release()

    def tearDown(self):
        self.db.close()
