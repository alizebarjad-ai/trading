# ۰۵ — ماشین حالت معاملات

این سند دو ماشین حالت مرتبط را تعریف می‌کند: **سفارش** (در `execution`) و **پوزیشن** (در `execution` + مرجع ریسک). همهٔ گذارها در `trading.order_events` با `seq` صعودی ثبت می‌شوند و هر گذار معتبر فقط با `UPDATE ... WHERE state=:expected AND state_version=:v` انجام می‌شود (optimistic locking). اگر `rowcount=0`، رویداد تکراری/قدیمی است و نادیده گرفته می‌شود.

## ۱. ماشین حالت سفارش

```
                ┌─────────────┐
                │  RISK_APPROVED │  (پس از verify-signature موفق)
                └──────┬──────┘
                       │ send_order
              ┌────────▼────────┐   venue reject / validation fail
              │    SUBMITTING    ├──────────────────────────► REJECTED
              └────────┬─────────┘
              ACK      │      timeout (no ack)
        ┌──────────────▼─────┐        ┌──────────────────┐
        │      ACKNOWLEDGED   │        │  UNKNOWN_SUBMIT  │──reconcile──┐
        └───┬─────────┬──────┘        └──────────────────┘             │
  partial fill│         │ cancel ack                                 │
        ┌─────▼──────┐  ├────────────────► CANCELED                    │
        │ PARTIALLY_ │  │                    ▲                        │
        │  FILLED    │──┼── canceled/cancel ack                      │
        └─────┬──────┘  │                    │                        │
     full fill│         │                    │                        │
              ▼         │                    │                        │
           ┌─────────┐  │                    │                        │
           │  FILLED │──┘ (residual cancel)  │                        │
           └────┬────┘                       │                        │
                │ protective orders confirmed│                        │
                ▼                            │                        │
        (پوزیشن: OPEN_PROTECTED)            │                        │
                                             │                        │
   هر حالت میانی ── reconcile conflicting ──┘◄───────────────────────┘
        └────► FAILED (خطای داخلی، ثبت‌شده با کد خطا)
```

حالت‌ها (ستون `orders.state`): `RISK_APPROVED`, `SUBMITTING`, `UNKNOWN_SUBMIT`, `ACKNOWLEDGED`, `PARTIALLY_FILLED`, `FILLED`, `CANCELED`, `REJECTED`, `FAILED`.

### جدول گذارها

| از | رویداد | به | شرط / عمل |
|---|---|---|---|
| — | `create` | `RISK_APPROVED` | امضای `RiskDecision` معتبر، `verdict ∈ {approve, resize}`، تصمیم منقضی نباشد |
| `RISK_APPROVED` | `send` | `SUBMITTING` | ردیف سفارش با `decision_id` یکتا ساخته می‌شود؛ قبل از فراخوانی venue ثبت می‌شود |
| `SUBMITTING` | `ack` | `ACKNOWLEDGED` | `venue_order_id` ذخیره می‌شود |
| `SUBMITTING` | `timeout` | `UNKNOWN_SUBMIT` | **هرگز** ارسال مجدد خودکار نمی‌شود |
| `SUBMITTING` | `venue_reject` | `REJECTED` | کد خطا ذخیره می‌شود |
| `ACKNOWLEDGED` | `partial_fill` | `PARTIALLY_FILLED` | fill در `trading.fills` نوشته می‌شود |
| `ACKNOWLEDGED`/`PARTIALLY_FILLED` | `full_fill` | `FILLED` | `filled_quantity == quantity` |
| `ACKNOWLEDGED`/`PARTIALLY_FILLED` | `cancel_ack` | `CANCELED` | اگر fill جزئی وجود دارد، پوزیشن با همان مقدار باز می‌ماند |
| `PARTIALLY_FILLED` | `full_fill` | `FILLED` | |
| `UNKNOWN_SUBMIT` | `reconcile: found` | `ACKNOWLEDGED` یا `PARTIALLY_FILLED`/`FILLED` | از query سفارشات باز venue با `client_order_id` |
| `UNKNOWN_SUBMIT` | `reconcile: not_found` | `REJECTED` | با کد `RECONCILE_NOT_FOUND` |
| هر حالت باز | `internal_error` | `FAILED` | ابتدا venue بررسی می‌شود؛ FAILED فقط وقتی است که هیچ سفارش فعالی در venue نیست |

قواعد سخت:

- **جلوگیری از سفارش تکراری**: `client_order_id` ارسالی به بروکر همان `order_id` (UUIDv7) است. idempotency تصمیم = `sha256(strategy_id:strategy_version:instrument_id:signal_bar_ts:side)`. ایندکس یکتای `trading.decisions.idempotency_key` مانع دو تصمیم یکسان می‌شود. سفارش محافظ با کلید مشتق‌شده `…:sl` / `…:tp`.
- **اتصال دقیق خروج به پوزیشن**: هر intent از نوع `exit`، `reduce` یا `flatten` باید `position_id` دقیق داشته باشد؛ شناسه پوزیشن در idempotency و hash امضاشده intent لحاظ می‌شود. `Execution` حساب، ابزار، استراتژی، وضعیت باز و سمت بستن را پیش از ثبت تصمیم بررسی می‌کند. اولین fill ورود نیز `entry_decision_id` را روی پوزیشن ثبت می‌کند تا نتیجه نهایی به تصمیم و شواهد مدل مبدأ متصل بماند.
- **سفارش در حالت نامعلوم**: تا reconciliation، برای آن حساب/ابزار هیچ سفارش جدیدی ارسال نمی‌شود (قفل `account:<id>` در Redis/DB). این قاعده برای «توقف اجرای سفارش جدید در اختلال ارتباطی» است.
- **قبل از هر سفارش ورود**: هیچ سفارشی برای پوزیشن بدون stop محافظ تأییدشده باز نمی‌ماند. اگر ثبت stop محافظ شکست بخورد، `execution` بلافاصله `flatten` را می‌فرستد و هشدار P1 می‌دهد (fail-safe).
- **انقضای تصمیم**: `RiskDecision` بیشتر از `max_decision_age_s` (پیش‌فرض ۳۰ ثانیه برای entry، ۵ ثانیه برای exit) قابل استفاده نیست.
- **بازیابی پس از ری‌استارت**: در استارت سرویس execution، هر سفارش در حالت‌های `SUBMITTING`, `UNKNOWN_SUBMIT` به reconciliation می‌رود و هر پوزیشن `OPEN_PROTECTED` که stop فعال در venue ندارد، مجدداً محافظ‌گذاری یا بسته می‌شود.
- **سفارش‌های reduce_only**: در بحران یا flatten، `reduce_only=true` اجبار است تا هرگز پوزیشن مخالف ناخواسته باز نشود.

## ۲. ماشین حالت پوزیشن

```
        FILLED (entry, qty>0)
              │ protective stop + optional TP confirmed at venue
              ▼
        OPEN_PROTECTED
          │      │           │
   exit sig │   stop hit  │  target hit
          ▼      ▼           ▼
        EXITING (reduce_only order sent)
              │ fill کامل یا بستن جزئی متوالی
              ▼
          CLOSED  (realized_pnl ثبت، رویداد portfolio/trade)
```

حالت‌ها: `PENDING_PROTECTION` (بین اولین fill و تأیید stop), `OPEN_PROTECTED`, `PARTIALLY_CLOSED` (بخشی بسته شده، باقی‌مانده محافظت‌شده), `EXITING`, `CLOSED`, `ERROR_UNPROTECTED` (stop تأیید نشد؛ flatten فوری در جریان است).

قواعد:

| رویداد | عمل |
|---|---|
| `fill` روی سفارش ورود | `PENDING_PROTECTION`؛ ارسال stop با `reduce_only` و مقدار کل پوزیشن |
| `stop_confirmed` | `OPEN_PROTECTED`؛ ثبت `stop_price` در پوزیشن |
| `fill` روی stop | `CLOSED`؛ محاسبهٔ `realized_pnl` با احتساب fee و slippage |
| `monitoring_agent` یا سیاست خروج | پیشنهاد `exit`/`reduce` → از Risk Kernel با `intent_type=exit/reduce` عبور می‌کند (بررسی R012 و ثبت، ولی محدودیت ورود جدید اعمال نمی‌شود) → `EXITING` |
| تغییر stop (trailing) | فقط در جهت کاهش ریسک: long فقط بالا، short فقط پایین. هرگز دورتر نمی‌شود. در `MONITORING` با قاعدهٔ قطعی (`trailing_config`) نه با LLM |
| تغییر رژیم به `crisis_shock` | قاعدهٔ ریسک `R006_REGIME_BLOCK` ورود جدید را رد می‌کند و کاهش پوزیشن‌های مجاز را پیشنهاد می‌دهد؛ اجرا فقط با `reduce_only` |
| از دسترس خارج شدن LLM | هیچ تغییری در مدیریت پوزیشن‌های باز لازم نیست: stop در venue است، trailing و exit با rules قطعی کار می‌کنند |

## ۳. reconciliation (همگام‌سازی با venue)

- هر ۶۰ ثانیه (و بلافاصله پس از reconnect / restart)، `execution` سفارش‌های باز و پوزیشن‌های venue را می‌خواند و با DB مقایسه می‌کند.
- اختلاف: `ops.reconciliation_issues` ثبت، هشدار P1 اگر اختلاف در مقدار/قیمت باشد، و توقف سفارش‌های جدید آن حساب تا حل.
- منبع حقیقت برای پوزیشن: venue. DB آینه‌ای است که با رویدادها و reconciliation هم‌راستا می‌شود.
- `trading.positions` هرگز به‌طور خودکار «صفر» نمی‌شود مگر با fill یا flatten مستند.

## ۴. شناسه‌گذاری و ترتیب

- `order_id`, `position_id`: UUIDv7 (قابل مرتب‌سازی زمانی).
- هر رویداد سفارش: `seq` صعودی از ۱. رویداد با `seq ≤ max(seq)` رد می‌شود (at-least-once).
- رویداد مالی (`fill`) هرگز بازنویسی نمی‌شود؛ اصلاح (`fill correction`) ردیف جدید با `corrects_fill_id` است.

## ۵. دروازهٔ اجرای سفارش (Pipeline)

```
TradePlan ──► Compliance (allow?) ──► Risk Kernel /evaluate ──► Execution /orders ──► Venue
                                        (verdict + signature)     (verify signature,
                                                                    idempotency, send)
```

هر گام یک ردیف audit دارد. اگر هر گام شکست بخورد، گام بعدی اجرا نمی‌شود و دلیل در `audit.events` ثبت می‌شود. Resolution نهایی: یک `decision_id` یا به سفارش می‌رسد یا با دلیل مشخص رد می‌شود؛ حالت معلق وجود ندارد.
