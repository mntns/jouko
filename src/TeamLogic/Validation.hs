module TeamLogic.Validation
  ( validateFormulaVariables,
  )
where

import Control.Monad (foldM, void)
import Data.Set (Set)
import qualified Data.Set as S
import TeamLogic.Syntax (Formula (..), VarName, freeVars)

-- Bound names are globally unique and disjoint from the initial context.
-- This keeps quantification an extension rather than an overwrite.
validateFormulaVariables :: Set VarName -> Formula -> Either String ()
validateFormulaVariables rootSchema formula = void (check S.empty formula)
  where
    free = freeVars formula
    check seen f =
      case f of
        And lhs rhs -> foldM check seen [lhs, rhs]
        Or lhs rhs -> foldM check seen [lhs, rhs]
        Exists var body -> checkBinder seen var body
        Forall var body -> checkBinder seen var body
        _ -> Right seen
    checkBinder seen var body
      | S.member var seen = conflict var "is quantified more than once"
      | S.member var free = conflict var "also occurs free in the formula"
      | S.member var rootSchema = conflict var "already belongs to the root-team schema"
      | otherwise = check (S.insert var seen) body
    conflict var reason =
      Left ("Bound variable " ++ var ++ " " ++ reason ++ "; bound variables must be renamed apart (use a fresh variable name)")
