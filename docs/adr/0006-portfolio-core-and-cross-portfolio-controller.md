# ADR-0006 — Portfolio core و Cross-Portfolio Risk Controller

تاریخ: 2026-12-26
وضعیت: پذیرفته‌شده

## زمینه

سند ۰۸ برای فاز ۴ «Portfolio core: NAV، snapshot، multi-portfolio، جداسازی نقش‌ها» و
«Cross-portfolio controller» را می‌خواهد. سند ۰۶ §۸ می‌گوید پیش از تأیید،
Exposure تجمعی سرمایه‌گذار (مجموع پرتفوی‌های او) در برابر
`cross_portfolio_max_exposure_pct` بررسی می‌شود و هیچ پرتفویی نباید وجه پرتفوی
دیگر را ببیند یا استفاده کند. سند ۰۲ جدول snapshot ندارد؛ سند ۰۶ §۴ می‌گوید
`equity` از `risk.daily_state` یا snapshot تازه‌تر از ۶۰ ثانیه می‌آید.

## تصمیم‌ها

1. **جدول snapshot (`core.portfolio_snapshots`، migration `0011_portfolio_core`):**
   هر ردیف `(portfolio_id, as_of)` یکتا دارد و شامل `nav`، `gross_exposure`
   (مجموع notional پوزیشن‌های باز) و `source` است. ثبت snapshot با
   `aat_portfolio.store.create_snapshot` idempotent است (همان `as_of` همان
   `snapshot_id` را برمی‌گرداند) و در همان تراکنش audit
   `portfolio.snapshot.recorded` می‌نویسد. `snapshot_from_daily_state` وقتی ردیف
   `risk.daily_state` نباشد خطا می‌دهد و هیچ عددی نمی‌سازد.
2. **پکیج `aat_portfolio` (`libs/portfolio`):** طبق سند ۰۱ فقط به `aat_core` و DB
   وابسته است؛ به `aat_risk`، ایجنت‌ها، `aat_api` یا LLM import ندارد (قرارداد
   `import-linter` جدید). منطق خالص NAV (`nav_from_daily_state`)، PnL روزانه/هفتگی/
   ماهانه (`pnl_for_window`) و جداسازی نقش‌ها در `domain.py` است.
3. **PnL پنجره‌ها:** PnL هر پنجره = NAV آخرین snapshot با `as_of <= now` منهای NAV
   آخرین snapshot با `as_of <= now - window` (۱، ۷ و ۳۰ روز). اگر یک سر موجود نباشد
   `null` برمی‌گردد؛ عدد میان‌یابی یا ساختگی نیست. snapshot با تاریخ آینده دیده
   نمی‌شود (بدون look-ahead).
4. **جداسازی نقش‌ها (`can_view_portfolio`):** `admin` و `compliance` همهٔ پرتفوی‌ها
   را می‌بینند؛ `risk_admin` با binding سراسری (`scope_portfolio=NULL`) همه را؛
   `viewer`/`trader` (و `risk_admin` با scope) فقط پرتفوی‌های همان scope. binding
   بدون scope برای viewer/trader دسترسی نمی‌دهد (fail-closed). دادهٔ سرمایه‌گذار فقط
   برای `compliance`/`admin` است. دسترسی به پرتفوی غیرمجاز `AccessDenied` می‌دهد.
5. **Cross-Portfolio Risk Controller (`aat_risk.cross_portfolio`):** بررسی قطعی
   `projected = gross_notional + new_notional` در برابر
   `total_nav × cross_portfolio_max_exposure_pct / 100`. `total_nav` و
   `gross_notional` مجموع همهٔ پرتفوی‌های همان سرمایه‌گذار از آخرین snapshot با
   `as_of <= now` هستند. برابری با سقف مجاز است (مثل بقیهٔ سقف‌ها)؛ NAV کل صفر یا
   منفی باعث رد می‌شود.
6. **اتصال به خط لولهٔ ریسک (R021):** قاعدهٔ جدید `R021 CROSS_PORTFOLIO_EXPOSURE`
   در انتهای مسیر ورود، پس از R020 اجرا می‌شود و در صورت عبور از سقف با
   `reject` و detail `R021_CROSS_PORTFOLIO_EXPOSURE` رد می‌کند. مسیر خروج پیش از
   این قاعده برمی‌گردد، پس کاهش ریسک هرگز با R021 بسته نمی‌شود. اگر
   `RiskContext.cross_portfolio` داده نشود (تست‌های واحد قدیمی)، R021 به‌صورت
   `pass` با `inputs={"evaluated": false}` ثبت می‌شود. سرویس همیشه آن را از DB
   بار می‌کند.
7. **بارگذاری در `context_loader`:**
   - اگر snapshot تازه‌ای (حداکثر ۶۰ ثانیه، `as_of <= now`) وجود داشته باشد،
     `equity` از `nav` آن می‌آید؛ وگرنه فرمول قبلی
     `start_equity + realized_pnl + unrealized_pnl` از `risk.daily_state`.
   - سرمایه‌گذار تک‌پرتفویی: state با NAV و gross همان پرتفوی.
   - سرمایه‌گذار چندپرتفویی: برای همهٔ پرتفوی‌هایش snapshot با `as_of <= now`
     لازم است؛ نبود یکی = `ContextUnavailable` و پاسخ 422
     `risk-context-unavailable` (fail-closed؛ Exposure کمتر شمرده نمی‌شود).
8. **بدون endpoint جدید:** R021 از طریق همان `POST /internal/risk/evaluate`
   اجرا می‌شود. endpointهای عمومی بخش‌های ۲٫۵ و ۲٫۶ سند ۰۳ در برش بعدی اضافه
   می‌شوند.

## پیامدها

- هر پرتفوی snapshot مستقل دارد و هیچ کوئری‌ای equity پرتفوی دیگر را برای
  sizing استفاده نمی‌کند؛ فقط جمع exposure سرمایه‌گذار برای R021 خوانده می‌شود.
- `risk.daily_state` بدون snapshot هم مثل قبل کار می‌کند؛ snapshot تازه‌تر
  (≤ ۶۰ ثانیه) اولویت دارد.
- R001–R020 بدون تغییر ماندند؛ R021 فقط سقف سرمایه‌گذار را اضافه می‌کند.
