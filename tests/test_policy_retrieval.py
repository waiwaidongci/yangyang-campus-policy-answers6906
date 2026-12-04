from service.domain import retrieval
from tests._campus import CampusCase


def row(name, body, label="Guide"):
    return {"document": name, "section":"guide", "version":1,
            "title":"Policy", "checksum":"synthetic", "label":label, "body":body}


class RetrievalTests(CampusCase):
    def test_empty_and_stopwords_have_no_evidence(self):
        for query in ("", "the", "???"):
            self.assertEqual(retrieval.rank([row("doc","Book the rooms.")], query, [], 4),[])

    def test_rank_prefers_relevance_in_selected_sentence(self):
        body = "Hall hours vary. The workshop booking period opens Monday."
        result = retrieval.rank([row("doc",body)],"workshop booking",[],1)[0]
        self.assertEqual(body[result["start"]:result["end"]],result["quote"])
        self.assertTrue(result["quote"].startswith("The workshop"))

    def test_nfkc_chinese_and_latin_tokens(self):
        self.assertEqual(retrieval.terms("Ｌａｂ 实验室"),["lab","实验","验室"])

    def test_exact_quote_and_checksum_validation(self):
        document = row("doc","The lab opens at six.")
        citation = retrieval.reference(document,0,document["body"])
        self.assertTrue(retrieval.exact_match(document,citation))
        for changed in (citation | {"checksum":"wrong"}, citation | {"end":-1},
                        citation | {"quote":"opens"}, citation | {"start":True}):
            with self.subTest(changed=changed):
                self.assertFalse(retrieval.exact_match(document,changed))

    def test_identical_sentences_deduplicate(self):
        rows = [row("doc-a","Book the room Monday."), row("doc-b","Book the room Monday.")]
        self.assertEqual(len(retrieval.rank(rows,"room",[],10)),1)

    def test_follow_up_only_considers_authorized_anchor(self):
        anchor = row("doc","Book the room Monday.")
        result = retrieval.rank([anchor],"and if?",[anchor],3)
        self.assertEqual(result[0]["document"],"doc")
        self.assertEqual(retrieval.rank([anchor],"and if?",[],3),[])
