#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: scripts/install.sh [--special-antigravity | --special-codex] [--dry-run] [--path DIR]... [USER HOST]

Install skills to ${XDG_DATA_HOME:-$HOME/.local/share}/xz-agent-skills/.agents/skills
and optionally copy them into project directories specified by --path.

Modes:
  (default)     Standard edition (OpenCode, Pi, and other Agent Skills hosts): copies skills to global dir and each --path.
  --special-antigravity
                Antigravity plugin bundle (skills + Codex/OpenCode MCP) at global plugins dir and
                each sibling "<project>/.agents/plugins/xz-agent-skills".
  --special-codex
                Project-only Codex hybrid edition (requires --path; writes nothing globally):
                - renders Codex skills into "<project>/.agents/skills"
                - installs shared OpenCode MCP into "<project>/.agents/mcp/xz-agent-skills-opencode"
                - registers [mcp_servers.xz-agent-skills-opencode] in "<project>/.codex/config.toml"
                - writes "<project>/.codex/agents/worker.toml" and
                  "<project>/.agents/xz-agent-skills-models.json"

Options:
  --dry-run     Validate inputs and preview planned changes without writing or deleting any files.
  --path DIR    Must be "<project>/.agents/skills" under an existing project directory (repeatable).
  -h, --help    Show this help.

If USER and HOST are provided as the last two arguments, all operations run remotely
over "ssh USER@HOST". Unmanaged real files or directories at project targets are never overwritten.
EOF
}

die() { printf 'Error: %s\n' "$*" >&2; exit 1; }

strip_trailing_slashes() {
  local p="$1"
  while [[ "$p" == */ && "$p" != "/" ]]; do p="${p%/}"; done
  printf '%s' "$p"
}

extract_project_dir_from_skills_path() {
  local raw="$1" clean proj
  clean="$(strip_trailing_slashes "$raw")"
  if [[ "$clean" == ".agents/skills" ]]; then
    proj="."
  elif [[ "$clean" == */.agents/skills ]]; then
    proj="${clean%/.agents/skills}"
    [[ -n "$proj" && "$proj" != "/" ]] || die "--path must be '<project>/.agents/skills': $raw"
  else
    die "--path directory must end with '.agents/skills' under a project directory: $raw"
  fi
  printf '%s' "$proj"
}

mode="standard"
dry_run=false
paths=()
positionals=()
while (($#)); do
  if ((${#positionals[@]} == 0)); then
    case "$1" in
      --special-antigravity)
        [[ "$mode" == "standard" || "$mode" == "antigravity" ]] || die "Cannot combine --special-antigravity and --special-codex"
        mode="antigravity"; shift; continue ;;
      --special-codex)
        [[ "$mode" == "standard" || "$mode" == "codex" ]] || die "Cannot combine --special-antigravity and --special-codex"
        mode="codex"; shift; continue ;;
      --dry-run) dry_run=true; shift; continue ;;
      --path)
        (($# >= 2)) && [[ -n "$2" && "$2" != -* ]] || die "$1 requires a directory"
        paths+=("$2")
        shift 2
        continue
        ;;
      -h|--help) usage; exit 0 ;;
      -*) die "Unknown argument: $1 (use --help)" ;;
    esac
  elif [[ "$1" == -* ]]; then
    die "Options must appear before USER HOST: $1 (use --help)"
  fi
  positionals+=("$1")
  shift
done

remote_user=''
remote_host=''
if ((${#positionals[@]} == 2)); then
  remote_user="${positionals[0]}"
  remote_host="${positionals[1]}"
  [[ -n "$remote_user" && -n "$remote_host" ]] || die "USER and HOST must be non-empty"
elif ((${#positionals[@]} != 0)); then
  die "Remote installation requires both USER and HOST as the last two arguments (use --help)"
fi

if [[ "$mode" == "codex" && ${#paths[@]} -eq 0 ]]; then
  die "--special-codex is project-scoped and requires at least one --path '<project>/.agents/skills'"
fi

project_raw_dirs=()
for path_dir in ${paths[@]+"${paths[@]}"}; do
  project_raw_dirs+=("$(extract_project_dir_from_skills_path "$path_dir")")
done

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
repo_root="$(cd -- "$script_dir/.." && pwd -P)"
source_dir="$(cd -- "$repo_root/agents/skills" && pwd -P)"
special_base="$repo_root/special"
[[ -d "$special_base" ]] && special_base="$(cd -- "$special_base" && pwd -P)"
shared_root="$special_base/shared"
shared_mcp_script="$shared_root/mcp/opencode_mcp.py"
shared_wait_script="$shared_root/mcp/wait_job.py"
shared_render_script="$shared_root/render_skill.py"
shared_codex_cfg_script="$shared_root/codex_config.py"
shared_models_local="$shared_root/models.local.json"

plugin_name="xz-agent-skills"
mcp_name="xz-agent-skills-opencode"

special_root=""
special_dir=""
special_plugin_json=""
antigravity_codex_mcp_script=""
codex_worker_default=""
codex_worker_local=""

if [[ "$mode" == "antigravity" ]]; then
  special_root="$special_base/antigravity"
  special_dir="$special_root/agents/skills"
  special_plugin_json="$special_root/plugin.json"
  antigravity_codex_mcp_script="$special_root/mcp/codex_mcp.py"
  [[ -d "$special_dir" ]] || die "Missing Antigravity skills: $special_dir"
  [[ -f "$special_plugin_json" ]] || die "Missing Antigravity plugin manifest: $special_plugin_json"
  [[ -f "$antigravity_codex_mcp_script" ]] || die "Missing Antigravity Codex MCP server script: $antigravity_codex_mcp_script"
  [[ -f "$shared_mcp_script" ]] || die "Missing shared MCP server script: $shared_mcp_script"
  [[ -f "$shared_wait_script" ]] || die "Missing shared event waiter script: $shared_wait_script"
  [[ -f "$shared_render_script" ]] || die "Missing shared skill renderer script: $shared_render_script"
elif [[ "$mode" == "codex" ]]; then
  special_root="$special_base/codex"
  special_dir="$special_root/agents/skills"
  codex_worker_default="$special_root/agents/worker.toml"
  codex_worker_local="$special_root/agents/worker.local.toml"
  [[ -d "$special_dir" ]] || die "Missing Codex skills: $special_dir"
  [[ -f "$codex_worker_default" ]] || die "Missing Codex worker agent template: $codex_worker_default"
  [[ -f "$shared_mcp_script" ]] || die "Missing shared MCP server script: $shared_mcp_script"
  [[ -f "$shared_wait_script" ]] || die "Missing shared event waiter script: $shared_wait_script"
  [[ -f "$shared_render_script" ]] || die "Missing shared skill renderer script: $shared_render_script"
  [[ -f "$shared_codex_cfg_script" ]] || die "Missing shared Codex config helper: $shared_codex_cfg_script"
fi

shopt -s nullglob
sources=("$source_dir"/*)
((${#sources[@]})) || die "No skills found in $source_dir"
for source in "${sources[@]}"; do
  name="${source##*/}"
  [[ -d "$source" && ! -L "$source" && -f "$source/SKILL.md" ]] || die "Invalid skill directory: $source"
  [[ "$name" =~ ^[a-z0-9]+(-[a-z0-9]+)*$ && ${#name} -le 64 ]] || die "Invalid skill name: $name"
  definition="$source/SKILL.md"
  if [[ -n "$special_dir" && -f "$special_dir/$name/SKILL.md" ]]; then definition="$special_dir/$name/SKILL.md"; fi
  declared="$(awk 'NR == 1 { if ($0 != "---") exit; next } /^---$/ { exit } sub(/^name:[ \t]*/, "") { print; exit }' "$definition")"
  [[ "$declared" == "$name" ]] || die "Frontmatter name '$declared' does not match directory: $source"
done

if [[ -n "$special_dir" ]]; then
  for override in "$special_dir"/*; do
    oname="${override##*/}"
    [[ -d "$override" && ! -L "$override" ]] || die "Invalid override skill directory: $override"
    has_full=false
    has_overlay=false
    [[ -f "$override/SKILL.md" ]] && has_full=true
    [[ -f "$override/SKILL.overlay.json" ]] && has_overlay=true
    if $has_full && $has_overlay; then
      die "Override cannot contain both SKILL.md and SKILL.overlay.json: $override"
    fi
    if ! $has_full && ! $has_overlay; then
      die "Invalid override skill directory (missing SKILL.md or SKILL.overlay.json): $override"
    fi
    [[ -d "$source_dir/$oname" ]] || die "Override has no matching base skill: $override"
    if $has_overlay && command -v python3 >/dev/null 2>&1; then
      python3 "$shared_render_script" "$source_dir/$oname/SKILL.md" "$override/SKILL.overlay.json" --check-name "$oname" \
        || die "Invalid overlay: $override/SKILL.overlay.json"
    fi
  done
fi

if [[ -n "$remote_user" ]]; then
  command -v ssh >/dev/null 2>&1 || die "ssh is required for remote installation"
  command -v tar >/dev/null 2>&1 || die "tar is required for remote installation"

  remote_args=()
  [[ "$mode" == "antigravity" ]] && remote_args+=(--special-antigravity)
  [[ "$mode" == "codex" ]] && remote_args+=(--special-codex)
  $dry_run && remote_args+=(--dry-run)
  for path_dir in ${paths[@]+"${paths[@]}"}; do
    remote_args+=(--path "$path_dir")
  done

  quoted_args=''
  for arg in ${remote_args[@]+"${remote_args[@]}"}; do
    printf -v quoted_args '%s %q' "$quoted_args" "$arg"
  done

  tar_paths=(scripts/install.sh agents/skills)
  [[ -d "$shared_root" ]] && tar_paths+=(special/shared)
  [[ "$mode" == "antigravity" ]] && tar_paths+=(special/antigravity)
  [[ "$mode" == "codex" ]] && tar_paths+=(special/codex)

  tar_opts=()
  if tar --version 2>/dev/null | grep -qi bsdtar; then
    tar_opts=(--no-xattrs --no-fflags --no-mac-metadata)
  fi
  remote_cmd="set -euo pipefail; tmp=\$(mktemp -d); trap 'rm -rf -- \"\$tmp\"' EXIT; tar -xf - -C \"\$tmp\"; bash \"\$tmp/scripts/install.sh\"${quoted_args}"
  COPYFILE_DISABLE=1 tar ${tar_opts[@]+"${tar_opts[@]}"} -cf - -C "$repo_root" "${tar_paths[@]}" | ssh -- "${remote_user}@${remote_host}" "bash -lc $(printf '%q' "$remote_cmd")"
  exit 0
fi

resolve_dir_maybe_create() {
  local dir="$1"
  if ! $dry_run; then mkdir -p -- "$dir"; fi
  if [[ -d "$dir" ]]; then cd -- "$dir" && pwd -P; else printf '%s' "$dir"; fi
}

find_opencode_bin() {
  local found
  found="$(command -v opencode || true)"
  if [[ -n "$found" ]]; then printf '%s' "$found"; return 0; fi
  for candidate in \
    "$HOME/.opencode/bin/opencode" \
    "$HOME/.local/bin/opencode" \
    "$HOME/.bun/bin/opencode" \
    "/opt/homebrew/bin/opencode" \
    "/usr/local/bin/opencode"; do
    if [[ -x "$candidate" ]]; then printf '%s' "$candidate"; return 0; fi
  done
}

find_codex_bin() {
  local found
  found="$(command -v codex || true)"
  if [[ -n "$found" ]]; then printf '%s' "$found"; return 0; fi
  for candidate in \
    "/opt/homebrew/bin/codex" \
    "/usr/local/bin/codex" \
    "$HOME/.local/bin/codex" \
    "$HOME/.npm-global/bin/codex" \
    "$HOME/.bun/bin/codex" \
    "$HOME/.cargo/bin/codex" \
    "/Applications/Codex.app/Contents/Resources/codex"; do
    if [[ -x "$candidate" ]]; then printf '%s' "$candidate"; return 0; fi
  done
}

base_prefix="${XDG_DATA_HOME:-${HOME:?HOME is required}/.local/share}/xz-agent-skills"
if [[ -d "$base_prefix" ]]; then base_prefix="$(cd -- "$base_prefix" && pwd -P)"; fi

has_managed_marker() {
  local entry="$1" expected="$2"
  [[ -d "$entry" && -f "$entry/.xz-agent-skills-managed" ]] \
    && printf '%s\n' "$expected" | cmp -s - "$entry/.xz-agent-skills-managed"
}

is_managed_skill_entry() {
  local entry="$1" name="${1##*/}" target
  if [[ -L "$entry" ]]; then
    target="$(readlink -- "$entry")"
    case "$target" in
      "$base_prefix/.agents/skills/"*|"$base_prefix/special/antigravity/.agents/skills/"*) return 0 ;;
    esac
  fi
  has_managed_marker "$entry" "xz-agent-skills:$name"
}

is_managed_plugin_entry() {
  local entry="$1" target
  if [[ -L "$entry" ]]; then
    target="$(readlink -- "$entry")"
    case "$target" in
      "$base_prefix/special/antigravity/.agents/plugins/$plugin_name"|*/xz-agent-skills/special/antigravity/.agents/plugins/"$plugin_name") return 0 ;;
    esac
  fi
  has_managed_marker "$entry" "xz-agent-skills:plugin:$plugin_name"
}

is_managed_mcp_entry() {
  has_managed_marker "$1" "xz-agent-skills:mcp:$mcp_name"
}

codex_bin=""
if [[ "$mode" == "antigravity" || "$mode" == "codex" ]]; then
  command -v python3 >/dev/null 2>&1 || die "python3 is required for --special-$mode"
  python_bin="$(command -v python3)"
  opencode_bin="$(find_opencode_bin)"
  [[ "$mode" == "antigravity" ]] && codex_bin="$(find_codex_bin)"
fi

destination=""
prefix=""
if [[ "$mode" == "standard" || "$mode" == "antigravity" ]]; then
  base_prefix="$(resolve_dir_maybe_create "$base_prefix")"
  prefix="$base_prefix"
  [[ "$mode" == "antigravity" ]] && prefix="$base_prefix/special/antigravity"
  prefix="$(resolve_dir_maybe_create "$prefix")"
  if [[ "$mode" == "antigravity" ]]; then
    destination="$prefix/.agents/plugins"
  else
    destination="$prefix/.agents/skills"
  fi
  case "$destination/" in "$source_dir/"*|"$special_base/"*) die "Installation must be outside the source skills directories" ;; esac
  destination="$(resolve_dir_maybe_create "$destination")"
  case "$destination/" in "$source_dir/"*|"$special_base/"*) die "Installation resolves into a source skills directory" ;; esac
fi

resolved_proj_dirs=()
resolved_target_dirs=()
for proj_raw in ${project_raw_dirs[@]+"${project_raw_dirs[@]}"}; do
  [[ -d "$proj_raw" ]] || die "Project directory does not exist: $proj_raw"
  proj_dir="$(cd -- "$proj_raw" && pwd -P)"
  [[ "$proj_dir" != "/" ]] || die "Project directory cannot be '/': $proj_raw"
  if [[ "$mode" == "antigravity" ]]; then
    target_dir="$(resolve_dir_maybe_create "$proj_dir/.agents/plugins")"
    case "$target_dir/" in
      "$source_dir/"*|"$special_base/"*|"$destination/"*) die "Target directory must be outside source and global plugins: $target_dir" ;;
    esac
    proj_plugin="$target_dir/$plugin_name"
    if [[ -e "$proj_plugin" && ! -L "$proj_plugin" ]] && ! is_managed_plugin_entry "$proj_plugin"; then
      die "Unmanaged destination: $proj_plugin"
    fi
  else
    target_dir="$(resolve_dir_maybe_create "$proj_dir/.agents/skills")"
    case "$target_dir/" in
      "$source_dir/"*|"$special_base/"*) die "Target directory must be outside source directories: $target_dir" ;;
    esac
    if [[ -n "$destination" ]]; then
      case "$target_dir/" in "$destination/"*) die "Target directory must be outside global skills: $target_dir" ;; esac
    fi
    for source in "${sources[@]}"; do
      target="$target_dir/${source##*/}"
      if [[ -e "$target" && ! -L "$target" ]] && ! is_managed_skill_entry "$target"; then
        die "Unmanaged destination: $target"
      fi
    done
    if [[ "$mode" == "codex" ]]; then
      proj_mcp="$proj_dir/.agents/mcp/$mcp_name"
      if [[ -e "$proj_mcp" && ! -L "$proj_mcp" ]] && ! is_managed_mcp_entry "$proj_mcp"; then
        die "Unmanaged destination: $proj_mcp"
      fi
    fi
  fi
  resolved_proj_dirs+=("$proj_dir")
  resolved_target_dirs+=("$target_dir")
done

if $dry_run; then
  if [[ "$mode" == "antigravity" ]]; then
    printf '[dry-run] Would install/update global plugin: %s\n' "$destination/$plugin_name"
    for proj_dir in ${resolved_proj_dirs[@]+"${resolved_proj_dirs[@]}"}; do
      if [[ -d "$proj_dir/.agents/skills" ]]; then
        for old_entry in "$proj_dir/.agents/skills"/*; do
          is_managed_skill_entry "$old_entry" && printf '[dry-run] Would remove old managed skill: %s\n' "$old_entry"
        done
      fi
      is_managed_mcp_entry "$proj_dir/.agents/mcp/$mcp_name" && printf '[dry-run] Would remove old managed MCP: %s\n' "$proj_dir/.agents/mcp/$mcp_name"
      [[ -f "$proj_dir/.codex/config.toml" ]] && printf '[dry-run] Would remove managed Codex MCP block if present: %s\n' "$proj_dir/.codex/config.toml"
      printf '[dry-run] Would install/update project plugin: %s\n' "$proj_dir/.agents/plugins/$plugin_name"
      proj_models="$proj_dir/.agents/xz-agent-skills-models.json"
      if [[ -f "$shared_models_local" ]]; then
        printf '[dry-run] Would write project models config: %s\n' "$proj_models"
      fi
    done
  elif [[ "$mode" == "codex" ]]; then
    for proj_dir in ${resolved_proj_dirs[@]+"${resolved_proj_dirs[@]}"}; do
      is_managed_plugin_entry "$proj_dir/.agents/plugins/$plugin_name" && printf '[dry-run] Would remove old managed plugin: %s\n' "$proj_dir/.agents/plugins/$plugin_name"
      printf '[dry-run] Would install/update %d Codex skills into: %s\n' "${#sources[@]}" "$proj_dir/.agents/skills"
      printf '[dry-run] Would install/update project MCP: %s\n' "$proj_dir/.agents/mcp/$mcp_name"
      printf '[dry-run] Would upsert [mcp_servers.%s] in: %s\n' "$mcp_name" "$proj_dir/.codex/config.toml"
      printf '[dry-run] Would write project Codex worker config: %s\n' "$proj_dir/.codex/agents/worker.toml"
      proj_models="$proj_dir/.agents/xz-agent-skills-models.json"
      if [[ -f "$shared_models_local" ]]; then
        printf '[dry-run] Would write project models config: %s\n' "$proj_models"
      fi
    done
  else
    printf '[dry-run] Would install/update %d global skills into: %s\n' "${#sources[@]}" "$destination"
    for proj_dir in ${resolved_proj_dirs[@]+"${resolved_proj_dirs[@]}"}; do
      is_managed_plugin_entry "$proj_dir/.agents/plugins/$plugin_name" && printf '[dry-run] Would remove old managed plugin: %s\n' "$proj_dir/.agents/plugins/$plugin_name"
      is_managed_mcp_entry "$proj_dir/.agents/mcp/$mcp_name" && printf '[dry-run] Would remove old managed MCP: %s\n' "$proj_dir/.agents/mcp/$mcp_name"
      [[ -f "$proj_dir/.codex/config.toml" ]] && printf '[dry-run] Would remove managed Codex MCP block if present: %s\n' "$proj_dir/.codex/config.toml"
      printf '[dry-run] Would install/update %d project skills into: %s\n' "${#sources[@]}" "$proj_dir/.agents/skills"
    done
  fi
  exit 0
fi

locks=()
stages=()
cleanup() {
  local s l
  for s in ${stages[@]+"${stages[@]}"}; do [[ -n "$s" && -d "$s" ]] && rm -rf -- "$s"; done
  for l in ${locks[@]+"${locks[@]}"}; do rmdir -- "$l" 2>/dev/null || true; done
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

acquire_lock() {
  local lock="$1"
  mkdir -- "$lock" 2>/dev/null || die "Installation locked: $lock (if interrupted, verify no installer is running before removing it)"
  locks+=("$lock")
}

STAGE_DIR=''
new_stage_in() {
  STAGE_DIR="$(mktemp -d "$1/.install-XXXXXXXX")"
  mkdir -- "$STAGE_DIR/.previous"
  stages+=("$STAGE_DIR")
}

atomic_replace_entry() {
  local src="$1" target="$2" backup="$3"
  mv -- "$target" "$backup"
  if ! mv -- "$src" "$target"; then
    mv -- "$backup" "$target"
    die "Could not replace $target"
  fi
}

populate_skill_dir() {
  local src="$1" out_dir="$2" overlay_root="$3" sname="${1##*/}" extra
  mkdir -- "$out_dir"
  cp -R -- "$src/." "$out_dir/"
  if [[ -n "$overlay_root" && -d "$overlay_root/$sname" ]]; then
    for extra in "$overlay_root/$sname"/*; do
      [[ -e "$extra" && "${extra##*/}" != "SKILL.overlay.json" ]] || continue
      cp -R -- "$extra" "$out_dir/"
    done
    if [[ -f "$overlay_root/$sname/SKILL.overlay.json" ]]; then
      "$python_bin" "$shared_render_script" \
        "$src/SKILL.md" \
        "$overlay_root/$sname/SKILL.overlay.json" \
        --check-name "$sname" \
        --output "$out_dir/SKILL.md"
    fi
  fi
}

cleanup_codex_managed_in_project() {
  local proj_dir="$1"
  local old_mcp="$proj_dir/.agents/mcp/$mcp_name"
  if is_managed_mcp_entry "$old_mcp"; then
    rm -rf -- "$old_mcp"
    printf 'Removed old MCP: %s\n' "$old_mcp"
    rmdir -- "$proj_dir/.agents/mcp" 2>/dev/null || true
  fi
  local codex_cfg="$proj_dir/.codex/config.toml"
  if [[ -f "$codex_cfg" && -f "$shared_codex_cfg_script" ]] && command -v python3 >/dev/null 2>&1; then
    local status
    status="$(python3 "$shared_codex_cfg_script" remove "$codex_cfg")"
    if [[ "$status" == "removed_block" || "$status" == "removed_file" ]]; then
      printf 'Removed Codex MCP config block from: %s\n' "$codex_cfg"
      rmdir -- "$proj_dir/.codex" 2>/dev/null || true
    fi
  fi
}

cleanup_antigravity_managed_in_project() {
  local proj_dir="$1"
  local old_plugin="$proj_dir/.agents/plugins/$plugin_name"
  if is_managed_plugin_entry "$old_plugin"; then
    rm -rf -- "$old_plugin"
    printf 'Removed old plugin: %s\n' "$old_plugin"
    rmdir -- "$proj_dir/.agents/plugins" 2>/dev/null || true
  fi
}

init_project_models_config() {
  local proj_dir="$1"
  local proj_models="$proj_dir/.agents/xz-agent-skills-models.json"
  if [[ -f "$shared_models_local" ]]; then
    cp -- "$shared_models_local" "$proj_models"
    printf 'Written project models config: %s\n' "$proj_models"
  fi
}

install_skills_into_dir() {
  local target_dir="$1" allow_unmanaged="$2" overlay_root="$3" local_stage src name target
  new_stage_in "$target_dir"
  local_stage="$STAGE_DIR"

  for src in "${sources[@]}"; do
    name="${src##*/}"
    populate_skill_dir "$src" "$local_stage/$name" "$overlay_root"
    printf 'xz-agent-skills:%s\n' "$name" > "$local_stage/$name/.xz-agent-skills-managed"
  done

  for src in "${sources[@]}"; do
    name="${src##*/}"
    target="$target_dir/$name"
    if [[ -L "$target" ]]; then
      rm -- "$target"
      mv -- "$local_stage/$name" "$target"
      printf 'Replaced symlink with copy: %s\n' "$target"
    elif [[ -d "$target" ]]; then
      if [[ "$allow_unmanaged" != "true" ]] && ! is_managed_skill_entry "$target"; then
        die "Unmanaged destination: $target"
      fi
      if diff -qr -- "$local_stage/$name" "$target" >/dev/null; then
        printf 'Unchanged: %s\n' "$target"
      else
        atomic_replace_entry "$local_stage/$name" "$target" "$local_stage/.previous/$name"
        printf 'Updated: %s\n' "$target"
      fi
    elif [[ -e "$target" ]]; then
      [[ "$allow_unmanaged" == "true" ]] || die "Unmanaged destination: $target"
      atomic_replace_entry "$local_stage/$name" "$target" "$local_stage/.previous/$name"
      printf 'Updated: %s\n' "$target"
    else
      mv -- "$local_stage/$name" "$target"
      printf 'Installed: %s\n' "$target"
    fi
  done

  for installed in "$target_dir"/*; do
    [[ -e "$installed" || -L "$installed" ]] || continue
    name="${installed##*/}"
    [[ -d "$source_dir/$name" ]] && continue
    if is_managed_skill_entry "$installed"; then
      rm -rf -- "$installed"
      printf 'Removed: %s\n' "$installed"
    fi
  done
}

install_shared_mcp_at() {
  local parent_dir="$1" target="$1/$mcp_name" local_stage stage_mcp
  mkdir -p -- "$parent_dir"
  new_stage_in "$parent_dir"
  local_stage="$STAGE_DIR"
  stage_mcp="$local_stage/$mcp_name"
  mkdir -- "$stage_mcp"
  cp -- "$shared_mcp_script" "$stage_mcp/opencode_mcp.py"
  cp -- "$shared_wait_script" "$stage_mcp/wait_job.py"
  chmod +x "$stage_mcp/opencode_mcp.py" "$stage_mcp/wait_job.py"
  printf 'xz-agent-skills:mcp:%s\n' "$mcp_name" > "$stage_mcp/.xz-agent-skills-managed"

  if [[ -L "$target" ]]; then
    rm -- "$target"
    mv -- "$stage_mcp" "$target"
    printf 'Replaced symlink with copy: %s\n' "$target"
  elif [[ -d "$target" ]]; then
    is_managed_mcp_entry "$target" || die "Unmanaged destination: $target"
    if diff -qr -- "$stage_mcp" "$target" >/dev/null; then
      printf 'Unchanged: %s (mcp)\n' "$target"
    else
      atomic_replace_entry "$stage_mcp" "$target" "$local_stage/.previous/$mcp_name"
      printf 'Updated: %s (mcp)\n' "$target"
    fi
  elif [[ -e "$target" ]]; then
    die "Unmanaged destination: $target"
  else
    mv -- "$stage_mcp" "$target"
    printf 'Installed: %s (mcp)\n' "$target"
  fi
}

if [[ "$mode" == "antigravity" ]]; then
  acquire_lock "$prefix/.install-lock"

  build_plugin_into() {
    local stage_plugin="$1" final_plugin="$2" src
    mkdir -p -- "$stage_plugin/skills" "$stage_plugin/mcp"
    cp -- "$special_plugin_json" "$stage_plugin/plugin.json"
    cp -- "$antigravity_codex_mcp_script" "$stage_plugin/mcp/codex_mcp.py"
    cp -- "$shared_mcp_script" "$stage_plugin/mcp/opencode_mcp.py"
    cp -- "$shared_wait_script" "$stage_plugin/mcp/wait_job.py"
    chmod +x "$stage_plugin/mcp/codex_mcp.py" "$stage_plugin/mcp/opencode_mcp.py" "$stage_plugin/mcp/wait_job.py"
    for src in "${sources[@]}"; do
      populate_skill_dir "$src" "$stage_plugin/skills/${src##*/}" "$special_dir"
    done
    "$python_bin" - "$stage_plugin/mcp_config.json" "$python_bin" "$final_plugin/mcp/codex_mcp.py" "$codex_bin" "$final_plugin/mcp/opencode_mcp.py" "$opencode_bin" <<'PY'
import json, sys
out_path, python_bin, codex_script, codex_bin, opencode_script, opencode_bin = sys.argv[1:7]
codex_args = [codex_script] + (["--codex-bin", codex_bin] if codex_bin else [])
opencode_args = [opencode_script] + (["--opencode-bin", opencode_bin] if opencode_bin else [])
config = {
    "mcpServers": {
        "xz-agent-skills-codex": {"command": python_bin, "args": codex_args},
        "xz-agent-skills-opencode": {"command": python_bin, "args": opencode_args},
    }
}
with open(out_path, "w", encoding="utf-8") as fh:
    json.dump(config, fh, ensure_ascii=False, indent=2)
    fh.write("\n")
PY
    printf 'xz-agent-skills:plugin:%s\n' "$plugin_name" > "$stage_plugin/.xz-agent-skills-managed"
  }

  install_plugin_at() {
    local parent_dir="$1" allow_unmanaged="$2" report_skills="$3"
    local target="$parent_dir/$plugin_name" local_stage stage_plugin
    new_stage_in "$parent_dir"
    local_stage="$STAGE_DIR"
    stage_plugin="$local_stage/$plugin_name"
    build_plugin_into "$stage_plugin" "$target"

    if [[ -L "$target" ]]; then
      if [[ "$report_skills" == "true" ]]; then
        for source in "${sources[@]}"; do printf 'Installed skill: %s\n' "${source##*/}"; done
      fi
      rm -- "$target"
      mv -- "$stage_plugin" "$target"
      printf 'Replaced symlink with copy: %s\n' "$target"
      return 0
    fi

    if [[ -d "$target" ]]; then
      if [[ "$allow_unmanaged" != "true" ]] && ! is_managed_plugin_entry "$target"; then
        die "Unmanaged destination: $target"
      fi
      if [[ "$report_skills" == "true" ]]; then
        for source in "${sources[@]}"; do
          name="${source##*/}"
          if [[ -d "$target/skills/$name" ]]; then
            if diff -qr -- "$stage_plugin/skills/$name" "$target/skills/$name" >/dev/null; then
              printf 'Unchanged skill: %s\n' "$name"
            else
              printf 'Updated skill: %s\n' "$name"
            fi
          else
            printf 'Installed skill: %s\n' "$name"
          fi
        done
        for old_skill in "$target/skills"/*/; do
          oname="${old_skill%/}"; oname="${oname##*/}"
          [[ -d "$stage_plugin/skills/$oname" ]] || printf 'Removed skill: %s\n' "$oname"
        done
      fi
      if diff -qr -- "$stage_plugin" "$target" >/dev/null; then
        printf 'Unchanged: %s (plugin)\n' "$target"
      else
        atomic_replace_entry "$stage_plugin" "$target" "$local_stage/.previous/$plugin_name"
        printf 'Updated: %s (plugin)\n' "$target"
      fi
      return 0
    fi

    if [[ -e "$target" ]]; then
      [[ "$allow_unmanaged" == "true" ]] || die "Unmanaged destination: $target"
      atomic_replace_entry "$stage_plugin" "$target" "$local_stage/.previous/$plugin_name"
      printf 'Updated: %s (plugin)\n' "$target"
      return 0
    fi

    if [[ "$report_skills" == "true" ]]; then
      for source in "${sources[@]}"; do printf 'Installed skill: %s\n' "${source##*/}"; done
    fi
    mv -- "$stage_plugin" "$target"
    printf 'Installed: %s (plugin)\n' "$target"
  }

  install_plugin_at "$destination" "true" "true"

  for proj_dir in ${resolved_proj_dirs[@]+"${resolved_proj_dirs[@]}"}; do
    old_skills_dir="$proj_dir/.agents/skills"
    if [[ -d "$old_skills_dir" ]]; then
      for old_entry in "$old_skills_dir"/*; do
        if is_managed_skill_entry "$old_entry"; then
          rm -rf -- "$old_entry"
          printf 'Removed old skill: %s\n' "$old_entry"
        fi
      done
      rmdir -- "$old_skills_dir" 2>/dev/null || true
    fi
    cleanup_codex_managed_in_project "$proj_dir"
  done

  for plugins_target_dir in ${resolved_target_dirs[@]+"${resolved_target_dirs[@]}"}; do
    install_plugin_at "$plugins_target_dir" "false" "false"
  done

  for proj_dir in ${resolved_proj_dirs[@]+"${resolved_proj_dirs[@]}"}; do
    init_project_models_config "$proj_dir"
  done

  printf 'Plugin available at %s\n' "$destination/$plugin_name"
  exit 0
fi

if [[ "$mode" == "codex" ]]; then
  for idx in "${!resolved_proj_dirs[@]}"; do
    proj_dir="${resolved_proj_dirs[$idx]}"
    skills_target_dir="${resolved_target_dirs[$idx]}"
    acquire_lock "$proj_dir/.agents/.install-lock"
    cleanup_antigravity_managed_in_project "$proj_dir"
    install_skills_into_dir "$skills_target_dir" "false" "$special_dir"
    install_shared_mcp_at "$proj_dir/.agents/mcp"

    mcp_script_path="$proj_dir/.agents/mcp/$mcp_name/opencode_mcp.py"
    codex_cfg="$proj_dir/.codex/config.toml"
    cfg_status="$("$python_bin" "$shared_codex_cfg_script" upsert "$codex_cfg" \
      --python-bin "$python_bin" \
      --script-path "$mcp_script_path" \
      --opencode-bin "$opencode_bin")"
    printf 'Codex MCP config (%s): %s\n' "$cfg_status" "$codex_cfg"

    proj_worker="$proj_dir/.codex/agents/worker.toml"
    mkdir -p -- "$proj_dir/.codex/agents"
    if [[ -f "$codex_worker_local" ]]; then
      cp -- "$codex_worker_local" "$proj_worker"
    else
      cp -- "$codex_worker_default" "$proj_worker"
    fi
    printf 'Written project Codex worker config: %s\n' "$proj_worker"

    init_project_models_config "$proj_dir"
  done
  exit 0
fi

acquire_lock "$prefix/.install-lock"
install_skills_into_dir "$destination" "true" ""

for proj_dir in ${resolved_proj_dirs[@]+"${resolved_proj_dirs[@]}"}; do
  cleanup_antigravity_managed_in_project "$proj_dir"
  cleanup_codex_managed_in_project "$proj_dir"
done

for skills_target_dir in ${resolved_target_dirs[@]+"${resolved_target_dirs[@]}"}; do
  install_skills_into_dir "$skills_target_dir" "false" ""
done

printf 'Skills available at %s\n' "$destination"
