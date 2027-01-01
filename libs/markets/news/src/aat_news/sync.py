"""News pipeline sync: fetch public and licensed providers -> dedupe -> store -> analyze.

De-duplication (docs/04 §6):
  1. exact: `content_hash = sha256(normalized title + '\\n' + normalized body)`
     (UNIQUE in intel.news_items)
  2. near-duplicate: 64-bit SimHash of token bigrams; an item is skipped when its
     Hamming distance to an item received in the last 24 hours is <= 3.

Public RSS bodies are stored in `market_data.raw_payloads`. Licensed provider
responses are normalized to permitted metadata and are not copied as raw payloads.
All rows carry `published_at` and `received_at` (look-ahead filter).
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from aat_data.canonical import content_hash, to_utc
from sqlalchemy import Engine, text

from aat_news.analysis import (
    LLM_SYSTEM_PROMPT,
    AnalysisResult,
    analyze_text,
    parse_llm_json,
    untrusted_block,
    validate_llm_fields,
)
from aat_news.providers import NewsProvider
from aat_news.rss import (
    TRUST,
    FeedItem,
    HttpGet,
    NewsError,
    fetch_central_bank_feed,
    fetch_google_news,
    fetch_sec_press,
    http_get,
    normalize,
    parse_rss,
)

DEFAULT_SYMBOLS = "BTC-USD,ETH-USD,EUR-USD,GBP-USD,USD-JPY,XAU-USD"
DEFAULT_LIMIT = 10
SIMHASH_MAX_DISTANCE = 3
SIMHASH_WINDOW_HOURS = 24
CONTRADICTION_MIN_IMPORTANCE = 0.6
CONTRADICTION_MIN_SENTIMENT = 0.15
CONTRADICTION_WINDOW_HOURS = 24


@dataclass(frozen=True)
class NewsSyncResult:
    feeds: int
    fetched: int
    inserted: int
    duplicates_exact: int
    duplicates_near: int
    analyzed: int
    errors: list[str]


def seed_hash(text_value: str) -> str:
    return content_hash(f"{normalize(text_value)}")


def _provider_metadata(
    item: FeedItem, existing: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    metadata = dict(existing or {})
    metadata.update(item.provider_metadata)
    if item.provider_item_id:
        observations = list(metadata.get("provider_observations", []))
        observation = {
            "source": item.source,
            "provider_item_id": item.provider_item_id,
            "provider_version": item.provider_version,
            "source_url": item.source_url,
            "trust_score": item.trust_score,
        }
        if observation not in observations:
            observations.append(observation)
        metadata["provider_observations"] = observations
    return metadata


def simhash(text_value: str) -> int:
    tokens = normalize(text_value).split()
    bigrams = [f"{a} {b}" for a, b in itertools.pairwise(tokens)] or tokens
    if not bigrams:
        return 0
    vector = [0] * 64
    for gram in bigrams:
        digest = hashlib.md5(gram.encode("utf-8")).digest()
        value = int.from_bytes(digest[:8], "big")
        for bit in range(64):
            vector[bit] += 1 if (value >> bit) & 1 else -1
    result = 0
    for bit in range(64):
        if vector[bit] > 0:
            result |= 1 << bit
    return result


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def _symbols(engine: Engine) -> list[str]:
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT DISTINCT symbol FROM market_data.instruments ORDER BY symbol")).all()
    return [str(r[0]) for r in rows]


def _recent_simhashes(engine: Engine, now: datetime) -> list[int]:
    since = now - timedelta(hours=SIMHASH_WINDOW_HOURS)
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT title, body FROM intel.news_items WHERE received_at >= :since AND published_at <= :now "
                "AND superseded_by_news_id IS NULL"
            ),
            {"since": since, "now": now},
        ).all()
    return [simhash(f"{r[0]} {r[1] or ''}") for r in rows]


def _insert_items(
    engine: Engine,
    items: list[FeedItem],
    *,
    now: datetime,
    raw: tuple[str, str, str, str] | None = None,
) -> tuple[int, int, int]:
    """Insert new items; returns (inserted, exact_dups, near_dups)."""
    if not items and raw is None:
        return (0, 0, 0)
    inserted = exact_dup = near_dup = 0
    simhashes = _recent_simhashes(engine, now)
    run_id = str(uuid4())
    with engine.begin() as conn:
        if raw is not None:
            dataset, source, url, body = raw
            conn.execute(
                text(
                    "INSERT INTO market_data.ingest_runs "
                    "(ingest_run_id, dataset, source, started_at, finished_at, rows_written, data_version, status) "
                    "VALUES (:id, :dataset, :source, :now, :now, 0, :dv, 'success')"
                ),
                {
                    "id": run_id,
                    "dataset": dataset,
                    "source": source,
                    "now": now,
                    "dv": content_hash(body)[:32],
                },
            )
            conn.execute(
                text(
                    "INSERT INTO market_data.raw_payloads "
                    "(payload_id, source, dataset, url, fetched_at, content_hash, body, ingest_run_id) "
                    "VALUES (:pid, :source, :dataset, :url, :now, :hash, :body, :run)"
                ),
                {
                    "pid": str(uuid4()),
                    "source": source,
                    "dataset": dataset,
                    "url": url,
                    "now": now,
                    "hash": content_hash(body),
                    "body": body,
                    "run": run_id,
                },
            )
        for item in items:
            previous_provider = None
            if item.provider_item_id:
                previous_provider = (
                    conn.execute(
                        text(
                            "SELECT news_id, title, body, provider_metadata FROM intel.news_items "
                            "WHERE superseded_by_news_id IS NULL AND ("
                            "(source = :source AND provider_item_id = :provider_item_id) "
                            "OR provider_metadata @> CAST(:provider_lookup AS jsonb)) "
                            "ORDER BY received_at DESC LIMIT 1"
                        ),
                        {
                            "source": item.source,
                            "provider_item_id": item.provider_item_id,
                            "provider_lookup": json.dumps(
                                {
                                    "provider_observations": [
                                        {
                                            "source": item.source,
                                            "provider_item_id": item.provider_item_id,
                                        }
                                    ]
                                },
                                sort_keys=True,
                            ),
                        },
                    )
                    .mappings()
                    .first()
                )
            chash = seed_hash(f"{item.title}\n{item.body}")
            duplicate = (
                conn.execute(
                    text(
                        "SELECT news_id, source, source_url, trust_score, provider_item_id, "
                        "provider_version, language, content_type, provider_metadata "
                        "FROM intel.news_items WHERE content_hash = :h"
                    ),
                    {"h": chash},
                )
                .mappings()
                .one_or_none()
            )
            if duplicate is not None:
                exact_dup += 1
                if item.provider_item_id or item.trust_score > float(duplicate["trust_score"]):
                    current_metadata = dict(duplicate["provider_metadata"] or {})
                    incoming_metadata = _provider_metadata(item)
                    observations = list(current_metadata.get("provider_observations", []))
                    for observation in incoming_metadata.get("provider_observations", []):
                        if observation not in observations:
                            observations.append(observation)
                    merged_metadata = {
                        **current_metadata,
                        **{k: v for k, v in incoming_metadata.items() if k != "provider_observations"},
                    }
                    if observations:
                        merged_metadata["provider_observations"] = observations
                    higher_trust = item.trust_score > float(duplicate["trust_score"])
                    replace_provider = bool(
                        item.provider_item_id
                        and (
                            higher_trust
                            or not duplicate["provider_item_id"]
                            or item.provider_item_id == duplicate["provider_item_id"]
                        )
                    )
                    conn.execute(
                        text(
                            "UPDATE intel.news_items SET "
                            "source = :source, source_url = :url, trust_score = :trust, "
                            "provider_item_id = COALESCE(:provider_item_id, provider_item_id), "
                            "provider_version = COALESCE(:provider_version, provider_version), "
                            "language = COALESCE(:language, language), "
                            "content_type = :content_type, provider_metadata = CAST(:metadata AS jsonb) "
                            "WHERE news_id = :id"
                        ),
                        {
                            "source": item.source if higher_trust else duplicate["source"],
                            "url": item.source_url if higher_trust else duplicate["source_url"],
                            "trust": max(item.trust_score, float(duplicate["trust_score"])),
                            "provider_item_id": item.provider_item_id if replace_provider else None,
                            "provider_version": item.provider_version if replace_provider else None,
                            "language": item.language or duplicate["language"],
                            "content_type": item.content_type if higher_trust or not duplicate["provider_item_id"] else duplicate["content_type"],
                            "metadata": json.dumps(merged_metadata, sort_keys=True),
                            "id": duplicate["news_id"],
                        },
                    )
                if (
                    previous_provider is not None
                    and str(previous_provider["news_id"]) != str(duplicate["news_id"])
                ):
                    conn.execute(
                        text(
                            "UPDATE intel.news_items SET superseded_by_news_id = :new_id "
                            "WHERE news_id = :previous_id AND superseded_by_news_id IS NULL"
                        ),
                        {
                            "new_id": duplicate["news_id"],
                            "previous_id": previous_provider["news_id"],
                        },
                    )
                    previous_hash = simhash(
                        f"{previous_provider['title']} {previous_provider['body'] or ''}"
                    )
                    try:
                        simhashes.remove(previous_hash)
                    except ValueError:
                        pass
                continue
            sh = simhash(f"{item.title} {item.body}")
            if previous_provider is not None:
                previous_hash = simhash(
                    f"{previous_provider['title']} {previous_provider['body'] or ''}"
                )
                try:
                    simhashes.remove(previous_hash)
                except ValueError:
                    pass
            elif any(hamming(sh, other) <= SIMHASH_MAX_DISTANCE for other in simhashes):
                near_dup += 1
                continue
            news_id = str(uuid4())
            res = conn.execute(
                text(
                    "INSERT INTO intel.news_items "
                    "(news_id, source, source_url, title, body, published_at, received_at, content_hash, "
                    "language, trust_score, provider_item_id, provider_version, content_type, provider_metadata) "
                    "VALUES (:id, :source, :url, :title, :body, :pub, :recv, :hash, :language, :trust, "
                    ":provider_item_id, :provider_version, :content_type, CAST(:provider_metadata AS jsonb)) "
                    "ON CONFLICT (content_hash) DO NOTHING"
                ),
                {
                    "id": news_id,
                    "source": item.source,
                    "url": item.source_url,
                    "title": item.title,
                    "body": item.body,
                    "pub": item.published_at,
                    "recv": now,
                    "hash": chash,
                    "language": item.language,
                    "trust": item.trust_score,
                    "provider_item_id": item.provider_item_id,
                    "provider_version": item.provider_version,
                    "content_type": item.content_type,
                    "provider_metadata": json.dumps(
                        _provider_metadata(
                            item,
                            dict(previous_provider["provider_metadata"] or {})
                            if previous_provider is not None
                            else None,
                        ),
                        sort_keys=True,
                    ),
                },
            )
            if res.rowcount:
                if previous_provider is not None:
                    conn.execute(
                        text(
                            "UPDATE intel.news_items SET superseded_by_news_id = :new_id "
                            "WHERE news_id = :previous_id AND superseded_by_news_id IS NULL"
                        ),
                        {"new_id": news_id, "previous_id": previous_provider["news_id"]},
                    )
                inserted += 1
                simhashes.append(sh)
        if raw is not None:
            conn.execute(
                text("UPDATE market_data.ingest_runs SET rows_written = :n WHERE ingest_run_id = :id"),
                {"n": inserted, "id": run_id},
            )
    return (inserted, exact_dup, near_dup)


def _llm_enrich(
    llm: Any,
    *,
    title: str,
    body: str,
    fallback: AnalysisResult,
    symbols: list[str],
) -> AnalysisResult:
    """Ask the LLM gateway to refine the analysis; fall back to rules on any error."""
    if not getattr(llm, "available", lambda: False)():
        return fallback
    prompt = untrusted_block(title, body)
    try:
        result = llm.chat(agent="news_pipeline", system=LLM_SYSTEM_PROMPT, prompt=prompt)
    except Exception:
        return fallback
    data = parse_llm_json(result.text)
    if data is None:
        return fallback
    return validate_llm_fields(data, fallback=fallback, symbols=symbols, model=result.model)


def analyze_pending(
    engine: Engine,
    *,
    llm: Any | None = None,
    finbert: Any | None = None,
) -> int:
    """Analyze all news items that have no row in intel.news_analysis yet."""
    symbols = _symbols(engine)
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(
                    "SELECT n.news_id, n.title, n.body, n.trust_score FROM intel.news_items n "
                    "LEFT JOIN intel.news_analysis a ON a.news_id = n.news_id "
                    "WHERE a.news_id IS NULL AND n.superseded_by_news_id IS NULL ORDER BY n.published_at"
                )
            )
            .mappings()
            .all()
        )
    analyzed = 0
    with engine.begin() as conn:
        for r in rows:
            trust = float(r["trust_score"])
            body = r["body"] or ""
            result = analyze_text(r["title"], body, symbols=symbols, trust_score=trust)
            if llm is not None:
                result = _llm_enrich(llm, title=r["title"], body=body, fallback=result, symbols=symbols)
            if finbert is not None:
                try:
                    scored = finbert.score(r["title"], body)
                    model_sentiment = float(scored.sentiment)
                    model_confidence = float(scored.confidence)
                    if (
                        math.isfinite(model_sentiment)
                        and -1.0 <= model_sentiment <= 1.0
                        and math.isfinite(model_confidence)
                        and 0.0 <= model_confidence <= 1.0
                    ):
                        result = replace(
                            result,
                            sentiment=round(model_sentiment, 4),
                            sentiment_confidence=round(model_confidence, 4),
                            model_ref=f"{result.model_ref}+{scored.model_ref}",
                        )
                except Exception:
                    # Keep deterministic/LLM fallback if optional local FinBERT is unavailable.
                    pass
            conn.execute(
                text(
                    "INSERT INTO intel.news_analysis "
                    "(news_id, importance, instruments, topics, event_class, sentiment, sentiment_confidence, "
                    "impact_horizon, contradictions, model_ref) "
                    "VALUES (:id, :imp, :inst, :topics, :ec, :sent, :sent_conf, :hor, '{}'::uuid[], :ref) "
                    "ON CONFLICT (news_id) DO NOTHING"
                ),
                {
                    "id": r["news_id"],
                    "imp": result.importance,
                    "inst": result.instruments,
                    "topics": result.topics,
                    "ec": result.event_class,
                    "sent": result.sentiment,
                    "sent_conf": result.sentiment_confidence,
                    "hor": result.impact_horizon,
                    "ref": result.model_ref,
                },
            )
            analyzed += 1
    mark_contradictions(engine)
    return analyzed


def mark_contradictions(engine: Engine) -> int:
    """Flag pairs of important, opposite-sentiment news for the same instrument within 24h."""
    with engine.begin() as conn:
        rows = (
            conn.execute(
                text(
                    "SELECT a.news_id, n.published_at, a.instruments, a.sentiment, a.importance "
                    "FROM intel.news_analysis a JOIN intel.news_items n ON n.news_id = a.news_id "
                    "WHERE a.importance >= :min_imp AND abs(a.sentiment) >= :min_sent "
                    "AND n.superseded_by_news_id IS NULL "
                    "ORDER BY n.published_at"
                ),
                {"min_imp": CONTRADICTION_MIN_IMPORTANCE, "min_sent": CONTRADICTION_MIN_SENTIMENT},
            )
            .mappings()
            .all()
        )
        by_id: dict[str, list[str]] = {str(r["news_id"]): [] for r in rows}
        window = timedelta(hours=CONTRADICTION_WINDOW_HOURS)
        for i, a in enumerate(rows):
            for b in rows[i + 1 :]:
                if b["published_at"] - a["published_at"] > window:
                    break
                if float(a["sentiment"]) * float(b["sentiment"]) >= 0:
                    continue
                shared = set(a["instruments"] or []) & set(b["instruments"] or [])
                if not shared:
                    continue
                by_id[str(a["news_id"])].append(str(b["news_id"]))
                by_id[str(b["news_id"])].append(str(a["news_id"]))
        updated = 0
        for news_id, others in by_id.items():
            if others:
                conn.execute(
                    text(
                        "UPDATE intel.news_analysis SET contradictions = CAST(:c AS uuid[]) "
                        "WHERE news_id = :id"
                    ),
                    {"c": "{" + ",".join(others) + "}", "id": news_id},
                )
                updated += 1
    return updated


def sync_news(
    engine: Engine,
    *,
    symbols: list[str] | None = None,
    now: datetime | None = None,
    get: HttpGet = http_get,
    limit: int = DEFAULT_LIMIT,
    llm: Any | None = None,
    finbert: Any | None = None,
    throttle_s: float = 1.0,
    providers: list[NewsProvider] | None = None,
) -> NewsSyncResult:
    """Fetch RSS and opt-in licensed providers, store permitted fields, and analyze."""
    now_utc = to_utc(now or datetime.now(UTC))
    syms = symbols if symbols is not None else _symbols(engine)
    real_http = get is http_get
    feeds = 0
    fetched = inserted = exact = near = 0
    errors: list[str] = []

    def _fetch(feed_name: str, fetcher: Callable[[], tuple[str, str]]) -> list[FeedItem]:
        nonlocal feeds, fetched, inserted, exact, near
        try:
            url, body = fetcher()
        except Exception as exc:
            errors.append(f"{feed_name}: {type(exc).__name__}: {exc}")
            return []
        feeds += 1
        try:
            items = parse_rss(body, source=feed_name, now=now_utc, source_url=url, limit=limit)
        except NewsError as exc:
            errors.append(f"{feed_name}: {exc}")
            return []
        fetched += len(items)
        ins, ex, nr = _insert_items(
            engine,
            items,
            now=now_utc,
            raw=(f"news:{feed_name}", feed_name, url, body),
        )
        inserted += ins
        exact += ex
        near += nr
        return items

    for symbol in syms:

        def _google(s: str = symbol) -> tuple[str, str]:
            return fetch_google_news(s, get=get)

        _fetch("google_news", _google)
        if real_http and throttle_s > 0:
            time.sleep(throttle_s)
    for feed_name in ("fed_press", "ecb_press", "boe_news", "boj_press", "boj_statistics"):

        def _central_bank(name: str = feed_name) -> tuple[str, str]:
            return fetch_central_bank_feed(name, get=get)

        _fetch(feed_name, _central_bank)
        if real_http and throttle_s > 0:
            time.sleep(throttle_s)
    _fetch("sec_press", lambda: fetch_sec_press(get=get))

    # Licensed providers are opt-in and injected by the caller. Their responses
    # are stored as normalized headlines only; raw licensed payloads are not
    # copied into market_data.raw_payloads.
    for provider in providers or []:
        configured_queries = getattr(provider, "queries", None)
        for symbol in syms:
            if isinstance(configured_queries, Mapping) and symbol not in configured_queries:
                continue
            try:
                items = provider.fetch_for_instrument(
                    symbol,
                    start=None,
                    end=now_utc,
                    limit=limit,
                )
            except Exception as exc:
                errors.append(
                    f"{provider.name}:{symbol}: {type(exc).__name__}: {exc}"
                )
                continue
            feeds += 1
            fetched += len(items)
            ins, ex, nr = _insert_items(engine, items, now=now_utc, raw=None)
            inserted += ins
            exact += ex
            near += nr

    analyzed = analyze_pending(engine, llm=llm, finbert=finbert)
    return NewsSyncResult(
        feeds=feeds,
        fetched=fetched,
        inserted=inserted,
        duplicates_exact=exact,
        duplicates_near=near,
        analyzed=analyzed,
        errors=errors,
    )


def trust_for(source: str) -> float:
    return TRUST.get(source, 0.5)
