"""Interrupted writes must not duplicate measurements or discard artifacts."""
import io
import json
from pathlib import Path
import tempfile
import unittest
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from evaluation.execution.resume import completed_jobs, prepare_attempt


class ResumeTests(unittest.TestCase):
    def test_partial_record_recovery_and_saved_result(self):
        job = dict(instance_id='x', backend='sat', repetition=1)
        row = dict(job, execution_index=1, outcome='sat')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / 'results.jsonl'
            path.write_text(json.dumps(row) + '\n{"partial":')
            self.assertEqual(completed_jobs(root, [job]), {1})
            self.assertTrue((root / 'interrupted_results.jsonl').exists())
            artifact = root / 'runs/x'
            artifact.mkdir(parents=True)
            (artifact / 'result.json').write_text(json.dumps(row))
            stream = io.StringIO()
            self.assertTrue(prepare_attempt(artifact, root, stream, job, 1))
            self.assertEqual(json.loads(stream.getvalue()), row)

    def test_incomplete_attempt_is_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            artifact = root / 'runs/x'
            artifact.mkdir(parents=True)
            (artifact / 'solver.stdout').write_text('partial output')
            self.assertFalse(prepare_attempt(artifact, root, io.StringIO(), dict(instance_id='x', backend='sat', repetition=1), 1))
            self.assertFalse(artifact.exists())
            self.assertEqual((root / 'interrupted/x/solver.stdout').read_text(), 'partial output')

    def test_duplicate_result_is_rejected(self):
        job = dict(instance_id='x', backend='sat', repetition=1)
        row = dict(job, execution_index=1)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'results.jsonl').write_text((json.dumps(row) + '\n') * 2)
            with self.assertRaises(ValueError):
                completed_jobs(root, [job])

    def test_complete_record_without_newline_is_safe_to_append(self):
        job = dict(instance_id='x', backend='sat', repetition=1)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / 'results.jsonl'
            path.write_text(json.dumps(dict(job, execution_index=1)))
            self.assertEqual(completed_jobs(root, [job]), {1})
            self.assertTrue(path.read_bytes().endswith(b'\n'))
