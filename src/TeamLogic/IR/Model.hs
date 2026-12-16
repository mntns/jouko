module TeamLogic.IR.Model
  ( structureFromModel,
    teamFromModel,
    prepareLowering,
  )
where

import Control.Monad (unless, when)
import Data.Map.Strict (Map)
import qualified Data.Map.Strict as M
import Data.Set (Set)
import qualified Data.Set as S
import TeamLogic.IR (Constraint (..), IR (..), Op (..), Schema, Structure (..), Team)
import TeamLogic.Model (Model (..), TeamData (..))
import TeamLogic.Syntax (PredName, Term (..))

structureFromModel :: Model -> Structure
structureFromModel model =
  Structure
    { dom = S.fromList (M.elems (modelValueIds model)),
      rel = modelPredicates model,
      consts = modelValueIds model
    }

teamFromModel :: Model -> Team
teamFromModel model =
  S.fromList
    [ M.fromList (zip vars tuple)
    | tuple <- S.toList (teamAssignments (modelTeam model))
    ]
  where
    vars = teamVars (modelTeam model)

-- Both public backends accept hand-built IR. Check its schemas before generating
-- tuples or rules, and resolve the arities of relations with no input facts.
prepareLowering :: Model -> IR -> Either String (Map PredName Int)
prepareLowering model ir = do
  rootSchema <- schemaOf (root ir)
  let team = modelTeam model
      width = S.size rootSchema
  unless (rootSchema == S.fromList (teamVars team) && width == length (teamVars team)) $
    Left "Root IR schema does not match the input team"
  unless (all ((== width) . length) (teamAssignments team)) $
    Left "Root team assignment has the wrong arity"
  mapM_ checkOp (ops ir)
  resolveSignature model ir
  where
    schemaOf n = maybe (Left ("Unknown IR node: " ++ show n)) Right (M.lookup n (nodes ir))
    expect n expected = do
      actual <- schemaOf n
      unless (actual == expected) $
        Left ("Unexpected schema at node " ++ show n ++ ": expected " ++ show expected ++ ", got " ++ show actual)
    checkOp op = case op of
      Conjunction p l r -> branch p l r
      Split _ p l r -> branch p l r
      Universal x p c -> quantify x p c
      Existential _ x p c -> quantify x p c
      Require constraint n -> do
        schema <- schemaOf n
        checkConstraint model schema constraint
    branch p l r = do
      schema <- schemaOf p
      expect l schema
      expect r schema
    quantify x p c = do
      schema <- schemaOf p
      when (S.member x schema) (Left ("Quantifier must introduce a fresh variable: " ++ x))
      expect c (S.insert x schema)

checkConstraint :: Model -> Schema -> Constraint -> Either String ()
checkConstraint model schema constraint = case constraint of
  CAtom _ terms -> mapM_ checkTerm terms
  CNegAtom _ terms -> mapM_ checkTerm terms
  CEq x y -> mapM_ checkTerm [x, y]
  CNeq x y -> mapM_ checkTerm [x, y]
  CDep xs y -> mapM_ checkVar (y : xs)
  CInc xs ys -> checkPair "Inclusion" xs ys
  CExc xs ys -> checkPair "Exclusion" xs ys
  CAnon xs ys -> mapM_ checkVar (xs ++ ys)
  CIndep xs ys zs -> mapM_ checkVar (xs ++ ys ++ zs)
  where
    checkPair label xs ys = do
      unless (length xs == length ys) (Left (label ++ " expects tuples of equal length"))
      mapM_ checkVar (xs ++ ys)
    checkVar x = unless (S.member x schema) (Left ("Variable " ++ x ++ " is not available in node schema " ++ show schema))
    checkTerm (TVar x) = checkVar x
    checkTerm (TConst name) =
      unless (M.member name (modelValueIds model)) (Left ("Unknown constant in formula: " ++ name))

resolveSignature :: Model -> IR -> Either String (Map PredName Int)
resolveSignature model ir = do
  let usages = relationUsageArities ir
      names = M.keysSet (modelPredicates model) `S.union` M.keysSet usages
  mapM_ (validateRelation model usages) names
  pure (M.fromSet (resolveArity usages) names)
  where
    resolveArity usages name = case M.lookup name usages >>= S.lookupMin of
      Just arity -> arity
      Nothing -> M.findWithDefault 0 name (modelPredicateArities model)

relationUsageArities :: IR -> Map PredName (Set Int)
relationUsageArities ir = M.fromListWith S.union (concatMap usages (M.elems (ops ir)))
  where
    usages op =
      case op of
        Require (CAtom name terms) _ -> [(name, S.singleton (length terms))]
        Require (CNegAtom name terms) _ -> [(name, S.singleton (length terms))]
        _ -> []

validateRelation :: Model -> Map PredName (Set Int) -> PredName -> Either String ()
validateRelation model usageArities name = do
  let tuples = M.findWithDefault S.empty name (modelPredicates model)
      tupleArities = S.map length tuples
      usedArities = M.findWithDefault S.empty name usageArities
  when (S.size tupleArities > 1) $
    Left ("Relation " ++ name ++ " contains tuples with inconsistent arities: " ++ show (S.toAscList tupleArities))
  when (S.size usedArities > 1) $
    Left ("Relation " ++ name ++ " is used with inconsistent arities: " ++ show (S.toAscList usedArities))
  case (S.lookupMin tupleArities, S.lookupMin usedArities) of
    (Just actual, Just expected)
      | actual /= expected -> Left ("Relation " ++ name ++ " has arity " ++ show actual ++ " but is used with arity " ++ show expected)
    _ -> pure ()
