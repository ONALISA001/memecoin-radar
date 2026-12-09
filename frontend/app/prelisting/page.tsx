"use client";
import { useState } from "react";
import { useApi } from "@/lib/api";
import { Badge, Empty, Panel, SkeletonRows, TokenAvatar } from "@/components/ui";
import { ageLabel, fmtNum, fmtPct, pctColor } from "@/lib/format";

const STAGE_KIND: Record<string, string> = { late: "green", mid: "cyan", early: "gray" };

export default function PrelistingPage() {
  const [minScore, setMinScore] = useState(0);
  const { data, loading } = useApi(`/screener/prelisting?limit=40&min_score=${minScore}`, 60000);
  const items: any[] = data?.items || [];
  const unverified: any[] = data?.unverified || [];
  const growing: any[] = data?.growing || [];

  return (
    <div className="space-y-4">
      <div className="panel p-4 space-y-2">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-lg font-extrabold">🏛️ Pre-listing screen</h1>
          <Badge kind="cyan">{data?.passed ?? "…"} pass</Badge>
          <Badge kind="gray">{data?.checked ?? "…"} checked</Badge>
          <div className="flex-1" />
          <select className="btn !py-1 bg-panel" value={minScore} onChange={(e) => setMinScore(Number(e.target.value))}>
            {[0, 30, 45, 60, 75].map((v) => <option key={v} value={v}>{v ? `Score ≥ ${v}` : "Any score"}</option>)}
          </select>
        </div>
        <p className="text-xs text-dim max-w-3xl">
          Coins whose profile looks like memecoins that later got big-exchange listings (WIF, BONK, BOME, PNUT):
          old enough to have survived, large, deeply liquid and widely held. Listings on other exchanges are
          not tracked, and most coins that fit this profile never get listed. Research only, not a prediction or a buy signal.
        </p>
        {data?.gates && (
          <div className="flex flex-wrap gap-1 pt-1">
            {data.gates.map((g: string) => <span key={g} className="badge badge-gray !text-2xs">{g}</span>)}
          </div>
        )}
      </div>

      <Panel title="Candidates" right={<span className="text-2xs text-dim">pass every gate · ranked by score</span>}>
        {loading && !data ? <SkeletonRows /> :
          items.length ? items.map((c) => <Row key={c.address} c={c} />) :
          <Empty text="No coin passes every gate right now." />}
      </Panel>

      <Panel title="Contract not checked yet" right={<span className="text-2xs text-dim">pass what we know · safety unknown</span>}>
        {unverified.length ? unverified.map((c) => <Row key={c.address} c={c} note={`unknown: ${c.unknown.join(", ")}`} />) :
          <Empty text="Nothing waiting on a contract check." />}
      </Panel>

      <Panel title="Growing into it" right={<span className="text-2xs text-dim">safe so far · too small or too young</span>}>
        {growing.length ? growing.map((c) => <Row key={c.address} c={c} note={`missing: ${c.missed.join(", ")}`} />) :
          <Empty text="No safe coins just under the size bar." />}
      </Panel>
    </div>
  );
}

function Row({ c, note }: { c: any; note?: string }) {
  const [open, setOpen] = useState(false);
  const color = c.score >= 65 ? "#34D399" : c.score >= 45 ? "#FBBF24" : "#5A6B84";
  return (
    <div className="border-t border-line/40 first:border-t-0">
      <button onClick={() => setOpen(!open)} className="w-full flex items-center gap-3 px-4 py-2.5 text-left hover:bg-white/[0.02]">
        <span className="num font-extrabold text-lg w-9 text-right" style={{ color }}>{Math.round(c.score)}</span>
        <TokenAvatar url={c.image_url} symbol={c.symbol} size={28} />
        <div className="min-w-0 flex-1">
          <div className="font-bold">
            <a href={`/token/${c.address}`} onClick={(e) => e.stopPropagation()} className="hover:underline">${c.symbol}</a>{" "}
            <span className="panel-sub">{c.name}</span>{" "}
            <span className={`badge badge-${STAGE_KIND[c.stage?.id] || "gray"} !text-2xs`} title={c.stage?.label}>{c.stage?.id}</span>
          </div>
          <div className="text-2xs text-dim num">
            ${fmtNum(c.mcap)} mcap · ${fmtNum(c.liquidity)} liq · {ageLabel(c.age_hours)} ·{" "}
            {c.holders == null ? "holders ?" : `${fmtNum(c.holders)}${c.holders_capped ? "+" : ""} holders`} ·{" "}
            top 10 {c.top10_wallet_pct == null ? "?" : `${Math.round(c.top10_wallet_pct)}%`}
          </div>
        </div>
        <div className="text-right">
          <div className={`num text-sm font-bold ${pctColor(c.price_change_h24)}`}>{fmtPct(c.price_change_h24)} 24h</div>
          {c.verdict && <div className="text-2xs text-dim">{c.verdict.replace("_", " ")}</div>}
        </div>
      </button>
      {(note || c.flags?.length > 0) && (
        <div className="px-4 pb-2 pl-[4.25rem] flex flex-wrap gap-1">
          {note && <span className="badge badge-violet !text-2xs">{note}</span>}
          {(c.flags || []).map((f: string) => <span key={f} className="badge badge-amber !text-2xs">⚠ {f}</span>)}
        </div>
      )}
      {open && (
        <div className="px-4 pb-3 pl-[4.25rem] grid md:grid-cols-2 gap-4">
          <div className="space-y-0.5">
            {c.checks.map((k: any) => (
              <div key={k.id} className="text-xs flex gap-1.5 items-baseline min-w-0">
                <span className={k.passed ? "text-greenx" : k.passed === false ? "text-redx" : "text-amberx"}>
                  {k.passed ? "✓" : k.passed === false ? "✗" : "?"}
                </span>
                <span className="text-ink/80 truncate">{k.label}</span>
                <span className="ml-auto text-2xs text-dim num truncate">{k.value}</span>
              </div>
            ))}
            {c.facts_checked_at && <div className="text-2xs text-dim pt-1">contract checked {new Date(c.facts_checked_at).toLocaleString()}</div>}
          </div>
          <div>
            <div className="text-2xs font-bold tracking-wider text-dim mb-0.5">SCORE {Math.round(c.score)} =</div>
            {c.factors.map((f: any) => (
              <div key={f.id} className="text-2xs flex gap-2 num">
                <span className={`w-10 text-right ${f.points < 0 ? "text-redx" : "text-ink/80"}`}>{f.points > 0 ? "+" : ""}{f.points}</span>
                <span className="text-dim truncate">{f.label}{f.weight ? ` (${Math.round(f.weight * 100)}% × ${Math.round(f.value)})` : ""}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
