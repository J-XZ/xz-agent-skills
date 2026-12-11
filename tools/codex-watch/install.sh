#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
install_dir="${INSTALL_DIR:-$HOME/.local/bin}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dir)
      [[ $# -ge 2 ]] || { echo "Error: --dir requires a path" >&2; exit 2; }
      install_dir="$2"
      shift 2
      ;;
    -h|--help)
      echo "Usage: $0 [--dir <install_dir>] (default: \$HOME/.local/bin)"
      exit 0
      ;;
    *)
      echo "Error: unknown argument: $1" >&2
      exit 2
      ;;
  esac
done

bash "$script_dir/build.sh"

mkdir -p -- "$install_dir"
install -m 0755 "$script_dir/target/release/codex-watch" "$install_dir/codex-watch"
echo "Installed: $install_dir/codex-watch"

case ":$PATH:" in
  *":$install_dir:"*) ;;
  *) echo "Note: add $install_dir to your PATH to run 'codex-watch' directly." ;;
esac
