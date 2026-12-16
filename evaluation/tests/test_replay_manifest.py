"""Replay persistence, source identities, crash recovery, and relocation."""
import copy
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from evaluation.execution import replay
from evaluation.shared.common import digest
from evaluation.shared.records import load_run
from evaluation.shared.replay_records import canonical_candidate
from evaluation.analysis.replay_analysis import load_analysis


class ReplayManifestTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / 'study'
        self.source.mkdir()
        self.out = self.source / 'replay'
        self.tool = self.root / 'solver'
        self.tool.write_text('#!/bin/sh\nprintf "test-version\\n"\n')
        self.tool.chmod(0o755)
        self.case = dict(id='x', family='fd_split', parameters={}, expected_result='sat',
                         actual_domain_size=2, actual_team_size=1, actual_team_width=1)
        jobs, rows = [], []
        for backend in ('sat', 'asp'):
            for repetition in (1, 2):
                index = len(jobs) + 1
                directory = self.source / 'runs' / f'{backend}_{repetition}'
                directory.mkdir(parents=True)
                name = 'encoding.cnf' if backend == 'sat' else 'ground.aspif'
                directory.joinpath(name).write_text('p cnf 1 1\n1 0\n' if backend == 'sat' else 'asp 1 0 0\n0\n')
                jobs.append(dict(instance_id='x', backend=backend, repetition=repetition))
                rows.append(dict(jobs[-1], execution_index=index, schema_version=3,
                                 artifact=str(directory.relative_to(self.source)),
                                 representation_complete=True, outcome='sat',
                                 total_wall_seconds=.1, pipeline_seconds=.08,
                                 representation={}, timings={}, search={}, peak_rss_bytes=1024))
        metadata = dict(experiment='pipeline', schema_version=3, instances=[self.case], execution_order=jobs,
                        config=dict(repetitions=2, solver_seed=0, order_seed=16, kissat=str(self.tool)),
                        kissat_sha256=digest(self.tool), clingo_version='test-version')
        (self.source / 'manifest.json').write_text(json.dumps(metadata))
        (self.source / 'results.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
        self.calls, self.builds = [], []

    def build(self, directory):
        self.builds.append(str(directory))
        helper = Path(directory) / 'replay-exec'
        helper.write_text('fake native helper')
        return str(helper)

    def run_one(self, record, artifact, config, source):
        self.calls.append(artifact.name)
        artifact.mkdir()
        (artifact / 'solver.stderr').write_text('retained diagnostic')
        return dict(instance_id=record['instance_id'], backend=record['backend'], outcome='sat', phase='complete',
                    limit_phase=None, returncode=10, termination_signal=None,
                    wall_seconds=.01, user_cpu_seconds=.002, system_cpu_seconds=.001,
                    solver_process_peak_rss_bytes=4096, sampled_peak_rss_bytes=0,
                    rss_samples=0, max_observed_sample_gap_seconds=.001,
                    search=dict(decisions=3, conflicts=1, propagations=None, restarts=0),
                    command=['not persisted'], pid=123, helper_pid=124, solver_statistics={'unused': True})

    def invoke(self, *args, execute=None, defaults=False):
        argv = ['replay', str(self.source)]
        if not defaults:
            argv += ['--out', str(self.out), '--kissat', str(self.tool), '--clingo', str(self.tool),
                     '--repetitions', '2', '--order-seed', '17']
        argv += args
        with patch.object(sys, 'argv', argv), patch.object(replay, 'build_helper', side_effect=self.build), \
                patch.object(replay, 'run_one', side_effect=execute or self.run_one), \
                patch.dict(os.environ, JOUKO_BENCHMARK_PYTHON=sys.executable):
            replay.main()

    def test_interruption_complete_resume_and_single_manifest(self):
        def interrupt(*args):
            if len(self.calls) == 2:
                raise KeyboardInterrupt
            return self.run_one(*args)
        with self.assertRaises(KeyboardInterrupt):
            self.invoke(execute=interrupt)
        self.assertEqual(len((self.out / 'results.jsonl').read_text().splitlines()), 2)
        self.invoke('--resume')
        self.assertEqual(len(set(self.calls)), 4)
        self.assertEqual(len(self.builds), 1)
        manifest_path = self.out / 'manifest.json'
        metadata, rows = load_run(self.out)
        self.assertEqual(len(rows), 4)
        saved = json.loads(manifest_path.read_text())
        self.assertNotIn('instances', saved)
        self.assertEqual(saved['schema_version'], 4)
        self.assertEqual(saved['source']['path'], '..')
        self.assertEqual({p.name for p in self.out.iterdir()}, {'manifest.json', 'results.jsonl', 'runs', 'replay-exec'})
        for row in rows:
            commit = json.loads((self.out / row['artifact'] / 'result.json').read_text())
            self.assertEqual(commit, {k: v for k, v in row.items() if k != 'instance'})
            for key in ('command', 'pid', 'helper_pid', 'solver_statistics', 'representation',
                        'source_representation_sha256', 'source_representation_bytes', 'sample_seconds'):
                self.assertNotIn(key, commit)
            self.assertEqual(commit['solver_process_peak_rss_bytes'], 4096)
            self.assertEqual(commit['sampled_peak_rss_bytes'], 0)
        before = manifest_path.read_bytes(), (self.out / 'results.jsonl').read_bytes()
        self.invoke('--resume')
        self.assertEqual((manifest_path.read_bytes(), (self.out / 'results.jsonl').read_bytes()), before)
        self.assertEqual(len(self.calls), 4)

    def test_standalone_is_self_contained_and_can_be_adopted_and_relocated(self):
        self.out = self.root / 'standalone'
        self.invoke()
        saved = json.loads((self.out / 'manifest.json').read_text())
        self.assertEqual(saved['instances'], [self.case])
        self.assertNotIn('type_label', saved['instances'][0])
        original_analysis = load_analysis(self.out)
        # Standalone analysis needs its compact descriptors, not live source files.
        original_source = self.source
        offline = self.root / 'offline-source'
        self.source.rename(offline)
        self.assertEqual(load_analysis(self.out), original_analysis)
        offline.rename(original_source)
        argv = ['replay', str(self.source), '--adopt-replay', str(self.out)]
        with patch.object(sys, 'argv', argv):
            replay.main()
        self.assertFalse(self.out.exists())
        self.out = self.source / 'replay'
        adopted = json.loads((self.out / 'manifest.json').read_text())
        self.assertNotIn('instances', adopted)
        self.assertEqual(adopted['source']['path'], '..')
        relocated = self.root / 'relocated-study'
        self.source.rename(relocated)
        self.source, self.out = relocated, relocated / 'replay'
        self.assertEqual(load_analysis(self.out), original_analysis)
        metadata, source_rows = load_run(self.source)
        artifacts = replay.select_artifacts(self.source, metadata, source_rows)
        self.assertTrue(all(not Path(c['path']).is_absolute() for r in artifacts for c in r['candidates']))
        self.invoke('--resume')
        self.assertEqual(len(self.calls), 4)

    def test_rejects_changed_settings_source_encodings_executables_helper_harness_and_plan(self):
        self.invoke()
        manifest_path = self.out / 'manifest.json'
        original = manifest_path.read_bytes()
        results = (self.out / 'results.jsonl').read_bytes()
        encoding = self.source / 'runs/sat_1/encoding.cnf'
        for kind in ('settings', 'source', 'encoding', 'executable', 'helper', 'harness', 'schedule', 'schema'):
            with self.subTest(kind=kind):
                paths = [self.source / 'manifest.json', encoding, self.tool, self.out / 'replay-exec']
                before = {p: p.read_bytes() for p in paths}
                extra = []
                changed = json.loads(original)
                if kind == 'settings':
                    extra = ['--solver-seed', '1']
                elif kind == 'source':
                    paths[0].write_bytes(before[paths[0]] + b'\n')
                elif kind == 'encoding':
                    encoding.write_text('p cnf 1 1\n-1 0\n')
                elif kind == 'executable':
                    self.tool.write_bytes(before[self.tool] + b'# changed\n')
                elif kind == 'helper':
                    paths[-1].write_text('different helper')
                elif kind == 'harness':
                    changed['harness_sha256'] = {}
                elif kind == 'schedule':
                    changed['execution_order'].reverse()
                else:
                    changed['schema_version'] = 2
                if kind in ('harness', 'schedule', 'schema'):
                    manifest_path.write_text(json.dumps(changed))
                metadata_before = manifest_path.read_bytes()
                with self.assertRaises(SystemExit):
                    self.invoke('--resume', *extra)
                self.assertEqual(manifest_path.read_bytes(), metadata_before)
                self.assertEqual((self.out / 'results.jsonl').read_bytes(), results)
                self.assertEqual(len(self.calls), 4)
                for path, data in before.items():
                    path.write_bytes(data)
                manifest_path.write_bytes(original)

    def test_commit_partial_line_and_uncommitted_attempt_recovery(self):
        self.invoke()
        path = self.out / 'results.jsonl'
        saved = [json.loads(s) for s in path.read_text().splitlines()]
        path.write_text('')
        self.invoke('--resume')
        self.assertEqual([json.loads(s) for s in path.read_text().splitlines()], saved)
        self.assertEqual(len(self.calls), 4)
        partial = path.read_bytes() + b'{"partial":'
        path.write_bytes(partial)
        self.invoke('--resume')
        self.assertEqual([json.loads(s) for s in path.read_text().splitlines()], saved)
        self.assertEqual((self.out / 'interrupted_results.jsonl').read_bytes(), partial)
        missing = saved[0]
        artifact = self.out / missing['artifact']
        (artifact / 'result.json').unlink()
        path.write_text(''.join(json.dumps(r) + '\n' for r in saved[1:]))
        self.invoke('--resume')
        self.assertEqual(len(self.calls), 5)
        self.assertEqual((self.out / 'interrupted' / artifact.name / 'solver.stderr').read_text(), 'retained diagnostic')

    def test_conflicting_commit_is_not_appended(self):
        self.invoke()
        path = self.out / 'results.jsonl'
        row = json.loads(path.read_text().splitlines()[0])
        (self.out / row['artifact'] / 'result.json').write_text(json.dumps(dict(row, instance_id='wrong')))
        path.write_text('')
        with self.assertRaises(ValueError):
            self.invoke('--resume')
        self.assertEqual(path.read_bytes(), b'')
        self.assertEqual(len(self.calls), 4)

    def test_inventory_rejects_duplicates_disagreement_canonical_and_escaping_paths(self):
        self.out = self.root / 'standalone'
        self.invoke()
        path = self.out / 'manifest.json'
        original = json.loads(path.read_text())
        for kind in ('duplicate', 'hash', 'canonical', 'absolute', 'escape', 'repetition', 'unknown_input'):
            with self.subTest(kind=kind):
                metadata = copy.deepcopy(original)
                record = metadata['artifacts'][0]
                if kind == 'duplicate':
                    metadata['artifacts'].append(copy.deepcopy(record))
                elif kind == 'hash':
                    record['candidates'][1]['sha256'] = 'f' * 64
                elif kind == 'canonical':
                    record['canonical_repetition'] = 99
                elif kind == 'absolute':
                    record['candidates'][0]['path'] = '/outside/file'
                elif kind == 'escape':
                    record['candidates'][0]['path'] = '../outside/file'
                elif kind == 'repetition':
                    record['candidates'][1]['source_repetition'] = record['candidates'][0]['source_repetition']
                else:
                    record['instance_id'] = 'unknown'
                path.write_text(json.dumps(metadata))
                with self.assertRaises(ValueError):
                    load_run(self.out)

    def test_run_one_rechecks_hash_before_starting_measurement(self):
        metadata, rows = load_run(self.source)
        record = replay.select_artifacts(self.source, metadata, rows)[0]
        path = self.source / canonical_candidate(record)['path']
        path.write_text('changed')
        with patch.object(replay, 'execute_solver') as execute, self.assertRaisesRegex(ValueError, 'representation changed'):
            replay.run_one(record, self.root / 'not-created', {}, self.source)
        execute.assert_not_called()
        self.assertFalse((self.root / 'not-created').exists())

    def test_replay_reads_manifest_settings_on_resume_without_dependencies(self):
        self.out = self.root / 'isolated'
        self.invoke()
        output = io.StringIO()
        with contextlib.redirect_stdout(output), patch.object(replay, 'development_python') as environment:
            replay.main([str(self.source), '--out', str(self.out), '--resume', '--dry-run'])
        environment.assert_not_called()
        plan = json.loads(output.getvalue())
        self.assertEqual(plan['repetitions'], 2)
        self.assertEqual(plan['order_seed'], 17)

    def test_resume_reuses_saved_only_selection_and_rejects_a_changed_selection(self):
        source_manifest = self.source / 'manifest.json'
        metadata = json.loads(source_manifest.read_text())
        metadata['instances'].append(dict(self.case, id='unselected'))
        source_manifest.write_text(json.dumps(metadata))
        self.invoke('--only', 'x')
        before = (self.out / 'manifest.json').read_bytes(), (self.out / 'results.jsonl').read_bytes()
        self.invoke('--resume')
        self.assertEqual(len(self.calls), 4)
        with self.assertRaises(SystemExit):
            self.invoke('--resume', '--only', 'unselected')
        self.assertEqual(((self.out / 'manifest.json').read_bytes(), (self.out / 'results.jsonl').read_bytes()), before)

    def test_completed_resume_after_pruning_commits_diagnostics_and_helper(self):
        self.invoke()
        metadata, rows = load_run(self.out)
        before = (self.out / 'manifest.json').read_bytes(), (self.out / 'results.jsonl').read_bytes()
        for row in rows:
            artifact = self.out / row['artifact']
            (artifact / 'result.json').unlink()
            (artifact / 'solver.stderr').unlink()
            artifact.rmdir()
        (self.out / 'replay-exec').unlink()
        self.invoke('--resume')
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(len(self.builds), 1)
        self.assertEqual(((self.out / 'manifest.json').read_bytes(), (self.out / 'results.jsonl').read_bytes()), before)
        self.assertEqual(len(load_run(self.out)[1]), 4)

    def test_missing_helper_rejects_incomplete_or_partial_aggregate_without_repair(self):
        self.invoke()
        (self.out / 'replay-exec').unlink()
        path = self.out / 'results.jsonl'
        original = path.read_bytes()
        for data in (b'', b'\n'.join(original.splitlines()[:-1]) + b'\n',
                     original + b'{"partial":'):
            with self.subTest(data_length=len(data)):
                path.write_bytes(data)
                with self.assertRaises((SystemExit, ValueError)):
                    self.invoke('--resume')
                self.assertEqual(path.read_bytes(), data)
                self.assertFalse((self.out / 'interrupted_results.jsonl').exists())
                self.assertEqual(len(self.calls), 4)
                self.assertEqual(len(self.builds), 1)

    def test_resource_limit_row_is_complete_without_helper_or_commit(self):
        self.invoke()
        path = self.out / 'results.jsonl'
        rows = [json.loads(s) for s in path.read_text().splitlines()]
        rows[0].update(outcome='timeout', phase='solver_process', limit_phase='solver_process')
        path.write_text(''.join(json.dumps(r) + '\n' for r in rows))
        for row in rows:
            (self.out / row['artifact'] / 'result.json').unlink()
        (self.out / 'replay-exec').unlink()
        before = path.read_bytes()
        self.invoke('--resume')
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(len(self.builds), 1)
        self.assertEqual(path.read_bytes(), before)
        self.assertTrue((self.out / rows[0]['artifact'] / 'solver.stderr').is_file())

    def test_default_study_replay_derives_settings_and_automatically_resumes(self):
        self.invoke('--clingo', str(self.tool), defaults=True)
        metadata = json.loads((self.out / 'manifest.json').read_text())
        self.assertNotIn('instances', metadata)
        self.assertEqual(metadata['config']['repetitions'], 2)
        self.assertEqual(metadata['config']['solver_seed'], 0)
        self.assertEqual(metadata['config']['order_seed'], 17)
        self.assertEqual(metadata['config']['sample_seconds'], .001)
        before = (self.out / 'manifest.json').read_bytes(), (self.out / 'results.jsonl').read_bytes()
        self.invoke(defaults=True)
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(len(self.builds), 1)
        self.assertEqual(((self.out / 'manifest.json').read_bytes(), (self.out / 'results.jsonl').read_bytes()), before)

    def test_dry_run_needs_no_dependencies_and_writes_nothing(self):
        output = io.StringIO()
        before = {p: p.read_bytes() for p in self.source.rglob('*') if p.is_file()}
        with contextlib.redirect_stdout(output), patch.object(replay, 'development_python') as environment, \
                patch.object(replay, 'check_dependencies') as dependencies:
            replay.main([str(self.source), '--dry-run', '--clingo', '/unavailable/clingo'])
        environment.assert_not_called()
        dependencies.assert_not_called()
        plan = json.loads(output.getvalue())
        self.assertEqual(plan['output'], str(self.out))
        self.assertEqual(plan['timed_runs'], 4)
        self.assertEqual(plan['available_representations'], 2)
        self.assertEqual(plan['order_seed'], 17)
        self.assertTrue(plan['integrated'])
        self.assertFalse(self.out.exists())
        self.assertEqual({p: p.read_bytes() for p in self.source.rglob('*') if p.is_file()}, before)

    def test_standalone_dry_run_respects_overrides_and_only_selection(self):
        output = io.StringIO()
        standalone = self.root / 'separate experiment'
        with contextlib.redirect_stdout(output):
            replay.main([str(self.source), '--out', str(standalone), '--dry-run',
                         '--repetitions', '5', '--solver-seed', '3', '--order-seed', '42', '--only', 'x'])
        plan = json.loads(output.getvalue())
        self.assertEqual(plan['timed_runs'], 10)
        self.assertEqual(plan['solver_seed'], 3)
        self.assertEqual(plan['order_seed'], 42)
        self.assertFalse(plan['integrated'])
        self.assertFalse(standalone.exists())

    def test_study_replay_rejects_incomplete_source_without_repair(self):
        path = self.source / 'results.jsonl'
        original = path.read_bytes()
        for data in (b'', b'\n'.join(original.splitlines()[:-1]) + b'\n', original + b'{"partial":'):
            with self.subTest(data_length=len(data)):
                path.write_bytes(data)
                with patch.object(replay, 'development_python') as environment, self.assertRaises((SystemExit, ValueError)):
                    replay.main([str(self.source), '--dry-run'])
                environment.assert_not_called()
                self.assertEqual(path.read_bytes(), data)
                self.assertFalse((self.source / 'interrupted_results.jsonl').exists())
                self.assertFalse(self.out.exists())

    def test_study_replay_rejects_mismatched_solver_identities(self):
        path = self.source / 'manifest.json'
        original = path.read_bytes()
        for key in ('kissat_sha256', 'clingo_version'):
            with self.subTest(key=key):
                metadata = json.loads(original)
                metadata[key] = 'different'
                path.write_text(json.dumps(metadata))
                with self.assertRaises(SystemExit):
                    self.invoke('--clingo', str(self.tool), defaults=True)
                self.assertFalse(self.out.exists())
                self.assertFalse(self.calls)
                self.assertFalse(self.builds)
                path.write_bytes(original)

    def test_check_dependencies_skips_representations_and_measurements(self):
        with patch.object(replay, 'select_artifacts') as selection:
            self.invoke('--check')
        selection.assert_not_called()
        self.assertFalse(self.out.exists())
        self.assertFalse(self.calls)
        self.assertFalse(self.builds)

    def test_adoption_dry_run_and_rejection_are_dependency_free_and_nonmutating(self):
        self.out = self.root / 'standalone'
        self.invoke()
        manifest_path = self.out / 'manifest.json'
        original = manifest_path.read_bytes()
        output = io.StringIO()
        with contextlib.redirect_stdout(output), patch.object(replay, 'development_python') as environment:
            replay.main([str(self.source), '--adopt-replay', str(self.out), '--dry-run'])
        environment.assert_not_called()
        self.assertEqual(json.loads(output.getvalue())['mode'], 'adopt')
        self.assertEqual(manifest_path.read_bytes(), original)
        self.assertFalse((self.source / 'replay').exists())
        for kind in ('source_hash', 'descriptor', 'existing_target'):
            with self.subTest(kind=kind):
                changed = json.loads(original)
                if kind == 'source_hash':
                    changed['source']['manifest_sha256'] = '0' * 64
                elif kind == 'descriptor':
                    changed['instances'][0]['expected_result'] = 'unsat'
                else:
                    (self.source / 'replay').mkdir()
                manifest_path.write_text(json.dumps(changed))
                before = manifest_path.read_bytes()
                with patch.object(replay, 'development_python') as environment, self.assertRaises(SystemExit):
                    replay.main([str(self.source), '--adopt-replay', str(self.out)])
                environment.assert_not_called()
                self.assertEqual(manifest_path.read_bytes(), before)
                self.assertFalse((self.out / 'manifest.adopt.tmp').exists())
                if kind == 'existing_target':
                    (self.source / 'replay').rmdir()
                manifest_path.write_bytes(original)

    def test_adoption_rejects_execution_options(self):
        for extra in (['--out', 'other'], ['--resume'], ['--check'], ['--only', 'x'],
                      ['--config', 'settings.json'], ['--solver-seed', '1']):
            with self.subTest(extra=extra), self.assertRaises(SystemExit):
                replay.parse_args([str(self.source), '--adopt-replay', 'standalone', *extra])

    def test_standalone_existing_output_requires_resume(self):
        self.out = self.root / 'standalone'
        self.invoke()
        before = (self.out / 'manifest.json').read_bytes(), (self.out / 'results.jsonl').read_bytes()
        with self.assertRaises(SystemExit):
            self.invoke()
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(((self.out / 'manifest.json').read_bytes(), (self.out / 'results.jsonl').read_bytes()), before)


if __name__ == '__main__':
    unittest.main()
