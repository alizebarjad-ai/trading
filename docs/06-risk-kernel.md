# ۰۶ — موتور مستقل ریسک (Risk & Compliance Kernel)

## ۱. جایگاه و تضمین استقلال

- سرویس مستقل `apps/risk-kernel`، کد در `libs/risk_kernel`، فرایند جدا، role دیتابیس جدا (`aat_risk`).
- **بدون LLM، بدون کتابخانهٔ ایجنت، بدون شبکه به بیرون** جز API داخلی خودی. ورودی فقط دادهٔ ساختاریافته است.
- تصمیم قطعی و تکرارپذیر است: با همان ورودی و همان نسخهٔ سیاست، همان خروجی. هیچ random، هیچ زمان نسبی جابجا (`decided_at` از ساعت سرویس است ولی در تست قابل تزریق).
- امضای خروجی: `HMAC-SHA256(server_key, canonical_json(decision))`. `execution` پیش از هر ارسال امضا و انقضا را بررسی می‌کند. ایجنت‌ها کلید امضا ندارند.
- هیچ endpointی برای تغییر سیاست از داخل intelligence یا execution وجود ندارد. تغییر سیاست فقط از API عمومی، با دو تأییدکننده، نسخهٔ جدید، و audit.

## ۲. خط لولهٔ بررسی قواعد

ترتیب اجباری است. قاعدهٔ اول که `reject` بدهد، حکم نهایی است. قواعد `resize` فقط حجم را کاهش می‌دهند و ادامه می‌یابد.

| کد | نام | شرط رد |
|---|---|---|
| R001 | `INSTRUMENT_ALLOWED` | ابزار در فهرست مجاز پرتفوی/حساب نیست |
| R002 | `MARKET_OPEN` | بازار/سشن برای این ابزار بسته است (قاعدهٔ سشن در `markets.*`) |
| R003 | `MODE_MATCH` | `mode` پرتفوی با محیط سرویس/حساب هم‌خوان نیست |
| R004 | `ACCOUNT_ENABLED` | حساب `disabled` یا `read_only` است |
| R005 | `LEGAL_LOCK` | `portfolio.mode=live` و سرمایه‌گذار `third_party` و `legal_activation=false` |
| R006 | `KILL_SWITCH` | kill switch سراسری/پرتفوی/استراتژی در حالت `triggered` برای ورود جدید؛ خروج‌های `reduce-only` همچنان مجازند |
| R007 | `DAILY_LOSS_LIMIT` | `realized_pnl + unrealized_pnl ≤ -daily_loss_limit_pct × start_equity` (پیش‌فرض ۱٪) |
| R008 | `DRAWDOWN_STOP` | drawdown از سقف `peak_equity ≥ drawdown_stop_pct` (۱۰٪) → state `halted` و رد |
| R009 | `DRAWDOWN_WARNING` | drawdown ≥ ۵٪ → هشدار، ورود فقط `resize` به نصف تا بررسی |
| R010 | `REGIME_BLOCK` | رژیم جاری برای خانوادهٔ استراتژی مجاز نیست (`regime_policy`) یا `crisis_shock` |
| R011 | `STRATEGY_DEPLOYMENT` | استراتژی برای این پرتفوی `active` نیست یا در `paper` است و درخواست `live` است |
| R012 | `SIGNAL_VALIDITY` | `TradePlan.as_of` و `signal_bar_ts` بیش از حد کهنه (بخش ۵) |
| R013 | `PER_TRADE_RISK` | ریسک معامله (با حجم درخواستی) > `max_risk_per_trade_pct` (۰٫۵٪) → در صورت امکان `resize`، اگر حجم کمتر از حداقل مجاز شد `reject` |
| R014 | `OPEN_RISK_CAP` | مجموع ریسک پوزیشن‌های باز + ریسک جدید > `max_open_risk_pct` (۲٪) → `resize` به فضای باقی‌مانده یا رد |
| R015 | `LEVERAGE_CAP` | notional (بدهی) نسبت به equity بیش از `max_leverage` (۰ در فاز آغازین) → رد |
| R016 | `CONCENTRATION` | سهم notional یک ابزار یا یک خانواده از NAV > سقف (پیش‌فرض ۲۰٪ ابزار / ۴۰٪ خانواده) → `resize` یا رد |
| R017 | `CORRELATION_CAP` | exposición تجمعی گروه همبسته (همبستگی ≥ ۰٫۷ در پنجرهٔ ۶۰ روزه) > `max_correlated_exposure_pct` (۴۰٪) → `resize` یا رد |
| R018 | `LIQUIDITY_SPREAD` | **فقط ورود جدید:** اسپرد جاری > `max_spread_bps` یا حجم پیشنهادی > `max_participation` → رد؛ برای exit/reduce/flatten فقط telemetry و بدون رد |
| R019 | `DUPLICATE` | `idempotency_key` تکراری یا پوزیشن باز هم‌جهت برای همان استراتژی/ابزار (مگر با سیاست صریح pyramid مخالف) |
| R020 | `PROTECTIVE_ORDER` | `intent_type=entry` بدون `stop_price` معتبر (سمت درست نسبت به قیمت ورود، فاصله ≥ حداقل tick) |

قواعد خروج (`intent_type ∈ {exit, reduce, flatten}`): فقط R001–R006، R011 و R012 به‌عنوان قواعد رد بررسی می‌شوند؛ R018 فقط برای ورود جدید اعمال می‌شود و در مسیر خروج صرفاً اطلاعات اسپرد موجود را برای audit ثبت می‌کند. اسپرد مفقود، کهنه، نامعتبر یا بالاتر از سقف نباید خروج/کاهش/Flatten را رد کند. محدودیت‌های ورود (R007–R010، R013–R017) نیز مانع کاهش ریسک نمی‌شوند. R007/R008 حالت `halted` را ثبت می‌کنند و ورودهای جدید را رد می‌کنند، ولی خروج را آزاد می‌گذارند. R006 نیز فقط ورود جدید را متوقف می‌کند؛ خروج reduce-only برای کاهش ریسک مجاز است. خروج عادی باید bar معتبر داشته باشد؛ `emergency_exit=true` فقط برای `FLATTEN` و با امضای Risk Kernel، `position_id` دقیق، حجم حداکثر برابر پوزیشن باز و اعتبار زمانی تصمیم مجاز است تا اختلال/کهنگی feed مانع بستن پوزیشن بدون محافظ نشود. R002 (باز بودن بازار و اتصال venue) و R004 (وضعیت مجاز حساب) همچنان برقرارند.

## ۳. پارامترهای سیاست پیش‌فرض (`core.risk_policies.params`)

```json
{
  "risk_per_trade_pct": "0.25",
  "max_risk_per_trade_pct": "0.50",
  "max_open_risk_pct": "2.0",
  "daily_loss_limit_pct": "1.0",
  "drawdown_warning_pct": "5.0",
  "drawdown_stop_pct": "10.0",
  "max_leverage": "0",
  "max_instrument_concentration_pct": "20",
  "max_family_concentration_pct": "40",
  "max_correlated_exposure_pct": "40",
  "correlation_threshold": "0.7",
  "correlation_window_days": 60,
  "max_decision_age_s": 30,
  "max_exit_decision_age_s": 5,
  "max_bar_staleness_bars": 2,
  "allowed_instruments": ["EURUSD","GBPUSD","USDJPY","AAPL","MSFT","SPY","QQQ","XLK","BTC-USD","ETH-USD"],
  "allowed_families_by_regime": {
    "bull": ["trend_following","momentum","breakout","multi_timeframe"],
    "bear": ["trend_following","breakout","volatility"],
    "sideways": ["mean_reversion","stat_arb"],
    "high_volatility": ["volatility","breakout"],
    "low_volatility": ["mean_reversion","stat_arb"],
    "crisis_shock": [],
    "trend_transition": ["trend_following","breakout"]
  },
  "kill_switch_on_drawdown": true
}
```

این اعداد نقطهٔ شروع هستند، نه توصیهٔ سرمایه‌گذاری. تغییر هر پارامتر = نسخهٔ جدید سیاست + دو تأییدکننده + audit.

## ۴. حجم‌دهی (Position Sizing)

فرمول مرجع:

```
risk_amount = equity × risk_per_trade_pct
risk_per_unit = |entry_ref_price − stop_price| × contract_size × fx_conversion(quote→base)
raw_qty = risk_amount / risk_per_unit
qty = floor_to_step(raw_qty, lot_step)        # همیشه رو به پایین، هرگز به سود ریسک گرد نمی‌شود
```

گام‌های کامل اجرا:

1. `equity` = NAV پرتفوی از آخرین snapshot معتبر (`risk.daily_state` یا snapshot تازه‌تر از ۶۰ ثانیه).
2. تبدیل ارز: `value_per_unit` نهایی باید به ارز پایهٔ حساب تبدیل شود. Risk Kernel فقط از جفت‌ارز دقیق با `venue='forexer'` و `asset_class='forex'` استفاده می‌کند؛ نرخ از کندل بستهٔ `1h` با `ts <= as_of` و `received_at <= as_of` خوانده می‌شود و بیش از دو بازهٔ یک‌ساعته کهنه مجاز نیست. نرخ مبهم، مفقود، کهنه یا ارز نامشخص باعث `risk-context-unavailable` می‌شود؛ Yahoo یا برابری فرضی USD/USDT جایگزین نمی‌شود.
3. هزینه‌ها: `risk_per_unit` شامل اسپرد جاری و کمیسیون رفت‌وبرگشت نمی‌شود (stop فاصله را تعیین می‌کند)، اما بررسی R018 اسپرد و R013 سقف ریسک را به‌طور جدا اعمال می‌کنند. در بک‌تست و گزارش، هزینه‌ها از سود کم می‌شوند (سند ۰۷).
4. گرد کردن: به مضرب `lot_step` رو به پایین. اگر `qty < min_qty` یا `qty × price < min_notional` → `reject` با `R013_BELOW_MIN_SIZE`.
5. سقف‌های R014–R017 به‌صورت `resize` اعمال می‌شوند: `qty = min(qty, remaining_capacity_i)` برای هر سقف.
6. خروجی: `approved_quantity` به‌صورت decimal رشته‌ای، همراه با `checks` کامل که مقدار هر سقف و مقدار مصرف‌شده را نشان می‌دهد.

مثال محاسبه (تست مرجع `tests/unit/risk/test_sizing.py`):

- equity = 10,000 USD، `risk_per_trade_pct` = 0.25٪ → risk_amount = 25 USD.
- EURUSD: entry 1.08425، stop 1.08100 → فاصله 0.00325. `contract_size` = 100,000 (1 lot). ارزش یک واحد (1 EUR در 1 lot) = 100,000 USD.
- `risk_per_unit` برای 1 unit = 0.00325 USD... در پیاده‌سازی، واحد محاسبه «1 lot» است تا با `lot_step` هم‌خوان باشد: ریسک هر lot = 0.00325 × 100,000 = 325 USD. `lots = 25 / 325 = 0.0769` → گرد به `lot_step` 0.01 → 0.07 lot.
- اگر سقف ریسک باز باقی‌مانده 1.2٪ (120 USD) باشد و این معامله 25 USD ≈ 0.25٪، R014 پاس می‌شود.

هرگونه اختلاف بین فرمول مستند و کد، در تست واحد باید شکست بدهد.

## ۵. قواعد زمانی و کهنگی

- `max_bar_staleness_bars = 2`: آخرین کندل بستهٔ تایم‌فریم استراتژی نباید قدیمی‌تر از آن باشد. `signal_bar_ts` باید با آخرین کندل بسته هم‌خوان باشد و اختلاف با `as_of` > `max_decision_age_s` رد می‌شود.
- داده‌ای که `published_at` آن بعد از `as_of` است در دسترس نیست (لایهٔ داده آن را فیلتر می‌کند؛ Risk Kernel نیز `input_refs.as_of` را بررسی می‌کند).
- در `live`، اگر heartbeat دادهٔ بازار قطع شود (> ۲ × timeframe)، R012 همهٔ ورودهای جدید را رد می‌کند و execution سفارش‌های limit باز غیرمحافظ را لغو می‌کند.

## ۶. مدیریت خروج (قطعیت‌محور)

- **حد ضرر اولیه**: از `TradePlan.stop_price`؛ قبل از باز شدن پوزیشن به‌عنوان سفارش محافظ در venue ثبت می‌شود.
- **حد سود**: اختیاری؛ چند هدف می‌تواند باشد. بستن جزئی فقط با درصدهای از پیش تعریف‌شده در `TradePlan`.
- **Trailing stop**: فقط در جهت کاهش ریسک. دو نوع: درصدی یا ATR-based. هر تغییر باید در `trailing_config` تعریف شده و در بک‌تست آزمون شده باشد. حد ضرر هرگز دورتر نمی‌شود؛ برای این کار هم در execution و هم در Risk Kernel بررسی `new_stop_improves_risk` وجود دارد.
- **خروج مبتنی بر رژیم**: اگر `market_regime_agent` رژیم را به `crisis_shock` تغییر دهد، `monitoring_agent` پیشنهاد کاهش می‌دهد اما حجم و اجرا بر اساس سیاست (`reduce_only`) انجام می‌شود.
- **خطر پرتفوی**: وقتی مصرف ریسک باز پرتفوی > ۹۰٪ سقف شود، ورود جدید رد و کاهش پوزیشن‌های کم‌اعتماد (بر اساس `confidence` و `strategy_health`) پیشنهاد می‌شود؛ اجرای آن خودکار با `reduce_only` است.
- **اختلال ارتباطی**: `execution` وضعیت اتصال venue را به Risk Kernel اطلاع می‌دهد (`POST /internal/risk/connectivity`)؛ در حالت قطع، R002/R004 ورود جدید را رد می‌کند و هیچ سفارش جدیدی ارسال نمی‌شود.

## ۷. توقف اضطراری (Kill Switch)

- منابع فعال‌سازی خودکار: drawdown ≥ ۱۰٪، زیان روزانه ≥ ۱٪ (halt روز، ورودها تا روز بعد)، شکست زنجیرهٔ audit، قطع هم‌زمان داده و اتصال venue، اختلاف reconciliation مالی.
- فعال‌سازی دستی: endpoint عمومی `POST /risk/kill-switch` با نقش `trader`.
- دامنه: `global`، `portfolio:<id>`، `strategy:<id>`.
- عمل: state در DB commit، رویداد `risk.kill_switch.triggered`، توقف فوری همهٔ ورودهای جدید، و ارسال `flatten` برای پوزیشن‌ها فقط در صورت `global` یا سیاست `flatten_on_kill` (پیش‌فرض: پوزیشن‌های موجود حفظ stop خود را دارند؛ flatten اختیاری و صریح است).
- رفع: فقط با نقش `risk_admin`، تأیید دوم، دلیل مستند؛ ثبت در `risk.kill_switch` و `audit.events`.
- فایل watchdog مستقل روی سرور: اگر Risk Kernel بیش از ۱۰ ثانیه پاسخ ندهد، سرویس execution خودش را در حالت «no new orders» می‌گذارد (fail-closed، نه fail-open).

## ۸. چندپرتفویی و جداسازی

- هر پرتفوی سیاست ریسک مستقل دارد (`policy_id`). حداقل‌های ایمنی سراسری (`hard_floor`: risk_per_trade ≤ 0.5٪، leverage=0 در فاز آغازین) قابل بازنویسی با سیاست پرتفوی نیستند؛ `min(policy, hard_floor)` اعمال می‌شود.
- **Cross-Portfolio Risk Controller**: پیش از تأیید، Exposure تجمعی سرمایه‌گذار (مجموع پرتفوی‌های او) و پرتفوی‌های تحت مدیریت هم‌زمان (در حالت multi-investor) در برابر `cross_portfolio_max_exposure_pct` بررسی می‌شود.
- هیچ پرتفویی نمی‌تواند وجهِ پرتفوی دیگر را ببیند یا استفاده کند. Risk Kernel فقط equity همان پرتفوی را می‌خواند. انتقال وجه تابع مجوزهای جداگانه و خارج از این سرویس است.

## ۹. ثبت و حسابرسی

هر تصمیم (تأیید، تغییر حجم، رد، halt) یک ردیف در `risk.risk_decisions` دارد شامل ورودی‌های هر قاعده و خروجی. تست منفی: هر قاعده در `tests/unit/risk/test_rules_negative.py` با حداقل یک سناریوی رد و یک مرز دقیق (حالت مساوی) آزمون می‌شود. معیار پذیرش: ۱۰۰٪ سفارش‌های غیرمجاز در مجموعهٔ تست منفی رد شوند؛ اگر یک تست منفی عبور کند، build شکست می‌خورد.

## ۱۰. مرز حقوقی (قفل سخت)

`core.portfolios.legal_activation` فقط با endpoint `/investors/{id}/legal-activation`، نقش `compliance`، `legal_ref`، و ثبت audit تغییر می‌کند. Risk Kernel در هر ارزیابی live برای `third_party` این پرچم و وجود `legal_activation_ref` را از DB می‌خواند. نبود آن = `R005_LEGAL_LOCK`، بدون استثنا و بدون feature flag قابل دور زدن. داده‌های سرمایه‌گذار در پاسخ‌های API با scope نقش فیلتر می‌شوند و در هیچ پایگاه دادهٔ تحلیلی مشترک بدون تجمیع نمی‌روند.
