"""Local query features. Never replace the user's wording with guessed terms."""
from collections import Counter
from difflib import get_close_matches
import math
import re


_NOISE = set("""the for are our from have with who how what that there into why this which
should want would could can does did they them was were also then you your and any
about other different just like all using use help find look through review check
give tell some please doing make more get work works need know best one
research recent agent agents across now options when possible where than compare much""".split())


def words(text):
    # Keep both the identifier and the pieces of CamelCase product names.
    tokens = re.findall(r"[^\W_]+", text or "")
    result = set()
    for token in tokens:
        pieces = re.split(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", token)
        for word in [token, *pieces]:
            word = word.casefold()
            if len(word) >= 3 and word not in _NOISE:
                result.add(re.sub(r"(?<![su])s$", "", word) if len(word) > 4 else word)
    return result


def facets(query):
    parts = re.split(r"[?!;\n]+|\.\s+|\band (?:also |then )?(?=how |what |when |where |why )",
                     query, flags=re.I)
    return [part.strip() for part in parts if words(part)]


def timeline_requested(query):
    return bool(re.search(r"\btimeline\b|\bover time\b|\bwhen (?:did|have|was|were)\b|"
                          r"\bchronolog\w*\b|\bhistory of\b", query, re.I))


def evidence_type(text):
    """Label wording in a source, never imply deployment from a note date."""
    for label, pattern in [
        ("proposal", r"\b(?:proposal|proposed|recommend|should|candidate design)\b"),
        ("mentions production", r"\b(?:production|deployed|shipped)\b"),
        ("evaluation", r"\b(?:pilot|evaluat\w*|benchmark\w*|audit|tested|experiment\w*)\b"),
    ]:
        if re.search(pattern, text, re.I):
            return label
    return "unclassified"


def _expand(part):
    terms = words(part)
    for pattern, synonyms in (
        (r"long[ -]?running|always[ -]?on|persistent", {"always", "durable", "persistent"}),
        (r"\bsearch|\bretriev", {"retrieval", "search"}),
        (r"compar|versus|\bvs\b", {"alternative", "comparison", "versus"}),
    ):
        if re.search(pattern, part, re.I):
            terms.update(synonyms)
    return terms


def rank(rows, scores, exact, limit, query, context="", timeline=False):
    """Fuse one embedding with clause-level lexical evidence in the eligible corpus."""
    docs = [(r, float(s), words(r[2])) for r, s in zip(rows, scores) if s >= 0]
    counts = Counter(t for _, _, title in docs for t in title)
    weights = {t: math.log1p(len(docs) / n) for t, n in counts.items()}
    groups = []
    for i, part in enumerate(facets(query)):
        terms = _expand(part)
        # Execution instructions can accompany, but should not dominate, a question.
        secondary = i and re.match(r"(?:use |also as you |run |search this|go ahead)", part, re.I)
        groups.append((terms, 0.25 if secondary else (0.65 if i else 1.0)))
    if context:
        groups.append((words(context), 0.65))
    # Approximate matches contribute only to ranking. Never turn them into constraints.
    for term in sorted(set().union(*(g for g, _ in groups)) - counts.keys())[:32]:
        if 5 <= len(term) <= 32:
            close = get_close_matches(term, counts, n=2, cutoff=0.81)
            if len(close) == 1:
                for group, _ in groups:
                    if term in group:
                        group.add(close[0])
    comparison = re.split(r"\bcompar\w* (?:it |them )?(?:to|with) ", query, maxsplit=1, flags=re.I)
    subject = _expand(comparison[0]) if len(comparison) > 1 else set()
    historic = words(query)
    if timeline and "research" in query.lower():
        historic.update(("research", "orchestration"))
    if "search" in historic:
        historic.add("retrieval")
    comparator = words(comparison[1]) if subject else set()
    records = []
    candidates = []
    for row, similarity, title in docs:
        key = (row[0], row[1])
        support = 0
        for terms, strength in groups:
            shared = terms & title
            weight = sum(weights[t] for t in sorted(shared))
            support = max(support, strength * weight)
        if timeline:
            heading = (row[2] or "").casefold()
            historical_terms = (title | set(re.findall(r"\w+", heading))) & historic
            # Reserve timeline space for directly named trials even when a
            # broad architectural question embeds closer to a design essay.
            if historical_terms and similarity >= 0.50 and re.search(
                    r"\b(?:pilot|benchmark|production|replay|experiment|field test)\b", heading):
                records.append((len(historical_terms), similarity, key))
            if len(historical_terms) >= 2:
                support = max(support, 5)
        if similarity < 0.65 and key not in exact and not (similarity >= 0.60 and support >= 4):
            continue
        bonus = min(support, 14) * 0.012 + (0.035 if key in exact else 0)
        # A shared, distinctive title phrase can identify companion notes beyond
        # the narrow cosine window. Single generic terms are insufficient.
        anchors = title & groups[0][0] if groups else set()
        if anchors & subject:
            bonus += 0.08
            if not title & comparator:
                bonus += 0.06
        if timeline:
            # Prefer records documenting a trial or operation over generic commentary.
            text = f"{row[2]} {row[3] or ''}"
            if re.search(r"\b(?:pilot|tested|production|deployed|audit|experiment)\b", text, re.I):
                bonus += 0.055
            bonus += 0.065 * min(len(historical_terms), 3)
            if not historical_terms or "pending synthesis" in text.lower():
                bonus -= 0.10
        candidates.append((similarity + bonus, similarity, key, anchors))
    if not candidates:
        return []
    candidates.sort(key=lambda item: -item[0])
    window = 0.14 if timeline else 0.019
    best, _, _, top_terms = candidates[0]
    def companion(terms):
        common = terms & top_terms
        return len(common) >= 2 and sum(weights[t] for t in sorted(common)) >= 7

    if timeline:
        primary = [(s, key) for score, s, key, _ in candidates if score >= best - window]
        records.sort(reverse=True)
        trials = [(s, key) for _, s, key in records if key != primary[0][1]]
        combined = primary[:1] + trials[:max(1, limit // 3)] + primary[1:]
        return list(dict.fromkeys(combined))[:limit]
    ranked = []
    for score, similarity, key, terms in candidates:
        if score < best - window and not (score >= best - 0.10 and companion(terms)):
            continue
        # Require a new query concept or an exact match for additional neighbors.
        if len(ranked) >= 2 and not (len(terms - top_terms) >= 2 or key in exact):
            continue
        ranked.append((similarity, key))
    return ranked[:limit]
