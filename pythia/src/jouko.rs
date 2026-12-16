use crate::formula::{Var, name};
use crate::semantics::{Semantics, Team};
use std::io::{self, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, Output, Stdio};

pub struct Jouko {
    binary: PathBuf,
    temp: tempfile::TempDir,
}

fn error(message: impl Into<String>) -> io::Error {
    io::Error::other(message.into())
}

fn successful(output: Output, label: &str) -> io::Result<Vec<u8>> {
    if !output.status.success() {
        return Err(error(format!(
            "{label} failed ({}):\n{}",
            output.status,
            String::from_utf8_lossy(&output.stderr)
        )));
    }
    Ok(output.stdout)
}

impl Jouko {
    pub fn build() -> io::Result<Self> {
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).parent().unwrap();
        successful(
            Command::new("stack")
                .current_dir(root)
                .args(["build"])
                .output()?,
            "stack build",
        )?;
        let bin_dir = successful(
            Command::new("stack")
                .current_dir(root)
                .args(["path", "--local-install-root"])
                .output()?,
            "stack path",
        )?;
        let binary = PathBuf::from(String::from_utf8_lossy(&bin_dir).trim()).join("bin/jouko-exe");
        for solver in ["kissat", "clingo"] {
            successful(Command::new(solver).arg("--version").output()?, solver)?;
        }
        Ok(Self {
            binary,
            temp: tempfile::tempdir()?,
        })
    }

    pub fn check(&self, formula: &str, instance: &str, sem: Semantics) -> io::Result<(bool, bool)> {
        let formula_path = self.temp.path().join("formula.sexp");
        let instance_path = self.temp.path().join("instance.sexp");
        std::fs::write(&formula_path, formula)?;
        std::fs::write(&instance_path, instance)?;
        let mut verdicts = Vec::new();
        for (target, solver) in [("dimacs", "kissat"), ("asp", "clingo")] {
            let compiled = successful(
                Command::new(&self.binary)
                    .arg("compile")
                    .arg(target)
                    .arg(&formula_path)
                    .arg(&instance_path)
                    .args(["--semantics", sem.name()])
                    .output()?,
                target,
            )?;
            let output = run_solver(solver, &compiled)?;
            verdicts.push(parse_verdict(
                solver,
                output.status.code(),
                &String::from_utf8_lossy(&output.stdout),
                &String::from_utf8_lossy(&output.stderr),
            )?);
        }
        Ok((verdicts[0], verdicts[1]))
    }
}

fn run_solver(solver: &str, input: &[u8]) -> io::Result<Output> {
    let mut command = Command::new(solver);
    if solver == "kissat" {
        command.arg("-q");
    } else {
        command.arg("-");
    }
    let mut child = command
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()?;
    let written = child.stdin.take().unwrap().write_all(input);
    let output = child.wait_with_output()?;
    written?;
    Ok(output)
}

fn parse_verdict(
    solver: &str,
    status: Option<i32>,
    stdout: &str,
    stderr: &str,
) -> io::Result<bool> {
    let sat = if solver == "kissat" {
        "s SATISFIABLE"
    } else {
        "SATISFIABLE"
    };
    let unsat = if solver == "kissat" {
        "s UNSATISFIABLE"
    } else {
        "UNSATISFIABLE"
    };
    let yes = stdout.lines().any(|line| line.trim() == sat);
    let no = stdout.lines().any(|line| line.trim() == unsat);
    // Some clingo launchers return 0; native clingo uses competition exit codes.
    let status_ok = match status {
        Some(0) => solver == "clingo",
        Some(10) => yes && !no,
        Some(20) => no && !yes,
        Some(30) => solver == "clingo" && yes && !no,
        _ => false,
    };
    if yes == no || !status_ok {
        return Err(error(format!(
            "{solver}: invalid verdict (status {status:?})\n{stdout}\n{stderr}"
        )));
    }
    Ok(yes)
}

pub fn instance(vars: &[Var], team: &Team) -> String {
    let mut text = format!(
        "(instance\n  (domain 0 1)\n  (vars{})\n",
        vars.iter()
            .map(|&v| format!(" {}", name(v)))
            .collect::<String>()
    );
    for s in team {
        text.push_str(&format!(
            "  (assignment{})\n",
            vars.iter()
                .map(|&v| format!(" {}", s[v]))
                .collect::<String>()
        ));
    }
    text.push_str(")\n");
    text
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn verdicts_and_failures() {
        for (solver, yes, no) in [
            ("kissat", "s SATISFIABLE", "s UNSATISFIABLE"),
            ("clingo", "SATISFIABLE", "UNSATISFIABLE"),
        ] {
            assert!(parse_verdict(solver, Some(10), yes, "").unwrap());
            assert!(!parse_verdict(solver, Some(20), no, "").unwrap());
            assert!(parse_verdict(solver, Some(20), yes, "").is_err());
            assert!(parse_verdict(solver, Some(1), no, "").is_err());
            assert!(parse_verdict(solver, Some(0), "UNKNOWN", "").is_err());
            assert!(parse_verdict(solver, Some(10), &format!("{yes}\n{no}"), "").is_err());
        }
        assert!(parse_verdict("clingo", Some(0), "SATISFIABLE", "").unwrap());
        assert!(parse_verdict("clingo", Some(30), "SATISFIABLE", "").unwrap());
    }

    #[test]
    fn sentence_instances_are_distinct() {
        assert_eq!(
            instance(&[], &vec![]),
            "(instance\n  (domain 0 1)\n  (vars)\n)\n"
        );
        assert!(instance(&[], &vec![vec![]]).contains("(assignment)"));
    }

    #[test]
    #[ignore = "requires Stack, Kissat, and clingo"]
    fn compiler_edge_cases() {
        use crate::formula::Formula::*;
        use crate::semantics::{assignments, satisfies, team_from_mask};
        let jouko = Jouko::build().unwrap();
        let formulas = [
            Forall(2, Box::new(Exists(3, Box::new(Eq(2, 3))))),
            Exists(2, Box::new(Anon(vec![], vec![2]))),
            Or(
                Box::new(Anon(vec![0], vec![1])),
                Box::new(Anon(vec![1], vec![0])),
            ),
            Excl(vec![], vec![]),
        ];
        for f in formulas {
            let vars = f.free_vars().into_iter().collect::<Vec<_>>();
            let universe = assignments(&vars, f.slots());
            for mask in 0..1usize << universe.len() {
                let team = team_from_mask(&universe, mask);
                for sem in [Semantics::Strict, Semantics::Lax] {
                    let expected = satisfies(&f, &team, sem);
                    assert_eq!(
                        jouko
                            .check(&f.sexpr(), &instance(&vars, &team), sem)
                            .unwrap(),
                        (expected, expected),
                        "{} mask={mask} {sem:?}",
                        f.sexpr()
                    );
                }
            }
        }
    }
}
