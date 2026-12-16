use crate::formula::{Formula, Var};

// Unassigned slots are never read: the generator is scoped and bound names are fresh.
pub type Assignment = Vec<u8>;
pub type Team = Vec<Assignment>;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Semantics {
    Strict,
    Lax,
}

impl Semantics {
    pub fn name(self) -> &'static str {
        match self {
            Self::Strict => "strict",
            Self::Lax => "lax",
        }
    }
}

pub fn assignments(vars: &[Var], slots: usize) -> Team {
    (0..1usize << vars.len())
        .map(|bits| {
            let mut s = vec![0; slots];
            for (i, &v) in vars.iter().enumerate() {
                s[v] = ((bits >> i) & 1) as u8;
            }
            s
        })
        .collect()
}

pub fn team_from_mask(universe: &Team, mask: usize) -> Team {
    universe
        .iter()
        .enumerate()
        .filter(|(i, _)| mask & (1 << i) != 0)
        .map(|(_, s)| s.clone())
        .collect()
}

fn same(s: &Assignment, xs: &[Var], t: &Assignment, ys: &[Var]) -> bool {
    xs.iter().zip(ys).all(|(&x, &y)| s[x] == t[y])
}

pub fn satisfies(f: &Formula, team: &Team, semantics: Semantics) -> bool {
    match f {
        Formula::Eq(x, y) => team.iter().all(|s| s[*x] == s[*y]),
        Formula::Neq(x, y) => team.iter().all(|s| s[*x] != s[*y]),
        Formula::Dep(x, y) => team
            .iter()
            .all(|s| team.iter().all(|t| !same(s, x, t, x) || same(s, y, t, y))),
        Formula::Const(x) => team.iter().all(|s| team.iter().all(|t| same(s, x, t, x))),
        Formula::Incl(x, y) => team.iter().all(|s| team.iter().any(|t| same(s, x, t, y))),
        Formula::Excl(x, y) => team.iter().all(|s| team.iter().all(|t| !same(s, x, t, y))),
        Formula::Anon(x, y) => team
            .iter()
            .all(|s| team.iter().any(|t| same(s, x, t, x) && !same(s, y, t, y))),
        Formula::And(a, b) => satisfies(a, team, semantics) && satisfies(b, team, semantics),
        Formula::Or(a, b) => split(a, b, team, semantics, 0, &mut vec![], &mut vec![]),
        Formula::Exists(v, a) => extend(a, *v, team, semantics, 0, &mut vec![]),
        Formula::Forall(v, a) => {
            let mut extended = Vec::new();
            for s in team {
                for value in 0..=1 {
                    let mut s = s.clone();
                    s[*v] = value;
                    extended.push(s);
                }
            }
            satisfies(a, &extended, semantics)
        }
    }
}

fn split(
    a: &Formula,
    b: &Formula,
    team: &Team,
    sem: Semantics,
    i: usize,
    left: &mut Team,
    right: &mut Team,
) -> bool {
    if i == team.len() {
        return satisfies(a, left, sem) && satisfies(b, right, sem);
    }
    // Each assignment goes left, right, or (only in lax semantics) to both.
    for choice in 1..=if sem == Semantics::Lax { 3 } else { 2 } {
        if choice & 1 != 0 {
            left.push(team[i].clone());
        }
        if choice & 2 != 0 {
            right.push(team[i].clone());
        }
        let holds = split(a, b, team, sem, i + 1, left, right);
        if choice & 1 != 0 {
            left.pop();
        }
        if choice & 2 != 0 {
            right.pop();
        }
        if holds {
            return true;
        }
    }
    false
}

fn extend(a: &Formula, v: Var, team: &Team, sem: Semantics, i: usize, extended: &mut Team) -> bool {
    if i == team.len() {
        return satisfies(a, extended, sem);
    }
    for choice in 1..=if sem == Semantics::Lax { 3 } else { 2 } {
        let len = extended.len();
        for value in 0..=1 {
            if choice & (1 << value) != 0 {
                let mut s = team[i].clone();
                s[v] = value;
                extended.push(s);
            }
        }
        let holds = extend(a, v, team, sem, i + 1, extended);
        extended.truncate(len);
        if holds {
            return true;
        }
    }
    false
}

#[cfg(test)]
mod tests {
    use super::*;
    use Formula::*;
    use Semantics::*;

    #[test]
    fn atoms_and_empty_team() {
        let full = assignments(&[0, 1], 2);
        let diagonal = vec![vec![0, 0], vec![1, 1]];
        let singleton = vec![vec![0, 1]];
        let cases = [
            (Eq(0, 1), diagonal.clone(), full.clone()),
            (Neq(0, 1), singleton.clone(), diagonal.clone()),
            (Dep(vec![0], vec![1]), diagonal.clone(), full.clone()),
            (Const(vec![0]), singleton.clone(), full.clone()),
            (Incl(vec![0], vec![1]), diagonal.clone(), singleton.clone()),
            (Excl(vec![0], vec![1]), singleton.clone(), diagonal.clone()),
            (Anon(vec![0], vec![1]), full.clone(), diagonal.clone()),
        ];
        for (f, yes, no) in cases {
            for sem in [Strict, Lax] {
                assert!(satisfies(&f, &yes, sem), "{f:?}");
                assert!(!satisfies(&f, &no, sem), "{f:?}");
                assert!(satisfies(&f, &vec![], sem), "{f:?}");
            }
        }
    }

    #[test]
    fn empty_tuples() {
        let team = vec![vec![0, 1]];
        for f in [Dep(vec![0], vec![]), Const(vec![]), Incl(vec![], vec![])] {
            assert!(satisfies(&f, &team, Lax));
        }
        for f in [Excl(vec![], vec![]), Anon(vec![0], vec![])] {
            assert!(!satisfies(&f, &team, Lax));
            assert!(satisfies(&f, &vec![], Lax));
        }
        assert!(satisfies(
            &Anon(vec![], vec![0]),
            &assignments(&[0], 2),
            Lax
        ));
    }

    #[test]
    fn existential_separates_semantics() {
        let f = Exists(2, Box::new(Anon(vec![], vec![2])));
        let t = vec![vec![0; 3]];
        assert!(satisfies(&f, &t, Lax));
        assert!(!satisfies(&f, &t, Strict));
        assert!(satisfies(&f, &vec![], Strict));
    }

    #[test]
    fn disjunction_separates_semantics() {
        // The two branches both need (0,0) as a witness.
        let f = Or(
            Box::new(Anon(vec![0], vec![1])),
            Box::new(Anon(vec![1], vec![0])),
        );
        let t = vec![vec![0, 0], vec![0, 1], vec![1, 0]];
        assert!(satisfies(&f, &t, Lax));
        assert!(!satisfies(&f, &t, Strict));
    }

    #[test]
    fn universal_and_nested_scopes() {
        let f = Forall(2, Box::new(Exists(3, Box::new(Eq(2, 3)))));
        for sem in [Strict, Lax] {
            assert!(satisfies(&f, &vec![vec![0; 4]], sem));
            assert!(!satisfies(
                &Forall(2, Box::new(Const(vec![2]))),
                &vec![vec![0; 3]],
                sem
            ));
        }
    }

    #[test]
    fn all_teams_including_sentences() {
        for k in 0..=2 {
            let universe = assignments(&(0..k).collect::<Vec<_>>(), 2);
            assert_eq!(universe.len(), 1 << k);
            let teams = (0..1 << universe.len())
                .map(|m| team_from_mask(&universe, m))
                .collect::<Vec<_>>();
            assert_eq!(teams.len(), [2, 4, 16][k]);
            assert!(teams[0].is_empty());
            assert_eq!(teams.last().unwrap(), &universe);
        }
    }
}
