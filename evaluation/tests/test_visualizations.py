"""Analysis invariants and publication PDF checks; no benchmark pipelines run."""

import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
from evaluation.analysis.report_data import PHASES, build_analysis, phase_components, write_analysis_tables, write_visualization_index


def case(case_id='example', expected='sat', group=None, pair=None, partner=None):
    return dict(id=case_id, family='fd_split', parameters={}, expected_result=expected,
                structural_group=group or case_id, actual_domain_size=3, actual_team_width=2,
                actual_team_size=3, files=dict(formula=dict(path='f.formula', sha256='formula-sha')),
                provenance=dict(pair_id=pair, paired_case_id=partner))


def runs_for(metadata=None, sat=(20, 22, 24), asp=(10, 11, 12)):
    metadata = metadata or case()
    rows = []
    for backend, totals in [('sat', sat), ('asp', asp)]:
        for repetition, total in enumerate(totals, 1):
            times = (dict(encoding_seconds=4, representation_count_seconds=1, solver_call_seconds=99)
                     if backend == 'sat' else dict(encoding_seconds=1, loading_preparation_seconds=2,
                         grounding_seconds=2, ground_representation_seconds=1, solver_call_seconds=2))
            representation = (dict(variables=80, clauses=184, literal_occurrences=464, cnf_bytes=2000)
                              if backend == 'sat' else dict(ground_atoms=30, head_literal_occurrences=40,
                                  body_literal_occurrences=60, ground_representation_bytes=1000, aggregate_elements=10))
            rows.append(dict(instance=copy.deepcopy(metadata), backend=backend, repetition=repetition,
                             execution_index=len(rows) + 1, outcome=metadata['expected_result'], reference_agreement='match',
                             total_wall_seconds=total, pipeline_seconds=total - 1, solver_decision_seconds=2,
                             peak_rss_bytes=20 * 1024**2, timings=times, representation=representation,
                             phase='complete', search={}, artifact='unused', representation_complete=True))
    return rows


def manifest(runs, repetitions=3):
    cases = {r['instance']['id']: r['instance'] for r in runs}
    return dict(config=dict(repetitions=repetitions), instances=list(cases.values()),
                execution_order=[dict(instance_id=case_id, backend=backend, repetition=repetition) for case_id in cases for backend in ('sat', 'asp')
                                 for repetition in range(1, repetitions + 1)])


class AnalysisTests(unittest.TestCase):
    def test_mixed_reference_group_keeps_valid_pairs(self):
        rows = runs_for(case('positive', 'sat', group='source-pair')) + runs_for(case('negative', 'unsat', group='source-pair'))
        plan = manifest(rows)
        pairs = build_analysis(rows, plan)['comparisons']
        self.assertTrue(all(row['eligible'] for row in pairs))
        self.assertEqual({row['expected_result'] for row in pairs}, {'sat', 'unsat'})
        self.assertTrue(all(row['speedup'] == 2 for row in pairs))
        missing = build_analysis(rows[:-1], plan)['comparisons']
        self.assertFalse(next(row for row in missing if row['id'] == 'negative')['eligible'])

    def test_summary_includes_unstarted_inputs_and_planned_repetitions(self):
        rows = runs_for(case('started')) + runs_for(case('unstarted'))
        plan = manifest(rows)
        inputs = build_analysis(rows[:1], plan)['inputs']
        sat = [r for r in inputs if r['backend'] == 'sat']
        self.assertEqual((len(sat), sum(len(r['planned_repetitions']) for r in sat),
                          sum(r['runs'] for r in sat), sum(r['missing_runs'] for r in sat)), (2, 6, 1, 5))
        self.assertEqual(len(inputs), 4)
        self.assertTrue(all(not r['eligible'] and r['total_median_seconds'] is None for r in inputs))

    def test_speedup_uses_per_input_medians_and_correct_direction(self):
        runs = runs_for()
        data = build_analysis(runs, manifest(runs))
        self.assertEqual(data['comparisons'][0]['speedup'], 2)
        self.assertTrue(data['comparisons'][0]['eligible'])
        self.assertEqual(len(data['inputs']), 2)

    def test_failures_missing_repetitions_duplicates_and_invalid_measurements(self):
        for change in ('failure', 'missing', 'duplicate', 'invalid'):
            with self.subTest(change=change):
                runs = runs_for()
                planned = manifest(runs)
                if change == 'failure':
                    runs[0].update(outcome='timeout', reference_agreement='no_decision')
                elif change == 'missing':
                    runs.pop(0)
                elif change == 'duplicate':
                    runs.append(copy.deepcopy(runs[0]))
                else:
                    runs[0]['total_wall_seconds'] = float('nan')
                data = build_analysis(runs, planned)
                pair = data['comparisons'][0]
                self.assertFalse(pair['eligible'])
                self.assertIsNone(pair['speedup'])
                self.assertTrue(pair['exclusion_reasons'])
                # Completed encoding/representation measurements survive a
                # later failure and are not replaced by timeout duration.
                sat = next(row for row in data['inputs'] if row['backend'] == 'sat')
                self.assertEqual(sat['representation_atoms'], 80)
                self.assertEqual(sat['encoding_median_seconds'], 4)

    def test_manifest_detects_entirely_absent_backend(self):
        runs = runs_for()
        planned = manifest(runs)
        runs = [r for r in runs if r['backend'] == 'sat']
        data = build_analysis(runs, planned)
        self.assertFalse(data['comparisons'][0]['eligible'])
        asp = next(row for row in data['inputs'] if row['backend'] == 'asp')
        self.assertIn('no_runs', asp['exclusion_reasons'])

    def test_phases_reconcile_same_run_and_exclude_post_decision_stats(self):
        runs = runs_for()
        data = build_analysis(runs, manifest(runs))
        for row in data['phases']:
            self.assertEqual(row['repetition'], 2)
            self.assertAlmostEqual(sum(row[p] for p in PHASES), row['total_seconds'])
            self.assertEqual(row['startup_setup'], 1)
        sat = next(row for row in data['phases'] if row['backend'] == 'sat')
        self.assertEqual(sat['solver_to_decision'], 2)  # Not the 99-second call field.
        self.assertEqual(sat['cnf_counting'], 1)

    def test_missing_or_overlapping_phase_intervals_are_flagged(self):
        runs = runs_for()
        runs[1]['timings']['encoding_seconds'] = 100
        del runs[4]['timings']['ground_representation_seconds']
        data = build_analysis(runs, manifest(runs))
        self.assertEqual(len(data['phases']), 0)
        self.assertEqual(len(data['issues']), 2)
        self.assertTrue(data['comparisons'][0]['eligible'])  # Total measurement is independent.
        components, error = phase_components(dict(runs[0], pipeline_seconds=None))
        self.assertIsNone(components)
        self.assertIsNotNone(error)

    def test_nearest_median_ties_are_deterministic_for_even_repetitions(self):
        runs = runs_for(sat=(20, 22), asp=(10, 12))
        data = build_analysis(runs, manifest(runs, 2))
        self.assertTrue(all(row['repetition'] == 1 for row in data['phases']))

    def test_shared_formula_inputs_keep_individual_ratios(self):
        runs = (runs_for(case('a', group='class-a'), sat=(20,), asp=(10,)) +
                runs_for(case('b', group='class-a'), sat=(40,), asp=(10,)) +
                runs_for(case('c', group='class-b'), sat=(100,), asp=(10,)))
        data = build_analysis(runs, manifest(runs, 1))
        self.assertEqual([r['speedup'] for r in data['comparisons']], [2, 4, 10])
        runs[0].update(outcome='timeout', reference_agreement='no_decision')
        data = build_analysis(runs, manifest(runs, 1))
        pair = next(r for r in data['comparisons'] if r['id'] == 'a')
        self.assertFalse(pair['eligible'])
        self.assertIsNone(pair['speedup'])
        self.assertTrue(next(r for r in data['comparisons'] if r['id'] == 'b')['eligible'])

    def test_density_uses_root_width(self):
        runs = runs_for(sat=(20,), asp=(10,))
        data = build_analysis(runs, manifest(runs, 1))
        self.assertEqual(data['inputs'][0]['team_density'], 1 / 3)  # 3 / 3^2, not max-node width.

    def test_standard_library_only_cli_outputs_flat_tables_without_plots(self):
        runs = runs_for(sat=(20,), asp=(10,))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            from evaluation.shared.records import compact_pipeline_record
            (root / 'results.jsonl').write_text(''.join(json.dumps(compact_pipeline_record(r)) + '\n' for r in runs))
            (root / 'manifest.json').write_text(json.dumps(dict(manifest(runs, 1), schema_version=3, experiment='pipeline')))
            process = subprocess.run([sys.executable, '-S', str(ROOT / '__main__.py'), 'report', str(root), '--no-plots'],
                                     capture_output=True, text=True)
            self.assertEqual(process.returncode, 0, process.stderr)
            output = root / 'report'
            self.assertTrue((output / 'inputs.csv').is_file())
            self.assertTrue((output / 'VISUALIZATIONS.md').is_file())
            self.assertFalse(list(output.glob('*.png')))
            self.assertFalse(list(output.glob('*.pdf')))
            self.assertFalse((output / 'dense_comparison.csv').exists())
            self.assertFalse((output / 'dense_comparison.json').exists())
            self.assertFalse(any(p.is_dir() for p in output.iterdir()))
            self.assertEqual({p.name for p in output.glob('*.csv')},
                             {'inputs.csv', 'comparisons.csv', 'phases.csv'})
            self.assertFalse(list(output.glob('*.json')))


@unittest.skipUnless(importlib.util.find_spec('matplotlib'), 'requires matplotlib')
class RenderingTests(unittest.TestCase):
    def test_log_tick_labels_are_sparse_and_constant_axes_are_explicit(self):
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        from evaluation.analysis.plot_common import configure_axis
        fig, axes = plt.subplots(1, 2, figsize=(11, 4))
        try:
            axes[0].scatter([.0001, .0002, .002], [1, 2, 3])
            configure_axis(axes[0], 'x', [.0001, .0002, .002])
            axes[1].scatter([123456], [1])
            configure_axis(axes[1], 'x', [123456])
            fig.canvas.draw()
            low, high = axes[0].get_xlim()
            boxes = [tick.label1.get_window_extent() for tick in axes[0].xaxis.get_major_ticks()
                     if low <= tick.get_loc() <= high]
            self.assertTrue(all(a.x1 < b.x0 for a, b in zip(boxes, boxes[1:])))
            self.assertEqual(list(axes[1].get_xticks()), [123456])
            configure_axis(axes[1], 'x', [0, .0001])
            self.assertEqual(axes[1].get_xscale(), 'symlog')
        finally:
            plt.close(fig)

    def test_paired_axes_use_common_range_before_selecting_ticks(self):
        import matplotlib.pyplot as plt
        from evaluation.analysis.plot_common import shared_scales
        fig, ax = plt.subplots(figsize=(5, 4))
        try:
            shared_scales([ax], [.03, .9], [.047, .048, .049])
            self.assertEqual(ax.get_xlim(), ax.get_ylim())
            self.assertEqual(list(ax.get_xticks()), list(ax.get_yticks()))
            fig.canvas.draw()
            low, high = ax.get_ylim()
            ticks = [tick for tick in ax.yaxis.get_major_ticks() if low <= tick.get_loc() <= high]
            boxes = [tick.label1.get_window_extent() for tick in ticks]
            self.assertTrue(all(a.y1 < b.y0 for a, b in zip(boxes, boxes[1:])))
        finally:
            plt.close(fig)

    def test_only_three_publication_pdfs_are_rendered(self):
        from evaluation.analysis.family_phases import make_family_phases
        from evaluation.analysis.publication_plots import make_publication_plots
        runs = runs_for()
        data = build_analysis(runs, manifest(runs))
        data['comparisons'][0].update(
            replay_eligible=True, replay_kissat_peak_rss_mib=2,
            replay_clasp_peak_rss_mib=3, replay_kissat_wall_seconds=.01,
            replay_clasp_wall_seconds=.02)
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            figures = make_family_phases(data, output) + make_publication_plots(data, output)
            expected = {'family_phase_percent.pdf', 'study_performance.pdf',
                        'study_representation_atoms.pdf'}
            self.assertEqual({row['file'] for row in figures}, expected)
            self.assertEqual({p.name for p in output.glob('*.pdf')}, expected)
            self.assertFalse(list(output.glob('*.png')))
            for name in expected:
                self.assertTrue((output / name).read_bytes().startswith(b'%PDF'))
            write_visualization_index(output, figures, data, True)
            index = (output / 'VISUALIZATIONS.md').read_text()
            self.assertTrue(all(name in index for name in expected))

    def test_phase_percentages_have_equal_input_weight(self):
        from evaluation.analysis.family_phases import make_family_phases
        import csv
        runs = runs_for(case('a'), sat=(20,), asp=(10,))
        runs += runs_for(case('b'), sat=(40,), asp=(10,))
        data = build_analysis(runs, manifest(runs, 1))
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            make_family_phases(data, output)
            with (output / 'family_phase_percent.csv').open() as stream:
                rows = list(csv.DictReader(stream))
            sat = next(row for row in rows if row['backend'] == 'sat')
            self.assertEqual(int(sat['inputs']), 2)
            self.assertAlmostEqual(float(sat['encoding']), (100 * 4 / 20 + 100 * 4 / 40) / 2)
            self.assertAlmostEqual(sum(float(sat[p]) for p in PHASES), 100)

    def test_figures_without_replay_and_empty_analysis(self):
        from evaluation.analysis.family_phases import make_family_phases
        from evaluation.analysis.publication_plots import make_publication_plots
        runs = runs_for()
        data = build_analysis(runs, manifest(runs))
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            self.assertEqual(len(make_publication_plots(data, output)), 2)
            empty = build_analysis([], dict(instances=[], config=dict(repetitions=1)))
            self.assertEqual(make_publication_plots(empty, output), [])
            self.assertEqual(make_family_phases(empty, output), [])


if __name__ == '__main__':
    unittest.main()
