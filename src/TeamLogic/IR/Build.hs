{-# LANGUAGE LambdaCase #-}

module TeamLogic.IR.Build (buildIR, buildSentenceIR) where

import Control.Monad.State.Strict (State, execState, gets, modify')
import Data.Foldable (traverse_)
import qualified Data.Map.Strict as M
import qualified Data.Set as S
import TeamLogic.IR.Types
import TeamLogic.Syntax (FOAtom (..), Formula (..))
import TeamLogic.Validation (validateFormulaVariables)

buildIR :: SemanticVariant -> Schema -> Formula -> Either String IR
buildIR mode schema formula = do
  validateFormulaVariables schema formula
  let start = NodeId 0
      initial = IR (M.singleton start schema) M.empty start
  pure (execState (translate mode schema start formula) initial)

buildSentenceIR :: SemanticVariant -> Formula -> Either String IR
buildSentenceIR mode = buildIR mode S.empty

-- Nodes and operations are only appended, in translation order.
freshNode :: Schema -> State IR NodeId
freshNode schema = do
  n <- gets (NodeId . M.size . nodes)
  modify' (\p -> p {nodes = M.insert n schema (nodes p)})
  pure n

addOp :: Op -> State IR ()
addOp op = modify' $ \p ->
  p {ops = M.insert (OpId (M.size (ops p))) op (ops p)}

translate :: SemanticVariant -> Schema -> NodeId -> Formula -> State IR ()
translate mode schema node = \case
  FOLit (Pred r xs) -> require (CAtom r xs)
  FOLit (Eq x y) -> require (CEq x y)
  NegFOLit (Pred r xs) -> require (CNegAtom r xs)
  NegFOLit (Eq x y) -> require (CNeq x y)
  And lhs rhs -> branch Conjunction lhs rhs
  Or lhs rhs -> branch (Split mode) lhs rhs
  Exists x body -> quantify (Existential mode) x body
  Forall x body -> quantify Universal x body
  Incl xs ys -> require (CInc xs ys)
  Constancy xs -> traverse_ (require . CDep []) xs
  Depend xs ys -> traverse_ (require . CDep xs) ys
  Excl xs ys -> require (CExc xs ys)
  Anon xs ys -> require (CAnon xs ys)
  where
    require c = addOp (Require c node)
    branch op lhs rhs = do
      l <- freshNode schema
      r <- freshNode schema
      addOp (op node l r)
      translate mode schema l lhs
      translate mode schema r rhs
    quantify op x body = do
      let extended = S.insert x schema
      child <- freshNode extended
      addOp (op x node child)
      translate mode extended child body
