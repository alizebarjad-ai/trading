# Elapsed-time-aware M1 return audit

This read-only audit checks whether large M1 close-to-close returns actually occur between adjacent one-minute bars or span a missing-data/session gap. It also inspects five previously flagged timestamps and summarizes adjacent M1 moves.

Run from PowerShell in a working directory with access to the local PostgreSQL database:

```powershell
$uri = "https://raw.githubusercontent.com/alizebarjad-ai/trading/feat/comprehensive-market-data-audit/tools/market_data/audit_m1_return_timing.sql"
$sql = Join-Path $PWD "audit_m1_return_timing.sql"
$out = Join-Path $PWD "market-data-m1-timing-audit.txt"
Invoke-WebRequest -Uri $uri -OutFile $sql
& "C:\Program Files\PostgreSQL\18\bin\psql.exe" -h localhost -p 5432 -U aat -d aat_dev -v ON_ERROR_STOP=1 -o $out -f $sql
if ($LASTEXITCODE -eq 0) { Write-Host "AUDIT COMPLETED: $out" } else { Write-Host "AUDIT FAILED: exit code $LASTEXITCODE" }
```

The report is read-only. It does not update, delete, insert, or alter database objects.

Interpretation:
- `adjacent_1m_bar`: timestamps are exactly one minute apart; the return is a true adjacent-bar M1 close return.
- `gap_between_bars_not_one_minute_return`: the return spans more than one minute and must not be described as a one-minute move.
- The targeted timestamp query uses the database session timezone when interpreting the displayed local date/time values.
- A true adjacent M1 move is still a review candidate, not automatically a bad tick. Check neighboring OHLC bars and corroborating timeframes before quarantining anything.
