"""Vault link graph builder (services/vault/graph.py)."""

from services.vault.graph import build_graph
from services.vault.scanner import Note, WikiLink
from services.vault.wikimap import WikiMap


def _note(rel_path, title, entity_type, links=None, is_dm=False, tags=None):
    return Note(
        rel_path=rel_path,
        abs_path="/" + rel_path,
        title=title,
        area=rel_path.split("/")[0],
        entity_type=entity_type,
        is_dm=is_dm,
        tags=tags or [],
        links=[WikiLink(target=t) for t in (links or [])],
    )


def _wm(*notes):
    wm = WikiMap()
    for n in notes:
        wm.add(n)
    return wm


def test_graph_nodes_edges_and_degree():
    wm = _wm(
        _note("2. The World/People/Vilde.md", "Vilde", "People", links=["Port M'Kaze"]),
        _note("2. The World/Locations/Port M'Kaze.md", "Port M'Kaze", "Locations"),
    )
    g = build_graph("/vault", wikimap=wm)

    assert g["stats"] == {"notes": 2, "links": 1, "includeDm": False}
    ids = {n["id"] for n in g["nodes"]}
    assert "2. The World/People/Vilde.md" in ids
    assert g["edges"] == [
        {"source": "2. The World/People/Vilde.md", "target": "2. The World/Locations/Port M'Kaze.md"}
    ]
    deg = {n["id"]: n["degree"] for n in g["nodes"]}
    assert deg["2. The World/People/Vilde.md"] == 1
    assert deg["2. The World/Locations/Port M'Kaze.md"] == 1
    # Node metadata surfaces for the UI (type/area for coloring).
    vilde = next(n for n in g["nodes"] if n["title"] == "Vilde")
    assert vilde["type"] == "People" and vilde["area"] == "2. The World"


def test_graph_excludes_dm_notes_by_default():
    wm = _wm(
        _note("2. The World/People/Vilde.md", "Vilde", "People", links=["Secret Plan"]),
        _note("0. DM Centre/Secret Plan.md", "Secret Plan", "", is_dm=True),
    )
    # Default scope: DM note hidden, and the player→DM edge dropped with it.
    g = build_graph("/vault", wikimap=wm)
    assert g["stats"]["notes"] == 1
    assert g["edges"] == []
    assert all(not n["isDm"] for n in g["nodes"])

    # Admin scope: DM note + the edge appear.
    g2 = build_graph("/vault", include_dm=True, wikimap=wm)
    assert g2["stats"]["notes"] == 2
    assert len(g2["edges"]) == 1
    assert g2["stats"]["includeDm"] is True


def test_graph_dedupes_edges_and_skips_self_and_unresolved():
    wm = _wm(
        # Two links to the same target + a self-link + a dangling link.
        _note("A.md", "A", "People", links=["B", "B", "A", "Ghost"]),
        _note("B.md", "B", "People"),
    )
    g = build_graph("/vault", wikimap=wm)
    assert g["edges"] == [{"source": "A.md", "target": "B.md"}]  # one edge only
    assert g["stats"]["links"] == 1
