{-# LANGUAGE DerivingStrategies #-}
{-# LANGUAGE GeneralizedNewtypeDeriving #-}

module TeamLogic.IR.Types
  ( Dom,
    Var,
    Schema,
    Assignment,
    Team,
    RelSym,
    Structure (..),
    Constraint (..),
    NodeId (..),
    OpId (..),
    Op (..),
    IR (..),
    SemanticVariant (..),
  )
where

import Data.Map.Strict (Map)
import Data.Set (Set)
import TeamLogic.Syntax (PredName, Term, VarName)

type Dom = Int

type Var = VarName

type Schema = Set Var

type Assignment = Map Var Dom

type Team = Set Assignment

type RelSym = PredName

data Structure = Structure
  { dom :: Set Dom,
    rel :: Map RelSym (Set [Dom]),
    consts :: Map String Dom
  }
  deriving (Eq, Show)

data Constraint
  = CAtom RelSym [Term]
  | CNegAtom RelSym [Term]
  | CEq Term Term
  | CNeq Term Term
  | CDep [Var] Var
  | CInc [Var] [Var]
  | CExc [Var] [Var]
  | CAnon [Var] [Var]
  | CIndep [Var] [Var] [Var]
  deriving (Eq, Show)

newtype NodeId = NodeId Int
  deriving stock (Eq, Ord)
  deriving newtype (Show)

newtype OpId = OpId Int
  deriving stock (Eq, Ord)
  deriving newtype (Show)

-- Branches list parent, left child, right child. Quantifiers list parent,
-- then extended child. A constraint applies to its single input node.
data Op
  = Conjunction NodeId NodeId NodeId
  | Split SemanticVariant NodeId NodeId NodeId
  | Universal Var NodeId NodeId
  | Existential SemanticVariant Var NodeId NodeId
  | Require Constraint NodeId
  deriving (Eq, Show)

data IR = IR
  { nodes :: Map NodeId Schema,
    ops :: Map OpId Op,
    root :: NodeId
  }
  deriving (Eq, Show)

data SemanticVariant
  = Lax
  | Strict
  deriving (Eq, Show)
