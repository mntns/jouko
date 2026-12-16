"""Shared data selection and axes for the publication figures."""
from evaluation.shared.measurements import finite


def family_colors(analysis):
    import matplotlib.pyplot as plt
    families = sorted({row['family'] for row in analysis['inputs'] if row['selected']})
    count = len(families)
    palette = plt.get_cmap('tab10' if count <= 10 else 'tab20' if count <= 20 else 'turbo')
    return {family: palette(index if count <= 20 else index / (count - 1))
            for index, family in enumerate(families)}


def paired_points(analysis, field, eligible=True):
    """Keep per-input medians, including completed representations after failure."""
    lookup = {(row['id'], row['backend']): row for row in analysis['inputs'] if row['selected']}
    points = []
    for pair in analysis['comparisons']:
        if eligible and not pair['eligible']:
            continue
        sat = lookup.get((pair['id'], 'sat'), {}).get(field)
        asp = lookup.get((pair['id'], 'asp'), {}).get(field)
        if finite(sat) and finite(asp) and min(sat, asp) >= 0:
            points.append(dict(id=pair['id'], family=pair['family'], sat=sat, asp=asp))
    return points


def empty(ax, message='No eligible measurements'):
    ax.text(.5, .5, message, transform=ax.transAxes, ha='center', va='center', color='gray')


def configure_axis(ax, direction, values):
    from matplotlib.ticker import FixedLocator, FuncFormatter, LogLocator, MaxNLocator, NullFormatter
    if not values:
        return
    low, high = min(values), max(values)
    axis = ax.xaxis if direction == 'x' else ax.yaxis
    set_scale = ax.set_xscale if direction == 'x' else ax.set_yscale
    set_limits = ax.set_xlim if direction == 'x' else ax.set_ylim
    set_scale('log' if low > 0 else 'symlog', **({} if low > 0 else {'linthresh': 1e-6}))
    if low > 0:
        if low == high:
            set_limits(low / 1.4, high * 1.4)
            axis.set_major_locator(FixedLocator([low]))
        elif high / low < 3:
            ticks = MaxNLocator(nbins=4).tick_values(low, high)
            axis.set_major_locator(FixedLocator([v for v in ticks if v > 0]))
        elif high / low < 100:
            axis.set_major_locator(LogLocator(base=10, subs=(1, 2, 5), numticks=9))
        else:
            axis.set_major_locator(LogLocator(base=10, subs=(1,), numticks=6))
    axis.set_major_formatter(FuncFormatter(lambda value, _: f'{value:.5g}'))
    axis.set_minor_formatter(NullFormatter())


def shared_scales(panels, xs, ys):
    """Match both axes before choosing ticks and drawing the equality line."""
    values = xs + ys
    for ax in panels:
        configure_axis(ax, 'x', values)
        configure_axis(ax, 'y', values)
        ax.tick_params(labelsize=8)
        if values:
            low, high = min(values), max(values)
            low = low / 1.3 if low > 0 else 0
            high = max(high * 1.3, 1e-6)
            ax.plot([low, high], [low, high], '--', color='gray', linewidth=1)
            ax.set(xlim=(low, high), ylim=(low, high))
        ax.grid(True, alpha=.15)
