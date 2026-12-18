"""Draw a private stratified retrieval test from JSON cases, excluding prior draws."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import random
import secrets


def draw(bank, counts, seed, previous=()):
    """Each target or normalized question belongs to only one test split."""
    def key(row):
        return " ".join(row["query"].casefold().split())

    used = {key(row) for row in previous}
    targets = {slug for row in previous for slug in row["targets"]}
    rng = random.Random(seed)
    pool = list(bank)
    rng.shuffle(pool)
    sample = []
    for kind, count in counts.items():
        if not isinstance(count, int) or count < 1:
            raise ValueError("Expected positive integer counts")
        for row in pool:
            if row["kind"] != kind or key(row) in used or targets.intersection(row["targets"]):
                continue
            sample.append(row)
            targets.update(row["targets"])
            used.add(key(row))
            count -= 1
            if not count:
                break
        if count:
            raise ValueError(f"Insufficient unused {kind} cases, short by {count}")
    rng.shuffle(sample)
    return sample


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("bank", type=Path)
    ap.add_argument("output", type=Path)
    ap.add_argument("--counts", required=True, type=json.loads, help='e.g. {"request":10,"negative":5}')
    ap.add_argument("--exclude", type=Path, action="append", default=[])
    ap.add_argument("--seed", type=int)
    args = ap.parse_args()
    seed = args.seed if args.seed is not None else secrets.randbits(64)
    raw = args.bank.read_bytes()
    previous = [row for file in args.exclude for row in json.loads(file.read_text())]
    cases = draw(json.loads(raw), args.counts, seed, previous)
    with os.fdopen(os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
        json.dump(cases, out, indent=2)
    print(json.dumps(dict(seed=seed, size=len(cases), bank_sha256=hashlib.sha256(raw).hexdigest())))


if __name__ == "__main__":
    main()
