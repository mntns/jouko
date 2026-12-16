"""Exclusion-based bipartiteness on symmetric edge teams (stdlib only).

The fixed formula is (x | y) or (x | y), with distinct atom occurrences.
Both orientations of every undirected edge are included.  This symmetry is
essential: for arbitrary directed teams, the formula need not characterize
bipartiteness.  Downward closure makes lax/strict decisions coincide here.

No measured solver participates in generation.
"""

from __future__ import annotations

from collections import deque
import hashlib
import json


FAMILY = "exclusion_bipartiteness"


def _formula():
    return {"op": "or", "args": [
        {"op": "excl", "lhs": ["x"], "rhs": ["y"]},
        {"op": "excl", "lhs": ["x"], "rhs": ["y"]},
    ]}


def _validated_edges(n, edges):
    if type(n) is not int or n < 1:
        raise ValueError("vertices must be a positive integer")
    normalized = []
    for edge in edges:
        if (not isinstance(edge, (list, tuple)) or len(edge) != 2
                or any(type(v) is not int or not 0 <= v < n for v in edge)
                or edge[0] == edge[1]):
            raise ValueError("Each undirected edge must have two distinct vertex indices")
        normalized.append(tuple(sorted(edge)))
    if len(set(normalized)) != len(normalized):
        raise ValueError("Repeated undirected edge (including reversed duplicates)")
    return sorted(normalized)


def _reference(n, edges):
    """Label the source graph using BFS two-colouring."""
    adjacency = [[] for _ in range(n)]
    for a, b in edges:
        adjacency[a].append(b)
        adjacency[b].append(a)
    colors = [-1] * n
    for start in range(n):
        if colors[start] >= 0:
            continue
        colors[start] = 0
        queue = deque([start])
        while queue:
            v = queue.popleft()
            for w in adjacency[v]:
                if colors[w] < 0:
                    colors[w] = 1 - colors[v]
                    queue.append(w)
                elif colors[v] == colors[w]:
                    return "unsat"
    return "sat"


def make_case(vertices, edges, *, seed=0, name="custom"):
    """Create a case from a simple undirected graph with zero-based vertices."""
    edges = _validated_edges(vertices, edges)
    if type(seed) is not int or not isinstance(name, str):
        raise ValueError("seed must be integer; name must be a string")
    domain = [f"v{i}" for i in range(vertices)]
    rows = sorted([[domain[a], domain[b]] for edge in edges for a, b in (edge, edge[::-1])])
    outcome = _reference(vertices, edges)
    digest = hashlib.sha256(json.dumps([vertices, edges]).encode()).hexdigest()[:16]
    return {
        "schema_version": "team-mc/1",
        "id": f"exclusion_bipartiteness__n{vertices:03d}__s{seed:03d}__{digest}",
        "semantics": "lax", "expected_result": outcome,
        "structure": {"domain": domain, "relations": {}},
        "team": {"variables": ["x", "y"], "rows": rows},
        "formula": _formula(),
        "source": {"kind": "synthetic", "generator": "generators.workloads.make_case",
                   "distribution": "Declared simple graphs and seeded connected bipartite/odd-cycle pairs; no backend filtering"},
        "metadata": {
            "family": FAMILY, "seed": seed, "expected_result": outcome,
            "parameters": {"vertices": vertices, "edges": len(edges), "graph_name": name},
            "source_problem": {"type": "bipartiteness", "vertices": vertices,
                               "edges": [list(edge) for edge in edges]},
            "literature": "Generalization of the directed-cycle parity example in Gradel and Otto, Guarded Teams: The Horizontally Guarded Case, CSL 2020, Proposition 25",
            "literature_url": "https://doi.org/10.4230/LIPIcs.CSL.2020.22",
            "domain_policy": "Retain every declared vertex, including isolates",
            "maximum_context_width": 2,
            "empty_team_note": "Custom edgeless graphs yield an empty team and satisfy the formula vacuously; the default suite uses nonempty teams",
            "semantics_note": "Both edge orientations are required; lax and strict decisions coincide by downward closure",
        },
    }
