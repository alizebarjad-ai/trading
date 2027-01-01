# سند جامع و یکپارچه توسعه سامانه معاملات هوشمند AAT
## نسخه ۱.۲ — آخرین نسخه معتبر و مرجع انحصاری اجرای توسعه

- **شناسه سند:** AAT-GOV-001
- **نسخه:** 1.2
- **وضعیت:** CURRENT / AUTHORITATIVE
- **تاریخ تصویب و انتشار در مخزن:** 2027-01-01
- **مبنای کد هنگام تدوین:** `main` در Commit `8eb217206161f12198bbfe38ff1e3fb35af93e50`
- **سند پیشین:** `GOVERNING_SPECIFICATION_v1.1.md` نسخه 1.1، محفوظ برای تاریخچه
- **مخزن:** `alizebarjad-ai/trading`
- **دامنه:** توسعه، ممیزی، داده، هوش مصنوعی، استراتژی، ریسک، اجرا، تست، تحویل و بهره‌برداری AAT

> **اعلام مرجعیت:** این سند نسخه ۱.۲ و آخرین دستورالعمل معتبر پروژه است. از زمان ادغام آن در `main`، تمام توسعه‌ها، اصلاحات، اولویت‌بندی‌ها و معیارهای پذیرش باید با این سند تطبیق داده شوند. هر بخش متعارض در سند ۱.۰، اسناد اجرایی قدیمی‌تر، گزارش‌های ممیزی قبلی یا دستورهای پراکنده، در محدوده تعارض با این نسخه superseded است. الزامات ایمنی سخت‌گیرانه‌تر و قیود صریح کاربر که با این سند تعارض ندارند همچنان معتبرند. نسخه ۱.۰ حذف یا بازنویسی تاریخی نمی‌شود.

---

# بخش اول — هدف، دامنه و نتیجه مورد انتظار

## ۱. هدف نهایی

هدف، ساخت یک سامانه معاملاتی الگوریتمی و هوشمند، ماژولار، قابل توضیح، قابل ممیزی و قابل توسعه است که با استفاده از داده‌های معتبر بازار، تحلیل تکنیکال و بنیادی، اخبار، شرایط کلان اقتصادی، مشتقات، یادگیری ماشین و مجموعه‌ای از استراتژی‌های مستقل:

1. وضعیت بازار و رژیم آن را تشخیص دهد.
2. فرصت‌های معاملاتی را مستقل از یکدیگر تولید و ارزیابی کند.
3. شواهد متناقض و عدم قطعیت را آشکار کند.
4. خروجی استراتژی‌ها و Agentها را با قواعد قطعی تجمیع کند.
5. هزینه، نقدشوندگی، همبستگی و ریسک پرتفوی را پیش از هر تصمیم لحاظ کند.
6. تصمیم نهایی را فقط از مسیر Risk Kernel مستقل عبور دهد.
7. سفارش، پوزیشن، اجرا، خطا، هزینه و نتیجه را با شناسه و منشأ قابل ردیابی ثبت کند.
8. از نتایج واقعی و شواهد معتبر برای ارزیابی و بهبود نسخه‌های بعدی مدل استفاده کند.
9. تنها پس از عبور از دروازه‌های آماری، عملیاتی و ایمنی به Paper و در نهایت Live برسد.

هدف افزایش تعداد سیگنال، پیچیدگی مدل، تعداد Agent یا تولید خروجی‌های ظاهراً هوشمند نیست. هدف، ساخت مزیت معاملاتی قابل اثبات پس از هزینه‌ها و تحت کنترل ریسک است. هیچ نرخ برد، سود ماهانه یا بازدهی از پیش تضمین نمی‌شود.

## ۲. دامنه بازار و ابزارها

دامنه اصلی نسخه حاضر:

- **Forex:** جفت‌ارزهای منتخب، با Forexer به‌عنوان منبع اصلی مشخصات و داده بروکر برای مسیر اختصاصی آن.
- **Gold:** نماد طلا با هویت مستقل دارایی، قرارداد و هزینه‌های اختصاصی؛ XAUUSD نباید به‌عنوان جفت‌ارز معمولی مدل‌سازی شود.
- **Crypto:** دارایی‌های منتخب مانند BTC و ETH با هویت مستقل Venue و تفکیک Spot و Derivatives؛ Bybit منبع موجود این بخش است.

Yahoo یا هر منبع مرجع دیگر فقط با هویت Venue مستقل نگهداری می‌شود و هرگز بی‌صدا جایگزین Forexer یا Bybit نمی‌شود. داده سهام آمریکا در دامنه اصلی فعلی نیست؛ هر توسعه آن نیازمند تصمیم معماری ثبت‌شده در ADR است و نباید تمرکز فعلی FX، Gold و Crypto را منحرف کند.

## ۳. تعریف «قابلیت اجرا»

در این سند، تکمیل کدنویسی یعنی سامانه بتواند در محیط توسعه، با داده‌های موجود و بدون استخراج داده جدید، چرخه تحلیل تا تولید فرصت، تجمیع سیگنال، تصمیم ریسک، شبیه‌سازی مسیر سفارش و ثبت نتیجه را به‌شکل قابل تکرار اجرا کند.

این تعریف به‌معنی اثبات سودآوری، تأیید استراتژی، مجوز Paper Trading عملیاتی یا اجازه معامله واقعی نیست. اثبات مزیت آماری پس از اتمام توسعه غیر‌بک‌تستی و در فاز اعتبارسنجی جداگانه انجام می‌شود.

---

# بخش دوم — مرجعیت، قواعد تغییر و شیوه کار

## ۴. سلسله‌مراتب اسناد

ترتیب مرجعیت:

1. این سند، نسخه 1.1، آخرین سند جامع حاکم.
2. ADRهای مصوب و جزئیات معماری/قراردادهای فنی، فقط در محدوده‌ای که با این سند تعارض ندارند.
3. اسناد ماژول‌ها و Runbookها، به‌عنوان جزئیات اجرایی.
4. وضعیت واقعی کد، تست‌ها، Migrationها و CI در `main`؛ منبع حقیقت برای تشخیص آنچه واقعاً پیاده‌سازی شده است.
5. گزارش‌های ممیزی و توضیحات قبلی؛ صرفاً سابقه و نه جایگزین کد یا سند جاری.

در تعارض میان سند و کد، هیچ‌کدام نباید بی‌صدا نادیده گرفته شوند: شکاف ثبت، علت تحلیل، سپس کد یا سند با تغییر کنترل‌شده همسو شود. وجود کد به‌تنهایی به‌معنی پذیرش قابلیت نیست.

## ۵. قواعد اجباری توسعه

- پیش از هر فاز، آخرین `main`، Commit، شاخه‌ها، PRها، CI و فایل‌های مرتبط بررسی شوند.
- توسعه روی شاخه موجود و زنجیره‌ای انجام شود؛ شاخه‌های موازی و بی‌ارتباط نسازید.
- پیش از تغییر، وضعیت فایل و وابستگی‌ها بررسی شود؛ حذف، جایگزینی یا بازنویسی بدون دلیل فنی ممنوع است.
- تغییرات باید ریشه‌ای، محدود به مسئله و بدون وصله‌پینه، override یا کد تکراری باشند.
- برای هر تغییر، تست متناسب با ریسک و قرارداد اضافه یا اصلاح شود.
- تست‌ها واقعاً اجرا شوند؛ تست بی‌ربط، تکراری، نمایشی یا صرفاً برای سبز نشان دادن CI ممنوع است.
- تست شکست‌خورده باید با علت ریشه‌ای اصلاح شود؛ حذف تست، کاهش assertion یا mock کردن رفتار مورد آزمون راه‌حل نیست.
- هر فاز باید کد، تست، مستندات و شواهد پذیرش داشته باشد.
- هر فاز در PR مشخص، پس از بررسی Diff، عبور تست‌ها و CI، به `main` ادغام شود. کار با باز ماندن PR یا شاخه ادغام‌نشده تمام‌شده محسوب نمی‌شود.
- پس از ادغام، SHA و CI روی `main` دوباره بررسی شود.
- شاخه قدیمی فقط پس از مقایسه با `main` و اطمینان از نبود کار منحصربه‌فرد کنار گذاشته شود. ادغام کور شاخه‌های عقب‌مانده ممنوع است.
- کارهای عادی توسعه، تست و اصلاح نباید برای تأیید مرحله‌به‌مرحله کاربر متوقف شوند. فقط اقدام‌های صریحاً حساس و غیرقابل برگشت، تغییر سرمایه، دسترسی‌های بیرونی، فعال‌سازی Paper/Live یا ارسال سفارش واقعی نیازمند مجوز جداگانه‌اند.
- هیچ ادعای تکمیل، تست موفق، اتصال منبع یا آمادگی عملیاتی بدون شاهد واقعی مجاز نیست.

## ۶. ممنوعیت‌های سراسری

- استخراج، backfill، export یا دریافت **هرگونه داده جدید بازار** تا پایان کدنویسی تمام فازهای غیر‌بک‌تستی ممنوع است.
- اجرای بک‌تست، Walk-Forward پژوهشی، Optimization، Monte Carlo پژوهشی و تغییر موتور/Batch بک‌تست تا عبور از دروازه پایان توسعه غیر‌بک‌تستی ممنوع است.
- هیچ داده‌ای جعل، تخمین‌زده یا با داده Venue دیگر جایگزین نمی‌شود.
- داده مفقود، هزینه نامعلوم، اسپرد نامعتبر، نقدشوندگی بدون منبع یا خروجی ناقص هرگز به صفر، مقدار پیش‌فرض خوش‌بینانه یا موفقیت تبدیل نمی‌شود.
- Agent، LLM یا Strategy حق ارسال مستقیم سفارش یا تغییر سیاست ریسک را ندارد.
- دور زدن Risk Kernel، Kill Switch، محدودیت‌های پرتفوی، امضای تصمیم یا احراز هویت ممنوع است.
- فعال‌سازی Live، ارسال سفارش واقعی یا تغییر سرمایه به‌صورت خودکار ممنوع است.
- داده خصوصی، اعتبارنامه، کلید API، فایل حساب بروکر و اطلاعات شخصی در Git یا Artifact عمومی ذخیره نمی‌شود.
- انتشار Vercel یا Deploy داشبورد برای تغییرات صرفاً بک‌اند/کتابخانه ممنوع است؛ فقط در صورت نیاز واقعی محصول و پس از اثبات ضرورت.
- مصرف GitHub Actions، ساخت Preview، Neon Branch یا Deployment بی‌دلیل ممنوع است. تست‌ها تا حد امکان در محیط محلی/CI ضروری و هدفمند اجرا شوند.
- تغییرات AAT نباید به پروژه‌های مستقل سایت سازمان، پورتال یا سایر مخازن سرایت کند.

## ۷. تعریف پایان کار

یک فعالیت فقط وقتی بسته است که:

1. کد نهایی در شاخه اصلی ادغام شده باشد.
2. تست‌های مستقیم و مرتبط واقعاً اجرا و موفق شده باشند.
3. CI لازم روی Commit ادغام‌شده موفق باشد.
4. هیچ خطای شناخته‌شده مرتبط، هشدار ایمنی حل‌نشده یا مسیر دورزننده باقی نمانده باشد.
5. مستندات، قراردادها، ADR و ماتریس وضعیت به‌روز باشند.
6. محدودیت‌های باقی‌مانده صریح ثبت شده باشند.

«فایل نوشته شد»، «PR ساخته شد»، «CI یک شاخه سبز شد» یا «کد کامپایل شد» به‌تنهایی تعریف پایان کار نیست.

---

# بخش سوم — سیاست قطعی داده و زیرساخت

## ۸. وضعیت داده‌های موجود و سیاست عدم استخراج

کاربر به حساب بروکر Forexer دسترسی دارد و اطلاعات/داده‌های مرتبط قبلاً روی رایانه محلی ذخیره شده‌اند. بارگذاری کامل داده‌ها در Neon به‌دلیل محدودیت ظرفیت انجام نشده است. این موضوع نباید توسعه کد را متوقف کند.

سیاست جاری:

1. داده‌های موجود روی رایانه و دیتابیس محلی، دارایی موجود پروژه‌اند.
2. تا پایان کدنویسی هیچ داده جدیدی از Forexer، MT5، Bybit، Yahoo، API خبری یا منبع دیگر استخراج نشود.
3. بررسی فایل‌ها، Schema، Inventory و کیفیت داده موجود فقط به‌شکل read-only مجاز است؛ این بررسی نباید به export، backfill، sync یا تغییر داده منجر شود.
4. هیچ داده محلی برای رفع محدودیت ظرفیت به Neon منتقل نشود.
5. معماری باید مستقل از Neon و قابل اجرا با دیتابیس محلی/ذخیره‌ساز موجود باشد.
6. Data Access باید از Interface و Adapter استفاده کند تا منبع محلی، Neon یا ذخیره‌ساز آینده بدون تغییر منطق استراتژی قابل تعویض باشد.
7. در صورت نیاز به ذخیره‌سازی، از همان پایگاه داده و منابع موجود و با ظرفیت‌سنجی read-only استفاده شود؛ مهاجرت یا انتقال حجیم داده در این فاز مجاز نیست.
8. داده موجود هرگز به‌عنوان داده تازه یا پوشش کامل معرفی نشود. تعداد رکورد، بازه زمانی، Venue، تایم‌فریم، زمان ثبت و منشأ فقط پس از بررسی واقعی گزارش شود.
9. پس از تکمیل کدنویسی، یک ممیزی read-only از داده‌های موجود انجام و فهرست شکاف‌ها تهیه شود. تصمیم درباره استخراج باقیمانده از بروکر در آن زمان و در برنامه جداگانه گرفته خواهد شد.

## ۹. معماری داده و قرارداد Point-in-Time

تمام داده‌های مصرف‌شده در تصمیم باید دارای هویت و lineage باشند:

- canonical instrument ID و Venue صریح
- source/provider و نسخه/شناسه observation
- event/market timestamp
- published_at در داده خبری/اقتصادی
- observed_at و received_at
- ingest/run ID و content hash در صورت امکان
- واحد اندازه‌گیری و currency
- effective_from/effective_to برای مشخصات قرارداد و هزینه
- کیفیت، وضعیت تأیید و محدودیت داده

برای تصمیم در زمان (T)، فقط داده‌ای مجاز است که از نظر timestamp رویداد/بازار، زمان انتشار و زمان دریافت تا (T) قابل مشاهده بوده باشد. داده دیررس، اصلاح‌شده یا منتشرشده بعد از (T) نباید به تصمیم تاریخی وارد شود.

هر API که `as_of`، Venue یا instrument identity را حذف کند یا از first-match lookup استفاده کند، باید اصلاح شود. Symbol به‌تنهایی شناسه یکتا نیست.

## ۱۰. Forexer، Bybit و هزینه‌های معامله

### Forexer

- Forexer منبع اصلی broker-specific برای FX و Gold است.
- هویت Forexer از Yahoo جدا باقی می‌ماند.
- حساب بروکر و اطلاعات محلی موجود، منبع شواهد برای مشخصات و هزینه‌ها هستند؛ دسترسی حساب به‌تنهایی اثبات صحت تمام مقادیر تاریخی نیست.
- نمادهای هدف موجود شامل EUR-USD، GBP-USD، USD-JPY و XAU-USD هستند؛ تطبیق دقیق Symbol، Contract و Venue باید از رکورد واقعی استخراج‌شده قبلی انجام شود.
- مشخصات قرارداد، contract size، tick size/value، lot/min/max/step، ارز پایه/مظنه/حساب، margin، swap، commission، spread و session باید جداگانه و effective-dated مدل شوند.
- مقادیر `NULL` یا unverified به صفر تبدیل نمی‌شوند. Unknown Commission به معنی هزینه صفر نیست.
- Snapshot فعلی بروکر به تاریخ گذشته تعمیم داده نمی‌شود.
- Forexer MT5 read-only adapter با order execution adapter اشتباه گرفته نشود. قابلیت ارسال/لغو سفارش فقط در فاز مستقل و با آزمون ایمنی ساخته می‌شود.

### Bybit و Crypto

- Spot و Derivatives هویت جدا دارند.
- Fee tier، funding، spread، slippage، quote currency و تبدیل ارز مستقل ثبت شوند.
- فرض USD/USDT parity فقط در صورت وجود قرارداد و شواهد روشن مجاز است؛ در غیر این صورت عدم قطعیت ثبت شود.
- هیچ داده مشتقه‌ای از OHLCV یا tick volume جعل نشود.

### هزینه و نقدشوندگی

- Spread، Commission، Slippage، Swap/Funding، Market Impact، Conversion و Financing اجزای جدا هستند.
- واحدها و علامت هزینه باید مشخص باشد.
- Order-book liquidity فقط با داده واقعی Order Book/Depth قابل نام‌گذاری به‌عنوان نقدشوندگی است. Tick volume یا bar volume جایگزین آن نیست.
- هزینه ناقص، تصمیم ورود را fail-closed می‌کند؛ اما کنترل هزینه نباید به شکلی طراحی شود که کاهش ریسک، خروج اضطراری یا Flatten را به‌طور ناموجه مسدود کند.

## ۱۱. Neon و ذخیره‌سازی

- Neon تنها گزینه ذخیره‌سازی نیست و ظرفیت آن شرط توسعه نیست.
- منطق کسب‌وکار نباید به فضای ابری خاص وابسته شود.
- استفاده از local PostgreSQL/داده محلی موجود باید با Adapter و قرارداد واحد ممکن باشد.
- انتقال داده، فشرده‌سازی، partitioning، cold storage یا تغییر Provider فقط پس از اندازه‌گیری واقعی و در ADR جداگانه انجام می‌شود.
- هیچ migration روی دیتابیس کاربر بدون بررسی revision، backup معتبر و برنامه rollback اجرا نشود.
- Migration chain باید یکتا، پیوسته و بدون revision رقابتی باشد. Migrationهای 0020 به بعد و head واقعی قبل از هر تغییر مجدداً بررسی شوند.

---

# بخش چهارم — منابع خبری و بنیادی

## ۱۲. سیاست منابع خبری

نسخه قبلی محدودیت هزینه پیشنهادی ۵۰ دلار در ماه داشت. این سقف برای پروژه حاضر دیگر محدودیت معماری نیست و حذف می‌شود. چون مدل برای استفاده شخصی کاربر است، معماری باید قابلیت اتصال به منابع حرفه‌ای و تجاری را داشته باشد؛ با این حال دسترسی، اشتراک، قرارداد، API، مجوز ذخیره و حقوق استفاده هر Provider باید رعایت شود. استفاده شخصی مجوز دور زدن احراز هویت، محدودیت API یا شرایط قرارداد نیست.

### منابع حرفه‌ای مورد هدف

- Bloomberg: سرویس‌های مجاز Bloomberg Terminal / Data License / B-PIPE یا APIهای قراردادی در دسترس حساب.
- Reuters / LSEG: Reuters News و محصولات مجاز LSEG Workspace / Real-Time / Data & Analytics.
- Dow Jones Newswires و Factiva.
- Financial Times و Wall Street Journal، در صورت دسترسی مجاز به Feed/API.
- FactSet و S&P Global، در صورت دسترسی به داده‌های مرتبط.
- منابع رسمی بانک‌های مرکزی و دولت‌ها.
- منابع عمومی مکمل مانند GDELT، RSS رسمی و وب‌سایت ناشران.
- اخبار و افشای رسمی شرکت‌ها/نهادها در صورت ورود دارایی‌های مرتبط به دامنه آینده.

### سیاست پیاده‌سازی Providerها

1. برای هر Provider یک Adapter مستقل با قرارداد مشترک ساخته شود.
2. API/Feed رسمی و مجاز بر Scraping شکننده ترجیح دارد.
3. نام Provider، شناسه خبر، زمان انتشار، زمان دریافت، منطقه زمانی، زبان، نماد/کشور/ارز مرتبط، URL مرجع، نوع محتوا و سطح اعتماد ثبت شود.
4. اگر قرارداد اجازه ذخیره متن کامل خبر را نمی‌دهد، فقط metadata، خلاصه تولیدشده در محدوده مجاز، شناسه و ارجاع ذخیره شود.
5. محتوای خارجی untrusted است؛ Prompt Injection، دستورهای داخل متن خبر، لینک‌ها و پیوست‌ها نباید اختیار ابزار یا سیستم را تغییر دهند.
6. خبر تکراری، Syndication، اصلاحیه و تناقض میان منابع شناسایی شوند.
7. تحلیل احساسات با اهمیت اقتصادی، جهت، شدت، تازگی، اعتبار ناشر و ارتباط دارایی تفکیک شود.
8. خبر منتشرشده پس از تصمیم تاریخی نباید وارد تحلیل آن تصمیم شود.
9. عدم دسترسی به Provider باید با وضعیت degraded و lineage ثبت شود؛ سیستم نباید خبر فرضی بسازد.
10. اتصال عملیاتی Bloomberg/Reuters تنها زمانی «متصل» اعلام می‌شود که Credential واقعی، تست قرارداد/API و دریافت موفق مجاز مشاهده شده باشد. نوشتن Adapter یا وجود نام Provider در تنظیمات به‌معنی اتصال نیست.

## ۱۳. تقویم اقتصادی و تحلیل رویداد

پوشش رویدادها حداقل شامل:

- FOMC، Fed speeches، نرخ بهره و صورت‌جلسات
- CPI، PCE، PPI، NFP، اشتغال و GDP آمریکا
- ECB، BoE، BoJ و بانک‌های مرکزی مرتبط
- CPI، GDP، اشتغال، PMI، Retail Sales و نرخ بهره اروپا/بریتانیا/ژاپن
- رویدادهای خاص ارزها و کشورهای مرتبط با instrument
- رویدادهای مرتبط با طلا: نرخ واقعی، USD، بانک مرکزی، ETF flows و عرضه/تقاضا
- رویدادهای Crypto: سیاست‌گذاری، ETF، جریان صرافی‌ها و داده‌های مشتقات

برای هر رویداد: scheduled_at، actual، consensus، previous، revised_previous، published_at، received_at، source و surprise calculation لازم است. تقویم و اصلاحیه‌ها versioned و Point-in-Time باشند. ریسک خبر باید با زمان رویداد، اهمیت، ارزهای مرتبط، رژیم بازار و وضعیت داده محاسبه شود.

---

# بخش پنجم — معماری تحلیلی، استراتژی و مدل

## ۱۴. تحلیل بازار و Agentها

گراف تحلیل باید خروجی‌های مستقل، نسخه‌دار و قابل ارزیابی از این حوزه‌ها بگیرد:

- Market Data Quality / Freshness
- Technical Analysis
- Price Action
- Session & ADR
- Trend / ADX
- Volatility / GARCH
- Market Regime / HMM
- Directional Models
- Fundamental / Macro
- News / Event Impact
- Derivatives
- Cross-Market / Correlation
- Portfolio / Exposure Context
- Meta-Learner در نقش advisory تا زمان پذیرش

هر پیام Agent باید حداقل status، schema/version، instrument، timeframe، as_of، confidence، horizon، evidence، source references و محدودیت‌ها را داشته باشد. خروجی missing، stale، failed، contradictory یا partial باید صریح باشد. نبود خروجی نباید به رأی خنثی یا رأی موافق تبدیل شود.

LLM فقط تحلیل و پیشنهاد می‌دهد؛ محاسبات مالی، محدودیت ریسک، Gateها و انتقال وضعیت باید قطعی، قابل تست و مستقل از LLM باشند.

## ۱۵. Price Action

قابلیت‌های مورد انتظار:

- Swing High/Low و HH/HL/LH/LL
- BOS، CHoCH و ساختار روند
- Liquidity Sweep، Reclaim، Equal High/Low
- FVG و lifecycle
- Order Block و lifecycle
- Supply/Demand
- Candle Patterns
- Previous Day/Week و Session Levels
- Multi-Timeframe context و confluence

قواعد:
- فقط کندل بسته و تأییدشده.
- swing confirmation با right bars و بدون استفاده از آینده.
- تمام محاسبات با as_of.
- امتیازها evidence score هستند نه احتمال کالیبره‌شده.
- هیچ volume profile یا liquidity proxy ساختگی استفاده نشود.
- پارامترها و واحدها بر حسب نماد/دارایی قابل تنظیم باشند.
- MTF alignment و تضاد تایم‌فریم‌ها باید صریح باشند.

## ۱۶. Session & ADR

- Asia/Tokyo، London، New York و overlapها با IANA timezone و DST.
- Forex trading-day rollover مطابق قرارداد مشخص‌شده، از جمله 17:00 New York در صورت تأیید دامنه بروکر.
- ADR فقط از روزهای تکمیل‌شده و با تعریف دقیق session/day.
- Holiday calendar و روزهای تعطیل/نیمه‌تعطیل.
- Session range، breakout، sweep/reversal، London momentum، New York continuation/reversal.
- تنظیمات و پروفایل اختصاصی هر instrument.
- Session context به‌تنهایی رأی جهت‌دار نیست؛ استراتژی مستقل آن باید جداگانه خروجی استاندارد بسازد.

## ۱۷. استراتژی‌ها

استراتژی‌های پایه و موجود باید حفظ شوند و با نسخه‌های جدید قابل مقایسه باشند:

- Breakout
- Trend Following
- ADX/Trend
- Price Action Structure
- Asia Range / Session Breakout
- London Momentum
- New York Continuation / Reversal
- Mean Reversion در صورت باقی‌ماندن در دامنه معتبر
- سایر خانواده‌های موجود فقط پس از بررسی کد، نه با تکرار نام یا پیاده‌سازی موازی

هر استراتژی مستقل است و باید manifest، version، instrument/timeframe compatibility، parameters، warmup، entry/exit، stop/target، cooldown، max holding، invalidation و evidence را مشخص کند. استراتژی نباید Risk Kernel یا Execution را فراخوانی کند.

## ۱۸. Meta-Learner و یادگیری ماشین

مدل‌های فعلی LightGBM، HMM و سایر مدل‌های موجود حذف یا جایگزین بی‌دلیل نشوند. CatBoost/XGBoost/FinBERT یا مدل‌های عمیق‌تر فقط وقتی اضافه شوند که داده، هدف، هزینه نگهداری و برتری قابل اندازه‌گیری داشته باشند.

چرخه مورد انتظار:

1. Feature contract و نسخه‌بندی.
2. ثبت lineage پیام Agent و Market Context.
3. Snapshot آموزشی immutable و idempotent.
4. Labeling با outcome واقعی و هزینه‌های معتبر.
5. Purged/Embargoed chronological splits.
6. OOF prediction برای Meta-Model.
7. Baseline و Champion comparison.
8. Calibration و confidence quality.
9. Multi-window و regime stability.
10. ثبت Candidate بدون فعال‌سازی خودکار.
11. Drift monitoring و پیشنهاد retraining.
12. Promotion فقط پس از Gate قطعی و شواهد کافی.

هیچ feature مفقود یا cost/liquidity نامعلوم به صفر تبدیل نشود. Meta-Learner تا قبل از پذیرش صرفاً advisory است و حق override کردن Agentها، Risk Kernel یا سیاست ریسک را ندارد.

---

# بخش ششم — سیگنال، فرصت، ریسک و اجرا

## ۱۹. قرارداد مشترک سیگنال و تجمیع

تمام خروجی استراتژی‌ها باید به قرارداد مشترک تبدیل شوند؛ حداقل شامل:

- strategy_id/version و signal_id
- instrument_id و venue
- side، entry intent، invalidation، stop/target
- horizon، expiry، timeframe
- evidence و confidence semantics
- regime compatibility
- expected reward/risk و uncertainty
- cost/liquidity context references
- decision timestamp و source lineage
- idempotency key

Signal Aggregator باید:
- توافق و تعارض استراتژی‌ها را تشخیص دهد.
- همبستگی و duplicate exposure را در نظر بگیرد.
- وزن‌ها را versioned و قابل توضیح نگه دارد.
- وزن را بر اساس performance آینده یا داده ناقص به‌صورت آنلاین تغییر ندهد.
- عدم قطعیت و missing evidence را حفظ کند.
- خروجی را به Opportunity/Portfolio/Risk مسیر دهد، نه مستقیم به Execution.

Signal Pipeline باید واقعاً از Strategy Engineهای موجود تا Coordinator و Risk Kernel قابل ردیابی باشد. تست با FakeCoordinator به‌تنهایی اثبات اتصال عملیاتی نیست.

## ۲۰. Risk Kernel

Risk Kernel مستقل، قطعی و غیرقابل دور زدن است. کنترل‌های ضروری:

- per-trade risk و position sizing
- max open risk و portfolio exposure
- leverage و margin
- daily loss و drawdown
- instrument/family/regime concentration
- correlation و currency exposure
- spread، slippage، volatility و data freshness
- session/news restrictions
- broker volume/contract constraints
- kill switch و connectivity watchdog
- signed, unexpired, idempotent decision
- audit trail و reconciliation

قواعد خروج اضطراری باید بر کنترل‌های ورود اولویت داشته باشند. Spread و کیفیت داده می‌توانند ورود جدید را متوقف کنند، اما نباید بدون سیاست مستقل و روشن، کاهش حجم، خروج یا Flatten را قفل کنند. هر استثنا باید محدود به reduce-only/close-only، ثبت‌شده و تست‌شده باشد.

## ۲۱. Execution و بروکر

- Strategy/Agent هرگز سفارش ارسال نمی‌کند.
- فقط Execution Service با تصمیم امضاشده و معتبر Risk Kernel سفارش را می‌پذیرد.
- State machine سفارش/پوزیشن باید حالات submitted، acknowledged، partial fill، filled، cancel pending، canceled، rejected، unknown و reconciliation را پوشش دهد.
- نتیجه نامعلوم ارسال، قبل از retry باید با Broker reconcile شود.
- Idempotency نباید retry خروج ایمن را برای همیشه مسدود کند.
- Flatten، reduce-only و emergency close مسیرهای اولویت‌دار و آزمون‌شده باشند.
- سفارش، fill، fee، swap/funding، slippage، stop changes و exit reason ثبت شوند.
- MT5 read-only adapter از order-capable adapter جدا بماند.
- Paper و Live credentials، database و execution mode جدا باشند.
- هیچ Live order در تست، توسعه یا Paper ارسال نشود.

---

# بخش هفتم — فازبندی اجرایی و دروازه‌های خروج

ترتیب زیر قطعی است. فازها به‌صورت زنجیره‌ای اجرا می‌شوند؛ فقط کارهای مستقل داخل یک فاز می‌توانند بدون ساخت شاخه‌های موازی و با کنترل وابستگی هم‌زمان بررسی شوند.

## فاز ۰ — تثبیت مرجع و ممیزی کد واقعی

**هدف:** تثبیت وضعیت واقعی main و تطبیق تمام اسناد با کد.

وظایف:
1. ثبت main SHA، branches، PRها، CI و migration head.
2. بررسی کامل معماری، ماژول‌ها، public APIs، contracts و dependencies.
3. تطبیق هر قابلیت سند با فایل، کلاس، تابع و تست واقعی.
4. تفکیک implemented، partial، missing، broken و unverified.
5. شناسایی dead code، duplicate paths، fake tests و مسیرهای bypass.
6. تعیین وضعیت local database فقط read-only؛ بدون migration یا تغییر داده.
7. ساخت ماتریس traceability برای تمام فازها.

تست‌ها:
- import/package tests
- architecture/dependency boundary tests
- migration graph consistency (بدون اعمال migration)
- contract/schema validation
- targeted existing tests

**دروازه خروج G0:**
- main و مبنای کد ثبت شده باشد.
- هیچ PR یا شاخه مرتبط نادیده گرفته نشده باشد.
- فهرست شکاف‌ها به فایل/نماد کد و تست قابل ارجاع باشد.
- هیچ داده‌ای استخراج یا تغییر نکرده باشد.
- برنامه اجرای فازهای بعدی با dependencies قطعی ثبت شده باشد.

## فاز ۱ — یکپارچه‌سازی داده و دسترسی مستقل از Neon

**هدف:** تمام منطق توسعه با داده موجود و ذخیره‌ساز محلی قابل اجرا شود، بدون استخراج یا انتقال داده.

وظایف:
1. DataGateway و Repository interfaces را ممیزی و تثبیت کن.
2. Venue-aware instrument resolution را در تمام مسیرها اجباری کن.
3. Local PostgreSQL/storage adapter را به قرارداد مشترک وصل کن.
4. Neon را optional نگه دار؛ هیچ حجم داده‌ای برای رفع ظرفیت به آن منتقل نشود.
5. Point-in-time read contract را برای bars، spreads، broker specs، macro releases، news و feature observations یکپارچه کن.
6. freshness، coverage، gap، duplicate، outlier و data-quality status را قابل مشاهده کن.
7. schema/migration graph را بدون اجرای migration ممیزی کن؛ اصلاحات schema فقط با migration additive و rollback plan.
8. provider errors و degraded states را استاندارد کن.

تست‌ها:
- Venue ambiguity و wrong-venue rejection
- as_of برای event timestamp و received_at
- late-arriving/corrected data exclusion
- duplicate/idempotency
- stale/missing provider behavior
- local adapter contract tests
- read-only guarantees
- migration graph tests

**دروازه خروج G1:**
- تمام consumerها instrument و venue صریح داشته باشند.
- هیچ read تاریخی داده آینده را برنگرداند.
- مسیر local بدون Neon کار کند.
- داده missing/unknown هرگز به صفر/موفقیت تبدیل نشود.
- هیچ data extraction، bulk upload یا DB migration اجرا نشده باشد.

## فاز ۲ — Market Context، مشخصات Forexer و هزینه

**هدف:** قرارداد واحد و قابل اتکای اطلاعاتی که هر تصمیم معاملاتی نیاز دارد.

وظایف:
1. Broker Instrument Specification Provider با effective windows.
2. Cost Provider برای commission، spread، slippage، swap/funding و conversion.
3. FX conversion point-in-time و account-currency aware.
4. Liquidity Provider فقط با observation واقعی و واحد روشن.
5. Forexer و Bybit و Yahoo را مستقل نگه دار.
6. مقادیر فعلی unverified را حفظ کن و هیچ هزینه نامعلومی را صفر نکن.
7. MarketContext immutable و قابل ارجاع به تمام Strategy/Agentها.
8. تفکیک entry-cost policy از reduce-only/exit policy.
9. مشخص‌کردن confidence/quality و source lineage هر فیلد.

تست‌ها:
- contract size/tick/lot-step/min-max validation
- currency conversion و rounding
- effective-dated spec selection
- spread source/version provenance
- missing commission و swap fail-closed
- stale spread و source mismatch
- reduce-only exit behavior
- no Yahoo-to-Forexer substitution
- liquidity unit/provenance validation

**دروازه خروج G2:**
- تمام MarketContextها source-backed و point-in-time باشند.
- cost unknown صریح و غیرصفر فرضی باقی بماند.
- Forexer، Yahoo و Bybit قابل تفکیک باشند.
- مسیر خروج اضطراری به دلیل فیلتر ورود قفل نشود.
- هیچ داده جدید استخراج یا هزینه بروکر تأییدنشده تلقی نشده باشد.

## فاز ۳ — تکمیل Strategy Engines و اتصال Context

**هدف:** تمام استراتژی‌های موجود و جدید در قرارداد استاندارد قابل فراخوانی باشند.

وظایف:
1. ممیزی و تکمیل Price Action Engine و strategy family مستقل.
2. MTF context، lifecycle نواحی و causal confirmation.
3. تکمیل Session & ADR و اتصال واقعی Session Context به strategy generation.
4. تکمیل London Momentum، Asia Range، New York Continuation/Reversal و Session Reversal.
5. تکمیل ADX/Trend و حفظ Breakout/Trend Following موجود.
6. تعیین instrument/timeframe profiles و parameter schemas.
7. جداسازی context-only agents از directional strategy votes.
8. اتصال استراتژی‌ها به Strategy Registry/Discovery موجود؛ جلوگیری از family duplication.
9. standardize stops، exits، cooldown، expiry و invalidation.
10. هر امتیاز evidence از probability کالیبره‌شده جدا بماند.

تست‌ها:
- causal/closed-bar tests
- right-bar swing confirmation
- MTF as_of and no-lookahead
- DST/session overlap/holiday boundary
- ADR completed-days only
- symbol-specific parameter validation
- stop/target invariants
- family registry/discovery tests
- deterministic replay with fixtures

**دروازه خروج G3:**
- هر family دارای کد واقعی، contract، manifest و tests باشد.
- تمام خروجی‌ها به schema استاندارد StrategySignal تبدیل شوند.
- هیچ strategy به Risk/Execution وابستگی مستقیم نداشته باشد.
- اتصال Session/Price Action به تولید سیگنال واقعی ثابت شود.
- هیچ ادعای سودآوری یا اجرای بک‌تست وجود نداشته باشد.

## فاز ۴ — News، Fundamental و Economic Intelligence

**هدف:** اتصال معماری خبر و اقتصاد به منابع عمومی و حرفه‌ای و ساخت context قابل اتکا.

وظایف:
1. Provider interface و adapters مستقل.
2. Bloomberg و Reuters/LSEG به‌عنوان Providerهای هدف؛ Dow Jones/Factiva، FT، WSJ، FactSet، S&P و منابع مکمل بر اساس دسترسی واقعی.
3. اتصال منابع رسمی بانک مرکزی، BLS، BEA، Eurostat، ONS، BOJ و سایر نهادها.
4. Economic Calendar کامل با actual/consensus/previous/revisions.
5. News deduplication، correction lineage، syndication و contradiction.
6. currency/instrument relevance و event impact.
7. FinBERT یا مدل‌های مناسب چندزبانه، در صورت وجود runtime/model.
8. تحلیل surprise، sentiment، novelty، source credibility و impact horizon.
9. gold-specific macro، ETF flow و supply/demand provider contracts.
10. content security و prompt-injection isolation.
11. retention و storage policy متناسب با قرارداد Provider.

تست‌ها:
- provider adapter contract و authentication failure
- published_at/received_at as_of
- duplicate/correction/contradiction
- calendar revision selection
- actual/consensus surprise calculations
- currency relevance
- prompt-injection isolation
- source outage/degraded mode
- license-aware persistence behavior
- no fabricated provider connection

**دروازه خروج G4:**
- تمام Providerهای configured وضعیت واقعی و قابل مشاهده داشته باشند.
- منابعی که Credential ندارند به‌عنوان planned/unavailable ثبت شوند، نه connected.
- اخبار/رویدادها Point-in-Time و قابل ردیابی باشند.
- خبر خارجی نتواند ابزار یا policy را کنترل کند.
- no new data extraction rule همچنان رعایت شود؛ تست‌ها با fixtures و داده‌های قبلی انجام شوند.

## فاز ۵ — Derivatives و Cross-Market

**هدف:** تکمیل زمینه بازارهای مرتبط و داده مشتقات.

وظایف:
1. Provider contracts برای funding، OI، liquidation، long/short، taker flow و order book.
2. تفکیک Spot/Perpetual/Futures و Venue.
3. Cross-asset correlation و lead-lag با as_of.
4. currency strength و exposure map برای FX.
5. طلا: USD، real yields، central bank، ETF و supply/demand.
6. رژیم contagion و concentration risk.
7. عدم استفاده از proxy بدون label روشن.
8. graceful degradation در نبود Provider.

تست‌ها:
- venue/product identity
- funding timestamp and rate units
- order-book depth units
- correlation window and as_of
- stale/missing data
- no volume-as-liquidity
- cross-market currency mapping
- proxy labeling

**دروازه خروج G5:**
- هر feature منبع، واحد، timestamp و کیفیت داشته باشد.
- هیچ مشتق یا Liquidity ساختگی وجود نداشته باشد.
- Cross-Market context قابل مصرف و traceable باشد.
- منابع غیرقابل دسترس صریحاً unavailable باشند.

## فاز ۶ — ML، Feature Store و Meta-Learner

**هدف:** تکمیل چرخه فنی و ایمن یادگیری، بدون اجرای پژوهش یا بک‌تست در این فاز.

وظایف:
1. Feature registry و schema/version parity.
2. canonical assembler برای AgentMessage و MarketContext.
3. auto-capture snapshot در جریان تحلیل موفق.
4. immutable snapshot و content hash.
5. provenance برای تمام features و costs.
6. outcome label schema و leakage boundary.
7. OOF batch creation و exact model-version linkage.
8. purged/embargo split implementation و unit tests.
9. model training runner و candidate artifact persistence.
10. calibration، baseline/champion evaluation contracts.
11. multi-window acceptance engine.
12. registry promotion lock و candidate/active separation.
13. drift monitoring، data-quality monitoring و retraining proposal.
14. Meta-Learner inference adapter در حالت advisory.
15. inference logging و feature parity checks.

محدودیت: در این فاز می‌توان الگوریتم‌ها، runnerها، split planners و تست‌های مصنوعی را نوشت و تست کرد؛ اما هیچ research batch، walk-forward روی داده بازار، backtest، optimization یا training job پژوهشی اجرا نشود. اجرای این موارد تا فاز اعتبارسنجی deferred است.

تست‌ها:
- feature parity
- snapshot idempotency/conflict
- source provenance and timestamps
- label boundary/leakage
- OOF exact model lineage
- purged/embargo split properties
- candidate registry isolation
- no automatic promotion
- drift insufficient-data behavior
- inference missing-feature fail-closed
- deterministic synthetic fixtures

**دروازه خروج G6:**
- چرخه snapshot تا candidate از نظر کد کامل و قابل تست باشد.
- هیچ candidate به‌صورت خودکار active نشود.
- training/inference feature contract یکسان باشد.
- تمام مراحل به source lineage متصل باشند.
- هیچ پژوهش/backtest/market-data extraction اجرا نشده باشد.

## فاز ۷ — Signal Aggregator و Opportunity Orchestration

**هدف:** اتصال واقعی تمام Strategyها و Agentهای مورد نیاز به یک مسیر تصمیم واحد.

وظایف:
1. Strategy discovery و registry واقعی.
2. Engine invocation با dependency-aware scheduling.
3. تبدیل تمام Strategy outputs به common contract.
4. Aggregator با conflict/consensus/regime/exposure semantics.
5. Opportunity identity پایدار و idempotent.
6. Coordinator با expiry، deduplication، stale rejection و audit.
7. اتصال MarketContext، News Risk، Derivatives و Meta advisory.
8. Portfolio opportunity ranking با economics واقعی و uncertainty.
9. ثبت تصمیم و علت رد/قبول.
10. تضمین نبود مسیر bypass به Risk Kernel.

تست‌ها:
- end-to-end با واقعی‌ترین اجزای داخلی و fixture providerها
- strategy discovery completeness
- duplicate/conflicting signal
- stale/expired signal
- missing critical agent
- partial/degraded graph
- deterministic aggregation
- opportunity identity/idempotency
- no direct execution
- no bypass path

**دروازه خروج G7:**
- یک مسیر واقعی از Strategy Engineها تا Opportunity و SignalCoordinator وجود داشته باشد.
- Fake-only tests کافی نیستند؛ integration tests باید اجزای واقعی را به هم وصل کنند.
- تمام تصمیم‌ها lineage و rejection reason داشته باشند.
- خروجی فقط به Risk Gateway برود، نه Execution مستقیم.

## فاز ۸ — Risk Kernel و Execution Safety

**هدف:** تکمیل اجرای کنترل‌شده، بازیابی، خروج اضطراری و Paper adapter.

وظایف:
1. ممیزی تمام risk rules و پوشش تست.
2. اصلاح H1: retry/reconciliation در Flatten و idempotency.
3. اصلاح H5/R018: جداسازی ورود از reduce-only/exit.
4. تضمین signed/unexpired decision و exact portfolio/account binding.
5. atomic reservation و concurrent order safety.
6. broker adapter contracts برای Forexer و Bybit.
7. تفکیک MT5 read-only adapter از trading adapter.
8. execution state machine و unknown outcome recovery.
9. partial fill، cancel/replace و reconciliation.
10. kill switch، watchdog، heartbeat و emergency close.
11. audit کامل order/fill/fee/swap/slippage.
12. Paper execution adapter با credentials مستقل و عدم دسترسی به live credentials.
13. test harness برای شبیه‌سازی broker failures و network interruptions.

تست‌ها:
- R001..R0xx policy matrix
- concurrent reservation
- signed decision expiry/replay
- duplicate submission
- unknown submit reconciliation
- rejected/partial/filled/canceled transitions
- flatten retry after failed/rejected attempt
- reduce-only when spread missing/wide
- kill switch and connectivity loss
- broker spec/volume constraints
- Paper/live credential isolation
- audit completeness
- no real order in test

**دروازه خروج G8:**
- هیچ مسیر سفارش بدون Risk Kernel وجود نداشته باشد.
- retry و خروج اضطراری امن و idempotent باشند.
- Paper adapter در محیط جدا و با تست شکست کار کند.
- MT5 read-only به‌اشتباه order-capable معرفی نشود.
- هیچ سفارش واقعی ارسال نشده باشد.

## فاز ۹ — یکپارچه‌سازی و اجرای توسعه‌ای End-to-End

**هدف:** اجرای کامل کد در dev با داده‌های موجود و fixtures، بدون research/backtest و بدون استخراج داده جدید.

وظایف:
1. یکپارچه‌سازی graph، agents، strategies، market context، aggregator، risk و simulated execution.
2. ساخت یک command/API قابل تکرار برای اجرای تحلیل.
3. ثبت run ID، trace، input versions، source refs و output.
4. ساخت گزارش قابل توضیح از فرصت‌ها، ردها و وضعیت ریسک.
5. تست startup/shutdown، retries، provider outages و database reconnect.
6. تست resource bounds، latency و failure isolation.
7. تکمیل dashboard/API فقط در صورت نیاز واقعی؛ بدون deployment غیرضروری.
8. به‌روزرسانی docs/STATUS و implementation matrix با شواهد.

تست‌ها:
- end-to-end dev run با fixtures و داده‌های موجود مجاز
- integration واقعی local storage در حالت read-only
- no-new-ingestion assertion
- service restart/recovery
- provider outage
- execution simulation
- audit lineage
- deterministic repeatability
- API contract
- security/secret scan

**دروازه خروج G9:**
- چرخه تحلیل تا simulated execution در dev قابل اجرا و قابل تکرار باشد.
- هیچ مرحله critical به Fake-only dependency متکی نباشد.
- تمام خطاها، داده ناقص و رد ریسک قابل مشاهده باشند.
- داده جدید استخراج نشده باشد.
- هیچ backtest/research job اجرا نشده باشد.
- تمام کد و تست‌ها در main و CI موفق باشند.

## فاز ۱۰ — ممیزی read-only داده‌های موجود و تصمیم استخراج

**هدف:** پس از تکمیل کدنویسی، مشخص شود داده‌های ذخیره‌شده فعلی برای اعتبارسنجی کافی هستند یا چه کمبودهایی دارند.

وظایف:
1. بررسی read-only فایل‌ها و دیتابیس محلی.
2. inventory نماد، Venue، timeframe، counts، first/last timestamp.
3. duplicates، gaps، malformed OHLC، timezone، receipt time و stale data.
4. بررسی تطابق Forexer contract specs با شواهد محلی.
5. تفکیک spread observations تاریخی از snapshotهای جاری.
6. تعیین پوشش Commission، Swap، Slippage و Liquidity.
7. تهیه gap report دقیق برای Forexer، Bybit و سایر منابع.
8. پیشنهاد برنامه extraction فقط برای شکاف‌های ضروری؛ بدون اجرای extraction در همین فاز.

تست‌ها:
- read-only verification
- source/venue separation
- schema/lineage checks
- OHLC invariants
- duplicate/gap classification
- cost completeness
- no-write/no-extraction assertion

**دروازه خروج G10:**
- گزارش inventory و gap با شواهد محلی تولید شده باشد.
- هیچ داده‌ای تغییر یا استخراج نشده باشد.
- نیازهای واقعی extraction به‌صورت فهرست محدود و قابل تصمیم‌گیری ثبت شده باشد.
- پس از این Gate، توسعه کدنویسی غیر‌بک‌تستی باید تکمیل شده باشد.

## فاز ۱۱ — بک‌تست و اعتبارسنجی پژوهشی (فعلاً متوقف)

**وضعیت:** DEFERRED BY USER — تا تکمیل فازهای غیر‌بک‌تستی اجرا نشود.

شروع این فاز فقط بعد از G10 و یادآوری به کاربر انجام می‌شود. این یادآوری به‌معنی نیاز به تأیید برای هر اصلاح کد عادی نیست؛ اما تصمیم استخراج داده باقیمانده از Forexer و شروع پژوهش باید بر اساس gap report و برنامه جداگانه باشد.

پس از مجاز شدن:
1. اصلاح موتور بک‌تست فقط بر اساس ایرادهای واقعی و با تست رگرسیون.
2. بررسی LEAN parity و event-driven execution.
3. اعمال Forexer-specific contract/cost/FX context.
4. بازبینی هزینه‌ها و عدم فرض commission صفر.
5. اجرای baseline و سپس strategy families.
6. purged/embargoed walk-forward.
7. untouched OOS.
8. stress، sensitivity، Monte Carlo و regime cohorts.
9. G1–G12 و مقایسه baseline/champion.
10. ثبت کامل artifactها و گزارش‌ها.

تست‌ها و Gateها:
- no lookahead
- realistic transaction costs
- venue correctness
- contract/PnL correctness
- point-in-time FX conversion
- walk-forward purge/embargo
- multiple testing control
- OOS untouched
- calibration and stability
- positive after-cost evidence
- drawdown and risk limits

**دروازه خروج G11:** هیچ استراتژی صرفاً با یک معیار یا یک بازه پذیرفته نشود. تمام G1–G12 باید شواهد مستقل داشته باشند. شکست هر Gate یعنی عدم پذیرش؛ نه کاهش آستانه برای سبز کردن نتیجه.

## فاز ۱۲ — Paper Trading

Paper فقط پس از تکمیل G11، پذیرش استراتژی و آماده بودن تمام اجزای عملیاتی شروع می‌شود.

وظایف:
- حساب/DB/credential مستقل Paper.
- اتصال broker adapter مجاز.
- کنترل heartbeat و kill switch.
- اجرای سفارش، fill، هزینه و reconciliation.
- ثبت تفاوت اجرای Paper با فرض‌های پژوهشی.
- پایش drift، data freshness، cost deviation و risk.
- حداقل دوره/تعداد معامله مطابق سیاست موجود Strategy Lab؛ حداقل ۳۰ روز یا ۱۰۰ معامله در صورت اعمال معیار فعلی، با ارزیابی انحراف عملکرد.
- توقف خودکار در نقض محدودیت‌های ریسک.

**دروازه خروج G12:**
- دوره Paper کامل و بدون خطای ایمنی بحرانی.
- شواهد کافی از اجرای سفارش و هزینه واقعی Paper.
- انحراف متریک‌ها در محدوده سیاست.
- تأیید Risk و عملیات.
- هیچ انتقال خودکار به Live.

## فاز ۱۳ — Live Readiness و فعال‌سازی واقعی

Live خارج از چرخه توسعه خودکار است و نیازمند مجوز انسانی صریح و تأییدهای لازم مطابق سیاست امنیتی/حقوقی است.

الزامات:
- jurisdiction/account eligibility
- broker instrument/cost verification
- capital and risk limits
- signed decision pipeline
- kill switch tested
- recovery/reconciliation tested
- independent second approval/four-eyes در موارد مقرر
- staged allocation و limits
- monitoring/alerting/on-call
- audit and rollback
- explicit human approval

**دروازه خروج G13:** فقط پس از تکمیل همه موارد و تأیید صریح انسانی. هیچ CI، بک‌تست یا Paper موفقی به‌تنهایی مجوز Live نیست.

---

# بخش هشتم — استاندارد تست، CI و کیفیت

## ۲۲. هرم تست

1. Unit: محاسبات قطعی، تبدیل واحد، state transitions و قواعد.
2. Contract: schema و interface میان packageها و Providerها.
3. Property: invariants، chronological splits، idempotency و rounding.
4. Integration: اجزای واقعی با DB/test doubles کنترل‌شده.
5. End-to-End: مسیر واقعی در dev/Paper، فقط در فاز مجاز.
6. Security: secrets، prompt injection، authz، execution boundaries.
7. Operational: restart، outage، retries، reconciliation و kill switch.
8. Performance: latency، memory، throughput و resource bounds.

## ۲۳. قواعد اجرای تست

- تست‌های مستقیم و وابستگی‌های مرتبط اجرا شوند؛ نه کل تست‌های نامرتبط صرفاً برای نمایش.
- اگر تست به dependency نصب‌نشده نیاز دارد، محیط صحیح workspace/package فراهم شود؛ آن را به‌عنوان pass گزارش نکن.
- integration tests با PostgreSQL test DB مجزا و migration graph مشخص اجرا شوند.
- هیچ تستی نباید به حساب واقعی سفارش ارسال کند.
- تست‌های broker/provider به‌صورت پیش‌فرض mock/fixture و بدون استخراج داده جدید باشند.
- هر خطای flaky یا skip باید علت و اثرش ثبت شود.
- Coverage عددی جایگزین کیفیت تست نیست.
- CI موفق باید روی Commit نهایی main بررسی شود، نه صرفاً branch قبل از ادغام.
- در صورت کمبود quota، تست محلی هدفمند اولویت دارد؛ workflow بی‌دلیل اجرا یا تکرار نشود.

## ۲۴. معیار کیفیت کد

- type hints و schemaهای دقیق
- lint/format و type checking
- dependency direction و import boundaries
- no circular dependency
- no hidden global state
- deterministic calculations where applicable
- timezone-aware timestamps
- Decimal یا دقت عددی مناسب برای پول/قرارداد
- structured logging و trace IDs
- safe secret management
- no broad exception swallowing
- no silent fallback
- documentation follows code, not the reverse

---

# بخش نهم — مدل عملیاتی، امنیت و انتشار

## ۲۵. محیط‌ها

- `dev`: توسعه و integration؛ بدون اعتبارنامه Live.
- `paper`: حساب و credential مستقل؛ سفارش فقط شبیه‌سازی/حساب آزمایشی.
- `live`: مجزا، قفل‌شده و نیازمند مجوز صریح.

یک متغیر محیطی به‌تنهایی نباید بتواند محیط را به Live تبدیل کند. Kill Switch، Legal Activation، role separation و Risk Kernel checks لازم‌اند.

## ۲۶. Secrets و داده خصوصی

- API keys و broker credentials فقط در secret store/environment امن.
- هیچ credential در Git، logs، screenshots یا artifacts.
- Provider secrets و broker credentials حداقل دسترسی لازم داشته باشند.
- داده حساب بروکر و اطلاعات شخصی در مخزن عمومی یا test fixtures واقعی قرار نگیرد.
- logها باید اطلاعات حساس را redact کنند.

## ۲۷. کنترل سخت‌گیرانه انتشار و سهمیه Vercel

- AAT یک پروژه مستقل است و Vercel نباید به‌عنوان مقصد پیش‌فرض انتشار همه اجزای مخزن تلقی شود.
- تا وقتی توسعه داشبورد صراحتاً در جریان نیست، هیچ Deployment جدیدی برای داشبورد یا تغییرات غیرمرتبط ساخته یا منتشر نشود.
- تغییرات کتابخانه‌ها، سرویس‌های داخلی، API، Worker، لایه داده، migration، تست‌ها، مستندات و کدهای زیرساختی به‌تنهایی مجوز Deployment نیستند.
- ساخت Preview، Deployment آزمایشی، تکراری یا صرفاً برای بررسی Build ممنوع است؛ تست باید در محیط محلی یا CI هدفمند انجام شود.
- پیش از هر Deployment باید ضرورت محصولی/عملیاتی آن و وابستگی واقعی تغییر به سرویس مستقرشده اثبات شود. اگر تست محلی/CI کفایت می‌کند، Deployment انجام نشود.
- در وضعیت فعلی که کار داشبورد متوقف است، هیچ Deployment Vercel مجاز نیست؛ حتی اگر تغییرات main آماده انتشار باشند.
- هر Deployment مجاز باید محدود به پروژه و مسیر تحت تأثیر باشد و پیش از اجرا، هزینه سهمیه، هدف، دامنه تغییر و امکان rollback مشخص شود.
- Neon capacity نباید باعث توقف کدنویسی شود یا با انتقال اجباری داده حل شود.
- هر تغییر زیرساختی باید هزینه، ضرورت، rollback و اثر روی پروژه را مستند کند.

---

# بخش دهم — اسناد، وضعیت و گزارش پیشرفت

## ۲۸. اسناد لازم

- این سند: مرجع جامع توسعه.
- `GOVERNING_SPECIFICATION.md`: اشاره‌گر به آخرین نسخه و حفظ سابقه نسخه ۱.۰.
- `docs/README.md`: نقشه اسناد و لینک نسخه جاری.
- `docs/STATUS.md`: وضعیت واقعی کد، آخرین main SHA و Gateها.
- `docs/architecture/implementation-matrix.md`: هر الزام در برابر فایل/کد/تست/شاهد.
- `docs/architecture/current-state-audit.md`: ممیزی مبتنی بر کد و تاریخ.
- ADRها: تصمیم‌های معماری باز یا تغییرات دارای trade-off.
- Runbookها: عملیات محلی، دیتابیس، بروکر، Provider و بازیابی.

## ۲۹. قالب گزارش هر فاز

هر گزارش باید دقیقاً این موارد را داشته باشد:

1. فاز و Gate مربوط.
2. Commit مبنا و Commit نهایی.
3. فایل‌ها/ماژول‌های تغییرکرده.
4. رفتار قبلی و اصلاح ریشه‌ای.
5. تست‌های واقعاً اجراشده و نتیجه.
6. CI و وضعیت main.
7. PR و Merge SHA.
8. محدودیت‌ها و موارد unverified.
9. تغییر اسناد.
10. کار بعدی با وابستگی و معیار خروج.

گزارش کلی بدون ارجاع به کد، تست و Commit برای اعلام پیشرفت کافی نیست.

## ۳۰. به‌روزرسانی پیوسته اسناد

بعد از هر فاز:
- implementation matrix به‌روز شود.
- STATUS فقط واقعیت فعلی را گزارش کند.
- current-state audit تاریخ و SHA جدید بگیرد.
- ADR در صورت تغییر تصمیم ایجاد/به‌روز شود.
- وضعیت تست و Gate به‌صورت دقیق ثبت شود.
- هیچ سند قدیمی بدون اعلام مرجعیت باقی نماند.

---

# بخش یازدهم — وضعیت مبنا و کارهای باز در زمان انتشار نسخه ۱.۱

## ۳۱. مبنای کد

این سند بر مبنای `main` در Commit `4306ba51b3f896554bc014b3e8989848622852c9` تنظیم شده است. این SHA فقط مبنای تدوین است و در شروع هر فاز باید آخرین main مجدداً بررسی شود.

موارد پیاده‌سازی‌شده یا دارای زیرساخت مهم در مبنای فوق:
- DataGateway و قراردادهای Point-in-Time برای بخش‌هایی از داده.
- Forexer instrument/cost schema و MT5 read-only tooling.
- Bybit Spot data foundations.
- Price Action Engine و family مستقل.
- Session & ADR Engine و familyهای مستقل در حال تکمیل.
- News/Macro و Event Risk foundation.
- Meta-training snapshots، message envelopes، OOF، labels و walk-forward infrastructure.
- Signal Aggregator و Signal Pipeline foundations.
- Risk Kernel، Portfolio و Execution state machine.
- Drift detection primitives.

وجود این زیرساخت‌ها به‌معنی تکمیل Gateهای مربوط نیست.

## ۳۲. شکاف‌های شناخته‌شده که باید در فاز مناسب بازبینی و بسته شوند

- Local data/storage adapter مستقل از Neon و بررسی read-only داده‌های ذخیره‌شده.
- Market Context کامل با spread/cost/liquidity provenance.
- Commission و swap/financing واقعی Forexer هنوز verified تلقی نشوند.
- اتصال واقعی session/price-action و تمام strategy families به pipeline.
- News provider adapters و منابع حرفه‌ای Bloomberg/Reuters/LSEG و مجوزهای دسترسی.
- Economic calendar و actual/revision coverage.
- Derivatives و Cross-Market completeness.
- Meta-Learner automatic snapshot lifecycle و inference integration.
- Signal Pipeline end-to-end واقعی، نه صرفاً fake coordinator.
- H1: Flatten retry/reconciliation و idempotency.
- H5/R018: تفکیک کنترل ورود از reduce-only/exit.
- Execution adapter capability و جداسازی MT5 read-only از order-capable.
- Paper isolation و recovery.
- migration graph و local DB revision؛ بدون اعمال migration در ممیزی.
- همگام‌سازی STATUS، implementation matrix و current-state audit.

این فهرست شروع ممیزی است، نه جایگزین ممیزی فاز صفر. هر مورد باید با کد فعلی دوباره تأیید شود.

## ۳۳. ترتیب اجرای قطعی

`G0 → G1 → G2 → G3 → G4 → G5 → G6 → G7 → G8 → G9 → G10 → G11 → G12 → G13`

هیچ فاز به‌دلیل وجود یک فایل، کلاس یا تست سطحی skip نمی‌شود. فاز بعدی فقط پس از Gate قبلی آغاز می‌شود. وابستگی‌ها و شکاف‌های جدید در ماتریس ثبت می‌شوند، اما ترتیب ایمنی و توقف بک‌تست قابل دور زدن نیست.

---

# بخش دوازدهم — تصمیم‌های نهایی و غیرقابل تفسیر

1. نسخه ۱.۱ آخرین سند حاکم توسعه است و نسخه ۱.۰ صرفاً آرشیو تاریخی می‌ماند.
2. کدنویسی تمام فازهای غیر‌بک‌تستی باید پیوسته و بدون توقف برای تأییدهای عادی پیش برود.
3. هیچ داده جدیدی تا پایان کدنویسی استخراج نمی‌شود.
4. داده‌های موجود محلی استفاده می‌شوند؛ Neon شرط توسعه و مخزن اجباری داده نیست.
5. محدودیت هزینه ۵۰ دلار در ماه نسخه ۱.۰ حذف شده است؛ منابع حرفه‌ای Bloomberg، Reuters/LSEG و سایر منابع معتبر در طراحی قرار می‌گیرند، مشروط به دسترسی و مجوز واقعی.
6. دسترسی شخصی به منابع به معنی مجوز نقض شرایط Provider یا بازنشر محتوای دارای محدودیت نیست.
7. بک‌تست و پژوهش تا پایان فازهای غیر‌بک‌تستی متوقف می‌مانند. پس از G10، کاربر برای بازگشت به این مرحله یادآوری می‌شود.
8. Paper فقط پس از اعتبارسنجی و Gateهای لازم مجاز است.
9. Live هرگز خودکار فعال نمی‌شود و تأیید صریح انسانی لازم دارد.
10. انتشار Vercel فقط برای تغییر واقعی و ضروری داشبورد/سرویس مستقرشده مجاز است؛ تا وقتی توسعه داشبورد فعال نیست، هیچ Deployment یا Preview ساخته نمی‌شود. سهمیه Vercel باید حفظ شود. Neon Branch و انتقال حجیم داده نیز بی‌دلیل ممنوع است.
11. پایان هر فاز فقط با کد ادغام‌شده در main، تست واقعی، CI موفق و اسناد به‌روز پذیرفته می‌شود.
12. پیشرفت با کد و شواهد سنجیده می‌شود، نه با تعداد گزارش‌ها، Commitها یا خطوط مستندات.

**هدف نهایی:** ساخت یک سامانه AAT یکپارچه و قابل اجرا با داده موجود، تصمیم‌گیری قابل توضیح، کنترل ریسک مستقل، مسیر Paper قابل اتکا و امکان توسعه مدل بر مبنای شواهد واقعی؛ بدون جعل داده، دور زدن ریسک، اتلاف منابع یا ادعای زودهنگام سودآوری.


---

# الحاقیه نسخه ۱.۲ — دستورات اجرایی تکمیلی و اولویت‌های قطعی

**تاریخ اجرا:** 2027-01-01  
**وضعیت:** CURRENT / AUTHORITATIVE  
**قاعده تعارض:** این الحاقیه در موارد زیر، جزئیات اجرایی نسخه ۱.۱ را تکمیل و هر دستور قدیمی‌تر یا گزارش ناسازگار را supersede می‌کند. سایر بخش‌های نسخه ۱.۱ بدون تغییر معتبر می‌مانند.

## ۱. محدودیت قطعی استخراج داده

1. تا زمان تکمیل تمام فازهای کدنویسی غیرمرتبط با بک‌تست، هیچ داده جدیدی از Forexer/MT5، Bybit، Bloomberg، Reuters/LSEG یا منبع دیگری استخراج، همگام‌سازی یا بارگذاری نشود.
2. در این بازه فقط کد، قراردادها، migrationها، تست‌های واحد/یکپارچه با داده ساختگی و مستندات توسعه داده شوند. جست‌وجوی مستندات فنی API برای طراحی کد، استخراج داده بازار محسوب نمی‌شود.
3. داده‌های موجود روی رایانه کاربر منبع فعلی توسعه‌اند. نبود داده در Neon به معنی نبود داده محلی نیست و توسعه نباید به ایجاد پروژه Neon جدید یا بارگذاری فوری داده وابسته شود.
4. دسترسی کاربر به حساب بروکر Forexer و وجود داده ذخیره‌شده روی سیستم محلی، به‌عنوان واقعیت عملیاتی پروژه در نظر گرفته شود؛ با این حال، اتصال زنده ترمینال یا صحت فایل‌های محلی فقط زمانی تأییدشده محسوب می‌شود که پس از پایان کدنویسی بررسی فنی شود.
5. پس از تکمیل فازهای کدنویسی، برنامه استخراج داده باقیمانده از Forexer و منابع مشتقات جداگانه تدوین شود. تا آن زمان هیچ استخراجی آغاز نشود.
6. هیچ migration یا اسکریپت توسعه نباید به‌صورت خودکار روی دیتابیس محلی کاربر یا Neon اجرا شود. migrationها در CI و دیتابیس تست ایزوله اعتبارسنجی شوند؛ اعمال روی محیط کاربر نیازمند مرحله عملیاتی جداگانه و پشتیبان‌گیری است.

## ۲. منابع خبری حرفه‌ای

1. Bloomberg، Reuters/LSEG و سایر منابع حرفه‌ای در دامنه سیستم قرار دارند و نباید صرفاً به‌دلیل تجاری یا حرفه‌ای بودن منبع حذف شوند.
2. برای Reuters از LSEG Data Library رسمی و maintained استفاده شود؛ Eikon Data API قدیمی مبنای توسعه جدید نباشد.
3. برای Bloomberg از BLPAPI SDK و قرارداد اتصال متناسب با محصول/مجوز واقعی حساب استفاده شود. نام service، request type، فیلدها یا schema نباید حدس زده شود؛ request builder و response parser باید بر اساس مستندات همان entitlement پیکربندی شوند.
4. استفاده شخصی از مدل، مانع طراحی و اتصال منابع حرفه‌ای نیست؛ با این حال، حقوق دسترسی، مجوز پردازش، نگهداری متن، caching و استفاده از محتوای کامل هر منبع تابع قرارداد واقعی حساب است و فرض «استفاده شخصی یعنی مجوز نامحدود» مجاز نیست.
5. هر رکورد خبر باید تا حد امکان دارای provider/source، provider_item_id، provider_version، source_url یا URI، published_at، received_at، زبان، نوع محتوا، trust score و metadata قابل ممیزی باشد.
6. پاسخ خام منابع دارای مجوز، به‌صورت پیش‌فرض در raw_payloads ذخیره نشود. ذخیره متن کامل خبر فقط با مجوز و retention مجاز صریح پیکربندی شود. حالت پیش‌فرض headline/metadata است.
7. شناسه و نسخه خبر باید برای deduplication، تشخیص اصلاحیه و حفظ lineage استفاده شوند. نسخه جدید خبر، نسخه قبلی را supersede کند؛ Agentها، Event Impact و هر مصرف‌کننده تصمیم‌ساز فقط نسخه فعال را بخوانند، در حالی که تاریخچه برای ممیزی حفظ شود.
8. منابع تکراری باید در provider observations حفظ شوند؛ انتخاب منبع canonical بر اساس trust score و سیاست کیفیت انجام شود، نه ترتیب تصادفی ingestion.
9. providerها به‌صورت پیش‌فرض غیرفعال باشند. فعال‌سازی فقط با تنظیمات صریح محلی، credentials خارج از Git و query/RIC تأییدشده انجام شود. تست CI هرگز به سرویس زنده یا حساب کاربر متصل نشود.
10. مستندات عملیاتی providerها در `docs/09-licensed-news-providers.md` نگهداری و با این سند هماهنگ شوند.

## ۳. کنترل سخت‌گیرانه Vercel و انتشار

1. تا زمانی که توسعه داشبورد صراحتاً در جریان نیست، هیچ deployment در Vercel ایجاد نشود.
2. تغییرات backend، API، کتابخانه‌ها، عامل‌ها، داده، migration، تست، مستندات، مدل‌ها یا سرویس‌های داخلی به‌تنهایی مجوز deployment نیستند.
3. deployment آزمایشی، preview، تکراری، صرفاً برای بررسی یا برای مشاهده وضعیت build ممنوع است. از سهمیه و منابع Vercel محافظت شود.
4. تنها زمانی deployment مجاز است که تغییر واقعی در رابط داشبورد انجام شده و انتشار همان تغییر برای تحویل قابلیت ضروری باشد.
5. CI، lint، type check و تست‌ها باید در GitHub Actions/محیط تست انجام شوند، نه با deployment در Vercel.
6. وضعیت deployment باید پیش از هر اقدام احتمالی بررسی شود تا deployment ناخواسته یا تداخل پروژه‌ها رخ ندهد.

## ۴. استاندارد احتمال، اطمینان و رأی Chief

1. خروجی Technical، Market Regime، Session، Price Action، News یا هر heuristic دیگر به‌خودی‌خود احتمال آماری نیست.
2. فقط خروجی Direction Model دارای model provenance و کالیبراسیون معتبر مجاز است احتمال‌های عددی جهت‌دار تولید کند.
3. اگر Direction Model غایب، degraded، فاقد model_ref یا دارای خروجی نامعتبر باشد، Chief باید abstain کند: `direction=null` و وضعیت DEGRADED؛ هیچ lookup ثابت یا ترکیب heuristic نباید احتمال مصنوعی بسازد.
4. probability confidence و decision/context confidence دو مفهوم جدا هستند. خبر متناقض یا ریسک زمینه‌ای می‌تواند decision confidence را کاهش دهد، اما نباید احتمال کالیبره‌شده مدل را بازنویسی کند.
5. هر Candidate فاقد شواهد کامل و معتبر هزینه، stop/target، احتمال کالیبره‌شده و ارزش موردانتظار، صرفاً کاندیدای تحلیلی و غیرقابل‌معامله است. عدد ساختگی یا پیش‌فرض مثبت برای عبور از دروازه‌ها ممنوع است.
6. نبود داده، مدل یا منبع باید با وضعیت صریح unavailable/insufficient/degraded نمایش داده شود؛ هرگز به‌عنوان تأیید مثبت یا «بدون ریسک» تفسیر نشود.

## ۵. قلمرو دارایی و بروکر

1. دامنه فعلی اجرای استراتژی شامل فارکس، طلا و کریپتو است. منطق تقویم و Session مخصوص فارکس نباید به بازار ۲۴/۷ کریپتو تحمیل شود.
2. Forexer/MT5 حساب و داده موجود کاربر را در بر می‌گیرد؛ adapter فعلی read-only تا زمانی است که مسیر سفارش مستقل، ایمن، تست‌شده و قابل ممیزی تکمیل شود.
3. هیچ سفارش واقعی، تغییر پوزیشن یا عملیات مالی در حساب بروکر بدون مجوز صریح و جداگانه کاربر اجرا نشود.
4. هیچ هزینه، spread، commission، swap، liquidity یا contract specification نامعلوم با مقدار فرضی جایگزین نشود.

## ۶. ترتیب اجرای کار پس از این الحاقیه

ترتیب زیر الزام‌آور است و هر فاز باید با کد، تست و دروازه خروج بسته شود:

1. **یکپارچگی داده و provenance:** provider IDs/versions، زمان‌های published/received، correction lineage، فیلتر Point-in-Time، کیفیت و هزینه‌ها.
2. **خبر و هوش بنیادی حرفه‌ای:** تکمیل LSEG/Reuters و Bloomberg adapters، منابع رسمی بانک‌های مرکزی و داده‌های اقتصادی، calendar actual/forecast/revision/surprise و تحلیل اثر خبر.
3. **مشتقات و ساختار بازار:** تکمیل قراردادهای OI، funding، liquidations، order-book depth/imbalance و taker flow برای venueهای مجاز؛ فعلاً فقط کدنویسی و fixture.
4. **استراتژی و runtime غیر‌بک‌تستی:** Registry و compatibility، اجرای آنلاین/تحلیلی خانواده‌های فارکس، طلا و کریپتو، تولید candidate با شواهد و abstention.
5. **خط لوله تصمیم و ریسک:** اتصال واقعی Strategy Runtime به Signal Pipeline، provenance دقیق ابزار/Venue، کنترل هزینه و نقدشوندگی، idempotency، جلوگیری از block شدن خروج ایمن و کنترل سفارش.
6. **MetaLearner و مدل‌های فعال:** ثبت خودکار نمونه‌های واقعی، labels معتبر و هزینه‌محور، calibration، OOF/purged walk-forward و promotion gate؛ هیچ مدل مشورتی به تصمیم معاملاتی متصل نشود مگر gateها pass شوند.
7. **Paper readiness:** broker simulator/paper cycle، reconciliation، failure recovery، monitoring و runbook؛ فقط پس از تکمیل تمام فازهای غیر‌بک‌تستی.
8. **بک‌تست:** عمداً deferred است. پس از تکمیل همه فازهای غیر‌بک‌تستی، کاربر باید برای بازگشت به اصلاح و اعتبارسنجی موتور بک‌تست یادآوری شود؛ قبل از آن اجرای بک‌تست، تحقیق استراتژی یا batch پژوهشی ممنوع است.
9. **Live:** تنها پس از قبولی Paper، ارزیابی مستقل ریسک و تأیید صریح انسانی. عبور خودکار به Live ممنوع است.

## ۷. قواعد مهندسی، شاخه و تحویل

1. توسعه به‌صورت زنجیره‌ای و یک PR در هر مرحله انجام شود. شاخه موازی و کار رهاشده بدون ادغام ساخته نشود؛ شاخه کاری موجود پس از بسته‌شدن مرحله برای مرحله بعدی بازیابی/به‌روزرسانی شود.
2. پیش از هر تغییر، main، PRهای باز، شاخه کاری، اسناد حاکم و کد واقعی بررسی شوند.
3. هر PR باید مسئله مشخص، تغییر حداقلی و یکپارچه، تست‌های مرتبط، migration در صورت نیاز و مستندات وضعیت داشته باشد.
4. تست هدفمند ابتدا اجرا شود؛ CI کامل فقط پس از آماده‌شدن PR اجرا شود. اصلاحات style و تست باید پیش از PR تجمیع شوند تا Actions بی‌جهت تکرار نشود.
5. پایان کار یعنی ادغام موفق در main و CI موفق؛ branch commit، PR باز یا تست محلی به‌تنهایی پایان مرحله نیست.
6. از تست نمایشی، داده ساختگی در محیط عملیاتی، ادعای تست اجرا‌نشده، patchهای تکراری و تغییرات غیرضروری پرهیز شود. داده ساختگی فقط در تست ایزوله و با برچسب synthetic مجاز است.
7. برای هر تغییر DB، migration باید backward/forward behavior، downgrade و integration test داشته باشد؛ روی DB واقعی کاربر بدون backup و مرحله عملیاتی اجرا نشود.
8. مستندات STATUS، implementation matrix و audit باید بعد از ادغام هر فاز با commit واقعی main به‌روزرسانی شوند.

## ۸. دروازه کلی «قابلیت اجرا»

مدل تنها وقتی «قابل اجرا در Paper» محسوب می‌شود که:
- مسیر داده Point-in-Time و provenance معتبر باشد؛
- منابع خبری/بنیادی و مشتقات در حالت configured و health قابل مشاهده باشند؛
- Strategy Runtime واقعی و Registry قابل اجرا باشد؛
- Chief فقط احتمال‌های معتبر کالیبره‌شده تولید کند و در نبود آن abstain کند؛
- Signal Pipeline به runtime واقعی وصل باشد و ابزار/Venue اشتباه را رد کند؛
- Risk Kernel هزینه، اندازه، exposure، correlation، liquidity، stop/target و خروج ایمن را کنترل کند؛
- Execution/Broker adapter، idempotency، reconciliation، retry و recovery آزموده شده باشد؛
- Paper cycle پایدار، قابل ممیزی و مانیتور شده باشد؛
- تمام تست‌ها و دروازه‌های خروج این سند موفق باشند.

«وجود کلاس»، «سبز بودن چند تست واحد»، «تولید candidate» یا «نمایش داشبورد» به‌تنهایی اثبات قابلیت اجرا نیست.
