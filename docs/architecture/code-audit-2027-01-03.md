# ممیزی کد و تطبیق وضعیت پروژه AAT — 2027-01-03

**مرجع ممیزی:** `main` در commit `c58911227028f28c0b57d72e292208214ba3108b` (پس از ادغام PR #162).  
**هدف:** ثبت وضعیت قابل اثبات از روی کد برای جلوگیری از شروع مجدد کارهای تکمیل‌شده.  
**مرجع الزام‌آور ترتیب و Gateها:** `GOVERNING_SPECIFICATION_v1.2.md`.  
**نوع ممیزی:** بررسی read-only سورس، ساختار مخزن، قراردادها، orchestration، migrations و نقاط اتصال. هیچ کد اجرایی، دیتابیس، بروکر یا provider فراخوانی نشد.

## 1. قواعد تفسیر وضعیت

- **CODE-INTEGRATED:** پیاده‌سازی در main وجود دارد و مسیر کد/قرارداد قابل ردیابی است.
- **CODE-PARTIAL:** بخشی از قابلیت وجود دارد اما اتصال یا رفتار لازم ناقص است.
- **EXTERNAL-EVIDENCE-PENDING:** کد آماده است ولی credentials، entitlement، داده واقعی، migration یا وضعیت محیطی اثبات نشده است.
- **DEFERRED-BY-USER:** طبق دستور کاربر نباید تا اجازه/شرط مقرر اجرا شود.
- **NOT-CERTIFIED:** از سورس به‌تنهایی نمی‌توان عبور Gate یا آمادگی عملیاتی را نتیجه گرفت.

وجود فایل یا تست به‌تنهایی معیار تکمیل نیست. این ممیزی «وجود کد» را از «آمادگی محیط و شواهد واقعی» جدا می‌کند.

## 2. موارد تکمیل‌شده در سطح کد — تکرار توسعه ممنوع مگر باگ مشخص

### 2.1 Data contracts و Point-in-Time access — CODE-INTEGRATED
- Canonical bar/timeframe contracts و محاسبه data version: `libs/data/src/aat_data/canonical.py`.
- DataGateway برای bars، releases، news، spreads، liquidity، derivatives، order-book و نسخه‌های instrument specification/cost با فیلترهای `as_of` و `received_at`: `libs/data/src/aat_data/gateway.py`.
- در news و release هر دو publication و receipt time کنترل می‌شوند؛ نسخه‌های superseded و داده‌های صریحاً غیرقابل استفاده برای PIT فیلتر می‌شوند.
- ingestion و قراردادهای append-only/idempotent برای economic release results در `libs/data/src/aat_data/ingest.py`.
- این موارد به معنی تأیید کامل داده‌های ذخیره‌شده یا صحت receipt timestamp تاریخچه قدیمی نیست.

### 2.2 Market context و داده مشتقات Bybit — CODE-INTEGRATED / EXTERNAL-EVIDENCE-PENDING
- قراردادهای funding، OI، long/short ratio، liquidation، order-book snapshot و recent-trade taker flow در آداپترهای Bybit و migrationهای 0032/0033 پیاده شده‌اند.
- `libs/intelligence/src/aat_intel/agents/derivatives.py` این مشاهدات را به‌صورت evidence-only به تحلیل Crypto متصل می‌کند؛ freshness و هویت derivative instrument کنترل می‌شوند.
- Order-book REST snapshot به‌عنوان snapshot ذخیره می‌شود، نه تاریخچه delta؛ recent-trade imbalance نیز sample statistic است، نه bar با بازه ثابت.
- live coverage، freshness واقعی و اجرای migrationها در محیط کاربر تأیید نشده‌اند.

### 2.3 News، Macro و Calendar — CODE-INTEGRATED / EXTERNAL-EVIDENCE-PENDING
- آداپترهای opt-in برای LSEG Data Library/Reuters و Bloomberg BLPAPI در کد وجود دارند؛ Bloomberg service/request schema عمداً به entitlement واقعی واگذار شده است.
- FRED/ALFRED، CFTC و تقویم‌های رسمی Fed/BLS/BEA/ECB/BOE/BOJ/Eurostat/ONS و منابع رسمی ژاپن در کد قرار دارند.
- News revision lineage و superseded filtering در مسیر داده پیاده شده است.
- قرارداد ذخیره‌سازی Actual/Consensus/Previous/Revision و محاسبه surprise وجود دارد؛ **provider متصل و تأییدشده برای Actual/Consensus در کد ممیزی‌شده احراز نشد**.
- کد قراردادهای point-in-time برای Gold ETF flow و supply/demand و مصرف آن‌ها در Macro Agent وجود دارد؛ **adapter/provider واقعی ETF و supply-demand احراز نشد**.
- هیچ‌یک از موارد بالا، اتصال زنده، مجوز استفاده، retention entitlement یا پوشش داده را اثبات نمی‌کند. هیچ provider در این ممیزی فراخوانی نشد.

### 2.4 Price Action، Session و Strategy Families — CODE-INTEGRATED با شکاف پوشش
- لایه داده Session/ADR و Price Action در `libs/data/src/aat_data/` وجود دارد.
- Agentهای Session و Price Action در گراف Intelligence تعریف و متصل شده‌اند.
- Strategy Runtime مستقل در `libs/strategy_runtime/src/aat_strategy_runtime/` با registry، generator، sandbox، کنترل پنجره داده، lineage، worker isolation و timeout پیاده شده است.
- خانواده‌های session و price-action و ADX در strategy registry/generator موجودند؛ خروجی‌های تحلیلی و session candidates غیرقابل‌اجرا باقی می‌مانند.
- Runtime خانواده‌های سازگار Forex/Gold/Crypto را با داده بسته‌شده و PIT اجرا می‌کند؛ Equity خارج از دامنه runtime جاری است.
- این پیاده‌سازی، اثبات کیفیت یا سودآوری خانواده‌ها، OOS performance، یا کامل بودن همه ترکیب‌های Session/Regime نیست.

### 2.5 Strategy Runtime → Opportunity/Signal → Economics → SignalCoordinator → Risk — CODE-INTEGRATED, FAIL-CLOSED
- `run_strategy_decision_cycle` مسیر یکپارچه را در Strategy Lab فراهم می‌کند.
- `runtime_signal_pipeline.py` هویت candidate/batch و شواهد مدل/کالیبراسیون/اقتصاد را کنترل می‌کند.
- Opportunity ranking و StrategySignal aggregation، economics و SignalCoordinator به مسیر Risk Kernel متصل‌اند.
- SignalCoordinator تنها مسیر مجاز handoff به Risk/Paper است؛ اتصال مستقیم Runtime به Execution وجود ندارد.
- در نبود Direction Model فعال و کالیبره، cost/liquidity evidence معتبر، net EV و expiry، مسیر fail-closed است.
- blocker مستقل `backtest_validation_deferred` عمداً باقی است. بنابراین یکپارچگی کد به معنی عبور candidateهای تولیدی یا اجازه اجرای معامله نیست.

### 2.6 OOF و MetaLearner — CODE-INTEGRATED؛ کار توسعه‌ای تکراری ممنوع
این حوزه قبلاً تکمیل و در main ادغام شده است. موارد زیر دوباره به‌عنوان کار باقی‌مانده تعریف نشوند:
- Walk-forward OOF fold planning، temporal ordering، purge/embargo و fold-scoped input validation: `aat_ml/oof.py`, `fold_data.py`.
- اجرای specialist OOF، artifact/model-version linkage و persistence پیش‌بینی‌ها: `oof_runner.py`, `oof_persistence.py`.
- اتصال trusted OOF evidence به MetaTrainingRow و بازاعتبارسنجی hash/version/time lineage: `trusted_meta_evidence.py`, `meta_evidence.py`.
- snapshot immutable با source refs، hash و idempotency: `meta_training_data.py`.
- ساخت dataset و training candidate runner: `meta_training_dataset.py`, `meta_training_runner.py`.
- Meta walk-forward، acceptance/calibration contracts و candidate registry separation: `meta_walk_forward.py`, `meta_walk_forward_runner.py`, `meta_walk_forward_acceptance.py`, `registry.py`.
- inference adapter و feature contract: `meta_inference.py`, `meta_features.py`.
- trade outcome attribution، fee/financing coverage، label lineage، drift/retraining proposals و position-fill links در PR #162 و migration 0038.
- **مرز مهم:** هیچ آموزش واقعی، OOF market-data run، Meta walk-forward research یا candidate promotion در این ممیزی اجرا یا تأیید نشده است. Migration 0038 فقط در کد است و روی DB کاربر اعمال نشده. بنابراین زیرساخت کد تکمیل‌شده است، ولی مدل فعال/کالیبره و شواهد داده‌ای تولیدی هنوز احراز نشده‌اند.

### 2.7 Risk Kernel و Execution Safety — CODE-INTEGRATED با موانع عملیاتی
- Risk policy، hard floors، family/regime checks، risk context و signed decisions در `libs/risk_kernel/` و service موجودند.
- Execution Engine دارای state transitions، optimistic locking، append-only order events، audit/outbox، idempotency، risk decision binding، reduce-only و position-specific flatten است.
- PaperBrokerAdapter دارای کنترل reduce-only و reserved quantity، fill accounting و fee calculation است؛ اما adapter درون‌حافظه‌ای است و به‌تنهایی Paper پایدار/قابل‌بازیابی عملیاتی نیست.
- MT5BrokerAdapter در `libs/execution/src/aat_exec/mt5_adapter.py` فقط read-side است؛ submit/cancel عمداً غیرفعال‌اند.
- source-level safety پیاده است؛ اتصال بروکر، recovery پس از restart، isolation محیط Paper و عملیات end-to-end تأیید نشده‌اند.

## 3. یافته‌های باز و موانع واقعی

### 3.1 Policy coverage برای Gold — کد نیازمند اصلاح/تصمیم
در `libs/risk_kernel/src/aat_risk/policy.py`، مقدار `DEFAULT_ALLOWED_INSTRUMENTS` شامل EUR-USD، GBP-USD، USD-JPY، BTC-USD و ETH-USD است و **XAU-USD در فهرست پیش‌فرض نیست**. این با دامنه Forex + Gold + Crypto سند حاکم هم‌راستا نیست و باید پیش از پذیرش Gold در مسیر ریسک اصلاح شود. این مورد صرفاً مستندسازی نیست؛ یک شکاف واقعی در کد است. تا اصلاح، نباید ادعا شود Gold از policy پیش‌فرض عبور می‌کند.

### 3.2 Actual/Consensus و Gold ETF / supply-demand providers — CODE-PARTIAL
- downstream schema، ingestion contract و PIT selection برای actual/consensus وجود دارد؛ provider adapter عملیاتی و تأییدشده در کد ممیزی‌شده احراز نشد.
- ETF flow و supply/demand observation contracts وجود دارند؛ منبع/adapter عملیاتی وجودش احراز نشد.
- UK/Japan short-rate series برخی proxy هستند و نباید به‌عنوان policy rate رسمی معرفی شوند.
- provider credentials، entitlement و پوشش revisions هنوز اثبات نشده‌اند.

### 3.3 Local data/storage / migrations — EXTERNAL-EVIDENCE-PENDING
- DataGateway از SQLAlchemy Engine استفاده می‌کند و منطق آن به Neon اختصاصی نیست؛ اما این به‌تنهایی وجود adapter عملیاتی کامل برای انتقال/مهاجرت storage یا استقلال کامل runtime از Neon را ثابت نمی‌کند.
- migrationهای 0034 (Strategy Runtime persistence) و 0038 (trade outcome learning) در repo هستند؛ اعمال آن‌ها روی DB کاربر تأیید نشده است.
- آخرین ممیزی read-only قبلی در `aat_dev` ساختار داده را بررسی کرده بود؛ formal G10 certification، revision فعلی DB و تطبیق کامل تمام Gateها هنوز ثبت نشده است.
- هیچ داده‌ای در این ممیزی خوانده/تغییر داده نشد.

### 3.4 Risk policy mismatch — CODE-PARTIAL
- `XAU-USD` در default allowed instrument list نیست؛ این مورد مانع صریح policy پیش‌فرض برای Gold است.
- هر تغییر policy نسخه‌دار باید با سازوکار append-only و approval صریح انجام شود؛ helper ساخت policy version نباید خودکار اجرا شود.
- خانواده‌های مجاز باید مطابق ماتریس مصوب کاربر باقی بمانند؛ `crisis_shock` باید خالی بماند.

### 3.5 Paper readiness — NOT-CERTIFIED
- PaperBrokerAdapter در حافظه اجرا می‌شود؛ persistence/restart recovery را به‌تنهایی فراهم نمی‌کند.
- MT5 adapter فقط read-only است؛ adapter سفارش‌گذار واقعی/مجاز و تأییدشده وجود ندارد.
- isolation حساب/DB، reconciliation واقعی، failure recovery، مانیتورینگ و runbook نصب‌شده روی محیط عملیاتی احراز نشده‌اند.

### 3.6 Backtest / model evidence — DEFERRED-BY-USER
- موتور بک‌تست در `libs/strategy_lab/src/aat_strategy_lab/engine.py` وجود دارد؛ موجود بودن آن به معنی اعتبارسنجی LEAN parity، event-driven execution، FX conversion، contract/PnL، cost realism یا Gateهای G1–G12 نیست.
- Strategy Runtime عمداً blocker `backtest_validation_deferred` را نگه می‌دارد.
- طبق دستور کاربر، اصلاح/اعتبارسنجی موتور، training پژوهشی، walk-forward روی داده بازار، backtest، optimization و research batch تا پایان همه مراحل غیربک‌تستی و یادآوری به کاربر **ممنوع/متوقف** باقی می‌مانند.

## 4. وضعیت Gateها طبق شواهد کد

| فاز سند v1.2 | وضعیت منطبق با کد | نتیجه |
|---|---|---|
| G0 Foundation | بخش بزرگی از قراردادها، API، CI، audit و dashboard موجود است؛ محیط Linux، زمان‌بندی و استقرار عملیاتی کامل اثبات نشده | CODE-PARTIAL / NOT-CERTIFIED |
| G1 Data | PIT gateway، ingestion و provider adapters موجود؛ local storage lifecycle، migration state و formal data certification باز | CODE-PARTIAL / EXTERNAL-EVIDENCE-PENDING |
| G2 Market Context / Broker Specs / Costs | spread/spec/cost schema و Forexer tooling موجود؛ verified coverage و slippage/liquidity model کامل اثبات نشده | CODE-PARTIAL |
| G3 Strategy Engines | Session/Price Action/ADX/registry/runtime موجود؛ policy coverage و تمام family/context combinations کامل اثبات نشده | CODE-PARTIAL |
| G4 News/Fundamental | LSEG/Bloomberg adapter contracts، official calendars و macro analysis موجود؛ actual/consensus و gold ETF/supply providers و entitlements باز | CODE-PARTIAL |
| G5 Derivatives/Cross-Market | Bybit derivatives, taker-flow, correlation و FX exposure code موجود؛ live coverage و broader source completeness باز | CODE-PARTIAL |
| G6 ML/Feature Store/MetaLearner | OOF، Meta snapshot/dataset/training/evaluation/inference و trade outcome learning code integrated؛ training واقعی و active calibrated model اجرا/اثبات نشده | CODE-INTEGRATED / EXTERNAL-EVIDENCE-PENDING |
| G7 Signal/Opportunity | runtime decision cycle، opportunity/economics/aggregator/coordinator integration موجود؛ production evidence gates عمداً fail-closed | CODE-INTEGRATED / BLOCKED BY EVIDENCE |
| G8 Risk/Execution | Risk Kernel، signed intents، reduce-only، flatten/reconciliation code موجود؛ XAU default policy omission و operational broker recovery باز | CODE-PARTIAL |
| G9 End-to-End | synthetic integration مسیر را پوشش می‌دهد؛ migrationها و محیط واقعی/پایدار Paper تأیید نشده | NOT-CERTIFIED |
| G10 Data Audit | ابزار و ممیزی read-only قبلی وجود دارد؛ formal gate-by-gate certification و DB revision reconciliation کامل نیست | PARTIAL / NOT-CERTIFIED |
| G11 Backtest | کد موتور وجود دارد؛ validation و research اجرا نشده | DEFERRED-BY-USER |
| G12 Paper | adapter و execution contracts موجود؛ Paper operational readiness تأیید نشده | NOT-CERTIFIED |
| G13 Live | MT5 order operations disabled؛ live approval/adapter/readiness وجود ندارد | BLOCKED / NOT-AUTHORIZED |

## 5. ترتیب اقدام‌های باقی‌مانده، بدون بازکردن کارهای تمام‌شده

1. **اصلاح policy coverage طلا**: بررسی تمام نقاطی که allowed instrumentها را محدود می‌کنند؛ XAU-USD باید در صورت دامنه مصوب وارد policy پیش‌فرض شود، بدون بازکردن سقف‌های ریسک یا تغییر ماتریس family/regime.
2. **تکمیل اتصال providerهای بنیادی**: Actual/Consensus/Revision provider و providerهای ETF flow / gold supply-demand، با entitlement و provenance؛ کدنویسی/fixture فقط تا پایان فازهای غیر‌بک‌تستی.
3. **تکمیل storage/data lifecycle مستقل از Neon**: adapter و migration/recovery path واقعی، بدون نوشتن به Neon یا تغییر DB کاربر.
4. **تکمیل پوشش Strategy family/context**: فقط شکاف‌های واقعی در family registry، session windows، profileهای FX/Gold/Crypto و family-to-regime policy؛ از بازنویسی Runtime و OOF پرهیز شود.
5. **تکمیل Risk/Execution/Paper operational code**: به‌ویژه recovery، reconciliation، persistence و محیط ایزوله Paper؛ MT5 read-only فعلاً سفارش‌گذار نیست.
6. **تکمیل G0–G10 و شواهد محیطی read-only**: فقط پس از تکمیل کدنویسی غیربک‌تستی و با دسترسی مجاز به محیط محلی؛ هیچ migration/write یا استخراج داده بدون اجازه.
7. پس از بسته‌شدن همه مراحل غیربک‌تستی، کاربر باید برای بازگشت به **اصلاح و اعتبارسنجی موتور بک‌تست** یادآوری شود. تا آن زمان هیچ بک‌تست، research batch یا training job پژوهشی اجرا نشود.
8. Paper و Live فقط طبق Gateهای سند حاکم و تأیید صریح انسانی.

## 6. کارهایی که در این ممیزی انجام نشد

- هیچ تست جدیدی نوشته یا اجرا نشد.
- هیچ migration روی PostgreSQL محلی یا Neon اجرا نشد.
- هیچ داده‌ای ingest، backfill، حذف یا اصلاح نشد.
- هیچ provider، MT5 terminal یا Bybit endpoint فراخوانی نشد.
- هیچ OOF، آموزش مدل، calibration، walk-forward پژوهشی، backtest، optimization یا research batch اجرا نشد.
- هیچ Paper/Live activation، سفارش بروکر یا Vercel deployment انجام نشد.

## 7. قانون جلوگیری از ممیزی و توسعه تکراری

پیش از هر PR آینده، ابتدا همین سند و implementation matrix خوانده شود. هر capability که در بخش 2 با CODE-INTEGRATED ثبت شده، **کار جدید محسوب نمی‌شود**. فقط در صورت مشاهده باگ مشخص، تغییر قرارداد حاکم یا شواهد جدید متناقض، ممیزی محدود همان مسیر مجاز است؛ نه بازگشایی کامل آن حوزه. پس از هر PR ادغام‌شده، همین سند و STATUS/implementation matrix با SHA جدید main به‌روزرسانی شوند.

---
**محدودیت این snapshot:** این سند ممیزی کد در commit مشخص‌شده است، نه گواهی محیط production. وضعیت DB، credentials، entitlements، داده زنده و readiness باید جداگانه و با شواهد قابل مشاهده تأیید شوند.
