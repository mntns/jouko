module TeamLogic.Solver (SolverTask (..), runClingo) where

import Control.Exception (IOException, try)
import System.Exit (ExitCode (..))
import System.IO (hClose, hPutStr)
import System.Process (CreateProcess (..), StdStream (..), proc, waitForProcess, withCreateProcess)

data SolverTask = Check | Enumerate
  deriving (Eq, Show)

-- Inherit stdout/stderr so enumeration does not accumulate all models in memory.
runClingo :: SolverTask -> String -> IO (Either String ())
runClingo task program = do
  result <- try invoke :: IO (Either IOException ExitCode)
  pure $ case result of
    Left err -> Left ("Could not run clingo (ensure it is on PATH): " ++ show err)
    Right ExitSuccess -> Right ()
    Right (ExitFailure code)
      | code `elem` [10, 20, 30] -> Right () -- SAT, UNSAT, exhausted enumeration
      | otherwise -> Left ("clingo failed with exit code " ++ show code)
  where
    args = case task of
      Check -> ["-", "--models=1"]
      Enumerate -> ["-", "--models=0", "--project=project"]
    invoke = withCreateProcess (proc "clingo" args) {std_in = CreatePipe} $ \input _ _ process ->
      case input of
        Nothing -> ioError (userError "clingo stdin pipe was not created")
        Just handle -> do
          hPutStr handle program
          hClose handle
          waitForProcess process
