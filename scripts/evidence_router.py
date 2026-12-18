"""Select evidence by question. Inputs outside the library must be explicit."""
import re
from collections import Counter
from math import log1p

from scripts.search_intent import words


def plan(query):
    """Order by authority. Multiple routes may share one result budget."""
    q = " ".join(query.casefold().split())
    def asks(pattern):
        return bool(re.search(pattern, q))

    if asks(r"how (?:often|many times|many model receipts)|%|percent(?:age)?|usage (?:share|stats|counts?)|"
            r"tokens? (?:used|consumed)|actual (?:model|usage)|what model (?:ran|was used)"):
        if asks(r"model|tokens?|usage|used|work|calls?|requests?|sessions?|selected"):
            return ["runtime"]
    if asks(r"(?:did (?:i|we)|i|we) (?:say|ask|discuss|decide|mention|agree)\b|"
            r"previous (?:chat|conversation|prompt)|chat history|earlier discussion"):
        return ["history", "notes"]
    if asks(r"\b(?:nicknames?|aliases|reus\w*|port from|incorporate into)\b"):
        return ["repository", "notes"]
    if asks(r"local[ -]onl?y (?:repos?|repositories)|(?:which|what) repos?.*remote"):
        return ["git"]
    if asks(r"\b(?:latest news|current prices?|current weather|today.s news|web search|online sources)\b"):
        return ["external"]
    if asks(r"\b(?:git|commits?|branches|origin|head sha|pushed|checkout)\b|"
            r"what happened (?:to|with)|(?:latest|current|our) .{0,50}status|"
            r"changes? since|work being done|previous work|recent changes"):
        return ["git", "notes"]
    if asks(r"\b(?:repo[s]?|codebase|implementation|"
            r"implemented|where (?:is|did|does)|who owns|which files?|source code|"
            r"skills?|plugin[s]?|north star|code base)\b"):
        return ["repository", "notes"]
    if asks(r"\b(?:crash\w*|latency|running now|is running|runtime|logs?|telemetry|"
            r"current status|live status|status of)\b"):
        return ["runtime", "notes"]
    return ["notes"]


def gap_label(source, query):
    if source == "runtime" and re.search(r"selected|requested|chose", query, re.I):
        return "paired selected and observed model receipts"
    return {"runtime": "runtime records for this scope", "git": "matching Git history",
            "history": "matching user prompts", "repository": "project files",
            "external": "external verification"}[source]


def collect(args):
    from scripts import git_evidence, receipt_evidence, repo_evidence
    query = " ".join(filter(None, [args.context, args.query]))
    routes = plan(args.query)
    leads, gaps = [], []
    for source in routes:
        if source == "notes":
            continue
        paths = {"runtime": args.runtime_file, "history": args.history_file,
                 "repository": args.repos_root, "git": args.repos_root}
        path = paths.get(source)
        if path is None:
            gaps.append(source)
            continue
        try:
            if source in ("history", "runtime"):
                rows = receipt_evidence.discover(query, path, args.n, source)
            elif source == "git":
                rows = git_evidence.discover(query, path, args.n)
            else:
                rows = repo_evidence.discover(query, path, args.n, strict=True)
        except OSError:
            rows = []
        if not rows:
            gaps.append(source)
        for row in rows:
            row["source"] = source
            leads.append(row)
    if leads and routes[0] == "repository" and (repo_evidence._ALIAS.search(query) or repo_evidence._REUSE.search(query)):
        return ["repository"], leads, gaps
    if len(routes) > 1:
        leads = leads[:1]
    return routes, leads, gaps


def rank_notes(docs, scores, exact, query, limit, original):
    """Use distinct title and summary terms to corroborate semantic neighbors."""
    terms = words(query) - set("check latest also work think really today going thing still status assess".split())
    eligible = [(r, float(s), words(r[2]), words(r[3])) for r, s in zip(docs, scores) if s >= 0]
    counts = Counter(t for _, _, title, summary in eligible for t in (title | summary) & terms)
    idf = {t: log1p(len(eligible) / n) for t, n in counts.items()}
    candidates = []
    for row, sim, title, summary in eligible:
        key = tuple(row[:2])
        shared = (title | summary) & terms
        if key not in exact and sim < .62 and not (sim >= .52 and len(shared) >= 2):
            continue
        weight = sum(idf[t] * (1 if t in title else .55) for t in sorted(shared))
        score = sim + min(14, weight) * .014 + .055 * (key in exact)
        candidates.append((score, sim, key))
    candidates.sort(key=lambda item: -item[0])
    if not candidates:
        return original[:1]
    best = candidates[0][0]
    if best < .69 and not exact:
        return original[:1]
    choices = [(s, key) for score, s, key in candidates if score >= best - .045 or key in exact]
    if not exact and len(choices) == 1 and len(original) > 1 and original[0] != choices[0]:
        return original[:2]
    if len(choices) > 2 and limit <= 3 and not exact:
        # Preserve a complementary semantic evidence lead when lexical neighbors crowd it out.
        shared = [row for row in original if row in choices and row != choices[0]]
        choices = [choices[0], shared[-1] if shared else choices[1]]
    return choices[:limit]
