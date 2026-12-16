"""Independent parser for the benchmark's S-expression interchange syntax.

This module performs no IO.  Cross-file checks (free variables, relation
arities, and domain membership) belong to the independent semantic validator.
"""

import json
from dataclasses import dataclass


class GrammarError(ValueError):
    """The input does not follow the supported S-expression grammar."""


@dataclass(frozen=True)
class _Atom:
    value: str
    offset: int
    quoted: bool = False


def _tokens(text):
    if not isinstance(text, str):
        raise GrammarError("input must be a string")
    decoder = json.JSONDecoder()
    position = 0
    while position < len(text):
        char = text[position]
        if char.isspace():
            position += 1
            continue
        if char in "()":
            yield char, position
            position += 1
            continue
        if char == '"':
            try:
                value, end = decoder.raw_decode(text, position)
            except json.JSONDecodeError as error:
                raise GrammarError(f"invalid quoted string at offset {position}") from error
            if end < len(text) and not (text[end].isspace() or text[end] in "()"):
                raise GrammarError(f"missing separator at offset {end}")
            yield _Atom(value, position, True), position
            position = end
            continue
        end = position
        while end < len(text) and not text[end].isspace() and text[end] not in '()"':
            end += 1
        if end < len(text) and text[end] == '"':
            raise GrammarError(f"missing separator at offset {end}")
        yield _Atom(text[position:end], position), position
        position = end


def _expressions(text):
    """Read all top-level expressions and reject unbalanced parentheses."""
    top = []
    stack = [top]
    for token, offset in _tokens(text):
        if token == "(":
            node = []
            stack[-1].append(node)
            stack.append(node)
        elif token == ")":
            if len(stack) == 1:
                raise GrammarError(f"unexpected ')' at offset {offset}")
            stack.pop()
        else:
            stack[-1].append(token)
    if len(stack) != 1:
        raise GrammarError("unclosed '('")
    return top


def _symbol(value, where):
    if not isinstance(value, _Atom) or value.quoted or not value.value:
        raise GrammarError(f"{where} must be an unquoted nonempty symbol")
    return value.value


def _constant(value, where):
    if not isinstance(value, _Atom):
        raise GrammarError(f"{where} must be a constant")
    return value.value


def _form(value, where):
    if not isinstance(value, list) or not value:
        raise GrammarError(f"{where} must be a nonempty parenthesized form")
    return _symbol(value[0], f"{where} head"), value[1:]


def _count(values, expected, where):
    if len(values) != expected:
        raise GrammarError(f"{where} requires exactly {expected} operand(s)")


def _tuple(value, where, *, nonempty=False):
    if not isinstance(value, list) or (nonempty and not value):
        qualifier = "nonempty " if nonempty else ""
        raise GrammarError(f"{where} must be a {qualifier}parenthesized tuple")
    return [_symbol(item, where) for item in value]


def _vartuple(value, where):
    if isinstance(value, _Atom):
        return [_symbol(value, where)]
    return _tuple(value, where, nonempty=True)


_OPERATORS = {"and", "or", "exists", "forall", "not", "=", "dep",
              "incl", "const", "excl", "anon"}


def _formula(value):
    if isinstance(value, _Atom):
        name = _symbol(value, "nullary relation")
        if name in _OPERATORS:
            raise GrammarError(f"reserved operator {name!r} requires a form")
        return {"op": "rel", "name": name, "args": [], "negated": False}

    head, operands = _form(value, "formula")
    if head in ("and", "or"):
        _count(operands, 2, head)
        return {"op": head, "args": [_formula(item) for item in operands]}
    if head in ("exists", "forall"):
        _count(operands, 2, head)
        return {"op": head, "var": _symbol(operands[0], "quantifier variable"),
                "body": _formula(operands[1])}
    if head == "=":
        _count(operands, 2, "equality")
        return {"op": "eq", "left": _constant(operands[0], "equality term"),
                "right": _constant(operands[1], "equality term")}
    if head == "not":
        _count(operands, 1, "not")
        atom = _formula(operands[0])
        if atom["op"] == "eq":
            return dict(atom, op="neq")
        if atom["op"] == "rel" and not atom["negated"]:
            return dict(atom, negated=True)
        raise GrammarError("not applies only to an equality or relation atom")
    if head == "const":
        _count(operands, 1, "const")
        return {"op": "dep", "lhs": [],
                "rhs": [_symbol(operands[0], "const variable")]}
    if head in ("dep", "incl", "excl", "anon"):
        _count(operands, 2, head)
        lhs = _vartuple(operands[0], f"{head} left tuple")
        rhs = _vartuple(operands[1], f"{head} right tuple")
        if head in ("incl", "excl") and len(lhs) != len(rhs):
            raise GrammarError(f"{head} tuples must have equal positive arity")
        return {"op": head, "lhs": lhs, "rhs": rhs}
    return {"op": "rel", "name": head,
            "args": [_constant(item, "relation argument") for item in operands],
            "negated": False}


def parse_formula(text):
    """Parse one formula into the portable AST used by semantics.py.

    The input must contain exactly one formula.  Boolean operators are binary;
    negation applies only to first-order atoms.  Quoted terms are decoded as
    strings, while benchmark exports use only unquoted symbols. The parser also
    accepts exclusion and anonymity atoms. It checks syntax, not truth values.
    """
    expressions = _expressions(text)
    _count(expressions, 1, "formula document")
    return _formula(expressions[0])


def _instance_forms(value):
    head, contents = _form(value, "instance")
    if head != "instance":
        raise GrammarError("instance document must begin with (instance ...)")
    forms = [_form(item, "instance member") for item in contents]
    sectioned = any(name in ("structure", "team") for name, _ in forms)
    if not sectioned:
        return forms
    sections = {}
    for name, members in forms:
        if name not in ("structure", "team"):
            raise GrammarError("sectioned and flat instance forms cannot be mixed")
        if name in sections:
            raise GrammarError(f"duplicate {name} section")
        sections[name] = members
    if set(sections) != {"structure", "team"}:
        raise GrammarError("sectioned instance requires structure and team sections")
    flattened = []
    for name, allowed in (("structure", {"domain", "pred"}),
                          ("team", {"vars", "assignment", "tuple"})):
        for member in sections[name]:
            form_head, operands = _form(member, f"{name} member")
            if form_head not in allowed:
                raise GrammarError(f"{form_head!r} is not allowed in the {name} section")
            flattened.append((form_head, operands))
    return flattened


def parse_instance(text, formula=None):
    """Parse a sectioned or flat instance, preserving domain and row order.

    Returns domain, relations, variables, and rows in one object.  A predicate's
    arity is inferred from its tuples.  A zero-tuple predicate has no arity in
    this text grammar and requires a formula argument to infer it; (pred P ()) represents a true
    nullary predicate.  Empty teams are supported.  Domain membership and
    formula compatibility are checked separately by semantics.py.
    """
    relation_arities = {}
    def collect(node):
        if node['op'] == 'rel':
            name, arity = node['name'], len(node['args'])
            if name in relation_arities and relation_arities[name] != arity:
                raise GrammarError(f'inconsistent formula arity for predicate {name!r}')
            relation_arities[name] = arity
        if node['op'] in ('and', 'or'):
            for child in node['args']:
                collect(child)
        if 'body' in node:
            collect(node['body'])
    if formula is not None:
        collect(formula)
    expressions = _expressions(text)
    _count(expressions, 1, "instance document")
    forms = _instance_forms(expressions[0])
    domain = None
    variables = None
    relations = {}
    rows = []
    for head, operands in forms:
        if head == "domain":
            if domain is not None:
                raise GrammarError("duplicate domain declaration")
            if not operands:
                raise GrammarError("domain must be nonempty")
            domain = [_constant(item, "domain constant") for item in operands]
        elif head == "vars":
            if variables is not None:
                raise GrammarError("duplicate vars declaration")
            variables = [_symbol(item, "team variable") for item in operands]
        elif head in ("assignment", "tuple"):
            rows.append([_constant(item, "assignment constant") for item in operands])
        elif head == "pred":
            if not operands:
                raise GrammarError("pred requires a name")
            name = _symbol(operands[0], "predicate name")
            if name in relations:
                raise GrammarError(f"duplicate predicate declaration: {name}")
            if len(operands) == 1 and name not in relation_arities:
                raise GrammarError(f"cannot infer arity of empty predicate {name!r}")
            tuples = []
            for item in operands[1:]:
                if not isinstance(item, list):
                    raise GrammarError("predicate tuples must be parenthesized")
                tuples.append([_constant(term, "predicate tuple constant") for term in item])
            arity = len(tuples[0]) if tuples else relation_arities[name]
            if any(len(row) != arity for row in tuples):
                raise GrammarError(f"inconsistent tuple arities for predicate {name!r}")
            relations[name] = {"arity": arity, "tuples": tuples}
        else:
            raise GrammarError(f"unsupported instance member: {head!r}")
    if domain is None:
        raise GrammarError("missing domain declaration")
    if variables is None:
        raise GrammarError("missing vars declaration")
    if any(len(row) != len(variables) for row in rows):
        raise GrammarError("assignment arity does not match vars declaration")
    return {"domain": domain, "relations": relations,
            "variables": variables, "rows": rows}
