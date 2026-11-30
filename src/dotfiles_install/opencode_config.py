from __future__ import annotations

import fcntl
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import jsonc, state
from .core import home_dir, is_executable
from .errors import InstallerError
from .output import status

BASIS_PATH = Path(".config/opencode/opencode.jsonc")
LEGACY_PATH = BASIS_PATH.with_suffix(".json")
SOLIDCRAFT_CLI = Path("/Applications/SolidCraft.app/Contents/MacOS/solidcraft-cli")
FileStamp = tuple[int, int, int, int, int]


@dataclass(frozen=True)
class LegacyFile:
    path: Path
    backup: Path
    stamp: FileStamp
    already_linked: bool


def file_stamp(path: Path) -> FileStamp | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise InstallerError(f"OpenCode config must be a regular file: {path}")
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_mode


def read_config(path: Path) -> tuple[str | None, FileStamp | None]:
    stamp = file_stamp(path)
    if stamp is None:
        return None, None
    source = path.read_text(encoding="utf-8")
    if file_stamp(path) != stamp:
        raise InstallerError(f"OpenCode config changed during install: {path}")
    return source, stamp


def check_stamp(path: Path, original: FileStamp | None) -> None:
    if file_stamp(path) != original:
        raise InstallerError(f"OpenCode config changed during install: {path}")


def write_config(path: Path, source: str, original: FileStamp | None) -> None:
    temporary_path = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(source.encode("utf-8"))
        check_stamp(path, original)
        temporary_path.replace(path)
        temporary_path = None
    finally:
        if temporary_path is not None:
            temporary_path.unlink()


def migrate_legacy_files(
    directory: Path, live: jsonc.Document, first_install: bool,
) -> tuple[jsonc.Document, list[LegacyFile]]:
    default_directory = home_dir() / LEGACY_PATH.parent
    old_global = directory / "opencode.json"
    old_paths = (old_global, directory / "opencode.local.json")
    # The old Zsh hook always used ~/.config, even on machines with XDG_CONFIG_HOME.
    old_paths += (default_directory.resolve() / "opencode.local.json",)
    backups = []
    for path in dict.fromkeys(old_paths):
        if path.is_symlink() and path.name == "opencode.json":
            expected = state.DOTFILES_DIR.resolve() / LEGACY_PATH
            if path.resolve() == expected:
                if first_install and is_executable(SOLIDCRAFT_CLI):
                    definition = jsonc.parse(
                        '{"mcp":{"servers":{"solidcraft":{"type":"local","command":'
                        '["/Applications/SolidCraft.app/Contents/MacOS/solidcraft-cli","mcp"]}}}}',
                        "SolidCraft migration",
                    )
                    live = jsonc.overlay(definition, live)
                continue  # The legacy Stow cleanup removes this link after the sync.
        if path.resolve().is_relative_to(state.DOTFILES_DIR.resolve()):
            raise InstallerError(f"Legacy OpenCode config points into the checkout: {path}")
        source, stamp = read_config(path)
        if source is None or stamp is None:
            continue
        backup = path.with_name(f"{path.name}.pre-dotfiles-sync")
        backup_stamp = file_stamp(backup)
        if backup_stamp is not None and backup_stamp[:2] != stamp[:2]:
            raise InstallerError(f"Legacy OpenCode backup already exists: {backup}")
        previous = jsonc.parse(source, str(path))
        live = jsonc.overlay(previous, live) if path == old_global else jsonc.overlay(live, previous)
        backups.append(LegacyFile(path, backup, stamp, backup_stamp is not None))
    return live, backups


def sync_locked(directory: Path, basis_path: Path) -> bool:
    target = directory / "opencode.jsonc"
    snapshot = directory / ".dotfiles-basis.jsonc"
    basis_source = basis_path.read_text(encoding="utf-8")
    live_source, live_stamp = read_config(target)
    previous_source, previous_stamp = read_config(snapshot)
    basis = jsonc.parse(basis_source, str(basis_path))
    live = jsonc.parse(live_source, str(target)) if live_source is not None else jsonc.Document()
    previous = (
        jsonc.parse(previous_source, str(snapshot))
        if previous_source is not None and live_source is not None else None
    )
    migrated, backups = migrate_legacy_files(directory, live, previous_source is None)
    merged = jsonc.merge(previous, migrated, basis)
    changed = live_source is None or merged != live
    for backup in backups:
        check_stamp(backup.path, backup.stamp)
    if changed:
        rendered = jsonc.render(merged)
        jsonc.parse(rendered, str(target))
        write_config(target, rendered, live_stamp)
    else:
        check_stamp(target, live_stamp)
    for backup in backups:
        check_stamp(backup.path, backup.stamp)
        # A hard link reserves the backup name without overwriting an existing file.
        if not backup.already_linked:
            os.link(backup.path, backup.backup, follow_symlinks=False)
        backup.path.unlink()
    if basis_source != previous_source:
        write_config(snapshot, basis_source, previous_stamp)
    return changed or bool(backups)


def sync_opencode_config() -> None:
    basis = state.DOTFILES_DIR / BASIS_PATH
    config_home = Path(os.environ.get("XDG_CONFIG_HOME") or home_dir() / ".config")
    directory = (config_home / "opencode").resolve()
    try:
        if directory.is_relative_to(state.DOTFILES_DIR.resolve()):
            raise InstallerError(f"OpenCode config directory points into the checkout: {directory}")
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        lock_path = directory / ".dotfiles-sync.lock"
        with os.fdopen(os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            changed = sync_locked(directory, basis)
    except (OSError, UnicodeError, RecursionError) as exc:
        detail = exc.strerror if isinstance(exc, OSError) else type(exc).__name__
        raise InstallerError(f"Could not sync OpenCode config in {directory}: {detail}") from exc
    status("OK", "OpenCode", "Config synced" if changed else "Config already current")
