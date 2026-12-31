"""`ponens trace reading`: overview, residuals, blame and symbols from one read of the trace.

A host that reads all four used to start four processes and load the trace four times. The one
command must answer exactly what the four do - each value is that command's `--json`, parsed - and
fail the way they fail.
"""
import json
import os
import subprocess
import sys

import pytest

from ponens.cli import build_parser

CLI = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REPO = os.path.dirname(CLI)
FOUR = ("overview", "residuals", "blame", "symbols")


def _fixtures():
    """Every JSON the tests read traces from: cli/tests/fixtures and the sample traces in examples/
    (a few are manifests, not traces - the commands warn about those, which is a case too)."""
    out = []
    for root in (os.path.join(CLI, "tests", "fixtures"), os.path.join(REPO, "examples")):
        for d, _, files in os.walk(root):
            out += [os.path.join(d, f) for f in files if f.endswith(".json")]
    return sorted(out)


FIXTURES = _fixtures()


def _cmd(capsys, *argv):
    args = build_parser().parse_args(["trace", *argv])
    rc = args.func(args)
    cap = capsys.readouterr()
    return rc, cap.out, cap.err


def _run(*argv, cwd=None):
    return subprocess.run([sys.executable, "-m", "ponens.cli", "trace", *argv],
                          capture_output=True, text=True, cwd=cwd)


def test_there_are_fixtures():
    assert any(f.endswith("stripe-demo-trace.json") for f in FIXTURES)
    assert any(f.endswith("stripe_v1_1.json") for f in FIXTURES)


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: os.path.relpath(p, REPO))
def test_reading_is_the_four_commands(path, capsys):
    rc, out, err = _cmd(capsys, "reading", path, "--json")
    assert rc == 0
    got = json.loads(out)
    assert list(got) == list(FOUR)
    for c in FOUR:
        rc_c, out_c, err_c = _cmd(capsys, c, path, "--json")
        assert rc_c == 0
        assert got[c] == json.loads(out_c), c
        # The validity warning, when there is one, is said once - as each command says it.
        assert err == err_c, c


def test_reading_without_json_flag_is_the_same_json(capsys):
    path = os.path.join(CLI, "tests", "fixtures", "stripe-demo-trace.json")
    assert _cmd(capsys, "reading", path)[1] == _cmd(capsys, "reading", path, "--json")[1]


def _invalid(tmp_path):
    t = json.load(open(os.path.join(CLI, "tests", "fixtures", "stripe-demo-trace.json")))
    t["actions"][1]["id"] = t["actions"][0]["id"]           # two actions with one id: invalid
    f = tmp_path / "invalid.json"
    f.write_text(json.dumps(t))
    return str(f)


def test_an_invalid_trace_warns_once_and_reads_as_the_others_do(tmp_path, capsys):
    path = _invalid(tmp_path)
    rc, out, err = _cmd(capsys, "reading", path, "--json")
    assert rc == 0
    assert "warning: this trace is INVALID" in err
    assert err.count("warning: this trace is INVALID") == 1
    got = json.loads(out)
    for c in FOUR:
        _, out_c, err_c = _cmd(capsys, c, path, "--json")
        assert got[c] == json.loads(out_c)
        assert err == err_c


@pytest.mark.parametrize("make", ["missing", "not_json", "no_time_order"])
def test_a_trace_the_commands_refuse_is_refused_the_same_way(tmp_path, make):
    f = tmp_path / "t.json"
    if make == "not_json":
        f.write_text("{not json")
    elif make == "no_time_order":
        t = json.load(open(os.path.join(CLI, "tests", "fixtures", "stripe-demo-trace.json")))
        t["actions"][0]["seq"] = 5                          # `seq` on one action only: no time order
        f.write_text(json.dumps(t))
    want = _run("overview", str(f), "--json", cwd=str(tmp_path))
    got = _run("reading", str(f), "--json", cwd=str(tmp_path))
    assert want.returncode == 1
    assert (got.returncode, got.stdout, got.stderr) == (want.returncode, want.stdout, want.stderr)


# What a local `trace` command never uses, and so must not pay to import: the hub client and the HTTP
# stack under it, the policy compiler, and the package metadata `--version` reads.
NOT_IMPORTED = ("ponens.client", "urllib.request", "http.client", "ssl", "ponens.policy_compiler",
                "importlib.metadata")

_PROBE = """
import json, sys
before = set(sys.modules)
import ponens.cli
imported = set(sys.modules) - before
sys.argv = ["ponens", "trace", "reading", sys.argv[1], "--json"]
import contextlib, io
with contextlib.redirect_stdout(io.StringIO()):
    ponens.cli.main()
ran = set(sys.modules) - before
print(json.dumps({"imported": sorted(imported), "ran": sorted(ran)}))
"""


def test_the_read_path_imports_no_hub_client_and_no_policy_compiler(tmp_path):
    # Measured against what the interpreter had loaded before `import ponens.cli`, so a site hook
    # that imports one of these itself does not fail the test.
    path = os.path.join(CLI, "tests", "fixtures", "stripe-demo-trace.json")
    r = subprocess.run([sys.executable, "-c", _PROBE, path], capture_output=True, text=True, cwd=str(tmp_path))
    assert r.returncode == 0, r.stderr
    mods = json.loads(r.stdout)
    for m in NOT_IMPORTED:
        assert m not in mods["imported"], m
        assert m not in mods["ran"], m


def test_the_lazy_imports_still_load_when_used():
    from ponens import cli, registry, sync, trace
    import ponens.client
    assert cli.hub_url() == ponens.client.hub_url()
    assert sync.hub_url() == ponens.client.hub_url()
    assert trace.evaluate_policy_full({"name": "p", "formula": "G(EditFile -> F(RunTests))"},
                                      trace.create_empty_trace())[0] in ("passed", "failed", "unknown", "undetermined")
    assert callable(registry._fetch)
