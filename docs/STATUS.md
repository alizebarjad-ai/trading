# وضعیت تحویل

مبنا: `docs/08-testing-and-delivery.md`. هر فاز پس از عبور از چک‌لیست خروج، اینجا علامت می‌خورد.

## فاز ۰ — پایه (Foundation) — در جریان

| مورد | وضعیت | محل |
|---|---|---|
| workspace با uv + CI | تمام‌شده | `pyproject.toml`, `.github/workflows/ci.yml` |
| docker-compose (postgres/timescaledb، nats، redis، mlflow) | فایل آماده است؛ روی این دستگاه Docker نیست. به‌جای آن PostgreSQL 18 محلی استفاده می‌شود (`aat_dev`, `aat_test`) | `docker-compose.yml`, `.env` |
| migrationهای اولیه: `core`, `market_data`, `audit`, `ops` | روی PostgreSQL 18 محلی اجرا و تست شد. TimescaleDB نصب نیست؛ جدول `bars` فعلاً جدول معمولی است (fallback طراحی‌شده) | `infra/migrations/versions/0001_phase0.py`, `tests/integration/test_database_schema.py` |
| `aat_core.contracts` نسخهٔ ۱.۰ (رویداد، ایجنت، TradeIntent، RiskDecision، امضا) | تمام‌شده + تست | `libs/core/src/aat_core/contracts/` |
| زنجیرهٔ audit append-only با hash | منطق و تست واحد تمام‌شده؛ trigger دیتابیس در migration | `libs/core/src/aat_core/audit/chain.py` |
| Vault dev + RBAC اولیه | ارائه‌دهندهٔ env برای dev تمام‌شده؛ Vault واقعی و RBAC در فاز ۴ | `libs/core/src/aat_core/secrets/` |
| `apps/api` با `/status` و `/overview` از DB واقعی | تمام‌شده + تست با fake repository و تست یکپارچه روی DB واقعی؛ سرور اجرا شد و هر دو endpoint پاسخ دادند | `apps/api/` |
| چارچوب گراف LangGraph با گره‌های stub | تمام‌شده + تست؛ چک‌پوینتر فعلاً in-memory، Postgres در فاز ۲ | `libs/intelligence/src/aat_intel/graph/build.py` |

باقی‌ماندهٔ فاز ۰:
- داشبورد Next.js skeleton که `/api/v1/overview` را نشان دهد.
- job تأیید زنجیرهٔ audit و پر کردن `audit.chain_verified`.
- Nginx/TLS و سرویس‌های جانبی (NATS، Redis) روی سرور Linux در فاز ۵.

## فاز ۱ — موتورهای سه بازار — در جریان

### رمزارز (BTC-USD، ETH-USD، اسپات)

| مورد | وضعیت | محل |
|---|---|---|
| لایهٔ داده: raw payload، bars با `received_at`، releases، feature store | تمام‌شده؛ migration `0003_feature_tf` روی aat_dev و aat_test | `infra/migrations/versions/0002_phase1_data_layer.py`, `0003_feature_values_timeframe.py` |
| دروازهٔ داده با فیلتر `as_of` (بدون نشت اطلاعات) | تمام‌شده + تست یکپارچه | `libs/data/src/aat_data/gateway.py` |
| آداپتر Bybit (کندل‌های عمومی، بدون کلید) | تمام‌شده + تست؛ کندل باز حذف می‌شود؛ `ts` = زمان بسته شدن کندل | `libs/markets/crypto/src/aat_crypto/bybit.py` |
| دریافت چندصفحه‌ای (cursor `end`، توقف در صفحهٔ کوتاه/`until`/جلوگیری از حلقه) | تمام‌شده + تست واحد و یکپارچه | `aat_crypto/bybit.py::fetch_history` |
| backfill جریانی برای تاریخچهٔ عمیق (`1m` تا چند سال): بافت هر ۱۰ صفحه در یک تراکنش، یک `ingest_run` برای کل اجرا، ذخیرهٔ هر صفحه در `raw_payloads` | تمام‌شده + تست یکپارچه | `aat_crypto/backfill.py` |
| resume از قدیمی‌ترین کندل ذخیره‌شده، تلاش مجدد برای خطای داخلی صرافی (retCode 10016) و rate limit (10006 با انتظار بیشتر) | تمام‌شده + تست | `aat_crypto/backfill.py`, `aat_crypto/bybit.py` |
| کلاینت HTTP پایا (keep-alive) برای کاهش زمان هر درخواست | تمام‌شده | `aat_crypto/bybit.py::_get_client` |
| پشتیبانی تایم‌فریم `1m` | تمام‌شده | `aat_core/config/constants.py`, `aat_crypto/bybit.py` |
| CLI دریافت داده | `python -m aat_crypto ingest --symbols BTC-USD,ETH-USD --timeframes 15m,1h,4h,1d --pages 5` | `aat_crypto/cli.py` |
| CLI backfill | `python -m aat_crypto backfill --symbols BTC-USD,ETH-USD --timeframe 1m --until 2023-12-25` | `aat_crypto/cli.py` |
| feature set فنی `technical_v1` (return_1، sma_20، ema_20، atr_14، vol_20) | تمام‌شده + CLI `python -m aat_data build-features` | `libs/data/src/aat_data/features.py` |
| دادهٔ واقعی در aat_dev | `1m`: ۱٬۵۷۹٬۹۹۹ کندل برای هر نماد از ۲۰۲۳-۱۲-۲۴ تا ۲۰۲۶-۱۲-۲۵ بدون دقیقهٔ گمشده؛ `15m`/`1h`/`4h`: ۲۹۹۹؛ `1d`: ۱۹۹۹ | — |

محدودیت‌ها: Kraken، Coinbase و Binance از این شبکه در دسترس نبودند؛ Bybit استفاده شد. دریافت هر صفحه را در `raw_payloads` نگه می‌دارد (برای داده‌های فعلی: ۳٬۲۰۷ صفحه، ۱۲۶ مگابایت؛ جدول `bars` حدود ۱ گیگابایت). محدودیت نرخ Bybit: یک فرایند با فاصلهٔ ۰٫۲۵ ثانیه بین صفحه‌ها؛ دو فرایند هم‌زمان خطای rate limit می‌دهد. feature store برای `1m` هنوز ساخته نشده. TimescaleDB نصب نیست.

### فارکس و سهام آمریکا (منبع: Yahoo Finance، عمومی و بدون کلید)

| مورد | وضعیت | محل |
|---|---|---|
| آداپتر Yahoo chart: پنجرهٔ `period1`/`period2`، تلاش مجدد برای خطای موقت HTTP، حذف کندل باز، حذف ردیف‌های ناقص | تمام‌شده + تست واحد | `libs/markets/yahoo/src/aat_yahoo/chart.py` |
| قاعدهٔ زمان کندل: درون‌روزی = زمان باز شدن + تایم‌فریم؛ روزانه = نیمه‌شب UTC بعد از روز معاملاتی (کندل‌های روزانه Yahoo با زمان باز شدن بازار مهر می‌شوند) | تمام‌شده + تست | `aat_yahoo/chart.py::parse_chart` |
| موتور همگام‌سازی پنجره‌ای با resume، محدودیت‌های lookback یاهو و `until` | تمام‌شده + تست یکپارچه | `aat_yahoo/engine.py` |
| موتور فارکس: EUR-USD، GBP-USD، USD-JPY (CLI `python -m aat_forex sync`) | تمام‌شده | `libs/markets/forex/` |
| موتور سهام آمریکا: AAPL، MSFT، NVDA (سهم) و SPY، QQQ (ETF) (CLI `python -m aat_equities sync`) | تمام‌شده | `libs/markets/equities/` |
| migration `0004_yahoo_assets` (seed نمادها با venue `yahoo`) | اجراشده روی aat_dev و aat_test | `infra/migrations/versions/0004_yahoo_assets.py` |
| دادهٔ واقعی در aat_dev | فارکس `1d`: ۳٬۱۱۹ کندل هر نماد از ۲۰۱۵-۰۱-۰۱؛ `1h`: حدود ۱۲٬۱۰۰ کندل هر نماد از ۲۰۲۵-۰۱-۰۶. سهام/ETF `1d`: ۴٬۲۷۲ کندل هر نماد از ۲۰۱۰-۰۱-۰۱؛ `1h`: حدود ۳٬۴۴۰ کندل هر نماد از ۲۰۲۵-۰۱-۰۶. ۳۷ پاسخ خام، ۸٫۳ مگابایت | — |

محدودیت‌ها: Yahoo تایم‌فریم `4h` ندارد (فقط `1m`، `5m`، `15m`، `1h`، `1d`). تاریخچهٔ درون‌روزی یاهو محدود است: `1m` حدود ۲۸ روز، `5m` و `15m` حدود ۵۸ روز، `1h` حدود ۲ سال. کندل‌های درون‌روزی فارکس در Yahoo گاهی زمان‌های نامنظم دارند (مثلاً ۰۷:۴۹). قیمت‌ها تنظیم‌شده برای split/سود سهام نیستند (ستون `adjclose` استفاده نشده). قیمت فارکس از فید Yahoo آینه‌ای است، نه بروکر واقعی.

## فاز ۲ — هوش مصنوعی و تحلیل چندجانبه — در جریان

| مورد | وضعیت | محل |
|---|---|---|
| ایجنت تکنیکال واقعی: شاخص‌های `technical_v1`، جهت روند (close نسبت به sma_20 و شیب sma_20)، حمایت/مقاومت ۲۰ کندل، خروجی مطابق `TechnicalPayload` | تمام‌شده + تست واحد و یکپارچه | `libs/intelligence/src/aat_intel/agents/technical.py` |
| ایجنت رژیم بازار (نسخهٔ اول، قواعد قطعی): ۵ رژیم با احتمال‌های نرمال‌شده (جمع=۱) مطابق `MarketRegimePayload`؛ `model_ref=regime_rules:v1` (HMM هنوز نیست) | تمام‌شده + تست | `aat_intel/agents/regime.py` |
| اتصال به دادهٔ واقعی سه بازار از طریق `DataGateway` با شرط `as_of` و `received_at` (بدون نگاه به آینده) | تمام‌شده + تست یکپارچه | `aat_intel/service.py`, `aat_intel/agents/base.py` |
| دروازهٔ تازگی داده از دادهٔ واقعی: اگر بیش از ۲ کندل از آخرین کندل گذشته باشد، اجرا `failed` می‌شود | تمام‌شده + تست | `aat_intel/service.py::stale_bars` |
| chief intelligence: تجمیع وزنی نظر تکنیکال و رژیم به احتمال‌های جهت‌دار با جمع=۱ (`DirectionalProbabilities`)، تشخیص تعارض جهت مخالف، `degraded_agents` | تمام‌شده + تست | `aat_intel/graph/build.py` |
| چک‌پوینتر PostgreSQL (LangGraph `PostgresSaver`) با `thread_id = graph_run_id`؛ جدول‌های `checkpoints`، `checkpoint_blobs`، `checkpoint_writes` در schema `public` | تمام‌شده + تست یکپارچه روی PostgreSQL واقعی | `aat_intel/graph/checkpoint.py` |
| ذخیرهٔ اجراها و پیام هر ایجنت | migration `0005_intel_runs`: `intel.graph_runs`, `intel.agent_runs` | `infra/migrations/versions/0005_intel_runs.py` |
| CLI: `python -m aat_intel analyze --timeframe 1d` | تمام‌شده | `aat_intel/cli.py` |
| `correlation_agent`: ماتریس همبستگی پیرسون بازدهٔ ۱ کندلی بین همهٔ نمادهای دارای تاریخچهٔ مشترک (پنجرهٔ ۶۰ کندل)، `top_pairs`، `change_alerts` (اختلاف پنجرهٔ ۲۰ کندلی اخیر با پنجرهٔ بلند)، `regime_conditioned` از ایجنت رژیم؛ قرارداد `CorrelationPayload` | تمام‌شده + تست واحد و قرارداد | `aat_intel/agents/correlation.py`, `aat_core/contracts/agent.py` |
| گراف: `fan-out → correlation_agent → chief`؛ ذخیرهٔ ماتریس در `feature_store` با نام `correlation_v1` (توسط سرویس، نه ایجنت) | تمام‌شده + تست یکپارچه | `aat_intel/graph/build.py`, `aat_intel/service.py`, `aat_data/features.py` |
| اجرای واقعی روی دادهٔ ۱۰ نماد (۲ رمزارز، ۳ فارکس، ۵ سهم/ETF) `1d` | ۱۰ اجرای `ok` با `correlation_agent`؛ بالاترین همبستگی: SPY/QQQ = ۰٫۹۶؛ ۱۰ ردیف `correlation_v1` در `feature_store`؛ `intel.graph_runs` و `intel.agent_runs` پر شدند؛ checkpoint در PostgreSQL | — |

باقی‌ماندهٔ فاز ۲: ایجنت‌های `macro`، `fundamental`، `news`، `sentiment` (نیاز به منابع داده: SEC/FRED/اخبار)؛ مدل HMM واقعی برای رژیم؛ مدل LightGBM کالیبره برای جهت با گزارش Brier؛ LLM Gateway و News Pipeline و Event Impact Learning؛ ثبت `agent_runs` با latency.

## فازهای ۳ تا ۶

شروع نشده‌اند.
