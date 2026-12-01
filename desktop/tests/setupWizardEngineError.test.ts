/**
 * The wizard must not show the raw engine-start timeout to a pharmacist.
 * It maps the manager's "did not respond" message to localized text with a
 * retry path, and the wizard's setup runner widens the first-start budget.
 */
import { describe, expect, it } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const desktop = path.resolve(here, '..');
const wizardHtml = fs.readFileSync(path.join(desktop, 'assets', 'setup-wizard.html'), 'utf8');
const wizardTs = fs.readFileSync(path.join(desktop, 'src', 'setup', 'wizard.ts'), 'utf8');

describe('setup wizard engine-start failure handling', () => {
  it('maps the engine timeout to localized text with a retry instruction', () => {
    expect(wizardHtml).toContain('did not respond on');
    expect(wizardHtml).toContain('للمحاولة مرة أخرى');
    expect(wizardHtml).toContain('Press Finish to retry');
  });

  it('widens the first-start health budget for the setup-complete engine start', () => {
    expect(wizardTs).toMatch(/sidecar\.start\(next, \{ healthAttempts: (\d+) \}\)/);
    const attempts = Number(wizardTs.match(/healthAttempts: (\d+)/)![1]);
    expect(attempts).toBeGreaterThanOrEqual(120); // >= 60 s at the 500 ms poll interval
  });
});
