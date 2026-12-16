"""Shared Nix entry and dependency checks for executable evaluation stages."""
import os
import shutil
import subprocess
import sys

from evaluation import ROOT, command


def development_python(parser, stage, argv=None):
    """Enter Nix with the same subcommand unless already in the development shell."""
    if not os.environ.get('JOUKO_BENCHMARK_PYTHON'):
        if os.environ.get('JOUKO_BENCHMARK_ENTERING_NIX') == '1':
            parser.error('The Nix shell did not provide JOUKO_BENCHMARK_PYTHON. Check flake.nix.')
        if not shutil.which('nix'):
            parser.error('Nix is required. Run this command from the repository development shell.')
        invocation = ['nix', 'develop', str(ROOT.parent), '--command',
                      *command('python3', stage, *(sys.argv[1:] if argv is None else argv))]
        os.execvpe('nix', invocation, dict(os.environ, JOUKO_BENCHMARK_ENTERING_NIX='1'))
    return os.environ['JOUKO_BENCHMARK_PYTHON']


def check_dependencies(parser, config, python, *, imports=()):
    subprocess.run([python, '-c', '; '.join([*(f'import {name}' for name in imports),
                                           'print("Python dependencies ready")'])], check=True)
    for name in ('kissat', 'clingo', 'cc'):
        executable = config.get(name, name)
        if not shutil.which(executable):
            parser.error(f'Missing executable: {executable}')
