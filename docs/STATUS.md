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

## فاز ۲ — هوش مصنوعی و تحلیل چندجانبه — در جریان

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
| ایجنت `macro_agent`: خواندن `fred_series`های قابل مشاهده در `as_of` از طریق `DataGateway.get_releases`، محاسبهٔ `regime_bias` (risk_on/risk_off/neutral)، `policy_stance` (fed/ecb: hawkish/dovish/neutral)، `key_rates` و `upcoming_events` (خالی، چون منبع تقویم نداریم)؛ قرارداد `MacroPayload`؛ در نبود سری‌های لازم `degraded` | تمام‌شده + تست واحد و یکپارچه | `libs/intelligence/src/aat_intel/agents/macro.py` |
| ایجنت `fundamental_agent` (فقط سهام): خواندن جدیدترین `sec_fundamentals` قابل مشاهده در `as_of` برای همان ابزار، محاسبهٔ ارزش منصفانه با عدد گراهام (`sqrt(22.5 × EPS × BVPS)`) و `margin_of_safety` نسبت به آخرین close، رشد درآمد/EPS سالانه/دوره‌ای، بدهی، جریان نقد عملیاتی و `sector_rank=null` (بدون دادهٔ همتا)؛ قرارداد `FundamentalPayload`؛ برای غیر سهم یا نبود داده `degraded` | تمام‌شده + تست واحد و یکپارچه | `libs/intelligence/src/aat_intel/agents/fundamental.py` |
| اتصال به گراف: `macro_agent` برای همهٔ دارایی‌ها و `fundamental_agent` فقط برای `asset_class=equity` در fan-out؛ خلاصهٔ `macro` و `fundamental` در پیلود chief و ثبت تعارض `regime_bias` مخالف جهت رأی در `conflicts`؛ رأی عددی اصلی تغییر نمی‌کند؛ `asset_class` در `service.analyze` از DB خوانده می‌شود | تمام‌شده + تست واحد و یکپارچه؛ اجرای واقعی `aat_intel analyze --timeframe 1d` روی `aat_dev`: AAPL (۶ ایجنت `ok`، `revenue_yoy=0.1506`، `eps_yoy=0.2038`)، BTC-USD و EUR-USD (۵ ایجنت `ok`، بدون fundamental)؛ `regime_bias=neutral`، `policy_stance` fed/ecb hawkish، منحنی 10Y-2Y = 0.19 | `libs/intelligence/src/aat_intel/graph/build.py`, `service.py`, `agents/base.py` |
| اجرای واقعی روی دادهٔ ۱۰ نماد (۲ رمزارز، ۳ فارکس، ۵ سهم/ETF) `1d` | ۱۰ اجرای `ok` با `correlation_agent`؛ بالاترین همبستگی: SPY/QQQ = ۰٫۹۶؛ ۱۰ ردیف `correlation_v1` در `feature_store`؛ `intel.graph_runs` و `intel.agent_runs` پر شدند؛ checkpoint در PostgreSQL | — |

### نتیجهٔ آموزش واقعی روی `aat_dev` (`1d`، ۱۰ نماد)

HMM برای هر ۱۰ نماد آموزش دید و active است. LightGBM برای هر ۱۰ نماد آموزش دید؛ Brier کالیبره در split آزمون (۲۰٪ آخر، خارج از نمونه):

| نماد | Brier کالیبره | Brier خام | Brier اقلیم‌شناسی | BSS | دقت کالیبره |
|---|---|---|---|---|---|
| BTC-USD | ۰٫۶۷۷۶ | ۰٫۷۰۶۶ | ۰٫۶۶۲۹ | −۰٫۰۲۲ | ۰٫۳۷۵ |
| ETH-USD | ۰٫۶۷۹۰ | ۰٫۷۳۶۵ | ۰٫۶۷۱۴ | −۰٫۰۱۱ | ۰٫۳۴۳ |
| EUR-USD | ۰٫۶۳۷۷ | ۰٫۶۷۷۴ | ۰٫۶۴۵۰ | +۰٫۰۱۱ | ۰٫۴۱۱ |
| GBP-USD | ۰٫۶۳۵۶ | ۰٫۶۶۶۹ | ۰٫۶۴۳۶ | +۰٫۰۱۲ | ۰٫۳۹۶ |
| USD-JPY | ۰٫۶۴۶۳ | ۰٫۶۵۹۷ | ۰٫۶۵۱۲ | +۰٫۰۰۸ | ۰٫۴۱۹ |
| AAPL | ۰٫۶۵۳۴ | ۰٫۶۵۹۲ | ۰٫۶۵۳۹ | +۰٫۰۰۱ | ۰٫۴۰۰ |
| MSFT | ۰٫۶۵۴۰ | ۰٫۶۶۶۷ | ۰٫۶۵۴۸ | +۰٫۰۰۱ | ۰٫۳۸۵ |
| NVDA | ۰٫۶۴۷۰ | ۰٫۶۶۳۸ | ۰٫۶۴۳۷ | −۰٫۰۰۵ | ۰٫۴۰۵ |
| SPY | ۰٫۶۴۳۳ | ۰٫۶۵۶۳ | ۰٫۶۴۶۴ | +۰٫۰۰۵ | ۰٫۴۴۳ |
| QQQ | ۰٫۶۴۷۵ | ۰٫۶۶۵۵ | ۰٫۶۴۶۴ | −۰٫۰۰۲ | ۰٫۴۳۲ |

گزارش کامل (سبدهای قابلیت اطمینان، Brier هر کلاس، log-loss، تقسیم‌ها و پارامترها) در `reports/brier_report.json`. تفسیر صادقانه: کالیبراسیون Brier را در همهٔ نمادها بهتر می‌کند، اما مدل جهت روی دادهٔ روزانه فقط روی فارکس و SPY/MSFT/AAPL اندکی بهتر از اقلیم‌شناسی است و روی BTC/ETH/NVDA/QQQ هنوز مهارت منفی دارد؛ این مدل‌ها نباید مبنای تصمیم معاملاتی باشند و باید با فیچرهای بیشتر و بازآموزی دوره‌ای بهتر شوند. در سه اجرای واقعی `aat_intel analyze --timeframe 1d` (BTC-USD، EUR-USD، SPY) هر چهار ایجنت `ok` بودند و رژیم از HMM آمد.

باقی‌ماندهٔ فاز ۲: ایجنت‌های `news`، `sentiment` (نیاز به منابع خبری)؛ LLM Gateway و News Pipeline و Event Impact Learning؛ تقویم رویدادهای کلان برای `upcoming_events` و دادهٔ همتا برای `sector_rank`؛ ثبت `agent_runs` با latency؛ بهبود مهارت مدل جهت (فیچرهای بیشتر، بازآموزی زمان‌بندی‌شده).

## فازهای ۳ تا ۶

شروع نشده‌اند.
