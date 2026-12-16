"""Fixed-formula monotone-circuit model-checking instances (stdlib only).

The formula is ``(x subseteq z and y subseteq z) or Allowed(z)`` under lax
semantics. A fresh output-marker row cannot enter the Allowed branch. It has
support in the greatest inclusion-satisfying subteam exactly when the circuit
output is true. This is a derived three-variable version of the inclusion
workload discussed in Hannula--Hella, Complexity Thresholds in Inclusion Logic.

``make_case`` accepts an acyclic circuit in any gate order. Gates are dictionaries
with ``id``, lowercase ``op`` (true/false/and/or), and ``inputs``. Input lists may
be omitted for constants. AND and OR have exactly two inputs; repeated inputs
are allowed. All IDs, including false or unused gates, remain in the domain.

Positive/negative labels come from direct circuit evaluation, never backend
results.
"""

from __future__ import annotations

from collections import Counter
import hashlib
import heapq
import json
import random
from typing import Any


FAMILY = "monotone_circuit"


def _formula() -> dict[str, Any]:
    return {"op": "or", "args": [
        {"op": "and", "args": [
            {"op": "incl", "lhs": ["x"], "rhs": ["z"]},
            {"op": "incl", "lhs": ["y"], "rhs": ["z"]},
        ]},
        {"op": "rel", "name": "Allowed", "args": ["z"], "negated": False},
    ]}


def _need(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _normalize(gates, output):
    """Validate the source and return sorted gates and a topological order."""
    _need(isinstance(gates, (list, tuple)) and bool(gates), "A circuit needs at least one gate")
    by_id = {}
    for gate in gates:
        _need(isinstance(gate, dict), "Each gate must be a dictionary")
        _need(set(gate).issubset({"id", "op", "inputs"}), "Unknown gate field")
        identifier, operation = gate.get("id"), gate.get("op")
        _need(isinstance(identifier, str) and bool(identifier), "Gate IDs must be nonempty strings")
        _need(identifier not in by_id, "Repeated gate ID")
        _need(operation in ("true", "false", "and", "or"), "Unknown gate operation")
        inputs = gate.get("inputs", [])
        _need(isinstance(inputs, (list, tuple)), "Gate inputs must be a sequence")
        _need(all(isinstance(item, str) and bool(item) for item in inputs), "Invalid input ID")
        _need(len(inputs) == (2 if operation in ("and", "or") else 0), "Incorrect gate arity")
        by_id[identifier] = {"id": identifier, "op": operation, "inputs": list(inputs)}
    _need(isinstance(output, str) and output in by_id, "Unknown circuit output")
    _need(all(child in by_id for gate in by_id.values() for child in gate["inputs"]),
          "Unknown gate input")
    dependents = {identifier: set() for identifier in by_id}
    remaining = {}
    for identifier, gate in by_id.items():
        # Repeated inputs count as one dependency, but are kept in the source.
        remaining[identifier] = len(set(gate["inputs"]))
        for child in gate["inputs"]:
            dependents[child].add(identifier)
    ready = [identifier for identifier in by_id if remaining[identifier] == 0]
    heapq.heapify(ready)
    order = []
    while ready:
        identifier = heapq.heappop(ready)
        order.append(identifier)
        for parent in sorted(dependents[identifier]):
            remaining[parent] -= 1
            if remaining[parent] == 0:
                heapq.heappush(ready, parent)
    _need(len(order) == len(by_id), "Circuit must be acyclic")
    return [by_id[identifier] for identifier in sorted(by_id)], order


def evaluate_circuit(gates, output) -> dict[str, bool]:
    """Evaluate every gate directly in topological order, without team logic."""
    normalized, order = _normalize(gates, output)
    by_id = {gate["id"]: gate for gate in normalized}
    values = {}
    for identifier in order:
        gate = by_id[identifier]
        operation = gate["op"]
        if operation in ("true", "false"):
            values[identifier] = operation == "true"
        elif operation == "and":
            values[identifier] = all(values[child] for child in gate["inputs"])
        else:
            values[identifier] = any(values[child] for child in gate["inputs"])
    return values


def _rows(gates, output, marker):
    rows = {(output, output, marker)}
    for gate in gates:
        identifier, operation = gate["id"], gate["op"]
        if operation == "true":
            rows.add((identifier, identifier, identifier))
        elif operation == "and":
            rows.add((*gate["inputs"], identifier))
        elif operation == "or":
            for child in gate["inputs"]:
                rows.add((child, child, identifier))
    return [list(row) for row in sorted(rows)]


def _properties(gates, output):
    normalized, order = _normalize(gates, output)
    by_id = {gate["id"]: gate for gate in normalized}
    depths, fanouts = {}, Counter()
    for identifier in order:
        inputs = by_id[identifier]["inputs"]
        depths[identifier] = 1 + max((depths[child] for child in inputs), default=-1)
        fanouts.update(set(inputs))
    counts = Counter(gate["op"] for gate in normalized)
    return {
        "gate_count": len(gates), "input_count": counts["true"] + counts["false"],
        "true_inputs": counts["true"], "and_gates": counts["and"], "or_gates": counts["or"],
        "output_depth": depths[output], "maximum_depth": max(depths.values()),
        "maximum_level_width": max(Counter(depths.values()).values()),
        "maximum_distinct_consumer_fanout": max(fanouts.values(), default=0),
    }


def make_case(gates, output: str, *, case_id: str | None = None,
              seed: int = 0, marker: str = "output_marker",
              topology: str = "custom", distribution: str | None = None) -> dict[str, Any]:
    """Build one circuit instance; see the module docstring for gate format.

    ``marker`` must be a fresh nonempty string. Omitted ``case_id`` is derived
    from source content. Inputs are copied, so later caller edits are harmless.
    """
    normalized, _ = _normalize(gates, output)
    identifiers = [gate["id"] for gate in normalized]
    _need(isinstance(marker, str) and bool(marker) and marker not in identifiers,
          "The output marker must be fresh")
    _need(type(seed) is int, "Seed must be an integer")
    values = evaluate_circuit(normalized, output)
    result = "sat" if values[output] else "unsat"
    problem = {"type": "monotone_circuit", "gates": normalized,
               "output": output, "marker": marker}
    if case_id is None:
        fingerprint = hashlib.sha256(json.dumps(problem, sort_keys=True).encode()).hexdigest()[:16]
        case_id = f"{FAMILY}__{fingerprint}"
    _need(isinstance(case_id, str) and bool(case_id), "Invalid case ID")
    rows = _rows(normalized, output, marker)
    domain = identifiers + [marker]
    parameters = _properties(normalized, output)
    parameters.update({"domain_size": len(domain), "team_width": 3, "row_count": len(rows)})
    distribution = distribution or "User-specified circuit; no outcome conditioning or solver filtering"
    return {
        "schema_version": "team-mc/1", "id": case_id, "semantics": "lax",
        "expected_result": result,
        "structure": {"domain": domain, "relations": {
            "Allowed": {"arity": 1, "tuples": [[identifier] for identifier in identifiers]},
        }},
        "team": {"variables": ["x", "y", "z"], "rows": rows},
        "formula": _formula(),
        "source": {"kind": "synthetic", "generator": "generators.workloads.make_case",
                   "distribution": distribution, "selection_seed": seed},
        "metadata": {
            "family": FAMILY, "seed": seed, "parameters": parameters,
            "topology": topology, "expected_result": result, "source_problem": problem,
            "domain_policy": "Retain all gate IDs, including false/unused gates, plus a fresh output marker.",
            "reduction_note": "Three-variable Allowed(z) adaptation of the quantifier-free inclusion circuit workload.",
            "selection_policy": distribution,
        },
    }


def _propagation_circuit(length, seed, value, shared=False):
    rng = random.Random(f"monotone-circuit/propagation/{seed}/{length}/{shared}")
    gates = [{"id": "b", "op": "true" if value else "false"},
             {"id": "t", "op": "true"}, {"id": "f", "op": "false"}]
    previous = ["b"]
    for index in range(length):
        operation = rng.choice(("and", "or"))
        # Every generated signal equals b. Sharing may introduce a diamond.
        second = rng.choice(previous) if shared and index % 2 else ("t" if operation == "and" else "f")
        identifier = f"g{index:02d}"
        gates.append({"id": identifier, "op": operation, "inputs": [previous[-1], second]})
        previous.append(identifier)
    return gates, previous[-1]


def _random_circuit(gate_count, seed):
    rng = random.Random(f"monotone-circuit/random/{gate_count}/{seed}")
    input_count = 3 + seed % 2
    truth_probability = (0.25, 0.5, 0.75)[seed % 3]
    gates = [{"id": f"g{index:02d}", "op": "true" if rng.random() < truth_probability else "false"}
             for index in range(input_count)]
    for index in range(input_count, gate_count):
        previous = [gate["id"] for gate in gates]
        gates.append({"id": f"g{index:02d}", "op": rng.choice(("and", "or")),
                      "inputs": [rng.choice(previous), rng.choice(previous)]})
    return gates, gates[-1]["id"]
