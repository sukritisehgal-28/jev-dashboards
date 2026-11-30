"use client";

import { useEffect, useState } from "react";

import { ChartCard } from "@/components/ChartCard";
import { api, type TelemetrySummary, usd } from "@/lib/api";

const ms = (v: number | null) => (v === null ? "-" : `${Math.round(v)} ms`);
const pct = (v: number | null) => (v === null ? "-" : `${(v * 100).toFixed(0)}%`);

function Stat({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div className="rounded-xl border border-line bg-card px-4 py-3">
      <div className="text-xs text-muted">{label}</div>
      <div className="mt-0.5 text-2xl font-semibold">{value}</div>
      {note && <div className="text-xs text-muted">{note}</div>}
    </div>
  );
}

export default function TelemetryPage() {
  const [t, setT] = useState<TelemetrySummary | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const load = () => api.telemetry().then(setT).catch((e) => setError((e as Error).message));
    load();
    const id = setInterval(load, 15_000);
    return () => clearInterval(id);
  }, []);

  if (error) return <p className="rounded-lg border border-warn bg-warn-bg px-3 py-2 text-sm">{error}</p>;
  if (!t) return <p className="text-muted">Loading…</p>;

  const datasets = Object.values(t.datasets).reduce((a, b) => a + b, 0);
  return (
    <div className="space-y-6">
      <section>
        <h1 className="text-2xl font-semibold">Telemetry</h1>
        <p className="mt-1 text-sm text-muted">
          How the decision layer behaves in use: calls, speed, cost, confidence and how often you overrule it. Stored only on
          this machine; it records decisions and timings, never your data values or column names.
          {t.since && <> Since {new Date(t.since).toLocaleString()}.</>}
        </p>
      </section>

      <section className="grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-6">
        <Stat label="Jev calls" value={t.jev.calls.toLocaleString()} note={`${t.jev.real_calls} real · ${t.jev.mock_calls} mock`} />
        <Stat label="Jev cost" value={usd(t.jev.cost_usd)} note={`${t.jev.input_tokens.toLocaleString()} input tokens`} />
        <Stat label="Jev latency p50 / p95" value={ms(t.jev.latency_p50_ms)} note={`p95 ${ms(t.jev.latency_p95_ms)}`} />
        <Stat label="Datasets" value={String(datasets)} note={Object.entries(t.datasets).map(([k, v]) => `${v} ${k}`).join(" · ")} />
        <Stat label="Dashboard build p50" value={ms(t.spec.p50_ms)} note={`${t.spec.builds} builds · ${t.spec.live_refreshes} live`} />
        <Stat label="API requests" value={t.requests.count.toLocaleString()} note={`${t.requests.errors} errors`} />
      </section>

      <section className="grid gap-3 lg:grid-cols-2">
        <ChartCard
          chart={{
            id: "conf",
            kind: "bar",
            title: "type decisions by confidence",
            format: "number",
            points: t.decisions.type_confidence.map((b) => ({ x: b.bin, y: b.count })),
          }}
        />
        <ChartCard
          chart={{
            id: "per-day",
            kind: "bar",
            title: "Jev calls by day",
            format: "number",
            points: t.jev.per_day.map((d) => ({ x: d.day, y: d.calls })),
          }}
        />
      </section>

      <section className="grid gap-3 lg:grid-cols-3">
        <div className="rounded-xl border border-line bg-card p-4">
          <h3 className="text-sm font-medium text-muted">Confidence</h3>
          <p className="mt-2 text-sm">
            <b>{pct(t.decisions.low_confidence_share)}</b> of {t.decisions.columns} column-type decisions were below 0.8 confidence.
          </p>
          <p className="mt-2 text-sm">
            <b>{t.decisions.unit_unsure}</b> of {t.decisions.unit_questions} cents questions were unsure (0.2 to 0.8) and asked you
            to confirm.
          </p>
        </div>
        <div className="rounded-xl border border-line bg-card p-4">
          <h3 className="text-sm font-medium text-muted">Your overrides</h3>
          <p className="mt-2 text-sm">
            <b>{t.overrides.count}</b> answers given · agreed with Jev&apos;s leaning <b>{pct(t.overrides.agreement_rate)}</b> of the time.
          </p>
          <ul className="mt-2 space-y-1 text-xs text-muted">
            {t.overrides.recent.map((o) => (
              <li key={o.ts}>
                p(cents) {o.p.toFixed(2)} → you said {o.user_divide ? "cents" : "not cents"}{" "}
                <span className={o.agreed ? "text-good" : "text-warn"}>{o.agreed ? "agreed" : "overruled"}</span>
              </li>
            ))}
          </ul>
        </div>
        <div className="rounded-xl border border-line bg-card p-4">
          <h3 className="text-sm font-medium text-muted">Types decided</h3>
          <ul className="mt-2 grid grid-cols-2 gap-x-4 text-sm">
            {t.decisions.types.map((x) => (
              <li key={x.type} className="flex justify-between">
                <span>{x.type}</span>
                <span className="text-muted">{x.count}</span>
              </li>
            ))}
          </ul>
        </div>
      </section>

      <section>
        <h2 className="mb-2 text-sm font-medium text-muted">API routes</h2>
        <div className="overflow-x-auto rounded-xl border border-line bg-card">
          <table className="w-full text-left text-sm">
            <thead className="text-xs text-muted">
              <tr className="border-b border-line">
                {["route", "requests", "p50", "p95"].map((h) => (
                  <th key={h} className="px-3 py-2 font-medium">
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {t.requests.routes.map((r) => (
                <tr key={r.route} className="border-b border-line last:border-0">
                  <td className="px-3 py-2 font-mono text-xs">{r.route}</td>
                  <td className="px-3 py-2">{r.count}</td>
                  <td className="px-3 py-2 text-muted">{ms(r.p50_ms)}</td>
                  <td className="px-3 py-2 text-muted">{ms(r.p95_ms)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
