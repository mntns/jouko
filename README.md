# Jouko

Jouko is a compiler for first-order logics with team semantics. It translates
formulas and finite structures into answer set programs (ASP) and Boolean
satisfiability problems (SAT). It supports model checking and enumeration of satisfying teams.

Jouko was developed as part of the research for my MSc thesis *A Modular
Approach to Translating Team Logic Problems into Answer Set Programs* at the University of Hagen.

The SAT backend implements the modular translation of
[Durand et al. (2024)](https://doi.org/10.1016/j.jcss.2024.103575).
The ASP backend implements the translations developed in the thesis.

## Get started

Run the commands below from the repository root. With [Nix](https://nixos.org/)
and flakes enabled, enter the development shell:

```bash
nix develop
```

The shell provides Stack, GHC, clingo, Kissat, and the Python tools for the
benchmarks. Install Rust and Cargo separately to run the validation oracle.

For a manual setup, install [Stack](https://docs.haskellstack.org/) to build
and compile formulas. Add [clingo](https://potassco.org/clingo/) to your `PATH`
for `check` and `enumerate`, and [Kissat](https://github.com/arminbiere/kissat)
for the SAT examples and tests.

Build Jouko and check a dependence atom:

```bash
stack build
stack run -- check examples/dep-xy.sexp examples/instance-basic.sexp
```

The example prints `UNSATISFIABLE`: the [input team](examples/instance-basic.sexp)
contains both `(1, 1)` and `(1, 0)`, so `x` does not determine `y`.

## Commands

Run commands with `stack run -- <command>`.

| Command | What it does |
| --- | --- |
| `parse <file>` | Parses a formula or instance and prints its internal syntax tree. |
| `pretty <file>` | Prints a formula or instance as an indented tree. |
| `compile <target> <formula> <instance>` | Compiles a formula for the given instance and prints the result without running a solver. |
| `check <formula> <instance>` | Runs clingo to check whether the formula holds for the supplied team. |
| `enumerate <formula> <instance>` | Runs clingo to list all nonempty teams that satisfy the formula. |

`parse` and `pretty` accept `-` instead of a file to read from standard input.
`compile ir` derives the root variables from the formula and ignores any
instance argument. All other targets require an instance.

`enumerate` uses the domain and `(vars ...)` declaration, ignoring the supplied
assignments.

Compile targets:

- `ir`: the shared intermediate representation used by both backends.
- `asp`: an ASP program for clingo.
- `cnf`: readable conjunctive normal form.
- `dimacs`: DIMACS CNF for SAT solvers.

To inspect the IR and solve the same problem with both backends:

```bash
stack run -- compile ir examples/dep-xy.sexp --trace
stack run -- compile asp examples/dep-xy.sexp examples/instance-basic.sexp | clingo -
stack run -- compile dimacs examples/dep-xy.sexp examples/instance-basic.sexp | kissat -q
```

Append options after the file arguments to `compile`, `check`, or `enumerate`:

| Option | Effect |
| --- | --- |
| `--semantics lax\|strict` | Select team semantics (default: `lax`). |
| `--disjunctive` | Use disjunctive heads instead of cardinality rules. Requires ASP and `--semantics strict`. |
| `--constancy dependence` (default) or `--constancy dnf` | Choose the SAT encoding of constancy. This does not affect ASP. |
| `--trace` | Include compilation details in the generated output. |

The thesis proves the disjunctive encoding correct for first-order logic with
dependence and exclusion atoms. Jouko checks the target and semantics but does
not enforce that fragment restriction.

## Input

A formula such as `(dep x y)` says that `x` determines `y`: assignments with the
same `x` must have the same `y`.

Put the structure and team in a separate instance file:

```lisp
(instance
  (domain 0 1)
  (vars x y)
  (assignment 0 0)
  (assignment 1 1))
```

This team satisfies the dependence. Assignment values follow the order in
`(vars ...)`. Declare relations with clauses such as `(pred E (0 1) (1 0))`.

| Construct | Example |
| --- | --- |
| Predicate, equality, first-order negation | `(E x y)`, `(= x y)`, `(not (= x y))` |
| Binary conjunction and disjunction | `(and (P x) (Q x))`, `(or (P x) (Q x))` |
| Quantification | `(forall x (exists y (E x y)))` |
| Dependence and constancy | `(dep (x y) z)`, `(const x)` |
| Inclusion and exclusion | `(incl x y)`, `(excl (x y) (u v))` |
| Anonymity | `(anon x y)` |

Variable names start with a lowercase letter. Declare every free variable in
`(vars ...)`. Give each quantifier a fresh variable name, distinct from all
other bound variables and from the input team's variables. Inclusion and
exclusion require tuples of equal length. See the thesis appendix for the
formal grammar.

## Validate the compiler

With clingo and Kissat on your `PATH`, run the Haskell tests. With Rust and
Cargo installed, also run the [Pythia](pythia/README.md) tests and comparison:

```bash
stack test
cargo test --locked --manifest-path pythia/Cargo.toml
cargo run --release --locked --manifest-path pythia/Cargo.toml -- check
```

## Reproduce the benchmarks

The [evaluation guide](evaluation/README.md) explains how to generate datasets,
benchmark the SAT and ASP backends, and reproduce the thesis figures. The
original dataset and measurements are distributed separately as a
[data archive](evaluation/README.md#data-archive).

## License

Jouko is distributed under the [BSD 3-Clause License](LICENSE).
