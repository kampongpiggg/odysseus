"""Atelier character bible store: CRUD, normalization, and owner scoping."""

import pytest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from core.database import Base
from services.atelier.bible import BibleStore, bible_text


@pytest.fixture
def store():
    # Isolated in-memory DB (StaticPool keeps the single connection alive across
    # sessions) so the test never touches the app's database.
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return BibleStore(session_factory=factory)


def _karlach():
    return {
        "name": "Karlach",
        "race": "Tiefling",
        "char_class": "Barbarian",
        "descriptors": {
            "hair": "wild black hair",
            "build": "tall and muscular",
            "marks": "  ",  # blank → dropped
            "EYES": "burning orange eyes",  # key lowercased
        },
        "personality": ["fierce", "warm", "fierce"],  # de-duped
        "negative_prompt": "modern clothing",
    }


def test_create_normalizes_and_returns(store):
    char = store.create("alice", _karlach())
    assert char["id"]
    assert char["name"] == "Karlach"
    assert char["descriptors"] == {
        "hair": "wild black hair",
        "build": "tall and muscular",
        "eyes": "burning orange eyes",
    }
    assert char["personality"] == ["fierce", "warm"]
    assert char["negative_prompt"] == "modern clothing"


def test_create_requires_name(store):
    with pytest.raises(ValueError):
        store.create("alice", {"name": "   "})


def test_get_list_roundtrip(store):
    a = store.create("alice", _karlach())
    listed = store.list("alice")
    assert [c["id"] for c in listed] == [a["id"]]
    assert store.get("alice", a["id"])["name"] == "Karlach"


def test_owner_scoping(store):
    a = store.create("alice", _karlach())
    # Bob can't see, fetch, update, or delete Alice's character.
    assert store.list("bob") == []
    assert store.get("bob", a["id"]) is None
    assert store.update("bob", a["id"], {"race": "Human"}) is None
    assert store.append_evolution("bob", a["id"], note="x") is None
    assert store.delete("bob", a["id"]) is False
    # Alice's record is untouched.
    assert store.get("alice", a["id"])["race"] == "Tiefling"


def test_patch_update_only_touches_given_fields(store):
    a = store.create("alice", _karlach())
    updated = store.update("alice", a["id"], {"race": "Asmodeus Tiefling"})
    assert updated["race"] == "Asmodeus Tiefling"
    # Untouched fields persist.
    assert updated["char_class"] == "Barbarian"
    assert updated["personality"] == ["fierce", "warm"]


def test_append_evolution(store):
    a = store.create("alice", _karlach())
    store.append_evolution("alice", a["id"], note="gained facial scar", date="Session 41")
    after = store.append_evolution("alice", a["id"], note="infernal engine cooled", date="Session 52")
    assert [e["note"] for e in after["evolution_log"]] == [
        "gained facial scar",
        "infernal engine cooled",
    ]
    assert after["evolution_log"][0]["date"] == "Session 41"


def test_append_evolution_requires_note(store):
    a = store.create("alice", _karlach())
    with pytest.raises(ValueError):
        store.append_evolution("alice", a["id"], note="   ")


def test_delete(store):
    a = store.create("alice", _karlach())
    assert store.delete("alice", a["id"]) is True
    assert store.get("alice", a["id"]) is None
    assert store.delete("alice", a["id"]) is False  # already gone


def test_bible_text_is_stable_and_ordered(store):
    char = store.create("alice", _karlach())
    text = bible_text(char)
    # Name and lineage lead; conventional descriptor keys before extras.
    assert text.startswith("Karlach. Tiefling Barbarian.")
    assert "hair: wild black hair" in text
    assert "personality: fierce, warm" in text
