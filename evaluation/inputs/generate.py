#!/usr/bin/env python3
"""Generate benchmark inputs at declared sizes or sizes selected by a pilot."""
import argparse
import hashlib
import json
import math
from pathlib import Path

from .generators.workloads import (VERSION, MAIN_SEED_START, PILOT_SEEDS, default_design,
                                  validate_design, validate_source_bounds, make_case, fingerprint)
from .pilot_schedule import VERSION as PILOT_VERSION, SCHEMA_VERSION as PILOT_SCHEMA_VERSION
from .generators.grouping import declare_grouping
from evaluation.shared.common import digest, json_bytes
from .formula import normalized_formula
from .semantics import validate_instance
from .sexpr_export import formula_text, instance_text, intern_values

from evaluation import ROOT, source_files


def load_design(path=None):
    design = json.loads(Path(path).read_text()) if path else default_design()
    return validate_design(design)


def logical_payload(case):
    return dict(
        formula=normalized_formula(case['formula']),
        domain=sorted(case['structure']['domain']),
        relations=case['structure']['relations'],
        variables=case['team']['variables'],
        rows=sorted(case['team']['rows']),
    )


def deduplicate_cases(cases):
    """Validate inputs and merge origins when their logical content matches."""
    unique, ids = {}, set()
    for case in cases:
        if case['id'] in ids:
            raise ValueError(f'Duplicate case ID: {case["id"]}')
        ids.add(case['id'])
        case['formula'] = normalized_formula(case['formula'])
        validate_instance(case)
        metadata = case['metadata']
        origin = dict(
            id=case['id'],
            configuration_id=metadata['configuration_id'],
            size=metadata['size'],
            seed=metadata['seed'],
        )
        logical = fingerprint(logical_payload(case))
        if logical in unique:
            unique[logical]['metadata']['origins'].append(origin)
        else:
            metadata['origins'] = [origin]
            unique[logical] = case
    if not unique:
        raise ValueError('No inputs to export')
    return sorted(unique.values(), key=lambda case: case['id']), len(ids)


def prepare_case_files(case):
    """Build an input's file contents and manifest entry before writing them."""
    metadata = case['metadata']
    grouping = declare_grouping(case)
    encoded, _ = intern_values(case)
    identity = case['id']
    formula_path = f'cases/{identity}.formula'
    instance_path = f'cases/{identity}.instance'
    payloads = {
        formula_path: (formula_text(encoded['formula']) + '\n').encode('ascii'),
        instance_path: instance_text(encoded).encode('ascii'),
    }
    entry = dict(
        id=identity,
        family=metadata['family'],
        parameters=compact_parameters(metadata['family'], metadata['parameters']),
        seed=metadata['seed'],
        expected_result=case['expected_result'],
        configuration_id=metadata['configuration_id'],
        size=metadata['size'],
        files={name: dict(path=path, sha256=hashlib.sha256(payloads[path]).hexdigest())
               for name, path in [('formula', formula_path), ('instance', instance_path)]},
    )
    origins = metadata['origins'][1:]
    if origins:
        entry['additional_origins'] = origins
    provenance = {key: metadata[key] for key in
                  ('replicate_note', 'selection_policy', 'sampling_note',
                   'generation_attempts', 'generation', 'semantics_note', 'topology')
                  if key in metadata}
    if provenance:
        entry['provenance'] = provenance
    if grouping != dict(structural_group=identity, group_basis='input'):
        entry.update(grouping)
    return payloads, entry


def compact_parameters(family, parameters):
    """Omit sizes/counts available from the input or the entry's size and seed."""
    redundant = {'size', 'seed', 'domain_size', 'team_width', 'schema_width'}
    redundant.update({
        'cnf_2sat': ('variables', 'clauses'),
        'cnf_3sat': ('variables', 'clauses'),
        'directed_cycle': ('vertices', 'edges'),
        'exclusion_bipartiteness': ('vertices', 'edges'),
        'graph_coloring': ('vertices', 'edges'),
        'monotone_circuit': ('gate_count', 'row_count'),
    }.get(family, ()))
    return {key: value for key, value in parameters.items() if key not in redundant}


def generation_record(provenance):
    """Save generation provenance, not derived dataset statistics."""
    return dict(
        generator=VERSION,
        **(provenance or {}),
        code_sha256={str(path.relative_to(ROOT)): digest(path) for path in source_files()},
    )


def export_cases(cases, out, provenance=None):
    """Write each distinct input once and record all its configurations and seeds."""
    out = Path(out)
    if out.exists():
        raise FileExistsError(f'Choose a fresh suite directory: {out}')
    unique_cases, _ = deduplicate_cases(cases)
    (out / 'cases').mkdir(parents=True)
    manifest = []
    for case in unique_cases:
        payloads, entry = prepare_case_files(case)
        for relative, data in payloads.items():
            (out / relative).write_bytes(data)
        manifest.append(entry)
    (out / 'manifest.json').write_bytes(json_bytes(dict(
        semantics='lax', generation=generation_record(provenance), inputs=manifest)))
    return manifest


def geometric_sizes(minimum, maximum, count=5):
    """Include both endpoints and round intermediate geometric steps to integers."""
    if type(count) is not int or count < 2:
        raise ValueError('Size count must be at least two')
    sizes = {minimum, maximum}
    for index in range(1, count - 1):
        fraction = index / (count - 1)
        value = math.exp(math.log(minimum) * (1 - fraction) + math.log(maximum) * fraction)
        sizes.add(min(maximum, max(minimum, round(value))))
    return sorted(sizes)


def selected_sizes(design, pilot=None, explicit_sizes=None, count=5):
    """Use explicit sizes or geometric steps up to each search-passing maximum."""
    if pilot is None:
        if not explicit_sizes:
            raise ValueError('Without --pilot, supply explicit input sizes with --sizes')
        if any(type(size) is not int for size in explicit_sizes):
            raise ValueError('Explicit sizes must be integers')
        sizes = sorted(set(explicit_sizes))
        for config in design['configurations']:
            if sizes[0] < config['min_size'] or sizes[-1] > config['max_size']:
                raise ValueError(f'{config["id"]}: explicit sizes must be within min_size and max_size')
        return {config['id']: sizes for config in design['configurations']}
    if explicit_sizes is not None:
        raise ValueError('Use either --sizes or --pilot, not both')
    if (type(pilot.get('schema_version')) is not int or pilot['schema_version'] != PILOT_SCHEMA_VERSION or
            pilot.get('experiment') != 'pilot' or pilot.get('version') not in (PILOT_VERSION, 'bounded-adaptive/1')):
        raise ValueError('Unsupported pilot manifest; use a consolidated bounded adaptive pilot')
    if pilot.get('design') != design or pilot.get('status') != 'complete':
        raise ValueError('Pilot must be complete and use the identical design')
    if pilot.get('limits') != dict(wall_seconds=60, memory_mib=4096):
        raise ValueError('Pilot must use the 60-second / 4096-MiB limits')
    decisions = {r['configuration_id']: r for r in pilot['configurations']}
    if len(decisions) != len(pilot['configurations']) or set(decisions) != {c['id'] for c in design['configurations']}:
        raise ValueError('Pilot configuration inventory does not match design')
    allowed_statuses = ('selected', 'unconfirmed') if pilot['version'] == 'bounded-adaptive/1' else ('selected',)
    blocked = [identity for identity, row in decisions.items()
               if row['status'] not in allowed_statuses or row.get('selected_size') is None]
    if blocked:
        raise ValueError(f'No usable search-passing pilot size for {blocked}; review configurations with no passing size or errors')
    result = {}
    for config in design['configurations']:
        row = decisions[config['id']]
        maximum = row['selected_size']
        if type(maximum) is not int or not config['min_size'] <= maximum <= config['max_size']:
            raise ValueError('Pilot selected a size outside the design')
        if not any(test['size'] == maximum and test['status'] == 'passed' for test in row['tested_sizes']):
            raise ValueError('Pilot maximum must have a passing search measurement')
        result[config['id']] = geometric_sizes(config['min_size'], maximum, count)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=ROOT / 'dataset', help='New dataset directory (default: evaluation/dataset; must not exist)')
    parser.add_argument('--design', type=Path, help='JSON design file (default: pilot design or built-in design)')
    parser.add_argument('--write-design', type=Path, help='Write the default design and exit')
    parser.add_argument('--pilot', type=Path, help='Completed pilot manifest; generate sizes up to each search-passing maximum')
    parser.add_argument('--sizes', type=int, nargs='+', help='Explicit sizes for every configuration when generating without a pilot')
    parser.add_argument('--size-count', type=int, default=5, help='Maximum geometric size points per pilot range (default: 5)')
    parser.add_argument('--samples', type=int, default=10, help='Number of new seeds per configuration and size (default: 10)')
    parser.add_argument('--source', type=Path, default=ROOT / 'source/uniprot.csv')
    args = parser.parse_args()
    if args.write_design:
        with args.write_design.open('x') as stream:
            json.dump(default_design(), stream, indent=2)
            stream.write('\n')
        return
    if args.samples < 1:
        parser.error('--samples must be positive')
    try:
        pilot = json.loads(args.pilot.read_text()) if args.pilot else None
        if args.design or pilot is None:
            design = load_design(args.design)
        else:
            design = validate_design(pilot['design'])
        validate_source_bounds(design, args.source)
        sizes = selected_sizes(design, pilot, args.sizes, args.size_count)
        source_hash = digest(args.source) if any(c['family'] == 'uniprot_fd_cover' for c in design['configurations']) else None
        if pilot and pilot.get('source_sha256') != source_hash:
            raise ValueError('Source data differs from the pilot')
        cases = (
            make_case(config, size, seed, args.source)
            for config in design['configurations']
            for size in sizes[config['id']]
            for seed in range(MAIN_SEED_START, MAIN_SEED_START + args.samples)
        )
        provenance = dict(
            design=design,
            pilot=str(args.pilot) if pilot else None,
            calibrated=pilot is not None,
            source_sha256=source_hash,
            selected_sizes=sizes,
            pilot_seeds=pilot['seeds'] if pilot else list(PILOT_SEEDS),
            pilot_version=pilot['version'] if pilot else None,
            pilot_sha256=digest(args.pilot) if pilot else None,
            main_seed_start=MAIN_SEED_START,
            samples=args.samples,
        )
        manifest = export_cases(cases, args.out, provenance)
    except (ValueError, OSError, KeyError) as error:
        parser.error(str(error))
    print(f'Generated {len(manifest)} inputs in {args.out}; calibrated={pilot is not None}')


if __name__ == '__main__':
    main()
