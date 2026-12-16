"""Directed-cycle model checking under lax semantics, using only stdlib.

The fixed sentence is exists x exists y (incl(y,x) and E(x,y)).  Its input
team is the singleton empty assignment, NOT the empty team.  Under strict
semantics the sentence would instead test self-loop existence.

make_case accepts finite directed graphs, including self-loops and isolates.
"""

from __future__ import annotations

from collections import deque
import hashlib
import json


FAMILY = "directed_cycle"


def _formula():
    return {"op": "exists", "var": "x", "body": {
        "op": "exists", "var": "y", "body": {"op": "and", "args": [
            {"op": "incl", "lhs": ["y"], "rhs": ["x"]},
            {"op": "rel", "name": "E", "args": ["x", "y"], "negated": False},
        ]}}}


def _validated_edges(n, edges):
    if type(n) is not int or n < 1:
        raise ValueError("vertices must be a positive integer")
    values = []
    for edge in edges:
        if (not isinstance(edge, (list, tuple)) or len(edge) != 2
                or any(type(v) is not int or not 0 <= v < n for v in edge)):
            raise ValueError("Each directed edge must contain two vertex indices")
        values.append(tuple(edge))
    if len(values) != len(set(values)):
        raise ValueError("Repeated directed edge")
    return sorted(values)


def _reference(n, edges):
    """Label the source graph using Kahn's topological elimination."""
    adjacency = [[] for _ in range(n)]
    indegree = [0] * n
    for a, b in edges:
        adjacency[a].append(b)
        indegree[b] += 1
    queue = deque(v for v in range(n) if indegree[v] == 0)
    order = []
    while queue:
        v = queue.popleft()
        order.append(v)
        for w in adjacency[v]:
            indegree[w] -= 1
            if indegree[w] == 0:
                queue.append(w)
    return "unsat" if len(order) == n else "sat"


def make_case(vertices, edges, *, seed=0, name="custom"):
    """Create a labelled case; edges are directed zero-based index pairs."""
    edges = _validated_edges(vertices, edges)
    if type(seed) is not int or not isinstance(name, str):
        raise ValueError("seed must be integer; name must be a string")
    domain = [f"v{i}" for i in range(vertices)]
    outcome = _reference(vertices, edges)
    digest = hashlib.sha256(json.dumps([vertices, edges]).encode()).hexdigest()[:16]
    return {
        "schema_version": "team-mc/1",
        "id": f"directed_cycle__n{vertices:03d}__s{seed:03d}__{digest}",
        "semantics": "lax", "expected_result": outcome,
        "structure": {"domain": domain, "relations": {
            "E": {"arity": 2, "tuples": [[domain[a], domain[b]] for a, b in edges]}}},
        "team": {"variables": [], "rows": [[]]},
        "formula": _formula(),
        "source": {"kind": "synthetic", "generator": "generators.workloads.make_case",
                   "distribution": "Declared graph templates and seeded DAG/back-edge pairs; no backend filtering"},
        "metadata": {
            "family": FAMILY, "seed": seed, "expected_result": outcome,
            "parameters": {"vertices": vertices, "edges": len(edges), "graph_name": name},
            "source_problem": {"type": "directed_cycle", "vertices": vertices,
                               "edges": [list(edge) for edge in edges]},
            "literature": "Galliani and Hella, Inclusion Logic and Fixed Point Logic, CSL 2013, Example 9(a)",
            "literature_url": "https://doi.org/10.4230/LIPIcs.CSL.2013.281",
            "domain_policy": "Retain every declared vertex, including isolates",
            "maximum_context_width": 2,
            "semantics_note": "Lax only: the same sentence under strict semantics tests self-loops",
        },
    }
