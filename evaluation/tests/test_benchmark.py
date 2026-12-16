"""Run in a separate process: python -m unittest discover -s evaluation/tests -v."""

import importlib.util
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
from evaluation import command as cli_command
from evaluation.execution import benchmark
from evaluation.analysis import report
from evaluation.execution.benchmark_worker import GroundObserver, cnf_counts
from evaluation.execution.solvers import kissat_stats


class ConfigurationTests(unittest.TestCase):
    def test_main_defaults_and_explicit_overrides(self):
        _, args, config = benchmark.parse_args(['--out', '/tmp/unused'])
        self.assertEqual(args.manifest, ROOT / 'dataset/manifest.json')
        self.assertEqual((config['repetitions'], config['order'], config['wall_seconds'], config['memory_mib']),
                         (3, 'random', 60, 4096))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.json'
            path.write_text(json.dumps(dict(benchmark.DEFAULTS, solver_seed=7, inclusion='direct')))
            _, _, config = benchmark.parse_args(['--out', '/tmp/unused', '--config', str(path),
                                                  '--order', 'random', '--repetitions', '3'])
            self.assertEqual((config['repetitions'], config['order'], config['solver_seed']), (3, 'random', 7))
            self.assertNotIn('inclusion', config)

    def test_inventory_and_provenance(self):
        from evaluation.inputs.generate import export_cases
        from evaluation.inputs.generators.workloads import default_design, make_case
        config = default_design()['configurations'][0]
        with tempfile.TemporaryDirectory() as directory:
            suite = Path(directory) / 'suite'
            entries = export_cases([make_case(config, config['min_size'], 10001)], suite)
            description = benchmark.describe(entries[0], suite)
            self.assertEqual(description['configuration_id'], config['id'])
            self.assertEqual(description['size'], config['min_size'])
            self.assertEqual(set(description['files']), {'formula', 'instance'})

class MeasurementTests(unittest.TestCase):
    def test_cnf_counts_include_empty_clauses_and_duplicate_literals(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'input.cnf'
            path.write_text('c header\np cnf 8 3\n1 -2 1\n3 0 0\n-1 0\n')
            counts = cnf_counts(path)
            self.assertEqual(tuple(counts[key] for key in ('variables', 'occurring_variables', 'clauses', 'literal_occurrences')),
                             (8, 3, 3, 5))
            path.write_text('p cnf 1 1\n1\n')
            with self.assertRaises(ValueError):
                cnf_counts(path)

    def test_kissat_stats(self):
        diagnostics, stats = kissat_stats('c decisions: 1,234\nc conflicts: 42\nc 0.25 50.0 % preprocess\n')
        self.assertEqual(diagnostics['decisions'], 1234)
        self.assertIsNone(diagnostics['propagations'])
        self.assertEqual(stats['conflicts'], 42)
        self.assertEqual(stats['profile_cpu_seconds']['preprocess'], .25)

    @unittest.skipUnless(importlib.util.find_spec('clingo'), 'requires clingo API')
    def test_ground_observer_forwarding_and_replay(self):
        import clingo
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'ground.aspif'
            control = clingo.Control(['--models=1'])
            observer = GroundObserver(path)
            control.register_observer(observer, replace=False)
            control.add('base', [], 'a. {b;c}. d :- b. :- b,c. 1 {e;f} 1.')
            control.ground([('base', [])])
            counts = observer.finish()
            self.assertTrue(control.solve().satisfiable)
            self.assertGreater(counts['constraints'], 0)
            self.assertGreater(counts['aggregate_elements'], 0)
            replay = subprocess.run([sys.executable, '-m', 'clingo', '--mode=clasp', str(path),
                                     '--models=1', '--outf=2'], capture_output=True, text=True)
            self.assertIn('SATISFIABLE', replay.stdout, replay.stderr)


class SupervisionTests(unittest.TestCase):
    def run_fake(self, script, wall=1, memory=256):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        worker = root / 'fake.py'
        worker.write_text(script)
        artifact = root / 'run'
        with patch.object(benchmark, 'WORKER', worker):
            result = benchmark.supervise(dict(artifact=str(artifact)),
                                         dict(wall_seconds=wall, memory_mib=memory, sample_seconds=.005))
        return result, artifact

    def test_timeout_kills_descendants_and_retains_phase(self):
        result, artifact = self.run_fake('''import json, os, pathlib, sys, time
root = pathlib.Path(json.loads(pathlib.Path(sys.argv[1]).read_text())['artifact'])
(root / 'events.jsonl').write_text(json.dumps({'monotonic': time.monotonic(), 'phase': 'grounding_seconds', 'timings': {'encoding_seconds': .01}}) + '\\n')
child = os.fork()
if child:
    (root / 'child.pid').write_text(str(child))
time.sleep(60)
''', wall=.25)
        self.assertEqual(result['outcome'], 'timeout')
        self.assertEqual(result['phase'], 'grounding_seconds')
        self.assertEqual(result['timings']['encoding_seconds'], .01)
        self.assertGreater(result['partial_phase_elapsed_seconds'], 0)
        stat = Path('/proc') / artifact.joinpath('child.pid').read_text() / 'stat'
        # SIGKILL is delivered asynchronously to descendants. Waiting for the
        # worker alone does not mean the kernel has already reaped every child.
        deadline = time.monotonic() + 1
        while True:
            try:
                state = stat.read_text().split(') ')[1].split()[0]
            except (FileNotFoundError, ProcessLookupError):
                break
            if state in ('Z', 'X'):
                break
            if time.monotonic() >= deadline:
                self.fail(f'Descendant survived process-group termination: {state}')
            time.sleep(.005)

    def test_aggregate_memory(self):
        result, _ = self.run_fake('import os, time\nos.fork()\nallocation = bytearray(45 * 1024**2)\ntime.sleep(60)\n',
                                  wall=3, memory=80)
        self.assertEqual(result['outcome'], 'memory_limit')
        self.assertGreater(result['peak_rss_bytes'], 80 * 1024**2)

    def test_worker_error_not_unsat(self):
        result, _ = self.run_fake('raise RuntimeError("failed compiler")')
        self.assertEqual(result['outcome'], 'error')


class ReportingTests(unittest.TestCase):
    def run_result(self, case_id='x', backend='sat', outcome='sat', repetition=1, cover=2):
        case = dict(id=case_id, family='fd_cover', parameters=dict(cover_count=cover),
                    expected_result='sat', structural_group=case_id, provenance=dict(pair_id='pair'), actual_team_size=4)
        return dict(instance=case, backend=backend, outcome=outcome, repetition=repetition,
                    total_wall_seconds=1,
                    peak_rss_bytes=100, phase='encoding_seconds', timings={}, representation={},
                    execution_index=1, artifact='run', representation_complete=False)

    def test_parameters_and_failures_are_separate(self):
        runs = [self.run_result(), self.run_result(outcome='timeout', repetition=2),
                 self.run_result(case_id='cover3', cover=3)]
        rows = [r for r in report.build_analysis(runs)['inputs'] if r['backend'] == 'sat']
        self.assertEqual(len(rows), 2)
        main = next(row for row in rows if row['parameter_value'] == 2)
        self.assertEqual((main['solved_runs'], main['eligible'], main['outcomes']['timeout']), (1, False, 1))
        realdata = self.run_result()
        realdata['instance']['parameters'] = dict(k=3)
        from evaluation.shared.type_names import configuration_key
        self.assertEqual(configuration_key(realdata['instance']), ('fd_cover', '3'))

    def test_failed_input_never_invents_representation_counts(self):
        data = report.build_analysis([self.run_result(outcome='memory_limit')])
        row = next(r for r in data['inputs'] if r['backend'] == 'sat')
        self.assertIsNone(row['representation_atoms'])
        self.assertFalse(row['eligible'])

    def test_shared_formula_does_not_pool_input_measurements(self):
        runs = [self.run_result('a'), self.run_result('a', repetition=2), self.run_result('b', outcome='timeout')]
        for run in runs:
            run['instance']['structural_group'] = 'same-class'
        rows = [r for r in report.build_analysis(runs)['inputs'] if r['backend'] == 'sat']
        self.assertEqual(len(rows), 2)
        failed = next(row for row in rows if row['id'] == 'b')
        self.assertEqual(failed['outcomes']['timeout'], 1)
        self.assertFalse(failed['eligible'])


@unittest.skipUnless(os.environ.get('JOUKO_EXE') and importlib.util.find_spec('clingo'),
                     'set JOUKO_EXE and install clingo for real pipeline checks')
class RealPipelineTests(unittest.TestCase):
    def setUp(self):
        from evaluation.inputs.generate import export_cases
        from evaluation.inputs.generators.workloads import default_design, make_case
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        suite = Path(directory.name) / 'suite'
        config = default_design()['configurations'][0]
        export_cases([make_case(config, config['min_size'], 10001)], suite)
        self.manifest = suite / 'manifest.json'

    def test_compact_pipeline_replay_and_reports_roundtrip(self):
        from evaluation.shared.records import load_run
        manifest = self.manifest
        identity = json.loads(manifest.read_text())['inputs'][0]['id']
        with tempfile.TemporaryDirectory() as directory:
            source, replay = Path(directory) / 'source', Path(directory) / 'replay'
            commands = [
                cli_command(sys.executable, 'benchmark', '--manifest', manifest, '--only', identity,
                            '--jouko', os.environ['JOUKO_EXE'], '--out', source, '--repetitions', '1'),
                [sys.executable, '-S', *cli_command(sys.executable, 'report', source, '--no-plots')[1:]],
                cli_command(sys.executable, 'replay', source, '--out', replay, '--repetitions', '1')]
            for command in commands:
                completed = subprocess.run(command, capture_output=True, text=True, timeout=30,
                                           env=dict(os.environ, JOUKO_BENCHMARK_PYTHON=sys.executable))
                self.assertEqual(completed.returncode, 0, completed.stderr)
            for output in (source, replay):
                saved = [json.loads(line) for line in (output / 'results.jsonl').read_text().splitlines()]
                version = 3 if output == source else 4
                self.assertTrue(all(row['schema_version'] == version and row['instance_id'] == identity and 'instance' not in row for row in saved))
                metadata, loaded = load_run(output)
                self.assertEqual(len(metadata['instances']), 1)
                self.assertEqual(len(loaded), 2)
                self.assertTrue(all(row['outcome'] in ('sat', 'unsat') and 'reference_agreement' not in row for row in loaded))
            for table in ('inputs', 'comparisons', 'phases'):
                self.assertTrue((source / 'report' / f'{table}.csv').is_file())
            self.assertFalse((replay / 'report').exists())
            artifacts = json.loads((replay / 'manifest.json').read_text())['artifacts']
            self.assertTrue(all('instance' not in row and row['instance_id'] == identity for row in artifacts))
            self.assertFalse((replay / 'validation.jsonl').exists())
            self.assertFalse((replay / 'validation').exists())
            self.assertEqual(len(list((replay / 'runs').iterdir())), 2)

    def test_single_backend_cli_only_requires_selected_solver(self):
        manifest = self.manifest
        identity = json.loads(manifest.read_text())['inputs'][0]['id']
        with tempfile.TemporaryDirectory() as directory:
            for backend in ('sat', 'asp'):
                output = Path(directory) / backend
                # -S removes site-packages (including clingo) for SAT. ASP is
                # given a deliberately unavailable Kissat executable.
                command = [sys.executable, *(['-S'] if backend == 'sat' else []), '-u', str(ROOT / '__main__.py'), 'benchmark',
                           '--manifest', str(manifest), '--only', identity, '--pilot-backend', backend,
                           '--jouko', os.environ['JOUKO_EXE'], '--out', str(output), '--repetitions', '1']
                if backend == 'asp':
                    command += ['--kissat', '/unavailable/kissat']
                completed = subprocess.run(command, capture_output=True, text=True, timeout=30)
                self.assertEqual(completed.returncode, 0, completed.stderr)
                results = report.load_run(output)[1]
                self.assertEqual(len(results), 1)
                self.assertIn(results[0]['outcome'], ('sat', 'unsat'))
                self.assertNotIn('reference_agreement', results[0])
                saved = json.loads((output / 'manifest.json').read_text())
                self.assertIsNone(saved['clingo_version' if backend == 'sat' else 'kissat_sha256'])

    def test_known_sat_unsat_and_launch_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            formula, instance = root / 'formula.sexp', root / 'instance.sexp'
            formula.write_text('(const x)\n')
            for expected, rows in [('sat', '(assignment A)'), ('unsat', '(assignment A) (assignment B)')]:
                instance.write_text(f'(instance (domain A B) (vars x) {rows})\n')
                for backend in ('sat', 'asp'):
                    request = dict(benchmark.DEFAULTS, artifact=str(root / f'{expected}_{backend}'), backend=backend,
                                   jouko=os.environ['JOUKO_EXE'], kissat=benchmark.executable('kissat'),
                                   formula=str(formula), instance=str(instance), semantics='lax')
                    result = benchmark.supervise(request, dict(wall_seconds=10, memory_mib=512, sample_seconds=.005))
                    self.assertEqual(result['outcome'], expected, result)
                    self.assertGreater(result['peak_rss_bytes'], 0)
                    self.assertTrue(result['representation_complete'])
                    if backend == 'asp':
                        for phase in ('grounding_seconds', 'ground_representation_seconds', 'solver_call_seconds'):
                            self.assertIn(phase, result['timings'])
                    else:
                        self.assertEqual(tuple(result['representation'][key] for key in
                                               ('variables', 'clauses', 'literal_occurrences')), (2, 3, 4))
            request.update(backend='sat', artifact=str(root / 'failed_launch'), kissat='/nonexistent/kissat')
            result = benchmark.supervise(request, dict(wall_seconds=10, memory_mib=512, sample_seconds=.005))
            self.assertEqual(result['outcome'], 'error')
            self.assertTrue(result['representation_complete'])


if __name__ == '__main__':
    unittest.main()
