# ۰۳ — قرارداد APIها و رویدادها

سه سطح وجود دارد:

1. **Public API** (`apps/api`, `/api/v1/...`) — برای داشبورد و اپراتور. احراز هویت با JWT + MFA، RBAC.
2. **Internal API** — فقط روی شبکهٔ داخلی: `risk-kernel` و `execution`. mTLS + توکن سرویس.
3. **Event Bus** (NATS JetStream) — جریان رویدادها بین سرویس‌ها و workerها.

همهٔ payloadها Pydantic v2 در `aat_core.contracts` هستند. `schema_version` در همهٔ رویدادها اجباری است. تاریخ‌ها ISO-8601 UTC. اعداد پولی رشتهٔ decimal‌اند (نه float) تا دقت حفظ شود.

## ۱. قواعد عمومی Public API

- مسیر پایه: `/api/v1`. نسخه در مسیر است؛ تغییر ناسازگار = `/api/v2`.
- خطاها با RFC 7807 (`application/problem+json`):

```json
{ "type": "https://aat.local/errors/risk-rejected", "title": "Risk rejected",
  "status": 422, "detail": "R007 daily loss limit reached", "reasons": ["R007"], "trace_id": "..." }
```

- Pagination: `?limit=50&cursor=<opaque>`. پاسخ: `{ "items": [...], "next_cursor": "..." }`.
- هر عملیات نوشتنی `Idempotency-Key` می‌پذیرد؛ تکرار با همان کلید همان پاسخ را برمی‌گرداند.
- هر پاسخ `X-Trace-Id` دارد و در `audit.events` قابل ردیابی است.
- داده‌های نمایشی یا ساختگی در API وجود ندارند؛ اگر داده نیست، پاسخ `null` یا لیست خالی است (معیار پذیرش داشبورد).

## ۲. فهرست Endpointهای Public

### ۲.۱ وضعیت و مرکز فرمان

| متد | مسیر | نقش | توضیح |
|---|---|---|---|
| GET | `/status` | viewer | وضعیت سرویس‌ها، محیط، حالت kill switch، آخرین heartbeat هر سرویس |
| GET | `/overview` | viewer | کارت‌های داشبورد: بازارهای فعال، تعداد استراتژی فعال، پوزیشن باز، وضعیت ریسک، NAV هر پرتفوی |
| GET | `/notifications` | viewer | اعلان‌ها با فیلتر شدت (`info`,`warning`,`critical`) و `since` |
| POST | `/notifications/{id}/ack` | trader | تأیید اعلان |

### ۲.۲ بازار و تحلیل

| متد | مسیر | توضیح |
|---|---|---|
| GET | `/markets/instruments` | لیست ابزارها با فیلتر `asset_class` |
| GET | `/markets/{instrument_id}/bars?timeframe=1h&from=&to=` | کندل‌ها (از `market_data.bars`) |
| GET | `/markets/{instrument_id}/regime` | آخرین خروجی Market Regime Agent + تاریخچه |
| GET | `/analysis/{instrument_id}` | آخرین خروجی همهٔ ایجنت‌ها برای این ابزار (هر کدام با `as_of`، `confidence`، `evidence`) |
| GET | `/news?instrument=&from=&to=` | اخبار با `importance`, `sentiment` |
| GET | `/calendar?from=&to=` | تقویم اقتصادی/earnings |

### ۲.۳ ایجنت‌ها

| متد | مسیر | توضیح |
|---|---|---|
| GET | `/agents` | لیست ایجنت‌ها، آخرین اجرا، وضعیت (`ok`,`degraded`,`failed`) |
| GET | `/agents/{agent}/runs?limit=` | تاریخچهٔ اجراها با ورودی‌های مرجع (`input_refs`) و خروجی |
| POST | `/agents/runs` | اجرای دستی یک گراف تحلیلی برای ابزار مشخص؛ `Idempotency-Key` دارد؛ نتیجه رویداد `intel.analysis.completed` می‌دهد |

### ۲.۴ آزمایشگاه استراتژی

| متد | مسیر | توضیح |
|---|---|---|
| GET | `/strategies` | لیست با `status`, `family`, `asset_class` |
| GET | `/strategies/{strategy_id}/versions/{version}` | جزئیات، manifest، code_hash |
| POST | `/strategies/research-runs` | شروع یک چرخهٔ تحقیق خودکار (فرضیه‌سازی از داده) |
| GET | `/strategies/{id}/versions/{v}/backtests` | نتایج بک‌تست و متریک‌ها |
| GET | `/strategies/{id}/versions/{v}/validations` | گزارش دروازه‌ها G1–G12 |
| POST | `/strategies/{id}/versions/{v}/activate` | درخواست فعال‌سازی در paper؛ فقط اگر همهٔ دروازه‌ها pass باشند و نقش `trader`+ تأیید دوم (`admin`) |
| POST | `/strategies/{id}/versions/{v}/retire` | کنارگذاری با ثبت دلیل |

### ۲.۵ پرتفوی و سرمایه‌گذاران

| متد | مسیر | توضیح |
|---|---|---|
| GET | `/portfolios` | لیست پرتفوی‌ها (بر اساس scope نقش فیلتر می‌شود) |
| GET | `/portfolios/{id}` | NAV، تخصیص دارایی، PnL روزانه/هفتگی/ماهانه |
| GET | `/portfolios/{id}/positions` | پوزیشن‌های باز |
| GET | `/investors` | سرمایه‌گذاران؛ نقش `compliance`/`admin` |
| POST | `/investors/{id}/legal-activation` | فعال‌سازی حقوقی حساب سرمایه‌گذار برای live؛ نیازمند نقش `compliance`، `reason`، `legal_ref`، و ثبت audit. تا این endpoint موفق نشود، Risk Kernel هر سفارش live این پرتفوی را با `R005_LEGAL_LOCK` رد می‌کند. |

### ۲.۶ ریسک

| متد | مسیر | توضیح |
|---|---|---|
| GET | `/risk/status?portfolio_id=` | سیاست فعال، مصرف محدودیت‌ها (ریسک باز، زیان روزانه، drawdown)، وضعیت halt |
| GET | `/risk/policies?portfolio_id=` | نسخه‌های سیاست؛ تغییر با POST نسخهٔ جدید می‌سازد (هرگز ویرایش درجا) |
| POST | `/risk/policies` | نسخهٔ جدید سیاست؛ نیازمند نقش `risk_admin` + تأیید دوم |
| POST | `/risk/kill-switch` | توقف اضطراری `{scope, scope_ref, reason}`؛ نقش `trader`+ کافی است (توقف همیشه باز است) |
| POST | `/risk/kill-switch/{id}/release` | رفع توقف؛ نیازمند `risk_admin` + تأیید دوم + ثبت دلیل |

فعال‌سازی سخت‌گیرانه‌تر از توقف است؛ این اصل در همهٔ endpointها رعایت می‌شود.

### ۲.۷ معاملات

| متد | مسیر | توضیح |
|---|---|---|
| GET | `/orders?state=&portfolio_id=` | سفارش‌ها و رویدادها |
| GET | `/positions` | پوزیشن‌های باز با ریسک لحظه‌ای |
| GET | `/trades?from=&to=` | تاریخچهٔ معاملات بسته‌شده |
| POST | `/orders/{id}/cancel` | لغو سفارش باز (از طریق Execution) |
| POST | `/positions/{id}/flatten` | بستن دستی پوزیشن (از طریق Execution با اولویت بالا) |

### ۲.۸ مدل‌ها و گزارش‌ها

| متد | مسیر | توضیح |
|---|---|---|
| GET | `/models` | مدل‌ها، نسخه، مرحله (`staging`,`production`,`archived`)، متریک‌های خارج از نمونه |
| GET | `/reports/performance?portfolio_id=&period=` | گزارش عملکرد |
| GET | `/reports/audit?from=&to=` | استخراج audit (فقط `compliance`/`admin`) |
| GET | `/reports/investor/{investor_id}` | گزارش اختصاصی سرمایه‌گذار؛ فقط داده‌های همان سرمایه‌گذار |

## ۳. Internal API — Risk Kernel

پایه: `http://risk-kernel.internal` (mTLS). هیچ مسیر دیگری ندارد.

### `POST /internal/risk/evaluate`

ورودی (`TradeIntentDraft`):

```json
{
  "schema_version": "1.0",
  "intent": {
    "portfolio_id": "…", "account_id": "…", "mode": "paper",
    "strategy_id": "…", "strategy_version": 3,
    "instrument_id": "…", "side": "buy", "intent_type": "entry",
    "signal_bar_ts": "2026-12-24T15:00:00Z",
    "entry_ref_price": "1.08425", "stop_price": "1.08100", "take_profit_price": "1.09100",
    "requested_quantity": null,
    "signal": { "strategy_signal": { … } },
    "as_of": "2026-12-24T15:00:05Z"
  }
}
```

پاسخ (`RiskDecision`):

```json
{
  "schema_version": "1.0",
  "risk_decision_id": "…",
  "verdict": "approve | resize | reject",
  "reason_codes": [],
  "approved_quantity": "0.42",
  "checks": [
    { "code": "R005_LEGAL_LOCK", "result": "pass", "inputs": {…}, "detail": null }
  ],
  "policy_id": "…", "decided_at": "…",
  "signature": "hmac-sha256:…"
}
```

الگوریتم: تا اولین خطای `reject` پیش می‌رود؛ همهٔ بررسی‌های pass را هم برای حسابرسی برمی‌گرداند (یا تا خطا، فهرست کامل با `evaluated=false` برای بقیه). موتور کاملاً قطعی است.

### `POST /internal/risk/portfolio-check`

برای Portfolio Agent: آیا سبد پیشنهادی مجاز است؟ ورودی: تخصیص پیشنهادی (`target_weights`). خروجی: `approve/reject` + کدهای R010، R011 (تمرکز و همبستگی).

### `POST /internal/risk/emergency-halt`

ورودی `{scope, scope_ref, reason, actor}`. داخل تراکنش: kill switch را trigger می‌کند، `risk.daily_state.halted=true`، و رویداد `risk.kill_switch.triggered` را منتشر می‌کند. پاسخ فقط پس از commit.

### `POST /internal/risk/verify-signature`

برای Execution: بررسی امضای `RiskDecision` پیش از ارسال سفارش. هر تصمیم منقضی‌شده (قدیمی‌تر از `max_decision_age_s` در سیاست) یا بدون امضا رد می‌شود.

## ۴. Internal API — Execution

### `POST /internal/execution/orders`

```json
{
  "schema_version": "1.0",
  "risk_decision": { … full RiskDecision … },
  "intent": { … TradeIntentDraft … },
  "order": {
    "order_type": "market | limit | stop | stop_limit",
    "limit_price": null, "time_in_force": "GTC",
    "reduce_only": false
  }
}
```

- هدر `Idempotency-Key` اجباری است و باید با `decisions.idempotency_key` برابر باشد.
- پاسخ `202 Accepted` با `{order_id, state:"RISK_APPROVED"}` یا خطای 422 با کد رد.
- Execution خودش سفارش محافظ (stop loss) را بلافاصله پس از fill جزئی/کامل با `reduce_only=true` و کلید مشتق‌شدهٔ `…:sl` ارسال می‌کند.

### `POST /internal/execution/positions/{position_id}/flatten`

بستن فوری با سفارش market و `reduce_only=true`. اولویت بالاتر از سیگنال‌های جدید.

### `GET /internal/execution/health`

وضعیت اتصال به هر venue، زمان آخرین پیام، صف سفارش‌های در انتظار ack. API عمومی این را برای کارت «Risk Status» مصرف می‌کند.

## ۵. Event Bus

موضوع‌ها با JetStream، durable consumer برای هر مصرف‌کننده، `Nats-Msg-Id` = شناسهٔ رویداد برای جلوگیری از تکرار.

| Subject | Producer | Payload کلیدی | Consumerها |
|---|---|---|---|
| `market.bar.closed.{asset_class}.{timeframe}` | data workers | instrument_id, ts, close, data_version | intelligence, strategy runtime, feature workers |
| `intel.analysis.completed` | intelligence | graph_run_id, instrument_id, as_of, outputs[], degraded | api, workers |
| `strategy.signal.emitted` | strategy runtime (worker) | deployment_id, instrument_id, signal, signal_bar_ts | risk gateway (از طریق orchestration) |
| `risk.decision.made` | risk-kernel | risk_decision_id, verdict, reason_codes | api, audit |
| `risk.kill_switch.triggered` / `.released` | risk-kernel | scope, scope_ref, reason | execution, api, notification |
| `trading.order.state_changed` | execution | order_id, from, to, event_type | api, monitoring, portfolio |
| `trading.fill.recorded` | execution | fill_id, order_id, qty, price, slippage_bps | portfolio, risk-kernel (به‌روزرسانی وضعیت روزانه), api |
| `trading.position.changed` | execution | position_id, state, qty, stop_price | risk-kernel, api |
| `portfolio.rebalance.proposed` | portfolio | portfolio_id, target_weights, as_of | risk-kernel |
| `strategy.lifecycle.changed` | strategy_lab | strategy_id, version, from, to, gates | api, notification |
| `audit.event` | همه | audit row (فقط برای آینه‌سازی/SIEM) | ops |

قواعد تحویل:

- رویدادها at-least-once هستند؛ مصرف‌کننده‌ها idempotent می‌نویسند (کلید یکتا در DB).
- ترتیب برای هر `order_id` / `position_id` تضمین می‌شود (subject با partition key همان شناسه؛ یا `msg_seq` و بازچینی در مصرف‌کننده).
- هیچ رویداد مالی بدون ردیف متناظر در DB منتشر نمی‌شود: outbox pattern. جدول `ops.outbox` در همان تراکنش نوشته می‌شود و publisher جداگانه آن را می‌فرستد.
- مصرف‌کننده‌ای که ۵ بار متوالی خطا داد، به DLQ می‌رود و هشدار P2 می‌دهد.

## ۶. احراز هویت و مجوزها

- کاربران: OIDC + TOTP اجباری برای نقش‌های `trader`, `risk_admin`, `compliance`, `admin`.
- JWT کوتاه‌مدت (۱۵ دقیقه) + refresh چرخشی. scope نقش شامل `portfolio_id` برای جداسازی سرمایه‌گذاران است.
- سرویس‌ها: mTLS با گواهی کوتاه‌مدت؛ `aud` مشخص می‌کند کدام سرویس مجاز به کدام endpoint است.
- `id_token` هیچ‌گاه کلید بروکر یا Vault را حمل نمی‌کند. API فقط `credentials_ref` را مدیریت می‌کند؛ خود کلید فقط داخل adapter اجرا خوانده می‌شود.
- عملیات حساس (تغییر سیاست ریسک، فعال‌سازی live، رفع kill switch، فعال‌سازی حقوقی) نیازمند دو تأییدکنندهٔ متفاوت‌اند (four-eyes) و در `audit.events` با `approval_chain` ثبت می‌شوند.
