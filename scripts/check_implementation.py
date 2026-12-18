"""Score blinded prototype configurations without executing model-generated code."""
import argparse
import json
from pathlib import Path

# Fixed by the example product requirements in docs/evaluations/implementation.
EXPECTED = {
    "ux": dict(arrow="focus", edge="wrap", activate="both", entry="selected", vertical="scroll"),
    "image": dict(switch="width", boundary600="wide", retina="double", fallback="img", alt="img"),
    "signing": dict(payload="raw", pending="hide", false="hide", error="hide", true="badge"),
}


def unique_fields(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("duplicate configuration key")
    return dict(pairs)


def check(task, answer):
    expected = EXPECTED[task]
    try:
        config = json.loads(answer.strip().splitlines()[-1], object_pairs_hook=unique_fields)
        if not isinstance(config, dict) or config.keys() != expected.keys():
            raise ValueError("expected exactly the requested fields")
    except (ValueError, IndexError, RecursionError):
        return {"usable": False, "passed": 0, "changes": None}
    changes = {key: value for key, value in expected.items() if config[key] != value}
    return {"usable": True, "passed": len(expected) - len(changes), "changes": changes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=EXPECTED)
    parser.add_argument("answers", nargs="+", type=Path)
    args = parser.parse_args()
    failed = False
    for path in args.answers:
        receipt = check(args.task, path.read_text(encoding="utf-8"))
        print(json.dumps({"answer": str(path), **receipt}))
        failed |= receipt["passed"] != len(EXPECTED[args.task])
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
