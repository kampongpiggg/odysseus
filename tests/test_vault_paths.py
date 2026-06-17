"""Vault path validation + traversal guard (services/vault/paths.py)."""

import os

from services.vault import paths


def _make_vault(tmp_path):
    (tmp_path / ".obsidian").mkdir()
    return str(tmp_path)


def test_validate_accepts_obsidian_vault(tmp_path):
    ok, reason = paths.validate_vault_path(_make_vault(tmp_path))
    assert ok and reason == ""


def test_validate_rejects_missing(tmp_path):
    ok, _ = paths.validate_vault_path(str(tmp_path / "nope"))
    assert not ok


def test_validate_rejects_non_vault_dir(tmp_path):
    ok, reason = paths.validate_vault_path(str(tmp_path))
    assert not ok and ".obsidian" in reason


def test_validate_rejects_file(tmp_path):
    f = tmp_path / "a.md"
    f.write_text("x", encoding="utf-8")
    ok, _ = paths.validate_vault_path(str(f))
    assert not ok


def test_validate_rejects_empty():
    ok, _ = paths.validate_vault_path("")
    assert not ok


def test_is_within_vault_true(tmp_path):
    root = _make_vault(tmp_path)
    assert paths.is_within_vault(root, os.path.join(root, "_inbox", "Foo.md"))


def test_is_within_vault_traversal_false(tmp_path):
    root = str(tmp_path / "vault")
    os.makedirs(root)
    target = os.path.join(root, "_inbox", "..", "..", "evil.md")
    assert not paths.is_within_vault(root, target)
