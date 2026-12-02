import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { MedImage, safeImageSrc } from './MedImage';

describe('safeImageSrc', () => {
  it('keeps shrinkImage data URLs, same-origin paths and http(s) URLs', () => {
    expect(safeImageSrc('data:image/jpeg;base64,xx')).toBe('data:image/jpeg;base64,xx');
    expect(safeImageSrc('/uploads/med.png')).toBe('/uploads/med.png');
    expect(safeImageSrc('https://cdn.example/p.png')).toBe('https://cdn.example/p.png');
    expect(safeImageSrc('http://localhost:8000/p.png')).toBe('http://localhost:8000/p.png');
  });

  it('drops script-capable and unexpected schemes', () => {
    expect(safeImageSrc('javascript:alert(1)')).toBeUndefined();
    expect(safeImageSrc('vbscript:msgbox(1)')).toBeUndefined();
    expect(safeImageSrc('file:///etc/passwd')).toBeUndefined();
    expect(safeImageSrc('data:text/html,<script>alert(1)</script>')).toBeUndefined();
    expect(safeImageSrc('  data:image/png;base64,ok  ')).toBe('data:image/png;base64,ok');
    expect(safeImageSrc('')).toBeUndefined();
    expect(safeImageSrc('https://x.example/<b>')).toBe('https://x.example/b');
    expect(safeImageSrc(null)).toBeUndefined();
  });
});

describe('MedImage', () => {
  it('renders the placeholder, not an img, for a rejected src', () => {
    const { container } = render(<MedImage src={'javascript:alert(1)'} name="Panadol" />);
    expect(container.querySelector('img')).toBeNull();
  });

  it('renders the img for an allowed src', () => {
    const { container } = render(<MedImage src="data:image/jpeg;base64,xx" name="Panadol" />);
    expect(container.querySelector('img')).not.toBeNull();
  });
});
