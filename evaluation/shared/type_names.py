"""Problem types and explicit configuration/size labels."""
import re

TYPE_NAMES = {
    'cnf_2sat': '2-SAT',
    'cnf_3sat': '3-SAT',
    'fd_split': 'Dependence splitting',
    'fd_cover': 'Dependence cover',
    'inclusion_split': 'Inclusion splitting',
    'directed_cycle': 'Directed cycle',
    'monotone_circuit': 'Monotone circuit',
    'exclusion_bipartiteness': 'Exclusion bipartiteness',
    'graph_coloring': 'Graph colouring',
    'uniprot_fd_cover': 'UniProt dependence cover',
    'mixed_cover': 'Mixed cover',
}
NAMING_FIELDS = ('type_id', 'type_name', 'type_label', 'parameter_name',
                  'parameter_value', 'source_family', 'configuration_id', 'size')


def canonical_type(name):
    return name


def parameter_name(type_id):
    if type_id == 'mixed_cover':
        return 'configuration'
    if type_id == 'graph_coloring':
        return 'colours'
    return 'k' if type_id in ('fd_cover', 'uniprot_fd_cover') else None


def display_label(type_id, value=None):
    type_id = canonical_type(type_id)
    name = TYPE_NAMES.get(type_id, type_id.replace('_', ' '))
    if value is not None and '/n=' in str(value):
        return f'{name} ({value})'
    parameter = parameter_name(type_id)
    if type_id == 'mixed_cover' and value is not None and str(value) != 'all':
        match = re.fullmatch(r'k(\d+)_a(\d+)_(none|exists|forall_exists)', str(value))
        if match:
            k, atoms, variant = match.groups()
            prefix = {'none': 'unquantified', 'exists': '∃', 'forall_exists': '∀∃'}[variant]
            return f'{name} (k={k}, atoms={atoms}, {prefix})'
    if parameter and value is not None and str(value) != 'all':
        return f'{name} ({parameter}={value})'
    return name


def type_info(case):
    if all(key in case for key in NAMING_FIELDS):
        return {key: case[key] for key in NAMING_FIELDS}
    source = case.get('source_family', case['family'])
    type_id = canonical_type(source)
    parameters = case.get('parameters', {})
    parameter = parameter_name(type_id)
    if case.get('configuration_id'):
        parameter = 'configuration / size'
        value = f"{case['configuration_id']}/n={case['size']}"
    elif case.get('parameter_value') is not None:
        value = case['parameter_value']
    elif type_id == 'mixed_cover':
        value = f"k{parameters['branches']}_a{parameters['atoms_per_branch']}_{parameters['variant']}"
    elif parameter == 'colours':
        value = parameters.get('colors', parameters.get('colours'))
    elif parameter == 'k':
        value = parameters.get('cover_count', parameters.get('k'))
    else:
        value = None
    if str(value) == 'all':
        value = None
    return dict(type_id=type_id, type_name=TYPE_NAMES.get(type_id, type_id.replace('_', ' ')),
                type_label=display_label(type_id, value), parameter_name=parameter,
                parameter_value=value, source_family=source,
                configuration_id=case.get('configuration_id'), size=case.get('size'))


def configuration_key(case):
    info = case if 'type_id' in case and 'parameter_value' in case else type_info(case)
    value = info['parameter_value']
    return info['type_id'], str(value) if value is not None else 'all'
