"""Assign inputs to individual-input or shared-formula groups."""


def declare_grouping(case):
    meta = case['metadata']
    meta.setdefault('structural_group', meta.get('formula_group', case['id']))
    meta.setdefault('group_basis', 'formula_syntax' if meta.get('formula_group') else 'input')
    return {key: meta[key] for key in ('structural_group', 'group_basis')}
