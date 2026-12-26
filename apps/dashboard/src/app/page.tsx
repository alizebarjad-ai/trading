import { fetchOverview, type OverviewOut } from "@/lib/overview";

export const dynamic = "force-dynamic";

const cardStyle = {
  background: "#171a21",
  border: "1px solid #262b36",
  borderRadius: 8,
  padding: 16,
  minWidth: 180,
} as const;

const muted = { color: "#9aa3b2", fontSize: 13 } as const;

function Value({ label, value }: { label: string; value: string | number | null }) {
  return (
    <div style={cardStyle}>
      <div style={muted}>{label}</div>
      <div style={{ fontSize: 24, marginTop: 6 }}>{value === null ? "not available" : value}</div>
    </div>
  );
}

function OverviewView({ data }: { data: OverviewOut }) {
  const markets = Object.entries(data.markets);
  return (
    <main style={{ maxWidth: 1000, margin: "0 auto", padding: 24 }}>
      <h1 style={{ fontSize: 22, marginBottom: 4 }}>AAT Command Center</h1>
      <p style={muted}>
        environment: {data.environment} · as of {data.as_of}
      </p>

      <section style={{ display: "flex", flexWrap: "wrap", gap: 12, marginTop: 20 }}>
        <Value label="Investors" value={data.investors} />
        <Value label="Portfolios (total)" value={data.portfolios.total} />
        <Value label="Portfolios (active)" value={data.portfolios.active} />
        <Value label="Active strategies" value={data.active_strategies} />
        <Value label="Open positions" value={data.open_positions} />
        <Value
          label="Risk status"
          value={data.risk_status === null ? null : JSON.stringify(data.risk_status)}
        />
      </section>

      <h2 style={{ fontSize: 17, marginTop: 28 }}>Markets</h2>
      {markets.length === 0 ? (
        <p style={muted}>No market data.</p>
      ) : (
        <table style={{ borderCollapse: "collapse", width: "100%", marginTop: 8 }}>
          <thead>
            <tr style={{ textAlign: "left" }}>
              <th style={{ padding: "8px 12px", borderBottom: "1px solid #262b36" }}>Asset class</th>
              <th style={{ padding: "8px 12px", borderBottom: "1px solid #262b36" }}>Instruments</th>
              <th style={{ padding: "8px 12px", borderBottom: "1px solid #262b36" }}>
                Latest bar (UTC)
              </th>
            </tr>
          </thead>
          <tbody>
            {markets.map(([assetClass, info]) => (
              <tr key={assetClass}>
                <td style={{ padding: "8px 12px", borderBottom: "1px solid #1e222b" }}>
                  {assetClass}
                </td>
                <td style={{ padding: "8px 12px", borderBottom: "1px solid #1e222b" }}>
                  {info.instruments}
                </td>
                <td style={{ padding: "8px 12px", borderBottom: "1px solid #1e222b" }}>
                  {info.latest_bar_at ?? "none"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {data.unavailable.length > 0 && (
        <p style={{ ...muted, marginTop: 20 }}>
          Not available in this phase (shown as null, never faked): {data.unavailable.join(", ")}
        </p>
      )}
    </main>
  );
}

export default async function Page() {
  let data: OverviewOut;
  try {
    data = await fetchOverview();
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    return (
      <main style={{ maxWidth: 1000, margin: "0 auto", padding: 24 }}>
        <h1 style={{ fontSize: 22 }}>AAT Command Center</h1>
        <div style={{ ...cardStyle, borderColor: "#7a2e2e", marginTop: 16 }}>
          <div style={muted}>API unavailable — no data is shown.</div>
          <div style={{ marginTop: 6 }}>{message}</div>
        </div>
      </main>
    );
  }
  return <OverviewView data={data} />;
}
