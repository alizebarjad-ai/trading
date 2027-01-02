# ADR-0008 — سرویس Execution، جدول‌های `trading` و ماشین حالت سند ۰۵ (فاز ۵، برش ۱)

تاریخ: 2026-12-26
وضعیت: پذیرفته‌شده

## زمینه

فاز ۵ سند ۰۸: `execution` با ماشین حالت سند ۰۵، adapterهای Paper،
reconciliation، restart recovery و idempotency. جدول‌های `trading` هنوز در
migration نیامده بودند و `apps/execution` وجود نداشت. سند ۰۳ §۴ سه endpoint
داخلی خواسته است: ثبت سفارش، flatten پوزیشن و health.

## تصمیم‌ها

1. **جدول‌ها (migration `0013_trading_execution`):** `trading.decisions`،
   `trading.orders` (با `state_version` برای optimistic locking و ایندکس یکتای
   یک ورود در هر تصمیم)، `trading.order_events` و `trading.fills` (فقط افزایشی،
   با trigger رد UPDATE/DELETE)، `trading.positions` (ایندکس یکتا برای پوزیشن
   باز هر حساب/ابزار/استراتژی/نسخه) و `ops.reconciliation_issues`.
   اسکیما مطابق سند ۰۲ §۷ است.
2. **ماشین حالت (`aat_exec.state_machine`):** گذارهای سفارش و پوزیشن دقیقاً جدول
   سند ۰۵ §۱ و §۲. `transition_order` و `transition_position` تابع خالص‌اند و
   گذار نامجاز `InvalidTransition` می‌دهد. ثبت در DB فقط با
   `UPDATE ... WHERE order_id=:id AND state=:expected AND state_version=:v` است؛
   `rowcount=0` یعنی رویداد تکراری/قدیمی و `StaleTransition` می‌دهد. هر گذار یک
   ردیف `trading.order_events` با `seq` صعودی، یک ردیف audit و یک رویداد
   outbox (`trading.order.state_changed` / `trading.fill.recorded` /
   `trading.position.changed`) در همان تراکنش می‌نویسد.
3. **idempotency:** هدر `Idempotency-Key` اجباری است و باید با
   `RiskDecision.decision_ref` و کلید تصمیم intent برابر باشد. کلید تصمیم از
   `aat_core.contracts.idempotency.decision_idempotency_key` می‌آید و
   `trading.decisions.idempotency_key` یکتاست. تکرار همان درخواست همان
   `order_id` و وضعیت فعلی را با `202` برمی‌گرداند و هیچ سفارش دومی به venue
   نمی‌فرستد. `order_id` ارسالی به بروکر همان `order_id` (UUIDv7) است؛ برای
   سفارش محافظ stop کلید مشتق‌شدهٔ `<decision_ref>:sl` استفاده می‌شود.
   `aat_exec.ids.uuid7` برای `order_id`/`position_id`/`fill_id` است.
4. **امضا و انقضا:** سرویس execution امضای `RiskDecision` را با کلید
   `RISK_SIGNING_KEY` (همان کلید risk-kernel) و `aat_core.contracts.signing`
   بررسی می‌کند؛ سن حداکثر تصمیم برای entry از `DECISION_MAX_AGE_S` (پیش‌فرض
   ۳۰) و برای exit/reduce/flatten از `EXIT_DECISION_MAX_AGE_S` (پیش‌فرض ۵)
   خوانده می‌شود. import از `aat_risk` ممنوع است (import-linter).
5. **عدم ارسال مجدد در ابهام:** هر خطای timeout یا خطای غیرمنتظرهٔ adapter پس از
   ثبت `SUBMITTING` سفارش را به `UNKNOWN_SUBMIT` می‌برد و هیچ ارسال مجددی انجام
   نمی‌شود. تا حل آن با reconciliation، هیچ سفارش جدیدی برای آن حساب پذیرفته
   نمی‌شود (409 `account-locked`)؛ همچنین هر issue حل‌نشده در
   `ops.reconciliation_issues` حساب را قفل می‌کند. flatten دستی/اضطراری از این
   قفل مستثناست چون اقدام ایمنی است.
6. **ورود و سفارش محافظ:** پس از پر شدن (کامل یا جزئی) سفارش ورود، پوزیشن در
   `PENDING_PROTECTION` با `stop_price` تصمیم ساخته می‌شود و بلافاصله یک سفارش
   `stop` با `reduce_only=true` به تعداد کل سفارش ورود فرستاده می‌شود (مقدار
   `reduce_only` در venue هرگز پوزیشن را معکوس نمی‌کند). با ack، پوزیشن
   `OPEN_PROTECTED` می‌شود. اگر سفارش محافظ رد یا نامعلوم شود، پوزیشن
   `ERROR_UNPROTECTED` با audit سطح P1 (`position.protection_failed`) می‌شود و
   بلافاصله `flatten` بازار با `reduce_only=true` فرستاده می‌شود (fail-safe).
   با بسته شدن پوزیشن، stop باقی‌مانده در venue لغو و در DB `CANCELED` می‌شود.
7. **flatten:** `POST /internal/execution/positions/{id}/flatten` یک سفارش
   بازار `reduce_only=true` با قیمت مرجع آخرین کندل قابل مشاهده (`ts <= now`
   و `received_at <= now`) می‌فرستد؛ نبود کندل 422 `no-reference-price` است.
   این اقدام ایمنی اپراتور است و از تأیید ریسک نمی‌گذرد (مسیر خروج سند ۰۶)،
   ولی `trading.decisions` با `intent_type=flatten`، کلید idempotent مشتق از
   `(position_id, quantity)`، audit و outbox کامل ثبت می‌شود.
8. **پوزیشن و PnL:** پوزیشن از fill ورود باز/افزوده می‌شود (میانگین وزنی
   قیمت) و با fill سفارش‌های `reduce_only` کاهش/بسته می‌شود؛ `realized_pnl`
   با اختلاف قیمت ورود/خروج × مقدار بسته‌شده منهای fee محاسبه و در همان
   تراکنش ثبت می‌شود. `contract_size` در این برش در محاسبهٔ PnL ضرب نمی‌شود
   (برای هر سه کلاس دارایی مقدار پیش‌فرض ۱ است؛ برای فارکس در برش adapterهای
   واقعی تکمیل می‌شود).
9. **reconciliation (`run_reconciliation`):** برای هر حساب venue:
   - سفارش‌های `UNKNOWN_SUBMIT` با `client_order_id` در سفارش‌های باز venue
     جست‌جو می‌شوند؛ پیدا شد → `ACKNOWLEDGED/PARTIALLY_FILLED/FILLED` (بر اساس
     مقدار fill شدهٔ venue)، پیدا نشد → `REJECTED` با کد
     `RECONCILE_NOT_FOUND`.
   - سفارش‌های باز DB با venue مقایسه و اختلاف‌ها در
     `ops.reconciliation_issues` (با audit) ثبت می‌شوند:
     `ORDER_MISSING_AT_VENUE`، `UNKNOWN_VENUE_ORDER`،
     `ORDER_FILL_MISMATCH` (P1)، `POSITION_MISSING_AT_VENUE`،
     `POSITION_UNKNOWN_AT_VENUE`، `POSITION_QUANTITY_MISMATCH` (P1).
     issue تکراری حل‌نشده دوباره ثبت نمی‌شود.
   - endpointهای `POST /internal/execution/reconcile` و `/recover` برای
     اجرای دستی/تست اضافه شدند (سند ۰۳ فقط health را نام برده است).
   محدودیت: reconciliation سفارش پیدا شده را به‌روزرسانی وضعیت می‌کند ولی ردیف
   `trading.fills` از روی venue نمی‌سازد (جزئیات fill در query سفارش‌های باز
   venue نیست)؛ این در برش adapterهای واقعی تکمیل می‌شود.
10. **restart recovery (`recover_on_startup`):** سفارش‌های `SUBMITTING` ابتدا
    به `UNKNOWN_SUBMIT` می‌روند (هرگز ارسال مجدد نمی‌شوند) و reconciliation
    اجرا می‌شود. هر پوزیشن باز که stop فعال `reduce_only` در venue ندارد یک
    issue P1 (`POSITION_UNPROTECTED`) می‌گیرد و فوراً `flatten` می‌شود (گزینهٔ
    «بسته می‌شود» طبق سند ۰۵؛ چون پوزیشن به تصمیم ورود لینک ندارد، محافظ‌گذاری
    مجدد با کلید جدید نیاز به ستون اضافه داشت).
11. **adapterها:** `aat_exec.adapter.BrokerAdapter` پروتکل همگام است.
    `PaperBrokerAdapter` قطعی و درون‌حافظه است: سفارش بازار در قیمت مرجع،
    سفارش limit در صورت عبور، stop به‌صورت resting تا `fill_resting` یا
    `cancel`؛ تکرار `client_order_id` همان ack را برمی‌گرداند. adapterهای
    واقعی Alpaca paper/OANDA demo/Kraken paper به‌خاطر نیاز به شبکه و
    اعتبارنامه در برش بعدی با علامت `@pytest.mark.venue` اضافه می‌شوند.
12. **monitoring قطعی (`aat_exec.monitoring`):** تابع خالص `evaluate_position`
    برای stop hit، target hit و trailing بر اساس ATR؛ حد ضرر فقط در جهت کاهش
    ریسک حرکت می‌کند و بدون فعال شدن شرط `activate_after_rr` جابه‌جا نمی‌شود.
    این تابع مبنای monitoring agent قطعی است و هیچ LLM در آن نیست.
13. **اتصال به فاز ۴:** `aat_risk.context_loader` حالا پوزیشن‌های باز را از
    `trading.positions` می‌خواند (notional و open_risk با `contract_size` و نرخ
    FX قابل مشاهده در `now`) و در `RiskContext.open_positions` می‌گذارد؛
    endpoint عمومی `/portfolios/{id}/positions` هم از همین جدول می‌خواند.
    `spread_bps` و `correlation_cluster` همچنان خالی‌اند (نیاز به جدول
    اسپرد/خوشهٔ همبستگی در برش بعد).

## پیامدها

- ماشین حالت سند ۰۵ و قاعدهٔ «هیچ پوزیشن بدون stop محافظ» در سرویس اجرا
  پیاده شد و با تست یکپارچه روی PostgreSQL واقعی تأیید شد.
- adapterهای venue واقعی (Alpaca paper، OANDA demo، Kraken test/paper) و
  اجرای دورهٔ پیوستهٔ Paper ۳۰ روزه (شرط خروج فاز ۵) باقی است.
- mTLS و report خودکار connectivity به risk-kernel هنوز وصل نشده است.

## الحاقیهٔ اصلاح ایمنی Flatten — 2027-01-02

این الحاقیه تصمیم‌های قدیمی بندهای ۴، ۵، ۶، ۷ و ۱۰ را در مورد مسیر خروج اصلاح و جایگزین می‌کند:

1. **مرز سرویس حفظ می‌شود:** apps/execution هیچ import مستقیمی از aat_risk ندارد. برای خروج اضطراری، Execution از طریق RISK_KERNEL_URL و RISK_KERNEL_SERVICE_TOKEN به endpoint داخلی POST /internal/risk/evaluate درخواست می‌فرستد. نبود تنظیمات، timeout، پاسخ نامعتبر یا عدم دسترسی به Risk Kernel باعث fail-closed می‌شود.
2. **Flatten امضاشده است:** endpoint POST /internal/execution/positions/{id}/flatten اکنون یک OrderSubmission شامل TradeIntent، RiskDecision و OrderSpec امضاشده می‌پذیرد. هدر Idempotency-Key اجباری است. intent باید intent_type=flatten، position_id برابر شناسهٔ مسیر و سفارش market + reduce_only باشد.
3. **اتصال دقیق به پوزیشن:** position_id، flatten_attempt و emergency_exit در canonical intent hash امضا می‌شوند. Risk Kernel پوزیشن دقیق، ابزار، استراتژی، سمت مخالف و حجم درخواستی را کنترل می‌کند؛ حجم تأییدشده هرگز از حجم باز پوزیشن بیشتر نیست. Execution نیز همین قیود را مستقل از Risk Kernel دوباره کنترل می‌کند و fill را فقط روی همان position_id اعمال می‌کند.
4. **اولویت خروج:** kill switch مربوط به «عدم ورود جدید» و غیرفعال بودن deployment مانع خروج reduce-only نمی‌شوند. emergency_exit=true فقط برای FLATTEN مجاز است و می‌تواند محدودیت تازگی bar را دور بزند؛ تصمیم همچنان باید تازه و امضاشده باشد و بازار/اتصال venue و وضعیت حساب باید معتبر بماند.
5. **Retry:** هر تلاش Flatten شمارهٔ امضاشده و کلید idempotency مستقل دارد. retry فقط پس از نتیجهٔ قطعی REJECTED یا CANCELED ممکن است. UNKNOWN_SUBMIT، سفارش فعال یا نتیجهٔ نامعلوم باید ابتدا reconcile شود. تلاش هم‌زمان دوم برای همان پوزیشن رد می‌شود.
6. **Recovery و شکست محافظ:** مسیرهای داخلی recovery و شکست سفارش محافظ نیز از همین Risk Kernel decision provider استفاده می‌کنند؛ هیچ‌کدام نباید UUID تصمیم ساختگی یا رکورد سفارش بدون تصمیم امضاشده بسازند.

تست‌های واحد قرارداد/قواعد و تست‌های یکپارچهٔ Execution باید هم‌زمان امضای تصمیم، تطبیق شناسهٔ پوزیشن، سقف حجم، اولویت خروج، idempotency و retry پس از رد قطعی را پوشش دهند.
