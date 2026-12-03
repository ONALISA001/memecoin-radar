"use client";
import React, { useState } from "react";
import { useApi } from "@/lib/api";
import { fmtPct, fmtUsd, timeAgo } from "@/lib/format";
import { Empty, Panel } from "./ui";

/* Backend timestamps are naive UTC ("2026-11-20T08:15:00"); without a zone the
   browser would read them as local time. */
export function utcSeconds(iso?: string | null): number | null {
  if (!iso) return null;
  const s = /[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`;
  const t = new Date(s).getTime();
  return Number.isFinite(t) ? Math.floor(t / 1000) : null;
}

export const RATING: Record<string, { label: string; emoji: string; cls: string; badge: string }> = {
  STRONG_WATCH: { label: "Strong watch", emoji: "🟢", cls: "text-greenx", badge: "badge-green" },
  WATCH: { label: "Watch", emoji: "🟡", cls: "text-amberx", badge: "badge-amber" },
  NEUTRAL: { label: "Neutral", emoji: "⚪", cls: "text-dim", badge: "badge-gray" },
  AVOID: { label: "Avoid", emoji: "🟠", cls: "text-amberx", badge: "badge-amber" },
  RUG_RISK: { label: "Rug risk", emoji: "🔴", cls: "text-redx", badge: "badge-red" },
  REVIEW: { label: "Review", emoji: "⏳", cls: "text-dim", badge: "badge-gray" },
};
const SOURCE: Record<string, string> = { llm: "AI debate", rules: "rules", gate: "safety gate", grok: "Grok" };
const RESULT: Record<string, string> = { right: "badge-green", wrong: "badge-red", mixed: "badge-gray" };

export function RatingBadge({ rating }: { rating?: string | null }) {
  const r = RATING[rating || ""] || RATING.REVIEW;
  return <span className={`badge ${r.badge}`}>{r.emoji} {r.label}</span>;
}

export function OutcomeChips({ o }: { o: any }) {
  if (!o) return <span className="text-2xs text-dim">not tracked</span>;
  if (o.status === "no_data") return <span className="text-2xs text-dim">no price data</span>;
  const chip = (label: string, v: number | null | undefined) => v == null ? null : (
    <span key={label} className={`num text-2xs ${v >= 0 ? "text-greenx" : "text-redx"}`}>{label} {fmtPct(v)}</span>
  );
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      {chip("1h", o.ret_1h)}{chip("6h", o.ret_6h)}{chip("12h", o.ret_12h)}{chip("24h", o.ret_24h)}
      {o.rugged && <span className="badge badge-red !text-2xs">rugged</span>}
      {o.result
        ? <span className={`badge ${RESULT[o.result] || "badge-gray"} !text-2xs`}>{o.result}</span>
        : <span className="text-2xs text-dim">scoring…</span>}
    </span>
  );
}

/* ------------------------------------------------------------ AI verdict */
export function VerdictPanel({ address }: { address: string }) {
  const { data } = useApi(`/tokens/${address}/verdict`, 60000);
  const [debate, setDebate] = useState(false);
  const v = data?.latest;
  const r = RATING[v?.rating || ""] || RATING.REVIEW;
  const when = utcSeconds(v?.created_at);
  return (
    <Panel title={<span>FOMO verdict <span className="panel-sub">safety gate → bull vs bear → judge</span></span>}
      right={v && <span className="badge badge-gray !text-2xs">{SOURCE[v.source] || v.source}</span>}>
      {!data && <Empty text="Loading…" />}
      {data && !data.available && <Empty text="No verdict yet: a first (provisional) call appears within a few minutes of the coin being tracked." />}
      {v && (
        <div className="p-4 space-y-3">
          <div className="flex items-baseline gap-3 flex-wrap">
            <span className={`text-2xl font-extrabold ${r.cls}`}>{r.emoji} {r.label}</span>
            {v.confidence && <span className="text-xs text-dim">{v.confidence} confidence</span>}
            {when && <span className="text-xs text-dim">· {timeAgo(when)}</span>}
            {/Provisional:/.test(v.reason || "") && (
              <span className="badge badge-gray !text-2xs" title="Some on-chain checks are still pending; the call can't go above Watch until they finish">
                provisional
              </span>
            )}
          </div>
          <p className="text-sm leading-relaxed">{v.reason}</p>
          {v.judge_raw_rating && v.judge_raw_rating !== v.rating && (
            <div className="text-xs text-amberx">
              The AI judge said {RATING[v.judge_raw_rating]?.label || v.judge_raw_rating}; the safety rules lowered it.
            </div>
          )}
          {(v.positives?.length > 0 || v.risks?.length > 0) && (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-sm">
              <div>{(v.positives || []).map((p: string, i: number) => <div key={i} className="text-greenx">➕ <span className="text-ink">{p}</span></div>)}</div>
              <div>{(v.risks || []).map((p: string, i: number) => <div key={i} className="text-redx">➖ <span className="text-ink">{p}</span></div>)}</div>
            </div>
          )}
          {(v.bull || v.bear) && (
            <div>
              <button className="btn !py-0.5 !px-2 !text-2xs" onClick={() => setDebate(!debate)}>
                {debate ? "Hide the debate" : "Show the bull vs bear debate"}
              </button>
              {debate && (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3 mt-2">
                  <div className="rounded border border-greenx/30 bg-greenx/5 p-3 text-xs leading-relaxed">
                    <div className="font-semibold text-greenx mb-1">🐂 Bull researcher</div>{v.bull}</div>
                  <div className="rounded border border-redx/30 bg-redx/5 p-3 text-xs leading-relaxed">
                    <div className="font-semibold text-redx mb-1">🐻 Bear researcher</div>{v.bear}</div>
                </div>
              )}
            </div>
          )}
          <div className="flex items-center gap-2 flex-wrap text-xs border-t border-line/60 pt-2">
            <span className="text-dim">Since this call:</span><OutcomeChips o={v.outcome} />
          </div>
          {data.history?.length > 0 && (
            <div className="text-xs space-y-1">
              <div className="text-dim">Earlier calls</div>
              {data.history.slice(0, 5).map((h: any, i: number) => {
                const t = utcSeconds(h.created_at);
                return (
                  <div key={i} className="flex items-center gap-2 flex-wrap">
                    <RatingBadge rating={h.rating} />
                    <span className="text-dim">{t ? timeAgo(t) : ""}</span>
                    <OutcomeChips o={h.outcome} />
                  </div>
                );
              })}
            </div>
          )}
          {data.grok && <GrokOpinion g={data.grok} main={v.rating} />}
          <div className="text-2xs text-dim">{data.disclaimer}</div>
        </div>
      )}
    </Panel>
  );
}

/* What Grok found on X before its verdict (its own extra evidence; unverified). */
const X_TONE: Record<string, string> = { bullish: "text-greenx", bearish: "text-redx", mixed: "text-amberx" };
function XSocial({ x }: { x: any }) {
  if (!x) return null;
  if (x.status === "skipped") return <div className="text-2xs text-dim">On X: not searched, {x.reason}.</div>;
  if (x.status !== "ok") return <div className="text-2xs text-dim">On X: search unavailable for this call.</div>;
  const host = (u: string) => { try { return new URL(u).pathname.split("/")[1] || "post"; } catch { return "post"; } };
  return (
    <div className="text-2xs space-y-1 rounded bg-black/10 px-2 py-1.5">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
        <span className="font-semibold">On X</span>
        <span className="text-dim">since {x.since}:</span>
        <span>{x.mentions} mentions{x.trend !== "unknown" ? `, ${x.trend}` : ""}</span>
        {x.tone !== "unknown" && <span className={X_TONE[x.tone] || ""}>· {x.tone}</span>}
        {x.promo_share !== "unknown" && (
          <span className={x.promo_share === "high" ? "text-amberx" : "text-dim"}>· paid promo {x.promo_share}</span>
        )}
        {x.rug_warnings && <span className="badge badge-red !text-2xs">rug warnings</span>}
      </div>
      {x.notes && <div className="text-ink/80">{x.notes}</div>}
      {(x.kol_accounts?.length > 0 || x.links?.length > 0) && (
        <div className="flex flex-wrap gap-x-2 text-dim">
          {x.kol_accounts?.length > 0 && <span>Big accounts: {x.kol_accounts.map((h: string) => `@${h}`).join(", ")}</span>}
          {(x.links || []).map((u: string, i: number) => (
            <a key={i} className="text-cyanx hover:underline" href={u} target="_blank" rel="noreferrer">@{host(u)}</a>
          ))}
        </div>
      )}
      <div className="text-dim">Unverified: bots and paid promotion are common. Only Grok saw this; the safety caps still apply.</div>
    </div>
  );
}

/* Grok's independent verdict (second AI, its own bull / bear / judge on the same evidence). */
function GrokOpinion({ g, main }: { g: any; main?: string }) {
  const [open, setOpen] = useState(false);
  const r = RATING[g.rating || ""] || RATING.REVIEW;
  const when = utcSeconds(g.created_at);
  const agrees = g.rating === main;
  return (
    <div className="rounded border border-violetx/30 bg-violetx/5 p-3 space-y-2">
      <div className="flex items-center gap-2 flex-wrap">
        <span className="text-xs font-semibold">Second opinion · Grok</span>
        <span className={`text-sm font-bold ${r.cls}`}>{r.emoji} {r.label}</span>
        {g.confidence && <span className="text-2xs text-dim">{g.confidence} confidence</span>}
        {when && <span className="text-2xs text-dim">· {timeAgo(when)}</span>}
        <span className={`badge ${agrees ? "badge-green" : "badge-amber"} !text-2xs ml-auto`}>
          {agrees ? "agrees" : "disagrees"}
        </span>
      </div>
      <p className="text-xs leading-relaxed">{g.reason}</p>
      <XSocial x={g.evidence?.x_social} />
      {g.judge_raw_rating && g.judge_raw_rating !== g.rating && (
        <div className="text-2xs text-amberx">
          Grok said {RATING[g.judge_raw_rating]?.label || g.judge_raw_rating}; the safety rules lowered it.
        </div>
      )}
      {(g.bull || g.bear) && (
        <button className="btn !py-0.5 !px-2 !text-2xs" onClick={() => setOpen(!open)}>
          {open ? "Hide Grok's debate" : "Show Grok's bull vs bear"}
        </button>
      )}
      {open && (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-2 text-xs leading-relaxed">
          <div><span className="font-semibold text-greenx">🐂 </span>{g.bull}</div>
          <div><span className="font-semibold text-redx">🐻 </span>{g.bear}</div>
        </div>
      )}
      <div className="flex items-center gap-2 flex-wrap text-2xs">
        <span className="text-dim">Since Grok&apos;s call:</span><OutcomeChips o={g.outcome} />
      </div>
    </div>
  );
}

/* ------------------------------------------------------------ launch wallets */
const ROLE: Record<string, string> = { creator: "badge-violet", bundle: "badge-red", sniper: "badge-amber", early: "badge-gray" };
const short = (a?: string | null) => (a ? `${a.slice(0, 4)}…${a.slice(-4)}` : "—");

function Stat({ label, value, bad, warn }: { label: string; value: React.ReactNode; bad?: boolean; warn?: boolean }) {
  return (
    <div className="px-3 py-2">
      <div className="text-2xs text-dim">{label}</div>
      <div className={`num text-base font-semibold ${bad ? "text-redx" : warn ? "text-amberx" : ""}`}>{value}</div>
    </div>
  );
}

export function LaunchWalletsPanel({ address }: { address: string }) {
  const { data } = useApi(`/tokens/${address}/launch-forensics`, 120000);
  const [all, setAll] = useState(false);
  const sevCls: Record<string, string> = { high: "text-redx", medium: "text-amberx" };
  const d = data;
  const pct = (v: number | null | undefined) => (v == null ? "—" : fmtPct(v, false));
  const when = utcSeconds(d?.analysed_at);
  const wallets = d?.wallets || [];
  return (
    <Panel title={<span>Launch wallets <span className="badge badge-green !text-2xs ml-1">real · Helius</span></span>}>
      {!d && <Empty text="Loading…" />}
      {d && !d.available && (
        <Empty text={d.status === "too_active" ? "Too many transactions before the check; the launch couldn't be reached."
          : d.status === "error" ? "Launch analysis failed; it will retry."
          : d.status === "no_data" ? "No launch transactions found."
          : "Not analysed yet. Runs once for fresh launches that pass the safety checks."} />
      )}
      {d?.available && (
        <div>
          <div className="grid grid-cols-2 sm:grid-cols-3 divide-x divide-y divide-line/60 border-b border-line/60">
            <Stat label={`Bundled (${d.bundle_wallets ?? 0} wallets, launch block)`} value={pct(d.bundle_pct)}
              bad={d.bundle_pct >= 15} warn={d.bundle_pct >= 5} />
            <Stat label={`Snipers (${d.sniper_wallets ?? 0} wallets, first ~1s)`} value={pct(d.sniper_pct)}
              bad={d.sniper_pct >= 25} warn={d.sniper_pct >= 10} />
            <Stat label={`First ${d.early_buyers ?? 0} buyers`} value={pct(d.early_pct)} />
            <Stat label="Dev bought → holds" value={<>{pct(d.dev_buy_pct)} → {pct(d.dev_holds_pct)}</>}
              warn={d.dev_buy_pct >= 1 && d.dev_holds_pct != null && d.dev_holds_pct < d.dev_buy_pct * 0.2} />
            <Stat label="Buyers funded by creator" value={d.funded_by_creator ?? "—"} bad={(d.funded_by_creator || 0) >= 1} />
            <Stat label="Largest shared-funder group" value={d.shared_funder_wallets ?? "—"}
              bad={(d.shared_funder_wallets || 0) >= 3} warn={d.shared_funder_wallets === 2} />
          </div>
          <div className="px-3.5 py-2 space-y-1">
            {(d.flags || []).map((f: any) => (
              <div key={f.id} className={`text-xs ${sevCls[f.severity] || ""}`}>⚠ {f.message}</div>
            ))}
            {!d.flags?.length && <div className="text-xs text-greenx">No launch manipulation flags.</div>}
            {d.funder_checked && !d.flags?.length ? (
              <div className="text-2xs text-dim">
                {d.fresh_early_wallets ?? 0} of {d.funder_checked} biggest early buyers are brand-new wallets ·
                snipers still hold {pct(d.snipers_hold_pct)}
              </div>
            ) : null}
          </div>
          {wallets.length > 0 && (
            <div className="border-t border-line/60">
              <table className="w-full text-xs">
                <thead><tr className="text-dim text-2xs">
                  <th className="text-left px-3.5 py-1 font-normal">Wallet</th>
                  <th className="text-left font-normal">Role</th>
                  <th className="text-right font-normal">Slot</th>
                  <th className="text-right font-normal">Bought</th>
                  <th className="text-right px-3.5 font-normal">Funded by</th>
                </tr></thead>
                <tbody>
                  {(all ? wallets : wallets.slice(0, 8)).map((w: any) => (
                    <tr key={w.wallet} className="border-t border-line/40">
                      <td className="px-3.5 py-1 font-mono">
                        <a className="text-cyanx hover:underline" href={`https://solscan.io/account/${w.wallet}`} target="_blank" rel="noreferrer">{short(w.wallet)}</a>
                        {w.fresh && <span className="badge badge-amber !text-2xs ml-1">new</span>}
                      </td>
                      <td><span className={`badge ${ROLE[w.role] || "badge-gray"} !text-2xs`}>{w.role}</span></td>
                      <td className="text-right num text-dim">+{w.slot_offset}</td>
                      <td className="text-right num">{pct(w.pct)}</td>
                      <td className="text-right px-3.5 font-mono">
                        {w.funder ? (
                          <a className={`hover:underline ${w.funder === d.creator ? "text-redx font-semibold" : "text-dim"}`}
                            href={`https://solscan.io/account/${w.funder}`} target="_blank" rel="noreferrer">
                            {w.funder === d.creator ? "CREATOR" : short(w.funder)}
                          </a>
                        ) : <span className="text-dim">—</span>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {wallets.length > 8 && (
                <button className="btn !py-0.5 !px-2 !text-2xs m-2" onClick={() => setAll(!all)}>
                  {all ? "Show fewer" : `Show all ${wallets.length}`}
                </button>
              )}
            </div>
          )}
          <div className="text-2xs text-dim px-3.5 py-2 border-t border-line/60">
            {d.caveat} {when ? `Analysed ${timeAgo(when)}.` : ""}
          </div>
        </div>
      )}
    </Panel>
  );
}

/* ------------------------------------------------------------ creator track record */
const CREATOR_BADGE: Record<string, string> = {
  clean: "badge-green", mixed: "badge-amber", avoid: "badge-red", stay_away: "badge-red", new: "badge-gray",
};

function dur(sec?: number | null): string {
  if (sec == null) return "—";
  if (sec < 90) return `${Math.round(sec)}s`;
  if (sec < 5400) return `${Math.round(sec / 60)} min`;
  if (sec < 172800) return `${(sec / 3600).toFixed(1)} h`;
  return `${(sec / 86400).toFixed(1)} d`;
}

export function CreatorPanel({ address }: { address: string }) {
  const { data: d } = useApi(`/tokens/${address}/creator`, 300000);
  const [all, setAll] = useState(false);
  const when = utcSeconds(d?.scored_at);
  const coins: any[] = d?.coins || [];
  const isNew = d?.band === "new";
  return (
    <Panel title={<span>Creator track record <span className="badge badge-green !text-2xs ml-1">real · Helius</span></span>}>
      {!d && <Empty text="Loading…" />}
      {d && !d.available && (
        <Empty text={d.reason === "not scored yet"
          ? "Creator not scored yet. Runs for creators of actively tracked coins."
          : d.reason === "scoring failed; it will retry" ? "Scoring failed; it will retry."
          : "Creator unknown until the launch wallets are analysed."} />
      )}
      {d?.available && (
        <div>
          <div className="flex items-center gap-3 px-3.5 py-3 border-b border-line/60">
            <div className="num text-2xl font-semibold">{d.total == null ? "—" : Math.round(d.total)}<span className="text-sm text-dim">/100</span></div>
            <span className={`badge ${CREATOR_BADGE[d.band] || "badge-gray"}`}>{d.label}</span>
            <a className="ml-auto text-xs font-mono text-cyanx hover:underline" href={`https://solscan.io/account/${d.creator}`}
              target="_blank" rel="noreferrer">{short(d.creator)}</a>
          </div>
          {!isNew && (
            <div className="grid grid-cols-2 sm:grid-cols-3 divide-x divide-y divide-line/60 border-b border-line/60">
              <Stat label="Earlier launches" value={d.launches ?? "—"} />
              <Stat label="Dumped at open" value={d.traded ? `${d.dumps} of ${d.traded}` : "—"}
                bad={(d.dump_rate ?? 0) > 0.3} warn={(d.dumps ?? 0) > 0} />
              <Stat label="Fastest first sell" value={dur(d.fastest_first_sell_s)}
                bad={d.fastest_first_sell_s != null && d.fastest_first_sell_s <= 30} />
              <Stat label="Graduated · alive" value={`${d.graduated ?? 0} · ${d.alive ?? 0}`} />
              <Stat label="Best peak" value={d.peak_mcap_usd ? fmtUsd(d.peak_mcap_usd, 0) : "—"} />
              <Stat label="Conduct · power" value={`${Math.round(d.conduct ?? 0)} · ${Math.round(d.power ?? 0)}`}
                bad={(d.conduct ?? 100) < 45} warn={(d.conduct ?? 100) < 65} />
            </div>
          )}
          <div className="px-3.5 py-2 text-xs">{d.summary}</div>
          {coins.length > 0 && (
            <div className="border-t border-line/60">
              <table className="w-full text-xs">
                <thead><tr className="text-dim text-2xs">
                  <th className="text-left px-3.5 py-1 font-normal">Coin</th>
                  <th className="text-right font-normal whitespace-nowrap" title="SOL he took out ÷ SOL he put in">Out÷in</th>
                  <th className="text-right font-normal whitespace-nowrap pl-2" title="First sell, time after launch">1st sell</th>
                  <th className="text-right font-normal">Peak</th>
                  <th className="text-right px-3.5 font-normal">Status</th>
                </tr></thead>
                <tbody>
                  {(all ? coins : coins.slice(0, 6)).map((c: any) => (
                    <tr key={c.mint} className="border-t border-line/40">
                      <td className="px-3.5 py-1">
                        <a className="text-cyanx hover:underline" href={`https://solscan.io/token/${c.mint}`} target="_blank" rel="noreferrer">
                          {c.symbol ? `$${c.symbol}` : short(c.mint)}
                        </a>
                        {c.dumped && <span className="badge badge-red !text-2xs ml-1">dumped</span>}
                        {c.moved_out && <span className="badge badge-amber !text-2xs ml-1">moved supply</span>}
                      </td>
                      <td className="text-right num">{c.pull_multiple != null ? `${c.pull_multiple}×` : "—"}</td>
                      <td className={`text-right num ${c.first_sell_s != null && c.first_sell_s <= 30 ? "text-redx" : ""}`}>{dur(c.first_sell_s)}</td>
                      <td className="text-right num">{c.peak_used_usd ? fmtUsd(c.peak_used_usd, 0) : "—"}</td>
                      <td className="text-right px-3.5">
                        <span className={`badge !text-2xs whitespace-nowrap ${c.alive ? "badge-green" : "badge-gray"}`}>
                          {c.alive ? "alive" : c.graduated ? "dead" : "died on curve"}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {coins.length > 6 && (
                <button className="btn !py-0.5 !px-2 !text-2xs m-2" onClick={() => setAll(!all)}>
                  {all ? "Show fewer" : `Show all ${coins.length}`}
                </button>
              )}
            </div>
          )}
          <div className="text-2xs text-dim px-3.5 py-2 border-t border-line/60">
            Earlier launches only (this coin excluded), from the creator&apos;s last {d.txs_scanned ?? "?"} transactions.
            {" "}{(d.limits || [])[0]} Scoring model: GMGN dev-score (MIT).
            {when ? ` Scored ${timeAgo(when)}.` : ""}
          </div>
        </div>
      )}
    </Panel>
  );
}
