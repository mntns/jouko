#!/usr/bin/env bash
# Python owns argument parsing, Nix entry and experiment orchestration.
set -euo pipefail
exec python3 "$(dirname "$(realpath "${BASH_SOURCE[0]}")")/__main__.py" run "$@"
