"""Pipeline schema, solver-free execution, recovery, and relocation."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from evaluation.execution import benchmark, launch, replay
from evaluation.execution.resume import completed_jobs
from evaluation.inputs.generate import export_cases
from evaluation.inputs.generators.workloads import default_design, make_case
from evaluation.shared.common import digest
from evaluation.shared.records import load_run
from evaluation.analysis.report_data import build_analysis
from evaluation.shared.replay_records import canonical_candidate


class PipelineManifestTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.suite = self.root / 'dataset'
        config = default_design()['configurations'][0]
        export_cases([make_case(config, config['min_size'], 10001)], self.suite)
        self.out = self.root / 'study'
        self.tool = self.root / 'tool'
        self.tool.write_text('#!/bin/sh\nprintf "test-version\\n"\n')
        self.tool.chmod(0o755)
        self.calls = []

    def supervise(self, request, config):
        self.calls.append(request['backend'])
        artifact = Path(request['artifact'])
        artifact.mkdir()
        if request['backend'] == 'sat':
            (artifact / 'encoding.cnf').write_text('p cnf 1 1\n1 0\n')
            times = dict(encoding_seconds=.01, representation_count_seconds=.01, solver_call_seconds=.02)
            representation = dict(variables=1, clauses=1, literal_occurrences=1, cnf_bytes=14)
        else:
            (artifact / 'ground.aspif').write_text('asp 1 0 0\n0\n')
            times = dict(encoding_seconds=.01, loading_preparation_seconds=.01, grounding_seconds=.01,
                         ground_representation_seconds=.01, solver_call_seconds=.01)
            representation = dict(ground_atoms=0, ground_representation_bytes=12)
        return dict(outcome='sat', phase='complete', total_wall_seconds=.07, pipeline_seconds=.06,
                    supervised_elapsed_seconds=.08, solver_decision_seconds=.02, timings=times,
                    peak_rss_bytes=1024, phase_peak_rss_bytes={'solver_call_seconds': 512},
                    rss_samples=3, max_observed_sample_gap_seconds=.01,
                    representation=representation, representation_complete=True, search={'decisions': 1},
                    worker_returncode=0, compiler_command=['not', 'persisted'], decision_monotonic=100,
                    solver_statistics={'unused': 'not persisted'})

    def invoke(self, *args):
        argv = ['benchmark', '--manifest', str(self.suite / 'manifest.json'), '--out', str(self.out),
                '--jouko', str(self.tool), '--kissat', str(self.tool), '--repetitions', '1', *args]
        with patch.object(sys, 'argv', argv), patch.object(benchmark, 'supervise', side_effect=self.supervise), \
                patch.dict(sys.modules, clingo=SimpleNamespace(__version__='test-clingo')):
            benchmark.main()

    def test_fresh_resume_relocation_and_compact_analysis(self):
        self.invoke()
        manifest, results = load_run(self.out)
        self.assertEqual(len(results), 2)
        self.assertEqual(manifest['dataset']['sha256'], digest(self.suite / 'manifest.json'))
        self.assertEqual(manifest['solver_options']['asp'], ['--models=1', '--parallel-mode=1', '--stats=2'])
        self.assertFalse(any('--seed' in option for options in manifest['solver_options'].values() for option in options))
        self.assertEqual((self.out / manifest['dataset']['path']).resolve(), self.suite / 'manifest.json')
        self.assertFalse((self.out / 'config.json').exists())
        self.assertFalse((self.out / 'run_manifest.json').exists())
        descriptor = json.loads((self.out / 'manifest.json').read_text())['instances'][0]
        self.assertNotIn('type_label', descriptor)
        self.assertNotIn('structural_group', descriptor)
        for line in (self.out / 'results.jsonl').read_text().splitlines():
            saved = json.loads(line)
            self.assertEqual(saved['schema_version'], 3)
            for name in ('instance', 'compiler_command', 'decision_monotonic', 'solver_statistics',
                         'solver_seed', 'sample_seconds', 'memory_measurement'):
                self.assertNotIn(name, saved)
            commit = json.loads((self.out / saved['artifact'] / 'result.json').read_text())
            self.assertEqual(commit, saved)
        self.invoke('--resume', '--config', str(self.out / 'manifest.json'))
        self.assertEqual(len(self.calls), 2)
        analysis = build_analysis(results, manifest)
        relocated = self.root / 'relocated-study'
        self.out.rename(relocated)
        new_manifest, new_results = load_run(relocated)
        self.assertEqual(build_analysis(new_results, new_manifest), analysis)
        artifacts = replay.select_artifacts(relocated, new_manifest, new_results)
        self.assertTrue(all(row['status'] == 'ready' for row in artifacts))
        self.assertTrue(all((relocated / canonical_candidate(row)['path']).is_relative_to(relocated) for row in artifacts))

    def test_resume_rejects_changed_settings_inputs_executables_and_harness(self):
        self.invoke()
        before = (self.out / 'results.jsonl').read_bytes()
        metadata = (self.out / 'manifest.json').read_bytes()
        for kind in ('settings', 'input', 'dataset', 'executable', 'harness', 'schedule'):
            with self.subTest(kind=kind):
                original_dataset = (self.suite / 'manifest.json').read_bytes()
                formula = self.suite / json.loads(original_dataset)['inputs'][0]['files']['formula']['path']
                original_formula, original_tool = formula.read_bytes(), self.tool.read_bytes()
                extra = []
                if kind == 'settings':
                    extra = ['--repetitions', '2']
                elif kind == 'input':
                    formula.write_bytes(original_formula + b'\n')
                elif kind == 'dataset':
                    (self.suite / 'manifest.json').write_bytes(original_dataset + b'\n')
                elif kind == 'executable':
                    self.tool.write_bytes(original_tool + b'# changed\n')
                else:
                    saved = json.loads(metadata)
                    if kind == 'harness':
                        saved['harness_sha256'] = {}
                    else:
                        saved['execution_order'].reverse()
                    (self.out / 'manifest.json').write_text(json.dumps(saved))
                with self.assertRaises(SystemExit):
                    self.invoke('--resume', *extra)
                self.assertEqual((self.out / 'results.jsonl').read_bytes(), before)
                self.assertEqual(len(self.calls), 2)
                (self.suite / 'manifest.json').write_bytes(original_dataset)
                formula.write_bytes(original_formula)
                self.tool.write_bytes(original_tool)
                (self.out / 'manifest.json').write_bytes(metadata)

    def test_commit_recovery_partial_lines_and_conflicting_commit_rejection(self):
        self.invoke('--pilot-backend', 'sat')
        path = self.out / 'results.jsonl'
        original = path.read_bytes()
        path.write_text('')
        self.invoke('--pilot-backend', 'sat', '--resume')
        self.assertEqual(json.loads(path.read_text()), json.loads(original))
        self.assertEqual(self.calls, ['sat'])
        path.write_bytes(original + b'{"partial":')
        self.invoke('--pilot-backend', 'sat', '--resume')
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual((self.out / 'interrupted_results.jsonl').read_bytes(), original + b'{"partial":')
        saved = json.loads(original)
        commit = self.out / saved['artifact'] / 'result.json'
        commit.write_text(json.dumps(dict(saved, instance_id='wrong')))
        path.write_text('')
        with self.assertRaisesRegex(ValueError, 'execution plan'):
            self.invoke('--pilot-backend', 'sat', '--resume')
        self.assertEqual(path.read_bytes(), b'')
        self.assertEqual(self.calls, ['sat'])

    def test_uncommitted_attempt_and_representation_are_preserved(self):
        self.invoke('--pilot-backend', 'sat')
        saved = json.loads((self.out / 'results.jsonl').read_text())
        artifact = self.out / saved['artifact']
        (artifact / 'result.json').unlink()
        (artifact / 'unique.stderr').write_text('diagnostic')
        original_encoding = (artifact / 'encoding.cnf').read_bytes()
        (self.out / 'results.jsonl').write_text('')
        self.invoke('--pilot-backend', 'sat', '--resume')
        archived = self.out / 'interrupted' / artifact.name
        self.assertEqual((archived / 'encoding.cnf').read_bytes(), original_encoding)
        self.assertEqual((archived / 'unique.stderr').read_text(), 'diagnostic')
        self.assertEqual(self.calls, ['sat', 'sat'])

    def test_recovery_rejects_wrong_schema_completion_type_and_artifact(self):
        self.invoke('--pilot-backend', 'sat')
        path = self.out / 'results.jsonl'
        saved = json.loads(path.read_text())
        commit = self.out / saved['artifact'] / 'result.json'
        for change in (dict(schema_version=2), dict(representation_complete='yes'), dict(artifact='runs/other')):
            with self.subTest(change=change):
                path.write_text('')
                commit.write_text(json.dumps(dict(saved, **change)))
                with self.assertRaises(ValueError):
                    self.invoke('--pilot-backend', 'sat', '--resume')
                self.assertEqual(path.read_bytes(), b'')
                self.assertEqual(self.calls, ['sat'])

    def test_launcher_resumes_settings_from_manifest_and_respects_explicit_suite(self):
        self.invoke()
        _, args = launch.parse_args(['--resume', '--results-dir', str(self.root), '--dry-run'])
        self.assertEqual(args.config, self.out / 'manifest.json')
        self.assertEqual(args.suite_dir, self.suite)
        self.assertEqual(args.settings['repetitions'], 1)
        _, explicit = launch.parse_args(['--resume', '--results-dir', str(self.root),
                                        '--suite-dir', '/other/dataset', '--repetitions', '2'])
        self.assertEqual(explicit.suite_dir, Path('/other/dataset'))
        self.assertEqual(explicit.settings['repetitions'], 2)

    def test_retired_pipeline_storage_is_not_loaded_as_replay(self):
        self.out.mkdir()
        (self.out / 'run_manifest.json').write_text(json.dumps(dict(schema_version=2, instances=[])))
        (self.out / 'results.jsonl').write_text('')
        with self.assertRaises(ValueError):
            load_run(self.out)

    def test_completion_must_be_explicit_and_never_inferred_from_counts(self):
        self.invoke('--pilot-backend', 'sat')
        manifest, rows = load_run(self.out)
        row = rows[0]
        row['representation_complete'] = False
        self.assertEqual(replay.select_artifacts(self.out, manifest, rows)[0]['status'], 'unavailable')
        del row['representation_complete']
        with self.assertRaisesRegex(ValueError, 'representation_complete'):
            replay.select_artifacts(self.out, manifest, rows)

    def test_duplicate_prefix_with_partial_line_is_not_rewritten(self):
        self.invoke('--pilot-backend', 'sat')
        manifest, _ = load_run(self.out)
        path = self.out / 'results.jsonl'
        bad = path.read_bytes() * 2 + b'{"partial":'
        path.write_bytes(bad)
        with self.assertRaises(ValueError):
            completed_jobs(self.out, manifest['execution_order'], schema_version=3)
        self.assertEqual(path.read_bytes(), bad)
        self.assertFalse((self.out / 'interrupted_results.jsonl').exists())

    def test_completed_resume_and_replay_selection_without_recovery_commits(self):
        self.invoke()
        manifest, rows = load_run(self.out)
        analysis = build_analysis(rows, manifest)
        before = (self.out / 'manifest.json').read_bytes(), (self.out / 'results.jsonl').read_bytes()
        representations = replay.select_artifacts(self.out, manifest, rows)
        for row in rows:
            (self.out / row['artifact'] / 'result.json').unlink()
        self.invoke('--resume')
        metadata, results = load_run(self.out)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(build_analysis(results, metadata), analysis)
        self.assertEqual(replay.select_artifacts(self.out, metadata, results), representations)
        self.assertEqual(((self.out / 'manifest.json').read_bytes(), (self.out / 'results.jsonl').read_bytes()), before)

    def test_read_only_completion_check_never_repairs_a_partial_line(self):
        self.invoke()
        manifest, _ = load_run(self.out)
        path = self.out / 'results.jsonl'
        original = path.read_bytes()
        self.assertEqual(completed_jobs(self.out, manifest['execution_order'], schema_version=3, repair=False), {1, 2})
        path.write_bytes(original + b'{"partial":')
        with self.assertRaisesRegex(ValueError, 'durably complete'):
            completed_jobs(self.out, manifest['execution_order'], schema_version=3, repair=False)
        self.assertEqual(path.read_bytes(), original + b'{"partial":')
        self.assertFalse((self.out / 'interrupted_results.jsonl').exists())

    def test_committed_resource_failure_without_commit_is_not_retried(self):
        self.invoke('--pilot-backend', 'sat')
        path = self.out / 'results.jsonl'
        row = json.loads(path.read_text())
        row.update(outcome='memory_limit', phase='encoding_seconds', representation_complete=False)
        path.write_text(json.dumps(row) + '\n')
        artifact = self.out / row['artifact']
        (artifact / 'result.json').unlink()
        (artifact / 'worker.stderr').write_text('retained failure diagnostic')
        before = path.read_bytes()
        encoding = (artifact / 'encoding.cnf').read_bytes()
        self.invoke('--pilot-backend', 'sat', '--resume')
        self.assertEqual(self.calls, ['sat'])
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual((artifact / 'encoding.cnf').read_bytes(), encoding)
        self.assertEqual((artifact / 'worker.stderr').read_text(), 'retained failure diagnostic')


if __name__ == '__main__':
    unittest.main()
