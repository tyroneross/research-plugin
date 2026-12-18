import hashlib
import json
import subprocess
import sys

import pytest

import research as r


def plan_for(tmp_path, families=("x", "y", "x", "y")):
    sources, rounds = {}, []
    for i, family in enumerate(families):
        sid = str(i)
        url = f"https://example.org/{i}"
        path = tmp_path / f"{i}.md"
        path.write_text(r.dump_frontmatter(
            {"workflow": "collection", "sources": [{"url": url, "locator": "Notes"}]},
            f"## Notes\nSummary only\n## Raw\nEvidence {i}"))
        sources[sid] = dict(identity=url, path=path.name, locator="Notes", family=family,
                            basis="reviewed publisher", target="A" if i < 2 else "B",
                            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                            links={"c": dict(stance="support", quote=f"Evidence {i}")})
        rounds.append(dict(query="test", inspected=[sid], concepts=[], access_gap=False))
    return dict(version=1, objective="Choose a check", target="action", claims={"c": "claim"},
                sources=sources, rounds=rounds, window=2, round_budget=5, min_families=2,
                baseline="flat", partitions={"flat": list(sources)})


def test_entropy_and_nested_partition(tmp_path):
    p = plan_for(tmp_path)
    p["partitions"]["nested"] = dict(dimension="task", groups={
        "first": ["0", "1"], "second": dict(dimension="date", groups={"a": ["2"], "b": ["3"]})})
    r1 = r._evaluate_convergence(p, tmp_path)["partitions"]
    assert r1["flat"]["balance"] is None
    assert r1["flat"]["gain_ratio"] is None
    assert r1["flat"]["residual_bits"] == 1
    m = r1["nested"]
    assert m["partition_bits"] == 1.5
    assert m["distance_from_baseline_bits"] == 1.5
    assert m["singleton_share"] == 0.5
    assert m["gain_bits"] == 1 and m["residual_bits"] == 0
    assert m["gain_ratio"] == pytest.approx(2 / 3)
    assert m["effective_groups"] == pytest.approx(2 ** 1.5)
    assert m["splits"][0]["advice"] == "merge_for_this_target"
    assert m["family_holdout"] == dict(correct=2, wrong=0, abstained=2, unscored=0)


@pytest.mark.parametrize("members", [["0", "1"], ["0", "1", "0"], [], ["0", "unknown"]])
def test_invalid_partition(tmp_path, members):
    p = plan_for(tmp_path)
    p["partitions"]["flat"] = members
    with pytest.raises(ValueError):
        r._evaluate_convergence(p, tmp_path)


def test_saturation_requires_new_inspections_and_independent_support(tmp_path):
    p = plan_for(tmp_path)
    result = r._evaluate_convergence(p, tmp_path)
    assert result["decision"] == "saturated_in_scope"
    assert result["claims"]["c"]["families"]["support"] == ["x", "y"]
    assert [step["quiet_rounds"] for step in result["rounds"]] == [0, 0, 1, 2]
    p["rounds"].append(dict(query="repeat", inspected=["0"], concepts=[], access_gap=False))
    assert r._evaluate_convergence(p, tmp_path)["decision"] == "budget_exhausted"
    p["rounds"][-1].update(inspected=[], access_gap=True)
    assert r._evaluate_convergence(p, tmp_path)["decision"] == "access_incomplete"


def test_new_information_and_dissent_reset_the_window(tmp_path):
    p = plan_for(tmp_path)
    p["rounds"][-1]["concepts"] = ["counterexample"]
    assert r._evaluate_convergence(p, tmp_path)["decision"] == "continue"
    p["sources"]["3"]["links"]["c"]["stance"] = "oppose"
    result = r._evaluate_convergence(p, tmp_path)
    assert result["claims"]["c"]["status"] == "contested"
    assert result["unresolved"] == ["c"]
    assert result["rounds"][-1]["quiet_rounds"] == 0


def test_derivatives_unknown_and_mentions_never_multiply_support(tmp_path):
    p = plan_for(tmp_path, ["x", "x", None, "y"])
    p["sources"]["3"]["links"]["c"]["stance"] = "mention"
    p["claims"]["gap"] = "Does it transfer?"
    result = r._evaluate_convergence(p, tmp_path)
    assert result["decision"] == "continue"
    assert result["claims"]["c"]["status"] == "limited_support"
    assert result["claims"]["gap"]["status"] == "unsubstantiated_in_scope"
    assert result["partitions"]["flat"]["family_holdout"]["unscored"] == 1


@pytest.mark.parametrize("error", ["quote", "hash", "locator", "synthesis", "duplicate", "path", "budget"])
def test_evidence_validation(tmp_path, error):
    p = plan_for(tmp_path)
    s = p["sources"]["1"]
    if error == "quote":
        s["links"]["c"]["quote"] = "Summary only"
    elif error == "hash":
        s["sha256"] = "bad"
    elif error == "locator":
        s["locator"] = "Other"
    elif error == "synthesis":
        note = tmp_path / s["path"]
        note.write_text(note.read_text().replace("collection", "synthesis"))
        s["sha256"] = hashlib.sha256(note.read_bytes()).hexdigest()
    elif error == "duplicate":
        s["identity"] = p["sources"]["0"]["identity"]
    elif error == "path":
        s["path"] = "../outside.md"
    else:
        p["round_budget"] = 2
    with pytest.raises(ValueError):
        r._evaluate_convergence(p, tmp_path)


def test_cli_writes_reproducible_receipt_without_clobber(tmp_path):
    p = plan_for(tmp_path)
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps(p))
    out = tmp_path / "receipt.json"
    cmd = [sys.executable, r.__file__, "convergence", "--file", str(plan)]
    expected = subprocess.check_output(cmd)
    subprocess.run(cmd + ["--out", str(out)], check=True)
    assert out.read_bytes() == expected
    assert subprocess.run(cmd + ["--out", str(out)], capture_output=True).returncode == 2
    assert out.read_bytes() == expected


def test_excluded_material_does_not_establish_saturation(tmp_path):
    p = plan_for(tmp_path)
    p["sources"]["3"].update(links={}, exclusion="wrong population")
    assert r._evaluate_convergence(p, tmp_path)["decision"] == "continue"


def test_balanced_but_irrelevant_and_relabelled_partitions(tmp_path):
    p = plan_for(tmp_path)
    p["partitions"].update(by_family=dict(dimension="family", groups={"x": ["0", "2"], "y": ["1", "3"]}),
                           renamed=dict(dimension="other", groups={"a": ["3", "1"], "b": ["2", "0"]}))
    p["baseline"] = "by_family"
    m = r._evaluate_convergence(p, tmp_path)["partitions"]["renamed"]
    assert m["distance_from_baseline_bits"] == 0
    assert m["partition_bits"] == m["balance"] == 1
    assert m["gain_bits"] == 0
    assert m["family_holdout"]["abstained"] == 4
