// Types mirror the public API contract (docs/03 §2.1, apps/api/src/aat_api/schemas.py).

export interface MarketOut {
  instruments: number;
  latest_bar_at: string | null;
}

export interface PortfolioCountsOut {
  total: number;
  active: number;
  by_status: Record<string, number>;
}

export interface OverviewOut {
  environment: string;
  as_of: string;
  markets: Record<string, MarketOut>;
  investors: number;
  portfolios: PortfolioCountsOut;
  active_strategies: number | null;
  open_positions: number | null;
  risk_status: Record<string, unknown> | null;
  unavailable: string[];
}

export function apiBaseUrl(): string {
  return (process.env.API_BASE_URL ?? "http://127.0.0.1:8000").replace(/\/$/, "");
}

export async function fetchOverview(): Promise<OverviewOut> {
  const res = await fetch(`${apiBaseUrl()}/api/v1/overview`, { cache: "no-store" });
  if (!res.ok) {
    throw new Error(`GET /api/v1/overview failed: ${res.status} ${res.statusText}`);
  }
  return (await res.json()) as OverviewOut;
}
