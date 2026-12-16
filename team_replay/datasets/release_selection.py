"""Plan a small release batch using distinct, evidence-backed archived tasks."""

from .delivery_admission import verified_deliveries
from .historical_inputs import archived_user_text
from .task_identity import task_keys

MAX_RELEASE_TARGETS = 5


def verified_original(case):
    provenance = case.get("provenance") or {}
    source = provenance.get("session_snapshot")
    if not isinstance(source, dict):
        return None
    native = (source.get("runtime_context") or {}).get("source_session_id")
    if not native or provenance.get("native_session_id") != native:
        return None
    if not verified_deliveries(source, provenance.get("delivery_admission")):
        return None
    turns = source.get("turns") or []
    cited = provenance.get("request_sources") or []
    if not cited or not all(
        isinstance(ref, dict) and type(ref.get("turn")) is int and 1 <= ref["turn"] <= len(turns)
        and isinstance(turns[ref["turn"] - 1], dict) and isinstance(ref.get("quote"), str)
        and ref["quote"].strip() and ref["quote"] in archived_user_text(turns[ref["turn"] - 1])
        for ref in cited
    ):
        return None
    if any(not material.get("sha256") or not material.get("size") for material in case.get("materials") or []):
        return None
    return native


def plan_release_batch(source_pools, regression_pools):
    """Select at most one source and one regression dataset per candidate.

    Each input row is an already frozen dataset revision and case (the same
    shape as matching_regression_cases). The caller scopes each pool to its
    candidate revision or to independently relevant regression datasets.
    """
    targets = sorted(source_pools)
    if len(targets) > MAX_RELEASE_TARGETS or set(regression_pools) != set(targets):
        raise ValueError("A release batch supports at most five aligned candidate pools")
    slots = [(kind, target) for kind in ("source", "regression") for target in targets]
    options, source_keys = {}, set()
    for kind, target in slots:
        rows = (source_pools if kind == "source" else regression_pools)[target]
        choices = options[kind, target] = []
        for row in rows:
            case = row["case"]
            native = verified_original(case)
            if not native:
                continue
            keys = task_keys(case) | {("native", native)}
            if kind == "source":
                source_keys.update(keys)
            elif not keys.isdisjoint(source_keys):
                continue
            keys.add(("dataset", row["dataset_id"]))
            frozen = {k: row[k] for k in ("dataset_id", "revision", "document_hash")}
            frozen.update(case_id=case["case_id"], native_session_id=native)
            choices.append((keys, frozen))

    # Assign scarce cases first. Backtracking is bounded by the ten slots and
    # prunes branches that cannot improve the best coverage already found.
    order = sorted((slot for slot in slots if options[slot]), key=lambda slot: (len(options[slot]), slot))
    best = {}

    def assign(index, used, selected):
        nonlocal best
        available = sum(any(keys.isdisjoint(used) for keys, _ in options[slot]) for slot in order[index:])
        if len(selected) + available <= len(best):
            return
        if index == len(order):
            best = selected.copy()
            return
        slot = order[index]
        for keys, row in options[slot]:
            if keys.isdisjoint(used):
                selected[slot] = row
                assign(index + 1, used | keys, selected)
                selected.pop(slot)
        assign(index + 1, used, selected)

    assign(0, set(), {})
    return {
        "ready": bool(slots) and len(best) == len(slots),
        "source": {target: best["source", target] for target in targets if ("source", target) in best},
        "regression": {target: best["regression", target] for target in targets if ("regression", target) in best},
        "missing": [
            {"kind": kind, "target": target,
             "reason": "no_independent_match" if options[kind, target] else "no_verified_original"}
            for kind, target in slots if (kind, target) not in best
        ],
    }
