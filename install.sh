#!/usr/bin/env bash

set -euo pipefail

DOTFILES_REPO_URL="https://github.com/maciej/dotfiles.git"
DOTFILES_DIR="${DOTFILES_DIR:-${HOME}/.dotfiles}"
SCRIPT_SOURCE="${BASH_SOURCE[0]:-}"
SCRIPT_SOURCED=false
(return 0 2>/dev/null) && SCRIPT_SOURCED=true

bootstrap_status() {
  local label="$1" stage="$2" message="$3"
  local color="" fd=1 padding

  case "${label}" in
    RUN) color=36 ;;
    SKIP) color=33 ;;
    FAIL) color=31; fd=2 ;;
  esac

  padding=$((6 - ${#label}))
  if [[ -n "${color}" && -t "${fd}" && -z "${NO_COLOR:-}" && "${TERM:-}" != "dumb" ]]; then
    label=$'\033['"${color}"$'m'"${label}"$'\033[0m'
  fi
  printf '  %s%*s%-16s  %s\n' "${label}" "${padding}" '' "${stage}" "${message}" >&"${fd}"
}

print_help() {
  cat <<EOF
Usage: install.sh [--local | --system] [--show-mode] [--with GROUP[,GROUP...]] [--upgrade] [--sync-zed-settings] [--verbose] [--help]

Install dotfiles packages and link configuration files.

Options:
  --local              Link dotfiles and install user-local tools only. This
                       installs bat, git-delta, Helix, Codex CLI, and on Linux,
                       Lazygit and Worktrunk into user-local locations. This
                       also becomes the default for future installs.
  --system             Run a full system install even when the local-install
                       default marker exists, and remove that marker.
  --no-local           Alias for --system.
  --show-mode          Print the effective mode (local or system) and exit
                       without applying dotfiles or changing the saved
                       default. May bootstrap the installer runtime.
  --with GROUP         Include optional tool group(s). May be repeated or use
                       comma-separated values. Available groups:
                       k8s (kubectl, kubie). Not valid with --local.
  --upgrade            On Linux, upgrade eligible user-local tools, reinstall
                       Worktrunk at its pinned version, and in local mode
                       reinstall Lazygit at its pinned version. Does not run
                       apt upgrade or brew upgrade.
  --sync-zed-settings  Regenerate ~/.config/zed/settings.json from the tracked
                       shared settings after linking dotfiles.
  --verbose            Show individual package checks and filesystem changes.
  --help               Show this help message and exit.
EOF
}

args_include() {
  local option="$1"
  local arg

  shift
  for arg in "$@"; do
    if [[ "${arg}" == "${option}" ]]; then
      return 0
    fi
  done

  return 1
}

ensure_user_local_bin_on_path() {
  case ":${PATH}:" in
    *":${HOME}/.local/bin:"*)
      ;;
    *)
      export PATH="${HOME}/.local/bin:${PATH}"
      ;;
  esac
}

resolve_uv_bin() {
  local uv_bin="${HOME}/.local/bin/uv"

  if command -v uv >/dev/null 2>&1; then
    command -v uv
    return 0
  fi

  if [[ -x "${uv_bin}" ]]; then
    printf '%s\n' "${uv_bin}"
    return 0
  fi

  return 1
}

install_or_upgrade_local_uv() {
  local installed="$1"
  local action=Installing
  local -a fetch

  if command -v curl >/dev/null 2>&1; then
    fetch=(curl -LsSf)
  elif command -v wget >/dev/null 2>&1; then
    fetch=(wget -qO-)
  else
    bootstrap_status FAIL uv "The uv installer requires curl or wget"
    return 1
  fi

  if [[ "${installed}" == "true" ]]; then
    action=Upgrading
  fi
  bootstrap_status RUN uv "${action} via the Astral installer"
  "${fetch[@]}" https://astral.sh/uv/install.sh \
    | env UV_INSTALL_DIR="${HOME}/.local/bin" UV_NO_MODIFY_PATH=1 sh \
    || {
      local exit_code=$?
      bootstrap_status FAIL uv "Astral installer exited with status ${exit_code}"
      return "${exit_code}"
    }
}

ensure_uv_bootstrap() {
  local installed=false
  local local_uv="${HOME}/.local/bin/uv"
  local upgrade=false

  ensure_user_local_bin_on_path

  if resolve_uv_bin >/dev/null 2>&1; then
    installed=true
  fi

  if args_include --upgrade "$@" && ! args_include --show-mode "$@"; then
    upgrade=true
  fi

  if [[ "${installed}" == "true" && "${upgrade}" != "true" ]]; then
    if args_include --verbose "$@"; then
      bootstrap_status INFO uv "Already installed"
    fi
    return 0
  fi

  if [[ "${installed}" == "true" && "${upgrade}" == "true" && ! -x "${local_uv}" ]]; then
    bootstrap_status SKIP uv "Installed outside ~/.local/bin"
    return 0
  fi

  if [[ "${installed}" == "false" && -t 0 && -t 2 ]]; then
    local answer
    printf 'Install uv in %s to run the dotfiles installer? [y/N] ' "${HOME}/.local/bin" >&2
    if ! IFS= read -r answer || [[ ! "${answer}" =~ ^[Yy]([Ee][Ss])?$ ]]; then
      bootstrap_status FAIL uv "Installation declined"
      return 1
    fi
  fi

  install_or_upgrade_local_uv "${installed}"
  ensure_user_local_bin_on_path
}

bootstrap_repo_if_needed() {
  case "${SCRIPT_SOURCE}" in
    ""|/dev/stdin|/dev/fd/*|stdin|-)
      if args_include --show-mode "$@"; then
        return 0
      fi
      if [[ ! -d "${DOTFILES_DIR}" ]]; then
        command -v git >/dev/null 2>&1 || {
          bootstrap_status FAIL Clone "Git is required to bootstrap the checkout"
          exit 1
        }
        bootstrap_status RUN Clone "Cloning dotfiles into ${DOTFILES_DIR}"
        git clone --depth 1 "${DOTFILES_REPO_URL}" "${DOTFILES_DIR}" || {
          local exit_code=$?
          bootstrap_status FAIL Clone "git clone exited with status ${exit_code}"
          return "${exit_code}"
        }
      elif [[ ! -d "${DOTFILES_DIR}/.git" ]]; then
        bootstrap_status FAIL Clone "Destination is not a git checkout: ${DOTFILES_DIR}"
        printf '        Set DOTFILES_DIR to a different path and retry.\n' >&2
        exit 1
      fi

      exec bash "${DOTFILES_DIR}/install.sh" "$@"
      ;;
    *)
      DOTFILES_DIR="$(cd "$(dirname "${SCRIPT_SOURCE}")" && pwd)"
      ;;
  esac
}

main() {
  local uv_bin
  local bootstrap_fd=1

  if args_include --help "$@"; then
    print_help
    return 0
  fi

  bootstrap_repo_if_needed "$@"
  if args_include --show-mode "$@"; then
    if [[ ! -f "${DOTFILES_DIR}/src/dotfiles_install/__main__.py" ]]; then
      bootstrap_status FAIL Checkout "--show-mode requires an existing dotfiles checkout"
      return 1
    fi
    bootstrap_fd=2
  fi

  if args_include --verbose "$@"; then
    bootstrap_status INFO Checkout "Using ${DOTFILES_DIR}" >&"${bootstrap_fd}"
  fi
  ensure_uv_bootstrap "$@" >&"${bootstrap_fd}"

  if ! uv_bin="$(resolve_uv_bin)"; then
    bootstrap_status FAIL uv "uv is required to run the dotfiles installer"
    return 1
  fi

  export DOTFILES_DIR
  exec "${uv_bin}" run --script "${DOTFILES_DIR}/src/dotfiles_install/__main__.py" "$@"
}

if [[ "${SCRIPT_SOURCED}" != "true" ]]; then
  main "$@"
fi
