"""Structural validation of portable team-mc/1 inputs; no semantic evaluation."""


class ValidationError(ValueError):
    """The input is not a well-formed team-mc/1 instance."""


def _require(condition, message):
    if not condition:
        raise ValidationError(message)


def _names(value, where, *, nonempty=False):
    _require(isinstance(value, list), f"{where} must be a list")
    _require(all(isinstance(x, str) and x for x in value),
             f"{where} must contain nonempty variable names")
    if nonempty:
        _require(bool(value), f"{where} must not be empty")
    return value


def validate_instance(instance):
    """Validate schema and return free variables, without checking truth labels."""
    _require(isinstance(instance, dict), "instance must be an object")
    _require(instance.get("schema_version") == "team-mc/1", "schema_version must be team-mc/1")
    _require(isinstance(instance.get("id"), str) and bool(instance["id"]), "id must be a nonempty string")
    _require(instance.get("semantics") == "lax", "only lax semantics is supported")
    structure = instance.get("structure")
    _require(isinstance(structure, dict), "structure must be an object")
    domain = structure.get("domain")
    _require(isinstance(domain, list) and bool(domain), "domain must be a nonempty list")
    _require(all(isinstance(x, str) for x in domain), "domain constants must be strings")
    _require(len(set(domain)) == len(domain), "duplicate domain constants")
    universe = set(domain)
    relations = structure.get("relations")
    _require(isinstance(relations, dict), "relations must be an object")
    for name, relation in relations.items():
        _require(isinstance(name, str) and bool(name), "relation names must be nonempty strings")
        _require(isinstance(relation, dict), f"relation {name} must be an object")
        arity = relation.get("arity")
        _require(type(arity) is int and arity >= 0, f"invalid arity for relation {name}")
        tuples = relation.get("tuples")
        _require(isinstance(tuples, list), f"relation {name} tuples must be a list")
        seen = set()
        for row in tuples:
            _require(isinstance(row, list) and len(row) == arity, f"relation {name} tuple has wrong arity")
            _require(all(isinstance(x, str) and x in universe for x in row),
                     f"relation {name} tuple contains a constant outside the domain")
            _require(tuple(row) not in seen, f"duplicate tuple in relation {name}")
            seen.add(tuple(row))
    team = instance.get("team")
    _require(isinstance(team, dict), "team must be an object")
    variables = _names(team.get("variables"), "team.variables")
    _require(len(set(variables)) == len(variables), "duplicate team variables")
    rows = team.get("rows")
    _require(isinstance(rows, list), "team.rows must be a list")
    seen = set()
    for row in rows:
        _require(isinstance(row, list) and len(row) == len(variables), "team row has wrong arity")
        _require(all(isinstance(x, str) and x in universe for x in row),
                 "team row contains a constant outside the domain")
        _require(tuple(row) not in seen, "duplicate team row; teams have set semantics")
        seen.add(tuple(row))
    bound = set()

    def visit(node):
        _require(isinstance(node, dict), "each formula node must be an object")
        op = node.get("op")
        if op in ("dep", "incl", "excl"):
            lhs = _names(node.get("lhs"), f"{op}.lhs")
            rhs = _names(node.get("rhs"), f"{op}.rhs", nonempty=True)
            if op in ("incl", "excl"):
                _require(len(lhs) == len(rhs), "inclusion tuples must have equal positive arity")
            return set(lhs) | set(rhs)
        if op in ("eq", "neq"):
            values = [node.get("left"), node.get("right")]
            _names(values, op)
            return set(values)
        if op == "rel":
            name = node.get("name")
            _require(isinstance(name, str) and name in relations, "unknown relation name")
            args = _names(node.get("args"), "rel.args")
            _require(len(args) == relations[name]["arity"], f"wrong arity for relation {name}")
            _require(type(node.get("negated", False)) is bool, "rel.negated must be Boolean")
            return set(args)
        if op in ("and", "or"):
            args = node.get("args")
            _require(isinstance(args, list) and len(args) >= 2, f"{op} needs at least two operands")
            free = set()
            for arg in args:
                free |= visit(arg)
            return free
        if op in ("exists", "forall"):
            var = node.get("var")
            _require(isinstance(var, str) and bool(var), "quantifier variable must be a nonempty string")
            _require(var not in bound and var not in variables,
                     "bound variables must be globally fresh and absent from the root team")
            bound.add(var)
            return visit(node.get("body")) - {var}
        raise ValidationError(f"unsupported formula operator: {op!r}")

    free = visit(instance.get("formula"))
    _require(set(variables) == free, "root team variables must be exactly the formula's free variables")
    _require(not (bound & free), "bound variable also occurs free in another scope")
    return free
