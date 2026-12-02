from __future__ import annotations

import shlex
import subprocess
import sys
from collections.abc import Sequence

from . import state
from .config import BREW_CASKS, BREW_PACKAGES
from .core import ensure_user_local_bin_on_path, uname
from .errors import InstallerError, InstallerUsageError
from .options import (
    Options,
    apply_local_install_default,
    parse_args,
    print_help,
    update_local_install_default_marker,
    validate_install_mode_options,
)
from .output import finish, heading, status
from .package_managers import (
    ensure_brew,
    ensure_macos_command_line_tools,
    install_apt_packages,
    install_brew_casks,
    install_brew_k8s_packages,
    install_brew_packages,
    install_uv_tools,
    is_debian_apt_host,
)
from .shell_setup import finish_stow_and_shell_setup
from .terminfo import install_ghostty_terminfo, remove_legacy_ghostty_config_macos
from .tools import (
    install_bat_local,
    install_codex_cli_local,
    install_git_delta_linux,
    install_git_delta_local,
    install_helix_linux,
    install_helix_local,
    install_kubectl_linux_local,
    install_kubie_linux_local,
    install_lazygit_linux,
    install_lazygit_linux_local,
    install_worktrunk_linux_local,
)


def local_install(options: Options) -> None:
    ensure_user_local_bin_on_path()
    install_bat_local()
    install_git_delta_local()
    install_helix_local()
    install_codex_cli_local()
    if uname("-s") == "Linux":
        install_lazygit_linux_local()
        install_worktrunk_linux_local()
    finish_stow_and_shell_setup(options)


def install_k8s_tools() -> None:
    os_name = uname("-s")
    if os_name == "Darwin":
        install_brew_k8s_packages()
    elif os_name == "Linux":
        install_kubectl_linux_local()
        install_kubie_linux_local()
    else:
        status("SKIP", "k8s tools", f"Unsupported platform ({os_name or 'unknown'})")


def install_optional_tool_groups(options: Options) -> None:
    for group in options.with_groups:
        if group == "k8s":
            install_k8s_tools()
        else:
            raise InstallerError(f"Unknown optional tool group reached installer: {group}")


def main_install(options: Options) -> None:
    if options.local_install:
        local_install(options)
        return

    ensure_user_local_bin_on_path()
    os_name = uname("-s")

    if os_name == "Darwin":
        ensure_macos_command_line_tools()
        ensure_brew()
        formulae_added = install_brew_packages()
        install_optional_tool_groups(options)
        casks_added = install_brew_casks()
        result = "ready" if formulae_added or casks_added else "already installed"
        status("OK", "Homebrew", f"{len(BREW_PACKAGES)} formulae and {len(BREW_CASKS)} casks {result}")
        remove_legacy_ghostty_config_macos()
    elif is_debian_apt_host():
        install_apt_packages()
        install_lazygit_linux()
        install_git_delta_linux()
        install_helix_linux()
        install_optional_tool_groups(options)
    else:
        status("SKIP", "System packages", f"No supported package manager on {os_name or 'this platform'}")
        install_optional_tool_groups(options)

    if os_name == "Linux":
        install_worktrunk_linux_local()
    install_uv_tools()
    install_ghostty_terminfo()
    finish_stow_and_shell_setup(options)


def run_cli(argv: Sequence[str]) -> int:
    try:
        options = parse_args(argv)
        state.CURRENT_OPTIONS = options
        validate_install_mode_options(options)
        apply_local_install_default(options)
        mode = "local" if options.local_install else "system"
        if options.show_mode:
            print(mode)
            return 0
        os_name = uname("-s")
        heading(mode, "macOS" if os_name == "Darwin" else os_name or "Unknown OS", options.with_groups)
        update_local_install_default_marker(options)
        main_install(options)
        finish(mode)
        return 0
    except SystemExit as exc:
        return int(exc.code or 0)
    except InstallerUsageError as exc:
        status("FAIL", "Arguments", str(exc))
        print_help()
        return 1
    except InstallerError as exc:
        status("FAIL", "Install", str(exc))
        return 1
    except subprocess.CalledProcessError as exc:
        command = " ".join(shlex.quote(str(part)) for part in exc.cmd)
        status("FAIL", "Install", f"Command exited with status {exc.returncode}: {command}")
        if exc.stderr:
            print(exc.stderr.rstrip(), file=sys.stderr, flush=True)
        return exc.returncode or 1
