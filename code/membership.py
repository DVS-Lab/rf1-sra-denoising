"""Construct participant-visit reward units from validated, like-for-like inputs."""
from __future__ import annotations

from collections import defaultdict

from common import PIPES, TASKS, digest, group

SCOPES = {"p01": PIPES[:2], "all_four": PIPES}


def sets(rows, validated):
    """Return ordered estimates and partial Doors records for one visit and measure.

    Deduplicate identical fits across scopes. Never use a partial Doors estimate as
    a matched measurement. A failed run can still be valid for another pipeline.
    """
    keys = {group(r) for r in rows}
    if len(keys) != 1:
        raise ValueError("Expected exactly one participant, session and reward measure")
    subject, session, measure = keys.pop()
    ordered = sorted(rows, key=lambda r: (TASKS.index(r["task"]), int(r["run"])))
    lookup = {r["id"]: r for r in ordered}
    if len(lookup) != len(rows):
        raise ValueError("Duplicate constituent")
    available = {p: {key for key in lookup if (key, p) in validated} for p in PIPES}
    estimates, partial = {}, []
    for scope, pipelines in [*(("variant", (p,)) for p in PIPES), *SCOPES.items()]:
        common = set.intersection(*(available[p] for p in pipelines))
        members = [key for key in lookup if key in common]
        if not members:
            continue
        if measure == "combineddoors":
            missing = sorted(set(TASKS[:2]) - {lookup[m]["task"] for m in members})
            if missing:
                for p in pipelines:
                    partial.append(dict(subject=subject, session=session, scope=scope, pipeline=p,
                                        missing_tasks=missing, available_l1=members))
                continue
        for p in pipelines:
            k = (p, tuple(members))
            if k not in estimates:
                mid = digest(members)[:16]
                estimates[k] = dict(subject=subject, session=session, reward_measure=measure,
                                    pipeline=p, members=members, membership=mid, scopes=[],
                                    analysis_level="L2" if len(members) > 1 else "L1_passthrough")
            estimates[k]["scopes"].append(scope)
    return list(estimates.values()), partial


def partition(rows):
    batches = defaultdict(list)
    for r in rows:
        if r["eligible"]:
            batches[group(r)].append(r)
    return batches


def matched(rows, scope):
    """Drop entire sets if any required fit failed, including after L2."""
    required = set(SCOPES[scope])
    grouped = defaultdict(list)
    for row in rows:
        if scope in row["scopes"]:
            grouped[row["subject"], row["session"], row["reward_measure"],
                    tuple(row["members"])].append(row)
    for batch in grouped.values():
        if {v["pipeline"] for v in batch} == required and len(batch) == len(required):
            yield from batch
