"""Unified generation, structural validation and sampled pilot scheduling."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
from evaluation import command as cli_command
from evaluation.inputs.generators.workloads import (default_design, validate_design, make_case, PILOT_SEEDS,
                                  MAIN_SEED_START, fingerprint, validate_source_bounds)
from evaluation.inputs.semantics import validate_instance
from evaluation.shared.type_names import TYPE_NAMES, configuration_key
from evaluation.inputs.pilot_schedule import LIMITS, decision
from evaluation.analysis.report_data import build_analysis
from evaluation.shared.common import digest
from evaluation.inputs.generate import export_cases, selected_sizes, logical_payload, geometric_sizes
from evaluation.inputs.pilot import screen, run_job, read_observations
from evaluation.inputs import validate


class UnifiedSuiteTests(unittest.TestCase):
    def test_explicit_sizes_and_geometric_ranges(self):
        design = default_design()
        design['configurations'] = design['configurations'][:1]
        identity = design['configurations'][0]['id']
        with self.assertRaisesRegex(ValueError, 'explicit'):
            selected_sizes(design)
        self.assertEqual(selected_sizes(design, explicit_sizes=[10, 3, 3, 6]), {identity: [3, 6, 10]})
        for sizes in ([2], [41], [True]):
            with self.assertRaises(ValueError):
                selected_sizes(design, explicit_sizes=sizes)
        self.assertEqual(geometric_sizes(3, 3), [3])
        self.assertEqual(geometric_sizes(3, 4), [3, 4])
        self.assertEqual(geometric_sizes(4, 64), [4, 8, 16, 32, 64])
        with self.assertRaises(ValueError):
            geometric_sizes(3, 6, 1)
        with self.assertRaisesRegex(ValueError, 'Unsupported pilot'):
            selected_sizes(design, dict(design=design, status='complete'))

    def test_generator_constraints_and_unchanged_seed_sequence(self):
        design = default_design()
        validate_source_bounds(design, ROOT / 'source/uniprot.csv')
        uniprot = next(c for c in design['configurations'] if c['family'] == 'uniprot_fd_cover')
        uniprot['max_size'] = 34
        with self.assertRaisesRegex(ValueError, 'available UniProt taxa'):
            validate_source_bounds(design, ROOT / 'source/uniprot.csv')
        graph = next(c for c in design['configurations'] if c['family'] == 'graph_coloring')
        graph['colors'] = graph['min_size']
        with self.assertRaises(ValueError):
            validate_design(design)
        config = default_design()['configurations'][0]
        legacy_config = {key: value for key, value in config.items()
                         if key not in ('min_size', 'start_size', 'max_size')}
        legacy_config['sizes'] = [3, 6, 10]
        self.assertEqual(logical_payload(make_case(config, 6, 10001)),
                         logical_payload(make_case(legacy_config, 6, 10001)))

    def test_all_configurations_sizes_and_determinism(self):
        design = validate_design(default_design())
        self.assertEqual({c['family'] for c in design['configurations']}, set(TYPE_NAMES) - {'cnf_3sat'})
        self.assertFalse(set(PILOT_SEEDS) & set(range(MAIN_SEED_START, MAIN_SEED_START + 10)))
        for config in design['configurations']:
            for size in (config['min_size'], config['start_size']):
                for seed in (MAIN_SEED_START, MAIN_SEED_START + 1):
                    with self.subTest(config=config['id'], size=size, seed=seed):
                        case = make_case(config, size, seed, ROOT / 'source/uniprot.csv')
                        self.assertEqual(case, make_case(config, size, seed, ROOT / 'source/uniprot.csv'))
                        validate_instance(case)
                        self.assertNotIn('certificate', case['metadata'])
                        self.assertEqual(case['metadata']['size'], size)
                        if config['family'] == 'monotone_circuit':
                            self.assertEqual(case['metadata']['parameters']['gate_count'], size)
                        if config['family'] == 'mixed_cover':
                            self.assertEqual(case['metadata']['structural_group'], case['metadata']['formula_group'])

    def test_invalid_designs_rejected(self):
        for change in ('sizes', 'duplicate', 'model', 'extra', 'bool', 'budget', 'growth', 'tolerance', 'old'):
            design = default_design()
            config = design['configurations'][0]
            if change == 'sizes':
                config['start_size'] = config['max_size'] + 1
            elif change == 'duplicate':
                design['configurations'].append(copy.deepcopy(config))
            elif change == 'model':
                config['model'] = 'unknown'
            elif change == 'extra':
                config['unused_option'] = 1
            elif change == 'bool':
                config['min_size'] = True
            elif change == 'budget':
                design['pilot']['max_search_sizes'] = 0
            elif change == 'growth':
                design['pilot']['growth_factor'] = 1
            elif change == 'tolerance':
                design['pilot']['relative_tolerance'] = float('nan')
            else:
                design['version'] = 'unified/1'
            with self.assertRaises(ValueError):
                validate_design(design)

    def test_large_random_inputs_do_not_run_exponential_labellers(self):
        configs = [c for c in default_design()['configurations']
                   if c['family'] in ('cnf_2sat', 'graph_coloring') and c['model'] == 'random']
        with (patch('evaluation.inputs.generators.sat_workloads._reference', side_effect=AssertionError('Label search')),
              patch('evaluation.inputs.generators.graph_workloads._coloring_backtrack', side_effect=AssertionError('Label search'))):
            for config in configs:
                self.assertEqual(make_case(config, 10, MAIN_SEED_START)['expected_result'], 'unknown')

    def test_export_deduplicates_and_retains_origins(self):
        config = next(c for c in default_design()['configurations'] if c['family'] == 'fd_split' and c['model'] == 'constructed')
        cases = [make_case(config, config['min_size'], seed) for seed in (10001, 10003)]
        with tempfile.TemporaryDirectory() as temp:
            suite = Path(temp) / 'suite'
            rows = export_cases(cases, suite)
            self.assertEqual(len(rows), 1)
            self.assertEqual(len(rows[0]['additional_origins']), 1)
            restored = validate.read_case(suite, rows[0])
            validate_instance(restored)
            from evaluation.inputs.sexpr_export import intern_values
            encoded, _ = intern_values(cases[0])
            self.assertEqual(fingerprint(logical_payload(restored)), fingerprint(logical_payload(encoded)))
            self.assertEqual(json.loads((suite / 'manifest.json').read_text())['inputs'], rows)
            self.assertFalse((suite / 'main.json').exists())
            self.assertFalse(any('tier' in row for row in rows))
            self.assertNotIn('metadata_path', rows[0])
            self.assertFalse((suite / 'metadata').exists())

    def test_cli_generation_validation_and_report_without_solvers(self):
        design = default_design()
        design['configurations'] = design['configurations'][:1]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / 'design.json'
            path.write_text(json.dumps(design))
            suite = root / 'suite'
            for command in (cli_command(sys.executable, 'generate', '--design', path, '--sizes', '3', '6', '10', '--samples', '2', '--out', suite),
                            cli_command(sys.executable, 'validate', '--suite', suite)):
                result = subprocess.run(command, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
            cases = json.loads((suite / 'manifest.json').read_text())['inputs']
            self.assertEqual(len({configuration_key(c) for c in cases}), 3)
            plan = dict(instances=cases, config=dict(repetitions=1))
            rows = [dict(instance=c, repetition=1, backend=b, outcome='timeout' if c['size'] == 10 else 'sat',
                         total_wall_seconds=.1, peak_rss_bytes=1024, timings={}, representation={})
                    for c in cases for b in ('sat', 'asp')]
            data = build_analysis(rows, plan)
            self.assertEqual(len(data['inputs']), 2 * len(cases))
            self.assertTrue(all(r['size'] in (3, 6, 10) for r in data['inputs']))
            for table in ('inputs', 'comparisons', 'phases'):
                self.assertTrue(all('tier' not in r and 'cover_count' not in r for r in data[table]))


class PilotTests(unittest.TestCase):
    def setUp(self):
        self.design = default_design()
        self.design['configurations'] = self.design['configurations'][:1]
        self.config = self.design['configurations'][0]

    def simulate(self, failures=None, observations=None):
        calls = []
        observations = {} if observations is None else observations
        def execute(config, size, seed, backend):
            calls.append((config['id'], size, seed, backend))
            outcome = failures(size, seed, backend) if callable(failures) else (failures or {}).get((size, seed, backend), 'sat')
            return dict(configuration_id=config['id'], size=size, seed=seed, backend=backend,
                        outcome=outcome, total_wall_seconds=.1)
        summary = screen(self.design, PILOT_SEEDS, observations, execute, lambda row, summary: None)
        return summary, calls, observations

    def test_growth_selection_and_resume_without_repeats(self):
        summary, calls, observations = self.simulate()
        self.assertEqual([row[1] for row in calls], [6] * 6 + [12] * 6 + [24] * 6 + [40] * 6)
        self.assertEqual(summary['configurations'][0]['selected_size'], 40)
        self.assertEqual(summary['configurations'][0]['stop_reason'], 'maximum_reached')
        self.assertEqual({row[2] for row in calls}, set(PILOT_SEEDS))
        self.assertNotIn('confirmation', summary['configurations'][0])
        self.assertNotIn('confirmation_seeds', summary)
        self.assertNotIn('observations', summary['configurations'][0])
        self.assertEqual(selected_sizes(self.design, summary)[self.config['id']], geometric_sizes(3, 40))
        _, resumed, _ = self.simulate(observations=observations)
        self.assertEqual(resumed, [])

    def test_shrinking_and_refinement(self):
        for outcome in ('timeout', 'memory_limit'):
            summary, calls, _ = self.simulate(lambda size, seed, backend: outcome if size >= 5 else 'sat')
            self.assertEqual([c[1] for c in calls], [6] * 6 + [3] * 6 + [4] * 6 + [5] * 6)
            row = summary['configurations'][0]
            self.assertEqual((row['selected_size'], row['failing_size']), (4, 5))
            self.assertEqual(row['stop_reason'], 'no_intermediate_size')
            self.assertEqual(selected_sizes(self.design, summary), {self.config['id']: [3, 4]})

    def test_growth_then_refinement_and_tolerance(self):
        summary, _, _ = self.simulate(lambda size, seed, backend: 'sat' if size <= 20 else 'timeout')
        row = summary['configurations'][0]
        self.assertEqual([test['size'] for test in row['tested_sizes']], [6, 12, 24, 16, 19, 21])
        self.assertEqual((row['selected_size'], row['failing_size'], row['stop_reason']), (19, 21, 'tolerance_reached'))

    def test_budget_selects_search_maximum(self):
        self.design['pilot']['max_search_sizes'] = 1
        summary, calls, _ = self.simulate()
        self.assertEqual(len(calls), 6)
        self.assertEqual(summary['configurations'][0]['stop_reason'], 'budget_exhausted')
        row = summary['configurations'][0]
        self.assertEqual(row['status'], 'selected')
        self.assertNotIn('largest_passing_size', row)
        self.assertEqual(row['selected_size'], 6)
        summary, calls, _ = self.simulate(lambda *args: 'timeout')
        self.assertEqual(len(calls), 6)
        self.assertEqual(summary['configurations'][0]['status'], 'no_usable_size')

    def test_errors_and_no_usable_size_are_explicit(self):
        for failures, status in [({(6, PILOT_SEEDS[0], 'sat'): 'error'}, 'error'),
                (lambda *args: 'timeout', 'no_usable_size')]:
            summary, calls, _ = self.simulate(failures)
            self.assertEqual(summary['configurations'][0]['status'], status)
            if status == 'error':
                self.assertEqual(len(calls), 1)
            else:
                self.assertEqual(summary['configurations'][0]['stop_reason'], 'minimum_failed')
            with self.assertRaises(ValueError):
                selected_sizes(self.design, summary)

    def test_partial_resume_only_runs_missing_jobs(self):
        _, calls, observations = self.simulate()
        for count in (2, len(calls) - 3):
            partial = {key: observations[key] for key in calls[:count]}
            _, resumed, _ = self.simulate(observations=partial)
            self.assertEqual(resumed, calls[count:])

    def test_saved_observations_reconstruct_schedule_and_reject_unplanned_sizes(self):
        summary, calls, observations = self.simulate()
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'observations.jsonl'
            path.write_text(''.join(json.dumps(observations[key]) + '\n' for key in calls))
            restored = read_observations(path, self.design, PILOT_SEEDS)
            resumed_summary, resumed, _ = self.simulate(observations=restored)
            self.assertEqual(resumed_summary, summary)
            self.assertEqual(resumed, [])
            first = dict(observations[calls[0]], size=7)
            path.write_text(json.dumps(first) + '\n')
            with self.assertRaisesRegex(ValueError, 'schedule'):
                read_observations(path, self.design, PILOT_SEEDS)

    def test_rounding_progress_and_single_size_range(self):
        self.config.update(min_size=3, start_size=3, max_size=7)
        self.design['pilot']['growth_factor'] = 1.01
        summary, calls, _ = self.simulate()
        self.assertEqual([r['size'] for r in summary['configurations'][0]['tested_sizes']], [3, 4, 5, 6, 7])
        self.assertEqual(len(calls), 30)
        self.config['max_size'] = 3
        summary, calls, _ = self.simulate()
        self.assertEqual(len(calls), 6)
        self.assertEqual(selected_sizes(self.design, summary), {self.config['id']: [3]})

    def test_invalid_timing_stops_configuration(self):
        observations = {(self.config['id'], 6, 101, 'sat'): dict(outcome='sat', total_wall_seconds=0)}
        result = decision(self.config, PILOT_SEEDS, observations, self.design['pilot'])
        self.assertEqual(result['status'], 'error')

    def test_historical_confirmation_failure_uses_search_without_changing_manifest(self):
        summary, _, _ = self.simulate()
        summary['version'] = 'bounded-adaptive/1'
        summary['confirmation_seeds'] = [201, 202, 203]
        row = summary['configurations'][0]
        row.update(status='unconfirmed', selected_size=40,
                    confirmation=dict(status='resource_failure'))
        original = copy.deepcopy(summary)
        self.assertEqual(selected_sizes(self.design, summary), {self.config['id']: geometric_sizes(3, 40)})
        self.assertEqual(summary, original)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'manifest.json'
            path.write_text(json.dumps(summary))
            original_bytes = path.read_bytes()
            suite = Path(temp) / 'suite'
            command = cli_command(sys.executable, 'generate', '--pilot', path,
                                  '--samples', '1', '--out', suite)
            completed = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            provenance = json.loads((suite / 'manifest.json').read_text())['generation']
            self.assertNotIn('selection_policy', provenance)
            self.assertEqual(provenance['pilot_sha256'], digest(path))
            self.assertEqual(provenance['pilot'], str(path))
            self.assertEqual(provenance['pilot_version'], 'bounded-adaptive/1')
            self.assertEqual(path.read_bytes(), original_bytes)
        for status in ('error', 'no_usable_size'):
            row['status'] = status
            with self.assertRaises(ValueError):
                selected_sizes(self.design, summary)
        row.update(status='unconfirmed', selected_size=None)
        with self.assertRaises(ValueError):
            selected_sizes(self.design, summary)

    def test_historical_pilot_cannot_resume_with_current_scheduler(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            design = out / 'design.json'
            design.write_text(json.dumps(self.design))
            manifest = out / 'manifest.json'
            manifest.write_text(json.dumps(dict(schema_version=1, version='bounded-adaptive/1')))
            result = subprocess.run(cli_command(sys.executable, 'pilot', '--design', design,
                                                '--jouko', sys.executable, '--out', out, '--resume'),
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Cannot resume this pilot format', result.stderr)
            self.assertFalse((out / 'observations.jsonl').exists())

    def test_dry_run_creates_nothing_and_needs_no_jouko(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / 'pilot'
            result = subprocess.run(cli_command(sys.executable, 'pilot', '--out', out, '--dry-run'), capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)['limits'], LIMITS)
            self.assertEqual(json.loads(result.stdout)['maximum_runs_per_configuration'], 48)
            self.assertFalse(out.exists())

    def test_persisted_job_is_reused_even_before_observation_checkpoint(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            (out / 'runs').mkdir()
            executable = out / 'jouko'
            executable.write_text('fake executable identity')
            def fake_run(command, check):
                self.assertNotIn('--wall-seconds', command)
                self.assertNotIn('--memory-mib', command)
                self.assertEqual(command[command.index('--pilot-backend') + 1], 'sat')
                self.assertEqual(command[command.index('--repetitions') + 1], '1')
                destination = Path(command[command.index('--out') + 1])
                destination.mkdir()
                case = json.loads(Path(command[command.index('--manifest') + 1]).read_text())['inputs'][0]
                (destination / 'manifest.json').write_text(json.dumps(dict(schema_version=3, experiment='pipeline', instances=[case], jouko_sha256=digest(executable))))
                (destination / 'results.jsonl').write_text(json.dumps(dict(schema_version=3, instance_id=case['id'], backend='sat', repetition=1, representation_complete=True,
                    outcome='sat', total_wall_seconds=.1, peak_rss_bytes=1024)) + '\n')
            with patch('evaluation.inputs.pilot.subprocess.run', side_effect=fake_run) as runner:
                first = run_job(self.config, self.config['start_size'], 101, 'sat', out, None, str(executable))
                second = run_job(self.config, self.config['start_size'], 101, 'sat', out, None, str(executable))
            self.assertEqual(first, second)
            self.assertEqual(runner.call_count, 1)
            first['phase'] = 'search'
            path = out / 'observations.jsonl'
            path.write_text(json.dumps(first) + '\n')
            self.assertEqual(len(read_observations(path, self.design, PILOT_SEEDS)), 1)
            path.write_text((json.dumps(first) + '\n') * 2)
            with self.assertRaises(ValueError):
                read_observations(path, self.design, PILOT_SEEDS)


if __name__ == '__main__':
    unittest.main()
