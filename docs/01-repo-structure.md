# ۰۱ — ساختار مخزن، مرزهای ماژول و محیط‌ها

## ۱. نمای کلی مخزن

Monorepo با workspace در `uv` و پکیج‌های Python زیر `libs/`. داشبورد Next.js زیر `apps/dashboard`.

```
aat/
├── pyproject.toml                  # uv workspace root, ابزار مشترک: ruff, mypy, pytest
├── uv.lock
├── docker-compose.yml              # توسعهٔ محلی: postgres, nats, redis, mlflow, prometheus, grafana
├── .env.example                    # فقط نام متغیرها؛ هیچ مقداری ثبت نمی‌شود
├── infra/
│   ├── docker/                     # Dockerfile هر سرویس، غیر-root
│   ├── migrations/                 # alembic (تک مسیر version chain)
│   ├── grafana/  prometheus/  sentry/
│   └── systemd/                    # unit فایل‌های سرور معاملات
├── libs/
│   ├── core/                       # aat_core
│   │   ├── contracts/              # Pydantic v2 models: پیام‌ها، رویدادها، DTOها
│   │   ├── config/constants.py
│   │   ├── events/                 # publisher/subscriber روی NATS
│   │   ├── audit/                  # append-only writer
│   │   ├── secrets/                # واسط Vault
│   │   └── errors.py
│   ├── data/                       # aat_data: ingestion, layered store, feature store
│   ├── markets/
│   │   ├── forex/                  # aat_forex
│   │   ├── equities/               # aat_equities
│   │   └── crypto/                 # aat_crypto
│   ├── intelligence/               # aat_intel: ایجنت‌ها، گراف LangGraph، LLM gateway، رژیم بازار، اخبار
│   ├── ml/                         # aat_ml: آموزش، کالیبراسیون، registry، inference
│   ├── strategy_lab/               # aat_strategy_lab: سندباکس، بک‌تست، بهینه‌سازی، اعتبارسنجی
│   ├── portfolio/                  # aat_portfolio: تخصیص، snapshot ارزش خالص
│   ├── risk_kernel/                # aat_risk: قواعد، حجم‌دهی، kill switch  (بدون وابستگی به LLM)
│   └── execution/                  # aat_exec: Smart Execution Engine + broker adapters
├── apps/
│   ├── api/                        # FastAPI: Command Center BFF + API عمومی
│   ├── risk-kernel/                # سرویس مستقل (ورودی: HTTP داخلی + NATS)
│   ├── execution/                  # سرویس مستقل
│   ├── workers/                    # داده، ML، بک‌تست، گزارش، reconciliation
│   └── dashboard/                  # Next.js + TypeScript + TradingView Charts
├── strategies/                     # استراتژی‌های تولیدشده، هر کدام پوشهٔ نسخه‌دار
│   └── <strategy_id>/<version>/{strategy.py, params_schema.json, manifest.json, tests/}
├── tests/                          # تست‌های سراسری (contract, integration, property, e2e)
└── docs/
```

## ۲. قواعد وابستگی ماژول‌ها

وابستگی از بیرون به داخل و فقط در جهت‌های زیر مجاز است:

```
api ──> intelligence, portfolio, strategy_lab, data, core
workers ──> data, ml, strategy_lab, core
intelligence ──> core, data(read), ml(inference)
portfolio ──> core, data(read)
strategy_lab ──> core, data(read), ml(train)
execution ──> core, data(read)
risk_kernel ──> core
markets.* ──> core, data
data ──> core
core ──> (هیچ)
```

قواعد قطعی:

1. `risk_kernel` و `execution` هیچ import از `intelligence`, `ml`, `strategy_lab`, `langgraph`, `openai`, `anthropic` ندارند.
2. `execution` هیچ import از `intelligence` و `risk_kernel` ندارد. تصمیم ریسک را به‌صورت `RiskDecision` امضاشده از پیام می‌گیرد و امضای آن را بررسی می‌کند.
3. ایجنت‌ها هرگز مستقیماً `execution` را صدا نمی‌زنند. خروجی آن‌ها فقط `Signal`/`TradeIntent` است که به Risk Kernel می‌رود.
4. `markets.*` فقط داده و ابزار بازار را می‌دهد. منطق استراتژی داخل آن نیست.
5. `core.contracts` تنها منبع مدل‌های دادهٔ مشترک است؛ سرویس‌ها مدل محلی معادل تعریف نمی‌کنند.
6. `dashboard` فقط از API عمومی `apps/api` مصرف می‌کند؛ به DB یا سرویس‌های داخلی دسترسی ندارد.

اعمال این قواعد در CI با `import-linter` انجام می‌شود (قرارداد در `pyproject.toml`, بخش `[tool.importlinter]`). خطای نقض وابستگی، build را متوقف می‌کند.

## ۳. قواعد وابستگی درون هر ماژول

```
<package>/
  domain/       # موجودیت‌ها و قواعد خالص، بدون I/O
  application/  # use case ها، orchestration
  adapters/     # DB، بروکر، API بیرونی، NATS
```

کد `domain/` نباید ORM، HTTP client یا SDK بروکر import کند. تست‌های domain با pytest خالص اجرا می‌شوند.

## ۴. محیط‌ها و جداسازی

| محیط | پایگاه داده | broker adapter | LLM | کلیدها |
|---|---|---|---|---|
| `dev` | `aat_dev` | mock/replay | اختیاری (local) | Vault dev |
| `paper` | `aat_paper` | Alpaca paper، OANDA demo، Kraken test/paper | واقعی با سقف هزینه | Vault paper |
| `live` | `aat_live` | فقط بروکرهای مجاز تأییدشده | واقعی | Vault live، جداسازی نقش |

- هر سرویس متغیر `AAT_ENV` را الزامی می‌خواند؛ نبود آن خطای شروع است.
- `live` هرگز با یک متغیر ساده از `dev` فعال نمی‌شود؛ فعال‌سازی نیازمند `LIVE_TRADING_ENABLED=true` در Vault، تأیید `kill_switch` خاموش، و تأیید `legal_activation` پرتفوی است (نگاه کنید به سند ۰۶).
- `paper` و `live` schema متفاوت ندارند؛ فقط دیتابیس و اعتبارنامه متفاوت دارند تا رفتار بک‌تست/اجرا یکسان بماند.

## ۵. متغیرهای محیطی (نام‌ها)

```
AAT_ENV=dev|paper|live
DATABASE_URL
NATS_URL
REDIS_URL
MLFLOW_TRACKING_URI
VAULT_ADDR / VAULT_TOKEN            # فقط در سرویس‌های مجاز
LLM_GATEWAY_URL / LLM_GATEWAY_TOKEN # فقط برای intelligence و strategy_lab
RISK_KERNEL_URL
EXECUTION_URL
BROKER_<NAME>_CREDENTIALS_REF       # ارجاع به Vault، نه خود کلید
KILL_SWITCH_FILE                    # مسیر فایل/watchdog توقف اضطراری
```

## ۶. استاندارد کد

- Python 3.12، `ruff` (lint+format)، `mypy --strict` روی `libs/` و `apps/`.
- همهٔ توابع زمان‌دار، زمان را به‌صورت پارامتر UTC می‌گیرند؛ `datetime.now()` در `domain/` ممنوع (به‌جای آن `Clock` تزریق می‌شود).
- هزینهٔ پول با `Decimal`، نه `float`. قیمت و حجم در قراردادها `Decimal` هستند.
- هر تغییر schema با migration و برچسب `schema_version`؛ تغییرات فقط رو به جلو (forward) با اسکریپت بازگشت مستند.
- ثبت وقایع: هر عملیات دارای اثر مالی یا ایمنی، یک `audit_event` می‌نویسد (سند ۰۲، بخش ۶).
