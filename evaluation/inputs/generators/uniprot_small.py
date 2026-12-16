"""Generate small UniProt dependence-cover inputs from unchanged source values.

Project taxonomic identifiers and protein-existence evidence categories.  Select
whole taxon fibers from the strata having at least two observed categories.
For a single dependence atom dep(taxon,evidence), k-fold lax disjunction holds
exactly when every taxon fiber contains at most k distinct evidence values.
Cell values are used exactly as stored. These small inputs test the encoding with
real data; their labels describe the selected rows, not biological relationships.
"""
from __future__ import annotations

import copy
import csv
import hashlib
import io
import random
from collections import defaultdict
from pathlib import Path


COLUMNS = ("taconomic_identifier", "protein_existence")  # Source header spelling.
VARIABLES = ("taxon", "evidence")
TAXON_COUNTS = (2, 4, 8)
SEEDS = (0, 1, 2, 3)


def _formula(k):
    if k < 1:
        raise ValueError("A cover requires at least one branch")
    if k == 1:
        return {"op": "dep", "lhs": ["taxon"], "rhs": ["evidence"]}
    left = k // 2
    return {"op": "or", "args": [_formula(left), _formula(k - left)]}


def _read(source):
    raw = Path(source).read_bytes()
    reader = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    header = next(reader)
    if any(header.count(column) != 1 for column in COLUMNS):
        raise ValueError("Expected each selected UniProt column exactly once")
    positions = [header.index(column) for column in COLUMNS]
    records, all_refs, fibers = {}, defaultdict(list), defaultdict(set)
    dropped = 0
    for ref, record in enumerate(reader, 1):
        if len(record) != len(header):
            raise ValueError(f"Source data record {ref} has an unexpected field count")
        row = tuple(record[position] for position in positions)
        records[ref] = row
        if any(value == "" for value in row):
            dropped += 1
            continue
        all_refs[row].append(ref)
        fibers[row[0]].add(row[1])
    return records, all_refs, fibers, {
        "path": "source/uniprot.csv",
        "sha256": hashlib.sha256(raw).hexdigest(),
        "format": "csv",
        "encoding": "utf-8-sig",
        "delimiter": ",",
        "header": True,
        "column_mapping": dict(zip(VARIABLES, COLUMNS)),
        "total_records": len(records),
        "eligible_records": len(records) - dropped,
        "dropped_records": dropped,
        "drop_policy": "Exclude records with an empty string in either selected column",
        "equality": "Exact source-string equality; no stripping, normalization, or tokenization",
        "cell_transformations": [],
        "reference_numbering": "One-based CSV data-record numbers, excluding the header",
        "sampling": (
            "Seeded shuffle of lexicographically sorted taxa having at least two observed "
            "protein-existence categories; nested prefixes at the requested sizes. Include "
            "all complete source records for each selected taxon, then project and deduplicate."
        ),
        "sampling_bias": (
            "Only taxa with multiple observed evidence categories are sampled, so the "
            "sample does not represent the source distribution. Values of k near the "
            "cover threshold provide SAT and UNSAT inputs."
        ),
    }


def build_cases(source, taxon_counts=TAXON_COUNTS, seeds=SEEDS, max_domain=16):
    """Sample requested taxon-panel sizes with labels from fibre counts."""
    records, all_refs, fibers, source_metadata = _read(source)
    pool = sorted(taxon for taxon, categories in fibers.items() if len(categories) >= 2)
    if len(pool) < max(taxon_counts):
        raise ValueError("Insufficient multi-category taxa for the fixed UniProt design")
    cases = []
    for seed in seeds:
        shuffled = list(pool)
        random.Random(f"uniprot-small/v3/seed/{seed}").shuffle(shuffled)
        for taxa_count in taxon_counts:
            selected_taxa = shuffled[:taxa_count]
            team = sorted((taxon, evidence) for taxon in selected_taxa for evidence in fibers[taxon])
            domain = sorted({value for row in team for value in row})
            if len(domain) > max_domain:
                raise ValueError(f"Selected real-data domain exceeds the design cap of {max_domain}")
            max_fiber = max(len(fibers[taxon]) for taxon in selected_taxa)
            selected_refs = sorted(ref for row in team for ref in all_refs[row])
            provenance = copy.deepcopy(source_metadata)
            provenance.update({
                "multi_category_taxon_pool_size": len(pool),
                "selected_taxa": list(selected_taxa),
                "sampled_record_refs": selected_refs,
                "team_row_record_refs": [list(all_refs[row]) for row in team],
                "team_row_all_source_record_refs": [list(all_refs[row]) for row in team],
            })
            for k in (max_fiber - 1, max_fiber):
                expected = "sat" if k >= max_fiber else "unsat"
                cases.append({
                    "schema_version": "team-mc/1",
                    "id": f"uniprot_small__t{taxa_count:02d}__s{seed}__k{k:02d}",
                    "semantics": "lax",
                    "structure": {"domain": domain, "relations": {}},
                    "team": {"variables": list(VARIABLES), "rows": [list(row) for row in team]},
                    "formula": _formula(k),
                    "metadata": {
                        "family": "uniprot_fd_cover",
                        "suggested_pilot": taxa_count == 2 and seed == 0,
                        "dataset": "uniprot",
                        "workload": "Evidence-consistent taxon panels",
                        "interpretation": (
                            "Can the observed (taxon, protein-existence category) pairs be "
                            "covered by at most k panels, each assigning one evidence "
                            "category per taxon? This is an imposed panel requirement, "
                            "not an assertion that taxon biologically determines evidence."
                        ),
                        "parameters": {"taxa": taxa_count, "seed": seed, "k": k},
                        "seed": seed,
                        "expected_result": expected,
                        "source": copy.deepcopy(provenance),
                        "sampled_record_count": len(selected_refs),
                        "actual_team_size": len(team),
                        "duplicate_records_removed": len(selected_refs) - len(team),
                        "max_fiber_size": max_fiber,
                        "label_method": "Exact maximum number of distinct evidence values in any taxon fiber",
                        "hardness_note": "Real-data encoding controls with a polynomial-time independent labeling criterion",
                    },
                })
    if len(cases) != 2 * len(seeds) * len(taxon_counts):
        raise AssertionError("Unexpected number of UniProt controls")
    return cases
