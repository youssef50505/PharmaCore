import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { DateField, fieldTextToIso, isoToFieldText } from './DateField';

vi.mock('@/shared/state/AppContext', () => ({ useApp: () => ({ lang: 'ar' }) }));

describe('date field text', () => {
  it('shows an ISO day as يوم/شهر/سنة with Arabic-Indic digits', () => {
    expect(isoToFieldText('2026-11-12', 'ar')).toBe('١٢/١١/٢٠٢٦');
    expect(isoToFieldText('2026-11-12', 'en')).toBe('12/11/2026');
    expect(isoToFieldText('', 'ar')).toBe('');
  });

  it('reads Arabic-Indic and Latin digits the same way', () => {
    expect(fieldTextToIso('١٢/١١/٢٠٢٦')).toBe('2026-11-12');
    expect(fieldTextToIso('12/11/2026')).toBe('2026-11-12');
    expect(fieldTextToIso('12-11-2026')).toBe('2026-11-12');
    expect(fieldTextToIso('1/2/26')).toBe('2026-02-01');
    expect(fieldTextToIso('')).toBe('');
  });

  it('refuses a day the calendar does not have instead of moving it', () => {
    expect(fieldTextToIso('٣١/٠٢/٢٠٢٦')).toBeNull();
    expect(fieldTextToIso('32/01/2026')).toBeNull();
    expect(fieldTextToIso('01/13/2026')).toBeNull();
    expect(fieldTextToIso('نهاردة')).toBeNull();
    expect(fieldTextToIso('12/11')).toBeNull();
  });
});

describe('<DateField>', () => {
  it('sends ISO when the cashier types an Arabic date', () => {
    const onChange = vi.fn();
    render(<DateField value="" onChange={onChange} ariaLabel="من تاريخ" data-testid="d" />);
    const box = screen.getByTestId('d');
    fireEvent.change(box, { target: { value: '١٢/١١/٢٠٢٦' } });
    fireEvent.blur(box);
    expect(onChange).toHaveBeenCalledWith('2026-11-12');
    expect((box as HTMLInputElement).value).toBe('١٢/١١/٢٠٢٦');
  });

  it('refuses an impossible date with an Arabic message and sends nothing', () => {
    const onChange = vi.fn();
    render(<DateField value="" onChange={onChange} ariaLabel="من تاريخ" data-testid="d" />);
    const box = screen.getByTestId('d');
    fireEvent.change(box, { target: { value: '٣١/٠٢/٢٠٢٦' } });
    fireEvent.blur(box);
    expect(onChange).not.toHaveBeenCalled();
    expect(screen.getByTestId('d-error').textContent).toContain('تاريخ غير صحيح');
    expect((box as HTMLInputElement).value).toBe('٣١/٠٢/٢٠٢٦');
  });

  it('follows the native picker and clears to an empty value', () => {
    const onChange = vi.fn();
    render(<DateField value="2026-11-12" onChange={onChange} ariaLabel="من تاريخ" data-testid="d" />);
    const native = screen.getByTestId('d-native') as HTMLInputElement;
    expect(native.value).toBe('2026-11-12');
    fireEvent.change(native, { target: { value: '2026-12-01' } });
    expect(onChange).toHaveBeenCalledWith('2026-12-01');
    fireEvent.change(screen.getByTestId('d'), { target: { value: '' } });
    fireEvent.blur(screen.getByTestId('d'));
    expect(onChange).toHaveBeenCalledWith('');
  });

  it('has a calendar button that opens the native picker', () => {
    render(<DateField value="2026-11-12" onChange={() => {}} ariaLabel="من تاريخ" data-testid="d" />);
    const native = screen.getByTestId('d-native') as HTMLInputElement;
    const showPicker = vi.fn();
    (native as unknown as { showPicker: () => void }).showPicker = showPicker;
    fireEvent.click(screen.getByTestId('d-picker-button'));
    expect(showPicker).toHaveBeenCalled();
  });
});
