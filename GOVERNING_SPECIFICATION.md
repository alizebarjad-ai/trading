> **CURRENT GOVERNING SPECIFICATION — VERSION 1.1**
>
> The authoritative and latest AAT development instructions are now maintained in [GOVERNING_SPECIFICATION_v1.1.md](GOVERNING_SPECIFICATION_v1.1.md).
>
> - Status: **CURRENT / AUTHORITATIVE**
> - Version: **1.1**
> - Effective date: **2027-01-01**
> - Baseline main commit: `4306ba51b3f896554bc014b3e8989848622852c9`
>
> Version 1.1 supersedes version 1.0 for all future development, implementation, testing, phase ordering and acceptance gates. Version 1.0 is retained below as historical source material and must not be used as the current execution plan where it conflicts with version 1.1.
>
> **Important current user constraints:** no new market-data extraction until all non-backtest coding is complete; use existing locally stored Forexer and other market data without requiring Neon capacity; Bloomberg, Reuters/LSEG and other professional news sources are in scope subject to actual access and licensing; backtests/research remain deferred until the non-backtest phases pass their exit gates; Vercel deployments are strictly prohibited while dashboard work is inactive, including preview/test/repeated deployments and deployments for backend, API, library, data, migration, test or documentation changes; preserve deployment quota; ordinary engineering work proceeds continuously without repeated approval requests; Live trading always requires explicit human authorization.
>
> ---
>
پیشنهاد من این است که این توسعه را به‌صورت یک ارتقای معماری و نه صرفاً اضافه‌کردن چند استراتژی و اندیکاتور انجام بدهی. اگر موتور جدید بدون تفکیک مسئولیت‌ها وارد سیستم شود، خیلی زود چند مدل و چند عامل هوش مصنوعی با سیگنال‌های متناقض خواهیم داشت که معلوم نیست کدام‌یک باید تصمیم نهایی را بگیرد؛ چیزی که در سیستم معاملاتی خودکار اصلاً مطلوب نیست.

متن زیر را به‌عنوان **سند اجرایی توسعه سیستم معاملات هوشمند** آماده کرده‌ام. ساختار فعلی سیستم، LightGBM، HMM، عامل‌های تحلیلی، موتور مدیریت ریسک و محدودیت‌های اعتبارسنجی حفظ می‌شوند. توسعه‌های جدید باید به‌صورت ماژولار به آن‌ها متصل شوند.

# سند جامع توسعه سیستم معاملات هوشمند

## افزودن موتور Session & ADR، توسعه Price Action، ارتقای منابع داده و خبری و تکامل معماری یادگیری ماشین

**نسخه:** 1.0\
**نوع سند:** دستورالعمل اجرایی توسعه نرم‌افزار\
**مخزن پروژه:** `alizebarjad-ai/trading`\
**شاخه اصلی:** `main`

---

# ۱. هدف و اصول بنیادین توسعه

هدف، ارتقای سیستم معاملاتی موجود به یک سامانه چندلایه و چنداستراتژی است که بتواند اطلاعات بازار، ساختار قیمت، رفتار سشن‌های معاملاتی، اخبار، داده‌های اقتصادی، شرایط کلان و خروجی مدل‌های یادگیری ماشین را به‌صورت هماهنگ تحلیل کند.

توسعه باید بر اصول زیر استوار باشد:

1. حفظ معماری فعلی و توسعه تدریجی آن؛ بازنویسی کامل سیستم ممنوع است، مگر اینکه ضرورت فنی آن با شواهد مشخص اثبات شود.
2. استقلال منطقی استراتژی‌ها از یکدیگر.
3. تفکیک تحلیل بازار از تولید سیگنال، تصمیم معاملاتی و اجرای سفارش.
4. استفاده از داده‌های معتبر، زمان‌مند و قابل ردیابی.
5. جلوگیری از نشت اطلاعات آینده به داده‌های آموزشی و بک‌تست.
6. ارزیابی تمام استراتژی‌ها با داده‌های خارج از نمونه.
7. عدم فعال‌سازی خودکار مدل یا استراتژی صرفاً به دلیل موفقیت فرایند آموزش.
8. تمام سفارش‌ها باید از هسته مدیریت ریسک فعلی عبور کنند.
9. هیچ عامل هوش مصنوعی نباید بتواند محدودیت‌های ریسک یا مجوزهای اجرای معاملات را دور بزند.
10. فعال‌سازی معاملات واقعی فقط پس از عبور از مراحل اعتبارسنجی و تأیید صریح انجام شود.

## ۲. معماری هدف

معماری توسعه‌یافته باید شامل لایه‌های زیر باشد:

### لایه اول: دریافت و مدیریت داده

مسئول دریافت، اعتبارسنجی، ذخیره‌سازی و زمان‌بندی داده‌ها:

- داده قیمت و کندل
- داده حجم و نقدشوندگی
- داده بازارهای مشتقه
- داده اخبار
- داده‌های اقتصادی
- داده بانک‌های مرکزی
- داده بازارهای مرتبط
- داده ساختار و سشن‌های معاملاتی

تمام داده‌ها باید دارای منبع، زمان دریافت، زمان انتشار، زمان معتبرشدن، نماد، تایم‌فریم و شناسه نسخه باشند.

### لایه دوم: پردازش و استخراج ویژگی

ماژول‌های مستقل:

- Technical Feature Engine
- Price Action Engine
- Session Structure Engine
- ADR Engine
- Market Regime Engine
- News Intelligence Engine
- Macro Intelligence Engine
- Cross-Market Feature Engine
- Derivatives & Liquidity Engine

### لایه سوم: موتورهای استراتژی

هر استراتژی باید ماژول مستقل داشته باشد و از یک قرارداد استاندارد برای دریافت داده و تولید سیگنال استفاده کند.

استراتژی‌های موجود حفظ شوند:

- Breakout
- Trend Following

استراتژی‌های جدید:

- Session & ADR
- Price Action
- در مراحل بعدی: Volatility Expansion و سایر استراتژی‌هایی که مزیت آماری آن‌ها اثبات شده باشد.

### لایه چهارم: هوش مصنوعی و مدل‌های یادگیری ماشین

- LightGBM
- CatBoost
- XGBoost به‌عنوان مدل مقایسه‌ای
- Gaussian HMM
- FinBERT
- GARCH یا مدل معادل پیش‌بینی نوسان
- Meta-Model برای ترکیب خروجی مدل‌ها

### لایه پنجم: تصمیم‌گیری و کنترل ریسک

- Strategy Signal Aggregator
- Market Regime Filter
- News & Event Risk Filter
- Portfolio Risk Manager
- Position Sizing
- Order Validation
- Execution Kernel

**نکته معماری:** هیچ استراتژی یا مدل هوش مصنوعی نباید مستقیماً سفارش ارسال کند. تمام خروجی‌ها باید به قالب استاندارد تصمیم تبدیل شده و از Risk Kernel و Execution Layer عبور کنند.

---

# ۳. توسعه موتور Session & ADR Strategy Engine

## ۳.۱. هدف

ساخت یک موتور مستقل برای تحلیل رفتار قیمت در سشن‌های آسیا، لندن و نیویورک.

این موتور ابتدا برای بازار فارکس طراحی شود و سپس برای طلا توسعه پیدا کند.

نمادهای مرحله اول:

- EUR/USD
- GBP/USD
- USD/JPY
- XAU/USD

این موتور نباید در استراتژی Breakout موجود ادغام شود. باید مستقل باشد تا عملکرد آن جداگانه اندازه‌گیری و مقایسه شود.

## ۳.۲. ماژول Session Manager

یک ماژول مرکزی برای مدیریت ساعات بازار ایجاد شود.

سشن‌های اولیه:

| سشن     | ساعت مرجع اولیه UTC |
| ------- | ------------------- |
| آسیا    | 00:00 تا 08:00      |
| لندن    | 07:00 تا 16:00      |
| نیویورک | 13:00 تا 22:00      |

این ساعت‌ها صرفاً محدوده اولیه‌اند و باید از طریق تنظیمات قابل تغییر باشند.

الزامات:

- استفاده از منطقه زمانی واقعی بازارها.
- پشتیبانی از تغییر ساعت تابستانی و زمستانی.
- عدم استفاده از ساعت ثابت UTC برای شبیه‌سازی DST.
- امکان تنظیم جداگانه ساعت سشن برای هر نماد.
- ثبت زمان شروع و پایان هر سشن در داده‌های تاریخی.
- شناسایی تعطیلات و روزهای معاملاتی غیرعادی.
- مدیریت هم‌پوشانی لندن و نیویورک.
- تشخیص روزهای تعطیل یا کم‌نقدشونده.

## ۳.۳. ماژول ADR

محاسبه شاخص Average Daily Range:

- ADR(10)
- ADR(20)

فرمول:

ADR(n) = میانگین High-Low روزانه در n روز معاملاتی گذشته

ویژگی‌های موردنیاز:

- ADR فعلی
- دامنه مصرف‌شده روزانه
- درصد مصرف ADR
- فضای باقی‌مانده تا ADR
- مقایسه دامنه امروز با میانگین تاریخی
- محاسبه ADR جداگانه برای هر نماد

فرمول مصرف ADR:

ADR Consumed % = (Today's High - Today's Low) / ADR × 100

این مقدار باید با اطلاعات در دسترس در همان زمان محاسبه شود، نه با High و Low نهایی روز که هنوز اتفاق نیفتاده‌اند.

قواعد:

- ADR به‌تنهایی سیگنال خرید یا فروش تولید نکند.
- ADR برای جلوگیری از ورود دیرهنگام استفاده شود.
- در صورت مصرف بخش بزرگی از ADR، ورودهای تعقیب‌کننده قیمت محدود یا مسدود شوند.
- آستانه‌های مصرف ADR برای هر نماد قابل تنظیم و قابل اعتبارسنجی باشند.

## ۳.۴. محاسبه محدوده سشن

برای هر روز معاملاتی محاسبه شود:

- Asia High
- Asia Low
- Asia Midpoint
- London High
- London Low
- New York High
- New York Low
- Daily Open
- Previous Day High
- Previous Day Low
- Previous Day Close
- فاصله قیمت جاری تا هر سطح
- درصد فاصله نسبت به ATR یا ADR

سطوح باید با شناسه روز معاملاتی و منطقه زمانی مشخص ذخیره شوند.

## ۳.۵. چهار الگوی معاملاتی اصلی

### الگوی اول: Asia Range Breakout

شرایط بررسی:

1. تشکیل محدوده آسیا.
2. شناسایی سقف و کف معتبر.
3. عبور قیمت از محدوده در سشن لندن.
4. بررسی قدرت حرکت و نوسان.
5. بررسی حجم یا شاخص‌های جایگزین نقدشوندگی.
6. بررسی وضعیت روند در تایم‌فریم بالاتر.
7. بررسی فضای باقی‌مانده ADR.
8. بررسی اخبار مهم نزدیک به زمان ورود.

سیگنال معتبر صرفاً با عبور یک کندل از سقف یا کف صادر نشود. کیفیت شکست، بسته‌شدن کندل، فاصله از سطح و احتمال شکست کاذب باید بررسی شوند.

### الگوی دوم: Liquidity Sweep & Reversal

هدف شناسایی جمع‌آوری نقدینگی بالای سقف یا پایین کف محدوده آسیا یا سطوح مهم روز قبل است.

شرایط:

1. شناسایی سطح نقدینگی.
2. عبور موقت قیمت از سطح.
3. بازگشت قیمت به محدوده قبلی.
4. تأیید برگشت با ساختار کندلی یا شکست ساختار کوتاه‌مدت.
5. بررسی جهت روند تایم‌فریم بالاتر.
6. بررسی فضای حرکتی باقی‌مانده.
7. بررسی نسبت سود به زیان.

صرفاً لمس یا عبور قیمت از سقف و کف نباید Liquidity Sweep تلقی شود.

### الگوی سوم: London Momentum

شناسایی حرکت جهت‌دار در سشن لندن.

ویژگی‌ها:

- قدرت حرکت نسبت به ATR
- شکست ساختار
- افزایش دامنه کندل‌ها
- تثبیت قیمت خارج از محدوده آسیا
- هم‌جهتی با روند تایم‌فریم بالاتر
- وضعیت ADR
- وضعیت خبرهای اقتصادی

ورود باید در محدوده‌ای انجام شود که نسبت ریسک به بازده مناسب باقی مانده باشد.

### الگوی چهارم: New York Continuation / Reversal

دو حالت مستقل داشته باشد:

**Continuation:**

- حرکت لندن دارای جهت مشخص باشد.
- ساختار روند حفظ شده باشد.
- قیمت پس از اصلاح یا تثبیت مجدداً حرکت کند.
- فضای ADR کافی وجود داشته باشد.

**Reversal:**

- حرکت لندن نشانه‌های ضعف داشته باشد.
- قیمت در محدوده مهم نقدینگی قرار گرفته باشد.
- Sweep یا شکست ساختار معکوس تأیید شود.
- تأیید کندلی یا ساختاری دریافت شود.

این دو حالت باید جداگانه بک‌تست و ارزیابی شوند.

## ۳.۶. فیلترهای موتور سشن

- Regime Filter
- ADR Filter
- Higher Timeframe Trend Filter
- Volatility Filter
- News Event Filter
- Spread Filter
- Liquidity Filter
- Maximum Daily Trades
- Session Time Filter
- Risk/Reward Filter

## ۳.۷. تنظیمات اختصاصی نمادها

پارامترهای EUR/USD، GBP/USD، USD/JPY و XAU/USD نباید یکسان فرض شوند.

برای هر نماد موارد زیر قابل تنظیم باشند:

- ساعات مؤثر سشن
- ADR Period
- ATR Period
- حداقل قدرت شکست
- حداقل فاصله Stop
- حداکثر Spread
- حداقل R:R
- آستانه مصرف ADR
- زمان‌های ممنوعه ورود
- هزینه معامله و لغزش قیمت

برای طلا، هزینه، اسپرد، لغزش و رفتار نوسانی باید مستقل مدل‌سازی شود. داده حجم در CFD یا Spot FX نیز نباید به‌عنوان حجم کل بازار تلقی شود.

---

# ۴. توسعه موتور Price Action

## ۴.۱. هدف

ایجاد یک موتور تخصصی تحلیل رفتار قیمت که بتواند ساختار بازار، شکست‌ها، تغییر روند، نقدینگی، عرضه و تقاضا و الگوهای کندلی را شناسایی کند.

این موتور باید مستقل از Technical Agent باشد و خروجی آن به‌صورت ویژگی‌های ساختاریافته در اختیار استراتژی‌ها و مدل‌های ML قرار گیرد.

## ۴.۲. Market Structure Engine

شناسایی نقاط Swing High و Swing Low با روش قابل تنظیم و بدون استفاده از اطلاعات آینده.

ساختارهای موردنیاز:

- Higher High (HH)
- Higher Low (HL)
- Lower High (LH)
- Lower Low (LL)
- Range / Sideways Structure

خروجی:

- جهت ساختار بازار
- آخرین Swing High
- آخرین Swing Low
- فاصله قیمت تا نقاط ساختاری
- قدرت و اعتبار ساختار
- تایم‌فریم ساختار
- زمان شکل‌گیری هر نقطه

نکته مهم: تشخیص Swing باید فقط پس از تأیید نقاط لازم انجام شود. استفاده از کندل‌های آینده برای تأیید نقطه در زمان گذشته، باعث Lookahead Bias می‌شود.

## ۴.۳. BOS Engine

Break of Structure:

شناسایی شکست ساختار قبلی در جهت روند.

ویژگی‌ها:

- جهت شکست
- سطح شکسته‌شده
- زمان شکست
- اندازه حرکت نسبت به ATR
- کیفیت بسته‌شدن کندل
- قدرت حرکت پس از شکست
- تأیید یا عدم تأیید در تایم‌فریم بالاتر

شکست با سایه کندل به‌تنهایی نباید الزاماً BOS معتبر تلقی شود.

## ۴.۴. CHoCH Engine

Change of Character:

شناسایی اولین تغییر مهم در ساختار رفتاری بازار.

ویژگی‌ها:

- جهت ساختار قبلی
- جهت تغییر
- سطحی که شکسته شده
- قدرت شکست
- میزان تأیید
- احتمال تغییر روند در برابر اصلاح موقت

CHoCH نباید معادل قطعی تغییر روند تلقی شود؛ این خروجی یک نشانه ساختاری با درجه اطمینان است.

## ۴.۵. Liquidity Engine

شناسایی:

- Equal Highs
- Equal Lows
- Previous Day High/Low
- Previous Week High/Low
- Asia High/Low
- Swing High/Low
- Buy-side Liquidity
- Sell-side Liquidity

ویژگی‌های موردنیاز:

- فاصله سطوح
- تعداد برخوردها
- مدت اعتبار سطح
- Sweep Detection
- Reclaim Detection
- شدت حرکت پس از Sweep

## ۴.۶. Supply & Demand Engine

شناسایی نواحی عرضه و تقاضا بر اساس:

- حرکت قدرتمند خروجی از محدوده
- ساختار کندل‌های پیش از حرکت
- اندازه حرکت نسبت به ATR
- تعداد بازگشت‌ها
- میزان نفوذ قیمت به محدوده
- زمان تشکیل محدوده
- وضعیت ساختار بازار

هر ناحیه باید امتیاز اعتبار داشته باشد و با گذشت زمان یا استفاده مکرر اعتبار آن کاهش یابد.

## ۴.۷. Order Block Engine

شناسایی محدوده‌های احتمالی Order Block:

- آخرین کندل مخالف قبل از حرکت جهت‌دار معتبر
- وجود Displacement
- ارتباط با BOS یا CHoCH
- محل قرارگیری نسبت به ساختار بازار
- میزان استفاده قبلی از محدوده
- قدرت حرکت خروجی

Order Block صرفاً بر اساس رنگ آخرین کندل مخالف تعریف نشود.

## ۴.۸. Fair Value Gap Engine

شناسایی FVG در الگوهای سه‌کندلی.

ویژگی‌ها:

- محدوده شکاف
- جهت
- اندازه نسبت به ATR
- زمان ایجاد
- میزان پرشدن
- وضعیت فعال یا غیرفعال
- ارتباط با Displacement و BOS

FVG باید به‌صورت ناحیه و ویژگی قابل اندازه‌گیری ذخیره شود، نه صرفاً یک علامت روی نمودار.

## ۴.۹. Candlestick Pattern Engine

الگوهای پایه:

- Pin Bar
- Engulfing
- Inside Bar
- Outside Bar
- Doji
- Morning / Evening Star
- Rejection Candle
- Strong Momentum Candle

برای هر الگو ویژگی‌های زیر استخراج شود:

- نسبت بدنه به کل دامنه
- نسبت سایه بالا و پایین
- اندازه کندل نسبت به ATR
- محل بسته‌شدن
- جهت کندل
- موقعیت نسبت به حمایت، مقاومت و ساختار
- تأیید در کندل بعدی

تشخیص الگو به‌تنهایی سیگنال معاملاتی نباشد.

## ۴.۱۰. Multi-Timeframe Analysis

تحلیل هم‌زمان تایم‌فریم‌ها:

- Higher Timeframe: جهت و ساختار اصلی
- Intermediate Timeframe: ساختار میانی و سطوح مهم
- Lower Timeframe: نقطه ورود و تأیید

تایم‌فریم‌ها باید برای هر استراتژی قابل تنظیم باشند.

اطلاعات تایم‌فریم بالاتر تنها پس از بسته‌شدن کندل آن تایم‌فریم در دسترس است. استفاده از اطلاعات کندل ناتمام باید صریحاً کنترل شود.

## ۴.۱۱. Price Action Scoring

برای هر موقعیت معاملاتی امتیاز مستقل محاسبه شود:

- Structure Score
- BOS/CHoCH Score
- Liquidity Score
- Supply/Demand Score
- Order Block Score
- FVG Score
- Candlestick Confirmation Score
- Higher Timeframe Alignment

وزن‌ها باید قابل تنظیم باشند و با داده خارج از نمونه اعتبارسنجی شوند.

امتیاز Price Action نباید به‌صورت دلخواه یا ثابت به احتمال موفقیت معامله تبدیل شود.

---

# ۵. ایجاد استراتژی مستقل Price Action

پس از تکمیل Engine، یک استراتژی مستقل با نام پیشنهادی `price_action_structure` ایجاد شود.

الگوهای اولیه:

1. BOS Continuation
2. CHoCH Reversal
3. Liquidity Sweep & Reclaim
4. Supply/Demand Retest5. Order Block Retest
6. FVG Continuation

هر الگو ابتدا به‌صورت ماژول مستقل پیاده‌سازی و بک‌تست شود.

قواعد:

- ورود فقط با تأیید کافی.
- Stop Loss بر اساس ساختار بازار و نوسان.
- Take Profit بر اساس ساختار، نقدینگی و نسبت ریسک به بازده.
- جلوگیری از ورود در محدوده‌های کم‌نقدشونده.
- جلوگیری از ورود تکراری روی یک سطح بدون شرایط جدید.
- مدیریت معاملات باز از طریق Risk Kernel.
- عدم تغییر مستقیم سفارش‌های اجرایی توسط ماژول Price Action.

در مرحله اول، این استراتژی روی EUR/USD، GBP/USD، USD/JPY و XAU/USD آزمایش شود. اضافه‌کردن نمادهای دیگر پس از ارزیابی مستقل انجام شود.

---

# ۶. ارتقای منابع خبری و اطلاعاتی

## ۶.۱. معماری News Intelligence

یک لایه مستقل با نام `News Intelligence Engine` ایجاد شود.

این موتور باید:

1. اخبار را از منابع مختلف دریافت کند.
2. خبرهای تکراری را شناسایی و ادغام کند.
3. زمان انتشار واقعی را ثبت کند.
4. خبر را به نماد، صنعت، کشور و دارایی مرتبط متصل کند.
5. نوع رویداد را تشخیص دهد.
6. احساس و جهت احتمالی خبر را تحلیل کند.
7. اهمیت و اعتبار منبع را ارزیابی کند.
8. تأثیر بالقوه بر بازارهای مرتبط را بررسی کند.
9. خروجی ساختاریافته به Feature Store ارائه دهد.

Google News RSS فعلی حذف نشود، اما به‌عنوان منبع تجمیع‌کننده و مکمل باقی بماند، نه مرجع قطعی صحت خبر.

## ۶.۲. منابع خبری پیشنهادی

### سطح اول: منابع اقتصادی و خبری عمومی

- GDELT: دریافت گسترده اخبار جهانی و داده‌های رویداد.
- Google News RSS: حفظ پوشش فعلی و کشف خبر.
- Reuters: منبع حرفه‌ای خبری، در صورت دسترسی مجاز و خرید مجوز.
- Bloomberg: منبع حرفه‌ای و مالی، در صورت دسترسی مجاز و خرید مجوز.

دسترسی به Reuters و Bloomberg باید بر اساس قرارداد و مجوز رسمی باشد. از Scraping محتوای دارای محدودیت یا دور زدن کنترل دسترسی استفاده نشود.

### سطح دوم: اخبار و افشای اطلاعات شرکت‌ها

- SEC EDGAR
- SEC Company Filings
- گزارش‌های 10-K
- گزارش‌های 10-Q
- گزارش‌های 8-K
- Earnings Announcements
- Corporate Actions

اطلاعات شرکت‌ها باید به نماد بورسی و زمان انتشار دقیق متصل شوند.

### سطح سوم: بانک‌های مرکزی

- Federal Reserve
- ECB
- Bank of England
- Bank of Japan
- SNB
- Bank of Canada
- Reserve Bank of Australia

موارد مهم:

- نرخ بهره
- بیانیه‌های سیاست پولی
- سخنرانی مقامات
- صورت‌جلسات
- تصمیمات اضطراری
- تغییر انتظارات نرخ بهره

## ۶.۳. طبقه‌بندی اخبار

هر خبر باید در یکی از دسته‌های زیر قرار گیرد:

- Monetary Policy
- Inflation
- Employment
- GDP / Growth
- Corporate Earnings
- Geopolitical
- Trade / Tariffs
- Fiscal Policy
- Banking / Financial Stability
- Energy / Commodities
- Crypto Regulation
- Crypto Market Events
- Corporate Actions
- Market Structure / Exchange Events

## ۶.۴. تحلیل خبری با FinBERT

مدل FinBERT به‌عنوان مدل تخصصی تحلیل احساس اخبار مالی اضافه شود.

وظایف:

- Positive / Negative / Neutral
- Sentiment Confidence
- Financial Entity Recognition
- Asset Relevance
- Event Classification

در صورت امکان، مدل‌های تخصصی‌تر رویدادمحور نیز به‌صورت قابل مقایسه بررسی شوند.

خروجی FinBERT نباید مستقیماً دستور خرید یا فروش باشد.

خروجی باید به شکل داده ساختاریافته ذخیره شود:

- خبر و شناسه یکتا
- منبع
- زمان انتشار
- زمان دریافت
- دارایی مرتبط
- دسته رویداد
- Sentiment
- Confidence
- Event Importance
- Impact Horizon
- احتمالات یا جهت اثر
- نسخه مدل تحلیل‌گر

## ۶.۵. تشخیص خبر تکراری و خبرهای متناقض

سیستم باید بتواند:

- خبرهای تکراری را تشخیص دهد.
- نسخه‌های مختلف یک خبر را به هم مرتبط کند.
- خبر اولیه را از بازنشر تشخیص دهد.
- اخبار متناقض را حفظ و گزارش کند.
- اعتبار منبع را در امتیاز نهایی دخالت دهد.

تعداد بازنشر یک خبر نباید به‌اشتباه به‌عنوان چند رویداد مستقل در نظر گرفته شود.

## ۶.۶. Economic Calendar

تقویم اقتصادی باید از حالت محدود به FOMC خارج شود.

رویدادهای اصلی:

- CPI
- Core CPI
- PCE
- Core PCE
- NFP
- Unemployment Rate
- Wage Growth
- GDP
- Retail Sales
- PMI
- ISM
- Interest Rate Decisions
- Central Bank Speeches
- Initial Jobless Claims

برای هر رویداد ثبت شود:

- زمان دقیق انتشار
- کشور و ارز مرتبط
- مقدار Actual
- مقدار Forecast
- مقدار Previous
- مقدار Revised
- اهمیت رویداد
- منبع
- زمان واقعی انتشار داده

برای تصمیم‌گیری در لحظه، فقط اطلاعاتی استفاده شود که در همان زمان واقعاً منتشر شده‌اند.

## ۶.۷. مدیریت ریسک خبر

News Event Filter باید امکان تعیین وضعیت زیر را داشته باشد:

- Normal
- Caution
- Restricted
- Blocked

برای مثال، در زمان رویدادهای بسیار مهم، ورود جدید می‌تواند موقتاً محدود یا مسدود شود.

قواعد باید بر اساس نوع دارایی، شدت رویداد و نتایج بک‌تست قابل تنظیم باشند.

این فیلتر نباید بدون بررسی، تمام معاملات باز را به‌صورت خودکار ببندد. مدیریت معاملات باز باید طبق سیاست ریسک جداگانه انجام شود.

---

# ۷. توسعه داده‌های اقتصادی و کلان

## ۷.۱. منابع اصلی

### آمریکا

- FRED
- ALFRED
- BLS
- BEA
- Federal Reserve

### اروپا

- ECB
- Eurostat

### بریتانیا

- Bank of England
- ONS

### ژاپن

- Bank of Japan
- Statistics Bureau of Japan

## ۷.۲. شاخص‌های کلان

حداقل شاخص‌های زیر دریافت شوند:

- CPI
- Core CPI
- PCE
- Core PCE
- GDP
- Industrial Production
- Retail Sales
- Employment
- Unemployment
- Wage Growth
- PMI
- Interest Rates
- Yield Curve
- Government Bond Yields
- Central Bank Balance Sheet

## ۷.۳. الزام Point-in-Time Data

این بخش از مهم‌ترین اصلاحات سیستم است.

داده اقتصادی ممکن است بعداً اصلاح شود. بنابراین نگهداری فقط آخرین مقدار داده کافی نیست.

برای هر مشاهده باید موارد زیر ذخیره شود:

- Observation Date
- Release Timestamp
- First Published Value
- Revised Value
- Revision Timestamp
- Source
- Vintage Identifier

برای داده‌های آمریکا، ALFRED به‌عنوان منبع تاریخچه نسخه‌های منتشرشده استفاده شود.

در بک‌تست باید نسخه‌ای از داده استفاده شود که در زمان تصمیم معاملاتی در دسترس بوده است.

استفاده از مقدار اصلاح‌شده امروز در شبیه‌سازی تصمیم‌های گذشته ممنوع است.

مقادیر مصنوعی زمان انتشار، مانند قرار دادن زمان انتشار یک روز پس از تاریخ مشاهده، نباید جایگزین زمان واقعی انتشار شوند.

---

# ۸. توسعه داده‌های بازارهای مشتقه و کریپتو

این لایه ابتدا برای بازار رمزارز و سپس در صورت دسترسی برای سایر بازارها توسعه یابد.

داده‌های موردنیاز:

- Funding Rate
- Open Interest
- Liquidations
- Long/Short Ratio
- Order Book Depth
- Bid/Ask Imbalance
- Spread
- Volume
- Taker Buy/Sell Volume

منابع پیشنهادی:

- API رسمی صرافی‌های مورد استفاده
- Glassnode
- Coin Metrics

Glassnode و Coin Metrics در صورت نیاز و پس از بررسی هزینه و مجوز استفاده شوند.

در مرحله اول از API رسمی صرافی‌ها استفاده شود تا هزینه‌ها کنترل شوند.

اطلاعات هر صرافی باید با شناسه منبع و زمان دریافت ثبت شود. داده یک صرافی نباید به‌عنوان نماینده قطعی کل بازار کریپتو تلقی شود.

---

# ۹. توسعه Cross-Market Intelligence

یک موتور برای تحلیل ارتباط بازارهای مختلف ایجاد شود.

دارایی‌ها و شاخص‌های پیشنهادی:

- DXY
- VIX
- US Treasury 2Y
- US Treasury 10Y
- Gold
- Oil
- S&P 500
- Nasdaq 100
- Major Equity Indices
- EUR/USD
- USD/JPY
- Bitcoin
- Ethereum

ویژگی‌های قابل استخراج:

- Rolling Correlation
- Correlation Breakdown
- Relative Strength
- Cross-Asset Momentum
- Yield Differential
- Risk-On / Risk-Off
- Volatility Spillover

همبستگی‌ها باید متناسب با تایم‌فریم، پنجره زمانی و رژیم بازار محاسبه شوند.

همبستگی تاریخی نباید به‌عنوان رابطه علّی یا تضمین‌کننده رفتار آینده تلقی شود.

---

# ۱۰. ارتقای معماری یادگیری ماشین

## ۱۰.۱. حفظ مدل‌های فعلی

مدل‌های فعلی حذف نشوند:

- LightGBM برای پیش‌بینی جهت بازار
- Gaussian HMM برای تشخیص رژیم بازار

این مدل‌ها به‌عنوان Baseline حفظ شوند و عملکرد مدل‌های جدید با آن‌ها مقایسه شود.

## ۱۰.۲. ارتقای Feature Engineering

ویژگی‌های جدید:

### Price Action Features

- HH/HL/LH/LL
- BOS
- CHoCH
- Liquidity Sweep
- Reclaim
- Equal High/Low
- Supply/Demand Distance
- Order Block Distance
- FVG Size
- FVG Fill Ratio
- Candle Structure

### Session Features

- Session ID
- Session Range
- Session High/Low Distance
- Asia Range Width
- London Breakout Strength
- New York Momentum
- ADR10
- ADR20
- ADR Consumed %
- Remaining ADR

### News Features

- News Sentiment
- News Confidence
- Event Importance
- News Surprise
- News Velocity
- News Source Reliability
- Asset Relevance
- Time Since Release

### Macro Features

- Inflation Surprise
- Employment Surprise
- Rate Differential
- Yield Curve Slope
- GDP Surprise
- Central Bank Policy Change
- Macro Regime

### Derivatives Features

- Funding Rate
- Open Interest Change
- Liquidation Intensity
- Long/Short Imbalance
- Order Book Imbalance

### Cross-Market Features

- DXY Momentum
- VIX Regime
- Treasury Yield Change
- Gold/DXY Relationship
- Rolling Cross-Asset Correlation

تمام ویژگی‌ها باید دارای زمان معتبرشدن و نسخه باشند.

## ۱۰.۳. مدل‌های جدید

### CatBoost

به‌عنوان مدل مقایسه‌ای و مکمل LightGBM برای داده‌های جدولی اضافه شود.

مزیت مورد انتظار:

- مدیریت ویژگی‌های غیرخطی
- عملکرد روی داده‌های ترکیبی
- مقایسه پایداری با LightGBM

### XGBoost

به‌عنوان مدل مقایسه‌ای اضافه شود، نه اینکه از ابتدا جایگزین مدل فعلی شود.

### FinBERT

برای استخراج ویژگی خبری استفاده شود.

خروجی آن به Feature Store منتقل شود و در صورت اثبات ارزش افزوده به مدل جهت یا Meta-Model داده شود.

### GARCH

برای تخمین و پیش‌بینی نوسان استفاده شود.

خروجی‌ها:

- Conditional Volatility
- Volatility Forecast
- Volatility Regime

این مدل نباید به‌عنوان مدل پیش‌بینی جهت قیمت استفاده شود، مگر اینکه آزمون مستقل چنین کاربردی را توجیه کند.

### مدل‌های عمیق‌تر

TCN و Temporal Fusion Transformer فقط در مراحل بعدی و در صورت وجود داده کافی و مزیت آماری اثبات‌شده بررسی شوند.

فعلاً توسعه مدل‌های پیچیده و پرهزینه اولویت ندارد.

Reinforcement Learning نیز در این مرحله اولویت اجرایی نیست.

## ۱۰.۴. ارتقای HMM

HMM فعلی با پنج رژیم و دو ویژگی ساده، به‌عنوان Baseline باقی بماند.

توسعه:

- آزمایش تعداد حالت‌های مختلف
- افزودن ویژگی‌های نوسان و بازده
- بررسی پایداری حالت‌ها
- بررسی انتقال بین حالت‌ها
- بررسی معنای اقتصادی هر رژیم
- آزمون پایداری در دوره‌های زمانی متفاوت

نام‌گذاری رژیم‌ها نباید صرفاً بر اساس شماره State انجام شود. حالت‌های مدل ممکن است بین آموزش‌های مختلف جابه‌جا شوند.

## ۱۰.۵. Meta-Model

یک Meta-Model برای ترکیب خروجی مدل‌ها و استراتژی‌ها ایجاد شود.

ورودی‌ها:

- LightGBM Prediction
- CatBoost Prediction
- XGBoost Prediction
- HMM Regime
- Price Action Score
- Session Strategy Score
- News Sentiment
- Macro Features
- Volatility Forecast
- Cross-Market Features

خروجی:

- Probability Up
- Probability Down
- Probability Neutral
- Confidence
- Expected Return
- Expected Risk
- Model Agreement
- Signal Quality
وزن مدل‌ها نباید به‌صورت دستی و دائمی تعیین شود. وزن‌ها باید در فرایند آموزش و اعتبارسنجی زمانی تعیین شوند.

Meta-Model نیز باید با داده خارج از نمونه ارزیابی شود.

هیچ مدل یا عامل خبری نباید بتواند بدون محدودیت بر تصمیم نهایی غلبه کند.

---

# ۱۱. بازطراحی اعتبارسنجی و آموزش مدل‌ها

این بخش پیش‌نیاز استفاده معتبر از مدل‌های جدید است.

## ۱۱.۱. Walk-Forward Validation

تقسیم ساده 60/20/20 به‌تنهایی کافی نیست.

فرایند آموزش باید به شکل Walk-Forward انجام شود:

1. آموزش روی بازه تاریخی اول.
2. اعتبارسنجی روی بازه بعدی.
3. آزمون روی بازه زمانی بعد از آن.
4. حرکت پنجره زمانی به جلو.
5. تکرار فرایند در چند دوره مختلف.

تمام نتایج باید به تفکیک نماد و تایم‌فریم ثبت شوند.

## ۱۱.۲. Purging & Embargo

در صورت هم‌پوشانی برچسب‌های آینده با مرز دوره‌های آموزش و آزمون:

- داده‌های هم‌پوشان حذف شوند.
- Embargo متناسب با افق پیش‌بینی اعمال شود.
- هیچ اطلاعاتی از دوره آزمون وارد آموزش نشود.

## ۱۱.۳. Calibration

کالیبراسیون احتمال‌ها باید با روش‌های زمانی و بدون اختلاط تصادفی داده‌ها انجام شود.

روش‌های قابل بررسی:

- Isotonic Regression
- Platt Scaling

Brier Score، Log Loss و Calibration Error گزارش شوند.

## ۱۱.۴. معیارهای ارزیابی

برای مدل:

- Brier Score
- Brier Skill Score
- Log Loss
- Precision
- Recall
- F1
- Calibration Error
- Performance by Regime

برای استراتژی:

- Net Return
- Sharpe Ratio
- Sortino Ratio
- Maximum Drawdown
- Profit Factor
- Win Rate
- Expectancy
- Average R
- Turnover
- Exposure
- Trade Count
- Performance by Instrument
- Performance by Session
- Performance by Regime

معیارها باید پس از کسر هزینه‌های معامله محاسبه شوند.

## ۱۱.۵. هزینه واقعی معامله

بک‌تست باید موارد زیر را در نظر بگیرد:

- Spread
- Commission
- Slippage
- Funding
- Borrow Cost
- Margin
- Liquidity
- Latency
- Partial Fills

برای هر بازار مدل هزینه اختصاصی تعریف شود.

## ۱۱.۶. Model Acceptance Gate

مدل جدید فقط در صورتی قابل فعال‌سازی باشد که:

1. از Baseline مشخص بهتر باشد.
2. در چند پنجره Walk-Forward عملکرد قابل قبول داشته باشد.
3. Calibration قابل قبول داشته باشد.
4. عملکرد آن وابسته به یک نماد یا دوره خاص نباشد، مگر اینکه صریحاً به همان نماد محدود شده باشد.
5. هزینه معاملات را پوشش دهد.
6. در شرایط مختلف بازار پایداری کافی نشان دهد.
7. هیچ نشانه جدی از Leakage یا Overfitting وجود نداشته باشد.

آموزش موفق به معنی تأیید مدل نیست.

مدل ناموفق نباید به‌صورت خودکار جایگزین مدل فعال شود.

---

# ۱۲. استاندارد مشترک خروجی استراتژی‌ها

تمام استراتژی‌ها باید از قرارداد یکسان استفاده کنند.

خروجی استاندارد هر استراتژی حداقل شامل:

- Strategy ID
- Strategy Version
- Instrument
- Timeframe
- Timestamp
- Signal Direction
- Signal Strength
- Entry Reference
- Stop Loss
- Take Profit
- Expected Risk/Reward
- Confidence
- Regime Compatibility
- Expiration
- Reason Codes
- Feature Snapshot
- Data Provenance

جهت سیگنال:

- LONG
- SHORT
- FLAT

سیگنال باید دارای زمان انقضا باشد تا در صورت قدیمی‌شدن شرایط بازار اجرا نشود.

## ۱۲.۱. Signal Aggregator

موتور تجمیع سیگنال‌ها باید:

- سیگنال‌های تکراری را شناسایی کند.
- تعارض استراتژی‌ها را تشخیص دهد.
- وضعیت رژیم بازار را بررسی کند.
- میزان توافق مدل‌ها را محاسبه کند.
- از ورودهای هم‌زمان و هم‌جهتِ بیش از حد جلوگیری کند.
- ریسک تجمعی پورتفولیو را در نظر بگیرد.

در صورت تعارض شدید، خروجی می‌تواند FLAT باشد.

تعداد استراتژی‌های موافق نباید به‌تنهایی معیار تصمیم نهایی باشد. همبستگی و استقلال واقعی آن‌ها نیز باید بررسی شود.

---

# ۱۳. امنیت و کنترل اجرای معاملات

موارد زیر الزامی هستند:

- تمام تصمیم‌ها و سفارش‌ها دارای شناسه یکتا باشند.
- Idempotency در ورود، خروج و Flatten کامل باشد.
- تمام فیلدهای سفارش در Risk Decision Hash پوشش داده شوند.
- وضعیت سفارش‌های نامشخص از طریق reconciliation کامل بازیابی شود.
- سفارش‌های Partial Fill به‌درستی مدیریت شوند.
- Stop Loss بعد از هر Fill مجدداً بررسی و محاسبه شود.
- خطاهای HTTP نباید به‌عنوان پاسخ خالی یا موفقیت تلقی شوند.
- خطاهای احراز هویت و مجوز دسترسی باید به‌عنوان اختلال اتصال تشخیص داده شوند.
- Account Reference در تمام Adapterها معتبر و مؤثر باشد.
- Reduce-only و Cancel semantics با API رسمی هر صرافی تطبیق داده شوند.
- برای هر صرافی تست Integration مستقل وجود داشته باشد.
- مدیریت Secret، Rate Limit، MFA و Rotation رعایت شود.
- هیچ استراتژی نتواند مستقیماً به Credential یا Adapter اجرایی دسترسی نامحدود داشته باشد.

هرگونه توسعه باید از هسته مدیریت ریسک موجود تبعیت کند و مجاز به کاهش محدودیت‌های آن نیست.

---

# ۱۴. استاندارد ذخیره‌سازی و پایش

برای هر منبع داده، مدل و استراتژی موارد زیر ثبت شوند:

- Version
- Source
- Timestamp
- Data Quality
- Feature Version
- Model Version
- Strategy Version
- Training Period
- Validation Results
- Activation Status

پایش مداوم:

- Data Drift
- Feature Drift
- Prediction Drift
- Performance Decay
- Regime Change
- News Source Failure
- API Failure
- Missing Data
- Stale Data

در صورت اختلال داده، خروجی نامعتبر یا قدیمی، سیستم باید از تولید معامله جدید بر اساس آن اطلاعات جلوگیری کند.

بازگشت به نسخه قبلی مدل باید ممکن باشد.

---

# ۱۵. مراحل اجرایی توسعه

توسعه به مراحل زیر تقسیم شود:

## فاز صفر: بررسی وضعیت فعلی

- بررسی آخرین Commit مخزن.
- بررسی ساختار فعلی Data Gateway و Feature Store.
- بررسی قرارداد استراتژی‌های فعلی.
- بررسی Risk Kernel و Execution Layer.
- بررسی تست‌ها و وضعیت CI.
- بررسی وضعیت واقعی Gate 1.
- ثبت نقاط بازگشت و نسخه پایه.

خروجی: گزارش Gap Analysis و برنامه تغییرات.

## فاز یک: اصلاح زیرساخت داده و اعتبارسنجی

- اصلاح Point-in-Time Data.
- اضافه‌کردن ALFRED و زمان واقعی انتشار.
- تکمیل Walk-Forward.
- افزودن Purging و Embargo.
- اصلاح Calibration.
- ایجاد Model Acceptance Gate.
- تکمیل مدل هزینه معاملات.

**این فاز پیش‌نیاز معتبر توسعه مدل‌ها و استراتژی‌های جدید است.**

## فاز دو: توسعه Price Action Engine

- Market Structure
- BOS / CHoCH
- Liquidity
- Sweep / Reclaim
- Supply & Demand
- Order Block
- FVG
- Candlestick Patterns
- Multi-Timeframe Analysis

ابتدا خروجی تحلیلی و ویژگی‌ها تولید شوند. سپس استراتژی مستقل ساخته شود.

## فاز سه: توسعه Session & ADR Engine

- Session Manager
- ADR Engine
- Session Levels
- Asia Range Breakout
- Liquidity Sweep & Reversal
- London Momentum
- New York Continuation / Reversal

این موتور مستقل باقی بماند.

## فاز چهار: گسترش منابع خبری و اقتصادی

- GDELT
- منابع خبری فعلی
- SEC EDGAR
- تقویم اقتصادی
- بانک‌های مرکزی
- BLS و BEA
- ECB و سایر منابع رسمی
- FinBERT
- News Deduplication
- Event Risk Filter

## فاز پنج: توسعه داده‌های مشتقه و بین‌بازاری

- Funding
- Open Interest
- Liquidations
- Order Book
- DXY
- VIX
- Treasury Yields
- Gold / Oil / Indices
- Cross-Market Features

## فاز شش: ارتقای مدل‌های یادگیری ماشین

- CatBoost
- XGBoost
- GARCH
- ارتقای HMM
- توسعه Feature Engineering
- Meta-Model

هر مدل باید جداگانه ارزیابی و سپس به معماری اضافه شود.

## فاز هفت: یکپارچه‌سازی استراتژی‌ها

- اتصال استاندارد همه استراتژی‌ها
- Signal Aggregator
- Regime Filter
- News Filter
- Portfolio Risk
- Conflict Resolution

## فاز هشت: بک‌تست و Paper Trading

برای هر استراتژی ابتدا ارزیابی مستقل انجام شود.

سپس ارزیابی ترکیبی پورتفولیو انجام شود.

شرایط:

- داده تاریخی معتبر
- هزینه واقعی
- Walk-Forward
- بررسی عملکرد در رژیم‌های مختلف
- بررسی همبستگی استراتژی‌ها
- Paper Trading
- ثبت تمام تصمیم‌ها و سفارش‌ها

فعال‌سازی معاملات واقعی در این فاز مجاز نیست.

## فاز نه: تأیید نهایی

فقط استراتژی‌ها و مدل‌هایی که از معیارهای پذیرش عبور کرده‌اند، امکان درخواست فعال‌سازی داشته باشند.

فعال‌سازی Live باید به تأیید صریح و مستقل نیاز داشته باشد.

---

# ۱۶. الزامات تست و معیار پذیرش نهایی

برای هر ماژول:

- Unit Test
- Integration Test
- Data Quality Test
- Historical Replay Test
- Regression Test
- Failure Handling Test

برای موتورهای استراتژی:

- Backtest مستقل
- Walk-Forward
- هزینه معاملات
- تحلیل حساسیت پارامترها
- آزمون در رژیم‌های مختلف
- بررسی پایداری نمادها
- بررسی Drawdown

برای موتور اجرا:

- Duplicate Submission
- Partial Fill
- Timeout
- Unknown Order State
- Cancel Failure
- Reconciliation
- Network Interruption
- Risk Limit Breach

هیچ مرحله‌ای صرفاً با سبزشدن CI پذیرفته نشود. تست‌های واقعی Integration و Paper نیز باید نتیجه قابل مشاهده داشته باشند.

---

# ۱۷. محدودیت‌های منابع و هزینه

در طراحی اولیه، هزینه سرویس‌های جانبی حداکثر ۵۰ دلار در ماه در نظر گرفته شود.

اولویت استفاده:

1. APIهای رسمی و منابع رایگان معتبر.
2. GDELT و منابع عمومی اخبار.
3. FRED، ALFRED، BLS، BEA و بانک‌های مرکزی.
4. APIهای رسمی صرافی‌ها.
5. مدل‌های متن‌باز قابل اجرای محلی یا روی زیرساخت موجود.
6. سرویس‌های پولی فقط در صورت اثبات ارزش افزوده.

Reuters، Bloomberg، Glassnode و Coin Metrics در صورت نیاز و پس از بررسی هزینه و مجوز استفاده اضافه شوند.

سیستم باید در صورت عدم دسترسی به یک منبع، با سیاست مشخص به کار خود ادامه دهد و اختلال آن منبع را ثبت کند.

---

# ۱۸. الزامات نهایی توسعه‌دهنده یا عامل برنامه‌نویس

قبل از شروع تغییرات:

1. آخرین وضعیت مخزن را از GitHub دریافت و بررسی کن.
2. Commit مبنا را ثبت کن.
3. مستندات و ساختار فعلی را مطالعه کن.
4. هیچ فایل یا قابلیت فعلی را بدون بررسی وابستگی‌ها حذف نکن.
5. قبل از تغییرات، Branch مستقل توسعه ایجاد کن.
6. تغییرات را مرحله‌بندی کن.
7. برای هر فاز تست‌های مرتبط را اضافه کن.
8. تست‌ها را واقعاً اجرا کن و گزارش بده.
9. مستندات فنی را با وضعیت واقعی کد هماهنگ نگه دار.
10. در صورت شکست تست، علت ریشه‌ای را اصلاح کن؛ از Patch موقت و کدهای Override پرهیز کن.

**ممنوعیت‌ها:**

- بازنویسی بی‌دلیل معماری فعلی
- افزودن مدل صرفاً به دلیل جدید یا پیشرفته‌بودن
- استفاده از داده آینده در آموزش و بک‌تست
- فعال‌سازی خودکار مدل نامعتبر
- ارسال سفارش مستقیم از Agent یا Strategy
- حذف محدودیت‌های Risk Kernel
- ادعای موفقیت تست بدون اجرای واقعی
- فعال‌سازی Live بدون تأیید نهایی
- اضافه‌کردن سرویس پولی بدون بررسی هزینه و مجوز
- استفاده از پارامترهای یکسان برای همه نمادها بدون آزمون

---

# ۱۹. خروجی مورد انتظار پروژه

پس از تکمیل توسعه، سیستم باید دارای این قابلیت‌ها باشد:

1. دو استراتژی فعلی Breakout و Trend Following با حفظ عملکرد و قابلیت مقایسه.
2. موتور مستقل Session & ADR.
3. موتور مستقل Price Action.
4. تحلیل ساختار بازار و نقدینگی.
5. تحلیل خبری و اقتصادی با منابع معتبر.
6. تشخیص رویدادهای اقتصادی و مدیریت ریسک خبر.
7. داده‌های Point-in-Time برای آموزش و بک‌تست.
8. تحلیل هم‌زمان بازارهای مرتبط.
9. مدل‌های ML قابل مقایسه و دارای چرخه پذیرش کنترل‌شده.
10. Meta-Model برای ترکیب خروجی‌ها.
11. مدیریت یکپارچه سیگنال‌ها و تعارض استراتژی‌ها.
12. هسته مدیریت ریسک مستقل و غیرقابل دور زدن.
13. بک‌تست واقع‌گرایانه و Paper Trading قابل پایش.
14. نسخه‌بندی کامل مدل‌ها، ویژگی‌ها و استراتژی‌ها.

**اصل نهایی:** هدف افزایش تعداد سیگنال‌ها یا پیچیدگی مدل‌ها نیست. هدف ساخت سیستمی است که با داده معتبر، ساختار تحلیلی قابل توضیح، ارزیابی آماری خارج از نمونه و کنترل ریسک سخت‌گیرانه، فقط زمانی معامله کند که مزیت آن با شواهد کافی تأیید شده باشد.

## **چند تصمیم مهم درباره نحوه اجرای این سند**

من ترتیب فازها را عمداً به این شکل تنظیم کردم:

| اولویت | توسعه                   | دلیل                                |
| ------ | ----------------------- | ----------------------------------- |
| ۱      | اصلاح داده و اعتبارسنجی | جلوگیری از نتیجه‌گیری غلط در بک‌تست |
| ۲      | Price Action            | استخراج ساختار واقعی بازار          |
| ۳      | Session & ADR           | اضافه‌کردن رفتار زمانی بازار        |
| ۴      | اخبار و اقتصاد          | تشخیص محرک‌های بنیادی حرکت          |
| ۵      | Cross-Market و مشتقات   | درک بهتر شرایط بازار                |
| ۶      | مدل‌های ML جدید         | استفاده از داده‌های غنی‌تر          |
| ۷      | Meta-Model              | ترکیب هوشمند خروجی‌ها               |

**سه نکته که نباید در اجرا فراموش شوند:**

1. **Price Action و Session & ADR دو موتور مستقل باشند.** ممکن است یک معامله هم‌زمان از هر دو تأیید بگیرد، اما نباید منطق داخلی آن‌ها به هم وابسته شود.
2. **خبر و داده اقتصادی ابتدا باید به ویژگی عددی و فیلتر ریسک تبدیل شوند.** صرفاً اضافه‌کردن یک مدل زبانی که اخبار را خلاصه می‌کند، ارتقای واقعی موتور معاملاتی نیست.
3. **مدل جدید لزوماً مدل بهتر نیست.** اگر CatBoost یا Meta-Model در آزمون خارج از نمونه از LightGBM بهتر نبود، نباید صرفاً به دلیل جدیدتر بودن فعال شود.

همچنین یک تصمیم اجرایی مهم: با توجه به اینکه قبلاً برای معماری فارکس، اولویت را به EUR/USD، GBP/USD و USD/JPY داده بودیم، پیشنهاد می‌کنم ابتدا همین سه جفت‌ارز را به‌عنوان دامنه اصلی اعتبارسنجی کنیم و XAU/USD را با مدل هزینه و پارامترهای مستقل در کنار آن توسعه دهیم. Paper Trading بدون اهرم هم باید قبل از هر تصمیم درباره معاملات واقعی انجام شود.

این سند مبنای توسعه است، نه مجوز فعال‌سازی معامله زنده.&#x20;