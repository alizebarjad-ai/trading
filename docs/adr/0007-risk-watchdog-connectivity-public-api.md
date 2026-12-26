# ADR-0007 — Watchdog، connectivity و endpointهای عمومی فاز ۴

تاریخ: 2026-12-26
وضعیت: پذیرفته‌شده

## زمینه

باقی‌ماندهٔ فاز ۴ طبق `docs/STATUS.md`: رویداد اتصال venue (docs/06 §۶)، kill
switch خودکار (docs/06 §۷)، فایل watchdog (docs/06 §۷) و endpointهای عمومی
بخش‌های ۲٫۵ و ۲٫۶ سند ۰۳. سند ۰۳ احراز هویت JWT + RBAC با scope پرتفوی را
می‌خواهد.

## تصمیم‌ها

1. **Connectivity (migration `0012_risk_connectivity`):** جدول
   `risk.connectivity_status` با `venue` یکتا، `connected`، `reported_at` و
   `detail`. `POST /internal/risk/connectivity` ورودی
   `{venue, connected, reported_at?, detail?}` را ثبت می‌کند؛ `reported_at`
   آیندهٔ بیشتر از ساعت سرویس 422 می‌گیرد. audit
   `risk.connectivity.changed` فقط وقتی وضعیت عوض شود نوشته می‌شود.
   `context_loader` اگر یکی از venueهای حساب‌های همان پرتفوی `connected=false`
   داشته باشد `connectivity_ok=false` می‌گذارد → R002 ورود جدید را رد می‌کند.
   نبود رکورد = متصل (قطعی فقط با گزارش صریح ثبت می‌شود).
2. **Kill switch خودکار (docs/06 §۷):** در `persist_decision` وقتی تصمیم
   `halted=true` بدهد (R007 زیان روزانه یا R008 drawdown)، در همان تراکنش kill
   switch با دامنهٔ `portfolio`، `triggered_by='system'` و دلیل
   `R007_DAILY_LOSS_LIMIT` یا `R008_DRAWDOWN_STOP` فعال می‌شود (idempotent،
   همراه outbox و audit). `auto_halt_reason` از `checks` تصمیم این را تعیین
   می‌کند؛ برای خروج‌ها هم اگر breach باشد kill switch ثبت می‌شود ولی خود خروج
   آزاد می‌ماند.
3. **Watchdog (`aat_risk_service.watchdog`):** فرایند مستقل (`python -m
   aat_risk_service.watchdog`) با متغیرهای `RISK_KERNEL_URL`، `KILL_SWITCH_FILE`،
   `RISK_WATCHDOG_TIMEOUT_S` (پیش‌فرض ۱۰) و `RISK_WATCHDOG_INTERVAL_S`. اگر
   `/healthz` بیشتر از timeout جواب ندهد، فایل kill switch را به‌صورت اتمیک
   (`mkstemp` + `fsync` + `os.replace`) با وضعیت `no_new_orders` می‌نویسد؛ با
   بازگشت پاسخ، فایل را حذف می‌کند. منطق قطعی (`watchdog_state`،
   `run_watchdog`) با تزریق `clock`/`sleep`/`probe` تست می‌شود.
4. **احراز هویت API عمومی (`aat_api.auth`):** توکن HS256 با هدر
   `Authorization: Bearer <token>` حاوی `sub`، `exp` و `roles`
   (= `role` + `scope_portfolio`). `API_AUTH_SECRET` اگر تنظیم نباشد، همهٔ
   endpointهای محافظت‌شده با 503 `auth-not-configured` رد می‌شوند (fail-closed).
   امضای غلط، توکن منقضی یا نقش ناشناس 401 با RFC 7807. در استقرار واقعی IdP
   بیرونی (OIDC + TOTP طبق سند ۰۳ §۶) همین توکن‌ها را صادر می‌کند؛ endpointهای
   فاز ۰ (`/status`, `/overview`) بدون تغییر باقی ماندند تا داشبورد نشکند.
5. **جداسازی نقش‌ها:** `/portfolios` و `/portfolios/{id}` و `/positions` و
   `/risk/status` و `/risk/policies` با `aat_portfolio.domain` فیلتر scope
   می‌شوند (403 با RFC 7807). `/investors` فقط `compliance`/`admin`؛
   `legal-activation` فقط `compliance`؛ تغییر سیاست فقط `risk_admin` با
   `second_approver` متفاوت و دلیل؛ trigger kill switch برای
   `trader`/`risk_admin`/`admin` (scope پرتفوی باید در دسترس همان کاربر باشد)؛
   release فقط `risk_admin` با دو تأییدکنندهٔ متفاوت.
6. **اعمال writer:** endpointهای عمومی ریسک از توابع کتابخانهٔ `aat_risk.store`
   (همان مسیر نوشتن با audit و outbox) و `aat_portfolio.store` استفاده می‌کنند؛
   در استقرار چندسرویسی نقش DB `aat_risk` فقط به risk-kernel نوشتن `risk` را
   می‌دهد و API از طریق internal API عمل می‌کند (در فاز ۵ با mTLS نهایی
   می‌شود). هیچ عددی ساخته نمی‌شود: نبود snapshot یا daily_state در پاسخ‌ها
   `null` است و `/portfolios/{id}/positions` تا اضافه شدن جدول
   `trading.positions` لیست خالی برمی‌گرداند.
7. **Risk status:** `aat_risk.status.compute_usage` مصرف ریسک باز، زیان روزانه و
   drawdown را از `risk.daily_state` + سیاست فعال و `list_policies` +
   `load_daily_state` خوانده می‌شود؛ `halted` ترکیب `daily_state.halted` و kill
   switchهای فعال مرتبط (global، همان پرتفوی، استراتژی‌های مستقر در پرتفوی).
   سیاست فعال در `GET /risk/status` از `load_policy` می‌آید.
8. **Legal activation:** `aat_portfolio.store.activate_legal` پرتفوی را
   بررسی می‌کند که متعلق به همان سرمایه‌گذار باشد (وگرنه 404)،
   `legal_activation=true` و `legal_activation_ref` را در همان تراکنش با audit
   `legal.activation.changed` می‌نویسد. تکرار با همان `legal_ref` idempotent است.

## پیامدها

- فاز ۴ از نظر endpointهای سند ۰۳ کامل شد؛ تنها وابسته‌های فاز ۵ باقی است
  (پوزیشن باز، خوشهٔ همبستگی و اسپرد در `RiskContext`).
- `RiskDecision`های ردشده با R007/R008 دیگر فقط `daily_state.halted` را علامت
  نمی‌زنند؛ kill switch دائمی پرتفوی هم ثبت می‌شود و رفع آن دو تأییدکننده
  لازم دارد (طبق سند ۰۶ §۷).
- API عمومی برای endpointهای جدید به `API_AUTH_SECRET` نیاز دارد؛ نبود آن
  باعث 503 می‌شود نه دسترسی باز.
