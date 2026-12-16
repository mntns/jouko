module TeamLogic.Parser
  ( module TeamLogic.Syntax,
    module TeamLogic.SExpr,
    module TeamLogic.Instance,
    ParsedInput (..),
    parseInputText,
    parseFormulaText,
    parseInstanceText,
    prettyInput,
  )
where

import Data.Char (isLower)
import TeamLogic.Instance
import TeamLogic.SExpr
import TeamLogic.Syntax

data ParsedInput
  = ParsedFormula Formula
  | ParsedInstance InstanceDoc
  deriving (Eq, Show)

parseFormulaText :: String -> Either String Formula
parseFormulaText input = do
  sx <- parseSExprText input
  elabFormula sx

parseInstanceText :: String -> Either String InstanceDoc
parseInstanceText input = do
  sx <- parseSExprText input
  parseInstanceSExpr sx

parseInputText :: String -> Either String ParsedInput
parseInputText input = do
  sx <- parseSExprText input
  if isInstanceSExpr sx
    then ParsedInstance <$> parseInstanceSExpr sx
    else ParsedFormula <$> elabFormula sx

prettyInput :: ParsedInput -> String
prettyInput parsed =
  case parsed of
    ParsedFormula formula -> prettyFormula formula
    ParsedInstance inst -> prettyInstance inst

elabFormula :: SExpr -> Either String Formula
elabFormula sexpr =
  case sexpr of
    SAtom (ASymbol _) -> FOLit <$> elabFOAtom sexpr
    SAtom (AString s) -> Left ("String literal cannot be a formula by itself: \"" ++ s ++ "\"")
    SList [] -> Left "Empty list is not a formula"
    SList (headExpr : args) -> do
      op <- asSymbol headExpr
      case op of
        "not" ->
          case args of
            [x] -> NegFOLit <$> elabFOAtom x
            _ -> Left "not expects exactly 1 atomic argument"
        "and" ->
          case args of
            [x, y] -> And <$> elabFormula x <*> elabFormula y
            _ -> Left "and expects exactly 2 arguments"
        "or" ->
          case args of
            [x, y] -> Or <$> elabFormula x <*> elabFormula y
            _ -> Left "or expects exactly 2 arguments"
        "blockor" -> Left "block disjunction is no longer supported"
        "block-or" -> Left "block disjunction is no longer supported"
        "forall" ->
          case args of
            [v, f] -> do
              varName <- asVar v
              body <- elabFormula f
              Right (Forall varName body)
            _ -> Left "forall expects exactly 2 arguments: variable and body"
        "exists" ->
          case args of
            [v, f] -> do
              varName <- asVar v
              body <- elabFormula f
              Right (Exists varName body)
            _ -> Left "exists expects exactly 2 arguments: variable and body"
        "incl" -> do
          (leftTuple, rightTuple) <- asTuplePair "incl" args
          Right (Incl leftTuple rightTuple)
        "const" ->
          case args of
            [tupleExpr] -> Constancy <$> asVarTuple tupleExpr
            _ -> Left "const expects exactly 1 tuple argument"
        "constancy" -> Left "constancy is no longer supported; use (const x)"
        "dep" -> do
          (leftTuple, rightTuple) <- asAnyTuplePair "dep" args
          Right (Depend leftTuple rightTuple)
        "excl" -> do
          (leftTuple, rightTuple) <- asTuplePair "excl" args
          Right (Excl leftTuple rightTuple)
        "anon" -> do
          (leftTuple, rightTuple) <- asAnyTuplePair "anon" args
          Right (Anon leftTuple rightTuple)
        _ -> FOLit <$> elabFOAtom sexpr

elabFOAtom :: SExpr -> Either String FOAtom
elabFOAtom sx =
  case sx of
    SAtom (ASymbol p) -> do
      validatePredicateName p
      Right (Pred p [])
    SAtom (AString s) -> Left ("String literal cannot be an atom by itself: \"" ++ s ++ "\"")
    SList [] -> Left "Empty list is not an atom"
    SList (headExpr : args) -> do
      op <- asSymbol headExpr
      case op of
        "=" ->
          case args of
            [lhs, rhs] -> Eq <$> asTerm lhs <*> asTerm rhs
            _ -> Left "= expects exactly 2 term arguments"
        _ -> do
          validatePredicateName op
          Pred op <$> mapM asTerm args

validatePredicateName :: String -> Either String ()
validatePredicateName name
  | name `elem` reservedPredicateNames = Left ("Reserved formula operator cannot be used as a predicate name: " ++ name)
  | otherwise = Right ()

reservedPredicateNames :: [String]
reservedPredicateNames =
  [ "=",
    "not",
    "and",
    "or",
    "forall",
    "exists",
    "dep",
    "incl",
    "excl",
    "anon",
    "const",
    "constancy",
    "blockor",
    "block-or"
  ]

asAnyTuplePair :: String -> [SExpr] -> Either String ([VarName], [VarName])
asAnyTuplePair atomName args =
  case args of
    [leftExpr, rightExpr] -> do
      leftTuple <- asVarTuple leftExpr
      rightTuple <- asVarTuple rightExpr
      Right (leftTuple, rightTuple)
    _ ->
      Left
        ( atomName
            ++ " expects exactly 2 tuple arguments"
            ++ (if atomName == "dep" then "; use (dep (x y) z)" else "")
        )

asTuplePair :: String -> [SExpr] -> Either String ([VarName], [VarName])
asTuplePair atomName args = do
  (leftTuple, rightTuple) <- asAnyTuplePair atomName args
  if length leftTuple /= length rightTuple
    then Left (atomName ++ " expects tuples with the same tuple length")
    else Right (leftTuple, rightTuple)

asVarTuple :: SExpr -> Either String [VarName]
asVarTuple sx =
  case sx of
    SAtom _ -> (: []) <$> asVar sx
    SList xs -> mapM asVar xs

asSymbol :: SExpr -> Either String String
asSymbol sx =
  case sx of
    SAtom (ASymbol s) -> Right s
    _ -> Left ("Expected symbol in head position, got: " ++ show sx)

asVar :: SExpr -> Either String VarName
asVar sx =
  case sx of
    SAtom (ASymbol s)
      | isVarName s -> Right s
      | otherwise -> Left ("Expected variable-like name (lowercase start), got: " ++ s)
    _ -> Left ("Expected variable atom, got: " ++ show sx)

asTerm :: SExpr -> Either String Term
asTerm sx =
  case sx of
    SAtom (ASymbol s)
      | isVarName s -> Right (TVar s)
      | otherwise -> Right (TConst s)
    SAtom (AString s) -> Right (TConst s)
    _ -> Left ("Expected atomic term, got: " ++ show sx)

isVarName :: String -> Bool
isVarName [] = False
isVarName (c : _) = isLower c
