import { IPC_CHANNELS } from '../shared/channels';

// Opt-in stdin navigation driver for no-CDP leak soaks. When PHARMACORE_SOAK_STDIN_NAV=1,
// reads lines of the form "nav <pageId>" from stdin and forwards them through the same
// pharmacore:navigate channel the tray menu uses. Lets a harness drive real SPA navigation
// with no DevTools/CDP session attached, which separates app-side retention from
// inspector-held node pinning during memory-leak hunts. No effect when unset.
export function installSoakNavStdin(navigate: (pageId: string) => void, log: (msg: string) => void): void {
  if (process.env.PHARMACORE_SOAK_STDIN_NAV !== '1') return;
  let buf = '';
  process.stdin.setEncoding('utf8');
  process.stdin.on('data', (chunk: string) => {
    buf += chunk;
    let idx = buf.indexOf('\n');
    while (idx >= 0) {
      const line = buf.slice(0, idx).trim();
      buf = buf.slice(idx + 1);
      const match = /^nav ([a-z0-9-]{1,32})$/.exec(line);
      if (match) navigate(match[1]);
      idx = buf.indexOf('\n');
    }
  });
  process.stdin.resume();
  log(`soak stdin nav driver listening on ${IPC_CHANNELS.NAVIGATE}`);
}
