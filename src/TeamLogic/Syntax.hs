module TeamLogic.Syntax
  ( VarName,
    PredName,
    Arity,
    Term (..),
    FOAtom (..),
    Formula (..),
    freeVars,
    prettyFormula,
  )
where

import Data.List (intercalate)
import Data.Set (Set)
import qualified Data.Set as S

type VarName = String

type PredName = String

type Arity = Int

data Term
  = TVar VarName
  | TConst String
  deriving (Eq, Ord, Show)

data FOAtom
  = Pred PredName [Term]
  | Eq Term Term
  deriving (Eq, Ord, Show)

data Formula
  = FOLit FOAtom
  | NegFOLit FOAtom
  | And Formula Formula
  | Or Formula Formula
  | Exists VarName Formula
  | Forall VarName Formula
  | Incl [VarName] [VarName]
  | Constancy [VarName]
  | Depend [VarName] [VarName]
  | Excl [VarName] [VarName]
  | Anon [VarName] [VarName]
  deriving (Eq, Show)

freeVars :: Formula -> Set VarName
freeVars formula =
  case formula of
    FOLit atom -> freeVarsFOAtom atom
    NegFOLit atom -> freeVarsFOAtom atom
    And lhs rhs -> S.union (freeVars lhs) (freeVars rhs)
    Or lhs rhs -> S.union (freeVars lhs) (freeVars rhs)
    Exists v f -> S.delete v (freeVars f)
    Forall v f -> S.delete v (freeVars f)
    Incl leftVars rightVars -> S.fromList (leftVars ++ rightVars)
    Constancy vars -> S.fromList vars
    Depend leftVars rightVars -> S.fromList (leftVars ++ rightVars)
    Excl leftVars rightVars -> S.fromList (leftVars ++ rightVars)
    Anon leftVars rightVars -> S.fromList (leftVars ++ rightVars)

freeVarsFOAtom :: FOAtom -> Set VarName
freeVarsFOAtom atom =
  case atom of
    Pred _ terms -> S.unions (map freeVarsTerm terms)
    Eq lhs rhs -> S.union (freeVarsTerm lhs) (freeVarsTerm rhs)

freeVarsTerm :: Term -> Set VarName
freeVarsTerm term =
  case term of
    TVar v -> S.singleton v
    TConst _ -> S.empty

prettyFormula :: Formula -> String
prettyFormula = unlines . prettyFormulaLines 0

prettyFormulaLines :: Int -> Formula -> [String]
prettyFormulaLines indent formula =
  case formula of
    FOLit atom ->
      (pad indent ++ "FOLit") : prettyFOAtomLines (indent + 2) atom
    NegFOLit atom ->
      (pad indent ++ "NegFOLit") : prettyFOAtomLines (indent + 2) atom
    And l r ->
      (pad indent ++ "And")
        : prettyFormulaLines (indent + 2) l
        ++ prettyFormulaLines (indent + 2) r
    Or l r ->
      (pad indent ++ "Or")
        : prettyFormulaLines (indent + 2) l
        ++ prettyFormulaLines (indent + 2) r
    Exists v f ->
      (pad indent ++ "Exists " ++ v) : prettyFormulaLines (indent + 2) f
    Forall v f ->
      (pad indent ++ "Forall " ++ v) : prettyFormulaLines (indent + 2) f
    Incl leftVars rightVars -> [pad indent ++ "Incl " ++ tuple leftVars ++ " <= " ++ tuple rightVars]
    Constancy vars -> [pad indent ++ "Constancy " ++ tuple vars]
    Depend leftVars rightVars -> [pad indent ++ "Depend " ++ tuple leftVars ++ " -> " ++ tuple rightVars]
    Excl leftVars rightVars -> [pad indent ++ "Excl " ++ tuple leftVars ++ " | " ++ tuple rightVars]
    Anon leftVars rightVars -> [pad indent ++ "Anon " ++ tuple leftVars ++ " " ++ tuple rightVars]
  where
    tuple xs = "(" ++ intercalate ", " xs ++ ")"

prettyFOAtomLines :: Int -> FOAtom -> [String]
prettyFOAtomLines indent atom =
  [pad indent ++ prettyFOAtom atom]

prettyFOAtom :: FOAtom -> String
prettyFOAtom atom =
  case atom of
    Pred p terms -> "Pred " ++ p ++ termSuffix terms
    Eq lhs rhs -> "Eq " ++ prettyTerm lhs ++ " = " ++ prettyTerm rhs
  where
    termSuffix [] = ""
    termSuffix xs = " (" ++ intercalate ", " (map prettyTerm xs) ++ ")"

prettyTerm :: Term -> String
prettyTerm term =
  case term of
    TVar v -> v
    TConst c -> c

pad :: Int -> String
pad n = replicate n ' '
