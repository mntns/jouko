"""Quantified graph-colouring formula and small-source label search."""


def _formula():
    operands = [dict(op='dep', lhs=['u'], rhs=['c']), dict(op='dep', lhs=['v'], rhs=['d']),
                dict(op='incl', lhs=['u', 'c'], rhs=['v', 'd']),
                dict(op='rel', name='C', args=['c']), dict(op='rel', name='C', args=['d']),
                dict(op='neq', left='c', right='d')]
    body = operands[0]
    for operand in operands[1:]:
        body = dict(op='and', args=[body, operand])
    return dict(op='exists', var='c', body=dict(op='exists', var='d', body=body))


def _coloring_backtrack(n, k, edges):
    adjacency = [set() for _ in range(n)]
    for a, b in edges:
        adjacency[a].add(b)
        adjacency[b].add(a)
    order = sorted(range(n), key=lambda v: (-len(adjacency[v]), v))
    assignment = [-1] * n

    def visit(index):
        if index == n:
            return assignment[:]
        vertex = order[index]
        forbidden = {assignment[other] for other in adjacency[vertex]}
        for color in range(k):
            if color not in forbidden:
                assignment[vertex] = color
                answer = visit(index + 1)
                if answer is not None:
                    return answer
        assignment[vertex] = -1
        return None

    return visit(0)
