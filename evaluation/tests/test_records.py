"""Record integrity and canonical analysis equivalence."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
from evaluation.shared.records import compact_pipeline_record as compact_record, normalize_records, normalize_case, load_run
from evaluation.analysis.report_data import build_analysis, write_analysis_tables
from evaluation.inputs.generators.grouping import declare_grouping
from test_visualizations import case, runs_for, manifest


class RecordTests(unittest.TestCase):
    def test_resolved_and_compact_records_produce_identical_analysis(self):
        rows = runs_for(case('positive', 'sat', group='paired')) + runs_for(case('negative', 'unsat', group='paired'))
        plan = manifest(rows)
        before = copy.deepcopy(rows)
        resolved = build_analysis(rows, plan)
        compact = [compact_record(row) for row in rows]
        current = build_analysis(compact, dict(plan, schema_version=3))
        self.assertEqual(resolved, current)
        self.assertEqual(rows, before)
        self.assertTrue(all('instance' not in row and row['schema_version'] == 3 for row in compact))
        self.assertLess(len(json.dumps(compact)), len(json.dumps(rows)))
        self.assertTrue(current['comparisons'])

    def test_loader_rejects_embedded_saved_records(self):
        rows = runs_for()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'manifest.json').write_text(json.dumps(dict(manifest(rows), schema_version=3, experiment='pipeline')))
            mixed = [rows[0], *[compact_record(row) for row in rows[1:]]]
            (root / 'results.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in mixed))
            with self.assertRaises(ValueError):
                load_run(root)

    def test_unknown_versions_ids_and_conflicting_metadata_are_errors(self):
        rows = runs_for()
        plan = manifest(rows)
        for invalid in ([dict(compact_record(rows[0]), instance_id='absent')],
                        [dict(compact_record(rows[0]), schema_version=99)],
                        [dict(rows[0], instance_id='other')],
                        [dict(rows[0], instance=dict(rows[0]['instance'], expected_result='unsat'))]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                normalize_records(invalid, plan)
        with self.assertRaises(ValueError):
            normalize_records([compact_record(rows[0])])
        with self.assertRaises(ValueError):
            normalize_records(rows, dict(plan, schema_version=99))
        with self.assertRaises(ValueError):
            normalize_records(rows, dict(plan, instances=plan['instances'] * 2))

    def test_explicit_grouping_overrides_historical_family_heuristics(self):
        descriptor = dict(case(), family='graph_coloring', parameters={'colors': 3},
                          structural_group='declared', group_basis='custom_topology')
        normalized = normalize_case(descriptor, {'colored_problem_isomorphism_class': 'old'})
        self.assertEqual((normalized['family'], normalized['source_family'], normalized['parameter_value']),
                          ('graph_coloring', 'graph_coloring', 3))
        self.assertEqual((normalized['structural_group'], normalized['group_basis']), ('declared', 'custom_topology'))
        self.assertEqual(normalize_case(normalized), normalized)
        raw = dict(id='new', metadata=dict(family='directed_cycle', pair_id='pair', paired_case_id='other'))
        grouping = declare_grouping(raw)
        self.assertEqual(grouping, dict(structural_group='new', group_basis='input'))

    def test_only_selected_backends_have_planned_repetitions(self):
        rows = [row for row in runs_for() if row['backend'] == 'sat']
        plan = manifest(rows)
        plan['execution_order'] = [job for job in plan['execution_order'] if job['backend'] == 'sat']
        data = build_analysis(rows, plan)
        asp = next(row for row in data['inputs'] if row['backend'] == 'asp')
        self.assertFalse(asp['selected'])
        self.assertEqual(asp['planned_repetitions'], [])
        self.assertEqual(sum(row['selected'] for row in data['inputs']), 1)
        self.assertFalse(data['comparisons'][0]['eligible'])

    def test_only_canonical_tables_and_diagnostics_are_exported(self):
        rows = runs_for()
        data = build_analysis(rows, manifest(rows))
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            write_analysis_tables(output, data)
            self.assertFalse(list(output.glob('extended_*.csv')))
            self.assertTrue((output / 'comparisons.csv').is_file())
            self.assertEqual({p.name for p in output.glob('*.csv')},
                             {'inputs.csv', 'comparisons.csv', 'phases.csv'})
            self.assertFalse((output / 'issues.csv').exists())

    def test_issues_exported_only_when_present_and_stale_file_removed(self):
        rows = runs_for()
        data = build_analysis(rows, manifest(rows))
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            data['issues'].append(dict(id='example', reason='test_issue'))
            write_analysis_tables(output, data)
            self.assertIn('test_issue', (output / 'issues.csv').read_text())
            data['issues'].clear()
            write_analysis_tables(output, data)
            self.assertFalse((output / 'issues.csv').exists())

    def test_report_cli_accepts_compact_runs_without_site_packages(self):
        rows = runs_for()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'manifest.json').write_text(json.dumps(dict(manifest(rows), schema_version=3, experiment='pipeline')))
            (root / 'results.jsonl').write_text(''.join(json.dumps(compact_record(row)) + '\n' for row in rows))
            completed = subprocess.run([sys.executable, '-S', str(ROOT / '__main__.py'), 'report', str(root), '--no-plots'], capture_output=True, text=True)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertTrue((root / 'report/inputs.csv').is_file())
            self.assertFalse((root / 'report/runs.csv').exists())
            self.assertFalse((root / 'report/measurements.csv').exists())


if __name__ == '__main__':
    unittest.main()
