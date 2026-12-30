# Forexer estimated-cost research batch

This batch starts the first reproducible H1 research sweep on Forexer data.

## Included markets

- FX: EUR-USD, GBP-USD, USD-JPY (Forexer MT5 history)
- Gold: XAU-USD (Forexer MT5 history)

Yahoo FX bars are not selected. The market context explicitly selects venue `forexer`.

## Cost assumptions

The spread inputs are means from the live-chart spread observations already captured by the read-only Forexer recorder:

| Instrument | Observations | Mean spread |
|---|---:|---:|
| EUR-USD | 163 | 0.9451 bps |
| GBP-USD | 230 | 1.6321 bps |
| USD-JPY | 137 | 0.6211 bps |
| XAU-USD | 472 | 1.5114 bps |

The provisional model adds 0.5 bps commission per side and an estimated slippage term of 0.25 bps base plus 2.5 times the square root of participation (1% reference participation). These are explicit research assumptions, not confirmed Forexer tariff values.

Financing/swap is set to zero only for this initial intraday screening pass. Overnight holding results must not be treated as decision-grade until historical swap values are verified. The live spread sample is a proxy for historical costs, not a reconstructed historical spread series.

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
