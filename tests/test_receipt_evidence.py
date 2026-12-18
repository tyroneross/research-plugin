import json

from scripts.receipt_evidence import discover


def records(tmp_path, *rows):
    path = tmp_path / "receipts.jsonl"
    path.write_text("bad json\n" + "".join(json.dumps(row) + "\n" for row in rows))
    return path


def test_only_user_locators_without_prompt_echo_or_private_content(tmp_path):
    q = "what did I ask about terminal rendering"
    path = records(tmp_path,
        dict(session_id="a", ts=123, text=q),
        dict(session_id="b", ts=456, text=q + "?"),
        dict(session_id="c", ts=789, text="terminal rendering update", role="assistant"),
        dict(session_id="d", ts=123, text="Plan terminal rendering refactor"),
        dict(project="project", timestamp=999, display="Audit terminal rendering secretABC"),
        dict(type="assistant", timestamp=888, project="xyz", display="terminal rendering"))
    rows = discover(q, path, 3, "history")
    assert {x["section"] for x in rows} == {"line 5", "line 6"}
    assert "secretABC" not in str(rows)
    assert len(discover(q, path, 1, "history")) == 1


def test_requested_vs_observed(tmp_path):
    path = records(tmp_path,
        dict(requested_model="Fable", observed_model="Fable", receipt_id="dup"),
        dict(requested_model="Fable", observed_model="Fable", receipt_id="dup"),
        dict(selected_model="Fable", provider_observed_model="other"),
        dict(requested_model="Fable", model="Fable"),
        dict(requested_model="Fable", observed_model="unknown"),
        dict(requested_model="other", observed_model="Fable"))
    q = "when i selected main model as fable, what % of use was fable"
    row, = discover(q, path, 3, "runtime")
    assert "1/2" in row["snippet"] and "50.0%" in row["title"]
    assert not discover(q + " last week", path, 3, "runtime")
    assert not discover(q, path, 3, "history")


def test_no_share_without_selection_or_observation(tmp_path):
    path = records(tmp_path,
        dict(schema="rosslabs.usage-receipt.v1", measurement="provider_reported", model="m1"),
        dict(schema="rosslabs.usage-receipt.v1", measurement="cli_session_summary", model="m2"),
        dict(requested_model="m2"))
    assert not discover("selected model m2", path, 1, "runtime")
    row, = discover("how many model receipts", path, 1, "runtime")
    assert row["snippet"].startswith("1 observed")
    link = tmp_path / "link"
    link.symlink_to(path)
    assert not discover("model receipts", link, 1, "runtime")
