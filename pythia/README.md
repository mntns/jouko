# pythia

An oracle implementation for jouko. It samples formulas and evaluates
every team over each formula's free variables.

Each formula is printed once as a Jouko S-expression with its zero-based index,
in both evaluator-only and `check` mode.

## Run

From this directory:

```bash
cargo test
cargo run --release                 # evaluator only; no external tools
cargo run --release -- check        # compare against SAT and ASP
cargo run --release -- check --count 10 --seed 42
```
