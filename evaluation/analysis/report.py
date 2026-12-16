#!/usr/bin/env python3
"""Write per-input supporting tables and the three publication figures."""
import argparse
from pathlib import Path

from .report_data import build_analysis, write_analysis_tables, write_visualization_index
from .study_report import integrate_replay
from evaluation.shared.records import load_run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    parser.add_argument('--no-plots', action='store_true')
    args = parser.parse_args()
    manifest, results = load_run(args.run)
    analysis = build_analysis(results, manifest)
    integrate_replay(args.run, analysis)
    output = args.run / 'report'
    output.mkdir(exist_ok=True)
    write_analysis_tables(output, analysis)
    figures = []
    if not args.no_plots:
        from .publication_plots import make_publication_plots
        from .family_phases import make_family_phases
        figures = make_family_phases(analysis, output) + make_publication_plots(analysis, output)
    write_visualization_index(output, figures, analysis, not args.no_plots)
    print(output)


if __name__ == '__main__':
    main()
