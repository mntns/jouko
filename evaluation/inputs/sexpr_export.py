"""Export generated inputs as S-expressions with binary Boolean operators."""
from __future__ import annotations
import copy
import re

SAFE = re.compile(r"[A-Za-z][A-Za-z0-9_]*\Z")


def symbol(value):
    if not isinstance(value, str) or not SAFE.fullmatch(value):
        raise ValueError(f"Unsafe generated symbol: {value!r}")
    return value


def var_tuple(names):
    if not names:
        raise ValueError("The supplied grammar does not allow an empty variable tuple")
    names = [symbol(v) for v in names]
    return names[0] if len(names) == 1 else "(" + " ".join(names) + ")"


def formula_text(formula):
    op = formula["op"]
    if op in ("dep", "incl", "excl", "anon"):
        if op == "dep" and not formula["lhs"] and len(formula["rhs"]) == 1:
            return "(const " + symbol(formula["rhs"][0]) + ")"
        return f"({op} {var_tuple(formula['lhs'])} {var_tuple(formula['rhs'])})"
    if op in ("and", "or"):
        if len(formula["args"]) != 2:
            raise ValueError("Generator must use binary and/or AST nodes")
        return f"({op} {formula_text(formula['args'][0])} {formula_text(formula['args'][1])})"
    if op in ("exists", "forall"):
        return f"({op} {symbol(formula['var'])} {formula_text(formula['body'])})"
    if op in ("eq", "neq"):
        atom = f"(= {symbol(formula['left'])} {symbol(formula['right'])})"
        return atom if op == "eq" else f"(not {atom})"
    if op == "rel":
        atom = "(" + " ".join([symbol(formula["name"])] + [symbol(v) for v in formula["args"]]) + ")"
        return f"(not {atom})" if formula.get("negated", False) else atom
    raise ValueError(f"Unsupported generated operator: {op}")


def intern_values(instance):
    """Assign one symbol per distinct value across all columns and predicates."""
    result = copy.deepcopy(instance)
    values = sorted(instance["structure"]["domain"])
    mapping = {value: f"d{index:06d}" for index, value in enumerate(values, 1)}
    result["structure"]["domain"] = [mapping[value] for value in values]
    for relation in result["structure"]["relations"].values():
        relation["tuples"] = [[mapping[value] for value in row] for row in relation["tuples"]]
    result["team"]["rows"] = [[mapping[value] for value in row] for row in result["team"]["rows"]]
    return result, {encoded: original for original, encoded in mapping.items()}


def instance_text(instance):
    structure, team = instance["structure"], instance["team"]
    lines = ["(instance", "  (structure", "    (domain " + " ".join(map(symbol, structure["domain"])) + ")"]
    for name, relation in sorted(structure["relations"].items()):
        tuples = " ".join("(" + " ".join(map(symbol, row)) + ")" for row in relation["tuples"])
        lines.append(f"    (pred {symbol(name)} {tuples})")
    lines.extend(["  )", "  (team", "    (vars " + " ".join(map(symbol, team["variables"])) + ")"])
    lines.extend("    (assignment " + " ".join(map(symbol, row)) + ")" for row in team["rows"])
    lines.extend(["  )", ")"])
    return "\n".join(lines) + "\n"
