"""Store immutable, explicitly published corpus revisions and immediate withdrawals."""
from hashlib import sha256
import json

from . import identity


def configure(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS policy_versions(
            document TEXT NOT NULL, version INTEGER NOT NULL, title TEXT NOT NULL,
            audiences TEXT NOT NULL, checksum TEXT NOT NULL,
            PRIMARY KEY(document,version)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS policy_sections(
            document TEXT NOT NULL, version INTEGER NOT NULL, section TEXT NOT NULL, label TEXT NOT NULL,
            body TEXT NOT NULL, audiences TEXT NOT NULL, PRIMARY KEY(document,version,section),
            FOREIGN KEY(document,version) REFERENCES policy_versions(document,version)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS policy_publication(
            document TEXT PRIMARY KEY, version INTEGER NOT NULL, mode TEXT NOT NULL,
            FOREIGN KEY(document,version) REFERENCES policy_versions(document,version)
        )
    """)


def document_ref(data):
    return identity.key(data.get("document"), "document"), identity.int_range(data.get("version"), "version", 1, 10000)


def content(data):
    title = identity.phrase(data.get("title"), "title", 140)
    audiences = identity.groups(data.get("audiences", []))
    samples = data.get("sections")
    if not isinstance(samples, list) or not 1 <= len(samples) <= 30:
        raise ValueError("Provide 1 to 30 extractable sections")
    seen = set()
    sections = []
    for section in samples:
        if not isinstance(section, dict):
            raise ValueError("Every section is an object")
        identifier = identity.key(section.get("section"), "section")
        if identifier in seen:
            raise ValueError("Section IDs cannot repeat within one document version")
        seen.add(identifier)
        sections.append((
            identifier, identity.phrase(section.get("label"), "section label", 120),
            identity.phrase(section.get("body"), "section body", 1600),
            identity.groups(section.get("audiences", [])),
        ))
    return title, audiences, sections


def stage(db, data):
    document, version = document_ref(data)
    title, audiences, sections = content(data)
    canonical = json.dumps([title, audiences, sections], ensure_ascii=False, separators=(",", ":"))
    digest = sha256(canonical.encode()).hexdigest()
    prior = db.execute(
        "SELECT checksum FROM policy_versions WHERE document=? AND version=?", (document, version)
    ).fetchone()
    if prior and prior["checksum"] != digest:
        raise ValueError("An immutable policy version already uses that number")
    if prior is None:
        db.execute("INSERT INTO policy_versions VALUES(?,?,?,?,?)",
                   (document, version, title, json.dumps(audiences), digest))
        db.executemany("INSERT INTO policy_sections VALUES(?,?,?,?,?,?)", [
            (document, version, section, label, body, json.dumps(groups))
            for section, label, body, groups in sections
        ])
    return {"document": document, "version": version, "sections": len(sections), "checksum": digest}


def release(db, data):
    name, version = document_ref(data)
    entry = db.execute("SELECT mode,version FROM policy_publication WHERE document=?", (name,)).fetchone()
    if entry and (version < entry["version"] or (version == entry["version"] and entry["mode"] == "withdrawn")):
        raise ValueError("Publication must advance after withdrawal or a newer version")
    if not db.execute("SELECT 1 FROM policy_versions WHERE document=? AND version=?", (name, version)).fetchone():
        raise ValueError("Unknown draft version")
    db.execute("""
        INSERT INTO policy_publication VALUES(?,?,'active') ON CONFLICT(document)
        DO UPDATE SET version=excluded.version,mode='active'
    """, (name, version))
    return {"document": name, "version": version, "publication": "active"}


def withdraw(db, data):
    name, version = document_ref(data)
    update = db.execute("""
        UPDATE policy_publication SET mode='withdrawn' WHERE document=? AND version=?
    """, (name, version))
    if update.rowcount != 1:
        raise ValueError("Only the current version can be withdrawn")
    return {"document": name, "version": version, "publication": "withdrawn"}


def visible(db, actor, document=None):
    clauses, params = ["p.mode='active'"], []
    if document is not None:
        clauses.append("p.document=?")
        params.append(document)
    query = """
        SELECT v.document,v.version,v.title,v.checksum,v.audiences AS doc_acl,s.section,
               s.label,s.body,s.audiences AS section_acl
        FROM policy_publication p JOIN policy_versions v USING(document,version)
        JOIN policy_sections s USING(document,version) WHERE {} ORDER BY v.document,s.section
    """.format(" AND ".join(clauses))
    for row in db.execute(query, params):
        if identity.permits(actor, json.loads(row["doc_acl"]), json.loads(row["section_acl"])):
            yield {field: row[field] for field in ("document", "version", "title", "checksum", "section", "label", "body")}


def resolve(db, actor, reference):
    if not isinstance(reference, dict):
        raise ValueError("A citation must be an object")
    name, version = document_ref(reference)
    section = identity.key(reference.get("section"), "section")
    for current in visible(db, actor, name):
        if current["version"] == version and current["section"] == section:
            return current
    return None


def directory(db, actor):
    documents = {}
    for row in visible(db, actor):
        entry = documents.setdefault(row["document"], {
            "document": row["document"], "version": row["version"], "title": row["title"], "sections": 0,
        })
        entry["sections"] += 1
    return list(documents.values())


def scope_card(db, actor, document):
    sections = list(visible(db, actor, document))
    if not sections:
        return {"status": "unavailable", "sections": 0, "version": None}
    return {"status": "active", "sections": len(sections), "version": sections[0]["version"],
            "section_ids": [row["section"] for row in sections]}
