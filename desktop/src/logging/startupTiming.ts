// Marks how long each step of the desktop start takes, so a slow first window on a real PC can be measured
// from desktop.log instead of guessed at. The origin is the moment this module is loaded, which is a few
// milliseconds into the process, so the numbers cover Electron boot as well as our own steps.

const PROCESS_ORIGIN = typeof performance !== 'undefined' ? performance.now() : Date.now();

export interface StartupMark {
  name: string;
  ms: number;
}

export class StartupTiming {
  private readonly marks: StartupMark[] = [];

  constructor(
    private readonly now: () => number = () => (typeof performance !== 'undefined' ? performance.now() : Date.now()),
    private readonly origin: number = PROCESS_ORIGIN,
  ) {}

  /** Records a step and returns the milliseconds since the process started. */
  mark(name: string): number {
    const ms = Math.max(0, Math.round(this.now() - this.origin));
    this.marks.push({ name, ms });
    return ms;
  }

  /** One log line: "splash 910ms, engine 4200ms". Empty until a step is marked. */
  summary(): string {
    return this.marks.map((m) => `${m.name} ${m.ms}ms`).join(', ');
  }

  elapsed(): number {
    return Math.max(0, Math.round(this.now() - this.origin));
  }
}
