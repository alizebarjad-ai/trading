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

`core.accounts.asset_classes` فهرست کلاس‌های دارایی مجاز هر حساب را نگه می‌دارد و باید با دارایی‌های فعال همان venue هماهنگ شود. این ستون عمداً آرایهٔ متنی است تا هر حساب فقط بازارهایی را اعلام کند که واقعاً در آن فعال است.

## ۳. اسکیمای `market_data`

`market_data.instruments.asset_class` کلاس دارایی ابزار را ثبت می‌کند. مقادیر پشتیبانی‌شده در دیتابیس: `forex`, `equity`, `etf`, `crypto`, `gold`. برای طلا از کلاس `gold` استفاده می‌شود تا با قرارداد موجود در Execution Registry (مانند `XAU-USD`) یکسان باشد؛ `metals` به‌عنوان نام دوم/موازی وارد نمی‌شود.

ساختار اصلی ابزار:

```sql
CREATE TABLE market_data.instruments (
  instrument_id UUID PRIMARY KEY,
  symbol TEXT NOT NULL,
  asset_class TEXT NOT NULL CHECK (asset_class IN ('forex','equity','etf','crypto','gold')),
  venue TEXT NOT NULL,
  base_ccy TEXT,
  quote_ccy TEXT,
  contract_size NUMERIC(20,8) NOT NULL DEFAULT 1,
  tick_size NUMERIC(20,8) NOT NULL,
  lot_step NUMERIC(20,8) NOT NULL DEFAULT 0.00001,
  min_notional NUMERIC(20,8) NOT NULL DEFAULT 0,
  tradable BOOLEAN NOT NULL DEFAULT TRUE,
  UNIQUE (symbol, venue)
);
```

جدول کندل‌ها `market_data.bars` به‌صورت Timescale hypertable با پارتیشن زمانی نگهداری می‌شود. تمام داده‌ها باید زمان دریافت (`received_at`) داشته باشند تا بک‌تست point-in-time دچار look-ahead نشود.

## ۴. اسکیمای `feature_store`

ویژگی‌ها نسخه‌دارند و باید با زمان مشاهده و زمان مؤثر ذخیره شوند. هر بک‌تست فقط داده‌ای را می‌بیند که در زمان `as_of` واقعاً در دسترس بوده است.

## ۵. اسکیمای `intel`

اخبار، رویدادهای اقتصادی و تحلیل‌های ساختاریافته در این اسکیما نگهداری می‌شوند. زمان انتشار و زمان دریافت باید جدا باشند.

## ۶. اسکیمای `strategy`

`strategy.strategies.asset_class` مقادیر `forex`, `equity`, `crypto`, `gold` را می‌پذیرد. پذیرش کلاس `gold` در دیتابیس به‌تنهایی به معنای آماده بودن موتور تولید/بک‌تست طلا نیست: تولید استراتژی و اجرای بک‌تست تا زمان افزودن و اعتبارسنجی مدل هزینهٔ اختصاصی طلا باید fail-closed باقی بماند.

## ۷. اسکیمای `trading`

تصمیم‌ها، سفارش‌ها، رویدادهای سفارش، fillها و پوزیشن‌ها در این اسکیما ذخیره می‌شوند. تمام تغییرات اجرایی باید به تصمیم ریسک معتبر و قابل حسابرسی متصل باشند.

## ۸. اسکیمای `risk`

سیاست‌ها، تصمیم‌های ریسک، وضعیت روزانه و kill switch در این اسکیما نگهداری می‌شوند. هر مسیر اجرا باید پیش از سفارش از Risk Kernel عبور کند.

## ۹. اسکیمای `audit`

رویدادهای حسابرسی append-only هستند. هر تغییر مالی یا اجرایی باید در همان تراکنش، رویداد حسابرسی متناظر ایجاد کند.

## ۱۰. نگهداری و پارتیشن‌بندی

| داده | سیاست نگهداری |
|---|---|
| `market_data.bars` | نگهداری کامل؛ فشرده‌سازی Timescale بعد از ۳۰ روز |
| `feature_store.feature_values` | ۲ سال، سپس آرشیو Parquet |
| `intel.news_items` | نامحدود |
| `trading.*`, `risk.risk_decisions`, `audit.events` | نامحدود، بدون حذف؛ فقط آرشیو سرد |
| `ops` لاگ‌ها | ۹۰ روز |

پشتیبان: `pg_basebackup` روزانه + WAL archiving پیوسته. آزمایش بازیابی ماهانه با `restore` روی محیط جدا و ثبت نتیجه در `ops.backup_drills`.

## ۱۱. شجرهٔ migration

Alembic با یک مسیر واحد روی اسکیماها اجرا می‌شود. هر migration دارای `upgrade` و `downgrade` است. تغییرات ساختاری باید از طریق migration نسخه‌دار و تست‌شده انجام شوند.
