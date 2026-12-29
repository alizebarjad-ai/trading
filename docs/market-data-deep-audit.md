# Deep market-data quality audit

This is a read-only follow-up to `audit_quality.sql`. It reports:
- coverage and structural OHLCV validation by venue/symbol/timeframe/source;
- duplicate timestamp identities;
- complete gap-interval counts per series (the detailed gap list is intentionally capped at 1,000);
- largest close-to-close return candidates using broad triage thresholds;
- instrument/source inventory.

## Run on the local PostgreSQL database

From PowerShell, in a writable folder:

```powershell
$uri = "https://raw.githubusercontent.com/alizebarjad-ai/trading/feat/comprehensive-market-data-audit/tools/market_data/audit_deep_quality.sql"
$sql = Join-Path $PWD "audit_deep_quality.sql"
$out = Join-Path $PWD "market-data-deep-audit.txt"
Invoke-WebRequest -Uri $uri -OutFile $sql
& "C:\Program Files\PostgreSQL\18\bin\psql.exe" -h localhost -p 5432 -U aat -d aat_dev -v ON_ERROR_STOP=1 -o $out -f $sql
if ($LASTEXITCODE -eq 0) { Write-Host "AUDIT COMPLETED: $out" } else { Write-Host "AUDIT FAILED: exit code $LASTEXITCODE" }
```

The password is requested interactively by psql. Do not put it in the command or save it in a script.

## Interpretation limits

- Gap intervals are not automatically errors. FX, metals, equities, and crypto have different sessions, holidays, and maintenance windows. The output is a review queue, not a calendar-aware verdict.
- Return thresholds are triage heuristics, not universal market limits. A flagged return can be real; an unflagged return is not proof of correctness.
- This script does not validate historical bid/ask, commission, swaps, slippage, tick volume semantics, or broker contract specifications.
- It does not yet perform cross-timeframe OHLC aggregation reconciliation. That should be a separate controlled check after confirming timeframe alignment and session conventions.
- The script performs SELECT queries only. It does not mutate or quarantine records.
- Window functions over tens of millions of rows can take time and temporary disk space. Run when the local database is not under heavy load.
