# Trade Outcome Attribution and Advisory Learning Loop

**Implementation:** `libs/ml/src/aat_ml/trade_learning.py`  
**Migration:** `0038_trade_outcome_learning`  
**Public entry point:** `aat_ml.run_trade_learning_cycle`

## End-to-end lineage

1. An entry decision may carry `meta_training_row_id` and an optional `meta_inference_id` in its structured signal. The execution service validates the exact instrument and decision timestamp; if an inference ID is supplied, it must be an available inference for that exact training row.
2. Every fill is linked immutably to its exact position in `trading.position_fill_links` with an `entry` or `exit` role. The first entry fill also stores `entry_decision_id`. Every exit/reduce/flatten intent must identify the exact position; the execution service verifies account, instrument, strategy, open state and closing side before persisting the decision. Protective stop fills are linked to the position even when they reuse the original entry decision.
3. Each fill stores its venue fill ID, execution price, quantity, fee amount/currency, whether the fee was actually reported, fill time and local receipt time. Adapters that do not report a fee are not silently treated as zero-fee. Paper-generated fees are explicitly reported by the simulator.
4. Commission, swap, funding, borrow and other position costs are appended to `trading.position_cost_events`. Separate immutable `commission` and `financing` coverage records must prove complete coverage for the entire holding period, or explicitly certify `not_applicable`. An unverified user assumption is not coverage evidence.
5. For a fully closed position, `attribute_closed_position` reconstructs entry/exit VWAPs, contract-sized gross PnL, all reported fees, verified financing and net return from the immutable fill/cost ledger. It refuses to attribute an account with unresolved reconciliation issues, mismatched entry/exit quantities, interleaved entry/exit fills or missing position-fill links. A position containing multiple entry decisions can still contribute a fully costed strategy outcome, but it is deliberately not labelled against just the first MetaTrainingRow.
6. Only a fully scoped outcome with all fill fees reported in quote currency, verified financing coverage, and a valid policy horizon becomes an eligible Meta label. Actual fill/fee observations may arrive after their event time, but must have been received no later than the immutable label creation timestamp. This avoids pretending that delayed execution data was known earlier.
7. Eligible outcomes feed chronological, instrument-and-strategy-scoped performance drift monitoring. Fewer than 20 outcomes in either comparison window is explicitly `insufficient_data`. Drift results create append-only advisory proposals. A high-severity report may propose an inactive candidate; no model training, activation, signal override or order action is triggered.

## Public workflow

```python
from decimal import Decimal
from aat_ml.meta_labels import MetaOutcomePolicy
from aat_ml.trade_learning import run_trade_learning_cycle

report = run_trade_learning_cycle(
    engine,
    position_ids=closed_position_ids,
    policy=MetaOutcomePolicy(
        name="realized-trade-success",
        version=1,
        horizon_seconds=86_400,
        success_threshold=Decimal("0"),
    ),
    instrument_id=instrument_id,
    strategy_id=strategy_id,
    as_of=evaluation_time,  # timezone-aware evaluation cutoff after the trades have closed
)

# Inspect immutable attribution results and the advisory proposal.
report.attributions
report.proposal
```

The function is an explicit operator-invoked workflow. It does not collect data, perform backtests, train a model, promote a candidate, activate Paper/Live execution or place orders. The existing `train_meta_learner_candidate` remains a separate explicit training action and always stores an inactive candidate.

## Recording verified cost evidence

A source adapter or an operator reconciliation can append a commission or financing event. Its source reference must bind the exact event, instrument, venue, amount, currency, component, observation time, receipt time and SHA-256 data version:

```python
record_position_cost_event(
    engine,
    position_id=position_id,
    component="commission",  # or swap/funding/borrow/other
    amount=Decimal("[reported amount]"),
    currency="[quote currency]",
    occurred_at=event_time,
    received_at=receipt_time,
    source="[broker statement or venue ledger]",
    source_event_id="[immutable source event id]",
    source_data_version="[64-character lowercase sha256]",
    verified=True,
    source_ref={
        "source": "[same source]",
        "observation_id": "[same immutable source event id]",
        "instrument_id": str(instrument_id),
        "venue": "[canonical venue]",
        "data_version": "[same sha256]",
        "observed_at": event_time.isoformat(),
        "received_at": receipt_time.isoformat(),
        "unit": "currency_amount",
        "currency": "[quote currency]",
        "value": "[reported amount]",
        "component": "commission",
    },
)
```

The coverage record uses `unit="coverage_period"` and must independently bind `component`, `status`, `verified`, `coverage_start`, `coverage_end`, `observation_id`, `data_version`, `observed_at` and `received_at`. Only a verified `complete` or `not_applicable` record covering the entire position lifetime can establish cost completeness. Partial/unknown coverage remains non-eligible.

## Cost and data rules

- Missing fill fee reports remain unknown even if the database's legacy numeric fee column contains its historical default zero. They can be reconciled only through a verified full-period commission coverage record and a sourced commission event ledger (or verified `not_applicable` evidence).
- Fees and financing are included only when their currency matches the instrument quote currency. No implicit FX conversion or USD/USDT parity is assumed.
- Financing must have a verified full-period coverage record. A verified `not_applicable` record is the only supported way to establish that financing is not relevant for a position. Commission coverage follows the same rule when fill-level fee reporting is incomplete.
- The provisional Forexer commission=0/swap=0 assumption is not a verified broker observation and therefore cannot qualify a trade label.
- Actual fill prices already define realized entry/exit execution prices; weighted fill slippage is retained as a separate execution-quality metric and is not subtracted a second time.
- Historical fills receive `fee_reported=false` by migration default. They cannot become training-eligible until their fee provenance is independently reconciled.
- Old positions without `position_fill_links` or `entry_decision_id` remain blocked/not-linked rather than being guessed from symbol and time. Positions with multiple entry decisions or outcomes beyond the Meta label horizon are retained for strategy outcome monitoring but are not assigned a misleading single Meta label.

## Persistence and idempotency

- Position cost events and coverage are append-only and idempotent by venue source event or evidence hash.
- Trade attributions are append-only and idempotent by `position_id + source_data_version + policy_name + policy_version`. A later verified cost-coverage revision creates a new attribution revision; drift monitoring uses only the latest revision per position.
- Meta labels retain their policy name/version/hash and unique row/policy key. Label provenance is revalidated against the time the label was recorded, not incorrectly against the original decision timestamp.
- Drift proposals are append-only and idempotent by evidence hash.

## Operational status and gates

Migration 0038 is code only until separately applied to a user database after revision inspection, a valid backup and explicit approval. This change does not apply migrations to local PostgreSQL or Neon. No Paper history was processed and no MetaLearner training or walk-forward run was executed. Live remains disabled.
