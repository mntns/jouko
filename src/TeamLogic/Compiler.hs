module TeamLogic.Compiler
  ( Target (..),
    SemanticVariant (..),
    ConstancyStrategy (..),
    Config (..),
    CompilerOutput,
    defaultConfig,
    validateConfig,
    compileIR,
    compile,
    compileEnumeration,
    renderOutput,
  )
where

import Control.Monad (unless)
import qualified Data.Set as S
import TeamLogic.ASP (ASPEncoding (..), ASPOptions (..), RootSelection (..), lowerToASP, renderASP)
import TeamLogic.IR
  ( IR,
    Schema,
    SemanticVariant (..),
    buildIR,
  )
import TeamLogic.IR.Render (renderIR, renderSchema)
import TeamLogic.Instance (InstanceDoc (..), TeamDoc (..))
import TeamLogic.Model (Model (..), TeamData (..), normalizeInstance)
import TeamLogic.SAT (CNF, ConstancyStrategy (..), lowerToCNF, renderCNFLines, renderDIMACSLines)
import TeamLogic.Syntax (Formula, freeVars)

data Target
  = TargetIR
  | TargetCNF
  | TargetDIMACS
  | TargetASP
  deriving (Eq, Show)

data Config = Config
  { cfgTarget :: Target,
    cfgSemanticVariant :: SemanticVariant,
    cfgConstancyStrategy :: ConstancyStrategy,
    cfgDisjunctive :: Bool,
    cfgIncludeTrace :: Bool
  }
  deriving (Eq, Show)

newtype CompilerOutput = CompilerOutput {unCompilerOutput :: String}

defaultConfig :: Config
defaultConfig =
  Config
    { cfgTarget = TargetIR,
      cfgSemanticVariant = Lax,
      cfgConstancyStrategy = ConstancyAsDependence,
      cfgDisjunctive = False,
      cfgIncludeTrace = False
    }

compile :: Config -> InstanceDoc -> Formula -> Either String CompilerOutput
compile = compileWithRoot FixedRoot

compileEnumeration :: Config -> InstanceDoc -> Formula -> Either String CompilerOutput
compileEnumeration cfg instDoc formula
  | cfgTarget cfg /= TargetASP = Left "Enumeration requires target asp"
  | otherwise =
      compileWithRoot
        EnumerateRoots
        cfg
        instDoc {instanceTeam = (instanceTeam instDoc) {teamAssignmentsDoc = []}}
        formula

compileWithRoot :: RootSelection -> Config -> InstanceDoc -> Formula -> Either String CompilerOutput
compileWithRoot selection cfg instDoc formula = do
  validateConfig cfg
  model <- normalizeInstance instDoc
  let rootVars = teamVars (modelTeam model)
      rootSchema = S.fromList rootVars
      missingVars = S.toAscList (freeVars formula S.\\ rootSchema)
  unless (null missingVars) $
    Left ("Formula refers to variables not present in the input team: " ++ show missingVars)
  ir <- buildIR (cfgSemanticVariant cfg) rootSchema formula
  let compileSAT render = do
        cnf <- lowerToCNF (cfgConstancyStrategy cfg) model ir
        pure (CompilerOutput (render cfg rootSchema ir cnf))
  case cfgTarget cfg of
    TargetASP -> do
      program <- lowerToASP options model ir
      pure (CompilerOutput (renderASP program))
    TargetCNF -> compileSAT renderCNFOutput
    TargetDIMACS -> compileSAT renderDIMACSOutput
    TargetIR -> Left "Use compileIR to compile without an instance"
  where
    options = ASPOptions selection (if cfgDisjunctive cfg then Disjunctive else Cardinality) (cfgIncludeTrace cfg)

compileIR :: Config -> Formula -> Either String CompilerOutput
compileIR cfg formula = do
  validateConfig cfg
  let rootSchema = freeVars formula
  ir <- buildIR (cfgSemanticVariant cfg) rootSchema formula
  pure (CompilerOutput (renderIROutput cfg rootSchema ir))

validateConfig :: Config -> Either String ()
validateConfig cfg
  | cfgDisjunctive cfg && (cfgTarget cfg /= TargetASP || cfgSemanticVariant cfg /= Strict) =
      Left "--disjunctive requires target asp and --semantics strict"
  | otherwise = Right ()

renderOutput :: CompilerOutput -> String
renderOutput = unCompilerOutput

renderIROutput :: Config -> Schema -> IR -> String
renderIROutput cfg rootSchema ir
  | cfgIncludeTrace cfg =
      unlines
        [ "semantic variant: " ++ renderSemanticVariant (cfgSemanticVariant cfg),
          "root schema: " ++ renderSchema rootSchema,
          "IR:",
          renderIR ir
        ]
  | otherwise = renderIR ir

renderCNFOutput :: Config -> Schema -> IR -> CNF -> String
renderCNFOutput cfg rootSchema ir cnf =
  unlines (renderTracePrelude cfg rootSchema ir ++ renderCNFLines cnf)

renderDIMACSOutput :: Config -> Schema -> IR -> CNF -> String
renderDIMACSOutput cfg rootSchema ir cnf =
  unlines (map ("c " ++) (renderTracePrelude cfg rootSchema ir) ++ renderDIMACSLines cnf)

renderTracePrelude :: Config -> Schema -> IR -> [String]
renderTracePrelude cfg rootSchema ir
  | cfgIncludeTrace cfg =
      [ "semantic variant: " ++ renderSemanticVariant (cfgSemanticVariant cfg),
        "root schema: " ++ renderSchema rootSchema,
        "IR:"
      ]
        ++ lines (renderIR ir)
  | otherwise = []

renderSemanticVariant :: SemanticVariant -> String
renderSemanticVariant variant =
  case variant of
    Lax -> "lax"
    Strict -> "strict"
