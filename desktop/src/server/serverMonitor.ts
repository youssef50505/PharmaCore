import { EventEmitter } from 'node:events';
import { probeHealth, readHealth, type ProbeFn } from './discovery';
import { compareServerVersion, versionMismatchMessage, versionNoteMessage, type VersionVerdict } from './versionGate';
import { serverDegradedMessage, serverOfflineMessage } from './stateMessages';

/**
 * Watches the LAN server for a POS terminal and says in one word whether the counter can sell:
 *
 *   online    /api/health answered 200 {status: ok} and the server runs a compatible version (`major.minor`); a
 *             patch or a missing version is allowed and only logged
 *   version_mismatch  the server is up and healthy on another `major.minor`: the counter must not sell, so the
 *             loopback proxy refuses the till's writes instead of letting the first sale fail with 422
 *   degraded  the API answers but its database does not (503, PostgreSQL stopped or restarting)
 *   offline   nothing PharmaCore answers (server PC off, cable out, wrong address), after `offlineAfter` misses in a row
 *   unknown   not checked yet
 *
 * A single lost packet never flips the state (hysteresis), a single good answer always brings it back.
 * While the server is down it is re-checked quickly with a growing pause (1 s, 2 s, 4 s ... up to `maxBackoffMs`)
 * so a restart is noticed within seconds without hammering a dead machine. Live traffic can report what it saw
 * (`reportFailure`) so the state does not wait for the next check.
 */

export type ServerState = 'unknown' | 'online' | 'degraded' | 'offline' | 'version_mismatch' | 'version_note';

/** One line for the log when the versions differ but selling is still allowed. */
function gateDetail(verdict: VersionVerdict, serverVersion: string | null, clientVersion: string): string {
  if (verdict === 'unknown') return `server declares no version (client ${clientVersion}); selling allowed`;
  if (verdict === 'patch') return `patch differs: server ${serverVersion ?? '?'}, client ${clientVersion}; selling allowed`;
  return `different major.minor: server ${serverVersion ?? '?'}, client ${clientVersion}; selling refused`;
}

export interface ServerSnapshot {
  state: ServerState;
  /** When the current state began (ms since epoch). */
  since: number;
  lastOkAt: number | null;
  lastCheckAt: number | null;
  consecutiveFailures: number;
  latencyMs: number | null;
  detail: string;
  /** The counter's own line while selling is still allowed (a patch gap, or a server that declares no version). */
  noteAr: string;
  noteEn: string;
  target: string;
  /** The version the server declared in its last answer, null when it declared none. */
  serverVersion: string | null;
  /** The version of this build, as the shell was started with. */
  clientVersion: string;
  /** What the version rule said about the last answer: ok / patch / unknown allow selling, mismatch refuses it. */
  versionVerdict: 'ok' | 'patch' | 'mismatch' | 'unknown';
}

export interface ServerMonitorOptions {
  getTarget: () => string;
  /** Pause between checks while online. */
  intervalMs?: number;
  offlineAfter?: number;
  maxBackoffMs?: number;
  timeoutMs?: number;
  probe?: ProbeFn;
  now?: () => number;
  /**
   * Version of this build. A LAN terminal passes the app version, and a server on anything else is refused.
   * Empty means "not configured": local-engine mode and unit tests build the monitor without it, and main.ts
   * always passes it (tests/versionGate.test.ts holds that wiring).
   */
  clientVersion?: string;
}

export class ServerMonitor extends EventEmitter {
  private readonly getTarget: () => string;
  private readonly intervalMs: number;
  private readonly offlineAfter: number;
  private readonly maxBackoffMs: number;
  private readonly timeoutMs: number;
  private readonly probe: ProbeFn;
  private readonly now: () => number;
  private readonly clientVersion: string;
  private timer: NodeJS.Timeout | null = null;
  private running = false;
  private checking: Promise<ServerSnapshot> | null = null;
  private snap: ServerSnapshot;

  constructor(options: ServerMonitorOptions) {
    super();
    this.getTarget = options.getTarget;
    this.intervalMs = Math.max(250, options.intervalMs ?? 5000);
    this.offlineAfter = Math.max(1, options.offlineAfter ?? 2);
    this.maxBackoffMs = Math.max(1000, options.maxBackoffMs ?? 10000);
    this.timeoutMs = Math.max(100, options.timeoutMs ?? 2500);
    this.probe = options.probe ?? probeHealth;
    this.now = options.now ?? Date.now;
    this.clientVersion = (options.clientVersion ?? '').trim();
    this.snap = { state: 'unknown', since: this.now(), lastOkAt: null, lastCheckAt: null, consecutiveFailures: 0, latencyMs: null, detail: '', noteAr: '', noteEn: '', target: '', serverVersion: null, clientVersion: this.clientVersion, versionVerdict: 'unknown' };
  }

  snapshot(): ServerSnapshot {
    return { ...this.snap };
  }

  start(): void {
    if (this.running) return;
    this.running = true;
    void this.checkNow();
  }

  stop(): void {
    this.running = false;
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
    // A stopped monitor has no opinion: forget any offline verdict it held, or the
    // loopback proxy keeps short-circuiting every API call to a 503 on stale state.
    // (Local-engine mode never runs this monitor; only LAN terminals do.)
    this.snap.state = 'unknown';
    this.snap.consecutiveFailures = 0;
    this.snap.detail = '';
    this.snap.noteAr = '';
    this.snap.noteEn = '';
    this.snap.latencyMs = null;
    this.snap.since = this.now();
  }

  /** One check now (joins a check already running). Reschedules the next one when started. */
  checkNow(): Promise<ServerSnapshot> {
    if (this.checking) return this.checking;
    this.checking = this.runCheck().finally(() => {
      this.checking = null;
    });
    return this.checking;
  }

  /** Live traffic saw the server fail (connection refused/reset/timeout): count it and re-check at once. */
  reportFailure(detail: string): void {
    // Not watching (local engine, or LAN watch stopped): live traffic must not build
    // an offline verdict that no probe will ever clear - that bricks the app with 503s.
    if (!this.running) return;
    this.applyFailure(detail);
    void this.checkNow();
  }

  /** Live traffic got a real answer from the server. */
  reportSuccess(): void {
    if (this.snap.state === 'offline' || this.snap.state === 'unknown') {
      if (this.running) void this.checkNow();
    }
  }

  private async runCheck(): Promise<ServerSnapshot> {
    const target = this.getTarget();
    const res = await this.probe(target, this.timeoutMs).catch(
      (e: unknown) => ({ status: 0, latencyMs: 0, body: '', error: e instanceof Error ? e.message : String(e) })
    );
    const at = this.now();
    this.snap.lastCheckAt = at;
    this.snap.target = target;
    const verdict = readHealth(res.status, res.body);
    this.snap.serverVersion = verdict.version ?? null;
    // A build that was not told its own version cannot gate (local engine, unit tests); a LAN terminal always is.
    const gate = this.clientVersion ? compareServerVersion(verdict.version, this.clientVersion) : 'ok';
    this.snap.versionVerdict = gate;
    if (verdict.isPharmaCore && verdict.healthy && gate === 'mismatch') {
      this.snap.lastOkAt = at;
      this.snap.consecutiveFailures = 0;
      this.transition('version_mismatch', versionMismatchMessage(verdict.version ?? null, this.clientVersion), res.latencyMs);
    } else if (verdict.isPharmaCore && verdict.healthy) {
      // `patch` and `unknown` are allowed on purpose (versionGate.ts): the counter keeps selling. The difference
      // still goes on the screen, as a quiet line, because a log line nobody reads is not a guard - and the pair of
      // numbers is what tells support which side has to move.
      if (gate === 'ok') {
        this.transition('online', 'ok', res.latencyMs);
      } else {
        this.transition('version_note', gateDetail(gate, verdict.version ?? null, this.clientVersion), res.latencyMs,
          versionNoteMessage(verdict.version ?? null, this.clientVersion));
      }
      this.snap.lastOkAt = at;
      this.snap.consecutiveFailures = 0;
    } else if (verdict.isPharmaCore) {
      this.snap.lastOkAt = at; // the process is alive; only its database is not
      this.snap.consecutiveFailures = 0;
      this.transition('degraded', 'database unavailable', res.latencyMs, serverDegradedMessage());
    } else {
      const detail = res.error ?? (res.status ? `not a PharmaCore server (HTTP ${res.status})` : 'no answer');
      this.snap.latencyMs = null;
      this.applyFailure(detail);
    }
    this.schedule();
    return this.snapshot();
  }

  private applyFailure(detail: string): void {
    this.snap.consecutiveFailures += 1;
    this.snap.detail = detail;
    // The counter's own sentence travels with the state, the way the version sentence does: the page has one place to
    // read it from, and a terminal on an older build of the page still shows nothing it has to invent.
    if (this.snap.consecutiveFailures >= this.offlineAfter) this.transition('offline', detail, null, serverOfflineMessage());
  }

  private transition(state: ServerState, detail: string, latencyMs: number | null, note: { ar: string; en: string } | null = null): void {
    this.snap.detail = detail;
    this.snap.noteAr = note?.ar ?? '';
    this.snap.noteEn = note?.en ?? '';
    this.snap.latencyMs = latencyMs;
    if (this.snap.state === state) return;
    this.snap.state = state;
    this.snap.since = this.now();
    this.emit('change', this.snapshot());
  }

  private schedule(): void {
    if (!this.running) return;
    if (this.timer) clearTimeout(this.timer);
    // A version mismatch is a definite answer from a live server, not a lost packet: re-check on the normal
    // interval so a fixed server is noticed within seconds, and never let it slide into the failure backoff.
    const steady = this.snap.state === 'online' || this.snap.state === 'version_mismatch'
      || this.snap.state === 'version_note'; // a live server on another release is a definite answer, not a lost packet
    const failures = this.snap.consecutiveFailures;
    const delay = steady
      ? this.intervalMs
      : Math.min(this.maxBackoffMs, 1000 * 2 ** Math.min(Math.max(failures - 1, 0), 10));
    this.timer = setTimeout(() => {
      this.timer = null;
      void this.checkNow();
    }, this.snap.state === 'degraded' ? Math.min(delay || 1000, 2000) : delay);
    this.timer.unref?.();
  }
}
