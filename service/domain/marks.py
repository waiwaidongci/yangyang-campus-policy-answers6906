"""Group-scoped citation marks that reorder later searches with equal conditions."""
from hashlib import sha256
import json

from service.codec import encode
from service.errors import ServiceError

from . import identity

POINTER = ("document", "version", "section", "start", "end")


def configure(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS policy_searches(
            search_seq INTEGER PRIMARY KEY,
            principal TEXT NOT NULL REFERENCES policy_principals(principal),
            grp TEXT, conditions TEXT NOT NULL, results TEXT NOT NULL
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS policy_signal_events(
            seq INTEGER PRIMARY KEY,
            kind TEXT NOT NULL CHECK(kind IN ('mark','unmark','leave')),
            principal TEXT NOT NULL, grp TEXT NOT NULL,
            conditions TEXT, search_seq INTEGER REFERENCES policy_searches(search_seq),
            citation TEXT
        )
    """)


def conditions_key(query, document):
    return sha256(encode({"document": document, "query": query}).encode()).hexdigest()


def pointer(citation):
    return {field: citation[field] for field in POINTER}


def citation_pointer(value):
    if not isinstance(value, dict):
        raise ValueError("A citation must be an object")
    start = identity.int_range(value.get("start"), "start", 0, 1_000_000)
    end = identity.int_range(value.get("end"), "end", 1, 1_000_000)
    if start >= end:
        raise ValueError("Citation offsets must be ordered")
    return {
        "document": identity.key(value.get("document"), "document"),
        "version": identity.int_range(value.get("version"), "version", 1, 10000),
        "section": identity.key(value.get("section"), "section"),
        "start": start, "end": end,
    }


def record_search(db, principal, group, query, document, refs):
    cursor = db.execute(
        "INSERT INTO policy_searches(principal,grp,conditions,results) VALUES(?,?,?,?)",
        (principal, group, conditions_key(query, document), encode([pointer(ref) for ref in refs])))
    return cursor.lastrowid


def record_leaves(db, principal, before, after):
    for group in sorted(set(before) - set(after)):
        db.execute("INSERT INTO policy_signal_events(kind,principal,grp) VALUES('leave',?,?)",
                   (principal, group))


def latest_events(db, group, conditions):
    rows = db.execute("""
        SELECT principal,kind,citation,seq FROM policy_signal_events
        WHERE grp=? AND conditions=? AND kind IN ('mark','unmark')
        ORDER BY search_seq DESC, seq DESC
    """, (group, conditions))
    latest = {}
    for row in rows:
        latest.setdefault(row["principal"], row)
    return latest


def boost_counts(db, group, conditions):
    latest = latest_events(db, group, conditions)
    if not latest:
        return {}
    leaves = {}
    for row in db.execute("""
        SELECT principal,MAX(seq) AS gone FROM policy_signal_events
        WHERE grp=? AND kind='leave' GROUP BY principal
    """, (group,)):
        leaves[row["principal"]] = row["gone"]
    members = set()
    for row in db.execute("SELECT principal,policy_groups FROM policy_principals WHERE role='reader'"):
        if group in json.loads(row["policy_groups"]):
            members.add(row["principal"])
    counts = {}
    for principal, row in latest.items():
        if row["kind"] != "mark" or principal not in members:
            continue
        if row["seq"] <= leaves.get(principal, 0):
            continue
        counts[row["citation"]] = counts.get(row["citation"], 0) + 1
    return counts


def apply_boosts(db, group, conditions, refs):
    boosts = boost_counts(db, group, conditions)
    counts = [boosts.get(encode(pointer(ref)), 0) for ref in refs]
    order = sorted(range(len(refs)), key=lambda index: -counts[index])
    return [refs[index] for index in order], [counts[index] for index in order]


def owned_search(db, actor, data):
    search_seq = identity.int_range(data.get("search_id"), "search_id", 1, 2 ** 63 - 1)
    found = db.execute("SELECT * FROM policy_searches WHERE search_seq=?", (search_seq,)).fetchone()
    if found is None or found["principal"] != actor["principal"]:
        raise ServiceError(404, "search_not_found", "Search not found")
    if found["grp"] is None:
        raise ValueError("That search selected no reader group")
    if found["grp"] not in actor["groups"]:
        raise ValueError("Your current groups do not include the search group")
    return search_seq, found


def effective_event(db, principal, group, conditions):
    return db.execute("""
        SELECT kind,citation FROM policy_signal_events
        WHERE principal=? AND grp=? AND conditions=? AND kind IN ('mark','unmark')
        ORDER BY search_seq DESC, seq DESC LIMIT 1
    """, (principal, group, conditions)).fetchone()


def mark(db, actor, data):
    search_seq, found = owned_search(db, actor, data)
    wanted = citation_pointer(data.get("citation"))
    if wanted not in json.loads(found["results"]):
        raise ValueError("Citation was not part of that search")
    canonical = encode(wanted)
    conflict = db.execute("""
        SELECT 1 FROM policy_signal_events WHERE kind='mark' AND search_seq=? AND citation<>?
    """, (search_seq, canonical)).fetchone()
    if conflict:
        raise ValueError("Each search keeps one marked citation")
    db.execute("""
        INSERT INTO policy_signal_events(kind,principal,grp,conditions,search_seq,citation)
        VALUES('mark',?,?,?,?,?)
    """, (actor["principal"], found["grp"], found["conditions"], search_seq, canonical))
    latest = effective_event(db, actor["principal"], found["grp"], found["conditions"])
    effective = bool(latest and latest["kind"] == "mark" and latest["citation"] == canonical)
    return {"search_id": search_seq, "group": found["grp"], "marked": True,
            "citation": wanted, "effective": effective}


def unmark(db, actor, data):
    search_seq, found = owned_search(db, actor, data)
    db.execute("""
        INSERT INTO policy_signal_events(kind,principal,grp,conditions,search_seq)
        VALUES('unmark',?,?,?,?)
    """, (actor["principal"], found["grp"], found["conditions"], search_seq))
    latest = effective_event(db, actor["principal"], found["grp"], found["conditions"])
    return {"search_id": search_seq, "group": found["grp"], "unmarked": True,
            "effective": bool(latest and latest["kind"] == "unmark")}
