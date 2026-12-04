"""Rank only currently visible sections and preserve exact text offsets."""
from collections import Counter
from math import log
import re
import unicodedata


WORD = re.compile(r"[a-z0-9]+|[\u3400-\u9fff]+", re.IGNORECASE)
BOUNDARY = re.compile(r"[^。！？!?；;\n.]+[。！？!?；;.]?")
STOP = {"what", "how", "and", "may", "are", "the", "can", "for", "who", "about", "this", "that"}
FOLLOW = re.compile(r"^(what about|and if|does that|can i also|接着|那么|那|它|这个|如果|还有)", re.IGNORECASE)


def terms(value):
    normalized = unicodedata.normalize("NFKC", value).casefold()
    result = []
    for part in WORD.findall(normalized):
        if "\u3400" <= part[0] <= "\u9fff":
            result.extend(part[j:j + 2] for j in range(max(1, len(part) - 1)))
        elif part not in STOP and len(part) > 1:
            result.append(part)
    return result


def sentences(text):
    for match in BOUNDARY.finditer(text):
        stripped = match.group().strip()
        if stripped:
            start = match.start() + len(match.group()) - len(match.group().lstrip())
            yield start, stripped


def overlap(tokens, question, idf):
    matched = question.intersection(tokens)
    return sum(idf.get(token, 1.0) * min(tokens[token], 3) for token in matched)


def reference(row, start, quote):
    return {
        "document": row["document"], "version": row["version"], "section": row["section"],
        "title": row["title"], "label": row["label"], "checksum": row["checksum"],
        "start": start, "end": start + len(quote), "quote": quote,
    }


def scope(row):
    return row["document"], row["version"], row["section"]


def rank(records, question, anchors, limit):
    words = set(terms(question))
    if not words:
        return []
    collection = []
    density = Counter()
    for row in records:
        body = Counter(terms(row["body"]))
        title = Counter(terms(row["title"] + " " + row["label"]))
        density.update(body.keys() | title.keys())
        collection.append((row, body, title))
    idf = {token: log(1 + (len(collection) + 0.5) / (frequency + 0.5))
           for token, frequency in density.items()}
    follow = bool(FOLLOW.search(question.lstrip()))
    anchors = {scope(row): set(terms(row["label"] + " " + row["body"])) for row in anchors} if follow else {}
    candidates = []
    for row, body, title in collection:
        direct = overlap(body, words, idf) + 1.35 * overlap(title, words, idf)
        candidates_here = []
        scoped_context = anchors.get(scope(row), set())
        if not direct and not scoped_context:
            continue
        for start, quote in sentences(row["body"]):
            sentence_terms = Counter(terms(quote))
            relevance = overlap(sentence_terms, words, idf)
            recall = relevance or (0.15 * overlap(sentence_terms, scoped_context, idf) if scoped_context else 0)
            if recall or direct:
                candidates_here.append((relevance, recall, start, quote))
        if not candidates_here:
            continue
        best = min(candidates_here, key=lambda item: (-item[0], -item[1], item[2]))
        _, bonus, start, quote = best
        score = direct + bonus + (min(1.5, 0.2 * len(scoped_context)) if scoped_context else 0)
        candidates.append((score, row, start, quote))
    candidates.sort(key=lambda item: (-item[0], scope(item[1]), item[2]))
    refs = []
    used = set()
    for _, row, start, quote in candidates:
        normalized = unicodedata.normalize("NFKC", quote).casefold()
        if normalized in used:
            continue
        used.add(normalized)
        refs.append(reference(row, start, quote))
        if len(refs) == limit:
            break
    return refs


def reconstructed(row, stored):
    start, end = stored.get("start"), stored.get("end")
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(row["body"]):
        return None
    return reference(row, start, row["body"][start:end])


def format_answer(refs):
    if not refs:
        return {"status": "no_evidence", "answer": "", "citations": []}
    parts = [f"[{index}] {citation['quote']}" for index, citation in enumerate(refs, start=1)]
    return {"status": "answered", "answer": "\n".join(parts), "citations": refs}


def anchor_summary(authorized):
    return [{
        "document": row["document"], "version": row["version"], "section": row["section"],
        "label": row["label"],
    } for row in authorized]


def exact_match(source, supplied):
    if not isinstance(supplied, dict):
        return False
    value = reconstructed(source, supplied)
    return bool(value and value["quote"] == supplied.get("quote")
                and value["checksum"] == supplied.get("checksum"))


def query_profile(question):
    all_terms = terms(question)
    return {"unique_terms": len(set(all_terms)), "follow_up": bool(FOLLOW.search(question.lstrip()))}


def highlight(quote, query, limit=8):
    words = set(terms(query))
    matched = []
    for raw in WORD.finditer(quote):
        token_set = words.intersection(terms(raw.group()))
        if token_set:
            matched.append({
                "start": raw.start(), "end": raw.end(), "matched_terms": sorted(token_set),
                "text": raw.group(),
            })
            if len(matched) >= limit:
                break
    return matched


def terms_from_citations(refs, query):
    return [{"section": row["section"], "segments": highlight(row["quote"], query)}
            for row in refs]
