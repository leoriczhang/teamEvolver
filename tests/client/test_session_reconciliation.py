import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from teamEvolver.client import capture, receipts, repair, transcripts
from teamEvolver.client.local import atomic_json, profile_key
from tests.support.client import write_jsonl


class Receiver:
    def __init__(self):
        self.batches = {}
        self.sent = []

    def accept(self, payload, *, archive):
        ident = payload["session_id"]
        values = [{"key": t.get("client_turn_id"), "signature": receipts.signature(t)} for t in payload["turns"]]
        self.batches[ident] = {"ingestion_id": ident, "external_id": ident,
                               "source": payload["runtime_context"]["client_source_id"],
                               "received": values, "archived": values if archive else []}
        return {"ingestion_id": ident}

    def request(self, method, path, *, body=None, query=None):
        if method == "GET":
            assert path.endswith("push-status")
            return 200, {}, {"coverage": list(self.batches.values())}
        self.sent.append(body)
        return 202, {}, self.accept(body, archive=False)


def test_receipted_suffix_repairs_idle_authorized_holes_and_previews_only_uncovered_history(tmp_path, monkeypatch):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "private"))
    base, cfg, source = profile_key("p"), {
        "url": "https://te.example", "tenant": "team", "user_id": "person", "runtimes": ["codex"],
        "features": {"capture": {"mode": "auto"}}, "transcript_roots": {"codex": str(tmp_path)},
    }, tmp_path / "rollout-session.jsonl"
    start = 1700000000
    atomic_json(base / "config.json", cfg)
    atomic_json(base / "capture-by-runtime.json", {"codex": {str(tmp_path): start + 11}})
    rows = [{"type": "session_meta", "payload": {"id": "session", "cwd": str(tmp_path)}}]
    for i in range(1, 13):
        for kind, data in [("task_started", {"turn_id": str(i)}), ("user_message", {"message": f"q{i}"}),
                           ("task_complete", {"turn_id": str(i), "last_agent_message": f"a{i}"})]:
            rows.append({"type": "event_msg", "timestamp": start + i, "payload": {"type": kind, **data}})
    write_jsonl(source, rows)
    os.utime(source, (start + 12, start + 12))
    native = transcripts.parse(source, "codex", "session")
    make = lambda subset: transcripts.envelope("codex", "session", "person", subset, legacy=True)
    receiver = Receiver()
    old = make(native[10:11])
    receiver.accept(old, archive=True)
    marker = capture._marker(cfg, "codex", "session", (str(tmp_path), start + 11))
    atomic_json(base / "capture-cursors" / f"{marker}.json", {"turn": "11", "external_id": old["session_id"]})
    assert repair.sweep("p", receiver, start + 1000)["recovered_turns"] == 1
    assert [t["prompt_text"] for t in receiver.sent[0]["turns"]] == ["q12"]
    assert len(receiver.sent) == 1
    assert repair.sweep("p", receiver, start + 2000) == {}
    args = SimpleNamespace(file=source, runtime="codex", id="session", preview_dir=tmp_path / "review",
                           include_history=False)
    audit = receipts.reconcile(receiver, "p", cfg, args)
    assert [s["state"] for s in audit["turns"]] == ["before_authorization"] * 10 + ["archived", "accepted"]
    assert not audit["previews"]
    # Existing split/manual archive contains one earlier turn: don't upload it twice.
    receiver.accept(make(native[4:5]), archive=True)
    args.include_history = True
    report = receipts.reconcile(receiver, "p", cfg, args)
    assert len(receiver.sent) == 1 and not report["uploaded"]
    assert [[t["prompt_text"] for t in json.loads(Path(path).read_text())["session"]["turns"]]
            for path in report["previews"]] == [[f"q{i}" for i in range(1, 5)], [f"q{i}" for i in range(6, 11)]]
    old_first = transcripts.envelope("codex", "session", "person", native[:3])
    assert old_first["session_id"] != transcripts.envelope("codex", "session", "person", native)["session_id"]
    assert old_first == transcripts.envelope("codex", "session", "person", native[:3])
    ledger = list((base / "session-receipts").glob("*/*.json"))
    assert len(ledger) == 3 and not any("prompt_text" in p.read_text() for p in ledger)
    preview = Path(report["previews"][0])
    doc = json.loads(preview.read_bytes())
    receipts.submit_preview(receiver, "p", cfg, doc, preview)
    assert receipts.submit_preview(receiver, "p", cfg, doc, preview)["already_received"]
    assert len(receiver.sent) == 2


def test_coverage_does_not_guess_ambiguous_legacy_turns_or_claim_acceptance_is_archive():
    results = [{"source": "source", "received": [{"key": None, "signature": "repeat"},
                                                 {"key": "a", "signature": "one"}], "archived": []}]
    assert list(receipts.coverage_states(results, "source", ["repeat", "repeat", "one"], ["x", "y", "a"])) == [
        "needs_review", "needs_review", "accepted"]
    with pytest.raises(ValueError, match="source differs"):
        list(receipts.coverage_states(results, "other", ["one"], ["a"]))
