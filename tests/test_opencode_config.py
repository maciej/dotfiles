from __future__ import annotations

import os

import pytest

from dotfiles_install import jsonc, opencode_config, shell_setup, state
from dotfiles_install.errors import InstallerError


@pytest.fixture
def paths(temp_home, monkeypatch):
    repo = temp_home / ".dotfiles"
    monkeypatch.setattr(state, "DOTFILES_DIR", repo)
    basis = repo / opencode_config.BASIS_PATH
    live = temp_home / opencode_config.BASIS_PATH
    basis.parent.mkdir(parents=True)
    live.parent.mkdir(parents=True)
    basis.write_text('{"permission": {"read": {"tmp": "allow", "old": "allow"}}}\n')
    return basis, live


def test_install_merges_settings_and_comments(paths):
    basis, live = paths
    basis.write_text(
        '// Basis introduction\n'
        '{"permission": {\n'
        '  // Old shared read comment\n'
        '  "read": { "tmp": "allow", "old": "allow" }\n'
        '}}\n'
    )
    live.write_text(
        '// Local introduction\n'
        '{"permission": {"edit": {"tmp": "ask"}},\n'
        ' "mcp": {"servers": {\n'
        '    // Local command with a slash in its value\n'
        '    "desktop": {"type": "local", "command": ["tool", "https://example.test/a"],},\n'
        ' }}}\n'
    )
    opencode_config.sync_opencode_config()
    initial = live.read_text()
    assert "Local introduction" in initial
    assert "Basis introduction" in initial
    assert "Old shared read comment" in initial
    basis.write_text(
        '// Updated basis introduction\n'
        '{"permission": {\n'
        '  // New shared read comment\n'
        '  "read": { "tmp": "allow" }\n'
        '}}\n'
    )
    opencode_config.sync_opencode_config()
    merged = live.read_text()
    assert "New shared read comment" in merged
    assert "Old shared read comment" not in merged
    assert "Updated basis introduction" in merged
    assert "Local introduction" in merged
    assert '"old"' not in merged
    assert '"tmp": "ask"' in merged
    assert "Local command with a slash" in merged
    assert "https://example.test/a" in merged
    timestamp = live.stat().st_mtime_ns
    opencode_config.sync_opencode_config()
    assert live.stat().st_mtime_ns == timestamp


def test_same_setting_conflict_leaves_live_file_and_basis_snapshot_intact(paths):
    basis, live = paths
    opencode_config.sync_opencode_config()
    snapshot = live.with_name(".dotfiles-basis.jsonc")
    previous = snapshot.read_bytes()
    basis.write_text(basis.read_text().replace('"tmp": "allow"', '"tmp": "deny"'))
    local = live.read_text().replace('"tmp": "allow"', '"tmp": "ask"')
    live.write_text(local)
    with pytest.raises(InstallerError, match=r"/permission/read/tmp"):
        opencode_config.sync_opencode_config()
    assert live.read_text() == local
    assert snapshot.read_bytes() == previous


def test_deleting_shared_object_keeps_local_children(paths):
    basis, live = paths
    live.write_text('{"permission": {"read": {"my-files": "ask"}}}')
    opencode_config.sync_opencode_config()
    basis.write_text("{}\n")
    opencode_config.sync_opencode_config()
    assert jsonc.parse(live.read_text(), "live") == jsonc.parse(
        '{"permission": {"read": {"my-files": "ask"}}}', "expected",
    )


def test_migrates_overrides_and_legacy_stow_link(paths, monkeypatch):
    basis, live = paths
    old_link = live.with_suffix(".json")
    old_link.symlink_to(os.path.relpath(basis.with_suffix(".json"), live.parent))
    override = live.with_name("opencode.local.json")
    override.write_text('{"model": "custom/model"}\n')
    monkeypatch.setattr(opencode_config, "is_executable", lambda path: True)
    opencode_config.sync_opencode_config()
    shell_setup.remove_legacy_stow_targets()
    assert '"model": "custom/model"' in live.read_text()
    assert '"solidcraft"' in live.read_text()
    assert not old_link.is_symlink()
    assert not override.exists()
    assert override.with_name("opencode.local.json.pre-dotfiles-sync").read_text() == (
        '{"model": "custom/model"}\n'
    )


def test_keeps_legacy_data_when_sync_fails(paths):
    _, live = paths
    legacy = live.with_suffix(".json")
    original = '{"permission": {"read": {"tmp": "ask"}}, "mcp": {}}'
    legacy.write_text(original)
    with pytest.raises(InstallerError, match=r"/permission/read/tmp"):
        opencode_config.sync_opencode_config()
    assert legacy.read_text() == original
    assert not live.exists()


def test_migrates_regular_legacy_files_in_load_order(paths, monkeypatch, temp_home):
    _, default_live = paths
    xdg_root = temp_home / "custom-config"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg_root))
    live = xdg_root / "opencode/opencode.jsonc"
    live.parent.mkdir(parents=True)
    legacy = live.with_suffix(".json")
    legacy.write_text('{"mcp": {"servers": {"native": {"type": "local"}}}, "model": "old"}')
    live.write_text('{"model": "new", "username": "local"}')
    override = default_live.with_name("opencode.local.json")
    override.write_text('{"model": "newest"}')
    opencode_config.sync_opencode_config()
    assert '"model": "newest"' in live.read_text()
    assert '"username": "local"' in live.read_text()
    assert '"native"' in live.read_text()
    assert not legacy.exists()
    assert not override.exists()


@pytest.mark.parametrize("source", ['{"x":true, "x":false}', '{"x":[1,,]}', '{"x":{} "y":[]}'])
def test_rejects_ambiguous_or_invalid_jsonc(source):
    with pytest.raises(InstallerError, match="Invalid JSONC"):
        jsonc.parse(source, "test")


def test_refuses_to_write_through_link_into_checkout(paths):
    basis, live = paths
    live.symlink_to(basis)
    original = basis.read_bytes()
    with pytest.raises(InstallerError, match="must be a regular file"):
        opencode_config.sync_opencode_config()
    assert basis.read_bytes() == original
