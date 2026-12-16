"""Unified reports join replay measurements without changing pipeline semantics."""
import json
from pathlib import Path
import tempfile
import unittest

from test_visualizations import build_analysis, case, manifest, runs_for
from evaluation.shared.common import digest
from evaluation.shared.records import compact_pipeline_record
from evaluation.analysis.study_report import integrate_replay


class StudyReportTests(unittest.TestCase):
    def test_joined_measurements_and_provenance_check(self):
        runs = runs_for(case(), sat=(20,), asp=(10,))
        plan = dict(manifest(runs, 1), schema_version=3, experiment='pipeline')
        analysis = build_analysis(runs, plan)
        with tempfile.TemporaryDirectory() as directory:
            study = Path(directory) / 'study'
            study.mkdir()
            replay = study / 'replay'
            replay.mkdir()
            (study / 'manifest.json').write_text(json.dumps(plan))
            (study / 'results.jsonl').write_text(''.join(json.dumps(compact_pipeline_record(row)) + '\n' for row in runs))
            artifacts = [dict(instance_id='example', backend=backend, status='ready', canonical_repetition=1,
                              candidates=[dict(path=f'runs/{i}/representation', bytes=100, sha256='0' * 64,
                                               source_repetition=1, source_execution_index=i)],
                              incomplete_artifacts=[])
                         for i, backend in enumerate(('kissat_replay', 'clasp_replay'), 1)]
            metadata = dict(experiment='solver_replay', schema_version=4, artifacts=artifacts,
                            config=dict(repetitions=1), source=dict(path='..',
                            manifest_sha256=digest(study / 'manifest.json'),
                            results_sha256=digest(study / 'results.jsonl')))
            (replay / 'manifest.json').write_text(json.dumps(metadata))
            replay_runs = [dict(schema_version=4, instance_id='example', backend=backend, repetition=1, execution_index=i,
                                outcome='sat', wall_seconds=.1 * i, solver_process_peak_rss_bytes=i * 1024**2)
                           for i, backend in enumerate(('kissat_replay', 'clasp_replay'), 1)]
            (replay / 'results.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in replay_runs))
            self.assertEqual(integrate_replay(study, analysis), [])
            sat = next(row for row in analysis['inputs'] if row['backend'] == 'sat')
            self.assertEqual(sat['total_median_seconds'], 20)
            self.assertEqual(sat['replay_process_median_seconds'], .1)
            self.assertEqual(sat['replay_kernel_peak_rss_mib'], 1)
            self.assertTrue(sat['replay_eligible'])
            self.assertEqual(analysis['comparisons'][0]['speedup'], 2)
            self.assertEqual(analysis['comparisons'][0]['replay_speedup'], .5)
            self.assertFalse((study / 'report').exists())
            self.assertFalse((replay / 'report').exists())
            relocated = Path(directory) / 'relocated-study'
            study.rename(relocated)
            study = relocated
            joined = build_analysis(runs, plan)
            self.assertEqual(integrate_replay(study, joined), [])
            self.assertEqual(joined, analysis)
            (study / 'results.jsonl').write_text('changed')
            with self.assertRaisesRegex(ValueError, 'source results'):
                integrate_replay(study, analysis)
