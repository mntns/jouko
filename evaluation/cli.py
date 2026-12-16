"""Single entry point for evaluation stages; stage imports are lazy."""
import argparse
import runpy
import sys

COMMANDS = {
    'run': ('execution.launch', 'Run pipelines, replay, and the unified report'),
    'pilot': ('inputs.pilot', 'Calibrate workload sizes'),
    'generate': ('inputs.generate', 'Generate a suite of inputs'),
    'validate': ('inputs.validate', 'Validate a generated suite'),
    'benchmark': ('execution.benchmark', 'Measure pipelines only'),
    'replay': ('execution.replay', 'Run or adopt solver replay for a study'),
    'report': ('analysis.report', 'Write study tables and publication PDFs'),
}


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest='command', required=True)
    for name, (_, help_text) in COMMANDS.items():
        subparsers.add_parser(name, help=help_text, add_help=False)
    if not args or args[0] not in COMMANDS:
        parser.parse_args(args)
        return
    stage, *stage_args = args
    previous = sys.argv
    try:
        sys.argv = [f'{parser.prog} {stage}', *stage_args]
        runpy.run_module(f'evaluation.{COMMANDS[stage][0]}', run_name='__main__')
    finally:
        sys.argv = previous
