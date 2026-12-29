#!/usr/bin/env bash
set -euo pipefail
cd /opt/aat
exec uv run --package aat-news python -m aat_news sync --symbols "BTC-USD,ETH-USD,EUR-USD,GBP-USD,USD-JPY,XAU-USD"
