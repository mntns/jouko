mod formula;
mod jouko;
mod semantics;

use formula::sample;
use semantics::{Semantics, assignments, satisfies, team_from_mask};
use std::collections::BTreeMap;
use std::path::PathBuf;
use std::time::Instant;

const DEFAULT_SEED: u64 = 20261216;

struct Options {
    check: bool,
    count: usize,
    seed: u64,
}

fn options() -> Result<Option<Options>, String> {
    let mut result = Options {
        check: false,
        count: 200,
        seed: DEFAULT_SEED,
    };
    let mut args = std::env::args().skip(1);
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "check" if !result.check => result.check = true,
            "--count" => {
                result.count = args
                    .next()
                    .ok_or("--count needs a value")?
                    .parse()
                    .map_err(|_| "invalid count")?;
                if result.count == 0 {
                    return Err("count must be positive".into());
                }
            }
            "--seed" => {
                result.seed = args
                    .next()
                    .ok_or("--seed needs a value")?
                    .parse()
                    .map_err(|_| "invalid seed")?
            }
            "-h" | "--help" => {
                println!(
                    "Usage: pythia [check] [--count N] [--seed N]\n\
                    Defaults: 200 distinct formulas, seed {DEFAULT_SEED}, depth <= 4,\n\
                    domain {{0,1}}, <= 2 free variables, both strict and lax semantics.\n\
                    check builds Jouko once and compares with Kissat and clingo."
                );
                return Ok(None);
            }
            _ => return Err(format!("unknown argument: {arg}")),
        }
    }
    Ok(Some(result))
}

fn preserve(
    seed: u64,
    index: usize,
    mask: usize,
    sem: Semantics,
    formula: &str,
    instance: &str,
    report: &str,
) -> std::io::Result<PathBuf> {
    let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("failures");
    std::fs::create_dir_all(&root)?;
    // A unique directory prevents overwriting earlier evidence.
    let directory = tempfile::Builder::new()
        .prefix(&format!(
            "seed-{seed}-formula-{index}-team-{mask}-{}-",
            sem.name()
        ))
        .tempdir_in(root)?
        .keep();
    std::fs::write(directory.join("formula.sexp"), formula)?;
    std::fs::write(directory.join("instance.sexp"), instance)?;
    std::fs::write(directory.join("report.txt"), report)?;
    Ok(directory)
}

fn run() -> Result<(), Box<dyn std::error::Error>> {
    let Some(options) = options().map_err(std::io::Error::other)? else {
        return Ok(());
    };
    let start = Instant::now();
    let formulas = sample(options.seed, options.count).map_err(std::io::Error::other)?;
    println!(
        "seed={} formulas={} depth<=4 domain={{0,1}} free-vars<=2",
        options.seed,
        formulas.len()
    );
    let mut depths = BTreeMap::new();
    let mut constructors = BTreeMap::new();
    for f in &formulas {
        *depths.entry(f.depth()).or_insert(0usize) += 1;
        f.visit(&mut |node| *constructors.entry(node.kind()).or_insert(0usize) += 1);
    }
    println!("Formula depths: {depths:?}\nConstructor occurrences: {constructors:?}");
    let jouko = if options.check {
        eprintln!("Building Jouko and checking solver availability...");
        Some(jouko::Jouko::build()?)
    } else {
        None
    };
    let mut cases = [0usize; 2];
    let mut sat = [0usize; 2];
    let mut mismatches = 0;
    for (index, f) in formulas.iter().enumerate() {
        let vars = f.free_vars().into_iter().collect::<Vec<_>>();
        let universe = assignments(&vars, f.slots());
        let formula = f.sexpr();
        println!("[{index}] {formula}");
        for mask in 0..1usize << universe.len() {
            let team = team_from_mask(&universe, mask);
            let instance = jouko::instance(&vars, &team);
            for (i, sem) in [Semantics::Strict, Semantics::Lax].into_iter().enumerate() {
                let expected = satisfies(f, &team, sem);
                cases[i] += 1;
                sat[i] += usize::from(expected);
                if let Some(jouko) = &jouko {
                    let result = jouko.check(&formula, &instance, sem);
                    let report = match result {
                        Ok((sat, asp)) if sat == expected && asp == expected => continue,
                        Ok((sat, asp)) => {
                            mismatches += 1;
                            format!(
                                "MISMATCH seed={} formula-index={index} team-mask={mask} semantics={}\n\
                                oracle={expected} kissat={sat} clingo={asp}\n{formula}\n{instance}",
                                options.seed,
                                sem.name()
                            )
                        }
                        Err(error) => {
                            let report = format!(
                                "ERROR seed={} formula-index={index} team-mask={mask} semantics={}\n\
                                oracle={expected}\n{error}\n{formula}\n{instance}",
                                options.seed,
                                sem.name()
                            );
                            let path = preserve(
                                options.seed,
                                index,
                                mask,
                                sem,
                                &formula,
                                &instance,
                                &report,
                            )?;
                            return Err(format!("{report}\nSaved to {}", path.display()).into());
                        }
                    };
                    let path =
                        preserve(options.seed, index, mask, sem, &formula, &instance, &report)?;
                    eprintln!("{report}\nSaved to {}", path.display());
                }
            }
        }
        if options.check && ((index + 1) % 10 == 0 || index + 1 == formulas.len()) {
            eprintln!(
                "Checked {}/{} formulas ({:.1}s)",
                index + 1,
                formulas.len(),
                start.elapsed().as_secs_f64()
            );
        }
    }
    for (i, sem) in ["strict", "lax"].into_iter().enumerate() {
        println!(
            "{sem}: {} cases, {} true, {} false",
            cases[i],
            sat[i],
            cases[i] - sat[i]
        );
    }
    if options.check {
        println!(
            "{} backend comparisons, {mismatches} mismatching cases",
            cases.iter().sum::<usize>() * 2
        );
    }
    println!("Elapsed: {:.2}s", start.elapsed().as_secs_f64());
    if mismatches > 0 {
        return Err(format!("{mismatches} mismatching cases").into());
    }
    Ok(())
}

fn main() {
    if let Err(error) = run() {
        eprintln!("{error}");
        std::process::exit(1);
    }
}
