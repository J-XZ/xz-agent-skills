#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PATH="$PATH:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin"

if ! command -v cargo >/dev/null 2>&1; then
  echo "Error: cargo not found in PATH (install Rust via https://rustup.rs)" >&2
  exit 1
fi

cargo build --release --manifest-path "$script_dir/Cargo.toml"
echo "Built: $script_dir/target/release/codex-watch"
