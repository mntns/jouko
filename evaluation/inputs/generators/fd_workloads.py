"""Fixed dependence formulas used by the sized workload generators."""
from .cover_sampling import combine

VARIABLES4 = ['a', 'b', 'c', 'd']
VARIABLES6 = ['a', 'b', 'c', 'd', 'e', 'f']
DEPENDENCIES = ((0, 3), (1, 3), (2, 3), (4, 5))


def _split_formula():
    return dict(op='or', args=[dict(op='dep', lhs=['a'], rhs=['b']),
        dict(op='or', args=[dict(op='dep', lhs=['c'], rhs=['d']), dict(op='dep', lhs=['c'], rhs=['d'])])])


def _cover_formula(k):
    return combine('or', [combine('and', [dict(op='dep', lhs=[VARIABLES6[a]], rhs=[VARIABLES6[b]])
                                        for a, b in DEPENDENCIES]) for _ in range(k)])
