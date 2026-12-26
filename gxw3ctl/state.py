"""State directory, file hashing, backups, preview records and tokens (U-02/U-06).

Layout (proposal §4.2J), under ``%LOCALAPPDATA%\\gx3host`` or ``GX3_STATE_DIR``::

    runs/<run_id>/receipt.json, preview.json, payload.*, export_before.xml, ...
    backups/<project-id>/rolling/<name>.<ts>.<sha8>.gx3   (rolling 10)
    backups/<project-id>/last_known_good/<name>.<ts>.<sha8>.gx3   (LKG, separate)
    audit/audit.jsonl
    work/<run_id>/

Everything here is written under the same Windows account as the agent, so it
is an accident/misuse guard, not a tamper-proof trust anchor (proposal §3.7).
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import secrets
import shutil
import time

from .errors import (EXIT_FAILURE, EXIT_REFUSED, EXIT_VERIFY, Gx3Error, HASH_ALGO)

ROLLING_KEEP = 10
LKG_KEEP = 5


def now_iso():
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def state_dir():
    root = os.environ.get("GX3_STATE_DIR")
    if not root:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        root = os.path.join(base, "gx3host")
    return os.path.abspath(root)


def _ensure(path):
    os.makedirs(path, exist_ok=True)
    return path


def runs_root():
    return _ensure(os.path.join(state_dir(), "runs"))


def backups_root():
    return _ensure(os.path.join(state_dir(), "backups"))


def audit_dir():
    return _ensure(os.path.join(state_dir(), "audit"))


def audit_path():
    return os.path.join(audit_dir(), "audit.jsonl")


def work_root():
    return _ensure(os.path.join(state_dir(), "work"))


def new_run_id():
    stamp = _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return "%s-%s" % (stamp, secrets.token_hex(3))


def run_dir(run_id, override=None):
    """Return the run directory for ``run_id`` (``--run-dir`` override wins)."""
    if override:
        path = os.path.abspath(override)
    else:
        path = os.path.join(runs_root(), run_id)
    return path


# ---------------------------------------------------------------------------
# Path canonicalization (U-02)
# ---------------------------------------------------------------------------
def canonical_path(path):
    """Canonical absolute path (resolves symlinks, lower-cases on Windows)."""
    raw = str(path)
    if raw.startswith("\\\\?\\"):
        raw = raw[4:]
        if raw[:2].upper() == "UNC":
            raw = "\\\\" + raw[3:].lstrip("\\")
    resolved = os.path.realpath(os.path.abspath(raw))
    return os.path.normcase(resolved)


def path_problems(path):
    """Return [(code, message)] for paths the tool must refuse."""
    problems = []
    raw = str(path or "")
    if not raw:
        return [("PATH_NOT_ALLOWED", "empty path")]
    if raw.startswith("\\\\?\\"):
        problems.append(("PATH_NOT_ALLOWED", "\\\\?\\ extended-length paths are not allowed"))
    stripped = raw.replace("/", "\\")
    if stripped.startswith("\\\\") and not stripped.startswith("\\\\?\\"):
        # UNC: \\server\share
        tail = stripped[2:]
        if tail and not tail.startswith("."):
            problems.append(("PATH_NOT_ALLOWED",
                             "network (UNC) paths are not allowed: %s" % raw))
    lowered = stripped.casefold()
    if "\\onedrive\\" in ("\\" + lowered) or lowered.startswith("onedrive"):
        problems.append(("PATH_NOT_ALLOWED",
                         "OneDrive paths are not allowed (sync can change bytes during a run): %s"
                         % raw))
    for env_name in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        root = os.environ.get(env_name)
        if root and lowered.startswith(os.path.normcase(os.path.realpath(root)).casefold()):
            problems.append(("PATH_NOT_ALLOWED",
                             "OneDrive path (%s) is not allowed: %s" % (env_name, raw)))
            break
    return problems


def assert_path_allowed(path):
    problems = path_problems(path)
    if problems:
        code, message = problems[0]
        raise Gx3Error(code, message, stage="preflight", exit_code=EXIT_REFUSED,
                       details={"path": str(path), "problems": problems})


# ---------------------------------------------------------------------------
# Hashing
# ---------------------------------------------------------------------------
def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def state_hash(file_sha, flags):
    """M0 state hash: sha256(file bytes) + flags, no content normalisation."""
    flags = {k: bool(flags.get(k)) for k in ("compiled", "modified") if k in (flags or {})}
    payload = json.dumps({"hash_algo": HASH_ALGO, "file_sha256": file_sha,
                          "flags": flags}, sort_keys=True, separators=(",", ":"))
    return sha256_bytes(payload.encode("utf-8"))


def file_state(path, flags=None):
    """File sha + (optional) flags + state hash."""
    result = {"exists": os.path.isfile(path), "file_sha256": None, "state_hash": None}
    if result["exists"]:
        result["file_sha256"] = sha256_file(path)
        result["size"] = os.path.getsize(path)
    if flags is not None:
        result["flags"] = {"compiled": bool(flags.get("compiled")),
                           "modified": bool(flags.get("modified"))}
        result["state_hash"] = state_hash(result["file_sha256"] or "", result["flags"])
    return result


def is_file_locked(path):
    """True when another process holds the project with deny-write semantics."""
    if not os.path.isfile(path):
        return False
    try:
        with open(path, "r+b"):
            return False
    except PermissionError:
        return True
    except OSError:
        return True


# ---------------------------------------------------------------------------
# JSON I/O
# ---------------------------------------------------------------------------
def write_json(path, value, *, immutable=False):
    if immutable and os.path.exists(path):
        raise Gx3Error("RECEIPT_IMMUTABLE", "refusing to overwrite %s" % path,
                       stage="receipt")
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp-%s" % secrets.token_hex(3)
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, default=str)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)
    return path


def read_json(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def write_bytes(path, data):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    return path


# ---------------------------------------------------------------------------
# Backups (rolling + LKG)
# ---------------------------------------------------------------------------
def _project_id(path):
    return hashlib.sha256(canonical_path(path).encode("utf-8")).hexdigest()[:12]


def _stamp():
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def _backup_name(path, digest):
    stem = os.path.splitext(os.path.basename(path))[0]
    return "%s.%s.%s.gx3" % (stem, _stamp(), digest[:8])


def _copy_with_hash(src, dest):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = dest + ".part"
    shutil.copy2(src, tmp)
    digest = sha256_file(tmp)
    os.replace(tmp, dest)
    return digest


def _prune(directory, keep, pattern="*.gx3"):
    if not os.path.isdir(directory):
        return
    entries = []
    for name in os.listdir(directory):
        if not name.endswith(".gx3"):
            continue
        full = os.path.join(directory, name)
        try:
            # backups are made with copy2, so the file mtime is the SOURCE
            # project's mtime, not the backup time.  Order by the UTC stamp in
            # the name (fall back to mtime) or the just-written backup can be
            # pruned as "oldest" and getsize() then fails on the missing file.
            m = re.search(r"\.(\d{8}T\d{12}Z)\.", name)
            key = (m.group(1) if m else "", os.path.getmtime(full), name)
            entries.append((key, full))
        except OSError:
            pass
    entries.sort(key=lambda item: item[0])
    for _, path in entries[:-keep] if keep else entries:
        try:
            os.remove(path)
        except OSError:
            pass


def backup_project(project_path, *, lkg=False, keep=ROLLING_KEEP):
    """Copy ``project_path`` to the backup store; returns backup metadata.

    Raises ``BACKUP_FAILED`` before any host mutation when the copy fails.
    """
    try:
        if not os.path.isfile(project_path):
            raise OSError("project file does not exist")
        digest = sha256_file(project_path)
        pid = _project_id(project_path)
        base = os.path.join(backups_root(), pid)
        directory = os.path.join(base, "last_known_good" if lkg else "rolling")
        os.makedirs(directory, exist_ok=True)
        dest = os.path.join(directory, _backup_name(project_path, digest))
        copied = _copy_with_hash(project_path, dest)
        if copied != digest:
            try:
                os.remove(dest)
            except OSError:
                pass
            raise OSError("backup copy hash mismatch")
        if not lkg:
            _prune(directory, keep)
            _prune(os.path.join(base, "last_known_good"), LKG_KEEP)
        return {"path": dest, "sha256": copied, "size": os.path.getsize(dest),
                "lkg": bool(lkg), "kind": "lkg" if lkg else "rolling"}
    except Gx3Error:
        raise
    except Exception as exc:  # noqa: BLE001 - convert every backup failure
        raise Gx3Error("BACKUP_FAILED", "backup failed for %s: %s" % (project_path, exc),
                       stage="preflight", exit_code=EXIT_REFUSED,
                       details={"path": str(project_path), "error": str(exc)})


def update_lkg(project_path):
    """Write the last-known-good backup (called only after cold reopen passed)."""
    try:
        digest = sha256_file(project_path)
        pid = _project_id(project_path)
        directory = os.path.join(backups_root(), pid, "last_known_good")
        os.makedirs(directory, exist_ok=True)
        dest = os.path.join(directory, _backup_name(project_path, digest))
        copied = _copy_with_hash(project_path, dest)
        _prune(directory, LKG_KEEP)
        return {"path": dest, "sha256": copied, "lkg": True, "kind": "lkg"}
    except Exception as exc:  # noqa: BLE001
        raise Gx3Error("BACKUP_FAILED", "LKG backup failed: %s" % exc,
                       stage="post_save", exit_code=EXIT_FAILURE)


def list_backups(project_path):
    pid = _project_id(project_path)
    base = os.path.join(backups_root(), pid)
    result = []
    for kind in ("rolling", "last_known_good"):
        directory = os.path.join(base, kind)
        if not os.path.isdir(directory):
            continue
        for name in sorted(os.listdir(directory)):
            if not name.endswith(".gx3"):
                continue
            full = os.path.join(directory, name)
            result.append({"kind": kind, "path": full, "sha256": sha256_file(full),
                           "mtime": os.path.getmtime(full)})
    return result


def restore_backup(backup_path, target_path):
    """Explicit hash-checked restore (``restore --from``)."""
    backup_path = os.path.abspath(backup_path)
    target_path = os.path.abspath(target_path)
    assert_path_allowed(target_path)
    if not os.path.isfile(backup_path):
        raise Gx3Error("NOT_FOUND", "backup not found: %s" % backup_path)
    digest = sha256_file(backup_path)
    if os.path.exists(target_path):
        backup_project(target_path)
    tmp = target_path + ".restore-%s" % secrets.token_hex(3)
    shutil.copy2(backup_path, tmp)
    if sha256_file(tmp) != digest:
        os.remove(tmp)
        raise Gx3Error("BACKUP_FAILED", "restored copy hash mismatch", stage="restore")
    os.replace(tmp, target_path)
    return {"backup": backup_path, "target": target_path, "sha256": digest,
            "outcome": "rolled_back"}


# ---------------------------------------------------------------------------
# Preview tokens (M1; binding, not approval)
# ---------------------------------------------------------------------------
def _token_path(run_dir_path):
    return os.path.join(run_dir_path, "token.json")


def issue_token(run_dir_path, binding, ttl=120.0):
    """Issue a single-use token bound to the preview fields."""
    token = secrets.token_urlsafe(24)
    now = time.time()
    record = {
        "schema": "gxw3.token/1",
        "token_sha256": sha256_bytes(token.encode("utf-8")),
        "run_id": binding.get("run_id"),
        "state_hash": binding.get("state_hash"),
        "payload_hash": binding.get("payload_hash"),
        "tool_kind": binding.get("tool_kind"),
        "target": binding.get("target"),
        "issued_at": now,
        "expires_at": now + float(ttl),
        "consumed_at": None,
        "applied_at": None,
        "nonce": secrets.token_hex(8),
        "note": "accident guard, not an approval",
    }
    write_json(_token_path(run_dir_path), record)
    return token


def validate_token(run_dir_path, token, *, state_hash=None, payload_hash=None,
                   tool_kind=None, target=None, now=None):
    """Validate all bindings WITHOUT consuming; returns ``(record|None, code|None)``.

    ``consumed_at`` alone does NOT make the token a replay: consumed != applied.
    A token that was consumed but never reached APPLIED (``applied_at is None``;
    e.g. the apply was rejected / ended outcome_unknown before a save) may be
    retried with the same token while EVERY binding still validates (token hash,
    TTL/expiry, tool kind, target, state hash, payload hash).  ``state_hash`` is
    the safety net: if the project file/flags drifted, TOKEN_STATE_MISMATCH
    refuses the retry.  TOKEN_REPLAYED is returned only once the token actually
    reached APPLIED (``applied_at`` set), i.e. the apply committed.
    """
    path = _token_path(run_dir_path)
    if not os.path.isfile(path):
        return None, "TOKEN_INVALID"
    try:
        record = read_json(path)
    except (OSError, ValueError):
        return None, "TOKEN_INVALID"
    if not token or sha256_bytes(str(token).encode("utf-8")) != record.get("token_sha256"):
        return None, "TOKEN_INVALID"
    now = time.time() if now is None else now
    if record.get("applied_at") is not None:
        return None, "TOKEN_REPLAYED"
    if now > float(record.get("expires_at") or 0):
        return None, "TOKEN_EXPIRED"
    if tool_kind is not None and record.get("tool_kind") != tool_kind:
        return None, "TOKEN_KIND_MISMATCH"
    if target is not None and record.get("target") != target:
        return None, "TOKEN_TARGET_MISMATCH"
    if state_hash is not None and record.get("state_hash") != state_hash:
        return None, "TOKEN_STATE_MISMATCH"
    if payload_hash is not None and record.get("payload_hash") != payload_hash:
        return None, "TOKEN_INVALID"
    return record, None


def consume_token(run_dir_path):
    """Mark the token consumed (mutation accepted; not yet applied).

    Idempotent: a retry of a consumed-but-not-applied token keeps the FIRST
    ``consumed_at``; the TTL (``expires_at``) and bindings are never refreshed.
    """
    path = _token_path(run_dir_path)
    record = read_json(path)
    if record.get("consumed_at") is None:
        record["consumed_at"] = time.time()
        write_json(path, record)
    return record


def mark_token_applied(run_dir_path):
    """Mark the token APPLIED (the apply committed; no further retry)."""
    path = _token_path(run_dir_path)
    record = read_json(path)
    if record.get("applied_at") is None:
        record["applied_at"] = time.time()
        write_json(path, record)
    return record


# ---------------------------------------------------------------------------
# Audit (append-only JSONL; forgeable by the same account — documented)
# ---------------------------------------------------------------------------
def append_audit(record):
    try:
        path = audit_path()
        line = json.dumps(record, ensure_ascii=False, sort_keys=True, default=str)
        with open(path, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(line + "\n")
            handle.flush()
        return True
    except OSError:
        return False


def read_audit(limit=200):
    path = audit_path()
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as handle:
        rows = [json.loads(line) for line in handle if line.strip()]
    return rows[-limit:]
