"use client";
import { useState } from "react";
import { CartesianGrid, Legend, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useApi } from "@/lib/api";
import { Badge, Empty, Panel, SkeletonRows } from "@/components/ui";
import { fmtPct, pctColor, timeAgo } from "@/lib/format";

const tooltipStyle = { background: "#121722", border: "1px solid #252D3D", borderRadius: 8, fontSize: 11 };
const NAME: Record<string, string> = {
  BTC: "Bitcoin", ETH: "Ethereum", SOL: "Solana", XRP: "XRP", ADA: "Cardano", AVAX: "Avalanche", XLM: "Stellar",
  HBAR: "Hedera", HYPE: "Hyperliquid", ONDO: "Ondo", QNT: "Quant", FET: "Fetch.ai", ZBCN: "Zebec Network",
};
// Backtest of the same rule, costs included. The 13-coin list was picked in Dec 2026, so its past is flattered by hindsight.
const GROUPS = [
  { id: "main", tab: "BTC + ETH", trend: "trend", hold: "hold", tests: [
    { when: "2023 to Dec 2026", rule: ["+29%", "29%"], hold: ["+20%", "68%"] },
  ], note: "" },
  { id: "all", tab: "13 coins", trend: "trend13", hold: "hold13", tests: [
    { when: "2023 to Dec 2026, the 10 older coins", rule: ["+31%", "53%"], hold: ["+16%", "81%"] },
    { when: "Jun 2025 to Dec 2026, all 13", rule: ["-9%", "37%"], hold: ["-36%", "66%"] },
  ], note: "These coins were picked by hand in Dec 2026, so their past looks better than it should. " },
];
const money = (v: number) => `$${Math.round(v).toLocaleString("en-US")}`;
const price = (v: number | null) =>
  v == null ? "no price" : v >= 1000 ? money(v) : `$${v >= 1 ? v.toFixed(2) : v.toPrecision(4)}`;
const dayLabel = (d: number) =>
  new Date(d * 1000).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });

export default function TrendPage() {
  const { data, loading, error } = useApi("/paper/trend", 60000);
  const accounts: any[] = data?.accounts || [];
  const [groupId, setGroupId] = useState("main");
  const group = GROUPS.find((g) => g.id === groupId)!;
  const trend = accounts.find((a) => a.key === group.trend);
  const hold = accounts.find((a) => a.key === group.hold);

  return (
    <div className="space-y-4">
      <div className="panel p-4 space-y-2">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-lg font-extrabold">Coin trends</h1>
          <Badge kind="cyan">virtual funds</Badge>
          {data?.status?.ok === false && <Badge kind="amber">prices unavailable, not trading</Badge>}
        </div>
        <p className="text-xs text-dim max-w-3xl">
          Owns each coin only while its price is trending up, and holds cash otherwise. It decides once a day, after
          midnight UTC, so weeks without a trade are normal. The second account just buys and holds, for comparison.
        </p>
        <div className="flex gap-2 pt-1" role="group" aria-label="Accounts">
          {GROUPS.map((g) => (
            <button key={g.id} onClick={() => setGroupId(g.id)} aria-pressed={g.id === groupId}
                    className={`btn ${g.id === groupId ? "!border-cyanx/60 !text-cyanx" : ""}`}>{g.tab}</button>
          ))}
        </div>
      </div>

      {loading && !data ? <SkeletonRows /> : !trend ? (
        <Empty text={error ? "Could not load the trend account." : "The account starts as soon as the first prices arrive."} />
      ) : (
        <>
          <div className="grid sm:grid-cols-2 gap-4">
            {[trend, hold].filter(Boolean).map((a) => <AccountCard key={a.key} a={a} />)}
          </div>

          <Panel title="What the rule says now"
                 right={<span className="text-2xs text-dim">based on the {dayLabel(trend.decided_day)} close</span>}>
            <div className="grid md:grid-cols-2 gap-x-8 gap-y-3 p-4 items-start">
              {trend.coins.map((c: any) => <Coin key={c.coin} c={c} open={group.id === "main"} />)}
            </div>
          </Panel>

          <Panel title="Account value">
            <Curve trend={trend} hold={hold} />
          </Panel>

          <Panel title="Trades" right={<span className="text-2xs text-dim">trend account · costs included</span>}>
            {trend.trades.length ? trend.trades.map((t: any) => (
              <div key={t.id} className="flex items-center gap-3 px-4 py-2.5 border-t border-line/40 first:border-t-0 text-sm">
                <Badge kind={t.side === "BUY" ? "green" : "red"}>{t.side}</Badge>
                <div className="min-w-0 flex-1">
                  <div className="font-bold">{NAME[t.coin] || t.coin} <span className="num">{money(t.usd)}</span></div>
                  <div className="text-2xs text-dim">{t.reason}</div>
                </div>
                <div className="text-right text-2xs text-dim num">at {price(t.price)}<br />{timeAgo(t.ts)}</div>
              </div>
            )) : <Empty text="No trades yet. The rule is waiting for an uptrend." />}
          </Panel>

          <Panel title="What the backtest showed"
                 right={<span className="text-2xs text-dim">costs included</span>}>
            <div className="p-4 space-y-3">
              <table className="w-full text-sm max-w-xl">
                <thead>
                  <tr className="text-left text-2xs text-dim">
                    <th className="py-1">Account</th><th className="text-right">Per year</th><th className="text-right">Worst drop</th>
                  </tr>
                </thead>
                <tbody className="num">
                  {group.tests.flatMap((t) => [
                    <tr key={t.when}><td colSpan={3} className="pt-2 pb-1 text-2xs text-dim">{t.when}</td></tr>,
                    <tr key={`${t.when} rule`} className="border-t border-line/40"><td className="py-1.5">Trend rule</td><td className="text-right">{t.rule[0]}</td><td className="text-right">{t.rule[1]}</td></tr>,
                    <tr key={`${t.when} hold`} className="border-t border-line/40"><td className="py-1.5">Just hold</td><td className="text-right">{t.hold[0]}</td><td className="text-right">{t.hold[1]}</td></tr>,
                  ])}
                </tbody>
              </table>
              <p className="text-xs text-dim max-w-3xl">
                {group.note}The smaller drops held up in most checks. Earning more than holding is not proven and could be luck, and the
                rule usually lags in strong years. Past results do not predict future ones. Research only, not financial advice.
              </p>
            </div>
          </Panel>
        </>
      )}
    </div>
  );
}

function AccountCard({ a }: { a: any }) {
  return (
    <div className="panel p-4">
      <div className="text-xs text-dim">{a.label}</div>
      <div className="flex items-baseline gap-3 mt-1">
        <span className="num text-2xl font-extrabold">{money(a.equity)}</span>
        <span className={`num text-sm font-bold ${pctColor(a.return_pct)}`}>{fmtPct(a.return_pct)}</span>
      </div>
      <div className="text-xs text-dim num mt-2">
        {money(a.cash)} in cash · worst drop {a.worst_drop_pct.toFixed(1)}% · started {dayLabel(a.created_ts)}
      </div>
    </div>
  );
}

function Coin({ c, open }: { c: any; open: boolean }) {
  const checks: any[] = c.checks || [];
  const up = checks.filter((k) => k.up).length;
  return (
    <details open={open} className="group">
      <summary className="cursor-pointer list-none">
        <div className="flex items-baseline justify-between gap-3">
          <div className="font-bold">{NAME[c.coin] || c.coin} <span className="num text-xs text-dim font-normal">{price(c.price)}</span></div>
          <div className="text-sm">{c.value > 0 ? <span className="num">{money(c.value)} held</span> : "All cash"}</div>
        </div>
        <div className="text-2xs text-dim">
          {checks.length ? `${up} of ${checks.length} checks are up` : "waiting for prices"}
          {c.stale && checks.length > 0 && <span className="text-amberx"> · price out of date</span>}
          <span className="text-cyanx group-open:hidden"> · show checks</span>
        </div>
      </summary>
      <ul className="space-y-1 mt-1.5">
        {checks.map((k) => (
          <li key={k.label} className="text-xs flex gap-2">
            <span className={`w-9 font-semibold ${k.up ? "text-greenx" : "text-dim"}`}>{k.up ? "Up" : "Down"}</span>
            <span className="text-ink/80">{k.label}</span>
          </li>
        ))}
      </ul>
    </details>
  );
}

function Curve({ trend, hold }: { trend: any; hold: any }) {
  const held = new Map<number, number>((hold?.curve || []).map((p: any) => [p.day, p.equity]));
  const rows = trend.curve.map((p: any) => ({ day: dayLabel(p.day), trend: p.equity, hold: held.get(p.day) }));
  if (rows.length < 2) return <Empty text="The chart starts tomorrow, once there are two days to compare." />;
  return (
    <div className="h-[260px] p-3">
      <ResponsiveContainer>
        <LineChart data={rows}>
          <CartesianGrid stroke="#141B27" vertical={false} />
          <XAxis dataKey="day" stroke="#3B4A61" tickLine={false} axisLine={false} minTickGap={32} />
          <YAxis stroke="#3B4A61" tickLine={false} axisLine={false} width={64} domain={["auto", "auto"]}
                 tickFormatter={(v) => money(v)} />
          <Tooltip contentStyle={tooltipStyle} formatter={(v: any, n: any) => [money(v), n]} />
          <Legend wrapperStyle={{ fontSize: 11 }} />
          <ReferenceLine y={trend.starting_cash} stroke="#3B4A61" strokeDasharray="4 4" />
          <Line type="monotone" dataKey="trend" name="Trend rule" stroke="#22D3EE" strokeWidth={2} dot={false} />
          <Line type="monotone" dataKey="hold" name="Just hold" stroke="#FBBF24" strokeWidth={2} dot={false} />
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}
