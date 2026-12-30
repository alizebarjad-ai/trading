# News Event Risk Layer

The EventRiskAgent consumes only macro_calendar releases already visible through
DataGateway.get_releases(as_of=...). The gateway requires both published_at and
received_at to be no later than the decision timestamp and excludes records marked
unusable for point-in-time use.

The agent classifies relevant upcoming events into Normal, Caution, Restricted,
and Blocked. Currency relevance is derived from the instrument's base/quote currency
or the event's country. Exact source timestamps use configurable minute windows.
Date-only events remain date-only: they can raise caution or restriction for the
calendar day, but never receive an invented intraday time.

This is an advisory intelligence output. execution_enforced is always false;
the agent does not close positions, create orders, or bypass Risk Kernel. Wiring an
approved event policy into entry gating belongs to the later strategy-integration
phase and requires asset-specific policy validation. Missing calendar data degrades
the agent rather than silently declaring the market safe.
