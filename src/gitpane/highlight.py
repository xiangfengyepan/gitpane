"""Syntax colours for the View panel: Pygments tokens mapped onto the theme's colours."""

from __future__ import annotations

from pygments import lex
from pygments.lexer import Lexer
from pygments.lexers import get_lexer_for_filename
from pygments.token import Comment, Keyword, Name, Number, Operator, String, Token, Generic, Literal
from pygments.util import ClassNotFound
from rich.style import Style
from rich.text import Text

from . import theme

# Most specific first: the first token type that contains the token wins.
COLOURS = [
    (Comment, Style(color=theme.GRAY, italic=True)),
    (Keyword.Constant, Style(color=theme.YELLOW)),
    (Keyword, Style(color=theme.MAGENTA)),
    (Name.Builtin, Style(color=theme.CYAN)),
    (Name.Function, Style(color=theme.BLUE)),
    (Name.Class, Style(color=theme.YELLOW)),
    (Name.Decorator, Style(color=theme.YELLOW)),
    (Name.Tag, Style(color=theme.RED)),
    (Name.Attribute, Style(color=theme.YELLOW)),
    (String, Style(color=theme.GREEN)),
    (Number, Style(color=theme.YELLOW)),
    (Literal, Style(color=theme.YELLOW)),
    (Operator.Word, Style(color=theme.MAGENTA)),
    (Operator, Style(color=theme.CYAN)),
    (Generic.Heading, Style(color=theme.BLUE, bold=True)),
    (Generic.Subheading, Style(color=theme.BLUE, bold=True)),
    (Generic.Strong, Style(bold=True)),
    (Generic.Emph, Style(italic=True)),
]
_cache: dict[object, Style | None] = {}


def _style(ttype: object) -> Style | None:
    if ttype not in _cache:
        _cache[ttype] = next((s for t, s in COLOURS if ttype in t), None)
    return _cache[ttype]


def lexer_for(path: str) -> Lexer | None:
    try:
        return get_lexer_for_filename(path, stripnl=False, ensurenl=False, stripall=False)
    except ClassNotFound:
        return None


def highlight(lines: list[str], lexer: Lexer | None) -> list[Text] | None:
    """One coloured Text per line (same text as `lines`), or None with no lexer.
    The whole file is lexed at once so strings and comments over several lines stay right."""
    if lexer is None or not lines:
        return None
    out: list[Text] = [Text()]
    for ttype, value in lex("\n".join(lines), lexer):
        if ttype is Token.Text.Whitespace and value == "\n":
            out.append(Text())
            continue
        style = _style(ttype)
        parts = value.split("\n")
        for k, part in enumerate(parts):
            if k:
                out.append(Text())
            if part:
                out[-1].append(part, style)
    if len(out) != len(lines) or any(t.plain != s for t, s in zip(out, lines)):
        return None  # the lexer changed the text (some do): plain text is safer than misplaced colours
    return out
