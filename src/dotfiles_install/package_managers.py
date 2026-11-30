from __future__ import annotations

import os
import re
import shutil
from collections.abc import Sequence
from pathlib import Path

from . import state
from .config import (
    APT_OPTIONAL_PACKAGES,
    APT_PACKAGES,
    BREW_CASKS,
    BREW_K8S_PACKAGES,
    BREW_PACKAGES,
    UV_TOOL_PACKAGES,
)
from .core import (
    command_exists,
    ensure_user_local_bin_on_path,
    is_executable,
    resolve_uv_bin,
    run,
    uname,
)
from .errors import InstallerError
from .output import status


def ensure_macos_command_line_tools() -> None:
    if uname("-s") != "Darwin":
        return

    if not command_exists("xcode-select"):
        raise InstallerError(
            "xcode-select is missing. Install Xcode Command Line Tools "
            "manually, then rerun this installer."
        )

    if run(["xcode-select", "-p"], check=False, capture=True).returncode == 0:
        state.detail("Xcode", "Command Line Tools already available")
        return

    status("RUN", "Xcode", "Opening the Command Line Tools installer")
    result = run(
        ["xcode-select", "--install"],
        check=False,
        capture=True,
    )
    output = f"{result.stdout or ''}\n{result.stderr or ''}"
    if result.returncode == 0 or re.search(
        "install requested|already installed|currently being installed",
        output,
        flags=re.IGNORECASE,
    ):
        raise InstallerError(
            "Complete the Xcode Command Line Tools installer, then rerun "
            "this installer."
        )

    raise InstallerError(
        "Could not trigger Xcode Command Line Tools installation "
        "automatically. Run xcode-select --install manually, complete the "
        "installer, then rerun this installer."
    )


def ensure_brew() -> None:
    if not command_exists("brew"):
        status("RUN", "Homebrew", "Installing Homebrew")
        run(
            [
                "/bin/bash",
                "-c",
                "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)",
            ]
        )

    brew_path = shutil.which("brew")
    if brew_path is None:
        brew_path = next(
            (
                path for path in ("/opt/homebrew/bin/brew", "/usr/local/bin/brew")
                if is_executable(Path(path))
            ),
            None,
        )
    if brew_path is None:
        raise InstallerError("Homebrew executable not found after installation")

    # shellenv emits shell code, including parameter expansions and conditionals.
    # Evaluate it with its requested shell instead of parsing export statements.
    output = run(
        [
            "/bin/bash",
            "-c",
            (
                'brew_env=$("$1" shellenv bash) || exit $?\n'
                'eval "$brew_env" || exit $?\n'
                '/usr/bin/env -0'
            ),
            "dotfiles-brew-env",
            brew_path,
        ],
        capture=True,
    ).stdout
    for entry in output.split("\0"):
        name, separator, value = entry.partition("=")
        if separator and (name.startswith("HOMEBREW_") or name in {
            "PATH", "MANPATH", "INFOPATH",
        }):
            os.environ[name] = value


def package_list_installed(output: str, package: str) -> bool:
    return any(
        line.startswith((f"{package} ", f"{package}@"))
        for line in output.splitlines()
    )


def install_brew_package_list(label: str, packages: Sequence[str]) -> int:
    if not packages:
        return 0

    stage = "Homebrew k8s" if label == "k8s" else "Homebrew"
    installed = run(
        ["brew", "list", "--versions", *packages],
        check=False,
        capture=True,
    ).stdout
    missing: list[str] = []

    for package in packages:
        if package_list_installed(installed, package) or run(
            ["brew", "list", "--versions", package],
            check=False,
            capture=True,
        ).returncode == 0:
            state.detail(stage, f"Already installed: {package}")
        else:
            missing.append(package)

    if missing:
        status("RUN", stage, f"Installing {', '.join(missing)}")
        run(["brew", "install", *missing])
    return len(missing)


def install_brew_packages() -> int:
    return install_brew_package_list("", BREW_PACKAGES)


def install_brew_k8s_packages() -> None:
    added = install_brew_package_list("k8s", BREW_K8S_PACKAGES)
    result = "ready" if added else "already installed"
    status("OK", "Homebrew k8s", f"{', '.join(BREW_K8S_PACKAGES)} {result}")


def install_brew_casks() -> int:
    installed = f"\n{run(['brew', 'list', '--cask'], check=False, capture=True).stdout}\n"
    missing: list[str] = []

    for cask in BREW_CASKS:
        if f"\n{cask}\n" in installed:
            state.detail("Homebrew casks", f"Already installed: {cask}")
        else:
            missing.append(cask)

    if missing:
        status("RUN", "Homebrew casks", f"Installing {', '.join(missing)}")
        run(["brew", "install", "--cask", *missing])
    return len(missing)


def apt_package_installed(package: str) -> bool:
    result = run(
        ["dpkg-query", "-W", "-f=${Status}", package],
        check=False,
        capture=True,
    )
    return result.stdout == "install ok installed"


def apt_package_available(package: str) -> bool:
    return run(["apt-cache", "show", package], check=False, capture=True).returncode == 0


def sudo_apt_get(*args: str) -> None:
    run(["sudo", "env", "DEBIAN_FRONTEND=noninteractive", "apt-get", *args])


def install_apt_packages(
    required_packages: Sequence[str] = APT_PACKAGES,
    optional_packages: Sequence[str] = APT_OPTIONAL_PACKAGES,
) -> None:
    missing: list[str] = []
    unavailable_required: list[str] = []

    status("RUN", "apt", "Refreshing package metadata")
    sudo_apt_get("update")

    for package in required_packages:
        if apt_package_installed(package):
            state.detail("apt", f"Already installed: {package}")
        elif apt_package_available(package):
            missing.append(package)
        else:
            unavailable_required.append(package)

    if unavailable_required:
        raise InstallerError(
            f"Cannot continue without required apt packages: {' '.join(unavailable_required)}"
        )

    unavailable_optional: list[str] = []
    for package in optional_packages:
        if apt_package_installed(package):
            state.detail("apt", f"Already installed: {package} (optional)")
        elif apt_package_available(package):
            missing.append(package)
        else:
            unavailable_optional.append(package)

    if unavailable_optional:
        status("SKIP", "apt", f"Optional packages unavailable: {', '.join(unavailable_optional)}")

    if missing:
        status("RUN", "apt", f"Installing {', '.join(missing)}")
        sudo_apt_get("install", "-y", *missing)
    count = len(required_packages) + len(optional_packages) - len(unavailable_optional)
    result = "ready" if missing else "already installed"
    packages = "package" if count == 1 else "packages"
    status("OK", "apt", f"{count} {packages} {result}")


def is_debian_apt_host() -> bool:
    if uname("-s") != "Linux" or not command_exists("apt-get"):
        return False
    os_release = Path("/etc/os-release")
    if not os_release.is_file():
        return False
    return re.search(
        r"^(ID|ID_LIKE)=.*(debian|ubuntu)",
        os_release.read_text(errors="replace"),
        flags=re.MULTILINE | re.IGNORECASE,
    ) is not None


def is_raspbian_host() -> bool:
    os_release = Path("/etc/os-release")
    return os_release.is_file() and re.search(
        r"^ID=raspbian$",
        os_release.read_text(errors="replace"),
        flags=re.MULTILINE,
    ) is not None


def install_uv_tools() -> None:
    ensure_user_local_bin_on_path()
    uv_bin = resolve_uv_bin()
    if uv_bin is None:
        status("SKIP", "uv tools", "uv unavailable")
        return

    tool_list = run([uv_bin, "tool", "list"], check=False, capture=True).stdout
    changed = False
    for tool in UV_TOOL_PACKAGES:
        if re.search(rf"^{re.escape(tool)} v", tool_list, flags=re.MULTILINE):
            if state.CURRENT_OPTIONS.upgrade:
                status("RUN", "uv tools", f"Upgrading {tool}")
                run([uv_bin, "tool", "upgrade", tool])
                changed = True
            else:
                state.detail("uv tools", f"Already installed: {tool}")
        else:
            status("RUN", "uv tools", f"Installing {tool}")
            run([uv_bin, "tool", "install", f"{tool}@latest"])
            changed = True

    result = "ready" if changed else "already installed"
    status("OK", "uv tools", f"{' and '.join(UV_TOOL_PACKAGES)} {result}")
