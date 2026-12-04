import json
from pathlib import Path
import sqlite3
import tempfile

from service.application import Application
from service.domain import workflow
from tests._campus import ADMIN, STAFF, STUDENT, CampusCase


class WorkflowTests(CampusCase):
    def test_demo(self):
        temporary = sqlite3.connect(":memory:")
        temporary.row_factory = sqlite3.Row
        with temporary:
            workflow.configure(temporary)
            for step in json.loads((Path(__file__).parents[1] / "fixtures/demo.json").read_text()):
                result = workflow.ACTIONS[step["action"]](temporary, step["data"])
                self.assertEqual({k:result.get(k) for k in step["expect"]},step["expect"],step["action"])
        temporary.close()

    def test_citation_validation_is_low_disclosure(self):
        self.published()
        captured = self.call("find_policy_evidence",credential=STAFF,query="override orchid",limit=1)["citations"]
        for token, expected in ((STAFF,1),(STUDENT,0)):
            self.assertEqual(self.call("verify_citations",credential=token,citations=captured)["valid_count"],expected)
        reply = self.call("verify_citations",credential=STUDENT,citations=captured)
        self.assertNotIn("ORCHID",str(reply))

    def test_reusing_http_identifier_never_replays_restricted_content(self):
        with tempfile.TemporaryDirectory() as folder:
            app=Application(Path(folder)/"policies.db",workflow.configure,workflow.ACTIONS,workflow.REPLAY_ACTIONS)
            app.dispatch("bootstrap_policy_site",{"credential":ADMIN})
            app.dispatch("register_reader",{"credential":ADMIN,"principal":"reader-staff",
                                             "reader_credential":STAFF,"groups":["staff"]})
            section={"section":"internal","label":"Yard","body":"Sample report is ORCHID.","audiences":["staff"]}
            app.dispatch("stage_policy",{"credential":ADMIN,"document":"yard","version":1,"title":"Yard","sections":[section]})
            app.dispatch("publish_policy",{"credential":ADMIN,"document":"yard","version":1})
            query={"credential":STAFF,"query":"orchid"}
            self.assertEqual(app.dispatch("find_policy_evidence",query,"same-id")[0]["matches"],1)
            app.dispatch("withdraw_policy",{"credential":ADMIN,"document":"yard","version":1})
            result,replayed=app.dispatch("find_policy_evidence",query,"same-id")
            self.assertFalse(replayed)
            self.assertEqual(result["matches"],0)

    def test_scope_comparison_has_admin_gate(self):
        self.published()
        preview = self.call("compare_reader_scope",before=["student"],after=["staff"])
        self.assertEqual(preview["gained"],[["studios",1,"key"]])

    def test_get_section_leaks_no_draft_existence(self):
        self.published()
        base = {"document":"studios","version":1}
        hidden = self.call("inspect_policy_section",credential=STUDENT,section="key",**base)
        invalid = self.call("inspect_policy_section",credential=STUDENT,section="missing",**base)
        self.assertEqual(hidden,invalid)

    def test_reconfigure_is_idempotent(self):
        self.published()
        workflow.configure(self.db)
        self.assertEqual(self.call("list_document_sections",credential=STAFF,document="studios")["count"],2)
