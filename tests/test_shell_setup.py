from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from dotfiles_install import shell_setup, state


def test_removes_broken_legacy_stow_symlink(temp_home: Path, monkeypatch) -> None:
    physical_home = temp_home.resolve()
    state.DOTFILES_DIR = physical_home / ".dotfiles"
    monkeypatch.setattr(
        shell_setup,
        "LEGACY_STOW_PATHS",
        [".agents/skills/gh-fix-ci"],
    )

    legacy_path = physical_home / ".agents/skills/gh-fix-ci"
    legacy_path.parent.mkdir(parents=True)
    legacy_path.symlink_to("../../.dotfiles/.agents/skills/gh-fix-ci")

    shell_setup.remove_legacy_stow_targets()

    assert not legacy_path.exists()
    assert not legacy_path.is_symlink()


def test_removes_broken_stow_symlink_tree(temp_home: Path, monkeypatch) -> None:
    physical_home = temp_home.resolve()
    state.DOTFILES_DIR = physical_home / ".dotfiles"
    monkeypatch.setattr(
        shell_setup,
        "LEGACY_STOW_PATHS",
        [".codex/skills/playwright"],
    )

    legacy_dir = physical_home / ".codex/skills/playwright"
    for relative in ("SKILL.md", "scripts/playwright_cli.sh"):
        link = legacy_dir / relative
        link.parent.mkdir(parents=True, exist_ok=True)
        target = state.DOTFILES_DIR / ".codex/skills/playwright" / relative
        link.symlink_to(os.path.relpath(target, link.parent))

    shell_setup.remove_legacy_stow_targets()

    assert not legacy_dir.exists()
    assert not legacy_dir.is_symlink()


def test_preserves_non_repo_entries_in_legacy_directory(temp_home: Path, monkeypatch) -> None:
    physical_home = temp_home.resolve()
    state.DOTFILES_DIR = physical_home / ".dotfiles"
    monkeypatch.setattr(
        shell_setup,
        "LEGACY_STOW_PATHS",
        [".agents/skills/gitlab"],
    )

    legacy_dir = physical_home / ".agents/skills/gitlab"
    legacy_dir.mkdir(parents=True)

    regular_file = legacy_dir / "notes.txt"
    regular_file.write_text("keep me")

    outside_target = physical_home / "outside-target.md"
    outside_target.write_text("outside")
    outside_link = legacy_dir / "outside.md"
    outside_link.symlink_to(os.path.relpath(outside_target, legacy_dir))

    repo_link = legacy_dir / "SKILL.md"
    repo_link.symlink_to(
        os.path.relpath(state.DOTFILES_DIR / ".agents/skills/gitlab/SKILL.md", legacy_dir)
    )

    shell_setup.remove_legacy_stow_targets()

    assert regular_file.exists()
    assert outside_link.is_symlink()
    assert not repo_link.exists()
    assert legacy_dir.is_dir()


@pytest.mark.parametrize(
    ("builtin", "custom_syntax", "expected_action"),
    [(True, False, "--clear"), (True, True, "--build"), (False, False, "--build")],
)
def test_bat_theme_migration(
    temp_home: Path, monkeypatch, builtin: bool, custom_syntax: bool, expected_action: str,
) -> None:
    checkout = temp_home / "repo"
    monkeypatch.setattr(state, "DOTFILES_DIR", checkout)
    bat_config = temp_home / ".config/bat"
    repo_config = checkout / ".config/bat/config"
    theme_name = "Catppuccin Macchiato"
    fallback = checkout / "src/dotfiles_install/assets" / f"{theme_name}.tmTheme"
    for path in (repo_config, fallback):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    theme = bat_config / "themes" / fallback.name
    theme.parent.mkdir(parents=True)
    theme.symlink_to(checkout / ".config/bat/themes" / theme.name)
    (bat_config / "config").symlink_to(repo_config)
    if custom_syntax:
        syntax = bat_config / "syntaxes" / "personal.sublime-syntax"
        syntax.parent.mkdir()
        syntax.touch()

    cache_actions = []

    def run_bat(args, **kwargs):
        if args[1] == "--config-dir":
            output = str(bat_config)
        elif "--list-themes" in args:
            assert "--no-custom-assets" in args
            output = theme_name if builtin else "TwoDark"
        else:
            assert args[1] == "cache"
            cache_actions.append(args[2])
            output = ""
        return subprocess.CompletedProcess(args, 0, output, "")

    monkeypatch.setattr(shell_setup.shutil, "which", lambda name: "/usr/bin/batcat" if name == "batcat" else None)
    monkeypatch.setattr(shell_setup, "run", run_bat)

    shell_setup.remove_legacy_stow_targets()
    shell_setup.rebuild_bat_cache()

    assert cache_actions == [expected_action]
    if builtin:
        assert not theme.is_symlink()
    else:
        assert theme.resolve() == fallback
    if custom_syntax:
        assert syntax.is_file()


def test_precreates_missing_stow_directory(temp_home: Path, monkeypatch) -> None:
    physical_home = temp_home.resolve()
    monkeypatch.setattr(shell_setup, "PRECREATED_STOW_DIRECTORIES", [".config/opencode"])

    shell_setup.ensure_precreated_stow_directories()

    directory = physical_home / ".config/opencode"
    assert directory.is_dir()
    assert not directory.is_symlink()


def test_precreate_keeps_existing_directory_contents(temp_home: Path, monkeypatch) -> None:
    physical_home = temp_home.resolve()
    monkeypatch.setattr(shell_setup, "PRECREATED_STOW_DIRECTORIES", [".config/opencode"])
    local_file = physical_home / ".config/opencode/service.json"
    local_file.parent.mkdir(parents=True)
    local_file.write_text("{}")

    shell_setup.ensure_precreated_stow_directories()

    assert local_file.read_text() == "{}"


@pytest.mark.parametrize("relative", [".codex", ".config/opencode", ".config/zed"])
def test_unfolds_repo_only_stow_directory(temp_home: Path, monkeypatch, relative: str) -> None:
    physical_home = temp_home.resolve()
    state.DOTFILES_DIR = physical_home / ".dotfiles"
    monkeypatch.setattr(shell_setup, "PRECREATED_STOW_DIRECTORIES", [relative])
    repo_dir = state.DOTFILES_DIR / relative
    repo_dir.mkdir(parents=True)
    name = "settings.json" if relative == ".config/zed" else "example.txt"
    example = repo_dir / name
    example.write_text("shared")
    subprocess.run(["git", "init", "-q", str(state.DOTFILES_DIR)], check=True)
    subprocess.run(["git", "-C", str(state.DOTFILES_DIR), "add", "--", relative], check=True)
    link = physical_home / relative
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(os.path.relpath(repo_dir, link.parent))

    shell_setup.ensure_precreated_stow_directories()
    shell_setup.ensure_precreated_stow_directories()

    assert link.is_dir()
    assert not link.is_symlink()
    assert example.read_text() == "shared"
    if relative == ".config/zed":
        live = link / name
        assert live.read_text() == "shared"
        assert not live.is_symlink()
    else:
        assert not (link / name).exists()


@pytest.mark.parametrize("external", [False, True])
def test_preserves_other_stow_directory_symlinks(
    temp_home: Path, monkeypatch, capsys, external: bool,
) -> None:
    physical_home = temp_home.resolve()
    monkeypatch.setattr(shell_setup, "PRECREATED_STOW_DIRECTORIES", [".config/opencode"])
    state.DOTFILES_DIR = physical_home / ".dotfiles"
    repo_dir = physical_home / "external" if external else state.DOTFILES_DIR / ".config/opencode"
    repo_dir.mkdir(parents=True)
    local_file = repo_dir / "local-settings.json"
    local_file.write_text("local")
    if not external:
        subprocess.run(["git", "init", "-q", str(state.DOTFILES_DIR)], check=True)
        (state.DOTFILES_DIR / ".git/info/exclude").write_text("local-settings.json\n")
    link = physical_home / ".config/opencode"
    link.parent.mkdir(parents=True)
    target = os.path.relpath(repo_dir, link.parent)
    link.symlink_to(target)

    shell_setup.ensure_precreated_stow_directories()

    assert link.is_symlink()
    assert os.readlink(link) == target
    assert local_file.read_text() == "local"
    err = capsys.readouterr().err
    assert "WARN  Stow" in err
    assert str(link) in err
    assert target in err


@pytest.mark.parametrize("os_name", ["Linux", "Darwin"])
@pytest.mark.parametrize("previous_link", [None, "directory", "file"])
def test_sync_scheduled_codex_skill(temp_home, monkeypatch, os_name, previous_link):
    monkeypatch.setattr(shell_setup, "uname", lambda _: os_name)
    skill_path = Path(".codex/skills/scheduled-codex-prompts")
    source = state.DOTFILES_DIR / skill_path
    target = temp_home / skill_path
    target.parent.mkdir(parents=True)
    if previous_link == "directory":
        target.symlink_to(os.path.relpath(source, target.parent))
    elif previous_link == "file":
        target.mkdir()
        (target / "SKILL.md").symlink_to(source / "SKILL.md")

    shell_setup.sync_scheduled_codex_prompt_skill()
    shell_setup.sync_scheduled_codex_prompt_skill()

    if os_name == "Linux":
        assert target.is_symlink()
        assert target.resolve() == source
    else:
        assert not target.exists()
        assert not target.is_symlink()


def test_sync_scheduled_codex_skill_keeps_user_files(temp_home, monkeypatch):
    monkeypatch.setattr(shell_setup, "uname", lambda _: "Darwin")
    skill_path = Path(".codex/skills/scheduled-codex-prompts")
    source = state.DOTFILES_DIR / skill_path
    target = temp_home / skill_path
    target.mkdir(parents=True)
    (target / "SKILL.md").symlink_to(source / "SKILL.md")
    notes = target / "notes.txt"
    notes.write_text("local")

    shell_setup.sync_scheduled_codex_prompt_skill()

    assert not (target / "SKILL.md").is_symlink()
    assert notes.read_text() == "local"


@pytest.mark.parametrize(
    ("os_name", "fragment"),
    [
        ("Darwin", "git/credential-darwin.gitconfig"),
        ("Linux", "git/credential-linux.gitconfig"),
    ],
)
def test_sync_gitconfig_os_links_fragment(temp_home, monkeypatch, os_name, fragment):
    monkeypatch.setattr(shell_setup, "uname", lambda _: os_name)
    target = temp_home / ".gitconfig-os"

    shell_setup.sync_gitconfig_os()
    first_link = os.readlink(target)
    shell_setup.sync_gitconfig_os()

    assert target.is_symlink()
    assert os.readlink(target) == first_link
    assert target.resolve() == (state.DOTFILES_DIR / fragment).resolve()


def test_sync_gitconfig_os_replaces_own_stale_link(temp_home, monkeypatch):
    target = temp_home / ".gitconfig-os"
    monkeypatch.setattr(shell_setup, "uname", lambda _: "Darwin")
    shell_setup.sync_gitconfig_os()

    monkeypatch.setattr(shell_setup, "uname", lambda _: "Linux")
    shell_setup.sync_gitconfig_os()

    assert target.resolve() == (state.DOTFILES_DIR / "git/credential-linux.gitconfig").resolve()


def test_sync_gitconfig_os_keeps_user_file(temp_home, monkeypatch, capsys):
    monkeypatch.setattr(shell_setup, "uname", lambda _: "Linux")
    target = temp_home / ".gitconfig-os"
    target.write_text("[user]\n")

    shell_setup.sync_gitconfig_os()

    assert not target.is_symlink()
    assert target.read_text() == "[user]\n"
    assert str(target) in capsys.readouterr().err


def test_sync_gitconfig_os_keeps_foreign_link(temp_home, monkeypatch):
    monkeypatch.setattr(shell_setup, "uname", lambda _: "Linux")
    target = temp_home / ".gitconfig-os"
    target.symlink_to("/nonexistent/gitconfig")

    shell_setup.sync_gitconfig_os()

    assert os.readlink(target) == "/nonexistent/gitconfig"


def test_sync_gitconfig_os_skips_unknown_os(temp_home, monkeypatch):
    monkeypatch.setattr(shell_setup, "uname", lambda _: "FreeBSD")

    shell_setup.sync_gitconfig_os()

    assert not (temp_home / ".gitconfig-os").exists()
    assert not (temp_home / ".gitconfig-os").is_symlink()


def test_sync_gitconfig_os_warns_without_gh(temp_home, monkeypatch, capsys):
    monkeypatch.setattr(shell_setup, "uname", lambda _: "Linux")
    monkeypatch.setattr(shell_setup, "command_exists", lambda _: False)

    shell_setup.sync_gitconfig_os()

    assert "Install gh to enable HTTPS credentials" in capsys.readouterr().err
    assert (temp_home / ".gitconfig-os").is_symlink()
