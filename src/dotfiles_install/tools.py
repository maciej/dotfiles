from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory

import tomllib

from . import state
from .config import (
    BAT_TEMP_MIN_FREE_BYTES,
    GIT_DELTA_TEMP_MIN_FREE_BYTES,
    HELIX_TEMP_MIN_FREE_BYTES,
    KUBECTL_TEMP_MIN_FREE_BYTES,
    KUBIE_TEMP_MIN_FREE_BYTES,
    LAZYGIT_LINUX_SHA256,
    LAZYGIT_TEMP_MIN_FREE_BYTES,
    LAZYGIT_VERSION,
    WORKTRUNK_LINUX_SHA256,
    WORKTRUNK_TEMP_MIN_FREE_BYTES,
    WORKTRUNK_VERSION,
)
from .core import (
    command_exists,
    ensure_user_local_bin_on_path,
    home_dir,
    is_executable,
    run,
    uname,
)
from .downloads import (
    curl_download,
    curl_head_value,
    curl_text,
    download_size_for_url,
    install_plain_binary_local,
    install_release_binary_local,
    managed_temp_dir,
    require_command,
    resolve_github_release_asset,
)
from .errors import InstallerError
from .output import status
from .package_managers import (
    apt_package_available,
    apt_package_installed,
    is_raspbian_host,
    sudo_apt_get,
)


def cargo_manages_worktrunk() -> bool:
    roots = {home_dir() / ".cargo"}
    for name in ("CARGO_HOME", "CARGO_INSTALL_ROOT"):
        if value := os.environ.get(name):
            roots.add(Path(value).expanduser())
    if executable := shutil.which("wt"):
        executable_path = Path(executable).resolve()
        if executable_path.parent.name == "bin":
            roots.add(executable_path.parent.parent)

    for root in roots:
        if not is_executable(root / "bin/wt"):
            continue
        try:
            with (root / ".crates.toml").open("rb") as metadata:
                packages = tomllib.load(metadata).get("v1", {})
        except (OSError, tomllib.TOMLDecodeError):
            continue
        if isinstance(packages, dict) and any(
            package.startswith("worktrunk ") and isinstance(binaries, list) and "wt" in binaries
            for package, binaries in packages.items()
        ):
            return True
    return False


def install_worktrunk_linux_local() -> None:
    if cargo_manages_worktrunk():
        status("OK", "Worktrunk", "Managed by Cargo")
        return

    binary_path = home_dir() / ".local/bin/wt"
    if is_executable(binary_path) and not state.CURRENT_OPTIONS.upgrade:
        status("OK", "Worktrunk", "Already installed")
        return

    arch = uname("-m")
    arch = {"arm64": "aarch64", "amd64": "x86_64"}.get(arch, arch)
    checksum = WORKTRUNK_LINUX_SHA256.get(arch)
    if checksum is None:
        status("SKIP", "Worktrunk", f"No pinned Linux binary for {arch or 'unknown architecture'}")
        return

    release = f"worktrunk-{arch}-unknown-linux-musl"
    asset = f"{release}.tar.xz"
    url = f"https://github.com/max-sixty/worktrunk/releases/download/v{WORKTRUNK_VERSION}/{asset}"
    status("RUN", "Worktrunk", f"Installing pinned version {WORKTRUNK_VERSION}")
    with managed_temp_dir(WORKTRUNK_TEMP_MIN_FREE_BYTES, "Worktrunk archive download", "wt") as temp_dir:
        archive_path = temp_dir / asset
        curl_download(url, archive_path)
        install_verified_archive_binary(archive_path, f"{release}/wt", binary_path, checksum)

    status("OK", "Worktrunk", f"Installed {WORKTRUNK_VERSION}")
    state.detail("Worktrunk", f"Binary: {binary_path}")


def install_verified_archive_binary(
    archive_path: Path, member_name: str, binary_path: Path, checksum: str,
) -> None:
    with archive_path.open("rb") as archive_file:
        digest = hashlib.file_digest(archive_file, "sha256").hexdigest()
    if digest != checksum:
        raise InstallerError(f"{binary_path.name} checksum verification failed for {archive_path.name}")

    binary_path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=f".{binary_path.name}.", dir=binary_path.parent) as staging:
        staged_binary = Path(staging) / binary_path.name
        try:
            with tarfile.open(archive_path, "r:*") as archive:
                member = archive.getmember(member_name)
                if not member.isfile() or not member.mode & 0o111:
                    raise InstallerError(f"Archive contains no executable {member_name}: {archive_path.name}")
                with archive.extractfile(member) as source, staged_binary.open("wb") as destination:
                    shutil.copyfileobj(source, destination)
        except (KeyError, tarfile.TarError) as exc:
            raise InstallerError(f"Could not extract {member_name} from {archive_path.name}") from exc
        staged_binary.chmod(0o755)
        staged_binary.replace(binary_path)


def install_lazygit_linux() -> None:
    if command_exists("lazygit") or apt_package_installed("lazygit"):
        state.detail("LazyGit", "Already installed")
        return
    if apt_package_available("lazygit"):
        status("RUN", "LazyGit", "Installing via apt")
        sudo_apt_get("install", "-y", "lazygit")
        return

    install_lazygit_linux_local()


def install_lazygit_linux_local() -> None:
    binary_path = home_dir() / ".local/bin/lazygit"
    if is_executable(binary_path) and not state.CURRENT_OPTIONS.upgrade:
        status("OK", "LazyGit", "Already installed")
        return

    machine = uname("-m")
    arch = {
        "aarch64": "arm64",
        "amd64": "x86_64",
        "armv6l": "armv6",
        "armv7l": "armv6",
        "armhf": "armv6",
    }.get(machine, machine)
    checksum = LAZYGIT_LINUX_SHA256.get(arch)
    if checksum is None:
        status("SKIP", "LazyGit", f"No pinned Linux binary for {machine or 'unknown architecture'}")
        return

    asset = f"lazygit_{LAZYGIT_VERSION}_linux_{arch}.tar.gz"
    url = f"https://github.com/jesseduffield/lazygit/releases/download/v{LAZYGIT_VERSION}/{asset}"
    status("RUN", "LazyGit", f"Installing pinned version {LAZYGIT_VERSION}")
    try:
        with managed_temp_dir(LAZYGIT_TEMP_MIN_FREE_BYTES, "LazyGit archive download", "lazygit") as temp_dir:
            archive_path = temp_dir / asset
            curl_download(url, archive_path)
            install_verified_archive_binary(archive_path, "lazygit", binary_path, checksum)
    except (InstallerError, OSError, subprocess.CalledProcessError) as exc:
        status("WARN", "LazyGit", f"Could not install optional release: {exc}")
        return
    status("OK", "LazyGit", f"Installed {LAZYGIT_VERSION}")


def install_kubectl_linux_local() -> None:
    binary_path = home_dir() / ".local/bin/kubectl"
    installed = is_executable(binary_path)
    if installed and not state.CURRENT_OPTIONS.upgrade:
        status("OK", "kubectl", "Already installed")
        return

    arch = uname("-m")
    if arch in {"x86_64", "amd64"}:
        kubectl_arch = "amd64"
    elif arch in {"aarch64", "arm64"}:
        kubectl_arch = "arm64"
    else:
        status("SKIP", "kubectl", f"No official Linux binary for {arch or 'unknown architecture'}")
        return

    version = curl_text("https://dl.k8s.io/release/stable.txt").strip()
    if not version:
        raise InstallerError("Could not determine latest stable kubectl release")

    download_url = f"https://dl.k8s.io/release/{version}/bin/linux/{kubectl_arch}/kubectl"
    install_plain_binary_local(
        "kubectl",
        "kubectl",
        download_url,
        KUBECTL_TEMP_MIN_FREE_BYTES,
        f"{download_url}.sha256",
        installed=installed,
    )


def install_kubie_linux_local() -> None:
    binary_path = home_dir() / ".local/bin/kubie"
    installed = is_executable(binary_path)
    if installed and not state.CURRENT_OPTIONS.upgrade:
        status("OK", "kubie", "Already installed")
        return

    arch = uname("-m")
    if arch in {"x86_64", "amd64"}:
        asset_pattern = "kubie-linux-amd64"
    elif arch in {"aarch64", "arm64"}:
        asset_pattern = "kubie-linux-arm64"
    elif arch in {"armv6l", "armv7l", "armhf"}:
        asset_pattern = "kubie-linux-arm32"
    else:
        status("SKIP", "kubie", f"No official Linux binary for {arch or 'unknown architecture'}")
        return

    asset_url, _, asset_size_bytes = resolve_github_release_asset(
        "kubie-org/kubie",
        asset_pattern,
    )
    if not asset_url:
        raise InstallerError(
            f"Could not find an official kubie release asset matching {asset_pattern}"
        )

    install_plain_binary_local(
        "kubie",
        "kubie",
        asset_url,
        KUBIE_TEMP_MIN_FREE_BYTES,
        download_size_bytes=asset_size_bytes,
        installed=installed,
    )


def install_bat_local() -> None:
    os_name = uname("-s")
    arch = uname("-m")
    patterns = {
        ("Darwin", "arm64"): "aarch64-apple-darwin.tar.gz",
        ("Darwin", "aarch64"): "aarch64-apple-darwin.tar.gz",
        ("Darwin", "x86_64"): "x86_64-apple-darwin.tar.gz",
        ("Darwin", "amd64"): "x86_64-apple-darwin.tar.gz",
        ("Linux", "aarch64"): "aarch64-unknown-linux-gnu.tar.gz",
        ("Linux", "arm64"): "aarch64-unknown-linux-gnu.tar.gz",
        ("Linux", "x86_64"): "x86_64-unknown-linux-gnu.tar.gz",
        ("Linux", "amd64"): "x86_64-unknown-linux-gnu.tar.gz",
        ("Linux", "armv6l"): "arm-unknown-linux-gnueabihf.tar.gz",
        ("Linux", "armv7l"): "arm-unknown-linux-gnueabihf.tar.gz",
        ("Linux", "armhf"): "arm-unknown-linux-gnueabihf.tar.gz",
        ("Linux", "i386"): "i686-unknown-linux-gnu.tar.gz",
        ("Linux", "i686"): "i686-unknown-linux-gnu.tar.gz",
    }
    asset_pattern = patterns.get((os_name, arch))
    if asset_pattern is None:
        status("SKIP", "bat", f"No official release for {os_name or 'unknown'}/{arch or 'unknown'}")
        return

    install_release_binary_local(
        "bat",
        "sharkdp/bat",
        asset_pattern,
        "bat",
        BAT_TEMP_MIN_FREE_BYTES,
        state.CURRENT_OPTIONS.upgrade,
    )


def install_git_delta_local() -> None:
    os_name = uname("-s")
    arch = uname("-m")
    patterns = {
        ("Darwin", "arm64"): "aarch64-apple-darwin.tar.gz",
        ("Darwin", "aarch64"): "aarch64-apple-darwin.tar.gz",
        ("Linux", "aarch64"): "aarch64-unknown-linux-gnu.tar.gz",
        ("Linux", "arm64"): "aarch64-unknown-linux-gnu.tar.gz",
        ("Linux", "x86_64"): "x86_64-unknown-linux-gnu.tar.gz",
        ("Linux", "amd64"): "x86_64-unknown-linux-gnu.tar.gz",
        ("Linux", "armv6l"): "arm-unknown-linux-gnueabihf.tar.gz",
        ("Linux", "armv7l"): "arm-unknown-linux-gnueabihf.tar.gz",
        ("Linux", "armhf"): "arm-unknown-linux-gnueabihf.tar.gz",
        ("Linux", "i386"): "i686-unknown-linux-gnu.tar.gz",
        ("Linux", "i686"): "i686-unknown-linux-gnu.tar.gz",
    }
    asset_pattern = patterns.get((os_name, arch))
    if asset_pattern is None:
        status("SKIP", "git-delta", f"No official release for {os_name or 'unknown'}/{arch or 'unknown'}")
        return

    install_release_binary_local(
        "git-delta",
        "dandavison/delta",
        asset_pattern,
        "delta",
        GIT_DELTA_TEMP_MIN_FREE_BYTES,
        state.CURRENT_OPTIONS.upgrade,
    )


def install_git_delta_linux() -> None:
    apt_status = run(
        ["dpkg-query", "-W", "-f=${Status}", "git-delta"],
        check=False,
        capture=True,
    ).stdout
    if apt_status == "install ok installed" or command_exists("delta"):
        status("OK", "git-delta", "Already installed")
        return

    if apt_package_available("git-delta"):
        status("RUN", "git-delta", "Installing from apt")
        sudo_apt_get("install", "-y", "git-delta")
        status("OK", "git-delta", "Installed")
        return

    arch = run(["dpkg", "--print-architecture"], check=False, capture=True).stdout.strip()
    deb_arch_by_arch = {
        "amd64": "amd64",
        "arm64": "arm64",
        "armhf": "armhf",
        "i386": "i386",
    }
    deb_arch = deb_arch_by_arch.get(arch)
    if deb_arch is None:
        status("SKIP", "git-delta", f"No upstream .deb for {arch or 'unknown architecture'}")
        return

    require_command("curl", "git-delta installer requires curl")
    status("RUN", "git-delta", "Installing from the upstream .deb release")
    latest_url = curl_head_value(
        "https://github.com/dandavison/delta/releases/latest",
        "%{url_effective}",
    )
    tag = latest_url.rstrip("/").split("/")[-1]
    if not tag or tag == "latest":
        raise InstallerError("Could not determine latest git-delta release tag")

    version = tag.removeprefix("v")
    download_url = (
        "https://github.com/dandavison/delta/releases/download/"
        f"{tag}/git-delta_{version}_{deb_arch}.deb"
    )
    download_size_bytes = download_size_for_url(download_url)
    required_bytes = max(download_size_bytes or 0, GIT_DELTA_TEMP_MIN_FREE_BYTES)
    with managed_temp_dir(required_bytes, "git-delta download", "git-delta") as temp_dir:
        deb_path = temp_dir / "git-delta.deb"
        curl_download(download_url, deb_path)
        deb_path.chmod(0o644)
        sudo_apt_get("install", "-y", str(deb_path))

    status("OK", "git-delta", "Installed")


def install_codex_cli_local() -> None:
    ensure_user_local_bin_on_path()
    codex_bin = home_dir() / ".local/bin/codex"
    installed = is_executable(codex_bin)

    if installed and not state.CURRENT_OPTIONS.upgrade:
        status("OK", "Codex CLI", "Already installed")
        return

    action = "Upgrading" if installed else "Installing"
    status("RUN", "Codex CLI", f"{action} via the standalone installer")
    if command_exists("curl"):
        installer = run(
            ["curl", "-fsSL", "https://chatgpt.com/codex/install.sh"],
            capture=True,
        ).stdout
    elif command_exists("wget"):
        installer = run(
            ["wget", "-qO-", "https://chatgpt.com/codex/install.sh"],
            capture=True,
        ).stdout
    else:
        raise InstallerError("Codex CLI installer requires curl or wget")

    run(
        ["sh"],
        input_text=installer,
        env={
            "CODEX_INSTALL_DIR": str(home_dir() / ".local/bin"),
            "CODEX_HOME": str(home_dir() / ".codex"),
            "CODEX_NON_INTERACTIVE": "1",
        },
    )
    ensure_user_local_bin_on_path()
    status("OK", "Codex CLI", "Upgraded" if installed else "Installed")


def install_helix_linux_via_snap() -> None:
    helix_bin = home_dir() / ".local/bin/hx"
    installed = False
    if command_exists("snap"):
        installed = run(["snap", "list", "helix"], check=False, capture=True).returncode == 0

    if not command_exists("snap"):
        status("RUN", "Helix", "Installing snapd from apt")
        sudo_apt_get("install", "-y", "snapd")

    if command_exists("systemctl"):
        run(["sudo", "systemctl", "enable", "--now", "snapd.socket"])

    if not Path("/snap").exists() and Path("/var/lib/snapd/snap").is_dir():
        run(["sudo", "ln", "-s", "/var/lib/snapd/snap", "/snap"])

    if run(["snap", "list", "snapd"], check=False, capture=True).returncode != 0:
        status("RUN", "Helix", "Installing the snapd snap")
        run(["sudo", "snap", "install", "snapd"])

    if installed:
        if state.CURRENT_OPTIONS.upgrade:
            status("RUN", "Helix", "Refreshing from Snapcraft")
            run(["sudo", "snap", "refresh", "helix"])
    else:
        status("RUN", "Helix", "Installing from Snapcraft")
        run(["sudo", "snap", "install", "helix", "--classic"])

    helix_bin.parent.mkdir(parents=True, exist_ok=True)
    run(["ln", "-sfn", "/snap/bin/hx", helix_bin])
    status("OK", "Helix", "Snap launcher linked")
    state.detail("Helix", f"Launcher: {helix_bin}")


def resolve_helix_release_asset(asset_pattern: str) -> tuple[str, str, int | None]:
    asset_url, asset_name, asset_size = resolve_github_release_asset(
        "helix-editor/helix",
        asset_pattern,
    )
    if asset_url:
        return asset_url, asset_name, asset_size

    latest_url = run(
        [
            "curl",
            "-fsSLI",
            "-o",
            "/dev/null",
            "-w",
            "%{url_effective}",
            "https://github.com/helix-editor/helix/releases/latest",
        ],
        check=False,
        capture=True,
    ).stdout.strip()
    tag = latest_url.rstrip("/").split("/")[-1]
    if tag and tag != "latest":
        asset_name = f"helix-{tag}-{asset_pattern}"
        asset_url = (
            "https://github.com/helix-editor/helix/releases/download/"
            f"{tag}/{asset_name}"
        )
        return asset_url, asset_name, None

    return "", "", None


def install_helix_from_release_asset(asset_pattern: str, local_only: bool = False) -> None:
    helix_bin = home_dir() / ".local/bin/hx"
    installed = is_executable(helix_bin)
    if not local_only and command_exists("hx"):
        installed = True

    if installed and not state.CURRENT_OPTIONS.upgrade:
        status("OK", "Helix", "Already installed")
        return

    require_command("curl", "Helix installer requires curl")
    require_command("tar", "Helix installer requires tar")
    action = "Upgrading" if installed else "Installing"
    status("RUN", "Helix", f"{action} from the official release")

    asset_url, asset_name, asset_size_bytes = resolve_helix_release_asset(asset_pattern)
    if not asset_url:
        raise InstallerError(
            f"Could not find an official Helix release asset matching {asset_pattern}"
        )

    required_bytes = max(asset_size_bytes or 0, HELIX_TEMP_MIN_FREE_BYTES)
    purpose = f"Helix archive download and extraction ({asset_name})"
    with managed_temp_dir(required_bytes, purpose, "helix") as temp_dir:
        tarball = temp_dir / "helix.tar.xz"
        curl_download(asset_url, tarball)
        run(["tar", "-xJf", tarball, "-C", temp_dir])

        extracted_dir = next(
            (
                candidate
                for candidate in temp_dir.iterdir()
                if candidate.is_dir() and candidate.name.startswith("helix-")
            ),
            None,
        )
        if (
            extracted_dir is None
            or not is_executable(extracted_dir / "hx")
            or not (extracted_dir / "runtime").is_dir()
        ):
            raise InstallerError(
                "Helix release archive did not contain the expected files"
            )

        helix_bin.parent.mkdir(parents=True, exist_ok=True)
        (home_dir() / ".config/helix").mkdir(parents=True, exist_ok=True)
        shutil.copy2(extracted_dir / "hx", helix_bin)
        helix_bin.chmod(0o755)

        runtime_path = home_dir() / ".config/helix/runtime"
        shutil.rmtree(runtime_path, ignore_errors=True)
        shutil.copytree(extracted_dir / "runtime", runtime_path)

    status("OK", "Helix", "Upgraded" if installed else "Installed")


def install_helix_linux() -> None:
    arch = uname("-m")
    if arch in {"aarch64", "arm64"}:
        asset_pattern = "aarch64-linux.tar.xz"
    elif arch in {"x86_64", "amd64"}:
        asset_pattern = "x86_64-linux.tar.xz"
    elif arch in {"armv6l", "armv7l", "armhf"}:
        if is_raspbian_host():
            install_helix_linux_via_snap()
        else:
            status("SKIP", "Helix", f"No official Linux release for {arch}")
        return
    else:
        status("SKIP", "Helix", f"Unsupported Linux architecture ({arch or 'unknown'})")
        return

    install_helix_from_release_asset(asset_pattern)


def install_helix_local() -> None:
    os_name = uname("-s")
    arch = uname("-m")
    patterns = {
        ("Darwin", "arm64"): "aarch64-macos.tar.xz",
        ("Darwin", "aarch64"): "aarch64-macos.tar.xz",
        ("Darwin", "x86_64"): "x86_64-macos.tar.xz",
        ("Darwin", "amd64"): "x86_64-macos.tar.xz",
        ("Linux", "aarch64"): "aarch64-linux.tar.xz",
        ("Linux", "arm64"): "aarch64-linux.tar.xz",
        ("Linux", "x86_64"): "x86_64-linux.tar.xz",
        ("Linux", "amd64"): "x86_64-linux.tar.xz",
    }
    asset_pattern = patterns.get((os_name, arch))
    if asset_pattern is None:
        status("SKIP", "Helix", f"No official release for {os_name or 'unknown'}/{arch or 'unknown'}")
        return

    install_helix_from_release_asset(asset_pattern, local_only=True)
