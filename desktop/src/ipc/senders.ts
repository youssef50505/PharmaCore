import { isLocalAssetPage, TrustContext } from '../security/navigation';
import { createSenderCheck, SenderCheck } from './guard';

/** `app`: the React app or a local page. `wizard`: only the local setup wizard page. Both need a top-level frame. */
export function createGuardedSenderChecks(ctx: TrustContext): { app: SenderCheck; wizard: SenderCheck } {
  const app = createSenderCheck(ctx);
  return {
    app,
    wizard: (event) => app(event) && isLocalAssetPage(event.senderFrame!.url, ctx.assetsDir) && /setup-wizard\.html$/.test(new URL(event.senderFrame!.url).pathname),
  };
}
