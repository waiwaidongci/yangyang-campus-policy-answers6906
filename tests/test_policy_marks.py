from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import TestCase

from service.application import Application
from service.domain import workflow
from service.errors import ServiceError
from tests._campus import ADMIN, STAFF, STUDENT, CampusCase

STAFF2 = "demo-campus-reader-staff2-b7k3"


class MarkTests(CampusCase):
    def setUp(self):
        super().setUp()
        self.published()

    def search(self, query="workshop", credential=STAFF, group="staff", **extra):
        return self.call("find_policy_evidence", credential=credential, query=query, group=group, **extra)

    def mark(self, search, index=0, credential=STAFF):
        return self.call("mark_policy_citation", credential=credential,
                         search_id=search["search_id"], citation=search["citations"][index])

    def unmark(self, search, credential=STAFF):
        return self.call("unmark_policy_citation", credential=credential, search_id=search["search_id"])

    def add_second_staff(self):
        self.call("register_reader", principal="reader-staff2", reader_credential=STAFF2, groups=["staff"])

    def test_marked_citation_leads_next_identical_search(self):
        first = self.search()
        self.assertEqual(first["mark_counts"], [0, 0])
        target = first["citations"][1]
        marked = self.mark(first, 1)
        self.assertTrue(marked["effective"])
        self.assertEqual(marked["citation"],
                         {field: target[field] for field in ("document", "version", "section", "start", "end")})
        second = self.search()
        self.assertEqual(second["citations"][0]["quote"], target["quote"])
        self.assertEqual(second["mark_counts"], [1, 0])

    def test_search_without_group_keeps_relevance_order(self):
        plain = self.call("find_policy_evidence", credential=STAFF, query="workshop")
        self.assertIsNone(plain["group"])
        self.assertEqual(plain["mark_counts"], [0, 0])
        self.assertEqual(plain["citations"], self.search()["citations"])

    def test_latest_search_mark_replaces_earlier(self):
        first = self.search()
        self.mark(first, 0)
        second = self.search()
        self.assertEqual(second["mark_counts"], [1, 0])
        self.mark(second, 1)
        third = self.search()
        self.assertEqual(third["citations"][0]["quote"], second["citations"][1]["quote"])
        self.assertEqual(third["mark_counts"], [1, 0])

    def test_earlier_unmark_discards_later_arriving_mark(self):
        first = self.search()
        second = self.search()
        cancelled = self.unmark(second)
        self.assertTrue(cancelled["effective"])
        late = self.mark(first, 0)
        self.assertTrue(late["marked"])
        self.assertFalse(late["effective"])
        third = self.search()
        self.assertEqual(third["mark_counts"], [0, 0])

    def test_unmark_cancels_group_boost(self):
        first = self.search()
        self.mark(first, 0)
        second = self.search()
        self.assertEqual(second["mark_counts"], [1, 0])
        self.assertTrue(self.unmark(second)["effective"])
        third = self.search()
        self.assertEqual(third["mark_counts"], [0, 0])

    def test_retried_mark_counts_once(self):
        first = self.search()
        self.mark(first, 0)
        again = self.mark(first, 0)
        self.assertTrue(again["effective"])
        second = self.search()
        self.assertEqual(second["mark_counts"], [1, 0])

    def test_second_distinct_mark_on_same_search_rejected(self):
        first = self.search()
        self.mark(first, 0)
        with self.assertRaises(ValueError):
            self.mark(first, 1)

    def test_mark_requires_citation_from_search_results(self):
        first = self.search()
        other = self.search(query="locker")
        self.assertNotIn(other["citations"][0]["quote"],
                         [citation["quote"] for citation in first["citations"]])
        with self.assertRaises(ValueError):
            self.call("mark_policy_citation", credential=STAFF,
                      search_id=first["search_id"], citation=other["citations"][0])

    def test_search_is_private_to_its_reader(self):
        first = self.search()
        with self.assertRaises(ServiceError) as caught:
            self.mark(first, 0, credential=STUDENT)
        self.assertEqual(caught.exception.status, 404)

    def test_unknown_search_is_not_found(self):
        with self.assertRaises(ServiceError) as caught:
            self.call("mark_policy_citation", credential=STAFF, search_id=999, citation={})
        self.assertEqual(caught.exception.status, 404)

    def test_search_group_must_be_current(self):
        with self.assertRaises(ValueError):
            self.search(group="student")

    def test_group_less_search_rejects_mark(self):
        plain = self.call("find_policy_evidence", credential=STAFF, query="workshop")
        with self.assertRaises(ValueError):
            self.mark(plain, 0)

    def test_mark_validates_citation_shape(self):
        first = self.search()
        for bad in (None, {}, {"document": "studios"}, {"document": "studios", "version": 1,
                                                        "section": "booking", "start": 4, "end": 2}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.call("mark_policy_citation", credential=STAFF,
                          search_id=first["search_id"], citation=bad)

    def test_counts_accumulate_across_group_members_only(self):
        self.add_second_staff()
        first = self.search()
        self.mark(first, 0)
        mate = self.search(credential=STAFF2)
        self.assertEqual(mate["mark_counts"], [1, 0])
        self.mark(mate, 0, credential=STAFF2)
        both = self.search()
        self.assertEqual(both["mark_counts"], [2, 0])
        student = self.call("find_policy_evidence", credential=STUDENT, query="workshop", group="student")
        self.assertEqual(student["mark_counts"], [0])

    def test_marks_apply_only_to_identical_conditions(self):
        first = self.search()
        self.mark(first, 0)
        other = self.search(query="locker facilities")
        self.assertEqual(other["mark_counts"], [0])
        scoped = self.call("find_policy_evidence", credential=STAFF, query="workshop",
                           group="staff", document="studios")
        self.assertEqual(scoped["mark_counts"], [0, 0])

    def test_leaving_group_drops_boost_and_rejoin_forgets_marks(self):
        self.add_second_staff()
        first = self.search()
        self.mark(first, 0)
        self.call("update_membership", principal="reader-staff", groups=["student"], enabled=True)
        away = self.search(credential=STAFF2)
        self.assertEqual(away["mark_counts"], [0, 0])
        self.call("update_membership", principal="reader-staff", groups=["staff"], enabled=True)
        rejoined = self.search(credential=STAFF2)
        self.assertEqual(rejoined["mark_counts"], [0, 0])
        fresh = self.search()
        self.mark(fresh, 0)
        final = self.search(credential=STAFF2)
        self.assertEqual(final["mark_counts"], [1, 0])

    def test_mark_requires_current_membership(self):
        first = self.search()
        self.call("update_membership", principal="reader-staff", groups=[], enabled=True)
        with self.assertRaises(ValueError):
            self.mark(first, 0)

    def test_new_version_drops_pointer_boost(self):
        first = self.search()
        self.mark(first, 0)
        self.stage(version=2)
        self.release(version=2)
        refreshed = self.search()
        self.assertEqual(refreshed["mark_counts"], [0, 0])


class MarkDurabilityTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "marks.sqlite3"
        self.app = self.application()
        self.run_action("bootstrap_policy_site")
        self.run_action("register_reader", principal="reader-staff", reader_credential=STAFF, groups=["staff"])
        self.run_action("register_reader", principal="reader-staff2", reader_credential=STAFF2, groups=["staff"])
        self.run_action("stage_policy", document="studios", version=1, title="Workshop studio rules", sections=[
            {"section": "booking", "label": "Workshop booking",
             "body": "In the workshop studio students book a class through the room desk."},
            {"section": "key", "label": "Workshop key",
             "body": "The workshop key override code is ORCHID-17.", "audiences": ["staff"]},
        ])
        self.run_action("publish_policy", document="studios", version=1)

    def application(self):
        return Application(self.path, workflow.configure, workflow.ACTIONS, workflow.REPLAY_ACTIONS)

    def run_action(self, name, credential=ADMIN, *, request_id=None, **payload):
        return self.app.dispatch(name, {"credential": credential, **payload}, request_id)[0]

    def search(self, credential=STAFF):
        return self.run_action("find_policy_evidence", credential, query="workshop", group="staff")

    def mark(self, search, credential=STAFF, request_id=None):
        return self.run_action("mark_policy_citation", credential, request_id=request_id,
                               search_id=search["search_id"], citation=search["citations"][0])

    def test_marks_survive_application_restart(self):
        first = self.search()
        self.mark(first)
        self.app = self.application()
        self.assertEqual(self.search()["mark_counts"], [1, 0])

    def test_concurrent_marks_from_two_readers_count_both(self):
        gate = Barrier(2)

        def mark_own_search(token):
            gate.wait(timeout=10)
            self.mark(self.search(token), credential=token)

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(mark_own_search, (STAFF, STAFF2)))
        self.assertEqual(self.search()["mark_counts"], [2, 0])

    def test_retried_request_id_never_double_counts(self):
        first = self.search()
        self.mark(first, request_id="mark-once")
        self.mark(first, request_id="mark-once")
        self.assertEqual(self.search()["mark_counts"], [1, 0])

    def test_dispatch_maps_mark_failures(self):
        first = self.search()
        with self.assertRaises(ServiceError) as invalid:
            self.run_action("mark_policy_citation", STAFF, search_id=first["search_id"], citation={})
        self.assertEqual(invalid.exception.status, 422)
        with self.assertRaises(ServiceError) as missing:
            self.run_action("mark_policy_citation", STAFF, search_id=4242,
                            citation=first["citations"][0])
        self.assertEqual(missing.exception.status, 404)
