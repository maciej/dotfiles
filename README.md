# Maciej's dotfiles

Dotfiles setup for my machines. Uses GNU stow for linking dotfiles.
`install.sh`, in addition to calling `stow`, installs software packages I expect on my systems.

`toolbox/` contains _personal apps_, vibe-coded Python CLIs.

## Install

Run:

```sh
curl -fsSL https://raw.githubusercontent.com/maciej/dotfiles/main/install.sh | bash 2>&1 | tee ~/install.log
```

By default, the remote bootstrap installs into `~/.dotfiles`. Override with `DOTFILES_DIR` if you prefer a different destination.

The installer groups routine checks and shows ANSI status colors in terminals.
Set `NO_COLOR=1` for plain output, or pass `--verbose` to see individual package
checks, filesystem changes, and Stow link details.

### Local mode

To link dotfiles and install only user-local tools without package manager or
system changes, pass:

```sh
curl -fsSL https://raw.githubusercontent.com/maciej/dotfiles/main/install.sh | bash -s -- --local 2>&1 | tee ~/install.log
```

Passing `--local` writes `${XDG_CONFIG_HOME:-~/.config}/dotfiles/install-mode`,
so future installs on that host default to local mode. Pass `--system` to run
a full system install again and remove that marker (`--no-local` remains an alias).

Run `./install.sh --show-mode` to print `local` or `system` without applying
dotfiles or changing the saved default. The query requires a checkout and uses
the same uv-managed Python runtime as an install. Either command may download
the runtime. If uv is missing and the command runs from an interactive
terminal, the installer asks before installing uv. Noninteractive runs and
upgrades of an existing uv proceed without that prompt.

The query accepts mode overrides such as `./install.sh --system --show-mode`
and optional groups. Normal installs log their effective mode.

For fleet installs, `deploy.sh --upgrade` reads SSH destinations from the
private `${XDG_CONFIG_HOME:-~/.config}/deploy/deploy-hosts` inventory. Put one
destination per line, including the SSH username where needed.

## Some software choices

The local install currently installs `bat`, `delta`, and Helix from upstream
release archives into `~/.local/bin`, copies the Helix runtime into
`~/.config/helix/runtime`, installs the Codex CLI standalone package under
`~/.codex/packages/standalone` with a `~/.local/bin/codex` launcher, and links
dotfiles with Stow. Most skills under `.codex/skills/` are linked by Stow
into `~/.codex/skills`. The installer links `scheduled-codex-prompts` only on
Linux. The skill requires a systemd user manager to schedule prompts. Use
`stow --no-folding .` for manual Stow runs so the parent directories stay real.

Both Linux install modes install the pinned, SHA-256-verified Worktrunk binary
into `~/.local/bin` on ARM64 and x86-64. The installer skips Worktrunk if Cargo
already manages it. Full macOS installs get Worktrunk through Homebrew.

On Linux, `--local` installs the pinned, SHA-256-verified Lazygit release into
`~/.local/bin` on ARM64, ARMv6/ARMv7, and x86-64. Use `--local --upgrade` to
reinstall the pinned version. The Debian system installer prefers apt and uses
the same release when apt has no package.

Both install modes set F6 and Shift+Down to decrease Codex reasoning effort
and F7 and Shift+Up to increase it. Each install reapplies these bindings in
`~/.codex/config.toml` and preserves the rest of the file.

The GitHub workflow skills (`github`, `gh-address-comments`, `gh-fix-ci`,
`gh-yeet`) are also exposed through symlinks under `.agents/skills/`, so Stow
links them into `~/.agents/skills` for agent-agnostic use.

Install Obsidian skills through the [official Obsidian plugin](https://github.com/obsidianmd/obsidian-skills#installation)
for your agent. The dotfiles installer cleans up links from the previous Stow-managed installation.

### Bambu printing tools (macOS)

The full Homebrew install includes the official `bambu-studio` cask. The stowed
`~/.local/bin/bambu-studio` launcher runs the Bambu Studio app executable, so
`bambu-studio --help` works from the shell.

### Editor

Zsh and Fish prefer **Zed** (`zed --wait`) for local sessions when it is
available. Over SSH or without Zed, they use **Helix** (`hx`), then Vim.

## Details

### Start a pull request review

From an interactive zsh terminal, run `review-pr` with a GitHub pull request URL.

```zsh
review-pr https://github.com/example-org/example-project/pull/42
```

The command looks for `<project>` and then `<org>/<project>` under `~/code` and
checks their Git fetch remotes against the URL. Set `AGENT_REVIEW_CODE_ROOT` to
search both layouts under a different directory. The matching remote supplies
the PR head for a fresh Worktrunk worktree. The shell stays in that worktree
after the agent closes.

Codex opens by default. Put `--claude` before the URL to open Claude Code. Both
open with an editable draft that identifies the PR and asks for an explanation
and review. Press Enter when ready. The Codex launcher uses the idle status
emitted by recent Codex CLIs to time the paste. If it never receives that
status, it prints the draft after Codex exits.

Add `-y` or `--submit` before the URL to start either agent with the review
prompt already submitted.

```zsh
review-pr --submit https://github.com/example-org/example-project/pull/42
```

### Zed settings workflow

> Note: the current `zed-settings` handling is a workaround for [zed issue 20038](https://github.com/zed-industries/zed/issues/20038), which requests a JSON import/include mechanism (a settings `includes` file list). Revise the script once that feature is implemented.

The tracked Zed config lives at `~/.dotfiles/.config/zed/settings.json` and contains only shared settings. The live Zed file at `~/.config/zed/settings.json` is generated by merging that shared file with the local-only `~/.config/zed/settings.local.json`.

`install.sh` skips regenerating the live Zed settings by default. Pass `--sync-zed-settings` when you want the installer to run that step after Stow.
When the installer replaces an old Stow directory symlink for Zed, it copies the
existing settings into the new real directory.

When you change Zed settings through Zed itself, pull those edits back into the repo with:

```sh
cd ~/.dotfiles
./scripts/zed-settings diff
./scripts/zed-settings pull
git diff
```

That command updates the tracked shared settings file, writes local-only keys like `ssh_connections` and `telemetry` into `~/.config/zed/settings.local.json`, and removes those keys from the tracked repo copy. `pull` now prints the shared diff it is pulling into the repo and any local-only diff it is writing alongside it.

`./scripts/zed-settings diff` compares the shared repo settings against the shared portion of the live `~/.config/zed/settings.json` using normalized JSON, so comment changes, formatting differences, key ordering, and local-only keys like `ssh_connections` do not add noise. It exits with status `1` when differences are present and prints a unified diff.

`./scripts/zed-settings push` now prints the exact diff it is pushing into `~/.config/zed/settings.json` before it writes the merged file. `push` and `pull` also treat no-op runs as success even when mtimes differ, so a newer destination only blocks the command when content would actually change. Pass `--quiet` to either subcommand if you want the old silent behavior.

Both `push` and `pull` refuse to overwrite a newer destination file by default: `push` will not replace a newer live `~/.config/zed/settings.json`, and `pull` will not replace newer tracked or local source files. Use `--force` only when you intentionally want the command’s source side to win.

### OpenCode settings workflow

Edit `.config/opencode/opencode.jsonc` in the checkout for shared settings.
Every `./install.sh` run applies changes from that basis to the writable
`~/.config/opencode/opencode.jsonc` (or the same path under `XDG_CONFIG_HOME`).
Use the live file for machine-specific MCP servers, provider settings, and
other local edits. To share a local setting, copy the selected setting and its
comment into the basis.

The installer remembers the last applied basis next to the live file. It
applies shared additions, updates, deletions, and comment changes, and keeps
unrelated local settings and comments. If the basis and the live file change
the same setting differently, reconcile the reported path and rerun the
installer. Arrays are merged as whole values.

The first install consolidates older OpenCode files into the live config.
It preserves regular legacy files with a `.pre-dotfiles-sync` suffix and
replaces the old Stow link. The SolidCraft server from that link is carried
over when SolidCraft is installed.
