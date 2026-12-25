# ۰۸ — ساختار تست‌ها، CI و برنامهٔ تحویل

## ۱. سطوح تست

| سطح | مسیر | ابزار | محتوا |
|---|---|---|---|
| واحد | `tests/unit/` | pytest | domain logic، محاسبات ریسک، حجم‌دهی، متریک‌های عملکرد، ماشین حالت |
| قرارداد | `tests/contract/` | pytest + pydantic | schema پیام ایجنت، رویدادها، پاسخ API، سازگاری نسخه |
| پراپرتی | `tests/property/` | Hypothesis | عدم تجاوز از سقف ریسک، یکنواختی گرد کردن حجم، عدم دورتر شدن حد ضرر، عدم تکرار سفارش |
| منفی ریسک | `tests/unit/risk/test_rules_negative.py` | pytest | هر قاعده R001–R020 حداقل یک سناریوی رد + یک مرز؛ معیار: ۱۰۰٪ رد |
| امنیت | `tests/security/` | pytest | prompt injection، دسترسی ایجنت به ابزار ممنوع، عدم افشای secret در لاگ/پاسخ |
| بدون نشت اطلاعات | `tests/integration/test_no_lookahead.py` | pytest | مسموم‌سازی دادهٔ آینده؛ نتیجه بک‌تست و تحلیل نباید تغییر کند |
| بک‌تست طلایی | `tests/golden/` | pytest | runهای مرجع با `data_version` ثابت؛ خروجی باید بازتولیدپذیر باشد |
| یکپارچه | `tests/integration/` | testcontainers (postgres, nats) | سرویس‌ها با هم: risk → execution با venue شبیه‌ساز؛ reconciliation؛ restart recovery |
| E2E Paper | `tests/e2e/` | compose | مسیر کامل از کندل تا سفارش Paper در محیط sandbox |
| بازیابی | `tests/ops/` | scripts | بازیابی از backup و تطبیق زنجیرهٔ audit |

هر تست باید قابل اجرای محلی با `uv run pytest <path>` باشد. تست‌های وابسته به شبکه/بروکر واقعی در CI اجرا نمی‌شوند و با `@pytest.mark.venue` علامت‌گذاری می‌شوند.

## ۲. CI (GitHub Actions یا معادل)

هر PR باید این گیت‌ها را پاس کند:

1. `ruff check` و `ruff format --check`
2. `mypy --strict` روی `libs/`، `apps/api`، `apps/risk-kernel`، `apps/execution`
3. `import-linter` (قواعد وابستگی سند ۰۱)
4. `pytest tests/unit tests/contract tests/property tests/security tests/unit/risk/test_rules_negative.py` (بدون نیاز به سرویس)
5. `pytest tests/integration` با سرویس‌های testcontainers
6. `alembic upgrade head` روی DB خالی + بررسی `downgrade` یا ثبت معافیت
7. `npm run build` و `tsc --noEmit` برای داشبورد
8. بررسی ممنوعیت: جست‌وجوی `langgraph|openai|anthropic` در `libs/risk_kernel` و `libs/execution` و `apps/risk-kernel` و `apps/execution` → باید صفر نتیجه باشد
9. جست‌وجوی secret در diff (gitleaks)

در `main`، علاوه بر این، nightly: golden backtests، تست بازیابی، و اسکن وابستگی‌ها.

## ۳. معیارهای پذیرش (نگاشت به بخش ۱۳ معماری پایه)

| حوزه | تست/شاهد |
|---|---|
| داده | تست ستون‌های `published_at`, `received_at`, `data_version` در هر ingest run |
| تحلیل | اعتبارسنجی schema خروجی ایجنت‌ها با `as_of` و `evidence` |
| ML | گزارش ارزیابی خارج از نمونه در MLflow + ثبت نسخه |
| اخبار | تست de-dup، تشخیص منبع/زمان/دارایی، Event Impact با حداقل نمونه |
| استراتژی | بک‌تست با `cost_model` اجباری؛ نبود `cost_model` = خطای اجرا |
| اعتبارسنجی | گزارش combined G1–G12؛ فعال‌سازی Paper بدون آن غیرممکن |
| ریسک | ۱۰۰٪ رد در تست منفی |
| اجرا | تست idempotency: دو تلاش با یک کلید = یک سفارش در venue؛ تست UNKNOWN_SUBMIT = عدم ارسال مجدد |
| پرتفوی | تست جداسازی: کاربر پرتفوی A نمی‌تواند دادهٔ B را بخواند |
| امنیت | تست عدم افشای کلید در لاگ، پاسخ خطا، payload ایجنت |
| بازیابی | تست عملی restore در `tests/ops` |
| مانیتورینگ | هشدارهای Prometheus برای قطع heartbeat، خطای سفارش، شکست audit |
| داشبورد | API هیچ fallback دادهٔ ساختگی ندارد؛ تست contract برای `null` به‌جای دادهٔ جعلی |

## ۴. برنامهٔ تحویل فازها (با قابلیت کار موازی روی موتورهای بازار)

هر فاز با یک «چک‌لیست خروج» بسته می‌شود و در `docs/STATUS.md` ثبت می‌شود.

### فاز ۰ — پایه (Foundation)
- workspace، CI، compose (postgres+timescale, nats, redis, mlflow)
- migrations اولیه برای `core`, `market_data`, `audit`, `ops`
- `aat_core.contracts` نسخهٔ ۱.۰ (رویدادها، پیام ایجنت، RiskDecision)
- Vault dev، RBAC اولیه، ثبت audit append-only با تست زنجیره
- `apps/api` با `/status` و `/overview` (خواندن واقعی از DB)
- چارچوب گراف LangGraph با گره‌های stub و checkpointer
- **خروج**: دادهٔ معتبر در DB، audit زنجیره‌ای، CI سبز، داشبورد skeleton که وضعیت واقعی را نشان می‌دهد.

### فاز ۱ — موتورهای سه بازار
- `aat_data`: raw/processed/feature layers، ingest runها، نسخه‌بندی، فیلتر `as_of`
- `aat_forex` (ذرخ‌های مقدماتی EURUSD، GBPUSD، USDJPY)، `aat_equities` (شرکت‌های بزرگ، فناوری، ETFها)، `aat_crypto` (BTC، ETH، اسپات)
- شاخص‌های تکنیکال پایه، داده‌های بنیادی از SEC/FMP (با `published_at`)، کلان از FRED، تقویم
- **خروج**: دریافت، ذخیره و پردازش دادهٔ معتبر از هر سه بازار با تست no-lookahead. می‌تواند با سه تیم موازی انجام شود چون `aat_data` مشترک است.

### فاز ۲ — هوش مصنوعی و تحلیل چندجانبه
- ایجنت‌های `macro`, `fundamental`, `technical`, `news`, `sentiment`, `market_regime` (HMM), `correlation`, `chief`
- LightGBM نسخهٔ اول برای طبقه‌بندی جهت با احتمالات کالیبره (Platt/isotonic) و گزارش Brier/کالیبراسیون
- FinBERT + LLM gateway + News Pipeline + Event Impact Learning
- **خروج**: تحلیل ساختاریافته و قابل ردیابی از گراف؛ در قطع LLM گراف degraded دهد.

### فاز ۳ — آزمایشگاه استراتژی
- کتابخانهٔ بلوک‌های استراتژی، مولد قطعی کد، سندباکس
- بک‌تست VectorBT + موتور event-driven، مدل هزینه، walk-forward، Monte Carlo، stress، sensitivity
- Optuna، دروازه‌های G1–G12، فعال‌سازی Paper
- **خروج**: تولید و ارزیابی خودکار استراتژی با جلوگیری از نشت اطلاعات؛ golden tests پاس.

### فاز ۴ — مدیریت سرمایه و ریسک
- `risk_kernel` کامل با R001–R020 و تست منفی ۱۰۰٪
- position sizing با تست مرجع، trailing فقط در جهت کاهش ریسک
- Portfolio core: NAV، snapshot، multi-portfolio، جداسازی نقش‌ها
- Cross-portfolio controller، kill switch و watchdog
- **خروج**: کنترل کامل و مستقل ریسک؛ هر تلاش برای دور زدن از تست منفی رد شود.

### فاز ۵ — معاملات آزمایشی خودکار
- `execution` با ماشین حالت سند ۰۵، adapterهای Paper (Alpaca paper، OANDA demo، Kraken test/paper)
- reconciliation، restart recovery، idempotency
- monitoring agent با قواعد قطعی خروج
- **خروج**: حداقل یک دورهٔ پیوسته Paper (پیشنهاد: ۳۰ روز) با عملکرد پایدار، هیچ سفارش تکراری، هیچ پوزیشن بدون stop محافظ.

### فاز ۶ — بهره‌برداری واقعی و خودتکامل‌یابی
- adapterهای live مجاز بر اساس کشور/حوزه قضایی (تصمیم باز در بخش ۱۶ معماری پایه)
- فعال‌سازی تدریجی live با تأیید انسانی، سهم اولیه کوچک
- Learning Agent: ارزیابی، پیشنهاد جایگزینی/تعلیق استراتژی، بازآموزی مدل‌ها
- زیرساخت multi-investor در نرم‌افزار (با قفل حقوقی R005 فعال)
- **خروج**: احراز همهٔ آزمون‌های عملیاتی، مالی، امنیتی و حقوقی؛ ممیزی زنجیرهٔ audit؛ تست بازیابی موفق؛ تأیید `compliance`.

## ۵. تصمیماتی که هنوز باز هستند (فهرست پیگیری)

این‌ها مانع شروع فاز ۰ و ۱ نیستند و باید تا فاز ۵/۶ بسته شوند (برگرفته از بخش ۱۶ معماری پایه):

- کشور اقامت و حوزهٔ قضایی حساب‌ها → تعیین adapter و محدودیت دسترسی
- بروکر نهایی فارکس و سهام؛ صرافی مجاز رمزارز
- ارز پایهٔ حساب‌ها؛ سرمایهٔ اولیه؛ سیاست واریز/برداشت
- منابع دادهٔ پولی؛ سیاست سرمایه‌گذاری هر پرتفوی
- ارزیابی حقوقی مدیریت سرمایهٔ دیگران (MiFID II/MiCA, BaFin, SEC/CFTC/FINRA) پیش از فعال‌سازی هر حساب third_party

هر تصمیم باز باید در قالب ADR در `docs/adr/` با تاریخ و مسئول ثبت شود. تا زمان ثبت، مقدار پیش‌فرض امن (پایین‌ترین ریسک، بدون live، بدون اهرم) اعمال می‌شود.
