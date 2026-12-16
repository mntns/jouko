"""Single-manifest pilot persistence, recovery, and generator validation."""
import copy
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from evaluation import ROOT
from evaluation.inputs.generate import selected_sizes
from evaluation.inputs.generators.workloads import default_design, PILOT_SEEDS
from evaluation.inputs.pilot import main, read_observations, screen
from evaluation.shared.common import digest


class PilotManifestTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.out = self.root / 'custom-pilot'
        self.design = default_design()
        config = next(c for c in self.design['configurations'] if c['family'] == 'uniprot_fd_cover')
        config.update(min_size=2, start_size=2, max_size=2)
        self.design['configurations'] = [config]
        self.design_path = self.root / 'design.json'
        self.design_path.write_text(json.dumps(self.design))
        self.source = self.root / 'source.csv'
        shutil.copyfile(ROOT / 'source/uniprot.csv', self.source)
        self.executable = self.root / 'jouko'
        self.executable.write_text('fake executable identity')
        self.executable.chmod(0o755)
        self.calls = []

    def execute(self, config, size, seed, backend, *args):
        self.calls.append((config['id'], size, seed, backend))
        return dict(configuration_id=config['id'], size=size, seed=seed, backend=backend,
                    outcome='sat', total_wall_seconds=.1, peak_rss_bytes=1024)

    def invoke(self, execute=None, resume=False):
        argv = ['pilot', '--design', str(self.design_path), '--source', str(self.source),
                '--jouko', str(self.executable), '--out', str(self.out)]
        if resume:
            argv.append('--resume')
        with patch.object(sys, 'argv', argv), patch('evaluation.inputs.pilot.run_job', side_effect=execute or self.execute):
            main()

    def test_interruption_resume_and_complete_resume_use_one_manifest(self):
        def interrupt(*args):
            if len(self.calls) == 2:
                raise KeyboardInterrupt
            return self.execute(*args)
        with self.assertRaises(KeyboardInterrupt):
            self.invoke(interrupt)
        saved = json.loads((self.out / 'manifest.json').read_text())
        self.assertEqual(saved['status'], 'incomplete')
        self.assertEqual(len(read_observations(self.out / 'observations.jsonl', self.design, PILOT_SEEDS)), 2)
        self.invoke(resume=True)
        self.assertEqual(len(self.calls), 6)
        self.assertEqual(len(set(self.calls)), 6)
        saved = json.loads((self.out / 'manifest.json').read_text())
        self.assertEqual(saved['schema_version'], 1)
        self.assertEqual(saved['version'], 'bounded-adaptive/2')
        self.assertEqual(saved['status'], 'complete')
        self.assertEqual(saved['source_sha256'], digest(self.source))
        self.assertEqual(selected_sizes(self.design, saved), {self.design['configurations'][0]['id']: [2]})
        self.assertNotIn('observations', saved['configurations'][0])
        self.assertNotIn('largest_passing_size', saved['configurations'][0])
        before = (self.out / 'observations.jsonl').read_bytes()
        self.invoke(resume=True)
        self.assertEqual(len(self.calls), 6)
        self.assertEqual((self.out / 'observations.jsonl').read_bytes(), before)
        self.assertEqual({p.name for p in self.out.iterdir()}, {'manifest.json', 'observations.jsonl', 'runs'})

    def test_resume_rejects_changed_identities_without_writes(self):
        self.invoke()
        original = (self.out / 'manifest.json').read_bytes()
        observations = (self.out / 'observations.jsonl').read_bytes()
        for kind in ('design', 'source', 'executable', 'harness', 'schedule', 'schema'):
            with self.subTest(kind=kind):
                design_bytes, source_bytes = self.design_path.read_bytes(), self.source.read_bytes()
                executable_bytes = self.executable.read_bytes()
                saved = json.loads(original)
                if kind == 'design':
                    design = copy.deepcopy(self.design)
                    design['pilot']['max_search_sizes'] += 1
                    self.design_path.write_text(json.dumps(design))
                elif kind == 'source':
                    self.source.write_bytes(source_bytes + b'\n')
                elif kind == 'executable':
                    self.executable.write_bytes(executable_bytes + b'\n')
                elif kind == 'harness':
                    saved['code_sha256'] = {}
                elif kind == 'schedule':
                    saved['version'] = 'bounded-adaptive/1'
                else:
                    saved['schema_version'] = True
                if kind in ('harness', 'schedule', 'schema'):
                    (self.out / 'manifest.json').write_text(json.dumps(saved))
                before = (self.out / 'manifest.json').read_bytes()
                with self.assertRaises(SystemExit):
                    self.invoke(resume=True)
                self.assertEqual((self.out / 'manifest.json').read_bytes(), before)
                self.assertEqual((self.out / 'observations.jsonl').read_bytes(), observations)
                self.assertEqual(len(self.calls), 6)
                self.design_path.write_bytes(design_bytes)
                self.source.write_bytes(source_bytes)
                self.executable.write_bytes(executable_bytes)
                (self.out / 'manifest.json').write_bytes(original)

    def test_jsonl_is_authoritative_when_manifest_checkpoint_is_stale(self):
        self.invoke()
        saved = json.loads((self.out / 'manifest.json').read_text())
        saved.update(status='incomplete', configurations=[])
        (self.out / 'manifest.json').write_text(json.dumps(saved))
        self.invoke(resume=True)
        self.assertEqual(len(self.calls), 6)
        self.assertEqual(json.loads((self.out / 'manifest.json').read_text())['status'], 'complete')

    def test_generation_rejects_duplicate_decisions_nonpassing_sizes_and_retired_schema(self):
        summary = screen(self.design, PILOT_SEEDS, {}, self.execute, lambda *args: None)
        for kind in ('duplicate', 'nonpassing', 'bounds', 'schema', 'old'):
            saved = copy.deepcopy(summary)
            if kind == 'duplicate':
                saved['configurations'].append(copy.deepcopy(saved['configurations'][0]))
            elif kind == 'nonpassing':
                saved['configurations'][0]['tested_sizes'][0]['status'] = 'resource_failure'
            elif kind == 'bounds':
                saved['configurations'][0]['selected_size'] = 3
            elif kind == 'schema':
                saved['schema_version'] = True
            else:
                saved.pop('schema_version')
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                selected_sizes(self.design, saved)


if __name__ == '__main__':
    unittest.main()
