"""The public CLI works without solver/plot dependencies and from other directories."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))

from evaluation import command, source_files
from evaluation.cli import COMMANDS
from evaluation.inputs.generate import export_cases
from evaluation.inputs.generators.workloads import default_design, make_case
from evaluation.inputs.validate import read_case


class CliTests(unittest.TestCase):
    def test_module_help_lists_all_stages(self):
        result = subprocess.run([sys.executable, '-S', '-B', '-m', 'evaluation', '--help'],
                                cwd=ROOT.parent, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(all(stage in result.stdout for stage in COMMANDS))
        self.assertEqual(set(COMMANDS), {'run', 'pilot', 'generate', 'validate', 'benchmark', 'replay', 'report'})
        self.assertNotIn('study-replay', result.stdout)

    def test_each_stage_help_from_another_directory_without_site_packages(self):
        with tempfile.TemporaryDirectory() as directory:
            for stage in COMMANDS:
                with self.subTest(stage=stage):
                    result = subprocess.run(
                        [sys.executable, '-S', '-B', *command(sys.executable, stage, '--help')[1:]],
                        cwd=directory, capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn('usage:', result.stdout)
                    self.assertNotIn('RuntimeWarning', result.stderr)

    def test_invalid_or_missing_stage_is_an_error(self):
        for args in ([], ['unknown-stage'], ['study-replay', '/unused']):
            result = subprocess.run([sys.executable, '-S', '-B', str(ROOT / '__main__.py'), *args],
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('usage:', result.stderr)

    def test_removed_replay_spellings_are_rejected_without_loading_data(self):
        for stage, args in [('run', ['--replay-from', '/unused']),
                            ('replay', ['/unused', '--from-run', '/unused'])]:
            with self.subTest(stage=stage):
                result = subprocess.run(command(sys.executable, stage, *args),
                                        capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('unrecognized arguments', result.stderr)

    def test_replay_dry_run_from_another_directory_without_dependencies(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'study with spaces'
            source.mkdir()
            jobs, rows = [], []
            for index, (backend, name, contents) in enumerate(
                    [('sat', 'encoding.cnf', 'p cnf 1 1\n1 0\n'),
                     ('asp', 'ground.aspif', 'asp 1 0 0\n0\n')], 1):
                artifact = f'runs/{backend}'
                (source / artifact).mkdir(parents=True)
                (source / artifact / name).write_text(contents)
                jobs.append(dict(instance_id='x', backend=backend, repetition=1))
                rows.append(dict(jobs[-1], schema_version=3, execution_index=index,
                                 artifact=artifact, outcome='sat', representation_complete=True))
            metadata = dict(experiment='pipeline', schema_version=3, execution_order=jobs,
                            instances=[dict(id='x', family='fd_split', parameters={})],
                            config=dict(repetitions=1, solver_seed=4, order_seed=8, kissat='/unavailable/kissat'))
            (source / 'manifest.json').write_text(json.dumps(metadata))
            (source / 'results.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
            before = {p: p.read_bytes() for p in source.rglob('*') if p.is_file()}
            env = dict(os.environ, PATH='')
            env.pop('JOUKO_BENCHMARK_PYTHON', None)
            result = subprocess.run(
                [sys.executable, '-S', '-B', *command(sys.executable, 'replay', source, '--dry-run')[1:]],
                cwd=root, env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            plan = json.loads(result.stdout)
            self.assertEqual(plan['timed_runs'], 2)
            self.assertEqual(plan['order_seed'], 9)
            self.assertEqual(plan['solver_seed'], 4)
            self.assertEqual(plan['output'], str(source / 'replay'))
            self.assertEqual({p: p.read_bytes() for p in source.rglob('*') if p.is_file()}, before)

    def test_generation_and_validation_without_prediction_metadata(self):
        config = default_design()['configurations'][0]
        case = make_case(config, config['min_size'], 10001)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            suite = root / 'suite'
            row = export_cases([case], suite)[0]
            self.assertNotIn('dense_cost', row)
            self.assertNotIn('metadata_path', row)
            self.assertFalse((suite / 'metadata').exists())
            self.assertFalse((suite / 'summary.json').exists())
            document = json.loads((suite / 'manifest.json').read_text())
            self.assertEqual(set(document), {'semantics', 'generation', 'inputs'})
            self.assertEqual(document['semantics'], 'lax')
            self.assertEqual(document['inputs'], [row])
            self.assertFalse((suite / 'generation.json').exists())
            self.assertEqual(set(row['files']), {'formula', 'instance'})
            self.assertFalse((suite / 'source_problems').exists())
            for record in row['files'].values():
                self.assertEqual(set(record), {'path', 'sha256'})
            for field in ('semantics', 'type_id', 'source_family', 'type_name', 'type_label',
                          'parameter_name', 'parameter_value', 'formula_bytes', 'instance_bytes',
                          'team_rows', 'team_width', 'domain_size', 'logical_sha256',
                          'origins', 'structural_group', 'group_basis', 'provenance'):
                self.assertNotIn(field, row)
            self.assertNotIn('size', row['parameters'])
            self.assertNotIn('expected_result_basis', row)
            read_case(suite, row)
            result = subprocess.run(command(sys.executable, 'validate', '--suite', suite),
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)['status'], 'passed')
            self.assertFalse((suite / 'VALIDATION.json').exists())

    def test_removed_prediction_flags_are_rejected(self):
        for stage in ('generate', 'validate', 'report'):
            args = ['/unused'] if stage == 'report' else []
            result = subprocess.run(command(sys.executable, stage, *args, '--dense-diagnostics'),
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('unrecognized arguments', result.stderr)
        self.assertFalse((ROOT / 'inputs/dense_cost.py').exists())

    def test_compact_dataset_loads_and_rejects_modified_inputs(self):
        from evaluation.execution.benchmark import describe, load_cases
        config = default_design()['configurations'][0]
        case = make_case(config, config['min_size'], 10001)
        with tempfile.TemporaryDirectory() as directory:
            suite = Path(directory) / 'dataset'
            row = export_cases([case], suite)[0]
            manifest = suite / 'manifest.json'
            self.assertEqual(load_cases(manifest), [row])
            descriptor = describe(row, suite)
            self.assertNotIn('structural_group', descriptor)
            self.assertNotIn('group_basis', descriptor)
            self.assertEqual(descriptor['actual_team_size'], len(case['team']['rows']))
            self.assertNotIn('type_label', descriptor)
            from evaluation.shared.records import normalize_case
            expanded = normalize_case(descriptor)
            self.assertEqual(expanded['structural_group'], row['id'])
            self.assertTrue(expanded['type_label'])
            formula = suite / row['files']['formula']['path']
            formula.write_text(formula.read_text() + '\n')
            with self.assertRaisesRegex(ValueError, 'input hash mismatch'):
                load_cases(manifest)
            with self.assertRaisesRegex(AssertionError, 'Hash mismatch'):
                read_case(suite, row)

    def test_historical_prediction_metadata_is_ignored(self):
        from evaluation.analysis.report_data import build_analysis
        from test_visualizations import case, runs_for, manifest
        metadata = dict(case(), dense_cost=dict(max_candidates=81, dependence_pair_checks=120))
        runs = runs_for(metadata)
        data = build_analysis(runs, manifest(runs))
        for row in data['inputs']:
            self.assertNotIn('dense_max_candidates', row)
            self.assertNotIn('predicted_pair_checks', row)
        self.assertTrue(data['comparisons'][0]['eligible'])

    def test_source_inventory_covers_packages_and_native_helper_only(self):
        files = source_files()
        self.assertIn(ROOT / 'execution/replay_exec.c', files)
        self.assertIn(ROOT / 'inputs/generators/workloads.py', files)
        self.assertIn(ROOT / 'analysis/publication_plots.py', files)
        self.assertFalse(any({'tests', 'results', 'dataset', '__pycache__'} & set(p.relative_to(ROOT).parts)
                             for p in files))


if __name__ == '__main__':
    unittest.main()
