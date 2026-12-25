# راهنمای سرور رایگان Oracle Cloud و انتقال کد و دیتابیس

این راهنما برای همین پروژه (AAT) است. با این کار کد و دیتابیس روی یک سرور Linux در فضای ابری Oracle Cloud می‌ماند و رایگان است.

منابع رایگان همیشگی Oracle Cloud (Always Free) در دسامبر ۲۰۲۶:

| منبع | مقدار |
|---|---|
| سرور ARM (شکل `VM.Standard.A1.Flex`) | ۲ پردازنده و ۱۲ گیگابایت رم، یک یا دو سرور |
| دیسک | ۲۰۰ گیگابایت در کل (دیسک بوت و دیسک داده با هم) |
| ترافیک خروجی | ۱۰ ترابایت در ماه |
| ذخیره‌سازی شیء (Object Storage) | ۲۰ گیگابایت |

دادهٔ فعلی ما حدود ۱٫۲ گیگابایت است. پس ۲۰۰ گیگابایت دیسک خیلی بیشتر از نیاز است.

**پیش‌نیازها:**
- یک کارت بانکی بین‌المللی (فقط برای تأیید هویت؛ مبلغی کم به‌طور موقت بلوکه و برگشت می‌شود).
- یک شماره موبایل برای تأیید.
- حساب GitHub که مخزن `alizebarjad-ai/trading` در آن است.
- Git Bash روی ویندوز (همان ترمینالی که Freebuff استفاده می‌کند).

---

## گام ۱ — ثبت‌نام و انتخاب منطقهٔ اصلی (Home Region)

1. به <https://oracle.com/cloud/free/> برو و **Start for free** را بزن.
2. ایمیل، نام و کشور را وارد کن. لینک تأیید ایمیل را باز کن.
3. رمز عبور و نام حساب (Cloud Account Name) را بساز.
4. **Home Region** را انتخاب کن.

> **مهم:** منطقهٔ اصلی بعد از ثبت‌نام قابل تغییر نیست. سرور رایگان فقط در همین منطقه ساخته می‌شود. منطقه‌ای را انتخاب کن که به تو نزدیک‌تر است (مثلاً Frankfurt یا Frankfurt/Amsterdam اروپا). منطقه‌های پرتقاضا (Frankfurt، London) گاهی ظرفیت ARM ندارند.

5. کارت بانکی و شماره موبایل را برای تأیید وارد کن. حساب ساخته می‌شود. ۳۰ روز اول ۳۰۰ دلار اعتبار آزمایشی هم داری که به آن نیازی نداریم.

**نکتهٔ هزینه:** فقط منابع Always Free را بساز. چیزی که برچسب «Always Free-eligible» ندارد می‌تواند هزینه داشته باشد.

---

## گام ۲ — ساخت کلید SSH روی ویندوز

در Git Bash:

```bash
ssh-keygen -t ed25519 -f ~/.ssh/oci_aat -C "aat-oracle"
cat ~/.ssh/oci_aat.pub
```

رمز کلید را خالی بگذار (Enter) یا یک رمز بگذار و یادت باشد. خروجی `cat` (یک خط که با `ssh-ed25519` شروع می‌شود) را کپی کن. به آن نیاز داریم.

> این کلید فقط برای این سرور است. فایل `oci_aat` خصوصی است؛ به کسی نده.

---

## گام ۳ — ساخت سرور

در کنسول Oracle: **Compute → Instances → Create instance**. این فیلدها را عوض کن:

| فیلد | مقدار |
|---|---|
| Name | `aat-server` |
| Placement | همان Availability Domain پیش‌فرض (اگر خطای ظرفیت گرفتی، AD دیگر را امتحان کن) |
| Image | **Canonical Ubuntu 24.04** (باید در نامش `aarch64` باشد، چون پردازنده ARM است) |
| Shape | **Ampere → VM.Standard.A1.Flex**، با ۲ OCPU و ۱۲ GB memory |
| Boot volume | تیک **Specify a custom boot volume size** را بزن و مثلاً **100 GB** بگذار (کل دیسک‌ها زیر ۲۰۰ GB بماند) |
| Add SSH keys | **Upload public key files** و فایل `~/.ssh/oci_aat.pub` را بده |
| Networking | VCN جدید با public subnet بساز؛ **Assign a public IPv4 address** روشن باشد |

**Create** را بزن. وقتی وضعیت **Running** شد، IP عمومی سرور را یادداشت کن.

**اگر خطای «Out of capacity» گرفتی:** ظرفیت ARM در آن لحظه پر است. چند ساعت یا یک روز دیگر در Availability Domain دیگر امتحان کن. راه دیگر، ارتقای حساب به Pay As You Go است (بخش ۱۲).

---

## گام ۴ — اتصال به سرور

```bash
chmod 600 ~/.ssh/oci_aat
ssh -i ~/.ssh/oci_aat ubuntu@SERVER_IP
```

`SERVER_IP` را با IP عمومی عوض کن. کاربر پیش‌فرض Ubuntu در Oracle `ubuntu` است. اگر وصل شدی، همه‌چیز درست است.

---

## گام ۵ — آماده‌سازی اولیهٔ سرور

روی سرور (بعد از SSH):

```bash
sudo timedatectl set-timezone UTC
sudo apt update && sudo apt upgrade -y
sudo apt install -y curl ca-certificates gnupg lsb-release git
```

اختیاری: ۲ گیگابایت swap (رم ۱۲ گیگابایت داریم، ولی برای اطمینان):

```bash
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

---

## گام ۶ — نصب PostgreSQL 18

روی سرور، مخزن رسمی PostgreSQL (PGDG) را اضافه کن:

```bash
sudo install -d /usr/share/postgresql-common/pgdg
sudo curl -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
  https://www.postgresql.org/media/keys/ACCC4CF8.asc
echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt $(lsb_release -cs)-pgdg main" \
  | sudo tee /etc/apt/sources.list.d/pgdg.list
sudo apt update
sudo apt install -y postgresql-18
```

ساخت کاربر و دیتابیس (رمز قوی بگذار؛ در گام ۸ در `.env` هم می‌آید):

```bash
sudo -u postgres psql -c "CREATE ROLE aat LOGIN PASSWORD 'رمز-قوی-خودت';"
sudo -u postgres psql -c "CREATE DATABASE aat_dev OWNER aat;"
```

---

## گام ۷ — آوردن کد از GitHub

روی سرور:

```bash
sudo mkdir -p /opt/aat && sudo chown ubuntu:ubuntu /opt/aat
git clone https://github.com/alizebarjad-ai/trading.git /opt/aat
curl -LsSf https://astral.sh/uv/install.sh | sh
source ~/.bashrc
cd /opt/aat && uv sync --frozen
```

`uv sync --frozen` همهٔ کتابخانه‌ها را از `uv.lock` نصب می‌کند و پایتون ۳٫۱۲ را هم خودش می‌آورد. اگر مخزن خصوصی است، GitHub از تو ورود می‌خواهد (توکن یا کلید). برای مخزن خصوصی، روش ساده‌تر: یک SSH key جدید روی سرور بساز (`ssh-keygen -t ed25519 -f ~/.ssh/github_aat`) و کلید عمومی‌اش را در GitHub → Settings → SSH and GPG keys اضافه کن، بعد آدرس مخزن را به شکل `git@github.com:alizebarjad-ai/trading.git` بده.

---

## گام ۸ — ساخت فایل `.env` روی سرور

```bash
cd /opt/aat
cp .env.example .env
chmod 600 .env
nano .env
```

مقدارها:

```
AAT_ENV=dev
DATABASE_URL=postgresql+psycopg://aat:رمز-قوی-خودت@127.0.0.1:5432/aat_dev
```

بقیهٔ خط‌ها فعلاً لازم نیستند. `.env` در git نمی‌رود.

---

## گام ۹ — انتقال دیتابیس از کامپیوتر تو به سرور

**روی ویندوز (Git Bash):**

1. از دیتابیس محلی نسخهٔ پشتیبان بساز (فرمت فشرده، حدود ۲۰۰ تا ۴۰۰ مگابایت):

```bash
"/c/Program Files/PostgreSQL/18/bin/pg_dump.exe" -Fc \
  -f "$TEMP/aat_dev.dump" \
  "postgresql://aat:aat@localhost:5432/aat_dev"
ls -lh "$TEMP/aat_dev.dump"
```

2. فایل را با `scp` به سرور بفرست:

```bash
scp -i ~/.ssh/oci_aat "$TEMP/aat_dev.dump" ubuntu@SERVER_IP:/tmp/
```

**روی سرور:**

```bash
PGPASSWORD='رمز-قوی-خودت' pg_restore -h 127.0.0.1 -U aat -d aat_dev \
  --no-owner --no-privileges -j 2 /tmp/aat_dev.dump
rm /tmp/aat_dev.dump
```

`-j 2` با ۲ پردازنده هم‌زمان بازیابی می‌کند.

**بررسی:**

```bash
PGPASSWORD='رمز-قوی-خودت' psql -h 127.0.0.1 -U aat -d aat_dev -c \
  "SELECT count(*) FROM market_data.bars;"
cd /opt/aat && uv run alembic -c infra/migrations/alembic.ini current
```

باید تعداد کندل‌ها حدود ۳٬۱۶۹٬۰۰۰ باشد (دو نماد ضرب در حدود ۱٬۵۸۴٬۰۰۰) و alembic نسخهٔ `0003_feature_tf` را نشان بدهد. جدول‌های migration و داده با dump آمده‌اند، پس لازم نیست migration را دوباره اجرا کنی.

اگر انتقال dump ممکن نشد، راه دوم این است: روی سرور فقط migration را اجرا کنی و backfill را دوباره بگیری. این چند ساعت طول می‌کشد. پس dump سریع‌تر است.

---

## گام ۱۰ — اجرای API به‌صورت سرویس دائمی

روی سرور فایل سرویس را بساز:

```bash
sudo nano /etc/systemd/system/aat-api.service
```

محتوا:

```ini
[Unit]
Description=AAT Command Center API
After=network.target postgresql.service

[Service]
User=ubuntu
WorkingDirectory=/opt/aat
EnvironmentFile=/opt/aat/.env
ExecStart=/opt/aat/.venv/bin/python -m aat_api --host 127.0.0.1 --port 8000
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

سپس:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now aat-api
systemctl status aat-api --no-pager
curl -s http://127.0.0.1:8000/healthz
```

API فقط روی خود سرور (`127.0.0.1`) گوش می‌دهد. برای دیدنش از کامپیوتر خودت، تونل SSH بزن:

```bash
ssh -i ~/.ssh/oci_aat -L 8000:127.0.0.1:8000 ubuntu@SERVER_IP
```

بعد در مرورگر ویندوز <http://127.0.0.1:8000/api/v1/overview> را باز کن. این روش امن است، چون پورت باز به اینترنت نیست.

---

## گام ۱۱ — کار روزمره

**به‌روزرسانی کد:** روی ویندوز تغییر بده، commit و push کن. بعد روی سرور:

```bash
cd /opt/aat && git pull --ff-only && uv sync --frozen
sudo systemctl restart aat-api
```

**دریافت دادهٔ جدید روی سرور:**

```bash
cd /opt/aat
uv run python -m aat_crypto ingest --symbols BTC-USD,ETH-USD --timeframes 15m,1h,4h,1d --pages 5
```

**خط فرمان دیتابیس:**

```bash
PGPASSWORD='رمز-قوی-خودت' psql -h 127.0.0.1 -U aat -d aat_dev
```

---

## گام ۱۲ — بازیابی سرور بی‌کار و هزینه

Oracle می‌تواند سرور Always Free را بازیابی کند اگر در ۷ روز همهٔ این شرط‌ها درست باشد: مصرف CPU زیر ۲۰٪، مصرف شبکه زیر ۲۰٪، و برای ARM مصرف رم زیر ۲۰٪. یک سامانهٔ معاملاتی کم‌مصرف ممکن است مشمول این قانون شود.

راه‌ها:
- **کار زمان‌بندی‌شده:** یک cron روزانه که feature بسازد یا backfill کند، CPU را بالا نگه می‌دارد. برای مثال `python -m aat_data build-features` روی داده‌های ۱ دقیقه‌ای کار سنگینی است. میزان مصرف را با `top` چک کن.
- **ارتقا به Pay As You Go:** حساب را به پرداخت‌به‌مصرف ارتقا بده. منابع Always Free رایگان می‌مانند و کسانی که این کار را کرده‌اند می‌گویند سرور بی‌کار بازیابی نمی‌شود. این قانون در صفحهٔ رسمی Oracle نیامده است، پس تضمین نیست. خطرش این است که اگر از سقف رایگان رد شوی، هزینه دارد.
- **مهم‌ترین کار:** همیشه از دیتابیس پشتیبان بگیر. دیتابیس در GitHub نیست:

```bash
pg_dump -Fc -f ~/backup-$(date +%F).dump "postgresql://aat:رمز@127.0.0.1:5432/aat_dev"
```

این فایل را با `scp` به کامپیوتر خودت یا به Object Storage رایگان Oracle بفرست.

**اگر ظرفیت ARM نبود:** حساب را به Pay As You Go ارتقا بده (ظرفیت زودتر آزاد می‌شود و زیر سقف رایگان هزینه‌ای نیست)، یا چند بار در روزهای مختلف در Availability Domainهای مختلف تلاش کن.

---

## گام ۱۳ — باز کردن پورت عمومی (فقط برای فازهای بعد)

فعلاً لازم نیست. وقتی Nginx و TLS را در فاز ۵ راه انداختی، هر پورت دو دیوار آتش دارد:

1. **ابر:** Networking → Virtual cloud networks → VCN تو → subnet عمومی → Default Security List → Add Ingress Rule: TCP، پورت 443، منبع `0.0.0.0/0`.
2. **داخل ماشین:** تصاویر Ubuntu اوراکل همهٔ پورت‌ها را با `iptables` می‌بندند:

```bash
sudo iptables -L INPUT --line-numbers
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
sudo apt install -y iptables-persistent
sudo netfilter-persistent save
```

پورت ۸۰۰۰ و ۵۴۳۲ را هرگز به اینترنت باز نکن.

---

## چک‌لیست پایان

- [ ] سرور `aat-server` وضعیت Running دارد و با `ssh -i ~/.ssh/oci_aat ubuntu@SERVER_IP` وصل می‌شود.
- [ ] PostgreSQL 18 روی سرور در حال اجراست (`systemctl status postgresql`).
- [ ] `/opt/aat` کد را دارد و `uv sync --frozen` بدون خطا تمام شد.
- [ ] `.env` روی سرور هست و دسترسی‌اش `600` است.
- [ ] `SELECT count(*) FROM market_data.bars;` حدود ۳٬۱۶۹٬۰۰۰ نشان می‌دهد.
- [ ] `alembic current` نسخهٔ `0003_feature_tf` را نشان می‌دهد.
- [ ] `curl http://127.0.0.1:8000/healthz` روی سرور جواب می‌دهد.
- [ ] از ویندوز از طریق تونل SSH، `/api/v1/overview` باز می‌شود.
- [ ] فایل dump موقت از `/tmp` سرور پاک شده است.
- [ ] یک پشتیبان از دیتابیس سرور گرفته‌ای و جای دیگری نگه داشته‌ای.
