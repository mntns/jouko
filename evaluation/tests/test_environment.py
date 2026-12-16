"""Both executable entry points reenter the same Nix environment."""
import argparse
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from evaluation import ROOT
from evaluation.execution.environment import development_python, check_dependencies


class EnvironmentTests(unittest.TestCase):
    def test_nix_reentry_preserves_subcommand_arguments_and_spaces(self):
        for stage, argv in [('run', ['--prefix', 'study', '--no-plots']),
                            ('replay', ['source with spaces', '--out', 'output with spaces'])]:
            with self.subTest(stage=stage), patch.dict(os.environ, {}, clear=True), \
                    patch('evaluation.execution.environment.shutil.which', return_value='/bin/nix'), \
                    patch('evaluation.execution.environment.os.execvpe', side_effect=RuntimeError('exec')) as execute:
                with self.assertRaisesRegex(RuntimeError, 'exec'):
                    development_python(argparse.ArgumentParser(), stage, argv)
                executable, command, env = execute.call_args.args
                self.assertEqual(executable, 'nix')
                self.assertEqual(command[:5], ['nix', 'develop', str(ROOT.parent), '--command', 'python3'])
                self.assertEqual(command[5:], ['-u', str(ROOT / '__main__.py'), stage, *argv])
                self.assertEqual(env['JOUKO_BENCHMARK_ENTERING_NIX'], '1')

    def test_existing_environment_does_not_restart(self):
        with patch.dict(os.environ, JOUKO_BENCHMARK_PYTHON='/selected/python'), \
                patch('evaluation.execution.environment.os.execvpe') as execute:
            self.assertEqual(development_python(argparse.ArgumentParser(), 'replay', []), '/selected/python')
        execute.assert_not_called()

    def test_failed_nix_entry_and_missing_nix_are_errors(self):
        for env in ({}, {'JOUKO_BENCHMARK_ENTERING_NIX': '1'}):
            with self.subTest(env=env), patch.dict(os.environ, env, clear=True), \
                    patch('evaluation.execution.environment.shutil.which', return_value=None), \
                    self.assertRaises(SystemExit):
                development_python(argparse.ArgumentParser(), 'replay', [])

    def test_replay_checks_no_clingo_api_matplotlib_or_jouko(self):
        with patch('evaluation.execution.environment.subprocess.run') as run, \
                patch('evaluation.execution.environment.shutil.which', return_value='/tool') as which:
            check_dependencies(argparse.ArgumentParser(), dict(kissat='/kissat', clingo='/clingo'), '/python')
        self.assertEqual(run.call_args.args[0], ['/python', '-c', 'print("Python dependencies ready")'])
        self.assertEqual([call.args[0] for call in which.call_args_list], ['/kissat', '/clingo', 'cc'])


if __name__ == '__main__':
    unittest.main()
