"""Keep context as revocable citations owned by an authenticated reader."""
from hashlib import sha256
import json

from service.errors import ServiceError

from . import corpus, identity, retrieval


def configure(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS policy_conversations(
            principal TEXT REFERENCES policy_principals(principal), conversation TEXT NOT NULL,
            PRIMARY KEY(principal,conversation)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS policy_turns(
            principal TEXT NOT NULL, conversation TEXT NOT NULL, turn INTEGER NOT NULL,
            prompt_checksum TEXT NOT NULL, cited_offsets TEXT NOT NULL,
            PRIMARY KEY(principal,conversation,turn),
            FOREIGN KEY(principal,conversation) REFERENCES policy_conversations(principal,conversation)
        )
    """)


def lookup(db, actor, identifier):
    if not db.execute("""
        SELECT 1 FROM policy_conversations WHERE principal=? AND conversation=?
    """, (actor["principal"], identifier)).fetchone():
        raise ServiceError(404, "conversation_not_found", "Conversation not found")


def create(db, actor, data):
    identifier = identity.key(data.get("conversation"), "conversation")
    db.execute("INSERT OR IGNORE INTO policy_conversations VALUES(?,?)", (actor["principal"], identifier))
    return {"conversation": identifier, "opened": True}


def pointers(citations):
    fields = ("document", "version", "section", "start", "end")
    return [{field: entry[field] for field in fields} for entry in citations]


def read_live_refs(db, actor, reference_offsets):
    hits = []
    for record in reference_offsets:
        current = corpus.resolve(db, actor, record)
        if current is not None:
            hit = retrieval.reconstructed(current, record)
            if hit is not None:
                hits.append(hit)
    return hits


def find_anchors(db, actor, conversation):
    turns = db.execute("""
        SELECT cited_offsets FROM policy_turns WHERE principal=? AND conversation=?
        ORDER BY turn DESC LIMIT 2
    """, (actor["principal"], conversation))
    anchors = {}
    for turn in turns:
        for record in json.loads(turn["cited_offsets"]):
            current = corpus.resolve(db, actor, record)
            if current is not None:
                anchors.setdefault(retrieval.scope(current), current)
    return list(anchors.values())


def answer(db, actor, data):
    question = identity.phrase(data.get("question"), "question", 500)
    limit = identity.int_range(data.get("limit", 2), "limit", 1, 5)
    conversation = identity.key(data.get("conversation"), "conversation")
    lookup(db, actor, conversation)
    find = find_anchors(db, actor, conversation)
    profile = retrieval.query_profile(question)
    use_anchors = find if profile["follow_up"] else []
    corpus_sections = list(corpus.visible(db, actor))
    references = retrieval.rank(corpus_sections, question, use_anchors, limit)
    turn = db.execute("""
        SELECT COALESCE(MAX(turn),0)+1 FROM policy_turns WHERE principal=? AND conversation=?
    """, (actor["principal"], conversation)).fetchone()[0]
    db.execute("INSERT INTO policy_turns VALUES(?,?,?,?,?)", (
        actor["principal"], conversation, turn, sha256(question.encode()).hexdigest(), json.dumps(pointers(references)),
    ))
    return {
        "conversation": conversation, "turn": turn, **retrieval.format_answer(references),
        "context_sections": retrieval.anchor_summary(use_anchors),
    }


def history(db, actor, data):
    identifier = identity.key(data.get("conversation"), "conversation")
    lookup(db, actor, identifier)
    after = identity.int_range(data.get("after", 0), "after", 0, 1_000_000)
    limit = identity.int_range(data.get("limit", 10), "limit", 1, 30)
    rows = db.execute("""
        SELECT turn,cited_offsets FROM policy_turns WHERE principal=? AND conversation=? AND turn>?
        ORDER BY turn LIMIT ?
    """, (actor["principal"], identifier, after, limit + 1)).fetchall()
    active_turns = []
    for row in rows[:limit]:
        citations = read_live_refs(db, actor, json.loads(row["cited_offsets"]))
        active_turns.append({"turn": row["turn"], **retrieval.format_answer(citations)})
    return {"conversation": identifier, "turns": active_turns,
            "next_after": active_turns[-1]["turn"] if len(rows) > limit else None}


def erase(db, actor, data):
    identifier = identity.key(data.get("conversation"), "conversation")
    lookup(db, actor, identifier)
    args = (actor["principal"], identifier)
    removed = db.execute("DELETE FROM policy_turns WHERE principal=? AND conversation=?", args).rowcount
    db.execute("DELETE FROM policy_conversations WHERE principal=? AND conversation=?", args)
    return {"deleted": identifier, "removed_turns": removed}


def list_conversations(db, actor, data):
    limit = identity.int_range(data.get("limit", 25), "limit", 1, 100)
    after = data.get("after")
    if after is not None:
        after = identity.key(after, "after")
    results = db.execute("""
        SELECT c.conversation,COUNT(t.turn) AS turns FROM policy_conversations c
        LEFT JOIN policy_turns t USING(principal,conversation)
        WHERE c.principal=? AND c.conversation>? GROUP BY c.conversation ORDER BY c.conversation LIMIT ?
    """, (actor["principal"], after or "", limit + 1)).fetchall()
    return {"items": [dict(row) for row in results[:limit]],
            "next_after": results[limit - 1]["conversation"] if len(results) > limit else None}


def cite_turn(db, actor, data):
    code = identity.key(data.get("conversation"), "conversation")
    lookup(db, actor, code)
    turn = identity.int_range(data.get("turn"), "turn", 1, 1_000_000)
    found = db.execute("""
        SELECT cited_offsets FROM policy_turns WHERE principal=? AND conversation=? AND turn=?
    """, (actor["principal"], code, turn)).fetchone()
    if found is None:
        raise ServiceError(404, "turn_not_found", "Conversation turn not found")
    permitted = read_live_refs(db, actor, json.loads(found["cited_offsets"]))
    return {"conversation": code, "turn": turn, **retrieval.format_answer(permitted)}


def clear_context(db, actor, data):
    code = identity.key(data.get("conversation"), "conversation")
    lookup(db, actor, code)
    through = identity.int_range(data.get("through"), "through", 1, 1_000_000)
    redacted = db.execute("""
        UPDATE policy_turns SET cited_offsets='[]'
        WHERE principal=? AND conversation=? AND turn<=? AND cited_offsets<>'[]'
    """, (actor["principal"], code, through)).rowcount
    return {"conversation": code, "through": through, "redacted_turns": redacted}
