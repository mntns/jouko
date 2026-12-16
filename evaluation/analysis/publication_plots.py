"""Publication PDFs for matched-input performance and representation atoms."""
from evaluation.shared.measurements import finite
from .plot_common import empty, family_colors, paired_points, shared_scales
from evaluation.shared.type_names import TYPE_NAMES


def make_publication_plots(analysis, output):
    import matplotlib
    matplotlib.use('Agg')

    if not analysis['inputs']:
        return []
    colors = family_colors(analysis)
    replay = [dict(family=row['family'], sat=row['replay_kissat_peak_rss_mib'],
                   asp=row['replay_clasp_peak_rss_mib']) for row in analysis['comparisons']
              if row.get('replay_eligible') and finite(row.get('replay_kissat_peak_rss_mib'), True)
              and finite(row.get('replay_clasp_peak_rss_mib'), True)]
    replay_runtime = [dict(family=row['family'], sat=row['replay_kissat_wall_seconds'],
                           asp=row['replay_clasp_wall_seconds']) for row in analysis['comparisons']
                      if row.get('replay_eligible') and finite(row.get('replay_kissat_wall_seconds'), True)
                      and finite(row.get('replay_clasp_wall_seconds'), True)]
    panels = [
        ('(a) Total pipeline runtime', paired_points(analysis, 'total_median_seconds'),
         'SAT total time (s)', 'ASP total time (s)'),
        ('(b) Pipeline peak memory', paired_points(analysis, 'peak_rss_mib'),
         'SAT sampled peak RSS (MiB)', 'ASP sampled peak RSS (MiB)'),
        ('(c) Isolated solver-process runtime', replay_runtime,
         'Kissat launch-to-completion time (s)', 'Clasp launch-to-completion time (s)'),
        ('(d) Isolated solver peak memory', replay,
         'Kissat kernel peak RSS (MiB)', 'Clasp kernel peak RSS (MiB)'),
        ('(e) Representation atoms', paired_points(analysis, 'representation_atoms', eligible=False),
         'CNF variables', 'ASP ground atom IDs'),
    ]
    return make_paper_figures(panels, colors, output)


def make_paper_figures(panels, colors, output):
    """Render at 160 mm text width, preserving physical font sizes in PDF."""
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch

    figures = []
    handles = [Patch(color=color, label=TYPE_NAMES.get(family, family))
               for family, color in colors.items()]
    with plt.rc_context({'font.size': 9, 'axes.labelsize': 9, 'axes.titlesize': 10,
                         'xtick.labelsize': 8, 'ytick.labelsize': 8,
                         'legend.fontsize': 8, 'legend.title_fontsize': 9,
                         'pdf.fonttype': 42}):
        for stem, selected, title in (
                ('study_performance', panels[:4], 'Pipeline and isolated solver performance'),
                ('study_representation_atoms', panels[4:], 'Representation atoms')):
            performance = len(selected) == 4
            fig, axes = plt.subplots(2 if performance else 1, 2 if performance else 1,
                                     figsize=(160 / 25.4, (190 if performance else 95) / 25.4),
                                     squeeze=False)
            for index, (ax, (_, points, xlabel, ylabel)) in enumerate(zip(axes.flat, selected)):
                for family, color in colors.items():
                    rows = [row for row in points if row['family'] == family]
                    if rows:
                        ax.scatter([row['sat'] for row in rows], [row['asp'] for row in rows],
                                   color=color, s=9, alpha=.5, edgecolors='none')
                shared_scales([ax], [row['sat'] for row in points],
                               [row['asp'] for row in points])
                ax.set_box_aspect(1)
                if performance:
                    subtitle = ('(a) Pipeline runtime', '(b) Pipeline peak RSS',
                                '(c) Isolated solver runtime', '(d) Isolated solver peak RSS')[index]
                    if index == 2:
                        xlabel, ylabel = 'Kissat process time (s)', 'Clasp process time (s)'
                    elif index == 3:
                        xlabel, ylabel = 'Kissat peak RSS (MiB)', 'Clasp peak RSS (MiB)'
                    ax.set_title(subtitle)
                ax.set(xlabel=xlabel, ylabel=ylabel)
                if not points:
                    empty(ax)
            if performance:
                fig.legend(handles=handles, title='Instance families', loc='lower center',
                           bbox_to_anchor=(.5, .012), ncol=3, frameon=False,
                           columnspacing=1.1, handlelength=1.1, labelspacing=.5)
                fig.tight_layout(rect=(0, .19, 1, 1), pad=.6, h_pad=1.5, w_pad=1)
            else:
                ax.legend(handles=handles, title='Instance families', loc='center left',
                          bbox_to_anchor=(1.03, .5), frameon=False,
                          handlelength=1.1, labelspacing=.7, borderaxespad=0)
                fig.tight_layout(pad=.6)
            # Do not use bbox_inches='tight': preserve the requested physical width.
            fig.savefig(output / f'{stem}.pdf')
            plt.close(fig)
            figures.append(dict(file=f'{stem}.pdf', title=title, view='overlay',
                                description='Print-ready figure at 160 mm width, with 9 pt axis labels '
                                            'and 8 pt tick labels. Paired per-input measurements; '
                                            'isolated runtime includes loading through process completion.',
                                 data='inputs.csv; comparisons.csv'))
    return figures
