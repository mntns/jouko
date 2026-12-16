# Evaluation

This evaluation compares Jouko's SAT/Kissat and ASP/clingo pipelines on the same
inputs: runtime, memory use, and generated representation size. A separate
**solver replay** measures solving the retained CNF/ASPIF without compilation or
grounding. Replay still includes solver loading and preprocessing, not just
search. Each measurement has a **60-second limit and a 4096-MiB memory limit**.

| What do you want to do? | Start here |
|---|---|
| Regenerate plots from saved measurements | [Plot archived results](#plot-archived-results) |
| Repeat measurements on the same inputs | [Rerun the archived dataset](#rerun-the-archived-dataset) |
| Choose new input sizes and run a new study | [Run a new experiment](#run-a-new-experiment) |

## Setup

Use the source revision or snapshot accompanying the data archive. Install
[Nix](https://nixos.org/download/) with flakes support, then run all commands
below from the repository root.

```bash
nix develop
```

The development environment supplies Python, matplotlib, Kissat, clingo, and the
C compiler. **Measurements require Linux.** Plotting needs only Python and
matplotlib: it does not require Jouko, solvers, the dataset, or retained encodings.
`report --no-plots` produces tables using only Python's standard library.

For either measurement workflow, also build Jouko and locate its executable:

```bash
stack build
JOUKO="$(stack path --local-install-root)/bin/jouko-exe"
```

Allow substantial disk space and runtime. The archived pilot and main study
contain approximately **107 GB of CNF/ASPIF alone**; a fresh run creates another
set of encodings. Choose fresh output directories rather than overwriting data.

## Plot archived results

If using a data tarball, extract it at the repository root, preserving the
`evaluation/dataset/` and `evaluation/results/` paths described [below](#data-archive).
Then:

```bash
python3 -m evaluation report evaluation/results/study
```

This reads saved measurements and writes tables and three PDFs under
`evaluation/results/study/report/`:

| File | Contents |
|---|---|
| `study_performance.pdf` | Pipeline runtime/memory and isolated solver runtime/memory |
| `study_representation_atoms.pdf` | CNF variables versus ground ASP atom IDs |
| `family_phase_percent.pdf` | Mean per-input phase percentages by family and backend |

`report/VISUALIZATIONS.md` explains the figures. Supporting tables are
`inputs.csv`, `comparisons.csv`, `phases.csv`, and `family_phase_percent.csv`;
`issues.csv` is written when measurement issues exist.

**No experiments are rerun.** The command regenerates report files in place;
work on a copy of the study directory if you want to preserve the supplied reports.
For tables without plots, append `--no-plots`.

## Rerun the archived dataset

The supplied dataset already fixes the input sample. **Do not rerun the pilot or
regenerate inputs** to repeat this experiment. After the measurement setup above,
validate the dataset:

```bash
python3 -m evaluation validate --suite evaluation/dataset
```

The following starts a fresh study using the archived study's measurement
settings, with locally installed executables:

```bash
# Measure the full SAT and ASP pipelines.
python3 -m evaluation benchmark \
  --manifest evaluation/dataset/manifest.json \
  --jouko "$JOUKO" --out evaluation/results/reproduced \
  --repetitions 3 --order random --order-seed 2026 --solver-seed 0 \
  --sample-seconds 0.01 --constancy dependence

# Measure solvers separately on the newly generated representations.
python3 -m evaluation replay evaluation/results/reproduced \
  --order-seed 2026 --sample-seconds 0.001

# Generate plots and tables from the new measurements.
python3 -m evaluation report evaluation/results/reproduced
```

The explicit replay order seed matters: the archived replay used **2026**, while
a fresh `run` defaults to the pipeline order seed plus one. Pipeline and replay
are separate measurements, not interchangeable timings.

These commands repeat the inputs and settings, not the original machine's timing
results. Hardware, load, compiler/solver versions, and source changes can affect
measurements. Use the accompanying source snapshot and dependency lockfiles for
the closest reproduction. Start a new study; do not resume the archived one or
rewrite its recorded executable/harness identities.

## Run a new experiment

Use this workflow when you want to calibrate sizes and generate a **new dataset**.
The pilot finds a search-passing size for each configuration; generation chooses
up to five geometric size points in that range and uses fresh seeds.

### 1. Run the pilot

After building Jouko as shown in [Setup](#setup):

```bash
# Inspect the design and maximum job count without running anything.
python3 -m evaluation pilot --out evaluation/results/pilot-new --dry-run

# Calibrate sizes.
python3 -m evaluation pilot --jouko "$JOUKO" --out evaluation/results/pilot-new
```

### 2. Generate and validate inputs

```bash
python3 -m evaluation generate \
  --pilot evaluation/results/pilot-new/manifest.json \
  --samples 10 --out evaluation/dataset-new
python3 -m evaluation validate --suite evaluation/dataset-new
```

`--samples` controls the number of fresh seeds per configuration and size;
`--size-count` controls the maximum number of size points. The pilot calibrates
difficulty, but main-study inputs may still time out or exceed the memory limit.

### 3. Run the study

```bash
python3 -m evaluation run --suite-dir evaluation/dataset-new \
  --jouko "$JOUKO" --prefix study-new --no-plots --dry-run

python3 -m evaluation run --suite-dir evaluation/dataset-new \
  --jouko "$JOUKO" --prefix study-new --no-plots
```

`run` performs **pipeline measurements, solver replay, and table generation**.
By default, it uses three repetitions per input/backend in shuffled order.
`--no-plots` postpones plotting; omit it to generate plots automatically too.

### 4. Generate plots

```bash
python3 -m evaluation report evaluation/results/study-new
```

To continue an interrupted new study, repeat its `run` command with `--resume`.
Keep the same inputs, settings, executables, and code. Completed measurements,
including resource-limit outcomes, are skipped rather than retried.

## Generators

The default design covers 30 configurations across these families. Synthetic
families include random and structured constructions; expected labels may be
unknown where no inexpensive reference check is available.

| Family | Generated inputs |
|---|---|
| CNF SAT | Random fixed-width clauses at selected clause-to-variable ratios; current defaults use 2-SAT. Historical 3-SAT inputs are also supported. |
| Graph coloring | Random, planted-colorable, and clique-path graphs with two or three colors. |
| Directed cycles | DAGs, graphs with a deliberate backedge, and random directed graphs. |
| Monotone circuits | Random DAG circuits, propagation chains, and shared-subcircuit constructions. |
| Exclusion bipartiteness | Bipartite, odd-cycle, and random graphs encoded using exclusion atoms. |
| Dependence split/cover | Random and constructed teams testing splitting and covering under functional-dependence constraints. |
| Inclusion splitting | Random teams and path/cycle constructions using inclusion constraints. |
| UniProt dependence covers | Teams derived from the supplied `evaluation/source/uniprot.csv`. |
| Mixed covers | Mixed-atom cover formulas with unquantified, existential, and universal–existential variants. |

The supplied `evaluation/source/uniprot.csv` comes from HPI's
[functional-dependency repeatability datasets](https://hpi.de/naumann/projects/repeatability/data-profiling/fds.html).

To customize the design, use `generate --write-design FILE`, edit it, and pass
`--design FILE` to the pilot. Generation without a pilot requires explicit
`--sizes` within the design's bounds. Inputs use **lax team semantics**.

## Data archive

The evaluation artifacts are available as
[`evaluation-artifacts.tar.zst`](https://www.monoton.space/thesis/evaluation-artifacts.tar.zst).
Its SHA-256 checksum is:

```text
fa2322ee877d0189bb777e658d8c44d436b5b7af16687bd8cd982afabd46f961
```

Distribute the dataset and results with their relative directory layout intact:

```text
evaluation/
  dataset/
    manifest.json
    cases/                 # formula and instance files
  results/
    pilot/                 # pilot manifest, observations, inputs, and artifacts
    study/
      manifest.json
      results.jsonl
      runs/                # retained CNF/ASPIF and diagnostics
      replay/
        manifest.json
        results.jsonl
      report/              # supplied plots and tables, if included
```

**Dataset → measurements:** `dataset/manifest.json` and all referenced `cases/`
files are sufficient inputs for a fresh run; pilot artifacts are not required.

**Results → plots:** only the study's `manifest.json` and `results.jsonl`, plus
the same two files in `study/replay/`, are needed for all three figures.
Keep those four files byte-for-byte unchanged and retain the parent/replay
layout: replay verifies its parent study's hashes. No dataset, encodings, native
helper, or solver executables are needed to report these results.

A full archive should retain every generated CNF/ASPIF, including repetitions.
Publish an archive checksum, the matching source revision or source snapshot,
and dependency lockfiles alongside it. The manifests record input hashes,
settings, execution plans, and experimental provenance.

For further options, run `python3 -m evaluation --help` or
`python3 -m evaluation COMMAND --help`. The seven commands are `run`, `pilot`,
`generate`, `validate`, `benchmark`, `replay`, and `report`.
