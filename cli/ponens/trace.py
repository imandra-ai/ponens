"""Local trace management commands (init, trigger, action, artifact, complete, check, status, view)."""

import argparse
import copy
import fnmatch
import json
import os
import sys
from datetime import datetime, timezone

from . import goals as goalops
from . import lineage
from . import merge as mergeops
from . import rules


# ================================================================
# Trace I/O
# ================================================================

def _require_yaml():
    try:
        import yaml
        return yaml
    except ImportError:
        print("Error: YAML support needs PyYAML — `pip install pyyaml` (or `pip install ponens[yaml]`).",
              file=sys.stderr)
        sys.exit(1)


def _dump_yaml(trace):
    """YAML with block scalars for multiline strings (readable embedded code)."""
    yaml = _require_yaml()

    def _str_rep(dumper, data):
        style = '|' if '\n' in data else None
        return dumper.represent_scalar('tag:yaml.org,2002:str', data, style=style)

    yaml.SafeDumper.add_representer(str, _str_rep)
    return yaml.safe_dump(trace, sort_keys=False, allow_unicode=True, default_flow_style=False)


def load_trace(path, warn_invalid=True):
    """Read a trace, and say so if it is one no consumer can read.

    `validate` and `check` refuse an invalid trace. Every OTHER command reported on one happily and
    exited 0 - `overview` printed a gate verdict, `status` a summary, `residuals` a gap list - none
    of them mentioning that the record underneath had been rejected. A reader got a confident report
    about a record nothing downstream would accept, which is the failure this whole line of work is
    about: an absence that reads like a result.

    So the warning lives here, where every command already goes, and it is a warning rather than a
    refusal - diagnosing a broken record is exactly when you want to read it.
    """
    if not os.path.exists(path):
        print(f"Error: trace file not found: {path}", file=sys.stderr)
        sys.exit(1)
    with open(path) as f:
        text = f.read()
    if path.endswith((".yaml", ".yml")):
        yaml = _require_yaml()
        try:
            trace = yaml.safe_load(text)
        except yaml.YAMLError as e:
            print(f"Error: {path} is not valid YAML: {e}", file=sys.stderr)
            sys.exit(1)
    else:
        try:
            trace = json.loads(text)
        except json.JSONDecodeError as e:
            print(f"Error: {path} is not valid JSON: {e}", file=sys.stderr)
            sys.exit(1)
    if warn_invalid and os.environ.get("PONENS_NO_VALIDITY_WARNING") != "1":
        _warn_if_invalid(trace, path)
    return trace


def _warn_if_invalid(trace, path):
    try:
        errors, _ = validate_trace(trace)
    except Exception:
        return                                  # never let the courtesy check break the command
    if not errors:
        return
    first = errors[0]
    rule = rules.rule_for(first)
    print(f"  warning: this trace is INVALID ({len(errors)} error(s)) - `ponens trace check` and "
          f"policy evaluation will refuse it, so nothing below has been governed.", file=sys.stderr)
    print(f"           {first}", file=sys.stderr)
    if rule:
        print(f"           {rule['id']}: run `ponens trace validate {path}` for the rule and the "
              f"spec section.", file=sys.stderr)


def save_trace(path, trace):
    import tempfile
    trace['timestamp'] = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    dir_name = os.path.dirname(os.path.abspath(path))
    fd, tmp_path = tempfile.mkstemp(dir=dir_name, suffix='.json')
    try:
        with os.fdopen(fd, 'w') as f:
            json.dump(trace, f, indent=2, ensure_ascii=False)
            f.write('\n')
        os.rename(tmp_path, path)
    except:
        os.unlink(tmp_path)
        raise


# ================================================================
# Trace Construction
# ================================================================

def create_empty_trace(model='example-model', assistant='ponens'):
    import uuid
    return {
        'trace_id': f'trace-{uuid.uuid4().hex[:12]}',
        'spec_version': '1.1',
        'assistant': assistant,
        'model': model,
        'timestamp': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'trigger': {},
        'actions': [],
        'outcome': {},
        'artifacts': [],
        'policies': [],
        'policy_evaluations': [],
        'residuals': [],
        'goals': [],
        'files_modified': [],
        'metrics': {},
    }


def next_action_id(trace):
    actions = trace.get('actions', [])
    if not actions:
        return 1
    return max(a['id'] for a in actions) + 1


def next_artifact_id(trace):
    arts = trace.get('artifacts', [])
    return f'a{len(arts) + 1}'


def get_action_target(action, trace):
    for ev in action.get('evidence', []):
        if ev.get('type') == 'FileRef':
            return ev.get('ref', '')
    req = action.get('request', {})
    if req.get('path'):
        return req['path']
    for out_id in action.get('outputs', []):
        for art in trace.get('artifacts', []):
            if art.get('artifact_id') == out_id or art.get('name') == out_id:
                return art.get('name', '')
    return ''


def get_target_lineage(action, trace):
    targets = set()
    direct_target = get_action_target(action, trace)
    if direct_target:
        targets.add(direct_target)
    for out_id in action.get('outputs', []) + action.get('inputs', []):
        ancestor_ids = get_ancestors(out_id, trace)
        ancestor_ids.add(out_id)
        for art in trace.get('artifacts', []):
            if art.get('artifact_id') in ancestor_ids:
                if art.get('name'):
                    targets.add(art['name'])
                pid = art.get('producer_action_id')
                if pid is not None:
                    for a in trace.get('actions', []):
                        if a['id'] == pid:
                            t = get_action_target(a, trace)
                            if t:
                                targets.add(t)
    return targets


def get_ancestors(artifact_id, trace, visited=None):
    if visited is None:
        visited = set()
    if artifact_id in visited:
        return set()
    visited.add(artifact_id)
    result = set()
    for art in trace.get('artifacts', []):
        if art['artifact_id'] == artifact_id:
            for parent_id in art.get('derived_from', []):
                result.add(parent_id)
                result |= get_ancestors(parent_id, trace, visited)
    return result


def superseded_ids(trace):
    """The set of artifact ids that some later revision REPLACED (its `supersedes`). These are the
    historical revisions — retained for audit, but not the current state (spec §7.3). `supersedes` is a
    single predecessor id per the spec; tolerate a list too, for producers that emit one."""
    out = set()
    for art in trace.get('artifacts', []):
        sup = art.get('supersedes')
        if isinstance(sup, str) and sup:
            out.add(sup)
        elif isinstance(sup, list):
            out.update(s for s in sup if isinstance(s, str) and s)
    return out


def current_artifacts(trace):
    """Artifacts that are the CURRENT revision of their target — the full history with superseded
    predecessors folded out. Use this (not `trace['artifacts']`) for current-state views/metrics."""
    dropped = superseded_ids(trace)
    return [a for a in trace.get('artifacts', []) if a.get('artifact_id') not in dropped]


def revision_chain(artifact_id, trace):
    """The revision history for an artifact, newest→oldest: [artifact_id, its predecessor, …], walking
    `supersedes` back. The audit answer to "how did this result evolve?" (spec §7.3)."""
    by_id = {a.get('artifact_id'): a for a in trace.get('artifacts', [])}
    chain, seen = [], set()
    cur = artifact_id
    while cur and cur not in seen and cur in by_id:
        seen.add(cur)
        chain.append(cur)
        sup = by_id[cur].get('supersedes')
        cur = sup if isinstance(sup, str) else (sup[0] if isinstance(sup, list) and sup else None)
    return chain


def in_dependency_chain(earlier_action, current_action, trace):
    current_inputs = current_action.get('outputs', []) + current_action.get('inputs', [])
    all_ancestors = set()
    for aid in current_inputs:
        all_ancestors.add(aid)
        all_ancestors |= get_ancestors(aid, trace)
    earlier_outputs = set(earlier_action.get('outputs', []))
    return bool(all_ancestors & earlier_outputs)


# ================================================================
# Runtime Policy Evaluator
# ================================================================

_SEVERITY_RANK = {'info': 0, 'low': 1, 'medium': 2, 'high': 3, 'critical': 4}


def _field_value(node, ctx):
    """Resolve a comparison operand to a concrete value."""
    from .policy_compiler import Atom, FieldAccess
    if isinstance(node, FieldAccess):
        obj = (ctx or {}).get(node.var)
        return obj.get(node.field) if isinstance(obj, dict) else None
    if isinstance(node, Atom):
        return node.name
    return None


def _eval_compare(node, ctx):
    from .policy_compiler import Atom
    left = _field_value(node.left, ctx)
    right = node.right.name if isinstance(node.right, Atom) else None
    op = node.op

    if right == 'EMPTY':
        empty = left in (None, '', [], {}) or (isinstance(left, str) and not left.strip())
        return empty if op == '=' else (not empty)

    lval = left.lower() if isinstance(left, str) else left
    rval = right.lower() if isinstance(right, str) else right
    if op == '=':
        return lval == rval
    if op == '!=':
        return lval != rval
    # ordered comparison (severity ranking)
    lr, rr = _SEVERITY_RANK.get(lval), _SEVERITY_RANK.get(rval)
    if lr is None or rr is None:
        return False
    return {'>=': lr >= rr, '>': lr > rr, '<=': lr <= rr, '<': lr < rr}.get(op, False)


# The full v1.4-schema formal-reasoning type names ← their back-compat aliases.
# Atom matching compares canonical forms so a policy written with either spelling
# (e.g. `Decomposition` or `StateSpaceAnalysisResult`) matches either artifact.
TYPE_SYNONYMS = {
    'DefineVerificationGoal': 'DefineVG',
    'StateSpaceAnalysis': 'Decompose',
    'StateSpaceAnalysisResult': 'Decomposition',
    'FormalModel': 'IMLModel',
}


def _canon_type(name):
    return TYPE_SYNONYMS.get(name, name)


def _is_type(art, *names):
    """Does this artifact have one of these types, comparing CANONICAL forms?

    The synonym table above exists so a policy written with either spelling matches either artifact,
    and `evaluate_formula` honours it - but the per-policy witness functions below compared raw
    strings. A trace emitting the modern `StateSpaceAnalysisResult` therefore failed
    `generated_tests_require_decomposition` while its tests derived from exactly such an artifact:
    the rule agreed with the trace and the checker reported a violation anyway. Found by running the
    checker over a trace from a current producer.
    """
    t = _canon_type(art.get('artifact_type'))
    return any(t == _canon_type(n) for n in names)


def _criteria(trace):
    """Every acceptance criterion of every goal, flattened, so a policy can quantify over them:
    `∀ c ∈ criteria . c.symbol ≠ ∅`. Each carries its goal's id and intent author."""
    out = []
    for g in trace.get('goals') or []:
        if not isinstance(g, dict):
            continue
        for c in g.get('acceptance') or []:
            if not isinstance(c, dict):
                continue
            comp = c.get('component') if isinstance(c.get('component'), dict) else {}
            ev = c.get('evidence') if isinstance(c.get('evidence'), dict) else {}
            symbol = comp.get('function') or comp.get('symbol') or ''
            file = comp.get('file') or comp.get('path') or ''
            # Any other key names a SUBJECT (endpoint, table, dependency, ...) - Goal Contract §4.1.
            subject = next((f"{k} {v}" for k, v in comp.items()
                            if k not in ('function', 'function_', 'symbol', 'file', 'path') and isinstance(v, str) and v), '')
            out.append({'id': c.get('id'), 'goal_id': g.get('id'), 'label': c.get('label') or c.get('statement'),
                        'required': c.get('required') is not False, 'symbol': symbol,
                        # What the criterion is ABOUT, whichever kind of component names it: `c.about ≠ ∅`
                        # holds for a criterion over a function, a file or a subject alike.
                        'file': file, 'subject': subject, 'about': symbol or file or subject,
                        'evidence': ev.get('artifact') or '', 'author': c.get('author') or '',
                        'intent_author': g.get('intent_author') or ''})
    return out


# Collections a quantifier may range over that are not top-level record fields.
DERIVED_COLLECTIONS = {'criteria': _criteria}


def _named_symbols(trace):
    return {c['symbol'] for c in _criteria(trace) if c['symbol']}


_COMPONENT_NON_SUBJECT = ('function', 'function_', 'symbol', 'file', 'path')


def _named_subjects(trace):
    """(kind, name) of every subject a criterion is about - `{"dependency": "left-pad"}` (Goal Contract §4.1)."""
    out = set()
    for g in trace.get('goals') or []:
        for c in (g.get('acceptance') or []) if isinstance(g, dict) else []:
            comp = c.get('component') if isinstance(c, dict) and isinstance(c.get('component'), dict) else {}
            for k, v in comp.items():
                if k not in _COMPONENT_NON_SUBJECT and isinstance(v, str) and v:
                    out.add((k.lower(), v))
    return out


def _edited_subjects(action, trace):
    """(kind, name) of every subject an edit says it changed: its output Diffs' `payload.subject`
    ({kind, name}) or `payload.subjects` - stated explicitly, never guessed from other payload keys."""
    subs = set()
    for _a, p in _output_payloads(action, trace):
        for s in [p.get('subject')] + list(p.get('subjects') or []):
            if isinstance(s, dict) and s.get('kind') and s.get('name'):
                subs.add((str(s['kind']).lower(), str(s['name'])))
    return subs


def _named_files(trace):
    return [c['file'] for c in _criteria(trace) if c['file']]


def _edited_files(action, trace):
    files = set()
    for _a, p in _output_payloads(action, trace):
        for k in ('file', 'path'):
            if isinstance(p.get(k), str) and p[k]:
                files.add(p[k])
        files.update(f for f in p.get('files') or [] if isinstance(f, str))
    return files


def _file_named(path, patterns):
    return any(fnmatch.fnmatch(path, pat) if any(ch in pat for ch in '*?[') else path == pat for pat in patterns)


def _output_payloads(action, trace):
    ids = set(action.get('_original_outputs', action.get('outputs', [])))
    return [(a, a.get('payload') if isinstance(a.get('payload'), dict) else {})
            for a in trace.get('artifacts', []) if a.get('artifact_id') in ids]


def _edited_symbols(action, trace):
    syms = set()
    for _a, p in _output_payloads(action, trace):
        if p.get('target_symbol'):
            syms.add(p['target_symbol'])
        syms.update(s for s in p.get('symbols') or [] if isinstance(s, str))
    return syms


def _timeline(trace):
    """The actions in time order (Trace Spec §8.1): by `seq` when the trace carries it, else by `id`."""
    return sorted(trace.get('actions', []), key=lineage.time_key(trace))


def _before(trace, current):
    """The actions strictly earlier in time than `current`, in list order."""
    t = lineage.time_key(trace)
    here = t(current)
    return [b for b in trace['actions'] if t(b) < here]


def _without_seq(trace):
    """The trace with every action's `seq` dropped - for checks that do not turn on time order, so they can still
    report on a trace whose time order is refused (§8.1)."""
    return {**trace, 'actions': [{k: v for k, v in a.items() if k != 'seq'} if isinstance(a, dict) else a
                                 for a in (trace.get('actions') or [])]}


def _in_time(action_ids, trace):
    """These action ids in time order (§8.1 `seq`, else `id`); None when the trace has no one time order (the caller
    keeps its own order, and validation reports why). Without `seq` this is `sorted(action_ids)`."""
    try:
        when = lineage.step_time(trace)
        return sorted(action_ids, key=when)
    except (lineage.TimeOrderError, TypeError):
        return None


def _from_here(trace, ctx):
    """The actions at and after the current one, in time order - every action when there is no current one (the
    top of a formula). Positions are by `seq` (else `id`), as P and H read them."""
    actions = _timeline(trace)
    if not ctx or 'action' not in ctx:
        return actions
    t = lineage.time_key(trace)
    here = t(ctx['action'])
    return [a for a in actions if t(a) >= here]


# Three values (POLICY_LANGUAGE §5.1): True, False, and None - unknown, when a fact the formula reads was not recorded
# (an edit no symbol could be attributed to; evidence whose currency could not be judged). Strong Kleene logic: False
# decides an AND, True decides an OR, and unknown is never read as either. A formula over a record with no unknown
# facts gives exactly the two-valued answer it always gave.
def k_not(x):
    return None if x is None else not x


def k_and(x, y):
    if x is False or y is False:
        return False
    if x is None or y is None:
        return None
    return True


def k_or(x, y):
    if x is True or y is True:
        return True
    if x is None or y is None:
        return None
    return False


def k_all(xs):
    out = True
    for x in xs:
        if x is False:
            return False
        if x is None:
            out = None
    return out


def k_any(xs):
    out = False
    for x in xs:
        if x is True:
            return True
        if x is None:
            out = None
    return out


def evaluate_formula(node, trace, ctx=None):
    from .policy_compiler import (
        Globally, Finally, Previously, Historically, Next, PTarget, PChain, SinceLast, Since, Until, Implies,
        And, Or, Not, Atom, AtomWithArgs, FieldNeEmpty, StartEvent, EndEvent, ForAll, Exists, ExistsUnique,
        FieldAccess, Compare, Count, RawStructural, FuncApp, ACTION_TYPES, ARTIFACT_TYPES,
        EVIDENCE_PREDICATES,
    )
    if isinstance(node, (ForAll, Exists, ExistsUnique)):
        if node.set_name in DERIVED_COLLECTIONS and node.set_name not in trace:
            coll = DERIVED_COLLECTIONS[node.set_name](trace)
        else:
            coll = trace.get(node.set_name, []) if node.set_name else []
        base = dict(ctx) if ctx else {}
        results = [evaluate_formula(node.body, trace, {**base, node.var: item}) for item in coll]
        if isinstance(node, ForAll):
            return k_all(results)
        if isinstance(node, ExistsUnique):
            t, u = sum(1 for r in results if r is True), sum(1 for r in results if r is None)
            if t > 1:
                return False
            if u == 0:
                return t == 1
            return None
        return k_any(results)

    if isinstance(node, Count):
        vals = [evaluate_formula(node.body, trace, {'action': a}) for a in trace.get('actions', [])]
        lo, hi = sum(1 for v in vals if v is True), sum(1 for v in vals if v is not False)
        n, op = node.n, node.op
        held = {({'>=': c >= n, '<=': c <= n, '>': c > n, '<': c < n, '=': c == n, '!=': c != n}[op]) for c in range(lo, hi + 1)}
        return held.pop() if len(held) == 1 else None

    if isinstance(node, Compare):
        return _eval_compare(node, ctx)

    if isinstance(node, FieldAccess):
        obj = (ctx or {}).get(node.var)
        return bool(obj.get(node.field)) if isinstance(obj, dict) else False

    # G / F at a position look from it onward (POLICY_LANGUAGE §2.8: j ≥ i) - so a rule's "after the edit" means after
    # it: `G(EditFile → F(RunTests))` is not met by tests run before the edit. At the top of a formula (no position yet)
    # they range over the whole trace, as they always did. The browser evaluator (website/src/lib/ltl.mjs) and the
    # formal model (formal/trace-policy-model/06_trace_policy_eval.iml) read them so; this one read F anywhere.
    if isinstance(node, Globally):
        return k_all(evaluate_formula(node.body, trace, {**(ctx or {}), 'action': a}) for a in _from_here(trace, ctx))

    if isinstance(node, Finally):
        return k_any(evaluate_formula(node.body, trace, {**(ctx or {}), 'action': a}) for a in _from_here(trace, ctx))

    if isinstance(node, Previously):
        if not ctx:
            return False
        current = ctx['action']
        return k_any(
            evaluate_formula(node.body, trace, {'action': b})
            for b in _before(trace, current)
        )

    if isinstance(node, Historically):
        if not ctx:
            return True
        current = ctx['action']
        return k_all(
            evaluate_formula(node.body, trace, {'action': b})
            for b in _before(trace, current)
        )

    if isinstance(node, PTarget):
        if not ctx:
            return False
        current = ctx['action']
        current_targets = get_target_lineage(current, trace)
        if not current_targets:
            return False
        return k_any(
            evaluate_formula(node.body, trace, {'action': b})
            for b in _before(trace, current)
            if (
                get_action_target(b, trace) in current_targets or
                bool(get_target_lineage(b, trace) & current_targets)
            )
        )

    if isinstance(node, PChain):
        if not ctx:
            return False
        current = ctx['action']
        return k_any(
            evaluate_formula(node.body, trace, {'action': b})
            for b in _before(trace, current)
            if in_dependency_chain(b, current, trace)
        )

    if isinstance(node, SinceLast):
        if not ctx:
            return False
        current = ctx['action']
        t = lineage.time_key(trace)
        before = _before(trace, current)
        # The place in time of the last action where the right side held. Without `seq` it starts at 0, as it
        # always did (ids start at 1); with `seq` there is no floor, so it starts at none.
        boundary = None if any(lineage._has_seq(a) for a in trace['actions']) else 0
        for b in before:
            if evaluate_formula(node.right, trace, {'action': b}):
                boundary = t(b) if boundary is None else max(boundary, t(b))
        return any(
            evaluate_formula(node.left, trace, {'action': b})
            for b in before if boundary is None or t(b) > boundary
        )

    if isinstance(node, Next):
        # X φ: φ holds at the immediately following action (strong next: false at the end)
        if not ctx:
            return False
        t = lineage.time_key(trace)
        nxt = next((a for a in _timeline(trace) if t(a) > t(ctx['action'])), None)
        return False if nxt is None else evaluate_formula(node.body, trace, {**ctx, 'action': nxt})

    if isinstance(node, Until):
        # φ U ψ: ψ holds at some position k ≥ here, and φ holds at every position from here to k-1
        seq = _timeline(trace)
        start = 0 if not ctx else next((i for i, a in enumerate(seq) if a['id'] == ctx['action']['id']), None)
        if start is None:
            return False
        out = False
        for k in range(start, len(seq)):
            right = evaluate_formula(node.right, trace, {**(ctx or {}), 'action': seq[k]})
            if right is False:
                continue
            out = k_or(out, k_and(right, k_all(evaluate_formula(node.left, trace, {**(ctx or {}), 'action': seq[j]})
                                               for j in range(start, k))))
            if out is True:
                return True
        return out

    if isinstance(node, Since):
        # φ S ψ: ψ held at some position k ≤ here, and φ held at every position from k+1 to here
        seq = _timeline(trace)
        end = (len(seq) - 1) if not ctx else next((i for i, a in enumerate(seq) if a['id'] == ctx['action']['id']), None)
        if end is None or end < 0:
            return False
        out = False
        for k in range(end, -1, -1):
            right = evaluate_formula(node.right, trace, {**(ctx or {}), 'action': seq[k]})
            if right is False:
                continue
            out = k_or(out, k_and(right, k_all(evaluate_formula(node.left, trace, {**(ctx or {}), 'action': seq[j]})
                                               for j in range(k + 1, end + 1))))
            if out is True:
                return True
        return out

    if isinstance(node, Implies):
        left = evaluate_formula(node.left, trace, ctx)
        if left is False:
            return True
        return k_or(k_not(left), evaluate_formula(node.right, trace, ctx))

    if isinstance(node, And):
        left = evaluate_formula(node.left, trace, ctx)
        if left is False:
            return False
        return k_and(left, evaluate_formula(node.right, trace, ctx))

    if isinstance(node, Or):
        left = evaluate_formula(node.left, trace, ctx)
        if left is True:
            return True
        return k_or(left, evaluate_formula(node.right, trace, ctx))

    if isinstance(node, Not):
        return k_not(evaluate_formula(node.body, trace, ctx))

    if isinstance(node, Atom):
        if not ctx:
            return False
        a = ctx['action']
        name = node.name
        if name in ACTION_TYPES:
            if _canon_type(a.get('type')) == _canon_type(name):
                return True
            # A dual-purpose name (also an artifact type, e.g. `SourceCode` / `Test`) that did NOT match
            # the action's type falls through to artifact-output matching below — otherwise the artifact
            # sense is permanently shadowed and an atom like `SourceCode` can never match a produced
            # SourceCode artifact (only an action literally typed "SourceCode", which does not occur).
            if name not in ARTIFACT_TYPES:
                return False
        if name in ARTIFACT_TYPES:
            if _canon_type(a.get('type')) == _canon_type(name):
                return True
            for out_id in a.get('outputs', []):
                for art in trace.get('artifacts', []):
                    if (art.get('artifact_id') == out_id or art.get('name') == out_id) and _canon_type(art.get('artifact_type')) == _canon_type(name):
                        return True
            return False
        if name in ('gateway', 'reasoning', 'activity'):
            return a.get('category') == name
        if name == 'action':
            return True
        if name == 'completed':
            return a.get('result_summary', '').lower().find('pass') >= 0 or a.get('result_summary', '').lower().find('completed') >= 0
        if name == 'failed':
            return a.get('result_summary', '').lower().find('fail') >= 0
        if name == 'proved':
            vr = a.get('vg_result', {})
            return vr.get('status') == 'proved'
        if name == 'refuted':
            vr = a.get('vg_result', {})
            return vr.get('status') == 'refuted'
        if name == 'sat':
            vr = a.get('vg_result', {})
            return vr.get('status') == 'sat'
        if name in ('passed', 'partial'):
            # Conformance (model<->code fidelity) status.
            return a.get('conformance', {}).get('status') == name
        if name in ('matched', 'mismatched'):
            # Co-simulation (model-vs-implementation replay) status.
            return a.get('cosimulation', {}).get('status') == name
        if name == 'goal_declared':
            # Record-level: some goal says what the work is for.
            return any(isinstance(g, dict) and str(g.get('intent') or '').strip()
                       for g in trace.get('goals') or [])
        if name == 'named_by_goal':
            # An edit its producer could not attribute to a symbol (`attributed: false` - a hunk outside any
            # declaration it can read): named only if a file criterion names its file; otherwise unknown, never
            # "not named" - which symbol it changed is not known.
            if a.get('attributed') is False:
                files, named = _edited_files(a, trace), _named_files(trace)
                return True if (files and named and all(_file_named(f, named) for f in files)) else None
            # Every symbol this action changes is some criterion's component. An action that names no
            # symbol (or subject) cannot be shown to be named, so it is not.
            syms = _edited_symbols(a, trace)
            # ... and every SUBJECT it says it changed (a dependency bumped, a table migrated) is some
            # criterion's subject: a manifest edit whose dependency the goal names is named.
            subs = _edited_subjects(a, trace)
            if (syms or subs) and syms <= _named_symbols(trace) and subs <= _named_subjects(trace):
                return True
            # Or every file it changes is named by a FILE criterion ("the migration is tested"): the
            # criterion covers the whole file, whatever symbols it contains - and a migration has none.
            files = _edited_files(a, trace)
            named = _named_files(trace)
            return bool(files) and bool(named) and all(_file_named(f, named) for f in files)
        if name == 'current':
            # Evidence still true of the code as it is now: some evidence this action produced is stamped
            # `current: true` by whoever judged it against the head (a hub). `false`: what it rests on changed
            # since. Not stamped, or stamped null: unknown (TRACE_SPEC: payload `current`).
            vals = [p.get('current') for _art, p in _output_payloads(a, trace)]
            if any(v is True for v in vals):
                return True
            if vals and all(v is False for v in vals):
                return False
            return None
        if name in ('established', 'evidence_current', 'evidence_ci_confirmed'):
            return _symbol_fact(name, None, a, trace)
        if name == 'ci_confirmed':
            # Evidence the project's CI ran again and confirmed: payload `ci: "confirmed"` (a hub reads CI's
            # runs at the commit). Anything else - contradicted, not run, not recorded - is not confirmed.
            return any(p.get('ci') == 'confirmed' for _art, p in _output_payloads(a, trace))
        if name == 'signature_change':
            return any(p.get('signature_changed') is True for _a, p in _output_payloads(a, trace))
        if name == 'search_confirmed':
            # A search whose result someone re-ran against the same tree and got again - a negative
            # ("nothing else calls this") that is a fact, not a claim.
            return any(_canon_type(art.get('artifact_type')) == 'SearchResults' and p.get('confirmed') is True
                       for art, p in _output_payloads(a, trace))
        if name == 'high_stakes_path':
            # "Where it makes sense": data-driven high-stakes surface. A producer (e.g. a
            # formalization-target scan) sets trace['high_stakes_paths'] to the path fragments that
            # warrant formal methods; matching is by substring. Falls back to the demo defaults so
            # existing traces without the field keep working.
            target = get_action_target(a, trace)
            stakes = trace.get('high_stakes_paths') or ['payments/', 'risk/', 'stripe_payment_flow']
            return any(p in target for p in stakes)
        # A CamelCase atom names a specific action/artifact type. If it matched no
        # known type above it simply does not hold here — exact-match semantics,
        # matching the browser evaluator. Only lowercase atoms fall through to the
        # keyword substring match (custom domain predicates against action text).
        if name[:1].isupper():
            return False
        keyword = name.replace('_', ' ').lower()
        text = f"{a.get('type','')} {a.get('label','')} {a.get('detail','')} {a.get('rationale','')} {a.get('result_summary','')}".lower()
        if keyword in text:
            return True
        return False

    if isinstance(node, AtomWithArgs):
        if not ctx:
            return False
        a = ctx['action']
        type_match = _canon_type(a.get('type')) == _canon_type(node.name)
        if not type_match:
            for out_id in a.get('outputs', []):
                for art in trace.get('artifacts', []):
                    if (art.get('artifact_id') == out_id or art.get('name') == out_id) and _canon_type(art.get('artifact_type')) == _canon_type(node.name):
                        type_match = True
                        break
                if type_match:
                    break
        if not type_match:
            return False
        if node.args:
            vr = a.get('vg_result', {})
            for arg in node.args:
                if isinstance(arg, Atom):
                    if vr.get('status') == arg.name:
                        return True
                    for out_id in a.get('outputs', []):
                        for art in trace.get('artifacts', []):
                            if (art.get('artifact_id') == out_id or art.get('name') == out_id):
                                payload = art.get('payload', {})
                                if payload.get('status') == arg.name:
                                    return True
                elif isinstance(arg, Or):
                    if evaluate_formula(arg, trace, ctx):
                        return True
                elif evaluate_formula(arg, trace, ctx):
                    return True
            return False
        return True

    if isinstance(node, FieldNeEmpty):
        if not ctx:
            return False
        val = ctx['action'].get(node.field, '')
        return isinstance(val, str) and len(val) > 0

    if isinstance(node, StartEvent):
        trigger = trace.get('trigger', {})
        return trigger.get('type') in ('TaskReceived', 'TriggeredByEvent')

    if isinstance(node, EndEvent):
        outcome = trace.get('outcome', {})
        return outcome.get('type') in ('ProcessCompleted', 'ProcessAborted', 'ProcessInterrupted')

    if isinstance(node, RawStructural):
        return evaluate_structural(node.policy_name, trace)

    if isinstance(node, FuncApp):
        if not ctx:
            return False
        a = ctx['action']
        if node.func == 'labeled':
            # trace['path_labels'] = {label: [pattern, ...]}; a pattern with a wildcard is a glob, one
            # without is a path fragment (as `high_stakes_paths` matches). An undefined label holds nowhere.
            pats = (trace.get('path_labels') or {}).get(node.arg) or []
            files = {p.get('file') for _a, p in _output_payloads(a, trace) if isinstance(p.get('file'), str)}
            files.add(get_action_target(a, trace))
            files.discard('')
            files.discard(None)
            return any(fnmatch.fnmatch(f, pat) if any(c in pat for c in '*?[') else pat in f
                       for pat in pats for f in files)
        if node.func in EVIDENCE_PREDICATES:
            # ORACLE_SPEC v0.2 §6: holds when ANY evidence artifact this action produced satisfies the
            # predicate over its attribution block (derived from `engine` on pre-1.12 payloads).
            from . import oracles as _oracles
            for art in _action_output_artifacts(a, trace):
                att = _oracles.attribution_of(art.get('payload') or {}) or {}
                if node.func == 'strength_at_least':
                    if _oracles.strength_at_least(att.get('evidence_strength'), node.arg):
                        return True
                elif node.func == 'oracle_type':
                    if att.get('oracle_type') == node.arg or att.get('specializes') == node.arg:
                        return True
                elif node.func == 'produced_by':
                    # The oracle id, or the engine it drives, or an oracle driving that engine:
                    # `codelogician` and `imandrax` both name a CodeLogician-over-ImandraX result.
                    if _oracles.produced_by(art.get('payload') or {}, node.arg):
                        return True
                elif node.func == 'conforms_to':
                    # TRACE_SPEC §11.2: the artifact is conformance evidence judged against the named
                    # reference. An unversioned argument (`ref:atlas:<entry>`) matches any version of it.
                    rid = str((art.get('payload') or {}).get('reference_artifact_id') or '')
                    arg = node.arg
                    if rid and (rid == arg or ('@' not in arg and (rid == arg or rid.startswith(arg + '@')))):
                        return True
            return False
        if node.func == 'established_as':
            return _symbol_fact('established_as', node.arg, a, trace)
        if node.func == 'ref_model':
            ref_id = node.arg
            req = a.get('request', {})
            if req.get('reference_model_id') == ref_id:
                return True
            for p in trace.get('policies', []):
                if p.get('reference_model_id') == ref_id:
                    return True
            return False
        keyword = node.func.replace('_', ' ').lower()
        text = f"{a.get('type','')} {a.get('label','')} {a.get('detail','')}".lower()
        return keyword in text

    return True


def _criteria_naming(a, trace):
    """The acceptance criteria of the record's active goals that name what this edit changed - its symbols, or a file
    it changed (a file criterion) - each with its goal. None: the edit could not be attributed to a symbol, and no
    file criterion names its file - which criteria are about it is unknown."""
    syms = _edited_symbols(a, trace)
    files = _edited_files(a, trace)
    out = []
    for g in trace.get('goals') or []:
        if not isinstance(g, dict) or g.get('status') == 'superseded':
            continue
        for c in g.get('acceptance') or []:
            comp = c.get('component') if isinstance(c, dict) and isinstance(c.get('component'), dict) else {}
            sym = comp.get('function') or comp.get('symbol')
            f = comp.get('file') or comp.get('path')
            if (sym and sym in syms) or (f and any(_file_named(x, {f}) for x in files)):
                out.append((g, c))
    if a.get('attributed') is False and not out:
        return None
    return out


def _symbol_fact(name, arg, a, trace):
    """What the record establishes about the code an edit changed (POLICY_LANGUAGE §2.6, "About the changed code"),
    by the goal contract's own resolution of each criterion that names it:
      established              some criterion naming it is met
      established_as(v)        ... met by evidence whose verdict is v (proved, bounded, refuted) or, for `tested`, by tests
      evidence_current         the evidence meeting them is stamped current (unknown when not judged)
      evidence_ci_confirmed    the evidence meeting them is stamped ci: confirmed
    Unknown when which criteria name the edit is unknown (an unattributed edit)."""
    from . import goals as _goals
    named = _criteria_naming(a, trace)
    if named is None:
        return None
    arts = {x.get('artifact_id'): x for x in trace.get('artifacts', []) or []}
    resolved = []
    for g, c in named:
        r = _goals.resolve_item(c, trace, goal=g)
        ev = r.get('evidence')
        resolved.append((r.get('status'), arts.get(ev) if isinstance(ev, str) else None))
    met = [art for st, art in resolved if st == 'done']
    if name == 'established':
        return bool(met)
    if name == 'established_as':
        # proved / tested: the criterion is met, by evidence that is that. bounded / refuted: the evidence the criterion
        # resolved to is that - neither meets a criterion (Trace Spec 1.15), but a policy may accept a bounded result.
        want = (arg or '').strip().lower()
        def verdict(art):
            if not art:
                return False
            pay = art.get('payload') or {}
            if want == 'tested':
                return _canon_type(art.get('artifact_type')) in ('TestResult', 'CommandResult') or pay.get('evidence_strength') == 'tests'
            # A proof a hub judged to be of its model only (`of_code: false` - the model is not shown to be the code) is
            # not a proof of the changed code.
            if want == 'proved' and pay.get('of_code') is False:
                return False
            return str(pay.get('status') or '').lower() == want
        pool = met if want in ('proved', 'tested', 'sat') else [art for _st, art in resolved]
        return any(verdict(x) for x in pool)
    pays = [(x.get('payload') or {}) for x in met if x]
    if name == 'evidence_ci_confirmed':
        return any(p.get('ci') == 'confirmed' for p in pays)
    # evidence_current
    vals = [p.get('current') for p in pays]
    if any(v is False for v in vals):
        return False
    if vals and all(v is True for v in vals):
        return True
    return None


def _action_output_artifacts(a, trace):
    """The artifacts an action produced: by `outputs` id/name, or by `producer_action_id`."""
    outs = set(a.get('outputs', []) or [])
    aid = a.get('id')
    for art in trace.get('artifacts', []) or []:
        if art.get('artifact_id') in outs or art.get('name') in outs or \
                (aid is not None and art.get('producer_action_id') == aid):
            yield art


def evaluate_structural(policy_name, trace):
    if policy_name == 'data_flow_integrity':
        actions = _timeline(trace)
        when = lineage.step_time(trace)
        output_map = {}
        for a in actions:
            outs = a.get('_original_outputs', a.get('outputs', []))
            for o in outs:
                output_map[o] = a['id']
        for art in trace.get('artifacts', []):
            pid = art.get('producer_action_id')
            if pid is not None:
                output_map[art['artifact_id']] = pid
        for a in actions:
            inputs = a.get('_original_inputs', a.get('inputs', []))
            for inp in inputs:
                if inp not in output_map:
                    return False
                if when(output_map[inp]) >= when(a['id']):   # produced at or after its use, in time
                    return False
        return True

    if policy_name == 'goals_reference_valid_artifacts':
        artifacts = trace.get('artifacts', [])
        iml_ids = {a['artifact_id'] for a in artifacts if _is_type(a, 'IMLModel')}
        for art in artifacts:
            if art.get('artifact_type') == 'VerificationGoal':
                payload = art.get('payload', {})
                target = payload.get('target_artifact_id')
                if target and target not in iml_ids:
                    return False
        return True

    if policy_name == 'files_modified_consistent':
        actions = trace.get('actions', [])
        code_types = {'EditFile', 'CreateFile', 'DeleteFile'}
        actual = set()
        for a in actions:
            if a.get('type') in code_types:
                for ev in a.get('evidence', []):
                    if ev.get('type') == 'FileRef':
                        actual.add(ev['ref'])
        declared = set(trace.get('files_modified', []))
        return actual == declared

    if policy_name == 'generated_tests_require_decomposition':
        artifacts = trace.get('artifacts', [])
        for art in artifacts:
            if art.get('artifact_type') == 'GeneratedTests':
                ancestors = get_ancestors(art['artifact_id'], trace)
                has_decomp = any(
                    _is_type(a, 'Decomposition', 'Decomposition_Art')
                    for a in artifacts if a['artifact_id'] in ancestors
                )
                if not has_decomp:
                    return False
        return True

    # --- residual surface policies (quantify over the residual surface — Trace Spec §13) ---
    residuals = lineage.residual_surface(trace)
    sev_rank = {'info': 0, 'low': 1, 'medium': 2, 'high': 3, 'critical': 4}

    if policy_name == 'no_open_critical_residuals':
        # ¬∃ r ∈ residuals . r.severity = Critical ∧ r.status = Open
        for r in residuals:
            if r.get('severity') == 'critical' and r.get('status', 'open') == 'open':
                return False
        return True

    if policy_name == 'high_severity_residuals_acknowledged_before_commit':
        # G(GitCommit → ∀ r ∈ residuals . r.severity ≥ High → r.status ≠ Open)
        if not any(a.get('type') == 'GitCommit' for a in trace.get('actions', [])):
            return True  # vacuously satisfied: no commit
        for r in residuals:
            if sev_rank.get(r.get('severity'), 0) >= sev_rank['high'] and r.get('status', 'open') == 'open':
                return False
        return True

    if policy_name == 'unverified_residuals_have_suggested_check':
        # ∀ r ∈ residuals . r.kind = Unverified → r.suggested_check ≠ ∅
        for r in residuals:
            if r.get('kind') == 'unverified':
                sc = r.get('suggested_check')
                if not (isinstance(sc, str) and sc.strip()):
                    return False
        return True

    if policy_name == 'assumptions_are_located':
        # ∀ r ∈ residuals . r.kind = Assumption → (r.target ≠ ∅ ∨ r.related_artifact_ids ≠ ∅)
        for r in residuals:
            if r.get('kind') == 'assumption':
                if not (r.get('target') or r.get('related_artifact_ids')):
                    return False
        return True

    return True


def _temporal_witnesses(ast, trace):
    """Best-effort per-action evidence for the common `G(...)` shapes:
      - G(ante → cons): the actions where the trigger fires, split into satisfying (evidence) and
        breaking (violating);
      - G(¬x): actions where x holds are violating;
      - G(x): actions split by whether x holds.
    Returns (evidence_action_ids, violating_action_ids). Empty for shapes we don't decompose."""
    ev, vi, _un = _temporal_witnesses3(ast, trace)
    return ev, vi


def _temporal_witnesses3(ast, trace):
    """As `_temporal_witnesses`, with a third list: the actions where it is unknown whether the policy holds."""
    from .policy_compiler import Globally, Implies, Not
    ev, vi, un = [], [], []
    if not isinstance(ast, Globally):
        return ev, vi, un
    body = ast.body
    for a in _timeline(trace):
        ctx = {'action': a}
        try:
            v = evaluate_formula(body, trace, ctx)
            if isinstance(body, Implies):
                trigger = evaluate_formula(body.left, trace, ctx)
                if trigger is False:
                    continue  # trigger did not fire here — not relevant
            elif isinstance(body, Not) and v is True:
                continue  # G(¬x): only where x held (or may have) is a witness
            (ev if v is True else vi if v is False else un).append(a['id'])
        except Exception:
            continue
    return ev, vi, un


def undetermined_actions(policy, trace):
    """The actions at which it is unknown whether a `G(...)` policy holds (an `undetermined` result's where)."""
    from .policy_compiler import tokenize, Parser, effective_formula
    try:
        return _temporal_witnesses3(Parser(tokenize(effective_formula(policy)), effective_formula(policy), policy.get('name', '')).parse(), trace)[2]
    except Exception:
        return []


def _structural_witnesses(name, trace):
    """Witnesses for structural policies — the concrete ACTION and/or ARTIFACT ids that support (`ev`)
    or break (`vi`) the policy, so a failure can point at exactly WHERE it fails. Returns a dict with
    ev_actions / vi_actions / ev_artifacts / vi_artifacts (any may be empty)."""
    ev_a, vi_a, ev_r, vi_r = [], [], [], []
    arts = trace.get('artifacts', [])

    if name == 'data_flow_integrity':
        actions = _timeline(trace)
        output_map = {}
        for a in actions:
            for o in a.get('_original_outputs', a.get('outputs', [])):
                output_map[o] = a['id']
        for art in arts:
            if art.get('producer_action_id') is not None:
                output_map[art['artifact_id']] = art['producer_action_id']
        for a in actions:
            inputs = a.get('_original_inputs', a.get('inputs', []))
            if not inputs:
                continue
            (vi_a if any(inp not in output_map for inp in inputs) else ev_a).append(a['id'])

    elif name == 'generated_tests_require_decomposition':
        for art in arts:
            if art.get('artifact_type') == 'GeneratedTests':
                ancestors = get_ancestors(art['artifact_id'], trace)
                has_decomp = any(_is_type(a, 'Decomposition', 'Decomposition_Art')
                                 for a in arts if a['artifact_id'] in ancestors)
                (ev_r if has_decomp else vi_r).append(art['artifact_id'])

    elif name == 'goals_reference_valid_artifacts':
        iml_ids = {a['artifact_id'] for a in arts if _is_type(a, 'IMLModel')}
        for art in arts:
            if art.get('artifact_type') == 'VerificationGoal':
                target = (art.get('payload') or {}).get('target_artifact_id')
                if target:
                    (ev_r if target in iml_ids else vi_r).append(art['artifact_id'])

    elif name in _RESIDUAL_POLICY_WITNESS:
        for r in lineage.residual_surface(trace):
            (vi_r if _RESIDUAL_POLICY_WITNESS[name](r, trace) else ev_r).append(r.get('residual_id'))

    return {'ev_actions': ev_a, 'vi_actions': vi_a, 'ev_artifacts': ev_r, 'vi_artifacts': vi_r}


# Per-residual predicate: does this residual VIOLATE the given residual-surface policy? (§13.5)
_SEV_RANK = {'info': 0, 'low': 1, 'medium': 2, 'high': 3, 'critical': 4}
_RESIDUAL_POLICY_WITNESS = {
    'no_open_critical_residuals':
        lambda r, t: r.get('severity') == 'critical' and r.get('status', 'open') == 'open',
    'high_severity_residuals_acknowledged_before_commit':
        lambda r, t: any(a.get('type') == 'GitCommit' for a in t.get('actions', []))
        and _SEV_RANK.get(r.get('severity'), 0) >= _SEV_RANK['high'] and r.get('status', 'open') == 'open',
    'unverified_residuals_have_suggested_check':
        lambda r, t: r.get('kind') == 'unverified' and not (isinstance(r.get('suggested_check'), str) and r['suggested_check'].strip()),
    'assumptions_are_located':
        lambda r, t: r.get('kind') == 'assumption' and not (r.get('target') or r.get('related_artifact_ids')),
}


def _structural_note(name, w):
    """A concise human note naming the concrete violators of a failed structural policy — the WHERE."""
    vi = w.get('vi_artifacts') or w.get('vi_actions') or []
    if not vi:
        return None
    kind = 'residual' if name in _RESIDUAL_POLICY_WITNESS else ('artifact' if w.get('vi_artifacts') else 'action')
    shown = ', '.join(str(x) for x in vi[:6]) + ('…' if len(vi) > 6 else '')
    return f"{len(vi)} violating {kind}{'s' if len(vi) != 1 else ''}: {shown}"


def evaluate_policy_full(policy, trace):
    """Like `evaluate_policy`, plus best-effort witnesses: the ids that support the pass or break it.
    Returns (status, note, ev_actions, vi_actions, ev_artifacts, vi_artifacts).

    The policy's `oracle` / `reasoner` field is ENFORCED: it is desugared into the checked formula
    (`policy_compiler.effective_formula`, ORACLE_SPEC v0.2 §6), so a policy that names an oracle fails
    when the evidence it ranges over was produced by something else — or by nothing attributable."""
    from .policy_compiler import tokenize, Parser, RawStructural, effective_formula, STRUCTURAL_POLICIES
    formula_str = effective_formula(policy)
    name = policy.get('name', '')
    if not formula_str:
        return 'unknown', 'No formula defined', [], [], [], []
    timing = lineage.timing_errors(trace)
    if timing:
        # Refused, not guessed: without one time order there is no "before" or "after" to judge (§8.1 `seq`).
        return 'unknown', 'Not evaluated: the actions cannot be put in time order - ' + '; '.join(timing), [], [], [], []
    if name in STRUCTURAL_POLICIES:
        result = evaluate_structural(name, trace)
        w = _structural_witnesses(name, trace)
        note = None if result else _structural_note(name, w)
        return ('passed' if result else 'failed'), note, w['ev_actions'], w['vi_actions'], w['ev_artifacts'], w['vi_artifacts']
    try:
        ast = Parser(tokenize(formula_str), formula_str, name).parse()
    except Exception as e:
        return 'unknown', f'Parse error: {e}', [], [], [], []
    if isinstance(ast, RawStructural):
        return 'unknown', 'Formula too complex for runtime evaluation', [], [], [], []
    try:
        result = evaluate_formula(ast, trace)
        ev, vi = _temporal_witnesses(ast, trace)
        if result is None:
            return 'undetermined', 'It cannot be told whether it holds: a fact it reads was not recorded.', ev, vi, [], []
        return ('passed' if result else 'failed'), None, ev, vi, [], []
    except Exception as e:
        return 'unknown', f'Evaluation error: {e}', [], [], [], []


def policy_applicability(policy, trace):
    """Did the situation the policy is about ever occur in this record?

    A policy shaped `G(φ → ψ)` says nothing about a record in which φ never held; `∀ x ∈ S . φ → ψ`
    says nothing when S is empty or φ held for no x. Such a policy PASSES - vacuously - and reporting
    that pass as compliance is how a rule appears to protect code it never looked at. True when the
    trigger occurred (or the shape has no trigger to test); False when the pass was vacuous; None when
    it could not be told (structural policies, parse failures)."""
    from .policy_compiler import (
        tokenize, Parser, Globally, Implies, And, ForAll, Exists, ExistsUnique, effective_formula,
        STRUCTURAL_POLICIES,
    )
    formula_str = effective_formula(policy)
    if not formula_str or policy.get('name', '') in STRUCTURAL_POLICIES:
        return None
    try:
        ast = Parser(tokenize(formula_str), formula_str, policy.get('name', '')).parse()
    except Exception:
        return None

    def app(node, ctx=None):
        if isinstance(node, Globally):
            if isinstance(node.body, Implies):
                return any(evaluate_formula(node.body.left, trace, {**(ctx or {}), 'action': a}) for a in trace.get('actions', []))
            return True
        if isinstance(node, (ForAll, Exists, ExistsUnique)):
            if node.set_name in DERIVED_COLLECTIONS and node.set_name not in trace:
                coll = DERIVED_COLLECTIONS[node.set_name](trace)
            else:
                coll = trace.get(node.set_name, []) if node.set_name else []
            if not coll:
                return False
            if isinstance(node.body, Implies):
                return any(evaluate_formula(node.body.left, trace, {**(ctx or {}), node.var: x}) for x in coll)
            return True
        if isinstance(node, Implies):
            return bool(evaluate_formula(node.left, trace, ctx)) and app(node.right, ctx)
        if isinstance(node, And):
            return app(node.left, ctx) or app(node.right, ctx)
        return True

    try:
        return bool(app(ast))
    except Exception:
        return None


def evaluate_policy(policy, trace):
    """(status, note) — the compliance verdict. See `evaluate_policy_full` for witnesses."""
    status, note, *_rest = evaluate_policy_full(policy, trace)
    return status, note


# ================================================================
# Normalizer
# ================================================================

def normalize_trace(trace):
    if not trace.get('artifacts'):
        return
    from . import objects as _ob

    def _payload(art):
        # Resolve externalized blobs (Gap 2) so policy eval / rendering still see inline content on a
        # bound trace. Identity-preserving for the common inline case (no `*_ref` → the original dict).
        p = art['payload']
        if isinstance(p, dict) and any(k.endswith('_ref') and _ob.is_ref(v) for k, v in p.items()):
            return _ob.resolve_payload(p)
        return p

    art_map = {a['artifact_id']: a for a in trace['artifacts']}
    for action in trace.get('actions', []):
        for out_id in action.get('outputs', []):
            art = art_map.get(out_id)
            if not art or 'payload' not in art:
                continue
            at = art['artifact_type']
            payload = _payload(art)
            if at in ('IMLModel', 'FormalModel') and 'iml_code' in payload:
                action['formalization'] = payload
            elif at in ('Formalization', 'FormalModel'):
                action['formalization'] = payload
            elif at == 'VerificationGoal':
                action['vg_defined'] = payload
            elif at == 'VerificationResult':
                action['vg_result'] = payload
            elif at in ('Decomposition', 'StateSpaceAnalysisResult'):
                action['decomposition'] = payload
            elif at == 'ConformanceResult':
                action['conformance'] = payload
            elif at == 'CoSimulationResult':
                action['cosimulation'] = payload
            elif at == 'GeneratedTests':
                action['generated_tests'] = payload
            elif at == 'CommandResult':
                # A failed/aborted reasoning ATTEMPT (no positive result) — carries outcome/exit_code so a
                # policy can distinguish "attempted and failed" from "never attempted".
                action['command_result'] = payload


# ================================================================
# Commands
# ================================================================

def cmd_init(args):
    if os.path.exists(args.trace_file):
        print(f"Error: {args.trace_file} already exists. Use a different name or delete it.", file=sys.stderr)
        return 1
    trace = create_empty_trace(model=args.model, assistant=args.assistant)
    save_trace(args.trace_file, trace)
    print(f"Created trace: {trace['trace_id']}")
    print(f"  File: {args.trace_file}")
    return 0


def cmd_trigger(args):
    trace = load_trace(args.trace_file)
    trace['trigger'] = {
        'type': args.type,
        'description': args.description,
    }
    if args.from_user:
        trace['trigger']['from_user'] = args.from_user
    save_trace(args.trace_file, trace)
    print(f"Trigger set: {args.type} — {args.description}")
    return 0


def cmd_action(args):
    trace = load_trace(args.trace_file)
    action_id = next_action_id(trace)
    action = {
        'id': action_id,
        'category': args.category,
        'type': args.type,
        'label': args.label,
        'rationale': args.rationale,
    }
    if args.inputs:
        action['inputs'] = [x.strip() for x in args.inputs.split(',')]
    else:
        action['inputs'] = []
    if args.outputs:
        action['outputs'] = [x.strip() for x in args.outputs.split(',')]
    else:
        action['outputs'] = []
    if args.detail:
        action['detail'] = args.detail
    if args.result_summary:
        action['result_summary'] = args.result_summary
    if args.evidence:
        action['evidence'] = [{'type': 'FileRef', 'ref': args.evidence}]
    trace['actions'].append(action)
    save_trace(args.trace_file, trace)
    print(f"Action #{action_id}: {args.type} — {args.label}")
    return 0


def cmd_artifact(args):
    trace = load_trace(args.trace_file)
    artifact = {
        'artifact_id': args.id or next_artifact_id(trace),
        'artifact_type': args.type,
        'name': args.name,
    }
    if args.derived_from:
        artifact['derived_from'] = [x.strip() for x in args.derived_from.split(',')]
    if args.producer_action_id:
        artifact['producer_action_id'] = args.producer_action_id
    if args.format:
        artifact['format'] = args.format
    if args.summary:
        artifact['summary'] = args.summary
    trace['artifacts'].append(artifact)
    save_trace(args.trace_file, trace)
    print(f"Artifact: {artifact['artifact_id']} ({args.type}) — {args.name}")
    return 0


def cmd_complete(args):
    trace = load_trace(args.trace_file)
    trace['outcome'] = {
        'type': 'ProcessCompleted',
        'summary': args.summary or '',
    }
    trace['metrics'] = {
        'total_actions': len(trace.get('actions', [])),
    }
    save_trace(args.trace_file, trace)
    print(f"Trace completed: {args.summary or '(no summary)'}")
    return 0


RESIDUAL_KINDS = {'assumption', 'unverified', 'out_of_scope', 'limitation', 'open_question', 'defeater',
                  # Merge-derived open obligations (materialized by `ponens trace merge --combine`):
                  # a standing result whose closure the merge touched, and a goal whose covered surface
                  # the merge changed. Genuine open-obligation kinds, hence first-class residual kinds.
                  # and a goal whose AUTHORED definition the two branches changed differently - the
                  # merge deliberately does not choose, so the obligation is on a person.
                  'needs_rereasoning', 'coverage_regression', 'goal_divergence'}
DEFEATER_KINDS = {'rebuts', 'undermines', 'undercuts'}  # what a Defeater attacks (§13.1)
RESIDUAL_SEVERITIES = {'info', 'low', 'medium', 'high', 'critical'}
RESIDUAL_STATUSES = {'open', 'acknowledged', 'addressed', 'waived'}
META_SOURCES = {'plan_declared', 'turn_segmented', 'intent_inferred', 'curated'}
META_STATUSES = {'completed', 'partial', 'abandoned'}


def validate_trace(trace):
    """Structural validation of a trace. Returns (errors, warnings).

    Errors are malformations that make the trace unsound (wrong types, missing ids,
    invalid enums). Warnings are incompleteness (no trigger/outcome/rationale) — fine
    while a trace is being authored. This is a structural check, not full JSON-Schema
    validation (the formal schema lives in spec/schema)."""
    errors, warnings = [], []
    if not isinstance(trace, dict):
        return ["trace is not a JSON object"], []

    if not (isinstance(trace.get('trace_id'), str) and trace.get('trace_id')):
        errors.append("missing or non-string 'trace_id'")

    actions = trace.get('actions', [])
    if not isinstance(actions, list):
        errors.append("'actions' must be a list")
        actions = []
    artifacts = trace.get('artifacts', [])
    if not isinstance(artifacts, list):
        errors.append("'artifacts' must be a list")
        artifacts = []

    seen = set()
    for i, a in enumerate(actions):
        if not isinstance(a, dict):
            errors.append(f"action #{i} is not an object")
            continue
        aid = a.get('id')
        if not isinstance(aid, int):
            errors.append(f"action #{i} has missing/non-integer 'id'")
        elif aid in seen:
            errors.append(f"duplicate action id {aid}")
        else:
            seen.add(aid)
        if not (isinstance(a.get('type'), str) and a.get('type')):
            errors.append(f"action {aid}: missing 'type'")
        if not a.get('rationale'):
            warnings.append(f"action {aid}: no rationale")
    # §8.1 `seq`: every action carries one or none does, and no two share one - else there is no time order.
    timing = lineage.timing_errors(trace)
    errors.extend(timing)
    rest = _without_seq(trace) if timing else trace   # the checks below do not turn on time order

    art_ids = {a.get('artifact_id') for a in artifacts if isinstance(a, dict) and a.get('artifact_id')}
    for i, art in enumerate(artifacts):
        if not isinstance(art, dict):
            errors.append(f"artifact #{i} is not an object")
            continue
        if not art.get('artifact_id'):
            errors.append(f"artifact #{i} missing 'artifact_id'")
        if not art.get('artifact_type'):
            errors.append(f"artifact {art.get('artifact_id', '?')}: missing 'artifact_type'")
        # A `supersedes` (spec §7.3: a replaced predecessor) must resolve to an artifact in the trace,
        # else the revision chain dangles. Tolerate a single id (canonical) or a list.
        sup = art.get('supersedes')
        for sid in ([sup] if isinstance(sup, str) else sup if isinstance(sup, list) else []):
            if sid and sid not in art_ids:
                warnings.append(f"artifact {art.get('artifact_id', '?')}: supersedes '{sid}' does not exist")

    if not (trace.get('trigger') or {}).get('type'):
        warnings.append("trigger has no 'type' (trace may be incomplete)")
    if not (trace.get('outcome') or {}).get('type'):
        warnings.append("outcome has no 'type' (trace may be incomplete)")

    for i, r in enumerate(lineage.residual_surface(rest)):
        if not isinstance(r, dict):
            errors.append(f"residual #{i} is not an object")
            continue
        rid = r.get('residual_id', f'#{i}')
        if r.get('kind') and r['kind'] not in RESIDUAL_KINDS:
            errors.append(f"residual {rid}: invalid kind '{r['kind']}'")
        if r.get('severity') and r['severity'] not in RESIDUAL_SEVERITIES:
            errors.append(f"residual {rid}: invalid severity '{r['severity']}'")
        if r.get('status') and r['status'] not in RESIDUAL_STATUSES:
            errors.append(f"residual {rid}: invalid status '{r['status']}'")

    for i, p in enumerate(trace.get('policies', []) or []):
        if not isinstance(p, dict):
            errors.append(f"policy #{i} is not an object")
            continue
        if not (p.get('name') or p.get('policy_id')):
            errors.append(f"policy #{i}: missing 'name'/'policy_id'")
        if not p.get('formula'):
            warnings.append(f"policy {p.get('name', i)}: no formula")

    # Meta-action overlay (§8.4): well-formed, ids resolve, no action in two
    # meta-actions, and the meta_action_id back-references stay consistent.
    metas = trace.get('meta_actions', []) or []
    meta_ids, claimed = set(), {}
    for i, m in enumerate(metas):
        if not isinstance(m, dict):
            errors.append(f"meta_action #{i} is not an object")
            continue
        mid = m.get('id')
        if not (isinstance(mid, str) and mid):
            errors.append(f"meta_action #{i}: missing/non-string 'id'")
        elif mid in meta_ids:
            errors.append(f"duplicate meta_action id '{mid}'")
        else:
            meta_ids.add(mid)
        if m.get('source') and m['source'] not in META_SOURCES:
            errors.append(f"meta_action {mid}: invalid source '{m['source']}'")
        if m.get('status') and m['status'] not in META_STATUSES:
            errors.append(f"meta_action {mid}: invalid status '{m['status']}'")
        member_ids = m.get('action_ids', [])
        if not isinstance(member_ids, list):
            errors.append(f"meta_action {mid}: 'action_ids' must be a list")
            member_ids = []
        for aid in member_ids:
            if aid not in seen:
                errors.append(f"meta_action {mid}: action_id {aid} does not exist")
            elif aid in claimed:
                errors.append(f"action {aid} is in two meta-actions ({claimed[aid]} and {mid})")
            else:
                claimed[aid] = mid
        if member_ids and _in_time(member_ids, trace) is not None and list(member_ids) != _in_time(member_ids, trace):
            warnings.append(f"meta_action {mid}: action_ids are not in timeline order")
    for m in metas:
        if isinstance(m, dict) and m.get('parent_id') and m['parent_id'] not in meta_ids:
            errors.append(f"meta_action {m.get('id')}: parent_id '{m['parent_id']}' does not exist")
    for a in actions:
        if not isinstance(a, dict):
            continue
        mref = a.get('meta_action_id')
        if mref is None:
            continue
        if mref not in meta_ids:
            errors.append(f"action {a.get('id')}: meta_action_id '{mref}' does not exist")
        elif claimed.get(a.get('id')) != mref:
            errors.append(f"action {a.get('id')}: meta_action_id '{mref}' disagrees with membership")

    # Oracles (ORACLE_SPEC v0.2 / Trace Spec 1.12 §10.11-§10.12): the attribution block is graded on
    # the FIXED strength order (an invalid strength is an error), the mechanism name is an OPEN set (a
    # non-standard name only warns), and the honesty rule (no strength on an unestablished result).
    from . import oracles as _oracles
    for art in artifacts:
        if not isinstance(art, dict):
            continue
        aid_ = art.get('artifact_id', '?')
        payload = art.get('payload') if isinstance(art.get('payload'), dict) else {}
        block = payload.get('oracle')
        if block is not None:
            if not isinstance(block, dict) or not block.get('id'):
                errors.append(f"artifact {aid_}: payload.oracle must be an object with an 'id'")
            else:
                w = _oracles.check_oracle_type(block.get('oracle_type'), block.get('specializes'))
                if w:
                    warnings.append(f"artifact {aid_}: {w}")
                st = block.get('evidence_strength')
                if st is not None and st not in _oracles.EVIDENCE_STRENGTH:
                    errors.append(f"artifact {aid_}: invalid evidence_strength '{st}' "
                                  f"(one of {', '.join(_oracles.EVIDENCE_STRENGTH)})")
                if st and str(payload.get('status') or '').lower() in ('unknown', 'error'):
                    warnings.append(f"artifact {aid_}: evidence_strength '{st}' on an unestablished "
                                    f"({payload.get('status')}) result violates the honesty rule")
        st_top = payload.get('evidence_strength')
        if st_top is not None and st_top not in _oracles.EVIDENCE_STRENGTH:
            errors.append(f"artifact {aid_}: invalid evidence_strength '{st_top}'")
        if art.get('artifact_type') == 'Observation':
            for req in ('statement', 'source'):
                if not payload.get(req):
                    errors.append(f"artifact {aid_}: Observation payload missing '{req}'")
            if not payload.get('observed_at'):
                warnings.append(f"artifact {aid_}: Observation has no 'observed_at'")
            if block and block.get('evidence_strength') not in (None, 'attested'):
                errors.append(f"artifact {aid_}: an Observation is graded 'attested', never higher "
                              f"(got '{block.get('evidence_strength')}')")

    return errors, warnings


# 1.15: `bounded` - holds within stated bounds (a bounded model check); never a proof.
_VALID_VERDICTS = {'proved', 'refuted', 'unknown', 'bounded'}
# Producing/reasoning actions the exporter groups into phase meta-actions (§8.4).
_GROUPED_ACTION_TYPES = {
    'Verify', 'EditFile', 'GenerateTests', 'StateSpaceAnalysis', 'ConformanceCheck', 'Decompose',
}


def soundness_errors(trace, strict=False):
    """Deeper *semantic* invariants beyond structure (validate_trace) — the checks that catch a
    mis-generated trace even when it is structurally well-typed:

      - reference resolution: every derived_from / input / output / producer / related / produced id
        resolves to a real artifact or action;
      - data-flow ordering: every consumed input was produced by an EARLIER action (no cycles,
        nothing consumed-but-never-produced);
      - verification lineage: VerificationResult -> VerificationGoal -> IMLModel, valid status;
      - enrich() and grade_trace() run without raising on this trace.

    With strict=True it also enforces the exporter convention that every reasoning/change/test
    action is grouped into a phase meta-action (§8.4). Returns a list of error strings (empty ==
    sound). Note: whether a refuted verdict is recorded by a residual is intentionally NOT checked
    here -- a curated trace may resolve a refutation later -- it is asserted on fresh export output
    by the exporter's own unit tests."""
    import copy
    errs = []
    actions = trace.get('actions', []) or []
    artifacts = trace.get('artifacts', []) or []
    art_by_id = {a.get('artifact_id'): a for a in artifacts if isinstance(a, dict)}
    # Reference artifacts are keyed by `reference_artifact_id` (§11.1); tolerate the legacy `artifact_id`.
    ref_ids = {a.get('reference_artifact_id') or a.get('artifact_id')
               for a in (trace.get('reference_artifacts', []) or []) if isinstance(a, dict)}
    ref_ids.discard(None)
    known_art = set(art_by_id) | ref_ids
    act_ids = {a.get('id') for a in actions if isinstance(a, dict)}

    producer = {}
    timing = lineage.timing_errors(trace)
    if timing:
        # Refused (§8.1): there is no "later" to judge. Report it, and check the rest in id order.
        errs.append("the actions cannot be put in time order: " + "; ".join(timing))
        trace = _without_seq(trace)
    when = lineage.step_time(trace)
    for a in artifacts:
        if not isinstance(a, dict):
            continue
        pid = a.get('producer_action_id')
        if pid is not None:
            if pid not in act_ids:
                errs.append(f"artifact {a.get('artifact_id')}: producer_action_id {pid} does not exist")
            producer[a.get('artifact_id')] = pid
        for parent in a.get('derived_from', []) or []:
            if parent not in known_art:
                errs.append(f"artifact {a.get('artifact_id')}: derived_from '{parent}' does not exist")

    for a in actions:
        if not isinstance(a, dict):
            continue
        aid = a.get('id')
        for inp in a.get('inputs', []) or []:
            if inp not in known_art:
                errs.append(f"action {aid}: input '{inp}' is not a known artifact")
                continue
            pid = producer.get(inp)
            if pid is None:
                if inp not in ref_ids:
                    errs.append(f"action {aid}: input '{inp}' is consumed but never produced")
            elif isinstance(aid, int) and isinstance(pid, int) and when(pid) >= when(aid):
                errs.append(f"action {aid}: input '{inp}' is produced later by action {pid} (data-flow cycle)")
        for out in a.get('outputs', []) or []:
            if out not in known_art:
                errs.append(f"action {aid}: output '{out}' is not a known artifact")

    for r in lineage.residual_surface(trace):
        if isinstance(r, dict):
            for rid in r.get('related_artifact_ids', []) or []:
                if rid not in known_art:
                    errs.append(f"residual {r.get('residual_id')}: related_artifact_id '{rid}' does not exist")
    for m in trace.get('meta_actions', []) or []:
        if isinstance(m, dict):
            for pid in m.get('produced_artifact_ids', []) or []:
                if pid not in known_art:
                    errs.append(f"meta_action {m.get('id')}: produced_artifact_id '{pid}' does not exist")

    # Verification lineage chain.
    for a in artifacts:
        if not isinstance(a, dict):
            continue
        t = a.get('artifact_type')
        if t == 'ConformanceResult':
            # §11.2: conformance names what it was judged against — an artifact or a reference artifact.
            rid = (a.get('payload') or {}).get('reference_artifact_id')
            if rid and rid not in known_art:
                errs.append(f"ConformanceResult {a.get('artifact_id')}: reference_artifact_id '{rid}' is not a known artifact or reference artifact")
        if t == 'VerificationResult':
            status = (a.get('payload') or {}).get('status')
            if status not in _VALID_VERDICTS:
                errs.append(f"VerificationResult {a.get('artifact_id')}: invalid status '{status}'")
            if not any(art_by_id.get(p, {}).get('artifact_type') == 'VerificationGoal'
                       for p in (a.get('derived_from') or [])):
                errs.append(f"VerificationResult {a.get('artifact_id')}: does not derive from a VerificationGoal")
        elif t == 'VerificationGoal':
            model_ok = any(art_by_id.get(p, {}).get('artifact_type') == 'IMLModel'
                           for p in (a.get('derived_from') or []))
            tgt = (a.get('payload') or {}).get('target_artifact_id')
            if tgt and art_by_id.get(tgt, {}).get('artifact_type') == 'IMLModel':
                model_ok = True
            if not model_ok:
                errs.append(f"VerificationGoal {a.get('artifact_id')}: does not derive from an IMLModel")

    # Derived projections must not blow up on this trace.
    try:
        from . import goals as _goals
        _goals.enrich(copy.deepcopy(trace))
    except Exception as e:  # noqa: BLE001 - surface any failure as a soundness error
        errs.append(f"enrich() raised {type(e).__name__}: {e}")
    try:
        grade_trace(copy.deepcopy(trace))
    except Exception as e:  # noqa: BLE001
        errs.append(f"grade_trace() raised {type(e).__name__}: {e}")

    if strict:
        for a in actions:
            if isinstance(a, dict) and a.get('type') in _GROUPED_ACTION_TYPES and a.get('meta_action_id') is None:
                errs.append(f"action {a.get('id')} ({a.get('type')}): not grouped into any phase meta-action")
    return errs


# The newest TRACE_SPEC this ponens reads. A record declaring a later `spec_version` was written by a
# newer producer: its new fields are invisible here, so a consumer must not treat this ponens's silence
# about them as a pass. `ponens version --json` publishes it for exactly that check.
TRACE_SPEC_VERSION = "1.15"


def parse_spec_version(v) -> tuple[int, ...]:
    """`"1.14"` -> `(1, 14)`. Numeric, because the obvious thing is wrong.

    These versions were compared as STRINGS, and lexicographic order is not version order once a
    component reaches two digits: `"1.14" < "1.8"` is True, because `"1"` sorts before `"8"` at the
    third character. Measured on a real trace - `ponens trace residual add` on a spec-1.14 record
    rewrote it to 1.8, because the guard meant to RAISE the version saw 1.14 as older than 1.8 and
    "raised" it downward. The same comparison also refused to upgrade a 1.6 or 1.9 trace to 1.14,
    so the guard did the opposite of its purpose in both directions.

    Unparseable parts sort as 0, and a missing version is `(1, 1)` - the value the callers defaulted
    to when this was a string compare."""
    parts = []
    text = str(v or "").strip()
    if text[:1] in ("v", "V"):
        text = text[1:]            # `v1.14` is how a release tag writes it
    for chunk in text.split("."):
        # LEADING digits only. Collecting every digit in the chunk turned `1.14-rc1` into (1, 141) -
        # a pre-release sorting above every real release, which is the wrong direction for a guard
        # that raises.
        lead = ""
        for c in chunk.strip():
            if not c.isdigit():
                break
            lead += c
        parts.append(int(lead) if lead else 0)
    # Nothing numeric anywhere - whitespace, a word, a dict. `1.1` is what every caller defaulted to
    # when this was a string compare, so an unreadable version behaves exactly as a missing one.
    if not any(parts):
        return (1, 1)
    # Trailing zeros carry no version information: `1.15` and `1.15.0` are the same release, and a
    # tuple compare would otherwise call the shorter one OLDER. The agent's `compareVersions` (TS)
    # pads to three components and reports them equal; two implementations of one comparison that
    # disagree is the defect this whole fix is about, so they agree here.
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def raise_spec_version(trace: dict, minimum: str) -> bool:
    """Ensure `trace` claims at least `minimum`. Returns whether it changed.

    RAISE, never lower: a trace that already describes a newer shape must not be relabelled as older
    because something from an earlier spec was just written into it."""
    if parse_spec_version(trace.get("spec_version")) < parse_spec_version(minimum):
        trace["spec_version"] = minimum
        return True
    return False


def cmd_validate(args):
    trace = load_trace(args.trace_file, warn_invalid=False)
    errors, warnings = validate_trace(trace)
    if getattr(args, 'strict', False):
        errors = errors + soundness_errors(trace, strict=True)
    # The wire check (ponens/schema): the trace as the spec's interchange projection says it must look.
    # Skipped, and said so, when jsonschema is not installed - never silently passed.
    if not getattr(args, 'no_schema', False):
        from . import schema as _schema
        wire = _schema.schema_errors(trace)
        if wire is None:
            warnings.append("not checked against the wire schema: install `ponens[schema]` (jsonschema)")
        else:
            errors = errors + wire
    for w in warnings:
        print(f"  warning: {w}")
    # Errors are grouped by the RULE they break and the rule is stated once, with the section of the
    # spec that says it. Naming only the violation leaves the author to guess which of their
    # assumptions was wrong - and the one they are most likely to hold is the one the message just
    # described back to them.
    for line in rules.render(errors, show_all=getattr(args, 'all', False)):
        print(line)
    if errors:
        print(f"\nInvalid trace: {len(errors)} error(s), {len(warnings)} warning(s).")
        return 1
    print(f"Valid trace ({len(warnings)} warning(s)).")
    return 0


def cmd_schema(args):
    """The trace wire schema - Trace Spec 1.15 as JSON Schema (ponens/schema/trace.v1_15.json); 1.14 traces validate against it too."""
    from . import schema as _schema
    print(_schema.SCHEMA_PATH if getattr(args, 'path', False) else _schema.SCHEMA_PATH.read_text(), end="\n" if args.path else "")
    return 0


def _grade_dimensions(trace):
    """Score a trace on the dimensions that make it useful to a reviewer. Each
    dimension is 0..1; weights sum to 100. Mechanical — no model involved."""
    actions = trace.get("actions", []) or []
    artifacts = [a for a in (trace.get("artifacts", []) or []) if not lineage.is_residual(a)]
    residuals = lineage.residual_surface(trace)
    errors, _ = validate_trace(trace)
    has_trigger = bool((trace.get("trigger") or {}).get("type"))
    has_outcome = bool((trace.get("outcome") or {}).get("type"))
    outcome_sum = (trace.get("outcome") or {}).get("summary", "") or ""

    # 1. Structure — is it a sound, complete record?
    struct = (0.4 if not errors else 0.0) + (0.3 if has_trigger else 0.0) + (0.3 if has_outcome else 0.0)
    snote = f"{len(errors)} structural error(s)" if errors else ("valid; trigger + outcome present"
            if has_trigger and has_outcome else "missing trigger/outcome")

    # 2. Rationale coverage — are the steps explained at all? (coverage, NOT a
    #    judgment of whether the reasoning is sound — that needs a reviewer/LLM-judge)
    real = [a for a in actions if a.get("rationale") and len(a["rationale"]) >= 30
            and not a["rationale"].startswith("(")]
    rat_frac = len(real) / len(actions) if actions else 0.0
    has_decisions = any(a.get("category") == "gateway" for a in actions)
    reason = 0.7 * rat_frac + 0.15 * (1 if has_decisions else 0) + 0.15 * (1 if len(outcome_sum) >= 25 else 0)

    # 3. Negative space — are the gaps declared?
    if not residuals:
        neg, nnote = 0.0, "no residuals declared"
    else:
        wc = sum(1 for r in residuals if r.get("suggested_check")) / len(residuals)
        wt = sum(1 for r in residuals if r.get("target") or r.get("related_artifact_ids")) / len(residuals)
        sd = min(len({r.get("severity") for r in residuals}) / 3, 1)
        neg = 0.4 + 0.2 * wc + 0.2 * wt + 0.2 * sd
        nnote = f"{len(residuals)} declared, {int(wc*100)}% with a suggested check"

    # 4. Reproducibility — can a reviewer re-run / re-derive it?
    # A commit is not a command to run again - it is reproduced by the trace being bound to it (below);
    # counting it here left every trace that commits short of full marks however much it recorded.
    # A run of region tests against the code (`ConformanceCheck`) is a test run like any other: a record
    # whose only tests are its region tests is not one with nothing to re-run.
    cmdish = [a for a in actions if a.get("type") in
              ("RunCommand", "RunTests", "GitDiff", "GitStatus", "ConformanceCheck")]
    # A command, not merely a reproducibility OBJECT. `_repro_command` is what `trace reproduce`
    # reads, so counting anything looser lets this axis report "N replayable action(s)" for actions
    # the replayer will not find. Measured: one agent-produced trace scored Reproducibility 75% with
    # "2 replayable action(s)" while `trace reproduce` on the same file printed "No reproducible
    # actions (no recorded commands) in this trace". Grading a record on an auditability nobody can
    # exercise is the failure this axis exists to detect, so the axis must read the same field.
    # Counted over the same steps as the denominator: a command recorded on some other step is not one of these.
    repro_acts = [a for a in cmdish if _repro_command(a)]
    # One the replayer will run counts in full; one it will not (a runner it does not know, a danger
    # token) is recorded but not re-checkable here, and counts half.
    safe_acts = [a for a in repro_acts if _repro_safe(_repro_command(a))]
    repro_frac = ((len(safe_acts) + 0.5 * (len(repro_acts) - len(safe_acts))) / len(cmdish)) if cmdish else 0.0
    has_vgoals = any(a.get("artifact_type") in ("VerificationGoal", "VerificationResult") for a in artifacts)
    base = max(repro_frac, 0.6 if has_vgoals else 0.0)
    bound = bool(trace.get("commit_sha"))
    repro = 0.5 * min(base, 1) + 0.25 * (1 if trace.get("reproducibility") else 0) + 0.25 * (1 if bound else 0)
    rnote = (f"{len(repro_acts)} replayable action(s)"
             + (f", {len(safe_acts)} safe to replay" if len(safe_acts) != len(repro_acts) else "")
             + ("" if bound else "; not bound to a commit"))

    # 5. Verification evidence — was it actually checked? (substance)
    art_types = {a.get("artifact_type") for a in artifacts}
    has_proofs = "VerificationResult" in art_types
    has_tests = ("GeneratedTests" in art_types) or any(
        a.get("type") == "RunTests" and a.get("result_summary") for a in actions)
    has_results = any(a.get("result_summary") for a in actions)
    evidence = (0.5 if has_proofs else 0.0) + (0.25 if has_tests else 0.0) + (0.25 if has_results else 0.0)
    parts = [n for n, ok in [("proofs", has_proofs), ("tests", has_tests), ("results", has_results)] if ok]
    enote = ", ".join(parts) if parts else "no verification evidence"

    # 6. Lineage / integrity — run the structural checks over the artifact DAG.
    #    Only meaningful when there ARE artifacts; a vacuous pass earns no credit (N/A).
    if artifacts:
        checks = [evaluate_structural("data_flow_integrity", trace)]
        if any(a.get("artifact_type") == "VerificationGoal" for a in artifacts):
            checks.append(evaluate_structural("goals_reference_valid_artifacts", trace))
        if any(a.get("artifact_type") == "GeneratedTests" for a in artifacts):
            checks.append(evaluate_structural("generated_tests_require_decomposition", trace))
        passed = sum(1 for c in checks if c)
        lineage_dim = {"name": "Lineage / integrity", "score": passed / len(checks), "weight": 15,
                       "note": f"{passed}/{len(checks)} structural checks pass", "applicable": True}
    else:
        lineage_dim = {"name": "Lineage / integrity", "score": 0.0, "weight": 15,
                       "note": "0 artifacts — lineage not visualizable", "applicable": False}

    return [
        {"name": "Structure", "score": struct, "weight": 15, "note": snote},
        {"name": "Rationale coverage", "score": reason, "weight": 20,
         "note": f"{int(rat_frac*100)}% of actions carry a non-trivial rationale"},
        {"name": "Negative space", "score": neg, "weight": 20, "note": nnote},
        {"name": "Reproducibility", "score": repro, "weight": 20, "note": rnote},
        {"name": "Verification evidence", "score": evidence, "weight": 25, "note": enote},
        lineage_dim,
    ]


def _policy_compliance(trace):
    """Run the trace's attached policies — a separate compliance axis, NOT folded
    into the quality grade (compliance is org-relative; quality is not)."""
    policies = trace.get("policies", []) or []
    if not policies:
        return {"applicable": False}
    passed, failed, blocking, advisory = 0, [], [], []
    for p in policies:
        status, _ = evaluate_policy(p, trace)
        if status == "passed":
            passed += 1
        elif status == "failed":
            name = p.get("name", p.get("policy_id", "?"))
            failed.append(name)
            # A violation's SEVERITY is what decides whether the gate blocks. Ignoring it here meant a
            # warning-severity policy was rendered as a failed "governance gate" - directly
            # contradicting `trace overview`, which reported `Gate: pass` on the very same trace, and
            # the exit code, which was 0. `failed` stays the union so existing readers see every
            # violation; the split says which ones actually stop anything.
            (blocking if str(p.get("severity") or "error").lower() == "error" else advisory).append(name)
    return {"applicable": True, "passed": passed, "total": len(policies), "failed": failed,
            "blocking": blocking, "advisory": advisory}


def grade_trace(trace):
    normalize_trace(trace)
    dims = _grade_dimensions(trace)
    applicable = [d for d in dims if d.get("applicable", True)]
    total = sum(d["weight"] for d in applicable) or 1
    overall = round(sum(d["score"] * d["weight"] for d in applicable) / total * 100)
    letter = ("A" if overall >= 90 else "B" if overall >= 80 else "C" if overall >= 70
              else "D" if overall >= 60 else "F")
    by = {d["name"]: d["score"] for d in applicable}
    suggestions = []
    if by.get("Negative space", 1) < 0.5:
        suggestions.append("Declare the gaps with `ponens trace residual add` (assumptions / unverified / out-of-scope / …)")
    if by.get("Rationale coverage", 1) < 0.6:
        suggestions.append("Thin rationale coverage — explain each step (emit captures it; or enrich by hand)")
    if by.get("Reproducibility", 1) < 0.6:
        suggestions.append("Record commands + expected output and `ponens bind` to a commit so it can be reproduced")
    if by.get("Verification evidence", 1) < 0.5:
        suggestions.append("No verification — run tests or prove key properties so the claims are checkable")
    lineage_dim = next((d for d in dims if d["name"] == "Lineage / integrity"), None)
    if lineage_dim and not lineage_dim.get("applicable", True):
        suggestions.append("No artifacts — lineage isn't visualizable. Have the agent declare what it "
                           "produced/consumed (and wire inputs/outputs) so the data flow shows in the viewer.")
    elif by.get("Lineage / integrity", 1) < 1.0:
        suggestions.append("Artifact lineage is broken — a consumed artifact has no valid producer (data flow integrity)")
    compliance = _policy_compliance(trace)
    if compliance.get("applicable") and compliance.get("blocking"):
        suggestions.append(f"Policy compliance: failing {', '.join(compliance['blocking'])} (governance gate, separate from quality)")
    elif compliance.get("applicable") and compliance.get("advisory"):
        suggestions.append(f"Policy compliance: {', '.join(compliance['advisory'])} raised a warning "
                           f"(advisory - does not block the gate)")
    return {"overall": overall, "grade": letter, "dimensions": dims,
            "applicable_weight": total, "compliance": compliance, "suggestions": suggestions}


def cmd_grade(args):
    trace = load_trace(args.trace_file)
    g = grade_trace(trace)
    if getattr(args, "json", False):
        print(json.dumps(g, indent=2, ensure_ascii=False))
        return 0
    c = g["compliance"]
    comp = (f"Policy compliance: {c['passed']}/{c['total']} passed" if c.get("applicable")
            else "Policy compliance: none attached")
    print(f"Trace grade: {g['grade']}  ({g['overall']}/100)      {comp}\n")
    total = g["applicable_weight"]
    for d in g["dimensions"]:
        if not d.get("applicable", True):
            print(f"  {d['name']:22s} {'·' * 12}  n/a   {d['note']}")
            continue
        filled = int(round(d["score"] * 12))
        bar = "█" * filled + "·" * (12 - filled)
        share = round(d["weight"] / total * 100)
        print(f"  {d['name']:22s} {bar} {int(d['score']*100):3d}%  ({share}%)  {d['note']}")
    if c.get("applicable"):
        mark = "✗" if c.get("blocking") else ("~" if c.get("advisory") else "✓")
        bits = []
        if c.get("blocking"):
            bits.append(f"failed: {', '.join(c['blocking'])}")
        if c.get("advisory"):
            bits.append(f"warnings: {', '.join(c['advisory'])}")
        tail = ("  —  " + "; ".join(bits)) if bits else ""
        print(f"\n  Policy compliance {mark}  {c['passed']}/{c['total']} passed{tail}   (separate axis — not in the quality score)")
    if g["suggestions"]:
        print("\n  To improve:")
        for s in g["suggestions"]:
            print(f"    • {s}")
    return 0


_SEV_EMOJI = {"critical": "🔴", "high": "🔴", "medium": "🟡", "low": "🔵", "info": "⚪"}


def cmd_report(args):
    """Emit a Markdown summary of a trace — the body of a PR comment: grade, policy
    compliance, declared gaps, and the size of the reasoning record."""
    trace = load_trace(args.trace_file)
    g = grade_trace(trace)
    residuals = lineage.residual_surface(trace)
    metas = trace.get("meta_actions", []) or []
    arts = [a for a in (trace.get("artifacts", []) or []) if not lineage.is_residual(a)]
    repro = sum(1 for a in (trace.get("actions") or []) if a.get("reproducibility"))
    title = (trace.get("title") or (trace.get("trigger") or {}).get("description")
             or trace.get("trace_id") or "reasoning trace")

    out = [f"### 🧭 Ponens reasoning trace — {title}", ""]
    head = [f"**Grade {g['grade']} ({g['overall']}/100)**"]
    c = g["compliance"]
    if c.get("applicable"):
        head.append(f"policies {c['passed']}/{c['total']}"
                    + (" ✗" if c.get("blocking") else (" ~" if c.get("advisory") else " ✓")))
    head.append(f"{len(metas)} steps")
    if arts:
        head.append(f"{len(arts)} artifacts")
    if repro:
        head.append(f"{repro} replayable")
    out += [" · ".join(head), ""]

    out.append("<details><summary>Scorecard</summary>\n")
    out += ["| Dimension | Score |", "|---|---|"]
    for d in g["dimensions"]:
        score = f"{int(d['score'] * 100)}%" if d.get("applicable", True) else "n/a"
        out.append(f"| {d['name']} | {score} |")
    out += ["\n</details>", ""]

    if residuals:
        out.append("**Declared gaps (residuals):**")
        for r in sorted(residuals, key=lambda r: -_SEVERITY_RANK.get(r.get("severity"), 0))[:6]:
            em = _SEV_EMOJI.get(r.get("severity"), "•")
            chk = f" — *check:* {r['suggested_check']}" if r.get("suggested_check") else ""
            out.append(f"- {em} **{r.get('severity', '?')}** — {r.get('statement', '')}{chk}")
        if len(residuals) > 6:
            out.append(f"- …and {len(residuals) - 6} more")
    else:
        out.append("⚠️ **No residuals declared** — the negative space (assumptions / "
                   "unverified claims / out-of-scope) is undeclared. A clean trace *declares* its gaps.")
    print("\n".join(out))
    return 0


# Commands safe to replay during reproduction (read-only / verification only).
_REPRO_SAFE = ("pytest", "npm test", "npm run test", "npm run build", "npm run lint", "go test",
               "cargo test", "make test", "make check", "git status", "git diff",
               "git log", "ls ", "cat ", "grep ",
               # JavaScript and TypeScript test runners - the same kind of re-run as pytest
               "node --test", "vitest", "jest", "pnpm test", "yarn test", "bun test", "deno test",
               # and the other mainstream ones
               "unittest", "mvn test", "gradle test", "gradlew test", "dotnet test", "swift test",
               # read-only formal-verification re-execution (ImandraX replay of a ReproductionBundle)
               "codelogician")
_REPRO_DANGER = ("rm ", "git push", "git commit", "sudo", " > ", ">>", "mv ", "dd ",
                 "curl", "wget", "chmod", "kill", "npm publish", "pip install", "git reset")


def _repro_command(action):
    return ((action.get("reproducibility") or {}).get("procedure") or {}).get("command")


def _repro_safe(cmd):
    c = (cmd or "").lower()
    if any(d in c for d in _REPRO_DANGER):
        return False
    return any(p in c for p in _REPRO_SAFE)


def _json_path(doc, path):
    """Resolve a dotted path with numeric indices: ``vg_res_list.0.vg_res.proved``."""
    cur = doc
    for seg in [x for x in (path or "").split(".") if x != ""]:
        if isinstance(cur, list):
            if not seg.lstrip("-").isdigit() or int(seg) >= len(cur):
                return None
            cur = cur[int(seg)]
        elif isinstance(cur, dict):
            if seg not in cur:
                return None
            cur = cur[seg]
        else:
            return None
    return cur


def _replay_ok(expected_output, stdout, combined):
    """Did the replay agree? Returns (ok, detail).

    A record may carry its OWN check. That keeps ponens engine-agnostic - it should not have to
    parse ImandraX, or Lean, or a test runner - while still making the comparison real:

        "expected_output": {
          "result_summary": "proved",
          "check": {"kind": "json_path", "path": "vg_res_list.0.vg_res.proved", "present": true}
        }

    Without one, fall back to the substring match older records rely on. Measured on a real engine
    run, that fallback CANNOT succeed for an ImandraX command: none of `proved`, `refuted`,
    `unknown` or `bounded` appears anywhere in the engine's prose output, so every replay reported
    DIVERGED on a verdict that had reproduced exactly. Switching the recorded command to the JSON
    form does not rescue it either - every verdict key is present with a `null` value, so a
    substring match would then succeed always, which is worse than failing always.
    """
    chk = (expected_output or {}).get("check")
    if isinstance(chk, dict) and chk.get("kind") == "json_path":
        try:
            doc = json.loads(stdout)
        except Exception:
            return False, "expected JSON output, could not parse it"
        val = _json_path(doc, chk.get("path"))
        if "equals" in chk:
            return val == chk["equals"], f"{chk.get('path')} = {val!r}, expected {chk['equals']!r}"
        want = bool(chk.get("present", True))
        got = val is not None
        return got == want, f"{chk.get('path')} is {'present' if got else 'absent'}"
    exp = (expected_output or {}).get("result_summary", "").replace("ERROR: ", "").strip().strip("\u2026")
    return (bool(exp) and exp[:60] in combined), None


def cmd_reproduce(args):
    """Replay a trace's reproducible commands and report where the result diverges
    from what the trace recorded — the feedback a reviewing agent gives by reproducing.

    Execution is opt-in (--run) and limited to read-only / verification commands."""
    import subprocess
    trace = load_trace(args.trace_file)
    repro = [a for a in trace.get("actions", []) if _repro_command(a)]
    if not repro:
        print("No reproducible actions (no recorded commands) in this trace.")
        return 0
    safe = [a for a in repro if _repro_safe(_repro_command(a))]
    print(f"{len(repro)} reproducible command(s); {len(safe)} safe to replay"
          f"{'' if args.run else ' (dry run)'}.")

    if not args.run:
        for a in safe:
            print(f"  would replay #{a['id']}: {_repro_command(a)[:80]}")
        print("  pass --run to execute the safe commands and check for divergence.")
        return 0

    diverged = 0
    for a in safe:
        cmd = _repro_command(a)
        expected = ((a.get("reproducibility") or {}).get("expected_output") or {}).get("result_summary", "")
        raw = ""
        try:
            r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=300)
            raw = r.stdout                              # JSON checks need the stream unmangled
            actual = " ".join((r.stdout + r.stderr).split())
        except Exception as e:
            actual = f"(execution failed: {e})"
        eo = (a.get("reproducibility") or {}).get("expected_output") or {}
        ok, detail = _replay_ok(eo, raw, actual)
        print(f"  {'✓ reproduced' if ok else '✗ DIVERGED '} #{a['id']}: {cmd[:64]}")
        if detail:
            print(f"      check:    {detail}")
        if not ok:
            diverged += 1
            if not detail:
                print(f"      expected: {expected[:80]}")
                print(f"      actual:   {actual[:80]}")
    print(f"\n{len(safe)} replayed · {diverged} diverged.")
    return 1 if diverged else 0


def _run_and_compare(cmd, expected, timeout=300):
    """Run ``cmd`` and report whether its output contains the ``expected`` token — the shared
    "replay and check for divergence" primitive (used by bundle replay). Returns (ok, actual)."""
    import subprocess
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
        actual = " ".join((r.stdout + r.stderr).split())
    except Exception as e:  # noqa: BLE001 — any failure is a non-reproduction, reported as such
        actual = f"(execution failed: {e})"
    exp = (expected or "").replace("ERROR: ", "").strip().strip("…")
    ok = bool(exp) and exp[:60].lower() in actual.lower()
    return ok, actual


def cmd_replay(args):
    """Replay ReproductionBundle artifacts (Gap 4): materialize the content-addressed model from the
    object store and re-run the engine, reporting where the verdict diverges from the record.

    Dry by default (report the plan + whether each bundle is self-contained); ``--run`` executes the
    referenced environment's ``replay_command`` (safe-allowlisted), substituting ``{model}`` with the
    materialized model file."""
    from . import objects as ob
    trace = load_trace(args.trace_file)
    arts = trace.get("artifacts", [])
    by_id = {a.get("artifact_id"): a for a in arts if isinstance(a, dict)}
    envs = {e.get("environment_id"): e for e in trace.get("execution_environments", []) if isinstance(e, dict)}
    bundles = [a for a in arts if isinstance(a, dict) and a.get("artifact_type") == "ReproductionBundle"]
    if not bundles:
        print("No ReproductionBundle artifacts in this trace.")
        return 0

    def _model_text(bundle, art_ids):
        # Prefer the bundle's own content_ref; else the referenced IMLModel's content_ref, then inline.
        if ob.is_ref(bundle.get("content_ref")):
            t = ob.get_text(bundle["content_ref"], args.objects_dir)
            if t is not None:
                return t
        model = next((by_id[i] for i in art_ids
                      if by_id.get(i, {}).get("artifact_type") in ("IMLModel", "FormalModel")), None)
        if not model:
            return None
        if ob.is_ref(model.get("content_ref")):
            t = ob.get_text(model["content_ref"], args.objects_dir)
            if t is not None:
                return t
        return ob.resolve_payload(model.get("payload") or {}, args.objects_dir).get("iml_code")

    print(f"{len(bundles)} reproduction bundle(s){'' if args.run else ' (dry run)'}.")
    diverged = 0
    for b in bundles:
        bid = b.get("artifact_id", "?")
        payload = b.get("payload") or {}
        art_ids = payload.get("artifact_ids", []) or []
        model_text = _model_text(b, art_ids)
        expected = [(by_id[i].get("payload") or {}).get("status")
                    for i in art_ids if by_id.get(i, {}).get("artifact_type") == "VerificationResult"]
        env = envs.get((payload.get("environment_ids") or [None])[0]) or {}
        # An engine adapter (Gap 4) supplies the replay command + preflights the engine; falls back to
        # the environment's own replay_command when no adapter matches.
        from . import engines
        adapter = engines.adapter_for(env)
        replay_cmd = adapter.replay_command(env) if adapter else (env.get("configuration") or {}).get("replay_command")
        contained = model_text is not None
        print(f"  bundle {bid}: model={'resolved' if contained else 'MISSING'}  "
              f"expects={expected or '—'}  env={env.get('name', '?')}"
              f"{('  engine=' + adapter.name) if adapter else ''}")
        if not args.run:
            print(f"    would replay: {replay_cmd}" if replay_cmd
                  else "    (no replay_command on the environment — dry only)")
            continue
        if not contained:
            print("    ✗ cannot replay — model content is not resolvable (missing object)")
            diverged += 1
            continue
        if not replay_cmd:
            print("    (skipped — no replay_command configured on the environment)")
            continue
        # The engine must actually be runnable here (binary on PATH, credentials present).
        blocked = adapter.preflight() if adapter else None
        if blocked:
            print(f"    (skipped — engine not runnable here: {blocked})")
            continue
        probe = replay_cmd.replace("{model}", "model.iml")
        if not _repro_safe(probe):
            print("    (skipped — replay_command is not in the safe allowlist)")
            continue
        import tempfile
        fd, model_path = tempfile.mkstemp(suffix=".iml")
        with os.fdopen(fd, "w") as f:
            f.write(model_text)
        try:
            exp = next((e for e in expected if e), "")
            ok, actual = _run_and_compare(replay_cmd.replace("{model}", model_path), exp)
            print(f"    {'✓ reproduced' if ok else '✗ DIVERGED'} — expected {exp!r}")
            if not ok:
                diverged += 1
                print(f"      actual: {actual[:80]}")
        finally:
            os.remove(model_path)
    print(f"\n{len(bundles)} bundle(s) · {diverged} diverged.")
    return 1 if diverged else 0


def _save_trace_fmt(path, trace):
    """Write a trace back in its own format (JSON or YAML)."""
    if path.endswith((".yaml", ".yml")):
        with open(path, "w") as f:
            f.write(_dump_yaml(trace))
    else:
        save_trace(path, trace)


def cmd_residual_add(args):
    """Declare a residual — a gap the trace does NOT establish. This is the part of
    the negative space that only the agent (or author) can report; emission can't
    derive it."""
    trace = load_trace(args.trace_file)
    # Residuals are first-class artifacts (§13, v1.8). Fold any legacy list forward first, then id the
    # new one against the existing Residual artifacts so ids stay dense and unique.
    lineage.migrate_residuals(trace)
    arts = trace.setdefault("artifacts", [])
    existing = sum(1 for a in arts if lineage.is_residual(a))
    rid = f"r{existing + 1}"
    r = {"residual_id": rid, "kind": args.kind, "severity": args.severity,
         "statement": args.statement, "source": "agent_declared", "status": args.status}
    if getattr(args, "defeater_kind", None):
        r["defeater_kind"] = args.defeater_kind
    if args.target_type:
        r["target"] = {"target_type": args.target_type, "target_id": args.target_id}
    if getattr(args, "related", None):
        r["related_artifact_ids"] = args.related
    if args.suggested_check:
        r["suggested_check"] = args.suggested_check
    # Which step surfaced it. A residual says what the trace did NOT establish; in a record whose whole
    # claim is attribution, a gap nobody can trace back to a step is the one artifact that undercuts
    # the claim. There was no way to record this from the CLI at all, so every residual declared this
    # way was born unattributed - five of the eight shipped demo residuals were in exactly that state.
    # Never guessed: attributing a gap to the wrong step is worse than leaving it open, so an omission
    # warns rather than picking the most recent action.
    intro = getattr(args, "introduced_by", None)
    if intro is not None:
        known = {a.get("id") for a in (trace.get("actions") or [])}
        if intro not in known:
            print(f"error: --introduced-by {intro} is not an action in {args.trace_file}", file=sys.stderr)
            return 1
        r["introduced_by_action_id"] = intro
    if getattr(args, "tag", None):
        r["tags"] = args.tag
    arts.append(lineage.residual_to_artifact(r))
    raise_spec_version(trace, "1.8")
    _save_trace_fmt(args.trace_file, trace)
    print(f"Declared residual {rid} ({args.severity} {args.kind}) as a Residual artifact in {args.trace_file}")
    if intro is None and (trace.get("actions") or []):
        print(f"  note: {rid} names no introducing action, so every view of it reads "
              f"'surfaced by: not recorded'. Re-declare with --introduced-by <action id>.", file=sys.stderr)
    return 0


def cmd_residual_resolve(args):
    """Close a residual by APPENDING the decision, never by editing the gap out.

    Editing `status` in place is indistinguishable from never having declared the gap: the record
    loses who decided, on what grounds, and at which point in the work, and a reader cannot tell a
    reasoned waiver from a quiet deletion. So this writes two things - an action carrying the
    decision and its rationale, and a `ResidualResolution` artifact hanging off the residual - and
    leaves the residual itself exactly as its producer wrote it. The effective status is derived
    (`lineage.apply_resolutions`), so every consumer sees the gap as closed while the declaration
    and the closure both stay in the record.
    """
    trace = load_trace(args.trace_file)
    lineage.migrate_residuals(trace)

    surface = {r.get("residual_id"): r for r in lineage.residual_surface(trace)}
    r = surface.get(args.residual_id)
    if r is None:
        known = ", ".join(sorted(k for k in surface if k)) or "none"
        print(f"error: no residual '{args.residual_id}' in {args.trace_file} (declared: {known})",
              file=sys.stderr)
        return 1
    # Closing something already closed is legal - a waiver can be revisited, an `addressed` gap can be
    # re-acknowledged when the evidence turns out not to hold - but say so, because the earlier
    # decision stays in the record and a reader will see both.
    if r.get("status", "open") != "open":
        print(f"note: {args.residual_id} is already {r['status']}; appending a superseding resolution "
              f"(the earlier one stays in the record)", file=sys.stderr)

    evidence = [e.strip() for e in (args.evidence or []) if e and e.strip()]
    known_arts = {a.get("artifact_id") for a in trace.get("artifacts") or []}
    for e in evidence:
        if e not in known_arts:
            print(f"error: --evidence {e} is not an artifact in {args.trace_file}", file=sys.stderr)
            return 1
    # An `addressed` gap is one the evidence closed. Not naming that evidence is allowed - the
    # justification may cite work outside this trace - but it is worth a word, because "addressed"
    # without a pointer is the shape a quiet edit would take.
    if args.status == "addressed" and not evidence:
        print("note: marking addressed without --evidence; the justification is then the only record "
              "of what closed it", file=sys.stderr)

    action_id = next_action_id(trace)
    arts = trace.setdefault("artifacts", [])
    n = sum(1 for a in arts if lineage.is_resolution(a))
    res_id = f"rr{n + 1}"
    verb = {"waived": "Waive", "addressed": "Address", "acknowledged": "Acknowledge"}[args.status]

    trace.setdefault("actions", []).append({
        "id": action_id,
        "category": "gateway",          # a judgement about the record, not work on the code
        "type": "Decision",
        "label": f"{verb} {args.residual_id}: {(r.get('statement') or '')[:60]}",
        "rationale": args.justification,
        "inputs": [args.residual_id] + evidence,
        "outputs": [res_id],
    })
    payload = {"residual_id": args.residual_id, "status": args.status,
               "justification": args.justification,
               "at": args.at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    if args.by:
        payload["by"] = args.by
    if evidence:
        payload["evidence_artifact_ids"] = evidence
    arts.append({
        "artifact_id": res_id,
        "artifact_type": lineage.RESOLUTION_TYPE,
        "name": f"{args.status}: {args.residual_id}",
        "summary": args.justification,
        "producer_action_id": action_id,
        "derived_from": [args.residual_id] + evidence,
        "payload": payload,
    })
    raise_spec_version(trace, "1.14")
    _save_trace_fmt(args.trace_file, trace)
    print(f"{args.residual_id} is now {args.status} - recorded as {res_id} at action #{action_id} "
          f"in {args.trace_file}")
    print(f"  the residual itself is unchanged; `ponens trace residuals {args.trace_file}` shows both")
    return 0


def cmd_residual_contest(args):
    """Invalidate a justification without removing it.

    A justification is a claim, and this model attacks a claim with a Defeater (§13.2) - not by
    deleting it. So contesting a resolution declares a `defeater` residual against it: the waiver and
    the reason it does not hold both stay in the record, a reader sees the argument rather than a
    silent edit, and while the defeater is open the closure is not in force and the gap is open again.

    Withdrawing the objection is the same move in reverse - resolve the defeater
    (`ponens trace residual resolve <defeater id> --status addressed …`) and the closure stands again,
    with the whole exchange readable.
    """
    trace = load_trace(args.trace_file)
    lineage.migrate_residuals(trace)

    res = next((a for a in trace.get("artifacts") or []
                if lineage.is_resolution(a) and a.get("artifact_id") == args.resolution_id), None)
    if res is None:
        known = ", ".join(a.get("artifact_id") for a in trace.get("artifacts") or []
                          if lineage.is_resolution(a)) or "none"
        print(f"error: no resolution '{args.resolution_id}' in {args.trace_file} (recorded: {known})",
              file=sys.stderr)
        # A status written straight onto the residual (valid pre-1.14) has no claim to contest - there
        # is no recorded justification, only a bare status. Superseding it is the honest move.
        print("  a residual whose status was set directly carries no justification to contest; "
              "append a new decision with `ponens trace residual resolve` instead", file=sys.stderr)
        return 1

    target = (res.get("payload") or {}).get("residual_id")
    arts = trace.setdefault("artifacts", [])
    rid = f"r{sum(1 for a in arts if lineage.is_residual(a)) + 1}"
    action_id = next_action_id(trace)

    trace.setdefault("actions", []).append({
        "id": action_id,
        "category": "gateway",
        "type": "Decision",
        "label": f"Contest {args.resolution_id} (the grounds for closing {target})",
        "rationale": args.reason,
        "inputs": [args.resolution_id],
        "outputs": [rid],
    })
    r = {"residual_id": rid, "kind": "defeater", "defeater_kind": args.defeater_kind,
         "severity": args.severity, "status": "open", "source": "reviewer_added",
         "statement": args.reason,
         "target": {"target_type": "artifact", "target_id": args.resolution_id},
         "related_artifact_ids": [target] if target else [],
         "introduced_by_action_id": action_id}
    if args.by:
        r["tags"] = [f"by:{args.by}"]
    arts.append(lineage.residual_to_artifact(r))
    raise_spec_version(trace, "1.14")
    _save_trace_fmt(args.trace_file, trace)
    print(f"{args.resolution_id} is contested by {rid} ({args.defeater_kind}) - "
          f"{target} reads open again while it stands")
    print(f"  the justification is untouched; both it and the objection are in {args.trace_file}")
    return 0


# --- meta-action curation (scrub the narrative; the atomic actions stay ground truth) ---

def _find_meta(trace, mid):
    for m in trace.get("meta_actions", []) or []:
        if m.get("id") == mid:
            return m
    return None


def cmd_meta_ls(args):
    """List the meta-actions (the narrative layer) and how curated each is. The
    `turn_segmented` ones are drafts seeded from the user's directives — scrub those."""
    trace = load_trace(args.trace_file)
    metas = trace.get("meta_actions", []) or []
    if not metas:
        print("No meta-actions in this trace.")
        return 0
    draft = sum(1 for m in metas if m.get("source") == "turn_segmented")
    for m in metas:
        src = m.get("source", "?")
        flag = "  draft" if src == "turn_segmented" else ("✎ curated" if src == "curated" else "")
        print(f"  {m['id']:5} [{src:14}] {len(m.get('action_ids', [])):3} actions  "
              f"{m.get('title', '')[:70]}  {flag}")
    print(f"\n{len(metas)} meta-actions · {draft} draft (raw from your directives — scrub with "
          f"`ponens trace meta set …`)")
    return 0


def cmd_meta_set(args):
    """Rewrite a meta-action's narrative — title / intent / outcome / status. Marks it
    `curated` (higher fidelity than the inferred draft). The atomic actions are untouched."""
    trace = load_trace(args.trace_file)
    m = _find_meta(trace, args.meta_id)
    if m is None:
        print(f"Error: no meta-action '{args.meta_id}' in {args.trace_file}", file=sys.stderr)
        return 1
    changed = []
    for field in ("title", "intent", "outcome", "status"):
        val = getattr(args, field, None)
        if val is not None:
            if field == "status" and val not in META_STATUSES:
                print(f"Error: invalid status '{val}' (one of {', '.join(sorted(META_STATUSES))})",
                      file=sys.stderr)
                return 1
            m[field] = val
            changed.append(field)
    if not changed:
        print("Nothing to set — pass --title / --intent / --outcome / --status.", file=sys.stderr)
        return 1
    m["source"] = "curated"
    _save_trace_fmt(args.trace_file, trace)
    print(f"Curated {args.meta_id} ({', '.join(changed)}) in {args.trace_file}")
    return 0


def cmd_meta_merge(args):
    """Fold dead-ends / false starts into one meta-action: move the others' actions
    (and artifacts/residuals) into `into`, then drop them. The result is marked curated."""
    trace = load_trace(args.trace_file)
    into = _find_meta(trace, args.into)
    if into is None:
        print(f"Error: no meta-action '{args.into}' in {args.trace_file}", file=sys.stderr)
        return 1
    others = []
    for mid in args.meta_ids:
        m = _find_meta(trace, mid)
        if m is None:
            print(f"Error: no meta-action '{mid}'", file=sys.stderr)
            return 1
        others.append(m)
    for m in others:
        into.setdefault("action_ids", []).extend(m.get("action_ids", []))
        into.setdefault("produced_artifact_ids", []).extend(m.get("produced_artifact_ids", []))
        into.setdefault("residual_ids", []).extend(m.get("residual_ids", []))
    into["action_ids"] = _in_time(set(into["action_ids"]), trace) or sorted(set(into["action_ids"]))
    for key in ("produced_artifact_ids", "residual_ids"):
        if into.get(key):
            into[key] = list(dict.fromkeys(into[key]))
    drop = {m["id"] for m in others}
    trace["meta_actions"] = [m for m in trace["meta_actions"] if m["id"] not in drop]
    for a in trace.get("actions", []):
        if a.get("meta_action_id") in drop:
            a["meta_action_id"] = into["id"]
    into["source"] = "curated"
    _save_trace_fmt(args.trace_file, trace)
    print(f"Merged {', '.join(args.meta_ids)} into {args.into} in {args.trace_file}")
    return 0


def cmd_meta_drop(args):
    """Remove a meta-action from the narrative; its atomic actions remain (ungrouped)."""
    trace = load_trace(args.trace_file)
    m = _find_meta(trace, args.meta_id)
    if m is None:
        print(f"Error: no meta-action '{args.meta_id}' in {args.trace_file}", file=sys.stderr)
        return 1
    trace["meta_actions"] = [x for x in trace["meta_actions"] if x["id"] != args.meta_id]
    for a in trace.get("actions", []):
        if a.get("meta_action_id") == args.meta_id:
            a.pop("meta_action_id", None)
    _save_trace_fmt(args.trace_file, trace)
    print(f"Dropped meta-action {args.meta_id} (its {len(m.get('action_ids', []))} actions remain) "
          f"in {args.trace_file}")
    return 0


def cmd_retitle(args):
    """Set the trace's top-level title and/or outcome summary (the headline narrative)."""
    trace = load_trace(args.trace_file)
    if args.title is not None:
        trace["title"] = args.title
    if args.outcome is not None:
        trace.setdefault("outcome", {})["summary"] = args.outcome
    _save_trace_fmt(args.trace_file, trace)
    print(f"Updated trace title/outcome in {args.trace_file}")
    return 0


def cmd_review_ready(args):
    """Is this trace ready to hand to a reviewer? Beyond structural validity, this
    insists the negative space is present — the agent must declare its gaps (or it is
    not review-ready)."""
    trace = load_trace(args.trace_file)
    errors, _ = validate_trace(trace)
    actions = trace.get("actions", [])
    no_rationale = [a.get("id") for a in actions if not a.get("rationale")]
    has_outcome = bool((trace.get("outcome") or {}).get("type"))
    residuals = lineage.residual_surface(trace)

    checks = [
        ("structure valid", not errors, f"{len(errors)} structural error(s)" if errors else ""),
        ("outcome recorded", has_outcome, "" if has_outcome else "no outcome.type"),
        ("actions have rationale", not no_rationale,
         f"{len(no_rationale)} action(s) without rationale" if no_rationale else ""),
        ("residual surface declared", bool(residuals),
         f"{len(residuals)} declared" if residuals else
         "no residuals — declare the gaps (assumptions / unverified / out-of-scope / "
         "limitations / open questions) with `ponens trace residual add`, or there are none to find"),
    ]
    print(f"Review-readiness: {args.trace_file}")
    for label, passed, note in checks:
        print(f"  {'✓' if passed else '✗'} {label}" + (f"  — {note}" if note else ""))

    ready = not errors and has_outcome and not no_rationale and bool(residuals)
    print("\n" + ("READY for review." if ready else
                  "NOT review-ready — address the ✗ items (especially the negative space)."))
    return 0 if ready else 1


def cmd_fmt(args):
    """Convert a trace between JSON and YAML (the same content, a different projection)."""
    trace = load_trace(args.trace_file)
    out = _dump_yaml(trace) if args.to == "yaml" else (json.dumps(trace, indent=2, ensure_ascii=False) + "\n")
    if args.output:
        with open(args.output, "w") as f:
            f.write(out)
        print(f"Wrote {args.output}")
    else:
        sys.stdout.write(out)
    return 0


def cmd_export(args):
    """Export a trace to an interchange format. `prov` = W3C PROV-JSON — the trace's typed-artifact
    lineage projected onto the standard provenance vocabulary (see spec/PROV_INTERCHANGE_v0_1.md)."""
    from . import prov as provmod
    trace = load_trace(args.trace_file)
    out = json.dumps(provmod.to_prov_json(trace), indent=2, ensure_ascii=False) + "\n"
    if args.output:
        with open(args.output, "w") as f:
            f.write(out)
        print(f"Wrote {args.output}")
    else:
        sys.stdout.write(out)
    return 0


def cmd_sign(args):
    """Cryptographically sign a trace over its content_hash — non-repudiation for audit sign-off (see
    spec/AUDIT_READINESS_v0_1.md). Backend: ssh (default) | gpg | sigstore. Others verify with
    `ponens trace verify`."""
    from . import signing
    trace = load_trace(args.trace_file)
    try:
        rec = signing.sign_trace(trace, args.key, signer=args.signer,
                                 role=args.role, disposition=args.disposition, tsa=args.tsa,
                                 algo=args.backend, oidc_issuer=args.oidc_issuer,
                                 identity_token=args.identity_token)
    except RuntimeError as e:
        print(f"sign failed: {e}", file=sys.stderr)
        return 1
    _save_trace_fmt(args.trace_file, trace)
    tag = f" [{rec.get('role', '')}{'/' + rec['disposition'] if rec.get('disposition') else ''}]" \
        if (rec.get("role") or rec.get("disposition")) else ""
    ident = rec.get("key_id") or rec.get("algo")
    print(f"Signed {args.trace_file} as {rec['signer']}{tag} ({ident}) over {rec['content_hash']}")
    if rec.get("transparency_log") == "rekor":
        print("  recorded in the Rekor public transparency log (sigstore)")
    if rec.get("timestamp"):
        print(f"  trusted timestamp: {rec['timestamp'].get('time')} (RFC-3161 via {rec['timestamp'].get('tsa')})")
    return 0


def cmd_verify(args):
    """Verify a trace's signatures. Keys are TRUSTED only if in --allowed-signers (git's roster
    format); otherwise a crypto-valid signature reads `untrusted`. Non-zero exit on any failure."""
    from . import signing
    trace = load_trace(args.trace_file)
    try:
        results = signing.verify_trace(trace, allowed_signers_path=args.allowed_signers,
                                       tsa_ca_path=args.tsa_ca, gpg_roster_path=args.gpg_roster,
                                       expect_identity=args.identity, oidc_issuer=args.oidc_issuer)
    except RuntimeError as e:
        print(f"verify failed: {e}", file=sys.stderr)
        return 1
    if not results:
        print("No signatures on this trace.")
        return 1
    mark = {"valid": "✓", "untrusted": "?", "invalid": "✗", "tampered": "✗", "unknown": "?"}
    ok = True
    for r in results:
        st = r["status"]
        tag = f" [{r.get('role', '')}{'/' + r['disposition'] if r.get('disposition') else ''}]" \
            if (r.get("role") or r.get("disposition")) else ""
        algo = f" <{r.get('algo')}>" if r.get("algo") else ""
        print(f"  {mark.get(st, '?')} {r['signer']}{algo}{tag}: {st} — {r.get('detail', '')}")
        ts = r.get("timestamp")
        if ts:
            print(f"      {mark.get(ts['status'], '?')} timestamp: {ts['status']} — {ts.get('time') or ''} "
                  f"({ts.get('detail', '')})")
        if st in ("invalid", "tampered") or (ts and ts.get("status") == "invalid"):
            ok = False
        if args.require_trusted and ts and ts.get("status") == "untrusted":
            ok = False
    if args.require_trusted and any(r["status"] == "untrusted" for r in results):
        ok = False
    return 0 if ok else 1


def _faithfulness_findings(trace):
    """Grade each goal on the three axes (met / governed / certified), not just trace-level policies.
    Returns (fails, warns, rows): `fails` gate under --strict — the GOVERNED axis failing (a declared
    policy did not hold) or an uncovered intent clause. `warns` are informational: "met but not
    certified" needs a human sign-off, so it is surfaced but never a hard CI failure. `rows` is the
    per-goal met/governed/certified line for human output."""
    if not trace.get('goals'):
        return [], [], []
    try:
        eg = goalops.enrich(copy.deepcopy(trace))
    except Exception:
        return [], [], []
    fails, warns, rows = [], [], []
    for g in eg.get('goals', []):
        f = g.get('faithfulness') or {}
        gid = g.get('id', '?')
        governed = g.get('governed')  # None = no policies declared on this goal
        gov_txt = 'governed' if governed is True else 'ungoverned' if governed is False else 'no policy'
        rows.append(f"    {gid}: {'met' if f.get('met') else 'not met'}, {gov_txt}, "
                    f"{'certified' if f.get('certified') else 'uncertified'}")
        unresolved = g.get('governance_unresolved') or []
        for u in unresolved:
            fails.append(f"goal '{gid}': declared {u['kind']} '{u['ref']}' could not be resolved — {u['reason']}")
        if governed is False and not unresolved:
            fails.append(f"goal '{gid}': governed axis failed — a declared policy did not hold")
        for c in f.get('uncovered_clauses', []):
            fails.append(f"goal '{gid}': intent clause uncovered by any criterion — \"{c}\"")
        if f.get('met') and not f.get('certified'):
            warns.append(f"goal '{gid}': met but not certified — the definition of done is self-authored")
    return fails, warns, rows


def cmd_check(args):
    from .policy_compiler import check_policy as syntax_check_policy
    trace = load_trace(args.trace_file, warn_invalid=False)
    errors, _ = validate_trace(trace)
    if errors:
        print("Error: cannot check an invalid trace:", file=sys.stderr)
        # Same explanation as `trace validate`. This is the message most authors actually hit, since
        # policy evaluation validates before it evaluates - an invalid trace means NO policy is
        # evaluated at all, which is worth saying out loud rather than leaving as a silent absence.
        for line in rules.render(errors):
            print(line, file=sys.stderr)
        print(f"\n  No policy was evaluated: checking requires a valid trace. "
              f"Run `ponens trace validate {args.trace_file}` after fixing.", file=sys.stderr)
        return 1
    normalize_trace(trace)
    if args.policy_file:
        with open(args.policy_file) as f:
            policy_data = json.load(f)
        policies = policy_data if isinstance(policy_data, list) else policy_data.get('policies', [])
    else:
        policies = trace.get('policies', [])
    if not policies:
        # No trace-level policies is not "nothing to check" when the record has goals: their
        # governance (the goal contract's packs/policies) and faithfulness still gate under --strict.
        # Returning here skipped both, so a goal whose declared pack did not resolve - or whose
        # governed axis failed - passed `check --strict` whenever the record carried no policies.
        if getattr(args, 'json', False) or not trace.get('goals'):
            print("[]" if getattr(args, 'json', False) else "No policies to check.")
            return 0
    total = len(policies)
    passed = 0
    failed = 0
    warnings = 0
    errors = []
    # Every other outcome the loop below can reach, counted where it happens rather than derived from
    # the ones above. A syntax rejection appends to `errors` WITHOUT touching `failed`, and a disabled
    # or unevaluable policy touches neither, so any arithmetic over `passed`/`failed`/`total` gets some
    # row twice and some not at all - which is how the summary once printed a negative count.
    syntax = 0
    advisory = 0            # a violation at neither error nor warning severity
    not_evaluated = 0       # disabled, or the evaluator could not decide
    # policy_evaluation records (Trace Spec §7) accumulated for --json / --write.
    evaluations = []
    # (name, severity) per policy id - for the --json REPORT. Kept out of the stamped
    # `policy_evaluations`, whose schema (Policy Spec §7.1; trace v1.4 schema, closed object) has no
    # such fields; a consumer of the report should not have to re-resolve every policy to learn
    # whether a failure blocks. Goal governance evaluations already carry both.
    meta = {}
    as_json = getattr(args, 'json', False)
    emit = (lambda *a, **k: None) if as_json else print  # suppress human output in machine mode
    _timeline_now = _timeline(trace)      # validated above, so the actions have one time order
    last_action_id = _timeline_now[-1]['id'] if _timeline_now else None   # the latest in time, by its id

    # Output artifact ids produced by a set of action ids — so evidence highlights DAG nodes too.
    _arts_by_action = {}
    for a in trace.get('actions', []):
        _arts_by_action[a['id']] = list(a.get('_original_outputs', a.get('outputs', [])))

    def _arts_of(action_ids):
        out = []
        for aid in action_ids:
            for art in _arts_by_action.get(aid, []):
                if art not in out:
                    out.append(art)
        return out

    def _merge(a, b):
        out = list(a)
        for x in b:
            if x not in out:
                out.append(x)
        return out

    def record_eval(pid, status, note, ev_actions=None, vi_actions=None, ev_artifacts=None, vi_artifacts=None):
        ev = {'policy_id': pid, 'status': status}
        if last_action_id is not None:
            ev['checked_at_action_id'] = last_action_id
        if note:
            ev['note'] = note
        if ev_actions:
            ev['evidence_action_ids'] = ev_actions
        if vi_actions:
            ev['violating_action_ids'] = vi_actions
        # Artifact witnesses: those produced by the witness actions, unioned with any the evaluator
        # named directly (structural policies fail on an artifact/residual, not an action).
        ev_arts = _merge(_arts_of(ev_actions or []), ev_artifacts or [])
        vi_arts = _merge(_arts_of(vi_actions or []), vi_artifacts or [])
        if ev_arts:
            ev['evidence_artifact_ids'] = ev_arts
        if vi_arts:
            ev['violating_artifact_ids'] = vi_arts
        evaluations.append(ev)

    for p in policies:
        pid = p.get('policy_id', p.get('name', '?'))
        name = p.get('name', pid)
        severity = p.get('severity', 'error')
        meta[pid] = (name, severity)
        # A policy the user turned off: record it as `disabled` (neutral — never passed/failed, never
        # blocking) so it stays visible and re-enableable, but does not gate. Mirrors the goal policy
        # bar's `disabled` handling (governance_of).
        if p.get('disabled'):
            emit(f"  SKIP    {name} (disabled)")
            not_evaluated += 1
            record_eval(pid, 'disabled', 'Disabled by the user — not evaluated.')
            continue
        _, syntax_errors, syntax_warnings = syntax_check_policy(p)
        if syntax_errors:
            emit(f"  SYNTAX  {name}")
            for e in syntax_errors:
                emit(f"          {e.message}")
            errors.append(name)
            syntax += 1
            record_eval(pid, 'unknown', f'Syntax error: {syntax_errors[0].message}')
            continue
        status, note, ev_actions, vi_actions, ev_arts, vi_arts = evaluate_policy_full(p, trace)
        record_eval(pid, status, note, ev_actions, vi_actions, ev_arts, vi_arts)
        # Where it cannot be told - also when it fails elsewhere: a failing rule may still be undecided at an edit.
        if status in ('undetermined', 'failed', 'passed'):
            un = undetermined_actions(p, trace)
            if un:
                evaluations[-1]['undetermined_action_ids'] = un
                un_arts = _arts_of(un)
                if un_arts:
                    evaluations[-1]['undetermined_artifact_ids'] = un_arts
        applicable = policy_applicability(p, trace) if status == 'passed' else True
        meta[pid] = (name, severity, applicable)
        if status == 'passed':
            passed += 1
            # A vacuous pass is still a pass - but said as what it is.
            emit(f"  PASS    {name}" + ("  (n/a: its trigger never occurred)" if applicable is False else ""))
        elif status == 'failed':
            failed += 1
            icon = 'FAIL' if severity == 'error' else 'WARN'
            emit(f"  {icon}    {name}")
            if note:
                emit(f"          {note}")
            if severity == 'error':
                errors.append(name)
            elif severity == 'warning':
                warnings += 1
            else:
                advisory += 1
        elif status == 'undetermined':
            not_evaluated += 1
            emit(f"  ?       {name} — undetermined: {note}")
        else:
            not_evaluated += 1
            emit(f"  SKIP    {name} — {note or 'could not evaluate'}")

    if getattr(args, 'write', False):
        trace['policy_evaluations'] = evaluations
        save_trace(args.trace_file, trace)
        if not as_json:
            print(f"  wrote {len(evaluations)} policy_evaluations to {args.trace_file}")

    if as_json:
        report = []
        for ev in evaluations:
            m = meta.get(ev['policy_id'], (None, None, None))
            row = {**ev, 'name': m[0], 'severity': m[1]}
            # `applicable: false` - passed only because the situation it governs never occurred.
            if len(m) > 2 and m[2] is not None and ev.get('status') == 'passed':
                row['applicable'] = m[2]
            report.append(row)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0

    faith_fail, faith_warn, faith_rows = _faithfulness_findings(trace)

    emit(f"\n{'='*50}")
    emit(f"  {total} policies checked" if total else "  No trace-level policies to check.")
    # Counts that PARTITION, and that agree with the rows above. `failed` tallies every violation
    # regardless of severity, so a run whose worst row was a WARN - and which therefore exits 0 -
    # still announced "1 failed, 1 warnings", double-reporting one violation as both and showing a
    # failure count with no FAIL row to back it. A warning is not a failure; only an `error` is.
    parts = [f"{passed} passed", f"{failed - warnings - advisory + syntax} failed",
             f"{warnings} warnings"]
    if advisory:
        parts.append(f"{advisory} advisory")
    if not_evaluated:
        parts.append(f"{not_evaluated} not evaluated")
    if total:
        emit("  " + ", ".join(parts))
    if faith_rows:
        emit(f"\n  Goal faithfulness (is \"done\" right, not just met?):")
        for row in faith_rows:
            emit(row)
        for w in faith_warn:
            emit(f"  ~ {w}")
        for e in faith_fail:
            emit(f"  {'FAIL' if args.strict else 'WARN'}  {e}")

    if errors:
        emit(f"  {len(errors)} errors: {', '.join(errors)}")
        return 1
    if args.strict and (failed > 0 or warnings > 0 or faith_fail):
        return 1
    return 0


def cmd_status(args):
    trace = load_trace(args.trace_file)
    if getattr(args, 'web', False):
        return launch_viewer(trace, args.trace_file)
    print(f"Trace: {trace.get('trace_id', 'N/A')}")
    print(f"  Spec:      v{trace.get('spec_version', '?')}")
    print(f"  Model:     {trace.get('model', 'N/A')}")
    print(f"  Assistant:  {trace.get('assistant', 'N/A')}")
    print(f"  Timestamp: {trace.get('timestamp', 'N/A')}")
    trigger = trace.get('trigger', {})
    if trigger:
        print(f"  Trigger:   {trigger.get('type', '?')} — {trigger.get('description', '')}")
    else:
        print(f"  Trigger:   (not set)")
    outcome = trace.get('outcome', {})
    if outcome.get('type'):
        print(f"  Outcome:   {outcome['type']} — {outcome.get('summary', '')}")
    else:
        print(f"  Outcome:   (incomplete)")
    actions = trace.get('actions', [])
    artifacts = trace.get('artifacts', [])
    policies = trace.get('policies', [])
    print(f"  Actions:   {len(actions)}")
    print(f"  Artifacts: {len(artifacts)}")
    print(f"  Policies:  {len(policies)}")
    if actions:
        print(f"\n  Action log:")
        for a in actions:
            print(f"    #{a['id']:3d}  {a['type']:20s}  {a['label'][:60]}")
    if policies:
        evals = {e['policy_id']: e for e in trace.get('policy_evaluations', [])}
        print(f"\n  Policy status:")
        for p in policies:
            ev = evals.get(p['policy_id'], {})
            status = ev.get('status', 'not evaluated')
            print(f"    {p['name']:40s}  {status}")
    return 0


def residuals_of(trace, derived=False):
    """What `trace residuals` lists: the residual surface, and with `derived` the computed
    stale-evidence residuals it does not already name."""
    residuals = lineage.residual_surface(trace)
    if derived:
        seen = {r.get('residual_id') for r in residuals}
        residuals += [r for r in goalops.stale_evidence(trace) if r.get('residual_id') not in seen]
    return residuals


def cmd_residuals(args):
    """List the trace's residual surface — its negative space (Trace Spec §13). With --derived,
    also include computed stale-evidence residuals."""
    trace = load_trace(args.trace_file)
    residuals = residuals_of(trace, derived=getattr(args, 'derived', False))

    if getattr(args, 'web', False):
        return launch_viewer(trace, args.trace_file)
    if getattr(args, 'json', False):
        print(json.dumps(residuals, indent=2, ensure_ascii=False))
        return 0

    if not residuals:
        print("No residuals declared (empty negative space).")
        return 0

    rank = {'critical': 4, 'high': 3, 'medium': 2, 'low': 1, 'info': 0}
    ordered = sorted(residuals, key=lambda r: rank.get(r.get('severity', 'info'), 0), reverse=True)

    counts = {}
    for r in residuals:
        counts[r.get('severity', 'info')] = counts.get(r.get('severity', 'info'), 0) + 1
    summary = "  ".join(f"{counts[s]} {s}" for s in ['critical', 'high', 'medium', 'low', 'info'] if s in counts)

    open_n = sum(1 for r in residuals if (r.get('status') or 'open') == 'open')
    closed = len(residuals) - open_n
    head = f"{len(residuals)} declared, {open_n} open" + (f", {closed} closed" if closed else "")
    print(f"Residual surface: {trace.get('trace_id', '?')}   ({head})")
    print(f"  {summary}\n")
    for r in ordered:
        print(f"  [{r.get('severity', 'info').upper()}] {r.get('residual_id', '?')}  "
              f"{r.get('kind', '?')} · {r.get('status', 'open')}")
        if r.get('statement'):
            print(f"      {r['statement']}")
        loc = []
        tgt = r.get('target')
        if tgt:
            loc.append(f"target: {tgt.get('target_type', '?')}:{tgt.get('target_id', '?')}")
        if r.get('related_artifact_ids'):
            loc.append(f"related: {', '.join(r['related_artifact_ids'])}")
        if loc:
            print(f"      {'   '.join(loc)}")
        if r.get('suggested_check'):
            print(f"      check:  {r['suggested_check']}")
        if r.get('resolution_contested_by'):
            print(f"      open again: every closure is contested "
                  f"({', '.join(r['resolution_contested_by'])})")
        # How it was closed. A derived status with the decision left invisible would be the same
        # opacity as editing the gap out, one level removed - the point of appending the resolution
        # is that a reader sees who decided, on what grounds, and where in the work.
        for i, res in enumerate(r.get('resolutions') or []):
            last = i == len(r['resolutions']) - 1
            who = f" by {res['by']}" if res.get('by') else ""
            when = f" on {res['at'][:10]}" if res.get('at') else ""
            step = f" at #{res['action_id']}" if res.get('action_id') is not None else ""
            # A contested closure printed as though it held would be the same opacity as editing the
            # gap out: the reader needs to see BOTH the justification and the reason it does not hold.
            contested = res.get('contested_by') or []
            mark = "      " if last else "      (superseded) "
            tail = f"  - CONTESTED by {', '.join(contested)}" if contested else ""
            print(f"{mark}{res.get('status', '?')}{who}{when}{step}{tail}")
            if res.get('justification'):
                print(f"          {res['justification']}")
            if res.get('evidence_artifact_ids'):
                print(f"          evidence: {', '.join(res['evidence_artifact_ids'])}")
        print()
    return 0


def _apply_goals_file(trace, goals_path):
    """Merge an external goals file (a list, or {goals: [...]}) into the trace's `goals`.

    Lets the desktop keep authoring goals app-side and hand them to ponens per call, without
    surgically editing the emitted trace.
    """
    if not goals_path:
        return
    data = load_trace(goals_path)
    goals = data.get('goals') if isinstance(data, dict) else data
    if goals is not None:
        trace['goals'] = goals


def _print_amendments(trace, goal_id, indent="  "):
    """Say that the definition of done changed, and how, wherever its progress is shown."""
    ams = lineage.amendments_of(trace, goal_id)
    changed = [a for a in ams if a.get("change") != "criteria_reviewed"]
    if not changed:
        return
    print(f"{indent}! the definition of done was amended {len(changed)} time(s):")
    for a in changed:
        what = a.get("item_id") or a.get("goal_id")
        was = a.get("was") or {}
        label = was.get("label") or was.get("intent") or ""
        met = str(was.get("status") or "").lower() == "done"
        note = "" if a.get("change") != "item_withdrawn" else ("" if met else ", which was not met")
        who = f" by {a['by']}" if a.get("by") else ""
        step = f" at #{a['action_id']}" if a.get("action_id") is not None else ""
        print(f"{indent}  {a.get('change')}: {what}{note}{who}{step}"
              + (f" - {label[:60]}" if label else ""))
        if a.get("reason"):
            print(f"{indent}      {a['reason']}")


def cmd_resolve(args):
    """Resolve each goal's acceptance items against the trace evidence (status + evidence pointer)."""
    trace = load_trace(args.trace_file)
    _apply_goals_file(trace, getattr(args, 'goals', None))
    out = []
    for g in trace.get('goals', []):
        items = []
        for item in g.get('acceptance', []):
            r = goalops.resolve_item(item, trace, goal=g)
            it = {**item, 'status': r['status'], 'from_trace': r['from_trace']}
            # Preserve a typed criterion's {artifact} spec; put the resolved id in evidence_ref.
            if isinstance(item.get('evidence'), dict):
                it['evidence_ref'] = r['evidence']
            else:
                it['evidence'] = r['evidence']
            items.append(it)
        out.append({'id': g.get('id'), 'intent': g.get('intent'),
                    'progress': goalops.progress_of(items), 'acceptance': items})
    if getattr(args, 'json', False):
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0
    marks = {'done': '✓', 'blocked': '✗', 'doing': '◐', 'todo': '○'}
    for g in out:
        print(f"{g['id']}  {int(round(g['progress'] * 100))}%  {g['intent']}")
        # A percentage is only meaningful against a fixed bar. If the bar moved, say so next to the
        # number - 100% of a definition of done that was narrowed last week is not 100%.
        _print_amendments(trace, g['id'])
        for it in g['acceptance']:
            src = ' (trace)' if it.get('from_trace') else ''
            if isinstance(it.get('component'), dict):
                comp = it['component'].get('function') or it['component'].get('symbol') or '?'
                tag = f"{comp}:{goalops._artifact_type(it.get('evidence') or {}) or '?'}"
            else:
                tag = it.get('kind') or 'criterion'
            print(f"  {marks.get(it['status'], '?')} [{tag}] {it.get('label')}{src}")
    return 0


def cmd_next(args):
    """`ponens trace next <file> [--json] [--limit N]`: the ordered next steps the record implies."""
    trace = load_trace(args.trace_file)
    steps = goalops.next_steps(trace, limit=getattr(args, 'limit', None))
    if getattr(args, 'json', False):
        print(json.dumps(steps, indent=2, ensure_ascii=False))
    else:
        print(goalops.render_next(steps, goalops.standing_assumptions(trace)))
    return 0


def cmd_enrich(args):
    """Augment the trace with all derived views (resolved acceptance, derived residuals, per-goal
    relevance cone, exploration) — one projection a thin viewer can render without re-implementing
    the logic. The source trace is not modified."""
    trace = load_trace(args.trace_file)
    _apply_goals_file(trace, getattr(args, 'goals', None))
    text = json.dumps(goalops.enrich(trace), indent=2, ensure_ascii=False)
    out_path = getattr(args, 'output', None)
    if out_path:
        with open(out_path, 'w') as f:
            f.write(text + '\n')
        print(f"Wrote enriched trace -> {out_path}", file=sys.stderr)
    else:
        print(text)
    return 0


def cmd_merge(args):
    """Merge two traces: carry forward the standing results OURS proved whose dependency closure the
    incoming change never touches (SkipDisjoint), and flag the rest for re-reasoning (ReReason). Emits a
    report projection; neither input trace is modified. Sound-but-conservative: the SkipContract branch
    is deferred, so every touched result re-reasons."""
    ours = load_trace(args.ours)
    theirs = load_trace(args.theirs)
    base = load_trace(args.base) if getattr(args, 'base', None) else None
    if getattr(args, 'combine', False):
        result = mergeops.combine(ours, theirs, base=base)
        label = "merged trace"
    else:
        result = mergeops.merge(ours, theirs, base=base)
        label = "merge report"
    text = json.dumps(result, indent=2, ensure_ascii=False)
    out_path = getattr(args, 'output', None)
    if out_path:
        with open(out_path, 'w') as f:
            f.write(text + '\n')
        print(f"Wrote {label} -> {out_path}", file=sys.stderr)
    else:
        print(text)
    return 0


def _find_visualizer():
    here = os.path.dirname(__file__)
    candidates = [
        os.path.join(here, '..', '..', 'viewer', 'vscode-plugin', 'media', 'visualizer.html'),
        os.path.join(here, '..', '..', 'visualizer.html'),
        os.path.join(here, 'visualizer.html'),
        'visualizer.html',
    ]
    for p in candidates:
        if os.path.exists(p):
            return os.path.abspath(p)
    return None


def _render_viewer_html(trace):
    viz = _find_visualizer()
    if not viz:
        return None
    with open(viz) as f:
        html = f.read()
    # Embed in a NON-executable application/json block and JSON.parse it. Escape
    # every '<' to < so no </script, <script or <!-- can ever appear in the
    # block (those drive the HTML script-data tokenizer and would mis-end the tag);
    # JSON.parse handles U+2028/U+2029 natively, so the data can hold anything.
    trace_json = json.dumps(trace, ensure_ascii=False).replace('<', '\\u003c')
    try:
        grade_json = json.dumps(grade_trace(trace), ensure_ascii=False).replace('<', '\\u003c')
    except Exception:
        grade_json = 'null'
    loader = """
<script id="ponens-trace-data" type="application/json">__PONENS_TRACE__</script>
<script id="ponens-grade-data" type="application/json">__PONENS_GRADE__</script>
<script>
(function() {
  function _banner(msg, ok) {
    var p = document.getElementById('flowPanel');
    if (p) p.innerHTML = '<div style="padding:24px;color:' + (ok ? '#86efac' : '#fca5a5') +
      ';font:13px ui-monospace,monospace;white-space:pre-wrap;line-height:1.5;">' + msg + '</div>';
  }
  var _cliTrace;
  try {
    _cliTrace = JSON.parse(document.getElementById('ponens-trace-data').textContent);
  } catch (e) {
    var emsg = 'Failed to parse embedded trace JSON:\\n\\n' + (e && e.message || e);
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', function() { _banner(emsg, false); });
    else _banner(emsg, false);
    return;
  }
  function _go() {
    if (typeof loadTrace !== 'function') { setTimeout(_go, 50); return; }
    try {
      loadTrace(_cliTrace);
      var b = document.getElementById('demoBadge'); if (b) b.style.display = 'none';
      var s = document.getElementById('demoSelect'); if (s) s.value = '';
      // A CLI-rendered trace is a specific trace, not the demo gallery — hide the demo picker.
      var sel = document.getElementById('demoSelector'); if (sel) sel.style.display = 'none';
      // Surface the Grade tab (computed by the CLI) and open it first.
      try { window.__ponensGrade = JSON.parse(document.getElementById('ponens-grade-data').textContent); } catch (e) {}
      var gb = document.getElementById('gradeViewBtn'); if (gb) gb.style.display = '';
      if (window.__ponensGrade && typeof switchView === 'function') switchView('grade');
      var p = document.getElementById('flowPanel');
      if (!p || !p.innerHTML.trim()) {
        if ((_cliTrace.actions || []).length === 0) {
          if (p) p.innerHTML = '<div style="padding:28px;color:#8b949e;font:14px ui-sans-serif,system-ui;">No recorded activity in this session yet.</div>';
        } else {
          _banner('loadTrace ran but produced no flow.\\nactions=' + ((_cliTrace.actions || []).length) +
                  '  spec_version=' + _cliTrace.spec_version, false);
        }
      }
    } catch (e) {
      _banner('Viewer failed to render this trace:\\n\\n' + (e && e.stack || e), false);
    }
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', function() { setTimeout(_go, 50); });
  else setTimeout(_go, 50);
})();
</script>
""".replace('__PONENS_TRACE__', trace_json).replace('__PONENS_GRADE__', grade_json)
    # Inject before the LAST </body> only — an earlier one lives inside a JS
    # template literal in the visualizer, and replacing it would splay our
    # <script> (with its </script>) into the page's main script and corrupt it.
    head, sep, tail = html.rpartition('</body>')
    if not sep:
        return html + loader
    return head + loader + '\n' + sep + tail


def _can_open_browser():
    """Heuristic: can we usefully open a browser here, or are we headless?"""
    if os.environ.get('PONENS_NO_BROWSER'):
        return False
    if sys.platform == 'darwin' or sys.platform.startswith('win'):
        return True
    return bool(os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY'))


def launch_viewer(trace, trace_file=None):
    """Escalate to the rich view: the collaborative hub page if the trace has been
    pushed, otherwise the local self-contained visualizer. Headless-safe — never
    blocks, and prints the URL/path when no browser can be opened."""
    import tempfile
    import webbrowser
    # Smart target: a pushed trace opens the hub's collaborative view.
    if trace_file:
        try:
            from .sync import load_sidecar
            from .client import hub_url
            side = load_sidecar(trace_file)
            if side and side.get('hub_trace_id'):
                url = f"{hub_url()}/traces/{side['hub_trace_id']}"
                print(f"Hub view: {url}")
                if _can_open_browser():
                    webbrowser.open(url)
                return 0
        except Exception:
            pass

    html = _render_viewer_html(trace)
    if html is None:
        print("Error: visualizer.html not found (expected under viewer/vscode-plugin/media/).",
              file=sys.stderr)
        return 1
    fd, path = tempfile.mkstemp(suffix='.html', prefix='ponens-trace-')
    with os.fdopen(fd, 'w') as f:
        f.write(html)
    url = 'file://' + path
    if _can_open_browser():
        print(f"Opening trace viewer: {url}")
        webbrowser.open(url)
    else:
        print(f"Trace viewer written to {path}")
        print("  (headless environment — open this file in a browser)")
    return 0


def cmd_view(args):
    trace = load_trace(args.trace_file)
    if getattr(args, "out", None):
        html = _render_viewer_html(trace)
        if html is None:
            print("Error: visualizer.html not found (expected under viewer/vscode-plugin/media/).",
                  file=sys.stderr)
            return 1
        with open(args.out, "w") as f:
            f.write(html)
        print(f"Wrote self-contained viewer → {args.out}")
        return 0
    return launch_viewer(trace, args.trace_file)


# ================================================================
# Goal authoring — CLI parity with the desktop's declare_goal / criteria review (§18)
# ================================================================

def _find_goal(trace, goal_id):
    return next((g for g in trace.get("goals", []) if g.get("id") == goal_id), None)


def _now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def cmd_goal_set(args):
    """Declare (or replace) the session GOAL: the intent and its definition of done. Acceptance items
    are added with `ponens trace goal accept`, or pass the whole goal (incl. acceptance) via --json."""
    trace = load_trace(args.trace_file)
    goals = trace.setdefault("goals", [])
    if args.json:
        raw = sys.stdin.read() if args.json == "-" else open(args.json).read()
        goal = json.loads(raw)
        goal.setdefault("id", args.id)
        goal.setdefault("status", "active")
        goal.setdefault("acceptance", [])
    else:
        if not args.intent:
            print("Error: --intent is required (or provide --json)", file=sys.stderr)
            return 1
        goal = {"id": args.id, "intent": args.intent,
                "scope": [s.strip() for s in (args.scope or "").split(",") if s.strip()],
                "status": "active", "acceptance": [], "intent_author": args.intent_author}
        if args.clause:
            goal["intent_clauses"] = args.clause
    existing = _find_goal(trace, goal["id"])
    if existing is not None:
        # Replacing a goal rewrites what "done" means. Same rule as withdrawing one: the previous
        # definition stays in the record, so a reader can see that the bar moved and what it was.
        if not args.reason:
            print(f"Error: goal '{goal['id']}' already exists; --reason is required to replace it "
                  f"(the previous definition of done is kept in the record)", file=sys.stderr)
            return 1
        goals[goals.index(existing)] = goal
        _record_amendment(trace, goal["id"], "goal_replaced", args.reason,
                          f"Replace the definition of done for '{goal['id']}'",
                          was=copy.deepcopy(existing), by=args.by)
    else:
        goals.append(goal)
    raise_spec_version(trace, "1.7")
    _save_trace_fmt(args.trace_file, trace)
    print(f"Set goal '{goal['id']}' ({len(goal['acceptance'])} acceptance items) in {args.trace_file}")
    return 0


def cmd_goal_accept(args):
    """Add an acceptance item — one piece of the definition of done — to a goal. Each item binds to
    evidence: property {symbol,property} / change {symbol} / obligation {policy_id} / gap {residual_id}."""
    trace = load_trace(args.trace_file)
    goal = _find_goal(trace, args.goal)
    if goal is None:
        print(f"Error: no goal '{args.goal}' — create it with `ponens trace goal set` first", file=sys.stderr)
        return 1
    acc = goal.setdefault("acceptance", [])
    binding = {}
    for k, v in (("symbol", args.symbol), ("property", args.property), ("policy_id", args.policy_id),
                 ("residual_id", args.residual_id), ("file", args.file)):
        if v:
            binding[k] = v
    item_id = args.id or f"s{len(acc) + 1}"
    item = {"id": item_id, "kind": args.kind, "label": args.label, "binding": binding,
            "status": "todo", "required": not args.optional, "author": args.author,
            "authored_at": _now_iso()}
    if args.covers:
        item["covers"] = args.covers
    acc.append(item)
    _save_trace_fmt(args.trace_file, trace)
    print(f"Added acceptance {item_id} ([{args.kind}] {args.label}) to goal '{args.goal}'")
    return 0


def cmd_goal_certify(args):
    """Record the criteria review — a non-doer's sign-off that the definition of done is the RIGHT one.
    This is the CERTIFIED axis (distinct from MET): only a reviewer OTHER than the author should run it."""
    trace = load_trace(args.trace_file)
    goal = _find_goal(trace, args.goal)
    if goal is None:
        print(f"Error: no goal '{args.goal}'", file=sys.stderr)
        return 1
    review = {"reviewed_by": args.by, "verdict": args.verdict, "at": _now_iso()}
    if args.note:
        review["note"] = args.note
    prior = goal.get("criteria_review")
    goal["criteria_review"] = review
    # A second review used to erase the first, so a `rejected` verdict could be overwritten by an
    # `approved` one with nothing to show for it. The current review stays where consumers read it;
    # every review is also appended, so the sequence survives.
    _record_amendment(trace, goal.get("id"), "criteria_reviewed",
                      args.note or f"{args.verdict} by {args.by}",
                      f"Criteria review on '{goal.get('id')}': {args.verdict}",
                      was=copy.deepcopy(prior) if prior else None, by=args.by)
    _save_trace_fmt(args.trace_file, trace)
    print(f"Recorded criteria review on '{args.goal}': {args.verdict} by {args.by}")
    if prior:
        print(f"  supersedes {prior.get('verdict')} by {prior.get('reviewed_by')}; both are in the record")
    return 0


def _record_amendment(trace, goal_id, change, reason, label, was=None, item_id=None, by=None):
    """Append the decision that changed the definition of done, and return nothing.

    Narrowing what "done" means is the sharpest edit a trace allows: a waived gap still READS as a
    gap, but a deleted criterion leaves nothing at all - the goal simply reads met. On the shipped
    Stripe demo, dropping the one criterion that was not met moved it from 88% to 100%. So the
    criterion is kept VERBATIM in the record while leaving the goal's `acceptance` list as the current,
    unambiguous definition of done."""
    arts = trace.setdefault("artifacts", [])
    seq = sum(1 for a in arts if lineage.is_amendment(a)) + 1
    action_id = next_action_id(trace)
    trace.setdefault("actions", []).append({
        "id": action_id,
        "category": "gateway",
        "type": "Decision",
        "label": label,
        "rationale": reason,
        "inputs": [],
        "outputs": [f"ga{seq}"],
    })
    arts.append(lineage.amendment_artifact(
        goal_id, change, reason, action_id, seq, was=was, item_id=item_id, by=by,
        at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
    raise_spec_version(trace, "1.14")
    return action_id


def cmd_goal_drop(args):
    """Withdraw an acceptance item from a goal, recording what was withdrawn and why."""
    trace = load_trace(args.trace_file)
    goal = _find_goal(trace, args.goal)
    if goal is None:
        print(f"Error: no goal '{args.goal}'", file=sys.stderr)
        return 1
    acc = goal.get("acceptance", [])
    item = next((a for a in acc if a.get("id") == args.item_id), None)
    if item is None:
        print(f"Error: no acceptance item '{args.item_id}' in goal '{args.goal}'", file=sys.stderr)
        return 1
    acc.remove(item)
    aid = _record_amendment(
        trace, goal.get("id"), "item_withdrawn", args.reason,
        f"Withdraw {args.item_id} from '{goal.get('id')}': {(item.get('label') or '')[:50]}",
        was=copy.deepcopy(item), item_id=args.item_id, by=args.by)
    _save_trace_fmt(args.trace_file, trace)
    was_done = str(item.get("status") or "todo").lower() == "done"
    print(f"Withdrew acceptance {args.item_id} from goal '{args.goal}' - recorded at action #{aid}")
    print(f"  it is out of the definition of done, not out of the record"
          + ("" if was_done else "; it had not been met"))
    return 0


def cmd_goal_rm(args):
    """Withdraw a whole goal, recording what it asked for and why it was withdrawn."""
    trace = load_trace(args.trace_file)
    goal = _find_goal(trace, args.goal)
    if goal is None:
        print(f"Error: no goal '{args.goal}'", file=sys.stderr)
        return 1
    trace["goals"].remove(goal)
    n = len(goal.get("acceptance") or [])
    aid = _record_amendment(
        trace, goal.get("id"), "goal_withdrawn", args.reason,
        f"Withdraw goal '{goal.get('id')}' ({n} acceptance item(s))",
        was=copy.deepcopy(goal), by=args.by)
    _save_trace_fmt(args.trace_file, trace)
    print(f"Withdrew goal '{args.goal}' - recorded at action #{aid}")
    print(f"  its {n} acceptance item(s) are kept verbatim in the record")
    return 0


def cmd_goal_resolve(args):
    """Settle a goal whose definition the two branches changed differently.

    `ponens trace merge --combine` deliberately does not choose here (see merge.py, goal divergence):
    a goal states what the work is FOR, so the merge records both versions, marks the goal contested
    and opens a `goal_divergence` residual. This is the command that residual points at.

    Choosing is an AMENDMENT like any other - it goes through `_record_amendment`, so the version not
    taken stays in the record rather than disappearing behind the one that won."""
    trace = load_trace(args.trace_file)
    goal = _find_goal(trace, args.goal)
    if goal is None:
        print(f"Error: no goal '{args.goal}'", file=sys.stderr)
        return 1
    contested = goal.get("contested") or []
    if not contested:
        print(f"Goal '{args.goal}' has nothing contested.")
        return 0
    picked = [c for c in contested if args.field is None or c.get("field") == args.field]
    if not picked:
        fields = ", ".join(sorted(c.get("field", "?") for c in contested))
        print(f"Error: '{args.field}' is not contested on '{args.goal}' (contested: {fields})", file=sys.stderr)
        return 1

    resolved_ids, fields_done = [], []
    for c in picked:
        f = c.get("field")
        was = copy.deepcopy(goal.get(f))
        goal[f] = copy.deepcopy(c.get(args.take))
        fields_done.append(f)
        if c.get("residual_id"):
            resolved_ids.append(c["residual_id"])
        contested.remove(c)
    if not contested:
        goal.pop("contested", None)

    aid = _record_amendment(
        trace, goal.get("id"), "goal_replaced", args.reason or f"merge divergence settled in favour of {args.take}",
        f"Settle contested {', '.join(fields_done)} on '{goal.get('id')}' - took {args.take}",
        was=was, by=args.by)

    # The residual is ADDRESSED, not deleted: the record should still show that the branches
    # disagreed and who settled it.
    for r in trace.get("residuals") or []:
        if r.get("residual_id") in resolved_ids:
            r["status"] = "addressed"
            r["resolution"] = {"status": "addressed", "by": args.by or "human",
                               "why": f"took {args.take}", "action_id": aid}
    _save_trace_fmt(args.trace_file, trace)
    print(f"Settled {', '.join(fields_done)} on '{goal.get('id')}' - took {args.take} (action #{aid})")
    if contested:
        print(f"  still contested: {', '.join(sorted(c.get('field', '?') for c in contested))}")
    return 0


def cmd_goal_ls(args):
    """Show goals with resolved status on the three axes (met / governed / certified) + uncovered clauses."""
    trace = load_trace(args.trace_file)
    if not trace.get("goals"):
        print("No goals in this trace.")
        return 0
    enriched = goalops.enrich(copy.deepcopy(trace))
    for g in enriched["goals"]:
        f = g.get("faithfulness", {})
        governed = g.get("governed")  # None = no policies declared
        flags = "MET" if f.get("met") else "not met"
        flags += " · GOVERNED" if governed is True else " · ungoverned" if governed is False else ""
        flags += " · CERTIFIED" if f.get("certified") else " · uncertified"
        print(f"\n{g.get('id')}: {g.get('intent', '')}")
        print(f"  {flags}  ({int(round(g.get('progress', 0) * 100))}% done)")
        # What was DONE under this goal, next to what the goal is ABOUT. These are different relations
        # and the gap between them is the point: a goal with thirty artifacts under it and two rooted in
        # criteria is a goal whose definition of done covers two things. Reported, never scored -
        # unrooted work is normal (reading the config is real work and evidences nothing), and scoring it
        # would push an author to invent criteria the evidence trivially satisfies.
        cov = g.get("coverage") or {}
        if cov.get("recorded"):
            kinds = ", ".join(f"{k} {n}" for k, n in (cov.get("unrooted_by_type") or {}).items())
            print(f"  work recorded under it: {cov['recorded']}"
                  f" - {cov.get('rooted', 0)} evidence a criterion,"
                  f" {cov.get('unrooted', 0)} evidence none" + (f" ({kinds})" if kinds else ""))
        for cid in (cov.get("criteria_unevidenced") or []):
            # UNKNOWN, not unmet. A criterion with nothing rooted in it has not failed; nothing answered it.
            print(f"  ? nothing in the record answers criterion {cid}")
        _print_amendments(trace, g.get("id"))
        for c in f.get("uncovered_clauses", []):
            print(f"  ! uncovered intent clause: {c}")
        for a in g.get("acceptance", []):
            # Typed criterion shows component:artifact + its resolved ref; legacy shows kind + evidence.
            if isinstance(a.get("component"), dict):
                comp = a["component"].get("function") or a["component"].get("symbol") or "?"
                art = goalops._artifact_type(a.get("evidence") or {}) or "?"
                tag, ref = f"{comp}:{art}", a.get("evidence_ref")
            else:
                tag, ref = (a.get("kind") or "criterion"), a.get("evidence")
            ev = f" -> {ref}" if ref else ""
            print(f"    {a['id']} [{tag}] {a.get('status')}: {a.get('label', '')}{ev}")
    return 0


# ================================================================
# Register subcommands under "trace" group
# ================================================================

def register(subparsers):
    """Register the 'trace' command group on the given subparsers object."""
    trace_parser = subparsers.add_parser("trace", help="Local trace management (init, build, check, view)")
    trace_sub = trace_parser.add_subparsers(dest="trace_command", required=True)

    # init
    p = trace_sub.add_parser("init", help="Create a new trace file")
    p.add_argument("trace_file", help="Path to trace JSON file")
    p.add_argument("--model", default="example-model", help="LLM model name")
    p.add_argument("--assistant", default="ponens", help="Assistant name")
    p.set_defaults(func=cmd_init)

    # trigger
    p = trace_sub.add_parser("trigger", help="Set the trigger event")
    p.add_argument("trace_file")
    p.add_argument("--type", required=True, choices=["TaskReceived", "TriggeredByEvent"])
    p.add_argument("--description", required=True)
    p.add_argument("--from-user", default=None)
    p.set_defaults(func=cmd_trigger)

    # action
    p = trace_sub.add_parser("action", help="Append an action to the trace")
    p.add_argument("trace_file")
    p.add_argument("--type", required=True, help="Action type (e.g. ReadFile, EditFile, Formalize)")
    p.add_argument("--label", required=True, help="Short description")
    p.add_argument("--rationale", required=True, help="Why this action was taken")
    p.add_argument("--category", default="activity", choices=["activity", "gateway", "reasoning"])
    p.add_argument("--inputs", default=None, help="Comma-separated input artifact IDs")
    p.add_argument("--outputs", default=None, help="Comma-separated output artifact IDs")
    p.add_argument("--detail", default=None, help="Extended description")
    p.add_argument("--result-summary", default=None, help="One-line result summary")
    p.add_argument("--evidence", default=None, help="File path for evidence (FileRef)")
    p.set_defaults(func=cmd_action)

    # artifact
    p = trace_sub.add_parser("artifact", help="Add an artifact to the trace")
    p.add_argument("trace_file")
    p.add_argument("--id", default=None, help="Artifact ID (auto-generated if omitted)")
    p.add_argument("--type", required=True, help="Artifact type (e.g. SourceCode, IMLModel)")
    p.add_argument("--name", required=True, help="Human-readable name")
    p.add_argument("--derived-from", default=None, help="Comma-separated parent artifact IDs")
    p.add_argument("--producer-action-id", type=int, default=None, help="Action that produced this")
    p.add_argument("--format", default=None, help="Format (e.g. python, iml, json)")
    p.add_argument("--summary", default=None, help="Brief description")
    p.set_defaults(func=cmd_artifact)

    # complete
    p = trace_sub.add_parser("complete", help="Mark the trace as completed")
    p.add_argument("trace_file")
    p.add_argument("--summary", default=None, help="Outcome summary")
    p.set_defaults(func=cmd_complete)

    # validate
    p = trace_sub.add_parser("validate", help="Validate the trace's structure")
    p.add_argument("trace_file")
    p.add_argument("--strict", action="store_true",
                   help="also check deep soundness: reference resolution, data-flow ordering, "
                        "verification lineage, phase coverage, and that enrich/grade run clean")
    p.add_argument("--all", action="store_true",
                   help="list every error, rather than summarising the ones that break a rule "
                        "already shown")
    p.add_argument("--no-schema", action="store_true",
                   help="skip the wire-schema check (ponens/schema/trace.v1_14.json)")
    p.set_defaults(func=cmd_validate)

    # schema
    p = trace_sub.add_parser("schema", help="Print the trace wire schema (JSON Schema), or its path")
    p.add_argument("--path", action="store_true", help="print only where the schema file is")
    p.set_defaults(func=cmd_schema)

    # fmt
    p = trace_sub.add_parser("fmt", help="Convert a trace between JSON and YAML")
    p.add_argument("trace_file")
    p.add_argument("--to", choices=["json", "yaml"], required=True, help="Target format")
    p.add_argument("-o", "--output", help="Write to this file (default: stdout)")
    p.set_defaults(func=cmd_fmt)

    # export (interchange)
    p = trace_sub.add_parser("export", help="Export a trace to an interchange format (W3C PROV-JSON)")
    p.add_argument("trace_file")
    p.add_argument("--to", choices=["prov"], default="prov",
                   help="Interchange target (prov = W3C PROV-JSON; see PROV_INTERCHANGE_v0_1.md)")
    p.add_argument("-o", "--output", help="Write to this file (default: stdout)")
    p.set_defaults(func=cmd_export)

    # sign (non-repudiation) — backends: ssh (default) | gpg | sigstore
    p = trace_sub.add_parser("sign", help="Cryptographically sign a trace (over its content_hash): ssh | gpg | sigstore")
    p.add_argument("trace_file")
    p.add_argument("--backend", choices=["ssh", "gpg", "sigstore"], default="ssh",
                   help="Signing backend (default: ssh)")
    p.add_argument("--key", default="~/.ssh/id_ed25519", help="SSH private key to sign with (ssh backend)")
    p.add_argument("--signer", help="Signer identity — ssh: key comment; gpg: key id/email (--local-user); "
                                    "sigstore: the OIDC identity (email) to record")
    p.add_argument("--role", help="Role of the signer, e.g. author | reviewer | auditor")
    p.add_argument("--disposition", choices=["approved", "rejected", "noted"], help="The sign-off decision")
    p.add_argument("--tsa", help="RFC-3161 Time-Stamping Authority URL — attach a trusted timestamp "
                                 "over the signature (e.g. https://freetsa.org/tsr)")
    p.add_argument("--oidc-issuer", help="OIDC issuer URL (sigstore backend)")
    p.add_argument("--identity-token", help="Ambient OIDC identity token (sigstore backend, non-interactive)")
    p.set_defaults(func=cmd_sign)

    # verify (check signatures) — dispatches on each signature's backend
    p = trace_sub.add_parser("verify", help="Verify a trace's signatures (ssh/gpg/sigstore); trust via a roster or identity")
    p.add_argument("trace_file")
    p.add_argument("--allowed-signers", help="ssh allowed_signers roster (git format); else ssh keys are valid-but-untrusted")
    p.add_argument("--gpg-roster", help="gpg roster: allowed key fingerprints (one per line); else gpg keys are untrusted")
    p.add_argument("--identity", help="sigstore: the cert identity (email) a signature must bind to; else untrusted")
    p.add_argument("--oidc-issuer", help="sigstore: the OIDC issuer the cert must come from")
    p.add_argument("--tsa-ca", help="TSA CA cert (PEM) to verify RFC-3161 timestamps against; else a "
                                    "present timestamp reads untrusted")
    p.add_argument("--require-trusted", action="store_true",
                   help="Fail unless every signature (and timestamp, if present) is trusted")
    p.set_defaults(func=cmd_verify)

    # check
    p = trace_sub.add_parser("check", help="Check the trace against policies")
    p.add_argument("trace_file")
    p.add_argument("--policy-file", default=None, help="External policy JSON file")
    p.add_argument("--strict", action="store_true", help="Treat warnings as errors")
    p.add_argument("--json", action="store_true", help="Emit policy_evaluations as JSON, each with the policy's name and severity (machine-readable; suppresses human output)")
    p.add_argument("--write", action="store_true", help="Stamp policy_evaluations into the trace file in place")
    p.set_defaults(func=cmd_check)

    # status
    p = trace_sub.add_parser("status", help="Show trace summary")
    p.add_argument("trace_file")
    p.add_argument("--web", action="store_true", help="Open the rich view in a browser")
    p.set_defaults(func=cmd_status)

    # residuals (view)
    from . import blame as _blame
    _blame.register(trace_sub)
    from . import overview as _overview
    _overview.register(trace_sub)
    from . import query as _query
    _query.register(trace_sub)

    p = trace_sub.add_parser("residuals", help="List the residual surface (declared negative space)")
    p.add_argument("trace_file")
    p.add_argument("--json", action="store_true", help="Output raw JSON")
    p.add_argument("--derived", action="store_true", help="Also include computed stale-evidence residuals")
    p.add_argument("--web", action="store_true", help="Open the rich view in a browser")
    p.set_defaults(func=cmd_residuals)

    # resolve (goal acceptance -> live status against the trace)
    p = trace_sub.add_parser("resolve", help="Resolve each goal's acceptance items against the trace")
    p.add_argument("trace_file")
    p.add_argument("--goals", help="External goals file to merge before resolving")
    p.add_argument("--json", action="store_true", help="Output raw JSON")
    p.set_defaults(func=cmd_resolve)

    # enrich (one projection carrying all derived views for a thin viewer)
    p = trace_sub.add_parser("next", help="What to do next: blocked items to fix, required items to establish, stale evidence to refresh, open gaps with a suggested check")
    p.add_argument("trace_file")
    p.add_argument("--json", action="store_true")
    p.add_argument("--limit", type=int, default=None)
    p.set_defaults(func=cmd_next)
    p = trace_sub.add_parser("enrich", help="Augment the trace with resolved acceptance, derived residuals, cones")
    p.add_argument("trace_file")
    p.add_argument("--goals", help="External goals file to merge before enriching")
    p.add_argument("-o", "--output", help="Write the enriched trace here (default: stdout)")
    p.set_defaults(func=cmd_enrich)

    # merge (carry forward the provably-unaffected standing results, flag the rest)
    p = trace_sub.add_parser("merge", help="Combine two traces: carry forward the provably-unaffected, flag the rest for re-reasoning")
    p.add_argument("ours", help="Our trace (the standing results to carry or re-reason)")
    p.add_argument("theirs", help="Their trace (the incoming changes)")
    p.add_argument("--base", default=None, help="Common ancestor trace for 3-way delta attribution")
    p.add_argument("--combine", "--emit-trace", dest="combine", action="store_true",
                   help="Emit a materialized MERGED TRACE (validate/enrich/check-able) instead of the report")
    p.add_argument("-o", "--output", help="Write the merge report (or merged trace) here (default: stdout)")
    p.set_defaults(func=cmd_merge)

    # residual (declare)
    rp = trace_sub.add_parser("residual", help="Declare a residual (a gap the trace does not establish)")
    rp_sub = rp.add_subparsers(dest="residual_command", required=True)
    p = rp_sub.add_parser("add", help="Declare a residual")
    p.add_argument("trace_file")
    p.add_argument("--kind", required=True, choices=sorted(RESIDUAL_KINDS))
    p.add_argument("--defeater-kind", choices=sorted(DEFEATER_KINDS),
                   help="For --kind defeater: what the counter-evidence attacks (rebuts|undermines|undercuts)")
    p.add_argument("--severity", default="medium", choices=["info", "low", "medium", "high", "critical"])
    p.add_argument("--statement", required=True, help="The gap, or (for a defeater) the challenge, in plain language")
    p.add_argument("--target-type", choices=["trace", "action", "artifact", "policy"])
    p.add_argument("--target-id")
    p.add_argument("--suggested-check", help="How a reviewer could close it")
    p.add_argument("--introduced-by", type=int, metavar="ACTION_ID",
                   help="The action that surfaced this gap - what a reader clicks to see where it came from")
    p.add_argument("--related", action="append", help="Related artifact id (repeatable)")
    p.add_argument("--status", default="open", choices=sorted(RESIDUAL_STATUSES))
    p.add_argument("--tag", action="append", help="Tag (repeatable)")
    p.set_defaults(func=cmd_residual_add)

    p = rp_sub.add_parser("resolve", help="Close a residual by APPENDING the decision (never by editing it out)")
    p.add_argument("trace_file")
    p.add_argument("residual_id", help="The residual to close, e.g. r1")
    p.add_argument("--status", required=True, choices=list(lineage.RESOLUTION_STATUSES),
                   help="acknowledged = seen and accepted as a known gap; addressed = closed by evidence; "
                        "waived = accepted as a permanent limitation")
    p.add_argument("--justification", required=True,
                   help="Why it is closed - the evidence that closed it, or the reasoning that justifies "
                        "accepting it. Recorded verbatim, so a reviewer sees WHY")
    p.add_argument("--evidence", action="append", metavar="ARTIFACT_ID",
                   help="The artifact that closed it (repeatable) - expected for --status addressed")
    p.add_argument("--by", help="Who decided (a name, handle or email)")
    p.add_argument("--at", help="When, as an ISO-8601 instant (default: now)")
    p.set_defaults(func=cmd_residual_resolve)

    p = rp_sub.add_parser("contest", help="Invalidate a justification without removing it (declare a defeater against it)")
    p.add_argument("trace_file")
    p.add_argument("resolution_id", help="The resolution whose grounds are contested, e.g. rr1")
    p.add_argument("--reason", required=True, help="Why the justification does not hold")
    p.add_argument("--defeater-kind", default="undermines", choices=sorted(DEFEATER_KINDS),
                   help="rebuts = the conclusion is false; undermines = the grounds are unsound; "
                        "undercuts = the grounds do not support the conclusion (default: undermines)")
    p.add_argument("--severity", default="high", choices=["info", "low", "medium", "high", "critical"])
    p.add_argument("--by", help="Who is objecting")
    p.set_defaults(func=cmd_residual_contest)

    # meta (curate the narrative layer)
    mp = trace_sub.add_parser("meta", help="Curate the meta-action narrative (scrub the raw directives)")
    mp_sub = mp.add_subparsers(dest="meta_command", required=True)
    q = mp_sub.add_parser("ls", help="List meta-actions and how curated each is")
    q.add_argument("trace_file")
    q.set_defaults(func=cmd_meta_ls)
    q = mp_sub.add_parser("set", help="Rewrite a meta-action's title/intent/outcome (marks it curated)")
    q.add_argument("trace_file")
    q.add_argument("meta_id")
    q.add_argument("--title")
    q.add_argument("--intent")
    q.add_argument("--outcome")
    q.add_argument("--status", choices=sorted(META_STATUSES))
    q.set_defaults(func=cmd_meta_set)
    q = mp_sub.add_parser("merge", help="Fold dead-ends into one meta-action")
    q.add_argument("trace_file")
    q.add_argument("into", help="The meta-action to keep")
    q.add_argument("meta_ids", nargs="+", help="Meta-actions to fold in and remove")
    q.set_defaults(func=cmd_meta_merge)
    q = mp_sub.add_parser("drop", help="Remove a meta-action (its actions remain, ungrouped)")
    q.add_argument("trace_file")
    q.add_argument("meta_id")
    q.set_defaults(func=cmd_meta_drop)

    # goal — author / extend / certify / inspect the §18 goal (parity with the desktop's declare_goal)
    gp = trace_sub.add_parser("goal", help="Declare, extend, certify, or inspect the session goal (definition of done)")
    gp_sub = gp.add_subparsers(dest="goal_command", required=True)

    q = gp_sub.add_parser("set", help="Declare (or replace) the goal: intent + definition of done")
    q.add_argument("trace_file")
    q.add_argument("--intent", help="What is being changed and why (the USER's intent)")
    q.add_argument("--scope", help="Comma-separated files/symbols the goal touches")
    q.add_argument("--clause", action="append", help="An intent clause (repeatable) -- split the intent into checkable pieces")
    q.add_argument("--intent-author", dest="intent_author", default="human", choices=["human", "agent", "reviewer"])
    q.add_argument("--id", default="session-goal", help="Goal id (default: session-goal)")
    q.add_argument("--json", help="Load the full goal (incl. acceptance) from a JSON file, or - for stdin")
    q.add_argument("--reason", help="Required only when REPLACING an existing goal: why the definition "
                                    "of done changed (the previous one is kept in the record)")
    q.add_argument("--by", help="Who decided")
    q.set_defaults(func=cmd_goal_set)

    q = gp_sub.add_parser("accept", help="Add an acceptance item (a piece of the definition of done)")
    q.add_argument("trace_file")
    q.add_argument("--goal", default="session-goal", help="Which goal (default: session-goal)")
    q.add_argument("--kind", required=True, choices=["property", "change", "obligation", "gap"])
    q.add_argument("--label", required=True, help="Plain-language statement of this piece of 'done'")
    q.add_argument("--symbol", help="binding: function/symbol (property, change)")
    q.add_argument("--property", help="binding: property keyword (property)")
    q.add_argument("--policy-id", dest="policy_id", help="binding: policy id (obligation)")
    q.add_argument("--residual-id", dest="residual_id", help="binding: residual id (gap)")
    q.add_argument("--file", help="binding: file")
    q.add_argument("--covers", action="append", help="Which intent clause(s) this item covers (repeatable)")
    q.add_argument("--optional", action="store_true", help="Mark not-required (default: required)")
    q.add_argument("--author", default="agent", choices=["human", "agent", "reviewer"], help="Who authored this criterion (default: agent)")
    q.add_argument("--id", help="Item id (default: auto s1, s2, ...)")
    q.set_defaults(func=cmd_goal_accept)

    q = gp_sub.add_parser("certify", help="Record a non-doer's sign-off that the definition of done is RIGHT")
    q.add_argument("trace_file")
    q.add_argument("--goal", default="session-goal")
    q.add_argument("--by", required=True, choices=["human", "reviewer"], help="The non-doer reviewer")
    q.add_argument("--verdict", default="approved", choices=["approved", "changes-requested"])
    q.add_argument("--note")
    q.set_defaults(func=cmd_goal_certify)

    q = gp_sub.add_parser("drop", help="Withdraw an acceptance item (kept in the record, out of the definition of done)")
    q.add_argument("trace_file")
    q.add_argument("item_id", help="Acceptance item id (e.g. s2)")
    q.add_argument("--goal", default="session-goal")
    q.add_argument("--reason", required=True,
                   help="Why this is no longer part of 'done'. Narrowing the bar without saying why is "
                        "the one edit that makes a goal read met when it is not")
    q.add_argument("--by", help="Who decided")
    q.set_defaults(func=cmd_goal_drop)

    q = gp_sub.add_parser("rm", help="Withdraw a goal (kept in the record)")
    q.add_argument("trace_file")
    q.add_argument("--goal", default="session-goal", help="Goal id to withdraw (default: session-goal)")
    q.add_argument("--reason", required=True, help="Why this goal is no longer being pursued")
    q.add_argument("--by", help="Who decided")
    q.set_defaults(func=cmd_goal_rm)

    q = gp_sub.add_parser("resolve", help="Settle a goal the merge found contested (the merge does not choose)")
    q.add_argument("trace_file")
    q.add_argument("goal", nargs="?", default="session-goal", help="Goal id (default: session-goal)")
    q.add_argument("--take", required=True, choices=["ours", "theirs"], help="Which side's wording to adopt")
    q.add_argument("--field", help="Settle just this field (default: every contested field on the goal)")
    q.add_argument("--reason", help="Why this side. The record keeps the version not taken either way")
    q.add_argument("--by", help="Who decided")
    q.set_defaults(func=cmd_goal_resolve)

    q = gp_sub.add_parser("ls", help="Show goals with resolved status + faithfulness (met vs certified)")
    q.add_argument("trace_file")
    q.set_defaults(func=cmd_goal_ls)

    # retitle (top-level narrative)
    p = trace_sub.add_parser("retitle", help="Set the trace's title and/or outcome summary")
    p.add_argument("trace_file")
    p.add_argument("--title")
    p.add_argument("--outcome")
    p.set_defaults(func=cmd_retitle)

    # review-ready
    p = trace_sub.add_parser("review-ready", help="Check the trace is complete enough to review (incl. the negatives)")
    p.add_argument("trace_file")
    p.set_defaults(func=cmd_review_ready)

    # reproduce
    p = trace_sub.add_parser("reproduce", help="Replay reproducible commands and report divergence from the record")
    p.add_argument("trace_file")
    p.add_argument("--run", action="store_true", help="Execute the safe commands (default: dry run)")
    p.set_defaults(func=cmd_reproduce)

    # replay (ReproductionBundle — engine re-execution against the object store; Gap 4)
    p = trace_sub.add_parser("replay", help="Replay ReproductionBundle artifacts against the object store")
    p.add_argument("trace_file")
    p.add_argument("--run", action="store_true", help="Execute the environment's replay command (default: dry)")
    p.add_argument("--objects-dir", default=None,
                   help="Object store dir (default: $PONENS_OBJECTS_DIR or .ponens/objects)")
    p.set_defaults(func=cmd_replay)

    # grade
    p = trace_sub.add_parser("grade", help="Grade the trace's quality across dimensions")
    p.add_argument("trace_file")
    p.add_argument("--json", action="store_true", help="Output raw JSON")
    p.set_defaults(func=cmd_grade)

    # report (Markdown summary — e.g. a PR comment body)
    p = trace_sub.add_parser("report", help="Markdown summary of the trace (grade, gaps) for a PR comment")
    p.add_argument("trace_file")
    p.set_defaults(func=cmd_report)

    # view
    p = trace_sub.add_parser("view", help="Open trace in the visualizer")
    p.add_argument("trace_file")
    p.add_argument("-o", "--out", help="Write the self-contained viewer HTML here instead of launching")
    p.set_defaults(func=cmd_view)
