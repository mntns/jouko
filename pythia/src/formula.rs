use rand::{Rng, SeedableRng};
use rand_chacha::ChaCha8Rng;
use std::collections::BTreeSet;

pub type Var = usize;
pub type Tuple = Vec<Var>;

#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum Formula {
    Eq(Var, Var),
    Neq(Var, Var),
    Dep(Tuple, Tuple),
    Incl(Tuple, Tuple),
    Excl(Tuple, Tuple),
    Anon(Tuple, Tuple),
    Const(Tuple),
    And(Box<Self>, Box<Self>),
    Or(Box<Self>, Box<Self>),
    Exists(Var, Box<Self>),
    Forall(Var, Box<Self>),
}

pub fn name(v: Var) -> String {
    match v {
        0 => "x".into(),
        1 => "y".into(),
        _ => format!("z{v}"),
    }
}

fn tuple(xs: &[Var]) -> String {
    format!(
        "({})",
        xs.iter().map(|&v| name(v)).collect::<Vec<_>>().join(" ")
    )
}

impl Formula {
    pub fn sexpr(&self) -> String {
        match self {
            Self::Eq(x, y) => format!("(= {} {})", name(*x), name(*y)),
            Self::Neq(x, y) => format!("(not (= {} {}))", name(*x), name(*y)),
            Self::Dep(x, y) => format!("(dep {} {})", tuple(x), tuple(y)),
            Self::Incl(x, y) => format!("(incl {} {})", tuple(x), tuple(y)),
            Self::Excl(x, y) => format!("(excl {} {})", tuple(x), tuple(y)),
            Self::Anon(x, y) => format!("(anon {} {})", tuple(x), tuple(y)),
            Self::Const(x) => format!("(const {})", tuple(x)),
            Self::And(a, b) => format!("(and {} {})", a.sexpr(), b.sexpr()),
            Self::Or(a, b) => format!("(or {} {})", a.sexpr(), b.sexpr()),
            Self::Exists(v, a) => format!("(exists {} {})", name(*v), a.sexpr()),
            Self::Forall(v, a) => format!("(forall {} {})", name(*v), a.sexpr()),
        }
    }

    pub fn free_vars(&self) -> BTreeSet<Var> {
        match self {
            Self::Eq(x, y) | Self::Neq(x, y) => [*x, *y].into_iter().collect(),
            Self::Dep(x, y) | Self::Incl(x, y) | Self::Excl(x, y) | Self::Anon(x, y) => {
                x.iter().chain(y).copied().collect()
            }
            Self::Const(x) => x.iter().copied().collect(),
            Self::And(a, b) | Self::Or(a, b) => {
                a.free_vars().union(&b.free_vars()).copied().collect()
            }
            Self::Exists(v, a) | Self::Forall(v, a) => {
                let mut vars = a.free_vars();
                vars.remove(v);
                vars
            }
        }
    }

    pub fn depth(&self) -> usize {
        match self {
            Self::And(a, b) | Self::Or(a, b) => 1 + a.depth().max(b.depth()),
            Self::Exists(_, a) | Self::Forall(_, a) => 1 + a.depth(),
            _ => 0,
        }
    }

    pub fn kind(&self) -> &'static str {
        match self {
            Self::Eq(..) => "eq",
            Self::Neq(..) => "neq",
            Self::Dep(..) => "dep",
            Self::Incl(..) => "incl",
            Self::Excl(..) => "excl",
            Self::Anon(..) => "anon",
            Self::Const(..) => "const",
            Self::And(..) => "and",
            Self::Or(..) => "or",
            Self::Exists(..) => "exists",
            Self::Forall(..) => "forall",
        }
    }

    pub fn visit(&self, f: &mut impl FnMut(&Self)) {
        f(self);
        match self {
            Self::And(a, b) | Self::Or(a, b) => {
                a.visit(f);
                b.visit(f);
            }
            Self::Exists(_, a) | Self::Forall(_, a) => a.visit(f),
            _ => {}
        }
    }

    pub fn slots(&self) -> usize {
        let mut max = 1;
        self.visit(&mut |f| {
            for v in f.free_vars() {
                max = max.max(v);
            }
            if let Self::Exists(v, _) | Self::Forall(v, _) = f {
                max = max.max(*v);
            }
        });
        max + 1
    }
}

fn random_tuple(rng: &mut ChaCha8Rng, scope: &[Var], len: usize) -> Tuple {
    (0..len)
        .map(|_| scope[rng.gen_range(0..scope.len())])
        .collect()
}

fn generate(rng: &mut ChaCha8Rng, scope: &[Var], depth: usize, next: &mut Var) -> Formula {
    let kind = rng.gen_range(0..if depth == 0 { 7 } else { 11 });
    match kind {
        0 | 1 => {
            let x = scope[rng.gen_range(0..scope.len())];
            let y = scope[rng.gen_range(0..scope.len())];
            if kind == 0 {
                Formula::Eq(x, y)
            } else {
                Formula::Neq(x, y)
            }
        }
        2..=6 => {
            let n = rng.gen_range(0..=2);
            let m = if kind == 3 || kind == 4 {
                n
            } else {
                rng.gen_range(0..=2)
            };
            let x = random_tuple(rng, scope, n);
            let y = random_tuple(rng, scope, m);
            match kind {
                2 => Formula::Dep(x, y),
                3 => Formula::Incl(x, y),
                4 => Formula::Excl(x, y),
                5 => Formula::Anon(x, y),
                _ => Formula::Const(x),
            }
        }
        7 | 8 => {
            let a = Box::new(generate(rng, scope, depth - 1, next));
            let b = Box::new(generate(rng, scope, depth - 1, next));
            if kind == 7 {
                Formula::And(a, b)
            } else {
                Formula::Or(a, b)
            }
        }
        _ => {
            let v = *next;
            *next += 1;
            let mut scope = scope.to_vec();
            scope.push(v);
            let body = Box::new(generate(rng, &scope, depth - 1, next));
            if kind == 9 {
                Formula::Exists(v, body)
            } else {
                Formula::Forall(v, body)
            }
        }
    }
}

pub fn sample(seed: u64, count: usize) -> Result<Vec<Formula>, String> {
    let mut rng = ChaCha8Rng::seed_from_u64(seed);
    let mut seen = BTreeSet::new();
    let mut formulas = Vec::new();
    for _ in 0..count.saturating_mul(1000) {
        if formulas.len() == count {
            break;
        }
        let formula = generate(&mut rng, &[0, 1], 4, &mut 2);
        if seen.insert(formula.clone()) {
            formulas.push(formula);
        }
    }
    if formulas.len() != count {
        return Err("could not sample enough distinct formulas".into());
    }
    Ok(formulas)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reproducible_bounded_and_renamed_apart() {
        let formulas = sample(42, 200).unwrap();
        assert_eq!(formulas, sample(42, 200).unwrap());
        assert_eq!(formulas.iter().collect::<BTreeSet<_>>().len(), 200);
        for f in formulas {
            assert!(f.depth() <= 4);
            assert!(f.free_vars().iter().all(|v| *v < 2));
            let mut bound = BTreeSet::new();
            f.visit(&mut |node| {
                if let Formula::Exists(v, _) | Formula::Forall(v, _) = node {
                    assert!(*v >= 2 && bound.insert(*v));
                }
            });
        }
    }

    #[test]
    fn depth_and_free_variables() {
        let f = Formula::Exists(
            2,
            Box::new(Formula::And(
                Box::new(Formula::Eq(0, 2)),
                Box::new(Formula::Const(vec![1])),
            )),
        );
        assert_eq!(f.depth(), 2);
        assert_eq!(f.free_vars(), [0, 1].into_iter().collect());
        assert_eq!(f.sexpr(), "(exists z2 (and (= x z2) (const (y))))");
    }
}
