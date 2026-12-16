"""Canonical portable formula spelling (without semantic rewriting)."""
import copy


def normalized_formula(node):
    result = copy.deepcopy(node)
    if result['op'] == 'rel' and result.get('negated', False) is False:
        result.pop('negated', None)
    if result['op'] in ('and', 'or'):
        result['args'] = [normalized_formula(child) for child in result['args']]
    if 'body' in result:
        result['body'] = normalized_formula(result['body'])
    return result
