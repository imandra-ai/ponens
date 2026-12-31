"""Goal operations over a trace: acceptance resolution, stale-evidence, the relevance cone, enrich.

A goal lives in the trace as `trace.goals[]` (intent + scope + acceptance items). These functions are
the trace-level logic that used to live in the desktop app's TypeScript (goalResolve / staleness /
goalSlice); keeping it here means the coding agent stays a thin viewer and ponens owns the reasoning
over the trace.

Goal shape (in the trace):
    {id, intent, scope: [str], status, acceptance: [item, ...]}
Acceptance item:
    {id, kind: change|property|gap|obligation, label, status, binding: {...}}
Bindings (snake_case, matching the rest of the trace):
    change: {symbol, file?}   property: {symbol?, property?}   gap: {residual_id}   obligation: {policy_id}
"""

import copy
import hashlib
import re

from . import lineage  # artifact provenance primitive — dependency-free, no import cycle


def _lc(s):
    return str(s if s is not None else "").lower()


def _payload(a):
    return (a or {}).get("payload") or {}


def _binding(item):
    return (item or {}).get("binding") or {}


def _vg_matches(vg, sym, prop):
    """Does a VerificationGoal match a `property` binding {symbol?, property?}?

    The property keyword (if given) must appear in the goal's description. The symbol (if given)
    must equal the goal's `target_symbol` -- BUT when the goal carries no `target_symbol` (the common
    case for check_vg-recorded goals, which describe the property, not the code symbol), we cannot
    disqualify on symbol and instead rely on the property keyword having pinned the match."""
    payload = _payload(vg)
    if prop and _lc(prop) not in _lc(payload.get("description")):
        return False
    if not sym:
        return True
    tsym = payload.get("target_symbol")
    if tsym:
        return tsym == sym
    # No target_symbol to check against: accept only if a property keyword already pinned it.
    return bool(prop)


# ================================================================
# Acceptance resolution (was goalResolve.ts)
# ================================================================

# --- Goal Contract v0.1 §4: typed criteria resolved by artifact LINEAGE (not description text) ------
#
# A criterion is `component` + `evidence: {artifact: <type>}`. It is MET when an artifact of that TYPE
# is present in the component's lineage — that is all. Whether the evidence was derived CORRECTLY (a
# proof that is proved and autoformalized, a test suite that passes, a decomposition of enough regions,
# a diff that is reviewed) is a POLICY judgment — the GOVERNED axis — never decided here. Keeping the
# two apart is deliberate: met = "the evidence exists", governed = "the evidence is good enough".


def _artifact_type(ev):
    """The artifact TYPE a typed criterion requires as its evidence. Accepts `artifact` (canonical),
    or `artifact_type` / `type` as tolerant aliases.

    `evidence` carries two shapes and only the object one is a type requirement: a plain string is an
    artifact ID - a pointer to evidence that already exists - which names no type. Return None for it,
    which every caller already handles as "untyped criterion"."""
    if not isinstance(ev, dict):
        return None
    return ev.get("artifact") or ev.get("artifact_type") or ev.get("type")


# The goal-contract evidence vocabulary and the trace's `artifact_type` vocabulary diverge for a few
# types — most importantly a region decomposition, which authors name `Decomposition` but the trace
# records as `StateSpaceAnalysisResult`. Without this bridge EVERY `Decomposition` criterion stays
# `todo` even when the decomposition plainly exists. Canonicalize both sides before comparing.
_ART_TYPE_ALIASES = {
    "decomposition": "decomposition",
    "statespaceanalysisresult": "decomposition",
    "regiondecomposition": "decomposition",
    "decomp": "decomposition",
    "generatedtests": "generatedtests",
    "tests": "generatedtests",
}


def _canon_art_type(s):
    """Fold artifact-type spellings to a canonical key for cross-vocabulary comparison (case-, space-,
    and underscore-insensitive)."""
    k = (s or "").lower().replace("_", "").replace(" ", "")
    return _ART_TYPE_ALIASES.get(k, k)


# Evidence that names the property it settled. A verdict carries its VerificationGoal's description; a
# conformance result names the reference entry it was judged against. Everything else - a decomposition,
# generated tests, a model, a diff - evidences a SUBJECT, not a claim about it.
_PROPERTY_BEARING = {"verificationresult", "conformanceresult"}


def _states_property(art, trace):
    """Does this evidence say what property it checked - a goal it discharged, a description, or the
    properties it reports? A decomposition, a diff or an undescribed test run does not."""
    p = _payload(art)
    if p.get("goal_artifact_id") or p.get("description") or p.get("property") or p.get("properties"):
        return True
    res = p.get("result") or {}
    return any(isinstance(res.get(k), dict) and res[k].get("properties") for k in ("proved", "refuted", "unknown"))


def _ws(s):
    """Whitespace collapsed - case kept: an exact statement is compared as written (Lean is case-sensitive)."""
    return " ".join(str(s if s is not None else "").split())


def _without_subject(text, subjects):
    """The words with a leading mention of the criterion's own subject taken off: "fee_for is never negative" says
    "never negative" of fee_for. Only the subject's name, and the verb after it - never a qualifier, which is
    exactly what an exact match keeps out ("for positive amounts, ...", "... unless refunded")."""
    t = " ".join(str(text or "").lower().split())
    for name in sorted({str(x).lower() for x in subjects if x}, key=len, reverse=True):
        m = re.match(r"%s\s+(?:(?:is|are|stays|remains|returns|has|never|always)\s+)?" % re.escape(name), t)
        if m:
            # The verb belongs to the claim when the criterion says it too ("never negative"): keep it then.
            rest = t[len(name):].strip()
            return rest if rest.split(" ", 1)[0] in ("never", "always") else t[m.end():]
    return t


def _asserts_property(art, prop, trace, exact=False, subjects=()):
    """Is this evidence about the named property? Matched against the goal the verdict came from (its
    `description`) and against the properties the verdict itself reports. Case-insensitive. By default a
    substring: a criterion is authored by a person quoting the property, not by pasting an identifier.

    `exact` (a criterion's `property_match: "exact"`): the property must BE one of them, case and spacing
    aside. A substring lets a weaker claim answer a stronger criterion - "never negative" is a substring
    of "never negative unless refunded" - so a producer that can tell its agent the property's exact
    words asks for this, and leaves overlapping wording to a person (`candidates`, `linked_evidence`)."""
    want = " ".join(str(prop).lower().split())
    if not want:
        return True
    p = _payload(art)
    hay = []
    gid = p.get("goal_artifact_id")
    if gid:
        g = next((a for a in trace.get("artifacts", []) if a.get("artifact_id") == gid), None)
        if g:
            gp = _payload(g)
            hay += [gp.get("description") or "", gp.get("src") or ""]
    res = p.get("result") or {}
    for k in ("proved", "refuted", "unknown"):
        v = res.get(k)
        if isinstance(v, dict):
            hay += [str(x) for x in (v.get("properties") or [])]
    hay += [p.get("description") or "", p.get("property") or ""]
    hay += [str(x) for x in (p.get("properties") or []) if isinstance(x, str)]
    if exact:
        want = _without_subject(want, subjects)
        return any(want == _without_subject(h, subjects) for h in hay if h)
    return any(want in " ".join(str(h).lower().split()) for h in hay if h)


def _property_text(art, trace):
    """What property this evidence says it checked, in its own words - for a person deciding whether it
    answers a criterion worded otherwise."""
    p = _payload(art)
    gid = p.get("goal_artifact_id")
    g = next((a for a in trace.get("artifacts", []) if a.get("artifact_id") == gid), None) if gid else None
    for t in [_payload(g).get("description") if g else None, p.get("description"), p.get("property"),
              *[x for x in (p.get("properties") or []) if isinstance(x, str)]]:
        if t:
            return str(t)
    return ""


def _overlaps(art, prop, trace):
    """Worded alike, not the same: one of the evidence's properties contains the criterion's words, or is
    contained in them. A candidate for a person to link - never met on its own."""
    want = " ".join(str(prop).lower().split())
    p = _payload(art)
    gid = p.get("goal_artifact_id")
    g = next((a for a in trace.get("artifacts", []) if a.get("artifact_id") == gid), None) if gid else None
    hay = [_payload(g).get("description") if g else None, p.get("description"), p.get("property"),
           *[x for x in (p.get("properties") or []) if isinstance(x, str)]]
    for h in hay:
        h = " ".join(str(h or "").lower().split())
        if h and (want in h or h in want):
            return True
    return False


# What a criterion can be ABOUT. A function (or the symbol a formalization gave it) is the original case,
# resolved by lineage. But "the migration is tested", "the endpoint still conforms to its contract" and
# "the dependency was license-checked" are criteria too, about a FILE or a named SUBJECT that no symbol
# stands for. Without these, such a criterion was silently not typed at all - it fell through to the
# legacy path and read as "no evidence yet" with the evidence sitting in the record.
_SYMBOL_KEYS = ("function", "function_", "symbol")
_FILE_KEYS = ("file", "path")


def _component_parts(compd):
    """(symbols, files, subjects) a criterion's component names. `subjects` is every other key - an
    `endpoint`, `table`, `config`, `dependency`, `module` - kept as {kind: value}."""
    compd = compd if isinstance(compd, dict) else {}
    symbols, seen = [], set()
    for k in _SYMBOL_KEYS:
        c = compd.get(k)
        if c and c not in seen:
            seen.add(c)
            symbols.append(c)
    files = [compd[k] for k in _FILE_KEYS if isinstance(compd.get(k), str) and compd.get(k)]
    subjects = {k: v for k, v in compd.items() if k not in _SYMBOL_KEYS + _FILE_KEYS and isinstance(v, str) and v}
    return symbols, files, subjects


def _component_label(compd):
    symbols, files, subjects = _component_parts(compd)
    if symbols:
        return symbols[0]
    if files:
        return files[0]
    if subjects:
        k, v = next(iter(subjects.items()))
        return f"{k} {v}"
    return None


def _file_matches(want, got):
    import fnmatch
    return fnmatch.fnmatch(got, want) if any(ch in want for ch in "*?[") else got == want


def _about_component(a, compd, trace):
    """Does artifact `a` rest on the component? Symbols by lineage (renames and module-qualified names
    included); a file or a subject by what the artifact - or anything it derives from - names:
    `payload.file` / `path` / `files`, and `payload.<kind>`, its plural, or `subject` for a subject."""
    symbols, files, subjects = _component_parts(compd)
    aid = a.get("artifact_id")
    if symbols and any(lineage.roots_in_component(aid, c, trace) for c in symbols):
        return True
    if not files and not subjects:
        return False
    for x in lineage.lineage_artifacts(aid, trace):
        p = _payload(x)
        named = [v for v in (p.get("file"), p.get("path")) if isinstance(v, str)]
        named += [v for v in (p.get("files") or []) if isinstance(v, str)]
        if any(_file_matches(f, n) for f in files for n in named):
            return True
        for kind, value in subjects.items():
            plural = kind[:-1] + "ies" if kind.endswith("y") else kind + "s"      # dependency -> dependencies
            many = p.get(plural)
            # `subject` as a plain name, or stated in full - {kind, name} - as an edit states what it changed.
            sub = p.get("subject")
            if p.get(kind) == value or (isinstance(many, list) and value in many) or sub == value \
                    or (isinstance(sub, dict) and str(sub.get("kind", "")).lower() == kind.lower() and sub.get("name") == value):
                return True
    return False


def _resolve_typed(item, trace, gate_defeater=True, gate_fresh=False):
    """Resolve a typed criterion (`component` + `evidence: {artifact}`) by lineage: MET iff an artifact
    of the required type roots in the component. Quality of derivation is left to policies. Returns a
    resolution dict, or None if the item is not a typed criterion (caller falls back to legacy).

    `gate_defeater` / `gate_fresh` are the role gates (§8.8): the defaults reproduce today's behavior
    exactly (defeater-gated, not freshness-gated); `met` clears `gate_defeater`, `governed` sets both."""
    compd = item.get("component") or {}
    # A criterion may name the source `function` (for display / authoring) AND a formal `symbol` — the
    # name the engine actually gave the formalization (e.g. source `clamp` -> IML `clamp_decomp`). The
    # two can differ, so accept evidence rooting in EITHER (see `_about_component`). Or it may name a
    # file or a subject instead of a symbol.
    symbols, files, subjects = _component_parts(compd)
    has_component = bool(symbols or files or subjects)
    art_type = _artifact_type(item.get("evidence") or {})
    reference = item.get("reference")
    # A PROJECT-level criterion (TRACE_SPEC §11.2) names a reference but no component: it is met by any
    # evidence of the required type judged against that reference, whatever symbols the producer mapped.
    if not art_type or (not has_component and not reference):
        return None
    keep = {"status": item.get("status", "todo"), "from_trace": False, "evidence": None}
    want_type = _canon_art_type(art_type)
    matches = [a for a in trace.get("artifacts", [])
               if _canon_art_type(a.get("artifact_type")) == want_type
               and (not has_component or _about_component(a, compd, trace))]
    # A criterion that names a REFERENCE (TRACE_SPEC §11.2: a binding's catalogue entry) is met only by
    # evidence judged AGAINST that reference — `payload.reference_artifact_id` must match. A proof of some
    # other property of the same component is not conformance to the entry.
    if reference:
        matches = [a for a in matches if _payload(a).get("reference_artifact_id") == reference]
    # A criterion may also name the PROPERTY it is about, which is what makes a multi-property goal
    # statable at all. Without it a criterion can only say "this component has evidence of this type",
    # so "allowed_cents stays within the ceiling" and "allowed_cents is never negative" are the SAME
    # criterion to the resolver - the first VerificationResult for the component marks both met. The
    # producer-side check refuses that pair outright, which is correct and leaves the ordinary
    # two-property goal unstatable.
    #
    # The join is already in the trace: a VerificationResult names its `goal_artifact_id`, and the goal
    # carries the property text as its `description`. Same shape as the `reference` narrowing above.
    prop = item.get("property")
    # A person LINKED evidence to this criterion (`linked_evidence`): it answers it whatever its wording -
    # still of the required type, about the component, and judged by its own verdict below. Kept aside
    # before any narrowing by wording or statement.
    linked = set(item.get("linked_evidence") or [])
    linked_matches = [a for a in matches if a.get("artifact_id") in linked]
    candidates = []
    # An EXACT STATEMENT (statement integrity): the criterion is met only by evidence that reports the very
    # statement - the producer puts it there only when the checker accepted the result as proving exactly
    # it (Lean's kernel: `example : <statement> := @theorem`). Compared whitespace aside, case kept; never a
    # substring: "P" is part of "P -> Q", which is a different statement. Words are not consulted.
    statement = item.get("statement")
    if statement:
        matches = [a for a in matches if _ws(_payload(a).get("statement")) == _ws(statement)]
        prop = None
    # ONLY for evidence that can assert a property. A VerificationResult names the goal it discharged,
    # so narrowing by property is exactly right there - it is what makes a two-property goal statable at
    # all. A DECOMPOSITION asserts nothing: it enumerates the cases a function has, and there is one per
    # function rather than one per property, so `_asserts_property` is false for every decomposition
    # ever produced and the criterion could never resolve.
    #
    # Measured: `contradiction` declared `component: should_retry, evidence: Decomposition, property:
    # "should_retry returns False for 4xx responses"`, the record held three decompositions of
    # `should_retry` that `roots_in_component` matched exactly, and the criterion stayed `todo`. Drop the
    # narrowing and the same record resolves `done` off `fr6-regions`. The agent writes `property`
    # because the tool description tells it to, so this was reachable by following the instructions.
    #
    # Two property-narrowed Decomposition criteria over one function then both resolve off one artifact,
    # and that is correct rather than a leak: a decomposition is exhaustive over that function's cases,
    # so it evidences every question about them equally. What it does NOT do is prove any of them, which
    # is the difference the evidence TYPE already carries.
    #
    # Generalized: evidence is judged by the property it SAYS it checked. A verdict type always can (a
    # proof of an unnamed goal does not answer a named one); any other evidence is narrowed exactly when
    # it names a property - a test run described as "stays within the ceiling" is not evidence that the
    # function "is never negative". Evidence that names none (a decomposition, a diff) is about its
    # subject, and matches whatever property is asked of that subject.
    if prop:
        exact = item.get("property_match") == "exact"
        bearing = lambda a: _canon_art_type(art_type) in _PROPERTY_BEARING or _states_property(a, trace)
        narrowed = [a for a in matches if not bearing(a) or _asserts_property(a, prop, trace, exact=exact, subjects=symbols)]
        if exact:
            candidates = [{"artifact_id": a.get("artifact_id"), "property": _property_text(a, trace)}
                          for a in matches if bearing(a) and a not in narrowed and _overlaps(a, prop, trace)]
        matches = narrowed
    matches = matches + [a for a in linked_matches if a not in matches]
    if not matches:
        return {**keep, **({"candidates": candidates} if candidates else {})}
    when = lineage.step_time(trace)
    a = max(matches, key=lambda x: when(x.get("producer_action_id")))  # the latest such artifact, in time
    aid = a.get("artifact_id")
    # Counter-evidence (§13 Defeater / §18.2): an OPEN defeater contesting the evidence (or the provenance
    # it derives from) blocks the criterion — a contested result is never done, exactly like the legacy
    # property path. This is what makes a FAILING conformance (its ConformanceResult carries an undermines
    # defeater) leave a `conformance` criterion unmet, not silently `done` on mere existence. Role-gated:
    # the default (and `governed`) apply it; `met` = mere existence, so it does not.
    # The evidence's OWN verdict comes first. The defeater gate above is for evidence somebody
    # DISPUTES; this is for evidence that says no on its own face. Relying on the defeater alone made
    # the criterion met whenever a producer emitted `status: failed` and did not also mint one - a
    # failing conformance read as 100% done. A result that says the code does NOT conform is not
    # weak evidence for conformance, it is evidence against it, so this is not role-gated: under
    # `met` the question is whether the required evidence exists, and a refutation is not that
    # evidence.
    # Role-gated exactly like the defeater gate below, and for the same reason: `met` asks only whether
    # the artifact EXISTS, the default and `governed` ask whether it establishes anything.
    verdict = _evidence_verdict(a)
    if gate_defeater and verdict == "negative":
        return {"status": "blocked", "from_trace": True, "evidence": aid}
    if gate_defeater and verdict == "inconclusive":
        return {"status": "doing", "from_trace": True, "evidence": aid}
    contest_ids = {aid} | set(a.get("derived_from") or [])
    if gate_defeater and _open_defeater_contests(contest_ids, trace):
        return {"status": "blocked", "from_trace": True, "evidence": aid}
    # Freshness (§18.3): `governed` additionally requires the evidence be non-stale.
    if gate_fresh and _evidence_stale(aid, trace):
        return {"status": "blocked", "from_trace": True, "evidence": aid}
    return {"status": "done", "from_trace": True, "evidence": aid}


# What an evidence artifact's own `status` says about the claim it is offered for. Only recognized
# values are judged: an artifact with no status (a Diff, a decomposition, generated tests) is evidence
# by existing, and an unrecognized one is not second-guessed here.
# A person's review is a verdict too: an approval establishes, a refusal is evidence AGAINST - it must
# never read as "a review exists, so the criterion is met".
_POSITIVE_VERDICTS = {"proved", "sat", "passed", "matched", "approved", "accepted"}
_NEGATIVE_VERDICTS = {"refuted", "failed", "mismatched", "rejected", "changes_requested", "denied"}
# `bounded` (1.15): it holds within stated bounds - neither meets a criterion nor blocks one.
_INCONCLUSIVE_VERDICTS = {"unknown", "partial", "pending", "error", "bounded"}


def _evidence_verdict(a):
    """"positive" | "negative" | "inconclusive" | None (no verdict of its own)."""
    # Evidence someone else was asked to reproduce and could not - a negative claim ("nothing else calls
    # this") whose search did not come back the same - establishes nothing yet.
    if _payload(a).get("confirmed") is False:
        return "inconclusive"
    st = _lc(_payload(a).get("status"))
    if not st:
        return None
    if st in _NEGATIVE_VERDICTS:
        return "negative"
    if st in _INCONCLUSIVE_VERDICTS:
        return "inconclusive"
    return "positive" if st in _POSITIVE_VERDICTS else None


def _open_defeater_contests(ids, trace):
    """True if an OPEN `Defeater` residual (§13) targets any artifact id in `ids` — i.e. there is live
    counter-evidence against that claim, so it is contested (§18.2)."""
    ids = set(ids)
    for r in lineage.residual_surface(trace):
        if _lc(r.get("kind")) != "defeater" or _lc(r.get("status") or "open") != "open":
            continue
        refs = set(r.get("related_artifact_ids") or [])
        tgt = (r.get("target") or {}).get("target_id")
        if tgt:
            refs.add(tgt)
        if refs & ids:
            return True
    return False


# ================================================================
# §8.8 property-language front-end: formula AST + recursive evaluator (Phase 1)
# ================================================================
#
# The evidence logic is the design of record for acceptance; its LEAF ATOMS already exist (the kind /
# typed resolution in `_resolve_criterion` below). Phase 1 adds the COMBINATOR layer so criteria
# compose. A `formula` is JSON the agent can author:
#     {"atom": <criterion>, "role"?: "met"|"governed"}   -- a leaf; <criterion> is the legacy item shape
#     {"and": [F, ...]}   {"or": [F, ...]}   {"not": F}   {"implies": [F, F]}
# `role` (inherited down a subtree) gates HOW an atom is judged, orthogonal to the boolean shape:
#     (default, no role) -- today's behavior: the evidence EXISTS and is UNCONTESTED (defeater-gated),
#                           NOT freshness-gated. A desugared legacy item uses this → identical results.
#     "met"              -- the evidence merely EXISTS (no defeater / no freshness gate).
#     "governed"         -- EXISTS and UNCONTESTED and FRESH (§18.3).
# Phase 1 = combinators + roles only. Selectors / quantifiers (forall/exists over glob/module/tag) and
# stable property ids (properties(S)) are later phases; the AST is shaped to accept a future
# {"forall": {"in": <selector>, "holds": F}} node without disturbing this layer.


def _evidence_stale(aid, trace):
    """True if an OPEN stale/detached residual (§18.3) targets `aid`. Used only by the `governed`
    role; recomputed per governed atom (Phase 1 simplicity — `governed` is opt-in and rare)."""
    if not aid:
        return False
    return any((r.get("target") or {}).get("target_id") == aid for r in stale_evidence(trace))


def _resolve_criterion(item, trace, gate_defeater=True, gate_fresh=False):
    """Resolve ONE leaf criterion (an atom) to {status, from_trace, evidence}. This is the historical
    kind-switch, now parameterized by the two gates the role selects. The defaults
    (gate_defeater=True, gate_fresh=False) are exactly today's behavior."""
    # Goal Contract typed criterion (component + evidence) → resolve by lineage (§4), not text. A
    # project-level criterion (§11.2) has a `reference` and no component: typed as well.
    if item.get("evidence") is not None and (item.get("component") is not None or item.get("reference")):
        typed = _resolve_typed(item, trace, gate_defeater, gate_fresh)
        if typed is not None:
            return typed
    keep = {"status": item.get("status", "todo"), "from_trace": False, "evidence": None}
    binding = item.get("binding")
    if not binding:
        return keep
    kind = item.get("kind")
    arts = trace.get("artifacts", [])

    if kind == "obligation":
        pid = binding.get("policy_id")
        ev = next((e for e in trace.get("policy_evaluations", []) if e.get("policy_id") == pid), None)
        if not ev:
            return keep
        s = _lc(ev.get("status"))
        st = "done" if s == "passed" else "blocked" if s == "failed" else "doing"
        return {"status": st, "from_trace": True, "evidence": pid}

    if kind == "gap":
        rid = binding.get("residual_id")
        r = next((x for x in lineage.residual_surface(trace) if x.get("residual_id") == rid), None)
        if not r:
            return keep
        s = _lc(r.get("status") or "open")
        st = "done" if s in ("addressed", "waived") else "todo"
        return {"status": st, "from_trace": True, "evidence": rid}

    if kind == "property":
        sym = binding.get("symbol")
        prop = binding.get("property")
        vgs = [a for a in arts if a.get("artifact_type") == "VerificationGoal" and _vg_matches(a, sym, prop)]
        if not vgs:
            return keep
        vg_ids = {v.get("artifact_id") for v in vgs}
        goal_ids = {_payload(v).get("goal_id") for v in vgs}
        vrs = [a for a in arts if a.get("artifact_type") == "VerificationResult"
               and (_payload(a).get("goal_artifact_id") in vg_ids or _payload(a).get("goal_id") in goal_ids)]
        if not vrs:
            return {"status": "doing", "from_trace": True, "evidence": None}
        # latest result by producer action, so a refuted-then-fixed property reads proved
        when = lineage.step_time(trace)
        vr = max(vrs, key=lambda a: when(a.get("producer_action_id")))
        s = _lc(_payload(vr).get("status"))
        st = "done" if s in ("proved", "sat") else "blocked" if s == "refuted" else "doing"
        vid = vr.get("artifact_id")
        # Counter-evidence (§13 / §18.2): a contested proof is never done — role-gated (`met` skips it).
        if st == "done" and gate_defeater and _open_defeater_contests({vid} | vg_ids, trace):
            st = "blocked"
        # Freshness (§18.3): `governed` additionally requires the proof be non-stale.
        if st == "done" and gate_fresh and _evidence_stale(vid, trace):
            st = "blocked"
        return {"status": st, "from_trace": True, "evidence": vid}

    if kind == "change":
        sym = binding.get("symbol")
        touched = next((a for a in arts if a.get("artifact_type") in ("Diff", "IMLModel")
                        and sym and _lc(sym) in _lc(a.get("summary") or a.get("name"))), None)
        if touched:
            return {"status": "done", "from_trace": True, "evidence": touched.get("artifact_id")}
        return keep

    return keep


# ---- status lattice: compose child STATUSES (not booleans) so doing/blocked propagate -------------
# DESIGN DECISION (reviewable): a criterion resolves to a 4-valued status, not a bool, so the
# combinators lift and/or/not/implies over {done, doing, todo, blocked}:
#   and: blocked if ANY blocked; else done if ALL done; else doing if ANY done|doing; else todo.
#   or : done if ANY done; else doing if ANY doing; else blocked if ALL blocked; else todo.
#   not: done<->todo; doing->doing; blocked->blocked  (contested stays contested — absence of proof is
#        not proof of absence; a defeater against P is not evidence FOR not-P. Defeasible; documented.)
#   implies(a, b) = or(not(a), b).
# Empty and/or -> todo (no evidence), avoiding a vacuous `done`.

def _pick_evidence(rs, want):
    """Best-effort representative evidence id: prefer a child whose status drove the result, else any."""
    for r in rs:
        if r.get("status") == want and r.get("evidence"):
            return r.get("evidence")
    for r in rs:
        if r.get("evidence"):
            return r.get("evidence")
    return None


def _combine(status, rs, want_for_evidence):
    return {"status": status,
            "from_trace": any(r.get("from_trace") for r in rs),
            "evidence": _pick_evidence(rs, want_for_evidence)}


def _combine_and(rs):
    ss = [r.get("status") for r in rs]
    if any(s == "blocked" for s in ss):
        return _combine("blocked", rs, "blocked")
    if rs and all(s == "done" for s in ss):
        return _combine("done", rs, "done")
    if any(s in ("done", "doing") for s in ss):
        return _combine("doing", rs, "doing")
    return _combine("todo", rs, "doing")


def _combine_or(rs):
    ss = [r.get("status") for r in rs]
    if any(s == "done" for s in ss):
        return _combine("done", rs, "done")
    if any(s == "doing" for s in ss):
        return _combine("doing", rs, "doing")
    if rs and all(s == "blocked" for s in ss):
        return _combine("blocked", rs, "blocked")
    return _combine("todo", rs, "doing")


_NOT_STATUS = {"done": "todo", "todo": "done", "doing": "doing", "blocked": "blocked"}


def _combine_not(r):
    return {"status": _NOT_STATUS.get(r.get("status"), "todo"),
            "from_trace": r.get("from_trace", False), "evidence": None}


def _empty_resolution():
    return {"status": "todo", "from_trace": False, "evidence": None}


def _subst_atom(atom, env):
    """Substitute a bound quantifier variable into an atom's element slots (§8.8 Phase 2). An inner atom
    references the bound element as `{"component": {"var": "f"}}` and/or `binding: {"symbol": {"var":
    "f"}}`; at eval time the element's concrete symbol replaces it. No-op with no env / no `var` refs."""
    if not env or not isinstance(atom, dict):
        return atom
    a = dict(atom)
    comp = a.get("component")
    if isinstance(comp, dict) and "var" in comp:
        el = env.get(comp["var"]) or {}
        a["component"] = {"function": el.get("symbol"), "symbol": el.get("symbol")}
    b = a.get("binding")
    if isinstance(b, dict):
        nb = dict(b)
        for k in ("symbol", "property"):
            v = nb.get(k)
            if isinstance(v, dict) and "var" in v:
                nb[k] = (env.get(v["var"]) or {}).get("symbol")
        a["binding"] = nb
    return a


def eval_formula(node, trace, inherited_role=None, env=None, goal=None):
    """Recursively resolve a formula node to {status, from_trace, evidence}. `role` on any node is
    inherited by descendant atoms that don't set their own; `env` carries quantifier variable bindings
    (var -> element); `goal` is the resolving goal (its `scope` feeds the `{"scope": true}` selector)."""
    if not isinstance(node, dict):
        return _empty_resolution()
    role = node.get("role", inherited_role)
    if "atom" in node:
        return _resolve_criterion(_subst_atom(node["atom"], env), trace,
                                  gate_defeater=(role != "met"), gate_fresh=(role == "governed"))
    if "and" in node:
        return _combine_and([eval_formula(c, trace, role, env, goal) for c in (node.get("and") or [])])
    if "or" in node:
        return _combine_or([eval_formula(c, trace, role, env, goal) for c in (node.get("or") or [])])
    if "not" in node:
        return _combine_not(eval_formula(node.get("not"), trace, role, env, goal))
    if "implies" in node:
        parts = node.get("implies") or []
        a = eval_formula(parts[0], trace, role, env, goal) if len(parts) > 0 else _empty_resolution()
        b = eval_formula(parts[1], trace, role, env, goal) if len(parts) > 1 else _empty_resolution()
        return _combine_or([_combine_not(a), b])
    if "forall" in node or "exists" in node:
        is_forall = "forall" in node
        q = (node.get("forall") if is_forall else node.get("exists")) or {}
        from .component import resolve_selector  # lazy: component imports goals transitively
        elements = resolve_selector(q.get("in"), trace, goal)
        # Empty selector -> todo (REVIEWABLE DECISION): an empty match is almost always a mis-spec, and a
        # vacuous `done` (∀ over ∅) would be false-green — the dangerous direction. Same for exists.
        if not elements:
            return _empty_resolution()
        var = q.get("as") or "x"
        holds = q.get("holds")
        results = [eval_formula(holds, trace, role, {**(env or {}), var: el}, goal) for el in elements]
        return _combine_and(results) if is_forall else _combine_or(results)
    return _empty_resolution()


def eval_atom(atom, trace, role=None, env=None):
    """Resolve a single leaf criterion under a role (None = default/today, 'met', 'governed')."""
    return _resolve_criterion(_subst_atom(atom, env), trace,
                              gate_defeater=(role != "met"), gate_fresh=(role == "governed"))


def resolve_item(item, trace, goal=None):
    """Resolve one acceptance item to {status, from_trace, evidence} against the trace's evidence.

    §8.8: if the item carries a `formula`, evaluate the AST (quantifier selectors read `goal.scope`).
    Otherwise the item IS a single leaf criterion (the legacy kind-switch / typed criterion), desugared
    to an atom with the default role — byte-for-byte identical to before the formula layer existed."""
    formula = item.get("formula")
    if formula is not None:
        return eval_formula(formula, trace, goal=goal)
    return _resolve_criterion(item, trace, gate_defeater=True, gate_fresh=False)


def progress_of(items):
    if not items:
        return 0.0
    score = sum(1.0 if i["status"] == "done" else 0.5 if i["status"] == "doing" else 0.0 for i in items)
    return score / len(items)


# ================================================================
# Faithfulness -- is the definition of done RIGHT, not just met? (GOAL_FAITHFULNESS_v0_1)
# ================================================================

def faithfulness_of(goal, high_stakes=False):
    """Grade the DEFINITION of done, not just the work. Two orthogonal axes plus a supporting signal:

      met       -- every REQUIRED acceptance criterion resolved to `done` (call after resolution).
      certified -- a reviewer OTHER than the doer approved the definition of done and every intent
                   clause is covered. The party that MEETS a goal must not be the sole party that
                   DEFINES it.
      uncovered_clauses -- intent clauses no acceptance item `covers`.

    Whether the evidence is STRONG ENOUGH (a proof rather than a diff, a passing suite, ...) is not
    graded here — it is a policy judgment (the GOVERNED axis). `high_stakes` is accepted for signature
    stability but no longer changes the result.

    Kept in step with the desktop `goalFaithfulness()` (TS) and the viewer `goalFaithfulnessV()` (JS).
    """
    acc = goal.get("acceptance") or []
    required = [a for a in acc if a.get("required") is not False]
    req_items = required or acc

    # A goal whose own DEFINITION is in dispute cannot be reported met, however well the criteria
    # resolved. `contested` is written by `ponens trace merge --combine` when two branches changed
    # the same authored field differently and the merge declined to choose (see merge.py); it is
    # cleared by `ponens trace goal resolve`. Without this the marker would be decoration: a merge
    # could leave two readings of "done" on the record and the goal would still read met under one
    # of them, chosen by nobody.
    contested = [c.get("field") for c in (goal.get("contested") or []) if isinstance(c, dict)]

    met = bool(req_items) and all(_lc(a.get("status")) == "done" for a in req_items) and not contested

    clauses = goal.get("intent_clauses") or []
    covered = {c for a in acc for c in (a.get("covers") or [])}
    uncovered = [c for c in clauses if c not in covered]

    review = goal.get("criteria_review") or {}
    reviewer = review.get("reviewed_by")
    doers = {a.get("author") for a in acc if a.get("author")}
    non_doer = bool(reviewer) and reviewer not in doers
    certified = bool(review.get("verdict") == "approved" and non_doer and not uncovered) and not contested

    return {
        "met": met,
        "certified": certified,
        "uncovered_clauses": uncovered,
        "contested_fields": contested,
    }


# ================================================================
# Stale evidence -> derived residuals (was staleness.ts)
# ================================================================

# ── Freshness of reasoning evidence (TRACE_SPEC §18.3) ──────────────────────────
# A result is Fresh / Stale / Detached w.r.t. the CURRENT model. When the model's IML source is on the
# trace (FormalModel/IMLModel `payload.formal_code`) we decide by a dependency-CLOSURE checksum of the
# target symbol — the sound signal §18.3 prescribes (the target PLUS every definition it transitively
# uses), so a change to a *dependency* is caught, not just a change to the target's own text. An
# explicit producer-emitted `payload.fingerprint.task_checksum` on the result is honored when present.
# Absent both, we fall back to the legacy heuristic (a Diff/IMLModel naming the symbol at a later step).

_MODEL_TYPES = ("FormalModel", "IMLModel")


def _strip_comments(src):
    """IML source without its comments - `(* ... *)`, nested as OCaml nests them - leaving string
    literals (which may contain `(*`) untouched."""
    out, i, depth, n = [], 0, 0, len(src)
    while i < n:
        if depth == 0 and src[i] == '"':
            j = i + 1
            while j < n and src[j] != '"':
                j += 2 if src[j] == "\\" else 1
            out.append(src[i:j + 1])
            i = j + 1
        elif src.startswith("(*", i):
            depth, i = depth + 1, i + 2
        elif depth and src.startswith("*)", i):
            depth, i = depth - 1, i + 2
        else:
            if not depth:
                out.append(src[i])
            i += 1
    return "".join(out)


# A top-level item starts at column 0 with one of these: a definition, a type, or a statement
# (`verify`, `instance`, `lemma`, a directive...) - which ends whatever definition came before it.
_TOP_ITEM = re.compile(r"(?m)^(?=(?:let|type|and|verify|instance|lemma|theorem|axiom|module|open|include|eval|#|\[@@))")
_TYPE_NAME = re.compile(r"(?:type(?:\s+nonrec)?|and)\s+(?:'[A-Za-z_]\w*\s+|\([^)]*\)\s+)?([a-z_][A-Za-z0-9_']*)")


def _items(src):
    """Each top-level item of IML source as (kind, name, text): `let` definitions and `type`
    declarations named, everything else unnamed. Comments are dropped (and whitespace, when it is hashed)
    so a comment or a reformat never reads as a change (TRACE_SPEC §10.4a: the checksum is of the task,
    not the source text), and nothing after a definition is counted as part of it."""
    out, kind = [], None
    for chunk in _TOP_ITEM.split(_strip_comments(src or "")):
        # Its lines kept (rename matching compares definitions line by line), blank ones and trailing space dropped.
        text = "\n".join(line.rstrip() for line in chunk.split("\n") if line.strip())
        if not text:
            continue
        m = re.match(r"let\s+(?:rec\s+)?([A-Za-z_][A-Za-z0-9_']*)", text) or (kind == "let" and re.match(r"and\s+([A-Za-z_][A-Za-z0-9_']*)", text))
        if m:
            kind = "let"
            out.append(("let", m.group(1), text))
            continue
        t = _TYPE_NAME.match(text) if text.startswith("type") or (text.startswith("and") and kind == "type") else None
        if t:
            kind = "type"
            out.append(("type", t.group(1), text))
            continue
        kind = None if not text.startswith("and") else kind
        out.append(("other", None, text))
    return out


def _top_level_defs(src):
    """Map each top-level `let NAME ... = ...` to its definition text (normalized, see `_items`)."""
    return {name: text for kind, name, text in _items(src) if kind == "let"}


def _closure_defs(src):
    """What a definition can depend on: the top-level `let`s and the `type` declarations (a type
    changed under a function is a change to what its results rest on). A type named like a `let` keeps
    to the `let`'s name only - the value is what a symbol names."""
    lets = _top_level_defs(src)
    types = {name: text for kind, name, text in _items(src) if kind == "type" and name not in lets}
    return {**types, **lets}


def _symbol_closure(sym, defs):
    """The transitive set of top-level defs `sym` depends on (whole-word identifier references)."""
    seen, stack = set(), [sym]
    while stack:
        n = stack.pop()
        if n in seen or n not in defs:
            continue
        seen.add(n)
        for other in defs:
            if other != n and other not in seen and re.search(r"\b" + re.escape(other) + r"\b", defs[n]):
                stack.append(other)
    return seen


def _closure_checksum(src, sym):
    """Checksum of `sym`'s definition + its full dependency closure (definitions and types), or None if
    `sym` isn't defined."""
    if sym not in _top_level_defs(src):
        return None
    defs = _closure_defs(src)
    # Whitespace collapsed: a reformat is not a change to the task.
    blob = "\n".join(" ".join(defs[n].split()) for n in sorted(_symbol_closure(sym, defs)))
    return "sha256:" + hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _is_closure_checksum(ck):
    """A stored `task_checksum` this module can compare: one it computes (`sha256:` + 64 hex). Anything
    else - a producer's hash of the whole model text, a truncated digest - is a different fingerprint,
    and comparing it with a closure checksum would read every result as stale."""
    return isinstance(ck, str) and ck.startswith("sha256:")


def _model_src(a):
    # The producer (imandra-pi-agent) inlines the IML model under `iml_code` (the field the desktop and
    # viewer read); the spec's canonical name is `formal_code`. Accept either so freshness fires on real
    # producer traces, not only on hand-authored ones. `src_code` is the ORIGINAL (e.g. Python) source,
    # never the formal model — deliberately not consulted here.
    return _payload(a).get("formal_code") or _payload(a).get("iml_code")


def _same_model_line(m1, m2):
    """Are two model artifacts revisions of the SAME model — so one can meaningfully DROP a symbol the
    other defined? Producer models derive from their source node, so revisions of one file share a
    `derived_from`. Bare models (no `derived_from` — hand-authored / tests) are treated as one evolving
    model, preserving the original single-model behavior."""
    d1 = set(m1.get("derived_from") or [])
    d2 = set(m2.get("derived_from") or [])
    if not d1 and not d2:
        return True
    return bool(d1 & d2)


def _names_symbol(change, sym):
    """Does a later change name `sym` - for the legacy freshness heuristic? A Diff that says which declaration it
    changed (`target_symbol`) names that one only: an edit to `refund_fee` in `src/refunds/fees.py` does not name a
    result about `refunds` or `fees` because the words appear in its path. A change that names no declaration keeps
    the conservative match on its name - better stale than falsely fresh."""
    ts = _payload(change).get("target_symbol") or change.get("target_symbol")
    if change.get("artifact_type") == "Diff" and ts:
        return _lc(ts) == _lc(sym)
    return _lc(sym) in _lc(change.get("summary") or change.get("name"))


def _freshness_verdict(vr, sym, proved_at, arts, when=lambda aid, default=0: default if aid is None else aid):
    """Return "fresh" | "stale" | "detached" for a result `vr` of symbol `sym`, or None when it can't
    be decided from the trace (the caller then applies the legacy heuristic). Never returns a false
    verdict: we reason only from models that carry INLINE source, and PER SYMBOL. The producer emits ONE
    model per formalization run (per file), NOT one evolving model — so the "current model" for `sym` is
    the latest inline model that actually DEFINES `sym`, and a focused later model for a DIFFERENT symbol
    is never mistaken for a deletion. Detached requires a LATER revision of the SAME model line (shared
    source) to have dropped `sym`."""
    step = lambda a: when(a.get("producer_action_id"))  # noqa: E731 - its place in time (§8.1 `seq`, else id)
    # Only models with inline source are usable — the `symbols` list alone is unreliable (a focused
    # re-model lists a subset). Without inline source we can't recompute a closure -> defer to heuristic.
    src_models = [a for a in arts if a.get("artifact_type") in _MODEL_TYPES and _model_src(a)]
    if not src_models:
        return None
    defining = [m for m in src_models if sym in _top_level_defs(_model_src(m))]
    if not defining:
        # `sym` is defined in no inline model — can't recompute a closure -> defer to heuristic.
        return None
    cur_model = max(defining, key=step)
    # Detached: a LATER revision of the SAME model line dropped `sym` — a real removal, not a focused
    # model that simply never covered it.
    dropped = [m for m in src_models if step(m) > step(cur_model)
               and _same_model_line(m, cur_model) and sym not in _top_level_defs(_model_src(m))]
    if dropped:
        return "detached"
    stored_ck = (_payload(vr).get("fingerprint") or {}).get("task_checksum")
    if not _is_closure_checksum(stored_ck):
        # No producer fingerprint we can compare: reconstruct the checksum against the DEFINING model current AT proof
        # time (fall back to the earliest defining model if the proof predates them all).
        prior = [m for m in defining if step(m) <= when(proved_at)] or defining
        stored_ck = _closure_checksum(_model_src(max(prior, key=step)), sym)
    cur_ck = _closure_checksum(_model_src(cur_model), sym)
    if cur_ck is not None and stored_ck is not None:
        return "fresh" if cur_ck == stored_ck else "stale"
    return None


def _freshness_verdict_renamed(vr, old_sym, new_sym, proved_at, arts,
                               when=lambda aid, default=0: default if aid is None else aid):
    """Freshness of a result recorded against `old_sym` whose component is now named `new_sym` (2d,
    component-identity rename path). The stored (proof-time) signal is `old_sym`'s closure checksum in
    the model current AT proof time (the model that still defined `old_sym`); the current signal is
    `new_sym`'s closure checksum in the latest model that defines `new_sym`. A mismatch is "stale"; equal
    (a pure rename, identical body) is "fresh"; None when it can't be recomputed (caller falls back)."""
    step = lambda a: when(a.get("producer_action_id"))  # noqa: E731 - its place in time (§8.1 `seq`, else id)
    src_models = [a for a in arts if a.get("artifact_type") in _MODEL_TYPES and _model_src(a)]
    old_defs = [m for m in src_models if old_sym in _top_level_defs(_model_src(m))]
    new_defs = [m for m in src_models if new_sym in _top_level_defs(_model_src(m))]
    if not old_defs or not new_defs:
        return None
    stored_ck = (_payload(vr).get("fingerprint") or {}).get("task_checksum")
    if not _is_closure_checksum(stored_ck):
        prior = [m for m in old_defs if step(m) <= when(proved_at)] or old_defs
        stored_ck = _closure_checksum(_model_src(max(prior, key=step)), old_sym)
    cur_model = max(new_defs, key=step)
    cur_ck = _closure_checksum(_model_src(cur_model), new_sym)
    if cur_ck is not None and stored_ck is not None:
        return "fresh" if cur_ck == stored_ck else "stale"
    return None


def stale_evidence(trace):
    """Proofs invalidated by a later model change (Stale) or by their target's removal (Detached), as
    derived residuals (tagged `derived: True`). TRACE_SPEC §18.3.

    Preferred signal: a dependency-CLOSURE checksum over the model's IML source (or an explicit
    producer `fingerprint`) — sound against a change to a *dependency*, not just the target's own text.
    Fallback (no inline source / no fingerprint): the legacy heuristic (a Diff/IMLModel naming the
    symbol at a later step). Keying on the LATEST result per symbol means a re-proof heals the guard.
    "Later" and "latest" are in time (§8.1 `seq`, else the action id); a step is still NAMED by its id."""
    arts = trace.get("artifacts", [])
    by_id = {a.get("artifact_id"): a for a in arts}
    when = lineage.step_time(trace)

    def _vg_for(vr):
        vg = by_id.get(_payload(vr).get("goal_artifact_id"))
        if not (vg and vg.get("artifact_type") == "VerificationGoal"):
            vg = next((a for a in arts if a.get("artifact_type") == "VerificationGoal"
                       and _payload(a).get("goal_id") == _payload(vr).get("goal_id")), None)
        return vg

    # Standing reasoning RESULTS that can go stale — any result computed over the model, generically:
    # verifications (proofs) and state-space analyses (decompositions). (Conformance / co-simulation
    # follow the same shape and slot in here.) Each candidate is (kind, symbol, label, standing); the
    # freshest per (kind, symbol) is the live evidence, so a re-run heals the guard.
    def _candidate(a):
        t = a.get("artifact_type")
        if t == "VerificationResult":
            status = _lc(_payload(a).get("status"))
            if status not in ("proved", "sat", "refuted"):
                return None
            vg = _vg_for(a)
            sym = _payload(vg).get("target_symbol") if vg else None
            if not sym:
                return None
            desc = (_payload(vg).get("description") if vg else None) or f"property of {sym}"
            # Only a standing PROOF (proved/sat) can be stale; a refutation is a live issue, not stale.
            return ("vr", sym, f'Proof of "{desc}"', status in ("proved", "sat"))
        if t == "StateSpaceAnalysisResult":
            sym = _payload(a).get("target_symbol")
            if not sym:
                return None
            desc = _payload(a).get("description")
            label = f'State-space analysis "{desc}"' if desc else f"State-space analysis of `{sym}`"
            return ("ssa", sym, label, True)  # a decomposition is always standing evidence
        return None

    # Component-identity (2d): when the trace carries stamped `component_ids` (via assign_component_ids,
    # injected by enrich), key the latest-per grouping on the COMPONENT id instead of the raw symbol name
    # — so a proof of `clamp` and a later model that renamed it to `clamp_int` chain as the SAME component
    # (the proof correctly follows the rename and goes stale). The current name of a component is read
    # from the latest model's stamped map, so the freshness closure is recomputed under the CURRENT name.
    # Additive: absent component_ids, `_component_id_for` returns None and the key is (kind, sym) as before.
    comp_by_name = lineage._component_by_name(trace)          # name -> component_id (latest wins)
    # component_id -> its CURRENT name: walk model stamps in ascending producer order so the latest
    # model's name for a component wins (a rename's newest name, not an arbitrary dict order).
    cur_name_of_comp = {}
    _stamped_models = sorted(
        (a for a in arts if a.get("artifact_type") in _MODEL_TYPES and _payload(a).get("component_ids")),
        key=lambda a: when(a.get("producer_action_id")))
    for m in _stamped_models:
        for name, cid in (_payload(m).get("component_ids") or {}).items():
            cur_name_of_comp[cid] = name

    def _component_id_for(a, sym):
        """The component id stamped for this result's target, or None (pre-2d / unstamped)."""
        if a.get("artifact_type") == "VerificationResult":
            vg = _vg_for(a)
            cid = _payload(vg).get("target_component_id") if vg else None
        else:
            cid = _payload(a).get("target_component_id")
        return cid or comp_by_name.get(sym)

    latest = {}  # (kind, key) -> (step, art, label, standing, sym, comp_id)
    for a in arts:
        c = _candidate(a)
        if not c:
            continue
        kind, sym, label, standing = c
        step = a.get("producer_action_id") or 0
        comp_id = _component_id_for(a, sym)
        key = (kind, comp_id) if comp_id is not None else (kind, sym)
        if key not in latest or when(step) > when(latest[key][0]):
            latest[key] = (step, a, label, standing, sym, comp_id)

    out = []
    for _key, (at, art, label, standing, sym, comp_id) in latest.items():
        if not standing:
            continue
        vid = art.get("artifact_id")
        # Follow the rename: check freshness under the component's CURRENT name when it differs from the
        # name the result was recorded against (e.g. proof of `clamp`, component now named `clamp_int`).
        # The rename path compares the OLD name's proof-time closure against the NEW name's current
        # closure, so a renamed+changed component goes stale; a pure rename stays fresh.
        fresh_sym = cur_name_of_comp.get(comp_id, sym) if comp_id is not None else sym
        if fresh_sym != sym:
            verdict = _freshness_verdict_renamed(art, sym, fresh_sym, at, arts, when)
        else:
            verdict = _freshness_verdict(art, sym, at, arts, when)
        if verdict == "fresh":
            continue
        if verdict == "detached":
            out.append({
                "residual_id": f"detached-{vid}",
                "kind": "detached_evidence",
                "severity": "high",
                "status": "open",
                "statement": f"{label} is no longer tied to its subject: `{sym}` no longer exists in the current model.",
                "suggested_check": f"Confirm removing `{sym}` was intended, or restore it and re-run.",
                "target": {"target_type": "artifact", "target_id": vid},
                "derived": True,
            })
            continue
        if verdict == "stale":
            out.append({
                "residual_id": f"stale-{vid}",
                "kind": "stale_evidence",
                "severity": "medium",
                "status": "open",
                "statement": f"{label} is out of date: a definition `{sym}` depends on changed after step #{at}.",
                "suggested_check": f"Re-run it against the current {sym}.",
                "target": {"target_type": "artifact", "target_id": vid},
                "derived": True,
            })
            continue
        # verdict is None -> legacy heuristic: a Diff/IMLModel naming the symbol at a later step.
        changes = [c for c in arts if c.get("artifact_type") in ("Diff", "IMLModel")
                   and _names_symbol(c, sym)
                   and when(c.get("producer_action_id")) > when(at)]
        if not changes:
            continue
        changed_at = max(changes, key=lambda c: when(c.get("producer_action_id"))).get("producer_action_id") or 0
        out.append({
            "residual_id": f"stale-{vid}",
            "kind": "stale_evidence",
            "severity": "medium",
            "status": "open",
            "statement": f"{label} is out of date: computed at step #{at}, but {sym} changed at step #{changed_at}.",
            "suggested_check": f"Re-run it against the current {sym}.",
            "target": {"target_type": "artifact", "target_id": vid},
            "derived": True,
        })
    out.extend(generic_evidence_freshness(trace)["residuals"])
    out.extend(reference_freshness(trace))
    return out


def reference_freshness(trace):
    """TRACE_SPEC §11.3: evidence judged against a REFERENCE ARTIFACT records what it saw of the reference
    (`reference_version` / `reference_checksum`). It is Stale once the trace's reference artifact of that
    id carries a different version or checksum (the catalogue moved on), and Detached when the reference
    is no longer in the trace. Keyed on the LATEST result per (reference, target, entry symbol), so a
    re-run against the new version heals the guard. Derived residuals, tagged `derived: True`."""
    refs = {r.get("reference_artifact_id"): r
            for r in (trace.get("reference_artifacts") or []) if isinstance(r, dict)}
    when = lineage.step_time(trace)
    latest = {}
    for a in trace.get("artifacts", []) or []:
        p = _payload(a)
        rid = p.get("reference_artifact_id")
        if not rid or (p.get("reference_version") is None and p.get("reference_checksum") is None):
            continue
        key = (rid, p.get("target_symbol"), p.get("entry_symbol"))
        step = a.get("producer_action_id") or 0
        if key not in latest or when(step) > when(latest[key][0]):
            latest[key] = (step, a)
    out = []
    for (rid, target, entry_sym), (at, a) in latest.items():
        p = _payload(a)
        aid = a.get("artifact_id")
        label = f"Conformance of `{target}` to {rid}" if target else f"Conformance to {rid}"
        ref = refs.get(rid)
        if ref is None:
            out.append({
                "residual_id": f"detached-ref-{aid}", "kind": "detached_evidence", "severity": "high",
                "status": "open", "derived": True, "reference_artifact_id": rid,
                "statement": f"{label} is no longer tied to its model: the reference {rid} is no longer in the record.",
                "suggested_check": "Restore the reference artifact (the binding) or retire the evidence.",
                "target": {"target_type": "artifact", "target_id": aid},
            })
            continue
        now_version = ref.get("version")
        now_checksum = (ref.get("payload") or {}).get("checksum")
        moved = []
        if p.get("reference_version") is not None and now_version is not None and str(p["reference_version"]) != str(now_version):
            moved.append(f"version {p['reference_version']} → {now_version}")
        if p.get("reference_checksum") is not None and now_checksum is not None and str(p["reference_checksum"]) != str(now_checksum):
            moved.append("model content changed")
        if not moved:
            continue
        out.append({
            "residual_id": f"stale-ref-{aid}", "kind": "stale_evidence", "severity": "medium",
            "status": "open", "derived": True, "reference_artifact_id": rid,
            "statement": f"{label} is out of date: the model moved since step #{at} ({'; '.join(moved)}).",
            "suggested_check": f"Re-establish conformance against {rid} at its current version.",
            "target": {"target_type": "artifact", "target_id": aid},
        })
    return out


# ── Freshness of ANY oracle's evidence (ORACLE_SPEC v0.2 §4, TRACE_SPEC 1.12 §18.3) ──────────────
# The reasoner path above decides freshness by recomputing the task closure from the model source. Any
# OTHER evidence with a generic fingerprint (`subject_checksum`) — an Observation from a database, a
# test run, an analysis, a sign-off — is decided by the §4 rule: probe the producing oracle for the
# subject's CURRENT fingerprint when it is registered, else fall back to `valid_until`, else Unknown.

_REASONER_RESULT_TYPES = ("VerificationResult", "StateSpaceAnalysisResult", "ConformanceResult",
                          "CoSimulationResult")


def generic_evidence_freshness(trace, now=None):
    """Return {"verdicts": {artifact_id: fresh|stale|detached|unknown}, "residuals": [...]} for every
    artifact carrying a generic evidence fingerprint that the reasoner path does not cover. Only the
    LATEST artifact per subject_ref is live evidence (a re-observation heals the guard)."""
    from . import oracles as _oracles
    arts = trace.get("artifacts", []) or []
    latest = {}  # subject_ref (or artifact id) -> (step, art)
    when = lineage.step_time(trace)
    for a in arts:
        if a.get("artifact_type") in _REASONER_RESULT_TYPES or lineage.is_residual(a):
            continue
        fp = _oracles.fingerprint_of(_payload(a))
        if not fp:
            continue
        key = fp.get("subject_ref") or a.get("artifact_id")
        step = a.get("producer_action_id") or 0
        if key not in latest or when(step) > when(latest[key][0]):
            latest[key] = (step, a)
    verdicts, residuals = {}, []
    for _key, (at, a) in latest.items():
        payload = _payload(a)
        aid = a.get("artifact_id")
        fp = _oracles.fingerprint_of(payload)
        current = _oracles.probe_evidence(payload)
        verdict = _oracles.freshness_of(payload, current=current, now=now)
        verdicts[aid] = verdict
        label = a.get("name") or a.get("artifact_type") or aid
        subject = fp.get("subject_ref") or "its subject"
        if verdict == _oracles.STALE:
            residuals.append({
                "residual_id": f"stale-{aid}",
                "kind": "stale_evidence",
                "severity": "medium",
                "status": "open",
                "statement": (f"{label} is out of date: {subject} changed (or its validity expired) since it was "
                              f"observed at step #{at}."),
                "suggested_check": f"Re-invoke {fp.get('oracle_id') or 'the oracle'} for {subject}.",
                "target": {"target_type": "artifact", "target_id": aid},
                "derived": True,
            })
        elif verdict == _oracles.DETACHED:
            residuals.append({
                "residual_id": f"detached-{aid}",
                "kind": "detached_evidence",
                "severity": "high",
                "status": "open",
                "statement": f"{label} is no longer tied to its subject: {subject} no longer resolves at its source.",
                "suggested_check": "Confirm the source change was intended, or restore the subject and re-observe.",
                "target": {"target_type": "artifact", "target_id": aid},
                "derived": True,
            })
    return {"verdicts": verdicts, "residuals": residuals}


def evidence_strength_of(artifact_id, trace):
    """The honest strength of an evidence artifact (its attribution block, or derived from `engine`)."""
    from . import oracles as _oracles
    a = next((x for x in trace.get("artifacts", []) or [] if x.get("artifact_id") == artifact_id), None)
    return _oracles.strength_of(_payload(a)) if a else None


# ================================================================
# Relevance cone / goal-scoped views (was goalSlice.ts)
# ================================================================

def _seed_artifacts(goal, trace):
    """The artifacts that constitute the evidence for a goal's acceptance items (+ in-scope work)."""
    arts = trace.get("artifacts", [])
    residuals = lineage.residual_surface(trace)
    seeds = set()
    for item in goal.get("acceptance", []):
        # Typed criterion (component + evidence spec): seed EVERY artifact of the required type rooted
        # in the component — so the goal's cone carries the whole evidence history (e.g. both a refuted
        # and a later proved result), which the GOVERNED policies then judge.
        if isinstance(item.get("component"), dict) and isinstance(item.get("evidence"), dict):
            art_type = _artifact_type(item["evidence"])
            if art_type and any(_component_parts(item["component"])):
                for a in arts:
                    if (_canon_art_type(a.get("artifact_type")) == _canon_art_type(art_type)
                            and _about_component(a, item["component"], trace)):
                        seeds.add(a.get("artifact_id"))
            continue
        # Resolved evidence id (set by resolve_item during enrich) — seeds the cone for legacy items.
        ev = item.get("evidence_ref") or item.get("evidence")
        if ev and any(a.get("artifact_id") == ev for a in arts):
            seeds.add(ev)
        b = item.get("binding")
        if not b:
            continue
        kind = item.get("kind")
        if kind == "property":
            sym, prop = b.get("symbol"), b.get("property")
            vgs = [a for a in arts if a.get("artifact_type") == "VerificationGoal" and _vg_matches(a, sym, prop)]
            vg_ids = {v.get("artifact_id") for v in vgs}
            goal_ids = {_payload(v).get("goal_id") for v in vgs}
            for v in vgs:
                seeds.add(v.get("artifact_id"))
            for a in arts:
                if a.get("artifact_type") == "VerificationResult" and (
                        _payload(a).get("goal_artifact_id") in vg_ids or _payload(a).get("goal_id") in goal_ids):
                    seeds.add(a.get("artifact_id"))
        elif kind == "change":
            sym = b.get("symbol")
            if sym:
                for a in arts:
                    if a.get("artifact_type") in ("Diff", "IMLModel") and _lc(sym) in _lc(a.get("summary") or a.get("name")):
                        seeds.add(a.get("artifact_id"))
        elif kind == "gap":
            r = next((x for x in residuals if x.get("residual_id") == b.get("residual_id")), None)
            tid = (r.get("target") or {}).get("target_id") if r else None
            if tid and any(a.get("artifact_id") == tid for a in arts):
                seeds.add(tid)
        # obligation: policy evaluation has no producing action -> no seed
    for sym in goal.get("scope", []):
        if not sym:
            continue
        for a in arts:
            if _lc(sym) in _lc(a.get("summary") or a.get("name")):
                seeds.add(a.get("artifact_id"))
    return seeds


def goal_relevant_actions(goal, trace):
    """Action ids in the goal's evidence cone: producers of the evidence + all lineage ancestors."""
    arts = trace.get("artifacts", [])
    by_id = {a.get("artifact_id"): a for a in arts}
    action_ids = set()
    seen = set()
    stack = list(_seed_artifacts(goal, trace))
    while stack:
        aid = stack.pop()
        if aid in seen:
            continue
        seen.add(aid)
        a = by_id.get(aid)
        if not a:
            continue
        if a.get("producer_action_id") is not None:
            action_ids.add(a.get("producer_action_id"))
        for p in a.get("derived_from", []) or []:
            if p not in seen:
                stack.append(p)
    return action_ids


def _cone_scope(goal, trace):
    """(artifact_ids, action_ids) in the goal's evidence cone — the artifacts reachable from the goal's
    evidence via lineage, and their producing actions."""
    arts = trace.get("artifacts", [])
    by_id = {a.get("artifact_id"): a for a in arts}
    action_ids, seen = set(), set()
    stack = list(_seed_artifacts(goal, trace))
    while stack:
        aid = stack.pop()
        if aid in seen:
            continue
        seen.add(aid)
        a = by_id.get(aid)
        if not a:
            continue
        if a.get("producer_action_id") is not None:
            action_ids.add(a.get("producer_action_id"))
        for p in a.get("derived_from", []) or []:
            if p not in seen:
                stack.append(p)
    return seen, action_ids


def cone_trace(goal, trace):
    """The trace PROJECTED to a goal's cone: its evidence artifacts + producing actions, keeping
    trace-level context (high_stakes_paths, residuals, …). A goal's policies evaluate over this, so
    one goal is not blocked by an unrelated component's violation (Goal Contract §5)."""
    art_ids, act_ids = _cone_scope(goal, trace)
    projected = {k: v for k, v in trace.items() if k not in ("actions", "artifacts", "goals")}
    projected["actions"] = [a for a in trace.get("actions", []) if a.get("id") in act_ids]
    projected["artifacts"] = [a for a in trace.get("artifacts", []) if a.get("artifact_id") in art_ids]
    projected["goals"] = [goal]
    return projected


# --- Goal Contract §5-6: the GOVERNED axis (policies over the goal's cone) --------------------------

def governance_of(goal, trace, policies):
    """Evaluate a goal's effective `policies` over its cone.

    `policies`: the resolved effective set — dicts with {name, formula, severity, id?/policy_id?}.
    Returns {governed, evaluations, blocking}: `governed` is False iff some ENABLED `error`-severity
    policy FAILS over the cone (Goal Contract §6 — block by default). `disabled` ids (from the goal's
    `policies.disabled`) do not evaluate; the record still shows them."""
    from . import trace as traceops  # local import: trace.py imports goals (cycle) — defer to call time
    ct = cone_trace(goal, trace)
    gp = goal.get("policies")
    disabled = set(gp.get("disabled", []) if isinstance(gp, dict) else [])
    evaluations, blocking = [], []
    for pol in policies or []:
        pid = pol.get("policy_id") or pol.get("id") or pol.get("name")
        sev = _lc(pol.get("severity") or "warning")
        if pid in disabled:
            evaluations.append({"policy_id": pid, "name": pol.get("name"), "severity": sev, "status": "disabled"})
            continue
        status, note = traceops.evaluate_policy(pol, ct)
        evaluations.append({"policy_id": pid, "name": pol.get("name"), "severity": sev, "status": status, "note": note})
        if status == "failed" and sev == "error":
            blocking.append(pid)
    return {"governed": len(blocking) == 0, "evaluations": evaluations, "blocking": blocking}


# Process-lifetime memo: a resolved ref's evaluable policy dicts. Registry content is stable within a
# session, and enrich runs on every turn — so resolve each ref once. Keyed "pack:<name>"/"policy:<ref>".
_POLICY_CACHE = {}
# Why a ref resolved to nothing, same keys. Resolution stays guarded (enrich must not crash on a
# missing source) but it must not be SILENT: a declared pack that expands to nothing used to leave the
# goal looking ungoverned-by-choice, when the author had asked for governance and got none.
_UNRESOLVED = {}


def _load_ref_policies(ref, is_pack):
    """Resolve a pack NAME (→ all its policies) or a single policy ref (→ one) to evaluable dicts via
    the registry. GUARDED and memoized: a missing/uncached source, an unknown or ambiguous ref, or any
    error yields [] rather than breaking or slowing the enrich hot path - and records why in
    `_UNRESOLVED`, which `unresolved_refs` reports."""
    key = ("pack:" if is_pack else "policy:") + ref
    if key in _POLICY_CACHE:
        return _POLICY_CACHE[key]
    out = []
    _UNRESOLVED.pop(key, None)
    try:
        from . import registry
        found = registry.find_pack(ref) if is_pack else [registry.find_policy(ref)]
        for src, entry in found:
            gp = registry.fetch_policy_from(src, entry["id"], entry.get("hash"), refresh=False)
            out.append(registry.gallery_to_trace_policy(gp, src.get("name"), entry))
    except LookupError as e:
        out = []
        _UNRESOLVED[key] = str(e)
    except (Exception, SystemExit) as e:  # registry unavailable, fetch failed, ...
        out = []
        _UNRESOLVED[key] = f"could not load '{ref}': {e}" if str(e) else f"could not load '{ref}'"
    out = [p for p in out if isinstance(p, dict) and p.get("formula")]
    _POLICY_CACHE[key] = out
    return out


def unresolved_refs(goal):
    """The goal's declared policy refs that resolved to nothing, with why: ``[{ref, kind, reason}]``.
    Call after `_effective_policies(goal)` (which does the resolving)."""
    gp = goal.get("policies")
    if not isinstance(gp, dict):
        return []
    out = []
    for kind, refs in (("policy", gp.get("policies")), ("pack", gp.get("packs"))):
        for ref in refs or []:
            if isinstance(ref, str):
                reason = _UNRESOLVED.get(f"{kind}:{ref}")
                if reason:
                    out.append({"ref": ref, "kind": kind, "reason": reason})
    return out


def _effective_policies(goal):
    """The goal's effective policy dicts to evaluate over its cone (Goal Contract §5). Assembles:
    INLINE evaluable policies (dicts with a `formula`), individual policy-id refs, and every policy in
    each declared pack — all resolved via the registry, deduped by id. Baseline / project-default
    layering is a thin remaining hook (the union order); pack + inline resolution is wired here."""
    gp = goal.get("policies")
    if isinstance(gp, list):
        return [p for p in gp if isinstance(p, dict) and p.get("formula")]
    if not isinstance(gp, dict):
        return []
    out, seen = [], set()

    def add(p):
        pid = p.get("policy_id") or p.get("id") or p.get("name")
        if pid and pid not in seen:
            seen.add(pid)
            out.append(p)

    for p in gp.get("policies", []) or []:
        if isinstance(p, dict) and p.get("formula"):
            add(p)                                   # inline evaluable policy
        elif isinstance(p, str):
            for rp in _load_ref_policies(p, is_pack=False):
                add(rp)                              # policy-id ref
    for pack in gp.get("packs", []) or []:
        if isinstance(pack, str):
            for rp in _load_ref_policies(pack, is_pack=True):
                add(rp)                              # every policy in the pack
    return out


def goal_coverage(goal, trace):
    """How much of the work RECORDED under a goal is actually evidence for one of its criteria.

    Two different relations were one edge until artifacts carried a `goal_id`. MEMBERSHIP is which goal
    the work was done under - bookkeeping, total, stamped when the work happened. EVIDENCE is whether an
    artifact discharges a criterion - typed, lineage-rooted, and allowed to be absent. Because only the
    second existed, a goal with no criteria absorbed nothing, and a read, a triage verdict or a test run
    sat outside the goal even in a session that had declared one.

    The number this exists to surface is `unrooted`: work under the goal that no criterion is about. It
    should be VISIBLE, not zero. A goal with thirty artifacts under it and two rooted in criteria is a
    goal whose definition of done covers two things - which is exactly what a reviewer needs to see, and
    what nothing showed before. It is deliberately NOT a score: unrooted work is normal (reading the
    config is real work and evidences nothing), and treating it as a defect would push an author to
    invent criteria that the evidence trivially satisfies.

    `criteria_unevidenced` is the same question from the other side: criteria with nothing rooted in them
    at all. Unknown, not unmet - a criterion with no evidence has not failed, it has not been answered.
    """
    gid = goal.get("id")
    in_cone, _ = _cone_scope(goal, trace)
    recorded = [a for a in trace.get("artifacts", []) if a.get("goal_id") == gid]
    rooted = [a for a in recorded if a.get("artifact_id") in in_cone]
    unrooted = [a for a in recorded if a.get("artifact_id") not in in_cone]
    by_type = {}
    for a in unrooted:
        k = a.get("artifact_type") or "unknown"
        by_type[k] = by_type.get(k, 0) + 1
    items = goal.get("acceptance") or []
    # A criterion counts as evidenced when resolution found something for it - `evidence` is the id
    # `resolve_item` settled on. Absent means nothing in the trace answers it.
    unevidenced = [i.get("id") for i in items
                   if not (i.get("evidence_ref") or (isinstance(i.get("evidence"), str) and i.get("evidence")))]
    return {
        "recorded": len(recorded),
        "rooted": len(rooted),
        "unrooted": len(unrooted),
        "unrooted_by_type": dict(sorted(by_type.items(), key=lambda kv: -kv[1])),
        "criteria": len(items),
        "criteria_unevidenced": unevidenced,
    }


def unstamped_artifacts(trace):
    """Artifacts carrying no `goal_id` at all - work that belongs to no goal, not even the default one.

    Should be empty for anything recorded by a current build: the store opens a default goal before it
    records, so the stamp is total by construction. A non-empty list means either a record written by an
    older build, or a producer that got around `record()` - worth knowing which, because the second is a
    hole in the bookkeeping and the first is just history.
    """
    return [a.get("artifact_id") for a in trace.get("artifacts", []) if not a.get("goal_id")]


def unattributed_actions(trace):
    """Action ids in no goal's cone -- exploration / dead-ends / setup."""
    in_cone = set()
    for g in trace.get("goals", []):
        in_cone |= goal_relevant_actions(g, trace)
    return {a.get("id") for a in trace.get("actions", []) if a.get("id") not in in_cone}


def goal_residuals(goal, trace, derived=None):
    """Open residuals (declared + derived) that qualify a goal: bound to a gap item or touching scope."""
    if derived is None:
        derived = stale_evidence(trace)
    scope = [_lc(s) for s in goal.get("scope", []) if s]
    bound_ids = {_binding(i).get("residual_id") for i in goal.get("acceptance", [])
                 if i.get("kind") == "gap" and _binding(i).get("residual_id")}

    def touches(r):
        if r.get("residual_id") in bound_ids:
            return True
        hay = _lc((r.get("statement") or "") + " " + ((r.get("target") or {}).get("target_id") or ""))
        return any(s in hay for s in scope)

    def is_open(r):
        return _lc(r.get("status") or "open") == "open"

    declared = [r for r in lineage.residual_surface(trace) if is_open(r) and touches(r)]
    # dedupe by id: `derived` may already be merged into the trace (e.g. by enrich())
    out, seen = [], set()
    for r in declared + [r for r in derived if touches(r)]:
        rid = r.get("residual_id")
        if rid in seen:
            continue
        seen.add(rid)
        out.append(r)
    return out


# ================================================================
# Enrich: one projection carrying all derived views for a renderer
# ================================================================

def enrich(trace):
    """Return a copy of the trace augmented with everything derived, for a thin viewer to render:
      - residuals: declared + derived stale-evidence (deduped, derived tagged)
      - each goal: acceptance items resolved (status + evidence + from_trace), progress, cone, open_gaps
      - exploration_actions: action ids attributed to no goal
    The source trace (authored goals + emitted steps) is untouched.
    """
    t = copy.deepcopy(trace)
    # Component identity (2c/2d): stamp durable component_ids onto the enrich PROJECTION (never the
    # source trace) so the downstream consumers — roots_in_component (goal rooting) and stale_evidence
    # (freshness) — can FOLLOW A RENAME by component instead of by name. Purely additive: on a trace with
    # no stampable models the stamp is empty and every consumer is byte-identical to its pre-2d behavior.
    from .component import assign_component_ids
    assign_component_ids(t)
    # Residuals are first-class artifacts (§13, v1.8): fold any legacy list forward, then merge the
    # derived stale-evidence residuals in as Residual artifacts so the viewer sees a single surface.
    lineage.migrate_residuals(t)
    derived = stale_evidence(t)
    arts = t.setdefault("artifacts", [])
    existing = {a.get("artifact_id") for a in arts if lineage.is_residual(a)}
    for r in derived:
        if r.get("residual_id") not in existing:
            arts.append(lineage.residual_to_artifact(r))

    # Living goal guard (Phase 1): a criterion resolved `done` is AT RISK when its evidence no longer
    # reflects the current code. Two independent signals feed it:
    #   1. STRUCTURAL — a derived stale-evidence residual (a Diff/IMLModel touched the symbol after the
    #      proof). Fires when the change is recorded on the trace (typically the agent's own edit).
    #   2. HASH-BASED — `artifact_freshness` (stamped by the extension: store-ref -> fresh/stale/gone by
    #      re-hashing the current source). This catches an EXTERNAL on-disk edit the trace has no Diff
    #      for. Freshness is keyed by the store ref (`fr1`); a ponens artifact id is that ref prefixed
    #      (`fr1-result-3`), so map back by prefix.
    stale_by_vr = {}
    for r in derived:
        tgt = r.get("target") or {}
        if tgt.get("target_type") == "artifact" and tgt.get("target_id"):
            stale_by_vr[tgt["target_id"]] = r
    freshness = t.get("artifact_freshness") or {}
    # Generic (any-oracle) freshness verdicts, incl. `unknown` for evidence whose subject cannot be
    # re-read (ORACLE_SPEC v0.2 §4) — reported on the item, never silently fresh.
    generic_fresh = generic_evidence_freshness(t)["verdicts"]
    from . import oracles as _oracles

    def _freshness_for(aid):
        if not aid or not freshness:
            return None
        if aid in freshness:
            return freshness[aid]
        for ref, fr in freshness.items():
            if aid == ref or (isinstance(aid, str) and aid.startswith(str(ref) + "-")):
                return fr
        return None

    # An OPEN drift residual the EXTENSION emitted for this evidence (freshness `limitation`/`defeater`
    # over a stale/gone/hand-edited artifact), related to the evidence id. Lets the hash-based at_risk
    # path name a residual + carry its statement, exactly like the structural stale_evidence path, so
    # `at_risk_residual_id`/`at_risk_reason` are populated consistently however the drift was detected.
    _DRIFT_KINDS = {"limitation", "defeater", "stale_evidence"}

    def _drift_residual_for(aid):
        if not aid:
            return None
        for r in lineage.residual_surface(t):
            if str(r.get("status") or "open").lower() != "open" or r.get("kind") not in _DRIFT_KINDS:
                continue
            rel = r.get("related_artifact_ids") or []
            if any(aid == x or (isinstance(aid, str) and isinstance(x, str)
                                and (aid.startswith(x + "-") or x.startswith(aid + "-"))) for x in rel):
                return r
        return None

    for g in t.get("goals", []):
        resolved = []
        for item in g.get("acceptance", []):
            r = resolve_item(item, t, goal=g)
            it = dict(item)
            it["status"] = r["status"]
            it["from_trace"] = r["from_trace"]
            # Evidence worded like the criterion but not as it (`property_match: "exact"`): for a person.
            if r.get("candidates"):
                it["candidates"] = r["candidates"]
            # A typed criterion keeps its {artifact} spec in `evidence`; the resolved artifact id goes
            # to `evidence_ref`. Legacy items (no dict spec) keep `evidence` = the resolved id.
            if isinstance(item.get("evidence"), dict):
                it["evidence_ref"] = r["evidence"]
            else:
                it["evidence"] = r["evidence"]
            # AT RISK: resolved `done`, but the evidence no longer reflects the current code — via a
            # structural stale-evidence residual OR hash-based freshness (an external edit). Still met
            # (the evidence exists); this is the honesty layer that says "re-verify before you trust it".
            if r["status"] == "done":
                stale = stale_by_vr.get(r["evidence"])
                fr = _freshness_for(r["evidence"])
                if stale:
                    it["at_risk"] = True
                    it["at_risk_reason"] = stale.get("statement")
                    it["at_risk_residual_id"] = stale.get("residual_id")
                elif fr in ("stale", "gone"):
                    it["at_risk"] = True
                    # Name the extension's drift residual when present, so this path carries an
                    # `at_risk_residual_id` + statement like the structural path above.
                    drift = _drift_residual_for(r["evidence"])
                    if drift:
                        it["at_risk_reason"] = drift.get("statement")
                        it["at_risk_residual_id"] = drift.get("residual_id")
                    else:
                        it["at_risk_reason"] = ("The source was removed since this was verified."
                                                if fr == "gone"
                                                else "The code changed since this was verified — re-check to restore the guarantee.")
            # Graded evidence (ORACLE_SPEC v0.2 §6): the honest strength of what resolved this item, and
            # its freshness verdict when one is derivable — so "met" is never read without its grade.
            if r.get("evidence"):
                st = evidence_strength_of(r["evidence"], t)
                if st:
                    it["evidence_strength"] = st
                if r["evidence"] in stale_by_vr:
                    it["freshness"] = "detached" if stale_by_vr[r["evidence"]].get("kind") == "detached_evidence" else "stale"
                elif r["evidence"] in generic_fresh:
                    it["freshness"] = generic_fresh[r["evidence"]]
                    if generic_fresh[r["evidence"]] == _oracles.UNKNOWN and r["status"] == "done":
                        it["freshness_note"] = "The subject of this evidence cannot currently be re-read; treat as unverified-fresh."
            resolved.append(it)
        g["acceptance"] = resolved
        g["progress"] = progress_of(resolved)
        # Weakest link: the minimum strength over REQUIRED items that resolved done (unranked ignored).
        ranked = [it["evidence_strength"] for it in resolved
                  if it.get("status") == "done" and it.get("required", True) and it.get("evidence_strength")]
        if ranked:
            g["min_strength"] = max(ranked, key=_oracles.strength_rank)
        # Count of criteria that are met-but-stale, so a card can read "met, N at risk" at a glance.
        g["at_risk"] = sum(1 for it in resolved if it.get("at_risk"))
        g["cone"] = sorted(goal_relevant_actions(g, t))
        # Work recorded UNDER this goal vs work that is evidence FOR one of its criteria. See
        # `goal_coverage`: computed after resolution, because `evidence_ref` is what resolution settled.
        g["coverage"] = goal_coverage(g, t)
        # The residuals that QUALIFY this goal (bound to a gap item or touching its scope) — the ids so a
        # viewer can scope "needs attention" to THIS goal instead of the whole trace's negative space.
        gr = goal_residuals(g, t, derived)
        g["open_gaps"] = len(gr)
        g["gap_residual_ids"] = [r.get("residual_id") for r in gr if r.get("residual_id")]
        # Grade the definition of done itself (met vs certified), over the RESOLVED items. Default
        # (non-high-stakes) grading, matching the desktop/viewer so signals don't diverge across tools.
        g["faithfulness"] = faithfulness_of(g)
        # GOVERNED axis (Goal Contract §5-6): evaluate the goal's effective policies over its cone.
        # Only attached when the goal declares evaluable policies — absent means "no governance declared".
        eff = _effective_policies(g)
        unresolved = unresolved_refs(g)
        if eff:
            gov = governance_of(g, t, eff)
            g["governed"] = gov["governed"]
            g["governance"] = gov["evaluations"]
        if unresolved:
            # The author declared governance that could not be evaluated. That is not "governed",
            # whatever the refs that did resolve say - block by default (Goal Contract §6).
            g["governance_unresolved"] = unresolved
            g["governed"] = False
        else:
            g.pop("governance_unresolved", None)

    t["exploration_actions"] = sorted(unattributed_actions(t))
    # Artifacts belonging to no goal at all. Empty for a current record; a non-empty list says the
    # bookkeeping has a hole (or the record predates it).
    unstamped = unstamped_artifacts(t)
    if unstamped:
        t["unstamped_artifacts"] = unstamped

    # At-a-glance summary, computed here so the viewer never re-derives it.
    evals = t.get("policy_evaluations", [])
    # Expose the residual surface (projected from Residual artifacts) on `residuals` — a derived view
    # for renderers; the canonical store is the artifacts themselves (§13, v1.8).
    res = lineage.residual_surface(t)
    t["residuals"] = res
    is_open = lambda r: _lc(r.get("status") or "open") == "open"  # noqa: E731
    goals = t.get("goals", [])
    faith = [g.get("faithfulness") or {} for g in goals]
    t["summary"] = {
        "policy_violations": sum(1 for e in evals if _lc(e.get("status")) == "failed"),
        "open_residuals": sum(1 for r in res if is_open(r)),
        "open_high": sum(1 for r in res if is_open(r) and _lc(r.get("severity")) in ("high", "critical")),
        "stale_evidence": sum(1 for r in res if r.get("derived")),
        "goals_total": len(goals),
        "goals_met": sum(1 for f in faith if f.get("met")),
        # GOVERNED counts only goals that DECLARE policies (governed present) and passed them.
        "goals_governed": sum(1 for g in goals if g.get("governed") is True),
        "goals_certified": sum(1 for f in faith if f.get("certified")),
        # Living guard (Phase 1): goals with ≥1 met-but-stale criterion, and the total such criteria.
        "goals_at_risk": sum(1 for g in goals if g.get("at_risk")),
        "criteria_at_risk": sum(g.get("at_risk", 0) for g in goals),
    }
    return t


# ── What to do next (TRACE_SPEC §18.3 read as a to-do list) ──────────────────────────────────────
# The enriched trace already grades every goal item and derives every stale/detached residual; this folds
# them into ONE ordered list of next steps, so an agent (or a person) can pick up where the record stops:
#   1. blocked goal items — evidence exists but is contested (a failed conformance, a defeater): fix first;
#   2. required goal items still todo — nothing established yet;
#   3. done items whose evidence went stale/detached — re-establish;
#   4. open residuals with a suggested_check, highest severity first;
#   5. optional goal items still todo.
# Pure over the trace; `ponens trace next` prints it.

_SEV_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}
_KIND_TAG = {"fix": "FIX", "establish": "ESTABLISH", "connect": "CONNECT", "refresh": "REFRESH", "gap": "GAP", "optional": "OPTIONAL"}


def _resolved_evidence_ref(item):
    """The artifact an enriched acceptance item actually resolved to.

    `evidence` carries two shapes, and this function has now been wrong about it three times. On a
    TYPED criterion it is the requirement (`{"artifact": "VerificationResult"}`) and the resolved id
    goes in `evidence_ref`; on an untyped one - which is what `ponens trace goal accept` creates -
    `enrich` writes the resolved id straight into `evidence`. Reading only `evidence_ref` meant no
    criterion from `goal accept` could ever produce a `refresh` step, so `trace next` never once told
    anyone to re-run stale evidence. Read both, in one place."""
    ref = item.get("evidence_ref")
    if ref:
        return ref
    ev = item.get("evidence")
    return ev if isinstance(ev, str) else None


def _unattached_of_type(enriched, art_type, item):
    """Artifact ids of the required TYPE that root in nothing this criterion names.

    The precise statement is "evidence of the kind you asked for exists, and is about something else" -
    which is different from "no evidence" and from "it is met", and is what a reader needs to tell those
    apart. Deliberately narrow: only the required type counts, so a decomposition does not get offered
    as the answer to a criterion that asked for a proof.
    """
    if not art_type or art_type == "the required evidence":
        return []
    want = _canon_art_type(art_type)
    comp = item.get("component") or {}
    # ONLY for a criterion that names a component. A project-level criterion (§11.2) names a REFERENCE
    # and joins on `reference_artifact_id` instead, so "roots in nothing it names" has nothing to test
    # against - and an unguarded version matched every artifact of the type, turning a plain `establish`
    # into a bogus `connect` on three binding goals that had no evidence at all.
    if not any(_component_parts(comp)):
        return []
    out = []
    for a in enriched.get("artifacts", []):
        if _canon_art_type(a.get("artifact_type")) != want:
            continue
        if _about_component(a, comp, enriched):
            continue                      # it DOES rest on it; the criterion is simply unresolved
        out.append(a.get("artifact_id"))
    return out


def next_steps(trace, limit=None, enriched=None):
    """Ordered next steps over an (un-enriched) trace: [{kind, priority, goal_id, item_id, label, why,
    suggested, evidence_ref}] — see the module comment for the order. `kind` in fix | establish |
    refresh | gap | optional. `enriched` is `enrich(trace)` when the caller already has it; it is
    only read."""
    import copy
    e = enriched if enriched is not None else enrich(copy.deepcopy(trace))
    stale = {}
    for r in lineage.residual_surface(e):
        if r.get("derived") and r.get("kind") in ("stale_evidence", "detached_evidence") and _lc(r.get("status") or "open") == "open":
            tgt = (r.get("target") or {}).get("target_id")
            if tgt:
                stale[tgt] = r
    steps = []
    for goal in e.get("goals") or []:
        gid = goal.get("id")
        for it in goal.get("acceptance") or []:
            st = _lc(it.get("status") or "todo")
            required = it.get("required", True) is not False
            base = {"goal_id": gid, "item_id": it.get("id"), "label": it.get("label") or it.get("id"),
                    "evidence_ref": _resolved_evidence_ref(it)}
            ref = it.get("reference")
            comp = it.get("component") or {}
            what = _component_label(comp) or "the component"
            # Same two shapes. On a TYPED criterion `evidence` is the requirement - `{"artifact":
            # "VerificationResult"}` - and names what to produce. On an untyped one it is a plain
            # artifact id, either authored that way or written there by `enrich`, which stores the
            # resolved ref in `evidence` when there was no requirement object to keep. Reading the
            # second as the first crashed `trace next` outright, on the flagship demo among others -
            # the one command whose whole job is to say what to do about an open gap.
            ev = it.get("evidence")
            art = (ev.get("artifact") if isinstance(ev, dict) else None) or "the required evidence"
            if st == "blocked":
                steps.append(dict(base, kind="fix", priority=1,
                                  why="evidence exists but is contested (a failed check or an open defeater)",
                                  suggested=("fix the code or the mapping, then re-establish conformance against " + ref) if ref
                                  else "resolve the defeater, then re-run the evidence"))
            elif st in ("todo", "doing") and required:
                # EVIDENCE OF THE RIGHT TYPE IS ALREADY HERE, and roots in nothing this criterion names.
                #
                # "Produce a VerificationResult for `allowed`" is wrong advice when the record holds two
                # of them: `config-driven` proved `code_matches_spec` over a model of exactly that, and
                # `next` told a reader to go and do the work again. Measured across 73 records - 18 of
                # them hold verdicts that answer no stated requirement - and this is the surface whose
                # whole job is to say what to do about it, so it was the one giving the worst answer.
                #
                # A CONNECTION step, not "done" and not an escalation. Whether that result IS the
                # answer is a judgement, and it is the AGENT'S to make - the attribution reconciler
                # exists for exactly this and asks a model which produced symbol is the formalization of
                # an unresolved component. It could not fire here because the verification carried no
                # symbol at all, so there was nothing to offer it; with one, it does. So this step names
                # a decision to be taken, not a question to pass upward.
                loose = _unattached_of_type(e, art, it) if isinstance(ev, dict) else []
                if loose:
                    many = len(loose) > 1
                    shown = ", ".join(loose[:3]) + (" and %d more" % (len(loose) - 3) if len(loose) > 3 else "")
                    steps.append(dict(base, kind="connect", priority=2,
                                      why=("%d results already in the record answer nothing that was asked for"
                                           % len(loose)) if many
                                          else "a result already in the record answers nothing that was asked for",
                                      suggested="decide whether %s %s about `%s` - if so, record that and "
                                                "the two connect; if not, the work is still to do"
                                                % (shown, "are" if many else "is", what)))
                else:
                    steps.append(dict(base, kind="establish", priority=2, why="required, nothing established yet",
                                      suggested=("establish conformance against " + ref + " (check_conformance / formal_conform)") if ref
                                      else "produce " + art + " for " + what))
            elif st == "done" and _resolved_evidence_ref(it) in stale:
                r = stale[_resolved_evidence_ref(it)]
                steps.append(dict(base, kind="refresh", priority=3, why=r.get("statement") or "the evidence is stale",
                                  suggested=r.get("suggested_check") or "re-run the evidence against the current code"))
            elif st in ("todo", "doing") and not required:
                steps.append(dict(base, kind="optional", priority=5, why="optional, not yet established",
                                  suggested="establish when convenient"))
    # Stale or detached evidence that NO acceptance criterion covers. The refresh branch above only
    # fires through a goal, and the gap loop below deliberately skips derived residuals - so evidence
    # that went out of date on a record with no goal fell between them and `next` said "nothing to do"
    # while `trace residuals --derived` said "out of date, re-run it". A merged record is the ordinary
    # way to end up there: `trace merge --combine` carries the evidence and declares no goals.
    covered = {st.get("evidence_ref") for st in steps if st.get("kind") == "refresh"}
    for tgt, r in stale.items():
        if tgt in covered:
            continue
        steps.append({"kind": "refresh", "priority": 3, "goal_id": None, "item_id": tgt,
                      "label": r.get("target_symbol") or tgt,
                      "why": r.get("statement") or "the evidence is out of date",
                      "suggested": r.get("suggested_check")
                      or "re-run the evidence against the current code",
                      "evidence_ref": tgt, "severity": r.get("severity")})

    for r in lineage.residual_surface(e):
        if _lc(r.get("status") or "open") != "open" or r.get("derived"):
            continue
        sc = r.get("suggested_check")
        if not sc:
            continue
        # A standing ASSUMPTION is the boundary the evidence rests on, not a to-do — it becomes a step only
        # when it is severe enough to demand discharge.
        if is_standing_assumption(r):
            continue
        # A gap whose own stated condition has since come true is demoted, not dropped: the claim it
        # made has passed its moment, but nobody has said it is settled. Left at the same priority it
        # told a reader to "answer the question, then record the answer" about a question answered two
        # turns earlier - while the project's failing test suite sat fifth on the same list.
        over = r.get("overtaken")
        steps.append({"kind": "gap", "priority": 6 if over else 4, "goal_id": None,
                      "item_id": r.get("residual_id"),
                      "label": r.get("statement") or r.get("residual_id"),
                      "why": ("may no longer apply: " + str(over.get("why"))) if over
                             else "open " + str(r.get("kind") or "residual") + " (" + str(r.get("severity") or "medium") + ")",
                      "suggested": str(over.get("recheck")) if over else sc,
                      "evidence_ref": None, "severity": r.get("severity"),
                      **({"subject": r["subject"]} if r.get("subject") else {}),
                      **({"overtaken": True} if over else {})})
    steps.sort(key=lambda x: (x["priority"], _SEV_RANK.get(_lc(x.get("severity") or "medium"), 2),
                              str(x.get("goal_id") or ""), str(x.get("item_id") or "")))
    steps = _fold_shared_cause(steps)
    return steps[:limit] if limit else steps


def _strip_citation(text):
    """Drop a trailing `[fr3-regions]` - the only thing distinguishing gaps that share one cause."""
    return re.sub(r"\s*\[[^\]]+\]\.?$", "", str(text or "")).rstrip(" .")


def _fold_shared_cause(steps):
    """Several gaps saying the same thing about different results become ONE step.

    A single hand-edit to `rounding.py` undermined four results; `next` listed it as items 5, 7, 8 and
    9, identical but for the citation. Folded in `next_steps` rather than in a renderer so every
    reader of the list - the terminal, an agent, the desktop - sees the same count.
    """
    out, at = [], {}
    for s in steps:
        if s["kind"] != "gap":
            out.append(s)
            continue
        key = (_strip_citation(s.get("label")), s.get("why"))
        if key in at:
            first = out[at[key]]
            first.setdefault("also", []).append(s.get("item_id"))
            subs = first.setdefault("subjects", [])
            if s.get("subject") and s["subject"] not in subs:
                subs.append(s["subject"])
            n = len(first["also"]) + 1
            shown = ", ".join(subs[:4]) + (" and %d more" % (len(subs) - 4) if len(subs) > 4 else "")
            first["label"] = _strip_citation(key[0]) + " - %d results affected%s" % (n, (": " + shown) if shown else "")
            continue
        at[key] = len(out)
        if s.get("subject"):
            s["subjects"] = [s["subject"]]
        out.append(s)
    return out


def is_standing_assumption(r):
    """A gap that states the BOUNDARY the evidence rests on, rather than work to do.

    One predicate, used by `next` (which holds these back) and by `overview` (which collapses them),
    because two definitions of "standing" drifting apart is how one rendering ends up contradicting
    another on the same record. A high or critical assumption is NOT standing: at that severity it is
    something to discharge, and it stays in the list with everything else.
    """
    return (_lc(r.get("kind")) == "assumption"
            and _lc(r.get("severity") or "medium") not in ("high", "critical"))


def standing_assumptions(trace):
    """Open assumptions deliberately held back from `next` - the boundary the evidence rests on rather
    than work to do. They are still real, so anything that reports "nothing to do" has to account for
    them or it contradicts `trace residuals`, which lists them with their checks."""
    out = []
    for r in lineage.residual_surface(trace):
        if _lc(r.get("status") or "open") != "open" or r.get("derived"):
            continue
        if not r.get("suggested_check"):
            continue
        if is_standing_assumption(r):
            out.append(r)
    return out


def render_next(steps, standing=()):
    if not steps:
        # "no open gap has a suggested check" was flatly untrue whenever an assumption had been held
        # back: `trace residuals` showed exactly such a gap, with its check, on the same record. Two
        # renderings of one fact telling different stories is the thing a reader cannot recover from.
        n = len(standing)
        if n:
            lines = ["Nothing to do: every required goal item is established.",
                     f"{n} standing assumption(s) remain - the boundary the evidence rests on, not work:"]
            for r in standing:
                lines.append(f"  - {r.get('statement') or r.get('residual_id')}")
                if r.get("suggested_check"):
                    lines.append(f"      to discharge: {r['suggested_check']}")
            return "\n".join(lines)
        return "Nothing to do: every required goal item is established and no open gap has a suggested check."
    out = []
    for i, s in enumerate(steps, 1):
        head = str(i) + ". [" + _KIND_TAG[s["kind"]] + "] " + str(s["label"])
        if s.get("goal_id"):
            head += "  (" + str(s["goal_id"]) + ")"
        out.append(head)
        out.append("     why: " + str(s["why"]))
        out.append("     do:  " + str(s["suggested"]))
    return "\n".join(out)
