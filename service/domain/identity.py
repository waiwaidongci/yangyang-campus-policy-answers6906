"""Authorize policy maintainers and maintain current reader group membership."""
from hashlib import sha256
from hmac import compare_digest
import json
import os
import re

from service.errors import ServiceError


KEY = re.compile(r"[a-z][a-z0-9_-]{1,47}\Z")
ADMIN = "policy-admin"
DEMO_BOOTSTRAP = "demo-campus-policy-admin-H8r2W4x6"


def key(value, name):
    if not isinstance(value, str) or not KEY.fullmatch(value):
        raise ValueError(f"{name} must be a lowercase identifier")
    return value


def phrase(value, name, maximum):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > maximum:
        raise ValueError(f"{name} must contain 1 to {maximum} characters")
    return value.strip()


def int_range(value, name, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be an integer between {minimum} and {maximum}")
    return value


def groups(value, require=False):
    if not isinstance(value, list) or len(value) > 12 or (require and not value):
        raise ValueError("Supply up to twelve explicit group codes")
    normalized = sorted(key(item, "group") for item in value)
    if len(set(normalized)) != len(normalized):
        raise ValueError("Duplicate group code")
    return normalized


def credential(value):
    if not isinstance(value, str) or not 22 <= len(value) <= 160 or not value.isascii() or not value.isprintable():
        raise ServiceError(403, "forbidden", "Policy credential required")
    return sha256(value.encode()).hexdigest()


def configure(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS policy_principals(
            principal TEXT PRIMARY KEY, role TEXT NOT NULL CHECK(role IN ('admin','reader')),
            digest TEXT NOT NULL UNIQUE, policy_groups TEXT NOT NULL, enabled INTEGER NOT NULL
        )
    """)


def get(db, data, admin=False):
    token = credential(data.get("credential"))
    row = db.execute("""
        SELECT principal,role,policy_groups,enabled FROM policy_principals WHERE digest=?
    """, (token,)).fetchone()
    if row is None or not row["enabled"] or (admin and row["role"] != "admin"):
        raise ServiceError(403, "forbidden", "Policy credential required")
    return {"principal": row["principal"], "role": row["role"], "groups": json.loads(row["policy_groups"])}


def bootstrap(db, data):
    given = credential(data.get("credential"))
    expected = credential(os.environ.get("CAMPUS_POLICY_BOOTSTRAP", DEMO_BOOTSTRAP))
    previous = db.execute("SELECT digest FROM policy_principals WHERE principal=?", (ADMIN,)).fetchone()
    expected = previous["digest"] if previous else expected
    if not compare_digest(expected, given):
        raise ServiceError(403, "forbidden", "Policy credential required")
    db.execute("INSERT OR IGNORE INTO policy_principals VALUES(?,?,?,?,1)", (ADMIN, "admin", given, "[]"))
    return {"principal": ADMIN, "role": "admin"}


def register(db, data):
    get(db, data, admin=True)
    name = key(data.get("principal"), "principal")
    if name == ADMIN:
        raise ValueError("The site administrator is installed by bootstrap")
    value = credential(data.get("reader_credential"))
    assignment = groups(data.get("groups", []))
    current = db.execute("SELECT * FROM policy_principals WHERE principal=?", (name,)).fetchone()
    exact = current is not None and current["digest"] == value and json.loads(current["policy_groups"]) == assignment
    if current and not exact:
        raise ValueError("A registered principal must use the separate membership and rotation actions")
    if db.execute("SELECT 1 FROM policy_principals WHERE digest=? AND principal<>?", (value, name)).fetchone():
        raise ValueError("Each principal requires a different credential")
    db.execute("INSERT OR IGNORE INTO policy_principals VALUES(?,?,?,?,1)", (name, "reader", value, json.dumps(assignment)))
    return {"principal": name, "enabled": bool(current["enabled"]) if current else True, "groups": assignment}


def membership(db, data):
    get(db, data, admin=True)
    name = key(data.get("principal"), "principal")
    assignment = groups(data.get("groups", []))
    enabled = data.get("enabled")
    if type(enabled) is not bool:
        raise ValueError("enabled must be true or false")
    update = db.execute("""
        UPDATE policy_principals SET policy_groups=?,enabled=? WHERE principal=? AND role='reader'
    """, (json.dumps(assignment), int(enabled), name))
    if update.rowcount != 1:
        raise ValueError("Unknown reader")
    return {"principal": name, "groups": assignment, "enabled": enabled}


def rotate(db, data):
    get(db, data, admin=True)
    name = key(data.get("principal"), "principal")
    secret = credential(data.get("reader_credential"))
    if db.execute("SELECT 1 FROM policy_principals WHERE digest=? AND principal<>?", (secret, name)).fetchone():
        raise ValueError("Each principal requires a different credential")
    change = db.execute("UPDATE policy_principals SET digest=? WHERE principal=? AND role='reader'", (secret, name))
    if change.rowcount != 1:
        raise ValueError("Unknown reader")
    return {"principal": name, "rotated": True}


def permits(actor, audience, section_groups):
    if actor["role"] == "admin":
        return True
    membership_groups = set(actor["groups"])
    return ((not audience or bool(membership_groups.intersection(audience)))
            and (not section_groups or bool(membership_groups.intersection(section_groups))))


def readers(db, data):
    get(db, data, admin=True)
    filters = groups(data.get("groups", []))
    enabled_only = data.get("enabled_only", True)
    if type(enabled_only) is not bool:
        raise ValueError("enabled_only must be true or false")
    rows = db.execute("""
        SELECT principal,policy_groups,enabled FROM policy_principals WHERE role='reader' ORDER BY principal
    """)
    result = []
    for row in rows:
        allowed = json.loads(row["policy_groups"])
        if enabled_only and not row["enabled"]:
            continue
        if filters and not set(filters).issubset(allowed):
            continue
        result.append({"principal": row["principal"], "groups": allowed, "enabled": bool(row["enabled"])})
    return {"readers": result}


def rotate_own(db, data):
    actor = get(db, data)
    old_digest = credential(data.get("credential"))
    replacement = credential(data.get("new_credential"))
    if compare_digest(old_digest, replacement):
        raise ValueError("Replacement credential must be different")
    if db.execute("SELECT 1 FROM policy_principals WHERE digest=?", (replacement,)).fetchone():
        raise ValueError("Each principal requires a different credential")
    db.execute("UPDATE policy_principals SET digest=? WHERE principal=? AND digest=?", (
        replacement, actor["principal"], old_digest,
    ))
    return {"principal": actor["principal"], "rotated": True}
