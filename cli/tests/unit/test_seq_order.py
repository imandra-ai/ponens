"""Time order from `seq`, identity from `id` (Trace Spec §8.1).

An action's `id` is what artifacts point at; its `seq`, when the trace carries one, is its place in time. Every
"before", "after", "next", "latest" and "later" reads `seq`, and falls back to `id` for a trace without it, so a
trace written before `seq` existed is judged exactly as it was. A trace with `seq` on some actions only, or two
actions sharing one, has no single time order and is refused, never ordered by a guess.

Each temporal case below is written so that `seq` order and `id` order give OPPOSITE verdicts: the trace with
`seq` must follow `seq`, and the same trace with `seq` removed must give the `id`-order verdict it always gave.
"""

import copy
import json

import pytest

from ponens import lineage, rules
from ponens.goals import resolve_item, stale_evidence
from ponens.policy_compiler import generate_iml_file
from ponens.trace import (
    evaluate_policy, evaluate_policy_full, soundness_errors, undetermined_actions, validate_trace,
)


def act(aid, atype, seq=None, **kw):
    a = {"id": aid, "type": atype, "category": "activity", "rationale": "r", "result_summary": "",
         "evidence": [], "inputs": [], "outputs": []}
    if seq is not None:
        a["seq"] = seq
    a.update(kw)
    return a


def trace(actions, artifacts=None):
    return {"trace_id": "t", "actions": actions, "artifacts": artifacts or [],
            "trigger": {"type": "TaskReceived"}, "outcome": {"type": "ProcessCompleted"}}


def without_seq(t):
    t = copy.deepcopy(t)
    for a in t["actions"]:
        a.pop("seq", None)
    return t


def verdict(formula, t):
    return evaluate_policy({"name": "p", "formula": formula, "severity": "error"}, t)[0]


# (operator, formula, actions in id order with their seq, verdict by seq, verdict by id - today's)
CASES = [
    ("F under G: the Grounds case - a test asked before an edit, reported after it, does not test the edit",
     "G(EditFile → F(RunTests))",
     [act(1, "EditFile", 2), act(2, "RunTests", 1, result_summary="completed")],
     "failed", "passed"),
    ("F under G: the Grounds case - an unreported edit placed after its file's last edit is covered by a later run",
     "G(EditFile → F(RunTests))",
     [act(1, "EditFile", 1, request={"path": "a.ts"}), act(2, "RunTests", 3, result_summary="completed"),
      act(3, "EditFile", 2, request={"path": "a.ts"})],
     "passed", "failed"),
    ("G under G",
     "G(GitCommit → G(¬EditFile))",
     [act(1, "GitCommit", 2), act(2, "EditFile", 1)],
     "passed", "failed"),
    ("X",
     "G(EditFile → X(RunTests))",
     [act(1, "EditFile", 1), act(2, "ReadFile", 3), act(3, "RunTests", 2)],
     "passed", "failed"),
    ("U",
     "(¬GitCommit) U RunTests",
     [act(1, "GitCommit", 2), act(2, "RunTests", 1)],
     "passed", "failed"),
    ("P",
     "G(GitCommit → P(RunTests ∧ completed))",
     [act(1, "GitCommit", 2), act(2, "RunTests", 1, result_summary="completed")],
     "passed", "failed"),
    ("H",
     "G(GitCommit → H(¬failed))",
     [act(1, "GitCommit", 2), act(2, "RunTests", 1, result_summary="failed")],
     "failed", "passed"),
    ("S",
     "G(EditFile → action S ReadFile)",
     [act(1, "EditFile", 2), act(2, "ReadFile", 1)],
     "passed", "failed"),
    ("S_last",
     "G(GitCommit → (RunTests ∧ completed) S_last EditFile)",
     [act(1, "EditFile", 1), act(2, "RunTests", 3, result_summary="completed"), act(3, "EditFile", 2),
      act(4, "GitCommit", 4)],
     "passed", "failed"),
    ("P_target",
     "G(EditFile → P_target(ReadFile))",
     [act(1, "EditFile", 2, request={"path": "a.ts"}), act(2, "ReadFile", 1, request={"path": "a.ts"})],
     "passed", "failed"),
    ("P_chain",
     "G(EditFile → P_chain(Formalize))",
     [act(1, "EditFile", 2, inputs=["m"]), act(2, "Formalize", 1, outputs=["m"])],
     "passed", "failed"),
]


@pytest.mark.parametrize("name,formula,actions,by_seq,by_id", CASES, ids=[c[0] for c in CASES])
def test_the_verdict_follows_seq(name, formula, actions, by_seq, by_id):
    t = trace(copy.deepcopy(actions), artifacts=[{"artifact_id": "m", "artifact_type": "IMLModel",
                                                  "producer_action_id": 2}])
    assert by_seq != by_id, "a case must tell the two orders apart"
    assert validate_trace(t)[0] == []
    assert verdict(formula, t) == by_seq


@pytest.mark.parametrize("name,formula,actions,by_seq,by_id", CASES, ids=[c[0] for c in CASES])
def test_without_seq_the_verdict_is_todays(name, formula, actions, by_seq, by_id):
    t = without_seq(trace(copy.deepcopy(actions), artifacts=[{"artifact_id": "m", "artifact_type": "IMLModel",
                                                              "producer_action_id": 2}]))
    assert verdict(formula, t) == by_id


def test_seq_need_not_start_at_one_or_be_contiguous():
    t = trace([act(1, "EditFile", 100), act(2, "RunTests", -5, result_summary="completed")])
    assert validate_trace(t)[0] == []
    assert verdict("G(EditFile → F(RunTests))", t) == "failed"


def test_witnesses_are_reported_in_time_order_and_named_by_id():
    t = trace([act(1, "EditFile", 3), act(2, "EditFile", 1), act(3, "RunTests", 2, result_summary="completed")])
    status, _note, ev, vi, *_ = evaluate_policy_full(
        {"name": "p", "formula": "G(EditFile → F(RunTests))", "severity": "error"}, t)
    assert status == "failed"
    assert ev == [2] and vi == [1]          # the edit at seq 1 was tested; the one at seq 3 was not
    assert undetermined_actions({"name": "p", "formula": "G(EditFile → F(RunTests))"}, t) == []


# ---- refused: seq on some actions only, a repeated seq, a seq that is not an integer ----

REFUSED = [
    ("mixed", [act(1, "EditFile", 1), act(2, "RunTests")], "carry no 'seq'"),
    ("duplicate", [act(1, "EditFile", 4), act(2, "RunTests", 4)], "duplicate 'seq' 4 on actions 1, 2"),
    ("not an integer", [act(1, "EditFile", "1"), act(2, "RunTests", 2)], "'seq' must be an integer"),
    ("a boolean is not an integer", [act(1, "EditFile", True), act(2, "RunTests", 2)], "'seq' must be an integer"),
]


@pytest.mark.parametrize("name,actions,says", REFUSED, ids=[r[0] for r in REFUSED])
def test_a_trace_with_no_one_time_order_is_invalid(name, actions, says):
    errors, _ = validate_trace(trace(actions))
    assert any(says in e for e in errors), errors
    assert all(rules.rule_for(e) and rules.rule_for(e)["id"] == "time-order" for e in errors if "'seq'" in e)


@pytest.mark.parametrize("name,actions,says", REFUSED, ids=[r[0] for r in REFUSED])
def test_a_trace_with_no_one_time_order_is_not_evaluated(name, actions, says):
    status, note = evaluate_policy({"name": "p", "formula": "G(EditFile → F(RunTests))", "severity": "error"},
                                   trace(actions))
    assert status == "unknown"
    assert note.startswith("Not evaluated: the actions cannot be put in time order") and says in note


def test_every_ordering_reader_refuses_rather_than_guesses():
    t = trace([act(1, "EditFile", 1), act(2, "RunTests")])
    with pytest.raises(lineage.TimeOrderError):
        lineage.step_time(t)
    with pytest.raises(lineage.TimeOrderError):
        lineage.time_key(t)
    assert any("cannot be put in time order" in e for e in soundness_errors(t))


def test_null_seq_reads_as_absent():
    t = trace([act(1, "EditFile", None), act(2, "RunTests", None, result_summary="completed")])
    for a in t["actions"]:
        a["seq"] = None
    assert validate_trace(t)[0] == []
    assert verdict("G(EditFile → F(RunTests))", t) == "passed"


def test_check_refuses_a_mixed_trace(tmp_path, capsys):
    from ponens.cli import main
    import sys
    t = trace([act(1, "EditFile", 1), act(2, "RunTests")])
    t["policies"] = [{"name": "p", "formula": "G(EditFile → F(RunTests))", "severity": "error"}]
    f = tmp_path / "t.json"
    f.write_text(json.dumps(t))
    old = sys.argv
    sys.argv = ["ponens", "trace", "check", str(f)]
    try:
        with pytest.raises(SystemExit) as e:
            main()
    finally:
        sys.argv = old
    assert e.value.code == 1
    err = capsys.readouterr().err
    assert "seq" in err and "No policy was evaluated" in err


# ---- the order of artifacts: "latest" and "later" by the time of their producing action ----

def test_data_flow_reads_time_not_id():
    # m is produced by action 2 and consumed by action 1: later by id, but earlier in time.
    arts = [{"artifact_id": "m", "artifact_type": "IMLModel", "producer_action_id": 2}]
    t = trace([act(1, "Verify", 2, inputs=["m"]), act(2, "Formalize", 1, outputs=["m"])], arts)
    from ponens.trace import evaluate_structural
    assert evaluate_structural("data_flow_integrity", t) is True
    assert evaluate_structural("data_flow_integrity", without_seq(t)) is False
    assert not any("produced later" in e for e in soundness_errors(t))
    assert any("produced later" in e for e in soundness_errors(without_seq(t)))


def _vr_trace(seqs):
    """A property with two results: vr-proved made by action 2, vr-refuted by action 8."""
    s1, s2, s8 = seqs
    return {
        "trace_id": "t",
        "actions": [act(1, "DefineVerificationGoal", s1), act(2, "Verify", s2), act(8, "Verify", s8)],
        "artifacts": [
            {"artifact_id": "vg1", "artifact_type": "VerificationGoal", "producer_action_id": 1,
             "payload": {"goal_id": "G1", "target_symbol": "foo", "description": "amount invariant holds"}},
            {"artifact_id": "vr-proved", "artifact_type": "VerificationResult", "producer_action_id": 2,
             "derived_from": ["vg1"], "payload": {"goal_id": "G1", "goal_artifact_id": "vg1", "status": "proved"}},
            {"artifact_id": "vr-refuted", "artifact_type": "VerificationResult", "producer_action_id": 8,
             "derived_from": ["vg1"], "payload": {"goal_id": "G1", "goal_artifact_id": "vg1", "status": "refuted"}},
        ],
    }


ITEM = {"id": "a1", "kind": "property", "label": "amount", "status": "todo", "binding": {"property": "amount"}}


def test_the_latest_result_is_the_latest_in_time():
    # By id the refutation (action 8) is the latest; by seq it came first and the proof after it.
    assert resolve_item(ITEM, _vr_trace((1, 3, 2)))["status"] == "done"
    assert resolve_item(ITEM, without_seq(_vr_trace((1, 3, 2))))["status"] == "blocked"


def test_a_change_is_later_than_a_proof_by_time_and_is_named_by_id():
    t = {
        "trace_id": "t",
        "actions": [act(1, "DefineVerificationGoal", 1), act(2, "Verify", 3), act(3, "EditFile", 2)],
        "artifacts": [
            {"artifact_id": "vg1", "artifact_type": "VerificationGoal", "producer_action_id": 1,
             "payload": {"goal_id": "G1", "target_symbol": "foo", "description": "p"}},
            {"artifact_id": "vr1", "artifact_type": "VerificationResult", "producer_action_id": 2,
             "derived_from": ["vg1"], "payload": {"goal_id": "G1", "goal_artifact_id": "vg1", "status": "proved"}},
            {"artifact_id": "d1", "artifact_type": "Diff", "producer_action_id": 3, "name": "edit foo",
             "summary": "changed foo", "payload": {"target_symbol": "foo"}},
        ],
    }
    # The edit (action 3) happened BEFORE the proof (action 2) in time: the proof is not stale.
    assert stale_evidence(t) == []
    # Without seq the edit is later by id: stale, and the step is named by its id.
    stale = stale_evidence(without_seq(t))
    assert len(stale) == 1 and "step #2" in stale[0]["statement"] and "step #3" in stale[0]["statement"]


def test_resolutions_apply_in_time_order():
    t = trace([act(1, "ReadFile", 1), act(2, "RunTests", 9), act(5, "AskUser", 3)], [
        {"artifact_id": "r1", "artifact_type": "Residual", "producer_action_id": 1,
         "payload": {"kind": "limitation", "status": "open", "statement": "gap"}},
        {"artifact_id": "late", "artifact_type": "ResidualResolution", "producer_action_id": 2,
         "derived_from": ["r1"], "payload": {"residual_id": "r1", "status": "addressed", "justification": "j"}},
        {"artifact_id": "early", "artifact_type": "ResidualResolution", "producer_action_id": 5,
         "derived_from": ["r1"], "payload": {"residual_id": "r1", "status": "waived", "justification": "j"}},
    ])
    assert [r["resolution_id"] for r in lineage.resolutions_of(t)["r1"]] == ["early", "late"]
    assert [r["resolution_id"] for r in lineage.resolutions_of(without_seq(t))["r1"]] == ["late", "early"]


def test_checked_at_is_the_last_action_in_time(tmp_path, capsys):
    from ponens.cli import main
    import sys
    t = trace([act(1, "EditFile", 2), act(2, "RunTests", 1, result_summary="completed")])
    t["policies"] = [{"name": "p", "formula": "G(EditFile → F(RunTests))", "severity": "error"}]
    f = tmp_path / "t.json"
    f.write_text(json.dumps(t))
    old = sys.argv
    sys.argv = ["ponens", "trace", "check", str(f), "--json"]
    try:
        try:
            main()
        except SystemExit:
            pass
    finally:
        sys.argv = old
    out = json.loads(capsys.readouterr().out)
    rows = out if isinstance(out, list) else out.get("evaluations") or out.get("results") or []
    assert rows and all(r.get("checked_at_action_id") == 1 for r in rows if "checked_at_action_id" in r)
    assert any("checked_at_action_id" in r for r in rows)


def test_the_compiled_iml_orders_by_seq_with_the_id_fallback():
    iml = generate_iml_file([{"name": "p", "formula": "G(EditFile → F(RunTests))"}])
    assert "let time_of (a : action) : int = match a.seq with Some s -> s | None -> a.id" in iml
    assert "b.id < a.id" not in iml and "time_of b < time_of a" in iml
