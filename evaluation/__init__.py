"""Reproducible input generation, measurement, and analysis for Jouko."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def command(python, stage, *arguments):
    """Build a CLI command that also works outside the repository directory."""
    return [str(python), '-u', str(ROOT / '__main__.py'), stage, *map(str, arguments)]


def source_files():
    """Source inventory for new provenance records; excludes datasets and tests."""
    files = list(ROOT.glob('*.py'))
    for package in ('inputs', 'execution', 'analysis', 'shared'):
        files.extend((ROOT / package).rglob('*.py'))
        files.extend((ROOT / package).rglob('*.c'))
    return sorted(files)
