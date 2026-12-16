"""Fixed inclusion/dependence splitting formula for sized source teams."""


def _formula():
    return dict(op='or', args=[dict(op='and', args=[dict(op='incl', lhs=['x'], rhs=['y']),
                                                  dict(op='incl', lhs=['y'], rhs=['x'])]),
                               dict(op='dep', lhs=['x'], rhs=['y'])])
