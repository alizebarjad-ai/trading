"""Optional licensed news-provider adapters.

LSEG's maintained Data Library is used for Reuters headlines. Bloomberg is
normalized through an injected client because BLPAPI service/request schemas
depend on the specific Bloomberg product and entitlement; this module does not
guess a service name or request type.
"""

from __future__ import annotations

import importlib
import math
from importlib import import_module
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, tzinfo
from typing import Any, Protocol

from aat_news.rss import BODY_MAX, TITLE_MAX, FeedItem, clean_text


class NewsProviderError(RuntimeError):
    """Provider configuration, entitlement, or response error."""


class NewsProvider(Protocol):
    """A provider that returns normalized, point-in-time news for one instrument."""

    name: str

    def fetch_for_instrument(
        self, symbol: str, *, start: datetime | None, end: datetime, limit: int
    ) -> list[FeedItem]: ...


class BloombergNewsClient(Protocol):
    """Adapter contract implemented by a client using the user's entitled Bloomberg API."""

    def fetch_news(
        self, *, query: str, start: datetime | None, end: datetime, limit: int
    ) -> Iterable[Mapping[str, Any]]: ...


def _trust_score(value: float) -> float:
    score = float(value)
    if not math.isfinite(score) or not 0.0 <= score <= 1.0:
        raise ValueError("provider trust_score must be finite and in [0, 1]")
    return score


def _is_missing(value: Any) -> bool:
    return value is None or str(value).strip().lower() in {"", "nat", "nan", "none", "<na>"}


def _timestamp(value: Any, *, naive_timezone: tzinfo) -> datetime:
    if _is_missing(value):
        raise NewsProviderError("provider record has no usable publication timestamp")
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, str) and value.strip():
        raw = value.strip()
        if raw.endswith("Z"):
            raw = f"{raw[:-1]}+00:00"
        try:
            result = datetime.fromisoformat(raw)
        except ValueError as exc:
            raise NewsProviderError(f"invalid provider timestamp {value!r}") from exc
    else:
        raise NewsProviderError("provider record has no usable publication timestamp")
    if result.tzinfo is None:
        result = result.replace(tzinfo=naive_timezone)
    return result.astimezone(UTC)


def _records(response: Any) -> list[Mapping[str, Any]]:
    if isinstance(response, list):
        rows = response
    elif isinstance(response, tuple):
        rows = list(response)
    elif hasattr(response, "to_dict"):
        try:
            rows = response.to_dict(orient="records")
        except TypeError:
            rows = response.to_dict("records")
    else:
        raise NewsProviderError("provider headline response is not a record collection")
    if not isinstance(rows, list) or any(not isinstance(row, Mapping) for row in rows):
        raise NewsProviderError("provider headline response contains invalid records")
    return rows


class LSEGDataLibraryClient:
    """Lazy wrapper around the official lseg-data Python library.

    The library is optional and is imported only when this client is constructed.
    Configure its normal session file/credentials outside the repository.
    """

    def __init__(self, library: Any | None = None) -> None:
        resolved_library: Any = library
        if resolved_library is None:
            try:
                resolved_library = importlib.import_module("lseg.data")
            except ImportError as exc:
                raise NewsProviderError(
                    "LSEG Data Library is not installed; install the licensed lseg-data package"
                ) from exc
        self._library = resolved_library
        self._opened = False

    def _open(self) -> None:
        if not self._opened:
            self._library.open_session()
            self._opened = True

    def get_headlines(self, *, query: str, count: int, start: datetime | None, end: datetime) -> Any:
        self._open()
        return self._library.news.get_headlines(
            query=query,
            count=count,
            start=start.isoformat() if start is not None else None,
            end=end.isoformat(),
            order_by="newToOld",
        )

    def get_story(self, story_id: str) -> str:
        self._open()
        news = self._library.news
        story_format = getattr(getattr(news, "Format", None), "TEXT", None)
        if story_format is None:
            return str(news.get_story(story_id))
        return str(news.get_story(story_id, format=story_format))

    def close(self) -> None:
        if self._opened:
            self._library.close_session()
            self._opened = False


class LSEGNewsProvider:
    """Reuters/LSEG headline adapter using documented LSEG Data Library fields.

    Queries are mandatory and must be configured from the user's entitled RICs or
    News Monitor expressions. The Access-layer request is capped at 100 headlines.
    Full story text is never requested or persisted unless explicitly enabled.
    """

    name = "lseg"

    def __init__(
        self,
        client: Any,
        *,
        queries: Mapping[str, str],
        trust_score: float = 0.90,
        naive_timezone: tzinfo = UTC,
        include_story_text: bool = False,
        allow_story_text_storage: bool = False,
    ) -> None:
        if include_story_text and not allow_story_text_storage:
            raise ValueError("story text storage requires explicit license/retention authorization")
        self.client = client
        self.queries = {str(k): str(v).strip() for k, v in queries.items() if str(v).strip()}
        self.trust_score = _trust_score(trust_score)
        self.naive_timezone = naive_timezone
        self.include_story_text = include_story_text
        self.allow_story_text_storage = allow_story_text_storage

    def fetch_for_instrument(
        self, symbol: str, *, start: datetime | None, end: datetime, limit: int
    ) -> list[FeedItem]:
        query = self.queries.get(symbol)
        if not query:
            return []
        if limit < 1:
            raise ValueError("limit must be positive")
        response = self.client.get_headlines(
            query=query,
            count=min(limit, 100),
            start=start,
            end=end,
        )
        items: list[FeedItem] = []
        for record in _records(response):
            title = clean_text(str(record.get("headline") or ""), TITLE_MAX)
            story_id = str(record.get("storyId") or "").strip()
            if not title or not story_id:
                continue
            published_value = record.get("versionCreated")
            if _is_missing(published_value):
                published_value = record.get("firstCreated")
            published = _timestamp(published_value, naive_timezone=self.naive_timezone)
            if published > end.astimezone(UTC):
                continue
            source_code = str(record.get("sourceCode") or "")
            source = "reuters" if "RTRS" in source_code.upper() else "lseg"
            body = ""
            if self.include_story_text:
                body = clean_text(self.client.get_story(story_id), BODY_MAX)
            items.append(
                FeedItem(
                    source=source,
                    source_url=story_id,
                    title=title,
                    body=body,
                    published_at=published,
                    trust_score=self.trust_score,
                    provider_item_id=story_id,
                    provider_version=published.isoformat(),
                    language=(
                        str(record.get("language")) if not _is_missing(record.get("language")) else None
                    ),
                    content_type="story" if body else "headline",
                    provider_metadata={"source_code": source_code},
                )
            )
        items.sort(key=lambda item: item.published_at, reverse=True)
        return items[:limit]

    def close(self) -> None:
        close = getattr(self.client, "close", None)
        if callable(close):
            close()


class BloombergRequestBuilder(Protocol):
    """Build the request using the exact schema supplied for the entitled Bloomberg product."""

    def __call__(
        self,
        request: Any,
        *,
        query: str,
        start: datetime | None,
        end: datetime,
        limit: int,
    ) -> None: ...


class BloombergMessageParser(Protocol):
    """Extract normalized headline fields from a Bloomberg BLPAPI response message."""

    def __call__(self, message: Any) -> Iterable[Mapping[str, Any]]: ...


class BloombergBLPAPIClient:
    """Synchronous BLPAPI session wrapper with product-specific request/parser callbacks.

    service_name, request_type, request_builder and response_parser must come from
    the user's Bloomberg product documentation and entitlements. No service name,
    request name, or response element is guessed by AAT.
    """

    def __init__(
        self,
        *,
        host: str,
        port: int,
        service_name: str,
        request_type: str,
        request_builder: BloombergRequestBuilder,
        response_parser: BloombergMessageParser,
        timeout_ms: int = 10_000,
        blpapi_module: Any | None = None,
    ) -> None:
        if timeout_ms < 1:
            raise ValueError("timeout_ms must be positive")
        resolved_blpapi: Any = blpapi_module
        if resolved_blpapi is None:
            try:
                resolved_blpapi = importlib.import_module("blpapi")
            except ImportError as exc:
                raise NewsProviderError(
                    "Bloomberg BLPAPI SDK is not installed for this Python environment"
                ) from exc
        self._blpapi = resolved_blpapi
        self._request_type = request_type
        self._request_builder = request_builder
        self._response_parser = response_parser
        self._timeout_ms = timeout_ms
        options = self._blpapi.SessionOptions()
        options.setServerHost(host)
        options.setServerPort(port)
        self._session = self._blpapi.Session(options)
        if not self._session.start():
            raise NewsProviderError("Bloomberg BLPAPI session could not be started")
        if not self._session.openService(service_name):
            self._session.stop()
            raise NewsProviderError(f"Bloomberg BLPAPI service {service_name!r} could not be opened")
        self._service = self._session.getService(service_name)
        self._closed = False

    def fetch_news(
        self, *, query: str, start: datetime | None, end: datetime, limit: int
    ) -> list[Mapping[str, Any]]:
        if self._closed:
            raise NewsProviderError("Bloomberg BLPAPI client is closed")
        if limit < 1:
            raise ValueError("limit must be positive")
        request = self._service.createRequest(self._request_type)
        self._request_builder(request, query=query, start=start, end=end, limit=limit)
        self._session.sendRequest(request)
        records: list[Mapping[str, Any]] = []
        while True:
            event = self._session.nextEvent(self._timeout_ms)
            event_type = event.eventType()
            if event_type == self._blpapi.Event.TIMEOUT:
                raise NewsProviderError("Bloomberg BLPAPI request timed out")
            response_events = {
                getattr(self._blpapi.Event, "PARTIAL_RESPONSE", None),
                self._blpapi.Event.RESPONSE,
            }
            if event_type not in response_events:
                continue
            for message in event:
                records.extend(self._response_parser(message))
            if event_type == self._blpapi.Event.RESPONSE:
                break
        return records[:limit]

    def close(self) -> None:
        if not self._closed:
            self._session.stop()
            self._closed = True


class BloombergNewsProvider:
    """Normalize records returned by an authorized Bloomberg BLPAPI/news client.

    Bloomberg's service and request schema vary by licensed product. The caller
    must supply a client implementing BloombergNewsClient with the exact service
    configuration approved for that account; no guessed endpoint is used here.
    """

    name = "bloomberg"

    def __init__(
        self,
        client: BloombergNewsClient,
        *,
        queries: Mapping[str, str],
        trust_score: float = 0.90,
        naive_timezone: tzinfo = UTC,
        allow_story_text_storage: bool = False,
        headline_field: str = "headline",
        id_field: str = "story_id",
        published_field: str = "published_at",
        body_field: str = "body",
        url_field: str = "url",
        version_field: str = "version",
        language_field: str = "language",
        metadata_field: str = "metadata",
    ) -> None:
        self.client = client
        self.queries = {str(k): str(v).strip() for k, v in queries.items() if str(v).strip()}
        self.trust_score = _trust_score(trust_score)
        self.naive_timezone = naive_timezone
        self.allow_story_text_storage = allow_story_text_storage
        self.headline_field = headline_field
        self.id_field = id_field
        self.published_field = published_field
        self.body_field = body_field
        self.url_field = url_field
        self.version_field = version_field
        self.language_field = language_field
        self.metadata_field = metadata_field

    def fetch_for_instrument(
        self, symbol: str, *, start: datetime | None, end: datetime, limit: int
    ) -> list[FeedItem]:
        query = self.queries.get(symbol)
        if not query:
            return []
        if limit < 1:
            raise ValueError("limit must be positive")
        records = self.client.fetch_news(query=query, start=start, end=end, limit=limit)
        items: list[FeedItem] = []
        for record in records:
            title = clean_text(str(record.get(self.headline_field) or ""), TITLE_MAX)
            provider_id = str(record.get(self.id_field) or "").strip()
            if not title or not provider_id:
                continue
            published = _timestamp(record.get(self.published_field), naive_timezone=self.naive_timezone)
            if published > end.astimezone(UTC):
                continue
            body = (
                clean_text(str(record.get(self.body_field) or ""), BODY_MAX)
                if self.allow_story_text_storage
                else ""
            )
            source_url = str(record.get(self.url_field) or "").strip() or f"bloomberg://{provider_id}"
            items.append(
                FeedItem(
                    source="bloomberg",
                    source_url=source_url,
                    title=title,
                    body=body,
                    published_at=published,
                    trust_score=self.trust_score,
                    provider_item_id=provider_id,
                    provider_version=(
                        str(record.get(self.version_field))
                        if not _is_missing(record.get(self.version_field))
                        else None
                    ),
                    language=(
                        str(record.get(self.language_field))
                        if not _is_missing(record.get(self.language_field))
                        else None
                    ),
                    content_type="story" if body else "headline",
                    provider_metadata=(
                        {
                            str(key)[:80]: str(value)[:500]
                            for key, value in record[self.metadata_field].items()
                            if value is not None
                        }
                        if isinstance(record.get(self.metadata_field), Mapping)
                        else {}
                    ),
                )
            )
        items.sort(key=lambda item: item.published_at, reverse=True)
        return items[:limit]

    def close(self) -> None:
        close = getattr(self.client, "close", None)
        if callable(close):
            close()
