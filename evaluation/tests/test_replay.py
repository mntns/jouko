"""Replay artifact selection, kernel accounting, validation and solver checks."""

import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
from evaluation.execution import replay
from evaluation.analysis import replay_analysis
from evaluation.execution.replay_process import execute_solver, parse_solver_result
from evaluation.execution.solvers import replay_command
from evaluation.shared.replay_records import canonical_candidate, expand_artifacts

CONFIG = dict(wall_seconds=5, memory_mib=256, sample_seconds=.002)


class ProcessTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)

    def test_kernel_peak_and_single_reaper(self):
        result = execute_solver([sys.executable, '-c', 'x=bytearray(50*1024**2)'], self.root / 'run', CONFIG)
        self.assertEqual(result['returncode'], 0)
        self.assertGreater(result['solver_process_peak_rss_bytes'], 50 * 1024**2)
        self.assertGreaterEqual(result['user_cpu_seconds'], 0)
        self.assertIsNone(result['termination_signal'])
        with self.assertRaises(ChildProcessError):
            os.wait4(result['pid'], os.WNOHANG)

    def test_fast_process_needs_no_sample_for_kernel_rss(self):
        # A large supervisor must not become the reported solver peak.
        allocation = bytearray(80 * 1024**2)
        result = execute_solver([shutil.which('true')], self.root / 'fast', dict(CONFIG, sample_seconds=.1))
        self.assertEqual(result['returncode'], 0)
        self.assertIsNotNone(result['solver_process_peak_rss_bytes'])
        self.assertLess(result['wall_seconds'], .1)
        self.assertLess(result['solver_process_peak_rss_bytes'], len(allocation) / 2)

    def test_timeout_and_memory_kills_keep_kernel_usage(self):
        for name, script, config, outcome in [
            ('timeout', 'import time; time.sleep(20)', dict(CONFIG, wall_seconds=.15), 'timeout'),
            ('memory', 'import time; x=bytearray(80*1024**2); time.sleep(20)', dict(CONFIG, memory_mib=40), 'memory_limit')]:
            result = execute_solver([sys.executable, '-c', script], self.root / name, config)
            self.assertEqual(result['outcome'], outcome)
            self.assertEqual(result['termination_signal'], signal.SIGKILL)
            self.assertGreater(result['solver_process_peak_rss_bytes'], 0)
            self.assertEqual(result['limit_phase'], 'solver_process')

    def test_signal_and_bad_exit_are_errors_not_unsat(self):
        result = execute_solver([sys.executable, '-c', 'import os,signal; os.kill(os.getpid(),signal.SIGTERM)'], self.root / 'signal', CONFIG)
        result = parse_solver_result(result, 'kissat_replay', self.root / 'signal')
        self.assertEqual(result['outcome'], 'error')
        self.assertEqual(result['termination_signal'], signal.SIGTERM)
        result = execute_solver(['/nonexistent/kissat'], self.root / 'missing', CONFIG)
        self.assertEqual(result['outcome'], 'error')
        self.assertIn('exec failed', result['error'])


class ArtifactTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.case = dict(id='x', family='test', expected_result='sat', parameters={})
        self.runs = []
        for repetition in (1, 2):
            folder = self.root / f'run{repetition}'
            folder.mkdir()
            (folder / 'encoding.cnf').write_text('p cnf 1 1\n1 0\n')
            self.runs.append(dict(instance=self.case, backend='sat', repetition=repetition, execution_index=repetition,
                                   artifact=folder.name, outcome='sat', representation_complete=True, representation=dict(variables=1)))
        self.manifest = dict(instances=[self.case])

    def test_canonical_dedup_and_unavailable_are_explicit(self):
        records = replay.select_artifacts(self.root, self.manifest, self.runs)
        sat, asp = records
        self.assertEqual(sat['status'], 'ready')
        self.assertEqual(len(sat['candidates']), 2)
        self.assertEqual(canonical_candidate(sat)['source_repetition'], 1)
        self.assertEqual(asp['status'], 'unavailable')
        self.assertIsNone(canonical_candidate(asp))
        self.runs[0]['outcome'] = 'timeout'
        self.assertEqual(replay.select_artifacts(self.root, self.manifest, self.runs)[0]['status'], 'ready')

    def test_hash_mismatch_blocks_artifact_but_source_decisions_do_not(self):
        (self.root / 'run2/encoding.cnf').write_text('p cnf 1 1\n-1 0\n')
        records = replay.select_artifacts(self.root, self.manifest, self.runs)
        self.assertEqual(records[0]['status'], 'artifact_hash_disagreement')
        self.assertIsNone(canonical_candidate(records[0]))
        (self.root / 'run2/encoding.cnf').write_text('p cnf 1 1\n1 0\n')
        self.runs[1]['outcome'] = 'unsat'
        self.assertEqual(replay.select_artifacts(self.root, self.manifest, self.runs)[0]['status'], 'ready')

    def test_incomplete_aspif_never_selected(self):
        path = self.root / 'run1/ground.aspif'
        path.write_text('asp 1 0 0\n1 0 1 1 0 0\n')
        self.runs.append(dict(instance=self.case, backend='asp', repetition=1, execution_index=3, artifact='run1',
                              outcome='timeout', representation_complete=True, representation=dict(ground_representation_bytes=path.stat().st_size)))
        self.assertEqual(replay.select_artifacts(self.root, self.manifest, self.runs)[1]['status'], 'unavailable')
        path.write_text('asp 1 0 0\n1 0 1 1 0 0\n0\n')
        self.assertEqual(replay.select_artifacts(self.root, self.manifest, self.runs)[1]['status'], 'ready')

    def test_label_and_repetition_disagreements_remain_eligible(self):
        artifacts = replay.select_artifacts(self.root, self.manifest, self.runs)
        rows = [dict(instance=self.case, backend='kissat_replay', repetition=i,
                     outcome='unsat' if i == 1 else 'sat', wall_seconds=.1,
                     reference_agreement='mismatch', original_agreement='mismatch') for i in (1, 2)]
        inputs = replay_analysis.analyze(rows, expand_artifacts(artifacts, [self.case]), 2)
        self.assertTrue(inputs[0]['eligible'])
        self.assertEqual(inputs[0]['observed_decision'], 'mixed')

    def test_report_requires_all_repetitions_and_keeps_unavailable(self):
        artifacts = replay.select_artifacts(self.root, self.manifest, self.runs)
        run = dict(instance=self.case, backend='kissat_replay', repetition=1, outcome='sat',
                   reference_agreement='match', original_agreement='match', wall_seconds=.1,
                   solver_process_peak_rss_bytes=2 * 1024**2, search=dict(decisions=0))
        inputs = replay_analysis.analyze([run], expand_artifacts(artifacts, [self.case]), 3)
        self.assertFalse(any(row['eligible'] for row in inputs))
        self.assertIsNone(inputs[0]['wall_seconds'])
        self.assertEqual(sum('unavailable' in row['exclusion_reasons'] for row in inputs), 1)
        inputs = replay_analysis.analyze([dict(run, repetition=i) for i in range(1, 4)], expand_artifacts(artifacts, [self.case]), 3)
        self.assertTrue(inputs[0]['eligible'])
        self.assertEqual(inputs[0]['peak_rss_mib'], 2)
        invalid = [dict(run, repetition=i, wall_seconds=float('nan') if i == 2 else .1) for i in range(1, 4)]
        inputs = replay_analysis.analyze(invalid, expand_artifacts(artifacts, [self.case]), 3)
        self.assertFalse(inputs[0]['eligible'])
        self.assertIn('invalid_total_time', inputs[0]['exclusion_reasons'])

    def test_comparison_keeps_unsolved_inputs_with_explicit_ineligibility(self):
        inputs = []
        for identity in ('complete', 'incomplete'):
            for backend in replay_analysis.BACKENDS:
                inputs.append(dict(id=identity, family='fd_split',
                    structural_group='shared', group_basis='formula_syntax', expected_result='sat', decision_label='sat',
                    backend=backend, eligible=identity == 'complete',
                    exclusion_reasons=[] if identity == 'complete' else ['missing_repetition'],
                    wall_seconds=.1 if identity == 'complete' else None, peak_rss_mib=2 if identity == 'complete' else None))
        comparisons = replay_analysis.compare_inputs(inputs)
        self.assertEqual(sum(row['eligible'] for row in comparisons), 1)
        paired = next(row for row in comparisons if row['id'] == 'incomplete')
        self.assertFalse(paired['eligible'])
        self.assertIsNone(paired['kissat_wall_seconds'])
        self.assertEqual(len(comparisons), 2)

@unittest.skipUnless(os.environ.get('RUN_SOLVER_TESTS') and shutil.which('kissat') and shutil.which('clingo') and importlib.util.find_spec('clingo'), 'set RUN_SOLVER_TESTS=1 and install solvers/clingo API')
class RealReplayTests(unittest.TestCase):
    def test_both_solvers_sat_unsat_and_suppressed_models(self):
        import clingo
        from evaluation.execution.benchmark_worker import GroundObserver
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for expected in ('sat', 'unsat'):
                cnf, aspif = root / f'{expected}.cnf', root / f'{expected}.aspif'
                cnf.write_text('p cnf 1 1\n1 0\n' if expected == 'sat' else 'p cnf 1 2\n1 0\n-1 0\n')
                control = clingo.Control()
                observer = GroundObserver(aspif)
                control.register_observer(observer, replace=False)
                control.add('base', [], '{ a }. b :- a.' if expected == 'sat' else 'a. :- a.')
                control.ground([('base', [])])
                observer.finish()
                for backend, executable, path in [('kissat_replay', shutil.which('kissat'), cnf), ('clasp_replay', shutil.which('clingo'), aspif)]:
                    artifact = root / f'{expected}_{backend}'
                    result = parse_solver_result(execute_solver(replay_command(backend, executable, path, 0), artifact, CONFIG), backend, artifact)
                    self.assertEqual(result['outcome'], expected, result)
                    self.assertGreater(result['solver_process_peak_rss_bytes'], 0)
                    if backend == 'clasp_replay':
                        raw = json.loads((artifact / 'solver.stdout').read_text())
                        self.assertFalse(any('Witnesses' in call for call in raw.get('Call', [])))
                        self.assertIsNotNone(result['search']['decisions'])
                    else:
                        self.assertNotIn('\nv ', (artifact / 'solver.stdout').read_text())


if __name__ == '__main__':
    unittest.main()
