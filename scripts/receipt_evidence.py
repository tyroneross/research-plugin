"""Opt-in locators for user prompts and counts from explicit model receipts."""
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path
import json
import re

_BYTE_LIMIT = 16 * 1024 * 1024
_ROW_LIMIT = 40000
_STOP = set("""the and with have what was when were how about where for did can
this that they from into who why which could would last earlier prior past
find before ask asked discussed say said mention mentioned look previously
our please show history conversation conversations chat remember tell first""".split())
_MODEL = re.compile(r"[a-z0-9][a-z0-9._:/-]{0,79}", re.I)


def _terms(text):
    return set(re.findall(r"\w{3,}", text.casefold())) - _STOP


def _rows(path):
    # Reject oversized inputs instead of silently computing partial totals.
    if path.is_symlink() or not path.is_file() or path.stat().st_size > _BYTE_LIMIT:
        return
    with path.open("rb") as stream:
        for number, line in enumerate(stream, 1):
            if number > _ROW_LIMIT or stream.tell() > _BYTE_LIMIT:
                raise ValueError("receipt input exceeds local limits")
            if len(line) > 65536:
                continue
            try:
                row = json.loads(line)
            except (ValueError, UnicodeError, RecursionError):
                continue
            if isinstance(row, dict):
                yield number, row


def _result(path, source, section, title):
    return dict(kind="repository", source=source, slug=f"{path.name}#{section}",
                path=str(path), section=section, evidence_type=source,
                snippet=title, title=title)


def _history(query, path, limit):
    terms = _terms(query)
    if not terms:
        return []
    norm = " ".join(query.casefold().split())
    matches = {}
    for number, row in _rows(path):
        if row.get("role", "user") != "user" or "type" in row:
            continue
        if "session_id" in row and "ts" in row:
            text = row.get("text")
        elif "timestamp" in row and "project" in row:
            text = row.get("display")
        else:
            continue
        if not isinstance(text, str) or len(text) > 4096 or text.startswith(("/", "<", "[")):
            continue
        key = " ".join(text.casefold().split())
        words = _terms(key)
        common = terms & words
        if len(common) < min(2, len(terms)) or len(common) < len(terms) / 3:
            continue
        if norm in key or SequenceMatcher(None, norm, key).ratio() >= .90:
            continue
        score = len(common) / (len(words) + len(terms)) ** .5
        # Keep bodies, paths, session IDs and pasted data out of model context.
        matches[key] = (score, number, len(common))
    best = sorted(matches.values(), reverse=True)[:limit]
    return [_result(path, "history", f"line {line}",
                    f"Prior user prompt matching {n} of {len(terms)} terms")
            for _, line, n in best]


def _model(value):
    if not isinstance(value, str) or not _MODEL.fullmatch(value):
        return ""
    return "" if value.lower() in {"unknown", "auto", "none", "null"} else value.lower()


def _runtime(query, path):
    q = query.casefold()
    if not re.search(r"\b(model[s]?|fable|gpt|opus|sonnet|claude|provider)\b", q):
        return []
    if re.search(r"\b(tokens?|cost|latency|today|yesterday|last|since|between|recent|week|month)\b", q):
        return []
    pairs, seen = Counter(), set()
    for _, row in _rows(path):
        observed = _model(row.get("provider_observed_model") or row.get("observed_model"))
        if row.get("schema") == "rosslabs.usage-receipt.v1" and row.get("measurement") == "provider_reported":
            observed = observed or _model(row.get("model"))
        if not observed:
            continue
        receipt = row.get("receipt_id")
        if isinstance(receipt, str) and receipt:
            if receipt in seen:
                continue
            seen.add(receipt)
        pairs[_model(row.get("requested_model") or row.get("selected_model")), observed] += 1
    if not pairs:
        return []
    if re.search(r"\b(selected|requested|chose|chosen|share|percent|percentage)\b|%", q):
        # Require an unambiguous named model and paired observations. Do not
        # treat unobserved selections as successes, failures or fallback calls.
        requested = {r for r, _ in pairs if r and re.search(r"(?<![\w.-])" + re.escape(r) + r"(?![\w.-])", q)}
        if len(requested) != 1:
            return []
        name = requested.pop()
        total = sum(n for (r, _), n in pairs.items() if r == name)
        same = pairs[name, name]
        title = f"{same}/{total} observed receipts matched the requested model ID ({same/total:.1%})"
    else:
        counts = Counter()
        for (_, model), n in pairs.items():
            counts[model] += n
        named = [name for name in counts if re.search(r"(?<![\w.-])" + re.escape(name) + r"(?![\w.-])", q)]
        if named:
            title = ", ".join(f"{name}: {counts[name]}" for name in named[:4]) + " observed receipts"
        elif re.search(r"\b(fable|gpt|opus|sonnet|claude)\b", q):
            return []
        else:
            title = f"{sum(counts.values())} observed model receipts, {len(counts)} distinct model IDs"
    return [_result(path, "runtime", "file totals", title)]


def discover(query: str, path: Path, limit: int, source: str) -> list[dict]:
    """A missing or unsupported source yields no evidence. Never auto-read history."""
    if limit <= 0 or not query.strip() or source not in {"history", "runtime"}:
        return []
    path = path.expanduser()
    try:
        return _history(query, path, limit) if source == "history" else _runtime(query, path)
    except (OSError, ValueError):
        return []
