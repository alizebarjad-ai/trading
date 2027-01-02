> **ممیزی کد کاملِ مبنا — 2027-01-03:** ممیزی source-level روی main commit `c58911227028f28c0b57d72e292208214ba3108b` انجام شد و گزارش مرجع [code-audit-2027-01-03.md](architecture/code-audit-2027-01-03.md) ثبت شده است. OOF، اتصال OOF به MetaLearner، Meta snapshot/dataset/training/evaluation/inference، trade outcome learning، Strategy Runtime و Runtime-to-Signal orchestration در سطح کد تکمیل و ادغام شده‌اند؛ این حوزه‌ها نباید دوباره به‌عنوان کار باقی‌مانده برنامه‌ریزی شوند. آموزش واقعی/فعال‌سازی مدل و عبور از evidence gates انجام یا تأیید نشده است.
>
> **موارد باز کد/محیط:** XAU-USD در `DEFAULT_ALLOWED_INSTRUMENTS` در `libs/risk_kernel/src/aat_risk/policy.py` وجود ندارد؛ Actual/Consensus provider و Gold ETF/supply-demand provider عملیاتی احراز نشده‌اند؛ Paper adapter فعلی in-memory است؛ MT5 adapter فقط read-only است؛ migrations 0034 و 0038 روی DB کاربر تأیید نشده‌اند؛ G0–G10 هنوز به‌صورت رسمی و کامل certified نیستند.
>
> **محدودیت‌ها:** بک‌تست، research batch، آموزش پژوهشی، OOF market-data run، DB migration/write، data extraction، Paper/Live activation، سفارش و Vercel deployment همچنان انجام نشده‌اند. بک‌تست و آموزش پژوهشی طبق دستور کاربر متوقف می‌مانند تا تمام مراحل غیربک‌تستی تکمیل و یادآوری لازم ارائه شود.
>
> ---
> **Verified main baseline before PR #162 — 2027-01-02:** `76e065a7fff25a11dcc4f2458a7be65a84ad13eb` (PR #158 and #161 merged). PR #162 adds the integrated trade-outcome attribution and advisory learning loop; its squash merge becomes the next main snapshot. PRs #147–#149 and #151–#158 are merged; PR #150 is closed without merge. No open PRs were present at this snapshot.
>
> **Remaining gates:** source-level implementation is not equivalent to G0–G10 acceptance. Local G10 read-only inventory has now been reviewed in the user's `aat_dev` database, but the complete expanded audit script and every gate criterion have not been formally certified. Professional provider credentials/entitlements and Actual/Consensus coverage remain unverified. No active calibrated MetaLearner/Direction model or verified live cost/liquidity provider has been provisioned. Paper operational readiness, local restart/recovery and end-to-end environment readiness are not certified. Backtest-engine correction/validation and strategy research remain deferred under the user's instruction.
>
> **Safety:** PR #158 did not execute model training, walk-forward evaluation, research, data extraction, migration application, backtest, Paper activation or broker orders. No user DB writes or Vercel deployments were performed. Existing in-plan CI was used for merged PRs; no new test suite was added.
>
> ---
>
> **مرجع توسعه جاری:** [GOVERNING_SPECIFICATION_v1.2.md](../GOVERNING_SPECIFICATION_v1.2.md) — نسخه ۱.۲، CURRENT / AUTHORITATIVE، مورخ 2027-01-01. این فایل صرفاً وضعیت پیاده‌سازی را ثبت می‌کند و ترتیب فازها/دروازه‌ها را از سند جاری می‌گیرد.

# وضعیت تحویل

## آخرین پیشرفت بر اساس سند حاکم نسخه ۱.۲

- PR #125: رأی جهت‌دار Chief فقط از Direction Model دارای provenance تولید می‌شود؛ CI و ادغام موفق.
- PR #126: آداپترهای opt-in برای Reuters/LSEG و Bloomberg، provenance نسخه/منبع خبر، lineage اصلاحیه‌ها و فیلتر خبر superseded ادغام شد؛ merge commit `47ffb253c43db9e5e235d38a9a881fa5d8a054c7` و CI روی main موفق.
- PR #127: داده مشتقات Bybit شامل funding، OI، long/short account ratio، liquidation و snapshot دفتر سفارش در main ادغام شد؛ CI موفق. هیچ داده زنده دریافت نشده و migration روی DB واقعی اجرا نشده.
- PR #128: عامل مشتقات فقط-شواهد به گراف تحلیل Crypto متصل شد؛ CI پس از merge روی main در هر سه گروه checks، integration و dashboard موفق بود.
- PR #129: قدرت نسبی ارزها از کندل‌های ذخیره‌شده، با جداسازی Venue و حداقل دو جفت‌ارز برای هر امتیاز، به تحلیل بین‌بازاری افزوده شد؛ ادغام و CI پس از merge موفق.
- PR #144: نقشه مواجهه ارزی FX و تحلیل بین‌بازاری در `main` ادغام شد؛ commit `ac5d65ba2c399ae0d1119e9f40c616763a80bcb0`. هر سه گروه CI در PR (run 1227) و پس از merge روی main (run 1228) موفق شدند.
- تا پایان کدنویسی فازهای غیر بک‌تستی، استخراج داده جدید از Forexer/Bybit/Bloomberg/Reuters ممنوع است. بک‌تست همچنان متوقف است و deployment در Vercel مجاز نیست.

مبنا: `docs/08-testing-and-delivery.md`. هر فاز پس از عبور از چک‌لیست خروج، اینجا علامت می‌خورد.

## فاز ۰ — پایه (Foundation) — در جریان

| مورد | وضعیت | محل |
|---|---|---|
| workspace با uv + CI | تمام‌شده | `pyproject.toml`, `.github/workflows/ci.yml` |
| docker-compose (postgres/timescaledb، nats، redis، mlflow) | فایل آماده است؛ روی این دستگاه Docker نیست. به‌جای آن PostgreSQL 18 محلی استفاده می‌شود (`aat_dev`, `aat_test`) | `docker-compose.yml`, `.env` |
| migrationهای اولیه: `core`, `market_data`, `audit`, `ops` | روی PostgreSQL 18 محلی اجرا و تست شد. TimescaleDB نصب نیست؛ جدول `bars` فعلاً جدول معمولی است (fallback طراحی‌شده) | `infra/migrations/versions/0001_phase0.py`, `tests/integration/test_database_schema.py` |
| `aat_core.contracts` نسخهٔ ۱.۰ (رویداد، ایجنت، TradeIntent، RiskDecision، امضا) | تمام‌شده + تست | `libs/core/src/aat_core/contracts/` |
| زنجیرهٔ audit append-only با hash | منطق و تست واحد تمام‌شده؛ trigger دیتابیس در migration | `libs/core/src/aat_core/audit/chain.py` |
| job تأیید زنجیرهٔ audit و پر کردن `audit.chain_verified`: هر اجرا از آخرین checkpoint موفق (یا با `--full` از genesis) ردیف‌های جدید `audit.events` را می‌خواند، `prev_hash` و hash هر ردیف را بازمحاسبه می‌کند، نتیجه را در `audit.chain_verifications` (append-only، migration `0007_audit_verifications`) ثبت می‌کند و در صورت شکست با کد خروج ۱ تمام می‌شود؛ `/api/v1/status` مقدار `true` را فقط وقتی می‌دهد که آخرین تأیید موفق باشد و به head فعلی برسد، وگرنه `false`؛ اگر هیچ تأییدی نباشد `null` | تمام‌شده + تست واحد و یکپارچه؛ روی `aat_dev` و `aat_test` اجرا و migration شد؛ روی `aat_dev` خروجی `ok: true` و `/status` مقدار `chain_verified: true` داد (زنجیرهٔ فعلی خالی است چون هنوز نویسندهٔ audit در سرویس‌ها پیاده نشده) | `libs/core/src/aat_core/audit/verify.py`, `cli.py`, `infra/migrations/versions/0007_audit_verifications.py`, `apps/api/src/aat_api/repository.py`, `main.py` |
| Vault dev + RBAC اولیه | ارائه‌دهندهٔ env برای dev تمام‌شده؛ Vault واقعی و RBAC در فاز ۴ | `libs/core/src/aat_core/secrets/` |
| `apps/api` با `/status` و `/overview` از DB واقعی | تمام‌شده + تست با fake repository و تست یکپارچه روی DB واقعی؛ سرور اجرا شد و هر دو endpoint پاسخ دادند | `apps/api/` |
| چارچوب گراف LangGraph با گره‌های stub | تمام‌شده + تست؛ چک‌پوینتر فعلاً in-memory، Postgres در فاز ۲ | `libs/intelligence/src/aat_intel/graph/build.py` |

| داشبورد Next.js skeleton: صفحهٔ اصلی وضعیت واقعی را از `/api/v1/overview` می‌خواند (سمت سرور، `API_BASE_URL`، پیش‌فرض `http://127.0.0.1:8000`): محیط، زمان `as_of`، سرمایه‌گذاران، پرتفوی‌ها، بازارها با تعداد نماد و آخرین کندل؛ مقدارهای `null` به‌صورت «not available» نمایش داده می‌شوند و هیچ دادهٔ ساختگی نیست؛ اگر API در دسترس نباشد پیام خطا نشان می‌دهد. در CI مرحلهٔ `typecheck` و `build` اضافه شد | تمام‌شده؛ `typecheck` و `build` سبز؛ صفحه با API واقعی روی `aat_dev` اجرا شد و داده‌های واقعی (crypto 2، equity 3، etf 2، forex 3) نمایش داد | `apps/dashboard/` |

باقی‌ماندهٔ فاز ۰:
- زمان‌بندی روزانهٔ job تأیید audit (cron/systemd timer) و هشدار P1 در صورت شکست: با استقرار روی سرور Linux در فاز ۵.
- شرط خروج «داشبورد skeleton که وضعیت واقعی را نشان دهد» با صفحهٔ اصلی `apps/dashboard` بسته شد.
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

## فاز ۲ — هوش مصنوعی و تحلیل چندجانبه — تمام‌شده

| مورد | وضعیت | محل |
|---|---|---|
| ایجنت تکنیکال واقعی: شاخص‌های `technical_v1`، جهت روند (close نسبت به sma_20 و شیب sma_20)، حمایت/مقاومت ۲۰ کندل، خروجی مطابق `TechnicalPayload` | تمام‌شده + تست واحد و یکپارچه | `libs/intelligence/src/aat_intel/agents/technical.py` |
| مدل HMM واقعی رژیم بازار (`GaussianHMM` با ۵ حالت روی `ret_1` و `vol_20`، ایزوله‌شده با `StandardScaler`)؛ برچسب هر حالت بر اساس میانگین بازده/نوسان: bull، bear، high_volatility، low_volatility، sideways؛ `model_ref=hmm:gaussian:5:v1:<hash>` | تمام‌شده + تست واحد و یکپارچه | `libs/ml/src/aat_ml/regime.py` |
| ایجنت رژیم بازار: اگر مدل active `regime_hmm` برای نماد/تایم‌فریم باشد از HMM استفاده می‌کند؛ در غیر این صورت به قواعد قطعی (`regime_rules:v1`) برمی‌گردد؛ هر دو `MarketRegimePayload` با جمع احتمال=۱ | تمام‌شده + تست | `aat_intel/agents/regime.py` |
| مدل LightGBM کالیبره جهت (`LGBMClassifier` چندکلاسه: down/flat/up با آستانهٔ `±0.25×vol_20`؛ تقسیم زمانی ۶۰/۲۰/۲۰ train/calibration/test؛ کالیبراسیون ایزوتونیک هر کلاس با گیت K-fold روی split کالیبراسیون، وگرنه fallback به raw)؛ گزارش Brier خام/کالیبره/اقلیم‌شناسی، per-class، Skill Score، دقت، log-loss و سبدهای قابلیت اطمینان | تمام‌شده + تست واحد | `libs/ml/src/aat_ml/direction.py` |
| ایجنت `direction_model_agent`: بارگذاری مدل active از رجیستری، خروجی `DirectionalProbabilities`؛ اگر مدل نبود `degraded` (بدون train در زمان اجرا) | تمام‌شده + تست | `aat_intel/agents/direction.py` |
| رجیستری نسخه‌دار مدل‌ها و ارزیابی‌ها: migration `0006_ml_models` (`ml.models` با artifact باینری و `active`، `ml.evaluations`)؛ version سراسری برای هر نام؛ scope فعال‌سازی (name, instrument, timeframe)؛ fallback به مدل سراسری (instrument NULL) | تمام‌شده + تست یکپارچه | `libs/ml/src/aat_ml/registry.py`, `infra/migrations/versions/0006_ml_models.py` |
| CLI آموزش: `python -m aat_ml train --timeframes 1d`؛ آموزش HMM و LightGBM برای هر نماد، ذخیره در `ml.models` و `ml.evaluations` و گزارش `reports/brier_report.json` | تمام‌شده؛ روی `aat_dev` اجرا شد | `libs/ml/src/aat_ml/train.py` |
| ترکیب رأی chief: مدل جهت (وقتی `ok` است) با رأی technical+regime و وزن‌دهی بر اساس confidence؛ تعارض جهت مدل با رأی پایه ثبت می‌شود؛ `sources` و `model_ref` در پیلود chief | تمام‌شده + تست | `aat_intel/graph/build.py::_vote` |
| اتصال به دادهٔ واقعی سه بازار از طریق `DataGateway` با شرط `as_of` و `received_at` (بدون نگاه به آینده) | تمام‌شده + تست یکپارچه | `aat_intel/service.py`, `aat_intel/agents/base.py` |
| دروازهٔ تازگی داده از دادهٔ واقعی: اگر بیش از ۲ کندل از آخرین کندل گذشته باشد، اجرا `failed` می‌شود | تمام‌شده + تست | `aat_intel/service.py::stale_bars` |
| chief intelligence: تجمیع وزنی نظر تکنیکال و رژیم به احتمال‌های جهت‌دار با جمع=۱ (`DirectionalProbabilities`)، تشخیص تعارض جهت مخالف، `degraded_agents` | تمام‌شده + تست | `aat_intel/graph/build.py` |
| چک‌پوینتر PostgreSQL (LangGraph `PostgresSaver`) با `thread_id = graph_run_id`؛ جدول‌های `checkpoints`، `checkpoint_blobs`، `checkpoint_writes` در schema `public` | تمام‌شده + تست یکپارچه روی PostgreSQL واقعی | `aat_intel/graph/checkpoint.py` |
| ذخیرهٔ اجراها و پیام هر ایجنت | migration `0005_intel_runs`: `intel.graph_runs`, `intel.agent_runs` | `infra/migrations/versions/0005_intel_runs.py` |
| CLI: `python -m aat_intel analyze --timeframe 1d` | تمام‌شده | `aat_intel/cli.py` |
| `correlation_agent`: ماتریس همبستگی پیرسون بازدهٔ ۱ کندلی بین همهٔ نمادهای دارای تاریخچهٔ مشترک (پنجرهٔ ۶۰ کندل)، `top_pairs`، `change_alerts` (اختلاف پنجرهٔ ۲۰ کندلی اخیر با پنجرهٔ بلند)، `regime_conditioned` از ایجنت رژیم؛ قرارداد `CorrelationPayload` | تمام‌شده + تست واحد و قرارداد | `aat_intel/agents/correlation.py`, `aat_core/contracts/agent.py` |
| گراف: `fan-out → correlation_agent → chief`؛ ذخیرهٔ ماتریس در `feature_store` با نام `correlation_v1` (توسط سرویس، نه ایجنت) | تمام‌شده + تست یکپارچه | `aat_intel/graph/build.py`, `aat_intel/service.py`, `aat_data/features.py` |
| موتور دادهٔ کلان `aat_fred`: دریافت سری‌های FRED از CSV عمومی (بدون کلید) برای `FEDFUNDS`، `ECBDFR`، `CPIAUCSL`، `UNRATE`، `DGS10`، `DGS2`، `T10Y2Y` و ثبت در `market_data.releases` (`kind=fred_series`، `instrument_id=NULL`) با `published_at` = روز بعد از تاریخ مشاهده، `received_at` و `content_hash`؛ تکرارپذیر (dedupe) | تمام‌شده + تست واحد و یکپارچه؛ روی `aat_dev` اجرا شد: ۵۴٬۴۹۴ ردیف (۷ سری) | `libs/markets/fred/src/aat_fred/`, CLI `python -m aat_fred sync` |
| موتور دادهٔ بنیادی `aat_sec`: دریافت `companyfacts` از SEC EDGAR برای AAPL، MSFT، NVDA (CIK ثابت)، استخراج ۸ شاخص (revenue، net_income، eps_diluted، equity، liabilities، assets، operating_cash_flow، shares_outstanding)، ذخیرهٔ پاسخ خام در `raw_payloads` و خلاصه در `market_data.releases` (`kind=sec_fundamentals`، هر نماد) با `published_at` = روز بعد از `filed`؛ تکرارپذیر | تمام‌شده + تست واحد و یکپارچه؛ روی `aat_dev` اجرا شد: ۳ ردیف (AAPL/MSFT/NVDA) | `libs/markets/sec/src/aat_sec/`, CLI `python -m aat_sec sync`؛ `SEC_USER_AGENT` برای تماس واقعی |
| ایجنت `macro_agent`: خواندن `fred_series`های قابل مشاهده در `as_of` از طریق `DataGateway.get_releases`، محاسبهٔ `regime_bias` (risk_on/risk_off/neutral)، `policy_stance` (fed/ecb: hawkish/dovish/neutral)، `key_rates` و `upcoming_events` از `macro_calendar` (رویدادهای با تاریخ ≥ `as_of`)؛ قرارداد `MacroPayload`؛ در نبود سری‌های لازم `degraded` | تمام‌شده + تست واحد و یکپارچه؛ روی `aat_dev` ۵ رویداد FOMC آینده برگشت (`2027-01-27` تا `2027-07-28`) | `libs/intelligence/src/aat_intel/agents/macro.py` |
| ایجنت `fundamental_agent` (فقط سهام): خواندن جدیدترین `sec_fundamentals` قابل مشاهده در `as_of` برای همان ابزار، محاسبهٔ ارزش منصفانه با عدد گراهام (`sqrt(22.5 × EPS × BVPS)`) و `margin_of_safety` نسبت به آخرین close، رشد درآمد/EPS سالانه/دوره‌ای، بدهی، جریان نقد عملیاتی و `sector_rank` از دادهٔ همتای هم‌بخش سینک‌شده (رتبه بین سهام‌های همان بخش بر اساس امتیاز ترکیبی ارزش/رشد/بدهی؛ اگر کمتر از ۲ همتا باشد `null`)؛ قرارداد `FundamentalPayload`؛ برای غیر سهم یا نبود داده `degraded` | تمام‌شده + تست واحد و یکپارچه؛ روی `aat_dev` برای AAPL مقدار `sector_rank=3` بین NVDA/MSFT/AAPL | `libs/intelligence/src/aat_intel/agents/fundamental.py`, `libs/markets/sec/src/aat_sec/` (`SECTOR_BY_SYMBOL`) |
| تقویم رسمی رویدادهای اقتصادی: Fed/FOMC، BLS (CPI، اشتغال/NFP، PPI، JOLTS)، BEA (GDP و PCE)، ECB، BOE، BOJ (جلسه، Outlook، Summary of Opinions و Minutes)، Eurostat (HICP، GDP، بیکاری، PPI، تولید صنعتی، خرده‌فروشی، تجارت و شاخص‌های احساسات)، ONS (CPI، GDP، بازار کار و سایر شاخص‌های کلیدی بریتانیا) و Statistics Bureau ژاپن (CPI ملی و مقدماتی توکیو) و Cabinet Office ژاپن (GDP مقدماتی فصلی اول/دوم با زمان رسمی JST). رویدادها دارای ارز/کشور/منبع/URL/دوره مرجع/اهمیت/دقت زمان هستند؛ تاریخ دقیق فقط در صورت اعلام منبع ثبت می‌شود. Snapshotهای تقویم با `content_hash` نسخه‌بندی و با `published_at=received_at` زمان مشاهده ثبت می‌شوند؛ لغو و provisional بودن رویداد حفظ می‌شود. | پیاده‌سازی و تست fixture؛ بدون اتصال زنده یا دریافت داده جدید در این مرحله | `libs/markets/fred/src/aat_fred/calendar.py`, `tests/unit/test_fred_sec_adapters.py`, CLI `python -m aat_fred calendar` |
| ایجنت‌های `news_agent` و `sentiment_agent`: خواندن اخبار و تحلیل‌های قابل مشاهده در `as_of` (`received_at`/`published_at`) برای نماد؛ `news_agent` رویدادها و تعارض‌ها را برمی‌گرداند؛ `sentiment_agent` امتیاز وزن‌دار بر اساس اهمیت/تازگی، پراکندگی و `anomaly`؛ قراردادهای `NewsPayload` و `SentimentPayload` | تمام‌شده + تست واحد و یکپارچه | `libs/intelligence/src/aat_intel/agents/news.py`, `sentiment.py` |
| LLM Gateway: provider مستقل OpenAI-compatible با `LLM_GATEWAY_URL`/`LLM_GATEWAY_TOKEN`، فهرست مجاز مدل (`LLM_ALLOWED_MODELS`)، بودجهٔ روزانه از `ops.llm_usage` (`LLM_DAILY_BUDGET_USD`)، circuit breaker، لاگ هر تماس؛ بدون تنظیمات `available()==False` و پایپ‌لاین خبر با قواعد قطعی کار می‌کند؛ متن نامعتبر داخل `<<<UNTRUSTED_DATA>>>` و اعتبارسنجی JSON | تمام‌شده + تست یکپارچه (fake provider)؛ روی `aat_dev` کلید provider تنظیم نشده، پس حالت قطعی فعال است | `libs/intelligence/src/aat_intel/llm_gateway.py` |
| News Pipeline (`aat_news`): دریافت Google News RSS هر نماد (trust 0.50) و SEC press RSS (trust 0.95)، dedupe با `content_hash` (متن normalize‌شده) و SimHash 64-bit (فاصله ≤3، پنجرهٔ ۲۴ساعته)، تحلیل قطعی `news_rules:v1+sentiment_lexicon:v1` (رویداد، جهت، importance، نمادها) + غنی‌سازی اختیاری LLM، تشخیص تناقض بین اخبار هم‌رویداد، ذخیره در `intel.news_items` و `intel.news_analysis`؛ CLI `python -m aat_news sync` | تمام‌شده + تست واحد/یکپارچه (fixtures بدون شبکه)؛ روی `aat_dev` تماس واقعی: ۱۱ فید، ۱۱۰ آیتم، ۹۷ درج، ۱۳ تکراری دقیق، ۹۷ تحلیل؛ در مجموع ۱۰۷ آیتم در DB | `libs/markets/news/src/aat_news/` |
| Event Impact Learning: محاسبهٔ بازده آیندهٔ قیمت پس از رویدادهای خبری روی کندل‌های `1h` (افق‌های `1h/1d/5d`) و ذخیره در `intel.event_impact_stats` فقط با `sample_size>=30`؛ CLI `python -m aat_intel event-impact`؛ `DataGateway.get_event_impact` برای خواندن آمار | تمام‌شده + تست یکپارچه؛ روی `aat_dev`: ۶۸ رویداد، ۲۰ گروه، ۰ ذخیره (هیچ گروهی به ۳۰ نمونه نرسید)؛ بنابراین `historical_analog` فعلاً `null` | `libs/intelligence/src/aat_intel/news/event_impact.py` |
| اتصال news/sentiment به گراف: در fan-out برای همهٔ دارایی‌ها؛ در chief فقط به‌عنوان context (بدون تغییر رأی عددی)؛ تعارض sentiment خبر با رأی در `conflicts`؛ تناقض خبری confidence chief را ۱۰٪ کاهش می‌دهد (و `summary.confidence` هم به‌روز می‌شود)؛ ثبت `latency_ms` هر ایجنت با `perf_counter` در `intel.agent_runs` | تمام‌شده + تست واحد/یکپارچه؛ اجرای واقعی `aat_intel analyze --symbols AAPL,BTC-USD,EUR-USD --timeframe 1d` همگی `ok` (۸ ایجنت برای AAPL، ۷ برای BTC/EUR)؛ `latency_ms` پر شد | `aat_intel/graph/build.py`, `service.py`, `cli.py` |
| فیچرهای بیشتر مدل جهت: `ret_20`، `rsi_14`، `macd_hist`، `bb_width` علاوه بر ۹ فیچر قبلی (بدون تغییر اسکیمای DB) + بازآموزی با `python -m aat_ml train --timeframes 1d` | تمام‌شده + تست؛ روی `aat_dev` هر ۱۰ نماد بازآموزی شد | `libs/ml/src/aat_ml/features.py` |
| اتصال به گراف: `macro_agent` برای همهٔ دارایی‌ها و `fundamental_agent` فقط برای `asset_class=equity` در fan-out؛ خلاصهٔ `macro` و `fundamental` در پیلود chief و ثبت تعارض `regime_bias` مخالف جهت رأی در `conflicts`؛ رأی عددی اصلی تغییر نمی‌کند؛ `asset_class` در `service.analyze` از DB خوانده می‌شود | تمام‌شده + تست واحد و یکپارچه؛ اجرای واقعی `aat_intel analyze --timeframe 1d` روی `aat_dev`: AAPL (۶ ایجنت `ok`، `revenue_yoy=0.1506`، `eps_yoy=0.2038`)، BTC-USD و EUR-USD (۵ ایجنت `ok`، بدون fundamental)؛ `regime_bias=neutral`، `policy_stance` fed/ecb hawkish، منحنی 10Y-2Y = 0.19 | `libs/intelligence/src/aat_intel/graph/build.py`, `service.py`, `agents/base.py` |
| اجرای واقعی روی دادهٔ ۱۰ نماد (۲ رمزارز، ۳ فارکس، ۵ سهم/ETF) `1d` | ۱۰ اجرای `ok` با `correlation_agent`؛ بالاترین همبستگی: SPY/QQQ = ۰٫۹۶؛ ۱۰ ردیف `correlation_v1` در `feature_store`؛ `intel.graph_runs` و `intel.agent_runs` پر شدند؛ checkpoint در PostgreSQL | — |

### نتیجهٔ آموزش واقعی روی `aat_dev` (`1d`، ۱۰ نماد)

HMM برای هر ۱۰ نماد آموزش دید و active است. LightGBM با فیچرهای جدید (`ret_20`، `rsi_14`، `macd_hist`، `bb_width`) برای هر ۱۰ نماد بازآموزی شد؛ Brier کالیبره در split آزمون (۲۰٪ آخر، خارج از نمونه):

| نماد | Brier کالیبره (جدید) | Brier کالیبره (قبل) | Brier خام | Brier اقلیم‌شناسی | BSS | دقت کالیبره |
|---|---|---|---|---|---|---|
| BTC-USD | ۰٫۶۸۹۲ | ۰٫۶۷۷۶ | ۰٫۷۱۰۰ | ۰٫۶۶۲۹ | −۰٫۰۴۰ | ۰٫۳۶۰ |
| ETH-USD | ۰٫۶۷۲۴ | ۰٫۶۷۹۰ | ۰٫۷۳۰۲ | ۰٫۶۷۱۴ | −۰٫۰۰۱ | ۰٫۳۵۸ |
| EUR-USD | ۰٫۶۳۸۵ | ۰٫۶۳۷۷ | ۰٫۶۶۶۶ | ۰٫۶۴۵۰ | +۰٫۰۱۰ | ۰٫۳۹۶ |
| GBP-USD | ۰٫۶۳۵۸ | ۰٫۶۳۵۶ | ۰٫۶۵۷۴ | ۰٫۶۴۳۶ | +۰٫۰۱۲ | ۰٫۴۱۵ |
| USD-JPY | ۰٫۶۴۱۱ | ۰٫۶۴۶۳ | ۰٫۶۶۵۰ | ۰٫۶۵۱۲ | +۰٫۰۱۵ | ۰٫۴۱۱ |
| AAPL | ۰٫۶۵۴۹ | ۰٫۶۵۳۴ | ۰٫۶۷۰۱ | ۰٫۶۵۳۹ | −۰٫۰۰۲ | ۰٫۴۱۱ |
| MSFT | ۰٫۶۵۵۷ | ۰٫۶۵۴۰ | ۰٫۷۰۰۰ | ۰٫۶۵۴۸ | −۰٫۰۰۱ | ۰٫۳۸۴ |
| NVDA | ۰٫۶۴۵۱ | ۰٫۶۴۷۰ | ۰٫۶۸۱۹ | ۰٫۶۴۳۷ | −۰٫۰۰۲ | ۰٫۴۰۲ |
| SPY | ۰٫۶۵۱۸ | ۰٫۶۴۳۳ | ۰٫۶۶۵۵ | ۰٫۶۴۶۴ | −۰٫۰۰۸ | ۰٫۴۲۳ |
| QQQ | ۰٫۶۴۶۰ | ۰٫۶۴۷۵ | ۰٫۶۷۰۱ | ۰٫۶۴۶۴ | +۰٫۰۰۱ | ۰٫۴۳۷ |

گزارش کامل در `reports/brier_report.json`. تفسیر صادقانه: فیچرهای بیشتر بهبود یکنواخت ندادند؛ امتیاز بهتر در ۴ نماد (ETH-USD، USD-JPY، NVDA، QQQ)، بدتر در ۴ نماد (BTC-USD، AAPL، MSFT، SPY) و تقریباً بی‌تغییر در ۲ نماد (EUR-USD، GBP-USD). مدل جهت فقط روی فارکس مهارت مثبت دارد و روی سهام/ETF/رمزارز حدود اقلیم‌شناسی یا بدتر است؛ نباید مبنای تصمیم معاملاتی باشد. بهبود واقعی نیاز به فیچرهای بین‌بازاری/خبری و ارزیابی walk-forward دارد (باقی‌ماندهٔ خارج از فاز ۲).

محدودیت‌های شناخته‌شدهٔ فاز ۲:
- FinBERT نصب نیست؛ تحلیل احساسات خبر با واژه‌نامهٔ قطعی (`sentiment_lexicon:v1`) انجام می‌شود. غنی‌سازی LLM فقط وقتی provider تنظیم باشد فعال است (روی `aat_dev` تنظیم نشده).
- تقویم رسمی رویدادها برای ارزهای هدف توسعه یافته است؛ زمان دقیق رویدادهایی که منبع فقط تاریخ می‌دهد عمداً نامشخص می‌ماند. اتصال زنده و entitlement منابع، انتشارهای آماری ژاپن غیر از CPI/GDP هنوز پوشش داده نشده‌اند. Actual/consensus/revisions نتایج اقتصادی از مسیر جداگانهٔ `macro_release_result` و adapterهای نتیجه تغذیه می‌شوند؛ این تقویم به‌تنهایی نتیجهٔ واقعی یا اجماع بازار تولید نمی‌کند.
- `sector_rank` فقط بین سهام‌های هم‌بخش که SEC sync شده‌اند معنا دارد (فعلاً سه سهم Technology).
- Event Impact Learning هیچ آمار ذخیره‌شده‌ای ندارد چون نمونهٔ خبری هر گروه به ۳۰ نرسید؛ با انباشت خبر روزانه پر می‌شود.
- Google News RSS گاهی ۳۰۲/۴۰۴ موقت می‌دهد؛ کلاینت یک retry و فاصلهٔ ۱ ثانیه بین فیدها دارد.
- زمان‌بندی خودکار syncها/بازآموزی (cron) در فاز ۵ اضافه می‌شود.

## فاز ۳ — آزمایشگاه استراتژی — در جریان

| مورد | وضعیت | محل |
|---|---|---|
| اسکیمای `strategy` (استراتژی، نسخه، بک‌تست، گزارش اعتبارسنجی، استقرار) + چرخهٔ حیات با گذار مجاز و رویداد audit (`strategy.lifecycle.changed`) | تمام‌شده؛ migration `0009_strategy_lab` روی `aat_dev` و `aat_test` اجرا شد + تست یکپارچه | `infra/migrations/versions/0009_strategy_lab.py`, `libs/strategy_lab/src/aat_strategy_lab/store.py` |
| کتابخانهٔ بلوک‌ها و مولد قطعی کد: سه خانوادهٔ مجاز (`trend_following` = EMA cross، `breakout` = کانال دانچیان، `mean_reversion` = RSI reversion) با پارامترهای محدود و JSON Schema؛ خروجی نسخه‌دار در `strategies/<id>/<version>/{strategy.py, params_schema.json, manifest.json, tests/}`؛ `code_hash` قطعی | تمام‌شده + تست واحد | `aat_strategy_lab/blocks.py`, `generator.py` |
| سندباکس: AST scan (فقط import `math`؛ رد `os/sys/subprocess/socket/pathlib/requests/httpx/urllib`, `open/eval/exec/__import__`, dunder attributes) + اجرای محدود با builtinهای مجاز؛ اعتبارسنجی سیگنال خروجی استراتژی | تمام‌شده + تست واحد؛ جداسازی کانتینری به‌دلیل نبود Docker روی این دستگاه انجام نشد (ADR-0003) | `aat_strategy_lab/sandbox.py` |
| موتور بک‌تست event-driven با تأخیر ۱ کندل، اجرای سیگنال در open بعدی، stop قبل از take-profit، حالت امن بعد از افت سرمایه، پشتیبانی چند نماد با تخصیص مساوی، متریک‌های بازده/Sharpe/Sortino/Calmar/MaxDD/ProfitFactor/CVaR/تمرکز | تمام‌شده + تست واحد، golden و no-lookahead | `aat_strategy_lab/engine.py`, `metrics.py` |
| مدل هزینهٔ اجباری: نبود مدل = خطای اجرا؛ فایل‌های `cost_models/{equity,forex,crypto}.json` (اسپرد، کمیسیون، اسلیپیج `fixed + k×sqrt(participation)`، funding رمزارز) | تمام‌شده + تست واحد | `aat_strategy_lab/costs.py`, `cost_models/` |
| بهینه‌سازی Optuna (TPE با seed، فاصله‌گذاری پارامترها، محدودیت fast<slow، پرچم overfit، گزارش بهترین/میانه) فقط روی دادهٔ in-sample | تمام‌شده + تست واحد؛ Optuna 5.1 به workspace اضافه شد | `aat_strategy_lab/optimizer.py` |
| Walk-forward غلتان روی in-sample (پیش‌فرض ۳ فولد) با بهینه‌سازی مجدد در هر فولد و ارزیابی OOS؛ Monte Carlo bootstrap (۱۰۰۰ نمونه)؛ Stress (نوسان ×۲، اسپرد ×۳، قطع داده، شکاف قیمتی)؛ Sensitivity (±۱۰٪ پارامترها و ±۱ ATR با تشخیص cliff) | تمام‌شده + تست واحد/یکپارچه | `aat_strategy_lab/walkforward.py`, `montecarlo.py`, `stress.py`, `sensitivity.py` |
| دروازه‌های G1–G12 با سیاست `policy.yaml` و محاسبهٔ قطعی؛ گزارش `combined` در `strategy.validation_reports`؛ فعال‌سازی Paper فقط با همهٔ Gها پاس و دو تأییدکنندهٔ متفاوت؛ فرضیه‌سازی قطعی از آماره‌های داده و چرخهٔ کامل تحقیق با CLI `python -m aat_strategy_lab research`، `list`، `activate-paper` | تمام‌شده + تست واحد/یکپارچه | `aat_strategy_lab/gates/`, `research.py`, `cli.py` |
| تست‌ها: واحد، golden (اثر انگشت بک‌تست ثابت)، no-lookahead روی DataGateway واقعی با کندل‌های مسموم آینده، یکپارچه (چرخهٔ تحقیق + persist + گیت فعال‌سازی) | تمام‌شده؛ ۱۸۵ تست پاس؛ CI شامل `tests/golden` شد | `tests/unit/test_strategy_lab.py`, `tests/golden/`, `tests/integration/test_no_lookahead.py`, `tests/integration/test_strategy_lab_pipeline.py` |
| `strategy_research_agent` متصل به LLM Gateway موجود: پرامپت شامل آماره‌های in-sample، خانواده‌های مجاز، قالب‌ها و بازه‌های پارامتر؛ مدل فقط JSON ساختاری (`family`, `asset_class`, `params`, `rationale`) پیشنهاد می‌دهد نه کد؛ اعتبارسنجی Pydantic (`extra=forbid`) + تطابق `asset_class` + `validate_params` (بازه‌ها و `fast<slow`) قبل از مولد قطعی کد؛ در نبود provider/خطای شبکه/JSON نامعتبر/پارامتر خارج از سیاست، فرضیه‌سازی قطعی جایگزین می‌شود و دلیل در `summary.proposal` ثبت می‌شود؛ هر تماس در `ops.llm_usage` با `agent=strategy_research_agent` لاگ می‌شود؛ `--no-llm` برای دور زدن LLM | تمام‌شده + تست واحد (JSON سالم/نامعتبر/خارج از سیاست/fallback) و تست یکپارچه با LLMGateway واقعی و provider ساختگی؛ روی `aat_dev` بدون provider، اجرای بدون `--family` با `source=deterministic_fallback` کار کرد | `libs/strategy_lab/src/aat_strategy_lab/research_agent.py`, `llm.py`, `research.py`, `cli.py` |
| اجرای واقعی روی `aat_dev`: `research --symbols AAPL --timeframe 1d --family trend_following --trials 12` (۶۱ معاملهٔ train، ۲۷ معاملهٔ OOS، بازده OOS ۳٫۷٪، Sharpe ۰٫۶۶) و `research --symbols AAPL,MSFT,NVDA --family breakout --trials 10` (۲۳۹ و ۱۴۱ معامله، بازده OOS ۹٫۶٪، Sharpe ۰٫۲۹؛ ۷ از ۱۲ دروازه پاس، G3/G6/G8/G9/G10 رد) | هر دو اجرا `optimized` شدند و فعال‌سازی Paper برایشان مسدود است چون همهٔ Gها پاس نشده‌اند | — |

محدودیت‌ها و باقی‌ماندهٔ فاز ۳:
- VectorBT نصب/آزموده نشد؛ موتور event-driven مرجع است (ADR-0003).
- سندباکس کانتینری short-lived (بدون شبکه/secret، read-only) نیاز به Docker دارد و در فاز استقرار اضافه می‌شود؛ فعلاً AST scan + اجرای محدود درون‌پردازه‌ای است.
- endpointهای بخش ۲٫۴ سند ۰۳ (`/strategies`, `/strategies/research-runs`, `activate`) در `apps/api` اضافه نشده‌اند؛ فعلاً از CLI استفاده می‌شود.
- ایجنت `strategy_research_agent` به LLM Gateway وصل است؛ روی `aat_dev` هنوز `LLM_GATEWAY_URL`/`LLM_GATEWAY_TOKEN` تنظیم نشده، بنابراین اجراهای واقعی فعلاً از فرضیه‌سازی قطعی استفاده می‌کنند (با تنظیم provider، JSON ساختاری استفاده می‌شود).
- Survivorship (ترکیب تاریخی شاخص‌ها)، مدل funding متغیر رمزارز و مسیر Paper runtime در فاز ۵/۶ تکمیل می‌شود.

## فاز ۴ — مدیریت سرمایه و ریسک — تمام‌شده (بارگذاری پوزیشن باز/خمسهٔ همبستگی/اسپرد به فاز ۵ موکول شد)

| مورد | وضعیت | محل |
|---|---|---|
| هستهٔ قطعی ریسک (`aat_risk`): خط لولهٔ R001–R020 با ترتیب اجباری، توقف در اولین reject، حالت resize برای R009/R013/R014/R015/R016/R017، مسیر جداگانهٔ خروج (فقط R001–R006، R011، R012، R018-اسپرد) و ثبت `halted` برای R007/R008 بدون بستن خروج | تمام‌شده + تست واحد | `libs/risk_kernel/src/aat_risk/rules.py` |
| سیاست ریسک: `RiskPolicy` از `core.risk_policies.params`، پیش‌فرض‌های سند ۰۶، hard floor (ریسک هر معامله ≤ ۰٫۵٪، اهرم ≤ ۰)، `create_policy` فقط افزایشی با audit (`risk.policy.changed`) | تمام‌شده + تست واحد و یکپارچه | `aat_risk/policy.py`, `aat_risk/store.py` |
| حجم‌دهی مرجع (docs/06 §4): گرد کردن رو به پایین به `lot_step`، تبدیل ارز، بررسی `min_notional`؛ تست مرجع EURUSD → ۰٫۰۷ لات؛ تریلینگ استاپ فقط در جهت کاهش ریسک | تمام‌شده + تست واحد و property (Hypothesis: هرگز عبور از بودجهٔ ریسک) | `aat_risk/sizing.py`, `aat_risk/trailing.py` |
| تصمیم امضاشده: `RiskDecision` با HMAC-SHA256، شناسهٔ قطعی `uuid5(portfolio_id:decision_ref)`، `decided_at` از ساعت تزریقی؛ persist تکرارپذیر در `risk.risk_decisions` (یک ردیف برای هر `decision_ref`) + audit `risk.decision.made` + علامت `halted` در `risk.daily_state` | تمام‌شده + تست واحد و یکپارچه | `aat_risk/kernel.py`, `aat_risk/store.py` |
| Kill switch: فعال‌سازی با دامنهٔ global/portfolio/strategy (idempotent)، رفع فقط با دو تأییدکنندهٔ متفاوت و دلیل، audit `risk.kill_switch.triggered/released`؛ سیاست پیش‌فرض سراسری در migration `0010_risk_kernel` (schema `risk`: `risk_decisions`, `daily_state`, `kill_switch`) | migration روی `aat_dev` و `aat_test` اجرا شد + تست یکپارچه | `infra/migrations/versions/0010_risk_kernel.py`, `aat_risk/store.py` |
| تست منفی R001–R020: برای هر قاعده حداقل یک سناریوی رد/resize و یک مرز دقیق؛ همهٔ سفارش‌های غیرمجاز رد می‌شوند | تمام‌شده؛ ۲۹ تست واحد/پراپرتی و ۷ تست یکپارچه پاس | `tests/unit/risk/test_rules_negative.py`, `test_sizing.py`, `test_kernel.py`, `tests/property/test_risk_invariants.py`, `tests/integration/test_risk_kernel_pipeline.py` |
| سرویس مستقل `apps/risk-kernel` (پکیج `aat_risk_service`، فرایند جدا) با endpointهای داخلی بخش ۳ سند ۰۳: `POST /internal/risk/evaluate` (ورودی `TradeIntentDraft` → `RiskDecision` امضاشده، تکرار با همان کلید همان تصمیم ذخیره‌شده را برمی‌گرداند)، `POST /internal/risk/portfolio-check` (بررسی وزن‌های پیشنهادی با R015/R016/R017)، `POST /internal/risk/emergency-halt` (kill switch + `risk.daily_state.halted=true` + رویداد `risk.kill_switch.triggered` در `ops.outbox` + audit، همه در یک تراکنش و پاسخ پس از commit)، `POST /internal/risk/verify-signature` (امضا + انقضا با `max_decision_age_s` سیاست)؛ توکن سرویس اختیاری `INTERNAL_SERVICE_TOKEN` و کلید امضا `RISK_SIGNING_KEY`؛ پاسخ خطاها RFC 7807 | تمام‌شده + تست واحد و یکپارچه روی PostgreSQL واقعی (TestClient با ساعت و کلید تزریقی) | `apps/risk-kernel/src/aat_risk_service/{service,schemas,settings}.py`, `tests/unit/risk/test_service_helpers.py`, `tests/integration/test_risk_kernel_service.py` |
| بارگذاری `RiskContext` از DB (`aat_risk.context_loader`): پرتفوی/سرمایه‌گذار/قانونی، حساب، ابزار، کندل بستهٔ `signal_bar_ts` با `received_at <= now` و میانگین حجم ۲۰ کندل، خانوادهٔ استراتژی، استقرار فعال، رژیم از `intel.agent_runs`، `risk.daily_state` روز، kill switchهای فعال، نرخ تبدیل ارز از `market_data.bars`، سشن بازار قطعی؛ نبود دادهٔ لازم = 422 `risk-context-unavailable` (fail-closed، بدون عدد ساختگی) | تمام‌شده + تست واحد (سشن) و یکپارچه؛ روی `aat_dev` و `aat_test` migration `0010` اعمال شد | `libs/risk_kernel/src/aat_risk/context_loader.py`, `libs/risk_kernel/src/aat_risk/store.py` (`load_decision`, `emergency_halt`) |

| Portfolio core (`aat_portfolio`, `libs/portfolio`): snapshot NAV در `core.portfolio_snapshots` (migration `0011_portfolio_core`، idempotent با audit `portfolio.snapshot.recorded`)، NAV از `risk.daily_state`، PnL روزانه/هفتگی/ماهانه از snapshotها با فیلتر `as_of <= now` و `null` در نبود داده، جداسازی نقش‌ها (`admin`/`compliance` همه؛ `viewer`/`trader` فقط scope خود؛ binding بدون scope دسترسی ندارد؛ دادهٔ سرمایه‌گذار فقط `compliance`/`admin`) | تمام‌شده + تست واحد و یکپارچه روی PostgreSQL واقعی؛ migration روی `aat_dev` و `aat_test` اجرا شد | `libs/portfolio/src/aat_portfolio/{domain,store}.py`, `infra/migrations/versions/0011_portfolio_core.py`, `tests/unit/portfolio/test_portfolio_domain.py`, `tests/integration/test_portfolio_core.py` |
| Cross-Portfolio Risk Controller (`aat_risk.cross_portfolio` + قاعدهٔ `R021 CROSS_PORTFOLIO_EXPOSURE`): Exposure تجمعی سرمایه‌گذار (مجموع `gross_exposure` همهٔ پرتفوی‌هایش از آخرین snapshot با `as_of <= now`) + notional سفارش جدید در برابر `total_nav × cross_portfolio_max_exposure_pct`؛ برابری با سقف مجاز؛ خروج از R021 معاف؛ `equity` از snapshot تازه‌تر از ۶۰ ثانیه اگر باشد؛ سرمایه‌گذار چندپرتفویی بدون snapshot کامل = 422 `risk-context-unavailable` (fail-closed) | تمام‌شده + تست واحد، یکپارچه و اتصال به `POST /internal/risk/evaluate` | `libs/risk_kernel/src/aat_risk/{cross_portfolio,rules,context,context_loader}.py`, `tests/unit/risk/test_cross_portfolio.py`, `tests/integration/test_risk_kernel_service.py` |

| `POST /internal/risk/connectivity` + جدول `risk.connectivity_status` (migration `0012_risk_connectivity`): ثبت وضعیت اتصال venue با audit روی تغییر وضعیت؛ `reported_at` آینده 422؛ قطع اتصال venue پرتفوی → `connectivity_ok=false` و رد R002 تا گزارش وصل مجدد | تمام‌شده + تست واحد و یکپارچه؛ migration روی `aat_dev` و `aat_test` اجرا شد | `libs/risk_kernel/src/aat_risk/{store,context_loader}.py`, `apps/risk-kernel/src/aat_risk_service/{service,schemas}.py`, `tests/integration/test_risk_kernel_service.py` |
| Kill switch خودکار روی R007/R008: در همان تراکنش `persist_decision`، kill switch دامنهٔ پرتفوی با `triggered_by=system`، دلیل `R007_DAILY_LOSS_LIMIT`/`R008_DRAWDOWN_STOP`، outbox و audit ثبت می‌شود (idempotent)؛ ورودهای بعدی R006 می‌گیرند | تمام‌شده + تست یکپارچه | `libs/risk_kernel/src/aat_risk/store.py` |
| Watchdog مستقل (`python -m aat_risk_service.watchdog`): پایش `/healthz` با timeout پیش‌فرض ۱۰ ثانیه؛ نوشتن اتمیک فایل `KILL_SWITCH_FILE` با وضعیت `no_new_orders` در قطعی و حذف آن پس از بازگشت؛ منطق قطعی با تزریق probe/sleep/clock | تمام‌شده + تست واحد | `apps/risk-kernel/src/aat_risk_service/watchdog.py`, `tests/unit/risk/test_watchdog.py` |
| API عمومی بخش‌های ۲٫۵ و ۲٫۶ سند ۰۳: `GET /portfolios`, `GET /portfolios/{id}`, `GET /portfolios/{id}/positions`, `GET /investors`, `POST /investors/{id}/legal-activation` (فقط compliance + audit `legal.activation.changed`)، `GET /risk/status`, `GET /risk/policies`, `POST /risk/policies` (فقط risk_admin + دو تأییدکنندهٔ متفاوت + دلیل؛ نسخهٔ جدید + audit)، `POST /risk/kill-switch` (trader+)، `POST /risk/kill-switch/{id}/release` (risk_admin + دو تأییدکننده)؛ توکن HS256 با `API_AUTH_SECRET` (نبود = 503 fail-closed)، scope پرتفوی با `aat_portfolio.domain`، خطاها RFC 7807؛ نبود داده `null`/لیست خالی | تمام‌شده + تست واحد (توکن/نقش) و یکپارچه روی PostgreSQL واقعی | `apps/api/src/aat_api/{auth,main,schemas}.py`, `libs/risk_kernel/src/aat_risk/status.py`, `libs/portfolio/src/aat_portfolio/store.py`, `tests/unit/test_api_auth.py`, `tests/integration/test_public_api_phase4.py` |

تصمیم‌های اجرایی این برش‌ها در `docs/adr/0004-risk-kernel-implementation-decisions.md`، `docs/adr/0005-risk-kernel-service.md`، `docs/adr/0006-portfolio-core-and-cross-portfolio-controller.md` و `docs/adr/0007-risk-watchdog-connectivity-public-api.md` ثبت شد.

باقی‌ماندهٔ فاز ۴ (وابسته به جدول‌های فاز ۵):
- بارگذاری `open_positions` در `RiskContext` با migration `0013_trading_execution` انجام شد (از `trading.positions`). خوشهٔ همبستگی و اسپرد همچنان خالی/`None` است (نیاز به جدول اسپرد/خوشه در برش بعد).
- endpointهای بخش ۲٫۴ سند ۰۳ (آزمایشگاه استراتژی) طبق STATUS فاز ۳ هنوز فقط CLI دارند.

## فاز ۵ — معاملات آزمایشی خودکار — در جریان (برش ۱ تمام‌شده)

| مورد | وضعیت | محل |
|---|---|---|
| جدول‌های `trading`: `decisions`, `orders` (با `state_version` و ایندکس یکتای ورود)، `order_events` و `fills` (فقط افزایشی با trigger)، `positions` (ایندکس یکتای پوزیشن باز)، و `ops.reconciliation_issues` | migration `0013_trading_execution` روی `aat_dev` و `aat_test` اجرا شد + تست یکپارچه | `infra/migrations/versions/0013_trading_execution.py` |
| ماشین حالت سفارش و پوزیشن دقیقاً طبق جدول‌های سند ۰۵ §۱ و §۲: توابع خالص `transition_order`/`transition_position`، گذار نامجاز `InvalidTransition`، ثبت هر گذار با optimistic locking (`WHERE state=:expected AND state_version=:v`)، `order_events` با `seq` صعودی، audit و outbox در همان تراکنش | تمام‌شده + تست واحد و یکپارچه | `libs/execution/src/aat_exec/{state_machine,store}.py`, `tests/unit/execution/test_state_machine.py` |
| موتور اجرا (`aat_exec.engine.ExecutionEngine`): بررسی تطابق کلید idempotency و تصمیم ریسک، idempotency با کلید تصمیم (`trading.decisions.idempotency_key` یکتا؛ تکرار همان `order_id` را بدون ارسال دوباره برمی‌گرداند)، `order_id`/`position_id`/`fill_id` با UUIDv7، ثبت سفارش پیش از فراخوانی venue، `UNKNOWN_SUBMIT` در timeout/خطا بدون هیچ ارسال مجدد و قفل حساب تا reconciliation | تمام‌شده + تست یکپارچه روی PostgreSQL واقعی | `libs/execution/src/aat_exec/{engine,ids,errors}.py`, `tests/integration/test_execution_service.py` |
| سفارش محافظ خودکار: پس از هر fill ورود (کامل یا جزئی) پوزیشن در `PENDING_PROTECTION` با `stop_price` تصمیم ساخته می‌شود و سفارش `stop` با `reduce_only=true` و کلید مشتق‌شدهٔ `<decision_ref>:sl` فرستاده می‌شود؛ با ack پوزیشن `OPEN_PROTECTED`؛ در رد/ابهام stop، پوزیشن `ERROR_UNPROTECTED` با audit سطح P1 و `flatten` فوری بازار `reduce_only=true` | تمام‌شده + تست یکپارچه (مسیر موفق و مسیر رد stop) | `libs/execution/src/aat_exec/engine.py` |
| بستن دستی: `POST /internal/execution/positions/{id}/flatten` با سفارش بازار `reduce_only=true` و قیمت مرجع آخرین کندل قابل مشاهده (`ts <= now`, `received_at <= now`؛ نبود کندل 422 `no-reference-price`)؛ ثبت تصمیم `flatten`، محاسبهٔ `realized_pnl` و لغو stop باقی‌مانده در venue پس از بستن پوزیشن؛ تکرار flatten روی پوزیشن بسته 409 | تمام‌شده + تست یکپارچه | `libs/execution/src/aat_exec/engine.py`, `apps/execution/src/aat_exec_service/service.py` |
| آداپتور Paper قطعی و درون‌حافظه (`PaperBrokerAdapter`): سفارش بازار در قیمت مرجع، limit در صورت عبور یا resting، stop به‌صورت resting تا fill/cancel، idempotency با `client_order_id`، fee اختیاری، پوزیشن خالص از fillها | تمام‌شده + تست واحد | `libs/execution/src/aat_exec/{adapter,paper}.py`, `tests/unit/execution/test_paper_adapter.py` |
| reconciliation (`run_reconciliation`): حل `UNKNOWN_SUBMIT` از سفارش‌های باز venue (`found` → `ACKNOWLEDGED`/`PARTIALLY_FILLED`/`FILLED`؛ `not_found` → `REJECTED` با کد `RECONCILE_NOT_FOUND`)، مقایسهٔ سفارش‌ها و پوزیشن‌های باز DB با venue و ثبت issueهای P1/P2 در `ops.reconciliation_issues` با audit (بدون تکرار issue حل‌نشده)؛ issue حل‌نشده حساب را برای سفارش جدید قفل می‌کند | تمام‌شده + تست واحد (توابع خالص `diff_open_orders`/`diff_positions`) و تست یکپارچه | `libs/execution/src/aat_exec/{reconcile,engine}.py`, `tests/unit/execution/test_reconcile.py` |
| restart recovery (`recover_on_startup`): سفارش‌های `SUBMITTING` به `UNKNOWN_SUBMIT` می‌روند (بدون ارسال مجدد) و reconciliation اجرا می‌شود؛ هر پوزیشن باز بدون stop فعال `reduce_only` در venue، issue P1 `POSITION_UNPROTECTED` می‌گیرد و فوراً flatten می‌شود | تمام‌شده + تست یکپارچه | `libs/execution/src/aat_exec/engine.py` |
| قواعد خروج قطعی (`aat_exec.monitoring.evaluate_position`): stop hit، target hit و trailing بر پایهٔ ATR فقط در جهت کاهش ریسک و پس از شرط `activate_after_rr` | تمام‌شده + تست واحد | `libs/execution/src/aat_exec/monitoring.py`, `tests/unit/execution/test_monitoring.py` |
| سرویس مستقل `apps/execution` (پکیج `aat_exec_service`) با endpointهای داخلی بخش ۴ سند ۰۳: `POST /internal/execution/orders` (هدر اجباری `Idempotency-Key` برابر `decision_ref`، بررسی امضا و سن تصمیم با `RISK_SIGNING_KEY` و `DECISION_MAX_AGE_S`/`EXIT_DECISION_MAX_AGE_S`، پاسخ 202)، `POST /internal/execution/positions/{id}/flatten`، `GET /internal/execution/health`؛ endpointهای کمکی `POST /internal/execution/reconcile` و `/recover`؛ توکن سرویس اختیاری `INTERNAL_SERVICE_TOKEN`؛ خطاها RFC 7807 | تمام‌شده + تست یکپارچه روی PostgreSQL واقعی | `apps/execution/src/aat_exec_service/{service,schemas,settings}.py` |
| اتصال به فاز ۴: `RiskContext.open_positions` از `trading.positions` بارگذاری می‌شود (notional و open_risk با `contract_size` و نرخ FX قابل مشاهده)؛ `GET /api/v1/portfolios/{id}/positions` از همان جدول می‌خواند | تمام‌شده + تست یکپارچه | `libs/risk_kernel/src/aat_risk/context_loader.py`, `tests/integration/test_execution_service.py` |
| API عمومی بخش ۲٫۷ سند ۰۳: `GET /orders`, `GET /positions`, `GET /trades`, `POST /orders/{id}/cancel`, `POST /positions/{id}/flatten` (cancel/flatten از طریق سرویس Execution با کلاینت تزریق‌پذیر) + `open_positions` در `/overview` | تمام‌شده + تست یکپارچه | `apps/api/src/aat_api/main.py`, `apps/api/src/aat_api/execution_client.py`, `tests/integration/test_public_api_phase5.py` |
| چک‌ها: `ruff check/format`, `mypy --strict` (۱۵۰ فایل، ۰ خطا)، `lint-imports` (۱۱ قرارداد)، `pytest tests` کامل سبز | تمام‌شده | `pyproject.toml` |

تصمیم‌های اجرایی این برش در `docs/adr/0008-execution-service-and-trading-tables.md` ثبت شد.

باقی‌ماندهٔ فاز ۵:
- ~~adapterهای واقعی Paper (Alpaca paper، OANDA demo، Kraken test/paper) با `@pytest.mark.venue`~~ — تمام‌شده: `libs/execution/src/aat_exec/venues.py` (`AlpacaPaperAdapter`, `OandaDemoAdapter`, `KrakenPaperAdapter`).
- دورهٔ پیوستهٔ Paper (پیشنهاد ۳۰ روز) طبق شرط خروج فاز ۸؛ اجرای زمان‌بندی‌شدهٔ reconciliation/recovery هر ۶۰ ثانیه و در استارت — scheduler اختیاری در `apps/execution` (`enable_scheduler=True`) با recovery در استارت + گزارش connectivity.
- ~~ثبت ردیف `trading.fills` از روی venue در reconciliation وقتی fill جزئی از سفارش باز در venue پیدا شود~~ — تمام‌شده (`_reconcile_fills` + `avg_filled_price` در `VenueOrderView`).
- ~~گزارش خودکار connectivity به risk-kernel (`/internal/risk/connectivity`)~~ — تمام‌شده (نوشتن مستقیم `risk.connectivity_status` در scheduler).
- ~~خوشهٔ همبستگی در `RiskContext`~~ — تمام‌شده (`_load_correlation_cluster` از `feature_store` correlation_v1). اسپرد (`spread_bps`) همچنان `None` (نیاز به منبع spread).
- ~~endpointهای عمومی بخش ۲٫۷ سند ۰۳ (`/orders`, `/positions`, `/trades`, cancel/flatten) در `apps/api`~~ — تمام‌شده (cancel/flatten از طریق سرویس Execution).
- ~~endpointهای عمومی بخش ۲٫۴ آزمایشگاه استراتژی (`/strategies`, detail, backtests, validations, research-runs, activate, retire)~~ — تمام‌شده در `apps/api`.
- اسپرد (`spread_bps`) در `RiskContext` همچنان `None` (نیاز به منبع spread).

## فاز ۶

شروع نشده است.

## P2 کد-محور (بدون حساب/دادهٔ واقعی)

- موتورهای استراتژی `price_action` و `session_adr` به strategy lab اضافه شدند.
- ماژول‌های `market_structure`، `session_levels` و تست‌های واحد آن‌ها اضافه شدند.
- فایل‌های cron/systemd برای audit verify و اسکریپت `scripts/audit_verify.sh` اضافه شدند.


## ممیزی معماری سراسری — 2026-12-30

مبنای این snapshot: بررسی Read-only کد شاخه `main` در commit `f79ae3a498a61a404c2c5c1703afeb7c4ccce7ed`. این بررسی به رایانه Windows، working tree محلی، PostgreSQL محلی، ترمینال Forexer یا سرویس‌های در حال اجرا دسترسی نداشت و هیچ تستی اجرا نکرد. بنابراین وضعیت‌های این بخش، شواهد کد مخزن هستند و تأیید عملیاتی محلی محسوب نمی‌شوند.

اسناد ممیزی:
- `docs/architecture/current-state-audit.md`
- `docs/architecture/target-architecture.md`
- `docs/architecture/implementation-matrix.md`
- `docs/architecture/data-flow.md`

یافته‌های تعیین‌کننده:
1. `DataGateway.get_bars` با `instrument_id`، `timeframe`، `ts <= as_of` و `received_at <= as_of` داده می‌خواند؛ `get_instrument(symbol, venue)` نیز انتخاب صریح Venue را پشتیبانی می‌کند. ریسک اصلی، مسیرهای بالادستی انتخاب Instrument بدون Venue صریح است.
2. Trainer اصلی HMM و LightGBM جهت را ثبت می‌کند؛ وجود `meta_model.py` به‌تنهایی چرخه کامل OOF training، evaluation، registry، promotion و inference را اثبات نمی‌کند.
3. Agent graph فعلی از technical/regime و مدل جهت رأی می‌سازد و macro/news/sentiment/correlation را عمدتاً به‌عنوان context ضمیمه می‌کند؛ این هنوز Chief چندعاملی کامل با حل تعارض horizon-aware نیست.
4. هفت خانواده در block catalogue تعریف شده‌اند، اما مسیر research و search space باید از نظر فعال‌سازی واقعی تمام خانواده‌ها تکمیل شود.
5. Opportunity Engine در شاخه hardening از ریسک تخمینی نصف payoff و هزینه صفر پیش‌فرض خارج شده است: زیان مورد انتظار، هزینه، ارز ارزش‌گذاری، حدضرر و هدف صریح و اعتبارسنجی می‌شوند. اتصال این ورودی‌ها به CostModel و FX conversion، اثبات کالیبراسیون احتمال و اعتبارسنجی مسیر کامل ریسک هنوز باقی است؛ تا آن زمان برای تصمیم معاملاتی نهایی مجاز نیست.
6. بازبینی شاخه‌ها در 2026-12-30 انجام شد: زنجیره‌های لازم ادغام شده‌اند و PR باز باقی نمانده است. شاخه‌های قدیمی‌تر Forexer/MT5 و execution به‌دلیل تکراری بودن یا عقب‌بودن از main بسته شدند؛ هیچ‌کدام نباید بدون مقایسه مجدد مبنای توسعه قرار گیرند.
7. شاخه `feat/adx-trend-strategy` خانواده مستقل `adx_trend` را به Generator اضافه می‌کند: محاسبه Wilder +DI/-DI/ADX به‌صورت incremental و causal، آستانه قدرت روند، حدضرر/هدف مبتنی بر ATR و خروج در تضعیف یا برگشت جهت. تست واحد اختصاصی اضافه شده؛ هنوز CI و بک‌تست walk-forward تأیید نشده‌اند.

محدودیت‌های باز:
- مسیر داده Forexer، انتخاب مستقل Venue داده و بروکر، migration مشخصات و importer فقط‌خواندنی MT5 در main ادغام شده‌اند؛ آداپتر ارسال سفارش MT5 هنوز پیاده‌سازی/تأیید نشده است.
- هزینه‌های واقعی spread/commission/swap/slippage باید از داده و قرارداد بروکر اثبات شوند.
- FX/Gold fundamental coverage، OOF Meta-Learner، opportunity economics و trade learning loop نیازمند تکمیل‌اند.
- هیچ بک‌تست تازه، تست دستی، انتقال داده یا فعال‌سازی Live در این ممیزی انجام نشده است.


اصلاح فرمت کد در commit بعدی اعمال شد؛ CI خودکار push قبلی فقط به‌دلیل اختلاف `ruff format --check` روی `opportunity_engine.py` شکست خورد. این اصلاح صرفاً فرمت است؛ تست دستی جدید اجرا نشده است.


### اصلاح تکمیلی ممیزی FX/طلا — 2026-12-30

بررسی مستقیم کد main تأیید کرد که بخش مهمی از FX/Gold Macro Intelligence از قبل در main ادغام شده است: `aat_fred/cftc.py` دریافت CFTC Gold COT را پیاده می‌کند و `aat_intel/agents/macro.py` داده‌های CFTC را با فیلتر point-in-time به‌عنوان positioning context غیرجهت‌دار مصرف می‌کند. Macro Agent همچنین اختلاف نرخ کوتاه‌مدت FX و تغییرات ۲۰روزه real yields، broad USD و VIX برای طلا را محاسبه می‌کند. محدودیت‌های ثبت‌شده در `docs/09-fx-gold-fundamental-intelligence.md` همچنان پابرجاست: تقویم کامل CPI/NFP/GDP، منبع رسمی BOJ، جریان ETF طلا و داده ساختاریافته عرضه/تقاضا کامل نیستند. بنابراین شاخه واگرای FX/Gold نباید بدون مقایسه تغییرات منحصربه‌فرد با main ادغام شود.


### رفع تعارض Migration مشخصات Forexer — 2026-12-30

تعارض دو revision شماره 0019 در PR #28 حل شد. migration نهایی `0020_broker_instrument_specs` با `down_revision = 0019_gold_asset_class` در main قرار دارد؛ بخش تکراری تغییر constraint طلا حذف شده است. این migration فقط جداول مشخصات و هزینه بروکر را اضافه می‌کند و هنوز روی `aat_dev` اجرا نشده است. importer گزارش MT5 نیز ادغام شده، اما نه اجرا شده و نه داده‌ای وارد پایگاه داده شده است. پیش از اجرا باید revision واقعی دیتابیس و backup بررسی شود.


### وضعیت ادغام شاخه‌ها — 2026-12-30

- PR #3، #4، #19، #22، #23، #28 و #30 در main ادغام شده‌اند. این زنجیره شامل بک‌تست/Risk Kernel، تبدیل FX point-in-time، انتخاب Venue داده و بروکر، ممیزی تاریخچه، تنظیمات پژوهش Forexer و طلا، مشخصات قراردادی Forexer و ابزارهای فقط‌خواندنی MT5 است.
- PR #22 ابزارهای inventory و ممیزی کیفیت تاریخچه را اضافه کرد؛ هیچ تاریخچه‌ای دوباره استخراج یا منتقل نشد.
- PR #23 هفت خانواده پژوهش را با تنظیمات Forexer پوشش می‌دهد، اما spread/commission/swap همچنان باید با شواهد بروکر تأیید شوند. اجرای پژوهش یا بک‌تست محلی از این ادغام نتیجه نمی‌شود.
- PR #28 migration شماره 0020، خواندن point-in-time مشخصات، importer گزارش MT5 و جداسازی `data_venues` از `instrument_venues` را اضافه کرد. migration و importer هنوز اجرا نشده‌اند.
- ابزارهای فقط‌خواندنی export مشخصات MT5 و ثبت bid/ask در PR #30 ادغام شده‌اند؛ هنوز روی ترمینال یا پایگاه داده اجرا نشده‌اند.
- شاخه قدیمی execution-safety به دلیل تکراری‌بودن اجزای اصلی و عقب‌بودن منطق walk-forward بسته شد؛ هیچ کد قدیمی آن به main بازگردانده نشد.
- هیچ معامله زنده، migration محلی، import گزارش یا اجرای recorder انجام نشده است.


یادداشت توسعه 2026-12-30: PR #31 خانواده ADX Trend را پس از موفقیت CI و تست مرجع مستقل Wilder ادغام کرد (merge `c51c8fb`). PR #32 اصلاحات قطعی‌بودن انتخاب و شناسه فرصت را ادغام کرد. PR #33 نیز helper ارزش‌گذاری اقتصادی را با هزینه بروکر، مشخصات قرارداد و تبدیل FX نقطه‌ای اضافه و ادغام کرد؛ این helper هنوز به خط لوله runtime تولید/رتبه‌بندی فرصت متصل نیست و به‌تنهایی آمادگی معامله را ثابت نمی‌کند. PR #34 سند بالادستی `GOVERNING_SPECIFICATION.md` را در ریشه مخزن ثبت کرد.


## مرجع بالادستی و ترتیب فازها — 2026-12-30

- سند مرجع اجرایی پروژه: `GOVERNING_SPECIFICATION.md`، نسخه ۱.۰؛ از طریق PR #34 در `main` ادغام شد (commit `5b9a171d5c2c645e6b49af4799b2a63f72cfd3a1`).
- این سند بر ترتیب توسعه و معیارهای پذیرش حاکم است. وجود فایل، کلاس، خانواده استراتژی یا تست به‌تنهایی به معنی تکمیل قابلیت نیست.
- ممیزی Phase 0 و ثبت شکاف‌های Phase 1 در `docs/architecture/current-state-audit.md` و `docs/architecture/implementation-matrix.md` به‌روزرسانی شد.
- اصلاحات PR #35 در main ادغام شده‌اند: انتخاب Venue صریح در آموزش ML، جلوگیری از فعال‌سازی خودکار مدل‌های تازه‌آموزش‌دیده، و حذف releaseهای FRED با زمان انتشار تخمینی از خواندن Point-in-Time.
- ترتیب بعدی مطابق سند: تکمیل داده و اعتبارسنجی Phase 1، سپس Price Action، Session & ADR، اخبار/اقتصاد، مشتقات و Cross-Market، توسعه ML، تجمیع سیگنال، بک‌تست و Paper. Live همچنان غیرفعال و نیازمند تأیید مستقل است.

### تکمیل زیرساخت بک‌تست چندبازاری — 2026-12-30

- مرجع حاکم همچنان `GOVERNING_SPECIFICATION.md` نسخه ۱.۰ است. تکمیل کد یا سبزشدن CI به‌تنهایی به معنی اثبات سودآوری یا تکمیل پذیرش Phase 1 نیست.
- PR #35 انتخاب Venue صریح در آموزش ML، جلوگیری از promotion خودکار مدل‌های تازه‌آموزش‌دیده و حذف releaseهای FRED با زمان انتشار تخمینی را ادغام کرد. PR #36 پیش‌فرض‌های نامعتبر اندازه قرارداد را برای Forex/Gold حذف کرد. PR #37 مشخصات مؤثر ابزار را به Risk Kernel بک‌تست متصل کرد. PR #38 محاسبهٔ realized/unrealized P&L و financing را با contract size در هر دو موتور تک‌نمادی و پرتفویی یکسان کرد.
- گزارش‌های سودآوری Forex/Gold که پیش از اصلاح P&L و contract size تولید شده‌اند، برای تصمیم‌گیری معتبر نیستند و باید با کد اصلاح‌شده دوباره تولید شوند.
- PR #40 در main ادغام شد: مسیر صریح Bybit Spot برای BTC-USD و ETH-USD با انتخاب Venue، مشخصات کانونی ابزار، هزینه‌های per-symbol، funding صفر برای Spot و الزام Market Context برای Forex/Gold/Crypto. تنظیمات هزینهٔ Bybit فرض پژوهشی‌اند، نه نرخ تأییدشدهٔ حساب: spread ثابت ۵ bps، commission برابر ۵٫۵ bps در هر سمت و slippage مدل‌شده؛ USD/USDT parity فرض شده و ریسک depeg پوشش داده نشده است.
- batch پژوهش 1h اکنون ۸ خانواده از جمله `adx_trend` را برای Forex، Gold و Crypto پوشش می‌دهد. فرمان اجرا روی پایگاه دادهٔ محلی موجود: `.\tools\strategy_research\run_forexer_h1_research.ps1 -Asset all -Trials 15 -WalkForwardFolds 3`. این فرمان فقط پژوهش/بک‌تست می‌کند و معاملهٔ زنده‌ای فعال نمی‌کند.
- CI خودکار کد، type check، تست‌های واحد/قرارداد و integration را تأیید می‌کند؛ با این حال پژوهش walk-forward روی پایگاه دادهٔ محلی پس از اصلاح P&L هنوز اجرا و گزارش نشده است. بنابراین هیچ ادعای سودآوری جدید یا مجوز Paper/Live ثبت نمی‌شود. تاریخچهٔ موجود باید استفاده شود؛ استخراج مجدد داده یا migration دیتابیس برای این مرحله لازم نیست.
- PR #39 موتور Price Action علّی و PriceActionAgent را به LangGraph متصل کرد؛ PR #44 خانواده مستقل `price_action_structure` را با امتیازدهی قابل تنظیم اضافه کرد. امتیازها evidence score هستند، نه احتمال موفقیت. MTF confluence و lifecycle نواحی باقی‌اند.
- PR #43 موتور Session & ADR و SessionAgent را به LangGraph اضافه کرد: پنجره‌های IANA/DST، overlap چندگانه، rollover روز فارکس در ۱۷:۰۰ نیویورک و ADR فقط از روزهای کامل‌شده. این Agent نیز context-only است و رأی جهت‌دار نمی‌دهد.
- گام اجرایی بعد: تکمیل خانواده‌های مستقل London Momentum و New York Continuation، تقویم رویدادهای اقتصادی و منبع رسمی BOJ، ETF flows و عرضه/تقاضای طلا، داده‌های مشتقات و Cross-Market، OOF Meta-Learner و حلقه یادگیری/پایش. بک‌تست تا پایان این مراحل متوقف می‌ماند.


### اتصال موتور و ایجنت Price Action — PR #39 — 2026-12-30

- موتور Price Action روی کندل‌های بسته‌شده و فقط داده‌های قابل مشاهده در as_of کار می‌کند؛ swingها پس از بسته‌شدن کندل‌های تأییدکننده قابل مشاهده‌اند.
- ساختار HH/HL/LH/LL، BOS/CHoCH، liquidity sweep، equal levels، FVG، order-block candidate، supply/demand و candle patterns تولید می‌شود.
- PriceActionAgent به‌عنوان گره مستقل LangGraph اجرا می‌شود و خروجی آن به chief context اضافه می‌شود؛ `directional_vote_input=false` است و confidence صرفاً completeness ویژگی‌ها را نشان می‌دهد، نه احتمال موفقیت.
- این PR شواهد کد و CI است، نه اثبات مزیت معاملاتی. استراتژی مستقل price_action_structure، scoring و multi-timeframe confluence هنوز باقی‌اند. Session/ADR Agent مستقل نیز هنوز وجود ندارد.


### تکمیل اولیه Price Action structure — PR #44 — 2026-12-30

- خانواده مستقل `price_action_structure` به‌صورت جدا از قالب قدیمی `price_action` به Strategy Generator اضافه شد.
- ورود بر اساس Swing تأییدشده با کندل‌های سمت راست، BOS، liquidity sweep، FVG retest و تأیید کندلی امتیازدهی می‌شود.
- وزن مؤلفه‌ها، حداقل امتیاز، cooldown، ATR/structural stop و خروج ساختاری قابل تنظیم‌اند. امتیاز خروجی احتمال موفقیت نیست.
- قالب قدیمی برای سازگاری حفظ شده است؛ H1 research batch در این PR تغییر نکرده و خانواده جدید هنوز در batch فعال قرار نگرفته است.
- CI PR #44 موفق است؛ این فقط صحت کد و آزمون‌های علّی را نشان می‌دهد، نه سودآوری. MTF confluence و OOS هنوز انجام نشده‌اند.

### اتصال Session & ADR Engine و Agent — commit 07af925 — 2026-12-30

- موتور `aat_data.sessions` جلسات Tokyo/London/New York را با timezoneهای IANA و DST محاسبه می‌کند و overlapها را حفظ می‌کند.
- روز معاملاتی فارکس در 17:00 نیویورک roll می‌شود؛ ADR فقط از روزهای کامل‌شده محاسبه می‌شود و روز جاری از میانگین حذف است.
- `SessionAgent` به LangGraph متصل است و خروجی را به chief context می‌دهد؛ `directional_vote_input=false`.
- این اتصال به‌تنهایی استراتژی معاملاتی نمی‌سازد. Asia breakout، London momentum، New York continuation و Session reversal باید به خانواده‌های مستقل تولید و ارزیابی‌شونده تبدیل شوند.


## توقف بک‌تست به دستور کاربر — 2026-12-30

- کاربر صریحاً خواسته است کار روی بک‌تست متوقف بماند و پس از پایان سایر مراحل توسعه، برای بازگشت به اصلاح بک‌تست به او یادآوری شود.
- در دوره توقف، هیچ بک‌تستی اجرا نمی‌شود، تنظیمات research batch تغییر نمی‌کند، موتور بک‌تست اصلاح نمی‌شود و داده تاریخی دوباره استخراج نخواهد شد.
- PR #39 موتور و عامل مستقل Price Action را ادغام کرد؛ PR #43 موتور و عامل Session & ADR را ادغام کرد؛ PR #44 خانواده مستقل و علّی `price_action_structure` را اضافه کرد. هر سه CI موفق داشتند و هیچ‌یک به batch پژوهش دست نزدند.
- PR #38 و PR #40 پس از درخواست توقف، توسط فرایند دیگری در main ادغام شدند. این ادغام‌ها مجوز ادامه کار بک‌تست نیستند و هیچ اقدام دیگری در این حوزه انجام نمی‌شود.
- مراحل باقی‌مانده: خانواده‌های مستقل Session، تقویم رویدادهای اقتصادی CPI/NFP/GDP و تصمیم‌های بانک مرکزی با منبع رسمی BOJ، جریان ETF و عرضه/تقاضای طلا، مشتقات و Cross-Market، تکمیل چرخه OOF Meta-Learner و اتصال یادگیری/پایش معاملات.
- پس از اتمام مراحل غیر‌بک‌تستی بالا، بازگشت به اصلاح موتور و اعتبارسنجی بک‌تست به کاربر یادآوری شود. Live همچنان غیرفعال است.


## Governing specification v1.1 adoption — 2027-01-01

- PR #118 merged to main as `a87e6c8f79d58890c885cadfe7c2f83037d5edf9`; the authoritative development plan is `GOVERNING_SPECIFICATION_v1.1.md`.
- Hard constraints now in force: no new market-data extraction until all non-backtest coding is complete; existing local Forexer/market data is used without requiring Neon; Bloomberg and Reuters/LSEG and other professional providers are in scope subject to actual access and licensing; backtests/research remain paused until G10; no unnecessary Vercel deployments; Live remains explicitly human-gated.

## Execution safety audit — 2027-01-01

- Source review confirmed that `flatten_position` returned a prior rejected/canceled flatten order forever because the idempotency key did not distinguish a new attempt. A definitive venue rejection therefore prevented a later operator retry. PR #119 merged the fix and regression tests; terminal no-fill rejection/cancellation is retryable, while unresolved/active orders remain non-resubmittable.
- Source review confirmed that the exit/reduce/flatten path rejected R018 when spread/book data was missing, stale, invalid or above the entry threshold. This contradicted the risk-reduction principle. R018 must be entry-only; exit spread is retained as non-blocking audit telemetry. PR #119 merged the R018 fix and regression tests; spread telemetry remains auditable but cannot block risk-reducing exits.
- Unknown, submitting, acknowledged or partially-filled flatten orders must never be resubmitted until authoritative reconciliation or confirmed cancellation/rejection. Only terminal no-fill rejection/cancellation permits a new attempt.


## Verified development progress — 2027-01-01

- PR #120 is integrated at `ec30aa6395dd9677ea41bbaa45686268ee3b90c1`: ambiguous symbol resolution now fails closed unless a venue is explicit; correlation series are keyed by venue, symbol and canonical instrument ID; feature persistence uses the exact instrument IDs used to read the bars.
- PR #121 is integrated at `9ce26e589f2a9dd94a64b088f654ec4549f70865`: SessionAgent output is converted to deterministic, venue-scoped research candidates with closed-bar reference price and Price Action supporting/conflicting evidence. These records are explicitly non-tradable; probability, expected value and expiry are not fabricated.
- PR #122 is integrated at `9f5502162fb417cfaea299b11921ab2db26337ab`: StrategySignalContext, StrategySignal, AggregatedSignal and SignalCoordinator now carry canonical instrument ID and venue; coordinator resolution is by exact UUID and venue mismatch is rejected before risk evaluation.
- PR #123 is integrated at `fbfb919512f2762a8db6b9b354b9e7f65c815dcf`: FX/Gold retain the 17:00 New York trading day, Crypto uses UTC calendar days for ADR, and Forex session candidates are disabled for Crypto.
- The three CI groups for PR #122 (checks/type/lint, integration and dashboard build) passed. This is CI validation only; local database state and broker connectivity have not been re-tested here.
- The authoritative v1.1 specification now forbids all Vercel deployments while dashboard work is inactive, including preview/test deployments and deployments for backend, API, library, data, migration, test or documentation changes. No Vercel deployment was created for these PRs.
- No new market data was extracted, no Neon upload or migration was performed, and no backtest/research, Paper or Live order was run.

## Remaining non-backtest execution work — reconciled after PR #158 (2027-01-02)

The older numbered list is superseded by this reconciled sequence. Do not reopen already-integrated work merely because older entries remain in the historical log.

1. **Opportunity-to-decision orchestration — code path integrated:** `run_strategy_decision_cycle` now provides one entry point from exact PIT bars/source lineage through Strategy Runtime discovery, candidate/evidence validation, net-EV opportunity construction and ranking, StrategySignal aggregation, and the sole SignalCoordinator/Risk Kernel path. Ranked opportunities remain visible in blocked results. The `backtest_validation_deferred` blocker is deliberately preserved, so this is not permission to promote signals or execute trades. Remaining work is operational invocation wiring and evidence provisioning only after the non-backtest coding freeze.
2. **Trade outcome attribution and learning loop — code path integrated in PR #162:** entry decisions now bind exact MetaTrainingRow/optional inference IDs; positions bind their entry decision; every exit decision binds the exact position; fill receipt time and explicit fee-reporting status are persisted; closed-position attribution reconstructs contract-sized gross/net outcomes from immutable fills, requires verified financing coverage and quote-currency costs, emits immutable fee-adjusted Meta labels, and records strategy/instrument-scoped drift and retraining proposals. Remaining operational gates: apply migration 0038 only after user DB backup/approval, provision verified financing/fee evidence, and run against existing closed Paper/recorded trades. No training or promotion is run by the cycle.
3. **Fundamental/provider coverage:** gold ETF-flow and physical supply/demand contracts are implemented, but no entitled provider is connected. Actual/Consensus release ingestion is also not connected. Reuters/LSEG and Bloomberg adapters are code-integrated but operational entitlements and account-specific requests are unverified. No provider connection or data extraction before the non-backtest coding freeze is lifted.
4. **Market-context coverage:** Bybit derivatives observations/agent, FX relative momentum, and position-based currency exposure map are implemented at source level. Actual stored coverage, broader FX pair sufficiency and source freshness remain to be verified only after the coding freeze; no new data extraction now.
5. **Paper operational readiness:** complete broker-independent reconciliation, restart/recovery, monitoring and continuous Paper evidence only after the preceding code gates. Keep Live disabled; no Paper activation without explicit approval.
6. **Backtest resumption:** only after every non-backtest development phase is complete, remind the user to resume backtest-engine correction and validation. Until then, do not run backtests, research batches, optimizers or walk-forward jobs, and do not edit the backtest engine.

### Local read-only data evidence recorded on 2027-01-02

The user supplied read-only query output from local PostgreSQL `aat_dev`; no database writes or migrations were performed.

- Inventory contained 54 venue/symbol/asset/timeframe groups. Forexer has historical EUR-USD, GBP-USD, USD-JPY and XAU-USD bars; Bybit BTC-USD and ETH-USD histories are present. The local audit summary records Forexer M1 histories at approximately 5.9–6.24 million bars per instrument and Bybit M1 at approximately 1.58 million bars per instrument. These are inventory facts, not proof of uninterrupted tradable coverage.
- Structural OHLCV checks for the reviewed Forexer and Bybit series found no null OHLC, non-positive OHLC, invalid OHLC relationships or negative volume. Gap candidates must still be interpreted with venue calendars; weekends and session closures are not automatically missing data.
- Yahoo FX history contains invalid OHLC anomalies and must not replace Forexer as the primary FX source.
- The four Forexer instrument specification and cost records remain `verified=false`. Their imported commission fields are NULL; the captured `swap_mode` is `disabled_unverified`, and reported long/short values are 0.0. These are not broker-verified facts.
- User-approved temporary modeling assumption: for EUR-USD, GBP-USD, USD-JPY and XAU-USD, commission = 0 and swap = 0; the provisional broker cost model includes spread only. This is an operational assumption for current development, not a verified broker tariff or historical financing record. Revisit only if the user supplies contrary evidence or requests verification.
- The stored `market_data.spreads` sample contains 20,518 observations: EUR-USD 3,817; GBP-USD 4,602; USD-JPY 2,730; XAU-USD 9,369. Visible coverage is 2026-12-29 14:23:56 through 16:32:13 at the stored `+03:30` offset, about 2h08m rather than a full three hours.
- Mean / median / p95 / p99 spread in bps: EUR-USD 0.9376 / 0.9372 / 0.9379 / 0.9379; GBP-USD 1.6001 / 1.5642 / 1.7206 / 1.7984; USD-JPY 0.6148 / 0.6145 / 0.6145 / 0.6146; XAU-USD 1.4514 / 1.3930 / 1.6720 / 1.7829. This short sample is useful as a captured spread profile, not a full historical/session-conditioned spread model.
- No new market data was extracted, no migration was applied, and no backtest or research run was performed.

### PR #158 — Meta-Learner Phase 6 implementation (merged)

- Adds explicit operator-invoked candidate training using only trusted fee-adjusted labels and exact persisted OOF evidence; candidate artifacts remain inactive.
- Adds append-only `ml.meta_inference_logs` with exact model identity and hashes for canonical feature row, ordered schema and inference vector; analysis service returns the log ID.
- Adds migration `0037_meta_inference_logs` to the repository only. It has not been applied to any user database.
- This completes the candidate-runner and inference-audit code path, not model training, model activation, walk-forward evaluation or economic validation.
- Merge commit: `d0021319aa708063bc3282415b9e0517c308a510`.
## PR #123 — multi-market session-day semantics

- Crypto is a 24/7 market and must use UTC calendar-day boundaries for ADR, not the Forexer 17:00 New York trading-day rollover.
- SessionAgent preserves the 17:00 New York Forexer trading-day rollover for FX/Gold and uses UTC calendar days for Crypto. PR #140 extends causal Session & ADR candidate generation and session-family profiles to Crypto; session outputs remain non-tradable.
- This PR uses only existing bars and synthetic tests; it performs no extraction, Neon writes, broker requests or Vercel deployment.

## PR #124 — observable MetaLearner capture and advisory runtime

- Successful analysis runs now report whether a point-in-time MetaTrainingRow was persisted, skipped or failed, including its row ID and snapshot hash when saved. Capture still requires successful Technical/Regime/Direction envelopes and source-backed market observations.
- When an exact instrument/timeframe MetaLearner is active, the service can emit an advisory-only prediction. It is never fed into StrategyCandidate, SignalAggregator, Risk Kernel or Execution; `execution_allowed=false` is part of the output contract.
- The integration test uses synthetic, timestamped source references to verify actual envelope persistence and exact-scope retrieval. It also verifies the no-active-MetaLearner path.
- No model is trained or activated by this change; OOF labels, walk-forward acceptance and after-cost economic validation remain deferred until the non-backtest prerequisites are complete.


## ممیزی تکمیلی — رأی جهت‌دار Chief و کالیبراسیون (ادغام‌شده در PR #125، commit 8eb2172)

ممیزی کد گراف تحلیل یک نقص معنایی را مشخص کرد: نسخه قبلی با lookupهای ثابت برای برچسب‌های Technical و Market Regime، احتمال‌های عددی می‌ساخت و آن‌ها را با خروجی مدل جهت ترکیب می‌کرد. این اعداد خروجی مدل کالیبره‌شده نبودند. اصلاح در PR #125 در main ادغام شده است:

- فقط پیام موفق Direction Model دارای model_ref معتبر می‌تواند احتمال جهت‌دار Chief تولید کند.
- Technical و Regime صرفاً context و conflict قابل توضیح هستند؛ confidence آن‌ها به احتمال تبدیل یا با احتمال مدل مخلوط نمی‌شود.
- در نبود مدل معتبر، Chief با وضعیت DEGRADED و direction: null پاسخ می‌دهد و علت نبود احتمال را صریح ثبت می‌کند.
- تضاد خبر، decision_confidence را تعدیل می‌کند، نه احتمال کالیبره‌شده یا probability_confidence را.
- این اصلاح بک‌تست، استخراج داده، migration، سفارش یا Deployment ایجاد نمی‌کند.

تست‌های گراف، تست‌های یکپارچه و CI روی PR و main موفق شدند. هیچ دیپلوی Vercel انجام نشد.


## ممیزی فاز خبر — Providerهای حرفه‌ای (PR #126، ادغام‌شده)

- Adapter واقعی برای LSEG Data Library Python و Reuters headlines اضافه شده است؛ از Eikon قدیمی استفاده نمی‌شود.
- Bloomberg از BLPAPI SDK پشتیبانی می‌کند، اما service/request schema باید از محصول و مجوز واقعی حساب تأمین شود؛ کد نام سرویس یا request را حدس نمی‌زند.
- Providerها در CLI فقط با تنظیمات صریح فعال می‌شوند؛ در حالت پیش‌فرض هیچ اتصال یا دریافت خبری انجام نمی‌شود.
- migration 0031 شناسه خبر Provider، نسخه، زبان، نوع محتوا، metadata و lineage اصلاحیه‌ها را اضافه می‌کند.
- خبر تکراری میان منابع، observation هر Provider را حفظ می‌کند و attribution اصلی را به منبع با trust بالاتر می‌دهد.
- نسخه اصلاح‌شده یک خبر، نسخه قبلی را supersede می‌کند؛ DataGateway و Event Impact فقط نسخه فعال را می‌خوانند.
- تست‌های واحد و PostgreSQL با داده ساختگی نوشته شده‌اند. هیچ اتصال زنده، استخراج داده، migration روی DB کاربر، سفارش یا دیپلوی انجام نشده است.
- اتصال عملیاتی Reuters/Bloomberg هنوز تأیید نشده؛ پس از اتمام کدنویسی و با مجوز حساب باید جداگانه تست شود.


## PR #127 — Bybit derivatives market data (merged)

- PR #127 merged to main as `fc2b675aa9d0edb73f3637604390d9d0aa5437d5`.
- Point-in-time funding, open interest, long/short account ratio, liquidation events and immutable order-book snapshots are represented with explicit venue/product identity, units and source timestamps.
- Parser, idempotency, schema and integration tests passed in CI. No live extraction, user database migration or order execution was performed.

## PR #128 — Bybit derivatives intelligence integration (merged)

- PR #128 merged to main as `a9301f45f254ac5fcb05d4fc896322acc41781c5`; post-merge checks, integration and dashboard CI jobs all succeeded.
- Crypto analysis now includes a Bybit derivatives context agent. It requires an exact seeded linear or inverse derivative instrument, uses point-in-time observations and a 300-second order-book freshness limit, and exposes evidence only.
- Missing/ambiguous derivatives context is visible as optional degradation and does not downgrade a valid spot-market vote. The agent has no trade-signal or execution authority.
- No new market data was extracted, no Neon migration/upload was run, and no Vercel deployment or backtest was created.

## PR #129 — FX currency-strength context (merged)

- PR #129 merged to main as `91f502a66948a5bc8f5591c3f61f8e2450975923`; post-merge checks, integration and dashboard CI jobs all succeeded.
- The correlation context now computes venue-separated FX relative momentum from aligned stored bars and explicit base/quote metadata. Pair returns are converted to signed base/quote contributions with source instrument IDs and point-in-time window timestamps.
- Currency scores require at least two distinct pairs per currency. Thin currencies remain explicitly unavailable; Forexer and Yahoo are never combined. The output is context-only and excluded from directional voting.
- This is not yet a portfolio currency-exposure map: aggregating actual open-position exposure by currency, contract size and point-in-time FX conversion remains outstanding. Broader FX pair coverage also remains necessary before most individual currencies can receive a score.
- No provider request, market-data extraction, database write, migration, backtest or deployment was part of this change.


## PR #131 — Bybit recent-trade taker-flow context (merged)

- PR #131 merged to main as `222d3cd420b66c486e242e3d585cdde964c09cd6`; post-merge checks, integration and dashboard CI jobs all succeeded.
- Adds the official public recent-trades endpoint as a source for taker-side volume imbalance. Bybit explicitly documents the trade side as the taker side.
- The parser stores a sample-level imbalance with explicit quantity unit, sample boundaries, trade counts, truncation flag and hashed execution-ID identity. It does not pretend the latest trade page is a fixed-duration volume bar.
- The derivatives intelligence agent only counts a sample when its latest trade is no more than 300 seconds old. It remains evidence-only with no execution authority.
- Adds migration `0033_taker_flow_kind` to permit the new observation kind; it is code only and has not been run against any user database.
- Uses synthetic tests only; no live request, market-data extraction, user database migration/write, backtest or deployment.



## Economic release result contract

- Added `macro_release_result` point-in-time result support to the Macro Agent.
- The agent resolves the latest visible revision per event key, requires actual value and explicit unit, preserves consensus/previous/revised-previous and computes raw actual-minus-consensus surprise.
- Publication and receipt timestamps are retained in the output and evidence/input references.
- This is not a connected Actual/Consensus provider. Provider adapters and credentials remain unavailable/planned until explicitly configured; no external data was fetched.


- Added `ingest_economic_release_results`: append-only, idempotent persistence of actual/consensus releases, raw response retention and separate source publication/local receipt timestamps. Validated with an isolated PostgreSQL integration test; no user database was touched.


## PR #140 — Multi-market Session & ADR context (merged)

- The Session & ADR strategy engine now accepts an explicit trading-day configuration. FX/Gold retain the Forexer 17:00 New York rollover; Crypto uses UTC calendar days for ADR, prior-day levels and session range grouping.
- Crypto SessionAgent analysis emits the same auditable, non-tradable candidate schema as FX/Gold. Tokyo/London/New York windows are explicitly labelled as global liquidity windows for a 24/7 market, not exchange opening hours.
- Session-dependent generator families (Asia range breakout, Session ADR, London momentum, New York continuation and Session reversal) now accept Crypto profiles. Equity remains excluded from these session-dependent families.
- Regression tests cover UTC day semantics, existing FX rollover compatibility, Crypto candidate output, supported family profiles and non-execution guarantees.
- PR #140 merged to `main` as `b1564f518f9e6484af4a75a836f5f5d3b203e040`. PR CI run `53190670270` and post-merge `main` CI run `53190842097` both passed all three groups (`checks`, `integration`, `dashboard`). No backtest, research batch, data extraction, DB migration, broker request, order or Vercel deployment was performed.


## PR #141 — Strategy family registry and independent Momentum (merged)

- Momentum is now an independent ATR-normalized impulse strategy family with its own parameter schema, threshold-crossing entries, ATR stop/target distances, maximum holding period and momentum-reversal exit. It no longer aliases the EMA-cross Trend Following template.
- Added deterministic strategy discovery keyed by exact instrument UUID, symbol, venue, asset class and canonical timeframe. Discovery returns each family’s unique template, required context, parameter schema and defaults.
- Session-dependent families are exposed only for intraday Forex/Gold/Crypto profiles when an explicit `session_context` is available; they are excluded for Equity and daily profiles. Missing context is never inferred.
- PR #141 merged to `main` as `d2417bb25845eeedc3226a2980477aed3ada8f4e`. PR CI run `53192105757` and post-merge `main` CI run `53192268187` passed all three groups (`checks`, `integration`, `dashboard`). The PR checks passed 716 unit/contract/property/golden tests.
- No backtest, research batch, training, market-data extraction, database migration, broker request, order or Vercel deployment was performed. Strategy evaluation remains paused.


## Gold fundamental evidence contracts — implementation

- Added provider-neutral, point-in-time contracts for persisted `gold_etf_flow` and `gold_supply_demand` releases. Each accepted observation requires metric, period bounds, numeric value, explicit unit, provider, source observation ID, methodology, and the release publication/receipt timestamps.
- Revision selection is deterministic per metric and period. The normalized context preserves provider, source URL, observation/revision identity, methodology and timestamps; incompatible units are never aggregated.
- MacroAgent attaches this evidence only to XAU-USD context and includes the exact source releases in AgentMessage evidence/input lineage. CFTC positioning and the existing real-yield/USD/volatility drivers remain separate.
- ETF flows and supply/demand remain context-only. They do not create a trade signal, probability, expected value or directional score.
- Provider connectivity is not claimed. No ETF or physical-market data was fetched, no credentials were configured, and no external source is considered available until an actual provider adapter and entitled account are configured.
- Synthetic unit tests cover valid ETF/supply observations, point-in-time revision selection, required provenance and rejection of invalid records.
- No database migration or user database write, market-data extraction, backtest, training, broker request, order or Vercel deployment was performed.


## نقشه مواجهه ارزی و تحلیل بین‌بازاری — PR #144

- `aat_portfolio.exposure.build_currency_exposure_map` دو لگ پایه/مظنه هر پوزیشن FX را با quantity و contract size واقعی محاسبه می‌کند؛ جهت خرید/فروش، Venue، instrument ID، قیمت mark و شناسه مشاهده حفظ می‌شود.
- تبدیل هر ارز به ارز پایه پرتفوی فقط با نرخ صریح دارای source, observation ID, venue, instrument ID, observed_at و received_at انجام می‌شود. هیچ triangulation، جایگزینی Venue، نرخ کهنه یا مقدار صفر ساختگی وجود ندارد؛ تبدیل مفقود/کهنه با مقدار تبدیل‌شده `null` و وضعیت partial گزارش می‌شود.
- `cross_market_summary` زمان تصمیم timezone-aware را در خروجی ثبت می‌کند. lead/lag با تاریخچه ناکافی، `insufficient_data` و مقادیر `null` می‌دهد، نه correlation صفرِ گمراه‌کننده.
- خوانش‌گر read-only به جدول موجود `trading.positions`، مشخصات قراردادی نسخه‌دار و تأییدشده از `market_data.instrument_specs` و کندل‌های ذخیره‌شده `market_data.bars` افزوده شد؛ دسترسی با RoleBinding پرتفوی کنترل می‌شود. فقط پوزیشن‌های باز Forex و نرخ‌های تبدیل دقیق روی venue انتخاب‌شده (پیش‌فرض Forexer) از همان پایگاه داده مصرف می‌شوند؛ contract size از مشخصات نسخه‌دار و تأییدشده در زمان تصمیم گرفته می‌شود. اگر mark موجود نباشد/کهنه باشد محاسبه fail-closed است؛ نرخ تبدیل مفقود/کهنه به‌صورت unconverted گزارش می‌شود. هیچ داده بیرونی یا تازه‌ای دریافت نشده است.
- فقط fixture مصنوعی استفاده شده؛ هیچ داده بازار، DB واقعی، migration، بک‌تست، سفارش یا deployment اجرا نشده است.


## Strategy Runtime — online analytical invocation (ادغام‌شده در main)

- PR #145 در main ادغام شد؛ commit: b8bb49955c327b99379571a78500bd09b846261d.
- بستهٔ مستقل aat-strategy-runtime مرجع canonical برای registry، generator و sandbox است؛ aat-strategy-lab از طریق compatibility exports مصرف‌کنندهٔ آن باقی مانده و Intelligence بدون وابستگی به Risk Kernel یا Execution آن را فراخوانی می‌کند.
- سرویس تحلیل برای ابزار، Venue و تایم‌فریم دقیق، خانواده‌های سازگار را با کندل‌های ذخیره‌شده و قابل مشاهده در as_of اجرا می‌کند. ترتیب تاریخی، پنجرهٔ دقیق داده، source/ingest lineage، زمان دریافت و snapshot hash کنترل می‌شوند.
- اجرای هر خانواده در worker جداگانه با AST allowlist، process isolation و timeout انجام می‌شود؛ فقط نتیجهٔ آخرین کندل بسته‌شده برگردانده می‌شود. هیچ fill، PnL، position، sizing یا order شبیه‌سازی نمی‌شود.
- خانواده‌های وابسته به Session فقط با payload واقعی و PIT عامل Session و سطوح/ADR معتبر فعال می‌شوند. خارج از پنجرهٔ جلسه not_applicable و در فقدان شواهد unavailable_context ثبت می‌شود؛ batch در صورت کمبود زمینه degraded خواهد بود.
- خروجی‌ها با شناسهٔ قطعی، پارامترها، source refs و snapshot hash در گزارش تحلیل و جدول intel.strategy_runtime_runs ثبت می‌شوند. همهٔ candidateها غیرقابل‌اجرا هستند؛ probability، expected value و expiry تولید نمی‌شوند و handoff به Signal Pipeline عمداً تا تکمیل دروازه‌های اقتصادی/مدل متوقف است.
- دامنهٔ پشتیبانی runtime: Forex، Gold و Crypto. Equity خارج از دامنهٔ جاری است.
- CI روی PR #145 (run 1270) و پس از ادغام روی main (run 1271) در هر سه گروه checks، integration و dashboard موفق شد.
- migration 0034_strategy_runtime_runs فقط به مخزن افزوده شده و روی دیتابیس کاربر اجرا نشده است؛ ذخیره‌سازی این قابلیت در محیطی که هنوز به revision 0034 مهاجرت نکرده، تا اجرای مجاز migration فعال نخواهد شد. هیچ دادهٔ جدیدی دریافت نشده و هیچ بک‌تست، training، سفارش یا deployment انجام نشده است.


## Decision/Risk Pipeline — اتصال Runtime به مسیر تصمیم و ریسک (PR #146)

- PR #146 با commit اصلی `92bf221c6e57752aad193a514782b3ab14a4ac6d` ادغام شد.
- پل `aat_strategy_lab.runtime_signal_pipeline.process_runtime_batch` خروجی واقعی Strategy Runtime را با هویت دقیق ابزار، Venue، دارایی، تایم‌فریم، زمان تصمیم و snapshot hash به قرارداد Signal Pipeline متصل می‌کند.
- عبور از پل مستلزم شواهد مستقل و هم‌زمان است: Direction Model فعال، کالیبراسیون پذیرفته‌شده، model ref/version، احتمال جهت‌دار مستقل از confidence، انطباق دقیق snapshot و زمان، هزینهٔ معامله و نقدشوندگی تأییدشده با منبع و زمان مشاهده، ارز ارزش‌گذاری، محاسبهٔ net EV مثبت و سیاست انقضای صریح.
- محاسبهٔ net EV فقط با ورودی‌های هم‌ارز انجام می‌شود: `p × gross_payoff − (1 − p) × expected_loss − transaction_cost`. هیچ احتمال یا هزینه‌ای از روی confidence یا حدس ساخته نمی‌شود.
- Aggregator شواهد مدل/کالیبراسیون/اقتصاد ناسازگار را رد می‌کند. model provenance، calibration، cost/liquidity refs و timestampها تا SignalCoordinator و audit payload حفظ می‌شوند.
- SignalCoordinator همچنان تنها مسیر عبور به Risk Kernel و Paper است؛ تصمیم ریسک امضاشده، binding دقیق portfolio/account، expiry و idempotency موجود حفظ شده‌اند. هیچ مسیر مستقیمی از Strategy Runtime به Execution اضافه نشده است.
- چهار blocker قابل‌رفع فقط پس از دریافت شواهد معتبر کنار گذاشته می‌شوند. blocker مستقل `backtest_validation_deferred` عمداً باقی می‌ماند؛ بنابراین candidateهای فعلی Runtime هنوز به coordinator نمی‌رسند.
- تست انتها‌به‌انتها با fixture مصنوعی، مسیر Runtime → Aggregator → SignalCoordinator → Risk Kernel → PaperBrokerAdapter را بررسی می‌کند. در آن تست، blocker بک‌تست فقط روی fixture حذف شده و این کار در مسیر تولید مجاز نیست.
- محدودیت عملیاتی: این تغییر هیچ Direction Model فعال، provider هزینه یا منبع نقدشوندگی جدیدی فعال نکرده است. بدون شواهد واقعی از این منابع، پل fail-closed باقی می‌ماند. Paper readiness و live readiness تأیید نشده‌اند.
- PR CI run 1289، post-merge CI run 1290 و مستندات CI run 1291 در هر سه گروه checks، integration و dashboard موفق شدند.
- هیچ داده‌ای دریافت نشد؛ migration دیتابیس اجرا نشد؛ بک‌تست یا آموزش مدل انجام نشد؛ هیچ سفارش واقعی یا deployment ایجاد نشد.


## PR #152 — approved Family-to-Regime policy and risk-gate diagnostics

- Applies the exact user-approved matrix from `دستور اصلاح شش ایراد مانع آزمون با داده.md` to Risk Kernel defaults; `crisis_shock` remains empty.
- Removes implicit family fallback from the backtest Risk Adapter. Backtest, optimizer and walk-forward paths require the canonical family identity; research passes it through to Walk-Forward, while sensitivity preserves it during parameter perturbation.
- Adds `risk_gate` diagnostics to single-symbol and portfolio backtest results: generated/evaluated signals, approved/resized/rejected counts and rejection counts by R-code.
- Adds `create_family_regime_policy_version`, which creates a new append-only policy version using the supplied approver. It is an explicit operator function and was not executed; no database was changed.
- Only existing test fixtures/call sites were adjusted to supply the required family. No new tests were authored. Backtest/research execution remains deferred.
