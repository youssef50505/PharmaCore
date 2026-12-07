/** The e-receipt UUID as it lands on the paper (#1826): four lines of sixteen, each its own LTR run. */
import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import ReceiptEtaBlock from './ReceiptEtaBlock';

const UUID = '5abd3954c3f6f94d27d88a0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f7a8b9c0d';
const FOUR = [0, 1, 2, 3].map((i) => UUID.slice(i * 16, i * 16 + 16));

function renderBlock() {
  render(
    <AppProvider>
      <ReceiptEtaBlock etaUuid={UUID} />
    </AppProvider>,
  );
  const block = screen.getByTestId('eta-uuid');
  const lines = Array.from(block.querySelectorAll('bdi')).map((l) => l.textContent || '');
  return { block, lines };
}

describe('the e-receipt UUID on the slip', () => {
  it('prints four lines of exactly sixteen characters that are the whole uuid', () => {
    const { block, lines } = renderBlock();
    // the message carries what the paper actually prints, so a regression names its own shape
    expect(lines, `the paper prints the uuid as ${JSON.stringify(block.textContent)}`).toEqual(FOUR);
    // nothing lost, nothing repeated: the paper carries the exact key ETA looks the receipt up by
    expect(lines.join('')).toBe(UUID);
    expect(lines.every((l) => l.length === 16)).toBe(true);
  });

  it('makes every line its own ltr run, so the order cannot flip inside Arabic text', () => {
    const { block } = renderBlock();
    const runs = Array.from(block.querySelectorAll('bdi'));
    expect(runs).toHaveLength(4);
    expect(runs.every((l) => l.getAttribute('dir') === 'ltr')).toBe(true);
  });

  it('carries no separators of its own', () => {
    const { lines } = renderBlock();
    // the label above the number is not part of it: the four lines joined are exactly the uuid, nothing between
    expect(lines.join('')).toMatch(/^[0-9a-f]{64}$/i);
  });
});
