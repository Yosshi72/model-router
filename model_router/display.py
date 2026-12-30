"""Terminal presentation only. Never modify the App Server payload."""
import io
import os
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import unquote

from markdown_it import MarkdownIt
from markdown_it.token import Token
from rich import box
from rich.console import Console
from rich.markdown import Heading, Markdown, TableElement
from rich.table import Table
from rich.text import Text
from rich.theme import Theme

STYLES = {
    "strong": "1", "dim": "2", "prompt": "1;36",
    "warning": "33", "error": "1;31", "input": "97;100",
}
THEME = Theme({
    "markdown.h1": "bold underline", "markdown.h2": "bold cyan",
    "markdown.code": "cyan", "markdown.a": "underline cyan",
    "markdown.block_quote": "dim", "markdown.table.header": "bold cyan",
})
PARSER = MarkdownIt("commonmark", {"html": False}).enable("table")
# Local file links are text only. No OSC hyperlink or URL handler is invoked.
validate_link = PARSER.validateLink
PARSER.validateLink = lambda url: url.startswith("file:///") or validate_link(url)


def enabled(stream):
    return stream.isatty() and "NO_COLOR" not in os.environ and os.getenv("TERM") != "dumb"


def style(text, role, *, stream=None):
    if not enabled(sys.stdout if stream is None else stream):
        return text
    return f"\033[{STYLES[role]}m{text}\033[0m"


def error(text):
    print(style(str(text), "error", stream=sys.stderr), file=sys.stderr)


def visible(text):
    return "".join(c if c.isprintable() or c in "\n\u200d" else repr(c)[1:-1] for c in text)


def width():
    return max(1, shutil.get_terminal_size().columns)


def shorten(text):
    """Only shorten absolute paths rooted in cwd, never URL or sibling prefixes."""
    root = str(Path.cwd())
    if root == "/":
        return text
    pattern = r"(?<![a-zA-Z0-9_./:~-])" + re.escape(root) + r"/(?!\.\.(?:/|$))"
    return re.sub(pattern, "", text)


def fit(text, columns):
    line = Text(visible(text).replace("\n", " "))
    line.truncate(max(0, columns), overflow="ellipsis")
    return line.plain


def user_block(text, columns):
    """Pad every physical row including continuations, with a hanging indent."""
    console = Console(width=columns)
    lines = []
    marker = " › " if columns >= 5 else ("›" if columns >= 3 else "")
    for paragraph in visible(text.expandtabs(4)).split("\n"):
        for row in Text(paragraph).wrap(console, max(2, columns - len(marker))):
            prefix = marker if not lines else " " * len(marker)
            line = Text(prefix + row.plain)
            line.truncate(columns, pad=True)
            lines.append(style(line.plain, "input"))
    return "\n".join(lines)


class LeftHeading(Heading):
    LEVEL_ALIGN = {"h1": "left"}


class ResponsiveTable(TableElement):
    def __rich_console__(self, console, options):
        headers = self.header.row.cells if self.header and self.header.row else []
        rows = self.body.rows if self.body else []
        if options.max_width >= 9 * len(headers) or not rows:
            table = Table(box=box.SIMPLE_HEAD, show_edge=False, pad_edge=False,
                          collapse_padding=True, header_style="markdown.table.header",
                          border_style="dim")
            for header in headers:
                table.add_column(header.content, overflow="fold")
            for row in rows:
                table.add_row(*(cell.content for cell in row.cells))
            yield table
            return
        for index, row in enumerate(rows):
            if index:
                yield Text()
            for key, value in zip(headers, row.cells):
                yield Text.assemble((key.content.plain, "bold cyan"), "  ", value.content)


def inline_tokens(children):
    """Use plain visible link destinations even without OSC 8 support."""
    target = None
    label = []
    for token in children:
        if token.type == "link_open":
            href = token.attrGet("href") or ""
            if href.startswith("file:///"):
                href = href.removeprefix("file://")
            target = href if "://" in href else shorten(unquote(href))
            label = []
            yield Token("a_open", "a", 1)
        elif token.type == "link_close":
            yield Token("a_close", "a", -1)
            if target and target != "".join(label):
                yield Token("text", "", 0, content=visible(f" ({target})"))
            target = None
        else:
            if token.type == "image":
                token = Token("text", "", 0, content=token.content or "画像")
            if token.type in ("text", "code_inline"):
                token.content = visible(shorten(token.content))
                if target is not None:
                    label.append(token.content)
            yield token


class Answer(Markdown):
    elements = {**Markdown.elements, "table_open": ResponsiveTable, "heading_open": LeftHeading}
    inlines = Markdown.inlines | {"a"}

    def __init__(self, text):
        super().__init__("", hyperlinks=False)
        self.parsed = PARSER.parse(text)
        for token in self.parsed:
            if token.children:
                token.children = list(inline_tokens(token.children))


def markdown(text, columns=None):
    if not sys.stdout.isatty() or os.getenv("TERM") == "dumb":
        return visible(text)
    columns = width() if columns is None else columns
    buffer = io.StringIO()
    console = Console(file=buffer, width=max(2, columns), theme=THEME,
                      force_terminal=enabled(sys.stdout), highlight=False)
    clean = visible(text.expandtabs(4))
    try:
        console.print(Answer(clean) if columns >= 8 else Text(clean))
    except (ValueError, IndexError, AssertionError, ZeroDivisionError):
        # Degenerate widths or unsupported nesting must not lose a reply.
        buffer.seek(0)
        buffer.truncate()
        console.print(Text(clean))
    return "\n".join(line.rstrip() for line in buffer.getvalue().splitlines()).strip("\n")
