from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from tempfile import TemporaryDirectory

from . import state
from .codex_config import sync_codex_keybindings
from .config import LEGACY_STOW_PATHS, PRECREATED_STOW_DIRECTORIES
from .core import command_exists, home_dir, path_is_inside, run, uname
from .errors import InstallerError
from .opencode_config import sync_opencode_config
from .options import Options
from .output import status


def home_relative_paths(paths: Sequence[str]) -> list[Path]:
    return [home_dir() / path for path in paths]


def validate_legacy_stow_targets() -> None:
    for path in home_relative_paths(LEGACY_STOW_PATHS):
        try:
            path.relative_to(home_dir())
        except ValueError as exc:
            raise InstallerError(
                f"Legacy stow target must be an absolute path under HOME: {path}"
            ) from exc

        repo_path = state.DOTFILES_DIR / path.relative_to(home_dir())
        if repo_path.exists():
            raise InstallerError(
                f"Legacy stow target is still present in the repo: {path}\n"
                "Remove it from LEGACY_STOW_PATHS or delete the repo path "
                "before rerunning install.sh."
            )


def remove_legacy_stow_targets() -> None:
    for path in home_relative_paths(LEGACY_STOW_PATHS):
        if path.is_symlink():
            remove_legacy_symlink(path)
        elif path.is_dir():
            remove_legacy_stow_directory(path)
        elif path.exists():
            state.detail("Stow", f"Kept legacy file: {path}")
        else:
            state.detail("Stow", f"No legacy target at {path}")


def remove_legacy_symlink(path: Path) -> None:
    link_target = os.readlink(path)
    try:
        resolved_target = resolve_symlink_target_lexically(path, link_target)
    except OSError:
        status("WARN", "Stow", f"Could not resolve legacy symlink: {path}")
        return

    if resolved_target == state.DOTFILES_DIR or path_is_inside(
        resolved_target,
        state.DOTFILES_DIR,
    ):
        path.unlink()
        state.detail("Stow", f"Removed legacy target: {path}")
    else:
        state.detail("Stow", f"Kept legacy link pointing outside the checkout: {path}")


def remove_legacy_stow_directory(path: Path) -> None:
    for directory, dirnames, filenames in os.walk(path, followlinks=False):
        for name in [*dirnames, *filenames]:
            entry = Path(directory) / name
            if not entry.is_symlink():
                state.detail("Stow", f"Kept legacy entry: {entry}")
                continue
            remove_legacy_symlink(entry)
    prune_empty_legacy_directories(path)


def prune_empty_legacy_directories(path: Path) -> None:
    directories = [path]
    for directory, _dirnames, _filenames in os.walk(path, followlinks=False):
        directories.append(Path(directory))
    for entry in sorted(directories, key=lambda item: len(item.parts), reverse=True):
        if entry.is_dir() and not entry.is_symlink() and not any(entry.iterdir()):
            entry.rmdir()
            state.detail("Stow", f"Removed empty legacy directory: {entry}")


def resolve_symlink_target_lexically(link_path: Path, link_target: str) -> Path:
    target_path = Path(link_target)
    if not target_path.is_absolute():
        target_path = link_path.parent.resolve(strict=True) / target_path
    return Path(os.path.normpath(os.fspath(target_path)))


def warn_precreated_stow_directory_is_symlink(directory: Path) -> None:
    status(
        "WARN", "Stow",
        f"Kept directory symlink at {directory}\n"
        f"Target: {os.readlink(directory)}\n"
        "App writes through a symlink into the checkout can include secrets.\n"
        "Move untracked files out of the checkout copy, replace the symlink with a real\n"
        "directory, restore those files there, and rerun the installer.",
    )


def unfold_stow_directory(directory: Path, relative: str) -> bool:
    checkout = state.DOTFILES_DIR.resolve()
    source = checkout / relative
    if directory.parent.resolve().is_relative_to(checkout) or directory.resolve() != source:
        return False

    local_entries = run(
        ["git", "-C", checkout, "ls-files", "--others", "--directory", "--", relative],
        capture=True,
    ).stdout
    if local_entries:
        return False

    target = os.readlink(directory)
    with TemporaryDirectory(prefix=f".{directory.name}.unfold-", dir=directory.parent) as temp:
        replacement = Path(temp) / directory.name
        replacement.mkdir(mode=0o700)
        if relative == ".config/zed":
            settings = source / "settings.json"
            if settings.is_file():
                shutil.copyfile(settings, replacement / settings.name)

        directory.unlink()
        try:
            replacement.rename(directory)
        except OSError:
            if not directory.exists() and not directory.is_symlink():
                directory.symlink_to(target, target_is_directory=True)
            raise

    status("OK", "Stow", f"Replaced old directory symlink at {directory}")
    return True


def ensure_precreated_stow_directories() -> None:
    for relative in PRECREATED_STOW_DIRECTORIES:
        directory = home_dir() / relative
        if directory.is_symlink():
            if not unfold_stow_directory(directory, relative):
                warn_precreated_stow_directory_is_symlink(directory)
            continue
        directory.mkdir(parents=True, exist_ok=True)
        state.detail("Stow", f"Directory ready: {directory}")


def ensure_ssh_config_fragment_directory() -> None:
    ssh_dir = home_dir() / ".ssh"
    include_dir = ssh_dir / "config.d"
    if ssh_dir.exists() and not ssh_dir.is_dir():
        raise InstallerError(f"SSH path exists but is not a directory: {ssh_dir}")

    include_dir.mkdir(parents=True, exist_ok=True)
    ssh_dir.chmod(0o700)
    include_dir.chmod(0o700)
    state.detail("SSH", f"Fragment directory ready: {include_dir}")


def ssh_config_has_include(config_file: Path, include_pattern: str) -> bool:
    for line in config_file.read_text(errors="replace").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = stripped.split()
        if parts and parts[0].lower() == "include" and include_pattern in parts[1:]:
            return True
    return False


def ensure_ssh_config_include() -> None:
    ssh_dir = home_dir() / ".ssh"
    config_file = ssh_dir / "config"
    include_pattern = os.environ.get(
        "SSH_CONFIG_INCLUDE_PATTERN",
        "~/.ssh/config.d/*.conf",
    )
    include_line = f"Include {include_pattern}"

    ssh_dir.mkdir(parents=True, exist_ok=True)
    ssh_dir.chmod(0o700)

    if not config_file.exists():
        fd = os.open(config_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.write(f"{include_line}\n")
        state.detail("SSH", f"Created config with fragment include: {config_file}")
        return

    if not config_file.is_file():
        raise InstallerError(f"SSH config exists but is not a regular file: {config_file}")

    if ssh_config_has_include(config_file, include_pattern):
        state.detail("SSH", f"Fragment include already present: {include_pattern}")
        return

    lines = config_file.read_text().splitlines()
    insert_at = len(lines)
    for index, line in enumerate(lines):
        if re.match(r"^\s*(Host|Match)(\s|$)", line):
            insert_at = index
            break

    new_lines = [*lines[:insert_at], include_line, *lines[insert_at:]]
    config_file.write_text("\n".join(new_lines) + "\n")
    state.detail("SSH", f"Added fragment include: {include_pattern}")


def link_dotfiles() -> None:
    if not command_exists("stow"):
        raise InstallerError("GNU Stow not installed; skipping symlink setup")

    flags = [
        "--no-folding",
        f"--target={home_dir()}",
        f"--dir={state.DOTFILES_DIR}",
    ]
    if state.CURRENT_OPTIONS.verbose:
        flags.append("-v")
    restow = os.environ.get("DOTFILES_STOW_RESTOW", "false")
    adopt = os.environ.get("DOTFILES_STOW_ADOPT", "false")
    if restow == "true" or adopt == "true":
        flags.append("--restow")
    if adopt == "true":
        flags.append("--adopt")
    flags.append(".")

    state.detail("Stow", "Linking dotfiles")
    result = run(["stow", *flags], check=False)
    if result.returncode != 0:
        raise InstallerError(
            "Stow reported conflicts. Existing non-symlink files already "
            "exist.\nSet DOTFILES_STOW_ADOPT=true to adopt existing files "
            "into this repo, then relaunch install."
        )
    status("OK", "Stow", "Dotfiles linked")


def sync_scheduled_codex_prompt_skill() -> None:
    skill_path = Path(".codex/skills/scheduled-codex-prompts")
    source = state.DOTFILES_DIR / skill_path
    target = home_dir() / skill_path
    target_parent = target.parent.resolve()
    linux = uname("-s") == "Linux"

    if target_parent == source.parent:
        status("WARN", "Codex", f"Unfold the directory symlink before managing this skill: {target.parent}")
        return

    if (
        target.is_symlink()
        and resolve_symlink_target_lexically(target, os.readlink(target)) == source
    ):
        if not linux:
            target.unlink()
            state.detail("Codex", f"Removed Linux-only skill link: {target}")
        return

    entrypoint = target / "SKILL.md"
    if (
        not target.is_symlink()
        and entrypoint.is_symlink()
        and resolve_symlink_target_lexically(entrypoint, os.readlink(entrypoint))
        == source / "SKILL.md"
    ):
        remove_legacy_stow_directory(target)

    if linux:
        if target.exists() or target.is_symlink():
            status("WARN", "Codex", f"Existing skill path left in place: {target}")
            return
        target.symlink_to(os.path.relpath(source, target_parent), target_is_directory=True)
        state.detail("Codex", f"Linked Linux-only skill: {target}")


GITCONFIG_OS_FRAGMENTS = {
    "Darwin": Path("git/credential-darwin.gitconfig"),
    "Linux": Path("git/credential-linux.gitconfig"),
}


def sync_gitconfig_os() -> None:
    target = home_dir() / ".gitconfig-os"
    os_name = uname("-s")
    fragment = GITCONFIG_OS_FRAGMENTS.get(os_name)
    if fragment is None:
        status("SKIP", "Git", f"No OS-specific config for {os_name or 'this platform'}")
        return

    source = state.DOTFILES_DIR / fragment
    if os_name == "Linux" and not command_exists("gh"):
        status("WARN", "Git", "Install gh to enable HTTPS credentials")

    if target.is_symlink():
        current = resolve_symlink_target_lexically(target, os.readlink(target))
        if current == source:
            return
        if not path_is_inside(current, state.DOTFILES_DIR / "git"):
            status("WARN", "Git", f"Existing OS config link left in place: {target}")
            return
        target.unlink()
    elif target.exists():
        status("WARN", "Git", f"Existing OS config file left in place: {target}")
        return

    target.symlink_to(os.path.relpath(source, target.parent.resolve()))
    state.detail("Git", f"Linked OS config: {target} -> {fragment}")


def sync_zed_settings() -> None:
    script_path = state.DOTFILES_DIR / "scripts/zed-settings"
    if not script_path.is_file():
        raise InstallerError(f"Zed settings helper is missing: {script_path}")

    status("RUN", "Zed", "Generating live settings")
    result = run([script_path, "push"], check=False)
    if result.returncode == 0:
        status("OK", "Zed", "Settings synced")
        return
    if result.returncode == 2:
        status("SKIP", "Zed", "Live settings are newer")
        return
    raise InstallerError("Zed settings sync failed")


def rebuild_bat_cache() -> None:
    bat_cmd = shutil.which("bat") or shutil.which("batcat")
    if bat_cmd is None:
        state.detail("bat", "Cache rebuild skipped because bat is unavailable")
        return

    config_dir = Path(run([bat_cmd, "--config-dir"], capture=True).stdout.strip())
    repo_config = state.DOTFILES_DIR / ".config/bat/config"
    if (config_dir / "config").resolve() != repo_config:
        state.detail("bat", "Cache setup skipped because bat uses a separate configuration directory")
        return

    builtin_themes = run(
        [bat_cmd, "--no-config", "--no-custom-assets", "--paging=never", "--color=never", "--list-themes"],
        check=False,
        capture=True,
    )
    theme_name = "Catppuccin Macchiato"
    if builtin_themes.returncode or theme_name not in builtin_themes.stdout.splitlines():
        theme = config_dir / "themes" / f"{theme_name}.tmTheme"
        theme.parent.mkdir(parents=True, exist_ok=True)
        if not (theme.exists() or theme.is_symlink()):
            source = state.DOTFILES_DIR / "src/dotfiles_install/assets" / theme.name
            theme.symlink_to(source)

    has_custom_assets = any(
        directory.is_dir() and any(directory.iterdir())
        for directory in (config_dir / "themes", config_dir / "syntaxes")
    )
    action = "--build" if has_custom_assets else "--clear"
    message = "Rebuilding syntax and theme cache" if has_custom_assets else "Using built-in themes and syntaxes"
    state.detail("bat", message)
    result = run([bat_cmd, "cache", action], check=False, capture=not state.CURRENT_OPTIONS.verbose)
    if result.returncode and result.stdout:
        print(result.stdout, end="", flush=True)
    if result.stderr:
        print(result.stderr, end="", file=sys.stderr, flush=True)
    if result.returncode:
        raise subprocess.CalledProcessError(result.returncode, result.args)


def finish_stow_and_shell_setup(options: Options) -> None:
    validate_legacy_stow_targets()
    ensure_precreated_stow_directories()
    sync_opencode_config()
    remove_legacy_stow_targets()
    ensure_ssh_config_fragment_directory()
    link_dotfiles()
    sync_scheduled_codex_prompt_skill()
    sync_codex_keybindings()
    sync_gitconfig_os()
    ensure_ssh_config_include()
    rebuild_bat_cache()
    status("OK", "Shell setup", "Configuration checks complete")
    if options.sync_zed_settings:
        sync_zed_settings()
    else:
        state.detail("Zed", "Pass --sync-zed-settings to enable settings sync")
