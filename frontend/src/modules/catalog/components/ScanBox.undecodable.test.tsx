import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ScanBox } from '@/modules/catalog/components/ScanBox';

// D60: a photo the browser cannot decode (a HEIC file, a broken image) made img.decode() reject inside onFile,
// which had no catch: nothing was shown and the person did not know why the form stayed empty.
describe('ScanBox with a photo that cannot be decoded', () => {
  const realDecode = HTMLImageElement.prototype.decode;
  beforeEach(() => {
    (URL as any).createObjectURL = vi.fn(() => 'blob:x');
    (URL as any).revokeObjectURL = vi.fn();
    HTMLImageElement.prototype.decode = () => Promise.reject(new Error('The source image cannot be decoded.'));
  });
  afterEach(() => { HTMLImageElement.prototype.decode = realDecode; });

  it('tells the person the photo could not be read', async () => {
    const onResult = vi.fn();
    const { container } = render(<ScanBox lang="en" onResult={onResult} />);
    const input = container.querySelector('input[type=file]') as HTMLInputElement;
    fireEvent.change(input, { target: { files: [new File(['x'], 'box.heic', { type: 'image/heic' })] } });
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent(/could not|failed/i));
    expect(onResult).not.toHaveBeenCalled();
  });
});
