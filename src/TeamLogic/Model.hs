module TeamLogic.Model
  ( AssignmentTuple,
    Model (..),
    TeamData (..),
    normalizeInstance,
    predicateHolds,
  )
where

import qualified Data.Map.Strict as M
import qualified Data.Set as S
import TeamLogic.Instance
import TeamLogic.Syntax

type AssignmentTuple = [Int]

data TeamData = TeamData
  { teamVars :: [VarName],
    teamAssignments :: S.Set AssignmentTuple
  }
  deriving (Eq, Show)

data Model = Model
  { modelDomain :: [String],
    modelPredicates :: M.Map PredName (S.Set AssignmentTuple),
    modelPredicateArities :: M.Map PredName Int,
    modelValueIds :: M.Map String Int,
    modelTeam :: TeamData
  }
  deriving (Eq, Show)

normalizeInstance :: InstanceDoc -> Either String Model
normalizeInstance inst = do
  let domainValues = instanceDomain inst
      valueIds = M.fromList (zip domainValues [0 ..])
  predicates <- traverse (normalizePredicate valueIds) (instancePredicates inst)
  let predicateSets = [(name, tuples) | (name, _, tuples) <- predicates]
      predicateArities = [(name, arity) | (name, arity, _) <- predicates]
  teamData <- normalizeTeam valueIds (instanceTeam inst)
  pure
    Model
      { modelDomain = domainValues,
        modelPredicates = M.fromList predicateSets,
        modelPredicateArities = M.fromList predicateArities,
        modelValueIds = valueIds,
        modelTeam = teamData
      }

predicateHolds :: Model -> PredName -> AssignmentTuple -> Bool
predicateHolds model predName tuple =
  maybe False (S.member tuple) (M.lookup predName (modelPredicates model))

normalizePredicate :: M.Map String Int -> PredicateDoc -> Either String (PredName, Int, S.Set AssignmentTuple)
normalizePredicate valueIds (PredicateDoc name tuples) = do
  normalized <- traverse (traverse (lookupValueId valueIds)) tuples
  let arity = case normalized of
        [] -> 0
        tuple : _ -> length tuple
  pure (name, arity, S.fromList normalized)

normalizeTeam :: M.Map String Int -> TeamDoc -> Either String TeamData
normalizeTeam valueIds teamDoc = do
  assignments <- traverse (traverse (lookupValueId valueIds)) (teamAssignmentsDoc teamDoc)
  pure
    TeamData
      { teamVars = teamVarsDoc teamDoc,
        teamAssignments = S.fromList assignments
      }

lookupValueId :: M.Map String Int -> String -> Either String Int
lookupValueId valueIds value =
  case M.lookup value valueIds of
    Just valueId -> Right valueId
    Nothing -> Left ("Unknown domain value in instance: " ++ value)
