"""Artifact lineage / provenance over a trace — a reusable primitive.

The trace links artifacts via `derived_from` (parent artifact ids); an artifact's *lineage* is the
transitive closure of that relation. These helpers answer, for a SPECIFIC artifact, "what produced it,
and does its provenance root in a given code component / kind of step?" — e.g. does this
`VerificationResult` trace back to autoformalizing `settle`?

This is the substrate for Goal-Contract acceptance resolution (GOAL_CONTRACT_v0_2 §4 — resolve by
lineage, not description text) and for provenance policies (APPLY_FORMAL_METHODS_PACK — "a proof or a
decomposition in its lineage"). Kept dependency-free (walks the trace dict only) so both `goals.py`
and the policy engine can use it without an import cycle.
"""


# ---- time order (Trace Spec §8.1 `seq`) ---------------------------------------------------------------
# An action's `id` is its identity: artifacts point at it (`producer_action_id`, `introduced_by_action_id`)
# and it never changes. Its place in TIME is `seq` when the trace carries one, and `id` when it does not -
# so a trace written before `seq` existed is ordered exactly as it always was. Every "before", "after",
# "latest" and "later" in ponens reads the order from here; every lookup stays on `id`.

class TimeOrderError(ValueError):
    """The actions cannot be put in time order: `seq` on some actions only, two actions with one `seq`,
    or a `seq` that is not an integer. `validate_trace` reports the same thing as an error."""


def _has_seq(a):
    return isinstance(a, dict) and a.get("seq") is not None


def timing_errors(trace):
    """Why the trace's actions cannot be put in time order (Trace Spec §8.1) - empty when they can.

    A trace either gives every action a `seq` or gives none (then `id` is the order); the `seq` values
    are distinct integers. Anything else is refused, never guessed at: a tie or a gap in the clock is
    exactly the ambiguity `seq` exists to remove."""
    acts = [a for a in (trace.get("actions") or []) if isinstance(a, dict)]
    timed = [a for a in acts if _has_seq(a)]
    if not timed:
        return []
    errs = []
    for a in timed:
        if not isinstance(a["seq"], int) or isinstance(a["seq"], bool):
            errs.append(f"action {a.get('id')}: 'seq' must be an integer, not {a['seq']!r}")
    untimed = [a.get("id") for a in acts if not _has_seq(a)]
    if untimed:
        errs.append(f"actions {', '.join(str(i) for i in untimed)} carry no 'seq' while the trace's other "
                    f"actions do: give every action a 'seq', or none")
    by_seq = {}
    for a in timed:
        if isinstance(a["seq"], int) and not isinstance(a["seq"], bool):
            by_seq.setdefault(a["seq"], []).append(a.get("id"))
    for s, ids in by_seq.items():
        if len(ids) > 1:
            errs.append(f"duplicate 'seq' {s} on actions {', '.join(str(i) for i in ids)}")
    return errs


def time_key(trace):
    """A sort key putting the trace's actions in time order: `seq` when they carry it, else `id`.
    Raises TimeOrderError when they cannot be ordered (see `timing_errors`)."""
    errs = timing_errors(trace)
    if errs:
        raise TimeOrderError("the actions cannot be put in time order: " + "; ".join(errs))
    if any(_has_seq(a) for a in (trace.get("actions") or [])):
        return lambda a: a["seq"]
    return lambda a: a["id"]


def step_time(trace):
    """A function from an action id to its place in time, for comparing the actions artifacts name
    (`producer_action_id`, `introduced_by_action_id`). `when(None)` is `default` (0 unless given), as the
    `or 0` it replaces; an id naming no action keeps its own value (a dangling id is a validation error).
    With no `seq` in the trace every id maps to itself, so the order is exactly the old `id` order."""
    time_key(trace)                  # refuses a trace with no one time order
    times = {a.get("id"): a["seq"] for a in (trace.get("actions") or []) if _has_seq(a)}

    def when(aid, default=0):
        if aid is None:
            return default
        try:
            return times.get(aid, aid)
        except TypeError:          # an unhashable id - malformed; compare it as it stands
            return aid
    return when


def _artifacts_by_id(trace):
    return {a.get("artifact_id"): a for a in trace.get("artifacts", []) if isinstance(a, dict)}


def _payload(a):
    return (a or {}).get("payload") or {}


def ancestor_ids(artifact_id, trace, _by_id=None, _seen=None):
    """The transitive `derived_from` closure of an artifact — its ancestor ids (excluding itself).

    Cycle-safe (a malformed trace with a `derived_from` cycle terminates)."""
    by_id = _by_id if _by_id is not None else _artifacts_by_id(trace)
    seen = _seen if _seen is not None else set()
    out = set()
    art = by_id.get(artifact_id)
    if not art:
        return out
    for pid in art.get("derived_from") or []:
        if pid in seen:
            continue
        seen.add(pid)
        out.add(pid)
        out |= ancestor_ids(pid, trace, by_id, seen)
    return out


def lineage_artifacts(artifact_id, trace):
    """The artifact plus all its ancestors, as artifact dicts (the artifact itself first)."""
    by_id = _artifacts_by_id(trace)
    self_art = by_id.get(artifact_id)
    if not self_art:
        return []
    return [self_art] + [by_id[i] for i in ancestor_ids(artifact_id, trace, by_id) if i in by_id]


def lineage_types(artifact_id, trace):
    """The set of `artifact_type`s appearing in an artifact's lineage (self + ancestors)."""
    return {a.get("artifact_type") for a in lineage_artifacts(artifact_id, trace)}


def _lineage_symbols(artifact_id, trace):
    """(specific_targets, model_symbols) over an artifact's lineage, read from STRUCTURED fields.

    `specific_targets` — per-artifact `target_symbol`s: a VerificationGoal, Decomp, or targeted Diff
    names the ONE component it is about. `model_symbols` — the broader set an IMLModel formalized.
    The specific targets, when present, pin the component precisely; the model's full symbol list is
    only a fallback for artifacts that declare no target of their own (otherwise a decomposition of
    `fee_tier` would look like it "roots in" every symbol the shared model happens to contain)."""
    specific, model = set(), set()
    for a in lineage_artifacts(artifact_id, trace):
        p = _payload(a)
        ts = p.get("target_symbol") or a.get("target_symbol")
        if ts:
            specific.add(ts)
        for s in (p.get("symbols") or []):
            if isinstance(s, str):
                model.add(s)
            elif isinstance(s, dict) and s.get("name"):
                model.add(s["name"])
    return specific, model


def source_symbols(artifact_id, trace):
    """The code symbols / components an artifact's lineage rests on (specific targets ∪ model symbols)."""
    specific, model = _lineage_symbols(artifact_id, trace)
    return specific | model


def roots_in_component(artifact_id, component, trace):
    """Does this artifact's lineage rest SPECIFICALLY on the given component (function / symbol)? An
    artifact that declares its own `target_symbol` is about THAT symbol — not every symbol the shared
    model formalized. Only when nothing in the lineage names a target do we fall back to model symbols.

    ADDITIVE component-identity path (2d): when the trace carries stamped `component_ids` (via
    `assign_component_ids`, injected by enrich), the artifact ALSO roots in `component` if its own (or a
    lineage ancestor's) `target_component_id` equals the component id that the NAME `component` currently
    resolves to. This makes rooting FOLLOW A RENAME (clamp -> clamp_int chains to the same component id).
    The result is `name_result OR component_id_result` — purely additive: a trace with no component_ids
    is byte-identical to the pre-2d behavior, and nothing that matched by name before stops matching."""
    specific, model = _lineage_symbols(artifact_id, trace)
    name_result = component in specific if specific else component in model
    if name_result:
        return True

    # Component-identity alternative — only when the trace has been stamped.
    by_name = _component_by_name(trace)
    if by_name:
        want = by_name.get(component)
        if want is not None and want in _lineage_component_ids(artifact_id, trace):
            return True

    # LAST-RESORT: a MODULE-QUALIFIED criterion against a bare symbol.
    #
    # An author (or an agent) naturally writes `pricing.apply_discount`, while every artifact records
    # the bare `apply_discount` the engine formalized - so the criterion matched nothing and the goal
    # read 0% with the evidence sitting in the trace. Observed end to end on real agent output.
    #
    # Deliberately a FALLBACK and never a shortcut: it applies only when the qualified name matched
    # nothing anywhere, and only to the last dotted segment. `a.foo` will match a bare `foo` from
    # another module, which is the residual risk accepted here - the alternative is a criterion that
    # can never resolve, and a record that understates what was established is the worse failure.
    if "." in str(component):
        tail = str(component).rsplit(".", 1)[-1]
        if tail and tail != component:
            specific, model = _lineage_symbols(artifact_id, trace)
            return tail in specific if specific else tail in model
    return False


def _component_by_name(trace):
    """The trace's LATEST-wins `name -> component_id` map, recovered from stamped `component_ids` on
    model artifacts (`assign_component_ids`). Empty dict when the trace was never stamped — the signal
    that turns the whole component-identity path off (pre-2d behavior). Latest wins: model artifacts are
    read in the time order of their `producer_action_id` so a later revision's mapping overrides an earlier one."""
    models = [a for a in trace.get("artifacts", []) or []
              if isinstance(a, dict) and (_payload(a).get("component_ids"))]
    when = step_time(trace)
    models.sort(key=lambda a: when(a.get("producer_action_id")))
    out = {}
    for m in models:
        for name, cid in (_payload(m).get("component_ids") or {}).items():
            out[name] = cid
    return out


def _lineage_component_ids(artifact_id, trace):
    """The set of `target_component_id`s stamped on an artifact's lineage (self + ancestors) — mirrors
    `_lineage_symbols`'s specific-target read, but over the stamped component id. A VerificationResult
    has no target of its own; its VerificationGoal (an ancestor) carries the `target_component_id`."""
    out = set()
    for a in lineage_artifacts(artifact_id, trace):
        p = _payload(a)
        cid = p.get("target_component_id") or a.get("target_component_id")
        if cid:
            out.add(cid)
    return out


def autoformalized(artifact_id, trace):
    """True iff an `IMLModel` is in the lineage — i.e. the evidence traces back to autoformalization
    of a code component (not hand-authored IML)."""
    return "IMLModel" in lineage_types(artifact_id, trace)


def decomposition_backed(artifact_id, trace):
    """True iff a region `Decomp` is in the lineage — e.g. a test suite generated FROM a decomposition
    rather than ad hoc (a stronger provenance; GOAL_CONTRACT §5 / APPLY_FORMAL_METHODS)."""
    return "Decomp" in lineage_types(artifact_id, trace)


def provenance(artifact_id, trace):
    """A structured provenance summary for a specific artifact — what it is, the code it rests on, and
    which analysis steps are in its lineage. The reusable 'explain this artifact' view."""
    by_id = _artifacts_by_id(trace)
    art = by_id.get(artifact_id)
    if not art:
        return None
    return {
        "artifact_id": artifact_id,
        "artifact_type": art.get("artifact_type"),
        "source_symbols": sorted(source_symbols(artifact_id, trace)),
        "lineage_types": sorted(t for t in lineage_types(artifact_id, trace) if t),
        "autoformalized": autoformalized(artifact_id, trace),
        "decomposition_backed": decomposition_backed(artifact_id, trace),
        "ancestor_ids": sorted(ancestor_ids(artifact_id, trace)),
    }


# --- Residuals as artifacts (Trace Spec §13, v1.8) -----------------------------------------------
# A residual — the trace's *negative space* (an assumption relied on, a claim left unverified, an
# out-of-scope item, a known limitation, a question deferred to review) — is a first-class artifact of
# `artifact_type` "Residual". Its residual-specific fields live in `payload`; it anchors into the
# lineage DAG via `derived_from` (the artifact it qualifies). Pre-1.8 traces carried these in a
# separate top-level `residuals` list; the accessors below read BOTH shapes so old traces keep
# working, and `migrate_residuals` folds a legacy list into artifacts.

RESIDUAL_TYPE = "Residual"

# residual fields carried in an artifact's `payload` (and promoted into the flat surface dict)
_RESIDUAL_PAYLOAD_KEYS = (
    "kind", "defeater_kind", "severity", "status", "source", "statement", "target",
    "related_artifact_ids", "suggested_check", "introduced_by_action_id", "tags", "derived",
    # Plain-language lead (`summary`) shown first by viewers, with the formal IML kept as detail —
    # the `property` that was checked and a `counterexample` input that breaks it (§13).
    "summary", "property", "counterexample",
    # What would make this gap's own claim stop being true (see `apply_overtaken`). Carried through
    # the projection in both directions so the condition survives a round-trip - a gap that states its
    # retirement condition and then loses it on the next read would never retire.
    "retires_when", "record_size_at_declaration",
)


def is_residual(a):
    return isinstance(a, dict) and a.get("artifact_type") == RESIDUAL_TYPE


def residual_anchor(r):
    """The artifact id(s) a residual hangs off in the DAG: its `target` (when it points at an artifact)
    then any `related_artifact_ids`. Empty when unanchored (e.g. the residual targets an action)."""
    out = []
    tgt = r.get("target") or {}
    if tgt.get("target_type") == "artifact" and tgt.get("target_id"):
        out.append(tgt["target_id"])
    for rid in r.get("related_artifact_ids") or []:
        if rid not in out:
            out.append(rid)
    return out


def _residual_name(r):
    kind = (r.get("kind") or "residual").replace("_", " ")
    stmt = (r.get("statement") or "").strip()
    short = (stmt[:48] + "…") if len(stmt) > 49 else stmt
    return f"{kind}: {short}" if short else kind


def residual_to_artifact(r):
    """Convert a legacy residual dict (§13 pre-1.8) into a first-class Residual artifact."""
    payload = {k: r[k] for k in _RESIDUAL_PAYLOAD_KEYS if r.get(k) is not None}
    art = {
        "artifact_id": r.get("residual_id"),
        "artifact_type": RESIDUAL_TYPE,
        "name": _residual_name(r),
        "payload": payload,
    }
    anchor = residual_anchor(r)
    if anchor:
        art["derived_from"] = anchor
    if r.get("statement"):
        art["summary"] = r["statement"]
    if r.get("introduced_by_action_id") is not None:
        art["producer_action_id"] = r["introduced_by_action_id"]
    return art


def artifact_to_residual(a):
    """Project a Residual artifact back to the flat residual dict the surface / §13 policies consume."""
    p = _payload(a)
    r = {"residual_id": a.get("artifact_id")}
    for k in _RESIDUAL_PAYLOAD_KEYS:
        if p.get(k) is not None:
            r[k] = p[k]
    if "statement" not in r and a.get("summary"):
        r["statement"] = a["summary"]
    return r


# --- closing a residual (v1.14) ---------------------------------------------------------------------
#
# A gap is closed by APPENDING a `ResidualResolution` artifact that names it, never by editing the
# residual's `status` in place. Editing is indistinguishable from never having declared the gap: the
# record loses who decided, when, on what grounds, and at which point in the work - and a reader cannot
# tell a waiver from a deletion. A trace is append-only everywhere else; its negative space should be
# no different.
#
# The effective status is therefore DERIVED: the declared status is the base, and the last resolution
# naming the residual wins. Superseding a resolution is itself an append, so a waiver that was later
# reversed stays visible as both.

RESOLUTION_TYPE = "ResidualResolution"

# A resolution may only move a gap to one of these. `open` is not among them - a residual is born open
# and re-opening is a new resolution back to `acknowledged`, not a pretence it was never closed.
RESOLUTION_STATUSES = ("acknowledged", "addressed", "waived")


def is_resolution(a):
    return isinstance(a, dict) and a.get("artifact_type") == RESOLUTION_TYPE


def _resolution_order(a, when):
    """Trace order: by the time of the action that made the decision when it is known, else last. Ties keep
    list order, which is append order, so two resolutions in one action resolve predictably."""
    aid = a.get("producer_action_id")
    return when(aid) if isinstance(aid, int) else float("inf")


def resolutions_of(trace):
    """Every resolution in the trace, oldest first, grouped by the residual it closes."""
    rows = []
    when = step_time(trace)
    for i, a in enumerate(trace.get("artifacts") or []):
        if not is_resolution(a):
            continue
        p = _payload(a)
        rid = p.get("residual_id")
        if not rid:
            continue
        rows.append((_resolution_order(a, when), i, rid, {
            "resolution_id": a.get("artifact_id"),
            "status": p.get("status"),
            "justification": p.get("justification"),
            "by": p.get("by"),
            "at": p.get("at"),
            "action_id": a.get("producer_action_id"),
            "evidence_artifact_ids": p.get("evidence_artifact_ids") or [],
        }))
    out = {}
    for _, _, rid, row in sorted(rows, key=lambda t: (t[0], t[1])):
        out.setdefault(rid, []).append(row)
    return out


# A justification is a CLAIM, and the way a claim is attacked in this model is a Defeater (§13.2): an
# open one means the claim it targets must not be treated as established. A `ResidualResolution` is an
# artifact with an id, so a defeater can target it like any other claim - and when one stands, the
# closure does not hold and the gap is open again. That is how a justification is invalidated without
# being removed: both the waiver and the reason it does not hold stay in the record, and a reader sees
# the argument rather than a silent edit.
#
# Defeating a defeater's own resolution is legal and terminates here by bounded iteration. Eight rounds
# is far past anything real (each round can only settle one more link of a chain of contested
# closures); a tangle that has not settled by then is NOT resolved in favour of closure - see below.
_CONTEST_ROUNDS = 8


def _contested_index(residuals):
    """artifact id -> the residual ids of the Defeaters aimed at it."""
    out = {}
    for r in residuals:
        if str(r.get("kind") or "").lower() != "defeater":
            continue
        rid = r.get("residual_id")
        for ref in residual_anchor(r):
            out.setdefault(ref, []).append(rid)
    return out


def apply_resolutions(residuals, trace):
    """Stamp each residual with its DERIVED status. Mutates and returns the list.

    `status` becomes the status of the last resolution IN FORCE; `declared_status` keeps what the
    producer originally wrote, `resolution` is the one in force, and `resolutions` the full history -
    so a consumer that only reads `status` (every policy, `next`, the grader) gets the right answer,
    and one that wants the audit trail has it without re-deriving anything.

    A resolution contested by an open Defeater is NOT in force: the gap it claimed to close is open
    again, and `resolution_contested_by` names the defeaters that put it there."""
    res = resolutions_of(trace)
    if not res:
        return residuals

    by_id = {r.get("residual_id"): r for r in residuals}
    contested = _contested_index(residuals)
    # Seed from what each producer declared, then settle.
    status = {rid: (r.get("status") or "open") for rid, r in by_id.items()}

    def live_defeaters(resolution_id):
        return [d for d in contested.get(resolution_id, []) if status.get(d, "open") == "open"]

    settled = False
    for _ in range(_CONTEST_ROUNDS):
        changed = False
        for rid, r in by_id.items():
            eff = r.get("status") or "open"
            for row in res.get(rid, []):
                if live_defeaters(row["resolution_id"]):
                    continue                    # contested: this one closes nothing
                if row.get("status"):
                    eff = row["status"]
            if status.get(rid) != eff:
                status[rid] = eff
                changed = True
        if not changed:
            settled = True
            break

    for rid, r in by_id.items():
        hist = res.get(rid)
        if not hist:
            continue
        r["declared_status"] = r.get("status", "open")
        r["resolutions"] = hist
        in_force = None
        for row in hist:
            # A tangle that did not settle is read AGAINST closure: an unresolvable argument about
            # whether a gap is closed is not a closed gap. Failing the other way would let a cycle
            # close a gap that nobody can show is closed.
            blockers = contested.get(row["resolution_id"], []) if not settled else live_defeaters(row["resolution_id"])
            row["contested_by"] = list(blockers)
            if not blockers and row.get("status"):
                in_force = row
        if in_force is not None:
            r["status"] = in_force["status"]
            r["resolution"] = in_force
            if in_force.get("justification") and not r.get("justification"):
                r["justification"] = in_force["justification"]
        else:
            # Every closure is contested - the gap stands as declared, and we say who put it back.
            r["status"] = r["declared_status"]
            r["resolution_contested_by"] = sorted(
                {d for row in hist for d in (row.get("contested_by") or [])})
    return residuals


# --- amending the definition of done (v1.14) ---------------------------------------------------------
#
# The same rule as closing a gap, applied to the thing that says what "done" means. Withdrawing an
# acceptance criterion is the sharper case: a gap that is waived still READS as a gap, but a criterion
# that is deleted leaves nothing behind at all - the goal simply reads met. Measured on the shipped
# Stripe demo: dropping the one criterion that was not met took it from 88% to 100%, and `ponens trace
# integrity` (which indexed only ALREADY-DONE items) reported nothing lost.
#
# So a withdrawal appends a `GoalAmendment` carrying the criterion VERBATIM. It leaves the goal's
# `acceptance` list as the current definition of done - consumers need one unambiguous answer to "what
# is being asked" - while the record keeps what was asked for before, who withdrew it and why.

AMENDMENT_TYPE = "GoalAmendment"

AMENDMENT_CHANGES = ("item_withdrawn", "goal_withdrawn", "goal_replaced", "criteria_reviewed")


def is_amendment(a):
    return isinstance(a, dict) and a.get("artifact_type") == AMENDMENT_TYPE


def amendments_of(trace, goal_id=None):
    """Every amendment in the trace, oldest first, optionally for one goal."""
    rows = []
    when = step_time(trace)
    for i, a in enumerate(trace.get("artifacts") or []):
        if not is_amendment(a):
            continue
        p = _payload(a)
        if goal_id is not None and p.get("goal_id") != goal_id:
            continue
        aid = a.get("producer_action_id")
        rows.append((when(aid) if isinstance(aid, int) else float("inf"), i,
                     dict(p, amendment_id=a.get("artifact_id"), action_id=aid)))
    return [r for _, _, r in sorted(rows, key=lambda t: (t[0], t[1]))]


def amendment_artifact(goal_id, change, reason, action_id, seq, was=None, item_id=None, by=None, at=None):
    """Build the record of one amendment. `was` is the thing as it stood - the whole point: withdrawn
    from the definition of done is not the same as gone from the record."""
    payload = {"goal_id": goal_id, "change": change, "reason": reason}
    if item_id is not None:
        payload["item_id"] = item_id
    if was is not None:
        payload["was"] = was
    if by:
        payload["by"] = by
    if at:
        payload["at"] = at
    what = item_id or goal_id
    return {
        "artifact_id": f"ga{seq}",
        "artifact_type": AMENDMENT_TYPE,
        "name": f"{change}: {what}",
        "summary": reason,
        "producer_action_id": action_id,
        "derived_from": [],
        "payload": payload,
    }


# A gap can say when its own claim would stop being true. `retires_when` is the producer's statement
# of that condition, and the check below is a DERIVATION - recomputed on every read, never written.
#
# Why this exists: `ponens trace next` told a reader to "Answer the question, then record the answer"
# about a question the user had already answered two turns earlier, and listed `test_fees.py fails its
# own tests` fifth, below it, on a project whose suite now passes. Nothing retires a gap. Evidence has
# had derived freshness for a long time; gaps never got it, so a to-do list that is right on Monday is
# wrong by Wednesday and stays wrong. Across 64 measured records not one gap was ever closed by hand
# (`ResidualResolution`: zero), so "somebody will resolve it" is not a mechanism.
#
# Deliberately NOT a closure. Overtaken means "the moment this described has passed - look again", not
# "this is settled": a turn recording more work does not prove the question was answered well, and a
# later green run does not prove the defect was understood. Closure stays what it was - an appended
# `ResidualResolution` carrying a justification somebody is accountable for. This only stops a stale
# item from crowding out a live one.
RETIRES_MORE_EVIDENCE = "more_evidence"

# Artifact types that are ABOUT the record rather than evidence in it. Counting them would let a gap
# retire itself: every declared gap is a Residual, so a second question asked later would "move the
# record on" past the first.
_NOT_EVIDENCE = {"Residual", "ResidualResolution", "GoalAmendment"}


def _evidence_count(trace):
    """How much the record actually holds - artifacts that are evidence, not bookkeeping about it."""
    return sum(1 for a in (trace.get("artifacts") or [])
               if a.get("artifact_type") not in _NOT_EVIDENCE)


def _passing_result_after(trace, target, after_action):
    """A later artifact reporting that `target` passed. Returns its id, or None."""
    want = str(target or "").strip().lower()
    if not want:
        return None
    when = step_time(trace)
    for a in trace.get("artifacts", []) or []:
        p = a.get("payload") or {}
        produced = a.get("producer_action_id")
        # Later IN TIME than the action that raised the gap; with no such action, any result (ids start at 1).
        if not isinstance(produced, int) or (when(produced) <= when(after_action) if after_action else produced <= 0):
            continue
        hay = " ".join(str(p.get(k) or "") for k in ("target", "target_symbol", "file", "summary", "statement"))
        if want not in hay.lower():
            continue
        verdict = str(p.get("status") or p.get("verdict") or p.get("result_summary") or "").lower()
        failed = p.get("failed")
        if verdict in ("passed", "pass", "ok", "proved") or failed is False:
            return a.get("artifact_id")
    return None


# A staleness gap names the result that went out of date. Two very different things wear that one
# shape, and telling them apart is the whole point:
#
#   - the property was re-established afterwards      -> the gap is answered, and retires;
#   - it never was                                    -> the work was ABANDONED, which is a finding.
#
# Measured over 68 records: 48 staleness gaps about the agent's own `.codelogician/` models, and only
# 8 had a later result for the same target. The other 40 are properties the agent established, then
# invalidated by rewriting its model under them, and never came back to. Reported one line at a time
# that reads as bookkeeping; stated once per run it is the most actionable thing in the record.
_RESULT_TYPES = ("StateSpaceAnalysisResult", "VerificationResult", "ConformanceResult")


def _result_index(trace):
    """(target_symbol, when its producing action happened, artifact id) for every result, and each artifact by
    id. "When" is the action's place in time (§8.1 `seq`, else its id) - compared, never shown."""
    by_id, results = {}, []
    when = step_time(trace)
    for a in trace.get("artifacts", []) or []:
        by_id[a.get("artifact_id")] = a
        if a.get("artifact_type") in _RESULT_TYPES:
            results.append(((a.get("payload") or {}).get("target_symbol"),
                            when(a.get("producer_action_id")), a.get("artifact_id")))
    return by_id, results


def _subject_of(r, by_id, when):
    """The (symbol, action, artifact) the result this gap is about was produced for.

    A stored staleness gap names it in `related_artifact_ids`; a DERIVED detached-evidence gap names it
    in `target`. Both are about a result whose subject moved, and reading only the first spelling is
    how one run came to state the same six abandoned properties twice, in different words - six
    "no longer tied to its subject" lines above a "6 properties were abandoned" summary.
    """
    ids = list(r.get("related_artifact_ids") or [])
    tgt = r.get("target") or {}
    if tgt.get("target_type") == "artifact" and tgt.get("target_id"):
        ids.append(tgt["target_id"])
    for rid in ids:
        a = by_id.get(rid)
        if not a:
            continue
        return (a.get("payload") or {}).get("target_symbol"), when(a.get("producer_action_id")), rid
    return None, 0, None


def stamp_subjects(residuals, trace):
    """Record WHICH result each gap is about, as the symbol that result was produced for.

    Several gaps routinely share one statement while being about different results - a single
    hand-edit to `rounding.py` undermined four of them, and the only thing distinguishing the four
    lines was the `[frN]` citation at the end. The subject is what lets them be stated once, as one
    cause with four consequences, without pretending they are the same finding.
    """
    by_id, _ = _result_index(trace)
    when = step_time(trace)
    for r in residuals:
        if r.get("subject"):
            continue
        sym, _at, _rid = _subject_of(r, by_id, when)
        if sym:
            r["subject"] = sym
    return residuals


# An engine `unknown` is a real gap, and it has TWO ways out: prove it, or accept it with a
# justification. A third thing happens in practice and the record never noticed it - the property gets
# proved later, on a second attempt, and the gap stays open beside the proof that answers it.
#
# Matching a later proof to the goal it answers cannot go through the target symbol. The symbol is
# DERIVED from the goal text, and the same property appears under different symbols in the corpus
# (`no_double_charge` as both `sym=charge_fee` and `sym=no_double_charge`); worse, a different, weaker
# property about the same function would match and retire a gap nothing had answered.
#
# The goal's identity is its DESCRIPTION. That is the property itself - a name where it has one
# (`never_negative`), the lambda text where it does not (`fun c -> Impl.minor_unit_exponent
# (abs_currency c) = Entry.minor_unit_exponent c`). Matching on it is exact in the way that matters:
# if the agent REFORMULATED the property to get it through - bounded it, strengthened a hypothesis -
# the description differs, nothing retires, and that is right, because a proof of a different
# statement did not establish this one.
_UNDECIDED = "could not decide"


def _goal_text(art):
    """The property a VerificationGoal states, normalized for comparison but not weakened."""
    p = (art or {}).get("payload") or {}
    return " ".join(str(p.get("description") or "").split()) or None


def classify_undecided(residuals, trace):
    """Retire an engine `unknown` when the SAME goal is later proved. Mutates and returns the list.

    `overtaken`, not closed: on the wire a bounded proof also reads `proved` (ponens accepts only
    proved/refuted/unknown), so "this was answered later" is a reason to look again rather than a
    claim that the property holds unconditionally. The bounded case carries its own limitation gap
    saying so.
    """
    arts = {a.get("artifact_id"): a for a in (trace.get("artifacts") or [])}
    when = step_time(trace)
    # Every goal that was later PROVED, by the text of the goal, with when it happened.
    proved = {}
    for a in trace.get("artifacts") or []:
        if a.get("artifact_type") != "VerificationResult":
            continue
        p = a.get("payload") or {}
        if str(p.get("status")) != "proved":
            continue
        text = _goal_text(arts.get(p.get("goal_artifact_id")))
        if not text:
            continue
        at = when(a.get("producer_action_id"))
        if text not in proved or at > proved[text][0]:
            proved[text] = (at, a.get("artifact_id"))

    for r in residuals:
        if str(r.get("status") or "open") != "open" or r.get("overtaken"):
            continue
        if _UNDECIDED not in str(r.get("statement") or ""):
            continue
        # The result this gap is about, and the goal that result was for.
        for rid in r.get("related_artifact_ids") or []:
            res = arts.get(rid)
            if not res:
                continue
            text = _goal_text(arts.get((res.get("payload") or {}).get("goal_artifact_id")))
            at = when(res.get("producer_action_id"))
            hit = proved.get(text) if text else None
            if hit and hit[0] > at:
                r["overtaken"] = {
                    "why": "the same goal was proved later [%s]" % hit[1],
                    "recheck": "confirm the later proof is of this property unconditionally, not a "
                               "reformulation or a bounded version of it",
                    "by": hit[1],
                }
            break
    return residuals


def _lc_kind(r):
    return str(r.get("kind") or "").lower()


def classify_staleness(residuals, trace):
    """Split staleness gaps into RETIRED (re-established since) and ABANDONED (never was).

    A derivation, so it needs nothing stamped by the producer and applies to records already written.
    """
    by_id, results = _result_index(trace)
    when = step_time(trace)
    for r in residuals:
        if str(r.get("status") or "open") != "open" or r.get("overtaken"):
            continue
        st = str(r.get("statement") or "")
        detached = _lc_kind(r) == "detached_evidence" or "no longer tied to its subject" in st
        stale = bool(r.get("related_artifact_ids")) and "changed since this result" in st
        if not (stale or detached):
            continue
        subj, at, rid = _subject_of(r, by_id, when)
        if not subj:
            continue
        newer = [aid for sym, act, aid in results if sym == subj and act > at]
        if newer:
            r["overtaken"] = {
                "why": "`%s` was established again after this [%s]" % (subj, newer[-1]),
                "recheck": "confirm the later result covers what this one did",
                "by": newer[-1],
            }
        else:
            # Not retired: nothing re-established it. Marked so a reader meets it ONCE, as what it is.
            r["abandoned"] = {"symbol": subj, "result": rid}
    return residuals


def apply_overtaken(residuals, trace):
    """Mark gaps whose own stated condition has since come true. Mutates and returns the list.

    Only a gap that SAID what would retire it is considered: `retires_when` is the producer committing
    in advance to a falsifiable claim, so nothing here has to interpret a statement's prose. A gap
    without it is left exactly as it is, which is why old traces are unaffected.
    """
    evidence = _evidence_count(trace)
    for r in residuals:
        cond = r.get("retires_when")
        if not cond or str(r.get("status") or "open") != "open":
            continue
        intro = r.get("introduced_by_action_id") or 0
        if cond == RETIRES_MORE_EVIDENCE:
            # The size the record had when the gap was raised. Absent (an older producer, or a gap
            # that never stamped one) means the comparison cannot be made, and nothing is claimed.
            was = r.get("record_size_at_declaration")
            if isinstance(was, int) and evidence > was:
                r["overtaken"] = {
                    "why": "the record has grown since this was raised (%d artifacts, was %d)"
                           % (evidence, was),
                    "recheck": "confirm it still applies; close it with a justification if it does not",
                }
        elif isinstance(cond, dict) and cond.get("passing_result_for"):
            hit = _passing_result_after(trace, cond["passing_result_for"], intro)
            if hit:
                r["overtaken"] = {
                    "why": "%s has passed since this was raised [%s]" % (cond["passing_result_for"], hit),
                    "recheck": "confirm the later result covers what failed here",
                    "by": hit,
                }
    return residuals


def residual_surface(trace):
    """The trace's residual surface as flat residual dicts — Residual artifacts projected back to the
    §13 shape, plus any legacy top-level `residuals` (deduped by id). The single accessor every residual
    consumer (policies, goals, faithfulness, report) reads, independent of how a trace stores them."""
    out, seen = [], set()
    for a in trace.get("artifacts", []) or []:
        if not is_residual(a):
            continue
        r = artifact_to_residual(a)
        rid = r.get("residual_id")
        if rid in seen:
            continue
        seen.add(rid)
        out.append(r)
    for r in trace.get("residuals", []) or []:
        rid = r.get("residual_id")
        if rid in seen:
            continue
        seen.add(rid)
        out.append(r)
    # Closure is derived, not stored (see RESOLUTION_TYPE above). Applying it HERE is what makes every
    # existing consumer - the validator, the policy witnesses, `next`, the grader, the report - agree
    # on whether a gap is open without any of them learning about resolutions.
    # Closure first (a resolved gap is not open and never needs retiring), then retirement.
    surface = classify_staleness(apply_overtaken(apply_resolutions(out, trace), trace), trace)
    surface = classify_undecided(surface, trace)
    return stamp_subjects(surface, trace)


def migrate_residuals(trace):
    """Fold a legacy top-level `residuals` list into Residual artifacts (idempotent). Returns the count
    migrated and empties `residuals` so re-runs are no-ops and legacy readers see nothing stale."""
    legacy = trace.get("residuals") or []
    if not legacy:
        return 0
    arts = trace.setdefault("artifacts", [])
    have = {a.get("artifact_id") for a in arts if is_residual(a)}
    n = 0
    for r in legacy:
        if r.get("residual_id") in have:
            continue
        arts.append(residual_to_artifact(r))
        n += 1
    trace["residuals"] = []
    return n
