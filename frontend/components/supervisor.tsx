"use client";
/* Strategy supervisor: the AI reviews the Strategy Lab and PROPOSES changes —
   retire a losing strategy, test a challenger built from its losing trades,
   promote a challenger that won, or fix the main account. Nothing changes
   until the owner approves. */
import { useEffect, useState } from "react";
import { apiPost, useApi, useRole } from "@/lib/api";
import { timeAgo } from "@/lib/format";
import { Empty, Panel } from "./ui";

const KIND: Record<string, { label: string; badge: string; icon: string }> = {
  retire: { label: "Retire", badge: "badge-red", icon: "⏹️" },
  challenger: { label: "Challenger", badge: "badge-cyan", icon: "🧪" },
  promote: { label: "Promote", badge: "badge-green", icon: "🏆" },
  fix_main: { label: "Main account fix", badge: "badge-violet", icon: "🛠️" },
};
const STATUS: Record<string, string> = { approved: "badge-green", rejected: "badge-gray", expired: "badge-gray", undone: "badge-amber" };
const UNDO_H = 72;

/* Grok's call on a proposal: what it decided and why it stops where it does. */
function GrokCall({ g }: { g: any }) {
  if (!g) return null;
  const tone = g.decision === "approve" ? "text-greenx" : g.decision === "reject" ? "text-redx" : "text-dim";
  return (
    <p className="text-xs text-ink/80 border-l-2 border-violetx/60 pl-2">
      <span className="font-semibold text-violetx">Grok:</span>{" "}
      <span className={tone}>{g.decision}</span>{g.reason ? ` — ${g.reason}` : ""}
      {g.why && g.tier !== "auto" && <span className="text-dim"> · waits for you: {g.why}</span>}
    </p>
  );
}

const MODE_INFO: Record<string, string> = {
  off: "Grok doesn't run.",
  advise: "Grok decides and explains; every change waits for you.",
  limited: "Grok runs the Strategy Lab on its own. Main-account and safety-setting changes wait for you.",
  full: "Grok also changes the main account on its own. Safety-setting changes still wait for you.",
};

/* Grok overseer: reads every account, scorecard and post-mortem and makes the calls. */
export function GrokOverseerPanel({ onChanged }: { onChanged?: () => void }) {
  const [k, setK] = useState(0);
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const owner = useRole() === "owner";
  const [started, setStarted] = useState(false);
  const [startedAt, setStartedAt] = useState(0);
  const { data } = useApi(`/paper/overseer?k=${k}`, started ? 5000 : 60000);
  // the review runs in the background: stop polling fast once it has finished (or failed)
  useEffect(() => {
    if (!started || !data || data.running) return;
    const done = Math.max(data.last_review_ts || 0, data.last_error_ts || 0) >= startedAt;
    if (done) { setStarted(false); setMsg(null); onChanged?.(); }
  }, [data, started, startedAt, onChanged]);
  if (!data) return null;
  const r = data.last_result || {};
  const running = started || data.running;
  const start = async () => {
    setBusy("run"); setMsg(null);
    try {
      const res: any = await apiPost("/paper/overseer/run");
      setMsg(res?.message || "Grok is reviewing…");
      setStartedAt(Math.floor(Date.now() / 1000) - 5); setStarted(true); setK(k + 1);
    } catch (e: any) { setMsg(`Failed: ${e?.message || e}`); }
    finally { setBusy(null); }
  };
  const run = async (path: string, key: string, done: string) => {
    setBusy(key); setMsg(null);
    try { await apiPost(path); setMsg(done); setK(k + 1); onChanged?.(); }
    catch (e: any) { setMsg(`Failed: ${e?.message || e}`); }
    finally { setBusy(null); }
  };
  return (
    <Panel title={<span>🤖 Grok overseer <span className="panel-sub">— reads everything, makes the calls, within limits you set</span></span>}
           right={owner && data.enabled && data.mode !== "off" && (
             <button className="pill-mini !text-violetx !border-violetx/60" disabled={!!busy || running}
                     onClick={start}>
               {running ? "Grok is reviewing…" : "↻ Run now"}
             </button>)}>
      {msg && <div className="px-4 py-2 text-sm text-violetx border-b border-line/50">{msg}</div>}
      {!data.enabled ? (
        <div className="px-4 py-3 text-sm text-dim">Grok isn&apos;t configured on the server (GROK_API_KEY and the model names).</div>
      ) : (
        <div className="px-4 py-3 space-y-2">
          <div className="flex items-center gap-1.5 flex-wrap">
            <span className="text-xs text-dim mr-1">Mode</span>
            {(data.modes || []).map((m: string) => (
              <button key={m} disabled={!owner || !!busy || m === data.mode}
                      className={`pill-mini ${m === data.mode ? "!text-violetx !border-violetx/70 font-semibold" : ""}`}
                      onClick={() => run(`/paper/overseer/mode/${m}`, `m${m}`, `Mode: ${m}`)}>{m}</button>
            ))}
            <span className="text-2xs text-dim ml-auto">
              {data.limits?.auto_used_24h ?? 0}/{data.limits?.auto_per_day} automatic actions in 24h
              {data.last_review_ts ? ` · last review ${timeAgo(data.last_review_ts)}` : ""}
            </span>
          </div>
          <div className="text-xs text-dim">{MODE_INFO[data.mode]}</div>
          {data.last_error && (!data.last_review_ts || (data.last_error_ts || 0) > data.last_review_ts) && (
            <div className="text-xs text-redx">Last run failed: {data.last_error}</div>
          )}
          {data.summary && <p className="text-sm text-ink/85 leading-snug">{data.summary}</p>}
          {(r.auto?.length > 0 || r.waiting?.length > 0 || r.locked?.length > 0) && (
            <div className="text-xs space-y-0.5">
              {(r.auto || []).map((t: string, i: number) => <div key={`a${i}`} className="text-greenx">✅ <span className="text-ink/85">{t}</span></div>)}
              {(r.waiting || []).map((t: string, i: number) => <div key={`w${i}`} className="text-amberx">⏳ <span className="text-ink/85">{t}</span></div>)}
              {(r.locked || []).map((t: string, i: number) => <div key={`l${i}`} className="text-dim">🔒 refused: {t}</div>)}
            </div>
          )}
          <div className="text-2xs text-dim">
            Every {data.interval_h}h. Never Grok&apos;s, in any mode: real money, API keys, AI budgets, the safety gate.
            Anything Grok does can be undone for {UNDO_H}h from the decision log below. Virtual funds only.
          </div>
        </div>
      )}
    </Panel>
  );
}

function Stats({ s, label }: { s: any; label?: string }) {
  if (!s) return null;
  const ret = s.return_pct ?? s.total_return_pct;
  return (
    <span className="num">
      {label && <span className="text-dim">{label}: </span>}
      {s.trades ?? 0} trades · {ret == null ? "—" : `${ret >= 0 ? "+" : ""}${Number(ret).toFixed(1)}%`}
      {s.profit_factor != null && ` · PF ${s.profit_factor}`}
      {s.win_rate_pct != null && ` · win ${s.win_rate_pct}%`}
    </span>
  );
}

function Evidence({ p }: { p: any }) {
  const e = p.evidence || {};
  const bt = e.backtest;
  return (
    <div className="text-2xs text-dim space-y-0.5">
      {e.stats && <div><Stats s={e.stats} label="Record" /></div>}
      {e.parent_stats && <div><Stats s={e.parent_stats} label="Parent so far" /></div>}
      {e.challenger && <div><Stats s={e.challenger} label="Challenger" /> vs <Stats s={e.parent} label="parent" /></div>}
      {p.change && <div>Change: <span className="text-ink/80 num">{Object.entries(p.change).map(([k, v]) => `${k.replace(/_/g, " ")} → ${v}`).join(", ")}</span></div>}
      {bt && (
        <div className={bt.enough_data ? (bt.not_worse ? "text-greenx" : "text-redx") : ""}>
          Past {Math.round(bt.hours / 24)} days on the backtester: {bt.read}
          {bt.enough_data && <> (<Stats s={bt.challenger} /> vs <Stats s={bt.parent} />)</>}
        </div>
      )}
    </div>
  );
}

export function SupervisorPanel({ onChanged }: { onChanged?: () => void }) {
  const [k, setK] = useState(0);
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [showLog, setShowLog] = useState(false);
  const role = useRole();
  const owner = role === "owner";
  const { data } = useApi(`/paper/supervisor?k=${k}`, 60000);
  const pending: any[] = data?.pending || [];
  const log: any[] = data?.log || [];

  const act = async (path: string, key: string, done: string) => {
    setBusy(key); setMsg(null);
    try { await apiPost(path); setMsg(done); setK(k + 1); onChanged?.(); }
    catch (e: any) { setMsg(`Failed: ${e?.message || e}`); }
    finally { setBusy(null); }
  };

  return (
    <Panel title={<span>🧠 Strategy supervisor <span className="panel-sub">— the AI proposes, you approve. Nothing changes until you click Approve.</span></span>}
           right={owner && (
             <button className="pill-mini !text-cyanx !border-cyanx/60" disabled={busy === "review"}
                     onClick={() => act("/paper/supervisor/review", "review", "Review finished.")}>
               {busy === "review" ? "reviewing…" : "↻ Review now"}
             </button>)}>
      {msg && <div className="px-4 py-2 text-sm text-cyanx border-b border-line/50">{msg}</div>}
      {!data ? <Empty text="Loading…" /> : pending.length === 0 ? (
        <div className="px-4 py-3 text-sm text-dim leading-relaxed">
          No proposals right now. The supervisor reviews every few hours
          {data.last_review_ts ? ` (last ${timeAgo(data.last_review_ts)})` : ""}. It only proposes retiring a strategy after
          {" "}{data.rules?.min_trades ?? 30} trades with a clearly losing record, and only builds a challenger from a strategy
          with {data.rules?.parent_min_trades ?? 20}+ profitable trades.
        </div>
      ) : (
        <div className="divide-y divide-line/50">
          {pending.map((p) => {
            const kd = KIND[p.kind] || { label: p.kind, badge: "badge-gray", icon: "•" };
            return (
              <div key={p.id} className="px-4 py-3 space-y-1.5">
                <div className="flex items-center gap-2 flex-wrap">
                  <span className={`badge ${kd.badge}`}>{kd.icon} {kd.label}</span>
                  {p.origin === "grok" && <span className="badge badge-violet !text-2xs">🤖 Grok</span>}
                  <span className="font-semibold text-sm">{p.title}</span>
                  <span className="text-2xs text-dim ml-auto">{timeAgo(p.created_ts)}</span>
                </div>
                <p className="text-sm text-ink/80 leading-snug">{p.reason}</p>
                {p.ai_note && <p className="text-xs text-ink/75 border-l-2 border-cyanx/50 pl-2">🤖 {p.ai_note}</p>}
                <GrokCall g={p.grok} />
                <Evidence p={p} />
                {owner ? (
                  <div className="flex gap-2 pt-1">
                    <button className="btn btn-primary !py-1 !text-xs" disabled={!!busy}
                            onClick={() => act(`/paper/supervisor/proposals/${p.id}/approve`, `a${p.id}`, `Approved: ${p.title}`)}>
                      {busy === `a${p.id}` ? "applying…" : "✓ Approve"}</button>
                    <button className="btn !py-1 !text-xs" disabled={!!busy}
                            onClick={() => act(`/paper/supervisor/proposals/${p.id}/reject`, `r${p.id}`, `Rejected: ${p.title}`)}>
                      ✕ Reject</button>
                  </div>
                ) : <div className="text-2xs text-dim">Only the owner can approve.</div>}
              </div>
            );
          })}
        </div>
      )}
      {log.length > 0 && (
        <div className="border-t border-line/50">
          <button className="w-full text-left px-4 py-2 text-xs text-dim hover:text-ink" onClick={() => setShowLog(!showLog)}
                  aria-expanded={showLog}>
            {showLog ? "▾" : "▸"} Decision log ({log.length})
          </button>
          {showLog && (
            <div className="px-4 pb-3 space-y-1">
              {log.map((p) => (
                <div key={p.id} className="text-xs space-y-0.5">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className={`badge ${STATUS[p.status] || "badge-gray"} !text-2xs`}>{p.status}</span>
                    {p.decided_by === "grok" && <span className="badge badge-violet !text-2xs">by Grok</span>}
                    <span className="text-ink/80">{p.title}</span>
                    <span className="text-2xs text-dim ml-auto">{p.decided_ts ? timeAgo(p.decided_ts) : ""}</span>
                    {owner && p.status === "approved" && p.decided_ts && Date.now() / 1000 - p.decided_ts < UNDO_H * 3600 && (
                      <button className="pill-mini !text-2xs" disabled={!!busy}
                              onClick={() => act(`/paper/supervisor/proposals/${p.id}/undo`, `u${p.id}`, `Undone: ${p.title}`)}>
                        {busy === `u${p.id}` ? "undoing…" : "↩ Undo"}</button>
                    )}
                  </div>
                  {p.decided_by === "grok" && p.grok?.reason && <div className="text-2xs text-dim pl-1">Grok: {p.grok.reason}</div>}
                </div>
              ))}
            </div>
          )}
        </div>
      )}
      <div className="px-4 py-2 text-2xs text-dim border-t border-line/50">
        Proposals expire after {data?.rules?.expire_h ?? 48}h; rejected ones aren&apos;t proposed again for {data?.rules?.repropose_after_h ?? 72}h.
        Challengers are built from what a strategy&apos;s losing trades had in common (post-mortems) and checked on past data first. Virtual funds only.
      </div>
    </Panel>
  );
}
