import { useCallback, useEffect, useState } from "react";
import { api, streamBriefing, type ChatEvent, type GitHubStatus, type PcHealth, type PhoneStatus, type Reliability, type Today } from "../api";
import RichText from "../components/RichText";
import Steps from "../components/Steps";
import Icon, { type IconName } from "../components/Icon";

const KIND_ICON: Record<string, IconName> = {
  briefing: "sun", eval: "flask", recap: "flag", reminder: "bell", prompt: "clock", backup: "save", health: "shield",
};
const SYSTEM_JOBS = ["briefing", "eval", "recap", "backup", "health"]; // Vision's own jobs: switch off, never delete

export default function TodayPage({ onChange }: { onChange: () => void }) {
  const [today, setToday] = useState<Today | null>(null);
  const [pc, setPc] = useState<PcHealth | null>(null);
  const [request, setRequest] = useState("");
  const [busy, setBusy] = useState("");
  const [events, setEvents] = useState<ChatEvent[]>([]);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    const t = await api.today();
    setToday(t);
    if (t.unread) {
      await api.readNotifications(); // seen now
      onChange();
    }
  }, [onChange]);

  const loadPc = useCallback(async () => setPc(await api.pc()), []);

  useEffect(() => {
    load().catch((e) => setError(String(e)));
    loadPc().catch((e) => setError(String(e)));
  }, [load, loadPc]);

  const act = async (label: string, fn: () => Promise<unknown>) => {
    setBusy(label);
    setError("");
    try {
      await fn();
      await load();
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy("");
    }
  };

  const briefingNow = () =>
    act("briefing", async () => {
      const seen: ChatEvent[] = [];
      setEvents([]);
      await streamBriefing((e) => {
        if (e.type === "error") setError(e.message);
        seen.push(e);
        setEvents([...seen]);
      });
    });

  const addJob = () =>
    act("add", async () => {
      await api.addJob(request.trim());
      setRequest("");
    });

  return (
    <div className="page wide">
      <div className="row">
        <h2 className="grow">Today</h2>
        <label className={`cloud-toggle ${today?.paused ? "on" : ""}`} title="Stop all scheduled tasks and topic checks until you switch this off">
          <input type="checkbox" checked={!!today?.paused} onChange={(e) => act("pause", () => api.pause(e.target.checked))} />
          <Icon name="pause" /> Pause scheduled tasks
        </label>
        <button className="btn primary" onClick={briefingNow} disabled={!!busy}>
          {busy === "briefing" ? "Building…" : <><Icon name="sun" /> Briefing now</>}
        </button>
      </div>
      {(busy === "briefing" || events.length > 0) && <Steps events={events} live={busy === "briefing"} />}
      {error && <div className="error"><Icon name="alert" /> {error}</div>}

      <div className="library-layout today-layout">
        <div className="library-list">
          <div className="card">
            <h3>Scheduled tasks</h3>
            <div className="row">
              <input className="grow" value={request} disabled={!!busy}
                placeholder="e.g. “every Monday at 9 check the news about Qt” or “remind me in 20 minutes to stretch”"
                onChange={(e) => setRequest(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && request.trim().length > 4 && addJob()} />
              <button className="btn" onClick={addJob} disabled={!!busy || request.trim().length < 5}>
                {busy === "add" ? "…" : "Add"}
              </button>
            </div>
            {today?.jobs.length === 0 && <p className="muted">Nothing scheduled.</p>}
            {today?.jobs.map((j) => (
              <div key={j.id} className={`job ${j.enabled ? "" : "disabled"}`}>
                <div className="row">
                  <span title={j.kind} className="accent"><Icon name={KIND_ICON[j.kind] ?? "clock"} /></span>
                  <b className="grow ellipsis" title={j.payload}>{j.title}</b>
                  <input type="checkbox" title="On / off" checked={j.enabled}
                    onChange={(e) => act("job", () => api.setJob(j.id, e.target.checked))} />
                  <button className="icon-btn" title="Run now" onClick={() => act("job", () => api.runJob(j.id))}><Icon name="play" /></button>
                  {!SYSTEM_JOBS.includes(j.kind) && (
                    <button className="icon-btn" title="Delete" onClick={() => confirm(`Delete “${j.title}”?`) && act("job", () => api.deleteJob(j.id))}><Icon name="trash" /></button>
                  )}
                </div>
                <div className="muted small">
                  {j.when}
                  {j.enabled && j.next_run ? ` · next ${j.next_run.slice(5, 16)}` : ""}
                  {j.payload && !SYSTEM_JOBS.includes(j.kind) ? ` · “${j.payload}”` : ""}
                </div>
              </div>
            ))}
          </div>

          <div className="card">
            <div className="row">
              <h3 className="grow">PC health</h3>
              <button className="icon-btn" title="Refresh" onClick={() => loadPc()}><Icon name="refresh" /></button>
            </div>
            {pc ? <Health pc={pc} /> : <p className="muted">Loading…</p>}
          </div>

          <ReliabilityCard />

          <GitHubCard />

          <PhoneCard />

          <div className="card">
            <h3>Notifications</h3>
            {today?.notifications.length === 0 && <p className="muted">None yet.</p>}
            {today?.notifications.map((n) => (
              <div key={n.id} className={`notice ${n.read ? "" : "unread"}`}>
                <div className="row">
                  <b className="grow">{n.title}</b>
                  <span className="muted small">{n.created_at.slice(5, 16)}</span>
                </div>
                <div className="small pre">{n.body}</div>
              </div>
            ))}
          </div>
        </div>

        <div className="library-view">
          {today?.briefing ? (
            <article className="card report">
              <div className="muted small">{today.briefing.created_at.slice(0, 16)} · {today.briefing.seconds}s</div>
              <h3>{today.briefing.title}</h3>
              <RichText text={today.briefing.answer ?? ""} />
            </article>
          ) : (
            <p className="muted">No briefing yet. It arrives every day at the time set in config.yaml, or click “Briefing now”.</p>
          )}
        </div>
      </div>
    </div>
  );
}

/** Phase 8: is Vision watched, healthy, and backed up? */
function ReliabilityCard() {
  const [r, setR] = useState<Reliability | null>(null);
  const [busy, setBusy] = useState("");
  const [note, setNote] = useState("");

  const load = useCallback(() => api.reliability().then(setR).catch((e) => setNote(String(e))), []);
  useEffect(() => { load(); }, [load]);

  const run = (label: string, fn: () => Promise<unknown>, done: string) => {
    setBusy(label);
    setNote("");
    fn().then(() => setNote(done)).catch((e) => setNote(String(e))).finally(() => { setBusy(""); load(); });
  };

  const restore = (date: string) => {
    if (!confirm(`Restore the backup of ${date}? Vision stops, keeps a copy of today's state, puts the backup back and starts again. You approve it in Approvals.`)) return;
    run("restore", () => api.restore(date), "Restore asked: approve it in Approvals (or on your phone).");
  };

  const failed = r?.health?.results.filter((x) => !x.ok) ?? [];
  const last = r?.backups[0];
  return (
    <div className="card">
      <div className="row">
        <h3 className="grow">Reliability</h3>
        <button className="icon-btn" title="Run the health checks now" disabled={!!busy}
          onClick={() => run("check", api.healthCheck, "Health checks done.")}>
          <Icon name={busy === "check" ? "hourglass" : "refresh"} />
        </button>
      </div>
      {!r ? (
        <p className="muted">Loading…</p>
      ) : (
        <div className="setup">
          <div>
            <Mark ok={r.watchdog} n={1} /> <b>Watchdog</b>{" "}
            <span className="muted">
              {r.watchdog ? "on: starts at login, back within 5 minutes if Vision stops" : "off: run python vision.py autostart on"}
              {r.week.restarts_after_crash ? ` · ${r.week.restarts_after_crash} restart(s) after a crash this week` : ""}
            </span>
          </div>
          <div>
            <Mark ok={!!r.health && failed.length === 0} n={2} /> <b>Health</b>{" "}
            <span className="muted">
              {!r.health ? "first check a few minutes after start" : failed.length === 0
                ? `all ${r.health.results.length} checks passed · ${r.health.created_at.slice(5, 16)}`
                : `${failed.length} failing · ${r.health.created_at.slice(5, 16)}`}
            </span>
            {failed.map((f) => (
              <div key={f.name} className="warn-text small"><Icon name="alert" /> {f.name}: {f.detail}</div>
            ))}
          </div>
          <div>
            <Mark ok={!!last} n={3} /> <b>Backup</b>{" "}
            <span className="muted">
              {last ? `last ${last.date} (${last.size_mb} MB) · ${r.backups.length} kept in ${r.backup_dir}` : `none yet in ${r.backup_dir}`}
            </span>
            {r.disk.same_disk && <div className="warn-text small"><Icon name="alert" /> {r.disk.detail}: a disk failure would take the backups too</div>}
            {r.week.backup_errors.map((e, i) => <div key={i} className="warn-text small"><Icon name="alert" /> {e.error}</div>)}
            <div className="row">
              <button className="btn" disabled={!!busy} onClick={() => run("backup", api.backupNow, "Backup done.")}>
                <Icon name="save" /> {busy === "backup" ? "Backing up…" : "Back up now"}
              </button>
              {r.backups.length > 0 && (
                <select value="" disabled={!!busy} title="Put a backup back (needs your approval)"
                  onChange={(e) => e.target.value && restore(e.target.value)}>
                  <option value="">Restore…</option>
                  {r.backups.map((b) => <option key={b.date} value={b.date}>{b.date} · {b.size_mb} MB</option>)}
                </select>
              )}
            </div>
          </div>
          {note && <div className="muted small">{note}</div>}
        </div>
      )}
    </div>
  );
}

const ALERT_ICON: Record<string, IconName> = { ci_failed: "alert", issue: "flag", pr: "merge", notification: "bell" };
const ALERT_STATUS: Record<string, string> = {
  held: "arrived during quiet hours",
  fixing: "the Coder is fixing it…",
  fix_ready: "tests pass: waiting for your approval (Approvals tab)",
  fixed: "pull request opened",
  fix_failed: "fix failed",
  not_pushed: "fix not pushed",
};

/** GitHub alerts (core/watcher.py): failed CI runs, new issues and PRs, mentions. */
function GitHubCard() {
  const [gh, setGh] = useState<GitHubStatus | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(() => api.github().then(setGh).catch((e) => setError(String(e))), []);
  useEffect(() => {
    load();
  }, [load]);

  const run = async (key: string, fn: () => Promise<unknown>) => {
    setBusy(key);
    setError("");
    try {
      await fn();
      await load();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy("");
    }
  };

  return (
    <div className="card">
      <div className="row">
        <h3 className="grow">GitHub</h3>
        <button className="icon-btn" title="Check now" disabled={!!busy} onClick={() => run("check", api.githubCheck)}>
          <Icon name="refresh" />
        </button>
      </div>
      {gh && (
        <div className="muted small">
          {!gh.enabled
            ? "Watcher off (watch.github.enabled in config.yaml)."
            : `${gh.repos.join(", ")} · every ${gh.every_minutes} min`
              + (gh.quiet_hours ? ` · quiet ${gh.quiet_hours} (held for the briefing)` : "")
              + (gh.last_ok ? ` · checked ${gh.last_ok.slice(11, 16)}` : "")}
        </div>
      )}
      {(error || gh?.error) && <div className="error"><Icon name="alert" /> {error || gh?.error}</div>}
      {gh?.alerts.length === 0 && <p className="muted">Nothing new.</p>}
      {gh?.alerts.map((a) => (
        <div key={a.id} className="notice">
          <div className="row">
            <span className="accent"><Icon name={ALERT_ICON[a.kind] ?? "bell"} /></span>
            <b className="grow ellipsis" title={a.title}>{a.headline}</b>
            <span className="muted small">{a.created_at.slice(5, 16)}</span>
          </div>
          <div className="small">
            {a.url ? <a href={a.url} target="_blank" rel="noreferrer">{a.title}</a> : a.title}
            <span className="muted"> · {a.repo}{a.author ? ` · ${a.author}` : ""}</span>
          </div>
          {a.kind === "ci_failed" && !a.own && (
            <div className="muted small">Not your branch: report only (its log is never given to the Coder).</div>
          )}
          {(ALERT_STATUS[a.status] || a.note) && (
            <div className="muted small">{ALERT_STATUS[a.status]}{a.note ? ` · ${a.note}` : ""}</div>
          )}
          {a.actions.length > 0 && (
            <div className="row">
              {a.actions.map((x) => (
                <button key={x.name} className={`btn ${x.name === "fix" ? "primary" : ""}`} disabled={!!busy}
                  onClick={() => run(a.id + x.name, () => api.githubAction(a.id, x.name))}>
                  {busy === a.id + x.name ? "…" : x.label}
                </button>
              ))}
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

/** Phone and voice status, with the next setup step when something is missing. */
function PhoneCard() {
  const [phone, setPhone] = useState<PhoneStatus | null>(null);
  const [voice, setVoice] = useState<{ state: string; hotkey?: string; wake_word?: boolean; models: boolean } | null>(null);
  const [note, setNote] = useState("");

  useEffect(() => {
    api.phone().then(setPhone).catch(() => {});
    api.voice().then(setVoice).catch(() => {});
  }, []);

  const ts = phone?.tailscale;
  const hotkey = voice?.hotkey?.replace(/[<>]/g, "").replace(/\+/g, " + ");
  return (
    <div className="card">
      <h3>Phone and voice</h3>
      {!phone ? (
        <p className="muted">Loading…</p>
      ) : (
        <div className="setup">
          <div>
            <Mark ok={!!ts?.online} n={1} /> <b>Tailscale</b>{" "}
            {!ts?.installed
              ? <span className="muted">not installed: get it on tailscale.com for this PC and your phone, same account</span>
              : !ts.online
                ? <span className="muted">installed but signed out: open Tailscale and sign in</span>
                : <span className="muted">connected</span>}
          </div>
          <div>
            <Mark ok={!!phone.dashboard_url} n={2} /> <b>Dashboard on the phone</b>{" "}
            {phone.dashboard_url
              ? <a href={phone.dashboard_url} target="_blank" rel="noreferrer">{phone.dashboard_url}</a>
              : <span className="muted">run <code>python vision.py phone setup</code></span>}
          </div>
          <div>
            <Mark ok={phone.ntfy.enabled} n={3} /> <b>Push notifications</b>{" "}
            {phone.ntfy.enabled ? (
              <>
                <span className="muted">
                  in the ntfy app (server {phone.ntfy.server}), topic name only:{" "}
                  <code className="secret">{phone.ntfy.topic}</code>
                </span>
                <div className="row">
                  <a className="btn" href={phone.ntfy.app_link} title="On the phone: opens the ntfy app with this topic">
                    <Icon name="phone" /> Subscribe in ntfy
                  </a>
                  <button className="btn" onClick={() => navigator.clipboard?.writeText(phone.ntfy.topic).then(() => setNote("Topic copied"))}>
                    Copy topic
                  </button>
                  <button className="btn" onClick={() => api.phoneTest().then(() => setNote("Test push sent")).catch((e) => setNote(String(e)))}>
                    Send a test push
                  </button>
                </div>
                {note && <div className="muted small">{note}</div>}
              </>
            ) : (
              <span className="muted">run <code>python vision.py phone setup</code></span>
            )}
          </div>
          <div>
            <Mark ok={!!voice?.state && voice.state !== "off"} n={4} /> <b>Voice on this PC</b>{" "}
            <span className="muted">
              {voice?.state && voice.state !== "off"
                ? `${voice.state} · press ${hotkey}${voice.wake_word ? " or say “Vision, …”" : ""}`
                : voice?.models ? "starts with the tray app (python vision.py tray)" : "voice models missing (models/)"}
            </span>
          </div>
        </div>
      )}
    </div>
  );
}

/** A setup step: its number, or a check once done. */
function Mark({ ok, n }: { ok: boolean; n: number }) {
  return <span className={`mark ${ok ? "done" : ""}`}>{ok ? <Icon name="check" /> : n}</span>;
}

function Meter({ label, percent, detail }: { label: string; percent: number; detail: string }) {
  const level = percent >= 90 ? "bad" : percent >= 75 ? "warn" : "ok";
  return (
    <div className="meter">
      <div className="row small">
        <span className="grow">{label}</span>
        <span className="muted">{detail}</span>
      </div>
      <div className="bar"><div className={`fill ${level}`} style={{ width: `${Math.min(100, percent)}%` }} /></div>
    </div>
  );
}

function Health({ pc }: { pc: PcHealth }) {
  return (
    <div className="health">
      <Meter label="CPU" percent={pc.cpu_percent} detail={`${pc.cpu_percent.toFixed(0)}%`} />
      <Meter label="Memory" percent={pc.memory.percent} detail={`${pc.memory.used_gb} / ${pc.memory.total_gb} GB`} />
      {pc.disks.map((d) => (
        <Meter key={d.drive} label={`Disk ${d.drive}`} percent={d.used_percent} detail={`${d.free_gb} GB free`} />
      ))}
      {pc.gpu && (
        <Meter label={`GPU · ${pc.gpu.temperature_c} °C`} percent={pc.gpu.load_percent}
          detail={`${pc.gpu.memory_used_gb} / ${pc.gpu.memory_total_gb} GB`} />
      )}
      <div className="muted small">
        {pc.battery ? `Battery ${pc.battery.percent}% ${pc.battery.plugged_in ? "(plugged in)" : ""} · ` : ""}
        up {pc.uptime_hours} h · busiest: {pc.top_memory.slice(0, 3).map((p) => `${p.name} ${p.memory_gb} GB`).join(", ")}
      </div>
      {pc.warnings.map((w) => (
        <div key={w} className="warn-text small"><Icon name="alert" /> {w}</div>
      ))}
    </div>
  );
}
