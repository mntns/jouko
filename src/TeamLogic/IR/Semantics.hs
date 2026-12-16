module TeamLogic.IR.Semantics
  ( extend,
    extendU,
    extendH,
    extendG,
    Transformer (..),
    Witness (..),
    TeamAsg,
    WitnessAsg,
    stepOK,
    constraintOK,
    realizes,
    emptyTeam,
    unitTeam,
  )
where

import Data.Map.Strict (Map)
import qualified Data.Map.Strict as M
import Data.Set (Set)
import qualified Data.Set as S
import TeamLogic.IR.Types
import TeamLogic.Syntax (Term (..))

extend :: Var -> Dom -> Team -> Team
extend x a = S.map (M.insert x a)

extendU :: Set Dom -> Var -> Team -> Team
extendU d x t =
  S.fromList
    [ M.insert x a s
    | s <- S.toList t,
      a <- S.toList d
    ]

extendH :: Var -> (Assignment -> Dom) -> Team -> Team
extendH x h = S.map (\s -> M.insert x (h s) s)

extendG :: Var -> (Assignment -> Set Dom) -> Team -> Team
extendG x g t =
  S.fromList
    [ M.insert x a s
    | s <- S.toList t,
      a <- S.toList (g s)
    ]

data Transformer
  = TForAll Var
  | TExists SemanticVariant Var
  | TSplit SemanticVariant
  | TConj
  deriving (Eq, Show)

data Witness
  = WTriv
  | WLax (Map Assignment (Set Dom))
  | WStrict (Map Assignment Dom)
  | WSplit Team Team
  deriving (Eq, Show)

type TeamAsg = Map NodeId Team

type WitnessAsg = Map OpId Witness

stepOK :: Structure -> Transformer -> [Team] -> [Team] -> Witness -> Bool
stepOK sigma t ins outs w =
  case (t, ins, outs, w) of
    (TConj, [xi], [y, z], WTriv) -> y == xi && z == xi
    (TForAll x, [xi], [xo], WTriv) -> xo == extendU (dom sigma) x xi
    (TExists Strict x, [xi], [xo], WStrict h) ->
      case traverse (`M.lookup` h) (S.toAscList xi) of
        Nothing -> False
        Just vals ->
          all (\a -> S.member a (dom sigma)) vals
            && xo == S.fromList [M.insert x a s | (s, a) <- zip (S.toAscList xi) vals]
    (TExists Lax x, [xi], [xo], WLax g) ->
      case traverse (`M.lookup` g) (S.toAscList xi) of
        Nothing -> False
        Just chosenSets ->
          all (\ds -> not (S.null ds) && S.isSubsetOf ds (dom sigma)) chosenSets
            && xo == S.fromList [M.insert x a s | (s, ds) <- zip (S.toAscList xi) chosenSets, a <- S.toList ds]
    (TSplit Lax, [xi], [y, z], WSplit y' z') ->
      y == y' && z == z' && S.union y z == xi
    (TSplit Strict, [xi], [y, z], WSplit y' z') ->
      y == y' && z == z' && S.union y z == xi && S.null (S.intersection y z)
    _ -> False

constraintOK :: Structure -> Constraint -> [Team] -> Bool
constraintOK sigma c [t] =
  case c of
    CAtom r xs -> all (holdsTuple (getR r) . evalTerms xs) ts
    CNegAtom r xs -> all (notHoldsTuple (getR r) . evalTerms xs) ts
    CEq x y -> all (holdsBinary sigma (==) x y) ts
    CNeq x y -> all (holdsBinary sigma (/=) x y) ts
    CDep xs y ->
      and
        [ case (project xs s, project xs s', M.lookup y s, M.lookup y s') of
            (Just lhs, Just rhs, Just y1, Just y2) -> lhs /= rhs || y1 == y2
            _ -> False
        | s <- ts,
          s' <- ts
        ]
    CInc xs ys ->
      all
        ( \s -> case project xs s of
            Nothing -> False
            Just lhs -> any (\s' -> project ys s' == Just lhs) ts
        )
        ts
    CExc xs ys ->
      and
        [ case (project xs s, project ys s') of
            (Just lhs, Just rhs) -> lhs /= rhs
            _ -> False
        | s <- ts,
          s' <- ts
        ]
    CAnon xs ys ->
      all
        ( \s -> case (project xs s, project ys s) of
            (Just lhs, Just rhs) ->
              any
                (\s' -> project xs s' == Just lhs && maybe False (/= rhs) (project ys s'))
                ts
            _ -> False
        )
        ts
    CIndep xs ys zs ->
      and
        [ any
            (\u -> project xs u == Just xv && project ys u == Just yv && project zs u == Just zv)
            ts
        | s <- ts,
          s' <- ts,
          Just xv <- [project xs s],
          project xs s' == Just xv,
          Just yv <- [project ys s],
          Just zv <- [project zs s']
        ]
  where
    ts = S.toList t
    getR r = M.findWithDefault S.empty r (rel sigma)
    evalTerms terms s = traverse (evalTerm sigma s) terms
constraintOK _ _ _ = False

realizes :: Structure -> IR -> TeamAsg -> WitnessAsg -> Bool
realizes sigma ir beta omega = all check (M.toList (ops ir))
  where
    look = traverse (`M.lookup` beta)

    check (opId, op) = case op of
      Conjunction p l r -> step TConj p [l, r]
      Split mode p l r -> step (TSplit mode) p [l, r]
      Universal x p c -> step (TForAll x) p [c]
      Existential mode x p c -> step (TExists mode x) p [c]
      Require constraint n -> maybe False (constraintOK sigma constraint) (look [n])
      where
        step tr parent children =
          case (M.lookup parent beta, look children, M.lookup opId omega) of
            (Just input, Just outputs, Just witness) -> stepOK sigma tr [input] outputs witness
            _ -> False

emptyTeam :: Team
emptyTeam = S.empty

-- The initial team for evaluating a sentence contains one empty assignment.
unitTeam :: Team
unitTeam = S.singleton M.empty

project :: [Var] -> Assignment -> Maybe [Dom]
project vars assignment = traverse (`M.lookup` assignment) vars

holdsTuple :: Set [Dom] -> Maybe [Dom] -> Bool
holdsTuple tuples = maybe False (`S.member` tuples)

notHoldsTuple :: Set [Dom] -> Maybe [Dom] -> Bool
notHoldsTuple tuples = maybe False (`S.notMember` tuples)

evalTerm :: Structure -> Assignment -> Term -> Maybe Dom
evalTerm sigma assignment term =
  case term of
    TVar x -> M.lookup x assignment
    TConst c -> M.lookup c (consts sigma)

holdsBinary :: Structure -> (Dom -> Dom -> Bool) -> Term -> Term -> Assignment -> Bool
holdsBinary sigma f x y s =
  case (evalTerm sigma s x, evalTerm sigma s y) of
    (Just lhs, Just rhs) -> f lhs rhs
    _ -> False
