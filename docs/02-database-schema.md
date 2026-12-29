# ۰۲ — معماری دیتابیس و جداول

پایگاه داده: PostgreSQL 16+ + TimescaleDB 2.x. همهٔ زمان‌ها `TIMESTAMPTZ` در UTC. همهٔ شناسه‌ها `UUID` (UUIDv7 برای ترتیب زمانی). قیمت‌ها `NUMERIC(20,8)`.

## ۱. اسکیماها

| اسکیما | مالک نوشتن | محتوا |
|---|---|---|
| `core` | api, workers | سرمایه‌گذار، پرتفوی، حساب، کاربر، نقش، سیاست ریسک، تنظیمات |
| `market_data` | data workers | ابزارها، کندل‌ها، اسنپ‌شات‌ها، متادیتای نسخهٔ داده |
| `feature_store` | ml workers | ویژگی‌های نسخه‌دار مصرف مدل |
| `intel` | intelligence | اجرای ایجنت‌ها، خروجی ساختاریافته، اخبار، تحلیل رویداد |
| `strategy` | strategy_lab, workers | استراتژی، نسخه، پارامتر، بک‌تست، اعتبارسنجی، استقرار |
| `trading` | execution | تصمیم، سفارش، رویداد سفارش، fill، پوزیشن |
| `risk` | risk_kernel | سیاست فعال، تصمیم ریسک، وضعیت روزانه، kill switch |
| `audit` | همه (append-only) | زنجیرهٔ رویدادهای حسابرسی |
| `ops` | همه | migration، ingest run، هشدارها، وضعیت سرویس |

مالکیت نوشتن با GRANT نقش‌های PostgreSQL اعمال می‌شود. مثلاً نقش `aat_risk` فقط روی `risk` می‌نویسد و روی `trading` فقط SELECT دارد. API هیچ‌گاه به‌جای `risk_kernel` در `risk` نمی‌نویسد.

## ۲. اسکیمای `core`

```sql
CREATE TABLE core.investors (
  investor_id      UUID PRIMARY KEY,
  kind             TEXT NOT NULL CHECK (kind IN ('self','third_party')),
  display_name     TEXT NOT NULL,
  country          TEXT NOT NULL,               -- ISO 3166-1 alpha-2
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  kyc_status       TEXT NOT NULL DEFAULT 'not_required'
                   CHECK (kyc_status IN ('not_required','pending','verified','rejected')),
  is_active        BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE core.portfolios (
  portfolio_id     UUID PRIMARY KEY,
  investor_id      UUID NOT NULL REFERENCES core.investors,
  name             TEXT NOT NULL,
  base_currency    TEXT NOT NULL DEFAULT 'USD',
  mode             TEXT NOT NULL CHECK (mode IN ('backtest','paper','live')),
  status           TEXT NOT NULL CHECK (status IN ('draft','active','suspended','closed')),
  legal_activation BOOLEAN NOT NULL DEFAULT FALSE,   -- برای third_party در live باید TRUE شود
  legal_activation_ref TEXT,                          -- شمارهٔ مجوز/مستند حقوقی
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE core.accounts (                          -- حساب واقعی نزد بروکر/صرافی
  account_id       UUID PRIMARY KEY,
  portfolio_id     UUID NOT NULL REFERENCES core.portfolios,
  venue            TEXT NOT NULL,                     -- ibkr, alpaca, kraken, oanda...
  venue_account_ref TEXT NOT NULL,
  asset_classes    TEXT[] NOT NULL,                   -- {forex,equity,crypto,gold}
  base_currency    TEXT NOT NULL,
  credentials_ref  TEXT NOT NULL,                     -- مسیر Vault؛ کلید اینجا ذخیره نمی‌شود
  status           TEXT NOT NULL CHECK (status IN ('enabled','disabled','read_only')),
  UNIQUE (venue, venue_account_ref)
);

CREATE TABLE core.risk_policies (                     -- نسخه‌دار و فقط افزایشی
  policy_id        UUID PRIMARY KEY,
  portfolio_id     UUID REFERENCES core.portfolios,   -- NULL = پیش‌فرض سراسری
  version          INTEGER NOT NULL,
  effective_from   TIMESTAMPTZ NOT NULL,
  params           JSONB NOT NULL,                    -- ساختار در سند ۰۶
  approved_by      TEXT NOT NULL,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (portfolio_id, version)
);

CREATE TABLE core.users ( user_id UUID PRIMARY KEY, email CITEXT UNIQUE, mfa_enabled BOOLEAN NOT NULL DEFAULT TRUE, created_at TIMESTAMPTZ NOT NULL DEFAULT now() );
CREATE TABLE core.role_bindings ( user_id UUID, role TEXT CHECK (role IN ('viewer','trader','risk_admin','compliance','admin')), scope_portfolio UUID NULL, PRIMARY KEY (user_id, role, scope_portfolio) );
```

## ۳. اسکیمای `market_data`

```sql
CREATE TABLE market_data.instruments (
  instrument_id    UUID PRIMARY KEY,
  symbol           TEXT NOT NULL,             -- EURUSD, AAPL, BTC-USD
  asset_class      TEXT NOT NULL CHECK (asset_class IN ('forex','equity','etf','crypto','gold')),
  venue            TEXT NOT NULL,
  base_ccy         TEXT, quote_ccy TEXT,
  contract_size    NUMERIC(20,8) NOT NULL DEFAULT 1,   -- ValuePerUnit در فرمول حجم
  tick_size        NUMERIC(20,8) NOT NULL,
  lot_step         NUMERIC(20,8) NOT NULL DEFAULT 0.00001,
  min_notional     NUMERIC(20,8) NOT NULL DEFAULT 0,
  tradable         BOOLEAN NOT NULL DEFAULT TRUE,
  UNIQUE (symbol, venue)
);

-- کندل‌های OHLCV: hypertable با پارتیشن روزانه
CREATE TABLE market_data.bars (
  instrument_id    UUID NOT NULL REFERENCES market_data.instruments,
  timeframe        TEXT NOT NULL,              -- 5m,15m,1h,4h,1d
  ts               TIMESTAMPTZ NOT NULL,       -- زمان بسته شدن کندل (UTC)
  open NUMERIC(20,8) NOT NULL, high NUMERIC(20,8) NOT NULL,
  low  NUMERIC(20,8) NOT NULL, close NUMERIC(20,8) NOT NULL,
  volume NUMERIC(24,8),
  source           TEXT NOT NULL,
  ingest_run_id    UUID NOT NULL,
  PRIMARY KEY (instrument_id, timeframe, ts)
);
SELECT create_hypertable('market_data.bars','ts', chunk_time_interval => INTERVAL '7 days');

CREATE TABLE market_data.ingest_runs (
  ingest_run_id    UUID PRIMARY KEY,
  dataset          TEXT NOT NULL,              -- bars:EURUSD:1h, news:reuters...
  source           TEXT NOT NULL,
  started_at       TIMESTAMPTZ NOT NULL,
  finished_at      TIMESTAMPTZ,
  rows_written     BIGINT,
  data_version     TEXT NOT NULL,              -- هش محتوای نرمال‌شده
  status           TEXT NOT NULL CHECK (status IN ('running','success','failed','partial')),
  notes            TEXT
);

-- داده‌هایی که زمان انتشارشان با زمان مشاهده متفاوت است (بنیادی، کلان، اخبار)
CREATE TABLE market_data.releases (
  release_id       UUID PRIMARY KEY,
  instrument_id    UUID,                        -- NULL = کلان عمومی
  kind             TEXT NOT NULL,              -- earnings, cpi, fomc, sec_filing...
  published_at     TIMESTAMPTZ NOT NULL,       -- زمان واقعی انتشار (قابل استناد در بک‌تست)
  received_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
  source           TEXT NOT NULL, source_url TEXT,
  payload          JSONB NOT NULL,
  content_hash     TEXT NOT NULL
);
CREATE INDEX ON market_data.releases (published_at);
```

قانون ضد نشت اطلاعات (Look-ahead): هر query بک‌تست باید `WHERE published_at <= :as_of AND received_at <= :as_of` داشته باشد. لایهٔ دسترسی داده (سند ۰۱) این شرط را اجباری می‌کند؛ تست `tests/integration/test_no_lookahead.py` با دادهٔ مصنوعی آیندهٔ مسموم بررسی می‌کند که نتیجه تغییر نکند.

کلاس `gold` برای نمادهایی مانند `XAU-USD` با کلاس موجود در Execution Registry یکسان است. ثبت این کلاس در دیتابیس به‌تنهایی به معنای فعال بودن تولید یا بک‌تست طلا نیست؛ این مسیرها تا زمان تعریف و اعتبارسنجی مدل هزینهٔ اختصاصی طلا باید fail-closed باقی بمانند.

## ۴. اسکیمای `feature_store`

```sql
CREATE TABLE feature_store.feature_sets (
  feature_set_id   UUID PRIMARY KEY,
  name             TEXT NOT NULL, version INTEGER NOT NULL,
  definition_hash  TEXT NOT NULL,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (name, version)
);
CREATE TABLE feature_store.feature_values (
  feature_set_id   UUID NOT NULL REFERENCES feature_store.feature_sets,
  instrument_id    UUID NOT NULL,
  ts               TIMESTAMPTZ NOT NULL,
  as_of            TIMESTAMPTZ NOT NULL,        -- زمان دانستن مقدار
  values           JSONB NOT NULL,
  PRIMARY KEY (feature_set_id, instrument_id, ts)
);
SELECT create_hypertable('feature_store.feature_values','ts', chunk_time_interval => INTERVAL '30 days');
```

## ۵. اسکیمای `intel`

```sql
CREATE TABLE intel.news_items (
  news_id          UUID PRIMARY KEY,
  source           TEXT NOT NULL, source_url TEXT,
  title            TEXT NOT NULL, body TEXT,
  published_at     TIMESTAMPTZ NOT NULL,
  received_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
  content_hash     TEXT NOT NULL UNIQUE,       -- حذف تکراری
  language         TEXT,
  trust_score      NUMERIC(4,3) NOT NULL CHECK (trust_score BETWEEN 0 AND 1)
);
CREATE TABLE intel.news_analysis (
  news_id          UUID PRIMARY KEY REFERENCES intel.news_items,
  importance       NUMERIC(4,3) NOT NULL,
  instruments      TEXT[] NOT NULL,
  topics           TEXT[] NOT NULL,
  sentiment        NUMERIC(5,4) NOT NULL,      -- [-1,1]
  impact_horizon   TEXT NOT NULL,              -- intraday, days, weeks
  contradictions   UUID[],                     -- news_id های متناقض
  model_ref        TEXT NOT NULL,              -- finbert:v1 + llm:<provider-agnostic id>
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE intel.event_impact_stats (        -- Event Impact Learning
  event_class      TEXT NOT NULL,              -- rate_hike, cpi_above_forecast, earnings_beat...
  instrument_id    UUID NOT NULL,
  horizon          TEXT NOT NULL,
  sample_size      INTEGER NOT NULL,
  mean_return      NUMERIC(10,6) NOT NULL,
  stdev_return     NUMERIC(10,6) NOT NULL,
  hit_rate         NUMERIC(4,3) NOT NULL,
  computed_at      TIMESTAMPTZ NOT NULL,
  PRIMARY KEY (event_class, instrument_id, horizon)
);
CREATE TABLE intel.agent_runs (
  run_id           UUID PRIMARY KEY,
  agent            TEXT NOT NULL,              -- technical_agent, macro_agent...
  graph_run_id     UUID NOT NULL,
  as_of            TIMESTAMPTZ NOT NULL,
  input_refs       JSONB NOT NULL,             -- data_version ها و release_id های مصرف‌شده
  output           JSONB NOT NULL,             -- مطابق schema سند ۰۴
  schema_version   TEXT NOT NULL,
  model_ref        TEXT,
  status           TEXT NOT NULL CHECK (status IN ('ok','degraded','failed')),
  latency_ms       INTEGER, token_cost NUMERIC(12,6),
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

متن خام خارجی (خبر، صفحهٔ وب، گزارش) فقط در ستون‌های داده ذخیره می‌شود و هرگز به‌عنوان دستور به ایجنت داده نمی‌شود؛ در پرامپت داخل بلوک `<<<UNTRUSTED_DATA>>>` قرار می‌گیرد (سند ۰۴، بخش ۷).

## ۶. اسکیمای `strategy`

```sql
CREATE TABLE strategy.strategies (
  strategy_id      UUID PRIMARY KEY,
  name             TEXT NOT NULL,
  family           TEXT NOT NULL CHECK (family IN
                   ('trend_following','momentum','mean_reversion','breakout',
                    'stat_arb','volatility','event_driven','cross_asset','multi_timeframe')),
  asset_class      TEXT NOT NULL CHECK (asset_class IN ('forex','equity','crypto','gold')),
  origin           TEXT NOT NULL CHECK (origin IN ('human','generated')),
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE strategy.strategy_versions (
  strategy_id      UUID NOT NULL REFERENCES strategy.strategies,
  version          INTEGER NOT NULL,
  code_hash        TEXT NOT NULL,
  entrypoint       TEXT NOT NULL,              -- strategy.py:TradingStrategy
  params_schema    JSONB NOT NULL,             -- JSON Schema
  manifest         JSONB NOT NULL,
  status           TEXT NOT NULL CHECK (status IN
                   ('draft','hypothesis','coded','backtested','optimized',
                    'validated','paper','live_candidate','live','suspended','retired')),
  parent_version   INTEGER,                    -- برای بازگشت و شجره‌نامه
  created_by       TEXT NOT NULL,              -- learning_agent یا کاربر
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (strategy_id, version)
);
CREATE TABLE strategy.backtest_runs (
  run_id           UUID PRIMARY KEY,
  strategy_id UUID NOT NULL, version INTEGER NOT NULL,
  universe         TEXT[] NOT NULL, timeframes TEXT[] NOT NULL,
  period_start TIMESTAMPTZ NOT NULL, period_end TIMESTAMPTZ NOT NULL,
  data_version     TEXT NOT NULL,
  cost_model       JSONB NOT NULL,             -- اسپرد، کمیسیون، slippage، funding
  params           JSONB NOT NULL,
  metrics          JSONB NOT NULL,             -- CAGR، Sharpe، ... (سند ۰۷)
  equity_curve_ref TEXT NOT NULL,              -- مسیر Parquet در object store
  is_oos           BOOLEAN NOT NULL DEFAULT FALSE,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE strategy.validation_reports (
  report_id        UUID PRIMARY KEY,
  strategy_id UUID NOT NULL, version INTEGER NOT NULL,
  kind             TEXT NOT NULL CHECK (kind IN
                   ('walk_forward','monte_carlo','stress','sensitivity',
                    'survivorship','tail_risk','combined')),
  input_runs       UUID[] NOT NULL,
  result           JSONB NOT NULL,             -- خروجی هر دروازه G1..G12
  passed           BOOLEAN NOT NULL,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE strategy.deployments (
  deployment_id    UUID PRIMARY KEY,
  strategy_id UUID NOT NULL, version INTEGER NOT NULL,
  portfolio_id     UUID NOT NULL REFERENCES core.portfolios,
  mode             TEXT NOT NULL CHECK (mode IN ('paper','live')),
  params           JSONB NOT NULL,
  capital_alloc    NUMERIC(20,8),
  status           TEXT NOT NULL CHECK (status IN ('pending','active','paused','retired')),
  activated_by     TEXT NOT NULL,
  activated_at     TIMESTAMPTZ, retired_at TIMESTAMPTZ
);
```

## ۷. اسکیمای `trading`

```sql
CREATE TABLE trading.decisions (                 -- TradeIntent پس از تأیید ریسک
  decision_id      UUID PRIMARY KEY,
  strategy_id UUID NOT NULL, strategy_version INTEGER NOT NULL,
  portfolio_id     UUID NOT NULL,
  instrument_id    UUID NOT NULL,
  side             TEXT NOT NULL CHECK (side IN ('buy','sell')),
  intent_type      TEXT NOT NULL CHECK (intent_type IN ('entry','exit','reduce','flatten')),
  signal_bar_ts    TIMESTAMPTZ NOT NULL,
  idempotency_key  TEXT NOT NULL UNIQUE,
  signal           JSONB NOT NULL,               -- ورودی: خروجی ایجنت/استراتژی
  risk_decision_id UUID NOT NULL,
  quantity         NUMERIC(24,8),                -- پس از حجم‌دهی ریسک
  entry_ref_price  NUMERIC(20,8), stop_price NUMERIC(20,8), take_profit NUMERIC(20,8),
  as_of            TIMESTAMPTZ NOT NULL,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE trading.orders (
  order_id         UUID PRIMARY KEY,
  decision_id      UUID NOT NULL REFERENCES trading.decisions,
  account_id       UUID NOT NULL,
  venue_order_id   TEXT,                         -- شناسهٔ بروکر، پس از ارسال
  symbol           TEXT NOT NULL,
  side             TEXT NOT NULL CHECK (side IN ('buy','sell')),
  order_type       TEXT NOT NULL CHECK (order_type IN ('market','limit','stop','stop_limit')),
  quantity         NUMERIC(24,8) NOT NULL,
  filled_quantity  NUMERIC(24,8) NOT NULL DEFAULT 0,
  limit_price NUMERIC(20,8), stop_price NUMERIC(20,8),
  time_in_force    TEXT NOT NULL DEFAULT 'GTC',
  reduce_only      BOOLEAN NOT NULL DEFAULT FALSE,
  state            TEXT NOT NULL,                -- ماشین حالت سند ۰۵
  state_version    INTEGER NOT NULL DEFAULT 1,   -- optimistic locking
  sent_at TIMESTAMPTZ, acked_at TIMESTAMPTZ, closed_at TIMESTAMPTZ,
  UNIQUE (account_id, venue_order_id)
);
CREATE UNIQUE INDEX ON trading.orders (decision_id, reduce_only) WHERE reduce_only = FALSE;  -- یک ورود در هر تصمیم

CREATE TABLE trading.order_events (               -- فقط افزایشی
  event_id         BIGSERIAL PRIMARY KEY,
  order_id         UUID NOT NULL REFERENCES trading.orders,
  seq              INTEGER NOT NULL,
  event_type       TEXT NOT NULL,                -- SENT, ACKED, PARTIAL_FILL, FILLED, CANCELED, REJECTED...
  payload          JSONB NOT NULL,
  occurred_at      TIMESTAMPTZ NOT NULL,
  recorded_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (order_id, seq)
);

CREATE TABLE trading.fills (
  fill_id          UUID PRIMARY KEY,
  order_id         UUID NOT NULL REFERENCES trading.orders,
  venue_fill_id    TEXT NOT NULL,
  quantity         NUMERIC(24,8) NOT NULL,
  price            NUMERIC(20,8) NOT NULL,
  fee NUMERIC(20,8) NOT NULL DEFAULT 0,
  fee_currency     TEXT NOT NULL,
  slippage_bps     NUMERIC(10,4),                -- نسبت به decision.entry_ref_price
  filled_at        TIMESTAMPTZ NOT NULL,
  UNIQUE (order_id, venue_fill_id)
);

CREATE TABLE trading.positions (
  position_id      UUID PRIMARY KEY,
  portfolio_id UUID NOT NULL, account_id UUID NOT NULL, instrument_id UUID NOT NULL,
  strategy_id UUID NOT NULL, strategy_version INTEGER NOT NULL,
  side             TEXT NOT NULL CHECK (side IN ('long','short')),
  quantity         NUMERIC(24,8) NOT NULL,
  avg_entry_price  NUMERIC(20,8) NOT NULL,
  stop_price       NUMERIC(20,8) NOT NULL,
  take_profit_price NUMERIC(20,8),
  trailing_config  JSONB,
  state            TEXT NOT NULL,                -- OPEN_PROTECTED, EXITING, CLOSED ...
  opened_at        TIMESTAMPTZ NOT NULL,
  closed_at        TIMESTAMPTZ,
  realized_pnl NUMERIC(20,8) NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX ON trading.positions (account_id, instrument_id, strategy_id, strategy_version)
  WHERE state NOT IN ('CLOSED');
```

قاعدهٔ سخت: `order_events`, `fills`, `audit.events` هیچ‌گاه UPDATE یا DELETE نمی‌شوند. در سطح DB با نقش‌ها `REVOKE UPDATE, DELETE` و trigger خطا اعمال می‌شود.

## ۸. اسکیمای `risk`

```sql
CREATE TABLE risk.risk_decisions (
  risk_decision_id UUID PRIMARY KEY,
  decision_ref     TEXT NOT NULL UNIQUE,          -- idempotency_key تصمیم
  portfolio_id     UUID NOT NULL,
  account_id       UUID NOT NULL,
  mode             TEXT NOT NULL,
  policy_id        UUID NOT NULL REFERENCES core.risk_policies,
  verdict          TEXT NOT NULL CHECK (verdict IN ('approve','resize','reject')),
  reason_codes     TEXT[] NOT NULL,               -- R001.. (سند ۰۶)
  approved_qty     NUMERIC(24,8),
  checks           JSONB NOT NULL,                -- نتیجهٔ تک‌تک قواعد با ورودی و خروجی
  signature        TEXT NOT NULL,                 -- HMAC با کلید سرویس ریسک
  decided_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE risk.daily_state (
  portfolio_id UUID NOT NULL, trading_day DATE NOT NULL,
  start_equity NUMERIC(20,8) NOT NULL,
  realized_pnl NUMERIC(20,8) NOT NULL DEFAULT 0,
  unrealized_pnl NUMERIC(20,8) NOT NULL DEFAULT 0,
  peak_equity NUMERIC(20,8) NOT NULL,            -- برای drawdown
  open_risk NUMERIC(20,8) NOT NULL DEFAULT 0,    -- مجموع ریسک پوزیشن‌های باز
  halted BOOLEAN NOT NULL DEFAULT FALSE,
  PRIMARY KEY (portfolio_id, trading_day)
);
CREATE TABLE risk.kill_switch (
  id               BIGSERIAL PRIMARY KEY,
  scope            TEXT NOT NULL,                 -- global | portfolio | strategy
  scope_ref        TEXT,                          -- portfolio_id / strategy_id
  state            TEXT NOT NULL CHECK (state IN ('armed','triggered','released')),
  reason           TEXT NOT NULL,
  triggered_by     TEXT NOT NULL,                 -- system | user_id
  triggered_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
  released_by TEXT, released_at TIMESTAMPTZ, release_ref TEXT
);
CREATE UNIQUE INDEX ON risk.kill_switch (scope, COALESCE(scope_ref,'*')) WHERE state = 'triggered';
```

## ۹. اسکیمای `audit` — زنجیرهٔ غیرقابل‌دستکاری

```sql
CREATE TABLE audit.events (
  seq              BIGSERIAL PRIMARY KEY,
  occurred_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
  actor            TEXT NOT NULL,                -- user:<id> | service:<name> | agent:<name>
  action           TEXT NOT NULL,                -- order.sent, risk.policy.changed, legal.activation.changed...
  subject_type     TEXT NOT NULL, subject_id TEXT NOT NULL,
  payload          JSONB NOT NULL,
  prev_hash        TEXT NOT NULL,
  hash             TEXT NOT NULL                 -- sha256(prev_hash || canonical_json(row))
);
```

قواعد:
- هر تراکنش مالی (تصمیم، سفارش، fill، تغییر سیاست، تغییر وضعیت kill switch، تغییر وضعیت استراتژی، تغییر legal_activation) در همان تراکنش DB یک ردیف audit می‌نویسد.
- هر روز یک job زنجیره را از آخرین checkpoint بازبینی می‌کند؛ شکست زنجیره یک هشدار P1 می‌دهد.
- نوشتن audit فقط با تابع `audit.append(...)` ممکن است (`SECURITY DEFINER`) تا کلاینت‌ها نتوانند hash را جعل کنند.

## ۱۰. نگهداری و پارتیشن‌بندی

| داده | سیاست نگهداری |
|---|---|
| `market_data.bars` | نگهداری کامل؛ فشرده‌سازی Timescale بعد از ۳۰ روز |
| `feature_store.feature_values` | ۲ سال، سپس آرشیو Parquet |
| `intel.news_items` | نامحدود |
| `trading.*`, `risk.risk_decisions`, `audit.events` | نامحدود، بدون حذف؛ فقط آرشیو سرد |
| `ops` لاگ‌ها | ۹۰ روز |

پشتیبان: `pg_basebackup` روزانه + WAL archiving پیوسته. آزمایش بازیابی ماهانه با `restore` روی محیط جدا و ثبت نتیجه در `ops.backup_drills` (معیار پذیرش بخش ۱۳).

## ۱۱. شجرهٔ migration

Alembic با یک مسیر واحد روی اسکیماهای بالا. هر migration دارای `upgrade` و `downgrade` یا (در صورت غیرممکن بودن) توضیح صریح در docstring. تغییرات هزینه‌زا (DROP/RENAME) نیازمند تأیید در PR و ذکر در `CHANGELOG` هستند.
