"""
services/lorekeeper/jsonparse.py

Tolerant JSON extraction from LLM replies. Local models wrap JSON in ```code
fences```, prepend chatter ("Here is the JSON:"), or emit a trailing comma, so a
bare ``json.loads`` is too brittle for the extraction stage. This mirrors the
salvage logic in ``src/deep_research.py`` but as small free functions the
Lorekeeper pipeline can share and unit-test in isolation.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, List, Optional

logger = logging.getLogger(__name__)

_FENCE = re.compile(r"^\s*```(?:json|JSON)?\s*\n(.*?)\n?\s*```\s*$", re.DOTALL)
_TRAILING_COMMA = re.compile(r",\s*([}\]])")


def _strip_fence(text: str) -> str:
    m = _FENCE.match(text or "")
    return m.group(1).strip() if m else (text or "").strip()


def _loads(text: str) -> Optional[Any]:
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        pass
    # Retry once with a forgiving trailing-comma fixup (a very common LLM slip).
    try:
        return json.loads(_TRAILING_COMMA.sub(r"\1", text))
    except (json.JSONDecodeError, TypeError):
        return None


def parse_json_array(text: str) -> List[Any]:
    """Extract a JSON array from LLM output, returning ``[]`` on failure.

    Tries the whole reply first, then the outermost ``[...]`` span. Always logs
    (not raises) so a single bad reply degrades to "no entities", never a 500.
    """
    body = _strip_fence(text)
    parsed = _loads(body)
    if isinstance(parsed, list):
        return parsed

    match = re.search(r"\[[\s\S]*\]", body)
    if match:
        parsed = _loads(match.group())
        if isinstance(parsed, list):
            return parsed

    logger.warning("Could not parse JSON array from LLM reply: %s", (text or "")[:200])
    return []
