# ADR-0005 — سرویس داخلی Risk Kernel (`apps/risk-kernel`)

تاریخ: 2026-12-26
وضعیت: پذیرفته‌شده

## زمینه

docs/03 §3 چهار endpoint داخلی برای Risk Kernel تعریف می‌کند. هستهٔ قطعی
(`aat_risk`) در برش قبل ساخته شد؛ این برش سرویس مستقل HTTP را با بارگذاری
`RiskContext` از DB اضافه می‌کند.

## تصمیم‌ها

1. **پکیج و مسیر:** سرویس در `apps/risk-kernel` با پکیج `aat_risk_service`؛ فقط
   `aat_risk`, `aat_core`, FastAPI و SQLAlchemy را import می‌کند. قرارداد
   `import-linter` جدید و grep ممنوعیت AI در CI شامل آن است.
2. **پیشوند مسیرها:** دقیقاً `/internal/risk/evaluate`, `portfolio-check`,
   `emergency-halt`, `verify-signature`؛ فقط `GET /healthz` اضافه است.
3. **توکن سرویس:** اگر `INTERNAL_SERVICE_TOKEN` تنظیم شده باشد، هدر
   `X-Service-Token` در همهٔ endpointهای داخلی با `hmac.compare_digest` بررسی
   می‌شود (401 با `application/problem+json`). mTLS روی شبکهٔ داخلی در فاز ۵
   اضافه می‌شود.
4. **کلید امضا:** از `RISK_SIGNING_KEY` (اجباری) خوانده می‌شود؛ در تست‌ها کلید و
   ساعت (`now_fn`) تزریق می‌شوند تا تصمیم‌ها قطعی بمانند.
5. **evaluate:** اگر `decision_ref` (= `intent.idempotency_key`) قبلاً در
   `risk.risk_decisions` باشد، همان تصمیم ذخیره‌شده برگردانده می‌شود
   (idempotent). اگر همان `decision_ref` متعلق به پرتفوی دیگری باشد، 409.
6. **بارگذاری `RiskContext` از DB (`aat_risk.context_loader`):**
   - پرتفوی/سرمایه‌گذار (mode، نوع، `legal_activation` + `legal_activation_ref`)،
     حساب (status و تعلق به پرتفوی)، ابزار (symbol، asset_class، contract_size،
     tick_size، lot_step، min_notional، tradable).
   - کندل بستهٔ هم‌زمان با `signal_bar_ts` که `received_at <= now` باشد
     (timeframe از خود ردیف خوانده می‌شود)؛ میانگین حجم ۲۰ کندل اخیر؛ اگر کندلی
     نبود `last_bar_ts = None` → R012 رد می‌کند.
   - خانوادهٔ استراتژی از `strategy.strategies`؛ استقرار فعال از
     `strategy.deployments` (وضعیت `active`، همان پرتفوی و نسخه).
   - رژیم از آخرین `intel.agent_runs` موفق `market_regime_agent` با
     `as_of <= now`؛ اگر نباشد `"unknown"` → R010 رد می‌کند (fail-closed).
   - `equity = start_equity + realized_pnl + unrealized_pnl` از ردیف
     `risk.daily_state` همان روز UTC. نبود ردیف = پاسخ 422
     `risk-context-unavailable` (هیچ عددی ساخته نمی‌شود).
   - kill switchها از `risk.kill_switch` با حالت `triggered`.
   - نرخ تبدیل ارز: اگر `quote_ccy` برابر ارز پایهٔ پرتفوی باشد ۱؛ وگرنه از آخرین
     close جفت‌ارز موجود در `market_data.bars` (مستقیم یا معکوس)؛ نبود آن = 422.
   - پوزیشن باز، خوشهٔ همبستگی، `spread_bps` و `seen_idempotency_keys` در این
     برش خالی/`None` هستند چون جدول پوزیشن و اسپرد در فاز ۵ اضافه می‌شوند.
   - سشن بازار: crypto همیشه باز؛ forex دوشنبه–جمعه UTC؛ equity/etf دوشنبه–جمعه
     ۱۳:۳۰–۲۰:۰۰ UTC.
7. **decision پس از ارزیابی:** خط لوله یک‌بار ارزیابی می‌شود تا `halted` (R007/R008)
   به‌دست آید، تصمیم امضا و در همان درخواست persist می‌شود؛ `halted` ردیف
   `risk.daily_state` را علامت می‌زند.
8. **portfolio-check:** وزن‌های هدف کسری از NAV هستند و باید نامنفی باشند
   (Pydantic). بررسی‌ها: R015 (مجموع وزن‌های ناخالص ≤ ۱ + `max_leverage`، یعنی با
   پیش‌فرض ۱)، R016 (تمرکز ابزار؛ و تمرکز خانواده اگر `instrument_families` داده
   شود)، R017 (جمع وزن هر خوشهٔ همبستگی ≤ سقف). کدهای سند ۰۳ برای تمرکز/همبستگی
   «R010، R011» نوشته شده، اما در سند ۰۶ این قواعد R016/R017 هستند؛ همان کدهای
   سند ۰۶ استفاده می‌شوند.
9. **emergency-halt:** در یک تراکنش: kill switch با دامنهٔ global/portfolio/strategy
   (idempotent)، `risk.daily_state.halted = true` برای پرتفوی‌های متأثر همان روز
   (global: همه؛ portfolio: همان؛ strategy: پرتفوی‌های دارای استقرار آن استراتژی)،
   رویداد `risk.kill_switch.triggered` در `ops.outbox` و audit. پاسخ فقط پس از
   commit. `scope_ref` برای `portfolio`/`strategy` اجباری است و برای `global`
   نباید مقدار داشته باشد (422).
10. **verify-signature:** امضای HMAC و سن تصمیم با `max_decision_age_s` سیاست همان
    پرتفوی (پیش‌فرض ۳۰ ثانیه در نبود سیاست) بررسی می‌شود. پاسخ ۲۰۰ با
    `valid: false` و `error` (`SIGNATURE_FORMAT`, `SIGNATURE_INVALID`,
    `DECISION_EXPIRED`). بدنهٔ بدون `signature` یا نامعتبر 422 می‌گیرد.
