/**
 * First-run wizard username validation must match the IPC rule.
 *
 * Bug: the wizard let any username through every step and only failed at
 * Finish with a raw English IPC error ("InvalidIpcArgument: username may use
 * letters, digits, dot, dash and underscore only"). The wizard must validate
 * the username where it is entered, with the SAME rule as
 * validateSetupAdmin in src/ipc/validators.ts, and map InvalidIpcArgument
 * errors to friendly localized text.
 */
import { describe, expect, it } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const desktop = path.resolve(here, '..');
const wizardHtml = fs.readFileSync(path.join(desktop, 'assets', 'setup-wizard.html'), 'utf8');
const validatorsTs = fs.readFileSync(path.join(desktop, 'src', 'ipc', 'validators.ts'), 'utf8');

// The IPC rule, lifted from validators.ts so this test fails if either side drifts.
const ruleMatch = validatorsTs.match(/if \(!(\/\^\[a-zA-Z0-9_\.-\]\+\$\/)\.test\(ownerUsername\)\)/);
const ipcRule = ruleMatch ? ruleMatch[1] : null;

describe('setup wizard username validation', () => {
  it('validators.ts defines the IPC username rule this test guards', () => {
    expect(ipcRule).toBeTruthy();
    const re = /^[a-zA-Z0-9_.-]+$/;
    // The exact failure the owner hit: a normal Arabic full name is not a valid username.
    expect(re.test('يوسف حسن')).toBe(false);
    expect(re.test('youssef hassan')).toBe(false);
    expect(re.test('youssef.hassan-1_ok')).toBe(true);
  });

  it('wizard blocks Next at the account step with the same rule as the IPC validator', () => {
    expect(ipcRule).toBeTruthy();
    // Same regex source must gate the wizard's validate() path for ow-user.
    expect(wizardHtml).toContain(ipcRule);
    const gate = wizardHtml.match(/ow-user[\s\S]{0,400}msg\('[^']*Username:[^']*', 'bad'\)|msg\('[^']*Username:[^']*', 'bad'\)[\s\S]{0,400}ow-user/);
    expect(gate, 'wizard must show a localized allowed-characters message tied to the username field').toBeTruthy();
  });

  it('wizard validates the username live while typing, not only at Next', () => {
    expect(wizardHtml).toMatch(/\$\('ow-user'\)\.addEventListener\('input'/);
  });

  it('wizard maps InvalidIpcArgument errors to friendly localized text', () => {
    expect(wizardHtml).toContain('InvalidIpcArgument');
    // The known validator messages must have Arabic mappings.
    expect(wizardHtml).toContain('اسم المستخدم');
    expect(wizardHtml).toContain('كلمة المرور');
  });
});
