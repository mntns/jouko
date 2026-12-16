module TeamLogic.Instance
  ( InstanceDoc (..),
    PredicateDoc (..),
    TeamDoc (..),
    isInstanceSExpr,
    parseInstanceSExpr,
    prettyInstance,
  )
where

import Data.Char (isLower)
import Data.List (intercalate)
import TeamLogic.SExpr (Atom (..), SExpr (..))
import TeamLogic.Syntax (PredName, VarName)

data InstanceDoc = InstanceDoc
  { instanceDomain :: [String],
    instancePredicates :: [PredicateDoc],
    instanceTeam :: TeamDoc
  }
  deriving (Eq, Show)

data PredicateDoc = PredicateDoc PredName [[String]]
  deriving (Eq, Show)

data TeamDoc = TeamDoc
  { teamVarsDoc :: [VarName],
    teamAssignmentsDoc :: [[String]]
  }
  deriving (Eq, Show)

isInstanceSExpr :: SExpr -> Bool
isInstanceSExpr sx =
  case sx of
    SList (SAtom (ASymbol "instance") : _) -> True
    _ -> False

parseInstanceSExpr :: SExpr -> Either String InstanceDoc
parseInstanceSExpr sx =
  case sx of
    SList (SAtom (ASymbol "instance") : parts)
      | usesNestedInstanceSyntax parts -> parseNestedInstance parts
      | otherwise -> parseFlatInstance parts
    _ -> Left "Instance file must be a list headed by 'instance'"

prettyInstance :: InstanceDoc -> String
prettyInstance = unlines . prettyInstanceLines 0

prettyInstanceLines :: Int -> InstanceDoc -> [String]
prettyInstanceLines indent inst =
  [pad indent ++ "Instance"]
    ++ [pad (indent + 2) ++ "Domain " ++ tuple (instanceDomain inst)]
    ++ map (prettyPredicateLine (indent + 2)) (instancePredicates inst)
    ++ prettyTeamLines (indent + 2) (instanceTeam inst)
  where
    tuple xs = "(" ++ intercalate ", " xs ++ ")"

prettyPredicateLine :: Int -> PredicateDoc -> String
prettyPredicateLine indent (PredicateDoc name tuples) =
  pad indent ++ "Pred " ++ name ++ " " ++ tupleList tuples

prettyTeamLines :: Int -> TeamDoc -> [String]
prettyTeamLines indent teamDoc =
  (pad indent ++ "Vars " ++ tuple (teamVarsDoc teamDoc))
    : map (\xs -> pad indent ++ "Assignment " ++ tuple xs) (teamAssignmentsDoc teamDoc)
  where
    tuple xs = "(" ++ intercalate ", " xs ++ ")"

tupleList :: [[String]] -> String
tupleList xss = "[" ++ intercalate ", " (map tuple xss) ++ "]"
  where
    tuple xs = "(" ++ intercalate ", " xs ++ ")"

usesNestedInstanceSyntax :: [SExpr] -> Bool
usesNestedInstanceSyntax parts =
  any (hasHeadSymbol "structure") parts || any (hasHeadSymbol "team") parts

parseNestedInstance :: [SExpr] -> Either String InstanceDoc
parseNestedInstance parts = do
  ensureNoMixedInstanceSyntax parts
  structureExpr <- findSection "structure" parts
  teamExpr <- findSection "team" parts
  domain <- parseStructureDomain structureExpr
  predicates <- parseStructurePredicates structureExpr
  teamDoc <- parseTeamDoc teamExpr
  pure
    InstanceDoc
      { instanceDomain = domain,
        instancePredicates = predicates,
        instanceTeam = teamDoc
      }

parseFlatInstance :: [SExpr] -> Either String InstanceDoc
parseFlatInstance clauses = do
  domainClause <- findClause "domain" clauses
  domain <- parseDomainClause domainClause
  predicates <- mapM parsePredClause [c | c <- clauses, hasHeadSymbol "pred" c]
  teamDoc <- parseFlatTeamDoc clauses
  pure
    InstanceDoc
      { instanceDomain = domain,
        instancePredicates = predicates,
        instanceTeam = teamDoc
      }

ensureNoMixedInstanceSyntax :: [SExpr] -> Either String ()
ensureNoMixedInstanceSyntax parts =
  if any isFlatClause parts
    then Left "Use either nested instance syntax with (structure ...)/(team ...) or flat instance syntax, not both"
    else Right ()
  where
    isFlatClause sx =
      hasHeadSymbol "domain" sx
        || hasHeadSymbol "pred" sx
        || hasHeadSymbol "vars" sx
        || isAssignmentClause sx

findSection :: String -> [SExpr] -> Either String SExpr
findSection name parts =
  case [part | part <- parts, hasHeadSymbol name part] of
    [part] -> Right part
    [] -> Left ("Missing section: " ++ name)
    _ -> Left ("Section appears multiple times: " ++ name)

findClause :: String -> [SExpr] -> Either String SExpr
findClause name clauses =
  case [clause | clause <- clauses, hasHeadSymbol name clause] of
    [clause] -> Right clause
    [] -> Left ("Missing clause '" ++ name ++ "'")
    _ -> Left ("Clause appears multiple times: " ++ name)

hasHeadSymbol :: String -> SExpr -> Bool
hasHeadSymbol name sx =
  case sx of
    SList (SAtom (ASymbol headName) : _) -> headName == name
    _ -> False

isAssignmentClause :: SExpr -> Bool
isAssignmentClause sx = hasHeadSymbol "assignment" sx || hasHeadSymbol "tuple" sx

parseStructureDomain :: SExpr -> Either String [String]
parseStructureDomain sx =
  case sx of
    SList (SAtom (ASymbol "structure") : clauses) -> do
      domainClause <- findClause "domain" clauses
      parseDomainClause domainClause
    _ -> Left "Expected (structure ...)"

parseStructurePredicates :: SExpr -> Either String [PredicateDoc]
parseStructurePredicates sx =
  case sx of
    SList (SAtom (ASymbol "structure") : clauses) ->
      mapM parsePredClause [c | c <- clauses, hasHeadSymbol "pred" c]
    _ -> Left "Expected (structure ...)"

parseTeamDoc :: SExpr -> Either String TeamDoc
parseTeamDoc sx =
  case sx of
    SList (SAtom (ASymbol "team") : clauses) -> parseFlatTeamDoc clauses
    _ -> Left "Expected (team ...)"

parseFlatTeamDoc :: [SExpr] -> Either String TeamDoc
parseFlatTeamDoc clauses = do
  varsClause <- findClause "vars" clauses
  vars <- parseVarsClause varsClause
  assignments <- mapM parseAssignmentClause [c | c <- clauses, isAssignmentClause c]
  mapM_ (ensureAssignmentArity vars) assignments
  pure (TeamDoc vars assignments)

parseDomainClause :: SExpr -> Either String [String]
parseDomainClause sx =
  case sx of
    SList (SAtom (ASymbol "domain") : xs) -> do
      values <- mapM asValueAtom xs
      if null values
        then Left "domain clause must contain at least one value"
        else Right values
    _ -> Left "Expected (domain ...)"

parsePredClause :: SExpr -> Either String PredicateDoc
parsePredClause sx =
  case sx of
    SList (SAtom (ASymbol "pred") : nameExpr : tupleExprs) -> do
      name <- asPredName nameExpr
      tuples <- mapM parseTupleExpr tupleExprs
      Right (PredicateDoc name tuples)
    _ -> Left "Expected (pred <name> (<tuple> ...) ...)"

parseVarsClause :: SExpr -> Either String [VarName]
parseVarsClause sx =
  case sx of
    SList (SAtom (ASymbol "vars") : xs) -> mapM asVar xs
    _ -> Left "Expected (vars ...)"

parseAssignmentClause :: SExpr -> Either String [String]
parseAssignmentClause sx =
  case sx of
    SList (SAtom (ASymbol name) : xs)
      | name == "assignment" || name == "tuple" -> mapM asValueAtom xs
    _ -> Left "Expected (assignment ...)"

parseTupleExpr :: SExpr -> Either String [String]
parseTupleExpr sx =
  case sx of
    SList xs -> mapM asValueAtom xs
    _ -> Left "Expected tuple list"

ensureAssignmentArity :: [VarName] -> [String] -> Either String ()
ensureAssignmentArity vars assignment =
  if length vars == length assignment
    then Right ()
    else
      Left
        ( "Assignment arity "
            ++ show (length assignment)
            ++ " does not match team variable arity "
            ++ show (length vars)
        )

asPredName :: SExpr -> Either String PredName
asPredName sx =
  case sx of
    SAtom (ASymbol s) -> Right s
    _ -> Left ("Expected predicate name, got: " ++ show sx)

asVar :: SExpr -> Either String VarName
asVar sx =
  case sx of
    SAtom (ASymbol s)
      | isVarName s -> Right s
      | otherwise -> Left ("Expected variable-like name (lowercase start), got: " ++ s)
    _ -> Left ("Expected variable atom, got: " ++ show sx)

asValueAtom :: SExpr -> Either String String
asValueAtom sx =
  case sx of
    SAtom (ASymbol s) -> Right s
    SAtom (AString s) -> Right s
    _ -> Left ("Expected atomic value, got: " ++ show sx)

pad :: Int -> String
pad n = replicate n ' '

isVarName :: String -> Bool
isVarName [] = False
isVarName (c : _) = isLower c
