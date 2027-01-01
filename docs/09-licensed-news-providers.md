# Licensed News Providers: LSEG/Reuters and Bloomberg

This integration is opt-in. It adds provider code and fixtures only; it does not
run a provider request, retrieve new news, or modify any database during
development or CI.

## LSEG Data Library / Reuters

Use the maintained **LSEG Data Library for Python** package (`lseg-data`),
not the deprecated Eikon Data API. The adapter uses the documented
`lseg.data` session and `ld.news.get_headlines` interface.

The normalizer reads the documented headline fields:

- `headline`
- `storyId`
- `sourceCode`
- `versionCreated` (fallback: `firstCreated`)

A source code containing `NS:RTRS` is recorded as Reuters. The story ID is retained in `provider_item_id` and as a URI in `source_url`;
it is not treated as a public HTTP URL. Provider version, language, content
type and safe metadata are persisted separately.
The Access-layer request is capped at 100 headlines per symbol/query. The
Access-layer method does not expose cursor pagination; deeper retrieval must
use the documented Content-layer pagination interface in a later extension.

Configure exact News Monitor expressions/RICs for the instruments actually
entitled to the account. AAT deliberately does not guess RICs for Forexer FX,
gold or crypto.

Example local environment configuration (illustrative query only):

```dotenv
AAT_LSEG_NEWS_ENABLED=1
AAT_LSEG_NEWS_QUERIES_JSON={"EUR-USD":"<account-approved EUR RIC or News Monitor expression>","GBP-USD":"<account-approved GBP RIC or News Monitor expression>"}
AAT_LSEG_NEWS_TRUST_SCORE=0.90
```

The LSEG Data Library must be installed in the runtime environment and its
normal session configuration/credentials must be available to that process.
The adapter opens and closes its own session. Credentials and configuration
files must remain outside Git.

## Bloomberg BLPAPI

Bloomberg's official API Library provides the BLPAPI SDK. The service and
request schema depend on the exact Bloomberg product (Desktop API, Server API,
B-PIPE or another entitled product). AAT therefore does not hard-code a
presumed `//blp/news` service or a guessed request name.

The repository provides:

- `BloombergBLPAPIClient`: session lifecycle, service opening, request dispatch,
  response event handling and timeout behavior.
- `BloombergNewsProvider`: normalized headline mapping and point-in-time
  publication-time checks.
- Explicit `request_builder` and `response_parser` callbacks so the local
  client factory can use the service schema supplied for the user's actual
  Bloomberg entitlement.

Configure the local factory and exact queries:

```dotenv
AAT_BLOOMBERG_NEWS_ENABLED=1
AAT_BLOOMBERG_NEWS_CLIENT_FACTORY=aat_private.bloomberg_news:build_client
AAT_BLOOMBERG_NEWS_QUERIES_JSON={"XAU-USD":"<account-approved gold news query>","EUR-USD":"<account-approved EUR query>"}
AAT_BLOOMBERG_NEWS_TRUST_SCORE=0.90
```

The factory must return a client implementing `fetch_news(query, start, end,
limit)`. It may construct `BloombergBLPAPIClient` using the exact service name,
request type, request builder and response parser from the entitled product
documentation. Do not commit the factory, credentials, private service schema,
or entitlements to this repository.

## Retention and content handling

- Both providers are disabled unless their explicit `*_ENABLED` flag is true.
- Headline-only metadata is the default. Licensed raw responses are never copied
  into `market_data.raw_payloads`.
- LSEG story text requires both `AAT_LSEG_NEWS_FETCH_STORIES=1` and
  `AAT_LSEG_NEWS_ALLOW_STORY_STORAGE=1`.
- Bloomberg body text is ignored unless
  `AAT_BLOOMBERG_NEWS_ALLOW_STORY_STORAGE=1`.
- Story-text storage flags must only be enabled when the user's specific
  contract/entitlement permits local retention and model processing. Personal
  use does not by itself override provider license terms.
- Provider timestamps are normalized to UTC. Naive LSEG timestamps are treated
  as UTC by default; change the adapter's configured timezone only when the
  provider/account documentation establishes a different timezone.
- Trust scores are configurable source-quality priors, not model probabilities
  and not guarantees of correctness.

## Verification boundary

Unit tests use fake LSEG and Bloomberg clients. Integration tests use synthetic
provider records and verify that licensed raw payloads are not persisted.
No live session, credential, entitlement, data coverage, retention right or
provider availability is certified by CI. Live connectivity and any decision
to retrieve additional data remain deferred until the coding phases are
complete.
