#!/usr/bin/env python3
"""Run pipelines, isolated solver replay, and a unified study report in Nix."""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

from evaluation import ROOT, command
from .environment import development_python, check_dependencies


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--suite-dir', type=Path, help='Directory containing manifest.json (default: evaluation/dataset)')
    parser.add_argument('--results-dir', type=Path, default=ROOT / 'results', help='Parent directory for results')
    parser.add_argument('--prefix', default='study', help='Output directory name (default: study)')
    parser.add_argument('--config', type=Path, help='Saved settings; command-line options take precedence')
    parser.add_argument('--jouko', help='Use this Jouko executable instead of building one')
    for flag, kind in [('repetitions', int),
                       ('sample-seconds', float), ('order-seed', int), ('solver-seed', int)]:
        parser.add_argument('--' + flag, type=kind)
    parser.add_argument('--no-plots', action='store_true', help='Write reports without plots or matplotlib')
    parser.add_argument('--resume', action='store_true', help='Continue the saved pipeline/replay execution plans')
    parser.add_argument('--check', action='store_true', help='Check selected dependencies only')
    parser.add_argument('--dry-run', action='store_true', help='Show inputs, run count, limits, and output paths without executing the benchmark')
    args = parser.parse_args(argv)
    explicit_suite = args.suite_dir is not None
    args.suite_dir = args.suite_dir or ROOT / 'dataset'
    if args.resume and not args.config:
        saved = args.results_dir / args.prefix / 'manifest.json'
        if saved.is_file():
            args.config = saved
            if not explicit_suite:
                metadata = json.loads(saved.read_text())
                dataset = metadata['dataset']
                args.suite_dir = (saved.parent / dataset.get('current_path', dataset['path'])).resolve().parent
    if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._-]*', args.prefix):
        parser.error('Prefix must be a simple name using letters, numbers, dots, underscores or hyphens.')
    # Main studies default to three repetitions; explicit settings
    # override saved config, which otherwise overrides these mode defaults.
    from .benchmark import DEFAULTS
    from .config import resolve_config
    defaults = dict(DEFAULTS)
    defaults['repetitions'] = 3
    try:
        args.settings = resolve_config(defaults, args.config, vars(args))
    except ValueError as error:
        parser.error(str(error))
    return parser, args


def plan(args):
    manifest = args.suite_dir / 'manifest.json'
    cases = json.loads(manifest.read_text())['inputs']
    if not cases or len({c['id'] for c in cases}) != len(cases):
        raise ValueError(f'Manifest selection must be nonempty with unique IDs: {manifest}')
    return dict(
        mode='pipeline',
        manifest=str(manifest),
        output=str(args.results_dir / args.prefix),
        inputs=len(cases),
        repetitions=args.settings['repetitions'],
        timed_runs=len(cases) * 2 * args.settings['repetitions'],
        replay_runs_up_to=len(cases) * 2 * args.settings['repetitions'],
        limits={key: args.settings[key] for key in ('wall_seconds', 'memory_mib')},
    )


def logged(command, log, append=False):
    with log.open('a' if append else 'x') as stream:
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) as process:
            for line in process.stdout:
                print(line, end='', flush=True)
                stream.write(line)
                stream.flush()
            code = process.wait()
    if code:
        raise subprocess.CalledProcessError(code, command)


def print_plan(args, selection):
    print(f"Inputs:      {selection['inputs']}\n"
          f"Pipelines:   SAT + ASP\n"
          f"Repetitions: {selection['repetitions']}\n"
          f"Timed runs:  {selection['timed_runs']}\n"
          f"Cutoff:      60s / 4096 MiB\n"
          f"Manifest:    {selection['manifest']}\n"
          f"Output:      {selection['output']}")
    print(f"Replay runs: up to {selection['replay_runs_up_to']} (completed representations, after pipelines)")


def prepare_jouko(parser, args):
    """Find the requested Jouko executable or build it with Stack."""
    jouko = args.jouko
    if not jouko and args.config:
        jouko = args.settings['jouko']
    if not jouko:
        stack = ['stack', '--stack-yaml', str(ROOT.parent / 'stack.yaml')]
        subprocess.run([*stack, 'build'], check=True)
        install = subprocess.check_output([*stack, 'path', '--local-install-root'], text=True).strip()
        jouko = str(Path(install) / 'bin/jouko-exe')
    if not shutil.which(jouko):
        parser.error(f'Jouko executable not found or not executable: {jouko}')
    return jouko


def run_commands(args, python, selection, output, jouko):
    """Build the measurement and report commands with the resolved settings."""
    forwarded = []
    if args.config:
        forwarded += ['--config', str(args.config)]
    for key in ('repetitions', 'sample_seconds', 'order_seed', 'solver_seed'):
        forwarded += ['--' + key.replace('_', '-'), str(args.settings[key])]
    if args.resume:
        forwarded.append('--resume')
    invocation = command(python, 'benchmark', *forwarded, '--jouko', jouko,
                         '--manifest', selection['manifest'], '--order', 'random', '--out', str(output))
    report_command = command(python, 'report', output)
    if args.no_plots:
        report_command.append('--no-plots')
    return invocation, report_command


def main(argv=None):
    parser, args = parse_args(argv)
    if args.dry_run:
        print_plan(args, plan(args))
        return 0

    python = development_python(parser, 'run', argv)
    check_dependencies(parser, args.settings, python,
                       imports=['clingo', *([] if args.no_plots else ['matplotlib'])])
    if args.check:
        print(f'Benchmark environment ready ({python}).')
        return 0

    output = args.results_dir / args.prefix
    log = Path(str(output) + '.log')
    if (output.exists() or log.exists()) and not args.resume:
        parser.error(f'Output already exists: {output} (or its .log). Choose a new --prefix.')
    selection = plan(args)
    jouko = prepare_jouko(parser, args)
    invocation, report_command = run_commands(args, python, selection, output, jouko)
    args.results_dir.mkdir(parents=True, exist_ok=True)
    logged(invocation, log, append=args.resume)
    # Replay derives its settings and identities from the saved pipeline.
    logged(command(python, 'replay', output), log, append=True)
    logged(report_command, log, append=True)
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode)
    except (OSError, ValueError, KeyError) as error:
        print(f'Launcher: {error}', file=sys.stderr)
        sys.exit(2)
