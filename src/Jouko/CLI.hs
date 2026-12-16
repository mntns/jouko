module Jouko.CLI (runCli, CompileRequest (..), parseCompileRequest) where

import Control.Monad.Except (ExceptT, liftEither, runExceptT, throwError)
import Control.Monad.IO.Class (liftIO)
import Data.List (intercalate)
import Jouko
import System.Environment (getArgs)
import System.Exit (die)
import TeamLogic.Solver (SolverTask (..), runClingo)

data CompileRequest = CompileRequest
  { crConfig :: Config,
    crFormulaPath :: FilePath,
    crInstancePath :: Maybe FilePath
  }

runCli :: IO ()
runCli = do
  args <- getArgs
  result <- runExceptT (dispatch args)
  either die pure result

type CLI = ExceptT String IO

dispatch :: [String] -> CLI ()
dispatch args = case args of
  ["parse", path] -> do
    parsed <- readParsed parseInputText path
    liftIO $ case parsed of
      ParsedFormula ast -> print ast
      ParsedInstance inst -> print inst
  ["pretty", path] -> readParsed parseInputText path >>= liftIO . putStr . prettyInput
  "compile" : rest -> runRequest Nothing rest
  "check" : rest -> runRequest (Just Check) ("asp" : rest)
  "enumerate" : rest -> runRequest (Just Enumerate) ("asp" : rest)
  _ -> throwError usage
  where
    usage =
      unlines
        [ "Usage:",
          "  jouko-exe parse <file>",
          "  jouko-exe parse -    # read from stdin",
          "  jouko-exe pretty <file>",
          "  jouko-exe pretty -   # read from stdin",
          "  jouko-exe compile ir <formula-file> [<instance-file>] [--semantics <lax|strict>] [--trace]",
          "  jouko-exe compile <asp|cnf|dimacs> <formula-file> <instance-file> [--semantics <lax|strict>] [--disjunctive] [--constancy <dependence|dnf>] [--trace]",
          "  jouko-exe check <formula-file> <instance-file> [compile flags]",
          "  jouko-exe enumerate <formula-file> <instance-file> [compile flags]",
          "  check and enumerate use ASP and invoke clingo on PATH.",
          "  enumerate generates all nonempty root teams over the instance's variable context.",
          "  Semantics defaults to lax. --disjunctive requires asp and --semantics strict."
        ]

readParsed :: (String -> Either String a) -> FilePath -> CLI a
readParsed parse path = liftIO (readInput path) >>= liftEither . parse

runRequest :: Maybe SolverTask -> [String] -> CLI ()
runRequest task args = do
  request <- liftEither (parseCompileRequest args)
  formula <- readParsed parseFormulaText (crFormulaPath request)
  let cfg = crConfig request
  output <- case (cfgTarget cfg, crInstancePath request) of
    (TargetIR, _) -> liftEither (compileIR cfg formula)
    (_, Just path) -> do
      inst <- readParsed parseInstanceText path
      let compiler = if task == Just Enumerate then compileEnumeration else compile
      liftEither (compiler cfg inst formula)
    (_, Nothing) -> throwError "Non-IR compile targets require an instance file"
  case task of
    Nothing -> liftIO (putStr (renderOutput output))
    Just solver -> liftIO (runClingo solver (renderOutput output)) >>= liftEither

parseCompileRequest :: [String] -> Either String CompileRequest
parseCompileRequest args =
  case args of
    targetName : formulaPath : rest -> do
      target <- parseTarget targetName
      (instancePath, flags) <- parseCompileArgs target rest
      cfg <- parseCompileFlags flags defaultConfig {cfgTarget = target}
      validateConfig cfg
      pure (CompileRequest cfg formulaPath instancePath)
    _ -> Left "compile expects at least target and formula file"

parseCompileArgs :: Target -> [String] -> Either String (Maybe FilePath, [String])
parseCompileArgs target args =
  case target of
    TargetIR ->
      case args of
        [] -> Right (Nothing, [])
        first : rest
          | isFlag first -> Right (Nothing, args)
          | otherwise -> Right (Just first, rest)
    _ ->
      case args of
        instancePath : rest
          | not (isFlag instancePath) -> Right (Just instancePath, rest)
        _ -> Left "Non-IR compile targets require an instance file"

parseCompileFlags :: [String] -> Config -> Either String Config
parseCompileFlags args cfg =
  case args of
    [] -> Right cfg
    "--trace" : rest -> parseCompileFlags rest cfg {cfgIncludeTrace = True}
    "--disjunctive" : rest -> parseCompileFlags rest cfg {cfgDisjunctive = True}
    "--semantics" : value : rest -> do
      parsed <- parseSemanticVariant value
      parseCompileFlags rest cfg {cfgSemanticVariant = parsed}
    "--constancy" : value : rest -> do
      parsed <- parseConstancyStrategy value
      parseCompileFlags rest cfg {cfgConstancyStrategy = parsed}
    [flag] | flag `elem` ["--semantics", "--constancy"] -> Left ("Missing value for flag: " ++ flag)
    flag : _ -> Left ("Unknown compile flag: " ++ flag)

isFlag :: String -> Bool
isFlag ('-' : _) = True
isFlag _ = False

parseTarget :: String -> Either String Target
parseTarget name =
  case name of
    "ir" -> Right TargetIR
    "cnf" -> Right TargetCNF
    "dimacs" -> Right TargetDIMACS
    "asp" -> Right TargetASP
    _ -> Left ("Unknown target: " ++ name)

parseSemanticVariant :: String -> Either String SemanticVariant
parseSemanticVariant name =
  case name of
    "lax" -> Right Lax
    "strict" -> Right Strict
    _ -> Left ("Unknown semantic variant: " ++ name)

parseConstancyStrategy :: String -> Either String ConstancyStrategy
parseConstancyStrategy name =
  case name of
    "dependence" -> Right ConstancyAsDependence
    "dnf" -> Right ConstancyAsSmallDNF
    _ -> Left ("Unknown constancy strategy: " ++ name ++ ". Expected one of: " ++ intercalate ", " ["dependence", "dnf"])

readInput :: FilePath -> IO String
readInput "-" = getContents
readInput filePath = readFile filePath
