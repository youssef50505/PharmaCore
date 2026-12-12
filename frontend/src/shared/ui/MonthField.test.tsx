import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { MonthField, isoToMonthText, monthTextToIso } from './MonthField';

vi.mock('@/shared/state/AppContext', () => ({ useApp: () => ({ lang: 'ar' }) }));

describe('month field text', () => {
  it('shows an ISO month as شهر/سنة with Arabic-Indic digits', () => {
    expect(isoToMonthText('2026-12', 'ar')).toBe('١٢/٢٠٢٦');
    expect(isoToMonthText('2026-12', 'en')).toBe('12/2026');
    expect(isoToMonthText('', 'ar')).toBe('');
  });

  it('reads Arabic-Indic and Latin digits, and refuses month 13', () => {
    expect(monthTextToIso('١٢/٢٠٢٦')).toBe('2026-12');
    expect(monthTextToIso('12/2026')).toBe('2026-12');
    expect(monthTextToIso('1/2026')).toBe('2026-01');
    expect(monthTextToIso('')).toBe('');
    expect(monthTextToIso('١٣/٢٠٢٦')).toBeNull();
    expect(monthTextToIso('12/26')).toBe('2026-12'); // two-digit year, same rule as the date field
  });
});

describe('<MonthField>', () => {
  it('sends ISO when an Arabic month is typed', () => {
    const onChange = vi.fn();
    render(<MonthField value="" onChange={onChange} ariaLabel="الشهر" data-testid="m" />);
    const box = screen.getByTestId('m');
    fireEvent.change(box, { target: { value: '١٢/٢٠٢٦' } });
    expect(onChange).toHaveBeenCalledWith('2026-12');
    expect((box as HTMLInputElement).value).toBe('١٢/٢٠٢٦');
  });

  it('refuses month 13 with an Arabic message and sends nothing', () => {
    const onChange = vi.fn();
    render(<MonthField value="" onChange={onChange} ariaLabel="الشهر" data-testid="m" />);
    const box = screen.getByTestId('m');
    fireEvent.change(box, { target: { value: '١٣/٢٠٢٦' } });
    fireEvent.blur(box);
    expect(onChange).not.toHaveBeenCalled();
    expect(screen.getByTestId('m-error').textContent).toContain('شهر غير صحيح');
  });

  it('follows the native month picker', () => {
    const onChange = vi.fn();
    render(<MonthField value="2026-12" onChange={onChange} ariaLabel="الشهر" data-testid="m" />);
    fireEvent.change(screen.getByTestId('m-native'), { target: { value: '2026-11' } });
    expect(onChange).toHaveBeenCalledWith('2026-11');
  });
});
