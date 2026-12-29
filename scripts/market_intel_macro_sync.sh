#!/usr/bin/env bash
set -euo pipefail
cd /opt/aat
uv run --package aat-fred python -m aat_fred sync
uv run --package aat-fred python -m aat_fred calendar
exec uv run --package aat-fred python -m aat_fred cftc
