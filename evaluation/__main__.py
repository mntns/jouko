"""Run with python3 -m evaluation, or by absolute path from another directory."""
if not __package__:
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from evaluation.cli import main

if __name__ == '__main__':
    main()
