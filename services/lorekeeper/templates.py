"""
services/lorekeeper/templates.py

Per-type Wikipedia-style **infobox** skeletons for newly generated articles,
derived from the campaign vault's own articles (the ``> [!infobox]`` callouts in
``2. The World/<Type>/``). The generator injects the matching skeleton so new
drafts adopt the wiki's house layout instead of being plain prose.

Each template is the infobox callout with empty value cells. ``# `=this.file.name` ``
is the vault's Dataview idiom that renders the note's filename as the title, so it
works regardless of the eventual filename. The portrait is a ``%% … %%`` comment
placeholder (no image exists until Atelier generates one). Appends do NOT use
these — the user merges those into the existing article by hand.

Keyed by the vault's actual ``2. The World`` subfolders.
"""

from __future__ import annotations

from typing import Optional

_PEOPLE = """\
> [!infobox]
> # `=this.file.name`
> %% portrait: ![[name.jpg]] — add when available %%
> ###### Basic Information
> Info | Description |
> ---|---|
> Home | |
> Group | |
> Sex | |
> Race | |
> Age | |
> Condition | |
> ###### Rules Info
> Info | Description |
> ---|---|
> Alignment | |
> Class | |"""

_LOCATIONS = """\
> [!infobox]
> # `=this.file.name`
> %% image: ![[name.jpg]] — add when available %%
> ###### Geography
> Info | Description |
> ---|---|
> Type | |
> Size | |
> Region | |
> ###### Politics
> Info | Description |
> ---|---|
> Govt | |
> Ruler | |
> ###### Society
> Info | Description |
> ---|---|
> Population | |
> Races | |"""

_NATIONS = """\
> [!infobox]
> # `=this.file.name`
> %% image: ![[name.jpg]] — add when available %%
> ###### Geography
> Info | Description |
> ---|---|
> Type | |
> Size | |
> Region | |
> ###### Politics
> Info | Description |
> ---|---|
> Govt | |
> Ruler | |
> ###### Organizations
> Info | Description |
> ---|---|
> Guilds & Groups | |
> ###### Society
> Info | Description |
> ---|---|
> Population | |
> Races | |
> ###### Commerce
> Info | Description |
> ---|---|
> Exports | |
> Imports | |"""

_ORGANISATIONS = """\
> [!infobox]
> # `=this.file.name`
> %% image: ![[name.png]] — add when available %%
> ###### Basic Information
> Info | Description |
> ---|---|
> Bases of Operation | |
> Race | |
> Members | |"""

_HISTORY = """\
> [!infobox]
> # `=this.file.name`
> %% image: ![[name.webp]] — add when available %%
> ###### Information
> Info | Description |
> ---|---|
> Date | |
> Location | |
> Result | |
> ### Belligerents
> | | |
> |---|---|
> | | |
> ### Leaders & Commanders
> | | |
> |---|---|
> | | |"""

_OTHERS = """\
> [!infobox]
> # `=this.file.name`
> %% image: ![[name.webp]] — add when available %%
> ###### General Information
> Info | Description |
> ---|---|
> Creature Type | |
> Intelligence | |
> Languages | |"""

INFOBOX_TEMPLATES = {
    "People": _PEOPLE,
    "Locations": _LOCATIONS,
    "Nations": _NATIONS,
    "Organisations": _ORGANISATIONS,
    "History": _HISTORY,
    "Others": _OTHERS,
}


def infobox_for(entity_type: str) -> Optional[str]:
    """Return the infobox skeleton for a type (case-insensitive), or None.

    Falls back to ``Others`` for an unknown but non-empty type so a new article
    still gets *an* infobox rather than plain prose.
    """
    if not entity_type:
        return None
    for key, tmpl in INFOBOX_TEMPLATES.items():
        if key.lower() == entity_type.lower():
            return tmpl
    return INFOBOX_TEMPLATES["Others"]
