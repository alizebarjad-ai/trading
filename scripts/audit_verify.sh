#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
python -m aat_core.audit verify --full
