import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ScanBox } from '@/modules/catalog/components/ScanBox';
import type { ScanResult } from '@/modules/catalog/lib/scanBox';

// #1738: the scan wrote straight into the form, so a pharmacist who had already typed the strength had it replaced
// by whatever OCR guessed. Now nothing is written until they accept, and the preview shows the value and the
// confidence the parser computed.
const scanned: ScanResult = {
  name: 'PANADOL', nameAr: 'بنادول', active: 'Paracetamol', strength: '500 mg', form: 'Tablet', qty: '24 Tablets',
  conf: { name: 91, active: 68 }, activeSource: 'ingredient',
};

vi.mock('@/modules/catalog/lib/scanBox', async (orig) => ({ ...(await orig<any>()), scanBox: vi.fn(async () => scanned) }));

describe('ScanBox review step', () => {
  const realDecode = HTMLImageElement.prototype.decode;
  beforeEach(() => {
    (URL as any).createObjectURL = vi.fn(() => 'blob:x');
    (URL as any).revokeObjectURL = vi.fn();
    HTMLImageElement.prototype.decode = () => Promise.resolve();
  });
  afterEach(() => { HTMLImageElement.prototype.decode = realDecode; });

  const scan = async (container: HTMLElement) => {
    const input = container.querySelector('input[type=file]') as HTMLInputElement;
    fireEvent.change(input, { target: { files: [new File(['x'], 'box.png', { type: 'image/png' })] } });
    await waitFor(() => expect(screen.getByTestId('scan-preview')).toBeTruthy());
  };

  it('shows what it read with confidence and writes nothing before acceptance', async () => {
    const onResult = vi.fn();
    const { container } = render(<ScanBox lang="en" onResult={onResult} />);
    await scan(container);
    expect(onResult).not.toHaveBeenCalled();
    const preview = screen.getByTestId('scan-preview');
    expect(preview).toHaveTextContent('Paracetamol');
    expect(preview).toHaveTextContent('91% sure');
    expect(preview).toHaveTextContent('68% sure');
    // an inferred read must look different from an explicit "contains" read while reviewing (#1738)
    expect(preview).toHaveTextContent('Active ingredient · from ingredient line');
  });

  it('writes on accept and stays silent on discard', async () => {
    const onResult = vi.fn();
    const { container } = render(<ScanBox lang="en" onResult={onResult} />);
    await scan(container);
    fireEvent.click(screen.getByText('Discard'));
    expect(onResult).not.toHaveBeenCalled();
    expect(screen.queryByTestId('scan-preview')).toBeNull();

    await scan(container);
    fireEvent.click(screen.getByText(/Accept and fill/));
    expect(onResult).toHaveBeenCalledWith(scanned);
  });

  it('marks a field the pharmacist already filled as kept', async () => {
    const onResult = vi.fn();
    const { container } = render(<ScanBox lang="en" current={{ strength: '1 g' }} onResult={onResult} />);
    await scan(container);
    expect(screen.getByTestId('scan-preview')).toHaveTextContent('Kept — already filled');
    expect(screen.getByText('Accept and fill 4')).toBeTruthy();
  });
});
