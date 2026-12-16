#!/usr/bin/env python3
"""Check exported input structure, file integrity, and workload inventories."""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

from evaluation import ROOT
from evaluation.shared.type_names import TYPE_NAMES, canonical_type
from .grammar import parse_formula, parse_instance
from .semantics import validate_instance
from evaluation.shared.common import json_bytes
from .formula import normalized_formula
from .generate import logical_payload

def sha(data):
    return hashlib.sha256(data).hexdigest()


def contained_path(root, relative):
    path = (root / relative).resolve()
    assert path.is_relative_to(root.resolve()), f"Manifest path escapes suite: {relative}"
    return path


def read_case(root, entry):
    """Reconstruct an input from its exported formula and instance files."""
    files = entry['files']
    assert set(files) == {'formula', 'instance'}, 'Missing required files'
    for record in files.values():
        relative, expected = record['path'], record['sha256']
        path = contained_path(root, relative)
        assert sha(path.read_bytes()) == expected, f"Hash mismatch: {relative}"
    formula_text = contained_path(root, files['formula']['path']).read_text(encoding="ascii")
    instance_text = contained_path(root, files['instance']['path']).read_text(encoding="ascii")
    formula = normalized_formula(parse_formula(formula_text))
    parsed = parse_instance(instance_text, formula)
    case = {
        "schema_version": "team-mc/1", "id": entry["id"], "semantics": "lax",
        "expected_result": entry["expected_result"],
        "formula": formula,
        "structure": {"domain": parsed["domain"], "relations": {}},
        "team": {"variables": parsed["variables"],
                  "rows": parsed["rows"]},
    }
    for name, relation in parsed["relations"].items():
        case["structure"]["relations"][name] = {
            "arity": relation["arity"],
            "tuples": relation["tuples"],
        }
    return case


def main():
    if not __debug__:
        raise RuntimeError("Run validation without Python -O; assertions are validation checks")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", type=Path, default=ROOT / "dataset")
    parser.add_argument("--source", type=Path, default=ROOT / "source" / "uniprot.csv")
    args = parser.parse_args()
    root = args.suite.resolve()
    document = json.loads((root / "manifest.json").read_text())
    manifest, generation = document['inputs'], document['generation']
    assert document['semantics'] == 'lax', 'Only lax semantics is supported'
    assert manifest and len({entry['id'] for entry in manifest}) == len(manifest), 'Empty inventory or duplicate IDs'
    assert all(entry['expected_result'] in ('sat', 'unsat', 'unknown') for entry in manifest)
    for entry in manifest:
        assert canonical_type(entry['family']) in TYPE_NAMES, 'Unknown workload family'
    checked, fingerprints = Counter(), defaultdict(list)
    for entry in manifest:
        case = read_case(root, entry)
        validate_instance(case)
        family = entry["family"]
        checked[family] += 1
        fingerprints[sha(json_bytes(logical_payload(case)))].append(entry["id"])
    duplicates = [ids for ids in fingerprints.values() if len(ids) > 1]
    source_hash = sha(args.source.read_bytes()) if generation.get('source_sha256') else None
    if generation.get('source_sha256'):
        assert source_hash == generation['source_sha256'], 'Source hash mismatch'
    report = {
        "status": "passed", "instances": len(manifest), "checked_by_family": dict(checked),
        "labels": dict(Counter(entry["expected_result"] for entry in manifest)),
        "source_sha256": source_hash,
        "file_hashes_checked": sum(len(entry["files"]) for entry in manifest),
        "unique_logical_instances": len(fingerprints), "duplicate_groups": duplicates,
        "checks": ["Every referenced input file hash", "Binary S-expression grammar and schema validation",
                      "Encoded-input logical fingerprints ignore team-row order",
                     "Inventory-derived counts"],
        "limitations": ["This validation command does not invoke Jouko's parser or encoders.",
                         "This validation command performs no timed backend runs.",
                          "Labels characterize workloads; translation and solver correctness are assumed."],
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
