"""
services/lorekeeper/cleaner.py

Strip Homebrewery (v3) layout markup from a pasted session recap, leaving clean
prose for the LLM to read. Homebrewery is a brewing/layout tool, so a recap is
peppered with presentation-only syntax that carries no narrative meaning:

  - ``\\page`` / ``\\column`` line breaks
  - curly-brace blocks ``{{classes ...}}`` (inline and multi-line), e.g.
    ``{{wide`` … ``}}``, ``{{note ...}}``, ``{{descriptive ...}}``
  - raw HTML wrappers (``<div>``, ``<span>``, ``<br>``, ``<hr>``) and comments

Headings, lists, tables, links, and prose are preserved. This is a pragmatic
cleaner, not a full Homebrewery parser — it targets the common constructs.
"""

from __future__ import annotations

import re

_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_PAGE_BREAK = re.compile(r"^\s*\\(?:page|column)\s*$", re.MULTILINE)
# A curly-brace opener: '{{' plus an optional class spec (a single whitespace-free
# token of CSS-ish chars) and an optional following space. In Homebrewery the run
# right after '{{' is always class names, never narrative content.
_BRACE_OPEN = re.compile(r"\{\{[\w,\-:#.%]*[ \t]?")
_HTML_WRAPPER = re.compile(r"</?(?:div|span|br|hr)\b[^>]*>", re.IGNORECASE)
_EXCESS_BLANKS = re.compile(r"\n{3,}")


def clean_recap(md: str) -> str:
    """Return *md* with Homebrewery layout markup removed and prose preserved."""
    if not md:
        return ""
    text = md.replace("\r\n", "\n")
    text = _HTML_COMMENT.sub("", text)
    text = _PAGE_BREAK.sub("", text)
    text = _BRACE_OPEN.sub("", text)
    text = text.replace("}}", "")
    text = _HTML_WRAPPER.sub("", text)
    text = _EXCESS_BLANKS.sub("\n\n", text)
    return text.strip() + "\n"
