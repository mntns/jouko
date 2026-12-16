module TeamLogic.SExpr
  ( Atom (..),
    SExpr (..),
    parseSExprText,
  )
where

import Data.Char (isSpace)

data Atom
  = ASymbol String
  | AString String
  deriving (Eq, Show)

data SExpr
  = SAtom Atom
  | SList [SExpr]
  deriving (Eq, Show)

data Pos = Pos
  { posLine :: Int,
    posCol :: Int
  }
  deriving (Eq, Show)

data TokenKind
  = TLParen
  | TRParen
  | TSymbol String
  | TStringLit String
  deriving (Eq, Show)

data Token = Token
  { tokenKind :: TokenKind,
    tokenPos :: Pos
  }
  deriving (Eq, Show)

parseSExprText :: String -> Either String SExpr
parseSExprText input = do
  toks <- lexTokens input
  parseSExpr toks

lexTokens :: String -> Either String [Token]
lexTokens = go (Pos 1 1)
  where
    go _ [] = Right []
    go pos (c : cs)
      | isSpace c = go (advance pos c) cs
      | c == ';' =
          let (nextPos, rest) = skipComment pos cs
           in go nextPos rest
      | c == '(' = prepend (Token TLParen pos) (go (advance pos c) cs)
      | c == ')' = prepend (Token TRParen pos) (go (advance pos c) cs)
      | c == '"' =
          case lexString pos (advance pos c) cs [] of
            Left err -> Left err
            Right (txt, nextPos, rest) -> prepend (Token (TStringLit txt) pos) (go nextPos rest)
      | otherwise =
          let (sym, rest, nextPos) = lexSymbol pos (c : cs)
           in prepend (Token (TSymbol sym) pos) (go nextPos rest)

    prepend tok = fmap (tok :)

skipComment :: Pos -> String -> (Pos, String)
skipComment pos [] = (pos, [])
skipComment pos (c : cs)
  | c == '\n' = (advance pos c, cs)
  | otherwise = skipComment (advance pos c) cs

advance :: Pos -> Char -> Pos
advance (Pos l c) ch
  | ch == '\n' = Pos (l + 1) 1
  | otherwise = Pos l (c + 1)

lexSymbol :: Pos -> String -> (String, String, Pos)
lexSymbol = go []
  where
    go acc p [] = (reverse acc, [], p)
    go acc p (c : cs)
      | isDelimiter c = (reverse acc, c : cs, p)
      | otherwise = go (c : acc) (advance p c) cs

isDelimiter :: Char -> Bool
isDelimiter c = isSpace c || c == '(' || c == ')' || c == ';'

lexString :: Pos -> Pos -> String -> String -> Either String (String, Pos, String)
lexString start pos chars acc =
  case chars of
    [] -> Left (at start "Unterminated string literal")
    c : cs
      | c == '"' -> Right (reverse acc, advance pos c, cs)
      | c == '\\' ->
          case cs of
            [] -> Left (at pos "Incomplete string escape")
            e : rest ->
              case escapeChar e of
                Nothing -> Left (at pos ("Unknown escape sequence \\" ++ [e]))
                Just decoded -> lexString start (advance (advance pos c) e) rest (decoded : acc)
      | otherwise -> lexString start (advance pos c) cs (c : acc)

escapeChar :: Char -> Maybe Char
escapeChar ch =
  case ch of
    'n' -> Just '\n'
    't' -> Just '\t'
    'r' -> Just '\r'
    '"' -> Just '"'
    '\\' -> Just '\\'
    _ -> Nothing

parseSExpr :: [Token] -> Either String SExpr
parseSExpr toks = do
  (expr, rest) <- parseOne toks
  case rest of
    [] -> Right expr
    tok : _ -> Left (at (tokenPos tok) "Unexpected tokens after complete expression")

parseOne :: [Token] -> Either String (SExpr, [Token])
parseOne [] = Left "Unexpected end of input"
parseOne (tok : rest) =
  case tokenKind tok of
    TLParen -> parseList (tokenPos tok) [] rest
    TRParen -> Left (at (tokenPos tok) "Unexpected ')' without matching '('")
    TSymbol s -> Right (SAtom (ASymbol s), rest)
    TStringLit s -> Right (SAtom (AString s), rest)

parseList :: Pos -> [SExpr] -> [Token] -> Either String (SExpr, [Token])
parseList start _ [] = Left (at start "Unclosed list: missing ')'")
parseList start acc (tok : rest) =
  case tokenKind tok of
    TRParen -> Right (SList (reverse acc), rest)
    _ -> do
      (expr, afterExpr) <- parseOne (tok : rest)
      parseList start (expr : acc) afterExpr

at :: Pos -> String -> String
at (Pos l c) msg = "Line " ++ show l ++ ", column " ++ show c ++ ": " ++ msg
