"""
services/lorekeeper/style_corpus.py

External style exemplars for the Lorekeeper generator. Generated articles should
read like a blend of THREE references:

  1. the Obsidian vault           — house style (handled in the planner via
                                     ``_gather_exemplars``; not fetched here),
  2. criticalrole.fandom.com      — Category:Campaign_Four_episodes, the
                                     in-universe encyclopedic episode write-ups,
  3. Wikipedia                    — neutral encyclopedic register and structure.

Sources 2 and 3 are pulled from their MediaWiki APIs and cached to disk with a
TTL, so generation never blocks on the network after warm-up and degrades to
vault-only exemplars if a fetch fails. Everything here is best-effort: any error
yields an empty list rather than breaking a Lorekeeper run.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Awaitable, Callable, Dict, List, Optional

from services.lorekeeper.jsonparse import parse_json_array

logger = logging.getLogger(__name__)

_CACHE_PATH = os.path.join("data", "lorekeeper_style_corpus.json")
_DEFAULT_TTL = 7 * 24 * 3600  # one week
_MAX_CHARS = 1400             # per exemplar — keep the few-shot lean
# Wikimedia's API enforces a User-Agent policy: a generic UA gets 403. Include a
# contact/project URL so the Wikipedia fetch isn't blocked.
_UA = "Odysseus/1.0 (https://github.com/kampongpiggg/odysseus; self-hosted D&D wiki assistant)"

FANDOM_API = "https://criticalrole.fandom.com/api.php"
FANDOM_CATEGORY = "Category:Campaign_Four_episodes"
WIKIPEDIA_API = "https://en.wikipedia.org/w/api.php"
# Encyclopedic prose about fantasy subjects — the closest register to our domain.
WIKIPEDIA_TITLES = ["Aragorn", "Gandalf", "Drizzt Do'Urden", "Geralt of Rivia"]


# ----------------------------------------------------------------------------
# Wikitext → plain prose (Fandom has no TextExtracts extension, so we parse the
# raw wikitext and strip it ourselves).
# ----------------------------------------------------------------------------

def wikitext_to_text(wt: str) -> str:
    """Reduce MediaWiki wikitext to readable prose: drop templates (incl. the
    leading infobox), tables, refs, files/categories, and markup; keep link
    display text and section bodies."""
    t = wt or ""
    t = re.sub(r"<!--.*?-->", "", t, flags=re.S)
    t = re.sub(r"<ref[^>]*?/>", "", t)
    t = re.sub(r"<ref.*?</ref>", "", t, flags=re.S)
    # Templates {{...}} — iterate to clear nested ones (infoboxes, episode tags).
    prev = None
    while prev != t:
        prev = t
        t = re.sub(r"\{\{[^{}]*\}\}", "", t)
    t = re.sub(r"\{\|.*?\|\}", "", t, flags=re.S)                      # tables
    t = re.sub(r"\[\[(?:File|Image|Category):[^\]]*\]\]", "", t, flags=re.I)
    t = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]|]+)\]\]", r"\1", t)           # [[a|b]] -> b
    t = re.sub(r"\[https?://\S+\s+([^\]]+)\]", r"\1", t)               # [url text] -> text
    t = re.sub(r"\[https?://\S+\]", "", t)
    t = t.replace("'''", "").replace("''", "")
    t = re.sub(r"^=+\s*(.*?)\s*=+\s*$", r"\1", t, flags=re.M)          # ==Heading== -> Heading
    t = re.sub(r"<[^>]+>", "", t)                                      # stray HTML
    t = re.sub(r"\n{3,}", "\n\n", t)
    t = re.sub(r"[ \t]+", " ", t)
    return t.strip()


def _trim(text: str, limit: int = _MAX_CHARS) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    # Prefer to end on a sentence/paragraph boundary.
    for sep in ("\n\n", ". ", "\n"):
        idx = cut.rfind(sep)
        if idx > limit * 0.5:
            return cut[: idx + (len(sep) if sep != ". " else 1)].strip()
    return cut.strip()


# ----------------------------------------------------------------------------
# Fetchers (synchronous httpx; callers run them off the event loop)
# ----------------------------------------------------------------------------

def _fetch_fandom(client, n: int) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    r = client.get(FANDOM_API, params={
        "action": "query", "list": "categorymembers",
        "cmtitle": FANDOM_CATEGORY, "cmlimit": str(max(n * 2, 6)),
        "cmtype": "page", "format": "json",
    })
    r.raise_for_status()
    members = r.json().get("query", {}).get("categorymembers", [])
    for m in members:
        if len(out) >= n:
            break
        title = m.get("title")
        if not title:
            continue
        pr = client.get(FANDOM_API, params={
            "action": "parse", "page": title, "prop": "wikitext", "format": "json",
        })
        if pr.status_code != 200:
            continue
        wt = pr.json().get("parse", {}).get("wikitext", {}).get("*", "")
        text = _trim(wikitext_to_text(wt))
        if len(text) >= 200:  # skip stubs
            out.append({"source": "criticalrole.fandom.com", "title": title, "text": text})
    return out


def _fetch_wikipedia(client, titles: List[str], n: int) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    for title in titles:
        if len(out) >= n:
            break
        r = client.get(WIKIPEDIA_API, params={
            "action": "query", "prop": "extracts", "explaintext": "1",
            "redirects": "1", "titles": title, "format": "json",
        })
        if r.status_code != 200:
            continue
        pages = r.json().get("query", {}).get("pages", {})
        for _pid, page in pages.items():
            extract = page.get("extract", "")
            text = _trim(extract)
            if len(text) >= 200:
                out.append({"source": "Wikipedia", "title": page.get("title", title), "text": text})
    return out


def fetch_corpus(n_fandom: int = 2, n_wikipedia: int = 2, timeout: float = 12.0) -> List[Dict[str, str]]:
    """Fetch fresh exemplars from both web sources. Best-effort and partial: a
    failure in one source still returns the other's results (or ``[]``)."""
    import httpx

    refs: List[Dict[str, str]] = []
    try:
        with httpx.Client(timeout=timeout, headers={"User-Agent": _UA}, follow_redirects=True) as client:
            try:
                refs += _fetch_fandom(client, n_fandom)
            except Exception as e:
                logger.info("Lorekeeper style: fandom fetch failed: %s", e)
            try:
                refs += _fetch_wikipedia(client, WIKIPEDIA_TITLES, n_wikipedia)
            except Exception as e:
                logger.info("Lorekeeper style: wikipedia fetch failed: %s", e)
    except Exception as e:
        logger.info("Lorekeeper style: corpus fetch failed: %s", e)
    return refs


# ----------------------------------------------------------------------------
# Disk cache
# ----------------------------------------------------------------------------

def _load_cache() -> dict:
    try:
        with open(_CACHE_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}


def _save_cache(refs: List[Dict[str, str]]) -> None:
    try:
        os.makedirs(os.path.dirname(_CACHE_PATH), exist_ok=True)
        with open(_CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump({"fetched_at": time.time(), "refs": refs}, f, ensure_ascii=False, indent=2)
    except OSError as e:
        logger.info("Lorekeeper style: could not cache corpus: %s", e)


def get_style_exemplars(
    n_fandom: int = 1,
    n_wikipedia: int = 1,
    ttl: float = _DEFAULT_TTL,
    refresh: bool = False,
    allow_fetch: bool = True,
) -> List[Dict[str, str]]:
    """Return cached external style exemplars, refetching when stale/forced.

    With ``allow_fetch=False`` this is **cache-only**: it never hits the network,
    just returns whatever is cached (even if stale) or ``[]``. Article generation
    uses that mode so it abides by learned rules and only reuses the corpus from
    cache — it must never pull fresh articles mid-generation. The "Learn Writing
    Style" action uses the default (fetching) mode to warm the cache.

    Synchronous — call via ``asyncio.to_thread`` from async code. Never raises.
    """
    cache = _load_cache()
    fresh = cache.get("refs") if (time.time() - cache.get("fetched_at", 0) < ttl) else None
    if refresh or not fresh:
        if not allow_fetch:
            fresh = cache.get("refs") or []   # cache-only: stale is fine, no network
        else:
            fetched = fetch_corpus(n_fandom=max(n_fandom, 2), n_wikipedia=max(n_wikipedia, 2))
            if fetched:
                _save_cache(fetched)
                fresh = fetched
            elif cache.get("refs"):
                fresh = cache["refs"]  # stale-but-usable beats nothing
            else:
                fresh = []

    # Return a balanced slice: up to n per source, source order fandom→wikipedia.
    picked: List[Dict[str, str]] = []
    for src, want in (("criticalrole.fandom.com", n_fandom), ("Wikipedia", n_wikipedia)):
        picked += [r for r in fresh if r.get("source") == src][:want]
    return picked


# ----------------------------------------------------------------------------
# Style distillation — turn raw exemplars into a few reusable style RULES (saved
# into the Brain as editable memories; see services/lorekeeper/style_learn.py).
# ----------------------------------------------------------------------------

LLM = Callable[[List[Dict[str, str]]], Awaitable[str]]

_DISTILL_SYSTEM = (
    "You are a writing-style analyst. You read reference articles and distil the "
    "SHARED, reusable conventions of their voice — register, tense, sentence "
    "rhythm, neutrality, and how facts are organised. You describe HOW they are "
    "written, never WHAT they are about."
)

_DISTILL_USER = """From these reference articles, extract up to {maxr} concise STYLE RULES
capturing their shared encyclopedic voice for writing in-universe wiki articles.

Each rule: one short imperative line about register/structure/tense/tone (e.g.
"Open with a one-sentence definition of the subject."). Do NOT name any specific
subject, person, place, or the sources. The target voice is strictly in-universe
— no episodes, sessions, players, dice, or real-world framing.

Return ONLY a JSON array of strings (no prose, no code fences).

{blocks}"""


async def distill_style_rules(llm: LLM, exemplars: List[Dict[str, str]], max_rules: int = 6) -> List[str]:
    """Distil ``exemplars`` (``{source,title,text}`` dicts) into up to
    ``max_rules`` short, reusable style rules. Returns ``[]`` (never raises) on an
    empty input or an unparseable reply."""
    blocks = "\n\n".join(
        f"--- REFERENCE ({e.get('source', 'reference')}) ---\n{e.get('text', '')}"
        for e in (exemplars or []) if e.get("text")
    )
    if not blocks:
        return []
    user = _DISTILL_USER.format(maxr=max_rules, blocks=blocks)
    try:
        reply = await llm([{"role": "system", "content": _DISTILL_SYSTEM}, {"role": "user", "content": user}])
    except Exception as e:
        logger.info("style distill failed: %s", e)
        return []

    rules: List[str] = []
    seen = set()
    for raw in parse_json_array(reply):
        if isinstance(raw, str):
            s = raw
        elif isinstance(raw, dict):
            s = str(raw.get("text") or raw.get("rule") or "")
        else:
            continue
        s = s.strip().lstrip("-•* ").strip()
        if len(s) < 5:
            continue
        key = s.lower()
        if key in seen:
            continue
        seen.add(key)
        rules.append(s)
        if len(rules) >= max_rules:
            break
    return rules
