#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: scripts/install.sh [--special-antigravity] [--dry-run] [--path DIR]... [USER HOST]

Install skills to ${XDG_DATA_HOME:-$HOME/.local/share}/xz-agent-skills/.agents/skills
and optionally copy them into project directories specified by --path.
With --special-antigravity, build the Antigravity plugin (skills + OpenCode MCP) at
${XDG_DATA_HOME:-$HOME/.local/share}/xz-agent-skills/special/antigravity/.agents/plugins/xz-agent-skills.

All project installations always copy real directories (no symlinks). Any existing
symlink at a target path is removed and replaced with a real directory copy.

If USER and HOST are provided as the last two arguments, all operations run remotely
over "ssh USER@HOST" (global install and any --path copies run on the remote host).
Otherwise, installation runs on the local machine.

  --special-antigravity
                Install the Antigravity plugin bundle instead of standard skills.
  --dry-run     Validate inputs and preview planned changes without writing or deleting any files.
  --path DIR    Must be "<project>/.agents/skills" under an existing project directory (repeatable).
                Standard mode copies skills into DIR.
                With --special-antigravity, does NOT install into DIR; instead copies
                the plugin into the sibling "<project>/.agents/plugins/xz-agent-skills" directory
                and cleans up managed skills from DIR.
  -h, --help    Show this help.

Existing versions in the global install directory, existing symlinks, and previously
managed copies at project targets are overwritten automatically. Unmanaged real files
or directories at project targets are never overwritten.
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

antigravity=false
dry_run=false
paths=()
positionals=()
while (($#)); do
  if ((${#positionals[@]} == 0)); then
    case "$1" in
      --special-antigravity) antigravity=true; shift; continue ;;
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

project_raw_dirs=()
for path_dir in ${paths[@]+"${paths[@]}"}; do
  project_raw_dirs+=("$(extract_project_dir_from_skills_path "$path_dir")")
done

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
repo_root="$(cd -- "$script_dir/.." && pwd -P)"
source_dir="$(cd -- "$repo_root/agents/skills" && pwd -P)"
special_root="$repo_root/special/antigravity"
[[ -d "$special_root" ]] && special_root="$(cd -- "$special_root" && pwd -P)"
special_dir="$special_root/agents/skills"
special_plugin_json="$special_root/plugin.json"
special_mcp_script="$special_root/mcp/opencode_mcp.py"
special_wait_script="$special_root/mcp/wait_job.py"
special_render_script="$special_root/render_skill.py"
special_models_local="$special_root/models.local.json"
plugin_name="xz-agent-skills"

if $antigravity; then
  [[ -d "$special_dir" ]] || die "Missing Antigravity skills: $special_dir"
  [[ -f "$special_plugin_json" ]] || die "Missing Antigravity plugin manifest: $special_plugin_json"
  [[ -f "$special_mcp_script" ]] || die "Missing Antigravity MCP server script: $special_mcp_script"
  [[ -f "$special_wait_script" ]] || die "Missing Antigravity event waiter script: $special_wait_script"
  [[ -f "$special_render_script" ]] || die "Missing Antigravity skill renderer script: $special_render_script"
fi

shopt -s nullglob
sources=("$source_dir"/*)
((${#sources[@]})) || die "No skills found in $source_dir"
for source in "${sources[@]}"; do
  name="${source##*/}"
  [[ -d "$source" && ! -L "$source" && -f "$source/SKILL.md" ]] || die "Invalid skill directory: $source"
  [[ "$name" =~ ^[a-z0-9]+(-[a-z0-9]+)*$ && ${#name} -le 64 ]] || die "Invalid skill name: $name"
  definition="$source/SKILL.md"
  if $antigravity && [[ -f "$special_dir/$name/SKILL.md" ]]; then definition="$special_dir/$name/SKILL.md"; fi
  declared="$(awk 'NR == 1 { if ($0 != "---") exit; next } /^---$/ { exit } sub(/^name:[ \t]*/, "") { print; exit }' "$definition")"
  [[ "$declared" == "$name" ]] || die "Frontmatter name '$declared' does not match directory: $source"
done

if $antigravity; then
  for override in "$special_dir"/*; do
    oname="${override##*/}"
    [[ -d "$override" && ! -L "$override" ]] || die "Invalid Antigravity override skill directory: $override"
    has_full=false
    has_overlay=false
    [[ -f "$override/SKILL.md" ]] && has_full=true
    [[ -f "$override/SKILL.overlay.json" ]] && has_overlay=true
    if $has_full && $has_overlay; then
      die "Antigravity override cannot contain both SKILL.md and SKILL.overlay.json: $override"
    fi
    if ! $has_full && ! $has_overlay; then
      die "Invalid Antigravity override skill directory (missing SKILL.md or SKILL.overlay.json): $override"
    fi
    [[ -d "$source_dir/$oname" ]] || die "Antigravity override has no matching base skill: $override"
    if $has_overlay && command -v python3 >/dev/null 2>&1; then
      python3 "$special_render_script" "$source_dir/$oname/SKILL.md" "$override/SKILL.overlay.json" --check-name "$oname" \
        || die "Invalid Antigravity overlay: $override/SKILL.overlay.json"
    fi
  done
fi

if [[ -n "$remote_user" ]]; then
  command -v ssh >/dev/null 2>&1 || die "ssh is required for remote installation"
  command -v tar >/dev/null 2>&1 || die "tar is required for remote installation"

  remote_args=()
  $antigravity && remote_args+=(--special-antigravity)
  $dry_run && remote_args+=(--dry-run)
  for path_dir in ${paths[@]+"${paths[@]}"}; do
    remote_args+=(--path "$path_dir")
  done

  quoted_args=''
  for arg in ${remote_args[@]+"${remote_args[@]}"}; do
    printf -v quoted_args '%s %q' "$quoted_args" "$arg"
  done

  tar_paths=(scripts/install.sh agents/skills)
  $antigravity && tar_paths+=(special/antigravity)

  remote_cmd="set -euo pipefail; tmp=\$(mktemp -d); trap 'rm -rf -- \"\$tmp\"' EXIT; tar -xf - -C \"\$tmp\"; bash \"\$tmp/scripts/install.sh\"${quoted_args}"
  COPYFILE_DISABLE=1 tar -cf - -C "$repo_root" "${tar_paths[@]}" | ssh -- "${remote_user}@${remote_host}" "bash -lc $(printf '%q' "$remote_cmd")"
  exit 0
fi

resolve_dir_maybe_create() {
  local dir="$1"
  if ! $dry_run; then mkdir -p -- "$dir"; fi
  if [[ -d "$dir" ]]; then cd -- "$dir" && pwd -P; else printf '%s' "$dir"; fi
}

base_prefix="$(resolve_dir_maybe_create "${XDG_DATA_HOME:-${HOME:?HOME is required}/.local/share}/xz-agent-skills")"
prefix="$base_prefix"
if $antigravity; then
  command -v python3 >/dev/null 2>&1 || die "python3 is required for --special-antigravity"
  prefix="$base_prefix/special/antigravity"
fi
prefix="$(resolve_dir_maybe_create "$prefix")"

if $antigravity; then
  destination="$prefix/.agents/plugins"
else
  destination="$prefix/.agents/skills"
fi
case "$destination/" in "$source_dir/"*|"$special_root/"*) die "Installation must be outside the source skills directories" ;; esac
destination="$(resolve_dir_maybe_create "$destination")"
case "$destination/" in "$source_dir/"*|"$special_root/"*) die "Installation resolves into a source skills directory" ;; esac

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

resolved_proj_dirs=()
resolved_target_dirs=()
for proj_raw in ${project_raw_dirs[@]+"${project_raw_dirs[@]}"}; do
  [[ -d "$proj_raw" ]] || die "Project directory does not exist: $proj_raw"
  proj_dir="$(cd -- "$proj_raw" && pwd -P)"
  [[ "$proj_dir" != "/" ]] || die "Project directory cannot be '/': $proj_raw"
  if $antigravity; then
    target_dir="$(resolve_dir_maybe_create "$proj_dir/.agents/plugins")"
    case "$target_dir/" in
      "$source_dir/"*|"$special_root/"*|"$destination/"*) die "Target directory must be outside source and global plugins: $target_dir" ;;
    esac
    proj_plugin="$target_dir/$plugin_name"
    if [[ -e "$proj_plugin" && ! -L "$proj_plugin" ]] && ! is_managed_plugin_entry "$proj_plugin"; then
      die "Unmanaged destination: $proj_plugin"
    fi
  else
    target_dir="$(resolve_dir_maybe_create "$proj_dir/.agents/skills")"
    case "$target_dir/" in
      "$source_dir/"*|"$special_root/"*|"$destination/"*) die "Target directory must be outside source and global skills: $target_dir" ;;
    esac
    for source in "${sources[@]}"; do
      target="$target_dir/${source##*/}"
      if [[ -e "$target" && ! -L "$target" ]] && ! is_managed_skill_entry "$target"; then
        die "Unmanaged destination: $target"
      fi
    done
  fi
  resolved_proj_dirs+=("$proj_dir")
  resolved_target_dirs+=("$target_dir")
done

if $dry_run; then
  if $antigravity; then
    printf '[dry-run] Would install/update global plugin: %s\n' "$destination/$plugin_name"
    for proj_dir in ${resolved_proj_dirs[@]+"${resolved_proj_dirs[@]}"}; do
      old_skills_dir="$proj_dir/.agents/skills"
      if [[ -d "$old_skills_dir" ]]; then
        for old_entry in "$old_skills_dir"/*; do
          is_managed_skill_entry "$old_entry" && printf '[dry-run] Would remove old managed skill: %s\n' "$old_entry"
        done
      fi
      printf '[dry-run] Would install/update project plugin: %s\n' "$proj_dir/.agents/plugins/$plugin_name"
      proj_models="$proj_dir/.agents/xz-agent-skills-models.json"
      if [[ -f "$proj_models" ]]; then
        printf '[dry-run] Would preserve project models config: %s\n' "$proj_models"
      elif [[ -f "$special_models_local" ]]; then
        printf '[dry-run] Would initialize project models config: %s\n' "$proj_models"
      else
        printf '[dry-run] Note: would remind to create %s\n' "$proj_models"
      fi
    done
  else
    printf '[dry-run] Would install/update %d global skills into: %s\n' "${#sources[@]}" "$destination"
    for proj_dir in ${resolved_proj_dirs[@]+"${resolved_proj_dirs[@]}"}; do
      old_plugin_entry="$proj_dir/.agents/plugins/$plugin_name"
      is_managed_plugin_entry "$old_plugin_entry" && printf '[dry-run] Would remove old managed plugin: %s\n' "$old_plugin_entry"
      printf '[dry-run] Would install/update %d project skills into: %s\n' "${#sources[@]}" "$proj_dir/.agents/skills"
    done
  fi
  exit 0
fi

lock="$prefix/.install-lock"
mkdir -- "$lock" 2>/dev/null || die "Installation locked: $lock (if interrupted, verify no installer is running before removing it)"
stages=()
cleanup() {
  local s
  for s in ${stages[@]+"${stages[@]}"}; do
    [[ -n "$s" && -d "$s" ]] && rm -rf -- "$s"
  done
  rmdir -- "$lock" 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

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

if $antigravity; then
  python_bin="$(command -v python3)"
  opencode_bin="$(command -v opencode || true)"
  if [[ -z "$opencode_bin" ]]; then
    for candidate in \
      "$HOME/.opencode/bin/opencode" \
      "$HOME/.local/bin/opencode" \
      "$HOME/.bun/bin/opencode" \
      "/opt/homebrew/bin/opencode" \
      "/usr/local/bin/opencode"; do
      if [[ -x "$candidate" ]]; then opencode_bin="$candidate"; break; fi
    done
  fi

  build_plugin_into() {
    local stage_plugin="$1" final_plugin="$2" src sname extra
    mkdir -p -- "$stage_plugin/skills" "$stage_plugin/mcp"
    cp -- "$special_plugin_json" "$stage_plugin/plugin.json"
    cp -- "$special_mcp_script" "$stage_plugin/mcp/opencode_mcp.py"
    cp -- "$special_wait_script" "$stage_plugin/mcp/wait_job.py"
    chmod +x "$stage_plugin/mcp/opencode_mcp.py" "$stage_plugin/mcp/wait_job.py"
    for src in "${sources[@]}"; do
      sname="${src##*/}"
      mkdir -- "$stage_plugin/skills/$sname"
      cp -R -- "$src/." "$stage_plugin/skills/$sname/"
      if [[ -d "$special_dir/$sname" ]]; then
        for extra in "$special_dir/$sname"/*; do
          [[ -e "$extra" && "${extra##*/}" != "SKILL.overlay.json" ]] || continue
          cp -R -- "$extra" "$stage_plugin/skills/$sname/"
        done
        if [[ -f "$special_dir/$sname/SKILL.overlay.json" ]]; then
          "$python_bin" "$special_render_script" \
            "$src/SKILL.md" \
            "$special_dir/$sname/SKILL.overlay.json" \
            --check-name "$sname" \
            --output "$stage_plugin/skills/$sname/SKILL.md"
        fi
      fi
    done
    "$python_bin" - "$stage_plugin/mcp_config.json" "$python_bin" "$final_plugin/mcp/opencode_mcp.py" "$opencode_bin" <<'PY'
import json, sys
out_path, python_bin, script_path, opencode_bin = sys.argv[1:5]
args = [script_path] + (["--opencode-bin", opencode_bin] if opencode_bin else [])
config = {"mcpServers": {"xz-agent-skills-opencode": {"command": python_bin, "args": args}}}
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
  done

  for plugins_target_dir in ${resolved_target_dirs[@]+"${resolved_target_dirs[@]}"}; do
    install_plugin_at "$plugins_target_dir" "false" "false"
  done

  for proj_dir in ${resolved_proj_dirs[@]+"${resolved_proj_dirs[@]}"}; do
    proj_models="$proj_dir/.agents/xz-agent-skills-models.json"
    if [[ -f "$proj_models" ]]; then
      printf 'Preserved project models config: %s\n' "$proj_models"
    elif [[ -f "$special_models_local" ]]; then
      cp -- "$special_models_local" "$proj_models"
      printf 'Initialized project models config: %s\n' "$proj_models"
    else
      printf 'Note: create %s (see special/antigravity/models.example.json) to configure default models\n' "$proj_models"
    fi
  done

  printf 'Plugin available at %s\n' "$destination/$plugin_name"
  exit 0
fi

install_skills_into_dir() {
  local target_dir="$1" allow_unmanaged="$2" local_stage src name target
  new_stage_in "$target_dir"
  local_stage="$STAGE_DIR"

  for src in "${sources[@]}"; do
    name="${src##*/}"
    mkdir -- "$local_stage/$name"
    cp -R -- "$src/." "$local_stage/$name/"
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

install_skills_into_dir "$destination" "true"

for proj_dir in ${resolved_proj_dirs[@]+"${resolved_proj_dirs[@]}"}; do
  old_plugin_entry="$proj_dir/.agents/plugins/$plugin_name"
  if is_managed_plugin_entry "$old_plugin_entry"; then
    rm -rf -- "$old_plugin_entry"
    printf 'Removed old plugin: %s\n' "$old_plugin_entry"
    rmdir -- "$proj_dir/.agents/plugins" 2>/dev/null || true
  fi
done

for skills_target_dir in ${resolved_target_dirs[@]+"${resolved_target_dirs[@]}"}; do
  install_skills_into_dir "$skills_target_dir" "false"
done

printf 'Skills available at %s\n' "$destination"
