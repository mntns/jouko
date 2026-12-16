"""Generate mixed-cover formulas and teams with a versioned random sampler."""
import hashlib
from .cover_sampling import VERSION, PREFIXES, sample_cover, features, sample_indices, tuple_at, rng
from evaluation.inputs.sexpr_export import formula_text


def build_cases(domain=4, width=3, team_size=16, branches=(2, 3), atoms=(2, 4),
                variants=('none', 'exists', 'forall_exists'), formulas=2,
                data_seeds=1, seed=2027):
    if (type(domain) is not int or domain < 2 or type(width) is not int or width not in (2, 3) or
            type(team_size) is not int or not 1 <= team_size <= domain ** width):
        raise ValueError('Invalid domain, width or team size')
    if any(type(n) is not int or n < 1 for n in (formulas, data_seeds)):
        raise ValueError('Formula and data counts must be positive integers')
    if not branches or not atoms or not variants or any(type(n) is not int or not 2 <= n <= 8 for n in (*branches, *atoms)):
        raise ValueError('Branch and atom counts must be in 2..8')
    if any(v not in PREFIXES for v in variants):
        raise ValueError('Unknown quantifier variant')
    values = [f'd{i}' for i in range(domain)]
    result = []
    for variant in dict.fromkeys(variants):
        for k in sorted(set(branches)):
            for m in sorted(set(atoms)):
                for number in range(formulas):
                    draw = f'cover_{variant}_k{k}_a{m}_f{number:05d}'
                    # Fixed RNG namespace preserves the published seeded sequence.
                    formula, attempts = sample_cover(rng(seed, f'main_{draw}', 'formula'), variant, width, k, m)
                    fingerprint = hashlib.sha256((formula_text(formula) + '\n').encode()).hexdigest()
                    stats = features(formula, width)
                    for data_seed in range(data_seeds):
                        random = rng(seed, 'main', number, data_seed, domain, width, 'cover_data')
                        rows = [tuple_at(i, values, width) for i in sample_indices(random, domain ** width, team_size)]
                        identity = f'{draw}_s{data_seed}'
                        params = dict(stats, sampler_version=VERSION, branches=k, atoms_per_branch=m, variant=variant,
                                      formula_id=draw, formula_sha256=fingerprint, formula_draw=number,
                                      data_seed=data_seed, branch_attempts=attempts,
                                      data_group=f'draw{number}_data{data_seed}')
                        metadata = dict(family='mixed_cover', parameters=params, seed=seed,
                            expected_result='unknown', formula_group=fingerprint,
                             sampling_note='Configurations share root teams. Formulas are sampled for syntactic connectivity without checking their truth values.',
                             source_problem=dict(type='random_generation', generator='mixed_cover', sampler_version=VERSION, seed=seed,
                                                formula_draw=number, data_seed=data_seed))
                        result.append(dict(schema_version='team-mc/1', id=identity, semantics='lax',
                            expected_result='unknown', formula=formula,
                            structure=dict(domain=values, relations={}),
                            team=dict(variables=[f'x{i}' for i in range(width)], rows=rows), metadata=metadata))
    return result
