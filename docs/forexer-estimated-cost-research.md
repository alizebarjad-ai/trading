# Forexer estimated-cost research batch

This batch starts the first reproducible H1 research sweep on Forexer data.

## Included markets

- FX: EUR-USD, GBP-USD, USD-JPY (Forexer MT5 history)
- Gold: XAU-USD (Forexer MT5 history)

Yahoo FX bars are not selected. The market context explicitly selects venue `forexer`.

## Cost assumptions — temporary user-approved operating assumption (2027-01-02)

The current local read-only spread sample contains:

| Instrument | Observations | Mean spread | Median | p95 | p99 |
|---|---:|---:|---:|---:|---:|
| EUR-USD | 3,817 | 0.9376 bps | 0.9372 | 0.9379 | 0.9379 |
| GBP-USD | 4,602 | 1.6001 bps | 1.5642 | 1.7206 | 1.7984 |
| USD-JPY | 2,730 | 0.6148 bps | 0.6145 | 0.6145 | 0.6146 |
| XAU-USD | 9,369 | 1.4514 bps | 1.3930 | 1.6720 | 1.7829 |

The 20,518 observations span 2026-12-29 14:23:56 to 16:32:13 at the database's stored +03:30 offset (about 2h08m). This is a short captured sample, not a complete historical or session-conditioned spread model.

For current development, the user explicitly approved the following temporary assumption for EUR-USD, GBP-USD, USD-JPY and XAU-USD:

- Commission: 0.
- Swap: 0.
- Broker transaction cost modeled: spread only.

This is an operator-approved modeling assumption, not a broker-verified tariff or proof that historical financing was zero. The local broker cost/spec rows remain `verified=false`; revisit the assumption only if contrary evidence is supplied or the user requests verification.

Slippage and market impact are separate execution costs, not broker commission. They are not represented by this temporary spread-only broker-cost assumption and must not be silently described as zero. Any future research report must state explicitly whether slippage is modeled or omitted.

## Run

From the repository root in PowerShell:

```powershell
py -m uv run --python 3.13 --package aat-strategy-lab python -m aat_strategy_lab research --help
.\tools\strategy_research\run_forexer_h1_research.ps1 -Asset all -Trials 15 -WalkForwardFolds 3
```

The runner executes seven approved strategy families for FX and gold, with deterministic hypotheses, fixed seed, IS/OOS split, parameter optimization, walk-forward, Monte Carlo, stress, sensitivity, and technical validation gates. Each cycle persists its research artifacts and database records. It stops on the first failed cycle and preserves the log.

Outputs are written under `strategies/forexer_research` and `reports/strategy_runs/forexer_research`. The database target is the configured `DATABASE_URL` (normally local `aat_dev`).

## Important

- Gold is explicitly enabled as a strategy-lab asset class and uses its Forexer market-context cost model.
- Each symbol resolves its own per-instrument cost model during execution.
- These are research runs only. No broker connection, order placement, or live-trading permission is used.
- Do not interpret an optimizer winner as profitable until the full batch is complete, the cost sensitivity is reviewed, and all validation gates pass.
