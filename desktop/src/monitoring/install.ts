/**
 * One call for the desktop shell's error path: the crash guards that keep the app alive, and the optional Sentry
 * report behind them. The guards go in first (synchronously), so a failure while the SDK loads is still logged.
 */
import { installProcessGuards } from '../window/crashRecovery';
import { captureException, initDesktopMonitoring } from './sentry';

export interface ErrorReportingOptions {
  version: string;
  proc: Pick<NodeJS.Process, 'on'>;
  logger: { info: (message: string) => void; error: (message: string) => void };
  env?: NodeJS.ProcessEnv;
}

/** Returns true when reporting is on. Without a DSN nothing is loaded and nothing is sent. */
export async function installErrorReporting(options: ErrorReportingOptions): Promise<boolean> {
  installProcessGuards(
    options.proc,
    (m) => options.logger.error(m),
    (err) => captureException(err),
  );
  return initDesktopMonitoring({ version: options.version, env: options.env, log: (m) => options.logger.info(m) });
}
