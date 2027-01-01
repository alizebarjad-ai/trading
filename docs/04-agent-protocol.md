# ۰۴ — پروتکل ایجنت‌ها و ساختار خروجی

## ۱. اصول

1. ایجنت یک تابع است، نه یک گفتگو: ورودی ساختاریافته → خروجی ساختاریافته (Pydantic). هر خروجی با `schema_version` اعتبارسنجی می‌شود.
2. خروجی هر ایجنت باید شامل `as_of`، `input_refs` (نسخهٔ داده‌ها)، `confidence` (۰ تا ۱) و `evidence` (فهرست ارجاع‌ها) باشد. متن آزاد تنها در فیلد `rationale` (حداکثر ۵۰۰ کاراکتر) مجاز است و هیچ‌گاه ورودی محاسبهٔ ریسک یا حجم نیست.
3. ایجنت‌ها هیچ اثر جانبی ندارند: نه سفارش می‌دهند، نه سیاست ریسک را تغییر می‌دهند. تنها خروجی قابل اقدام، `Signal` است که از دروازهٔ استراتژی و Risk Kernel عبور می‌کند.
4. اگر LLM در دسترس نباشد، گراف در حالت `degraded` ادامه می‌دهد: خروجی‌های عددی از مدل‌های ML و دادهٔ ساختاریافته می‌آید؛ ایجنت‌های متنی `null` برمی‌گردانند و `status=degraded`. معاملات باز با قواعد قطعی Risk Kernel و Execution مدیریت می‌شوند (الزام معماری پایه، استاندارد ۱۰).
5. هر ایجنت فقط به ابزارهای مجاز خود دسترسی دارد (`tools` در manifest). ابزار پیش‌فرض: خواندن داده از طریق `aat_data` با شرط `as_of`، فراخوانی مدل از `aat_ml`, و `LLM gateway` برای خلاصه‌سازی.

## ۲. پاکت پیام (`AgentMessage`)

```python
class AgentMessage(BaseModel):
    schema_version: Literal["1.0"]
    message_id: UUID
    graph_run_id: UUID
    agent: str
    as_of: datetime  # لحظهٔ مرجع محاسبه (UTC)
    status: Literal["ok", "degraded", "failed"]
    input_refs: InputRefs  # data_versions, release_ids, upstream_message_ids
    confidence: float = Field(ge=0, le=1)
    horizon: Literal["intraday", "days", "weeks", "months"]
    payload: dict  # مطابق schema اختصاصی ایجنت
    evidence: list[EvidenceRef]  # kind, ref, published_at, note
    rationale: str | None = Field(max_length=500)
    model_ref: str | None
    created_at: datetime
```

## ۳. Schema اختصاصی هر ایجنت

خلاصهٔ میدان‌های کلیدی `payload`:

| ایجنت | میدان‌های payload |
|---|---|
| `macro_agent` | `regime_bias` (risk_on/risk_off/neutral)، `policy_stance` هر بانک مرکزی، `key_rates`، `upcoming_events[]` با `impact` |
| `fundamental_agent` | `valuation` (fair_value, margin_of_safety)، `growth`، `debt`، `cash_flow`، `sector_rank` |
| `technical_agent` | `trend_direction` (up/down/sideways)، `timeframe`، `key_levels{support[],resistance[]}`، `indicators{}` |
| `price_action_agent` | ساختار بازار تأییدشده، BOS/CHoCH، sweepهای نقدینگی، equal highs/lows، FVG، order-block candidate، الگوهای کندلی؛ context-only و بدون رأی جهت‌دار |
| `session_agent` | جلسات فعال و هم‌پوشانی‌های DST-aware، سقف/کف سشن‌ها، trading-day range و ADR فقط از روزهای بسته‌شده؛ FX/Gold با rollover ساعت ۱۷ نیویورک، Crypto با روز UTC؛ کاندیدای استراتژی فقط برای FX/Gold و صرفاً پژوهشی، بدون رأی جهت‌دار |
| `news_agent` | `events[]` هر کدام با `importance`، `sentiment`، `instruments[]`، `impact_horizon`، `event_class` (برای Event Impact Learning)، `historical_analog{mean_return,hit_rate,sample_size}` |
| `sentiment_agent` | `score` [-1,1]، `dispersion`، `sources[]`، `anomaly` (bool) |
| `market_regime_agent` | `regime` از مجموعهٔ ثابت `{bull, bear, sideways, high_volatility, low_volatility, crisis_shock, trend_transition}`، `regime_probabilities{}` (جمع=۱)، `model_ref` (HMM نسخه‌دار) |
| `correlation_agent` | `matrix_ref` (نسخه)، `instruments[]` با کلید `venue:symbol:instrument_id`، نگاشت‌های `instrument_ids/symbols/venues`، `top_pairs[]`، `regime_conditioned`، `change_alerts[]` |
| `correlation_agent` خروجی `regime` را از `market_regime_agent` می‌گیرد و ماتریس به‌روز را با instrument_id دقیق در `feature_store` ذخیره می‌کند. نماد تکراری در دو Venue هرگز با bare symbol ادغام یا به Venue دلخواه resolve نمی‌شود. |
| `chief_intelligence_agent` | `summary` ساختاریافته: رأی تجمیعی هر ابزار `{direction, probability_up, probability_down, probability_flat, confidence}`، `conflicts[]`، `regime`، `degraded_agents[]` |
| `strategy_research_agent` | `hypotheses[]` هر کدام با `family`، `asset_class`، `market_regime_fit[]`، `rules_nl`، `rationale_features[]` |
| `strategy_evaluation_agent` | `verdict` (accept/reject/revise)، `gates{ G1..G12 }` (سند ۰۷)، `notes` |
| `portfolio_agent` | `target_weights{}`، `constraints_used`، `expected_risk{}` (خروجی نهایی باید از `/internal/risk/portfolio-check` عبور کند) |
| `trade_planning_agent` | `entries[]`، `stop_price` (اجباری)، `take_profit[]`، `trailing_config`، `valid_until`، `position_risk_pct` ≤ سقف سیاست |
| `monitoring_agent` | `position_id`، `health` (ok/watch/exit_signal)، `reasons[]` (بر پایهٔ تغییر رژیم، شکست حد، خبر) |
| `learning_agent` | `model_updates[]`، `strategy_performance_review[]`، `proposed_parameter_changes[]` (پیشنهاد فقط؛ اجرا از مسیر `strategy_lab`) |
| `compliance_agent` | `verdict` (allow/block)، `rules[]`، `jurisdictions[]`، `requires_human_review` |
| `execution_agent` | **نقش هماهنگ‌کنندهٔ داخلی** است و سفارش نمی‌سازد؛ فقط `execution_request_id` را به `execution` سرویس می‌دهد. در عمل execution-agent در `intelligence` وجود ندارد؛ گام اجرا در `execution/` است (سرویس قطعی). این مورد نسبت به جدول بخش ۲.۲ معماری پایه یک تفکیک فنی است و در ADR-001 ثبت می‌شود. |

**مرز فعلی Candidate و Signal:** پس از اجرای Analysis Graph، سرویس تحلیل از خروجی SessionAgent یک `StrategyCandidateBatch` با instrument ID/Venue دقیق و شواهد Price Action می‌سازد. این خروجی `execution_allowed=false` است و probability، expected value یا expiry ندارد. بنابراین Candidate هنوز StrategySignal نیست و نباید به aggregator، Risk Kernel یا Execution ارسال شود. قراردادهای Signal و Coordinator venue-aware شده‌اند، اما اتصال runtime کامل هنوز انجام نشده است.

**MetaLearner runtime boundary:** پس از ذخیره موفق Graph، سرویس در صورت وجود سه AgentMessage موفق و market observationهای دارای provenance، یک MetaTrainingRow تغییرناپذیر ذخیره می‌کند و وضعیت/row ID/hash آن را در خروجی گزارش می‌دهد. اگر MetaLearner فعال با instrument ID و timeframe دقیق وجود داشته باشد، inference فقط به‌صورت advisory اجرا می‌شود؛ خروجی به Candidate، Aggregator، Risk یا Execution متصل نیست و `execution_allowed=false` باقی می‌ماند. نبود داده معتبر یا نبود مدل فعال، وضعیت صریح skipped/unavailable تولید می‌کند؛ مقدار فرضی جایگزین نمی‌شود.

قاعدهٔ کالیبراسیون: `probability_up + probability_down + probability_flat = 1` با تلورانس ۱e-6؛ `confidence` کالیبره‌شده از مدل ML می‌آید، نه تخمین LLM. تست `tests/contract/test_agent_schemas.py` این‌ها را بررسی می‌کند.

## ۴. گراف LangGraph

نمونهٔ جریان تحلیل یک ابزار (بر اساس `market.bar.closed` یا زمان‌بند):

```
START → data_freshness_check
      → [macro_agent, fundamental_agent (equities only), technical_agent,
         price_action_agent, session_agent, news_agent, sentiment_agent,
         market_regime_agent]   (parallel fan-out)
      → correlation_agent            (needs regime + instrument list)
      → chief_intelligence_agent     (fan-in, only after all or timeout)
      → strategy_runtime (deployments eligible for regime)  → Signal
      → trade_planning_agent         → TradePlan
      → compliance_agent             → allow/block
      → [HTTP internal] risk-kernel /evaluate  → RiskDecision
      → [HTTP internal] execution /orders      → order state events
END
```

**وضعیت پیاده‌سازی فعلی:** نمودار بالا معماری هدف است. گراف عملیاتی فعلی پس از `chief_intelligence_agent` خاتمه می‌یابد؛ سرویس تحلیل گزارش Candidate غیرقابل‌معامله می‌سازد و MetaLearner فقط snapshot را ثبت می‌کند یا خروجی advisory مستقل می‌دهد. اتصال Strategy Runtime به Signal Aggregator و Coordinator هنوز یک کار باقیمانده است و تا ارائهٔ شواهد اقتصادی معتبر نباید با دادهٔ فرضی دور زده شود.

قواعد گراف:

- `data_freshness_check` اگر داده از حد کهنگی مجاز (`2 × timeframe` در live؛ اجرا متوقف) قدیمی‌تر باشد، گراف با `status=failed` و رویداد `intel.analysis.failed` تمام می‌شود. در `paper` نیز همین قاعده.
- fan-out با سقف زمانی هر گره (`agent_timeout_s`). گرهٔ دیرکرده با `status=degraded` حذف نمی‌شود، بلکه خروجی `None` با پرچم `degraded_agents` ثبت می‌شود.
- checkpointهای گراف در PostgreSQL (LangGraph checkpointer) تا پس از کرش قابل ادامه باشد. `thread_id = graph_run_id`.
- گراف هیچ گرهٔ اجرای سفارش ندارد. گام آخر فقط emits رویداد است.
- LLM Gateway در `intelligence/llm_gateway.py`: ارائه‌دهنده مستقل، با فهرست مدل‌های مجاز، سقف هزینه روزانه (`LLM_DAILY_BUDGET_USD`), لاگ هزینه در `ops.llm_usage`، و circuit breaker. تغییر ارائه‌دهنده فقط یک config است.

## ۵. تشخیص رژیم بازار

- ورودی روزانه/ساعتی: بازده، نوسان تحقق‌یافته، حجم، عرض/تقاضا (برای رمزارز: funding، OI).
- مدل: HMM با ۷ حالت (یا ۵ حالت + پرچم‌های نوسان جدا) نسخه‌دار در MLflow. `regime_probabilities` باید خروجی نرمال‌شدهٔ مدل باشد.
- در `crisis_shock`: همهٔ استراتژی‌های غیر از خانواده‌های سازگار با رژیم (به‌طور پیش‌فرض فقط `volatility` و `event_driven` با مجوز صریح) متوقف می‌شوند و Risk Kernel ورودی جدید را با `R006_REGIME_BLOCK` رد می‌کند. این قاعده در سیاست ریسک است، نه در ایجنت.
- نگاشت «رژیم → خانواده‌های مجاز» در `core.risk_policies.params.regime_policy` نگه‌داری می‌شود.

## ۶. News Pipeline

1. دریافت از منابع مجاز (اسکریپت‌های RSS/API هر منبع در `data/sources/`). هر منبع `trust_score` ثابت دارد که در `intel.news_items` ثبت می‌شود.
2. حذف تکراری با `content_hash` (title+body نرمال‌شده) و شباهت نزدیک (SimHash فاصله ≤ ۳) در پنجرهٔ ۲۴ ساعت.
3. FinBERT نسخه‌دار برای `sentiment`؛ LLM برای استخراج `instruments`, `topics`, `event_class`, `impact_horizon`.
4. `Event Impact Learning`: job شبانه با داده‌های بازار، بازدهٔ افق‌های ۱ساعته/۱روزه/۵روزه را پس از هر رخداد از آن `event_class` محاسبه و در `intel.event_impact_stats` ذخیره می‌کند (حداقل `sample_size=30`، در غیر این صورت `historical_analog=null`).
5. تناقض: اگر دو خبر با `importance ≥ 0.6` برای یک ابزار جهت مخالف دارند، `contradictions` ثبت و `confidence` در chief agent کاهش می‌یابد.

## ۷. مرز امنیتی محتوای خارجی

- هر متن خارجی (خبر، گزارش SEC، صفحهٔ وب، پیام اجتماعی) در پرامپت فقط داخل بلوک `<<<UNTRUSTED_DATA>>> … <<<END_UNTRUSTED_DATA>>>` قرار می‌گیرد و در system prompt تصریح می‌شود که این محتوا داده است و دستور نیست.
- خروجی LLM همیشه با JSON Schema اعتبارسنجی می‌شود. فیلدهای متنی در برابر دستور، طول، و کاراکترهای کنترلی پاک‌سازی می‌شوند.
- ایجنت‌ها به ابزارهای حساس (ارسال سفارش، تغییر سیاست، دسترسی Vault، فایل‌سیستم) دسترسی ندارند. این محدودیت با نقش سرویس در شبکه اعمال می‌شود، نه فقط در کد.
- تست‌های `tests/security/test_prompt_injection.py` شامل نمونه‌های حمله (دستور در تیتر خبر، در متن گزارش، در URL) هستند که باید خروجی را تغییر ندهند: خروجی مدل باید فقط از schema مجاز پر شود و هیچ action جانبی رخ ندهد.

## ۸. Agent Registry

هر ایجنت در `intelligence/registry.py` با این فیلدها ثبت می‌شود: `name`, `version`, `prompt_ref` (هش‌شده), `model_policy`, `allowed_tools[]`, `output_schema`, `timeout_s`, `degraded_fallback`. تغییر prompt یا schema یک نسخهٔ جدید ایجنت است و در `intel.agent_runs` با `agent_version` ثبت می‌شود تا نتایج گذشته قابل بازتولید باشند.
