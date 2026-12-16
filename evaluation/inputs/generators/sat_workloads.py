"""Fixed CNF workload formula and bounded source labelling."""
from itertools import product

VARIABLES = ['clause', 'position', 'variable', 'sign']


def _formula(k):
    tail = dict(op='dep', lhs=['variable'], rhs=['sign'])
    for _ in range(k - 1):
        tail = dict(op='or', args=[dict(op='dep', lhs=['clause'], rhs=['position']), tail])
    return tail


def _reference(clauses, variable_count):
    for assignment in product((0, 1), repeat=variable_count):
        if all(any(assignment[abs(lit) - 1] == int(lit > 0) for lit in clause) for clause in clauses):
            return 'sat'
    return 'unsat'
