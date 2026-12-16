"""Publication PDF of mean phase percentages by instance family."""
from statistics import mean

from evaluation.shared.common import write_csv
from .report_data import PHASES, PHASE_LABELS
from evaluation.shared.type_names import TYPE_NAMES


def make_family_phases(analysis, output):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.ticker import PercentFormatter

    phases = analysis['phases']
    if not phases:
        return []
    families = sorted({row['family'] for row in phases})
    rows = []
    for family in families:
        for backend in ('sat', 'asp'):
            selected = [row for row in phases if row['family'] == family and row['backend'] == backend]
            if selected:
                rows.append(dict(family=family, backend=backend, inputs=len(selected),
                                 **{phase: mean(100 * row[phase] / row['total_seconds']
                                                for row in selected) for phase in PHASES}))
    stem = 'family_phase_percent'
    write_csv(output / f'{stem}.csv', rows)
    fig, ax = plt.subplots(figsize=(160 / 25.4, 190 / 25.4))
    colors = ['#999999', '#4477AA', '#66CCEE', '#CCBB44', '#228833', '#AA3377', '#EE6677', '#BBBBBB']
    for index, row in enumerate(rows):
        left = 0
        y = families.index(row['family']) * 2.5 + (row['backend'] == 'asp')
        for phase, label, color in zip(PHASES, PHASE_LABELS, colors):
            width = row[phase]
            ax.barh(y, width, left=left, height=.78, color=color,
                    label=label if index == 0 else None)
            left += width
    positions = [families.index(row['family']) * 2.5 + (row['backend'] == 'asp') for row in rows]
    ax.set_yticks(positions, [f"{TYPE_NAMES.get(row['family'], row['family'])} — {row['backend'].upper()}"
                            for row in rows])
    ax.invert_yaxis()
    ax.set_xlim(0, 100)
    ax.xaxis.set_major_formatter(PercentFormatter(100))
    ax.set_xlabel('Share of pipeline time (%)')
    ax.set_ylabel('Instance families')
    ax.xaxis.label.set_fontsize(9)
    ax.yaxis.label.set_fontsize(9)
    ax.tick_params(axis='x', labelsize=8)
    ax.tick_params(axis='y', labelsize=9)
    ax.set_axisbelow(True)
    ax.grid(axis='x', alpha=.2)
    ax.spines[['top', 'right']].set_visible(False)
    fig.legend(*ax.get_legend_handles_labels(), loc='lower center',
               ncol=2, frameon=False, fontsize=8)
    fig.tight_layout(rect=(0, .14, 1, 1))
    name = f'{stem}.pdf'
    with plt.rc_context({'pdf.fonttype': 42}):
        fig.savefig(output / f'{stem}.pdf')
    plt.close(fig)
    return [dict(file=name, title='Pipeline phase percentages by instance family', view='overlay',
                 description='SAT/ASP bars average per-input phase percentages with equal input weight. '
                             'Each input uses the representative repetition nearest its median total runtime, '
                             'as recorded in phases.csv. Small segments may be visually indistinguishable.',
                 data=f'{stem}.csv; phases.csv')]
