# MetaTrader 5 read-only broker specification export

This Windows-only diagnostic attaches to an already-open, logged-in MetaTrader 5
terminal and exports account metadata plus selected symbol specifications. It
does not submit, modify, or cancel orders. It does not log in with credentials.

## Requirements

- Windows with the MetaTrader 5 desktop terminal installed and logged in.
- Python installed on the same Windows machine.
- The MetaTrader5 Python package installed into the Python interpreter used below.

Install:

\`\`\`powershell
py -m pip install MetaTrader5
\`\`\`

Run from the repository root while the Forexer MT5 terminal is open and connected:

\`\`\`powershell
py tools/mt5/export_specs.py --symbols EURUSD,GBPUSD,USDJPY,XAUUSD --output reports/mt5/forexer-mt5-specs.json
\`\`\`

The exporter accepts a unique normalized prefix for broker suffixes. If multiple
candidates exist, it reports ambiguity instead of guessing. Pass exact broker
symbol names with \`--symbols\` to resolve that case.

Optional terminal path:

\`\`\`powershell
py tools/mt5/export_specs.py --terminal-path "C:\Program Files\MetaTrader 5\terminal64.exe" --symbols EURUSD,GBPUSD,USDJPY,XAUUSD --output reports/mt5/forexer-mt5-specs.json
\`\`\`

## Safety and interpretation

- Keep MT5 logged into the intended Forexer account.
- The report masks account login and excludes password, balance, equity, free
  margin, and other account funds.
- Account currency, leverage, margin mode, server, and company are included.
- Symbol contract size, volume bounds/step, tick size/value, currencies,
  calculation/trade/fill modes, stops/freeze levels, swaps, and a current
  bid/ask snapshot are included when exposed by MT5.
- Spread is a live snapshot, not historical spread data.
- MT5 \`symbol_info()\` does not provide a universally reliable commission
  schedule. Commission is reported as unknown, never as zero. Validate it from
  Forexer's written contract terms and/or demo deal history before using it in
  a backtest cost model.
- The tool only reads terminal/account/symbol metadata. It never places trades.
- Review the JSON locally before sharing it. Login is masked, but broker server
  and symbol metadata remain present.

The report is diagnostic input only. It does not update PostgreSQL instrument
metadata or approve a paper/live trading connection.
