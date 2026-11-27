export interface ShutdownStep {
  name: string;
  run: () => Promise<void> | void;
}

export interface ShutdownOptions {
  steps: ShutdownStep[];
  /** Upper bound for the whole shutdown. A step that hangs must not keep the app from quitting. */
  timeoutMs?: number;
  onError?: (stepName: string, err: unknown) => void;
}

/**
 * Runs the shutdown steps in order, once. Electron does not wait for async `before-quit` listeners, so the
 * caller cancels the first quit, awaits `run()`, then quits again. Without that the engine can be killed
 * mid-write or left running as an orphan that holds the database and the port.
 */
export function createShutdown(options: ShutdownOptions): { run: () => Promise<void>; readonly done: boolean } {
  const timeoutMs = options.timeoutMs ?? 10_000;
  let promise: Promise<void> | null = null;
  let done = false;

  async function runSteps(): Promise<void> {
    for (const step of options.steps) {
      try {
        await step.run();
      } catch (err: unknown) {
        options.onError?.(step.name, err);
      }
    }
  }

  return {
    get done() {
      return done;
    },
    run(): Promise<void> {
      if (!promise) {
        let timer: NodeJS.Timeout | undefined;
        const limit = new Promise<void>((resolve) => {
          timer = setTimeout(() => {
            options.onError?.('timeout', new Error(`Shutdown exceeded ${timeoutMs}ms`));
            resolve();
          }, timeoutMs);
        });
        promise = Promise.race([runSteps(), limit]).finally(() => {
          if (timer) clearTimeout(timer);
          done = true;
        });
      }
      return promise;
    },
  };
}
