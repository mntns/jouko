module Main (main) where

import Control.Exception (bracket_)
import Control.Monad (unless)
import Data.List (isInfixOf, isPrefixOf, nub, sort)
import qualified Data.Map.Strict as M
import Data.Maybe (isNothing)
import qualified Data.Set as S
import Jouko.CLI (CompileRequest (..), parseCompileRequest, runCli)
import System.Environment (lookupEnv, setEnv, unsetEnv, withArgs)
import System.Exit (exitFailure)
import System.Process (readProcessWithExitCode)
import qualified TeamLogic.ASP as ASP
import TeamLogic.Compiler
  ( Config (..),
    ConstancyStrategy (..),
    SemanticVariant (..),
    Target (..),
    compile,
    compileEnumeration,
    compileIR,
    defaultConfig,
    renderOutput,
  )
import TeamLogic.IR (Constraint (..), IR (..), NodeId (..), Op (..), OpId (..), Structure (..), Transformer (..), Witness (..), buildIR, stepOK)
import TeamLogic.Instance (InstanceDoc (..), TeamDoc (..))
import TeamLogic.Model (normalizeInstance)
import TeamLogic.Parser (parseFormulaText, parseInstanceText)
import TeamLogic.SAT (lowerToCNF)
import TeamLogic.Solver (SolverTask (..), runClingo)
import TeamLogic.Syntax (FOAtom (..), Formula (..), Term (..))

main :: IO ()
main = do
  compileOptionTests
  disjunctiveTests
  enumerationTests
  solverCommandTests
  parserTests
  validationTests
  modelValidationTests
  irValidationTests
  sentenceTests
  anonymityTests
  freshQuantifierTests
  draftBlockTests
  pairwiseSemanticTests
  emptyTupleTests
  let inclusion = Incl ["x"] ["y"]
      inclusionSat = instanceWithTeam ["0", "1"] ["x", "y"] [["0", "1"], ["1", "0"]]
      inclusionUnsat = instanceWithTeam ["0", "1"] ["x", "y"] [["0", "1"]]
      existentialAnonymity = Exists "y" (Anon ["x"] ["y"])
      singletonRoot = instanceWithTeam ["0", "1"] ["x"] [["0"]]
      constancy = Constancy ["x"]
      constantRoot = instanceWithTeam ["0", "1"] ["x"] [["0"]]
      nonconstantRoot = instanceWithTeam ["0", "1"] ["x"] [["0"], ["1"]]
      sentence = Forall "x" (FOLit (Eq (TVar "x") (TVar "x")))
      sentenceRoot = instanceWithTeam ["0", "1"] [] [[]]
  assertOutcome "inclusion accepts a cyclic team" Lax inclusionSat inclusion True
  assertOutcome "inclusion rejects a missing witness" Lax inclusionUnsat inclusion False
  assertOutcome "lax existential can choose two witnesses" Lax singletonRoot existentialAnonymity True
  assertOutcome "strict existential chooses one witness" Strict singletonRoot existentialAnonymity False
  assertOutcome "constancy accepts one value" Lax constantRoot constancy True
  assertOutcome "constancy rejects two values" Lax nonconstantRoot constancy False
  assertOutcome "zero-arity sentence root is rendered correctly" Lax sentenceRoot sentence True

compileOptionTests :: IO ()
compileOptionTests = do
  unless
    (cfgSemanticVariant defaultConfig == Lax && not (cfgDisjunctive defaultConfig))
    (failTest "default config" "expected lax semantics and choice-rule encoding")
  mapM_
    ( \target -> do
        request <- parseRequest [target, "formula", "instance"]
        unless
          (cfgSemanticVariant (crConfig request) == Lax && not (cfgDisjunctive (crConfig request)))
          (failTest target "expected lax semantics and choice-rule encoding")
    )
    ["ir", "asp", "cnf", "dimacs"]
  irRequest <- parseRequest ["ir", "formula", "--semantics", "strict", "--trace"]
  unless
    (isNothing (crInstancePath irRequest) && cfgSemanticVariant (crConfig irRequest) == Strict && cfgIncludeTrace (crConfig irRequest))
    (failTest "ir flags" "unexpected ir options")
  mapM_
    ( \flags -> do
        request <- parseRequest (["asp", "formula", "instance"] ++ flags)
        unless
          (cfgSemanticVariant (crConfig request) == Strict && cfgDisjunctive (crConfig request) && cfgIncludeTrace (crConfig request))
          (failTest "disjunctive flags" "unexpected options")
    )
    [ ["--semantics", "strict", "--disjunctive", "--trace"],
      ["--disjunctive", "--trace", "--semantics", "strict"]
    ]
  mapM_
    rejectRequest
    [ ["asp", "formula", "instance", "--disjunctive"],
      ["asp", "formula", "instance", "--semantics", "lax", "--disjunctive"],
      ["cnf", "formula", "instance", "--semantics", "strict", "--disjunctive"],
      ["dimacs", "formula", "instance", "--semantics", "strict", "--disjunctive"],
      ["ir", "formula", "--semantics", "strict", "--disjunctive"],
      ["asp", "formula", "instance", "--semantics"],
      ["asp", "formula", "instance", "--semantics", "unknown"],
      ["asp", "formula", "instance", "--unknown"],
      ["dimacs", "formula", "instance", "--inclusion", "graph"],
      ["asp", "formula"]
    ]
  where
    parseRequest args = either (failTest (show args)) pure (parseCompileRequest args)
    rejectRequest args = case parseCompileRequest args of
      Left _ -> pure ()
      Right _ -> failTest (show args) "expected invalid options to be rejected"

enumerationTests :: IO ()
enumerationTests = do
  mapM_
    ( \mode -> do
        -- Existential choices admit multiple auxiliary extensions of each root.
        checkTeams
          mode
          False
          "(exists z (= z z))"
          ["x"]
          [["0"]]
          [["team_n0(0)"], ["team_n0(1)"], ["team_n0(0)", "team_n0(1)"]]
        checkTeams mode False "(const x)" ["x"] [] [["team_n0(0)"], ["team_n0(1)"]]
        checkTeams
          mode
          False
          "(= x x)"
          ["x"]
          [["0"], ["1"]]
          [["team_n0(0)"], ["team_n0(1)"], ["team_n0(0)", "team_n0(1)"]]
        checkTeams mode False "(= 0 0)" [] [] [["team_n0"]]
        checkTeams mode False "(not (= 0 0))" [] [[]] []
        checkTeams mode False "(and (= x 0) (= y 1))" ["y", "x"] [] [["team_n0(1,0)"]]
        checkTeams
          mode
          False
          "(forall z (= z z))"
          ["x"]
          []
          [["team_n0(0)"], ["team_n0(1)"], ["team_n0(0)", "team_n0(1)"]]
        -- One disjunct may have an empty internal team.
        checkTeams
          mode
          False
          "(or (= x x) (not (= x x)))"
          ["x"]
          []
          [["team_n0(0)"], ["team_n0(1)"], ["team_n0(0)", "team_n0(1)"]]
    )
    [Lax, Strict]
  checkTeams
    Strict
    True
    "(exists z (= z z))"
    ["x"]
    []
    [["team_n0(0)"], ["team_n0(1)"], ["team_n0(0)", "team_n0(1)"]]
  formula <- parseFormulaOrFail "(= x x)"
  mapM_
    ( \target -> do
        let result =
              compileEnumeration
                defaultConfig {cfgTarget = target}
                (instanceWithTeam ["0", "1"] ["x"] [])
                formula
        case result of
          Left _ -> pure ()
          Right _ -> failTest "enumeration target" "expected non-ASP target to be rejected"
    )
    [TargetIR, TargetCNF, TargetDIMACS]
  where
    checkTeams mode disjunctive input vars assignments expected = do
      formula <- parseFormulaOrFail input
      let compiled =
            compileEnumeration
              defaultConfig {cfgTarget = TargetASP, cfgSemanticVariant = mode, cfgDisjunctive = disjunctive}
              (instanceWithTeam ["0", "1"] vars assignments)
              formula
      program <- either (failTest input) (pure . renderOutput) compiled
      unless
        ( "#project team_n0/" `isInfixOf` program
            && length (filter (isPrefixOf "#show ") (lines program)) == 1
            && not (any (isPrefixOf "team_n0(") (lines program))
        )
        (failTest input ("expected generated, root-projected program:\n" ++ program))
      (exitCode, stdout, stderr) <- readProcessWithExitCode "clingo" ["-", "--models=0", "--project=project"] program
      let outputLines = lines stdout
          teams = [sort (words team) | (answer, team) <- zip outputLines (drop 1 outputLines), "Answer:" `isPrefixOf` answer]
          verdict = if null expected then "UNSATISFIABLE" else "SATISFIABLE"
      unless
        (sort teams == sort (map sort expected) && verdict `elem` outputLines)
        (failTest input ("unexpected projected teams under " ++ show mode ++ ": " ++ show exitCode ++ "\n" ++ stdout ++ stderr))

solverCommandTests :: IO ()
solverCommandTests = do
  -- Exercise CLI dispatch, compilation, stdin piping, and solver exit handling.
  withArgs ["check", "examples/incl-only.sexp", "examples/instance-incl-xy.sexp"] runCli
  withArgs ["check", "examples/fo-contradiction.sexp", "examples/instance-p-all-x.sexp"] runCli
  withArgs
    [ "check",
      "examples/const-basic.sexp",
      "examples/instance-demo-x.sexp",
      "--semantics",
      "strict",
      "--disjunctive"
    ]
    runCli
  withArgs ["enumerate", "examples/const-basic.sexp", "examples/instance-demo-x.sexp", "--trace"] runCli
  path <- lookupEnv "PATH"
  let restorePath = maybe (unsetEnv "PATH") (setEnv "PATH") path
  bracket_ (setEnv "PATH" "") restorePath $ do
    result <- runClingo Check "a."
    case result of
      Left err | "Could not run clingo" `isInfixOf` err -> pure ()
      _ -> failTest "missing clingo" "expected an actionable solver invocation error"

disjunctiveTests :: IO ()
disjunctiveTests = do
  mapM_
    checkBlock
    [ ( "(or (= x x) (= x x))",
        ["x"],
        [["0"]],
        [ "team_n1(V0); team_n2(V0) :- team_n0(V0).",
          ":- team_n1(V0), V0 != V0.",
          ":- team_n2(V0), V0 != V0."
        ],
        True
      ),
      ( "(exists y (= y 0))",
        ["x"],
        [["0"]],
        ["team_n1(P0, W) : dom(W) :- team_n0(P0).", ":- team_n1(V0, V1), V1 != 0."],
        True
      ),
      ( "(exists x (= x x))",
        [],
        [[]],
        ["team_n1(W) : dom(W) :- team_n0.", ":- team_n1(V0), V0 != V0."],
        True
      ),
      ( "(or (= 0 0) (= 0 0))",
        [],
        [[]],
        ["team_n1; team_n2 :- team_n0.", ":- team_n1, 0 != 0.", ":- team_n2, 0 != 0."],
        True
      ),
      ( "(exists x (not (= x x)))",
        [],
        [[]],
        ["team_n1(W) : dom(W) :- team_n0.", ":- team_n1(V0), V0 = V0."],
        False
      ),
      ( "(exists x (not (= x x)))",
        [],
        [],
        ["team_n1(W) : dom(W) :- team_n0.", ":- team_n1(V0), V0 = V0."],
        True
      )
    ]
  formula <- parseFormulaOrFail "(= x x)"
  mapM_
    ( \cfg -> do
        let result =
              if cfgTarget cfg == TargetIR
                then compileIR cfg formula
                else compile cfg (instanceWithTeam ["0", "1"] ["x"] [["0"]]) formula
        case result of
          Left err | "--disjunctive requires" `isInfixOf` err -> pure ()
          _ -> failTest "disjunctive API validation" "expected invalid config to be rejected"
    )
    [ defaultConfig {cfgTarget = target, cfgSemanticVariant = mode, cfgDisjunctive = True}
    | target <- [TargetIR, TargetASP, TargetCNF, TargetDIMACS],
      mode <- [Lax, Strict],
      target /= TargetASP || mode /= Strict
    ]
  where
    checkBlock (input, vars, assignments, expected, expectedSat) = do
      formula <- parseFormulaOrFail input
      let result =
            compile
              defaultConfig {cfgTarget = TargetASP, cfgSemanticVariant = Strict, cfgDisjunctive = True}
              (instanceWithTeam ["0", "1"] vars assignments)
              formula
      program <- either (failTest input) (pure . renderOutput) result
      unless
        (filter (isInfixOf ":-") (lines program) == expected)
        (failTest input ("unexpected disjunctive rule blocks:\n" ++ program))
      (exitCode, stdout, stderr) <- readProcessWithExitCode "clingo" ["-", "0"] program
      let verdict = if expectedSat then "SATISFIABLE" else "UNSATISFIABLE"
      unless
        (verdict `elem` lines stdout)
        (failTest input ("unexpected clingo result: " ++ show exitCode ++ "\n" ++ stdout ++ stderr))

parserTests :: IO ()
parserTests = do
  mapM_
    (uncurry assertParses)
    [ ("(dep x y)", Depend ["x"] ["y"]),
      ("(dep (x y) z)", Depend ["x", "y"] ["z"]),
      ("(dep (x y) (u v))", Depend ["x", "y"] ["u", "v"]),
      ("(anon x y)", Anon ["x"] ["y"]),
      ("(anon (x y) (u v))", Anon ["x", "y"] ["u", "v"]),
      ("(anon (x y) z)", Anon ["x", "y"] ["z"]),
      ("(anon x (y z))", Anon ["x"] ["y", "z"]),
      ("(const x)", Constancy ["x"]),
      ("(const (x y))", Constancy ["x", "y"]),
      ("(const ())", Constancy []),
      ("(dep () y)", Depend [] ["y"]),
      ("(dep x ())", Depend ["x"] []),
      ("(dep () ())", Depend [] []),
      ("(incl () ())", Incl [] []),
      ("(excl () ())", Excl [] []),
      ("(anon () y)", Anon [] ["y"]),
      ("(anon x ())", Anon ["x"] []),
      ("(anon () ())", Anon [] []),
      ("P", FOLit (Pred "P" [])),
      ("(P x)", FOLit (Pred "P" [TVar "x"])),
      ("(not P)", NegFOLit (Pred "P" [])),
      ("(not (P x))", NegFOLit (Pred "P" [TVar "x"])),
      ("(not (= x y))", NegFOLit (Eq (TVar "x") (TVar "y")))
    ]
  mapM_
    assertRejected
    [ "(dep x y z)",
      "(dep)",
      "(dep x)",
      "(anon x)",
      "(anon x y z)",
      "(incl (x y) z)",
      "(excl x (y z))",
      "(incl () x)",
      "(excl x ())",
      "(constancy x)",
      "(const X)",
      "(const)",
      "(const x y)",
      "(const (x X))",
      "(not (and (P x) (Q x)))"
    ]
  mapM_
    ( \name -> do
        assertRejected name
        assertRejected ("(not " ++ name ++ ")")
        if name == "=" then pure () else assertRejected ("(not (" ++ name ++ " x y))")
    )
    ["=", "not", "and", "or", "forall", "exists", "dep", "incl", "excl", "anon", "const", "constancy", "blockor", "block-or"]

modelValidationTests :: IO ()
modelValidationTests = do
  let inst = instanceWithTeam ["0", "1"] ["x"] []
      check formula message target =
        case compile defaultConfig {cfgTarget = target} inst formula of
          Left err | message `isInfixOf` err -> pure ()
          _ -> failTest (show target) ("expected: " ++ message)
      targets = [TargetASP, TargetCNF, TargetDIMACS]
      unknown = Eq (TVar "x") (TConst "2")
      conflicting = And (FOLit (Pred "P" [])) (NegFOLit (Pred "P" [TVar "x"]))
  mapM_ (check (FOLit unknown) "Unknown constant in formula: 2") targets
  mapM_ (check (NegFOLit unknown) "Unknown constant in formula: 2") targets
  mapM_ (check conflicting "inconsistent arities") targets

irValidationTests :: IO ()
irValidationTests = do
  model <- either (failTest "IR model") pure (normalizeInstance (instanceWithTeam ["0"] ["x"] [["0"]]))
  let parent = NodeId 0
      child = NodeId 1
      other = NodeId 2
      schema = S.singleton "x"
      options = ASP.ASPOptions ASP.FixedRoot ASP.Cardinality False
      reject message op = do
        let ir = IR (M.fromList [(parent, schema), (child, schema), (other, S.empty)]) (M.singleton (OpId 0) op) parent
        case (lowerToCNF ConstancyAsDependence model ir, ASP.lowerToASP options model ir) of
          (Left sat, Left asp) | sat == asp && message `isInfixOf` sat -> pure ()
          _ -> failTest (show op) ("expected both backends to reject: " ++ message)
  reject "Unexpected schema" (Split Strict parent child other)
  reject "Unexpected schema" (Universal "y" parent child)
  reject "Unknown IR node" (Conjunction parent child (NodeId 3))
  reject "Variable y" (Require (CDep ["x"] "y") parent)
  reject "equal length" (Require (CInc ["x"] []) parent)

validationTests :: IO ()
validationTests =
  mapM_
    checkCase
    [ ("(and (= x 0) (exists x (= x 0)))", "also occurs free", True),
      ("(exists y (forall y (= y 0)))", "quantified more than once", True),
      ("(or (exists y (= y 0)) (forall y (= y 0)))", "quantified more than once", True),
      ("(forall x (= x 0))", "root-team schema", False),
      ("(exists x (= x 1))", "root-team schema", False)
    ]
  where
    inst = instanceWithTeam ["0", "1"] ["x"] [["0"]]
    checkCase (input, reason, rejectIR) = do
      formula <- parseFormulaOrFail input
      mapM_ (checkMode input formula reason rejectIR) [Lax, Strict]
    checkMode input formula reason rejectIR mode = do
      errors <- mapM (checkTarget input formula reason mode) [TargetASP, TargetCNF, TargetDIMACS]
      unless (all (== firstError errors) errors) (failTest input "compiler targets reported different validation errors")
      let irResult = compileIR defaultConfig {cfgSemanticVariant = mode} formula
      if rejectIR
        then do
          err <- expectVariableError input reason irResult
          unless (err == firstError errors) (failTest input "ir target reported a different validation error")
        else case irResult of
          Left err -> failTest input ("fresh ir-only context was rejected: " ++ err)
          Right _ -> pure ()
    checkTarget input formula reason mode target = do
      let result = compile defaultConfig {cfgTarget = target, cfgSemanticVariant = mode} inst formula
      expectVariableError input reason result
    firstError (err : _) = err
    firstError [] = ""

expectVariableError :: String -> String -> Either String a -> IO String
expectVariableError input reason result =
  case result of
    Left err -> do
      unless
        (all (`isInfixOf` err) ["Bound variable ", reason, "renamed apart"])
        (failTest input ("unexpected validation error: " ++ err))
      pure err
    Right _ -> failTest input "expected bound-variable validation to reject compilation"

sentenceTests :: IO ()
sentenceTests = do
  tautology <- parseFormulaOrFail "(forall x (= x x))"
  contradiction <- parseFormulaOrFail "(exists x (not (= x x)))"
  mapM_
    checkInstance
    [ ("(instance (domain 0 1) (vars))", []),
      ("(instance (domain 0 1) (vars) (assignment))", [[]]),
      ("(instance (structure (domain 0 1)) (team (vars)))", []),
      ("(instance (structure (domain 0 1)) (team (vars) (assignment)))", [[]])
    ]
  mapM_
    ( \assignments -> do
        let inst = instanceWithTeam ["0", "1"] [] assignments
        mapM_
          ( \mode -> do
              assertOutcome "sentence / tautology" mode inst tautology True
              assertOutcome "sentence / contradiction" mode inst contradiction (null assignments)
          )
          [Lax, Strict]
    )
    [[], [[]]]
  mapM_
    rejectInstance
    [ "(instance (domain 0 1) (vars) (assignment 0))",
      "(instance (structure (domain 0 1)) (team (vars) (assignment 0)))"
    ]
  where
    checkInstance (input, assignments) = do
      inst <- case parseInstanceText input of
        Left err -> failTest input err
        Right parsed -> pure parsed
      unless
        (inst == instanceWithTeam ["0", "1"] [] assignments)
        (failTest input ("unexpected instance: " ++ show inst))
    rejectInstance input = case parseInstanceText input of
      Left err | "arity" `isInfixOf` err -> pure ()
      result -> failTest input ("expected assignment-arity error, got: " ++ show result)

anonymityTests :: IO ()
anonymityTests = do
  longKey <- parseFormulaOrFail "(anon (x y) z)"
  longValue <- parseFormulaOrFail "(anon x (y z))"
  let satisfying = instanceWithTeam ["0", "1"] ["x", "y", "z"] [["0", "0", "0"], ["0", "0", "1"]]
      violating = instanceWithTeam ["0", "1"] ["x", "y", "z"] [["0", "0", "0"], ["1", "0", "1"]]
  assertOutcome "anonymity with a longer key accepts witnesses" Lax satisfying longKey True
  assertOutcome "anonymity with a longer key rejects singleton fibers" Lax violating longKey False
  assertOutcome "anonymity tuples may differ in only one coordinate" Lax satisfying longValue True
  assertOutcome "anonymity with a longer value rejects singleton fibers" Lax violating longValue False

freshQuantifierTests :: IO ()
freshQuantifierTests = do
  existential <- parseFormulaOrFail "(exists y (= y 0))"
  universal <- parseFormulaOrFail "(forall y (= y 0))"
  nested <- parseFormulaOrFail "(forall y (exists z (= y z)))"
  let inst = instanceWithTeam ["0", "1"] ["x"] [["0"]]
  mapM_
    ( \mode -> do
        assertOutcome "fresh existential bound variable" mode inst existential True
        assertOutcome "fresh universal bound variable" mode inst universal False
        assertOutcome "distinct nested bound variables" mode inst nested True
    )
    [Lax, Strict]

draftBlockTests :: IO ()
draftBlockTests = do
  repeated <- parseFormulaOrFail "(and (= x x) (= x x))"
  ir <- case buildIR Lax (S.singleton "x") repeated of
    Left err -> failTest "conjunction ir" err
    Right p -> pure p
  unless
    (M.size (nodes ir) == 3 && all (== S.singleton "x") (M.elems (nodes ir)))
    (failTest "conjunction ir" "expected three distinct occurrence nodes with the same context")
  case M.elems (ops ir) of
    [Conjunction parent leftNode rightNode, Require _ leftInput, Require _ rightInput] ->
      unless
        (parent == root ir && leftNode /= rightNode && leftInput == leftNode && rightInput == rightNode)
        (failTest "conjunction ir" "conjunct occurrences did not receive distinct child nodes")
    _ -> failTest "conjunction ir" ("unexpected ir: " ++ show ir)
  let structure = Structure (S.singleton 0) M.empty M.empty
      team = S.singleton (M.singleton "x" 0)
  unless
    ( stepOK structure TConj [team] [team, team] WTriv
        && not (stepOK structure TConj [team] [team, S.empty] WTriv)
    )
    (failTest "conjunction semantics" "both child teams must equal the parent")
  assertASPBlock
    "(and (= x x) (= x x))"
    ["x"]
    [["0"]]
    [ "team_n1(V0) :- team_n0(V0).",
      "team_n2(V0) :- team_n0(V0).",
      ":- team_n1(V0), V0 != V0.",
      ":- team_n2(V0), V0 != V0."
    ]
  assertASPBlock
    "(and (= 0 0) (= 0 0))"
    []
    [[]]
    [ "team_n1 :- team_n0.",
      "team_n2 :- team_n0.",
      ":- team_n1, 0 != 0.",
      ":- team_n2, 0 != 0."
    ]
  assertASPBlock
    "(and (dep (x x) (x y)) (and (const z) (excl (x x y) (y y z))))"
    ["x", "y", "z"]
    [["0", "0", "0"]]
    [ "team_n1(V0, V1, V2) :- team_n0(V0, V1, V2).",
      "team_n2(V0, V1, V2) :- team_n0(V0, V1, V2).",
      ":- team_n1(A0, A1, A2), team_n1(B0, B1, B2), A0 = B0, A0 = B0, A0 != B0.",
      ":- team_n1(A0, A1, A2), team_n1(B0, B1, B2), A0 = B0, A0 = B0, A1 != B1.",
      "team_n3(V0, V1, V2) :- team_n2(V0, V1, V2).",
      "team_n4(V0, V1, V2) :- team_n2(V0, V1, V2).",
      ":- team_n3(A0, A1, A2), team_n3(B0, B1, B2), A2 != B2.",
      ":- team_n4(A0, A1, A2), team_n4(B0, B1, B2), A0 = B1, A0 = B1, A1 = B2."
    ]

assertASPBlock :: String -> [String] -> [[String]] -> [String] -> IO ()
assertASPBlock input vars assignments expected = do
  formula <- parseFormulaOrFail input
  checkMode formula Lax
  where
    checkMode formula mode = do
      let compiled =
            compile
              defaultConfig {cfgTarget = TargetASP, cfgSemanticVariant = mode}
              (instanceWithTeam ["0", "1"] vars assignments)
              formula
      output <- case compiled of
        Left err -> failTest input err
        Right result -> pure (renderOutput result)
      let rules = filter (isInfixOf ":-") (lines output)
      unless (rules == expected) (failTest input ("rule blocks differ from the draft:\n" ++ unlines rules))
      unless
        (all (\fragment -> not (fragment `isInfixOf` output)) ["#count", "dep_key_", "dep_val_", "exc_y_"])
        (failTest input "found an aggregate or removed projection predicate")

pairwiseSemanticTests :: IO ()
pairwiseSemanticTests = do
  mapM_
    checkCase
    [ ("(dep (x x) (x y))", [["0", "0", "0"], ["0", "0", "1"]], True),
      ("(dep (x x) (x y))", [["0", "0", "0"], ["0", "1", "0"]], False),
      ("(dep x (y z))", [["0", "0", "0"], ["0", "0", "1"]], False),
      ("(dep x (y z))", [["0", "0", "0"], ["0", "1", "0"]], False),
      ("(dep x (y z))", [["0", "0", "0"], ["1", "1", "1"]], True),
      ("(const z)", [["0", "0", "0"], ["0", "0", "1"]], False),
      ("(const z)", [["0", "0", "0"], ["0", "1", "0"]], True),
      ("(excl x y)", [["0", "1", "0"]], True),
      ("(excl x y)", [["0", "0", "0"]], False),
      ("(excl x y)", [["0", "1", "0"], ["1", "0", "0"]], False),
      ("(excl (x x) (y y))", [["0", "1", "0"]], True),
      ("(excl (x y) (y z))", [["0", "0", "1"]], True),
      ("(excl (x y) (y z))", [["0", "0", "0"]], False),
      ("(and (const x) (const y))", [["0", "0", "0"], ["0", "1", "0"]], False),
      ("(and (const x) (const y))", [["0", "0", "0"], ["0", "0", "1"]], True),
      ("(and (= x 0) (= x 1))", [["0", "0", "0"]], False),
      ("(and (const x) (excl x y))", [], True)
    ]
  sentence <- parseFormulaOrFail "(and (= 0 0) (not (= 0 0)))"
  assertOutcome "zero-variable conjunction rejects the singleton team" Lax (instanceWithTeam ["0", "1"] [] [[]]) sentence False
  assertOutcome "zero-variable conjunction accepts the empty team" Lax (instanceWithTeam ["0", "1"] [] []) sentence True
  where
    checkCase (input, assignments, expected) = do
      formula <- parseFormulaOrFail input
      assertOutcome input Lax (instanceWithTeam ["0", "1"] ["x", "y", "z"] assignments) formula expected

emptyTupleTests :: IO ()
emptyTupleTests = do
  assertASPBlock
    "(dep () y)"
    ["x", "y"]
    [["0", "0"]]
    [":- team_n0(A0, A1), team_n0(B0, B1), A1 != B1."]
  assertASPBlock
    "(const (x y x))"
    ["x", "y"]
    [["0", "0"]]
    [ ":- team_n0(A0, A1), team_n0(B0, B1), A0 != B0.",
      ":- team_n0(A0, A1), team_n0(B0, B1), A1 != B1.",
      ":- team_n0(A0, A1), team_n0(B0, B1), A0 != B0."
    ]
  assertASPBlock "(dep x ())" ["x"] [["0"]] []
  assertASPBlock "(const ())" [] [[]] []
  assertASPBlock "(dep () ())" [] [[]] []
  assertASPBlock "(excl () ())" [] [[]] [":- team_n0, team_n0."]
  assertASPBlock
    "(incl () ())"
    []
    [[]]
    ["inc_w_0 :- team_n0.", ":- team_n0, not inc_w_0."]
  assertASPBlock
    "(anon () y)"
    ["x", "y"]
    [["0", "0"]]
    [ "anon_w_0 :- team_n0(A0, A1), team_n0(B0, B1), A1 != B1.",
      ":- team_n0(V0, V1), not anon_w_0."
    ]
  assertASPBlock "(anon x ())" ["x"] [["0"]] [":- team_n0(V0), not anon_w_0(V0)."]
  assertASPBlock "(anon () ())" [] [[]] [":- team_n0, not anon_w_0."]
  let cases =
        [ ("(dep () y)", [["0", "0", "0"], ["0", "1", "0"]], False),
          ("(dep () y)", [["0", "0", "0"], ["1", "0", "0"]], True),
          ("(dep () (x y))", [["0", "0", "0"], ["0", "1", "0"]], False),
          ("(dep x ())", [["0", "0", "0"], ["0", "1", "0"]], True),
          ("(const (x y))", [["0", "0", "0"], ["0", "0", "1"]], True),
          ("(const (x y))", [["0", "0", "0"], ["1", "0", "0"]], False),
          ("(const (x y))", [["0", "0", "0"], ["0", "1", "0"]], False),
          ("(const ())", [["0", "0", "0"], ["1", "1", "1"]], True),
          ("(incl () ())", [["0", "0", "0"]], True),
          ("(excl () ())", [["0", "0", "0"]], False),
          ("(anon () y)", [["0", "0", "0"], ["0", "1", "0"]], True),
          ("(anon () y)", [["0", "0", "0"]], False),
          ("(anon x ())", [["0", "0", "0"], ["0", "1", "0"]], False),
          ("(anon () ())", [["0", "0", "0"]], False)
        ]
  mapM_ checkCase cases
  mapM_ checkEmpty (nub [input | (input, _, _) <- cases])
  mapM_
    checkSentence
    [("(dep () ())", True), ("(const ())", True), ("(incl () ())", True), ("(excl () ())", False), ("(anon () ())", False)]
  where
    checkCase (input, assignments, expected) = do
      formula <- parseFormulaOrFail input
      let inst = instanceWithTeam ["0", "1"] ["x", "y", "z"] assignments
      assertOutcome input Lax inst formula expected
      checkConstancyStrategy input inst formula expected
    checkEmpty input = do
      formula <- parseFormulaOrFail input
      let inst = instanceWithTeam ["0", "1"] ["x", "y", "z"] []
      assertOutcome (input ++ " / empty team") Lax inst formula True
      checkConstancyStrategy (input ++ " / empty team") inst formula True
    checkConstancyStrategy label inst formula expected = case formula of
      Constancy _ -> assertBackendOutcomeWithStrategy ConstancyAsSmallDNF TargetDIMACS label Lax inst formula expected
      _ -> pure ()
    checkSentence (input, expected) = do
      formula <- parseFormulaOrFail input
      assertOutcome (input ++ " / zero-variable singleton") Lax (instanceWithTeam ["0", "1"] [] [[]]) formula expected
      assertOutcome (input ++ " / zero-variable empty team") Lax (instanceWithTeam ["0", "1"] [] []) formula True

parseFormulaOrFail :: String -> IO Formula
parseFormulaOrFail input = case parseFormulaText input of
  Left err -> failTest input err
  Right formula -> pure formula

assertParses :: String -> Formula -> IO ()
assertParses input expected =
  unless
    (parseFormulaText input == Right expected)
    (failTest input ("unexpected parse result: " ++ show (parseFormulaText input)))

assertRejected :: String -> IO ()
assertRejected input =
  case parseFormulaText input of
    Left _ -> pure ()
    Right formula -> failTest input ("expected rejection, got: " ++ show formula)

instanceWithTeam :: [String] -> [String] -> [[String]] -> InstanceDoc
instanceWithTeam domain vars assignments =
  InstanceDoc
    { instanceDomain = domain,
      instancePredicates = [],
      instanceTeam = TeamDoc vars assignments
    }

assertOutcome :: String -> SemanticVariant -> InstanceDoc -> Formula -> Bool -> IO ()
assertOutcome label mode inst formula expectedSat =
  mapM_ (\target -> assertBackendOutcome target label mode inst formula expectedSat) [TargetASP, TargetDIMACS]

assertBackendOutcome :: Target -> String -> SemanticVariant -> InstanceDoc -> Formula -> Bool -> IO ()
assertBackendOutcome = assertBackendOutcomeWithStrategy ConstancyAsDependence

assertBackendOutcomeWithStrategy :: ConstancyStrategy -> Target -> String -> SemanticVariant -> InstanceDoc -> Formula -> Bool -> IO ()
assertBackendOutcomeWithStrategy strategy target label mode inst formula expectedSat = do
  let compiled = compile config inst formula
  program <-
    case compiled of
      Left err -> failTest label ("compiler error: " ++ err)
      Right output -> pure (renderOutput output)
  let (solver, args, satLine, unsatLine) = case target of
        TargetASP -> ("clingo", ["-", "0"], "SATISFIABLE", "UNSATISFIABLE")
        _ -> ("kissat", [], "s SATISFIABLE", "s UNSATISFIABLE")
  (exitCode, stdout, stderr) <- readProcessWithExitCode solver args program
  let actualSat = satLine `elem` lines stdout
      actualUnsat = unsatLine `elem` lines stdout
      outcomeMatches = if expectedSat then actualSat else actualUnsat
  unless outcomeMatches (failTest label ("unexpected " ++ solver ++ " result under " ++ show mode ++ ": " ++ show exitCode ++ "\n" ++ stdout ++ stderr))
  where
    config = defaultConfig {cfgTarget = target, cfgSemanticVariant = mode, cfgConstancyStrategy = strategy}

failTest :: String -> String -> IO a
failTest label message = do
  putStrLn ("FAIL: " ++ label)
  putStrLn message
  exitFailure
