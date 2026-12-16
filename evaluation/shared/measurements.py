"""Shared completeness and measurement rules for pipeline and replay reports."""
from collections import Counter
import math
from statistics import median

DECISIONS = {'sat', 'unsat'}


def finite(value, positive=False):
    return (isinstance(value, (int, float)) and not isinstance(value, bool) and
            math.isfinite(value) and (value > 0 if positive else value >= 0))


def measured_median(values):
    values = [value for value in values if finite(value)]
    return median(values) if values else None


def repetition_issues(runs, expected):
    seen = Counter(row['repetition'] for row in runs)
    reasons = []
    if set(seen) != set(expected):
        reasons.append('missing_or_unplanned_repetitions')
    if any(count != 1 for count in seen.values()):
        reasons.append('duplicate_repetition')
    if not runs:
        reasons.append('no_runs')
    return reasons


def observed_decision(runs):
    decisions = {row['outcome'] for row in runs if row['outcome'] in DECISIONS}
    return next(iter(decisions)) if len(decisions) == 1 else 'mixed' if decisions else 'unknown'


def group_decision(rows, field='decision_label'):
    labels = {row[field] for row in rows}
    return next(iter(labels)) if len(labels) == 1 else 'mixed'
