{-# LANGUAGE LambdaCase #-}

module TeamLogic.IR.Render
  ( renderIR,
    renderSchema,
    renderStructure,
    renderTeam,
  )
where

import qualified Data.List as L
import qualified Data.Map.Strict as M
import Data.Set (Set)
import qualified Data.Set as S
import TeamLogic.IR
import TeamLogic.Syntax (Term (..))

renderIR :: IR -> String
renderIR p =
  unlines
    ( ["root " ++ renderNodeId (root p), "nodes:"]
        ++ map renderNodeLine (M.toAscList (nodes p))
        ++ ["ops:"]
        ++ map renderOpLine (M.toAscList (ops p))
    )

renderStructure :: Structure -> String
renderStructure sigma =
  unlines
    ( ["domain: " ++ renderTuple (map show (S.toAscList (dom sigma))), "constants:"]
        ++ map renderConstLine (M.toAscList (consts sigma))
        ++ ["relations:"]
        ++ map renderRelLine (M.toAscList (rel sigma))
    )

renderTeam :: Team -> String
renderTeam team
  | S.null team = "{}"
  | otherwise = unlines (map renderAssignment (S.toAscList team))

renderNodeLine :: (NodeId, Schema) -> String
renderNodeLine (nodeId, schema) = "  " ++ renderNodeId nodeId ++ " : " ++ renderSchema schema

renderOpLine :: (OpId, Op) -> String
renderOpLine (opId, op) =
  "  o" ++ show opId ++ " : " ++ case op of
    Conjunction p l r -> render p "conj" [l, r]
    Split mode p l r -> render p ("split-" ++ variant mode) [l, r]
    Universal x p c -> render p ("forall " ++ x) [c]
    Existential mode x p c -> render p ("exists-" ++ variant mode ++ " " ++ x) [c]
    Require constraint n -> render n (renderConstraint constraint) []
  where
    render n label outputs = "[" ++ renderNodeId n ++ "] " ++ label ++ renderOutputs outputs
    variant Lax = "lax"
    variant Strict = "strict"

renderRelLine :: (RelSym, Set [Dom]) -> String
renderRelLine (name, tuples) =
  "  " ++ name ++ " = " ++ renderTupleList (map (map show) (S.toAscList tuples))

renderConstLine :: (String, Dom) -> String
renderConstLine (name, value) = "  " ++ name ++ " = " ++ show value

renderAssignment :: Assignment -> String
renderAssignment assignment =
  "{" ++ L.intercalate ", " [var ++ "=" ++ show value | (var, value) <- M.toAscList assignment] ++ "}"

renderSchema :: Schema -> String
renderSchema = renderTuple . S.toAscList

renderOutputs :: [NodeId] -> String
renderOutputs [] = ""
renderOutputs ns = " -> [" ++ L.intercalate ", " (map renderNodeId ns) ++ "]"

renderNodeId :: NodeId -> String
renderNodeId nodeId = "n" ++ show nodeId

renderConstraint :: Constraint -> String
renderConstraint = \case
  CAtom r xs -> r ++ renderTerms xs
  CNegAtom r xs -> "not " ++ r ++ renderTerms xs
  CEq x y -> renderTerm x ++ " = " ++ renderTerm y
  CNeq x y -> renderTerm x ++ " != " ++ renderTerm y
  CDep xs y -> "dep " ++ renderTuple xs ++ " -> " ++ y
  CInc xs ys -> "incl " ++ renderTuple xs ++ " <= " ++ renderTuple ys
  CExc xs ys -> "excl " ++ renderTuple xs ++ " | " ++ renderTuple ys
  CAnon xs ys -> "anon " ++ renderTuple xs ++ " " ++ renderTuple ys
  CIndep xs ys zs -> "indep " ++ renderTuple ys ++ " _" ++ renderTuple xs ++ "_ " ++ renderTuple zs

renderTerms :: [Term] -> String
renderTerms = renderTuple . map renderTerm

renderTerm :: Term -> String
renderTerm term =
  case term of
    TVar v -> v
    TConst c -> c

renderTuple :: [String] -> String
renderTuple xs = "(" ++ L.intercalate ", " xs ++ ")"

renderTupleList :: [[String]] -> String
renderTupleList xss = "[" ++ L.intercalate ", " (map renderTuple xss) ++ "]"
