"""Combine authorized search, citations, publication workflow and dialogue operations."""
import json

from . import corpus, dialogue, identity, marks, retrieval


def configure(db):
    for component in (identity, corpus, dialogue, marks):
        component.configure(db)


def stage(db, data):
    identity.get(db, data, admin=True)
    return corpus.stage(db, data)


def activate(db, data):
    identity.get(db, data, admin=True)
    return corpus.release(db, data)


def withdraw(db, data):
    identity.get(db, data, admin=True)
    return corpus.withdraw(db, data)


def directory(db, data):
    actor = identity.get(db, data)
    return {"documents": corpus.directory(db, actor)}


def inspect_section(db, data):
    actor = identity.get(db, data)
    current = corpus.resolve(db, actor, data)
    if current is None:
        return {"status": "unavailable", "citation": None}
    return {"status": "available", "citation": retrieval.reference(current, 0, current["body"])}


def check_citations(db, data):
    actor = identity.get(db, data)
    provided = data.get("citations")
    if not isinstance(provided, list) or not 1 <= len(provided) <= 15:
        raise ValueError("Provide one to fifteen citation objects")
    results = []
    for index, citation in enumerate(provided):
        current = corpus.resolve(db, actor, citation)
        results.append({"index": index, "valid": bool(current and retrieval.exact_match(current, citation))})
    return {"results": results, "valid_count": sum(item["valid"] for item in results)}


def search(db, data):
    actor = identity.get(db, data)
    query = identity.phrase(data.get("query"), "query", 500)
    limit = identity.int_range(data.get("limit", 4), "limit", 1, 10)
    name = data.get("document")
    if name is not None:
        name = identity.key(name, "document")
    group = data.get("group")
    if group is not None:
        group = identity.key(group, "group")
        if group not in actor["groups"]:
            raise ValueError("Select one of your current reader groups")
    refs = retrieval.rank(list(corpus.visible(db, actor, name)), query, [], limit)
    counts = [0] * len(refs)
    if group is not None:
        refs, counts = marks.apply_boosts(db, group, marks.conditions_key(query, name), refs)
    search_id = marks.record_search(db, actor["principal"], group, query, name, refs)
    return {**retrieval.format_answer(refs), "matches": len(refs),
            "highlights": retrieval.terms_from_citations(refs, query),
            "search_id": search_id, "group": group, "mark_counts": counts}


def mark_citation(db, data):
    return marks.mark(db, identity.get(db, data), data)


def unmark_citation(db, data):
    return marks.unmark(db, identity.get(db, data), data)


def update_membership(db, data):
    identity.get(db, data, admin=True)
    name = data.get("principal")
    before = None
    if isinstance(name, str):
        row = db.execute(
            "SELECT policy_groups FROM policy_principals WHERE principal=? AND role='reader'",
            (name,)).fetchone()
        before = json.loads(row["policy_groups"]) if row else None
    result = identity.membership(db, data)
    if before is not None:
        marks.record_leaves(db, result["principal"], before, result["groups"])
    return result


def open_dialogue(db, data):
    return dialogue.create(db, identity.get(db, data), data)


def ask(db, data):
    return dialogue.answer(db, identity.get(db, data), data)


def history(db, data):
    return dialogue.history(db, identity.get(db, data), data)


def erase(db, data):
    return dialogue.erase(db, identity.get(db, data), data)


def conversations(db, data):
    return dialogue.list_conversations(db, identity.get(db, data), data)


def publication_status(db, data):
    identity.get(db, data, admin=True)
    document = identity.key(data.get("document"), "document")
    rows = db.execute("""
        SELECT document,version,title,checksum FROM policy_versions WHERE document=? ORDER BY version
    """, (document,)).fetchall()
    publication = db.execute("SELECT version,mode FROM policy_publication WHERE document=?", (document,)).fetchone()
    return {"document": document, "drafts": [dict(row) for row in rows],
            "publication": dict(publication) if publication else None}


def preview_reader(db, data):
    identity.get(db, data, admin=True)
    memberships = identity.groups(data.get("groups", []))
    hypothetical = {"role": "reader", "groups": memberships}
    documents = corpus.directory(db, hypothetical)
    return {"groups": memberships, "documents": documents, "section_count": sum(row["sections"] for row in documents)}


def verify_reader(db, data):
    actor = identity.get(db, data)
    return {"principal": actor["principal"], "role": actor["role"], "groups": actor["groups"]}


def sources_by_document(db, data):
    actor = identity.get(db, data)
    name = identity.key(data.get("document"), "document")
    visible = list(corpus.visible(db, actor, name))
    items = [
        {"document": row["document"], "version": row["version"], "title": row["title"],
         "section": row["section"], "section_label": row["label"], "checksum": row["checksum"]}
        for row in visible
    ]
    return {"sections": items, "count": len(items)}


def cite_turn(db, data):
    return dialogue.cite_turn(db, identity.get(db, data), data)


def clear_context(db, data):
    return dialogue.clear_context(db, identity.get(db, data), data)


def scope_card(db, data):
    actor = identity.get(db, data)
    name = identity.key(data.get("document"), "document")
    return corpus.scope_card(db, actor, name)


def compare_reader_scope(db, data):
    identity.get(db, data, admin=True)
    previous = identity.groups(data.get("before", []))
    candidate = identity.groups(data.get("after", []))
    before = {retrieval.scope(row) for row in corpus.visible(db, {"role": "reader", "groups": previous})}
    after = {retrieval.scope(row) for row in corpus.visible(db, {"role": "reader", "groups": candidate})}
    return {"before_sections": len(before), "after_sections": len(after),
            "gained": [list(key) for key in sorted(after - before)],
            "lost": [list(key) for key in sorted(before - after)]}


ACTIONS = {
    "bootstrap_policy_site": identity.bootstrap,
    "list_readers": identity.readers,
    "read_policy_scope": scope_card,
    "compare_reader_scope": compare_reader_scope,
    "cite_conversation_turn": cite_turn,
    "clear_conversation_context": clear_context,
    "register_reader": identity.register,
    "update_membership": update_membership,
    "rotate_reader_credential": identity.rotate,
    "rotate_my_credential": identity.rotate_own,
    "reader_identity": verify_reader,
    "stage_policy": stage,
    "publish_policy": activate,
    "withdraw_policy": withdraw,
    "publication_status": publication_status,
    "visible_policies": directory,
    "list_document_sections": sources_by_document,
    "inspect_policy_section": inspect_section,
    "verify_citations": check_citations,
    "preview_reader_scope": preview_reader,
    "find_policy_evidence": search,
    "mark_policy_citation": mark_citation,
    "unmark_policy_citation": unmark_citation,
    "open_conversation": open_dialogue,
    "ask_policy": ask,
    "conversation_history": history,
    "erase_conversation": erase,
    "list_conversations": conversations,
}

REPLAY_ACTIONS = ()
