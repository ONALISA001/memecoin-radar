"use client";
/* v4 Paper Trader UI (§11–§19, §26–§28, §32). Every surface is labeled
   PAPER/SIMULATION — execution is virtual accounting over live market data. */
import Link from "next/link";
import { useState } from "react";
import { reportError, apiPost, useApi } from "@/lib/api";
import { Badge, Panel } from "@/components/ui";

/* ------------------------------------------------------------- helpers */
export function fmtUtc(ts?: number | null): string {
  if (!ts) return "—";
  const d = new Date(ts * 1000);
  const p = (n: number, l = 2) => String(n).padStart(l, "0");
  return `${d.getUTCFullYear()}-${p(d.getUTCMonth() + 1)}-${p(d.getUTCDate())} ` +
         `${p(d.getUTCHours())}:${p(d.getUTCMinutes())}:${p(d.getUTCSeconds())} UTC`;
}
export function holdStr(secs?: number | null): string {
  if (secs == null) return "—";
  if (secs < 3600) return `${Math.max(1, Math.round(secs / 60))}m`;
  if (secs < 86400) return `${Math.floor(secs / 3600)}h ${Math.floor((secs % 3600) / 60)}m`;
  return `${Math.floor(secs / 86400)}d ${Math.floor((secs % 86400) / 3600)}h`;
}
export const usd = (v?: number | null, digits = 2): string =>
  v == null ? "—" : `${v < 0 ? "-" : ""}$${Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;
export const px = (v?: number | null): string =>
  v == null ? "—" : `$${v >= 0.01 ? v.toFixed(4) : Number(v.toPrecision(4)).toString()}`;
export const pnlCls = (v?: number | null) => v == null ? "text-dim" : v >= 0 ? "text-greenx" : "text-redx";
export const pnlSign = (v?: number | null) => (v == null ? "—" : `${v >= 0 ? "+" : ""}$${v.toFixed(2)}`);

export function SimStrip({ compact }: { compact?: boolean }) {
  return (
    <div className="flex items-center gap-2 flex-wrap rounded-md border border-amberx/40 bg-amberx/10 px-3 py-1.5">
      <span className="text-xs font-black tracking-widest text-amberx">AI PAPER TRADER · LIVE SIMULATION</span>
      <span className="text-2xs text-amberx/80">
        {compact ? "Virtual funds — no real transactions."
          : "Market data is live; execution is virtual. No wallet, no keys, no real orders — nothing here touches real funds."}
      </span>
    </div>
  );
}

export function StatTile({ label, value, sub, cls }: { label: string; value: React.ReactNode; sub?: string; cls?: string }) {
  return (
    <div className="rounded-md bg-line/15 border border-line/50 px-3 py-2">
      <div className="text-2xs font-bold tracking-wider text-dim uppercase">{label}</div>
      <div className={`num text-lg font-bold mt-0.5 ${cls || "text-ink"}`}>{value}</div>
      {sub && <div className="text-2xs text-dim mt-0.5 truncate">{sub}</div>}
    </div>
  );
}

/* ------------------------------------------------------------- equity curve */
export function EquityCurve({ points, base, h = 120 }: { points: { ts: number; equity: number; drawdown_pct?: number }[]; base: number; h?: number }) {
  if (!points || points.length < 2)
    return <div className="h-24 flex items-center justify-center text-dim text-xs">Collecting equity history — curve appears after the first ticks.</div>;
  const W = 640;
  const ys = points.map((p) => p.equity);
  const min = Math.min(...ys, base) * 0.998, max = Math.max(...ys, base) * 1.002;
  const xs = points.map((p) => p.ts);
  const xmin = Math.min(...xs), xmax = Math.max(...xs) || xmin + 1;
  const X = (t: number) => ((t - xmin) / (xmax - xmin)) * W;
  const Y = (v: number) => h - ((v - min) / (max - min)) * h;
  const path = points.map((p, i) => `${i ? "L" : "M"}${X(p.ts).toFixed(1)},${Y(p.equity).toFixed(1)}`).join(" ");
  const dd = points.map((p, i) => `${i ? "L" : "M"}${X(p.ts).toFixed(1)},${(h - ((p.drawdown_pct || 0) / Math.max(...points.map(q => q.drawdown_pct || 0), 1)) * h * 0.35).toFixed(1)}`).join(" ");
  const last = points[points.length - 1];
  const up = last.equity >= base;
  return (
    <svg viewBox={`0 0 ${W} ${h}`} className="w-full" style={{ height: h }}>
      <path d={`${path} L${W},${h} L0,${h} Z`} fill={up ? "#34D39918" : "#F8717118"} />
      <path d={path} fill="none" stroke={up ? "#34D399" : "#F87171"} strokeWidth="1.8" />
      <path d={dd} fill="none" stroke="#F59E0B66" strokeWidth="1" strokeDasharray="3 3" />
      <line x1="0" x2={W} y1={Y(base)} y2={Y(base)} stroke="#6B7A9055" strokeDasharray="4 4" />
      <text x={W - 5} y={Y(last.equity) - 5} textAnchor="end" fontSize="11"
            className="num" fill={up ? "#34D399" : "#F87171"}>
        {usd(last.equity)}
      </text>
      <text x="5" y={Y(base) - 4} fontSize="9" fill="#6B7A90">start {usd(base, 0)}</text>
      <text x="5" y="h - 4" fontSize="8.5" fill="#F59E0B">--- drawdown</text>
    </svg>
  );
}

/* ------------------------------------------------------------- positions (§12) */
export function PositionsTable({ items, onClosed }: { items: any[]; onClosed?: () => void }) {
  const [busy, setBusy] = useState<number | null>(null);
  if (!items?.length)
    return <div className="p-4 text-dim text-xs">No open positions — the AI opens one when a signal passes the risk engine.</div>;
  const close = async (id: number) => {
    setBusy(id);
    try { await apiPost(`/paper/trades/${id}/close`); onClosed?.(); } catch (e) { reportError(e); } finally { setBusy(null); }
  };
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-xs">
        <thead>
          <tr className="text-2xs text-dim uppercase tracking-wider border-b border-line/60">
            <th className="text-left py-1.5 pl-3">Token</th><th className="text-right">Entry</th>
            <th className="text-right">Current</th><th className="text-right">Size</th>
            <th className="text-right">P&amp;L</th><th className="text-right">Conf</th>
            <th className="text-right">Stop</th><th className="text-right">Target</th>
            <th className="text-right">Hold</th><th></th>
          </tr>
        </thead>
        <tbody>
          {items.map((p) => (
            <tr key={p.id} className="border-b border-line/30 last:border-0 hover:bg-panel2/50">
              <td className="py-2 pl-3">
                <Link href={`/paper/trades/${p.id}`} className="font-bold text-cyanx hover:underline">${p.symbol}</Link>
              </td>
              <td className="num text-right">{px(p.entry_price)}</td>
              <td className="num text-right">{px(p.current_price)}</td>
              <td className="num text-right">{usd(p.size_usd, 0)}</td>
              <td className={`num text-right font-bold ${pnlCls(p.unrealized)}`}>
                {pnlSign(p.unrealized)} <span className="text-2xs font-normal">({p.unrealized_pct >= 0 ? "+" : ""}{p.unrealized_pct}%)</span>
              </td>
              <td className="num text-right">{Math.round(p.ai_confidence ?? 0)}%</td>
              <td className="num text-right text-redx/80">{px(p.stop_price)}</td>
              <td className="num text-right text-greenx/80">{px(p.target_price)}</td>
              <td className="num text-right">{holdStr(p.hold_secs)}</td>
              <td className="text-right pr-2">
                <button disabled={busy === p.id} onClick={() => close(p.id)}
                        className="pill-mini hover:!text-redx" title="Close at market (simulated)">
                  {busy === p.id ? "…" : "close"}
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/* ------------------------------------------------------------- trade rows */
export function TradesTable({ items, showStop }: { items: any[]; showStop?: boolean }) {
  if (!items?.length)
    return <div className="p-4 text-dim text-xs">No trades yet — closed trades appear here with full accounting.</div>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-xs">
        <thead>
          <tr className="text-2xs text-dim uppercase tracking-wider border-b border-line/60">
            <th className="text-left py-1.5 pl-3">#</th><th className="text-left">Token</th>
            <th className="text-left">Entry (UTC)</th><th className="text-right">Entry</th>
            <th className="text-right">Exit</th><th className="text-right">Conf</th>
            <th className="text-right">P&amp;L</th><th className="text-left pl-2">Exit reason</th>
            <th className="text-right pr-3">Hold</th>
          </tr>
        </thead>
        <tbody>
          {items.map((t) => (
            <tr key={t.id} className="border-b border-line/30 last:border-0 hover:bg-panel2/50">
              <td className="py-1.5 pl-3 text-dim num">{t.id}</td>
              <td><Link href={`/paper/trades/${t.id}`} className="font-bold text-cyanx hover:underline">${t.symbol}</Link></td>
              <td className="text-dim text-2xs">{fmtUtc(t.entry_ts)}</td>
              <td className="num text-right">{px(t.entry_price)}</td>
              <td className="num text-right">{t.exit_price ? px(t.exit_price) : <Badge kind="green">open</Badge>}</td>
              <td className="num text-right">{Math.round(t.ai_confidence ?? 0)}%</td>
              <td className={`num text-right font-bold ${pnlCls(t.realized_pnl)}`}>
                {t.realized_pnl != null ? `${pnlSign(t.realized_pnl)} (${t.pnl_pct >= 0 ? "+" : ""}${t.pnl_pct}%)` : "—"}
              </td>
              <td className="pl-2 text-dim">{t.exit_reason?.replace(/_/g, " ") ?? "—"}</td>
              <td className="num text-right pr-3">{holdStr(t.hold_secs)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/* ------------------------------------------------------------- time helpers */
const p2 = (n: number) => String(n).padStart(2, "0");
export function utcClock(ts: number, secs = true): string {
  const d = new Date(ts * 1000);
  return `${p2(d.getUTCHours())}:${p2(d.getUTCMinutes())}${secs ? `:${p2(d.getUTCSeconds())}` : ""}`;
}
export function ago(ts: number): string {
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 45) return "just now";
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
}
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
function utcDay(ts: number): string {
  const d = new Date(ts * 1000);
  const key = (x: Date) => `${x.getUTCFullYear()}-${x.getUTCMonth()}-${x.getUTCDate()}`;
  const now = new Date();
  const yest = new Date(Date.now() - 86400000);
  const label = `${MONTHS[d.getUTCMonth()]} ${d.getUTCDate()}`;
  if (key(d) === key(now)) return `Today · ${label}`;
  if (key(d) === key(yest)) return `Yesterday · ${label}`;
  return label;
}
/** Events titles start with an emoji; the kind pill already says what the event is. */
const stripLead = (t?: string) => (t || "").replace(/^[^\p{L}\p{N}$]+/u, "");
const humanKind = (k?: string | null) => (k || "").replace(/_/g, " ");
const tokenHref = (address?: string | null) => (address ? `/token/${address}` : null);

/* ------------------------------------------------------------- timeline (§14) */
const KIND_COLORS: Record<string, string> = {
  BUY: "#34D399", SELL: "#F87171", PROFIT: "#4ADE80", LOSS: "#F43F5E",
  SIGNAL: "#38BDF8", RISK: "#F59E0B", POSITION: "#A78BFA", SYSTEM: "#64748B",
};
const TL_KINDS = ["SIGNAL", "RISK", "BUY", "SELL", "POSITION", "PROFIT", "LOSS", "SYSTEM"];
const TRADE_KINDS = ["BUY", "SELL", "POSITION", "PROFIT", "LOSS"];

/** The one reason a rejection is filed under: the coin's own failure if it had one. */
function mainReason(e: any): string {
  const f: any[] = e.failed || [];
  return (f.find((x) => !x.capacity) || f[0])?.label || "other";
}
function reasonSummary(evs: any[]): string {
  const n: Record<string, number> = {};
  for (const e of evs) n[mainReason(e)] = (n[mainReason(e)] || 0) + 1;
  return Object.entries(n).sort((a, b) => b[1] - a[1]).map(([r, c]) => `${c} ${r}`).join(", ");
}

type TlRow = { type: "day"; key: string; label: string }
  | { type: "event"; key: string; e: any }
  | { type: "rejections"; key: string; ts: number; evs: any[] };

function buildRows(items: any[]): TlRow[] {
  const rows: TlRow[] = [];
  let day = "";
  for (let i = 0; i < items.length; i++) {
    const e = items[i];
    const d = utcDay(e.ts);
    if (d !== day) { rows.push({ type: "day", key: `d${d}`, label: d }); day = d; }
    if (e.kind === "RISK") {
      const evs = [e];
      while (i + 1 < items.length && items[i + 1].kind === "RISK" && items[i + 1].ts === e.ts) evs.push(items[++i]);
      if (evs.length > 1) { rows.push({ type: "rejections", key: `r${e.id}`, ts: e.ts, evs }); continue; }
    }
    rows.push({ type: "event", key: `e${e.id}`, e });
  }
  return rows;
}

function KindPill({ kind }: { kind: string }) {
  return (
    <span className="pill-mini ml-auto shrink-0" style={{ color: KIND_COLORS[kind], borderColor: KIND_COLORS[kind] + "55" }}>
      {kind}
    </span>
  );
}

function TimelineEvent({ e, nested }: { e: any; nested?: boolean }) {
  const href = e.position_id ? `/paper/trades/${e.position_id}` : tokenHref(e.address);
  const isRisk = e.kind === "RISK" && e.failed;
  const title = isRisk ? <>Rejected <span className="text-cyanx">${e.symbol}</span></> : stripLead(e.title);
  const detail = isRisk
    ? `${humanKind(e.signal_kind)} · failed: ${(e.failed as any[]).map((f) => f.detail).join("; ")}`
    : e.detail;
  return (
    <div className={`flex gap-3 py-1.5 border-b border-line/30 last:border-0 items-baseline ${nested ? "pl-[84px] pr-3 bg-panel2/40" : "px-3"}`}>
      {!nested && <span className="text-2xs text-dim num shrink-0 w-[60px]" title={fmtUtc(e.ts)}>{utcClock(e.ts)}</span>}
      <div className="min-w-0">
        {href
          ? <Link href={href} className="text-xs font-bold text-ink/85 hover:text-cyanx block truncate">{title}</Link>
          : <div className="text-xs font-bold text-ink/85 truncate">{title}</div>}
        <div className="text-2xs text-dim leading-snug line-clamp-2">{detail}</div>
      </div>
      {!nested && <KindPill kind={e.kind} />}
    </div>
  );
}

export function TradeTimeline({ limit = 40 }: { limit?: number }) {
  const [kinds, setKinds] = useState<Set<string>>(new Set());     // empty = all
  const [open, setOpen] = useState<Set<string>>(new Set());
  const q = kinds.size ? `&kinds=${[...kinds].join(",")}` : "";
  const { data } = useApi(`/paper/timeline?limit=${limit}${q}`, 12000);
  const items: any[] = data?.items || [];
  const counts: Record<string, number> = data?.counts_24h || {};
  const rows = buildRows(items);
  const tradesOnly = kinds.size === TRADE_KINDS.length && TRADE_KINDS.every((k) => kinds.has(k));
  const toggle = (k: string) => { const n = new Set(kinds); n.has(k) ? n.delete(k) : n.add(k); setKinds(n); };
  const chip = (active: boolean, color = "#22D3EE") =>
    active ? { color, borderColor: color + "99", background: color + "1f" } : { color: "#8593A8", borderColor: "#252D3D" };
  return (
    <div className="max-h-[460px] overflow-y-auto">
      <div className="sticky top-0 z-10 bg-panel border-b border-line/40 px-3 py-2 flex gap-1 flex-wrap items-center">
        <button className="pill-mini" style={chip(kinds.size === 0)} onClick={() => setKinds(new Set())}>ALL</button>
        <button className="pill-mini" style={chip(tradesOnly, "#34D399")}
                onClick={() => setKinds(tradesOnly ? new Set() : new Set(TRADE_KINDS))}>TRADES ONLY</button>
        <span className="w-px h-4 bg-line mx-1" />
        {TL_KINDS.map((k) => (
          <button key={k} className="pill-mini" style={chip(kinds.has(k), KIND_COLORS[k])} onClick={() => toggle(k)}
                  title={`${counts[k] ?? 0} ${k} events in the last 24h`}>
            {k} <span className="num font-normal opacity-70">{counts[k] ?? 0}</span>
          </button>
        ))}
        <span className="ml-auto text-2xs text-dim">times in UTC · counts are last 24h</span>
      </div>
      {items.length === 0 && (
        <div className="p-4 text-dim text-xs">
          {kinds.size ? "No events of this type yet." : "No events yet — the timeline narrates detection → analysis → decision → execution → result."}
        </div>
      )}
      {rows.map((r) => {
        if (r.type === "day") {
          return <div key={r.key} className="px-3 pt-2 pb-1 text-2xs font-bold uppercase tracking-wider text-dim bg-panel2/60">{r.label}</div>;
        }
        if (r.type === "event") return <TimelineEvent key={r.key} e={r.e} />;
        const isOpen = open.has(r.key);
        return (
          <div key={r.key}>
            <button className="w-full flex gap-3 px-3 py-1.5 border-b border-line/30 items-baseline text-left hover:bg-panel2/50"
                    onClick={() => { const n = new Set(open); n.has(r.key) ? n.delete(r.key) : n.add(r.key); setOpen(n); }}>
              <span className="text-2xs text-dim num shrink-0 w-[60px]" title={fmtUtc(r.ts)}>{utcClock(r.ts)}</span>
              <div className="min-w-0">
                <div className="text-xs font-bold text-ink/85">
                  <span className="text-dim mr-1">{isOpen ? "▾" : "▸"}</span>{r.evs.length} signals rejected
                </div>
                <div className="text-2xs text-dim leading-snug">{reasonSummary(r.evs)}</div>
              </div>
              <KindPill kind="RISK" />
            </button>
            {isOpen && r.evs.map((e) => <TimelineEvent key={e.id} e={e} nested />)}
          </div>
        );
      })}
    </div>
  );
}

/* ------------------------------------------------------------- AI signals (§4/§25) */
type SigTab = "all" | "traded" | "close" | "rejected";
type SigGroup = { key: string; ts: number; symbol: string; address?: string; sigs: any[];
                  state: "traded" | "close" | "capacity" | "rejected" };
const IMPORTANCE_RANK: Record<string, number> = { HIGH: 3, MEDIUM: 2, LOW: 1 };

function groupSignals(items: any[]): SigGroup[] {
  const by = new Map<string, SigGroup>();
  for (const s of items) {
    const key = `${s.token_id}:${s.ts}`;
    let g = by.get(key);
    if (!g) { g = { key, ts: s.ts, symbol: s.symbol, address: s.address, sigs: [], state: "rejected" }; by.set(key, g); }
    g.sigs.push(s);
  }
  for (const g of by.values()) {
    if (g.sigs.some((s) => s.status === "approved")) g.state = "traded";
    else if (g.sigs.some((s) => s.near_miss)) g.state = "close";
    else if (g.sigs.every((s) => s.block === "capacity")) g.state = "capacity";
    else g.state = "rejected";
  }
  return [...by.values()];
}

const STATE_BADGE: Record<SigGroup["state"], { text: string; style: React.CSSProperties; title: string }> = {
  traded:   { text: "✓ traded", style: { color: "#0B0E14", background: "#34D399", borderColor: "#34D399" }, title: "Passed every check and was paper-traded" },
  close:    { text: "◐ close call", style: { color: "#FBBF24", background: "#FBBF2422", borderColor: "#FBBF24aa" }, title: "Failed one check by 10% or less" },
  rejected: { text: "✕ rejected", style: { color: "#FBBF24", borderColor: "#FBBF2466" }, title: "This coin failed one or more checks" },
  capacity: { text: "⏸ blocked", style: { color: "#8593A8", borderColor: "#252D3D" }, title: "Passed the coin checks; blocked only by an account limit" },
};

function CloseCallBar({ s }: { s: any }) {
  const f = (s.failed || []).find((x: any) => !x.capacity);
  if (!f) return null;
  return (
    <div className="mt-1 flex items-center gap-2 text-2xs">
      <div className="w-20 shrink-0"><Bar pct={100 - (s.miss_pct ?? 0)} color="#FBBF24" h={4} /></div>
      <span className="text-amberx/90">{f.detail} <span className="text-dim">· missed by {s.miss_pct}%</span></span>
    </div>
  );
}

function SignalGroup({ g, capacityFull }: { g: SigGroup; capacityFull: boolean }) {
  const badge = STATE_BADGE[g.state];
  const kinds = [...new Set(g.sigs.map((s) => humanKind(s.kind)))].join(" + ");
  const conf = Math.max(...g.sigs.map((s) => Math.round(s.confidence ?? 0)));
  const imp = g.sigs.map((s) => s.importance).sort((a, b) => (IMPORTANCE_RANK[b] || 0) - (IMPORTANCE_RANK[a] || 0))[0];
  const href = tokenHref(g.address);
  // the coin's own failures, deduplicated across its signals
  const fails = new Map<string, string>();
  for (const s of g.sigs) for (const f of s.failed || []) {
    if (!f.capacity || !capacityFull) fails.set(f.detail, f.label);
  }
  const close = g.sigs.find((s) => s.near_miss);
  return (
    <div className={`px-3 py-2 border-b border-line/30 last:border-0 ${g.state === "capacity" ? "opacity-70" : ""}`}>
      <div className="flex items-center gap-2">
        {href ? <Link href={href} className="font-bold text-cyanx text-sm hover:underline">${g.symbol}</Link>
              : <span className="font-bold text-cyanx text-sm">${g.symbol}</span>}
        <span className="text-xs text-ink/75 truncate">{kinds}</span>
        <span className="pill-mini ml-auto shrink-0" style={badge.style} title={badge.title}>{badge.text}</span>
      </div>
      <div className="flex items-center gap-2 mt-0.5 text-2xs text-dim">
        <span>conf {conf}%</span><span>·</span><span>{imp}</span>
        {g.sigs.length > 1 && <><span>·</span><span>{g.sigs.length} signals</span></>}
      </div>
      {g.state === "close" && close && <CloseCallBar s={close} />}
      {g.state === "rejected" && fails.size > 0 && (
        <div className="text-2xs text-amberx/90 mt-0.5 leading-snug">{[...fails.keys()].join(" · ")}</div>
      )}
      {g.state === "capacity" && !capacityFull && fails.size > 0 && (
        <div className="text-2xs text-dim mt-0.5">{[...fails.keys()].join(" · ")}</div>
      )}
    </div>
  );
}

export function SignalsPanel({ limit = 60 }: { limit?: number }) {
  const [tab, setTab] = useState<SigTab>("all");
  const { data } = useApi(`/paper/signals?limit=${limit}`, 15000);
  const items: any[] = data?.items || [];
  const cap = data?.capacity;
  const groups = groupSignals(items);
  if (!items.length) return <div className="p-4 text-dim text-xs">No signals yet — AI signals appear as the intelligence engine fires them.</div>;
  const inTab = (g: SigGroup) => tab === "all" || (tab === "traded" && g.state === "traded")
    || (tab === "close" && g.state === "close") || (tab === "rejected" && (g.state === "rejected" || g.state === "capacity"));
  const n = (t: SigTab) => groups.filter((g) => t === "all" || (t === "traded" ? g.state === "traded" : t === "close"
    ? g.state === "close" : g.state === "rejected" || g.state === "capacity")).length;
  const shown = groups.filter(inTab);
  const waiting = groups.filter((g) => g.state === "capacity").length;
  // one header per engine tick
  let lastTs = -1;
  return (
    <div>
      {cap?.full && (
        <div className="mx-3 mt-2 rounded-md border border-line bg-panel2 px-3 py-2 text-2xs leading-snug">
          <span className="font-bold text-ink">⏸ Portfolio full ({cap.open_positions}/{cap.max_open_positions})</span>
          <span className="text-dim"> — new buys are blocked until a position closes.
            {waiting === 1 && " 1 coin passed its checks and is waiting."}
            {waiting > 1 && ` ${waiting} coins passed their checks and are waiting.`}</span>
        </div>
      )}
      <div className="flex gap-1 px-3 pt-2 pb-1">
        {([["all", "All"], ["traded", "Traded"], ["close", "Close calls"], ["rejected", "Rejected"]] as [SigTab, string][]).map(([t, label]) => (
          <button key={t} onClick={() => setTab(t)} className="pill-mini"
                  style={tab === t ? { color: "#22D3EE", borderColor: "#22D3EE99", background: "#22D3EE1f" } : { color: "#8593A8", borderColor: "#252D3D" }}>
            {label} <span className="num font-normal opacity-70">{n(t)}</span>
          </button>
        ))}
      </div>
      <div className="max-h-[420px] overflow-y-auto">
        {shown.length === 0 && <div className="p-4 text-dim text-xs">Nothing here in the latest {limit} signals.</div>}
        {shown.map((g) => {
          const head = g.ts !== lastTs;
          lastTs = g.ts;
          return (
            <div key={g.key}>
              {head && (
                <div className="px-3 pt-2 pb-1 text-2xs text-dim bg-panel2/60 flex justify-between" title={fmtUtc(g.ts)}>
                  <span className="num">{utcClock(g.ts, false)} UTC</span><span>{ago(g.ts)}</span>
                </div>
              )}
              <SignalGroup g={g} capacityFull={!!cap?.full} />
            </div>
          );
        })}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------- error strip */
export function ErrStrip({ error, label }: { error?: string | null; label: string }) {
  if (!error) return null;
  const need803 = /401|403/.test(error);
  return (
    <div className="rounded-md border border-redx/40 bg-redx/10 px-3 py-2 text-xs text-redx leading-snug">
      ⚠ <span className="font-bold">{label}</span> — {need803 ? "not signed in (demo session) — retrying automatically…" : <>backend unreachable (<span className="num">{error}</span>) — retrying automatically…</>}
    </div>
  );
}

/* ------------------------------------------------------------- bars */
export function Bar({ pct, color = "#34D399", h = 6 }: { pct: number; color?: string; h?: number }) {
  return (
    <div className="w-full rounded-full bg-line/40" style={{ height: h }}>
      <div style={{ width: `${Math.min(100, Math.max(0, pct))}%`, height: h, background: color, borderRadius: 999 }} />
    </div>
  );
}
