import { App, session, shell } from 'electron';
import { HardenableContents, hardenSession, SessionLike, hardenWebContents, TrustContext } from './navigation';

/**
 * Applies the window, navigation, permission and network rules to the whole app. Call once, after `app.whenReady`,
 * before any window is created. Every web contents created later (the main window, the hidden receipt window) is
 * locked down the same way.
 */
export function installSecurityPolicy(app: App, ctx: TrustContext, log: (message: string) => void): void {
  app.on('web-contents-created', (_event, contents) => {
    hardenWebContents(contents as unknown as HardenableContents, ctx, { openExternal: (url) => shell.openExternal(url), log });
  });
  // A certificate the system does not trust is never accepted, whatever the page says.
  app.on('certificate-error', (event, _contents, _url, _error, _certificate, callback) => {
    event.preventDefault();
    callback(false);
  });
  hardenSession(session.defaultSession as unknown as SessionLike, ctx, log);
}
