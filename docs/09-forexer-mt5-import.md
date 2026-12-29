# Forexer MT5 snapshot import

The importer reads the JSON report produced by \`tools/mt5/export_specs.py\`.
It never connects to MT5 and never submits, modifies, or cancels an order.

## Safety and data semantics

- Dry-run is the default. Database writes require the explicit \`--apply\` flag.
- \`DATABASE_URL\` must point to the intended PostgreSQL database.
- The report must be schema version 1, read-only, connected to the expected
  Forexer server, on a USD real account, and contain all four unambiguous
  symbols (EURUSD, GBPUSD, USDJPY, XAUUSD).
- The report must show terminal algo trading disabled and account trade
  permission enabled. This is a read-only metadata import, not an execution
  authorization.
- Existing Yahoo instruments and bars are never updated or reassigned.
- New broker instruments use venue \`forexer\`; canonical symbols are
  EUR-USD, GBP-USD, USD-JPY, and XAU-USD.
- XAU is stored as the canonical base asset and USD as quote. The raw MT5
  \`currency_base\` field (which this Forexer CFD reports as USD) is retained
  unchanged in \`raw_spec\` for audit rather than copied into canonical base_ccy.
- Contract specs and cost snapshots are inserted as unverified. Commission
  remains NULL because MT5 symbol_info does not expose it. Swap values remain
  NULL in the normalized cost columns because the report's swap mode is
  disabled but has not been independently verified against contract terms.
- One spread row per instrument is stored from the tick timestamp. This is a
  point-in-time bid/ask snapshot, not historical spread coverage.
- Instrument min_notional is set to zero because the broker report does not
  provide a reliable minimum-notional rule; minimum volume is stored in
  instrument_specs.
- A transaction-scoped advisory lock serializes importer runs. Instrument
  rows are reused only if their metadata exactly matches; conflicting existing
  rows cause a rollback. Specs/costs use their source-window unique key and
  spread snapshots are deduplicated by instrument/timestamp/bid/ask.
- No account login, password, balance, equity, or other account funds are
  written to PostgreSQL.

## Run

From the repository root in PowerShell, with the report file available:

\`\`\`powershell
$env:DATABASE_URL = "postgresql+psycopg://aat:<password>@localhost:5432/aat_dev"
py -m uv run --python 3.13 --package aat-strategy-lab --with "psycopg[binary]" python tools/mt5/import_specs.py --report reports/mt5/forexer-mt5-specs.json
\`\`\`

The first invocation performs validation and a database-backed dry-run only.
Inspect the planned symbols and row counts. To commit the import, repeat with:

\`\`\`powershell
py -m uv run --python 3.13 --package aat-strategy-lab --with "psycopg[binary]" python tools/mt5/import_specs.py --report reports/mt5/forexer-mt5-specs.json --apply
\`\`\`

Do not put the database password in chat or commit it to a file. Prefer an
existing protected local environment variable or password prompt/credential
store. Clear the shell variable after use if it was set temporarily.

## What this does not establish

The import does not verify commission terms, historical spreads, swap charges,
slippage, margin calculations, or order execution behavior. It does not update
existing Yahoo historical bars, create synthetic Forexer bars, approve paper
trading, or enable live trading. A new snapshot with a later generated_at adds
a new effective-dated spec/cost record while preserving the previous record.
