import { isTrustedPageUrl, TrustContext } from '../security/navigation';

/**
 * Who may call the main process. Every handler checks the frame that sent the message: it must be the top-level
 * frame of one of our own pages. A page the window should never have shown, or an iframe inside one, is refused
 * even if it somehow got hold of the bridge.
 */

export interface SenderFrameLike {
  url: string;
  parent?: unknown | null;
}

export interface IpcEventLike {
  senderFrame?: SenderFrameLike | null;
}

export type SenderCheck = (event: IpcEventLike) => boolean;

export function createSenderCheck(ctx: TrustContext): SenderCheck {
  return (event) => {
    const frame = event?.senderFrame;
    if (!frame || typeof frame.url !== 'string') return false;
    if (frame.parent) return false;
    return isTrustedPageUrl(frame.url, ctx);
  };
}

export class UntrustedSenderError extends Error {
  constructor(channel: string) {
    super(`Refused ${channel}: the request did not come from the application window`);
    this.name = 'UntrustedSenderError';
  }
}

export interface IpcMainLike {
  handle: (channel: string, listener: (event: any, ...args: any[]) => unknown) => void;
}

export type GuardedHandle = <A extends unknown[], R>(
  channel: string,
  handler: (event: any, ...args: A) => R | Promise<R>
) => void;

/** `ipcMain.handle` that refuses untrusted senders before the handler runs and logs what it refused. */
export function createGuardedHandle(ipc: IpcMainLike, check: SenderCheck, log?: (message: string) => void): GuardedHandle {
  return (channel, handler) => {
    ipc.handle(channel, (event, ...args) => {
      if (!check(event)) {
        log?.(`Refused ${channel} from ${event?.senderFrame?.url ? 'an untrusted page' : 'an unknown sender'}`);
        throw new UntrustedSenderError(channel);
      }
      return handler(event, ...(args as any));
    });
  };
}
