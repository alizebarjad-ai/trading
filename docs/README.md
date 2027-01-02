# سند مهندسی تفصیلی — سامانه هوشمند معاملات خودمختار (AAT)

> **آخرین سند حاکم توسعه:** [GOVERNING_SPECIFICATION_v1.2.md](../GOVERNING_SPECIFICATION_v1.2.md) — نسخه ۱.۲، CURRENT / AUTHORITATIVE، مورخ 2027-01-01. این نسخه جایگزین دستورالعمل اجرایی نسخه ۱.۰ شده است؛ نسخه ۱.۰ صرفاً برای سابقه نگهداری می‌شود.

> قیود اجرایی جاری: عدم استخراج داده جدید تا پایان کدنویسی غیر‌بک‌تستی؛ استفاده از داده‌های محلی موجود بدون وابستگی به ظرفیت Neon؛ قرار دادن Bloomberg و Reuters/LSEG و سایر منابع حرفه‌ای در دامنه، با رعایت دسترسی و مجوز؛ توقف بک‌تست تا عبور از Gateهای توسعه غیر‌بک‌تستی؛ عدم Deploy غیرضروری Vercel؛ Live فقط با مجوز انسانی صریح.


نسخه: 1.0 — مبنا: «سند معماری پایه نسخه 1.0»
وضعیت: پایهٔ اجرایی. هر تصمیمی که با این مجموعه در تناقض باشد، بدون ADR جدید معتبر نیست.

## نقشهٔ اسناد

| سند | موضوع | مرجع در معماری پایه |
|---|---|---|
| [01-repo-structure.md](01-repo-structure.md) | ساختار مخزن، مرزهای ماژول، قواعد وابستگی، پیکربندی و محیط‌ها | بخش ۲، ۹، ۱۵ |
| [02-database-schema.md](02-database-schema.md) | اسکیماها، جداول، سری‌های زمانی، نسخه‌بندی داده، حسابرسی غیرقابل‌دستکاری | بخش ۶، ۸، ۱۱ |
| [03-api-contracts.md](03-api-contracts.md) | قرارداد REST بیرونی، API داخلی ریسک و اجرا، رویدادهای Event Bus | بخش ۷، ۹، ۱۰ |
| [04-agent-protocol.md](04-agent-protocol.md) | پاکت پیام ایجنت، schema خروجی هر ایجنت، گراف LangGraph، مرزهای امنیتی | بخش ۲.۲، ۴، ۱۱ |
| [05-trade-state-machine.md](05-trade-state-machine.md) | حالت‌های سفارش و پوزیشن، رویدادها، گذارها، idempotency، reconciliation | بخش ۷، ۱۱.۱ |
| [06-risk-kernel.md](06-risk-kernel.md) | موتور مستقل ریسک، قواعد R001–R020، حجم‌دهی، خروج هوشمند، kill switch | بخش ۶ |
| [07-strategy-lab.md](07-strategy-lab.md) | چرخهٔ حیات استراتژی، سندباکس، دروازه‌های اعتبارسنجی G1–G12، فعال‌سازی | بخش ۵، ۱۳ |
| [08-testing-and-delivery.md](08-testing-and-delivery.md) | ساختار تست‌ها، CI، فازهای تحویل و معیار خروج هر فاز | بخش ۱۲، ۱۳، ۱۵ |
| [09-oracle-cloud-setup.md](09-oracle-cloud-setup.md) | راهنمای سرور رایگان Oracle Cloud و انتقال کد و دیتابیس | — (عملیاتی) |

## تصمیم‌های معماری

- [ADR-0009 — Online Strategy Runtime](adr/0009-online-strategy-runtime.md)
- [ADR-0010 — Runtime-to-Signal Decision Pipeline](adr/0010-runtime-signal-decision-pipeline.md)

## ممیزی معماری و وضعیت واقعی

| سند | موضوع |
|---|---|
| [architecture/current-state-audit.md](architecture/current-state-audit.md) | ممیزی کد شاخه main و محدودیت‌های شواهد |
| [architecture/code-audit-2027-01-03.md](architecture/code-audit-2027-01-03.md) | ممیزی کد پس از PR #162، قابلیت‌های تکمیل‌شده، موانع واقعی و ترتیب اقدام‌های باقی‌مانده |
| [architecture/target-architecture.md](architecture/target-architecture.md) | معماری هدف و مرز مسئولیت لایه‌ها |
| [architecture/implementation-matrix.md](architecture/implementation-matrix.md) | ماتریس قابلیت‌ها، وضعیت و شواهد |
| [architecture/data-flow.md](architecture/data-flow.md) | جریان داده از ingestion تا learning loop |

این اسناد وضعیت کد را از وضعیت اجرای محلی و production جدا می‌کنند. نبود دسترسی به یک محیط به معنی تأیید آن محیط نیست.

## ثابت‌های سراسری (Single Source of Truth)

این مقادیر در `core/config/constants.py` و مستندات یکسان‌اند و نباید در کد تکرار شوند.

| مورد | مقدار |
|---|---|
| ارز گزارش‌دهی | USD (قابل تغییر فقط در سطح پرتفوی) |
| نام ماژول‌های اصلی | `core`, `data`, `markets.*`, `intelligence`, `ml`, `strategy_lab`, `strategy_runtime`, `portfolio`, `risk_kernel`, `execution`, `api`, `workers`, `dashboard` |
| صف رویداد | NATS JetStream (در مقیاس بالاتر: Kafka؛ قرارداد رویداد تغییر نمی‌کند) |
| پایگاه داده | PostgreSQL 16 + TimescaleDB 2.x |
| نسخهٔ schema | `schema_version` در جدول `core.schema_migrations` |
| کلید idempotency سفارش | `sha256(strategy_id:strategy_version:instrument_id:signal_bar_close_ts:side)` |
| حداقل سن دادهٔ قابل قبول در live | سقف کهنگی بر حسب تایم‌فریم استراتژی: `<= 2 × timeframe` |
| محیط‌ها | `dev`, `paper`, `live` — سه schema جدا یا سه پایگاه دادهٔ جدا در یک cluster |

## واژه‌نامهٔ شناسه‌ها

- `investor_id` — مالک حساب (UUID). شخصی یا سرمایه‌گذار.
- `portfolio_id` — پرتفوی. همیشه به یک `investor_id` تعلق دارد.
- `account_id` — حساب نزد بروکر/صرافی. در حالت live به یک `portfolio_id`.
- `instrument_id` — ابزار معاملاتی استانداردشده.
- `decision_id` — تصمیم معاملاتی امضا‌شده توسط استراتژی و تأییدشده توسط Risk Kernel.
- `order_id`, `position_id` — شناسه‌های داخلی (UUIDv7).
- `as_of` — لحظه‌ای که اطلاعات در دسترس بود؛ همهٔ محاسبات با این زمان قضاوت می‌شوند.
