module TeamLogic.SAT
  ( CNF (..),
    ConstancyStrategy (..),
    lowerToCNF,
    renderCNFLines,
    renderDIMACSLines,
  )
where

import Control.Monad (foldM, replicateM)
import Control.Monad.Except (throwError)
import Control.Monad.State.Strict (StateT, evalStateT, gets, modify')
import Data.List (tails)
import Data.Map.Strict (Map)
import qualified Data.Map.Strict as M
import Data.Set (Set)
import qualified Data.Set as S
import TeamLogic.IR
  ( Constraint (..),
    Dom,
    IR (..),
    NodeId,
    Op (..),
    SemanticVariant (..),
  )
import TeamLogic.IR.Model (prepareLowering, teamFromModel)
import TeamLogic.Model (Model (..), predicateHolds)
import TeamLogic.Syntax (FOAtom (..), Term (..), VarName)

data ConstancyStrategy
  = ConstancyAsDependence
  | ConstancyAsSmallDNF
  deriving (Eq, Show)

data LowerEnv = LowerEnv
  { leConstancy :: ConstancyStrategy,
    leModel :: Model,
    leIR :: IR,
    leRootTeam :: Set (Map VarName Dom),
    leNodeVars :: Map NodeId [VarName],
    leDomain :: [Dom]
  }

data LowerState = LowerState
  { lsNextAtom :: Int,
    lsAtomTable :: Map AtomKey AtomRef
  }

data AtomKey = AtomKey NodeId [Dom]
  deriving (Eq, Ord, Show)

newtype AtomRef = AtomRef Int
  deriving (Eq, Ord, Show)

data Lit
  = Pos AtomRef
  | Neg AtomRef
  deriving (Eq, Ord, Show)

newtype Clause = Clause [Lit]
  deriving (Eq, Ord, Show)

data Prop
  = PTrue
  | PFalse
  | PAtom AtomRef
  | PNot Prop
  | PAnd [Prop]
  | POr [Prop]
  | PImp Prop Prop
  | PIff Prop Prop
  deriving (Eq, Show)

data Lowered = Lowered
  { loweredClauses :: [Clause],
    loweredProps :: [Prop]
  }

data CNF = CNF
  { cnfNumVars :: Int,
    cnfClauses :: [String]
  }
  deriving (Eq, Show)

type Lower a = StateT LowerState (Either String) a

lowerToCNF :: ConstancyStrategy -> Model -> IR -> Either String CNF
lowerToCNF strategy model ir = do
  _ <- prepareLowering model ir
  evalStateT (buildCNF env) initialState
  where
    env =
      LowerEnv
        { leConstancy = strategy,
          leModel = model,
          leIR = ir,
          leRootTeam = teamFromModel model,
          leNodeVars = fmap S.toAscList (nodes ir),
          leDomain = [0 .. length (modelDomain model) - 1]
        }
    initialState = LowerState {lsNextAtom = 1, lsAtomTable = M.empty}

renderCNFLines :: CNF -> [String]
renderCNFLines cnf = header : cnfClauses cnf
  where
    header = "p cnf " ++ show (cnfNumVars cnf) ++ " " ++ show (length (cnfClauses cnf))

renderDIMACSLines :: CNF -> [String]
renderDIMACSLines cnf = header : map (++ " 0") (cnfClauses cnf)
  where
    header = "p cnf " ++ show (cnfNumVars cnf) ++ " " ++ show (length (cnfClauses cnf))

buildCNF :: LowerEnv -> Lower CNF
buildCNF env = do
  lowered <- lowerRootTeam env
  parts <- traverse (lowerOp env) (M.elems (ops (leIR env)))
  let lowered' = lowered <> mconcat parts
  propClauses <- fmap concat (mapM lowerPropToClauses (loweredProps lowered'))
  atomCount <- gets (subtract 1 . lsNextAtom)
  pure
    CNF
      { cnfNumVars = atomCount,
        cnfClauses = map renderClause (loweredClauses lowered' ++ propClauses)
      }

instance Semigroup Lowered where
  Lowered cs ps <> Lowered ds qs = Lowered (cs <> ds) (ps <> qs)

instance Monoid Lowered where
  mempty = Lowered [] []

lowerRootTeam :: LowerEnv -> Lower Lowered
lowerRootTeam env = do
  rootVars <- lookupNodeVars env (root (leIR env))
  let tuples = allTuples env rootVars
  clauses <- mapM (lowerTuple rootVars) tuples
  pure (Lowered clauses [])
  where
    lowerTuple rootVars tuple = do
      atomRef <- atomFor (root (leIR env)) tuple
      let assignment = M.fromList (zip rootVars tuple)
          lit = if S.member assignment (leRootTeam env) then Pos atomRef else Neg atomRef
      pure (Clause [lit])

lowerOp :: LowerEnv -> Op -> Lower Lowered
lowerOp env op =
  case op of
    Conjunction p l r -> lowerConjunction env p l r
    Split mode p l r -> lowerSplit env mode p l r
    Universal x p c -> lowerForall env x p c
    Existential mode x p c -> lowerExists env mode x p c
    Require constraint nodeId -> lowerConstraint env constraint nodeId

lowerConstraint :: LowerEnv -> Constraint -> NodeId -> Lower Lowered
lowerConstraint env constraint nodeId =
  case constraint of
    CAtom relSym terms -> lowerFOConstraint env nodeId (Pred relSym terms) False
    CNegAtom relSym terms -> lowerFOConstraint env nodeId (Pred relSym terms) True
    CEq lhs rhs -> lowerFOConstraint env nodeId (Eq lhs rhs) False
    CNeq lhs rhs -> lowerFOConstraint env nodeId (Eq lhs rhs) True
    CDep [] rightVar -> lowerConstancy env nodeId rightVar
    CDep leftVars rightVar -> lowerDependence env nodeId leftVars rightVar
    CInc leftVars rightVars -> lowerInclusion env nodeId leftVars rightVars
    CExc leftVars rightVars -> lowerExclusion env nodeId leftVars rightVars
    CAnon leftVars rightVars -> lowerAnonymity env nodeId leftVars rightVars
    CIndep {} -> throwError "Independence atoms are not implemented"

lowerForall :: LowerEnv -> VarName -> NodeId -> NodeId -> Lower Lowered
lowerForall env x parent child = do
  parentVars <- lookupNodeVars env parent
  let extend = tupleExtension parentVars x
  clauses <- concat <$> traverse (lowerParent extend) (allTuples env parentVars)
  pure (Lowered clauses [])
  where
    lowerParent extend tuple = do
      parentAtom <- atomFor parent tuple
      concat <$> traverse (lowerValue parentAtom . extend tuple) (leDomain env)
    lowerValue parentAtom tuple = do
      childAtom <- atomFor child tuple
      pure [Clause [Neg parentAtom, Pos childAtom], Clause [Neg childAtom, Pos parentAtom]]

lowerExists :: LowerEnv -> SemanticVariant -> VarName -> NodeId -> NodeId -> Lower Lowered
lowerExists env mode x parent child = do
  parentVars <- lookupNodeVars env parent
  let extend = tupleExtension parentVars x
  clauses <- concat <$> traverse (lowerParent extend) (allTuples env parentVars)
  pure (Lowered clauses [])
  where
    lowerParent extend tuple = do
      parentAtom <- atomFor parent tuple
      childAtoms <- mapM (atomFor child . extend tuple) (leDomain env)
      let cover = Clause (Neg parentAtom : map Pos childAtoms)
          back = map (\childAtom -> Clause [Neg childAtom, Pos parentAtom]) childAtoms
          exclusivity =
            case mode of
              Lax -> []
              Strict -> [Clause [Neg leftAtom, Neg rightAtom] | (leftAtom, rightAtom) <- orderedPairs childAtoms]
      pure (cover : back ++ exclusivity)

lowerConjunction :: LowerEnv -> NodeId -> NodeId -> NodeId -> Lower Lowered
lowerConjunction env parent leftNode rightNode = do
  parentVars <- lookupNodeVars env parent
  clauses <- concat <$> traverse lowerTuple (allTuples env parentVars)
  pure (Lowered clauses [])
  where
    lowerTuple tuple = do
      parentAtom <- atomFor parent tuple
      childAtoms <- mapM (`atomFor` tuple) [leftNode, rightNode]
      pure
        [ clause
        | childAtom <- childAtoms,
          clause <- [Clause [Neg parentAtom, Pos childAtom], Clause [Neg childAtom, Pos parentAtom]]
        ]

lowerSplit :: LowerEnv -> SemanticVariant -> NodeId -> NodeId -> NodeId -> Lower Lowered
lowerSplit env mode parent leftNode rightNode = do
  parentVars <- lookupNodeVars env parent
  clauses <- concat <$> traverse lowerTuple (allTuples env parentVars)
  pure (Lowered clauses [])
  where
    lowerTuple tuple = do
      parentAtom <- atomFor parent tuple
      leftAtom <- atomFor leftNode tuple
      rightAtom <- atomFor rightNode tuple
      let base =
            [ Clause [Neg parentAtom, Pos leftAtom, Pos rightAtom],
              Clause [Neg leftAtom, Pos parentAtom],
              Clause [Neg rightAtom, Pos parentAtom]
            ]
          exclusivity =
            case mode of
              Lax -> []
              Strict -> [Clause [Neg leftAtom, Neg rightAtom]]
      pure (base ++ exclusivity)

lowerFOConstraint :: LowerEnv -> NodeId -> FOAtom -> Bool -> Lower Lowered
lowerFOConstraint env nodeId atom negated = do
  vars <- lookupNodeVars env nodeId
  clauses <- concat <$> traverse (lowerTuple vars) (allTuples env vars)
  pure (Lowered clauses [])
  where
    lowerTuple vars tuple = do
      let assignment = M.fromList (zip vars tuple)
          holds = evalFOAtom (leModel env) assignment atom
          violates = if negated then holds else not holds
      if violates
        then do
          atomRef <- atomFor nodeId tuple
          pure [Clause [Neg atomRef]]
        else pure []

lowerDependence :: LowerEnv -> NodeId -> [VarName] -> VarName -> Lower Lowered
lowerDependence env nodeId leftVars rightVar = do
  tuples <- projectedTuples env nodeId leftVars [rightVar]
  clauses <- pairwiseClauses tuples $ \a b ->
    if leftProjection a == leftProjection b && rightProjection a /= rightProjection b
      then do
        leftAtom <- atomFor nodeId (fullTuple a)
        rightAtom <- atomFor nodeId (fullTuple b)
        pure (Just (Clause [Neg leftAtom, Neg rightAtom]))
      else pure Nothing
  pure (Lowered clauses [])

lowerConstancy :: LowerEnv -> NodeId -> VarName -> Lower Lowered
lowerConstancy env nodeId var
  | leConstancy env == ConstancyAsSmallDNF = lowerConstancyAsSmallDNF env nodeId var
  | otherwise = lowerDependence env nodeId [] var

lowerConstancyAsSmallDNF :: LowerEnv -> NodeId -> VarName -> Lower Lowered
lowerConstancyAsSmallDNF env nodeId var = do
  tuples <- projectedTuples env nodeId [] [var]
  branches <- mapM (lowerBranch tuples) (leDomain env)
  pure (Lowered [] [POr branches])
  where
    lowerBranch tuples chosenValue = do
      literals <- mapM lowerLiteral [fullTuple t | t <- tuples, rightProjection t /= [chosenValue]]
      pure (PAnd literals)
    lowerLiteral tuple = PNot . PAtom <$> atomFor nodeId tuple

lowerInclusion :: LowerEnv -> NodeId -> [VarName] -> [VarName] -> Lower Lowered
lowerInclusion env nodeId leftVars rightVars = do
  tuples <- projectedTuples env nodeId leftVars rightVars
  clauses <- mapM (lowerTuple tuples) tuples
  pure (Lowered clauses [])
  where
    lowerTuple tuples source = do
      let witnesses = [fullTuple t | t <- tuples, rightProjection t == leftProjection source]
      lhs <- atomFor nodeId (fullTuple source)
      rhs <- mapM (atomFor nodeId) witnesses
      pure (Clause (Neg lhs : map Pos rhs))

lowerExclusion :: LowerEnv -> NodeId -> [VarName] -> [VarName] -> Lower Lowered
lowerExclusion env nodeId leftVars rightVars = do
  tuples <- projectedTuples env nodeId leftVars rightVars
  let conflicts = [(fullTuple a, fullTuple b) | a <- tuples, b <- tuples, leftProjection a == rightProjection b]
  clauses <- mapM lowerPair conflicts
  pure (Lowered clauses [])
  where
    lowerPair (tuple1, tuple2) = do
      leftAtom <- atomFor nodeId tuple1
      rightAtom <- atomFor nodeId tuple2
      pure (Clause [Neg leftAtom, Neg rightAtom])

lowerAnonymity :: LowerEnv -> NodeId -> [VarName] -> [VarName] -> Lower Lowered
lowerAnonymity env nodeId leftVars rightVars = do
  tuples <- projectedTuples env nodeId leftVars rightVars
  clauses <- mapM (lowerTuple tuples) tuples
  pure (Lowered clauses [])
  where
    lowerTuple tuples source = do
      let witnesses = [fullTuple t | t <- tuples, leftProjection t == leftProjection source, rightProjection t /= rightProjection source]
      lhs <- atomFor nodeId (fullTuple source)
      rhs <- mapM (atomFor nodeId) witnesses
      pure (Clause (Neg lhs : map Pos rhs))

lowerPropToClauses :: Prop -> Lower [Clause]
lowerPropToClauses prop = do
  (rootAtom, clauses) <- tseitin prop
  pure (clauses ++ [Clause [Pos rootAtom]])

tseitin :: Prop -> Lower (AtomRef, [Clause])
tseitin prop =
  case prop of
    PAtom atomRef -> pure (atomRef, [])
    PTrue -> do
      atomRef <- freshAuxAtom
      pure (atomRef, [Clause [Pos atomRef]])
    PFalse -> do
      atomRef <- freshAuxAtom
      pure (atomRef, [Clause [Neg atomRef]])
    PNot inner -> do
      (innerAtom, innerClauses) <- tseitin inner
      atomRef <- freshAuxAtom
      pure
        ( atomRef,
          innerClauses
            ++ [ Clause [Neg atomRef, Neg innerAtom],
                 Clause [Pos atomRef, Pos innerAtom]
               ]
        )
    PAnd parts -> tseitinAnd parts
    POr parts -> tseitinOr parts
    PImp left right -> tseitin (POr [PNot left, right])
    PIff left right -> tseitin (PAnd [PImp left right, PImp right left])

tseitinAnd :: [Prop] -> Lower (AtomRef, [Clause])
tseitinAnd [] = tseitin PTrue
tseitinAnd [part] = tseitin part
tseitinAnd parts = do
  lowered <- mapM tseitin parts
  atomRef <- freshAuxAtom
  let childAtoms = map fst lowered
      childClauses = concatMap snd lowered
      forward = map (\childAtom -> Clause [Neg atomRef, Pos childAtom]) childAtoms
      backward = Clause (Pos atomRef : map Neg childAtoms)
  pure (atomRef, childClauses ++ forward ++ [backward])

tseitinOr :: [Prop] -> Lower (AtomRef, [Clause])
tseitinOr [] = tseitin PFalse
tseitinOr [part] = tseitin part
tseitinOr parts = do
  lowered <- mapM tseitin parts
  atomRef <- freshAuxAtom
  let childAtoms = map fst lowered
      childClauses = concatMap snd lowered
      forward = Clause (Neg atomRef : map Pos childAtoms)
      backward = map (\childAtom -> Clause [Neg childAtom, Pos atomRef]) childAtoms
  pure (atomRef, childClauses ++ forward : backward)

renderClause :: Clause -> String
renderClause (Clause lits) = unwords (map renderLit lits)

renderLit :: Lit -> String
renderLit lit =
  case lit of
    Pos (AtomRef atomId) -> show atomId
    Neg (AtomRef atomId) -> '-' : show atomId

atomFor :: NodeId -> [Dom] -> Lower AtomRef
atomFor nodeId tuple = do
  st <- gets lsAtomTable
  let key = AtomKey nodeId tuple
  case M.lookup key st of
    Just atomRef -> pure atomRef
    Nothing -> do
      atomId <- gets lsNextAtom
      let atomRef = AtomRef atomId
      modify' $ \state ->
        state
          { lsNextAtom = atomId + 1,
            lsAtomTable = M.insert key atomRef (lsAtomTable state)
          }
      pure atomRef

freshAuxAtom :: Lower AtomRef
freshAuxAtom = do
  atomId <- gets lsNextAtom
  modify' $ \state -> state {lsNextAtom = atomId + 1}
  pure (AtomRef atomId)

lookupNodeVars :: LowerEnv -> NodeId -> Lower [VarName]
lookupNodeVars env nodeId =
  case M.lookup nodeId (leNodeVars env) of
    Just vars -> pure vars
    Nothing -> throwError ("Unknown node: " ++ show nodeId)

allTuples :: LowerEnv -> [VarName] -> [[Dom]]
allTuples env vars = replicateM (length vars) (leDomain env)

orderedPairs :: [a] -> [(a, a)]
orderedPairs xs = [(x, y) | x : rest <- tails xs, y <- rest]

pairwiseClauses :: [a] -> (a -> a -> Lower (Maybe b)) -> Lower [b]
pairwiseClauses xs mkClause = go xs []
  where
    go [] acc = pure (reverse acc)
    go (current : rest) acc = do
      acc' <- foldM step acc rest
      go rest acc'
      where
        step accSoFar other = do
          result <- mkClause current other
          pure (maybe accSoFar (: accSoFar) result)

data ProjectedTuple = ProjectedTuple
  { fullTuple :: [Dom],
    leftProjection :: [Dom],
    rightProjection :: [Dom]
  }

-- prepareLowering checks both projections against the schema. Each tuple
-- generated below has exactly one value for every variable in that schema.
projectedTuples :: LowerEnv -> NodeId -> [VarName] -> [VarName] -> Lower [ProjectedTuple]
projectedTuples env nodeId xs ys = do
  vars <- lookupNodeVars env nodeId
  let project tuple =
        let assignment = M.fromAscList (zip vars tuple)
            values = map (assignment M.!)
         in ProjectedTuple tuple (values xs) (values ys)
  pure (map project (allTuples env vars))

-- Node schemas are sorted, so a quantifier inserts one column at a fixed offset.
tupleExtension :: [VarName] -> VarName -> [Dom] -> Dom -> [Dom]
tupleExtension parent x =
  let offset = length (takeWhile (< x) parent)
   in \tuple value ->
        let (prefix, suffix) = splitAt offset tuple
         in prefix ++ value : suffix

evalFOAtom :: Model -> Map VarName Dom -> FOAtom -> Bool
evalFOAtom model assignment atom =
  case atom of
    Pred name terms -> maybe False (predicateHolds model name) (traverse (evalTerm model assignment) terms)
    Eq lhs rhs ->
      case (evalTerm model assignment lhs, evalTerm model assignment rhs) of
        (Just leftValue, Just rightValue) -> leftValue == rightValue
        _ -> False

evalTerm :: Model -> Map VarName Dom -> Term -> Maybe Dom
evalTerm model assignment term =
  case term of
    TVar var -> M.lookup var assignment
    TConst constant -> M.lookup constant (modelValueIds model)
