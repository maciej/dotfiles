from __future__ import annotations

import os
import pty
import select
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from helpers import ROOT_DIR, assert_file_equals, make_executable


@pytest.mark.parametrize("verbose", [False, True])
def test_install_sh_delegates_to_uv_script(temp_home: Path, verbose: bool) -> None:
    uv_log = temp_home / "uv.log"
    local_bin = temp_home / ".local/bin"
    local_bin.mkdir(parents=True)
    make_executable(
        local_bin / "uv",
        f"""\
        #!/usr/bin/env bash
        printf '%s\\n' "$*" >"{uv_log}"
        """,
    )

    args = ["--local", "--verbose"] if verbose else ["--local"]
    result = subprocess.run(
        ["bash", str(ROOT_DIR / "install.sh"), *args],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert ("Already installed" in result.stdout) == verbose
    assert ("Checkout" in result.stdout) == verbose
    assert "\x1b" not in result.stdout
    assert_file_equals(
        uv_log,
        f"run --script {ROOT_DIR / 'src/dotfiles_install/__main__.py'} {' '.join(args)}",
    )


@pytest.mark.parametrize("saved_local", [False, True])
@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ([], None),
        (["--local"], "local"),
        (["--system"], "system"),
        (["--no-local"], "system"),
        (["--with", "k8s"], "system"),
        (["--upgrade"], None),
        (["--verbose"], None),
    ],
)
@pytest.mark.usefixtures("mode_uv")
def test_show_mode_preserves_saved_default(
    temp_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    saved_local: bool,
    args: list[str],
    expected: str | None,
) -> None:
    config_home = temp_home / "custom-config"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config_home))
    marker = config_home / "dotfiles/install-mode"
    if saved_local:
        marker.parent.mkdir(parents=True)
        marker.write_text("local\n")
    before = sorted(temp_home.rglob("*"))

    result = subprocess.run(
        ["bash", str(ROOT_DIR / "install.sh"), "--show-mode", *args],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout == f"{expected or ('local' if saved_local else 'system')}\n"
    if "--verbose" in args:
        assert "Already installed" in result.stderr
    else:
        assert result.stderr == ""
    assert sorted(temp_home.rglob("*")) == before
    if saved_local:
        assert marker.read_text() == "local\n"


@pytest.fixture
def mode_uv(temp_home: Path, fake_bin: Path) -> None:
    local_bin = temp_home / ".local/bin"
    local_bin.mkdir(parents=True)
    make_executable(
        local_bin / "uv",
        f"""\
        #!/bin/sh
        [ "$1" = run ] && [ "$2" = --script ] || exit 42
        shift 2
        exec {shlex.quote(sys.executable)} -B "$@"
        """,
    )
    for name in ("python3", "curl", "wget"):
        make_executable(fake_bin / name, "#!/bin/sh\nexit 42\n")


@pytest.mark.usefixtures("mode_uv")
def test_show_mode_rejects_invalid_options(temp_home: Path) -> None:
    result = subprocess.run(
        ["bash", str(ROOT_DIR / "install.sh"), "--show-mode", "--local", "--with", "k8s"],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 1
    assert "cannot be combined with --local" in result.stderr
    assert not (temp_home / ".config").exists()


@pytest.fixture
def uv_download_log(
    temp_home: Path, fake_bin: Path, monkeypatch: pytest.MonkeyPatch,
) -> Path:
    for name in ("bash", "cat", "chmod", "dirname", "env", "mkdir", "sh"):
        command = shutil.which(name)
        assert command is not None
        (fake_bin / name).symlink_to(command)
    monkeypatch.setenv("PATH", str(fake_bin))
    make_executable(
        fake_bin / "curl",
        r"""
        #!/bin/sh
        printf 'download\n' >> "$HOME/uv-downloads"
        cat <<'INSTALLER'
        mkdir -p "$UV_INSTALL_DIR"
        cat > "$UV_INSTALL_DIR/uv" <<'UV'
        #!/bin/sh
        printf 'system\n'
        UV
        chmod +x "$UV_INSTALL_DIR/uv"
        printf 'uv installed\n'
        INSTALLER
        """,
    )
    return temp_home / "uv-downloads"


def test_missing_uv_bootstraps_noninteractively(uv_download_log: Path) -> None:
    result = subprocess.run(
        ["bash", str(ROOT_DIR / "install.sh"), "--show-mode"],
        check=False,
        capture_output=True,
        text=True,
        timeout=5,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout == "system\n"
    assert "uv installed" in result.stderr
    assert_file_equals(uv_download_log, "download")


@pytest.mark.parametrize(("answer", "accepted"), [(b"y\n", True), (b"\n", False)])
def test_missing_uv_prompts_on_a_terminal(
    uv_download_log: Path, answer: bytes, accepted: bool,
) -> None:
    master, terminal = pty.openpty()
    try:
        with subprocess.Popen(
            ["bash", str(ROOT_DIR / "install.sh"), "--show-mode"],
            stdin=terminal,
            stdout=subprocess.PIPE,
            stderr=terminal,
        ) as process:
            try:
                readable, _, _ = select.select([master], [], [], 5)
                assert readable
                assert b"[y/N]" in os.read(master, 4096)
                assert not uv_download_log.exists()
                os.write(master, answer)
                stdout, _ = process.communicate(timeout=5)
            finally:
                if process.poll() is None:
                    process.kill()
    finally:
        os.close(terminal)
        os.close(master)

    assert process.returncode == (0 if accepted else 1)
    assert stdout == (b"system\n" if accepted else b"")
    assert uv_download_log.exists() == accepted


def test_upgrade_of_existing_uv_does_not_prompt(temp_home: Path, uv_download_log: Path) -> None:
    local_bin = temp_home / ".local/bin"
    local_bin.mkdir(parents=True)
    make_executable(local_bin / "uv", "#!/bin/sh\nexit 42\n")

    master, terminal = pty.openpty()
    try:
        result = subprocess.run(
            ["bash", str(ROOT_DIR / "install.sh"), "--upgrade"],
            stdin=terminal,
            stdout=subprocess.PIPE,
            stderr=terminal,
            check=False,
            timeout=5,
        )
    finally:
        os.close(terminal)
        os.close(master)

    assert result.returncode == 0
    assert_file_equals(uv_download_log, "download")
