"""Exercise launcher orchestration with stub tools, without starting benchmarks."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'run_benchmark.sh'


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.trace = self.root / 'trace.jsonl'
        self.python = self.root / 'benchmark-python'
        self.python.write_text(f'#!{sys.executable}\n' + '''import json, os, pathlib, sys
args = sys.argv[1:]
with open(os.environ['LAUNCHER_TRACE'], 'a') as trace:
    trace.write(json.dumps(args) + '\\n')
if '-c' in args:
    sys.exit(0)
if args[2] == 'replay':
    pathlib.Path(args[3], 'replay').mkdir()
elif args[2] == 'benchmark':
    output = pathlib.Path(args[args.index('--out') + 1])
    output.mkdir()
    if os.environ.get('FAIL_RUN'):
        sys.exit(9)
else:
    pathlib.Path(args[3], 'report').mkdir()
''')
        self.python.chmod(0o755)
        self.jouko = self.root / 'jouko-exe'
        self.jouko.write_text('#!/bin/sh\nexit 0\n')
        self.jouko.chmod(0o755)
        kissat = self.root / 'kissat'
        kissat.write_text('#!/bin/sh\nprintf "test-kissat\\n"\n')
        kissat.chmod(0o755)
        for name in ('clingo', 'cc'):
            tool = self.root / name
            tool.write_text('#!/bin/sh\nexit 0\n')
            tool.chmod(0o755)
        self.env = dict(os.environ, JOUKO_BENCHMARK_PYTHON=str(self.python),
                        LAUNCHER_TRACE=str(self.trace), PATH=str(self.root) + os.pathsep + os.environ['PATH'])
        self.suite = self.root / 'suite'
        self.suite.mkdir()
        (self.suite / 'manifest.json').write_text(json.dumps(
            dict(semantics='lax', generation={}, inputs=[{'id': 'sample'}])))

    def launch(self, *args, **env):
        return subprocess.run(['bash', str(SCRIPT), '--jouko', str(self.jouko),
                               '--results-dir', 'results with spaces', '--suite-dir', str(self.suite), *args], cwd=self.root,
                              env=dict(self.env, **env), capture_output=True, text=True)

    def calls(self):
        return [json.loads(line) for line in self.trace.read_text().splitlines()]

    def test_main_run_generates_report(self):
        process = self.launch('--no-plots')
        self.assertEqual(process.returncode, 0, process.stderr)
        calls = self.calls()[1:]  # Dependency check comes first.
        self.assertEqual(len(calls), 3)
        benchmark, replay, report = calls
        self.assertEqual(replay[2], 'replay')
        self.assertEqual(replay[3], benchmark[benchmark.index('--out') + 1])
        self.assertNotIn('--config', replay)
        self.assertEqual(benchmark[2], 'benchmark')
        self.assertTrue(benchmark[benchmark.index('--manifest') + 1].endswith('/suite/manifest.json'))
        self.assertEqual(benchmark[benchmark.index('--repetitions') + 1], '3')
        self.assertEqual(benchmark[benchmark.index('--order') + 1], 'random')
        self.assertIn('--no-plots', report)
        self.assertTrue((self.root / 'results with spaces/study/report').is_dir())

    def test_single_repetition_and_environment_check(self):
        process = self.launch('--repetitions', '1', '--prefix', 'smoke')
        self.assertEqual(process.returncode, 0, process.stderr)
        command = self.calls()[1]
        self.assertEqual(command[command.index('--repetitions') + 1], '1')
        self.assertEqual(command[command.index('--order') + 1], 'random')
        self.assertTrue(command[command.index('--manifest') + 1].endswith('/suite/manifest.json'))
        process = self.launch('--check')
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(len(self.calls()), 5)  # Check only, no extra pipelines.

    def test_preflight_preserves_outputs(self):
        target = self.root / 'results with spaces' / 'study'
        target.mkdir(parents=True)
        process = self.launch()
        self.assertNotEqual(process.returncode, 0)
        self.assertIn('Output already exists', process.stderr)
        self.assertEqual(len(self.calls()), 1)

    def test_failure_stops_report(self):
        process = self.launch(FAIL_RUN='1')
        self.assertEqual(process.returncode, 9, process.stderr)
        self.assertEqual(len(self.calls()), 2)
        self.assertFalse((self.root / 'results with spaces/study/report').exists())

    def test_replay_mode_is_not_a_run_option(self):
        process = self.launch('--replay-from', 'source with spaces', '--dry-run')
        self.assertNotEqual(process.returncode, 0)
        self.assertIn('unrecognized arguments: --replay-from', process.stderr)
        self.assertFalse(self.trace.exists())

    def test_custom_suite(self):
        suite = self.root / 'custom inputs'
        suite.mkdir()
        (suite / 'manifest.json').write_text(json.dumps(
            dict(semantics='lax', generation={}, inputs=[{'id': 'sample'}])))
        process = self.launch('--suite-dir', 'custom inputs', '--repetitions', '1', '--prefix', 'custom')
        self.assertEqual(process.returncode, 0, process.stderr)
        command = self.calls()[1]
        self.assertEqual(command[command.index('--manifest') + 1], 'custom inputs/manifest.json')
        self.assertEqual(len(self.calls()), 4)

    def test_default_is_main_and_dry_run_needs_no_dependencies(self):
        process = self.launch()
        self.assertEqual(process.returncode, 0, process.stderr)
        command = self.calls()[1]
        self.assertEqual(command[command.index('--repetitions') + 1], '3')
        self.assertTrue(command[command.index('--manifest') + 1].endswith('/manifest.json'))
        before = self.calls()
        process = self.launch('--dry-run', JOUKO_BENCHMARK_PYTHON='missing-python')
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertIn('Inputs:      1', process.stdout)
        self.assertIn('Timed runs:  6', process.stdout)
        self.assertIn('Pipelines:   SAT + ASP', process.stdout)
        self.assertNotIn('sample', process.stdout)
        self.assertEqual(self.calls(), before)

    def test_saved_settings_and_explicit_overrides(self):
        config = self.root / 'settings.json'
        config.write_text(json.dumps(dict(repetitions=2)))
        process = self.launch('--dry-run', '--config', str(config), '--repetitions', '4')
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertIn('Repetitions: 4', process.stdout)
        self.assertIn('Cutoff:      60s / 4096 MiB', process.stdout)
        self.assertFalse(self.trace.exists())

    def test_cutoff_overrides_are_rejected(self):
        config = self.root / 'settings.json'
        for settings in (dict(wall_seconds=7), dict(memory_mib=128)):
            config.write_text(json.dumps(settings))
            process = self.launch('--dry-run', '--config', str(config))
            self.assertNotEqual(process.returncode, 0)
            self.assertIn('fixed at 60 seconds / 4096 MiB', process.stderr)
        for option in ('--backends', '--wall-seconds', '--memory-mib'):
            self.assertNotEqual(self.launch('--dry-run', option, '1').returncode, 0)


if __name__ == '__main__':
    unittest.main()
