# /code/dashboard/license_view.py
"""
Render the license, a small Markdown file, as safe HTML for the dashboard.

The dialog of the dashboard shows the license as headings, paragraphs and a
real table instead of raw Markdown. This is deliberately not a general
Markdown converter. It supports exactly what ``LICENSE.md`` uses:

- headings (``#`` to ``######``), shown two levels lower so that they sit
  under the dialog's own title;
- paragraphs, where consecutive lines belong to one paragraph;
- tables with a header row;
- inline ``code``, ``_emphasis_`` and ``[text](url)`` links.

Anything else is shown as plain paragraph text, so no content is ever dropped.

The output is safe to embed:

- All text is HTML-escaped, so markup in the license is shown, never run.
- Only ``http://`` and ``https://`` links become links. They open in a new tab
  with ``rel="noopener noreferrer"``. Any other target, for example a relative
  path into the repository or ``javascript:``, is shown as plain text with the
  target as a tooltip.

Rendering only changes the presentation. The words of the output are those of
the input, in the same order; a test checks this for the real license.
"""

import html
import re

# Headings are shown this many levels lower, because the dialog title is the h2.
_HEADING_SHIFT = 2

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_TABLE_SEPARATOR = re.compile(r"^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?$")
_INLINE = re.compile(
    r"`(?P<code>[^`]+)`"
    r"|\[(?P<text>[^\]]+)\]\((?P<url>[^)\s]+)\)"
    r"|(?<!\w)_(?P<emphasis>[^_]+)_(?!\w)"
)


def _link(text: str, url: str) -> str:
    """Return a link for an ``http(s)`` target, or plain text with a tooltip."""
    if url.lower().startswith(("http://", "https://")):
        return f'<a href="{html.escape(url)}" target="_blank" rel="noopener noreferrer">{html.escape(text)}</a>'
    return f'<span class="ref" title="{html.escape(url)}">{html.escape(text)}</span>'


def _inline(text: str) -> str:
    """Return ``text`` as HTML, with inline code, emphasis and links applied."""
    parts: list[str] = []
    position = 0
    for match in _INLINE.finditer(text):
        parts.append(html.escape(text[position:match.start()]))
        if match.group("code") is not None:
            parts.append(f"<code>{html.escape(match.group('code'))}</code>")
        elif match.group("text") is not None:
            parts.append(_link(match.group("text"), match.group("url")))
        else:
            parts.append(f"<em>{html.escape(match.group('emphasis'))}</em>")
        position = match.end()
    parts.append(html.escape(text[position:]))
    return "".join(parts)


def _split_row(line: str) -> list[str]:
    """Split a table row into its trimmed cells."""
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _table(lines: list[str], start: int) -> tuple[str, int]:
    """Render the table that begins at ``lines[start]``.

    Returns the HTML and the index of the first line after the table.
    """
    header = _split_row(lines[start])
    position = start + 2  # Skip the header and the separator row.
    rows: list[list[str]] = []
    while position < len(lines) and lines[position].strip().startswith("|"):
        rows.append(_split_row(lines[position]))
        position += 1

    head = "".join(f"<th>{_inline(cell)}</th>" for cell in header)
    body = "".join(
        "<tr>" + "".join(f"<td>{_inline(cell)}</td>" for cell in row) + "</tr>" for row in rows
    )
    markup = (
        '<div class="table-scroll"><table>'
        f"<thead><tr>{head}</tr></thead><tbody>{body}</tbody>"
        "</table></div>"
    )
    return markup, position


def render_license_html(markdown: str) -> str:
    """Return the Markdown license as safe HTML.

    See the module documentation for what is supported and how links are
    handled.
    """
    lines = markdown.splitlines()
    blocks: list[str] = []
    paragraph: list[str] = []

    def end_paragraph() -> None:
        if paragraph:
            blocks.append("<p>" + _inline(" ".join(paragraph)) + "</p>")
            paragraph.clear()

    position = 0
    while position < len(lines):
        line = lines[position].strip()

        if not line:
            end_paragraph()
            position += 1
            continue

        heading = _HEADING.match(line)
        if heading:
            end_paragraph()
            level = min(6, len(heading.group(1)) + _HEADING_SHIFT)
            blocks.append(f"<h{level}>{_inline(heading.group(2))}</h{level}>")
            position += 1
            continue

        is_table = (
            line.startswith("|")
            and position + 1 < len(lines)
            and _TABLE_SEPARATOR.match(lines[position + 1].strip()) is not None
        )
        if is_table:
            end_paragraph()
            markup, position = _table(lines, position)
            blocks.append(markup)
            continue

        paragraph.append(line)
        position += 1

    end_paragraph()
    return "\n".join(blocks)
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=209b14f67ccea82c6a2aeeecfda95f5cdaa20d10728bbbe187b4f9c8942c49bde83cceb44384d56c39c9ad105b7360880be3f6e5bc914e008e3b63bcea53817a sig=gTdUiNurNQ6RJeWZVV7oQeKnwITS2yBVe+9yiNxzIyUZYghpAT+ZMApRlk0ZKeMOAO6w+PwSjXxYb5bct+hbiZs+rWdwserTe1pUBYiQS/IjI7/TrleHfRRkKFp4E6W1z0iPQEfiDzsDzfzL1xk5c6llslMU/fYJAiRoRgCBfHR84IW+TWeYfzoyhfD7qQvnR9guaFwrIAom+a9LZhpYADTK7mKps0rRHj06HTLv9JhZC1QODoAW/7UFQPS0XIBw/ICnAU2msMpbK7GYTqBIE6lPDrJWJlJg8j7WtGY1Ynj7DjVoInwu/CnuqgkwJqjCgxLpbzZvuU7rHwWTly6CClZH/k/7+9SQoi+mVIDL1+8Lb5xb/N5df5U3imUsSkFf6TgD5OzREwoOiVhSgX1a5fpAwrjtA6y8ftoYf5nigXpbk+feU5XZ4Ijt1MjEwbE7L5qb1ocy4WnZvhcVa0DsJhFFXRb0HM2v4cCmT/lOZ4anSJXm9S1VwuVt4BI4kBJ7gAI3ZgGq5F6ebMZaMMlmp+CA9tyQPpSkBmT0moYqh8/++hX6K1L+ii7Sc8HLfuENEdUu13QnTojjwdnERKj7RUnLg4HgaCFPTW5MWOUh9Bj8ePHKN5/yDVpvBiSvnE5S4I+6N3c02joTTPOptYXv1B24c7D1hXjFnR85MDB32XdOX0BvSLxOOHVf2lJVc2BuyqoVT/fEo1Zptj21Pg6ymYTQCBfGe1XNSjrJMzKOn7wnmBZrPxldIAY0EjHraLoJ2Lfprc01jXQcbMuivDYsIsE9YyFrtvXtMCKt5+kSXSxzWggZrnuhE2KDj11pwVlNMKjbUxmjmOy1bNbqsRPkIGtnI3/6lsUytfu8Fe1hLXt1i+3yXiMtOaCgB5/fxQCGRJVpJauO1NeE9DrIHvYU+Tg77i+lyFKTYEhaUvqx3oR/pRYM0ZbvOowz5JbIsp7AAi/Neh76QuxhDF1+z/GkgUQwEPoBY2AHiA5pdw0maAKZf57eMLB8kpIwqN8QB4b9vtpvN5YUv2kCNUvTcB8LJvfyPfJrUXR0uALyYtvoQAzJByyVTQEfjrSlPsH04iX5X53PcpPqgXQ/4750+35ptVMsvwwf0KQOaF2SaW43dwoykafVLUnOboKWME7g4IcKc5YEP9FdtUqas9Jw6YYwcpBkj9ZbMgaExOMI/kmo8/zz54d4OR/qSN7aMT6UDBangu4buHq002naYVPwZvxd8BxSFNDIGRHu6YqtakUzW5OaR8l3GkGy4Ntx8oaXhP8CSNBVNTbhQ4SUtMC2KfnVMuJWlfKe+eJ7MRAYsp3Y37qmmJTZP4qXQ7TBBViP/+HX9lAxPwfyhYu5pTK0wlcAlQ==
