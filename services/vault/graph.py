"""
services/vault/graph.py

Build an Obsidian-style link graph from the vault for the Library's graph view:
nodes are notes, edges are resolved ``[[wikilinks]]`` between them. Pure and
read-only — built on :class:`WikiMap`, so it reflects the same vault study the
Lorekeeper pipeline uses.

Spoiler scope: DM-only notes (``0. DM Centre`` / ``0. Prep``, flagged ``is_dm``
by the scanner) are excluded by default and only included when ``include_dm`` is
set — the caller gates that on admin, matching the design spec's player-facing vs
DM-only split.
"""

from __future__ import annotations

from typing import Dict, List, Optional

from services.vault.wikimap import WikiMap


def build_graph(
    vault_root: str,
    include_dm: bool = False,
    wikimap: Optional[WikiMap] = None,
) -> dict:
    """Return ``{"nodes": [...], "edges": [...], "stats": {...}}`` for the vault.

    Each node carries ``id`` (vault-relative path), ``title``, ``type`` (the
    immediate folder, e.g. "People"), ``area`` (top-level folder), ``isDm``,
    ``tags``, and a link ``degree`` for sizing. Each edge is a ``source`` →
    ``target`` pair of node ids; edges are de-duplicated and never self-loop, and
    only connect notes that are *both* visible under the current scope.

    Pass a prebuilt ``wikimap`` to avoid re-scanning; otherwise the vault is
    scanned fresh.
    """
    wm = wikimap or WikiMap.build(vault_root)

    notes = [n for n in wm.by_path.values() if include_dm or not n.is_dm]
    visible = {n.rel_path for n in notes}

    nodes: List[dict] = [
        {
            "id": n.rel_path,
            "title": n.title or n.rel_path,
            "type": n.entity_type or "",
            "area": n.area or "",
            "isDm": bool(n.is_dm),
            "tags": list(n.tags or []),
            "degree": 0,
        }
        for n in notes
    ]
    node_by_id = {node["id"]: node for node in nodes}

    edges: List[dict] = []
    seen: set = set()
    for n in notes:
        for _link, resolved in wm.resolved_links(n):
            # Skip unresolved links, self-loops, and links to notes hidden by
            # the current scope (e.g. a player-facing note linking a DM note).
            if not resolved or resolved == n.rel_path or resolved not in visible:
                continue
            key = (n.rel_path, resolved)
            if key in seen:
                continue
            seen.add(key)
            edges.append({"source": n.rel_path, "target": resolved})
            node_by_id[n.rel_path]["degree"] += 1
            node_by_id[resolved]["degree"] += 1

    return {
        "nodes": nodes,
        "edges": edges,
        "stats": {
            "notes": len(nodes),
            "links": len(edges),
            "includeDm": bool(include_dm),
        },
    }
