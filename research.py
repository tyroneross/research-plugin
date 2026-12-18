#!/usr/bin/env python3
"""research.py — central research knowledge base.

Subcommands (v0.1): init, save, search, list, link, index, archive
Subcommands (v0.2): score, verify
Subcommands (v0.3): review, compress
Subcommands (v0.4): table-profile, db-profile, analyze-plan, analyze-run
Subcommands (v0.5): sync, depth
Subcommands (bridges): extract (Omniparse)

Canonical markdown lives under a configurable content root (default:
~/dev/research). SQLite FTS5 and other operational state can live under a
separate configurable index root. The host agent's WebFetch/Read tools are
assumed to have already extracted source content into entry files; this
script persists, queries, scores, and verifies.
"""
from __future__ import annotations

import argparse
import ast
import csv
import hashlib
import importlib
import ipaddress
import math
from collections import Counter
import json
import os
import platform
import random
import re
import shutil
import sqlite3
import stat
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from contextlib import redirect_stdout
from datetime import datetime, date
from decimal import Decimal, DecimalException, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError:
    print("ERROR: PyYAML required. Install with: pip install pyyaml", file=sys.stderr)
    sys.exit(1)


# ---------- Paths ----------

DEFAULT_BASE_DIR = Path.home() / "dev" / "research"
BASE_DIR = Path(os.environ.get("RESEARCH_BASE_DIR", DEFAULT_BASE_DIR)).expanduser()
CONTENT_DIR = Path(os.environ.get("RESEARCH_CONTENT_DIR", BASE_DIR)).expanduser()
INDEX_DIR = Path(os.environ.get("RESEARCH_INDEX_DIR", BASE_DIR)).expanduser()
DB_PATH = INDEX_DIR / ".db.sqlite3"
PLUGIN_ROOT = Path(__file__).resolve().parent
DATA_DIR = PLUGIN_ROOT / "data"
DEFAULT_PROJECTS_DIR = Path.home() / "dev" / "git-folder"
GIT_FOLDER = Path(os.environ.get("RESEARCH_PROJECTS_DIR", DEFAULT_PROJECTS_DIR)).expanduser()


# ---------- Schema ----------

SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
  id INTEGER PRIMARY KEY,
  slug TEXT UNIQUE NOT NULL,
  path TEXT NOT NULL,
  title TEXT,
  topics TEXT,
  projects TEXT,
  tags TEXT,
  sources TEXT,
  status TEXT,
  workflow TEXT,
  created TEXT,
  reviewed TEXT,
  topic_velocity TEXT,
  confidence TEXT,
  corroboration INTEGER DEFAULT 0,
  tldr TEXT,
  notes TEXT,
  raw TEXT,
  verification TEXT,
  inbound TEXT
);

CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(
  slug, title, tldr, notes, raw,
  content='entries', content_rowid='id',
  tokenize='porter unicode61'
);

CREATE TRIGGER IF NOT EXISTS entries_ai AFTER INSERT ON entries BEGIN
  INSERT INTO entries_fts(rowid, slug, title, tldr, notes, raw)
  VALUES (new.id, new.slug, new.title, new.tldr, new.notes, new.raw);
END;

CREATE TRIGGER IF NOT EXISTS entries_ad AFTER DELETE ON entries BEGIN
  INSERT INTO entries_fts(entries_fts, rowid, slug, title, tldr, notes, raw)
  VALUES ('delete', old.id, old.slug, old.title, old.tldr, old.notes, old.raw);
END;

CREATE TRIGGER IF NOT EXISTS entries_au AFTER UPDATE ON entries BEGIN
  INSERT INTO entries_fts(entries_fts, rowid, slug, title, tldr, notes, raw)
  VALUES ('delete', old.id, old.slug, old.title, old.tldr, old.notes, old.raw);
  INSERT INTO entries_fts(rowid, slug, title, tldr, notes, raw)
  VALUES (new.id, new.slug, new.title, new.tldr, new.notes, new.raw);
END;

CREATE TABLE IF NOT EXISTS domain_scores (
  domain TEXT PRIMARY KEY,
  tier TEXT NOT NULL,
  reason TEXT,
  set_by TEXT,
  set_date TEXT
);

CREATE TABLE IF NOT EXISTS linked_files (
  id INTEGER PRIMARY KEY,
  project TEXT NOT NULL,
  source_path TEXT UNIQUE NOT NULL,
  relpath TEXT NOT NULL,
  name TEXT NOT NULL,
  title TEXT,
  summary TEXT,
  mtime TEXT,
  size INTEGER,
  body TEXT
);

CREATE VIRTUAL TABLE IF NOT EXISTS linked_files_fts USING fts5(
  project, relpath, title, summary, body,
  content='linked_files', content_rowid='id',
  tokenize='porter unicode61'
);

CREATE TRIGGER IF NOT EXISTS linked_files_ai AFTER INSERT ON linked_files BEGIN
  INSERT INTO linked_files_fts(rowid, project, relpath, title, summary, body)
  VALUES (new.id, new.project, new.relpath, new.title, new.summary, new.body);
END;

CREATE TRIGGER IF NOT EXISTS linked_files_ad AFTER DELETE ON linked_files BEGIN
  INSERT INTO linked_files_fts(linked_files_fts, rowid, project, relpath, title, summary, body)
  VALUES ('delete', old.id, old.project, old.relpath, old.title, old.summary, old.body);
END;

CREATE TRIGGER IF NOT EXISTS linked_files_au AFTER UPDATE ON linked_files BEGIN
  INSERT INTO linked_files_fts(linked_files_fts, rowid, project, relpath, title, summary, body)
  VALUES ('delete', old.id, old.project, old.relpath, old.title, old.summary, old.body);
  INSERT INTO linked_files_fts(rowid, project, relpath, title, summary, body)
  VALUES (new.id, new.project, new.relpath, new.title, new.summary, new.body);
END;

CREATE TABLE IF NOT EXISTS research_runs (
  run_id TEXT PRIMARY KEY,
  started_at TEXT NOT NULL,
  completed_at TEXT,
  objective TEXT,
  intent TEXT,
  outcome TEXT,
  status TEXT NOT NULL DEFAULT 'active',
  actor_type TEXT NOT NULL,
  actor_id TEXT NOT NULL,
  host TEXT NOT NULL,
  session_id TEXT NOT NULL,
  tool_version TEXT NOT NULL,
  contract_json TEXT NOT NULL DEFAULT '{}',
  contract_hash TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS audit_events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id TEXT UNIQUE NOT NULL,
  event_type TEXT NOT NULL,
  occurred_at TEXT NOT NULL,
  run_id TEXT,
  actor_type TEXT NOT NULL,
  actor_id TEXT NOT NULL,
  host TEXT NOT NULL DEFAULT 'unknown',
  session_id TEXT NOT NULL DEFAULT 'unknown',
  tool_version TEXT NOT NULL DEFAULT 'unknown',
  payload_json TEXT NOT NULL,
  previous_hash TEXT NOT NULL,
  event_hash TEXT UNIQUE NOT NULL,
  hash_scheme TEXT NOT NULL DEFAULT 'sha256-json-sort-keys-v2-provenance',
  FOREIGN KEY(run_id) REFERENCES research_runs(run_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS audit_events_one_successor
  ON audit_events(previous_hash);

CREATE TRIGGER IF NOT EXISTS audit_events_no_update
BEFORE UPDATE ON audit_events BEGIN
  SELECT RAISE(ABORT, 'audit_events is append-only');
END;

CREATE TRIGGER IF NOT EXISTS audit_events_no_delete
BEFORE DELETE ON audit_events BEGIN
  SELECT RAISE(ABORT, 'audit_events is append-only');
END;

CREATE TABLE IF NOT EXISTS sources (
  source_id TEXT PRIMARY KEY,
  canonical_url TEXT UNIQUE NOT NULL,
  domain TEXT NOT NULL,
  source_kind TEXT,
  name TEXT,
  first_seen_at TEXT NOT NULL,
  metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS source_observations (
  observation_id TEXT PRIMARY KEY,
  source_id TEXT NOT NULL,
  run_id TEXT NOT NULL,
  entry_slug TEXT,
  published_at TEXT,
  modified_at TEXT,
  captured_at TEXT NOT NULL,
  final_url TEXT,
  content_hash TEXT,
  normalized_hash TEXT,
  capture_method TEXT NOT NULL,
  extractor TEXT,
  extractor_version TEXT,
  locator TEXT,
  raw_ref TEXT,
  status TEXT NOT NULL,
  change_from_observation_id TEXT,
  metadata_json TEXT NOT NULL DEFAULT '{}',
  FOREIGN KEY(source_id) REFERENCES sources(source_id),
  FOREIGN KEY(run_id) REFERENCES research_runs(run_id),
  FOREIGN KEY(change_from_observation_id) REFERENCES source_observations(observation_id)
);

CREATE INDEX IF NOT EXISTS source_observations_source_time
  ON source_observations(source_id, captured_at);
CREATE INDEX IF NOT EXISTS source_observations_run
  ON source_observations(run_id);

CREATE TRIGGER IF NOT EXISTS source_observations_no_update
BEFORE UPDATE ON source_observations BEGIN
  SELECT RAISE(ABORT, 'source_observations is append-only');
END;

CREATE TRIGGER IF NOT EXISTS source_observations_no_delete
BEFORE DELETE ON source_observations BEGIN
  SELECT RAISE(ABORT, 'source_observations is append-only');
END;

CREATE TABLE IF NOT EXISTS graph_entities (
  entity_id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  canonical_key TEXT NOT NULL,
  label TEXT,
  created_at TEXT NOT NULL,
  retired_at TEXT,
  properties_json TEXT NOT NULL DEFAULT '{}',
  UNIQUE(kind, canonical_key)
);

CREATE TABLE IF NOT EXISTS graph_edges (
  edge_id TEXT PRIMARY KEY,
  subject_id TEXT NOT NULL,
  predicate TEXT NOT NULL,
  object_id TEXT NOT NULL,
  run_id TEXT NOT NULL,
  observed_at TEXT NOT NULL,
  valid_from TEXT,
  valid_to TEXT,
  evidence_observation_id TEXT,
  locator TEXT,
  status TEXT NOT NULL DEFAULT 'active',
  confidence TEXT,
  metadata_json TEXT NOT NULL DEFAULT '{}',
  FOREIGN KEY(subject_id) REFERENCES graph_entities(entity_id),
  FOREIGN KEY(object_id) REFERENCES graph_entities(entity_id),
  FOREIGN KEY(run_id) REFERENCES research_runs(run_id),
  FOREIGN KEY(evidence_observation_id) REFERENCES source_observations(observation_id)
);

CREATE INDEX IF NOT EXISTS graph_edges_subject ON graph_edges(subject_id, predicate);
CREATE INDEX IF NOT EXISTS graph_edges_object ON graph_edges(object_id, predicate);

CREATE TRIGGER IF NOT EXISTS graph_edges_no_update
BEFORE UPDATE ON graph_edges BEGIN
  SELECT RAISE(ABORT, 'graph_edges is append-only');
END;

CREATE TRIGGER IF NOT EXISTS graph_edges_no_delete
BEFORE DELETE ON graph_edges BEGIN
  SELECT RAISE(ABORT, 'graph_edges is append-only');
END;

CREATE TABLE IF NOT EXISTS trust_observations (
  trust_observation_id TEXT PRIMARY KEY,
  subject_id TEXT NOT NULL,
  run_id TEXT NOT NULL,
  topic_key TEXT NOT NULL,
  observed_at TEXT NOT NULL,
  dimension TEXT NOT NULL,
  rating TEXT NOT NULL,
  rationale TEXT NOT NULL,
  evidence_observation_id TEXT,
  formula_version TEXT NOT NULL,
  FOREIGN KEY(subject_id) REFERENCES graph_entities(entity_id),
  FOREIGN KEY(run_id) REFERENCES research_runs(run_id),
  FOREIGN KEY(evidence_observation_id) REFERENCES source_observations(observation_id)
);

CREATE INDEX IF NOT EXISTS trust_observations_subject_topic_time
  ON trust_observations(subject_id, topic_key, observed_at);

CREATE TRIGGER IF NOT EXISTS trust_observations_no_update
BEFORE UPDATE ON trust_observations BEGIN
  SELECT RAISE(ABORT, 'trust_observations is append-only');
END;

CREATE TRIGGER IF NOT EXISTS trust_observations_no_delete
BEFORE DELETE ON trust_observations BEGIN
  SELECT RAISE(ABORT, 'trust_observations is append-only');
END;

CREATE TABLE IF NOT EXISTS discrepancies (
  discrepancy_id TEXT PRIMARY KEY,
  left_claim_id TEXT NOT NULL,
  right_claim_id TEXT NOT NULL,
  discrepancy_type TEXT NOT NULL,
  first_seen_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  status TEXT NOT NULL,
  resolution_claim_id TEXT,
  run_id TEXT NOT NULL,
  metadata_json TEXT NOT NULL DEFAULT '{}',
  FOREIGN KEY(run_id) REFERENCES research_runs(run_id)
);

CREATE TRIGGER IF NOT EXISTS discrepancies_no_update
BEFORE UPDATE ON discrepancies BEGIN
  SELECT RAISE(ABORT, 'discrepancies is append-only');
END;

CREATE TRIGGER IF NOT EXISTS discrepancies_no_delete
BEFORE DELETE ON discrepancies BEGIN
  SELECT RAISE(ABORT, 'discrepancies is append-only');
END;

CREATE TABLE IF NOT EXISTS traversal_links (
  traversal_link_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  parent_observation_id TEXT,
  discovered_at TEXT NOT NULL,
  discovery_order INTEGER NOT NULL,
  depth INTEGER NOT NULL,
  displayed_url TEXT NOT NULL,
  resolved_url TEXT,
  canonical_url TEXT,
  decision TEXT NOT NULL,
  reason TEXT NOT NULL,
  evidence_gap TEXT,
  child_observation_id TEXT,
  bytes INTEGER,
  elapsed_ms INTEGER,
  metadata_json TEXT NOT NULL DEFAULT '{}',
  FOREIGN KEY(run_id) REFERENCES research_runs(run_id),
  FOREIGN KEY(parent_observation_id) REFERENCES source_observations(observation_id),
  FOREIGN KEY(child_observation_id) REFERENCES source_observations(observation_id)
);

CREATE INDEX IF NOT EXISTS traversal_links_run_order
  ON traversal_links(run_id, depth, discovery_order);

CREATE TRIGGER IF NOT EXISTS traversal_links_no_update
BEFORE UPDATE ON traversal_links BEGIN
  SELECT RAISE(ABORT, 'traversal_links is append-only');
END;

CREATE TRIGGER IF NOT EXISTS traversal_links_no_delete
BEFORE DELETE ON traversal_links BEGIN
  SELECT RAISE(ABORT, 'traversal_links is append-only');
END;

CREATE TABLE IF NOT EXISTS calculation_receipts (
  receipt_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  claim_id TEXT NOT NULL,
  created_at TEXT NOT NULL,
  correction_of_receipt_id TEXT,
  status TEXT NOT NULL,
  formula TEXT NOT NULL,
  formula_hash TEXT NOT NULL,
  unit TEXT NOT NULL,
  denominator TEXT NOT NULL,
  grain TEXT NOT NULL,
  assumptions_json TEXT NOT NULL,
  inputs_json TEXT NOT NULL,
  input_hash TEXT NOT NULL,
  code_hash TEXT NOT NULL,
  command_json TEXT NOT NULL,
  runtime_ms INTEGER NOT NULL,
  result_text TEXT,
  output_hash TEXT NOT NULL,
  checks_json TEXT NOT NULL,
  environment_json TEXT NOT NULL,
  receipt_hash TEXT NOT NULL DEFAULT '',
  receipt_path TEXT NOT NULL,
  FOREIGN KEY(run_id) REFERENCES research_runs(run_id),
  FOREIGN KEY(correction_of_receipt_id) REFERENCES calculation_receipts(receipt_id)
);

CREATE TRIGGER IF NOT EXISTS calculation_receipts_no_update
BEFORE UPDATE ON calculation_receipts BEGIN
  SELECT RAISE(ABORT, 'calculation_receipts is append-only');
END;

CREATE TRIGGER IF NOT EXISTS calculation_receipts_no_delete
BEFORE DELETE ON calculation_receipts BEGIN
  SELECT RAISE(ABORT, 'calculation_receipts is append-only');
END;
"""


# ---------- Utilities ----------

def db_connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def content_path(*parts: str) -> Path:
    return CONTENT_DIR.joinpath(*parts)


def index_path(*parts: str) -> Path:
    return INDEX_DIR.joinpath(*parts)


FRONTMATTER_RE = re.compile(r"^---\n(.*?)\n---\n?(.*)$", re.DOTALL)


def _stringify_dates(obj: Any) -> Any:
    """Recursively convert date/datetime objects to ISO strings for JSON serialization."""
    if isinstance(obj, (date, datetime)):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {k: _stringify_dates(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_stringify_dates(v) for v in obj]
    return obj


def parse_frontmatter(text: str, *, fatal: bool = True) -> tuple[dict, str]:
    m = FRONTMATTER_RE.match(text)
    if not m:
        return {}, text
    fm_text, body = m.group(1), m.group(2)
    try:
        fm = yaml.safe_load(fm_text) or {}
    except yaml.YAMLError as e:
        if not fatal:
            raise ValueError(f"invalid frontmatter YAML: {e}") from e
        print(f"ERROR parsing frontmatter: {e}", file=sys.stderr)
        sys.exit(2)
    return _stringify_dates(fm), body


def dump_frontmatter(fm: dict, body: str) -> str:
    fm_text = yaml.safe_dump(fm, sort_keys=False, allow_unicode=True, default_flow_style=False)
    return f"---\n{fm_text}---\n{body}"


SECTION_RE = re.compile(r"^##[ \t]+(TL;DR|Notes|Raw)[ \t]*$", re.IGNORECASE)


def split_sections(body: str) -> dict[str, str]:
    """Index all prose, including unstructured entries and repeated evidence blocks."""
    layers = {"tldr": [], "notes": [], "raw": []}
    key = "notes"
    fence = ""
    for line in body.splitlines():
        if fence:
            if re.fullmatch(r" {0,3}" + fence[0] + "{" + str(len(fence)) + r",}\s*", line):
                fence = ""
        elif match := re.fullmatch(r" {0,3}(?:(`{3,})[^`]*|(~{3,}).*)", line):
            fence = match.group(1) or match.group(2)
        elif match := SECTION_RE.fullmatch(line):
            key = match.group(1).lower().replace(";", "")
            if layers[key]:
                layers[key].append("")
            continue
        layers[key].append(line)
    return {name: "\n".join(lines).strip() for name, lines in layers.items()}


def detect_project(cwd: Path | None = None) -> str | None:
    """If cwd is under $RESEARCH_PROJECTS_DIR/<name>/, return <name>."""
    cwd = cwd or Path.cwd()
    try:
        rel = cwd.resolve().relative_to(GIT_FOLDER.resolve())
    except ValueError:
        return None
    parts = rel.parts
    return parts[0] if parts else None


def top_level_topic(slug: str) -> str:
    return slug.split(".", 1)[0]


ETLD1_SPECIAL = {
    # Hosts where eTLD+1 alone isn't enough; keep full for scoring.
    "github.io",
    "readthedocs.io",
    "substack.com",
    "medium.com",
}


def etld1(url: str) -> str:
    try:
        host = urllib.parse.urlparse(url).netloc.lower()
    except Exception:
        return ""
    if not host:
        return ""
    # Strip port
    host = host.split(":", 1)[0]
    # Simple eTLD+1: last two labels (won't be perfect for all country TLDs but good enough)
    parts = host.split(".")
    if len(parts) <= 2:
        return host
    # Heuristic for common two-part TLDs
    two_part_tlds = {"co.uk", "ac.uk", "gov.uk", "co.jp", "com.au", "co.nz"}
    last2 = ".".join(parts[-2:])
    last3 = ".".join(parts[-3:])
    if last2 in two_part_tlds:
        return last3
    return last2


def today_iso() -> str:
    return date.today().isoformat()


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="microseconds")


def ensure_layout() -> None:
    """Create the configured content and index roots if missing. Idempotent."""
    CONTENT_DIR.mkdir(parents=True, exist_ok=True)
    INDEX_DIR.mkdir(parents=True, exist_ok=True)
    for sub in ("topics", "indices", "archive", "archive/raw", "inbox", "projects"):
        content_path(sub).mkdir(parents=True, exist_ok=True)
    for sub in ("verifier-log",):
        index_path(sub).mkdir(parents=True, exist_ok=True)
    readme = content_path("README.md")
    if not readme.exists():
        readme.write_text(
            "# Research Content Root\n\n"
            "Canonical research markdown lives in this directory. Managed by the `research` plugin.\n\n"
            "- `topics/<top>/<slug>.md` — canonical entries\n"
            "- `indices/` — auto-generated Maps of Content per topic\n"
            "- `archive/` — never-deleted moved entries (redirect stubs remain in `topics/`)\n"
            f"- SQLite index root: `{INDEX_DIR}`\n"
            f"- SQLite DB: `{DB_PATH}`\n\n"
            "Subcommands: run `python <plugin>/research.py --help`.\n"
            "Or use the `/research` router, or `research.py <subcommand>` directly.\n\n"
            "## Searching\n\n"
            "```bash\n"
            "# Ranked full-text\n"
            "python <plugin>/research.py search 'chain of thought'\n\n"
            "# Or just grep\n"
            "grep -r 'chain of thought' topics/\n"
            "```\n"
        )


def ensure_db() -> None:
    conn = db_connect()
    with conn:
        conn.executescript(SCHEMA)
        run_columns = {row["name"] for row in conn.execute("PRAGMA table_info(research_runs)")}
        if "contract_hash" not in run_columns:
            conn.execute("ALTER TABLE research_runs ADD COLUMN contract_hash TEXT NOT NULL DEFAULT ''")
        event_columns = {row["name"] for row in conn.execute("PRAGMA table_info(audit_events)")}
        for column in ("host", "session_id", "tool_version"):
            if column not in event_columns:
                # Column names come from the hardcoded literal tuple above, never from input, and SQL
                # cannot parameterize an identifier (ADD COLUMN ? is invalid syntax).
                conn.execute(f"ALTER TABLE audit_events ADD COLUMN {column} TEXT NOT NULL DEFAULT 'unknown'")  # nosec: identifier from a literal allowlist, not input
        receipt_columns = {row["name"] for row in conn.execute("PRAGMA table_info(calculation_receipts)")}
        if "receipt_hash" not in receipt_columns:
            conn.execute("ALTER TABLE calculation_receipts ADD COLUMN receipt_hash TEXT NOT NULL DEFAULT ''")
    conn.close()


def _canonical_json(value: Any) -> str:
    """Stable local serialization for hashes; this is not RFC 8785 JCS."""
    return json.dumps(_stringify_dates(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


SHA256_REF_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


def _validate_hash_ref(value: Any, field: str) -> str:
    text = str(value or "")
    if text and not SHA256_REF_RE.fullmatch(text):
        raise ValueError(f"{field} must use sha256:<64 lowercase hex>")
    return text


def _validate_iso_date(value: Any, field: str, *, timezone_required: bool = False) -> str:
    text = str(value or "")
    if not text:
        return text
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:
            date.fromisoformat(text)
        except ValueError as exc:
            raise ValueError(f"{field} must be ISO-8601") from exc
        if timezone_required:
            raise ValueError(f"{field} must include a timezone")
        return text
    if timezone_required and parsed.tzinfo is None:
        raise ValueError(f"{field} must include a timezone")
    return text


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


def _contract_hash(contract: dict[str, Any]) -> str:
    payload = {key: value for key, value in contract.items() if key != "created_at"}
    return "sha256:" + _sha256_text(_canonical_json(payload))


def _actor_from_args(args: argparse.Namespace) -> dict[str, str]:
    return {
        "actor_type": str(getattr(args, "actor_type", None) or os.environ.get("RESEARCH_ACTOR_TYPE") or "unknown"),
        "actor_id": str(getattr(args, "actor_id", None) or os.environ.get("RESEARCH_ACTOR_ID") or "unknown"),
        "host": str(getattr(args, "host", None) or os.environ.get("RESEARCH_HOST") or "unknown"),
        "session_id": str(getattr(args, "session_id", None) or os.environ.get("RESEARCH_SESSION_ID") or "unknown"),
        "tool_version": str(getattr(args, "tool_version", None) or os.environ.get("RESEARCH_TOOL_VERSION") or "unknown"),
    }


def _ensure_run(
    conn: sqlite3.Connection,
    run_id: str,
    actor: dict[str, str],
    *,
    objective: str = "",
    intent: str = "",
    outcome: str = "",
    contract: dict[str, Any] | None = None,
) -> None:
    contract_payload = contract or {}
    contract_json = _canonical_json(contract_payload)
    contract_hash = _contract_hash(contract_payload) if contract_payload else ""
    existing = conn.execute("SELECT * FROM research_runs WHERE run_id=?", (run_id,)).fetchone()
    if existing:
        if contract_hash and existing["contract_hash"] and existing["contract_hash"] != contract_hash:
            raise ValueError(f"run contract differs from initialized contract for {run_id}")
        enriched = {
            field: actor[field]
            for field in ("actor_type", "actor_id", "host", "session_id", "tool_version")
            if str(existing[field] or "unknown") == "unknown" and str(actor[field] or "unknown") != "unknown"
        }
        conn.execute(
            """
            UPDATE research_runs SET
              objective=CASE WHEN objective='' THEN ? ELSE objective END,
              intent=CASE WHEN intent='' THEN ? ELSE intent END,
              outcome=CASE WHEN outcome='' THEN ? ELSE outcome END,
              actor_type=CASE WHEN actor_type='unknown' THEN ? ELSE actor_type END,
              actor_id=CASE WHEN actor_id='unknown' THEN ? ELSE actor_id END,
              host=CASE WHEN host='unknown' THEN ? ELSE host END,
              session_id=CASE WHEN session_id='unknown' THEN ? ELSE session_id END,
              tool_version=CASE WHEN tool_version='unknown' THEN ? ELSE tool_version END,
              contract_json=CASE WHEN contract_hash='' AND ?!='' THEN ? ELSE contract_json END,
              contract_hash=CASE WHEN contract_hash='' AND ?!='' THEN ? ELSE contract_hash END
            WHERE run_id=?
            """,
            (
                objective, intent, outcome,
                actor["actor_type"], actor["actor_id"], actor["host"], actor["session_id"], actor["tool_version"],
                contract_hash, contract_json, contract_hash, contract_hash, run_id,
            ),
        )
        if enriched:
            _append_event(
                conn,
                event_type="run.provenance_enriched",
                run_id=run_id,
                actor_type=actor["actor_type"],
                actor_id=actor["actor_id"],
                payload={"enriched_fields": enriched},
                actor_snapshot=actor,
            )
        return
    conn.execute(
        """
        INSERT OR IGNORE INTO research_runs
          (run_id, started_at, objective, intent, outcome, status, actor_type,
           actor_id, host, session_id, tool_version, contract_json, contract_hash)
        VALUES (?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            now_iso(),
            objective,
            intent,
            outcome,
            actor["actor_type"],
            actor["actor_id"],
            actor["host"],
            actor["session_id"],
            actor["tool_version"],
            contract_json,
            contract_hash,
        ),
    )
    _append_event(
        conn,
        event_type="run.created",
        run_id=run_id,
        actor_type=actor["actor_type"],
        actor_id=actor["actor_id"],
        payload={"objective": objective, "intent": intent, "outcome": outcome, "contract_hash": contract_hash},
        actor_snapshot=actor,
    )


def _append_event(
    conn: sqlite3.Connection,
    *,
    event_type: str,
    run_id: str | None,
    actor_type: str,
    actor_id: str,
    payload: dict[str, Any],
    actor_snapshot: dict[str, str] | None = None,
) -> dict[str, Any]:
    previous = conn.execute("SELECT event_hash FROM audit_events ORDER BY seq DESC LIMIT 1").fetchone()
    previous_hash = previous["event_hash"] if previous else "GENESIS"
    run_actor = conn.execute(
        "SELECT host, session_id, tool_version FROM research_runs WHERE run_id=?", (run_id,)
    ).fetchone() if run_id else None
    snapshot = actor_snapshot or {}
    event = {
        "event_id": _new_id("evt"),
        "event_type": event_type,
        "occurred_at": now_iso(),
        "run_id": run_id,
        "actor_type": str(snapshot.get("actor_type") or actor_type),
        "actor_id": str(snapshot.get("actor_id") or actor_id),
        "host": str(snapshot.get("host") or (run_actor["host"] if run_actor else "unknown")),
        "session_id": str(snapshot.get("session_id") or (run_actor["session_id"] if run_actor else "unknown")),
        "tool_version": str(snapshot.get("tool_version") or (run_actor["tool_version"] if run_actor else "unknown")),
        "payload": _stringify_dates(payload),
        "previous_hash": previous_hash,
        "hash_scheme": "sha256-json-sort-keys-v2-provenance",
    }
    event_hash = _sha256_text(_canonical_json(event))
    conn.execute(
        """
        INSERT INTO audit_events
          (event_id, event_type, occurred_at, run_id, actor_type, actor_id,
           host, session_id, tool_version, payload_json, previous_hash, event_hash, hash_scheme)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            event["event_id"],
            event_type,
            event["occurred_at"],
            run_id,
            event["actor_type"],
            event["actor_id"],
            event["host"],
            event["session_id"],
            event["tool_version"],
            _canonical_json(event["payload"]),
            previous_hash,
            event_hash,
            event["hash_scheme"],
        ),
    )
    event["event_hash"] = event_hash
    return event


def _verify_event_chain(conn: sqlite3.Connection) -> tuple[bool, list[dict[str, Any]]]:
    previous_hash = "GENESIS"
    errors: list[dict[str, Any]] = []
    for row in conn.execute("SELECT * FROM audit_events ORDER BY seq"):
        payload = json.loads(row["payload_json"])
        event = {
            "event_id": row["event_id"],
            "event_type": row["event_type"],
            "occurred_at": row["occurred_at"],
            "run_id": row["run_id"],
            "actor_type": row["actor_type"],
            "actor_id": row["actor_id"],
            "payload": payload,
            "previous_hash": row["previous_hash"],
            "hash_scheme": row["hash_scheme"],
        }
        if row["hash_scheme"] == "sha256-json-sort-keys-v2-provenance":
            event.update({
                "host": row["host"],
                "session_id": row["session_id"],
                "tool_version": row["tool_version"],
            })
        expected = _sha256_text(_canonical_json(event))
        if row["previous_hash"] != previous_hash or row["event_hash"] != expected:
            errors.append({"seq": row["seq"], "event_id": row["event_id"], "reason": "chain_or_hash_mismatch"})
        previous_hash = row["event_hash"]
    return not errors, errors


def _canonical_source_url(value: str) -> str:
    parsed = urllib.parse.urlsplit(value.strip())
    if parsed.scheme.lower() == "file":
        local_path = Path(urllib.parse.unquote(parsed.path)).expanduser()
        if not local_path.is_absolute():
            raise ValueError(f"file source must use an absolute path: {value}")
        return local_path.resolve().as_uri()
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"source URL must be absolute HTTP(S) or file: {value}")
    host = parsed.hostname.lower() if parsed.hostname else ""
    port = parsed.port
    netloc = host
    if port and not ((parsed.scheme.lower() == "http" and port == 80) or (parsed.scheme.lower() == "https" and port == 443)):
        netloc = f"{host}:{port}"
    path = parsed.path or "/"
    # Gmail routes messages in the fragment. Ordinary page anchors are not identities.
    fragment = ""
    if host == "mail.google.com" and path.startswith("/mail/") and "/" in parsed.fragment:
        fragment = parsed.fragment
    return urllib.parse.urlunsplit((parsed.scheme.lower(), netloc, path, parsed.query, fragment))


def _entry_source_records(sources: list[Any], *, strict: bool = False, reindex: bool = False):
    """Validate and prepare source metadata without touching disk or SQLite."""
    for item in sources:
        source = {"url": item} if isinstance(item, str) else dict(item or {})
        url = source.get("url") or source.get("source_url")
        if not url:
            continue
        try:
            canonical_url = _canonical_source_url(str(url))
        except ValueError:
            if strict:
                raise
            continue
        captured_at = str(source.get("captured_at") or source.get("captured") or now_iso())
        content_hash = _validate_hash_ref(source.get("content_hash"), "content_hash")
        normalized_hash = _validate_hash_ref(source.get("normalized_hash"), "normalized_hash")
        if canonical_url.startswith("file:") and content_hash:
            local_path = Path(urllib.parse.unquote(urllib.parse.urlsplit(canonical_url).path))
            if local_path.is_file():
                actual_hash = "sha256:" + _file_sha256(local_path)
                if actual_hash != content_hash:
                    raise ValueError(f"content_hash does not match local file: {local_path}")
        published_at = source.get("published_at") or source.get("published")
        if captured_at == "0001-01-01T00:00:00Z":
            if not source.get("legacy_import") or not source.get("captured_at_unknown_reason"):
                raise ValueError("unknown captured_at requires legacy_import and captured_at_unknown_reason")
        else:
            # Old canonical notes stored only a day. Rebuilding search creates no new observation.
            legacy_day = reindex and "captured_at" not in source and re.fullmatch(r"\d{4}-\d{2}-\d{2}", captured_at)
            _validate_iso_date(captured_at, "captured_at", timezone_required=not legacy_day)
        if published_at:
            _validate_iso_date(published_at, "published_at")
        if source.get("modified_at") or source.get("modified"):
            _validate_iso_date(source.get("modified_at") or source.get("modified"), "modified_at")
        if not content_hash:
            source.setdefault("content_hash_unknown_reason", "not provided by entry source metadata")
        if not published_at:
            source.setdefault("published_at_unknown_reason", "not provided by entry source metadata")
        observation_status = str(
            source.get("status")
            or ("captured" if content_hash and (published_at or source.get("published_at_unknown_reason")) else "incomplete")
        )
        yield source, canonical_url, captured_at, content_hash, normalized_hash, published_at, observation_status


def _record_sources_for_entry(
    conn: sqlite3.Connection,
    *,
    sources: list[Any],
    run_id: str,
    entry_slug: str,
) -> list[str]:
    observation_ids: list[str] = []
    for source, canonical_url, captured_at, content_hash, normalized_hash, published_at, observation_status in _entry_source_records(sources):
        source_id = "src-" + _sha256_text(canonical_url)[:32]
        observation_key = _canonical_json({
            "source_id": source_id,
            "run_id": run_id,
            "entry_slug": entry_slug,
            "captured_at": captured_at,
            "content_hash": content_hash,
        })
        observation_id = "obs-" + _sha256_text(observation_key)[:32]
        prior = conn.execute(
            """SELECT observation_id, content_hash FROM source_observations
               WHERE source_id=?
               ORDER BY CASE WHEN captured_at='0001-01-01T00:00:00Z' THEN 0 ELSE 1 END DESC,
                        captured_at DESC LIMIT 1""",
            (source_id,),
        ).fetchone()
        conn.execute(
            """
            INSERT OR IGNORE INTO sources
              (source_id, canonical_url, domain, source_kind, name, first_seen_at, metadata_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                source_id,
                canonical_url,
                etld1(canonical_url) or str(source.get("domain") or "local-file"),
                str(source.get("kind") or source.get("type") or "web"),
                str(source.get("name") or source.get("title") or ""),
                captured_at,
                _canonical_json({k: v for k, v in source.items() if k not in {"url", "source_url"}}),
            ),
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO source_observations
              (observation_id, source_id, run_id, entry_slug, published_at,
               modified_at, captured_at, final_url, content_hash, normalized_hash,
               capture_method, extractor, extractor_version, locator, raw_ref,
               status, change_from_observation_id, metadata_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                observation_id,
                source_id,
                run_id,
                entry_slug,
                published_at,
                source.get("modified_at") or source.get("modified"),
                captured_at,
                source.get("final_url") or canonical_url,
                content_hash,
                normalized_hash,
                str(source.get("capture_method") or source.get("method") or "host-tool"),
                source.get("extractor") or source.get("parser"),
                source.get("extractor_version") or source.get("parser_version"),
                source.get("locator"),
                source.get("raw_ref"),
                observation_status,
                prior["observation_id"] if prior and prior["content_hash"] != content_hash else None,
                _canonical_json(source),
            ),
        )
        observation_ids.append(observation_id)
    return observation_ids


def _graph_entity(
    conn: sqlite3.Connection,
    *,
    kind: str,
    canonical_key: str,
    label: str = "",
    properties: dict[str, Any] | None = None,
) -> str:
    entity_id = "ent-" + _sha256_text(f"{kind}:{canonical_key}")[:32]
    conn.execute(
        """
        INSERT OR IGNORE INTO graph_entities
          (entity_id, kind, canonical_key, label, created_at, properties_json)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (entity_id, kind, canonical_key, label, now_iso(), _canonical_json(properties or {})),
    )
    return entity_id


def _graph_edge(
    conn: sqlite3.Connection,
    *,
    subject_id: str,
    predicate: str,
    object_id: str,
    run_id: str,
    evidence_observation_id: str | None = None,
    locator: str | None = None,
    status: str = "active",
    confidence: str | None = None,
) -> str:
    key = _canonical_json({
        "subject": subject_id,
        "predicate": predicate,
        "object": object_id,
        "run_id": run_id,
        "evidence": evidence_observation_id,
        "locator": locator,
    })
    edge_id = "edge-" + _sha256_text(key)[:32]
    conn.execute(
        """
        INSERT OR IGNORE INTO graph_edges
          (edge_id, subject_id, predicate, object_id, run_id, observed_at,
           evidence_observation_id, locator, status, confidence, metadata_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '{}')
        """,
        (edge_id, subject_id, predicate, object_id, run_id, now_iso(), evidence_observation_id, locator, status, confidence),
    )
    return edge_id


def _record_entry_graph(
    conn: sqlite3.Connection,
    *,
    slug: str,
    title: str,
    run_id: str,
    observation_ids: list[str],
) -> None:
    run_entity = _graph_entity(conn, kind="run", canonical_key=run_id, label=run_id)
    entry_entity = _graph_entity(conn, kind="entry", canonical_key=slug, label=title or slug)
    _graph_edge(conn, subject_id=entry_entity, predicate="wasGeneratedBy", object_id=run_entity, run_id=run_id)
    for observation_id in observation_ids:
        row = conn.execute(
            """
            SELECT o.source_id, o.locator, o.change_from_observation_id, s.canonical_url, s.name
            FROM source_observations o JOIN sources s ON s.source_id=o.source_id
            WHERE o.observation_id=?
            """,
            (observation_id,),
        ).fetchone()
        if not row:
            continue
        source_entity = _graph_entity(
            conn, kind="source", canonical_key=row["canonical_url"], label=row["name"] or row["canonical_url"]
        )
        observation_entity = _graph_entity(conn, kind="observation", canonical_key=observation_id, label=observation_id)
        _graph_edge(conn, subject_id=observation_entity, predicate="wasDerivedFrom", object_id=source_entity, run_id=run_id, evidence_observation_id=observation_id, locator=row["locator"])
        _graph_edge(conn, subject_id=entry_entity, predicate="hadPrimarySource", object_id=observation_entity, run_id=run_id, evidence_observation_id=observation_id, locator=row["locator"])
        _graph_edge(conn, subject_id=run_entity, predicate="used", object_id=observation_entity, run_id=run_id, evidence_observation_id=observation_id)
        if row["change_from_observation_id"]:
            prior_entity = _graph_entity(
                conn,
                kind="observation",
                canonical_key=row["change_from_observation_id"],
                label=row["change_from_observation_id"],
            )
            _graph_edge(
                conn,
                subject_id=observation_entity,
                predicate="wasRevisionOf",
                object_id=prior_entity,
                run_id=run_id,
                evidence_observation_id=observation_id,
                locator=row["locator"],
            )


def seed_domain_scores(refresh: bool = False) -> int:
    """Populate domain_scores from data/domain-scores-seed.json and iffy-domains.csv.

    Returns number of new/updated rows. Manual overrides (set_by='manual') are
    preserved even on refresh.
    """
    conn = db_connect()
    count = 0
    seed_json = DATA_DIR / "domain-scores-seed.json"
    if seed_json.exists():
        data = json.loads(seed_json.read_text())
        for dom, entry in data.items():
            row = conn.execute(
                "SELECT set_by FROM domain_scores WHERE domain = ?", (dom,)
            ).fetchone()
            if row and row["set_by"] == "manual" and not refresh:
                continue
            if row and row["set_by"] == "manual" and refresh:
                continue  # never clobber manual
            conn.execute(
                "INSERT OR REPLACE INTO domain_scores(domain, tier, reason, set_by, set_date) "
                "VALUES (?, ?, ?, ?, ?)",
                (dom, entry["tier"], entry.get("reason", ""), "seed", today_iso()),
            )
            count += 1
    iffy_csv = DATA_DIR / "iffy-domains.csv"
    if iffy_csv.exists():
        with iffy_csv.open() as f:
            reader = csv.DictReader(f)
            for row in reader:
                dom = (row.get("domain") or "").strip().lower()
                if not dom:
                    continue
                existing = conn.execute(
                    "SELECT set_by FROM domain_scores WHERE domain = ?", (dom,)
                ).fetchone()
                if existing and existing["set_by"] in ("manual", "llm"):
                    continue
                conn.execute(
                    "INSERT OR REPLACE INTO domain_scores(domain, tier, reason, set_by, set_date) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (dom, "T4", f"iffy index: {row.get('reason', 'low credibility')}", "seed", today_iso()),
                )
                count += 1
    conn.commit()
    conn.close()
    return count


# ---------- init ----------

def cmd_init(args: argparse.Namespace) -> int:
    ensure_layout()
    ensure_db()
    added = seed_domain_scores(refresh=args.refresh_seeds)
    print(f"Initialized research content at {CONTENT_DIR}")
    print(f"Index root: {INDEX_DIR}")
    print(f"DB: {DB_PATH}")
    print(f"Seeded/refreshed {added} domain scores")
    return 0


# ---------- save ----------

def _slug_to_path(slug: str) -> Path:
    if (not isinstance(slug, str) or not slug or slug != slug.strip()
            or slug.startswith('.') or any(c in slug for c in '/\\')
            or any(ord(c) < 32 or ord(c) == 127 for c in slug)):
        raise ValueError("slug must be a nonempty filename without path separators or control characters")
    path = content_path("topics", top_level_topic(slug), f"{slug}.md")
    if not path.resolve().is_relative_to(CONTENT_DIR.resolve() / 'topics'):
        raise ValueError("slug destination escapes the research topics directory")
    return path


def _resolve_collision(slug: str, fm: dict) -> str:
    """If an entry with this slug exists with a different created date, bump -v2."""
    if not DB_PATH.exists():
        return slug
    conn = db_connect()
    existing = conn.execute(
        "SELECT created FROM entries WHERE slug = ?", (slug,)
    ).fetchone()
    conn.close()
    if not existing:
        return slug
    if existing["created"] == fm.get("created"):
        return slug  # same entry, update
    # Collision: find next -vN
    base = re.sub(r"-v\d+$", "", slug)
    n = 2
    while True:
        candidate = f"{base}-v{n}"
        conn = db_connect()
        row = conn.execute(
            "SELECT 1 FROM entries WHERE slug = ?", (candidate,)
        ).fetchone()
        conn.close()
        if not row:
            return candidate
        n += 1


def _summary_from_tldr(tldr: str, limit: int = 120) -> str:
    """Extract a single-line summary from a TL;DR section. First sentence or `limit` chars."""
    if not tldr:
        return ""
    text = " ".join(tldr.strip().split())
    # First sentence
    m = re.search(r"^(.+?[.!?])(?:\s|$)", text)
    if m:
        sent = m.group(1).strip()
        if len(sent) <= limit:
            return sent
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "\u2026"


def _managed_projects_dir() -> Path:
    """Return the content-root projects dir for plugin-managed symlinks."""
    return content_path("projects")


def _linked_projects_registry_path() -> Path:
    """Return the index-root linked-project registry path."""
    return index_path(".linked-projects.json")


def _read_linked_projects_registry() -> dict:
    """Load the linked-projects registry as a dict. Returns {} if absent or malformed."""
    p = _linked_projects_registry_path()
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def _write_linked_projects_registry(registry: dict) -> None:
    """Write the registry deterministically (sorted keys, stable output)."""
    p = _linked_projects_registry_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(registry, indent=2, sort_keys=True) + "\n")


_V030_ARTIFACT_NOTE_SHOWN: set[str] = set()


def _note_v030_artifacts(project_path: Path) -> None:
    """Print a one-time informational note if v0.3.0 artifacts are present in a project.

    v0.3.1 does not maintain these, but also does not delete them.
    """
    name = project_path.name
    if name in _V030_ARTIFACT_NOTE_SHOWN:
        return
    artifacts = []
    legacy_research_dir = project_path / "research"
    legacy_live = legacy_research_dir / ".live"
    legacy_index = project_path / "RossLabs-Research.md"
    if legacy_live.exists() and legacy_live.is_dir():
        artifacts.append(f"{legacy_live} (v0.3.0 live symlinks)")
    if legacy_research_dir.exists() and legacy_research_dir.is_dir():
        # Only flag if it looks plugin-authored (has topic subdirs matching slug tops)
        has_topic_child = any(
            (legacy_research_dir / c.name).is_dir() and c.name != ".live"
            for c in legacy_research_dir.iterdir()
        ) if legacy_research_dir.exists() else False
        if has_topic_child:
            artifacts.append(f"{legacy_research_dir} (v0.3.0 file copies)")
    if legacy_index.exists():
        artifacts.append(f"{legacy_index} (v0.3.0 project index)")
    if artifacts:
        print(
            f"Note: {name}/ contains v0.3.0 artifacts that v0.3.1 no longer maintains:",
            file=sys.stderr,
        )
        for a in artifacts:
            print(f"  - {a}", file=sys.stderr)
        print(
            "  These are preserved as-is. Remove manually if unwanted.",
            file=sys.stderr,
        )
    _V030_ARTIFACT_NOTE_SHOWN.add(name)


def _managed_symlink_path(project_name: str, canonical: Path) -> Path:
    """Return <content-root>/projects/<project_name>/<slug>.md — the central symlink target."""
    return _managed_projects_dir() / project_name / canonical.name


def _write_managed_symlink(project_name: str, canonical: Path) -> Path:
    """Create or refresh a symlink at <content-root>/projects/<name>/<slug>.md -> canonical.

    Idempotent. Returns the symlink path.
    """
    link = _managed_symlink_path(project_name, canonical)
    link.parent.mkdir(parents=True, exist_ok=True)
    if link.exists() or link.is_symlink():
        try:
            link.unlink()
        except OSError:
            pass
    try:
        link.symlink_to(canonical)
    except OSError as e:
        print(f"WARN: could not create symlink {link}: {e}", file=sys.stderr)
    return link


def _extract_title_and_summary(path: Path) -> tuple[str, str]:
    """Extract (title, 1-line-summary) from a markdown file deterministically.

    Title: first '# H1' line text. Fallback to filename stem if no H1.
    Summary: first non-empty, non-heading paragraph, first sentence, truncated ~120 chars.
    Zero LLM calls. Frontmatter (if present) is skipped.
    """
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return path.stem, ""

    # Strip YAML frontmatter if present
    body = text
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end != -1:
            body = text[end + 5 :]
        else:
            end = text.find("\n---", 4)
            if end != -1:
                body = text[end + 4 :]

    lines = body.splitlines()
    title: str | None = None
    for ln in lines:
        stripped = ln.strip()
        if stripped.startswith("# ") and not stripped.startswith("## "):
            title = stripped[2:].strip()
            break
    if not title:
        title = path.stem.replace("-", " ").replace("_", " ").strip() or path.name

    # First paragraph: collect consecutive non-empty, non-heading lines after any H1
    summary_lines: list[str] = []
    in_paragraph = False
    seen_h1 = False
    hr_pat = re.compile(r"^([-*_])\1{2,}$")
    for ln in lines:
        stripped = ln.strip()
        is_heading = stripped.startswith("#")
        is_hr = bool(hr_pat.match(stripped))
        if is_heading or is_hr:
            if not seen_h1 and stripped.startswith("# "):
                seen_h1 = True
                continue
            if in_paragraph:
                break
            # Skip subsequent headings / horizontal rules until content starts
            continue
        if not stripped:
            if in_paragraph:
                break
            continue
        # Skip list markers, block quotes, table rows, code fences
        if stripped.startswith(("```", "|", "- ", "* ", "> ")) and not summary_lines:
            continue
        summary_lines.append(stripped)
        in_paragraph = True

    summary = " ".join(summary_lines)
    # First sentence, naive: cut at first ". " followed by capital or end
    m = re.search(r"([^.!?]+[.!?])(?:\s|$)", summary)
    if m:
        summary = m.group(1).strip()
    summary = re.sub(r"\s+", " ", summary).strip()
    # Strip simple markdown emphasis
    summary = re.sub(r"\*\*([^*]+)\*\*", r"\1", summary)
    summary = re.sub(r"\*([^*]+)\*", r"\1", summary)
    summary = re.sub(r"`([^`]+)`", r"\1", summary)
    if len(summary) > 120:
        summary = summary[:117].rstrip() + "..."
    return title, summary


def _scan_linked_project_files(source_dir: Path) -> list[dict]:
    """Walk source_dir recursively for *.md files. Return [{name,title,summary,mtime,size}]."""
    files: list[dict] = []
    for md in sorted(source_dir.rglob("*.md")):
        if not md.is_file():
            continue
        try:
            stat = md.stat()
        except OSError:
            continue
        title, summary = _extract_title_and_summary(md)
        files.append({
            "name": md.name,
            "relpath": str(md.relative_to(source_dir)),
            "title": title,
            "summary": summary,
            "mtime": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
            "size": stat.st_size,
            "abspath": str(md),
        })
    return files


def _linked_file_body(path: Path) -> str:
    """Return markdown body text for linked-file search without requiring plugin frontmatter."""
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return ""
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end != -1:
            return text[end + 5 :]
    return text


def _index_linked_project_files(project_name: str, files: list[dict]) -> int:
    """Upsert linked external files into their own FTS-backed table."""
    ensure_db()
    conn = db_connect()
    desired_paths = {f["abspath"] for f in files}
    indexed = 0
    with conn:
        if desired_paths:
            placeholders = ",".join("?" for _ in desired_paths)
            conn.execute(
                f"DELETE FROM linked_files WHERE project = ? AND source_path NOT IN ({placeholders})",  # nosec: parameterized IN-clause, values bound as params
                [project_name, *sorted(desired_paths)],
            )
        else:
            conn.execute("DELETE FROM linked_files WHERE project = ?", (project_name,))
        for f in files:
            body = _linked_file_body(Path(f["abspath"]))
            conn.execute(
                """
                INSERT INTO linked_files
                  (project, source_path, relpath, name, title, summary, mtime, size, body)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_path) DO UPDATE SET
                  project=excluded.project,
                  relpath=excluded.relpath,
                  name=excluded.name,
                  title=excluded.title,
                  summary=excluded.summary,
                  mtime=excluded.mtime,
                  size=excluded.size,
                  body=excluded.body
                """,
                (
                    project_name,
                    f["abspath"],
                    f["relpath"],
                    f["name"],
                    f["title"],
                    f["summary"],
                    f["mtime"],
                    f["size"],
                    body,
                ),
            )
            indexed += 1
    conn.close()
    return indexed


def _refresh_linked_project_symlinks(project_name: str, files: list[dict]) -> list[Path]:
    """Refresh <content-root>/projects/<name>/ symlinks for a linked external project.

    Keeps one symlink per unique filename (collisions within one project resolve to last-seen).
    Wipes stale links that no longer appear in `files`. Returns list of link paths created.
    """
    link_dir = _managed_projects_dir() / project_name
    link_dir.mkdir(parents=True, exist_ok=True)
    desired: dict[str, str] = {}  # name -> abspath
    for f in files:
        desired[f["name"]] = f["abspath"]
    # Remove any existing symlinks not in desired
    existing = {c.name for c in link_dir.iterdir()} if link_dir.exists() else set()
    for stale_name in existing - set(desired.keys()):
        stale = link_dir / stale_name
        if stale.is_symlink() or stale.is_file():
            try:
                stale.unlink()
            except OSError:
                pass
    # Create / refresh
    out: list[Path] = []
    for name, target in desired.items():
        link = link_dir / name
        if link.is_symlink() or link.exists():
            try:
                link.unlink()
            except OSError:
                pass
        try:
            link.symlink_to(target)
            out.append(link)
        except OSError as e:
            print(f"WARN: could not symlink {link} -> {target}: {e}", file=sys.stderr)
    return out


def save_provenance_warnings(sources: list[Any]) -> list[str]:
    """Name sources that will register as `incomplete` observations.

    A source observation is claim-eligible only with a validated content hash and
    either a locator or an explicit reason one is unavailable. Sources missing
    either field still save; they simply never pass the merge gate as evidence.
    Returns warning lines; an empty list means every source carries intake provenance.
    """
    incomplete: list[str] = []
    for item in sources or []:
        source = {"url": item} if isinstance(item, str) else dict(item or {})
        url = source.get("url") or source.get("source_url")
        if not url:
            continue
        missing = []
        if not source.get("content_hash") and not source.get("content_hash_unknown_reason"):
            missing.append("content_hash")
        if not source.get("locator") and not source.get("locator_unknown_reason"):
            missing.append("locator")
        if missing:
            incomplete.append(f"{url} (missing {', '.join(missing)})")
    if not incomplete:
        return []
    lines = [
        f"WARNING: {len(incomplete)} of {len(sources)} sources lack intake provenance.",
        "  These register as `incomplete` observations and will NOT pass the merge gate",
        "  as claim-eligible evidence. Capture the excerpt and register via",
        "  scripts/register_source.py so each source carries a content hash and locator.",
    ]
    lines += [f"    - {u}" for u in incomplete[:5]]
    if len(incomplete) > 5:
        lines.append(f"    ... and {len(incomplete) - 5} more")
    return lines


def save_topic_scatter_warnings(slug: str, fm: dict[str, Any], content_root: Path | None = None) -> list[str]:
    """Warn when a slug prefix creates a new top-level topic or duplicates an existing one.

    `top_level_topic()` derives the directory purely from the author-chosen slug
    prefix, with no lookup against what already exists, so independent authors
    scatter one subject across several top-levels. Returns warning lines only.
    """
    root = (content_root or content_path("topics"))
    if root.name != "topics":
        root = root / "topics"
    top = top_level_topic(slug)
    if not root.is_dir():
        return []
    existing = sorted(p.name for p in root.iterdir() if p.is_dir())
    lines: list[str] = []

    stop = {"the", "and", "for", "with", "from", "into", "a", "an", "of", "to", "in", "on",
            "guide", "notes", "2024", "2025", "2026"}

    def tokens(text: str) -> set[str]:
        raw = (t for t in re.split(r"[^a-z0-9]+", str(text).lower()) if len(t) > 2 and t not in stop)
        # Crude singularization so `flowchart` and `flowcharts` compare equal.
        return {t[:-1] if len(t) > 4 and t.endswith("s") else t for t in raw}

    def stem_tokens(value: str) -> set[str]:
        """Identity tokens: the slug remainder, excluding the top-level prefix."""
        return tokens(value.split(".", 1)[-1])

    # Creating a new top-level is worth flagging on its own, independent of how
    # much vocabulary the entry carries.
    if top not in existing:
        lines.append(f"WARNING: '{top}' is a new top-level topic; {len(existing)} already exist.")
        lines.append("  A slug prefix creates a directory with no lookup, which is how one subject")
        lines.append("  scatters across several top-levels. Reuse an established topic when one fits.")

    # Compare identity to identity: this slug's stem against other slugs' stems.
    # Matching the whole entry vocabulary (slug + title + tags) against a bare stem
    # penalises richly-described entries, which are the MORE identifiable ones.
    own = stem_tokens(slug)
    if not own:
        # A slug too bare to identify anything falls back to the title.
        own = tokens(fm.get("title", ""))
    if not own:
        return lines

    # Thresholds measured against the live library (238 entries), not guessed, and
    # validated against the real duplication this guard exists to catch:
    #   whole-vocabulary vs stem, overlap>=2          -> 81% firing (noise)
    #   whole-vocabulary vs stem, overlap>=3 ratio .34 ->  3% firing but MISSES the real case
    #   stem vs stem,             overlap>=2 coef .60 -> 14% firing and CATCHES it
    MIN_OVERLAP = 2
    MIN_COEFFICIENT = 0.60
    matches: list[tuple[int, str, str]] = []
    for other_top in existing:
        if other_top == top:
            continue
        for entry in sorted((root / other_top).glob("*.md")):
            other = stem_tokens(entry.stem)
            if not other:
                continue
            overlap = len(own & other)
            # Overlap coefficient: normalise by the smaller set so a short slug and a
            # long one still compare fairly.
            if overlap >= MIN_OVERLAP and overlap / min(len(own), len(other)) >= MIN_COEFFICIENT:
                matches.append((overlap, other_top, entry.stem))
    matches.sort(reverse=True)

    if matches:
        if not lines:
            lines.append(f"WARNING: entries in other top-level topics overlap this one.")
        lines.append("  Closest existing entries:")
        for overlap, other_top, stem in matches[:5]:
            lines.append(f"    - topics/{other_top}/{stem}.md  ({overlap} shared terms)")
    return lines


def _entry_row(fm: dict, body: str, entry_path: Path, *, reindex: bool = False) -> tuple:
    """Validate frontmatter and build the SQLite row before writes."""
    _slug_to_path(fm["slug"])
    if type(fm.get("corroboration", 0)) is not int:
        raise ValueError("corroboration must be an integer")
    for key in ("topics", "projects", "tags", "sources", "related", "inbound"):
        if not isinstance(fm.get(key, []), list):
            raise ValueError(f"{key} must be a list")
    for key in ("topics", "projects", "tags", "related", "inbound"):
        if any(not isinstance(value, str) for value in fm.get(key, [])):
            raise ValueError(f"{key} must contain strings")
    for key in ("title", "status", "workflow", "topic_velocity", "confidence", "created", "reviewed"):
        if key in fm and not isinstance(fm[key], str):
            raise ValueError(f"{key} must be a string")
    for key in ("created", "reviewed"):
        _validate_iso_date(fm.get(key), key)
    if not isinstance(fm.get("verification") or {}, dict):
        raise ValueError("verification must be an object")
    list(_entry_source_records(fm.get("sources", []), strict=True, reindex=reindex))
    sections = split_sections(body)
    verification = fm.get("verification") or {}
    return (
        fm["slug"],
        str(entry_path.resolve()),
        fm.get("title", ""),
        json.dumps(fm.get("topics", [])),
        json.dumps(fm.get("projects", [])),
        json.dumps(fm.get("tags", [])),
        json.dumps(fm.get("sources", [])),
        fm.get("status", "evergreen"),
        fm.get("workflow", "general"),
        fm.get("created", today_iso()),
        fm.get("reviewed", today_iso()),
        fm.get("topic_velocity", "medium"),
        fm.get("confidence", "inferred"),
        fm.get("corroboration", 0),
        sections["tldr"],
        sections["notes"],
        sections["raw"],
        json.dumps(verification),
        json.dumps(fm.get("inbound", [])),
    )


def _atomic_write_text(path: Path, text: str) -> None:
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("x") as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        if path.is_file():
            temporary.chmod(stat.S_IMODE(path.stat().st_mode))
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _mail_sources(entry: dict) -> set[str]:
    """Compare message identities without revalidating a legacy note's timestamps."""
    urls = set()
    for source in entry.get("sources") or []:
        if isinstance(source, dict):
            source = source.get("url") or source.get("source_url")
        if isinstance(source, str) and urllib.parse.urlsplit(source).hostname == "mail.google.com":
            urls.add(_canonical_source_url(source))
    return urls


def _complete_run(conn: sqlite3.Connection, run_id: str, actor: dict[str, str], slug: str) -> None:
    completed_at = now_iso()
    changed = conn.execute(
        "UPDATE research_runs SET status='completed', completed_at=? WHERE run_id=? AND status!='completed'",
        (completed_at, run_id),
    )
    if changed.rowcount:
        _append_event(conn, event_type="run.completed", run_id=run_id,
                      actor_type=actor["actor_type"], actor_id=actor["actor_id"],
                      payload={"completed_at": completed_at, "final_entry_slug": slug},
                      actor_snapshot=actor)


def cmd_save(args: argparse.Namespace) -> int:
    src_path = Path(args.file).resolve()
    if not src_path.exists():
        print(f"ERROR: file not found: {src_path}", file=sys.stderr)
        return 2
    text = src_path.read_text()
    fm, body = parse_frontmatter(text)
    if not isinstance(fm, dict):
        print("ERROR: frontmatter must be an object", file=sys.stderr)
        return 2
    if not fm.get("slug"):
        print("ERROR: entry missing slug in frontmatter", file=sys.stderr)
        return 2

    try:
        _slug_to_path(fm["slug"])
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"ERROR: invalid slug: {exc}", file=sys.stderr)
        return 2

    # Required defaults, coercing explicit-null (None) to empty-list/defaults
    fm.setdefault("created", today_iso())
    fm["reviewed"] = today_iso()
    fm.setdefault("status", "evergreen")
    fm.setdefault("workflow", "general")
    fm.setdefault("confidence", "inferred")
    fm.setdefault("corroboration", 0)
    actor = _actor_from_args(args)
    run_id = str(getattr(args, "run_id", None) or os.environ.get("RESEARCH_RUN_ID") or _new_id("run"))
    if getattr(args, "batch", False) and (fm.get("research_run_id") or fm.get("provenance")):
        # Attribution from an imported document is evidence, never authority for this run.
        fm.setdefault("origin_provenance", {"research_run_id": fm.get("research_run_id"),
                                            "provenance": fm.get("provenance")})
    fm["research_run_id"] = run_id
    fm["provenance"] = {
        "actor_type": actor["actor_type"],
        "actor_id": actor["actor_id"],
        "host": actor["host"],
        "session_id": actor["session_id"],
        "tool_version": actor["tool_version"],
    }
    for list_key, default in [
        ("topics", [top_level_topic(fm["slug"])]),
        ("projects", []),
        ("tags", []),
        ("sources", []),
        ("related", []),
        ("inbound", []),
    ]:
        if fm.get(list_key) is None:
            fm[list_key] = default

    try:
        row = _entry_row(fm, body, _slug_to_path(fm["slug"]))
    except (TypeError, ValueError) as exc:
        print(f"ERROR: invalid frontmatter: {exc}", file=sys.stderr)
        return 2

    # A same-day import with a reused subject must not replace a different message.
    if getattr(args, "batch", False):
        target = _slug_to_path(fm["slug"])
        if target.is_file():
            prior, _ = parse_frontmatter(target.read_text())
            old, new = _mail_sources(prior), _mail_sources(fm)
            if old != new and (prior.get("workflow") != "synthesis" or fm.get("workflow") != "synthesis"):
                print(f"ERROR: different mail source for {fm['slug']}, choose a distinct slug", file=sys.stderr)
                return 2

    # Collision resolution
    original_slug = fm["slug"]
    fm["slug"] = _resolve_collision(original_slug, fm)
    if fm["slug"] != original_slug:
        print(f"Slug collision: {original_slug} -> {fm['slug']}")

    # Non-blocking save-time guards. Both warn only; neither changes the exit code.
    for line in save_provenance_warnings(fm.get("sources", [])):
        print(line, file=sys.stderr)
    for line in save_topic_scatter_warnings(fm["slug"], fm):
        print(line, file=sys.stderr)

    # Determine canonical path
    try:
        canonical = _slug_to_path(fm["slug"])
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"ERROR: invalid slug: {exc}", file=sys.stderr)
        return 2
    # Collision resolution can change only the slug and canonical path.
    if fm["slug"] != original_slug:
        row = (fm["slug"], str(canonical.resolve()), *row[2:])
    fm.pop("tldr_preview", None)
    new_text = dump_frontmatter(fm, body)

    ensure_layout()
    ensure_db()
    canonical.parent.mkdir(parents=True, exist_ok=True)
    conn = db_connect()
    with conn:
        _ensure_run(
            conn,
            run_id,
            actor,
            objective=str(fm.get("research_question") or fm.get("title") or fm["slug"]),
            outcome=str(fm.get("decision_use") or "persisted research entry"),
        )
        conn.execute(
            """
            INSERT INTO entries
          (slug, path, title, topics, projects, tags, sources, status, workflow,
           created, reviewed, topic_velocity, confidence, corroboration,
           tldr, notes, raw, verification, inbound)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(slug) DO UPDATE SET
          path=excluded.path,
          title=excluded.title,
          topics=excluded.topics,
          projects=excluded.projects,
          tags=excluded.tags,
          sources=excluded.sources,
          status=excluded.status,
          workflow=excluded.workflow,
          created=excluded.created,
          reviewed=excluded.reviewed,
          topic_velocity=excluded.topic_velocity,
          confidence=excluded.confidence,
          corroboration=excluded.corroboration,
          tldr=excluded.tldr,
          notes=excluded.notes,
          raw=excluded.raw,
          verification=excluded.verification,
          inbound=excluded.inbound
            """,
            row,
        )
        observation_ids = _record_sources_for_entry(
            conn,
            sources=fm.get("sources", []),
            run_id=run_id,
            entry_slug=fm["slug"],
        )
        _record_entry_graph(
            conn,
            slug=fm["slug"],
            title=str(fm.get("title") or fm["slug"]),
            run_id=run_id,
            observation_ids=observation_ids,
        )
        _append_event(
            conn,
            event_type="entry.saved",
            run_id=run_id,
            actor_type=actor["actor_type"],
            actor_id=actor["actor_id"],
            payload={
                "slug": fm["slug"],
                "canonical_path": str(canonical),
                "canonical_sha256": hashlib.sha256(new_text.encode()).hexdigest(),
                "source_observation_ids": observation_ids,
                "projects": fm.get("projects", []),
                "topics": fm.get("topics", []),
            },
            actor_snapshot=actor,
        )
        if not getattr(args, "batch", False):
            _complete_run(conn, run_id, actor, fm["slug"])
        _atomic_write_text(canonical, new_text)
    conn.close()

    # v0.3.1: plugin-managed projects get ONE symlink at <content-root>/projects/<name>/<slug>.md.
    # No file copies. No writes into the project directory (unless --with-project-index).
    project_outputs: list[tuple[str, Path]] = []  # (project_name, managed_symlink_path)
    with_project_index = bool(getattr(args, "with_project_index", False))
    if not args.skip_symlink:
        for proj in fm.get("projects", []):
            managed_link = _write_managed_symlink(proj, canonical)
            project_outputs.append((proj, managed_link))
            # Opt-in: also regenerate <project>/RossLabs-Research.md
            if with_project_index:
                proj_dir = GIT_FOLDER / proj
                if proj_dir.exists() and proj_dir.is_dir():
                    _note_v030_artifacts(proj_dir)
                    _rebuild_project_research_md(proj_dir)

    # Rebuild indexes (canonical + portfolio) unless explicitly skipped
    skip_index = bool(args.skip_index or getattr(args, "no_index", False))
    if not skip_index:
        _rebuild_indexes()
        _rebuild_portfolio()

    if src_path != canonical.resolve() and args.move_source:
        src_path.unlink()

    args.saved_path = canonical
    print(f"Saved: {fm['slug']}")
    print(f"  Canonical: {canonical}")
    for proj, managed_link in project_outputs:
        print(f"  Project:  {proj}")
        print(f"    Symlink: {managed_link}")
        if with_project_index:
            print(f"    Index:   {GIT_FOLDER / proj / 'RossLabs-Research.md'}")
    if not skip_index:
        print(f"  Portfolio: {content_path('PORTFOLIO.md')}")
    print(f"  Corroboration: {fm.get('corroboration', 0)}  Confidence: {fm.get('confidence')}")
    print(f"  Run: {run_id}")
    return 0


# ---------- search ----------

def _quote_fts_token(token: str) -> str:
    return '"' + token.replace('"', '""') + '"'


def _plain_fts_query(query: str, *, any_term: bool = False) -> str:
    """Convert normal user text into a safe FTS5 query (all terms by default).

    FTS5 treats punctuation such as hyphen as syntax in raw queries. Quoting each
    token keeps everyday searches like `research-plugin` from becoming parser
    errors while still allowing quoted phrases from the user's input.
    """
    tokens: list[str] = []
    for match in re.finditer(r'"([^"]+)"|(\S+)', query):
        token = (match.group(1) or match.group(2) or "").strip()
        token = token.strip(" \t\r\n,;:!?()[]{}<>")
        if token:
            tokens.append(_quote_fts_token(token))
    return (" OR " if any_term else " ").join(tokens)


def _recall_core(query: str) -> str:
    """Remove conversational framing only. Keep names, negation and quoted constraints."""
    query = query.strip()
    core = re.sub(
        r"^(?:(?:please|can you|could you)\s+)?"
        r"(?:what (?:did we (?:find|learn|say) about|about|do we know about)|"
        r"which (?:entries|notes|sources) mention|show me|find|look up|search for)"
        r"\s+(?:the\s+)?", "", query, flags=re.I)
    return core


def _recall_query(query: str) -> str:
    return _plain_fts_query(_recall_core(query))


def _passage_columns(table: str, fields: tuple[str, ...]) -> str:
    """Request bounded excerpts instead of repeating matching titles and filenames."""
    # Both FTS schemas place the content columns last, ending at position four.
    parts = [f"snippet({table}, -1, char(1), char(2), ' … ', 48) AS best_hit"]
    for column, name in enumerate(fields, 5 - len(fields)):
        parts.append(f"snippet({table}, {column}, char(1), char(2), ' … ', 48) AS excerpt_{name}")
    return ", ".join(parts)


def _show_passage(row: dict) -> None:
    """Use the FTS winner when it is a passage, otherwise prefer a matching layer."""
    excerpts = [(key[8:], row.pop(key) or "") for key in list(row) if key.startswith("excerpt_")]

    # Let FTS5 count query phrases using the index tokenizer (including stemming).
    best = row.pop("best_hit")
    section, text = max((item for item in excerpts if item[1].strip()),
                        key=lambda item: (item[1] == best, "\x01" in item[1]),
                        default=(None, ""))
    row["section"] = section
    row["passage_match"] = "\x01" in text
    row["snippet"] = text.replace("\x01", "[").replace("\x02", "]")


def _entry_filters(args):
    where_clauses = []
    params = []
    for column, value in (("tags", args.tag), ("topics", args.topic), ("projects", args.project)):
        if value:
            where_clauses.append(f"EXISTS (SELECT 1 FROM json_each(entries.{column}) WHERE value = ?)")
            params.append(value)
    if getattr(args, "workflow", None):
        where_clauses.append("entries.workflow = ?")
        params.append(args.workflow)
    if args.status:
        where_clauses.append("entries.status = ?")
        params.append(args.status)

    return where_clauses, params


def _search_entries(conn: sqlite3.Connection, args: argparse.Namespace, fts_query: str) -> list[dict]:
    where_clauses, params = _entry_filters(args)
    where_clauses.append("entries_fts MATCH ?")
    params.append(fts_query)
    sql = f"""
        SELECT 'entry' AS kind,
               entries.slug, entries.id AS _id,
               entries.title,
               entries.path,
               entries.reviewed,
               entries.workflow,
               entries.status,
               entries.confidence,
               entries.corroboration,
               entries.projects,
               NULL AS relpath,
               bm25(entries_fts, 8.0, 6.0, 4.0, 2.0, 1.0) AS score,
               {_passage_columns("entries_fts", ("tldr", "notes", "raw"))}
        FROM entries_fts
        JOIN entries ON entries.id = entries_fts.rowid
        WHERE {' AND '.join(where_clauses)}
        ORDER BY score, 2
        LIMIT ?
    """
    params.append(args.n)
    rows = [dict(r) for r in conn.execute(sql, params)]
    for row in rows:
        projects = row["projects"] = json.loads(row["projects"] or "[]")
        row["project"] = args.project or (projects[0] if len(projects) == 1 else None)
    return rows


def _search_linked_files(conn: sqlite3.Connection, args: argparse.Namespace, fts_query: str) -> list[dict]:
    if args.entries_only or args.tag or args.topic or args.status or getattr(args, "workflow", None):
        return []
    where_clauses = ["linked_files_fts MATCH ?"]
    params: list[Any] = [fts_query]
    if args.project:
        where_clauses.append("linked_files.project = ?")
        params.append(args.project)

    sql = f"""
        SELECT 'linked' AS kind,
               linked_files.project || '/' || linked_files.relpath AS slug, linked_files.id AS _id,
               linked_files.title,
               linked_files.source_path AS path,
               linked_files.mtime AS reviewed,
               'linked' AS confidence,
               0 AS corroboration,
               linked_files.project AS project,
               linked_files.relpath AS relpath,
               bm25(linked_files_fts, 2.0, 3.0, 6.0, 4.0, 1.0) AS score,
               {_passage_columns("linked_files_fts", ("summary", "body"))}
        FROM linked_files_fts
        JOIN linked_files ON linked_files.id = linked_files_fts.rowid
        WHERE {' AND '.join(where_clauses)}
        ORDER BY score, 2
        LIMIT ?
    """
    params.append(args.n)
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def _semantic_rows(conn, args, lexical):
    from scripts import semantic_search as sem
    docs = sem.documents(conn)
    if not docs:
        return []
    filters, params = _entry_filters(args)
    allowed = None
    if filters:
        allowed = {r[0] for r in conn.execute("SELECT id FROM entries WHERE " +
                                              " AND ".join(filters), params)}
    links = None
    if args.entries_only or args.tag or args.topic or args.status or args.workflow:
        links = set()
    elif args.project:
        links = {r[0] for r in conn.execute("SELECT id FROM linked_files WHERE project=?", (args.project,))}
    try:
        encoder = sem.Encoder()
    except Exception as exc:
        # Native MLX and tokenizer loaders also raise backend-specific exceptions.
        raise RuntimeError(f"cannot load local mxbai model ({exc})") from exc
    matrix = sem.vectors(encoder, docs, INDEX_DIR / 'semantic.npz')
    from scripts import search_intent
    context = getattr(args, "context", None)
    query = args.query if not context else f"{args.query} (prior context: {context})"
    scores = matrix @ encoder.queries([query])[0]
    exact = {(r["kind"], r["_id"]): r for r in lexical}
    for i, doc in enumerate(docs):
        scope = allowed if doc[0] == 'entry' else links
        if scope is not None and doc[1] not in scope:
            scores[i] = -1
    results = []
    if context or args.timeline or len(args.query.split()) >= 10:
        ranked = search_intent.rank(docs, scores, exact, args.n, args.query, context, args.timeline)
    else:
        ranked = sem.rank(docs, scores, exact, args.n, _recall_core(args.query))
        if not ranked and not lexical:
            ranked = search_intent.rank(docs, scores, exact, args.n, args.query)
    if getattr(args, "evidence", False) and not args.timeline:
        from scripts.evidence_router import rank_notes
        ranked = rank_notes(docs, scores, exact, query, args.n, ranked)
    for similarity, key in ranked:
        kind, identifier = key
        if key in exact:
            row = exact[key]
        elif kind == 'entry':
            row = dict(conn.execute("""
                SELECT slug,title,path,reviewed,workflow,status,confidence,corroboration,projects,
                       NULL AS relpath, CASE WHEN nullif(tldr,'') IS NOT NULL THEN 'tldr'
                       WHEN nullif(notes,'') IS NOT NULL THEN 'notes' ELSE 'raw' END AS section,
                       substr(coalesce(nullif(tldr,''),nullif(notes,''),raw),1,768) AS snippet
                FROM entries WHERE id=?""", (identifier,)).fetchone())
            projects = row["projects"] = json.loads(row["projects"] or "[]")
            row["project"] = args.project or (projects[0] if len(projects) == 1 else None)
        else:
            row = dict(conn.execute("""
                SELECT project || '/' || relpath AS slug, title,source_path AS path,mtime AS reviewed,
                       project,relpath,'linked' AS confidence,0 AS corroboration,
                       CASE WHEN nullif(summary,'') IS NOT NULL THEN 'summary' ELSE 'body' END AS section,
                       substr(coalesce(nullif(summary,''),body),1,768) AS snippet
                FROM linked_files WHERE id=?""", (identifier,)).fetchone())
        if key not in exact:
            text = row["snippet"] or ""
            row.update(kind=kind, passage_match=False, score=None,
                       snippet=text if len(text) < 300 else text[:299].rsplit(' ',1)[0] + ' …')
        row.update(similarity=round(similarity, 4), match="hybrid" if key in exact else "semantic")
        results.append(row)
    return results


def cmd_search(args: argparse.Namespace) -> int:
    semantic = getattr(args, 'semantic', False)
    root = getattr(args, "repos_root", None)
    routed = getattr(args, "evidence", False)
    if not routed and (getattr(args, "runtime_file", None) or getattr(args, "history_file", None)):
        print("Explicit history and runtime files require --evidence", file=sys.stderr)
        return 2
    if routed:
        from scripts import evidence_router
        if args.n < 1 or not args.query.strip():
            print("Provide a question and a positive result limit", file=sys.stderr)
            return 2
        # Quoted constraints and library filters must never escape their scope.
        scoped = ('"' in args.query or args.entries_only or args.project or args.tag
                  or args.topic or args.status or args.workflow or args.timeline)
        args.routes, args.leads, args.gaps = ((["notes"], [], []) if scoped
                                              else evidence_router.collect(args))
        semantic = True
        root = None
        if "notes" not in args.routes:
            return _print_search(args, [])
    if not semantic and (root or getattr(args, "timeline", False) or getattr(args, "context", None)):
        print("Context, timeline and repository discovery require --semantic", file=sys.stderr)
        return 2
    if root and (not args.query.strip() or args.timeline or not root.expanduser().is_dir() or '"' in args.query or args.entries_only
                 or args.project or args.tag or args.topic or args.status or args.workflow):
        print("Use --repos-root with a directory and an unquoted, unfiltered search without --timeline", file=sys.stderr)
        return 2
    if root:
        from scripts.repo_evidence import discover
        try:
            leads = discover(" ".join(filter(None, [args.context, args.query])), root, args.n)
        except OSError as exc:
            print(f"Cannot read repository root: {exc}", file=sys.stderr)
            return 2
        if leads:
            return _print_search(args, leads)

    ensure_db()
    conn = db_connect()
    if semantic:
        from scripts import search_intent
        args.timeline = getattr(args, "timeline", False) or search_intent.timeline_requested(args.query)
    fts_query = args.query if args.fts_query else _plain_fts_query(args.query, any_term=getattr(args, "any_term", False))
    if getattr(args, "recall", False) or semantic:
        fts_query = _recall_query(args.query)
    if not fts_query:
        print("ERROR: empty search query", file=sys.stderr)
        conn.close()
        return 2
    try:
        conn.execute("BEGIN")
        def lookup(query):
            hits = _search_entries(conn, args, query)
            hits.extend(_search_linked_files(conn, args, query))
            hits.sort(key=lambda r: r["score"])
            return hits[:args.n]

        # Long verbatim passages can occur far beyond the embedding window.
        hybrid = semantic and '"' not in args.query
        rows = []
        if hybrid and not getattr(args, "context", None) and len(args.query.split()) >= 6:
            rows = lookup(_quote_fts_token(args.query))
        verbatim = bool(rows)
        if not verbatim:
            rows = lookup(fts_query)
        for row in rows:
            _show_passage(row)
        if hybrid and not verbatim:
            try:
                rows = _semantic_rows(conn, args, rows) or rows
            except (ImportError, OSError, RuntimeError, ValueError) as exc:
                print(f"Semantic search unavailable, returning lexical matches: {exc}", file=sys.stderr)
        if semantic and args.timeline:
            for row in rows:
                created = None
                if row["kind"] == "entry":
                    created = conn.execute("SELECT created FROM entries WHERE slug=?", (row["slug"],)).fetchone()[0]
                row["note_date"] = created or "undated"
                row["evidence_hint"] = search_intent.evidence_type(
                    f"{row['title']} {row.get('snippet', '')}")
            rows.sort(key=lambda r: r["note_date"])
        for row in rows:
            row.pop("_id", None)
    except sqlite3.OperationalError as e:
        print(f"Query error: {e}", file=sys.stderr)
        conn.close()
        return 2
    conn.close()
    return _print_search(args, rows)


def _print_search(args, rows):
    if getattr(args, "evidence", False):
        for row in rows:
            row["source"] = "notes"
        leads = args.leads
        rows = (leads[:1] + rows + leads[1:])[:args.n]
        if args.json:
            print(json.dumps({"routes": args.routes, "missing": args.gaps,
                              "results": rows}, ensure_ascii=False, default=str))
            return 0
        if args.gaps:
            from scripts.evidence_router import gap_label
            print("Evidence needed: " + ", ".join(gap_label(s, args.query) for s in args.gaps))
            if not rows:
                return 0

    def search_label(row):
        if "note_date" in row:
            return f"note {row['note_date']} · {row['evidence_hint']}"
        return row.get("match", row.get("evidence_type", "lexical"))

    if getattr(args, 'compact', False):
        for r in rows:
            if getattr(args, "evidence", False) and r["kind"] == "entry" and "note_date" not in r:
                print(f"note\t{r['slug']}")
            else:
                print(f"{search_label(r)}\t{r['slug']}\t{' '.join((r['title'] or '').split())}")
    elif args.json:
        print(json.dumps([dict(r) for r in rows], indent=2, default=str))
    else:
        if not rows:
            print("No matches.")
            return 0
        for r in rows:
            if r["kind"] == "repository":
                title = f" · {r['title']}" if r.get("source") == "git" else ""
                print(f"  [{r['evidence_type']}] {r['path']} · {r['section']}{title} · {r['snippet']}")
                continue
            if getattr(args, "evidence", False) and "note_date" not in r:
                preview = " ".join((r.get("snippet") or "").split())
                if len(preview) > 180:
                    preview = preview[:180].rsplit(" ", 1)[0] + " …"
                section = r.get("section") or "metadata"
                print(f"  [{r['confidence']}] {r['title']} · {r['path']}")
                print(f"     {section} · preview · {preview}")
                continue
            confidence = r["confidence"] if r["kind"] == "entry" else "linked"
            if "note_date" in r:
                print(f"  {search_label(r)}")
            print(f"  [{confidence:8s}] {r['slug']:50s}  {r['title']}")
            print(f"     {r['path']}  (reviewed {r['reviewed']}, corroboration {r['corroboration']})")
            if r.get("snippet"):
                kind = r.get("workflow") or r["kind"]
                label = "excerpt" if r["passage_match"] else "metadata match, preview"
                if r.get('match') == 'semantic':
                    label = 'semantic preview'
                print(f"     {kind} · {r['section']} · {label} · {r['snippet']}")
    return 0


# ---------- research depth ----------

DEPTH_LIGHT_PATTERNS = [
    r"\bquick\b",
    r"\bbrief\b",
    r"\bshort\b",
    r"\bsimple\b",
    r"\btldr\b",
    r"\bwhat is\b",
    r"\bdefine\b",
    r"\bsummarize\b",
]

DEPTH_STANDARD_PATTERNS = [
    r"\bresearch\b",
    r"\binvestigate\b",
    r"\blook into\b",
]

DEPTH_DEEP_PATTERNS = [
    r"\bdeep\b",
    r"\bthorough\b",
    r"\bcomprehensive\b",
    r"\bexpansive\b",
    r"\bexhaustive\b",
    r"\bfull\b",
    r"\bsystematic\b",
    r"\bwide[- ]?ranging\b",
    r"\blandscape\b",
    r"\bstrategy\b",
    r"\brecommend\b",
    r"\brecommendation\b",
    r"\bdecision[- ]?grade\b",
    r"\bsource[- ]?backed\b",
    r"\bliterature\b",
    r"\barchitecture\b",
    r"\btrade[- ]?off",
    r"\brisk\b",
    r"\broadmap\b",
    r"\bbenchmark\b",
    r"\bvalidate\b",
    r"\bverification\b",
    r"\bpersona\b",
]

DEPTH_COMPARISON_PATTERNS = [
    r"\bcompare\b",
    r"\bversus\b",
    r"\bvs\.?\b",
    r"\bbetter\b",
    r"\boptions\b",
    r"\balternatives\b",
    r"\bevaluate\b",
    r"\bassess\b",
]

DEPTH_FRESHNESS_PATTERNS = [
    r"\blatest\b",
    r"\bcurrent\b",
    r"\btoday\b",
    r"\bnow\b",
    r"\bpricing\b",
    r"\bversion\b",
    r"\brelease\b",
    r"\bnews\b",
    r"\bstatus\b",
]

DEPTH_HIGH_STAKES_PATTERNS = [
    r"\blegal\b",
    r"\bmedical\b",
    r"\bclinical\b",
    r"\bfinancial\b",
    r"\binvestment\b",
    r"\btax\b",
    r"\bsecurity\b",
    r"\bcompliance\b",
]

DEPTH_QUANT_PATTERNS = [
    r"\b(?:calculate|compute|aggregate)\b",
    r"\b(?:analy[sz]e|profile)\b.*\b(?:csv|dataset|supplied data|attached data)\b",
]


def _matches_any(text: str, patterns: list[str]) -> bool:
    return any(re.search(pattern, text) for pattern in patterns)


def _coverage_requirements(depth: str, workflow: str, web_required: bool) -> dict[str, Any]:
    if depth == "deep":
        source_mix = {
            "primary_or_official": 2,
            "independent_analysis": 3,
            "counter_evidence": 2,
            "freshness_check": 1 if web_required else 0,
        }
        lanes = [
            "Primary/original sources for the core facts",
            "Independent expert, academic, or industry sources for corroboration",
            "Counter-evidence covering risks, criticism, failures, and alternatives",
            "Temporal coverage for changing facts, including recent updates when relevant",
            "Explicit gaps plus what evidence would change the answer",
        ]
        evidence = [
            "Maintain a source register with tier, date, role, and independence notes",
            "Extract a claim-level evidence matrix before synthesis",
            "Verify critical numeric, technical, legal, financial, medical, or security claims",
            "Persist by default with Raw source extracts retained",
        ]
    elif depth == "standard":
        source_mix = {
            "primary_or_official": 1,
            "independent_analysis": 1,
            "counter_evidence": 1,
            "freshness_check": 1 if web_required else 0,
        }
        lanes = [
            "Primary/official source where available",
            "At least one independent source for corroboration or contrast",
            "Counter-evidence or limitations search when the answer affects a decision",
            "Date check for time-sensitive facts",
            "Gaps and limitations stated explicitly",
        ]
        evidence = [
            "Record each source's role before synthesis",
            "Extract specific claims and data points rather than impressions",
            "Persist when the result is reusable, report-sized, or project-relevant",
        ]
    else:
        source_mix = {
            "primary_or_official": 0,
            "independent_analysis": 0,
            "counter_evidence": 0,
            "freshness_check": 1 if web_required else 0,
        }
        lanes = [
            "Answer the exact question",
            "Use a source only when the fact is external, current, or uncertain",
            "State uncertainty instead of expanding scope silently",
        ]
        evidence = [
            "Cite any external source used",
            "Skip persistence unless the user asks or the answer is reusable",
        ]

    if workflow == "quantitative":
        evidence.append("Profile data and run deterministic calculations before quantitative claims")
    elif workflow == "collection":
        evidence.append("Preserve source-faithful extraction and avoid claim flattening")
    elif workflow == "synthesis":
        evidence.append("Separate authorial findings from executive interpretation")

    return {
        "source_mix": source_mix,
        "lanes": lanes,
        "evidence_expectations": evidence,
    }


ARC_HINT = (r"\b(?:research[- ]arc|active[- ](?:project[- ])?ingestion)\b"
            r"|\b(?:emails?|messages?|mail)\b.*\bunderstanding\b.*\b(?:evolved|changed over time)\b")


def _research_depth_profile(query: str) -> dict[str, Any]:
    text = " ".join(query.lower().split())
    words = re.findall(r"\b[\w-]+\b", text)
    score = 0
    reasons: list[str] = []

    if not text:
        return {
            "depth": "light",
            "score": 0,
            "workflow": "general",
            "web_required": False,
            "persist": False,
            "source_budget": {"target": 0, "minimum": 0, "maximum": 0},
            "coverage": _coverage_requirements("light", "general", False),
            "phases": ["ask-for-question"],
            "reasons": ["No research question provided."],
        }

    if _matches_any(text, DEPTH_DEEP_PATTERNS):
        score += 3
        reasons.append("Deep-work language: thorough, expansive, strategy, recommendation, validation, risk, architecture, or similar.")
    if _matches_any(text, DEPTH_COMPARISON_PATTERNS):
        score += 2
        reasons.append("Comparison or evaluation requires criteria and multiple sources.")
    if _matches_any(text, DEPTH_STANDARD_PATTERNS):
        score += 2
        reasons.append("Explicit research language needs a bounded multi-source pass.")
    if _matches_any(text, DEPTH_FRESHNESS_PATTERNS):
        score += 2
        reasons.append("Freshness-sensitive terms require current-source checking.")
    if _matches_any(text, DEPTH_HIGH_STAKES_PATTERNS):
        score += 3
        reasons.append("High-stakes domain requires stronger verification and caveats.")
    if _matches_any(text, DEPTH_QUANT_PATTERNS):
        score += 3
        reasons.append("Quantitative or tabular claims require profiling and computed validation.")
    if len(words) >= 28:
        score += 2
        reasons.append("Long request likely contains multiple subquestions or constraints.")
    elif len(words) <= 8 and _matches_any(text, DEPTH_LIGHT_PATTERNS):
        score -= 1
        reasons.append("Short definitional or summary request can be handled lightly.")
    if re.search(r"\b(one|1)\s+(source|link|url|file|doc|document)\b", text):
        score -= 1
        reasons.append("Single-source request limits scope.")
    if re.search(r"\b(no need to save|inline only|don't save|do not save)\b", text):
        reasons.append("User asked for inline-only or no persistence; depth is unchanged.")

    if re.search(ARC_HINT, text):
        score = max(score, 2)
        reasons.append("Research arcs require dated evidence across sources.")

    if re.search(r"\b(deep|thorough|comprehensive|expansive|exhaustive|systematic|full)\s+(research|investigation|analysis|review)\b", text):
        score = max(score, 5)
        reasons.append("User explicitly requested deep research depth.")
    elif re.search(r"\b(quick|light|brief|short)\s+(research|answer|lookup|summary|take|pass)\b", text):
        score = min(score, 1)
        reasons = [
            reason for reason in reasons
            if reason != "Explicit research language needs a bounded multi-source pass."
        ]
        reasons.append("User explicitly requested light research depth.")

    workflow = "general"
    if _matches_any(text, DEPTH_QUANT_PATTERNS):
        workflow = "quantitative"
    elif re.search(ARC_HINT, text):
        workflow = "synthesis"
    elif re.search(r"\bextract|collect|pull data|key claims|what does this say\b", text):
        workflow = "collection"
    elif re.search(r"\bsynthesize|executive summary|combine findings|what should we do\b", text):
        workflow = "synthesis"

    web_required = _matches_any(text, DEPTH_FRESHNESS_PATTERNS) or bool(
        re.search(r"\b(?:web|internet|sources|pricing|competitor|market|latest)\b", text)
    )

    if score >= 5:
        depth = "deep"
        source_budget = {"target": 10, "minimum": 7, "maximum": 15}
        phases = ["frame", "coverage-plan", "source-register", "collect", "synthesize", "verify", "persist"]
        persist = True
    elif score >= 2:
        depth = "standard"
        source_budget = {"target": 5, "minimum": 3, "maximum": 8}
        phases = ["frame", "coverage-plan", "source", "synthesize", "persist-if-reusable"]
        persist = not re.search(r"\b(no need to save|inline only|don't save|do not save)\b", text)
    else:
        depth = "light"
        source_budget = {"target": 1, "minimum": 0, "maximum": 2}
        phases = ["answer", "cite-if-external", "skip-persist-unless-reusable"]
        persist = False

    if re.search(r"\b(no need to save|inline only|don't save|do not save)\b", text):
        persist = False
        phases = [phase for phase in phases if "persist" not in phase]

    if not reasons:
        reasons.append("No deep-work signals detected; defaulting to a bounded light pass.")

    return {
        "depth": depth,
        "score": score,
        "workflow": workflow,
        "web_required": web_required,
        "persist": persist,
        "source_budget": source_budget,
        "coverage": _coverage_requirements(depth, workflow, web_required),
        "phases": phases,
        "reasons": reasons,
    }


# Routing is a contract validator, not an autonomous semantic classifier.
RESEARCH_SHAPES = {"lookup", "compare", "survey", "explain", "collect"}
RESEARCH_METHODS = {
    "review": ("dependency_pipeline", [], "eligibility protocol; study identity; screening decisions; bias appraisal", "coverage and exclusions audited; pooling justified if used"),
    "qualitative": ("dependency_pipeline", [], "case-linked excerpts; analytic approach; codebook or reflexive memo; exceptions", "interpretations trace to excerpts and preserve case context"),
    "measurement": ("dependency_pipeline", ["python"], "construct; operational definition; sample; reliability and validity criteria", "measurement checks and uncertainty computed; validity limits stated"),
    "causal": ("dependency_pipeline", ["python"], "estimand; identification design; confounders; data; estimator", "identification assumptions reviewed; estimates and robustness checks executed"),
    "forecast": ("dependency_pipeline", ["python"], "event; horizon; cutoff; resolution rule; base rates; scoring rule", "probability recorded with cutoff; calibration evaluated only with resolved outcomes"),
    "simulation": ("evaluation_loop", ["python", "simulator"], "environment; calibration data; interventions; seeds; model assumptions", "metrics computed; sensitivity and observed-data checks reported"),
    "hypothesis": ("evaluation_loop", [], "candidate ledger; prior art; competing explanations; falsification criteria", "novelty and testability assessed separately from empirical support"),
    "experiment": ("evaluation_loop", ["experiment_executor"], "protocol; controls; outcomes; allocation; power rationale; execution permission", "observations and protocol deviations recorded; a plan alone is not an experiment"),
    "optimize": ("evaluation_loop", ["python", "objective_evaluator"], "objective; constraints; baseline; candidates; fixed evaluator", "feasibility and improvement independently computed against baseline"),
    "formal": ("evaluation_loop", ["proof_checker"], "formal statement; assumptions; checker environment; proof artifact", "checker accepts proof under stated assumptions"),
    "archival": ("dependency_pipeline", [], "provenance; chronology; source versions; corroboration; missing records", "claims trace to dated records; contradictions and gaps remain visible"),
}
RESEARCH_APPROACHES = {
    "seeded_snowball": (
        "skills/research/references/seeded-snowball.md",
        "seed claim and attribution; premise disposition; anchor question; relevance boundary; expansion budget",
        "concept and citation relationships labeled; independence and applicability recorded; stop reason and gaps stated"),
    "earnings_analysis": (
        "skills/research/references/approach-selection.md#earnings-analysis",
        "issuer and fiscal event; source cutoff; release/filing/call availability; prior guide and comparison basis; decision lens",
        "actual, prior-period, guidance and consensus separated; narrative tested against operating evidence; release-only gaps explicit; pack validated if requested"),
    "financial_mechanisms": (
        "skills/research/references/approach-selection.md#financial-mechanisms",
        "metric definition and statement location; comparable periods and scopes; competing driver explanations; attribution evidence",
        "drivers classified as disclosed, derived, directional or hypothetical; implications have mechanism, horizon, monitor and disconfirming evidence"),
    "scenario_analysis": (
        "skills/research/references/approach-selection.md#scenario-analysis",
        "decision and outcome metric; common baseline and forecast vintage; demand/supply/cost inputs; deliberate variables; formulas and constraints",
        "scenario differences reconciled to changed assumptions; calculations and sensitivity checks executed; assumptions distinguished from predictions"),
    "thematic_synthesis": (
        "skills/research/references/approach-execution.md#thematic-synthesis",
        "bounded supplied corpus; synthesis question; source locators and independence; analytic approach",
        "themes trace to excerpts; dissent and exceptions preserved; relevant, irrelevant and missing source coverage accounted for"),
    "longitudinal_update": (
        "skills/research/references/active-project-ingestion.md",
        "previous research state; new dated evidence; entity and period alignment; active decision questions",
        "strengthened, weakened, contradicted and superseded claims traced through a dated change record; prior evidence preserved"),
    "expert_interview": (
        "skills/research/references/approach-execution.md#expert-interview",
        "unresolved evidence gaps; expert role and firsthand visibility; interview permissions; prioritized neutral questions",
        "questions mapped to gaps; completed interviews have attributed excerpts and reconciled claims; an interview guide alone remains a plan"),
}

# Discovery hints are deliberately narrow and never select an approach themselves.
APPROACH_HINTS = {
    "seeded_snowball": r"\bexpand\b.*\bsource search\b.*\b(?:repeatable|repeated|unsubstantiated|corroborated) claims?\b|\bsnowball\s+(?:research|search|from)\b|\bexpand\s+(?:from\s+)?(?:this|an?|the)\s+(?:idea|tip|source)\b|\b(?:tip|expert recommended|seed idea)\b.*\b(?:related|similar|principles|expand)\b",
    "earnings_analysis": r"\b(?:analy[sz]e|compare|summari[sz]e|update|brief|review)\b.*\b(?:earnings|quarterly results)\b|\bearnings\s+(?:analysis|update|brief|comparison)\b|\bquarter\b.*\b(?:results|guidance)\b",
    "financial_mechanisms": r"\b(?:why|explain|drivers?|attribut\w*)\b.*\b(?:margin|costs?|profitability)\b",
    "scenario_analysis": r"\b(?:compare|model|calculate|build|evaluate)\b.*\bscenarios?\b|\bscenario\s+analysis\b",
    "thematic_synthesis": r"\b(?:themes?|thematic|dissent)\b.*\b(?:interviews?|sources?|reports?|corpus)\b|\b(?:interviews?|sources?|reports?|corpus)\b.*\b(?:themes?|thematic|dissent)\b",
    "longitudinal_update": ARC_HINT + r"|\bunderstanding\b.*\b(?:evolved|changed over time)\b|\b(?:update|refresh|revisit)\b.*\b(?:prior|previous|existing)\s+(?:research|findings|evidence)\b|\b(?:themes?|claims?|evidence)\b.*\b(?:evolved|superseded|changed over time)\b",
    "expert_interview": r"\b(?:prepare|design|draft|prioriti[sz]e)\b.*\b(?:expert|interview)\b.*\b(?:questions?|guide|gaps?)\b|\bquestions?\b.*\b(?:expert call|expert interview)\b",
}
ROUTE_ENUMS = {
    "task_shape": RESEARCH_SHAPES,
    "depth": {"light", "standard", "deep"},
    "workflow": {"general", "collection", "synthesis", "quantitative"},
    "verification": {"standard", "adjudication"},
    "source_policy": {"supplied", "local", "web", "mixed"},
    "freshness": {"corpus", "external"},
    "computation": {"required", "on_demand", "forbidden"},
    "allowed_execution": {"plan_only", "local", "agents"},
}


def _research_route(request: dict[str, Any]) -> dict[str, Any]:
    """Resolve explicit overrides over host classification over tentative hints.

    No files, processes, agents, or network requests are launched by this function.
    Capabilities describe availability, never permission or proof of execution.
    """
    if not isinstance(request, dict):
        raise ValueError("request must be an object")
    fields = set(ROUTE_ENUMS) | {"query", "methods", "approaches", "domain", "persist", "independent_tasks", "available_capabilities"}
    unknown = set(request) - fields - {"overrides"}
    if unknown:
        raise ValueError("unknown request fields: " + ", ".join(sorted(unknown)))
    overrides = request.get("overrides", {})
    if not isinstance(overrides, dict) or set(overrides) - (fields - {"query"}):
        raise ValueError("overrides must be an object containing supported routing fields")
    values = {**request, **overrides}
    query = values.get("query", "")
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query must be a non-empty string")
    for key, choices in ROUTE_ENUMS.items():
        if key in values and (not isinstance(values[key], str) or values[key] not in choices):
            raise ValueError(f"{key} must be one of: {', '.join(sorted(choices))}")
    methods = values.get("methods", [])
    if not isinstance(methods, list) or any(not isinstance(m, str) or m not in RESEARCH_METHODS for m in methods) or len(set(methods)) != len(methods):
        raise ValueError("methods must be a unique ordered list of supported method names")
    approaches = values.get("approaches", [])
    if not isinstance(approaches, list) or any(not isinstance(a, str) or a not in RESEARCH_APPROACHES for a in approaches) or len(set(approaches)) != len(approaches):
        raise ValueError("approaches must be a unique ordered list of supported approach names")
    if "persist" in values and not isinstance(values["persist"], bool):
        raise ValueError("persist must be boolean")
    if "domain" in values and (not isinstance(values["domain"], str) or not values["domain"].strip()):
        raise ValueError("domain must be a non-empty string")
    independent = values.get("independent_tasks", 0)
    if type(independent) is not int or not 0 <= independent <= 100:
        raise ValueError("independent_tasks must be an integer from 0 to 100")
    capabilities = values.get("available_capabilities")
    if capabilities is not None and (not isinstance(capabilities, list) or any(not isinstance(c, str) or not c.strip() for c in capabilities)):
        raise ValueError("available_capabilities must be a list of non-empty strings")
    profile = _research_depth_profile(query)
    text = query.lower()
    approach_candidates = [name for name, pattern in APPROACH_HINTS.items() if re.search(pattern, text)] if "approaches" not in values else []
    hints = [("collect", ARC_HINT + r"|\b(ingest|extract|collect|dataset)\b"), ("compare", r"\b(compare|versus|vs)\b"), ("survey", r"\b(landscape|survey|overview)\b"), ("explain", r"\b(why|explain|synthesize)\b")]
    shape = values.get("task_shape", next((name for name, pattern in hints if re.search(pattern, text)), "lookup"))
    # These are suggestions only. The host reads intent before accepting a method.
    method_hints = {"review": r"systematic review|meta-analysis", "qualitative": r"thematic analysis|interview coding", "measurement": r"psychometric|measurement validity", "causal": r"causal effect|causal inference", "forecast": r"\bforecast", "simulation": r"\bsimulat", "hypothesis": r"hypothesis generation", "experiment": r"design an experiment|randomized trial", "optimize": r"\boptimization\b", "formal": r"formal proof|prove a theorem", "archival": r"archival|historical records"}
    if "methods" not in values:
        methods = [name for name, pattern in method_hints.items() if re.search(pattern, text)]
    computation_hint = (profile["workflow"] == "quantitative" or "scenario_analysis" in approaches
                        or bool(set(methods) & {"measurement", "causal", "forecast", "simulation", "optimize"}))
    workflow = values.get("workflow", "quantitative" if computation_hint else profile["workflow"])
    computation_needed = computation_hint or workflow == "quantitative"
    computation = values.get("computation", "required" if computation_needed else "on_demand")
    execution = values.get("allowed_execution", "plan_only")
    source_policy = values.get("source_policy", "mixed")
    blockers = []
    if computation_needed and computation == "forbidden":
        blockers.append("Calculation is required but execution of calculations is forbidden; return a plan or sourced inputs only.")
    freshness = values.get("freshness", "external" if profile["web_required"] else "corpus")
    if freshness == "external" and source_policy in {"supplied", "local"}:
        blockers.append("Current external evidence is needed but source policy excludes web access; report the freshness gap.")
    required = {c for method in methods for c in RESEARCH_METHODS[method][1]}
    if computation == "on_demand":
        required.discard("python")
    elif computation == "required" or computation_needed:
        required.add("python")
    required = sorted(required)
    missing = sorted(set(required) - set(capabilities)) if capabilities is not None else []
    if missing:
        blockers.append("Missing capabilities: " + ", ".join(missing) + "; provide a method plan, not an executed result.")
    stages = []
    names = methods or [shape]
    for i, name in enumerate(names):
        structure, _, inputs, validation = RESEARCH_METHODS.get(name, ("single_loop", [], "question; permitted sources; answer criteria", "claims grounded; requested scope covered"))
        if not methods and shape in {"compare", "survey", "collect"} and independent >= 2 and execution == "agents":
            structure = "bounded_fanout_merge"
        stages.append({"id": f"stage-{i + 1}", "method": name if methods else None, "task_shape": shape,
                       "depends_on": [f"stage-{i}"] if i else [], "structure": structure,
                       "required_inputs": inputs.split("; "), "completion_rule": validation})
    confidence = "clear" if "task_shape" in values and "methods" in values and not approach_candidates else "tentative"
    if blockers:
        confidence = "needs_input"
    return {
        "schema_version": 1, "query": query, "task_shape": shape, "methods": methods,
        "approaches": approaches,
        "approach_selection_required": bool(approach_candidates),
        "approach_candidates": [{"approach": name, "status": "tentative", "reference": RESEARCH_APPROACHES[name][0]} for name in approach_candidates],
        "approach_contracts": [{"approach": name, "reference": RESEARCH_APPROACHES[name][0],
                                "required_inputs": RESEARCH_APPROACHES[name][1].split("; "),
                                "completion_rule": RESEARCH_APPROACHES[name][2]} for name in approaches],
        "depth": values.get("depth", profile["depth"]), "workflow": workflow,
        "verification": values.get("verification", "adjudication" if re.search(r"\b(contested|conflicting evidence|sources disagree|adversarial)\b", text) else "standard"), "domain": values.get("domain", "general"),
        "source_policy": source_policy, "freshness": freshness,
        "web_required": source_policy in {"web", "mixed"} or freshness == "external",
        "persist": values.get("persist", profile["persist"]), "computation": computation,
        "allowed_execution": execution, "required_capabilities": required,
        "missing_capabilities": missing, "capabilities_checked": capabilities is not None,
        "stages": stages, "status": "blocked_missing_input" if blockers else "planned",
        "confidence": confidence, "blockers": blockers,
        "reasons": ["Explicit overrides take precedence over host classification; unspecified fields use tentative hints.",
                    "The host selects approaches from the requested outcome and available evidence; tentative candidates never activate tools or change permissions.",
                    "Routing does not execute work or prove an architecture effective.",
                    "Derived numbers require executed code and validation; quoted numbers require source attribution."],
        "field_origins": {key: "user_override" if key in overrides else "host_contract" if key in values else "default_or_hint" for key in sorted(fields - {"query"})},
        "calculation_contract": {"executor_order": ["calculate", "analyze-plan + analyze-run", "reviewed Python script"],
            "required_artifacts": ["input provenance and units", "formula or query", "script/spec and hash", "execution result", "validation checks and outcomes"],
            "complex_checks": ["known-case or independent-method comparison", "units and denominator checks", "sensitivity and numerical stability where relevant"],
            "claim_statuses": ["quoted", "computed_validated", "computed_unvalidated", "estimate", "inconclusive"]},
    }


def cmd_route(args: argparse.Namespace) -> int:
    try:
        if args.request_file:
            request = json.loads(Path(args.request_file).expanduser().read_text())
        elif args.request:
            request = json.loads(args.request)
        else:
            request = {"query": args.query}
        result = _research_route(request)
        if not args.verbose:
            for key in ("reasons", "calculation_contract"):
                result.pop(key)
            for contract in result["stages"] + result["approach_contracts"]:
                for key in ("required_inputs", "completion_rule"):
                    contract.pop(key)
    except (OSError, ValueError) as exc:
        print(f"ERROR: invalid route request: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2) if args.json else
          f"Route: {result['task_shape']} / {', '.join(result['methods']) or 'general'} / {result['depth']}\n"
          f"Status: {result['status']} ({result['confidence']})\n"
          f"Approaches: {', '.join(result['approaches']) or 'ordinary research'}; candidates: {', '.join(x['approach'] for x in result['approach_candidates']) or 'none'}\n"
          f"Computation: {result['computation']}; persistence: {result['persist']}\n" +
          "\n".join(result["blockers"] or result.get("reasons", [])))
    return 0


def cmd_depth(args: argparse.Namespace) -> int:
    profile = _research_depth_profile(args.query)
    if args.json:
        print(json.dumps(profile, indent=2))
        return 0

    print(f"Research depth: {profile['depth']} (score {profile['score']})")
    print(f"Workflow: {profile['workflow']}")
    print(f"Web required: {'yes' if profile['web_required'] else 'no'}")
    print(f"Persist: {'yes' if profile['persist'] else 'no'}")
    budget = profile["source_budget"]
    print(
        "Source budget: "
        f"target {budget['target']} "
        f"(min {budget['minimum']}, max {budget['maximum']})"
    )
    print("Phases: " + " -> ".join(profile["phases"]))
    coverage = profile["coverage"]
    print("Coverage lanes:")
    for lane in coverage["lanes"]:
        print(f"  - {lane}")
    print("Source mix minimums:")
    for lane, minimum in coverage["source_mix"].items():
        print(f"  - {lane}: {minimum}")
    print("Evidence expectations:")
    for expectation in coverage["evidence_expectations"]:
        print(f"  - {expectation}")
    print("Reasons:")
    for reason in profile["reasons"]:
        print(f"  - {reason}")
    return 0


# ---------- list ----------

def cmd_list(args: argparse.Namespace) -> int:
    ensure_db()
    conn = db_connect()
    sql = "SELECT slug, title, path, reviewed, confidence, corroboration, status FROM entries"
    params: list = []
    if args.status:
        sql += " WHERE status = ?"
        params.append(args.status)
    sql += " ORDER BY reviewed DESC LIMIT ?"
    params.append(args.n)
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    if args.json:
        print(json.dumps([dict(r) for r in rows], indent=2, default=str))
        return 0
    if not rows:
        print("No entries.")
        return 0
    for r in rows:
        print(f"  {r['reviewed']}  [{r['confidence']:8s}] {r['slug']:50s}  {r['title']}")
    return 0


# ---------- link ----------

def cmd_link(args: argparse.Namespace) -> int:
    ensure_db()
    conn = db_connect()
    row = conn.execute(
        "SELECT path, projects, title, reviewed, confidence, tldr FROM entries WHERE slug = ?",
        (args.slug,),
    ).fetchone()
    if not row:
        print(f"ERROR: no entry with slug: {args.slug}", file=sys.stderr)
        conn.close()
        return 2
    entry_path = Path(row["path"])
    proj_path = Path(args.project_path or Path.cwd()).resolve()
    if not proj_path.is_dir():
        print(f"ERROR: not a directory: {proj_path}", file=sys.stderr)
        conn.close()
        return 2

    # Update projects list in DB
    projs = json.loads(row["projects"] or "[]")
    project_name = proj_path.name
    if project_name not in projs:
        projs.append(project_name)
        conn.execute(
            "UPDATE entries SET projects = ? WHERE slug = ?",
            (json.dumps(projs), args.slug),
        )
        conn.commit()

    # Update entry file frontmatter too
    text = entry_path.read_text()
    fm, body = parse_frontmatter(text)
    fm["projects"] = projs
    entry_path.write_text(dump_frontmatter(fm, body))

    # v0.3.1: managed symlink under <content-root>/projects/<name>/<slug>.md
    managed_link = _write_managed_symlink(project_name, entry_path)
    _note_v030_artifacts(proj_path)
    conn.close()
    print(f"Linked {args.slug} -> {managed_link}")
    return 0


# ---------- link-project (v0.3.1) ----------

def _do_link_project(project_name: str, source_dir: Path) -> dict:
    """Register an external project research directory, scan it, create symlinks.

    Returns the registry entry dict that was written. Idempotent.
    """
    ensure_layout()
    ensure_db()
    source_dir = source_dir.resolve()
    if not source_dir.is_dir():
        raise ValueError(f"not a directory: {source_dir}")

    files = _scan_linked_project_files(source_dir)
    # Refresh symlinks at <content-root>/projects/<project_name>/
    _refresh_linked_project_symlinks(project_name, files)
    indexed = _index_linked_project_files(project_name, files)

    # Persist registry entry (without abspath — keep entry lean; can be rebuilt from path)
    registry = _read_linked_projects_registry()
    entry = {
        "path": str(source_dir),
        "linked": today_iso(),
        "files": [
            {k: f[k] for k in ("name", "relpath", "title", "summary", "mtime", "size")}
            for f in files
        ],
        "indexed": indexed,
    }
    registry[project_name] = entry
    _write_linked_projects_registry(registry)
    return entry


def cmd_link_project(args: argparse.Namespace) -> int:
    """Register an existing project research directory as a linked external source.

    Walks the directory recursively for *.md files, extracts title + 1-line summary,
    records registration in the index-root registry, creates symlinks under
    <content-root>/projects/<name>/. Does NOT modify the project directory.
    """
    ensure_layout()
    ensure_db()
    source_value = args.path or args.path_arg
    if not source_value:
        print("ERROR: missing path. Use: link-project <name> <path> or link-project <name> --path <path>", file=sys.stderr)
        return 2
    source = Path(source_value).expanduser()
    if not source.is_absolute():
        source = (Path.cwd() / source).resolve()
    if not source.exists():
        print(f"ERROR: path not found: {source}", file=sys.stderr)
        return 2
    if not source.is_dir():
        print(f"ERROR: not a directory: {source}", file=sys.stderr)
        return 2
    try:
        entry = _do_link_project(args.name, source)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    # Rebuild portfolio so the linked project shows up
    if not getattr(args, "no_index", False):
        _rebuild_portfolio()

    link_dir = _managed_projects_dir() / args.name
    print(f"Linked project: {args.name}")
    print(f"  Source:   {entry['path']}")
    print(f"  Files:    {len(entry['files'])}")
    print(f"  Indexed:  {entry.get('indexed', len(entry['files']))}")
    print(f"  Symlinks: {link_dir}/")
    print(f"  Registry: {_linked_projects_registry_path()}")
    return 0


# ---------- index ----------

def _rebuild_project_research_md(project_path: Path) -> Path | None:
    """Regenerate <project>/RossLabs-Research.md from canonical entries linked to this project.

    Returns the index file path, or None if no entries point to this project.
    Pure read from DB + filesystem; no LLM calls.
    """
    ensure_db()
    conn = db_connect()
    project_name = project_path.name
    rows = [dict(r) for r in conn.execute(
        "SELECT slug, title, path, topics, projects, tags, reviewed, status, "
        "confidence, tldr FROM entries WHERE status != 'archived' ORDER BY slug"
    ).fetchall()]
    conn.close()
    matched: list[dict] = []
    for r in rows:
        projs = json.loads(r["projects"] or "[]")
        if project_name in projs:
            r["topics"] = json.loads(r["topics"] or "[]")
            r["tags"] = json.loads(r["tags"] or "[]")
            matched.append(r)
    index_md = project_path / "RossLabs-Research.md"
    if not matched:
        # No entries; leave any pre-existing index alone (may be from v0.3.0; user choice to keep/remove).
        return None
    # Group by top-level topic from slug
    by_top: dict[str, list[dict]] = {}
    for r in matched:
        by_top.setdefault(top_level_topic(r["slug"]), []).append(r)

    lines: list[str] = []
    lines.append(f"# Research \u2014 {project_name}\n\n")
    lines.append("_Auto-generated by RossLabs Research Plugin. Do not edit by hand; "
                 "changes are overwritten on next save._\n\n")
    lines.append(f"Last updated: {today_iso()}\n\n")
    lines.append(f"## Entries ({len(matched)} total)\n\n")
    for top in sorted(by_top):
        lines.append(f"### {top}\n")
        for r in sorted(by_top[top], key=lambda x: x["slug"]):
            # v0.3.1: link to canonical file under the content root (no project file copies).
            canonical_path = Path(r["path"])
            confidence = r.get("confidence", "inferred") or "inferred"
            status = r.get("status", "evergreen") or "evergreen"
            summary = _summary_from_tldr(r.get("tldr") or "")
            head = f"- [{r['title']}]({canonical_path}) \u2014 reviewed {r['reviewed']}, {confidence}, {status}\n"
            lines.append(head)
            if summary:
                lines.append(f"  > {summary}\n")
        lines.append("\n")

    # Cross-references section
    lines.append("## Cross-references\n\n")
    lines.append("This project's research also relates to entries in the central corpus:\n")
    # For each topic touched by this project, show count of total entries vs here
    conn2 = db_connect()
    total_rows = [dict(r) for r in conn2.execute(
        "SELECT slug FROM entries WHERE status != 'archived'"
    ).fetchall()]
    conn2.close()
    total_by_top: dict[str, int] = {}
    for r in total_rows:
        total_by_top[top_level_topic(r["slug"])] = total_by_top.get(top_level_topic(r["slug"]), 0) + 1
    for top in sorted(by_top):
        total = total_by_top.get(top, len(by_top[top]))
        here = len(by_top[top])
        lines.append(f"- `{content_path('topics', top)}/` ({total} total entries, {here} here)\n")
    lines.append("\n")
    lines.append(f"For the full master portfolio across all your projects, see `{content_path('PORTFOLIO.md')}`.\n")

    index_md.write_text("".join(lines))
    return index_md


def _rebuild_portfolio() -> Path:
    """Regenerate the content-root PORTFOLIO.md with plugin-managed, linked, and cross-cutting sections."""
    ensure_db()
    conn = db_connect()
    rows = [dict(r) for r in conn.execute(
        "SELECT slug, title, path, topics, projects, tags, reviewed, status FROM entries "
        "WHERE status != 'archived'"
    ).fetchall()]
    conn.close()
    by_project: dict[str, list[dict]] = {}
    cross_cutting: list[dict] = []
    for r in rows:
        projs = json.loads(r["projects"] or "[]")
        r["topics"] = json.loads(r["topics"] or "[]")
        r["tags"] = json.loads(r["tags"] or "[]")
        if not projs:
            cross_cutting.append(r)
        else:
            for p in projs:
                by_project.setdefault(p, []).append(r)

    registry = _read_linked_projects_registry()

    lines: list[str] = []
    lines.append("# Research Portfolio\n\n")
    lines.append(f"_Auto-generated. Updated: {today_iso()}_\n\n")

    # --- Plugin-managed projects ---
    lines.append("## Plugin-managed projects\n\n")
    lines.append("_Entries saved through `/research:save` with a `projects:` tag. "
                 f"Symlinks live at `{content_path('projects')}/<name>/`._\n\n")
    if not by_project:
        lines.append("_No project-tagged entries yet._\n\n")
    for proj in sorted(by_project):
        entries = by_project[proj]
        last_reviewed = max((e.get("reviewed") or "") for e in entries) or "unknown"
        topics_set = sorted({top_level_topic(e["slug"]) for e in entries})
        symlink_dir = _managed_projects_dir() / proj
        lines.append(f"### {proj}\n")
        lines.append(f"- {len(entries)} entries, last updated {last_reviewed}\n")
        lines.append(f"- Topics: {', '.join(topics_set)}\n")
        lines.append(f"- Symlink dir: {symlink_dir}/\n")
        tops = sorted({top_level_topic(e["slug"]) for e in entries})
        for top in tops:
            lines.append(f"- Central entries: {content_path('topics', top)}/\n")
        lines.append("\n")

    # --- Linked external research directories ---
    lines.append("## Linked external research directories\n\n")
    lines.append("_Registered via `/research:link-project`. The plugin does not own "
                 "or modify these files; it only reads, summarizes, and links them._\n\n")
    if not registry:
        lines.append("_None registered yet._\n\n")
    for name in sorted(registry):
        entry = registry[name]
        files = entry.get("files", [])
        lines.append(f"### {name}\n")
        lines.append(f"- Source: {entry.get('path', '?')}\n")
        lines.append(f"- {len(files)} files, last linked {entry.get('linked', '?')}\n")
        if files:
            lines.append("- Files:\n")
            for f in sorted(files, key=lambda x: x.get("relpath") or x.get("name", "")):
                relpath = f.get("relpath") or f.get("name", "")
                title = f.get("title") or f.get("name", "")
                summary = f.get("summary") or ""
                line = f"  - {relpath} \u2014 {title}"
                if summary:
                    line += f" \u2014 {summary}"
                lines.append(line + "\n")
        lines.append("\n")

    # --- Cross-cutting (unchanged) ---
    lines.append("## Cross-cutting\n\n")
    lines.append("_Entries without a `projects:` tag._\n\n")
    if not cross_cutting:
        lines.append("_None._\n\n")
    else:
        by_top_cc: dict[str, list[dict]] = {}
        for r in cross_cutting:
            by_top_cc.setdefault(top_level_topic(r["slug"]), []).append(r)
        for top in sorted(by_top_cc):
            entries = by_top_cc[top]
            slugs = [e["slug"].split(".", 1)[1] if "." in e["slug"] else e["slug"]
                     for e in sorted(entries, key=lambda x: x["slug"])]
            lines.append(f"### {top} ({len(entries)} entries)\n")
            lines.append(f"- {', '.join(slugs)}\n\n")

    lines.append("## Discovery for external tools\n\n")
    lines.append("Any LLM or tool can point at this file as the entry point. "
                 "Each entry resolves to a markdown file with:\n")
    lines.append("- Frontmatter (slug, title, topics, sources with tier scoring)\n")
    lines.append("- Three-layer body: TL;DR / Notes / Raw\n")
    lines.append("- Cited sources\n\n")
    lines.append("Reading order for max coverage:\n")
    lines.append("1. PORTFOLIO.md (this file) \u2014 corpus overview\n")
    lines.append(f"2. {content_path('by-topic.md')} \u2014 flat topic index\n")
    lines.append(f"3. {content_path('topics')}/*/*.md \u2014 individual entries\n")
    out = content_path("PORTFOLIO.md")
    out.write_text("".join(lines))
    return out


def _rebuild_indexes(changed: set[str] | None = None) -> None:
    """Regenerate index.md / by-topic.md / by-project.md / indices/<topic>.md / inbound."""
    ensure_db()
    conn = db_connect()
    rows = [dict(r) for r in conn.execute(
        "SELECT slug, title, path, topics, projects, tags, reviewed, confidence, "
        "corroboration, status, inbound FROM entries WHERE status != 'archived' ORDER BY reviewed DESC"
    ).fetchall()]
    for r in rows:
        r["topics"] = json.loads(r["topics"] or "[]")
        r["projects"] = json.loads(r["projects"] or "[]")
        r["tags"] = json.loads(r["tags"] or "[]")

    # index.md (chronological)
    lines = ["# Research Index\n", f"Last rebuilt: {today_iso()}\n",
             f"Total entries: {len(rows)}\n\n",
             "| Date | Slug | Title | Topics | Confidence |\n",
             "|---|---|---|---|---|\n"]
    for r in rows:
        lines.append(
            f"| {r['reviewed']} | [`{r['slug']}`]({r['path']}) | {r['title']} | "
            f"{', '.join(r['topics'])} | {r['confidence']} |\n"
        )
    content_path("index.md").write_text("".join(lines))

    # by-topic.md
    by_topic: dict[str, list[dict]] = {}
    for r in rows:
        for topic in r["topics"]:
            by_topic.setdefault(topic, []).append(r)
    lines = ["# Research by Topic\n", f"Last rebuilt: {today_iso()}\n\n"]
    for topic in sorted(by_topic):
        lines.append(f"## {topic}\n\n")
        for r in sorted(by_topic[topic], key=lambda x: x["reviewed"], reverse=True):
            lines.append(f"- [`{r['slug']}`]({r['path']}) — {r['title']} ({r['reviewed']}, {r['confidence']})\n")
        lines.append("\n")
    content_path("by-topic.md").write_text("".join(lines))

    # by-tag.md
    by_tag: dict[str, list[dict]] = {}
    for r in rows:
        for tag in r["tags"]:
            by_tag.setdefault(tag, []).append(r)
    lines = ["# Research by Tag\n", f"Last rebuilt: {today_iso()}\n\n"]
    for tag in sorted(by_tag):
        lines.append(f"## {tag}\n\n")
        for r in sorted(by_tag[tag], key=lambda x: x["reviewed"], reverse=True):
            lines.append(f"- [`{r['slug']}`]({r['path']}) — {r['title']} ({r['reviewed']}, {r['confidence']})\n")
        lines.append("\n")
    content_path("by-tag.md").write_text("".join(lines))

    # by-project.md
    by_proj: dict[str, list[dict]] = {"(cross-cutting)": []}
    for r in rows:
        if not r["projects"]:
            by_proj["(cross-cutting)"].append(r)
        else:
            for p in r["projects"]:
                by_proj.setdefault(p, []).append(r)
    lines = ["# Research by Project\n", f"Last rebuilt: {today_iso()}\n\n"]
    for proj in sorted(by_proj):
        if not by_proj[proj]:
            continue
        lines.append(f"## {proj}\n\n")
        for r in sorted(by_proj[proj], key=lambda x: x["reviewed"], reverse=True):
            lines.append(f"- [`{r['slug']}`]({r['path']}) — {r['title']} ({r['reviewed']}, {r['confidence']})\n")
        lines.append("\n")
    content_path("by-project.md").write_text("".join(lines))

    # indices/<top-level>.md (MOCs)
    indices_dir = content_path("indices")
    indices_dir.mkdir(exist_ok=True)
    # Wipe stale MOCs
    for old in indices_dir.glob("*.md"):
        old.unlink()
    by_top: dict[str, list[dict]] = {}
    for r in rows:
        top = top_level_topic(r["slug"])
        by_top.setdefault(top, []).append(r)
    for top, entries in by_top.items():
        ml = [f"# {top} — Map of Content\n\n",
              f"Last rebuilt: {today_iso()}. {len(entries)} entries.\n\n"]
        for r in sorted(entries, key=lambda x: x["slug"]):
            ml.append(f"- [`{r['slug']}`]({r['path']}) — {r['title']} "
                      f"({r['reviewed']}, {r['confidence']}, corroboration {r['corroboration']})\n")
        (indices_dir / f"{top}.md").write_text("".join(ml))

    # Only authored links count. Quoted Raw evidence is not a wiki relationship.
    paths = {r["slug"]: Path(r["path"]) for r in rows}
    inbound_map = {slug: set() for slug in paths}
    previous = {r["slug"]: set(json.loads(r["inbound"] or "[]")) for r in rows}
    for slug, path in paths.items():
        if not path.is_file():
            continue
        text = path.read_text()
        match = FRONTMATTER_RE.match(text)
        body = match.group(2) if match else text
        authored = re.split(r"^##[ \t]+Raw[ \t]*$", body, maxsplit=1, flags=re.MULTILINE)[0]
        refs = {ref.strip().removeprefix("archive/") for ref in re.findall(r"\[\[([^\]]+)\]\]", authored)}
        for ref in re.findall(r"\]\((?:\./)?([^/()\s#]+)\.md(?:#[^)]*)?\)", authored):
            if paths.get(ref) == path.with_name(ref + ".md"):
                refs.add(ref)
        for ref in refs:
            if ref in inbound_map and ref != slug:
                inbound_map[ref].add(slug)
    for slug, refs in inbound_map.items():
        # A batch may update its own notes and backlinks, never unrelated documents.
        if changed is not None and slug not in changed:
            if not changed.intersection(previous[slug] | refs):
                continue
            refs = (previous[slug] - changed) | (refs & changed)
        inbound = sorted(refs)
        value = json.dumps(inbound)
        conn.execute("UPDATE entries SET inbound = ? WHERE slug = ? AND inbound IS NOT ?", (value, slug, value))
        if paths[slug].is_file() and (changed is None or slug in changed or refs != previous[slug]):
            fm, body = parse_frontmatter(paths[slug].read_text())
            if fm.get("inbound") != inbound:
                fm["inbound"] = inbound
                _atomic_write_text(paths[slug], dump_frontmatter(fm, body))
    _write_source_indexes(conn)
    conn.commit()
    conn.close()


def cmd_index(args: argparse.Namespace) -> int:
    ensure_layout()
    ensure_db()
    _rebuild_indexes()

    # v0.3.1: refresh plugin-managed symlinks at <content-root>/projects/<name>/<slug>.md
    # from current DB state (covers cases where slugs were renamed or projects re-tagged).
    conn = db_connect()
    rows = conn.execute(
        "SELECT slug, path, projects FROM entries WHERE status != 'archived'"
    ).fetchall()
    conn.close()
    managed_by_project: dict[str, set[str]] = {}
    for row in rows:
        canonical = Path(row["path"])
        for p in json.loads(row["projects"] or "[]"):
            _write_managed_symlink(p, canonical)
            managed_by_project.setdefault(p, set()).add(canonical.name)
    # Prune stale managed symlinks that no longer correspond to a DB entry
    projects_root = _managed_projects_dir()
    pruned = 0
    if projects_root.exists():
        linked_names = set(_read_linked_projects_registry().keys())
        for proj_dir in projects_root.iterdir():
            if not proj_dir.is_dir():
                continue
            if proj_dir.name in linked_names:
                # Handled by link-project rescan below
                continue
            desired = managed_by_project.get(proj_dir.name, set())
            for child in proj_dir.iterdir():
                if child.is_symlink() and child.name not in desired:
                    try:
                        child.unlink()
                        pruned += 1
                    except OSError:
                        pass

    # v0.3.1: re-scan every registered linked-external project and refresh its symlinks.
    registry = _read_linked_projects_registry()
    rescanned = 0
    missing: list[str] = []
    for name, entry in list(registry.items()):
        src = Path(entry.get("path", ""))
        if not src.is_dir():
            missing.append(f"{name} ({src})")
            continue
        _do_link_project(name, src)
        rescanned += 1
    portfolio = _rebuild_portfolio()

    print("Indexes rebuilt.")
    print(f"  Managed project symlinks: {sum(len(v) for v in managed_by_project.values())} across {len(managed_by_project)} project(s)")
    if pruned:
        print(f"  Pruned stale symlinks:    {pruned}")
    print(f"  Linked external projects: {rescanned} rescanned")
    if missing:
        print(f"  Missing sources:          {len(missing)}")
        for m in missing:
            print(f"    - {m}")
    print(f"  Portfolio:                {portfolio}")
    return 0


# ---------- archive ----------

def cmd_archive(args: argparse.Namespace) -> int:
    ensure_db()
    conn = db_connect()
    row = conn.execute("SELECT path FROM entries WHERE slug = ?", (args.slug,)).fetchone()
    if not row:
        print(f"ERROR: no entry: {args.slug}", file=sys.stderr)
        conn.close()
        return 2
    orig = Path(row["path"])
    if not orig.exists():
        print(f"WARN: file missing, only updating DB: {orig}", file=sys.stderr)
    dest = content_path("archive", f"{args.slug}.md")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if orig.exists():
        shutil.move(str(orig), str(dest))
    # Write redirect stub at orig path
    stub = (
        f"---\n"
        f"status: archived\n"
        f"redirect: ../../archive/{args.slug}.md\n"
        f"archived: {today_iso()}\n"
        f"---\n"
        f"Archived. See [[archive/{args.slug}]].\n"
    )
    orig.parent.mkdir(parents=True, exist_ok=True)
    orig.write_text(stub)
    conn.execute("UPDATE entries SET status = 'archived', path = ? WHERE slug = ?",
                 (str(dest), args.slug))
    conn.commit()
    conn.close()
    _rebuild_indexes()
    print(f"Archived: {args.slug} -> {dest}")
    print(f"Redirect stub: {orig}")
    return 0


# ---------- score ----------

def _score_domain_by_rule(domain: str) -> tuple[str, str] | None:
    """Apply deterministic rules. Return (tier, reason) or None if no match."""
    d = domain.lower()
    if d == "arxiv.org" or d.endswith(".arxiv.org"):
        return ("T1", "arXiv preprint server")
    if d == "doi.org":
        return ("T1", "DOI resolver")
    if d.endswith(".gov"):
        return ("T1", "government domain")
    if d.endswith(".edu"):
        return ("T1", "educational/research institution")
    if d in ("github.com",):
        # Github default — without org context, treat as T2
        return ("T2", "github.com repository")
    if d.endswith(".readthedocs.io"):
        return ("T1", "ReadTheDocs official project docs")
    if d in ("reddit.com", "stackoverflow.com", "news.ycombinator.com"):
        return ("T3", "community discussion")
    if d in ("medium.com", "dev.to", "substack.com", "hashnode.dev"):
        return ("T3", "personal blog platform")
    return None


def lookup_domain(conn: sqlite3.Connection, domain: str) -> dict | None:
    row = conn.execute(
        "SELECT * FROM domain_scores WHERE domain = ?", (domain,)
    ).fetchone()
    return dict(row) if row else None


def cmd_score(args: argparse.Namespace) -> int:
    ensure_db()
    conn = db_connect()
    if args.tier:
        # Manual set
        domain = args.domain.lower()
        conn.execute(
            "INSERT OR REPLACE INTO domain_scores(domain, tier, reason, set_by, set_date) "
            "VALUES (?, ?, ?, ?, ?)",
            (domain, args.tier, args.reason or "manual override", "manual", today_iso()),
        )
        conn.commit()
        conn.close()
        print(f"Set {domain} -> {args.tier} ({args.reason or 'manual override'})")
        return 0
    # Read
    # Allow URL or bare domain
    target = args.domain
    if "://" in target:
        target = etld1(target)
    target = target.lower()
    row = lookup_domain(conn, target)
    if row:
        print(f"{target}  {row['tier']}  ({row['set_by']}, {row['set_date']})  {row['reason'] or ''}")
        conn.close()
        return 0
    # Try rules
    rule = _score_domain_by_rule(target)
    if rule:
        tier, reason = rule
        conn.execute(
            "INSERT INTO domain_scores(domain, tier, reason, set_by, set_date) "
            "VALUES (?, ?, ?, ?, ?)",
            (target, tier, reason, "rule", today_iso()),
        )
        conn.commit()
        print(f"{target}  {tier}  (rule: {reason})")
        conn.close()
        return 0
    print(f"{target}  (unknown, flag for LLM review)")
    conn.close()
    return 0


# ---------- verify ----------

OPENALEX_BASE = "https://api.openalex.org/works"
ARXIV_API = "http://export.arxiv.org/api/query"
_ARXIV_DOI_RE = re.compile(r"^10\.48550/arxiv\.(.+)$", re.IGNORECASE)


def _arxiv_check(arxiv_id: str) -> dict:
    """Query the arXiv API for a paper by its ID. Authoritative for arxiv sources."""
    try:
        url = f"{ARXIV_API}?id_list={urllib.parse.quote(arxiv_id)}&max_results=1"
        req = urllib.request.Request(url, headers={"User-Agent": "research-plugin/0.1"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = resp.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as e:
        return {"found": False, "error": str(e), "source": "arxiv"}
    # Minimal parse: look for <entry>...<title>...</title>...<published>YYYY-...</published>
    if "<entry>" not in body:
        return {"found": False, "source": "arxiv"}
    title_m = re.search(r"<title>([^<]+)</title>", body.split("<entry>", 1)[1])
    year_m = re.search(r"<published>(\d{4})", body.split("<entry>", 1)[1])
    title = title_m.group(1).strip() if title_m else None
    year = int(year_m.group(1)) if year_m else None
    return {"found": True, "title": title, "year": year, "source": "arxiv",
            "openalex_id": f"arxiv:{arxiv_id}"}


def _title_similarity(a: str, b: str) -> float:
    """Rough title overlap: Jaccard on lowercased word sets, ignoring short words."""
    def toks(s: str) -> set[str]:
        return {w for w in re.findall(r"\w+", (s or "").lower()) if len(w) > 3}
    sa, sb = toks(a), toks(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / max(len(sa | sb), 1)


def _openalex_check(doi: str | None, title: str | None) -> dict:
    """Return {found, year, title, openalex_id, source, error?}.
    For arxiv DOIs, route to arxiv API (more reliable than OpenAlex's arxiv coverage)."""
    # Prefer arxiv API for arxiv DOIs
    if doi:
        m = _ARXIV_DOI_RE.match(doi)
        if m:
            return _arxiv_check(m.group(1))

    q = {}
    if doi:
        q["filter"] = f"doi:{doi}"
    elif title:
        q["search"] = title
    else:
        return {"found": False, "error": "no doi or title", "source": "openalex"}
    q["per-page"] = "1"
    q["mailto"] = "research-plugin@local"
    url = f"{OPENALEX_BASE}?{urllib.parse.urlencode(q)}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "research-plugin/0.1"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read())
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as e:
        return {"found": False, "error": str(e), "source": "openalex"}
    results = data.get("results", [])
    if not results:
        return {"found": False, "source": "openalex"}
    w = results[0]
    return {
        "found": True,
        "year": w.get("publication_year"),
        "title": w.get("title"),
        "openalex_id": w.get("id"),
        "source": "openalex",
    }


# Require the number NOT to be preceded by a letter or digit (excludes "GSM8K" etc.)
# and NOT be followed by a letter-unit that isn't in our whitelist (excludes "540B").
_NUM_RE = re.compile(
    r"(?<![A-Za-z\d])(-?\d+(?:\.\d+)?)\s*(%|ms|s|x|×|gb|mb|kb|tb|hz|khz|mhz|ghz)?(?![A-Za-z])",
    re.IGNORECASE,
)


def _parse_number_with_unit(s: str) -> list[tuple[float, str]]:
    out = []
    for m in _NUM_RE.finditer(s):
        val = float(m.group(1))
        unit = (m.group(2) or "").lower().replace("×", "x")
        out.append((val, unit))
    return out


def _fts_retrieve(slug: str, query: str, k: int = 5) -> list[str]:
    """Return top-k Raw chunks for `slug` matching `query`."""
    conn = db_connect()
    row = conn.execute("SELECT raw FROM entries WHERE slug = ?", (slug,)).fetchone()
    conn.close()
    if not row or not row["raw"]:
        return []
    # Chunk by paragraph
    chunks = [c.strip() for c in re.split(r"\n\n+", row["raw"]) if c.strip()]
    # Score chunks by naive keyword overlap (FTS5 on a subset is overkill;
    # this is good enough for verification-time retrieval).
    q_terms = set(re.findall(r"\w+", query.lower()))
    scored = []
    for c in chunks:
        c_terms = set(re.findall(r"\w+", c.lower()))
        score = len(q_terms & c_terms)
        if score > 0:
            scored.append((score, c))
    scored.sort(reverse=True)
    return [c for _, c in scored[:k]]


def _verify_numeric(atom: dict[str, Any], slug: str) -> dict[str, Any]:
    """Check if claim's numbers appear in retrieved Raw chunks (± tolerance)."""
    chunks = _fts_retrieve(slug, atom["claim"], k=5)
    claim_nums = _parse_number_with_unit(atom["claim"])
    if not claim_nums:
        return {"verdict": "inconclusive", "evidence": "no numbers parsed from claim", "confidence": "❓"}
    if not chunks:
        return {"verdict": "inconclusive", "evidence": "no supporting raw chunks found", "confidence": "❓"}
    matches = []
    for val, unit in claim_nums:
        matched_this_val = False
        for c in chunks:
            if matched_this_val:
                break
            chunk_nums = _parse_number_with_unit(c)
            for cv, cu in chunk_nums:
                # Units must match exactly (prevents spurious unitless matches)
                if unit != cu:
                    continue
                # Tolerance: 1% relative, or 0.1 absolute, whichever is larger
                tol = max(abs(val) * 0.01, 0.1)
                if abs(val - cv) <= tol:
                    matches.append({"claim": f"{val}{unit}", "source": f"{cv}{cu}",
                                    "chunk_preview": c[:120]})
                    matched_this_val = True
                    break
    if len(matches) == len(claim_nums):
        return {"verdict": "passed", "evidence": matches, "confidence": "✅"}
    if matches:
        return {"verdict": "inconclusive", "evidence": {"matched": matches, "total": len(claim_nums)}, "confidence": "⚠️"}
    return {"verdict": "failed", "evidence": f"no numeric match in {len(chunks)} chunks", "confidence": "❌"}


def _verify_symbolic(atom: dict[str, Any], _slug: str) -> dict[str, Any]:
    try:
        sympy = importlib.import_module("sympy")
    except ImportError:
        return {"verdict": "inconclusive", "evidence": "sympy not installed", "confidence": "❓"}
    # Expect claim of form "lhs == rhs" or parseable equation
    claim = atom["claim"]
    m = re.search(r"(.+?)\s*(?:=|==|equals)\s*(.+)", claim)
    if not m:
        return {"verdict": "inconclusive", "evidence": "could not parse equation", "confidence": "❓"}
    try:
        lhs = sympy.sympify(m.group(1).strip())
        rhs = sympy.sympify(m.group(2).strip())
        diff = sympy.simplify(lhs - rhs)
        if diff == 0:
            return {"verdict": "passed", "evidence": f"{lhs} = {rhs} verified", "confidence": "✅"}
        return {"verdict": "failed", "evidence": f"difference: {diff}", "confidence": "❌"}
    except Exception as e:
        return {"verdict": "inconclusive", "evidence": f"sympy error: {e}", "confidence": "❓"}


def _verify_citation(atom: dict[str, Any], _slug: str) -> dict[str, Any]:
    """Check a citation via arXiv (for arxiv DOIs) or OpenAlex.
    Requires returned title to overlap with expected title if provided (guards
    against API false-positives like OpenAlex sometimes returning unrelated works)."""
    doi = atom.get("doi")
    expected_title = atom.get("title") or atom["claim"]
    result = _openalex_check(doi, expected_title)
    if not result.get("found"):
        err = result.get("error", f"not found in {result.get('source', 'lookup')}")
        return {"verdict": "failed", "evidence": err, "confidence": "❌"}
    returned_title = result.get("title") or ""
    sim = _title_similarity(expected_title, returned_title)
    # If caller provided a specific title to match, require meaningful overlap.
    if atom.get("title") and sim < 0.2:
        return {
            "verdict": "failed",
            "evidence": (
                f"Title mismatch: expected '{expected_title}' but {result.get('source')} "
                f"returned '{returned_title}' (similarity {sim:.2f})"
            ),
            "confidence": "❌",
        }
    return {
        "verdict": "passed",
        "evidence": f"Found via {result.get('source')}: {returned_title} ({result.get('year')}) — {result.get('openalex_id')}",
        "confidence": "✅",
    }


def _verify_code(atom: dict[str, Any], _slug: str) -> dict[str, Any]:
    """Run the atom's code inside a --network=none Docker sandbox.

    Fails closed: with no Docker, the atom is marked inconclusive and the code
    never runs on the host.
    """
    code = atom.get("code") or ""
    if not code:
        return {"verdict": "inconclusive", "evidence": "no code provided", "confidence": "❓"}
    docker = shutil.which("docker")
    if not docker:
        return {
            "verdict": "inconclusive",
            "evidence": "skipped: no --network=none sandbox (docker not found); code not run on host",
            "confidence": "❓",
        }
    try:
        proc = subprocess.run(
            [docker, "run", "--rm", "-i", "--network=none", "--memory=256m",
             "--cpus=1", "python:3.12-slim", "python", "-c", code],
            capture_output=True, text=True, timeout=30,
        )
    except subprocess.TimeoutExpired:
        return {"verdict": "failed", "evidence": "timeout", "confidence": "❌"}
    if proc.returncode == 0:
        return {"verdict": "passed", "evidence": proc.stdout.strip()[:500], "confidence": "✅"}
    return {"verdict": "failed", "evidence": proc.stderr.strip()[:500], "confidence": "❌"}


VERIFIERS = {
    "numeric": _verify_numeric,
    "symbolic": _verify_symbolic,
    "citation": _verify_citation,
    "code": _verify_code,
}


def cmd_verify(args: argparse.Namespace) -> int:
    ensure_db()
    conn = db_connect()
    row = conn.execute("SELECT path FROM entries WHERE slug = ?", (args.slug,)).fetchone()
    if not row:
        print(f"ERROR: no entry: {args.slug}", file=sys.stderr)
        conn.close()
        return 2
    entry_path = Path(row["path"])
    conn.close()

    atoms_path = args.atoms or str(entry_path.parent / f"{args.slug}.atoms.json")
    if not Path(atoms_path).exists():
        print(f"ERROR: no atoms file at {atoms_path}.", file=sys.stderr)
        print("Extract atoms first (the host agent writes a JSON list of "
              "{atom_id, type, claim, doi?, code?} to that path).", file=sys.stderr)
        return 2
    atoms = json.loads(Path(atoms_path).read_text())
    if args.atom:
        atoms = [a for a in atoms if a["atom_id"] == args.atom]
        if not atoms:
            print(f"ERROR: atom {args.atom} not in {atoms_path}", file=sys.stderr)
            return 2

    log_dir = index_path("verifier-log", args.slug)
    log_dir.mkdir(parents=True, exist_ok=True)

    results = []
    for atom in atoms:
        verifier = VERIFIERS.get(atom.get("type"))
        if not verifier:
            result = {"verdict": "inconclusive", "evidence": f"unknown type: {atom.get('type')}", "confidence": "❓"}
        elif args.dry_run:
            result = {"verdict": "dry-run", "evidence": "skipped"}
        else:
            result = verifier(atom, args.slug)
        entry = {
            "atom_id": atom["atom_id"],
            "type": atom.get("type"),
            "claim": atom.get("claim"),
            "timestamp": now_iso(),
            **result,
        }
        (log_dir / f"{atom['atom_id']}.json").write_text(json.dumps(entry, indent=2, default=str))
        results.append(entry)
        print(f"  [{entry['verdict']:12s}] {atom['atom_id']}  ({atom.get('type')})  {atom.get('claim', '')[:80]}")

    # Roll up into entry frontmatter
    if not args.dry_run and not args.atom:
        passed = sum(1 for r in results if r["verdict"] == "passed")
        failed = sum(1 for r in results if r["verdict"] == "failed")
        inconclusive = sum(1 for r in results if r["verdict"] == "inconclusive")
        text = entry_path.read_text()
        fm, body = parse_frontmatter(text)
        fm["verification"] = {
            "run": now_iso(),
            "atoms": len(results),
            "passed": passed,
            "failed": failed,
            "inconclusive": inconclusive,
        }
        # Update confidence based on verification + corroboration
        corrob = int(fm.get("corroboration", 0))
        pass_rate = passed / max(len(results), 1)
        if corrob >= 2 and pass_rate >= 0.8:
            fm["confidence"] = "verified"
        elif corrob >= 1 and pass_rate >= 0.5:
            fm["confidence"] = "partial"
        else:
            fm["confidence"] = "inferred"
        entry_path.write_text(dump_frontmatter(fm, body))
        # Re-ingest to DB
        _reingest(entry_path)

    print(f"Verified {len(results)} atoms. Artifacts in {log_dir}")
    return 0


def _normalise_entry_frontmatter(fm: dict) -> dict:
    """Apply DB-safe defaults without rewriting the source markdown."""
    if not isinstance(fm, dict) or not fm.get("slug"):
        raise ValueError("entry missing slug in frontmatter")
    out = dict(fm)
    out.setdefault("created", today_iso())
    out.setdefault("reviewed", today_iso())
    out.setdefault("status", "evergreen")
    out.setdefault("workflow", "general")
    out.setdefault("confidence", "inferred")
    out.setdefault("corroboration", 0)
    for list_key, default in [
        ("topics", [top_level_topic(out["slug"])]),
        ("projects", []),
        ("tags", []),
        ("sources", []),
        ("related", []),
        ("inbound", []),
    ]:
        if out.get(list_key) is None:
            out[list_key] = default
        elif not isinstance(out.get(list_key), list):
            out[list_key] = [out[list_key]]
    return out


def _reingest(entry_path: Path) -> str:
    """Re-read an entry file and upsert into DB without touching filesystem."""
    text = entry_path.read_text()
    fm, body = parse_frontmatter(text)
    fm = _normalise_entry_frontmatter(fm)
    row = _entry_row(fm, body, entry_path, reindex=True)
    _index_row(row)
    return fm["slug"]


def _index_row(row: tuple) -> None:
    conn = db_connect()
    conn.execute(
        """
        INSERT INTO entries
          (slug, path, title, topics, projects, tags, sources, status, workflow,
           created, reviewed, topic_velocity, confidence, corroboration,
           tldr, notes, raw, verification, inbound)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(slug) DO UPDATE SET
          path=excluded.path,
          title=excluded.title,
          topics=excluded.topics,
          projects=excluded.projects,
          tags=excluded.tags,
          sources=excluded.sources,
          status=excluded.status,
          workflow=excluded.workflow,
          created=excluded.created,
          reviewed=excluded.reviewed,
          topic_velocity=excluded.topic_velocity,
          confidence=excluded.confidence,
          corroboration=excluded.corroboration,
          tldr=excluded.tldr,
          notes=excluded.notes,
          raw=excluded.raw,
          verification=excluded.verification,
          inbound=excluded.inbound
        """,
        row,
    )
    conn.commit()
    conn.close()


def cmd_reindex_entry(args: argparse.Namespace) -> int:
    entry_path = Path(args.file).resolve()
    try:
        fm, body = parse_frontmatter(entry_path.read_text(), fatal=False)
        fm = _normalise_entry_frontmatter(fm)
        row = _entry_row(fm, body, entry_path, reindex=True)
        ensure_db()
        _index_row(row)
    except (OSError, TypeError, ValueError) as exc:
        print(f"ERROR: cannot reindex entry: {exc}", file=sys.stderr)
        return 2
    return 0


def _topic_entry_paths() -> list[Path]:
    """Return canonical topic markdown paths under the configured content root."""
    topics_dir = content_path("topics")
    if not topics_dir.exists():
        return []
    return sorted(p for p in topics_dir.glob("*/*.md") if p.is_file())


def cmd_sync(args: argparse.Namespace) -> int:
    """Synchronize SQLite from canonical topic markdown without modifying entries."""
    ensure_layout()
    ensure_db()
    seen: list[str] = []
    seen_paths: dict[str, Path] = {}
    skipped: list[tuple[Path, str]] = []
    duplicates: list[tuple[str, Path, Path]] = []
    redirects = 0
    for entry_path in _topic_entry_paths():
        try:
            fm, body = parse_frontmatter(entry_path.read_text(), fatal=False)
            slug = fm.get("slug")
            if not slug:
                if fm.get("status") == "archived" and fm.get("redirect"):
                    redirects += 1
                    continue
                raise ValueError("entry missing slug in frontmatter")
            if slug in seen_paths:
                duplicates.append((slug, seen_paths[slug], entry_path))
                continue
            _index_row(_entry_row(_normalise_entry_frontmatter(fm), body, entry_path, reindex=True))
            seen.append(slug)
            seen_paths[slug] = entry_path
        except ValueError as e:
            skipped.append((entry_path, str(e)))
        except (OSError, KeyError, yaml.YAMLError) as e:
            skipped.append((entry_path, str(e)))

    pruned = 0
    if args.prune_missing:
        conn = db_connect()
        if seen:
            placeholders = ",".join("?" for _ in seen)
            pruned = conn.execute(
                f"DELETE FROM entries WHERE slug NOT IN ({placeholders})",  # nosec: parameterized IN-clause, values bound as params
                seen,
            ).rowcount
        else:
            print("WARN: no topic entries found; refusing to prune all DB rows", file=sys.stderr)
        conn.commit()
        conn.close()

    if not args.no_index:
        # Reuse the full index flow so indexes, managed symlinks, and linked projects refresh.
        cmd_index(argparse.Namespace())

    print(f"Synced topic entries: {len(set(seen))}")
    if redirects:
        print(f"Ignored redirect stubs: {redirects}")
    if duplicates:
        print(f"Duplicate slugs: {len(duplicates)}")
        for slug, first, duplicate in duplicates[:10]:
            print(f"  - {slug}: kept {first}; duplicate {duplicate}")
        if len(duplicates) > 10:
            print(f"  ... {len(duplicates) - 10} more")
    if pruned:
        print(f"Pruned missing DB rows: {pruned}")
    if skipped:
        print(f"Skipped files: {len(skipped)}")
        for path, reason in skipped[:10]:
            print(f"  - {path}: {reason}")
        if len(skipped) > 10:
            print(f"  ... {len(skipped) - 10} more")
    return 0


# ---------- quantitative analysis ----------

ANALYSIS_EXTS = {".csv", ".tsv", ".json", ".jsonl", ".sqlite", ".sqlite3", ".db"}


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _analysis_runs_dir() -> Path:
    p = index_path("analysis-runs")
    p.mkdir(parents=True, exist_ok=True)
    return p


def _analysis_input_type(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".csv":
        return "csv"
    if ext == ".tsv":
        return "tsv"
    if ext in (".json", ".jsonl"):
        return ext[1:]
    if ext in (".sqlite", ".sqlite3", ".db"):
        return "sqlite"
    return "unknown"


def _decimal_or_none(value: Any) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    text = str(value).strip()
    if not text:
        return None
    # Remove common visual separators but do not guess at percentages/currency.
    text = text.replace(",", "")
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _sample_rows(rows: list[dict[str, Any]], n: int) -> list[dict[str, Any]]:
    return rows[: max(n, 0)]


def _summarize_table_rows(rows: list[dict[str, Any]], sample_size: int = 5) -> dict[str, Any]:
    columns: list[str] = []
    seen: set[str] = set()
    for row in rows:
        for key in row.keys():
            if key not in seen:
                columns.append(key)
                seen.add(key)

    profile_cols: list[dict[str, Any]] = []
    for col in columns:
        values = [row.get(col) for row in rows]
        blanks = sum(1 for v in values if v is None or str(v).strip() == "")
        decimals: list[Decimal] = []
        for v in values:
            d = _decimal_or_none(v)
            if d is not None:
                decimals.append(d)
        nonblank = max(len(values) - blanks, 0)
        numeric_count = len(decimals)
        inferred_type = "number" if nonblank and numeric_count == nonblank else "mixed"
        if nonblank and numeric_count == 0:
            inferred_type = "text"
        if not nonblank:
            inferred_type = "empty"
        distinct_values = {str(v) for v in values if v is not None and str(v).strip() != ""}
        col_profile: dict[str, Any] = {
            "name": col,
            "inferred_type": inferred_type,
            "nonblank": nonblank,
            "blank": blanks,
            "distinct": len(distinct_values),
        }
        if decimals:
            total = sum(decimals, Decimal("0"))
            col_profile["numeric"] = {
                "count": numeric_count,
                "min": str(min(decimals)),
                "max": str(max(decimals)),
                "mean": str(total / Decimal(numeric_count)),
            }
        if 0 < len(distinct_values) <= 10:
            col_profile["values"] = sorted(distinct_values)[:10]
        profile_cols.append(col_profile)

    return {
        "row_count": len(rows),
        "columns": profile_cols,
        "sample_rows": _sample_rows(rows, sample_size),
    }


def _read_delimited_rows(path: Path, delimiter: str) -> list[dict[str, Any]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as f:
        reader = csv.DictReader(f, delimiter=delimiter)
        return [dict(row) for row in reader]


def _read_json_rows(path: Path) -> list[dict[str, Any]]:
    if path.suffix.lower() == ".jsonl":
        rows: list[dict[str, Any]] = []
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            obj = json.loads(line)
            rows.append(obj if isinstance(obj, dict) else {"value": obj})
        return rows
    data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    if isinstance(data, list):
        return [x if isinstance(x, dict) else {"value": x} for x in data]
    if isinstance(data, dict):
        for key in ("rows", "data", "items", "records"):
            maybe = data.get(key)
            if isinstance(maybe, list):
                return [x if isinstance(x, dict) else {"value": x} for x in maybe]
        return [data]
    return [{"value": data}]


def _profile_table_file(path: Path, sample_size: int = 5) -> dict[str, Any]:
    input_type = _analysis_input_type(path)
    if input_type == "csv":
        rows = _read_delimited_rows(path, ",")
    elif input_type == "tsv":
        rows = _read_delimited_rows(path, "\t")
    elif input_type in ("json", "jsonl"):
        rows = _read_json_rows(path)
    else:
        raise ValueError(f"unsupported table input type: {path.suffix}")
    profile = _summarize_table_rows(rows, sample_size=sample_size)
    profile.update({
        "path": str(path),
        "input_type": input_type,
        "sha256": _file_sha256(path),
    })
    return profile


def _profile_sqlite_db(path: Path, sample_size: int = 5) -> dict[str, Any]:
    uri = f"file:{path}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    tables = [
        dict(r) for r in conn.execute(
            "SELECT name, type, sql FROM sqlite_master "
            "WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    ]
    out_tables: list[dict[str, Any]] = []
    for table in tables:
        name = table["name"]
        quoted = '"' + name.replace('"', '""') + '"'
        row_count = conn.execute(f"SELECT COUNT(*) AS n FROM {quoted}").fetchone()["n"]  # nosec: identifier from sqlite_master, quote-escaped
        cols = [dict(r) for r in conn.execute(f"PRAGMA table_info({quoted})").fetchall()]
        fks = [dict(r) for r in conn.execute(f"PRAGMA foreign_key_list({quoted})").fetchall()]
        indexes = [dict(r) for r in conn.execute(f"PRAGMA index_list({quoted})").fetchall()]
        sample = [dict(r) for r in conn.execute(f"SELECT * FROM {quoted} LIMIT ?", (sample_size,)).fetchall()]  # nosec: identifier from sqlite_master, quote-escaped
        table_profile = {
            "name": name,
            "type": table["type"],
            "row_count": row_count,
            "schema_sql": table.get("sql"),
            "columns": [
                {
                    "name": c.get("name"),
                    "declared_type": c.get("type"),
                    "notnull": bool(c.get("notnull")),
                    "default": c.get("dflt_value"),
                    "primary_key_position": c.get("pk"),
                }
                for c in cols
            ],
            "foreign_keys": fks,
            "indexes": indexes,
            "sample_rows": sample,
        }
        if sample:
            table_profile["sample_profile"] = _summarize_table_rows(sample, sample_size=sample_size)
        out_tables.append(table_profile)
    conn.close()
    return {
        "path": str(path),
        "input_type": "sqlite",
        "sha256": _file_sha256(path),
        "tables": out_tables,
    }


def _profile_input(path: Path, sample_size: int = 5) -> dict[str, Any]:
    input_type = _analysis_input_type(path)
    if input_type == "sqlite":
        return _profile_sqlite_db(path, sample_size=sample_size)
    if input_type in ("csv", "tsv", "json", "jsonl"):
        return _profile_table_file(path, sample_size=sample_size)
    raise ValueError(f"unsupported input extension: {path.suffix}")


def _certainty_from_profile(profile: dict[str, Any]) -> tuple[str, list[str]]:
    reasons: list[str] = []
    input_type = profile.get("input_type")
    if input_type == "sqlite":
        tables = profile.get("tables") or []
        if not tables:
            return "Low", ["database has no user tables/views"]
        no_rows = [t["name"] for t in tables if int(t.get("row_count") or 0) == 0]
        no_pk = [
            t["name"] for t in tables
            if t.get("type") == "table" and not any(c.get("primary_key_position") for c in t.get("columns", []))
        ]
        if no_rows:
            reasons.append(f"empty tables/views: {', '.join(no_rows[:5])}")
        if no_pk:
            reasons.append(f"tables without primary keys: {', '.join(no_pk[:5])}")
        if reasons:
            return "Medium", reasons
        return "High", ["structured SQLite input with table schemas and row counts"]
    row_count = int(profile.get("row_count") or 0)
    columns = profile.get("columns") or []
    if row_count == 0:
        return "Low", ["input has zero rows"]
    if not columns:
        return "Low", ["input has no detected columns"]
    blank_heavy = [
        c["name"] for c in columns
        if row_count and (int(c.get("blank") or 0) / max(row_count, 1)) > 0.2
    ]
    mixed_cols = [c["name"] for c in columns if c.get("inferred_type") == "mixed"]
    if blank_heavy or mixed_cols:
        if blank_heavy:
            reasons.append(f">20% blanks in: {', '.join(blank_heavy[:5])}")
        if mixed_cols:
            reasons.append(f"mixed type columns: {', '.join(mixed_cols[:5])}")
        return "Medium", reasons
    return "High", ["structured table input with detected columns and no major profile warnings"]


def _analysis_script_text() -> str:
    """Return the generated stdlib-only analysis script."""
    return r'''#!/usr/bin/env python3
"""Generated by research.py analyze-plan.

Self-contained stdlib analysis runner. It reads analysis-plan.json, validates
declared inputs by sha256, profiles the inputs, and writes results.json plus
audit.md. It intentionally does not install packages, download code, or call
network APIs.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sqlite3
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def decimal_or_none(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip().replace(",", "")
    if not text:
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def summarize_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    columns: list[str] = []
    seen: set[str] = set()
    for row in rows:
        for key in row:
            if key not in seen:
                seen.add(key)
                columns.append(key)
    out_cols: list[dict[str, Any]] = []
    for col in columns:
        vals = [row.get(col) for row in rows]
        blanks = sum(1 for v in vals if v is None or str(v).strip() == "")
        nums = [d for d in (decimal_or_none(v) for v in vals) if d is not None]
        nonblank = len(vals) - blanks
        distinct = {str(v) for v in vals if v is not None and str(v).strip() != ""}
        inferred = "number" if nonblank and len(nums) == nonblank else "mixed"
        if nonblank and not nums:
            inferred = "text"
        if not nonblank:
            inferred = "empty"
        item: dict[str, Any] = {
            "name": col,
            "inferred_type": inferred,
            "nonblank": nonblank,
            "blank": blanks,
            "distinct": len(distinct),
        }
        if nums:
            item["numeric"] = {
                "count": len(nums),
                "min": str(min(nums)),
                "max": str(max(nums)),
                "sum": str(sum(nums, Decimal("0"))),
                "mean": str(sum(nums, Decimal("0")) / Decimal(len(nums))),
            }
        out_cols.append(item)
    return {"row_count": len(rows), "columns": out_cols, "sample_rows": rows[:5]}


def read_rows(path: Path, input_type: str) -> list[dict[str, Any]]:
    if input_type in ("csv", "tsv"):
        delim = "\t" if input_type == "tsv" else ","
        with path.open(newline="", encoding="utf-8-sig", errors="replace") as f:
            return [dict(r) for r in csv.DictReader(f, delimiter=delim)]
    if input_type == "jsonl":
        rows = []
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.strip():
                obj = json.loads(line)
                rows.append(obj if isinstance(obj, dict) else {"value": obj})
        return rows
    if input_type == "json":
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        if isinstance(data, list):
            return [x if isinstance(x, dict) else {"value": x} for x in data]
        if isinstance(data, dict):
            for key in ("rows", "data", "items", "records"):
                maybe = data.get(key)
                if isinstance(maybe, list):
                    return [x if isinstance(x, dict) else {"value": x} for x in maybe]
            return [data]
        return [{"value": data}]
    raise ValueError(f"unsupported table input type: {input_type}")


def profile_sqlite(path: Path) -> dict[str, Any]:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    tables = [dict(r) for r in conn.execute(
        "SELECT name, type, sql FROM sqlite_master WHERE type IN ('table', 'view') "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name"
    )]
    out = []
    for table in tables:
        name = table["name"]
        quoted = '"' + name.replace('"', '""') + '"'
        row_count = conn.execute(f"SELECT COUNT(*) AS n FROM {quoted}").fetchone()["n"]  # nosec: identifier from sqlite_master, quote-escaped
        cols = [dict(r) for r in conn.execute(f"PRAGMA table_info({quoted})")]
        fks = [dict(r) for r in conn.execute(f"PRAGMA foreign_key_list({quoted})")]
        indexes = [dict(r) for r in conn.execute(f"PRAGMA index_list({quoted})")]
        sample = [dict(r) for r in conn.execute(f"SELECT * FROM {quoted} LIMIT 5")]  # nosec: identifier from sqlite_master, quote-escaped
        out.append({
            "name": name,
            "type": table["type"],
            "row_count": row_count,
            "schema_sql": table.get("sql"),
            "columns": cols,
            "foreign_keys": fks,
            "indexes": indexes,
            "sample_rows": sample,
        })
    conn.close()
    return {"tables": out}


def certainty(profile: dict[str, Any], input_type: str) -> tuple[str, list[str]]:
    if input_type == "sqlite":
        tables = profile.get("tables") or []
        if not tables:
            return "Low", ["database has no user tables/views"]
        no_pk = [
            t["name"] for t in tables
            if t.get("type") == "table" and not any(c.get("pk") for c in t.get("columns", []))
        ]
        if no_pk:
            return "Medium", [f"tables without primary keys: {', '.join(no_pk[:5])}"]
        return "High", ["structured SQLite input; schema and row counts profiled"]
    rows = int(profile.get("row_count") or 0)
    if rows == 0:
        return "Low", ["input has zero rows"]
    cols = profile.get("columns") or []
    mixed = [c["name"] for c in cols if c.get("inferred_type") == "mixed"]
    if mixed:
        return "Medium", [f"mixed type columns: {', '.join(mixed[:5])}"]
    return "High", ["structured table input; deterministic stdlib profiling completed"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True)
    ap.add_argument("--out-dir", required=True)
    args = ap.parse_args()
    plan_path = Path(args.plan).resolve()
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    plan = json.loads(plan_path.read_text())
    findings = []
    validations = []
    for inp in plan.get("inputs", []):
        path = Path(inp["path"]).resolve()
        actual_sha = file_sha256(path)
        expected_sha = inp.get("sha256")
        validations.append({
            "name": f"sha256:{path.name}",
            "passed": expected_sha == actual_sha,
            "expected": expected_sha,
            "actual": actual_sha,
        })
        input_type = inp.get("input_type")
        if input_type == "sqlite":
            profile = profile_sqlite(path)
        else:
            rows = read_rows(path, input_type)
            profile = summarize_rows(rows)
        level, reasons = certainty(profile, input_type)
        if expected_sha != actual_sha:
            level = "Low"
            reasons.append("input hash validation failed; input changed after planning")
        findings.append({
            "input": str(path),
            "input_type": input_type,
            "profile": profile,
            "certainty": level,
            "certainty_reasons": reasons,
        })
    all_valid = all(v["passed"] for v in validations)
    result = {
        "question": plan.get("question"),
        "analysis_scope": "profiling_only",
        "question_answered": False,
        "status": "passed" if all_valid else "validation_failed",
        "validations": validations,
        "findings": findings,
        "limitations": plan.get("limitations", []),
    }
    (out_dir / "results.json").write_text(json.dumps(result, indent=2, default=str) + "\n")
    lines = [
        "# Analysis Audit\n\n",
        f"Question: {plan.get('question') or 'unspecified'}\n\n",
        f"Status: {result['status']} (input checks only; custom question unanswered)\n\n",
        "## Findings\n\n",
    ]
    for f in findings:
        lines.append(f"- `{f['input']}` ({f['input_type']}): certainty **{f['certainty']}** — {', '.join(f['certainty_reasons'])}\n")
    lines.append("\n## Validations\n\n")
    for v in validations:
        lines.append(f"- {v['name']}: {'passed' if v['passed'] else 'failed'}\n")
    if plan.get("limitations"):
        lines.append("\n## Limitations\n\n")
        for item in plan["limitations"]:
            lines.append(f"- {item}\n")
    (out_dir / "audit.md").write_text("".join(lines))
    print(out_dir / "results.json")
    print(out_dir / "audit.md")
    return 0 if all_valid else 2


if __name__ == "__main__":
    raise SystemExit(main())
'''


def cmd_table_profile(args: argparse.Namespace) -> int:
    path = Path(args.input).expanduser().resolve()
    if not path.exists() or not path.is_file():
        print(f"ERROR: table input not found: {path}", file=sys.stderr)
        return 2
    try:
        profile = _profile_table_file(path, sample_size=args.sample)
    except (OSError, json.JSONDecodeError, csv.Error, ValueError) as e:
        print(f"ERROR: could not profile table: {e}", file=sys.stderr)
        return 2
    if args.output:
        out = Path(args.output).expanduser().resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(profile, indent=2, default=str) + "\n")
        print(out)
    else:
        print(json.dumps(profile, indent=2, default=str))
    return 0


def cmd_db_profile(args: argparse.Namespace) -> int:
    path = Path(args.db).expanduser().resolve()
    if not path.exists() or not path.is_file():
        print(f"ERROR: database not found: {path}", file=sys.stderr)
        return 2
    try:
        profile = _profile_sqlite_db(path, sample_size=args.sample)
    except sqlite3.Error as e:
        print(f"ERROR: could not profile SQLite database: {e}", file=sys.stderr)
        return 2
    if args.output:
        out = Path(args.output).expanduser().resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(profile, indent=2, default=str) + "\n")
        print(out)
    else:
        print(json.dumps(profile, indent=2, default=str))
    return 0


def cmd_analyze_plan(args: argparse.Namespace) -> int:
    ensure_layout()
    inputs = [Path(p).expanduser().resolve() for p in args.input]
    missing = [str(p) for p in inputs if not p.exists() or not p.is_file()]
    if missing:
        print(f"ERROR: missing input(s): {', '.join(missing)}", file=sys.stderr)
        return 2
    run_name = args.name or _slugify(args.question or "analysis")
    stamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    run_dir = Path(args.out_dir).expanduser().resolve() if args.out_dir else _analysis_runs_dir() / f"{stamp}-{run_name}"
    run_dir.mkdir(parents=True, exist_ok=True)

    profiled_inputs: list[dict[str, Any]] = []
    limitations = [
        "Generated script performs deterministic profiling only until metric formulas or SQL are added to the plan.",
        "Certainty reflects input structure and validation status, not external source credibility.",
    ]
    for path in inputs:
        try:
            profile = _profile_input(path, sample_size=args.sample)
        except (OSError, json.JSONDecodeError, csv.Error, sqlite3.Error, ValueError) as e:
            print(f"ERROR: could not profile {path}: {e}", file=sys.stderr)
            return 2
        level, reasons = _certainty_from_profile(profile)
        profiled_inputs.append({
            "path": str(path),
            "input_type": profile["input_type"],
            "sha256": profile["sha256"],
            "profile_path": str(run_dir / f"{path.stem}.profile.json"),
            "profile": profile,
            "initial_certainty": level,
            "certainty_reasons": reasons,
        })
        Path(profiled_inputs[-1]["profile_path"]).write_text(json.dumps(profile, indent=2, default=str) + "\n")

    plan = {
        "question": args.question,
        "created": now_iso(),
        "workflow": "quantitative-analysis",
        "inputs": [
            {
                "path": p["path"],
                "input_type": p["input_type"],
                "sha256": p["sha256"],
                "profile_path": p["profile_path"],
                "initial_certainty": p["initial_certainty"],
                "certainty_reasons": p["certainty_reasons"],
            }
            for p in profiled_inputs
        ],
        "metrics": [],
        "validations": [
            "input sha256 must match the profiled file",
            "row counts and schemas should be reviewed before interpreting calculations",
        ],
        "certainty_rubric": {
            "High": "structured input, known schema, deterministic calculation, validations pass",
            "Medium": "some assumptions or partial validation, but data is usable",
            "Low": "ambiguous grain/schema, extraction risk, failed validation, or missing critical data",
        },
        "limitations": limitations,
        "script": str(run_dir / "analysis.py"),
        "plan_json": str(run_dir / "analysis-plan.json"),
    }
    yaml_path = run_dir / "analysis-plan.yaml"
    json_path = run_dir / "analysis-plan.json"
    script_path = run_dir / "analysis.py"
    script_path.write_text(_analysis_script_text())
    script_path.chmod(0o700)
    plan["script_sha256"] = _file_sha256(script_path)
    yaml_path.write_text(yaml.safe_dump(plan, sort_keys=False, allow_unicode=True))
    json_path.write_text(json.dumps(plan, indent=2, default=str) + "\n")

    print(f"Analysis plan: {yaml_path}")
    print(f"Plan JSON:     {json_path}")
    print(f"Script:        {script_path}")
    print("Next: python research.py analyze-run --plan " + str(yaml_path))
    return 0


def cmd_analyze_run(args: argparse.Namespace) -> int:
    plan_path = Path(args.plan).expanduser().resolve()
    if not plan_path.exists():
        print(f"ERROR: plan not found: {plan_path}", file=sys.stderr)
        return 2
    try:
        plan = yaml.safe_load(plan_path.read_text()) or {}
    except yaml.YAMLError as e:
        print(f"ERROR: invalid plan YAML: {e}", file=sys.stderr)
        return 2
    run_dir = plan_path.parent
    script_path = Path(plan.get("script") or run_dir / "analysis.py").expanduser().resolve()
    json_path = Path(plan.get("plan_json") or run_dir / "analysis-plan.json").expanduser().resolve()
    if not script_path.exists():
        print(f"ERROR: analysis script not found: {script_path}", file=sys.stderr)
        return 2
    expected_script_hash = plan.get("script_sha256")
    if expected_script_hash and not args.allow_modified_script:
        actual_script_hash = _file_sha256(script_path)
        if actual_script_hash != expected_script_hash:
            print("ERROR: analysis script hash differs from analysis-plan.yaml.", file=sys.stderr)
            print(f"  Expected: {expected_script_hash}", file=sys.stderr)
            print(f"  Actual:   {actual_script_hash}", file=sys.stderr)
            print("Review the script, then rerun with --allow-modified-script if this edit is intentional.", file=sys.stderr)
            return 2
    if not json_path.exists():
        json_path.write_text(json.dumps(plan, indent=2, default=str) + "\n")
    proc = subprocess.run(
        [sys.executable, str(script_path), "--plan", str(json_path), "--out-dir", str(run_dir)],
        cwd=str(run_dir),
        capture_output=True,
        text=True,
        timeout=args.timeout,
    )
    if proc.stdout:
        sys.stdout.write(proc.stdout)
    if proc.stderr:
        sys.stderr.write(proc.stderr)
    if proc.returncode != 0:
        print(f"ERROR: analysis failed with exit code {proc.returncode}", file=sys.stderr)
        return proc.returncode
    print(f"Analysis artifacts: {run_dir}")
    return 0


# ---------- audit, sources, calculations, and run contracts ----------

TRUST_DIMENSIONS = {
    "citation_grounding",
    "uncertainty_calibration",
    "correction_behavior",
    "declared_opinion_bias_framing",
    "unsupported_absolute_language",
    "nuance",
    "discrepancy_history",
}


def _source_plan(requests: list, root: Path, conn: sqlite3.Connection | None) -> dict:
    """Plan one capture per compatible source, keeping every consumer and locator."""
    if not _ep_list(requests, "requests"):
        raise ValueError("at least one request required")
    groups, reuse, checked = {}, {}, {}
    for item in requests:
        _ep_fields(item, {"task", "url", "scope", "locator", "since"}, "source request",
                   {"observation", "capture"})
        if not all(_ep_text(value) for value in item.values()):
            raise ValueError("source request fields must be nonempty strings")
        parsed = urllib.parse.urlsplit(item["url"])
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("use credential-free source URLs")
        url = _canonical_source_url(item["url"])
        since = datetime.fromisoformat(_validate_iso_date(item["since"], "since", timezone_required=True)
                                       .replace("Z", "+00:00"))
        scope, locator, task = item["scope"], item["locator"], item["task"]
        group = groups.setdefault((url, scope, since), {})
        entry = group.setdefault(locator, {"tasks": [], "candidates": []})
        if task not in entry["tasks"]:
            entry["tasks"].append(task)
        if ("capture" in item) != ("observation" in item):
            raise ValueError("supply observation and capture together")
        if "observation" not in item:
            continue
        # A plan explicitly authorizes a retained file inside its own directory.
        path = _evaluation_file(root, root, item["capture"])
        oid = item["observation"]
        if oid not in checked:
            checked[oid] = None if conn is None else conn.execute(
                """SELECT s.canonical_url,o.captured_at,o.content_hash,o.locator,o.raw_ref
                   FROM source_observations o JOIN sources s USING(source_id)
                   WHERE o.observation_id=? AND o.status='captured'""", (oid,)).fetchone()
        row = checked[oid]
        if (row and path.is_file() and row["canonical_url"] == url and row["locator"] == locator
                and row["raw_ref"] and Path(row["raw_ref"]).is_absolute()
                and Path(row["raw_ref"]).resolve() == path
                and since <= datetime.fromisoformat(row["captured_at"].replace("Z", "+00:00"))
                <= datetime.now(since.tzinfo)):
            entry["candidates"].append((oid, path))

    reads, captures = {}, []
    for (url, scope, since), locators in groups.items():
        needs = []
        for locator, entry in locators.items():
            for oid, path in entry["candidates"]:
                if path not in reads:
                    reads[path] = "sha256:" + _file_sha256(path)
                if reads[path] == checked[oid]["content_hash"]:
                    key = (oid, scope)
                    hit = reuse.setdefault(key, dict(observation=oid, scope=scope, locator=locator,
                                                     capture=str(path.relative_to(root)), tasks=[]))
                    hit["tasks"].extend(t for t in entry["tasks"] if t not in hit["tasks"])
                    break
            else:
                needs.append({"locator": locator, "tasks": entry["tasks"]})
        if needs:
            captures.append(dict(url=url, scope=scope, since=since.isoformat(),
                                 owner=needs[0]["tasks"][0], needs=needs))
    return {"requests": len(requests), "files_checked": len(reads),
            "reuse": list(reuse.values()), "collect": captures}


def cmd_source_plan(args: argparse.Namespace) -> int:
    path = Path(args.file).expanduser().resolve()
    conn = None
    try:
        requests = _ep_json(path.read_text(encoding="utf-8"))
        if DB_PATH.is_file():
            conn = sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)
            conn.row_factory = sqlite3.Row
        print(json.dumps(_source_plan(requests, path.parent, conn), ensure_ascii=False))
        return 0
    except (OSError, sqlite3.Error, TypeError, ValueError, RecursionError) as exc:
        print(f"ERROR: invalid source plan: {exc}", file=sys.stderr)
        return 2
    finally:
        if conn is not None:
            conn.close()


def cmd_source_record(args: argparse.Namespace) -> int:
    ensure_layout()
    ensure_db()
    path = Path(args.manifest).expanduser().resolve()
    try:
        manifest = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: invalid source manifest: {exc}", file=sys.stderr)
        return 2
    if not isinstance(manifest, dict) or not manifest.get("url"):
        print("ERROR: source manifest requires an absolute url", file=sys.stderr)
        return 2
    if not manifest.get("content_hash") and not manifest.get("content_hash_unknown_reason"):
        print("ERROR: source manifest requires content_hash or content_hash_unknown_reason", file=sys.stderr)
        return 2
    try:
        _validate_hash_ref(manifest.get("content_hash"), "content_hash")
        _validate_hash_ref(manifest.get("normalized_hash"), "normalized_hash")
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if not (manifest.get("published_at") or manifest.get("published") or manifest.get("published_at_unknown_reason")):
        print("ERROR: source manifest requires published_at or published_at_unknown_reason", file=sys.stderr)
        return 2
    if not (manifest.get("locator") or manifest.get("locator_unknown_reason")):
        print("ERROR: source manifest requires locator or locator_unknown_reason", file=sys.stderr)
        return 2
    actor = _actor_from_args(args)
    run_id = str(args.run_id or manifest.get("run_id") or os.environ.get("RESEARCH_RUN_ID") or _new_id("run"))
    entry_slug = str(args.entry_slug or manifest.get("entry_slug") or "")
    conn = db_connect()
    try:
        with conn:
            _ensure_run(conn, run_id, actor, objective="source capture")
            observations = _record_sources_for_entry(
                conn,
                sources=[manifest],
                run_id=run_id,
                entry_slug=entry_slug,
            )
            if not observations:
                raise ValueError("manifest URL could not be normalized")
            if entry_slug:
                _record_entry_graph(
                    conn,
                    slug=entry_slug,
                    title=entry_slug,
                    run_id=run_id,
                    observation_ids=observations,
                )
            _append_event(
                conn,
                event_type="source.observed",
                run_id=run_id,
                actor_type=actor["actor_type"],
                actor_id=actor["actor_id"],
                payload={"observation_id": observations[0], "entry_slug": entry_slug},
                actor_snapshot=actor,
            )
    except (ValueError, sqlite3.Error) as exc:
        print(f"ERROR: source record failed: {exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    print(json.dumps({"run_id": run_id, "observation_id": observations[0]}, indent=2))
    return 0


def _source_ledger_rows(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT s.source_id, s.canonical_url, s.domain, s.source_kind, s.name,
               MAX(o.published_at) AS published_at,
               CASE WHEN MIN(o.captured_at)='0001-01-01T00:00:00Z'
                    THEN 'unknown' ELSE MIN(o.captured_at) END AS first_captured_at,
               CASE WHEN MAX(o.captured_at)='0001-01-01T00:00:00Z'
                    THEN 'unknown' ELSE MAX(o.captured_at) END AS last_captured_at,
               COUNT(DISTINCT o.observation_id) AS capture_count,
               COUNT(DISTINCT o.run_id) AS run_count,
               COUNT(DISTINCT NULLIF(o.entry_slug, '')) AS entry_count
        FROM sources s
        LEFT JOIN source_observations o ON o.source_id = s.source_id
        GROUP BY s.source_id
        ORDER BY last_captured_at DESC, s.canonical_url
        """
    ).fetchall()


def _write_source_indexes(conn: sqlite3.Connection) -> list[Path]:
    rows = _source_ledger_rows(conn)
    outputs: list[Path] = []
    ledger = content_path("SOURCE-LEDGER.md")
    lines = [
        "# Research Source Ledger\n\n",
        f"Generated: {now_iso()}\n\n",
        "| Source | Domain | Latest publication | First captured | Last captured | Runs | Entries |\n",
        "|---|---|---|---:|---:|---:|---:|\n",
    ]
    for row in rows:
        label = row["name"] or row["canonical_url"]
        lines.append(
            f"| [{label}]({row['canonical_url']}) | {row['domain']} | "
            f"{row['published_at'] or 'unknown'} | {row['first_captured_at'] or ''} | {row['last_captured_at'] or ''} | "
            f"{row['run_count']} | {row['entry_count']} |\n"
        )
    ledger.write_text("".join(lines))
    outputs.append(ledger)

    projects: dict[str, list[sqlite3.Row]] = {}
    for row in conn.execute("SELECT slug, title, path, projects FROM entries ORDER BY title"):
        for project in json.loads(row["projects"] or "[]"):
            projects.setdefault(str(project), []).append(row)
    for project, entries in projects.items():
        project_dir = content_path("projects", project)
        project_dir.mkdir(parents=True, exist_ok=True)
        index = project_dir / "INDEX.md"
        project_lines = [f"# {project} research index\n\n", f"Generated: {now_iso()}\n\n"]
        for entry in entries:
            project_lines.append(f"- [{entry['title'] or entry['slug']}]({Path(entry['path']).name})\n")
        index.write_text("".join(project_lines))
        outputs.append(index)
    return outputs


def cmd_source_index(args: argparse.Namespace) -> int:
    ensure_layout()
    ensure_db()
    conn = db_connect()
    with conn:
        outputs = _write_source_indexes(conn)
    conn.close()
    for path in outputs:
        print(path)
    return 0


def cmd_legacy_source_import(args: argparse.Namespace) -> int:
    """Normalize historical entry source lists without inventing missing provenance."""
    ensure_layout()
    ensure_db()
    conn = db_connect()
    rows = conn.execute("SELECT slug, title, sources FROM entries ORDER BY slug").fetchall()
    planned_entries = 0
    planned_sources = 0
    imported_entries = 0
    imported_observations = 0
    skipped_sources = 0
    skipped_reasons: list[dict[str, str]] = []
    actor = {
        "actor_type": "migration",
        "actor_id": "legacy-source-import",
        "host": "unknown",
        "session_id": "unknown",
        "tool_version": "legacy-import-v1",
    }
    try:
        with conn:
            for row in rows:
                raw_sources = json.loads(row["sources"] or "[]")
                candidates: list[dict[str, Any]] = []
                for raw in raw_sources:
                    if not isinstance(raw, (str, dict)):
                        skipped_sources += 1
                        skipped_reasons.append({"entry_slug": row["slug"], "reason": "source is not a string or object"})
                        continue
                    source: dict[str, Any] = {"url": raw} if isinstance(raw, str) else dict(raw)
                    if not (source.get("url") or source.get("source_url")):
                        continue
                    raw_url = str(source.get("url") or source.get("source_url"))
                    if Path(raw_url).is_absolute() and not urllib.parse.urlsplit(raw_url).scheme:
                        source["url"] = Path(raw_url).resolve().as_uri()
                    raw_captured = source.get("captured_at") or source.get("captured")
                    if raw_captured:
                        try:
                            _validate_iso_date(raw_captured, "captured_at", timezone_required=True)
                        except ValueError:
                            source["legacy_captured_at_raw"] = raw_captured
                            source["captured_at"] = "0001-01-01T00:00:00Z"
                        else:
                            source["captured_at"] = raw_captured
                    else:
                        source["captured_at"] = "0001-01-01T00:00:00Z"
                    if source["captured_at"] == "0001-01-01T00:00:00Z":
                        source.setdefault("captured_at_unknown_reason", "not retained in historical entry or lacked timezone")
                    if source.get("content_hash"):
                        try:
                            _validate_hash_ref(source.get("content_hash"), "content_hash")
                        except ValueError:
                            source["legacy_content_hash_raw"] = source.pop("content_hash")
                    if not source.get("content_hash"):
                        source.setdefault("content_hash_unknown_reason", "not retained in historical entry")
                    source.setdefault("published_at_unknown_reason", "not retained in historical entry")
                    source.setdefault("capture_method", "legacy-entry-import")
                    source.setdefault("status", "legacy-provenance-unknown")
                    source.setdefault("legacy_import", True)
                    try:
                        canonical_url = _canonical_source_url(str(source.get("url") or source.get("source_url")))
                    except ValueError as exc:
                        skipped_sources += 1
                        skipped_reasons.append({"entry_slug": row["slug"], "reason": str(exc)})
                        continue
                    source_id = "src-" + _sha256_text(canonical_url)[:32]
                    already_normalized = conn.execute(
                        "SELECT 1 FROM source_observations WHERE entry_slug=? AND source_id=? LIMIT 1",
                        (row["slug"], source_id),
                    ).fetchone()
                    if not already_normalized:
                        candidates.append(source)
                if not candidates:
                    continue
                planned_entries += 1
                planned_sources += len(candidates)
                if not args.apply:
                    continue
                run_id = "legacy-" + _sha256_text(str(row["slug"]))[:24]
                _ensure_run(
                    conn,
                    run_id,
                    actor,
                    objective=f"Import historical source metadata for {row['slug']}",
                    outcome="normalized source ledger with unknown provenance preserved",
                )
                observation_ids = _record_sources_for_entry(
                    conn,
                    sources=candidates,
                    run_id=run_id,
                    entry_slug=str(row["slug"]),
                )
                _record_entry_graph(
                    conn,
                    slug=str(row["slug"]),
                    title=str(row["title"] or row["slug"]),
                    run_id=run_id,
                    observation_ids=observation_ids,
                )
                _append_event(
                    conn,
                    event_type="legacy.sources_imported",
                    run_id=run_id,
                    actor_type=actor["actor_type"],
                    actor_id=actor["actor_id"],
                    payload={
                        "entry_slug": row["slug"],
                        "source_observation_ids": observation_ids,
                        "provenance_status": "unknown",
                    },
                    actor_snapshot=actor,
                )
                imported_entries += 1
                imported_observations += len(observation_ids)
            if args.apply:
                _write_source_indexes(conn)
    except (ValueError, sqlite3.Error) as exc:
        print(f"ERROR: legacy source import failed: {exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    result = {
        "mode": "apply" if args.apply else "dry-run",
        "planned_entries": planned_entries,
        "planned_sources": planned_sources,
        "imported_entries": imported_entries,
        "imported_observations": imported_observations,
        "skipped_sources": skipped_sources,
        "skipped_reason_samples": skipped_reasons[:20],
    }
    print(json.dumps(result, indent=2))
    return 0


def cmd_trust_record(args: argparse.Namespace) -> int:
    ensure_layout()
    ensure_db()
    path = Path(args.manifest).expanduser().resolve()
    try:
        manifest = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: invalid trust manifest: {exc}", file=sys.stderr)
        return 2
    subject = manifest.get("subject") or {}
    observations = manifest.get("observations") or []
    run_id = str(args.run_id or manifest.get("run_id") or "")
    errors: list[str] = []
    if not run_id:
        errors.append("missing run_id")
    if not subject.get("kind") or not subject.get("canonical_key"):
        errors.append("subject requires kind and canonical_key")
    if not manifest.get("topic_key"):
        errors.append("missing topic_key")
    if not observations:
        errors.append("observations must be non-empty")
    for item in observations:
        if item.get("dimension") not in TRUST_DIMENSIONS:
            errors.append(f"unsupported trust dimension: {item.get('dimension')}")
        if not item.get("rating") or not item.get("rationale"):
            errors.append("each trust observation requires rating and rationale")
    if errors:
        print(json.dumps({"status": "invalid", "errors": errors}, indent=2))
        return 2
    actor = _actor_from_args(args)
    conn = db_connect()
    ids: list[str] = []
    try:
        with conn:
            _ensure_run(conn, run_id, actor, objective="source trust observation")
            subject_id = _graph_entity(
                conn,
                kind=str(subject["kind"]),
                canonical_key=str(subject["canonical_key"]),
                label=str(subject.get("label") or subject["canonical_key"]),
                properties=subject.get("properties") or {},
            )
            for item in observations:
                trust_id = _new_id("trust")
                evidence_id = item.get("evidence_observation_id")
                if evidence_id and not conn.execute("SELECT 1 FROM source_observations WHERE observation_id=?", (evidence_id,)).fetchone():
                    raise ValueError(f"unknown evidence_observation_id: {evidence_id}")
                conn.execute(
                    """
                    INSERT INTO trust_observations
                      (trust_observation_id, subject_id, run_id, topic_key, observed_at,
                       dimension, rating, rationale, evidence_observation_id, formula_version)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        trust_id, subject_id, run_id, str(manifest["topic_key"]), now_iso(),
                        str(item["dimension"]), str(item["rating"]), str(item["rationale"]),
                        evidence_id, str(item.get("formula_version") or "observation-v1"),
                    ),
                )
                ids.append(trust_id)
            _append_event(
                conn,
                event_type="trust.observed",
                run_id=run_id,
                actor_type=actor["actor_type"],
                actor_id=actor["actor_id"],
                payload={"subject_id": subject_id, "topic_key": manifest["topic_key"], "trust_observation_ids": ids},
                actor_snapshot=actor,
            )
    except (ValueError, sqlite3.Error) as exc:
        print(f"ERROR: trust record failed: {exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    print(json.dumps({"status": "recorded", "trust_observation_ids": ids}, indent=2))
    return 0


def _mermaid_label(value: Any) -> str:
    """Encode user/source text inside a quoted Mermaid label."""
    return (str(value).replace("&", "&amp;").replace('"', "&quot;")
            .replace("<", "&lt;").replace(">", "&gt;")
            .replace("`", "&#96;").replace("\n", " ").replace("\r", " "))


def cmd_graph_export(args: argparse.Namespace) -> int:
    ensure_layout()
    ensure_db()
    conn = db_connect()
    params: list[Any] = []
    where = ""
    if args.run_id:
        where = " WHERE e.run_id=?"
        params.append(args.run_id)
    rows = conn.execute(
        """
        SELECT e.edge_id, e.predicate, e.run_id, e.observed_at, e.status, e.evidence_observation_id, e.locator, e.confidence,
               s.entity_id AS subject_id, s.kind AS subject_kind, s.label AS subject_label,
               o.entity_id AS object_id, o.kind AS object_kind, o.label AS object_label
        FROM graph_edges e
        JOIN graph_entities s ON s.entity_id=e.subject_id
        JOIN graph_entities o ON o.entity_id=e.object_id
        """ + where + " ORDER BY e.observed_at, e.edge_id",
        params,
    ).fetchall()
    trust_where = " WHERE t.run_id=?" if args.run_id else ""
    trust_rows = conn.execute(
        """
        SELECT t.*, e.kind AS subject_kind, e.label AS subject_label
        FROM trust_observations t JOIN graph_entities e ON e.entity_id=t.subject_id
        """ + trust_where + " ORDER BY t.observed_at, t.trust_observation_id",
        params,
    ).fetchall()
    discrepancy_where = " WHERE run_id=?" if args.run_id else ""
    discrepancy_rows = conn.execute(
        "SELECT * FROM discrepancies" + discrepancy_where + " ORDER BY first_seen_at, discrepancy_id",
        params,
    ).fetchall()
    traversal_where = " WHERE run_id=?" if args.run_id else ""
    traversal_rows = conn.execute(
        "SELECT * FROM traversal_links" + traversal_where + " ORDER BY depth, discovery_order, traversal_link_id",
        params,
    ).fetchall()
    revision_where = " WHERE run_id=? AND change_from_observation_id IS NOT NULL" if args.run_id else " WHERE change_from_observation_id IS NOT NULL"
    revision_rows = conn.execute(
        """
        SELECT observation_id, change_from_observation_id, source_id, run_id,
               captured_at, published_at, modified_at, locator
        FROM source_observations
        """ + revision_where + " ORDER BY captured_at, observation_id",
        params,
    ).fetchall()
    observation_where = " WHERE o.run_id=?" if args.run_id else ""
    observation_rows = conn.execute(
        """
        SELECT o.observation_id, o.source_id, s.canonical_url, o.run_id,
               o.entry_slug, o.published_at, o.modified_at, o.captured_at,
               o.content_hash, o.normalized_hash, o.capture_method, o.extractor,
               o.extractor_version, o.locator, o.raw_ref, o.status,
               o.change_from_observation_id
        FROM source_observations o JOIN sources s ON s.source_id=o.source_id
        """ + observation_where + " ORDER BY o.captured_at, o.observation_id",
        params,
    ).fetchall()
    calculation_where = " WHERE run_id=?" if args.run_id else ""
    calculation_rows = conn.execute(
        "SELECT * FROM calculation_receipts" + calculation_where + " ORDER BY created_at, receipt_id", params
    ).fetchall()
    calculations = []
    rows = [dict(row) for row in rows]
    numeric_labels = {}
    quantity_entities = []
    for raw in calculation_rows:
        calc = dict(raw)
        for field in ("inputs", "assumptions", "checks"):
            calc[field] = json.loads(calc.pop(field + "_json"))
        calculations.append(calc)
        calc_id = "ent-" + _sha256_text("calculation:" + calc["receipt_id"])[:32]
        value = calc["result_text"] if calc["result_text"] is not None else "unavailable"
        numeric_labels[calc_id] = (
            f"calculation: {calc['claim_id']} = {value} {calc['unit']} [{calc['status']}]"
            f"; formula: {calc['formula']}; denominator: {calc['denominator']}; grain: {calc['grain']}"
        )
        for index, item in enumerate(calc["inputs"]):
            input_id = "num_" + _sha256_text(f"{calc['receipt_id']}:{index}")[:32]
            label = f"{item.get('name', 'input')} = {item.get('value', 'unavailable')}"
            if item.get("unit"):
                label += f" {item['unit']}"
            numeric_labels[input_id] = "input: " + label
            quantity_entities.append({"entity_id": input_id, "kind": "quantity", "canonical_key": f"{calc['receipt_id']}:{index}", "label": label, "properties": item})
            common = {"run_id": calc["run_id"], "observed_at": calc["created_at"], "status": calc["status"]}
            rows.append({**common, "edge_id": input_id + "_used", "predicate": "usedValue",
                         "subject_id": calc_id, "subject_kind": "calculation", "subject_label": calc["receipt_id"],
                         "object_id": input_id, "object_kind": "quantity", "object_label": label})
            observation = item.get("source_observation_id")
            if observation:
                rows.append({**common, "edge_id": input_id + "_source", "predicate": "wasDerivedFrom",
                             "subject_id": input_id, "subject_kind": "quantity", "subject_label": label,
                             "object_id": "ent-" + _sha256_text("observation:" + observation)[:32],
                             "object_kind": "observation", "object_label": observation})
        if calc["correction_of_receipt_id"]:
            previous_id = "ent-" + _sha256_text("calculation:" + calc["correction_of_receipt_id"])[:32]
            rows.append({"edge_id": calc_id + "_correction", "predicate": "corrects",
                         "run_id": calc["run_id"], "observed_at": calc["created_at"], "status": calc["status"],
                         "subject_id": calc_id, "subject_kind": "calculation", "subject_label": calc["receipt_id"],
                         "object_id": previous_id, "object_kind": "calculation", "object_label": calc["correction_of_receipt_id"]})
    referenced_ids = {row[side] for row in rows for side in ("subject_id", "object_id")}
    entities = [dict(row) for row in conn.execute("SELECT * FROM graph_entities") if row["entity_id"] in referenced_ids]
    for entity in entities:
        entity["properties"] = json.loads(entity.pop("properties_json"))
    entities.extend(quantity_entities)
    conn.close()
    output = Path(args.output).expanduser().resolve() if args.output else content_path("graphs", "research-graph.md")
    output.parent.mkdir(parents=True, exist_ok=True)
    if args.format == "json":
        output.write_text(
            json.dumps(
                {
                    "generated_at": now_iso(),
                    "run_id": args.run_id,
                    "edges": rows,
                    "entities": entities,
                    "calculations": calculations,
                    "numeric_labels": numeric_labels,
                    "trust_observations": [dict(row) for row in trust_rows],
                    "discrepancies": [dict(row) for row in discrepancy_rows],
                    "source_revisions": [dict(row) for row in revision_rows],
                    "source_observations": [dict(row) for row in observation_rows],
                    "traversal_links": [dict(row) for row in traversal_rows],
                },
                indent=2,
                ensure_ascii=False,
            ) + "\n"
        )
    else:
        labels: dict[str, str] = {}
        lines = ["# Research dependency graph\n\n", f"Generated: {now_iso()}\n\n", "```mermaid\nflowchart LR\n"]
        for row in rows:
            labels[row["subject_id"]] = f"{row['subject_kind']}: {row['subject_label']}"
            labels[row["object_id"]] = f"{row['object_kind']}: {row['object_label']}"
        labels.update(numeric_labels)
        for entity_id, label in sorted(labels.items()):
            safe_label = _mermaid_label(label)
            lines.append(f"  {entity_id.replace('-', '_')}[\"{safe_label}\"]\n")
        for row in rows:
            lines.append(
                f"  {row['subject_id'].replace('-', '_')} -->|{row['predicate']}| {row['object_id'].replace('-', '_')}\n"
            )
        for row in trust_rows:
            trust_node = row["trust_observation_id"].replace("-", "_")
            safe = f"trust {row['dimension']}: {row['rating']} ({row['observed_at']})".replace('"', "'")
            lines.append(f"  {trust_node}[\"{safe}\"]\n")
            lines.append(f"  {row['subject_id'].replace('-', '_')} -.->|assessedBy| {trust_node}\n")
        for row in discrepancy_rows:
            left = "ent_" + _sha256_text(f"claim:{row['run_id']}:{row['left_claim_id']}")[:32]
            right = "ent_" + _sha256_text(f"claim:{row['run_id']}:{row['right_claim_id']}")[:32]
            lines.append(f"  {left} -->|{row['status']} discrepancy| {right}\n")
        for row in traversal_rows:
            link_node = row["traversal_link_id"].replace("-", "_")
            safe_url = str(row["canonical_url"] or row["displayed_url"]).replace('"', "'")
            lines.append(f"  {link_node}[\"link {row['depth']}: {row['decision']} {safe_url}\"]\n")
            if row["parent_observation_id"]:
                parent = "ent_" + _sha256_text(f"observation:{row['parent_observation_id']}")[:32]
                lines.append(f"  {parent} -.->|discovered| {link_node}\n")
        lines.append("```\n\nCalculation status is the recorded validation outcome, not an independent audit. Input values retain their source links; missing input units are not inferred from output units. Run `doctor` to check receipt integrity.\n")
        output.write_text("".join(lines))
    print(output)
    return 0


def _private_or_local_host(host: str) -> bool:
    lowered = host.lower().rstrip(".")
    if lowered in {"localhost", "localhost.localdomain"} or lowered.endswith(".local"):
        return True
    try:
        address = ipaddress.ip_address(lowered)
    except ValueError:
        return False
    return not address.is_global


def _redact_url_credentials(value: str) -> str:
    parsed = urllib.parse.urlsplit(value)
    if parsed.username is None and parsed.password is None:
        return value
    host = parsed.hostname or "redacted-host"
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    netloc = host + (f":{parsed.port}" if parsed.port else "")
    return urllib.parse.urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))


def cmd_traversal_record(args: argparse.Namespace) -> int:
    ensure_layout()
    ensure_db()
    path = Path(args.manifest).expanduser().resolve()
    try:
        manifest = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: invalid traversal manifest: {exc}", file=sys.stderr)
        return 2
    run_id = str(args.run_id or manifest.get("run_id") or "")
    links = manifest.get("links")
    if not run_id or not isinstance(links, list) or not links:
        print("ERROR: traversal manifest requires run_id and a non-empty links list", file=sys.stderr)
        return 2
    actor = _actor_from_args(args)
    conn = db_connect()
    run = conn.execute("SELECT contract_json FROM research_runs WHERE run_id=?", (run_id,)).fetchone()
    if not run:
        conn.close()
        print(f"ERROR: run must be initialized before traversal: {run_id}", file=sys.stderr)
        return 2
    contract = json.loads(run["contract_json"] or "{}")
    contract_errors = _run_contract_errors(contract)
    if contract_errors:
        conn.close()
        print(json.dumps({"status": "invalid_contract", "errors": contract_errors}, indent=2))
        return 2
    policy = contract["traversal"]
    allowed_domains = [str(item).lower().rstrip(".") for item in policy["allowed_domains"]]
    existing = conn.execute(
        """
        SELECT COUNT(*) AS links,
               COALESCE(SUM(CASE WHEN decision IN ('queued','captured') THEN 1 ELSE 0 END),0) AS accepted,
               COALESCE(SUM(bytes),0) AS bytes,
               COALESCE(SUM(elapsed_ms),0) AS elapsed_ms
        FROM traversal_links WHERE run_id=?
        """,
        (run_id,),
    ).fetchone()
    accepted_count = int(existing["accepted"])
    used_bytes = int(existing["bytes"])
    used_ms = int(existing["elapsed_ms"])
    parent_observation_id = manifest.get("parent_observation_id")
    if parent_observation_id and not conn.execute(
        "SELECT 1 FROM source_observations WHERE observation_id=?", (parent_observation_id,)
    ).fetchone():
        conn.close()
        print(f"ERROR: unknown parent_observation_id: {parent_observation_id}", file=sys.stderr)
        return 2
    records: list[dict[str, Any]] = []
    try:
        with conn:
            for offset, link in enumerate(links):
                if not isinstance(link, dict):
                    raise ValueError(f"link {offset} must be an object")
                displayed = str(link.get("displayed_url") or link.get("url") or "")
                resolved = str(link.get("resolved_url") or displayed)
                depth = link.get("depth")
                order = link.get("discovery_order", int(existing["links"]) + offset + 1)
                reason = "accepted_by_policy"
                decision = "captured" if link.get("child_observation_id") else "queued"
                canonical = ""
                parsed = urllib.parse.urlsplit(resolved)
                displayed_parsed = urllib.parse.urlsplit(displayed)
                host = (parsed.hostname or "").lower().rstrip(".")
                has_credentials = any(
                    value is not None
                    for value in (parsed.username, parsed.password, displayed_parsed.username, displayed_parsed.password)
                )
                if has_credentials:
                    displayed = _redact_url_credentials(displayed)
                    resolved = _redact_url_credentials(resolved)
                    parsed = urllib.parse.urlsplit(resolved)
                try:
                    canonical = _canonical_source_url(resolved)
                except ValueError:
                    decision, reason = "rejected", "invalid_or_unsupported_url"
                if not isinstance(depth, int) or isinstance(depth, bool) or depth < 1:
                    decision, reason = "rejected", "invalid_depth"
                    depth = -1
                elif depth > int(policy["max_depth"]):
                    decision, reason = "rejected", "depth_limit"
                elif parsed.scheme.lower() not in {"http", "https"}:
                    decision, reason = "rejected", "web_traversal_requires_http"
                elif has_credentials:
                    decision, reason = "rejected", "credential_bearing_url"
                elif _private_or_local_host(host):
                    decision, reason = "rejected", "private_or_local_destination"
                elif not any(host == domain or host.endswith("." + domain) for domain in allowed_domains):
                    decision, reason = "rejected", "domain_not_allowed"
                elif link.get("robots_allowed") is not True:
                    decision, reason = "rejected", "robots_not_confirmed_allowed"
                child_id = link.get("child_observation_id")
                if child_id and not conn.execute("SELECT 1 FROM source_observations WHERE observation_id=?", (child_id,)).fetchone():
                    decision, reason = "rejected", "unknown_child_observation"
                link_bytes = int(link.get("bytes") or 0)
                elapsed_ms = int(link.get("elapsed_ms") or 0)
                if link_bytes < 0 or elapsed_ms < 0:
                    decision, reason = "rejected", "negative_measurement"
                if decision in {"queued", "captured"} and accepted_count + 1 > int(policy["max_pages"]):
                    decision, reason = "rejected", "page_budget"
                if decision in {"queued", "captured"} and used_bytes + link_bytes > int(policy["max_bytes"]):
                    decision, reason = "rejected", "byte_budget"
                if decision in {"queued", "captured"} and used_ms + elapsed_ms > int(policy["max_seconds"]) * 1000:
                    decision, reason = "rejected", "time_budget"
                record_id = _new_id("link")
                conn.execute(
                    """
                    INSERT INTO traversal_links
                      (traversal_link_id, run_id, parent_observation_id, discovered_at,
                       discovery_order, depth, displayed_url, resolved_url, canonical_url,
                       decision, reason, evidence_gap, child_observation_id, bytes,
                       elapsed_ms, metadata_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        record_id, run_id, parent_observation_id, now_iso(), int(order), int(depth),
                        displayed, resolved, canonical, decision, reason, link.get("evidence_gap"),
                        child_id if decision == "captured" else None, link_bytes, elapsed_ms,
                        _canonical_json({**link, "url": displayed, "displayed_url": displayed, "resolved_url": resolved}),
                    ),
                )
                if decision in {"queued", "captured"}:
                    accepted_count += 1
                    used_bytes += link_bytes
                    used_ms += elapsed_ms
                records.append({"traversal_link_id": record_id, "decision": decision, "reason": reason, "canonical_url": canonical})
            _append_event(
                conn,
                event_type="traversal.recorded",
                run_id=run_id,
                actor_type=actor["actor_type"],
                actor_id=actor["actor_id"],
                payload={"parent_observation_id": parent_observation_id, "records": records},
                actor_snapshot=actor,
            )
    except (ValueError, sqlite3.Error) as exc:
        print(f"ERROR: traversal record failed: {exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    print(json.dumps({"run_id": run_id, "records": records}, indent=2))
    return 0


def _doctor_report(*, read_only: bool = False) -> dict[str, Any]:
    if read_only:
        if not CONTENT_DIR.is_dir() or not INDEX_DIR.is_dir() or not DB_PATH.is_file():
            raise ValueError("research corpus is not initialized; run init before doctor-plan")
        conn = sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON;")
    else:
        ensure_layout()
        ensure_db()
        conn = db_connect()
    chain_ok, chain_errors = _verify_event_chain(conn)
    disk_files = list(content_path("topics").glob("**/*.md"))
    malformed: list[dict[str, str]] = []
    slug_counts: dict[str, int] = {}
    for path in disk_files:
        try:
            fm, _ = parse_frontmatter(path.read_text(), fatal=False)
            if not isinstance(fm, dict):
                raise ValueError("frontmatter must be an object")
        except (OSError, ValueError) as exc:
            malformed.append({"path": str(path), "reason": str(exc)})
            continue
        slug = str(fm.get("slug") or "")
        if not slug:
            malformed.append({"path": str(path), "reason": "missing_slug"})
        else:
            slug_counts[slug] = slug_counts.get(slug, 0) + 1
    duplicates = sorted(slug for slug, count in slug_counts.items() if count > 1)
    db_entries = conn.execute("SELECT COUNT(*) AS n FROM entries").fetchone()["n"]
    db_slugs = {row["slug"] for row in conn.execute("SELECT slug FROM entries")}
    disk_slugs = set(slug_counts)
    counts = {
        "disk_topic_files": len(disk_files),
        "db_entries": db_entries,
        "runs": conn.execute("SELECT COUNT(*) AS n FROM research_runs").fetchone()["n"],
        "events": conn.execute("SELECT COUNT(*) AS n FROM audit_events").fetchone()["n"],
        "sources": conn.execute("SELECT COUNT(*) AS n FROM sources").fetchone()["n"],
        "source_observations": conn.execute("SELECT COUNT(*) AS n FROM source_observations").fetchone()["n"],
        "calculation_receipts": conn.execute("SELECT COUNT(*) AS n FROM calculation_receipts").fetchone()["n"],
    }
    provenance_rows = conn.execute(
        "SELECT actor_type, actor_id, host, session_id, tool_version FROM research_runs"
    ).fetchall()
    provenance_unknown = {
        field: sum(1 for row in provenance_rows if not row[field] or row[field] == "unknown")
        for field in ("actor_type", "actor_id", "host", "session_id", "tool_version")
    }
    runs_with_unknown_provenance = [
        {
            "run_id": row["run_id"],
            "fields": [
                field for field in ("actor_type", "actor_id", "host", "session_id", "tool_version")
                if not row[field] or row[field] == "unknown"
            ],
        }
        for row in conn.execute(
            "SELECT run_id, actor_type, actor_id, host, session_id, tool_version FROM research_runs ORDER BY run_id"
        )
    ]
    runs_with_unknown_provenance = [item for item in runs_with_unknown_provenance if item["fields"]]
    provenance_snapshots = {
        row["run_id"]: row
        for row in conn.execute(
            """
            SELECT e.* FROM audit_events e
            JOIN (
              SELECT run_id, MAX(seq) AS seq FROM audit_events
              WHERE event_type IN ('run.created', 'run.provenance_enriched')
              GROUP BY run_id
            ) latest ON latest.seq=e.seq
            """
        )
    }
    provenance_snapshot_errors: list[dict[str, Any]] = []
    for row in conn.execute(
        "SELECT run_id, actor_type, actor_id, host, session_id, tool_version FROM research_runs"
    ):
        snapshot = provenance_snapshots.get(row["run_id"])
        if not snapshot:
            provenance_snapshot_errors.append({"run_id": row["run_id"], "reason": "missing_append_only_snapshot"})
            continue
        mismatched = [
            field for field in ("actor_type", "actor_id", "host", "session_id", "tool_version")
            if row[field] != snapshot[field]
        ]
        if mismatched:
            provenance_snapshot_errors.append({"run_id": row["run_id"], "reason": "snapshot_mismatch", "fields": mismatched})
    entries_missing_source_history: list[str] = []
    for row in conn.execute("SELECT slug, sources FROM entries"):
        source_items = json.loads(row["sources"] or "[]")
        if source_items and not conn.execute(
            "SELECT 1 FROM source_observations WHERE entry_slug=? LIMIT 1", (row["slug"],)
        ).fetchone():
            entries_missing_source_history.append(row["slug"])
    incomplete_observations = [
        dict(row)
        for row in conn.execute(
            """
            SELECT observation_id, entry_slug, source_id, status,
                   CASE WHEN content_hash='' THEN 1 ELSE 0 END AS missing_content_hash,
                   CASE WHEN published_at IS NULL OR published_at='' THEN 1 ELSE 0 END AS missing_published_at
            FROM source_observations
            WHERE status='incomplete' OR content_hash=''
            ORDER BY captured_at, observation_id
            """
        )
    ]
    receipt_integrity_errors: list[dict[str, str]] = []
    indexed_receipt_paths: set[str] = set()
    for row in conn.execute("SELECT receipt_id, receipt_hash, receipt_path FROM calculation_receipts ORDER BY created_at"):
        indexed_receipt_paths.add(str(Path(row["receipt_path"]).resolve()))
        if not row["receipt_hash"]:
            receipt_integrity_errors.append({"receipt_id": row["receipt_id"], "reason": "missing_receipt_hash"})
            continue
        try:
            receipt_payload = json.loads(Path(row["receipt_path"]).read_text())
        except (OSError, json.JSONDecodeError) as exc:
            receipt_integrity_errors.append({"receipt_id": row["receipt_id"], "reason": f"unreadable_receipt:{exc}"})
            continue
        embedded_hash = str(receipt_payload.pop("receipt_hash", ""))
        actual_hash = "sha256:" + _sha256_text(_canonical_json(receipt_payload))
        if embedded_hash != row["receipt_hash"] or actual_hash != row["receipt_hash"]:
            receipt_integrity_errors.append({"receipt_id": row["receipt_id"], "reason": "receipt_hash_mismatch"})
    for receipt_file in index_path("calculation-receipts").glob("*.json"):
        if str(receipt_file.resolve()) not in indexed_receipt_paths:
            receipt_integrity_errors.append({"receipt_id": receipt_file.stem, "reason": "unindexed_receipt_file"})
    merge_integrity_errors: list[dict[str, str]] = []
    for row in conn.execute(
        "SELECT event_id, payload_json FROM audit_events WHERE event_type IN ('run.merge_validated','run.merge_rejected') ORDER BY seq"
    ):
        payload = json.loads(row["payload_json"] or "{}")
        attempt_path_value = payload.get("attempt_path")
        if not attempt_path_value:
            continue
        attempt_path = Path(attempt_path_value)
        if not attempt_path.is_file():
            merge_integrity_errors.append({"event_id": row["event_id"], "reason": "missing_merge_attempt"})
            continue
        actual_attempt_hash = "sha256:" + _file_sha256(attempt_path)
        if actual_attempt_hash != payload.get("attempt_hash"):
            merge_integrity_errors.append({"event_id": row["event_id"], "reason": "merge_attempt_hash_mismatch"})
            continue
        try:
            attempt = json.loads(attempt_path.read_text())
        except (OSError, json.JSONDecodeError):
            merge_integrity_errors.append({"event_id": row["event_id"], "reason": "invalid_merge_attempt"})
            continue
        input_provenance = attempt.get("input_provenance") or {}
        input_records = list(input_provenance.get("results") or [])
        if input_provenance.get("reconciliation"):
            input_records.append(input_provenance["reconciliation"])
        for item in input_records:
            snapshot_path = Path(str(item.get("snapshot_path") or ""))
            if not snapshot_path.is_file():
                merge_integrity_errors.append({"event_id": row["event_id"], "reason": "missing_merge_input_snapshot"})
                continue
            actual_input_hash = "sha256:" + _file_sha256(snapshot_path)
            if actual_input_hash != item.get("content_hash"):
                merge_integrity_errors.append({"event_id": row["event_id"], "reason": "merge_input_hash_mismatch"})
    conn.close()
    hook_queue = index_path(".hook-reingest")
    hook_records = sorted(str(path) for pattern in ("*.json", "*.failed", "*.invalid", "*.missing")
                          for path in hook_queue.glob(pattern))
    checks = {
        "hook_reingest": {"passed": not hook_records, "records": hook_records},
        "event_chain": {"passed": chain_ok, "errors": chain_errors},
        "disk_index_parity": {
            "passed": disk_slugs == db_slugs,
            "disk_valid_unique_slugs": len(slug_counts),
            "db_entries": db_entries,
            "missing_from_index": sorted(disk_slugs - db_slugs),
            "missing_from_disk": sorted(db_slugs - disk_slugs),
        },
        "frontmatter": {"passed": not malformed, "malformed": malformed},
        "duplicate_slugs": {"passed": not duplicates, "slugs": duplicates},
        "run_provenance": {
            "passed": (not provenance_rows or all(count == 0 for count in provenance_unknown.values())) and not provenance_snapshot_errors,
            "total": len(provenance_rows),
            "unknown_by_field": provenance_unknown,
            "runs_with_unknown": runs_with_unknown_provenance,
            "snapshot_errors": provenance_snapshot_errors,
        },
        "source_history": {
            "passed": not entries_missing_source_history and not incomplete_observations,
            "entries_missing_normalized_history": sorted(entries_missing_source_history),
            "incomplete_observations": incomplete_observations,
        },
        "calculation_receipt_integrity": {
            "passed": not receipt_integrity_errors,
            "errors": receipt_integrity_errors,
        },
        "merge_attempt_integrity": {
            "passed": not merge_integrity_errors,
            "errors": merge_integrity_errors,
        },
    }
    return {"status": "passed" if all(v["passed"] for v in checks.values()) else "findings", "counts": counts, "checks": checks}


def cmd_doctor(args: argparse.Namespace) -> int:
    report = _doctor_report()
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"Research doctor: {report['status']}")
        for name, check in report["checks"].items():
            print(f"  {'PASS' if check['passed'] else 'FINDING'} {name}")
        print("  " + " ".join(f"{key}={value}" for key, value in report["counts"].items()))
    return 0 if report["status"] == "passed" else 1


def _remediation_action(
    *,
    priority: str,
    category: str,
    outcome: str,
    reason: Any,
    targets: list[Any],
    sample_limit: int,
    review_required: bool,
    dry_run_command: list[str] | None = None,
    apply_command: list[str] | None = None,
) -> dict[str, Any]:
    ordered_targets = sorted(targets, key=lambda item: _canonical_json(item))
    target_digest = "sha256:" + _sha256_text(_canonical_json(ordered_targets))
    identity = {"category": category, "target_digest": target_digest}
    return {
        "action_id": "rem-" + _sha256_text(_canonical_json(identity))[:16],
        "priority": priority,
        "category": category,
        "outcome": outcome,
        "reason": reason,
        "target_count": len(ordered_targets),
        "target_digest": target_digest,
        "sample_targets": ordered_targets[:sample_limit],
        "omitted_target_count": max(0, len(ordered_targets) - sample_limit),
        "review_required": review_required,
        "dry_run_command": dry_run_command,
        "apply_command": apply_command,
    }


def _doctor_remediation_plan(report: dict[str, Any], sample_limit: int) -> dict[str, Any]:
    if sample_limit < 0:
        raise ValueError("--sample-limit must be zero or greater")
    checks = report["checks"]
    actions: list[dict[str, Any]] = []

    def add(**kwargs: Any) -> None:
        actions.append(_remediation_action(sample_limit=sample_limit, **kwargs))

    if not checks["event_chain"]["passed"]:
        add(
            priority="P0", category="event-chain-integrity",
            outcome="Stop corpus mutation until the append-only audit chain is reconciled.",
            reason=checks["event_chain"]["errors"], targets=checks["event_chain"]["errors"],
            review_required=True,
        )
    if not checks["calculation_receipt_integrity"]["passed"]:
        errors = checks["calculation_receipt_integrity"]["errors"]
        add(
            priority="P0", category="calculation-receipt-integrity",
            outcome="Reconcile receipt files and index rows without overwriting preserved evidence.",
            reason="Calculation receipts failed hash, path, or index integrity checks.", targets=errors,
            review_required=True,
        )
    if not checks["merge_attempt_integrity"]["passed"]:
        errors = checks["merge_attempt_integrity"]["errors"]
        add(
            priority="P0", category="merge-attempt-integrity",
            outcome="Restore or explicitly supersede missing or changed merge evidence.",
            reason="One or more preserved merge attempts or input snapshots failed integrity checks.", targets=errors,
            review_required=True,
        )
    if not checks["frontmatter"]["passed"]:
        malformed = checks["frontmatter"]["malformed"]
        add(
            priority="P1", category="frontmatter",
            outcome="Assign validated slugs and repair malformed frontmatter before reindexing.",
            reason="Topic files cannot be mapped reliably to canonical entries.", targets=malformed,
            review_required=True,
        )
    if not checks["duplicate_slugs"]["passed"]:
        duplicates = checks["duplicate_slugs"]["slugs"]
        add(
            priority="P1", category="duplicate-slugs",
            outcome="Choose one canonical entry per slug and archive or rename the alternatives.",
            reason="Duplicate slugs make dependency and source links ambiguous.", targets=duplicates,
            review_required=True,
        )
    if not checks["disk_index_parity"]["passed"]:
        add(
            priority="P1", category="disk-index-parity",
            outcome="Review topic identity findings, then rebuild indexes from the accepted corpus.",
            reason=checks["disk_index_parity"], targets=[checks["disk_index_parity"]],
            review_required=True,
            dry_run_command=["python3", "research.py", "doctor", "--json"],
            apply_command=["python3", "research.py", "index"],
        )
    if not checks["run_provenance"]["passed"]:
        provenance_targets = [
            *checks["run_provenance"].get("runs_with_unknown", []),
            *checks["run_provenance"].get("snapshot_errors", []),
        ]
        add(
            priority="P1", category="run-provenance",
            outcome="Enrich only provenance supported by retained session evidence; leave unavailable fields unknown.",
            reason=checks["run_provenance"]["unknown_by_field"], targets=provenance_targets,
            review_required=True,
        )
    source_history = checks["source_history"]
    missing_history = source_history["entries_missing_normalized_history"]
    if missing_history:
        add(
            priority="P1", category="legacy-source-normalization",
            outcome="Create append-only legacy observations while preserving unknown capture facts as unknown.",
            reason="Entry source lists exist without normalized observation history.", targets=missing_history,
            review_required=True,
            dry_run_command=["python3", "research.py", "legacy-source-import"],
            apply_command=["python3", "research.py", "legacy-source-import", "--apply"],
        )
    incomplete = source_history["incomplete_observations"]
    if incomplete:
        add(
            priority="P2", category="incomplete-source-observations",
            outcome="Recapture sources when possible or retain explicit unknown reasons without inventing metadata.",
            reason="Source observations are incomplete or lack content hashes.", targets=incomplete,
            review_required=True,
        )

    priority_order = {"P0": 0, "P1": 1, "P2": 2}
    actions.sort(key=lambda item: (priority_order[item["priority"]], item["category"], item["action_id"]))
    plan_body = {
        "schema_version": "research-doctor-remediation.v1",
        "source_status": report["status"],
        "mode": "plan-only",
        "writes_performed": False,
        "action_count": len(actions),
        "actions": actions,
    }
    return {**plan_body, "plan_hash": "sha256:" + _sha256_text(_canonical_json(plan_body))}


def cmd_doctor_plan(args: argparse.Namespace) -> int:
    try:
        plan = _doctor_remediation_plan(_doctor_report(read_only=True), args.sample_limit)
    except (OSError, sqlite3.Error, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(plan, indent=2, ensure_ascii=False))
    return 0 if not plan["actions"] else 1


def _decimal_value(value: Any) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise ValueError("calculation inputs must be numeric")
    try:
        parsed = Decimal(str(value))
        if not parsed.is_finite():
            raise ValueError(f"numeric input must be finite: {value}")
        return parsed
    except InvalidOperation as exc:
        raise ValueError(f"invalid numeric input: {value}") from exc


def _safe_calculate(expression: str, values: dict[str, Decimal]) -> Decimal | bool:
    tree = ast.parse(expression, mode="eval")

    def walk(node: ast.AST) -> Decimal | bool:
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Name) and node.id in values:
            return values[node.id]
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float, str)) and not isinstance(node.value, bool):
            return _decimal_value(node.value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = walk(node.operand)
            if isinstance(value, bool):
                raise ValueError("boolean cannot be used as a number")
            return value if isinstance(node.op, ast.UAdd) else -value
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow)):
            left, right = walk(node.left), walk(node.right)
            if isinstance(left, bool) or isinstance(right, bool):
                raise ValueError("boolean cannot be used as a number")
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                if right == 0:
                    raise ZeroDivisionError("denominator is zero")
                return left / right
            exponent = int(right)
            if Decimal(exponent) != right or abs(exponent) > 100:
                raise ValueError("exponent must be an integer between -100 and 100")
            return left ** exponent
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and len(node.comparators) == 1:
            left, right = walk(node.left), walk(node.comparators[0])
            op = node.ops[0]
            if isinstance(op, ast.Eq):
                return left == right
            if isinstance(op, ast.NotEq):
                return left != right
            if isinstance(op, ast.Lt):
                return left < right
            if isinstance(op, ast.LtE):
                return left <= right
            if isinstance(op, ast.Gt):
                return left > right
            if isinstance(op, ast.GtE):
                return left >= right
        raise ValueError(f"unsupported calculation syntax: {type(node).__name__}")

    return walk(tree)


def _validate_calculation_spec(spec: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for field in ("run_id", "claim_id", "formula", "unit", "denominator", "grain", "inputs", "assumptions", "checks"):
        if field not in spec:
            errors.append(f"missing {field}")
    if not isinstance(spec.get("inputs"), list) or not spec.get("inputs"):
        errors.append("inputs must be a non-empty list")
    if not isinstance(spec.get("assumptions"), list):
        errors.append("assumptions must be a list")
    if not isinstance(spec.get("checks"), list) or not spec.get("checks"):
        errors.append("checks must be a non-empty list")
    for field in ("unit", "denominator", "grain"):
        value = str(spec.get(field) or "").strip().lower()
        if value in {"", "unknown", "tbd", "ambiguous", "none", "null", "not_applicable"}:
            errors.append(f"{field} must be explicit; use not_applicable: <reason> when it does not apply")
    names: list[str] = []
    for item in spec.get("inputs") or []:
        if not isinstance(item, dict) or not all(key in item for key in ("name", "value", "source_observation_id")):
            errors.append("each input requires name, value, and source_observation_id")
            continue
        name = str(item["name"])
        names.append(name)
        if not name.isidentifier():
            errors.append(f"input name must be a Python identifier: {name}")
    if len(names) != len(set(names)):
        errors.append("input names must be unique")
    for check in spec.get("checks") or []:
        if not isinstance(check, dict) or not check.get("name") or not check.get("expression"):
            errors.append("each check requires name and expression")
    return errors


def cmd_calculate(args: argparse.Namespace) -> int:
    ensure_layout()
    ensure_db()
    spec_path = Path(args.spec).expanduser().resolve()
    try:
        spec = json.loads(spec_path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: invalid calculation spec: {exc}", file=sys.stderr)
        return 2
    errors = _validate_calculation_spec(spec)
    resolved_inputs: list[dict[str, Any]] = []
    lookup_conn = db_connect()
    for item in spec.get("inputs") or []:
        resolved = dict(item) if isinstance(item, dict) else {}
        observation_id = resolved.get("source_observation_id")
        row = lookup_conn.execute(
            "SELECT source_id, content_hash, normalized_hash FROM source_observations WHERE observation_id=?",
            (observation_id,),
        ).fetchone() if observation_id else None
        if not row:
            errors.append(f"unknown source_observation_id: {observation_id}")
        else:
            resolved["source_id"] = row["source_id"]
            resolved["source_content_hash"] = row["content_hash"]
            resolved["source_normalized_hash"] = row["normalized_hash"]
            if not row["content_hash"]:
                errors.append(f"source observation lacks a content hash: {observation_id}")
        resolved_inputs.append(resolved)
    correction_id = spec.get("correction_of_receipt_id")
    if correction_id and not lookup_conn.execute(
        "SELECT 1 FROM calculation_receipts WHERE receipt_id=?", (correction_id,)
    ).fetchone():
        lookup_conn.close()
        print(f"ERROR: unknown correction_of_receipt_id: {correction_id}", file=sys.stderr)
        return 2
    lookup_conn.close()
    actor = _actor_from_args(args)
    started = time.perf_counter_ns()
    result_text: str | None = None
    check_results: list[dict[str, Any]] = []
    status = "inconclusive" if errors else "passed"
    failure = ""
    try:
        values = {str(item["name"]): _decimal_value(item["value"]) for item in resolved_inputs}
        if not errors:
            result = _safe_calculate(str(spec["formula"]), values)
            if isinstance(result, bool):
                raise ValueError("formula must produce a number")
            result_text = format(result, "f")
            values["result"] = result
            for check in spec["checks"]:
                expression = str(check.get("expression") or "")
                check_value = _safe_calculate(expression, values) if expression else False
                if not isinstance(check_value, bool):
                    raise ValueError(f"check must be a boolean comparison: {expression}")
                passed = check_value
                check_results.append({"name": str(check.get("name") or expression), "expression": expression, "passed": passed})
            if not all(item["passed"] for item in check_results):
                status = "failed"
    except (ValueError, ZeroDivisionError, DecimalException, SyntaxError) as exc:
        status = "inconclusive"
        failure = str(exc)
    runtime_ms = max(0, (time.perf_counter_ns() - started) // 1_000_000)
    receipt_id = _new_id("calc")
    receipt_dir = index_path("calculation-receipts")
    receipt_dir.mkdir(parents=True, exist_ok=True)
    receipt_path = receipt_dir / f"{receipt_id}.json"
    input_payload = resolved_inputs
    output_payload = {"result": result_text, "unit": spec.get("unit"), "status": status}
    receipt = {
        "receipt_id": receipt_id,
        "run_id": str(spec.get("run_id") or "unknown"),
        "claim_id": str(spec.get("claim_id") or "unknown"),
        "created_at": now_iso(),
        "correction_of_receipt_id": spec.get("correction_of_receipt_id"),
        "status": status,
        "failure": failure,
        "formula": str(spec.get("formula") or ""),
        "formula_hash": _sha256_text(str(spec.get("formula") or "")),
        "unit": str(spec.get("unit") or "unknown"),
        "denominator": str(spec.get("denominator") or "unknown"),
        "grain": str(spec.get("grain") or "unknown"),
        "assumptions": spec.get("assumptions") or [],
        "inputs": input_payload,
        "input_hash": _sha256_text(_canonical_json(input_payload)),
        "code_hash": _file_sha256(Path(__file__)),
        "command": [sys.executable, str(Path(__file__).resolve()), "calculate", "--spec", str(spec_path)],
        "runtime_ms": runtime_ms,
        "result_text": result_text,
        "output_hash": _sha256_text(_canonical_json(output_payload)),
        "checks": check_results,
        "validation_errors": errors,
        "environment": {
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
            "platform": platform.platform(),
            "timezone": str(datetime.now().astimezone().tzinfo),
        },
    }
    receipt["receipt_hash"] = "sha256:" + _sha256_text(_canonical_json(receipt))
    receipt_path.write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + "\n")
    conn = db_connect()
    try:
        with conn:
            _ensure_run(conn, receipt["run_id"], actor, objective="deterministic calculation")
            conn.execute(
                """
                INSERT INTO calculation_receipts
                  (receipt_id, run_id, claim_id, created_at, correction_of_receipt_id,
                   status, formula, formula_hash, unit, denominator, grain,
                   assumptions_json, inputs_json, input_hash, code_hash, command_json,
                   runtime_ms, result_text, output_hash, checks_json, environment_json,
                   receipt_hash, receipt_path)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    receipt_id, receipt["run_id"], receipt["claim_id"], receipt["created_at"],
                    receipt["correction_of_receipt_id"], status, receipt["formula"], receipt["formula_hash"],
                    receipt["unit"], receipt["denominator"], receipt["grain"],
                    _canonical_json(receipt["assumptions"]), _canonical_json(input_payload), receipt["input_hash"],
                    receipt["code_hash"], _canonical_json(receipt["command"]), runtime_ms, result_text,
                    receipt["output_hash"], _canonical_json(check_results), _canonical_json(receipt["environment"]),
                    receipt["receipt_hash"],
                    str(receipt_path),
                ),
            )
            run_entity = _graph_entity(conn, kind="run", canonical_key=receipt["run_id"], label=receipt["run_id"])
            claim_entity = _graph_entity(
                conn,
                kind="claim",
                canonical_key=f"{receipt['run_id']}:{receipt['claim_id']}",
                label=receipt["claim_id"],
            )
            calc_entity = _graph_entity(conn, kind="calculation", canonical_key=receipt_id, label=receipt_id)
            _graph_edge(conn, subject_id=claim_entity, predicate="wasGeneratedBy", object_id=calc_entity, run_id=receipt["run_id"], status=status)
            _graph_edge(conn, subject_id=calc_entity, predicate="wasGeneratedBy", object_id=run_entity, run_id=receipt["run_id"], status=status)
            for item in input_payload:
                observation_entity = _graph_entity(
                    conn,
                    kind="observation",
                    canonical_key=str(item["source_observation_id"]),
                    label=str(item["source_observation_id"]),
                )
                _graph_edge(
                    conn,
                    subject_id=calc_entity,
                    predicate="used",
                    object_id=observation_entity,
                    run_id=receipt["run_id"],
                    evidence_observation_id=str(item["source_observation_id"]),
                    status=status,
                )
            _append_event(
                conn,
                event_type="calculation.recorded",
                run_id=receipt["run_id"],
                actor_type=actor["actor_type"],
                actor_id=actor["actor_id"],
                payload={"receipt_id": receipt_id, "claim_id": receipt["claim_id"], "status": status, "output_hash": receipt["output_hash"], "receipt_hash": receipt["receipt_hash"]},
                actor_snapshot=actor,
            )
    except (ValueError, sqlite3.Error) as exc:
        try:
            receipt_path.unlink(missing_ok=True)
        except OSError:
            pass
        print(f"ERROR: could not persist calculation receipt: {exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    print(receipt_path)
    print(json.dumps({"receipt_id": receipt_id, "status": status, "result": result_text}, indent=2))
    return 0 if status == "passed" else 2


def _load_contract(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text())
    if not isinstance(data, dict):
        raise ValueError("run contract must be a JSON object")
    return data


def _run_contract_errors(contract: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for field in (
        "objective", "intent", "outcome", "success_criteria", "wrong_answer_consequence",
        "decision_card", "section_contracts", "source_policy", "hypotheses", "tasks",
        "merge_strategy", "traversal",
    ):
        if not contract.get(field):
            errors.append(f"missing {field}")
    success_criteria = contract.get("success_criteria")
    if not isinstance(success_criteria, list) or not success_criteria or not all(
        isinstance(item, str) and item.strip() for item in success_criteria
    ):
        errors.append("success_criteria must be a non-empty list of strings")
    decision_card = contract.get("decision_card")
    if not isinstance(decision_card, dict) or not all(
        isinstance(decision_card.get(field), str) and decision_card[field].strip()
        for field in ("decision", "use")
    ):
        errors.append("decision_card requires decision and use")
    source_policy = contract.get("source_policy")
    if not isinstance(source_policy, dict):
        errors.append("source_policy must be an object")
    else:
        lanes = source_policy.get("coverage_lanes")
        if not isinstance(lanes, list) or not lanes or not all(isinstance(item, str) and item.strip() for item in lanes):
            errors.append("source_policy.coverage_lanes must be a non-empty list of strings")
        elif not {"primary", "independent", "counter-evidence", "currentness"}.issubset(set(lanes)):
            errors.append("source_policy.coverage_lanes must include primary, independent, counter-evidence, and currentness")
        for quality in ("good", "poor"):
            values = source_policy.get(quality)
            if not isinstance(values, list) or not values or not all(isinstance(item, str) and item.strip() for item in values):
                errors.append(f"source_policy.{quality} must be a non-empty list of strings")
    merge_strategy = contract.get("merge_strategy")
    if not isinstance(merge_strategy, dict):
        errors.append("merge_strategy must be an object")
    else:
        if merge_strategy.get("single_writer") is not True:
            errors.append("merge_strategy.single_writer must be true")
        if merge_strategy.get("preserve_contradictions") is not True:
            errors.append("merge_strategy.preserve_contradictions must be true")
    hypotheses = contract.get("hypotheses")
    if not isinstance(hypotheses, list) or not hypotheses:
        errors.append("hypotheses must be a non-empty list")
        hypotheses = []
    for index, hypothesis in enumerate(hypotheses):
        if not isinstance(hypothesis, dict) or not all(
            hypothesis.get(field) for field in ("hypothesis_id", "statement", "falsifiers", "decision_consequence")
        ):
            errors.append(f"hypothesis {index} requires hypothesis_id, statement, falsifiers, and decision_consequence")
        elif not isinstance(hypothesis.get("falsifiers"), list) or not all(
            isinstance(item, str) and item.strip() for item in hypothesis["falsifiers"]
        ):
            errors.append(f"hypothesis {index} falsifiers must be a non-empty list of strings")
    task_ids: list[str] = []
    owned_sections: list[str] = []
    tasks = contract.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        errors.append("tasks must be a non-empty list")
        tasks = []
    for index, task in enumerate(tasks):
        if not isinstance(task, dict) or not all(task.get(field) for field in ("task_id", "section", "question")):
            errors.append(f"task {index} requires task_id, section, and question")
            continue
        if not isinstance(task.get("depends_on"), list) or not all(isinstance(item, str) for item in task["depends_on"]):
            errors.append(f"task {index} depends_on must be a list of task IDs")
        task_ids.append(str(task["task_id"]))
        owned_sections.append(str(task["section"]))
    if len(task_ids) != len(set(task_ids)):
        errors.append("task_id values must be unique")
    if len(owned_sections) != len(set(owned_sections)):
        errors.append("each section must have one task owner")
    for index, task in enumerate(tasks):
        if isinstance(task, dict):
            unknown_dependencies = sorted(set(task.get("depends_on") or []) - set(task_ids))
            if unknown_dependencies:
                errors.append(f"task {index} has unknown dependencies: {unknown_dependencies}")
    section_contracts = contract.get("section_contracts")
    if not isinstance(section_contracts, list) or not section_contracts:
        errors.append("section_contracts must be a non-empty list")
    else:
        contract_sections: list[str] = []
        for index, section_contract in enumerate(section_contracts):
            if not isinstance(section_contract, dict) or not section_contract.get("section"):
                errors.append(f"section_contract {index} requires section")
                continue
            criteria = section_contract.get("completion_criteria")
            if not isinstance(criteria, list) or not criteria or not all(isinstance(item, str) and item.strip() for item in criteria):
                errors.append(f"section_contract {index} completion_criteria must be a non-empty list of strings")
            contract_sections.append(str(section_contract["section"]))
        if set(contract_sections) != set(owned_sections):
            errors.append("section_contracts must match task-owned sections exactly")
    traversal = contract.get("traversal")
    if not isinstance(traversal, dict):
        errors.append("traversal must be an object")
        traversal = {}
    depth = traversal.get("max_depth")
    if depth not in (1, 2, 3):
        errors.append("traversal.max_depth must be 1, 2, or 3")
    if depth == 3 and not traversal.get("depth_3_reason"):
        errors.append("depth 3 requires depth_3_reason")
    for field in ("max_pages", "max_bytes", "max_seconds"):
        value = traversal.get(field)
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            errors.append(f"traversal.{field} must be a positive integer")
    domains = traversal.get("allowed_domains")
    if not isinstance(domains, list) or not domains or not all(
        isinstance(item, str) and item.strip() and "://" not in item and "/" not in item for item in domains
    ):
        errors.append("traversal.allowed_domains must be a non-empty list of domain names")
    if traversal and traversal.get("robots_policy") != "respect-fail-closed":
        errors.append("traversal.robots_policy must be respect-fail-closed")
    return errors


def cmd_run_init(args: argparse.Namespace) -> int:
    ensure_layout()
    ensure_db()
    source = Path(args.contract).expanduser().resolve()
    try:
        contract = _load_contract(source)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"ERROR: invalid run contract: {exc}", file=sys.stderr)
        return 2
    errors = _run_contract_errors(contract)
    if errors:
        print(json.dumps({"status": "invalid", "errors": errors}, indent=2))
        return 2
    run_id = str(contract.get("run_id") or _new_id("run"))
    contract["run_id"] = run_id
    contract.setdefault("created_at", now_iso())
    actor = _actor_from_args(args)
    run_dir = index_path("runs", run_id)
    run_dir.mkdir(parents=True, exist_ok=False)
    contract_path = run_dir / "contract.json"
    contract_path.write_text(json.dumps(contract, indent=2, ensure_ascii=False) + "\n")
    initialized_contract_hash = _contract_hash(contract)
    task_dir = run_dir / "tasks"
    task_dir.mkdir()
    for task in contract["tasks"]:
        packet = {
            "run_id": run_id,
            "initialized_contract_hash": initialized_contract_hash,
            "task": task,
            "objective": contract["objective"],
            "source_policy": contract["source_policy"],
            "traversal": contract["traversal"],
            "required_result_fields": [
                "run_id", "initialized_contract_hash", "task_id", "claims",
                "source_observation_ids", "reused_observation_ids", "limitations",
            ],
        }
        (task_dir / f"{task['task_id']}.json").write_text(json.dumps(packet, indent=2, ensure_ascii=False) + "\n")
    conn = db_connect()
    with conn:
        _ensure_run(
            conn, run_id, actor, objective=str(contract["objective"]), intent=str(contract["intent"]),
            outcome=str(contract["outcome"]), contract=contract,
        )
        _append_event(
            conn, event_type="run.initialized", run_id=run_id,
            actor_type=actor["actor_type"], actor_id=actor["actor_id"],
            payload={"contract_path": str(contract_path), "contract_hash": _file_sha256(contract_path), "task_ids": [t["task_id"] for t in contract["tasks"]]},
            actor_snapshot=actor,
        )
    conn.close()
    print(
        json.dumps(
            {
                "run_id": run_id,
                "contract_hash": initialized_contract_hash,
                "contract": str(contract_path),
                "tasks": str(task_dir),
            },
            indent=2,
        )
    )
    return 0


def cmd_run_validate(args: argparse.Namespace) -> int:
    try:
        contract = _load_contract(Path(args.contract).expanduser().resolve())
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(json.dumps({"status": "invalid", "errors": [str(exc)]}, indent=2))
        return 2
    errors = _run_contract_errors(contract)
    print(json.dumps({"status": "valid" if not errors else "invalid", "errors": errors}, indent=2))
    return 0 if not errors else 2


def _ordered_pair(left: str, right: str) -> tuple[str, str]:
    return (left, right) if left <= right else (right, left)


def cmd_run_merge(args: argparse.Namespace) -> int:
    ensure_db()
    try:
        contract_path_input = Path(args.contract).expanduser().resolve()
        contract = _load_contract(contract_path_input)
        result_input_blobs: list[tuple[Path, bytes, dict[str, Any]]] = []
        for raw_path in args.result:
            result_path = Path(raw_path).expanduser().resolve()
            raw_bytes = result_path.read_bytes()
            result = json.loads(raw_bytes.decode("utf-8"))
            if not isinstance(result, dict):
                raise ValueError(f"worker result must be a JSON object: {result_path}")
            result_input_blobs.append((result_path, raw_bytes, result))
        results = [item[2] for item in result_input_blobs]
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(json.dumps({"status": "invalid", "errors": [str(exc)]}, indent=2))
        return 2
    errors = _run_contract_errors(contract)
    initialized_run_id = str(contract.get("run_id") or "")
    guard_conn = db_connect()
    initialized = guard_conn.execute(
        "SELECT contract_hash FROM research_runs WHERE run_id=?", (initialized_run_id,)
    ).fetchone() if initialized_run_id else None
    guard_conn.close()
    binding_error = ""
    if not initialized:
        binding_error = "run contract must be initialized before merge"
    elif initialized["contract_hash"] != _contract_hash(contract):
        binding_error = "merge contract differs from the initialized contract"
    if binding_error:
        errors.append(binding_error)
        if initialized and initialized_run_id:
            actor = _actor_from_args(args)
            audit_conn = db_connect()
            with audit_conn:
                _append_event(
                    audit_conn,
                    event_type="run.merge_rejected",
                    run_id=initialized_run_id,
                    actor_type=actor["actor_type"],
                    actor_id=actor["actor_id"],
                    payload={"status": "invalid", "errors": errors, "candidate_contract_hash": _contract_hash(contract)},
                    actor_snapshot=actor,
                )
            audit_conn.close()
        print(json.dumps({"run_id": initialized_run_id or None, "status": "invalid", "errors": errors, "claims": [], "limitations": []}, indent=2))
        return 2
    assert initialized is not None
    initialized_contract_hash = str(initialized["contract_hash"])
    reconciliation_items: list[dict[str, Any]] = []
    reconciliation_input_blob: tuple[Path, bytes, dict[str, Any]] | None = None
    if args.reconciliation:
        try:
            reconciliation_path = Path(args.reconciliation).expanduser().resolve()
            reconciliation_bytes = reconciliation_path.read_bytes()
            reconciliation_manifest = json.loads(reconciliation_bytes.decode("utf-8"))
            if not isinstance(reconciliation_manifest, dict):
                raise ValueError("reconciliation manifest must be a JSON object")
            reconciliation_input_blob = (reconciliation_path, reconciliation_bytes, reconciliation_manifest)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            errors.append(f"invalid reconciliation manifest: {exc}")
        else:
            if reconciliation_manifest.get("run_id") != initialized_run_id:
                errors.append("reconciliation manifest run_id does not match the contract")
            if reconciliation_manifest.get("initialized_contract_hash") != initialized_contract_hash:
                errors.append("reconciliation manifest contract hash does not match the initialized contract")
            items = reconciliation_manifest.get("reconciliations")
            if not isinstance(items, list):
                errors.append("reconciliation manifest requires a reconciliations list")
            else:
                reconciliation_items = [item for item in items if isinstance(item, dict)]
                if len(reconciliation_items) != len(items):
                    errors.append("each reconciliation must be an object")
    expected = {str(task["task_id"]) for task in contract.get("tasks") or [] if isinstance(task, dict) and task.get("task_id")}
    returned_ids = [str(result.get("task_id") or "") for result in results]
    returned = set(returned_ids)
    if returned != expected:
        errors.append(f"task result mismatch: expected {sorted(expected)}, received {sorted(returned)}")
    duplicate_task_ids = sorted({task_id for task_id in returned_ids if returned_ids.count(task_id) > 1})
    if duplicate_task_ids:
        errors.append(f"duplicate task results: {duplicate_task_ids}")
    claims: dict[str, dict[str, Any]] = {}
    declared_reused_observation_ids: set[str] = set()
    conn = db_connect()
    for result in results:
        task_id = str(result.get("task_id") or "")
        if result.get("run_id") != initialized_run_id:
            errors.append(f"task {task_id or '<missing>'} result run_id does not match initialized run")
        if result.get("initialized_contract_hash") != initialized_contract_hash:
            errors.append(f"task {task_id or '<missing>'} result contract hash does not match initialized contract")
        result_claims = result.get("claims")
        result_sources = result.get("source_observation_ids")
        reused_sources = result.get("reused_observation_ids")
        limitations = result.get("limitations")
        if not isinstance(result_claims, list):
            errors.append(f"task {task_id or '<missing>'} requires a claims list")
            result_claims = []
        if not isinstance(result_sources, list) or any(not isinstance(item, str) or not item for item in result_sources):
            errors.append(f"task {task_id or '<missing>'} requires a source_observation_ids string list")
            result_sources = []
        if not isinstance(reused_sources, list) or any(not isinstance(item, str) or not item for item in reused_sources):
            errors.append(f"task {task_id or '<missing>'} requires a reused_observation_ids string list")
            reused_sources = []
        elif not set(reused_sources).issubset(set(result_sources)):
            errors.append(f"task {task_id or '<missing>'} reused_observation_ids must be a subset of source_observation_ids")
        declared_reused_observation_ids.update(reused_sources)
        if not isinstance(limitations, list) or any(not isinstance(item, str) for item in limitations):
            errors.append(f"task {task_id or '<missing>'} requires a limitations string list")
        for claim in result_claims:
            if not isinstance(claim, dict):
                errors.append(f"task {task_id or '<missing>'} returned a non-object claim")
                continue
            claim_id = str(claim.get("claim_id") or "")
            if not claim_id:
                errors.append(f"task {result.get('task_id')} returned a claim without claim_id")
                continue
            if not isinstance(claim.get("statement"), str) or not claim["statement"].strip():
                errors.append(f"claim {claim_id} requires a non-empty atomic statement")
            if claim.get("claim_kind") not in {"factual", "quantitative", "opinion", "interpretation"}:
                errors.append(f"claim {claim_id} has an unsupported claim_kind")
            if claim_id in claims:
                errors.append(f"duplicate claim_id {claim_id}")
            claims[claim_id] = claim
            evidence_ids = claim.get("evidence_observation_ids")
            if not isinstance(evidence_ids, list) or not evidence_ids or any(not isinstance(item, str) or not item for item in evidence_ids):
                errors.append(f"claim {claim_id} has no evidence observations")
            else:
                missing_from_packet = sorted(set(evidence_ids) - set(result_sources))
                if missing_from_packet:
                    errors.append(f"claim {claim_id} evidence is absent from task source_observation_ids: {missing_from_packet}")
                for observation_id in evidence_ids:
                    observation = conn.execute(
                        "SELECT run_id, status, content_hash, locator, metadata_json FROM source_observations WHERE observation_id=?",
                        (observation_id,),
                    ).fetchone()
                    if not observation:
                        errors.append(f"claim {claim_id} references unknown observation {observation_id}")
                        continue
                    if observation["status"] in {"incomplete", "legacy-provenance-unknown"} or not observation["content_hash"]:
                        errors.append(f"claim {claim_id} references incomplete evidence observation {observation_id}")
                    if observation["run_id"] != initialized_run_id and observation_id not in reused_sources:
                        errors.append(f"claim {claim_id} cross-run evidence must be declared in reused_observation_ids: {observation_id}")
                    metadata = json.loads(observation["metadata_json"] or "{}")
                    if not observation["locator"] and not metadata.get("locator_unknown_reason"):
                        errors.append(f"claim {claim_id} evidence lacks locator or locator_unknown_reason: {observation_id}")
            if claim.get("claim_kind") == "quantitative":
                receipt_id = claim.get("calculation_receipt_id")
                receipt = conn.execute(
                    "SELECT status, run_id, claim_id FROM calculation_receipts WHERE receipt_id=?", (receipt_id,)
                ).fetchone() if receipt_id else None
                if not receipt or receipt["status"] != "passed":
                    errors.append(f"quantitative claim {claim_id} lacks a passed calculation receipt")
                elif receipt["run_id"] != contract.get("run_id") or receipt["claim_id"] != claim_id:
                    errors.append(f"quantitative claim {claim_id} receipt does not match this run and claim")
    for claim_id, claim in claims.items():
        evidence_types = claim.get("evidence_types", [])
        if not isinstance(evidence_types, list) or any(item not in ("financial", "quantitative", "qualitative") for item in evidence_types):
            errors.append(f"claim {claim_id} evidence_types must contain financial, quantitative or qualitative")
        connections = claim.get("connections", [])
        if not isinstance(connections, list):
            errors.append(f"claim {claim_id} connections must be a list")
            continue
        for link in connections:
            if not isinstance(link, dict):
                errors.append(f"claim {claim_id} connection must be an object")
                continue
            target = link.get("target_claim_id")
            if not isinstance(target, str) or target not in claims or target == claim_id:
                errors.append(f"claim {claim_id} connection requires another known target_claim_id")
                continue
            if link.get("relationship") not in ("supports", "contextualizes", "qualifies"):
                errors.append(f"claim {claim_id} connection relationship must be supports, contextualizes or qualifies; use contradicts for conflicts")
            if not isinstance(link.get("rationale"), str) or not link["rationale"].strip():
                errors.append(f"claim {claim_id} connection requires a rationale")
            basis = link.get("basis")
            if not isinstance(basis, dict) or any(not isinstance(basis.get(key), str) or not basis[key].strip() for key in ("entity", "period", "population", "measure")):
                errors.append(f"claim {claim_id} connection basis requires entity, period, population and measure; state unknowns explicitly")
            if link.get("alignment") not in ("matched", "different", "unknown"):
                errors.append(f"claim {claim_id} connection alignment must be matched, different or unknown")
            evidence = link.get("evidence_observation_ids")
            known_evidence = [item for candidate in (claim, claims[target])
                              for item in (candidate.get("evidence_observation_ids") if isinstance(candidate.get("evidence_observation_ids"), list) else [])]
            if not isinstance(evidence, list) or not evidence or any(not isinstance(item, str) or item not in known_evidence for item in evidence):
                errors.append(f"claim {claim_id} connection requires evidence from its source or target claim")
    contradiction_pairs: set[tuple[str, str]] = set()
    for claim in claims.values():
        claim_id = str(claim["claim_id"])
        targets = claim.get("contradicts") or []
        if not isinstance(targets, list) or any(not isinstance(item, str) or not item for item in targets):
            errors.append(f"claim {claim_id} contradicts must be a string list")
            continue
        for other in targets:
            if other == claim_id:
                errors.append(f"claim {claim_id} cannot contradict itself")
            elif other not in claims:
                errors.append(f"claim {claim_id} contradicts unknown claim {other}")
            elif claim_id not in (claims[other].get("contradicts") or []):
                errors.append(f"contradiction must be symmetric: {claim_id} vs {other}")
            else:
                contradiction_pairs.add(_ordered_pair(claim_id, str(other)))
    reconciled_pairs = {
        _ordered_pair(str(item.get("left_claim_id")), str(item.get("right_claim_id")))
        for item in reconciliation_items
        if item.get("status") in {"preserved", "resolved", "basis_aligned"}
    }
    reconciliation_by_pair = {
        _ordered_pair(str(item.get("left_claim_id")), str(item.get("right_claim_id"))): item
        for item in reconciliation_items
        if item.get("left_claim_id") and item.get("right_claim_id")
    }
    for pair in sorted(contradiction_pairs - reconciled_pairs):
        errors.append(f"unreconciled contradiction: {pair[0]} vs {pair[1]}")
    conn.close()
    merged: dict[str, Any] = {
        "run_id": contract.get("run_id"),
        "status": "valid" if not errors else "invalid",
        "errors": errors,
        "claims": [claims[key] for key in sorted(claims)],
        "limitations": [item for result in results for item in result.get("limitations") or []],
    }
    run_id = str(contract.get("run_id") or _new_id("run"))
    attempts_dir = index_path("runs", run_id, "merge-attempts")
    attempts_dir.mkdir(parents=True, exist_ok=True)
    attempt_dir = attempts_dir / f"{datetime.now().astimezone().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}"
    input_dir = attempt_dir / "inputs"
    input_dir.mkdir(parents=True, exist_ok=False)
    result_input_records: list[dict[str, Any]] = []
    for index, (source_path, raw_bytes, result) in enumerate(result_input_blobs, start=1):
        content_hash = "sha256:" + hashlib.sha256(raw_bytes).hexdigest()
        task_id = str(result.get("task_id") or "missing")
        snapshot_path = input_dir / f"result-{index:02d}-{task_id}-{content_hash[7:19]}.json"
        snapshot_path.write_bytes(raw_bytes)
        result_input_records.append({
            "task_id": task_id,
            "claim_ids": sorted(str(claim.get("claim_id")) for claim in result.get("claims") or [] if isinstance(claim, dict)),
            "source_observation_ids": result.get("source_observation_ids") or [],
            "original_path": str(source_path),
            "snapshot_path": str(snapshot_path),
            "content_hash": content_hash,
            "bytes": len(raw_bytes),
        })
    reconciliation_input_record: dict[str, Any] | None = None
    if reconciliation_input_blob:
        source_path, raw_bytes, reconciliation_manifest = reconciliation_input_blob
        content_hash = "sha256:" + hashlib.sha256(raw_bytes).hexdigest()
        snapshot_path = input_dir / f"reconciliation-{content_hash[7:19]}.json"
        snapshot_path.write_bytes(raw_bytes)
        reconciliation_input_record = {
            "original_path": str(source_path),
            "snapshot_path": str(snapshot_path),
            "content_hash": content_hash,
            "bytes": len(raw_bytes),
            "pairs": [
                [item.get("left_claim_id"), item.get("right_claim_id")]
                for item in reconciliation_manifest.get("reconciliations") or []
                if isinstance(item, dict)
            ],
        }
    merged["input_provenance"] = {
        "contract_hash": initialized_contract_hash,
        "results": result_input_records,
        "reconciliation": reconciliation_input_record,
    }
    attempt_path = attempt_dir / "attempt.json"
    attempt_path.write_text(json.dumps(merged, indent=2, ensure_ascii=False) + "\n")
    if args.output:
        Path(args.output).expanduser().resolve().write_text(json.dumps(merged, indent=2, ensure_ascii=False) + "\n")
    actor = _actor_from_args(args)
    conn = db_connect()
    try:
        with conn:
            _ensure_run(
                conn,
                run_id,
                actor,
                objective=str(contract.get("objective") or "research merge"),
                intent=str(contract.get("intent") or ""),
                outcome=str(contract.get("outcome") or ""),
                contract=contract,
            )
            if not errors:
                run_entity = _graph_entity(conn, kind="run", canonical_key=run_id, label=run_id)
                for claim_id, claim in claims.items():
                    claim_entity = _graph_entity(
                        conn,
                        kind="claim",
                        canonical_key=f"{run_id}:{claim_id}",
                        label=str(claim.get("statement") or claim_id),
                        properties={"claim_kind": claim.get("claim_kind"), "evidence_types": claim.get("evidence_types", [])},
                    )
                    for observation_id in claim.get("evidence_observation_ids") or []:
                        observation_entity = _graph_entity(
                            conn, kind="observation", canonical_key=str(observation_id), label=str(observation_id)
                        )
                        _graph_edge(
                            conn,
                            subject_id=claim_entity,
                            predicate="wasDerivedFrom",
                            object_id=observation_entity,
                            run_id=run_id,
                            evidence_observation_id=str(observation_id),
                        )
                        if observation_id in declared_reused_observation_ids:
                            _graph_edge(
                                conn,
                                subject_id=run_entity,
                                predicate="reusedObservation",
                                object_id=observation_entity,
                                run_id=run_id,
                                evidence_observation_id=str(observation_id),
                            )
                for claim_id, claim in claims.items():
                    for link in claim.get("connections", []):
                        target_id = link["target_claim_id"]
                        properties = {**link, "source_claim_id": claim_id,
                                      "source_statement": claim["statement"], "target_statement": claims[target_id]["statement"],
                                      "source_evidence_types": claim.get("evidence_types", []),
                                      "target_evidence_types": claims[target_id].get("evidence_types", []),
                                      "status": "asserted"}
                        connection = _graph_entity(conn, kind="evidence_connection",
                            canonical_key=f"{run_id}:" + _sha256_text(_canonical_json(properties)),
                            label=f"{'/'.join(claim.get('evidence_types', [])) or 'evidence'} → {'/'.join(claims[target_id].get('evidence_types', [])) or 'evidence'}: {link['relationship']} [asserted; basis {link['alignment']}]: {link['rationale']}", properties=properties)
                        source = _graph_entity(conn, kind="claim", canonical_key=f"{run_id}:{claim_id}")
                        target = _graph_entity(conn, kind="claim", canonical_key=f"{run_id}:{target_id}")
                        _graph_edge(conn, subject_id=source, predicate="hasConnection", object_id=connection, run_id=run_id, status="asserted")
                        _graph_edge(conn, subject_id=connection, predicate=link["relationship"], object_id=target, run_id=run_id, status="asserted")
                        for observation in link["evidence_observation_ids"]:
                            obs_entity = _graph_entity(conn, kind="observation", canonical_key=observation)
                            _graph_edge(conn, subject_id=connection, predicate="wasDerivedFrom", object_id=obs_entity,
                                        run_id=run_id, evidence_observation_id=observation, status="asserted")
                for left_id, right_id in contradiction_pairs:
                    left_entity = _graph_entity(conn, kind="claim", canonical_key=f"{run_id}:{left_id}", label=left_id)
                    right_entity = _graph_entity(conn, kind="claim", canonical_key=f"{run_id}:{right_id}", label=right_id)
                    _graph_edge(
                        conn,
                        subject_id=left_entity,
                        predicate="contradicts",
                        object_id=right_entity,
                        run_id=run_id,
                        status="preserved",
                    )
                    reconciliation = reconciliation_by_pair.get((left_id, right_id), {})
                    discrepancy_id = "disc-" + _sha256_text(f"{run_id}:{left_id}:{right_id}")[:32]
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO discrepancies
                          (discrepancy_id, left_claim_id, right_claim_id, discrepancy_type,
                           first_seen_at, last_seen_at, status, resolution_claim_id,
                           run_id, metadata_json)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            discrepancy_id, left_id, right_id,
                            str(reconciliation.get("type") or "contradiction"),
                            now_iso(), now_iso(), str(reconciliation.get("status") or "preserved"),
                            reconciliation.get("resolution_claim_id"), run_id,
                            _canonical_json(reconciliation),
                        ),
                    )
            conn.execute(
                "UPDATE research_runs SET status=? WHERE run_id=?",
                ("merged" if not errors else "merge_rejected", run_id),
            )
            _append_event(
                conn,
                event_type="run.merge_validated" if not errors else "run.merge_rejected",
                run_id=run_id,
                actor_type=actor["actor_type"],
                actor_id=actor["actor_id"],
                payload={
                    "attempt_path": str(attempt_path),
                    "attempt_hash": "sha256:" + _file_sha256(attempt_path),
                    "result_input_hashes": [item["content_hash"] for item in result_input_records],
                    "reconciliation_input_hash": reconciliation_input_record["content_hash"] if reconciliation_input_record else None,
                    "task_claim_map": {item["task_id"]: item["claim_ids"] for item in result_input_records},
                    "status": merged["status"],
                    "claim_ids": sorted(claims),
                    "errors": errors,
                },
                actor_snapshot=actor,
            )
    except (ValueError, sqlite3.Error) as exc:
        print(f"ERROR: could not persist merge audit: {exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    print(json.dumps(merged, indent=2, ensure_ascii=False))
    return 0 if not errors else 2


def _span_events(conn: sqlite3.Connection, run_id: str, span_id: str) -> list[sqlite3.Row]:
    matching: list[sqlite3.Row] = []
    for row in conn.execute(
        "SELECT * FROM audit_events WHERE run_id=? AND event_type IN ('run.stage_started', 'run.stage_finished') ORDER BY seq",
        (run_id,),
    ):
        payload = json.loads(row["payload_json"] or "{}")
        if payload.get("span_id") == span_id:
            matching.append(row)
    return matching


def cmd_run_stage(args: argparse.Namespace) -> int:
    ensure_db()
    actor = _actor_from_args(args)
    conn = db_connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if not args.span_id.strip() or not args.stage.strip():
            raise ValueError("--span-id and --stage must be non-empty")
        if args.stage == "worker" and not args.worker_id:
            raise ValueError("worker stages require --worker-id")
        if args.stage != "worker" and args.worker_id:
            raise ValueError("--worker-id is valid only when --stage worker")
        if args.stage == "worker" and not args.task_id:
            raise ValueError("worker stages require --task-id")
        if args.receipt_path and not (args.action == "finish" and args.stage == "worker"):
            raise ValueError("--receipt-path is valid only when finishing a worker stage")
        run = conn.execute("SELECT run_id, contract_json FROM research_runs WHERE run_id=?", (args.run_id,)).fetchone()
        if not run:
            raise ValueError(f"research run is not initialized: {args.run_id}")
        if args.stage == "worker":
            contract = json.loads(run["contract_json"] or "{}")
            declared_tasks = {str(item.get("task_id")) for item in contract.get("tasks", []) if isinstance(item, dict)}
            if not declared_tasks:
                raise ValueError("worker stages require a run initialized from a task contract")
            if args.task_id not in declared_tasks:
                raise ValueError(f"worker task is not declared by the run contract: {args.task_id}")
        existing = _span_events(conn, args.run_id, args.span_id)
        event_types = {row["event_type"] for row in existing}
        if args.action == "start" and event_types:
            raise ValueError(f"stage span already exists: {args.span_id}")
        if args.action == "finish" and "run.stage_started" not in event_types:
            raise ValueError(f"stage span has no start event: {args.span_id}")
        if args.action == "finish" and "run.stage_finished" in event_types:
            raise ValueError(f"stage span is already finished: {args.span_id}")
        if args.action == "finish":
            start_row = next(row for row in existing if row["event_type"] == "run.stage_started")
            start_payload = json.loads(start_row["payload_json"] or "{}")
            for field in ("stage", "worker_id", "task_id", "model"):
                if start_payload.get(field) != getattr(args, field):
                    raise ValueError(f"stage finish {field} does not match its start: {args.span_id}")
        metadata = json.loads(args.metadata or "{}")
        metrics = json.loads(args.metrics or "{}")
        if not isinstance(metadata, dict) or not isinstance(metrics, dict):
            raise ValueError("--metadata and --metrics must decode to JSON objects")
        receipt = None
        if args.action == "finish" and args.stage == "worker":
            if not args.receipt_path:
                raise ValueError("worker stage finish requires --receipt-path")
            receipt_path = Path(args.receipt_path).expanduser().resolve()
            if not receipt_path.is_file():
                raise ValueError(f"worker receipt is not a file: {receipt_path}")
            receipt = {"path": str(receipt_path), "sha256": "sha256:" + _file_sha256(receipt_path)}
        payload = {
            "span_id": args.span_id,
            "stage": args.stage,
            "worker_id": args.worker_id,
            "task_id": args.task_id,
            "model": args.model,
            "status": args.status if args.action == "finish" else "started",
            "metadata": metadata,
            "metrics": metrics if args.action == "finish" else {},
            "execution_receipt": receipt,
        }
        event = _append_event(
            conn,
            event_type=f"run.stage_{'started' if args.action == 'start' else 'finished'}",
            run_id=args.run_id,
            actor_type=actor["actor_type"],
            actor_id=actor["actor_id"],
            payload=payload,
            actor_snapshot=actor,
        )
        conn.commit()
    except (json.JSONDecodeError, sqlite3.Error, ValueError) as exc:
        conn.rollback()
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    print(json.dumps(event, indent=2, ensure_ascii=False))
    return 0


def _event_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("stage event timestamp lacks timezone")
    return parsed


def _max_interval_concurrency(spans: list[dict[str, Any]]) -> int:
    endpoints: list[tuple[datetime, int]] = []
    for span in spans:
        endpoints.append((_event_datetime(span["started_at"]), 1))
        endpoints.append((_event_datetime(span["finished_at"]), -1))
    active = 0
    maximum = 0
    for _, delta in sorted(endpoints, key=lambda item: (item[0], item[1])):
        active += delta
        maximum = max(maximum, active)
    return maximum


def _interval_union_seconds(spans: list[dict[str, Any]]) -> float:
    intervals = sorted(
        (_event_datetime(span["started_at"]), _event_datetime(span["finished_at"]))
        for span in spans
    )
    if not intervals:
        return 0.0
    total = 0.0
    current_start, current_end = intervals[0]
    for start, end in intervals[1:]:
        if start <= current_end:
            current_end = max(current_end, end)
        else:
            total += (current_end - current_start).total_seconds()
            current_start, current_end = start, end
    return total + (current_end - current_start).total_seconds()


def _orchestration_timing(completed: list[dict[str, Any]]) -> dict[str, Any]:
    worker_spans = [span for span in completed if span["stage"] == "worker"]
    merge_spans = [span for span in completed if span["stage"] == "merge"]
    worker_window = 0.0
    worker_dispatch_spread = 0.0
    worker_finish_spread = 0.0
    if worker_spans:
        starts = [_event_datetime(span["started_at"]) for span in worker_spans]
        finishes = [_event_datetime(span["finished_at"]) for span in worker_spans]
        worker_window = (max(finishes) - min(starts)).total_seconds()
        worker_dispatch_spread = (max(starts) - min(starts)).total_seconds()
        worker_finish_spread = (max(finishes) - min(finishes)).total_seconds()
    worker_union = _interval_union_seconds(worker_spans)
    worker_internal_gap = max(0.0, worker_window - worker_union)
    merge_window = 0.0
    if merge_spans:
        merge_window = (
            max(_event_datetime(span["finished_at"]) for span in merge_spans)
            - min(_event_datetime(span["started_at"]) for span in merge_spans)
        ).total_seconds()
    merge_union = _interval_union_seconds(merge_spans)
    merge_internal_gap = max(0.0, merge_window - merge_union)
    handoff_gap = 0.0
    pipeline_window = worker_window or merge_window
    if worker_spans and merge_spans:
        latest_worker_finish = max(_event_datetime(span["finished_at"]) for span in worker_spans)
        earliest_merge_start = min(_event_datetime(span["started_at"]) for span in merge_spans)
        handoff_gap = max(0.0, (earliest_merge_start - latest_worker_finish).total_seconds())
        pipeline_window = (
            max(_event_datetime(span["finished_at"]) for span in merge_spans)
            - min(_event_datetime(span["started_at"]) for span in worker_spans)
        ).total_seconds()
    total_worker_seconds = sum(span["duration_seconds"] for span in worker_spans)
    pipeline_union = _interval_union_seconds([*worker_spans, *merge_spans])
    return {
        "worker_stage_wall_seconds": round(worker_window, 6),
        "worker_fanout_window_seconds": round(worker_window, 6),
        "worker_interval_union_seconds": round(worker_union, 6),
        "worker_internal_gap_seconds": round(worker_internal_gap, 6),
        "worker_dispatch_spread_seconds": round(worker_dispatch_spread, 6),
        "worker_finish_spread_seconds": round(worker_finish_spread, 6),
        "longest_worker_span_seconds": round(max((span["duration_seconds"] for span in worker_spans), default=0.0), 6),
        "max_concurrent_worker_spans": _max_interval_concurrency(worker_spans),
        "worker_parallelism_ratio": round(total_worker_seconds / worker_window, 6) if worker_window > 0 else None,
        "merge_wall_seconds": round(merge_window, 6),
        "merge_interval_union_seconds": round(merge_union, 6),
        "merge_internal_gap_seconds": round(merge_internal_gap, 6),
        "merge_total_span_seconds": round(sum(span["duration_seconds"] for span in merge_spans), 6),
        "pipeline_interval_union_seconds": round(pipeline_union, 6),
        "fanout_merge_window_seconds": round(pipeline_window, 6),
        "worker_to_merge_gap_seconds": round(handoff_gap, 6),
        "handoff_and_idle_gap_seconds": round(max(0.0, pipeline_window - pipeline_union), 6),
        "pipeline_internal_gap_seconds": round(max(0.0, pipeline_window - pipeline_union), 6),
        "concurrency_evidence": (
            "artifact_bound_declared_span_overlap"
            if _max_interval_concurrency(worker_spans) > 1
            else "artifact_bound_no_declared_overlap" if worker_spans else "no_worker_spans"
        ),
    }


def cmd_run_metrics(args: argparse.Namespace) -> int:
    ensure_db()
    conn = db_connect()
    try:
        if not conn.execute("SELECT 1 FROM research_runs WHERE run_id=?", (args.run_id,)).fetchone():
            raise ValueError(f"research run is not initialized: {args.run_id}")
        starts: dict[str, dict[str, Any]] = {}
        seen_finishes: set[str] = set()
        completed: list[dict[str, Any]] = []
        errors: list[str] = []
        for row in conn.execute(
            "SELECT * FROM audit_events WHERE run_id=? AND event_type IN ('run.stage_started', 'run.stage_finished') ORDER BY seq",
            (args.run_id,),
        ):
            payload = json.loads(row["payload_json"] or "{}")
            span_id = str(payload.get("span_id") or "")
            if not span_id:
                errors.append(f"event {row['event_id']} lacks span_id")
                continue
            if row["event_type"] == "run.stage_started":
                if span_id in starts:
                    errors.append(f"duplicate stage start: {span_id}")
                    continue
                starts[span_id] = {"row": row, "payload": payload}
                continue
            start = starts.get(span_id)
            if not start:
                errors.append(f"stage finish lacks start: {span_id}")
                continue
            if span_id in seen_finishes:
                errors.append(f"duplicate stage finish: {span_id}")
                continue
            seen_finishes.add(span_id)
            mismatched = [
                field for field in ("stage", "worker_id", "task_id", "model")
                if payload.get(field) != start["payload"].get(field)
            ]
            if mismatched:
                errors.append(f"stage identity mismatch {span_id}: {','.join(mismatched)}")
                continue
            started_at = _event_datetime(start["row"]["occurred_at"])
            finished_at = _event_datetime(row["occurred_at"])
            duration = (finished_at - started_at).total_seconds()
            if duration < 0:
                errors.append(f"stage finish predates start: {span_id}")
                continue
            completed.append({
                "span_id": span_id,
                "stage": str(payload.get("stage") or start["payload"].get("stage") or "unknown"),
                "worker_id": payload.get("worker_id") or start["payload"].get("worker_id"),
                "task_id": payload.get("task_id") or start["payload"].get("task_id"),
                "model": payload.get("model") or start["payload"].get("model"),
                "status": payload.get("status"),
                "started_at": start["row"]["occurred_at"],
                "finished_at": row["occurred_at"],
                "duration_seconds": round(duration, 6),
                "metrics": payload.get("metrics") if isinstance(payload.get("metrics"), dict) else {},
                "execution_receipt": payload.get("execution_receipt"),
            })
        finished_ids = {span["span_id"] for span in completed}
        incomplete = sorted(span_id for span_id in starts if span_id not in finished_ids)
    except (json.JSONDecodeError, sqlite3.Error, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()

    stages: dict[str, dict[str, Any]] = {}
    metric_totals: dict[str, Decimal] = {}
    for span in completed:
        aggregate = stages.setdefault(span["stage"], {"spans": 0, "total_seconds": 0.0, "max_seconds": 0.0})
        aggregate["spans"] += 1
        aggregate["total_seconds"] += span["duration_seconds"]
        aggregate["max_seconds"] = max(aggregate["max_seconds"], span["duration_seconds"])
        for name, value in span["metrics"].items():
            try:
                numeric = Decimal(str(value))
            except InvalidOperation:
                continue
            if not numeric.is_finite():
                continue
            metric_totals[name] = metric_totals.get(name, Decimal("0")) + numeric
    for aggregate in stages.values():
        aggregate["total_seconds"] = round(aggregate["total_seconds"], 6)

    observed_wall = 0.0
    if completed:
        observed_wall = (
            max(_event_datetime(span["finished_at"]) for span in completed)
            - min(_event_datetime(span["started_at"]) for span in completed)
        ).total_seconds()
    worker_spans = [span for span in completed if span["stage"] == "worker"]
    for span in worker_spans:
        receipt = span.get("execution_receipt")
        if not isinstance(receipt, dict) or not SHA256_REF_RE.fullmatch(str(receipt.get("sha256") or "")):
            errors.append(f"worker span lacks an artifact-bound execution receipt: {span['span_id']}")
    timing = _orchestration_timing(completed)
    longest_stage = max(stages, key=lambda name: stages[name]["total_seconds"]) if stages else None
    report = {
        "schema_version": "research-run-metrics.v1",
        "status": "complete" if not errors and not incomplete else "incomplete",
        "run_id": args.run_id,
        "span_count": len(completed),
        "incomplete_span_ids": incomplete,
        "errors": errors,
        "observed_wall_seconds": round(observed_wall, 6),
        **timing,
        "longest_stage_by_total": longest_stage,
        "stages": stages,
        "reported_metric_totals": {name: str(value) for name, value in sorted(metric_totals.items())},
        "spans": completed,
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["status"] == "complete" else 1


# ---------- review ----------

def _months_since(d_str: str | None) -> float:
    if not d_str:
        return 0.0
    try:
        d = date.fromisoformat(str(d_str))
    except ValueError:
        return 0.0
    delta = date.today() - d
    return delta.days / 30.4375


def _velocity_weight(v: str | None) -> float:
    return {"high": 2.0, "medium": 1.0, "low": 0.4}.get(v or "medium", 1.0)


def _compute_staleness(r: dict[str, Any]) -> tuple[float, dict[str, Any]]:
    months = _months_since(r.get("reviewed"))
    vw = _velocity_weight(r.get("topic_velocity"))
    inbound = json.loads(r.get("inbound") or "[]")
    orphan = 1 if not inbound else 0
    # source_version_drift and corroboration_loss would require external checks;
    # default to 0 here (can be flagged manually in future)
    drift = 0
    loss = 0
    staleness = 0.4 * months * vw + 0.2 * drift + 0.2 * orphan + 0.2 * loss
    return staleness, {
        "months_since_reviewed": round(months, 2),
        "velocity_weight": vw,
        "orphan": orphan,
        "source_version_drift": drift,
        "corroboration_loss": loss,
    }


def cmd_review(args: argparse.Namespace) -> int:
    ensure_db()
    conn = db_connect()
    rows = [dict(r) for r in conn.execute(
        "SELECT slug, title, path, reviewed, topic_velocity, inbound, topics "
        "FROM entries WHERE status != 'archived'"
    ).fetchall()]
    conn.close()
    scored: list[dict[str, Any]] = []
    for r in rows:
        s, breakdown = _compute_staleness(r)
        if args.topic and args.topic not in json.loads(r.get("topics") or "[]"):
            continue
        scored.append({**r, "staleness": round(s, 3), "breakdown": breakdown})
    scored.sort(key=lambda row: float(row["staleness"]), reverse=True)
    top = scored[: args.n]

    if args.json:
        print(json.dumps(top, indent=2, default=str))
    else:
        if not top:
            print("No entries.")
        else:
            print(f"{'Score':>6}  {'Slug':50s}  {'Reviewed':10s}  {'Velocity':8s}  Title")
            for r in top:
                print(f"{r['staleness']:6.2f}  {r['slug']:50s}  {r['reviewed']:10s}  "
                      f"{(r.get('topic_velocity') or 'medium'):8s}  {r['title']}")

    # Write review-due.md
    lines = ["# Review Due\n", f"Last rebuilt: {today_iso()}. Top {len(top)} stale entries.\n\n",
             "| Staleness | Slug | Title | Reviewed | Velocity | Orphan |\n",
             "|---|---|---|---|---|---|\n"]
    for r in top:
        breakdown = r.get("breakdown")
        orphan = breakdown.get("orphan") if isinstance(breakdown, dict) else 0
        lines.append(
            f"| {r['staleness']} | [`{r['slug']}`]({r['path']}) | {r['title']} | "
            f"{r['reviewed']} | {r.get('topic_velocity') or 'medium'} | "
            f"{'yes' if orphan else 'no'} |\n"
        )
    content_path("review-due.md").write_text("".join(lines))
    return 0


# ---------- compress ----------

def cmd_compress(args: argparse.Namespace) -> int:
    """Archive current Raw section for later reversal. Notes/TL;DR regeneration
    is left to the host agent via a subsequent edit; this subcommand handles the
    reversible archival mechanic."""
    ensure_db()
    conn = db_connect()
    row = conn.execute("SELECT path FROM entries WHERE slug = ?", (args.slug,)).fetchone()
    if not row:
        print(f"ERROR: no entry: {args.slug}", file=sys.stderr)
        conn.close()
        return 2
    entry_path = Path(row["path"])
    conn.close()

    if not entry_path.exists():
        print(f"ERROR: entry file missing: {entry_path}", file=sys.stderr)
        return 2

    text = entry_path.read_text()
    fm, body = parse_frontmatter(text)
    sections = split_sections(body)

    # Archive pre-compress Raw content
    archive_raw = content_path("archive", "raw", f"{args.slug}.md")
    archive_raw.parent.mkdir(parents=True, exist_ok=True)
    ts = now_iso()
    archive_content = (
        f"---\nslug: {args.slug}\npre_compress_timestamp: {ts}\n---\n"
        f"## Raw (pre-compression)\n\n{sections['raw']}\n"
    )
    if archive_raw.exists():
        # Append
        archive_raw.write_text(archive_raw.read_text() + f"\n---\n\n{archive_content}")
    else:
        archive_raw.write_text(archive_content)

    # Log compression event
    log = index_path("verifier-log", args.slug)
    log.mkdir(parents=True, exist_ok=True)
    (log / f"compress-{ts.replace(':', '-')}.json").write_text(json.dumps({
        "event": "compress",
        "timestamp": ts,
        "raw_bytes_before": len(sections["raw"]),
        "archived_to": str(archive_raw),
    }, indent=2))

    # Trim Raw to a placeholder for host-agent per-source summaries.
    new_raw = (
        f"> Raw compressed {today_iso()}. Originals: [[archive/raw/{args.slug}]]\n\n"
        f"[Host agent: regenerate per-source 2–3 sentence summaries here, preserving URLs and "
        f"capture dates from the archived Raw.]\n"
    )
    new_body = re.sub(
        r"(## Raw\n)(.*?)(?=\n## |\Z)",
        lambda m: f"{m.group(1)}\n{new_raw}\n",
        body,
        count=1,
        flags=re.DOTALL,
    )
    if new_body == body:
        # No Raw section found — append placeholder
        new_body = body.rstrip() + f"\n\n## Raw\n\n{new_raw}"
    fm["reviewed"] = today_iso()
    entry_path.write_text(dump_frontmatter(fm, new_body))
    _reingest(entry_path)
    print(f"Compressed {args.slug}")
    print(f"  Original Raw archived to: {archive_raw}")
    print(f"  Now have the host agent edit the entry to regenerate per-source summaries.")
    return 0


# ---------- extract (Omniparse-only router) ----------
#
# Single backend: @tyroneross/omniparse CLI (Node.js, user-authored, MIT).
# Handles PDF, Excel, PPTX, Python, and directories. HTML URLs and plain
# text formats (.md/.txt/.json/.yaml) are routed to host-native fetch/read tools
# with a clear message — no extraction needed.
#
# All successful extracts flow through a SHA-256 content-hash cache at
# <index-root>/.extract-cache/<hash>-<flags>.md so re-reads are instant.
# --no-cache bypasses.

EXTRACT_CACHE_DIR = index_path(".extract-cache")

# Extensions Omniparse handles (PDF included).
OMNIPARSE_EXTS = {
    ".pdf",
    ".xlsx", ".xls", ".csv", ".tsv", ".ods", ".xlsb",
    ".pptx",
    ".py",
}

# Read-native formats — caller should use the host's read tool directly.
READ_NATIVE_EXTS = {".md", ".markdown", ".txt", ".json", ".yaml", ".yml"}

# Vendored Omniparse CLI — self-contained build lives alongside this script.
# Re-vendor by following vendor/omniparse/BUILD.md.
PLUGIN_ROOT = Path(__file__).resolve().parent
VENDORED_OMNIPARSE_BIN = PLUGIN_ROOT / "vendor" / "omniparse" / "dist" / "bin" / "omniparse.js"


def _find_omniparse() -> list[str] | None:
    """Command list to invoke Omniparse CLI, or None if unavailable.
    Resolution order:
      1. `omniparse` on PATH (allows a user-installed global override).
      2. Vendored self-contained build at vendor/omniparse/dist/bin/omniparse.js
         invoked via `node`.
    The research plugin ships a pre-built, self-contained vendored copy, so
    (2) is the primary code path. No node_modules install is required.
    """
    exe = shutil.which("omniparse")
    if exe:
        return [exe]
    node = shutil.which("node")
    if node and VENDORED_OMNIPARSE_BIN.exists():
        return [node, str(VENDORED_OMNIPARSE_BIN)]
    return None


def _cache_flag_signature(args: argparse.Namespace) -> str:
    """Stable representation of the Omniparse-affecting flags for cache key."""
    parts = [
        f"f={args.format or ''}",
        f"r={int(bool(args.recursive))}",
        f"sheet={args.sheet or ''}",
        f"no_notes={int(bool(args.no_notes))}",
    ]
    return "|".join(parts)


def _cache_key(path: Path, flag_sig: str) -> str:
    """SHA-256 of file bytes + flag signature; hex. Stable across runs.
    For directories, hashes a listing of (name, size, mtime) tuples."""
    h = hashlib.sha256()
    if path.is_dir():
        entries = []
        for p in sorted(path.rglob("*")):
            if p.is_file():
                st = p.stat()
                entries.append(f"{p.relative_to(path)}:{st.st_size}:{int(st.st_mtime)}")
        h.update("\n".join(entries).encode())
    else:
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    h.update(flag_sig.encode())
    return h.hexdigest()


def _cache_get(key: str) -> str | None:
    p = EXTRACT_CACHE_DIR / f"{key}.md"
    if p.exists():
        return p.read_text()
    return None


def _cache_put(key: str, markdown: str) -> None:
    EXTRACT_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    (EXTRACT_CACHE_DIR / f"{key}.md").write_text(markdown)


def _run_omniparse(args: argparse.Namespace, path: Path) -> tuple[int, str | None]:
    """Invoke Omniparse CLI. Returns (exit_code, captured_stdout_or_None).
    stdout is captured so we can both emit it and cache it. When --output is
    set, we pass -o through and return (rc, None)."""
    cmd_prefix = _find_omniparse()
    if cmd_prefix is None:
        print(
            "ERROR: Omniparse CLI not found. The vendored copy at\n"
            f"  {VENDORED_OMNIPARSE_BIN}\n"
            "is missing or `node` is not on PATH. Install Node.js >=18, or\n"
            "rebuild the vendored dist by following:\n"
            f"  {PLUGIN_ROOT / 'vendor' / 'omniparse' / 'BUILD.md'}",
            file=sys.stderr,
        )
        return 3, None

    cli = list(cmd_prefix) + [str(path)]
    if args.format:
        cli += ["-f", args.format]
    if args.recursive:
        cli += ["-r"]
    if args.output:
        cli += ["-o", args.output]
    if args.quiet:
        cli += ["-q"]
    if args.sheet:
        cli += ["--sheet", args.sheet]
    if args.no_notes:
        cli += ["--no-notes"]

    try:
        proc = subprocess.run(cli, capture_output=True, text=True, timeout=180)
    except subprocess.TimeoutExpired:
        print("ERROR: Omniparse timed out (180s)", file=sys.stderr)
        return 4, None
    except FileNotFoundError as e:
        print(f"ERROR: could not invoke Omniparse: {e}", file=sys.stderr)
        return 4, None

    if proc.stderr and not args.quiet:
        sys.stderr.write(proc.stderr)
    if proc.returncode != 0:
        return proc.returncode, None
    if args.output:
        print(f"Wrote {args.output}", file=sys.stderr)
        return 0, None
    return 0, proc.stdout


def cmd_extract(args: argparse.Namespace) -> int:
    target = args.target

    if target.startswith(("http://", "https://")):
        print(
            "This is a URL. Use the host agent's WebFetch tool for HTML pages. If you "
            "downloaded the file locally, re-run with the local path.",
            file=sys.stderr,
        )
        return 2

    path = Path(target).expanduser().resolve()
    if not path.exists():
        print(f"ERROR: path does not exist: {path}", file=sys.stderr)
        return 2

    # Directory: Omniparse walks recursively when -r is passed.
    if path.is_dir():
        if not args.recursive:
            print(
                f"'{path}' is a directory. Pass -r/--recursive to process its "
                f"contents (Omniparse walks and concatenates).",
                file=sys.stderr,
            )
            return 2
        return _extract_and_cache(args, path)

    ext = path.suffix.lower()

    # Route HTML and plain-text formats back to host-native tools.
    if ext in (".html", ".htm"):
        print(
            "Local HTML file. Use WebFetch for URLs, or Read for a local HTML "
            "file — Omniparse does not add value here.",
            file=sys.stderr,
        )
        return 2
    if ext in READ_NATIVE_EXTS:
        print(
            f"'{ext}' files are best handled by the host's read tool directly "
            f"(no extraction needed).",
            file=sys.stderr,
        )
        return 2
    if ext not in OMNIPARSE_EXTS:
        supported = ", ".join(sorted(OMNIPARSE_EXTS))
        print(
            f"Extension '{ext}' is not supported by Omniparse. Supported: "
            f"{supported}. For .md/.txt/.json/.yaml use the host's read tool.",
            file=sys.stderr,
        )
        return 2

    return _extract_and_cache(args, path)


def _extract_and_cache(args: argparse.Namespace, path: Path) -> int:
    """Cache-aware Omniparse dispatch. Streams stdout OR writes --output."""
    flag_sig = _cache_flag_signature(args)
    use_cache = not args.no_cache and args.output is None

    if use_cache:
        key = _cache_key(path, flag_sig)
        cached = _cache_get(key)
        if cached is not None:
            if not args.quiet:
                print(f"(cache hit: {key[:12]})", file=sys.stderr)
            sys.stdout.write(cached)
            return 0

    rc, captured = _run_omniparse(args, path)
    if rc != 0:
        return rc

    if captured is not None:
        sys.stdout.write(captured)
        if use_cache:
            _cache_put(_cache_key(path, flag_sig), captured)
    return 0


# ---------- recategorize ----------

def _infer_subprefix(slug: str, top: str) -> str:
    """Given a slug like 'prompting.techniques.few-shot', return 'prompting.techniques' (one level deeper than top)."""
    rest = slug[len(top) + 1:] if slug.startswith(top + ".") else slug
    parts = rest.split(".")
    if len(parts) <= 1:
        # No deeper segment; use the slug itself as a leaf marker
        return f"{top}.<leaf>"
    return f"{top}.{parts[0]}"


def cmd_recategorize(args: argparse.Namespace) -> int:
    """Read-only suggestion mode by default. With --apply --plan <file>, perform moves."""
    ensure_db()
    conn = db_connect()
    rows = [dict(r) for r in conn.execute(
        "SELECT slug, title, topics, tldr FROM entries WHERE status != 'archived' ORDER BY slug"
    ).fetchall()]
    conn.close()

    by_top: dict[str, list[dict]] = {}
    for r in rows:
        by_top.setdefault(top_level_topic(r["slug"]), []).append(r)

    suggestions: list[dict] = []
    for top, entries in sorted(by_top.items()):
        if len(entries) <= args.threshold:
            continue
        # Cluster by inferred sub-prefix
        clusters: dict[str, list[str]] = {}
        for e in entries:
            sub = _infer_subprefix(e["slug"], top)
            clusters.setdefault(sub, []).append(e["slug"])
        suggestion = {
            "top_level": top,
            "current_count": len(entries),
            "proposed_clusters": {k: sorted(v) for k, v in sorted(clusters.items(), key=lambda x: -len(x[1]))},
        }
        suggestions.append(suggestion)

    if args.json:
        print(json.dumps({"threshold": args.threshold, "suggestions": suggestions}, indent=2))
        return 0

    if not suggestions:
        print(f"No top-level topics exceed threshold of {args.threshold} entries.")
        return 0

    print(f"# Recategorization suggestions (threshold: {args.threshold} entries per top-level)\n")
    for s in suggestions:
        proposals = ", ".join(f"{k}.* ({len(v)})" for k, v in s["proposed_clusters"].items())
        print(f"- {s['top_level']}/ has {s['current_count']} entries \u2014 consider splitting: {proposals}")
        for cluster_name, slugs in s["proposed_clusters"].items():
            print(f"    {cluster_name}:")
            for sl in slugs:
                print(f"      - {sl}")
        print()

    if args.apply:
        if not args.plan:
            print("ERROR: --apply requires --plan <file.json> with explicit slug renames.", file=sys.stderr)
            return 2
        plan_path = Path(args.plan).expanduser().resolve()
        if not plan_path.exists():
            print(f"ERROR: plan file not found: {plan_path}", file=sys.stderr)
            return 2
        try:
            plan = json.loads(plan_path.read_text())
        except json.JSONDecodeError as e:
            print(f"ERROR: invalid JSON in plan: {e}", file=sys.stderr)
            return 2
        if not isinstance(plan, dict) or "renames" not in plan:
            print("ERROR: plan must be {\"renames\": {\"old.slug\": \"new.slug\", ...}}", file=sys.stderr)
            return 2
        renames = plan["renames"]
        moved = 0
        conn = db_connect()
        for old_slug, new_slug in renames.items():
            row = conn.execute("SELECT path FROM entries WHERE slug = ?", (old_slug,)).fetchone()
            if not row:
                print(f"  SKIP: {old_slug} (not in DB)")
                continue
            old_path = Path(row["path"])
            if not old_path.exists():
                print(f"  SKIP: {old_slug} (file missing)")
                continue
            new_top = top_level_topic(new_slug)
            new_path = content_path("topics", new_top, f"{new_slug}.md")
            new_path.parent.mkdir(parents=True, exist_ok=True)
            text = old_path.read_text()
            fm, body = parse_frontmatter(text)
            fm["slug"] = new_slug
            new_path.write_text(dump_frontmatter(fm, body))
            # Leave a redirect stub at the old location
            old_path.write_text(
                f"---\nstatus: archived\nredirect: ../../topics/{new_top}/{new_slug}.md\n"
                f"archived: {today_iso()}\n---\nMoved to [[{new_slug}]] via recategorize.\n"
            )
            conn.execute(
                "UPDATE entries SET slug = ?, path = ? WHERE slug = ?",
                (new_slug, str(new_path), old_slug),
            )
            moved += 1
            print(f"  MOVED: {old_slug} -> {new_slug}")
        conn.commit()
        conn.close()
        if moved:
            _rebuild_indexes()
            _rebuild_portfolio()
        print(f"\nApplied {moved} renames.")
    else:
        print("Read-only mode. To apply, build a JSON plan and re-run with: --apply --plan <plan.json>")
        print('Plan format: {"renames": {"old.slug": "new.slug", ...}}')
    return 0


# ---------- ingest ----------

def _slugify(s: str) -> str:
    s = s.strip().lower()
    s = re.sub(r"[^\w\s.-]", "", s)
    s = re.sub(r"\s+", "-", s)
    s = re.sub(r"-+", "-", s).strip("-.")
    return s or "untitled"


def _draft_entry_from_md(path: Path, project: str | None, topics: list[str]) -> dict:
    """Deterministic extraction: title from first H1 or filename, slug from filename."""
    text = path.read_text()
    # If it already has frontmatter, keep it; otherwise derive
    fm, body = parse_frontmatter(text)
    if not fm:
        body = text
        h1 = re.search(r"^#\s+(.+?)\s*$", text, re.MULTILINE)
        title = h1.group(1).strip() if h1 else path.stem
        slug_base = _slugify(path.stem)
        # If no topic specified, use first slug segment or "ingest"
        top = topics[0] if topics else "ingest"
        slug = slug_base if "." in slug_base else f"{top}.{slug_base}"
        fm = {
            "slug": slug,
            "title": title,
            "topics": topics or [top],
            "projects": [project] if project else [],
            "status": "fleeting",
            "workflow": "general",
            "created": today_iso(),
            "reviewed": today_iso(),
            "topic_velocity": "medium",
            "tags": [],
            "confidence": "inferred",
            "corroboration": 0,
            "sources": [],
            "related": [],
            "inbound": [],
        }
    else:
        if not isinstance(fm, dict):
            raise ValueError("frontmatter must be an object")
        # Match save's treatment of explicit nulls before appending CLI tags.
        for field in ("projects", "topics"):
            if fm.get(field) is None:
                fm[field] = []
            if not isinstance(fm[field], list):
                raise ValueError(f"{field} must be a list")
        if project and project not in (fm.get("projects") or []):
            fm.setdefault("projects", []).append(project)
        for t in topics:
            if t not in (fm.get("topics") or []):
                fm.setdefault("topics", []).append(t)
    # Ensure body has the three sections; if not, treat existing body as Notes
    if "## TL;DR" not in body and "## Notes" not in body and "## Raw" not in body:
        body = (
            "## TL;DR\n\n_Pending synthesis._\n\n"
            "## Notes\n\n" + body.strip() + "\n\n"
            "## Raw\n\n_Source preserved at ingest path._\n"
        )
    return {"frontmatter": fm, "body": body, "source_path": str(path)}


def cmd_ingest(args: argparse.Namespace) -> int:
    src = Path(args.path).expanduser().resolve()
    if not src.exists():
        print(f"ERROR: path not found: {src}", file=sys.stderr)
        return 2

    files = [src] if src.is_file() else sorted(
        p for p in src.rglob("*") if p.is_file() and p.suffix.lower() in (".md", ".markdown")
    )
    if not files or (not args.inbox and src.is_file() and src.suffix.lower() not in (".md", ".markdown")):
        print(f"No markdown files found at {src}", file=sys.stderr)
        return 1

    if args.inbox:
        # Just copy raw files to the content-root inbox, no draft, no save
        ensure_layout()
        inbox = content_path("inbox")
        inbox.mkdir(parents=True, exist_ok=True)
        copied = 0
        for f in files:
            dest = inbox / f.name
            # If collision, suffix
            n = 2
            while dest.exists():
                dest = inbox / f"{f.stem}-{n}{f.suffix}"
                n += 1
            shutil.copy2(f, dest)
            copied += 1
            if not args.json:
                print(f"  inbox: {dest}")
        if args.json:
            print(json.dumps({"copied": copied, "inbox": str(inbox)}))
        else:
            print(f"\nCopied {copied} file(s) to {inbox}")
        return 0

    topics = [t.strip() for t in (args.topics or "").split(",") if t.strip()]
    drafts: list[dict] = []
    seen: dict[str, Path] = {}
    for f in files:
        try:
            draft = _draft_entry_from_md(f, args.project, topics)
        except ValueError as exc:
            print(f"ERROR: {f}: {exc}", file=sys.stderr)
            return 2
        slug = draft["frontmatter"].get("slug")
        if isinstance(slug, str):
            if slug in seen:
                print(f"ERROR: duplicate slug {slug!r} in {seen[slug]} and {f}", file=sys.stderr)
                return 2
            seen[slug] = f
        drafts.append(draft)

    if not args.json:
        for d in drafts:
            fm = d["frontmatter"]
            print(f"\n--- DRAFT: {fm.get('slug', '(missing slug)')} (from {d['source_path']}) ---")
            print(dump_frontmatter(fm, d["body"]))

    if args.save:
        run_id = getattr(args, "run_id", None) or os.environ.get("RESEARCH_RUN_ID") or _new_id("run")
        # Never derive a staging path from untrusted frontmatter. Keep JSON on stdout.
        output = sys.stdout
        with tempfile.TemporaryDirectory() as directory, redirect_stdout(sys.stderr if args.json else output):
            tmp = Path(directory) / "draft.md"
            saved = 0
            result = 0
            actor = _actor_from_args(args)
            try:
                for d in drafts:
                    tmp.write_text(dump_frontmatter(d["frontmatter"], d["body"]))
                    save_args = argparse.Namespace(
                        **actor, run_id=run_id, batch=True, file=str(tmp), move_source=False, skip_symlink=False,
                        skip_index=True, no_index=True, with_project_index=False,
                    )
                    result = cmd_save(save_args)
                    if result:
                        print(f"Failed to save {d['source_path']} after {saved} save(s)", file=sys.stderr)
                        break
                    d["canonical_path"] = str(save_args.saved_path)
                    saved += 1
            finally:
                if saved:
                    _rebuild_indexes(changed={Path(d["canonical_path"]).stem for d in drafts[:saved]})
                    _rebuild_portfolio()
            for d in drafts[:saved]:
                d["frontmatter"], d["body"] = parse_frontmatter(Path(d["canonical_path"]).read_text())
            if saved:
                conn = db_connect()
                with conn:
                    _append_event(conn, event_type="ingest.failed" if result else "ingest.completed",
                                  run_id=run_id, actor_type=actor["actor_type"], actor_id=actor["actor_id"],
                                  payload={"requested": len(drafts), "saved": saved,
                                           "slugs": [d["frontmatter"]["slug"] for d in drafts[:saved]]},
                                  actor_snapshot=actor)
                    if not result:
                        _complete_run(conn, run_id, actor, drafts[-1]["frontmatter"]["slug"])
                conn.close()
            if result:
                if args.json:
                    print(json.dumps({"error": "save failed", "failed": drafts[saved]["source_path"],
                                      "saved": drafts[:saved]}, default=str), file=output)
                return result
            print(f"\nSaved {len(drafts)} draft(s).")
    if args.json:
        print(json.dumps(drafts, indent=2, default=str))
    elif not args.save:
        print("\n(dry run — pass --save to persist; or pipe to /research:save manually)")
    return 0


# ---------- source relevance ----------

def _source_relevance(request):
    """Check scope using independently coded facets. No inference of factual truth."""
    _ep_fields(request, {"claim", "source", "reference", "finding", "stance"}, "relevance")
    facets = ("context", "intervention", "outcome")
    for name in ("claim", "source"):
        _ep_fields(request[name], set(facets), name)
        for key, value in request[name].items():
            if name == "source" and value is None:
                continue
            if not _ep_text(value):
                raise ValueError(f"{name}.{key} must be a nonempty label")
    if not all(_ep_text(request[k]) for k in ("reference", "finding")):
        raise ValueError("reference and finding required")
    stance = request["stance"]
    if stance not in ("supports", "contradicts", "unclear"):
        raise ValueError("invalid stance")

    def normalize(value):
        return " ".join(value.casefold().split())

    missing, mismatches = [], []
    for key in facets:
        observed = request["source"][key]
        if observed is None:
            missing.append(key)
        elif normalize(observed) != normalize(request["claim"][key]):
            mismatches.append(key)
    scope = "indirect" if mismatches else "unknown" if missing else "direct"
    return {"scope": scope, "stance": stance, "missing": missing, "mismatches": mismatches,
            "direct_support": scope == "direct" and stance == "supports",
            "reference": request["reference"]}


def cmd_relevance(args):
    try:
        print(json.dumps(_source_relevance(_ep_json(args.request)), ensure_ascii=False))
    except (ValueError, RecursionError) as exc:
        print(f"ERROR: invalid relevance request: {exc}", file=sys.stderr)
        return 2
    return 0


# ---------- adaptive grouping and evidence convergence ----------

def _entropy(labels):
    """Shannon entropy for one equally weighted observation per label, in bits."""
    counts = Counter(labels)
    n = sum(counts.values())
    return math.fsum((k / n) * math.log2(n / k) for k in counts.values())


def _partition_metrics(groups, targets):
    """Aligned categorical labels. No numeric ordering is implied by a label."""
    if not groups or len(groups) != len(targets):
        raise ValueError("partition and target must cover the same nonempty population")
    counts = Counter(groups)
    n, k = len(groups), len(counts)
    h, target_h = _entropy(groups), _entropy(targets)
    joint = _entropy(zip(groups, targets))
    gain = max(0.0, min(h, target_h, h + target_h - joint))
    return {
        "items": n, "groups": k, "sizes": sorted(counts.values(), reverse=True),
        "partition_bits": h, "balance": h / math.log2(k) if k > 1 else None,
        "effective_groups": 2 ** h, "singleton_share": sum(c == 1 for c in counts.values()) / n,
        "same_group_probability": sum((c / n) ** 2 for c in counts.values()),
        "target_bits": target_h, "residual_bits": target_h - gain, "gain_bits": gain,
        "gain_ratio": gain / h if h else None,
        "variation_of_information_bits": max(0.0, h + target_h - 2 * gain),
    }


def _grouping(tree, targets):
    """Check a nested partition, retaining the local tradeoff for every split."""
    leaves, checks = {}, []

    def visit(node, path):
        if isinstance(node, list):
            if not node:
                raise ValueError(f"empty group at {path}")
            for item in node:
                if item not in targets or item in leaves:
                    raise ValueError(f"unknown or repeated item {item} at {path}")
                leaves[item] = path
            return node
        if not isinstance(node, dict) or set(node) != {"dimension", "groups"}:
            raise ValueError(f"expected a single dimension and groups at {path}")
        dimension, children = node["dimension"], node["groups"]
        if not _ep_text(dimension) or not isinstance(children, dict) or len(children) < 2:
            raise ValueError(f"invalid dimension or redundant split at {path}")
        members, labels = [], []
        for name, child in children.items():
            if not _ep_text(name):
                raise ValueError("empty group name")
            ids = visit(child, path + (name,))
            members.extend(ids)
            labels.extend([name] * len(ids))
        metrics = _partition_metrics(labels, [targets[i] for i in members])
        if metrics["gain_bits"] < 1e-12:
            advice = "merge_for_this_target"
        elif metrics["singleton_share"] == 1:
            advice = "review_singletons"
        else:
            advice = "candidate_split"
        checks.append({"path": path, "dimension": dimension, "advice": advice, **metrics})
        return members

    visit(tree, ())
    missing = sorted(set(targets) - leaves.keys())
    if missing:
        raise ValueError(f"uncovered items: {missing}")
    scores = _partition_metrics([leaves[i] for i in targets], list(targets.values()))
    return {"assignments": leaves, "splits": checks, **scores}


def _family_holdout(assignments, targets, sources):
    """Fixed assignments, no fitting. Predict only on a unique out-of-family mode."""
    counts = Counter()
    for item, group in assignments.items():
        family = sources[item]["family"]
        if family is None:
            counts["unscored"] += 1
            continue
        votes = Counter(targets[j] for j, other in assignments.items()
                        if group == other and sources[j]["family"] not in (family, None))
        modes = votes.most_common(2)
        if not modes or (len(modes) > 1 and modes[0][1] == modes[1][1]):
            counts["abstained"] += 1
        else:
            counts["correct" if modes[0][0] == targets[item] else "wrong"] += 1
    return {key: counts[key] for key in ("correct", "wrong", "abstained", "unscored")}


def _claim_state(observations, threshold):
    families = {kind: sorted({o["family"] for o in observations
                              if o["stance"] == kind and o["family"] is not None})
                for kind in ("support", "oppose")}
    stances = {o["stance"] for o in observations}
    if "oppose" in stances:
        status = "contested" if "support" in stances else "opposed"
    elif len(families["support"]) >= threshold:
        status = "corroborated"
    elif families["support"]:
        status = "limited_support"
    elif "support" in stances:
        status = "unknown_lineage"
    else:
        status = "unsubstantiated_in_scope"
    return {"status": status, "families": families, "observations": list(observations)}


def _evaluate_convergence(plan, root):
    """Replay reviewed evidence. Identity and passage checks do not establish entailment."""
    _ep_fields(plan, {"version", "objective", "target", "window", "min_families", "round_budget",
                      "claims", "sources", "rounds", "partitions", "baseline"}, "convergence")
    if (type(plan["version"]) is not int or plan["version"] != 1
            or not _ep_text(plan["objective"]) or not _ep_text(plan["target"])):
        raise ValueError("expected version 1, objective and target")
    window, threshold, budget = plan["window"], plan["min_families"], plan["round_budget"]
    if any(type(x) is not int or x < 1 for x in (window, threshold, budget)) or threshold < 2:
        raise ValueError("positive integer window and budget required, min_families must be at least two")
    claims, sources, rounds = plan["claims"], plan["sources"], plan["rounds"]
    for mapping in (claims, sources, plan["partitions"]):
        if not isinstance(mapping, dict) or not mapping or not all(map(_ep_text, mapping)):
            raise ValueError("claims, sources and partitions require named items")
    if not all(map(_ep_text, claims.values())) or len(set(claims.values())) != len(claims):
        raise ValueError("claims must be distinct nonempty statements")
    if not isinstance(rounds, list) or not 1 <= len(rounds) <= budget:
        raise ValueError("expected one or more rounds within budget")
    targets, identities, hashes = {}, set(), set()
    for sid, source in sources.items():
        _ep_fields(source, {"target", "basis", "path", "locator", "identity", "family", "sha256", "links"},
                   sid, {"exclusion"})
        if not all(_ep_text(source[key]) for key in ("target", "basis", "path", "locator", "identity")):
            raise ValueError(f"{sid}: missing source metadata")
        if source["family"] is not None and not _ep_text(source["family"]):
            raise ValueError(f"{sid}: use null for unknown independence")
        path = _evaluation_file(root, root, source["path"])
        content = path.read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        identity = _canonical_source_url(source["identity"])
        if digest != source["sha256"] or digest in hashes or identity in identities:
            raise ValueError(f"{sid}: changed or duplicate source")
        hashes.add(digest)
        identities.add(identity)
        targets[sid] = source["target"]
        fm, body = parse_frontmatter(content.decode("utf-8"), fatal=False)
        if not isinstance(fm, dict) or fm.get("workflow") != "collection":
            raise ValueError(f"{sid}: use a source note, not a synthesis")
        references = fm.get("sources") or []
        if len(references) != 1 or not isinstance(references[0], dict):
            raise ValueError(f"{sid}: expected exactly one source per note")
        ref = references[0]
        if (_canonical_source_url(ref.get("url") or ref.get("source_url") or "") != identity
                or ref.get("locator") != source["locator"]):
            raise ValueError(f"{sid}: source identity or locator mismatch")
        raw = split_sections(body)["raw"]
        if not raw:
            raise ValueError(f"{sid}: expected a Raw section")
        if not isinstance(source["links"], dict) or (not source["links"] and not _ep_text(source.get("exclusion"))):
            raise ValueError(f"{sid}: supply claim links or an exclusion reason")
        for cid, link in source["links"].items():
            _ep_fields(link, {"stance", "quote"}, f"{sid}/{cid}")
            if cid not in claims or link["stance"] not in ("support", "oppose", "mention"):
                raise ValueError(f"{sid}: invalid claim link {cid}")
            if not _ep_text(link["quote"]) or link["quote"] not in raw:
                raise ValueError(f"{sid}: missing passage for {cid}")

    partitions = {name: _grouping(tree, targets) for name, tree in plan["partitions"].items()}
    baseline = partitions[plan["baseline"]]
    for result in partitions.values():
        result["family_holdout"] = _family_holdout(result["assignments"], targets, sources)
        pair = _partition_metrics([baseline["assignments"][i] for i in targets],
                                  [result["assignments"][i] for i in targets])
        result["distance_from_baseline_bits"] = pair["variation_of_information_bits"]
        result["gain_over_baseline_bits"] = result["gain_bits"] - baseline["gain_bits"]

    history = {cid: [] for cid in claims}
    seen, signals, concepts = set(), set(), set()
    trace, quiet = [], 0
    for index, step in enumerate(rounds, 1):
        _ep_fields(step, {"query", "access_gap", "inspected", "concepts"}, f"round {index}")
        if not _ep_text(step["query"]) or type(step["access_gap"]) is not bool:
            raise ValueError(f"round {index}: expected query and boolean access_gap")
        ids, additions = step["inspected"], step["concepts"]
        if any(not isinstance(a, list) or not all(map(_ep_text, a)) or len(a) != len(set(a))
               for a in (ids, additions)) or not set(ids) <= sources.keys():
            raise ValueError(f"round {index}: invalid inspected sources or concepts")
        fresh = sorted(set(ids) - seen)
        new_concepts = sorted(set(additions) - concepts)
        if additions and not ids:
            raise ValueError("concepts require inspected evidence")
        concepts.update(additions)
        seen.update(fresh)
        changes = []
        for sid in fresh:
            source = sources[sid]
            for cid, link in source["links"].items():
                stance, family = link["stance"], source["family"]
                history[cid].append({"source": sid, "family": family, "locator": source["locator"], **link})
                signal = (cid, stance, family)
                if stance != "mention" and (signal not in signals or family is None):
                    signals.add(signal)
                    changes.append(signal)
        states = {cid: _claim_state(obs, threshold)["status"] for cid, obs in history.items()}
        gaps = [cid for cid, status in states.items() if status != "corroborated"]
        relevant = any(sources[sid]["links"] for sid in fresh)
        qualified = relevant and not step["access_gap"] and not changes and not new_concepts and not gaps
        quiet = quiet + 1 if qualified else 0
        trace.append({"round": index, "query": step["query"], "new_sources": fresh,
                      "new_concepts": new_concepts, "new_signals": changes, "claims": states,
                      "access_gap": step["access_gap"], "quiet_rounds": quiet})
    if seen != sources.keys():
        raise ValueError(f"uninspected sources: {sorted(sources.keys() - seen)}")
    if any(step["access_gap"] for step in rounds):
        decision = "access_incomplete"
    elif quiet >= window:
        decision = "saturated_in_scope"
    elif len(rounds) == budget:
        decision = "budget_exhausted"
    else:
        decision = "continue"
    return {"decision": decision, "unresolved": gaps, "rounds": trace, "partitions": partitions,
            "inspected_sources": len(seen),
            "known_families": len({s["family"] for s in sources.values()} - {None}),
            "claims": {cid: {"statement": claims[cid], **_claim_state(obs, threshold)}
                       for cid, obs in history.items()}}


def cmd_convergence(args):
    try:
        path = Path(args.file).expanduser().resolve()
        plan = _ep_json(path.read_text(encoding="utf-8"))
        result = _evaluate_convergence(plan, path.parent)
        report = {"version": 1, "plan_sha256": _sha256_text(_canonical_json(plan)),
                  "engine_sha256": _file_sha256(Path(__file__)), "plan": plan, **result}
        text = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False)
        if args.out:
            def private_file(name, flags):
                return os.open(name, flags, 0o600)

            with open(Path(args.out).expanduser(), "x", encoding="utf-8", opener=private_file) as f:
                f.write(text + "\n")
        else:
            print(text)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        print(f"ERROR: invalid convergence run: {exc}", file=sys.stderr)
        return 2
    return 0


# ---------- evaluation audit ----------

def _normalized_sha256(value: object) -> str:
    text = str(value or "").strip().lower()
    return text.removeprefix("sha256:")


def _evaluation_file(root: Path, base: Path, raw_path: object) -> Path:
    relative = Path(str(raw_path or ""))
    if not str(relative) or relative.is_absolute():
        raise ValueError(f"evaluation artifact path must be relative: {raw_path!r}")
    target = (base / relative).resolve()
    if not target.is_relative_to(root):
        raise ValueError(f"evaluation artifact escapes root: {raw_path!r}")
    return target


def _artifact_references(value: object) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(value, dict):
        if "path" in value or "sha256" in value:
            found.append(value)
        for child in value.values():
            found.extend(_artifact_references(child))
    elif isinstance(value, list):
        for child in value:
            found.extend(_artifact_references(child))
    return found


def _bounded_control_files(root: Path, search_root: Path, pattern: str) -> tuple[list[Path], list[str]]:
    files: list[Path] = []
    errors: list[str] = []
    if not search_root.exists():
        return files, errors
    resolved_search = search_root.resolve()
    if not resolved_search.is_relative_to(root):
        return files, [f"control-file search root escapes evaluation root: {search_root}"]
    for candidate in sorted(search_root.rglob(pattern)):
        if candidate.is_symlink():
            errors.append(f"control file may not be a symlink: {candidate}")
            continue
        try:
            relative = candidate.relative_to(search_root)
            resolved = _evaluation_file(root, resolved_search, relative)
        except ValueError as exc:
            errors.append(f"{candidate}: {exc}")
            continue
        if not resolved.is_relative_to(resolved_search):
            errors.append(f"control file escapes its search root: {candidate}")
        elif not resolved.is_file():
            errors.append(f"control file is not a regular file: {candidate}")
        else:
            files.append(resolved)
    return sorted(set(files)), errors


def _check_sha_manifest(root: Path, manifest: Path) -> tuple[int, list[str]]:
    checked = 0
    errors: list[str] = []
    for line_number, raw_line in enumerate(manifest.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split(maxsplit=1)
        if len(parts) != 2 or not re.fullmatch(r"[0-9a-f]{64}", _normalized_sha256(parts[0])):
            errors.append(f"{manifest}:{line_number}: malformed SHA-256 row")
            continue
        relative = parts[1].lstrip("* ")
        try:
            target = _evaluation_file(root, manifest.parent, relative)
        except ValueError as exc:
            errors.append(f"{manifest}:{line_number}: {exc}")
            continue
        checked += 1
        if not target.is_file():
            errors.append(f"{manifest}:{line_number}: missing {relative}")
        elif _file_sha256(target) != _normalized_sha256(parts[0]):
            errors.append(f"{manifest}:{line_number}: hash mismatch {relative}")
    return checked, errors


def cmd_eval_check(args: argparse.Namespace) -> int:
    root = Path(args.root).expanduser().resolve()
    if not root.is_dir():
        print(json.dumps({"status": "invalid", "errors": [f"evaluation root is not a directory: {root}"]}, indent=2))
        return 2

    errors: list[str] = []
    manifest_files, discovery_errors = _bounded_control_files(root, root, "MANIFEST.sha256")
    errors.extend(discovery_errors)
    manifest_artifacts = 0
    for manifest in manifest_files:
        try:
            checked, manifest_errors = _check_sha_manifest(root, manifest)
        except OSError as exc:
            checked, manifest_errors = 0, [f"{manifest}: {exc}"]
        manifest_artifacts += checked
        errors.extend(manifest_errors)

    trial_files, discovery_errors = _bounded_control_files(root, root, "trial.json")
    errors.extend(discovery_errors)
    trial_artifacts = 0
    queries: set[str] = set()
    arms: set[str] = set()
    for trial_path in trial_files:
        try:
            trial = json.loads(trial_path.read_text(encoding="utf-8"))
            if not isinstance(trial, dict):
                raise ValueError("trial must be a JSON object")
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            errors.append(f"{trial_path}: {exc}")
            continue
        if trial.get("query_id"):
            queries.add(str(trial["query_id"]))
        else:
            errors.append(f"{trial_path}: trial lacks query_id")
        if trial.get("arm_id"):
            arms.add(str(trial["arm_id"]))
        for reference in _artifact_references(trial.get("artifacts")):
            trial_artifacts += 1
            if not reference.get("path"):
                errors.append(f"{trial_path}: artifact reference lacks path")
                continue
            if not reference.get("sha256"):
                errors.append(f"{trial_path}: artifact reference lacks SHA-256 for {reference['path']}")
                continue
            try:
                target = _evaluation_file(root, trial_path.parent, reference["path"])
            except ValueError as exc:
                errors.append(f"{trial_path}: {exc}")
                continue
            expected = _normalized_sha256(reference["sha256"])
            if not re.fullmatch(r"[0-9a-f]{64}", expected):
                errors.append(f"{trial_path}: malformed artifact hash for {reference['path']}")
            elif not target.is_file():
                errors.append(f"{trial_path}: missing artifact {reference['path']}")
            elif _file_sha256(target) != expected:
                errors.append(f"{trial_path}: hash mismatch {reference['path']}")

    package_files, discovery_errors = _bounded_control_files(root, root, "package_manifest.json")
    errors.extend(discovery_errors)
    output_bindings: dict[str, set[tuple[str, str]]] = {}
    for package_path in package_files:
        try:
            package = json.loads(package_path.read_text(encoding="utf-8"))
            if not isinstance(package, dict):
                raise ValueError("package manifest must be a JSON object")
            output_id = str(package.get("blind_output_id") or "")
            query_id = str(package.get("blind_query_id") or "")
            repetition_id = str(package.get("blind_repetition_id") or "")
            if not output_id or not query_id or not repetition_id:
                raise ValueError("package manifest lacks blind output/query/repetition binding")
            output_bindings.setdefault(output_id, set()).add((query_id, repetition_id))
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            errors.append(f"{package_path}: {exc}")

    mapping_files, discovery_errors = _bounded_control_files(root, root, "arm_mapping.json")
    errors.extend(discovery_errors)
    for mapping_path in mapping_files:
        try:
            mapping_payload = json.loads(mapping_path.read_text(encoding="utf-8"))
            if not isinstance(mapping_payload, dict):
                raise ValueError("arm mapping must be a JSON object")
            raw_mapping = mapping_payload.get("mapping")
            if isinstance(raw_mapping, list):
                mapping_entries = raw_mapping
            elif isinstance(raw_mapping, dict):
                mapping_entries = list(raw_mapping.values())
            else:
                raise ValueError("arm mapping must contain a mapping list or object")
            for item in mapping_entries:
                if isinstance(item, dict) and not item.get("blind_output_id"):
                    continue
                if not isinstance(item, dict):
                    raise ValueError("arm mapping entry lacks blind_output_id")
                output_id = str(item["blind_output_id"])
                queries_for_output = {
                    str(value) for value in (item.get("blind_query_id"), item.get("query_id")) if value
                }
                repetitions_for_output = {
                    str(value) for value in (item.get("blind_repetition_id"), item.get("repetition_id")) if value
                }
                for query_id in queries_for_output:
                    for repetition_id in repetitions_for_output:
                        output_bindings.setdefault(output_id, set()).add((query_id, repetition_id))
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            errors.append(f"{mapping_path}: {exc}")

    audits_root = root / "audits"
    audit_files, discovery_errors = _bounded_control_files(root, audits_root, "*.json")
    errors.extend(discovery_errors)
    valid_audits = 0
    audit_ids: set[str] = set()
    audit_file_hashes: set[str] = set()
    audit_body_hashes: set[str] = set()
    auditor_ids: set[str] = set()
    auditors_by_output: dict[str, set[str]] = {}
    for audit_path in audit_files:
        try:
            payload = json.loads(audit_path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("audit JSON must be an object")
            required = ("audit_id", "auditor_id", "blind_output_id", "query_id", "repetition_id")
            missing = [field for field in required if not str(payload.get(field) or "").strip()]
            if missing:
                raise ValueError(f"audit lacks required fields: {','.join(missing)}")
            audit_id = str(payload["audit_id"])
            auditor_id = str(payload["auditor_id"])
            output_id = str(payload["blind_output_id"])
            binding = (str(payload["query_id"]), str(payload["repetition_id"]))
            attestation = payload.get("auditor_independence_attestation")
            attested = attestation is True or (isinstance(attestation, dict) and attestation.get("attested") is True)
            statement = (
                attestation.get("statement") if isinstance(attestation, dict) else None
            ) or payload.get("independence_attestation_text") or payload.get("independence_attestation")
            if not attested or not str(statement or "").strip():
                raise ValueError("audit lacks a positive, explained independence attestation")
            if audit_id in audit_ids:
                raise ValueError(f"duplicate audit_id: {audit_id}")
            if binding not in output_bindings.get(output_id, set()):
                raise ValueError(f"audit output/query/repetition binding is not declared by a package manifest: {output_id}")
            file_hash = "sha256:" + _file_sha256(audit_path)
            audit_body = dict(payload)
            audit_body.pop("audit_id", None)
            body_hash = "sha256:" + _sha256_text(_canonical_json(audit_body))
            if body_hash in audit_body_hashes:
                raise ValueError(f"duplicate audit body hash: {body_hash}")
            audit_ids.add(audit_id)
            audit_file_hashes.add(file_hash)
            audit_body_hashes.add(body_hash)
            auditor_ids.add(auditor_id)
            auditors_by_output.setdefault(output_id, set()).add(auditor_id)
            valid_audits += 1
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            errors.append(f"{audit_path}: {exc}")

    for required_query in args.require_query or []:
        if required_query not in queries:
            errors.append(f"required query is absent from trial manifests: {required_query}")
    if not manifest_files:
        errors.append("evaluation contains no MANIFEST.sha256 control files")
    if not trial_files:
        errors.append("evaluation contains no trial.json control files")
    if args.min_independent_audits and valid_audits < args.min_independent_audits:
        errors.append(
            f"independent audit count {valid_audits} is below required {args.min_independent_audits}"
        )
    if args.min_independent_audits and len(auditor_ids) < args.min_independent_audits:
        errors.append(
            f"distinct independent auditor count {len(auditor_ids)} is below required {args.min_independent_audits}"
        )
    for output_id, output_auditors in sorted(auditors_by_output.items()):
        if args.min_independent_audits and len(output_auditors) < args.min_independent_audits:
            errors.append(
                f"blind output {output_id} has {len(output_auditors)} distinct auditors; "
                f"required {args.min_independent_audits}"
            )

    report = {
        "schema_version": "research-eval-check.v1",
        "status": "pass" if not errors else "fail",
        "root": str(root),
        "manifest_files": len(manifest_files),
        "manifest_artifacts_checked": manifest_artifacts,
        "trial_files": len(trial_files),
        "trial_artifacts_checked": trial_artifacts,
        "package_manifests": len(package_files),
        "arm_mapping_files": len(mapping_files),
        "queries": sorted(queries),
        "arms": sorted(arms),
        "independent_audit_json_files": valid_audits,
        "distinct_independent_auditors": len(auditor_ids),
        "independent_audit_set_hash": "sha256:" + _sha256_text(_canonical_json(sorted(audit_file_hashes))),
        "errors": errors,
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if not errors else 2


# ---------- Versioned earnings packs ----------

EARNINGS_SCHEMA = "research.earnings.v1"
EARNINGS_FILES = ("webex-brief.md", "one-pager-content.md", "one-pager-content.json", "source-ledger.tsv")
EARNINGS_COLUMNS = (
    "claim_id", "kind", "statement", "value", "unit", "period", "scope", "basis",
    "status", "material", "evidence_class", "source_ids", "locators", "validation",
    "formula", "denominator", "grain", "receipt", "depends_on",
)
EARNINGS_SCOPES = ("formatting", "wording", "interpretation", "financial-data", "source-refresh")
EARNINGS_CLASSES = ("reported_fact", "management_view", "external_view", "inference")


def _ep_require(condition: Any, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _ep_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _ep_fields(value: Any, required: set[str], label: str, optional: set[str] | None = None) -> None:
    _ep_require(isinstance(value, dict), f"{label}: expected object")
    _ep_require(required <= value.keys(), f"{label}: missing fields {sorted(required - value.keys())}")
    _ep_require(value.keys() <= required | (optional or set()), f"{label}: unknown fields {sorted(value.keys() - required - (optional or set()))}")


def _ep_list(value: Any, label: str) -> list:
    _ep_require(isinstance(value, list), f"{label}: expected list")
    return value


def _ep_ids(value: Any, label: str) -> list[str]:
    _ep_list(value, label)
    _ep_require(all(_ep_text(x) for x in value), f"{label}: IDs must be non-empty strings")
    _ep_require(len(value) == len(set(value)), f"{label}: duplicate IDs")
    return value


def _ep_json(text: str) -> Any:
    def pairs(items: list[tuple[str, Any]]) -> dict:
        result: dict = {}
        for key, value in items:
            _ep_require(key not in result, f"duplicate JSON key: {key}")
            result[key] = value
        return result

    def bad_constant(value: str) -> None:
        raise ValueError(f"non-finite JSON number: {value}")

    return json.loads(text, object_pairs_hook=pairs, parse_constant=bad_constant)


def _ep_child(root: Path, name: str) -> Path:
    _ep_require(_ep_text(name), "artifact path must be a non-empty string")
    relative = Path(name)
    _ep_require(not relative.is_absolute() and ".." not in relative.parts, f"artifact path must stay inside pack: {name}")
    path = root / relative
    current = root
    for part in relative.parts:
        current = current / part
        _ep_require(not current.is_symlink(), f"symlink artifact: {name}")
    _ep_require(path.resolve().is_relative_to(root.resolve()), f"artifact escapes pack: {name}")
    _ep_require(stat.S_ISREG(path.stat().st_mode), f"artifact must be a regular file: {name}")
    _ep_require(path.stat().st_size <= 4 * 1024 * 1024, f"artifact exceeds 4 MiB: {name}")
    return path


def _ep_date(value: Any, label: str) -> None:
    _ep_require(isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value), f"{label}: use YYYY-MM-DD")
    date.fromisoformat(value)


def _ep_time(value: Any, label: str) -> datetime:
    _ep_require(isinstance(value, str), f"{label}: expected timestamp")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    _ep_require(parsed.utcoffset() is not None, f"{label}: timezone offset required")
    return parsed


def _ep_decimal(value: Any) -> Decimal:
    _ep_require(isinstance(value, str) and len(value) <= 80, "numeric value must be a decimal string of at most 80 characters")
    number = Decimal(value)
    _ep_require(number.is_finite() and abs(number.adjusted()) <= 100, "numeric value must be finite and bounded")
    return number


def _ep_display(value: str, spec: dict) -> str:
    _ep_fields(spec, {"scale", "decimals", "prefix", "suffix"}, "display")
    _ep_require(spec["scale"] in ("1", "1000", "1000000", "1000000000"), "display.scale: unsupported scale")
    _ep_require(type(spec["decimals"]) is int and 0 <= spec["decimals"] <= 6, "display.decimals: use 0 through 6")
    _ep_require(all(isinstance(spec[k], str) for k in ("prefix", "suffix")), "display prefix/suffix must be strings")
    number = _ep_decimal(value) / Decimal(spec["scale"])
    rounded = number.quantize(Decimal(1).scaleb(-spec["decimals"]), rounding=ROUND_HALF_UP)
    return f"{spec['prefix']}{rounded:.{spec['decimals']}f}{spec['suffix']}"


def _ep_pending_review() -> dict:
    return {"status": "pending", "reviewer": "", "reviewed_at": "", "input_hash": ""}


def _ep_allocate(base: Path, as_of: str) -> tuple[Path, int]:
    _ep_require(not any(path.is_symlink() for path in (base, *base.parents)), "output directory ancestors cannot be symlinks")
    base.mkdir(parents=True, exist_ok=True)
    versions = [int(m.group(1)) for p in base.iterdir() if (m := re.fullmatch(re.escape(as_of) + r"-v([1-9]\d*)", p.name))]
    version = max(versions, default=0) + 1
    while True:
        destination = base / f"{as_of}-v{version}"
        try:
            destination.mkdir()
            return destination, version
        except FileExistsError:
            version += 1


def _ep_write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")


def _ep_write_ledger(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=EARNINGS_COLUMNS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def cmd_earnings_init(args: argparse.Namespace) -> int:
    destination: Path | None = None
    try:
        _ep_require(_ep_text(args.company) and _ep_text(args.ticker), "company and ticker must be non-empty")
        _ep_require(type(args.fiscal_year) is int and 1900 <= args.fiscal_year <= 9999, "fiscal year must be between 1900 and 9999")
        _ep_require(args.quarter in ("Q1", "Q2", "Q3", "Q4"), "quarter must be Q1 through Q4")
        _ep_date(args.as_of, "as-of")
        for key in ("period_end", "earnings_date"):
            if getattr(args, key):
                _ep_date(getattr(args, key), key)
        cutoff = args.source_cutoff or now_iso()
        _ep_time(cutoff, "source-cutoff")
        slug = re.sub(r"[^a-z0-9]+", "-", args.company.lower()).strip("-")
        _ep_require(bool(slug) and len(slug) <= 100, "company must produce a slug of 1 through 100 characters")
        base = Path(args.base_dir).expanduser().resolve() if args.base_dir else content_path("earnings").resolve()
        identity = {"company": args.company.strip(), "ticker": args.ticker.strip(), "fiscal_year": args.fiscal_year,
                    "quarter": args.quarter, "period_end": args.period_end or "", "earnings_date": args.earnings_date or ""}
        destination, version = _ep_allocate(base / slug / f"fy{args.fiscal_year}-{args.quarter.lower()}", args.as_of)
        manifest = {"schema_version": EARNINGS_SCHEMA, **identity, "as_of": args.as_of, "version": version,
                    "created_at": now_iso(), "source_cutoff": cutoff, "source_state": "release_only",
                    "latest_period_check": {"status": "pending", "checked_at": "", "note": ""},
                    "review": _ep_pending_review(), "revision": None}
        content = {"metadata": identity, "headline": {"title": f"{identity['company']} FY{args.fiscal_year} {args.quarter} Earnings Update", "takeaway": ""},
                   "financial_highlights": [], "financial_drivers": [],
                   "strategic_highlights": {k: [] for k in ("product", "gtm", "management_commentary", "competitive_reads", "strategic_watches")},
                   "implications_slide": {k: [] for k in ("stock_reaction", "consensus_target", "analyst_sentiment", "competitive_impact", "partnership_opportunity", "recommended_actions")},
                   "sources": [], "footnotes": [], "content_gaps": []}
        _ep_write_json(destination / "manifest.json", manifest)
        _ep_write_json(destination / "one-pager-content.json", content)
        _ep_write_ledger(destination / "source-ledger.tsv", [])
        (destination / "webex-brief.md").write_text(f"**{content['headline']['title']}**\n\n<!-- EARNINGS_DRAFT: Add a supported takeaway and proof bullets. -->\n", encoding="utf-8")
        (destination / "one-pager-content.md").write_text(f"# {content['headline']['title']}\n\n<!-- EARNINGS_DRAFT: Complete the evidence-backed content handoff. -->\n", encoding="utf-8")
        report = {"status": "scaffold", "path": str(destination), "version": version, "next": "Populate evidence and claims, then run earnings-validate."}
    except (OSError, ValueError) as exc:
        if destination is not None:
            shutil.rmtree(destination)
        report = {"status": "fail", "errors": [str(exc)]}
    return _ep_print(report, args.json)


def _ep_claims(root: Path, sources: dict, complete: bool) -> tuple[dict, list[dict]]:
    path = _ep_child(root, "source-ledger.tsv")
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        _ep_require(reader.fieldnames == list(EARNINGS_COLUMNS), "source-ledger.tsv: header must exactly match the v1 column contract")
        rows = list(reader)
    claims: dict = {}
    for row in rows:
        _ep_require(set(row) == set(EARNINGS_COLUMNS) and all(isinstance(v, str) for v in row.values()), "ledger row has missing or extra cells")
        cid = row["claim_id"]
        _ep_require(bool(re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,79}", cid)), f"invalid claim_id: {cid}")
        _ep_require(cid not in claims, f"duplicate claim_id: {cid}")
        _ep_require(row["kind"] in ("metric", "statement", "quote", "inference"), f"{cid}: invalid kind")
        _ep_require(_ep_text(row["statement"]), f"{cid}: statement required")
        _ep_require(row["status"] in ("reported", "guidance", "consensus", "derived", "estimated"), f"{cid}: invalid status")
        _ep_require(row["material"] in ("true", "false"), f"{cid}: material must be true or false")
        _ep_require(row["evidence_class"] in EARNINGS_CLASSES, f"{cid}: invalid evidence_class")
        _ep_require(row["validation"] in ("passed", "source_only", "gapped", "failed", "pending"), f"{cid}: invalid validation")
        if complete:
            _ep_require(row["material"] != "true" or row["validation"] in ("passed", "source_only"), f"{cid}: material claim has {row['validation']} validation")
        ids = _ep_ids(_ep_json(row["source_ids"]), f"{cid}.source_ids")
        _ep_require(bool(ids) and set(ids) <= sources.keys(), f"{cid}: missing or unknown source IDs")
        locators = _ep_json(row["locators"])
        _ep_require(isinstance(locators, dict) and set(locators) == set(ids) and all(_ep_text(x) for x in locators.values()), f"{cid}: exact locator required for every source")
        deps = _ep_ids(_ep_json(row["depends_on"]), f"{cid}.depends_on")
        if row["kind"] == "metric":
            _ep_decimal(row["value"])
            _ep_require(all(_ep_text(row[k]) for k in ("unit", "period", "scope", "basis", "denominator", "grain")), f"{cid}: metric basis fields required")
            _ep_require(all(row[k].strip().lower() not in ("unknown", "tbd", "todo", "n/a", "not_applicable", "none", "null") for k in ("unit", "period", "scope", "basis", "denominator", "grain")), f"{cid}: metric basis cannot be an unresolved placeholder")
        else:
            _ep_require(not row["value"] and not row["receipt"] and not row["formula"], f"{cid}: non-metric cannot carry a numeric value or calculation")
        if row["kind"] == "inference":
            _ep_require(row["evidence_class"] == "inference", f"{cid}: inference must be labeled")
        if row["status"] == "guidance":
            _ep_require(row["evidence_class"] == "management_view", f"{cid}: guidance must be management_view")
        if row["status"] == "consensus":
            _ep_require(row["evidence_class"] == "external_view", f"{cid}: consensus must be external_view")
        if row["status"] == "derived":
            _ep_require(row["kind"] == "metric", f"{cid}: derived status requires a metric")
        else:
            _ep_require(not row["formula"] and not row["receipt"], f"{cid}: only derived metrics may carry a formula or receipt")
        claims[cid] = {**row, "sources": ids, "dependencies": deps}
    visiting: set = set()
    visited: set = set()

    def visit(cid: str) -> None:
        _ep_require(cid in claims, f"unknown dependency: {cid}")
        _ep_require(cid not in visiting, f"claim dependency cycle at {cid}")
        if cid in visited:
            return
        visiting.add(cid)
        for dep in claims[cid]["dependencies"]:
            visit(dep)
        visiting.remove(cid)
        visited.add(cid)
    for cid in claims:
        visit(cid)
    if complete:
        for cid, claim in claims.items():
            if claim["validation"] in ("passed", "source_only"):
                _ep_require(all(claims[dep]["validation"] in ("passed", "source_only") for dep in claim["dependencies"]), f"{cid}: validated claim depends on an unvalidated claim")
    return claims, rows


def _ep_calculate(expression: str, values: dict[str, Decimal]) -> Decimal | bool:
    # Apply the pack's numeric bounds to literal constants as well as inputs.
    for node in ast.walk(ast.parse(expression, mode="eval")):
        if isinstance(node, ast.Constant) and not isinstance(node.value, bool) and isinstance(node.value, (int, float, str)):
            _ep_decimal(str(node.value))
    result = _safe_calculate(expression, values)
    if isinstance(result, Decimal):
        _ep_require(result.is_finite() and abs(result.adjusted()) <= 100, "calculation result must be finite and bounded")
    return result


def _ep_receipt(root: Path, claim: dict, sources: dict) -> str:
    cid = claim["claim_id"]
    _ep_require(claim["kind"] == "metric" and claim["validation"] == "passed", f"{cid}: derived metrics require passed validation")
    receipt_path = _ep_child(root, claim["receipt"])
    receipt = _ep_json(receipt_path.read_text(encoding="utf-8"))
    _ep_require(isinstance(receipt, dict), f"{cid}: calculation receipt must be an object")
    unsigned = {k: v for k, v in receipt.items() if k != "receipt_hash"}
    _ep_require(receipt.get("receipt_hash") == "sha256:" + _sha256_text(_canonical_json(unsigned)), f"{cid}: receipt hash mismatch")
    _ep_require(receipt.get("claim_id") == cid and receipt.get("status") == "passed", f"{cid}: receipt must match the claim and pass")
    for key in ("formula", "unit", "denominator", "grain"):
        _ep_require(receipt.get(key) == claim[key], f"{cid}: receipt {key} mismatch")
    _ep_require(receipt.get("formula_hash") == _sha256_text(claim["formula"]), f"{cid}: formula hash mismatch")
    inputs = _ep_list(receipt.get("inputs"), f"{cid}.inputs")
    _ep_require(0 < len(inputs) <= 50 and receipt.get("input_hash") == _sha256_text(_canonical_json(inputs)), f"{cid}: input hash mismatch or unsupported input count")
    _ep_require(0 < len(claim["formula"]) <= 1000, f"{cid}: formula must be 1 through 1000 characters")
    values: dict = {}
    for item in inputs:
        _ep_require(isinstance(item, dict) and _ep_text(item.get("name")), f"{cid}: invalid calculation input")
        _ep_require(item["name"].isidentifier() and item["name"] not in values and item["name"] != "result", f"{cid}: invalid or duplicate calculation input name")
        matches = [s for sid, s in sources.items() if sid in claim["sources"] and s["observation_id"] == item.get("source_observation_id") and s["content_hash"] == item.get("source_content_hash")]
        _ep_require(len(matches) == 1, f"{cid}: calculation input has no unique source observation and capture hash")
        values[item["name"]] = _ep_decimal(str(item.get("value")))
    result = _ep_calculate(claim["formula"], values)
    _ep_require(not isinstance(result, bool) and result.is_finite(), f"{cid}: formula must return a finite number")
    _ep_require(result == _ep_decimal(claim["value"]) == _ep_decimal(receipt.get("result_text")), f"{cid}: calculation result mismatch")
    checks = _ep_list(receipt.get("checks"), f"{cid}.checks")
    _ep_require(0 < len(checks) <= 50, f"{cid}: 1 through 50 calculation checks required")
    for check in checks:
        _ep_require(isinstance(check, dict) and check.get("passed") is True and _ep_text(check.get("expression")), f"{cid}: invalid or failed calculation check")
        _ep_require(len(check["expression"]) <= 1000, f"{cid}: calculation check exceeds 1000 characters")
        _ep_require(_ep_calculate(check["expression"], {**values, "result": result}) is True, f"{cid}: rerun calculation check failed")
    expected_output = {"result": receipt["result_text"], "unit": claim["unit"], "status": "passed"}
    _ep_require(receipt.get("output_hash") == _sha256_text(_canonical_json(expected_output)), f"{cid}: output hash mismatch")
    return claim["receipt"]


def _ep_content_items(content: dict) -> list[dict]:
    items = list(_ep_list(content["financial_drivers"], "financial_drivers"))
    for section, keys in (
        ("strategic_highlights", {"product", "gtm", "management_commentary", "competitive_reads", "strategic_watches"}),
        ("implications_slide", {"stock_reaction", "consensus_target", "analyst_sentiment", "competitive_impact", "partnership_opportunity", "recommended_actions"}),
    ):
        _ep_fields(content[section], keys, section)
        for key, value in content[section].items():
            items.extend(_ep_list(value, f"{section}.{key}"))
    return items


def _ep_review_hash(root: Path, manifest: dict, artifacts: set[str]) -> str:
    payload = {"manifest": {k: v for k, v in manifest.items() if k != "review"},
               "artifacts": {name: _file_sha256(_ep_child(root, name)) for name in sorted(artifacts)}}
    return "sha256:" + _sha256_text(_canonical_json(payload))


def _ep_validate(root: Path, scaffold: bool = False, require_review: bool = True) -> dict:
    report: dict = {"status": "fail", "path": str(root), "schema_version": EARNINGS_SCHEMA, "errors": [], "warnings": [], "review_input_hash": None}
    try:
        _ep_require(root.is_dir() and not root.is_symlink(), "pack must be a directory, not a symlink")
        root = root.resolve()
        manifest = _ep_json(_ep_child(root, "manifest.json").read_text(encoding="utf-8"))
        manifest_keys = {"schema_version", "company", "ticker", "fiscal_year", "quarter", "period_end", "earnings_date", "as_of", "version", "created_at", "source_cutoff", "source_state", "latest_period_check", "review", "revision"}
        _ep_fields(manifest, manifest_keys, "manifest")
        _ep_require(manifest["schema_version"] == EARNINGS_SCHEMA, "unsupported earnings schema; historical WorkWiki schemas require explicit conversion")
        _ep_require(_ep_text(manifest["company"]) and _ep_text(manifest["ticker"]), "company and ticker required")
        _ep_require(type(manifest["fiscal_year"]) is int and 1900 <= manifest["fiscal_year"] <= 9999, "invalid fiscal_year")
        _ep_require(manifest["quarter"] in ("Q1", "Q2", "Q3", "Q4"), "invalid quarter")
        _ep_require(type(manifest["version"]) is int and manifest["version"] > 0, "version must be a positive integer")
        _ep_date(manifest["as_of"], "as_of")
        _ep_require(root.name == f"{manifest['as_of']}-v{manifest['version']}", "directory name does not match manifest date/version")
        created = _ep_time(manifest["created_at"], "created_at")
        cutoff = _ep_time(manifest["source_cutoff"], "source_cutoff")
        _ep_require(created <= datetime.now().astimezone(), "created_at is in the future")
        _ep_require(cutoff <= created, "source_cutoff cannot follow pack creation")
        for key in ("period_end", "earnings_date"):
            if not scaffold or manifest[key]:
                _ep_date(manifest[key], key)
        if not scaffold:
            _ep_require(manifest["period_end"] <= manifest["earnings_date"] <= manifest["as_of"], "event dates must satisfy period_end <= earnings_date <= as_of")
            _ep_require(manifest["earnings_date"] <= cutoff.date().isoformat() <= manifest["as_of"], "source cutoff date must be between earnings_date and as_of")
        _ep_require(manifest["source_state"] in ("release_only", "call_included"), "invalid source_state")
        check = manifest["latest_period_check"]
        _ep_fields(check, {"status", "checked_at", "note"}, "latest_period_check")
        _ep_require(check["status"] in ("pending", "passed"), "invalid latest_period_check status")
        if not scaffold:
            _ep_require(check["status"] == "passed" and _ep_text(check["note"]), "latest event/correction check requires passed status and evidence note")
            _ep_require(_ep_time(check["checked_at"], "latest_period_check.checked_at") <= cutoff, "latest-period check must be within source cutoff")
        content = _ep_json(_ep_child(root, "one-pager-content.json").read_text(encoding="utf-8"))
        _ep_fields(content, {"metadata", "headline", "financial_highlights", "financial_drivers", "strategic_highlights", "implications_slide", "sources", "footnotes", "content_gaps"}, "one-pager-content")
        _ep_require(content["metadata"] == {k: manifest[k] for k in ("company", "ticker", "fiscal_year", "quarter", "period_end", "earnings_date")}, "content metadata does not match manifest")
        _ep_fields(content["headline"], {"title", "takeaway"}, "headline")
        _ep_require(_ep_text(content["headline"]["title"]), "headline title required")
        gaps = _ep_ids(content["content_gaps"], "content_gaps")
        if not scaffold:
            _ep_require(_ep_text(content["headline"]["takeaway"]), "headline takeaway required")
        sources: dict = {}
        artifacts = set(EARNINGS_FILES)
        source_keys = {"source_id", "citation_text", "url", "path", "role", "tier", "tier_rationale", "publication_date", "accessed_at", "recency_status", "upstream_source_ids", "capture_path", "content_hash", "observation_id", "document_type"}
        for source in _ep_list(content["sources"], "sources"):
            _ep_fields(source, source_keys, "source")
            sid = source["source_id"]
            _ep_require(_ep_text(sid) and sid not in sources, "source_id must be non-empty and unique")
            _ep_require(all(_ep_text(source[k]) for k in ("citation_text", "tier_rationale", "observation_id")), f"{sid}: citation, tier rationale, and observation ID required")
            _ep_require(_ep_text(source["url"]) or _ep_text(source["path"]), f"{sid}: source URL or original path required")
            _ep_require(source["tier"] in ("T1", "T2", "T3", "T4"), f"{sid}: invalid source tier")
            _ep_require(source["role"] in ("PRIMARY-DISCLOSURE", "DIRECT-EXPERT", "INDEPENDENT-ANALYSIS", "DERIVATIVE-SUMMARY", "AI-DISCOVERY"), f"{sid}: invalid source role")
            _ep_require(source["document_type"] in ("release", "filing", "presentation", "transcript", "expert", "market", "other"), f"{sid}: invalid document type")
            _ep_require(source["recency_status"] in ("current", "recent-context", "stale", "undated", "conflicted"), f"{sid}: invalid recency status")
            _ep_ids(source["upstream_source_ids"], f"{sid}.upstream_source_ids")
            _ep_date(source["publication_date"], f"{sid}.publication_date")
            accessed = _ep_time(source["accessed_at"], f"{sid}.accessed_at")
            _ep_require(source["publication_date"] <= accessed.date().isoformat() and accessed <= cutoff, f"{sid}: publication/access must be within cutoff")
            capture = _ep_child(root, source["capture_path"])
            _ep_require(source["capture_path"] not in (*EARNINGS_FILES, "manifest.json"), f"{sid}: capture must be separate from generated artifacts")
            _ep_require(source["content_hash"] == "sha256:" + _file_sha256(capture), f"{sid}: source capture hash mismatch")
            artifacts.add(source["capture_path"])
            sources[sid] = source
        _ep_require(len({s["observation_id"] for s in sources.values()}) == len(sources), "source observation IDs must be unique")
        if not scaffold and manifest["source_state"] == "call_included":
            _ep_require(any(s["document_type"] == "transcript" and s["recency_status"] == "current" for s in sources.values()), "call_included requires current transcript evidence")
        if manifest["source_state"] == "release_only":
            _ep_require(not any(s["document_type"] == "transcript" and s["recency_status"] == "current" for s in sources.values()), "current transcript evidence requires call_included source state")
        for sid, source in sources.items():
            _ep_require(set(source["upstream_source_ids"]) <= sources.keys() and sid not in source["upstream_source_ids"], f"{sid}: unknown or self upstream source")
        claims, rows = _ep_claims(root, sources, not scaffold)
        if not scaffold:
            _ep_require(bool(sources) and bool(claims), "completed packs require sources and claims")
        for cid, claim in claims.items():
            if not scaffold and claim["material"] == "true":
                _ep_require(all(sources[s]["role"] != "AI-DISCOVERY" and sources[s]["recency_status"] not in ("stale", "undated", "conflicted") for s in claim["sources"]), f"{cid}: material claim uses discovery-only, stale, undated, or conflicted evidence")
            if claim["status"] == "derived" and (not scaffold or claim["validation"] == "passed"):
                artifacts.add(_ep_receipt(root, claim, sources))
        footnotes: dict = {}
        for footnote in _ep_list(content["footnotes"], "footnotes"):
            _ep_fields(footnote, {"footnote_id", "text", "source_ids"}, "footnote")
            _ep_require(_ep_text(footnote["footnote_id"]) and footnote["footnote_id"] not in footnotes and _ep_text(footnote["text"]), "invalid or duplicate footnote")
            _ep_require(set(_ep_ids(footnote["source_ids"], "footnote.source_ids")) <= sources.keys(), "footnote references unknown source")
            footnotes[footnote["footnote_id"]] = footnote
        highlights = _ep_list(content["financial_highlights"], "financial_highlights")
        if not scaffold:
            _ep_require(1 <= len(highlights) <= 5, "completed packs require 1 through 5 highlights")
            _ep_require(len(highlights) >= 3 or bool(gaps), "fewer than three highlights requires an explicit content gap")
        used: set = set()
        for item in highlights:
            _ep_fields(item, {"claim_id", "label", "display_value", "display", "comparison", "insight", "unit", "period", "scope", "basis", "status", "source_ids", "footnote_ids"}, "highlight")
            cid = item["claim_id"]
            _ep_require(isinstance(cid, str) and cid in claims and cid not in used, "highlight claim ID must exist and be unique")
            used.add(cid)
            claim = claims[cid]
            _ep_require(claim["kind"] == "metric", f"{cid}: highlight requires a metric")
            _ep_require(all(_ep_text(item[k]) for k in ("label", "comparison", "insight")), f"{cid}: label, comparison, insight required")
            for key in ("unit", "period", "scope", "basis", "status"):
                _ep_require(item[key] == claim[key], f"{cid}: highlight {key} mismatch")
            _ep_require(set(_ep_ids(item["source_ids"], f"{cid}.source_ids")) == set(claim["sources"]), f"{cid}: highlight source mismatch")
            _ep_require(set(_ep_ids(item["footnote_ids"], f"{cid}.footnote_ids")) <= footnotes.keys(), f"{cid}: unknown footnote")
            _ep_require(item["display_value"] == _ep_display(claim["value"], item["display"]), f"{cid}: displayed value does not match exact ledger value and rounding")
            if not scaffold:
                _ep_require(claim["validation"] in ("passed", "source_only"), f"{cid}: displayed claim is not validated")
        for item in _ep_content_items(content):
            _ep_fields(item, {"text", "claim_ids", "evidence_class", "confidence", "source_ids"}, "analytical item", {"mechanism", "time_horizon", "monitor", "disconfirming_evidence", "speaker", "role", "context"})
            ids = _ep_ids(item["claim_ids"], "analytical item.claim_ids")
            _ep_require(ids and set(ids) <= claims.keys() and _ep_text(item["text"]), "analytical item requires text and known claim IDs")
            used.update(ids)
            _ep_require(item["evidence_class"] in EARNINGS_CLASSES and item["confidence"] in ("high", "medium", "low"), "invalid analytical evidence class or confidence")
            _ep_require(all(claims[c]["evidence_class"] == item["evidence_class"] for c in ids), "analytical evidence class mismatch")
            expected_sources = {s for c in ids for s in claims[c]["sources"]}
            _ep_require(set(_ep_ids(item["source_ids"], "analytical item.source_ids")) == expected_sources, "analytical source IDs do not match linked claims")
            if item["evidence_class"] == "inference":
                _ep_require(all(_ep_text(item.get(k)) for k in ("mechanism", "time_horizon", "monitor", "disconfirming_evidence")), "inference requires mechanism, horizon, monitor, and disconfirming evidence")
            if any(claims[c]["kind"] == "quote" for c in ids):
                _ep_require(all(_ep_text(item.get(k)) for k in ("speaker", "role", "context")), "quote requires speaker, role, and context")
            if not scaffold:
                _ep_require(all(claims[c]["validation"] in ("passed", "source_only") for c in ids), "analytical item uses an unvalidated claim")
        if not scaffold:
            for cid in used:
                _ep_require(all(sources[s]["role"] != "AI-DISCOVERY" and sources[s]["recency_status"] not in ("stale", "undated", "conflicted") for s in claims[cid]["sources"]), f"{cid}: published claim uses discovery-only or unavailable evidence")
        revision = manifest["revision"]
        if revision is not None:
            _ep_fields(revision, {"parent_path", "parent_hash", "scope", "change_note", "affected_claim_ids", "invalidated_claim_ids", "protected_hash"}, "revision")
            _ep_require(revision["scope"] in EARNINGS_SCOPES and _ep_text(revision["change_note"]), "invalid revision scope or change note")
            _ep_require(_ep_text(revision["parent_path"]) and isinstance(revision["parent_hash"], str) and re.fullmatch(r"sha256:[a-f0-9]{64}", revision["parent_hash"]), "revision requires a parent locator and SHA-256")
            _ep_ids(revision["affected_claim_ids"], "revision.affected_claim_ids")
            _ep_ids(revision["invalidated_claim_ids"], "revision.invalidated_claim_ids")
            if revision["scope"] in ("formatting", "wording"):
                _ep_require(revision["protected_hash"] == _ep_protected_hash(root, content), "formatting/wording revision changed protected evidence or claim meaning")
        for name in EARNINGS_FILES[:2]:
            text_value = _ep_child(root, name).read_text(encoding="utf-8")
            if not scaffold:
                _ep_require(bool(text_value.strip()) and "EARNINGS_DRAFT" not in text_value, f"{name}: unfinished draft")
        if not scaffold:
            brief = _ep_child(root, "webex-brief.md").read_text(encoding="utf-8")
            lines = brief.splitlines()
            _ep_require(lines and lines[0] == f"**{content['headline']['title']}**", "brief title must match structured title")
            _ep_require(any(line.startswith("   •\t") for line in lines), "brief requires proof bullets with three spaces, bullet, tab")
            _ep_require(not any((line.lstrip().startswith(("•", "- ", "* ")) and not line.startswith("   •\t")) for line in lines), "brief has an invalid bullet prefix")
            _ep_require(not re.search(r"\*\*[^\n]+\*\*\n\s*\n   •\t", brief), "brief separates a headline from its proof bullets")
        review_hash = _ep_review_hash(root, manifest, artifacts)
        report["review_input_hash"] = review_hash
        _ep_fields(manifest["review"], {"status", "reviewer", "reviewed_at", "input_hash"}, "review")
        _ep_require(manifest["review"]["status"] in ("pending", "passed"), "invalid review status")
        if not scaffold and require_review:
            review = manifest["review"]
            _ep_require(review["status"] == "passed" and _ep_text(review["reviewer"]), "content/source review is pending; record an actual review against review_input_hash")
            _ep_require(created <= _ep_time(review["reviewed_at"], "review.reviewed_at") <= datetime.now().astimezone(), "review timestamp must be between pack creation and now")
            _ep_require(review["input_hash"] == review_hash, "review input hash is stale; review the changed pack")
        if manifest["source_state"] == "release_only":
            report["warnings"].append("Release-only coverage: call and Q&A conclusions require a later source refresh.")
        report.update(status="scaffold" if scaffold else "pass", claims=len(claims), sources=len(sources))
    except (OSError, ValueError, TypeError, KeyError, DecimalException, ZeroDivisionError, SyntaxError, RecursionError, csv.Error) as exc:
        report["errors"].append(str(exc))
    return report


def _ep_protected_hash(root: Path, content: dict) -> str:
    # Display and prose may change; claim statements, basis and provenance may not.
    protected = json.loads(json.dumps(content))
    protected.pop("headline", None)
    for item in protected["financial_highlights"]:
        for key in ("display", "display_value", "label", "comparison", "insight"):
            item.pop(key, None)
    for item in _ep_content_items(protected):
        item.pop("text", None)
    manifest = _ep_json(_ep_child(root, "manifest.json").read_text(encoding="utf-8"))
    fixed_metadata = {k: manifest[k] for k in ("company", "ticker", "fiscal_year", "quarter", "period_end", "earnings_date", "source_state", "source_cutoff", "latest_period_check")}
    claims, _ = _ep_claims(root, {s["source_id"]: s for s in content["sources"]}, False)
    evidence = {s["capture_path"] for s in content["sources"]} | {c["receipt"] for c in claims.values() if c["receipt"]}
    return "sha256:" + _sha256_text(_canonical_json({"content": protected, "metadata": fixed_metadata,
        "ledger_hash": _file_sha256(_ep_child(root, "source-ledger.tsv")),
        "evidence_hashes": {name: _file_sha256(_ep_child(root, name)) for name in sorted(evidence)}}))


def _ep_print(report: dict, as_json: bool) -> int:
    if as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    elif report["status"] == "fail":
        for error in report.get("errors", []):
            print(f"ERROR: {error}", file=sys.stderr)
        if report.get("review_input_hash"):
            print(f"Review input hash: {report['review_input_hash']}", file=sys.stderr)
    else:
        print(f"{report['status'].upper()}: {report['path']}")
        if report.get("next"):
            print(f"Next: {report['next']}")
        for warning in report.get("warnings", []):
            print(f"WARNING: {warning}", file=sys.stderr)
    return 2 if report["status"] == "fail" else 0


def cmd_earnings_validate(args: argparse.Namespace) -> int:
    return _ep_print(_ep_validate(Path(args.path).expanduser(), args.scaffold), args.json)


def cmd_earnings_revise(args: argparse.Namespace) -> int:
    destination: Path | None = None
    try:
        source = Path(args.path).expanduser()
        _ep_require(not source.is_symlink(), "parent pack cannot be a symlink")
        source = source.resolve()
        original = _ep_validate(source)
        _ep_require(original["status"] == "pass", "source pack must pass complete validation: " + "; ".join(original["errors"]))
        _ep_require(args.scope in EARNINGS_SCOPES and _ep_text(args.change_note), "revision scope and change note required")
        manifest = _ep_json((source / "manifest.json").read_text(encoding="utf-8"))
        content = _ep_json((source / "one-pager-content.json").read_text(encoding="utf-8"))
        source_map = {s["source_id"]: s for s in content["sources"]}
        claims, rows = _ep_claims(source, source_map, True)
        affected = list(dict.fromkeys(args.claim_id or []))
        _ep_require(set(affected) <= claims.keys(), "revision references unknown claim ID")
        if args.scope in ("formatting", "wording"):
            _ep_require(not affected, "formatting/wording revisions cannot name affected claims")
        elif args.scope != "source-refresh":
            _ep_require(bool(affected), "interpretation and financial-data revisions require --claim-id")
        if args.scope == "interpretation":
            _ep_require(all(claims[c]["evidence_class"] == "inference" for c in affected), "interpretation revisions require inference claims")
        if args.scope == "financial-data":
            _ep_require(all(claims[c]["kind"] == "metric" for c in affected), "financial-data revisions require metric claims")
        invalidated = set(claims) if args.scope == "source-refresh" else set(affected)
        while True:
            expanded = invalidated | {c for c, row in claims.items() if set(row["dependencies"]) & invalidated}
            if expanded == invalidated:
                break
            invalidated = expanded
        as_of = args.as_of or manifest["as_of"]
        _ep_date(as_of, "as-of")
        _ep_require(as_of >= manifest["as_of"], "revision as-of cannot precede parent")
        # Snapshot all files before allocation; reject symlinks and special files.
        snapshot = {}
        for path in source.rglob("*"):
            _ep_require(not path.is_symlink(), f"source contains symlink: {path.name}")
            if not path.is_dir():
                relative = str(path.relative_to(source))
                snapshot[relative] = _ep_child(source, relative).read_bytes()
        _ep_require(_ep_validate(source)["review_input_hash"] == original["review_input_hash"], "parent changed while preparing revision")
        destination, version = _ep_allocate(source.parent, as_of)
        for name, data in snapshot.items():
            path = destination / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        manifest.update(as_of=as_of, version=version, created_at=now_iso(), review=_ep_pending_review())
        manifest["revision"] = {"parent_path": str(source), "parent_hash": original["review_input_hash"],
                                "scope": args.scope, "change_note": args.change_note.strip(),
                                "affected_claim_ids": affected, "invalidated_claim_ids": sorted(invalidated),
                                "protected_hash": _ep_protected_hash(source, content) if args.scope in ("formatting", "wording") else None}
        if args.scope == "source-refresh":
            manifest["latest_period_check"] = {"status": "pending", "checked_at": "", "note": ""}
        for row in rows:
            if row["claim_id"] in invalidated:
                row["validation"] = "pending"
        _ep_write_json(destination / "manifest.json", manifest)
        if invalidated:
            _ep_write_ledger(destination / "source-ledger.tsv", rows)
        report = {"status": "draft", "path": str(destination), "parent_path": str(source),
                  "invalidated_claim_ids": sorted(invalidated), "next": "Patch the scoped content, review the new pack, then run earnings-validate."}
    except (OSError, ValueError, TypeError, KeyError) as exc:
        if destination is not None:
            shutil.rmtree(destination)
        report = {"status": "fail", "errors": [str(exc)]}
    return _ep_print(report, args.json)


# ---------- main / argparse ----------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="research.py", description="Central research knowledge base.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("earnings-init", help="Create a non-overwriting earnings pack scaffold")
    sp.add_argument("--company", required=True)
    sp.add_argument("--ticker", required=True)
    sp.add_argument("--fiscal-year", type=int, required=True)
    sp.add_argument("--quarter", choices=("Q1", "Q2", "Q3", "Q4"), required=True)
    sp.add_argument("--as-of", required=True, help="YYYY-MM-DD output version date")
    sp.add_argument("--period-end")
    sp.add_argument("--earnings-date")
    sp.add_argument("--source-cutoff", help="ISO timestamp including timezone; defaults to now")
    sp.add_argument("--base-dir", help="Output root; defaults to <research content root>/earnings")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_earnings_init)

    sp = sub.add_parser("earnings-validate", help="Read-only earnings pack validation; never verifies source truth")
    sp.add_argument("path")
    sp.add_argument("--scaffold", action="store_true", help="Check draft structure only; success does not mean a complete pack")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_earnings_validate)

    sp = sub.add_parser("earnings-revise", help="Create a revision from an explicitly selected validated parent")
    sp.add_argument("path")
    sp.add_argument("--scope", choices=EARNINGS_SCOPES, required=True)
    sp.add_argument("--change-note", required=True)
    sp.add_argument("--claim-id", action="append", help="Changed metric/inference claim; repeat as needed")
    sp.add_argument("--as-of", help="New date, defaulting to the parent's date")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_earnings_revise)

    sp = sub.add_parser("init", help="Bootstrap research content and index roots")
    sp.add_argument("--refresh-seeds", action="store_true", help="Re-apply seed data (preserves manual overrides)")
    sp.set_defaults(func=cmd_init)

    sp = sub.add_parser("save", help="Persist a markdown entry file")
    sp.add_argument("--file", required=True, help="Path to entry markdown with frontmatter")
    sp.add_argument("--move-source", action="store_true", help="Delete source file after copy to canonical path")
    sp.add_argument("--skip-symlink", action="store_true", help="Do not create project copy/symlink (used by hook)")
    sp.add_argument("--skip-index", action="store_true", help="Do not rebuild any indexes (legacy alias of --no-index)")
    sp.add_argument("--no-index", action="store_true", help="Skip per-project index + PORTFOLIO.md regen on this save")
    sp.add_argument(
        "--with-project-index",
        action="store_true",
        help="Opt-in: also regenerate <project>/RossLabs-Research.md (writes into the project dir)",
    )
    sp.add_argument("--run-id", help="Research run identifier; generated when omitted")
    sp.add_argument("--actor-type", help="Actor class, such as human, host-agent, or script")
    sp.add_argument("--actor-id", help="Stable actor identifier; defaults to unknown")
    sp.add_argument("--host", help="Host runtime name; defaults to unknown")
    sp.add_argument("--session-id", help="Host session identifier; defaults to unknown")
    sp.add_argument("--tool-version", help="Plugin/runtime version; defaults to unknown")
    sp.set_defaults(func=cmd_save)

    sp = sub.add_parser("reindex-entry", help="Refresh an entry's search row without rewriting authorship or markdown")
    sp.add_argument("--file", required=True)
    sp.set_defaults(func=cmd_reindex_entry)

    sp = sub.add_parser("search", help="Full-text search (FTS5 + BM25)")
    sp.add_argument("query")
    sp.add_argument("--tag")
    sp.add_argument("--topic")
    sp.add_argument("--project")
    sp.add_argument("--status")
    sp.add_argument("--entries-only", action="store_true", help="Search only canonical saved entries, not linked external files")
    sp.add_argument("--workflow", choices=("general", "collection", "synthesis"), help="Limit to a saved entry workflow")
    mode = sp.add_mutually_exclusive_group()
    sp.add_argument("--context", help="Prior turn or project context for a semantic follow-up")
    sp.add_argument("--timeline", action="store_true", help="Order relevant results by note creation date")
    sp.add_argument("--repos-root", type=Path, help="Include local repository evidence under this directory")
    sp.add_argument("--runtime-file", type=Path, help="Explicit model receipt JSONL for --evidence")
    sp.add_argument("--history-file", type=Path, help="Explicit user prompt JSONL for --evidence")
    mode.add_argument("--evidence", action="store_true", help="Select local evidence sources by question")
    mode.add_argument("--semantic", action="store_true", help="Local hybrid retrieval with strict quoted phrases")
    mode.add_argument("--recall", action="store_true", help="Strip common question prefixes and require every remaining term")
    mode.add_argument("--any-term", action="store_true", help="Match any plain term or quoted phrase")
    mode.add_argument("--fts-query", action="store_true", help="Treat query as raw FTS5 syntax instead of safe plain text")
    sp.add_argument("-n", type=int, default=20)
    output = sp.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true")
    output.add_argument("--compact", action="store_true", help="One match type, slug and title per line")
    sp.set_defaults(func=cmd_search)

    sp = sub.add_parser("route", help="Validate a research-method route; never executes research")
    route_input = sp.add_mutually_exclusive_group(required=True)
    route_input.add_argument("--query", help="Raw request; returns tentative routing hints")
    route_input.add_argument("--request-file", help="JSON host classification and explicit user overrides")
    route_input.add_argument("--request", help="Inline JSON host classification and explicit user overrides")
    sp.add_argument("--verbose", action="store_true", help="Include static method, approach and calculation contract text")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_route)

    sp = sub.add_parser("depth", help="Classify a research request as light, standard, or deep")
    sp.add_argument("query", help="Research topic or question to classify")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_depth)

    sp = sub.add_parser("list", help="Recent entries")
    sp.add_argument("-n", type=int, default=20)
    sp.add_argument("--status")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_list)

    sp = sub.add_parser("link", help="Retroactive project symlink")
    sp.add_argument("slug")
    sp.add_argument("project_path", nargs="?", help="Defaults to cwd")
    sp.set_defaults(func=cmd_link)

    sp = sub.add_parser(
        "link-project",
        help="Register an existing project research directory (v0.3.1). "
        "Walks recursively, extracts title+summary, symlinks into the content-root projects dir.",
    )
    sp.add_argument("name", help="Short project name used for the symlink dir and registry key")
    sp.add_argument("path_arg", nargs="?", help="Path to the research directory to link")
    sp.add_argument("--path", help="Absolute path to the research directory to link")
    sp.add_argument("--no-index", action="store_true", help="Skip PORTFOLIO.md regen on this call")
    sp.set_defaults(func=cmd_link_project)

    sp = sub.add_parser("sync", help="Rebuild SQLite from canonical topic markdown")
    sp.add_argument("--prune-missing", action="store_true", help="Delete DB rows whose slug is not present under topics/")
    sp.add_argument("--no-index", action="store_true", help="Skip markdown index and symlink refresh after DB sync")
    sp.set_defaults(func=cmd_sync)

    sp = sub.add_parser("index", help="Rebuild markdown indexes + MOCs")
    sp.set_defaults(func=cmd_index)

    sp = sub.add_parser("archive", help="Move entry to archive, leave redirect stub")
    sp.add_argument("slug")
    sp.set_defaults(func=cmd_archive)

    sp = sub.add_parser("score", help="Inspect or set a domain's tier")
    sp.add_argument("domain", help="Domain or URL")
    sp.add_argument("--tier", choices=["T1", "T2", "T3", "T4"])
    sp.add_argument("--reason")
    sp.set_defaults(func=cmd_score)

    sp = sub.add_parser("verify", help="Run claim verification on an entry")
    sp.add_argument("slug")
    sp.add_argument("--atoms", help="Path to atoms JSON (default: <entry-dir>/<slug>.atoms.json)")
    sp.add_argument("--atom", help="Run a single atom by atom_id")
    sp.add_argument("--dry-run", action="store_true")
    sp.set_defaults(func=cmd_verify)

    sp = sub.add_parser("table-profile", help="Profile a CSV/TSV/JSON table for quantitative analysis")
    sp.add_argument("input", help="Path to .csv, .tsv, .json, or .jsonl")
    sp.add_argument("--sample", type=int, default=5, help="Number of sample rows to include")
    sp.add_argument("-o", "--output", help="Write profile JSON to this path")
    sp.set_defaults(func=cmd_table_profile)

    sp = sub.add_parser("db-profile", help="Profile a SQLite database schema and tables")
    sp.add_argument("db", help="Path to .sqlite, .sqlite3, or .db")
    sp.add_argument("--sample", type=int, default=5, help="Number of sample rows per table")
    sp.add_argument("-o", "--output", help="Write profile JSON to this path")
    sp.set_defaults(func=cmd_db_profile)

    sp = sub.add_parser("analyze-plan", help="Create a stdlib Python analysis plan and script")
    sp.add_argument("--input", action="append", required=True, help="Input file; repeat for multiple inputs")
    sp.add_argument("--question", required=True, help="Quantitative/database question to answer")
    sp.add_argument("--name", help="Run name suffix")
    sp.add_argument("--sample", type=int, default=5, help="Sample rows for profiles")
    sp.add_argument("--out-dir", help="Write analysis artifacts to this directory")
    sp.set_defaults(func=cmd_analyze_plan)

    sp = sub.add_parser("analyze-run", help="Run a generated quantitative analysis plan")
    sp.add_argument("--plan", required=True, help="Path to analysis-plan.yaml")
    sp.add_argument("--timeout", type=int, default=30, help="Execution timeout in seconds")
    sp.add_argument("--allow-modified-script", action="store_true", help="Run even if analysis.py differs from the plan hash")
    sp.set_defaults(func=cmd_analyze_run)

    sp = sub.add_parser("source-plan", help="Group independent captures and check explicitly offered evidence")
    sp.add_argument("--file", required=True, help="JSON requests with relative capture paths")
    sp.set_defaults(func=cmd_source_plan)

    sp = sub.add_parser("source-record", help="Append one source capture manifest to the audit ledger")
    sp.add_argument("--manifest", required=True, help="JSON capture manifest produced by a host browser or local extractor")
    sp.add_argument("--run-id", help="Research run identifier")
    sp.add_argument("--entry-slug", help="Entry that uses this capture")
    sp.add_argument("--actor-type")
    sp.add_argument("--actor-id")
    sp.add_argument("--host")
    sp.add_argument("--session-id")
    sp.add_argument("--tool-version")
    sp.set_defaults(func=cmd_source_record)

    sp = sub.add_parser("source-index", help="Rebuild the overall source ledger and central project indexes")
    sp.set_defaults(func=cmd_source_index)

    sp = sub.add_parser("legacy-source-import", help="Normalize past entry source lists with provenance explicitly unknown")
    sp.add_argument("--apply", action="store_true", help="Write normalized observations; default is a dry-run count")
    sp.set_defaults(func=cmd_legacy_source_import)

    sp = sub.add_parser("trust-record", help="Append dated, topic-scoped trust observations")
    sp.add_argument("--manifest", required=True)
    sp.add_argument("--run-id")
    sp.add_argument("--actor-type")
    sp.add_argument("--actor-id")
    sp.add_argument("--host")
    sp.add_argument("--session-id")
    sp.add_argument("--tool-version")
    sp.set_defaults(func=cmd_trust_record)

    sp = sub.add_parser("graph-export", help="Export the research dependency graph as Mermaid or JSON")
    sp.add_argument("--run-id", help="Restrict edges to one research run")
    sp.add_argument("--format", choices=["mermaid", "json"], default="mermaid")
    sp.add_argument("--output")
    sp.set_defaults(func=cmd_graph_export)

    sp = sub.add_parser("traversal-record", help="Apply run limits and append accepted/rejected deep-link frontier records")
    sp.add_argument("--manifest", required=True)
    sp.add_argument("--run-id")
    sp.add_argument("--actor-type")
    sp.add_argument("--actor-id")
    sp.add_argument("--host")
    sp.add_argument("--session-id")
    sp.add_argument("--tool-version")
    sp.set_defaults(func=cmd_traversal_record)

    sp = sub.add_parser("doctor", help="Audit event integrity, index parity, provenance, and malformed entries")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_doctor)

    sp = sub.add_parser("doctor-plan", help="Create a deterministic, read-only remediation plan from doctor findings")
    sp.add_argument("--sample-limit", type=int, default=10, help="Maximum sample targets per grouped action")
    sp.set_defaults(func=cmd_doctor_plan)

    sp = sub.add_parser("calculate", help="Execute a deterministic quantitative claim spec and append a receipt")
    sp.add_argument("--spec", required=True, help="JSON calculation specification")
    sp.add_argument("--actor-type")
    sp.add_argument("--actor-id")
    sp.add_argument("--host")
    sp.add_argument("--session-id")
    sp.add_argument("--tool-version")
    sp.set_defaults(func=cmd_calculate)

    sp = sub.add_parser("run-init", help="Validate a vendor-neutral research contract and emit task packets")
    sp.add_argument("--contract", required=True, help="JSON research run contract")
    sp.add_argument("--actor-type")
    sp.add_argument("--actor-id")
    sp.add_argument("--host")
    sp.add_argument("--session-id")
    sp.add_argument("--tool-version")
    sp.set_defaults(func=cmd_run_init)

    sp = sub.add_parser("run-validate", help="Validate a vendor-neutral research run contract")
    sp.add_argument("--contract", required=True)
    sp.set_defaults(func=cmd_run_validate)

    sp = sub.add_parser("run-merge", help="Validate and deterministically order worker research results")
    sp.add_argument("--contract", required=True)
    sp.add_argument("--result", action="append", required=True, help="Worker result JSON; repeat for each task")
    sp.add_argument("--reconciliation", help="Append-only reconciliation manifest bound to run_id and initialized contract hash")
    sp.add_argument("--output", help="Optional merged JSON output path")
    sp.add_argument("--actor-type")
    sp.add_argument("--actor-id")
    sp.add_argument("--host")
    sp.add_argument("--session-id")
    sp.add_argument("--tool-version")
    sp.set_defaults(func=cmd_run_merge)

    sp = sub.add_parser("run-stage", help="Append a timed orchestration stage start or finish event")
    sp.add_argument("--run-id", required=True)
    sp.add_argument("--span-id", required=True, help="Stable unique id shared by the start and finish events")
    sp.add_argument("--stage", required=True, help="Stage name such as plan, source, worker, merge, or audit")
    sp.add_argument("--action", choices=["start", "finish"], required=True)
    sp.add_argument("--worker-id")
    sp.add_argument("--task-id")
    sp.add_argument("--model")
    sp.add_argument("--receipt-path", help="Required worker-finish artifact; its SHA-256 binds the declared span to output evidence")
    sp.add_argument("--status", default="passed")
    sp.add_argument("--metadata", default="{}", help="JSON object with vendor-neutral stage context")
    sp.add_argument("--metrics", default="{}", help="JSON object with reported tokens, tools, cost, or other counters")
    sp.add_argument("--actor-type")
    sp.add_argument("--actor-id")
    sp.add_argument("--host")
    sp.add_argument("--session-id")
    sp.add_argument("--tool-version")
    sp.set_defaults(func=cmd_run_stage)

    sp = sub.add_parser("run-metrics", help="Calculate interval-union fan-out timing, explicit merge handoff, and reported counters")
    sp.add_argument("--run-id", required=True)
    sp.set_defaults(func=cmd_run_metrics)

    sp = sub.add_parser("relevance", help="Compare reviewed claim and source scope")
    sp.add_argument("--request", required=True, help="JSON with claim, source, reference, finding and stance")
    sp.set_defaults(func=cmd_relevance)

    sp = sub.add_parser("convergence", help="Evaluate grouping and evidence convergence across reviewed rounds")
    sp.add_argument("--file", required=True, help="Version 1 JSON plan with relative evidence paths")
    sp.add_argument("--out", help="New JSON receipt file (default stdout)")
    sp.set_defaults(func=cmd_convergence)

    sp = sub.add_parser("eval-check", help="Verify frozen external evaluation artifacts and independent audit records")
    sp.add_argument("--root", required=True, help="External evaluation root; no files are written")
    sp.add_argument("--require-query", action="append", help="Query id that must appear; repeat as needed")
    sp.add_argument("--min-independent-audits", type=int, default=0)
    sp.set_defaults(func=cmd_eval_check)

    sp = sub.add_parser("review", help="Surface stale entries")
    sp.add_argument("-n", type=int, default=20)
    sp.add_argument("--topic")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_review)

    sp = sub.add_parser("compress", help="Archive Raw, prepare for a host-agent rewrite")
    sp.add_argument("slug")
    sp.set_defaults(func=cmd_compress)

    sp = sub.add_parser("recategorize", help="Suggest top-level taxonomy splits (read-only by default)")
    sp.add_argument("--threshold", type=int, default=8, help="Min entries per top-level before suggesting a split")
    sp.add_argument("--apply", action="store_true", help="Apply slug renames from --plan")
    sp.add_argument("--plan", help="JSON file with {\"renames\": {old: new, ...}}")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_recategorize)

    sp = sub.add_parser("ingest", help="Bulk ingest markdown files; print drafts (or --save)")
    sp.add_argument("path", help="File or directory of .md files")
    sp.add_argument("--project", help="Auto-tag drafts with this project")
    sp.add_argument("--topics", help="Comma-separated topics for drafts")
    sp.add_argument("--inbox", action="store_true", help="Just copy files to the content-root inbox, no draft/save")
    sp.add_argument("--save", action="store_true", help="Persist each draft via the normal save flow")
    sp.add_argument("--json", action="store_true")
    for flag in ("run-id", "actor-type", "actor-id", "host", "session-id", "tool-version"):
        sp.add_argument("--" + flag)
    sp.set_defaults(func=cmd_ingest)

    sp = sub.add_parser(
        "extract",
        help="Extract PDF / Excel / PPTX / Python / directory via Omniparse (cached)",
        description=(
            "Routes all extraction through @tyroneross/omniparse. HTML URLs and "
            ".md/.txt/.json/.yaml files are rejected with a pointer to "
            "the host agent's WebFetch/Read tools. Results are cached at "
            "<index-root>/.extract-cache/ keyed by file SHA-256 + flag signature."
        ),
    )
    sp.add_argument("target", help="Local file path or directory (URLs are rejected — use WebFetch)")
    sp.add_argument("--no-cache", action="store_true", help="Skip content-hash cache (force re-extract)")
    sp.add_argument("-f", "--format", choices=["markdown", "text", "json"], help="Output format for Omniparse (default: markdown)")
    sp.add_argument("-o", "--output", help="Write to file instead of stdout")
    sp.add_argument("-r", "--recursive", action="store_true", help="Process directory contents (required for directories)")
    sp.add_argument("-q", "--quiet", action="store_true", help="Suppress progress messages")
    sp.add_argument("--sheet", help="Excel: specific sheet name")
    sp.add_argument("--no-notes", action="store_true", help="PPTX: exclude speaker notes")
    sp.set_defaults(func=cmd_extract)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
