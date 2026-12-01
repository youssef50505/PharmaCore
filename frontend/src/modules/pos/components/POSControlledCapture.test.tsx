import React, { useState } from 'react';
import { beforeEach, describe, expect, it } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSControlledCapture, controlledMeds, nationalIdInput, rxComplete, rxPayload, EMPTY_RX, type RxCapture } from '@/modules/pos/components/POSControlledCapture';
import type { CartLine } from '@/modules/pos/components/POSCartTable';

const med = (id: number, controlled_class = '') => ({ id, name_en: `Med${id}`, name_ar: `دواء${id}`, controlled_class } as any);
const line = (id: number, cc = ''): CartLine => ({ lid: `l${id}`, medicine: med(id, cc), boxes: 1, strips: 0, tabs: 0, discount: 0 });
const full: RxCapture = { prescription_no: ' RX1 ', patient_name: 'Sara', patient_national_id: '29501011234567', prescriber_name: 'Dr A', prescriber_license: '' };

describe('controlled capture helpers', () => {
  it('lists each controlled medicine once and ignores the rest', () => {
    expect(controlledMeds([line(1), line(2, 'narcotic'), line(2, 'narcotic'), line(3, 'psychotropic')]).map((m) => m.id)).toEqual([2, 3]);
  });
  it('needs prescription no, patient, a 14 digit id and prescriber', () => {
    expect(rxComplete(full)).toBe(true);
    expect(rxComplete({ ...full, patient_national_id: '123' })).toBe(false);
    expect(rxComplete({ ...full, prescriber_name: ' ' })).toBe(false);
    expect(rxComplete(undefined)).toBe(false);
  });
  it('turns Arabic-Indic and Persian digits into ASCII and drops the rest', () => {
    expect(nationalIdInput('٢٩٥٠١٠١١٢٣٤٥٦٧')).toBe('29501011234567');
    expect(nationalIdInput('۲۹۵۰۱۰۱۱۲۳۴۵۶۷')).toBe('29501011234567');
    expect(nationalIdInput('12ab٣')).toBe('123');
    expect(nationalIdInput('')).toBe('');
  });
  it('builds the payload only for controlled lines, trimmed', () => {
    const p = rxPayload([line(1), line(2, 'narcotic')], { 1: full, 2: full });
    expect(Object.keys(p)).toEqual(['2']);
    expect(p[2].prescription_no).toBe('RX1');
  });
});

const Host: React.FC<{ cart: CartLine[] }> = ({ cart }) => {
  const [rx, setRx] = useState<Record<number, RxCapture>>({});
  return <><POSControlledCapture cart={cart} rx={rx} setRx={setRx} /><output data-testid="state">{JSON.stringify(rx)}</output></>;
};

describe('POSControlledCapture', () => {
  beforeEach(() => { localStorage.clear(); localStorage.setItem('pharmacore_lang', 'en'); });
  it('renders nothing without controlled lines', () => {
    const { container } = render(<AppProvider><Host cart={[line(1)]} /></AppProvider>);
    expect(container.querySelector('fieldset')).toBeNull();
  });
  it('captures fields, keeps only digits in the national id and flags a short id', () => {
    render(<AppProvider><Host cart={[line(7, 'narcotic')]} /></AppProvider>);
    expect(screen.getByText(/incomplete/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Med7: Patient national ID'), { target: { value: '12ab3' } });
    expect(screen.getByRole('alert')).toHaveTextContent('14 digits');
    expect(JSON.parse(screen.getByTestId('state').textContent!)[7]).toMatchObject({ patient_national_id: '123', patient_name: EMPTY_RX.patient_name });
  });
  it('accepts a national id typed with Arabic-Indic digits', () => {
    render(<AppProvider><Host cart={[line(7, 'narcotic')]} /></AppProvider>);
    fireEvent.change(screen.getByLabelText('Med7: Patient national ID'), { target: { value: '٢٩٥٠١٠١١٢٣٤٥٦٧' } });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(JSON.parse(screen.getByTestId('state').textContent!)[7]).toMatchObject({ patient_national_id: '29501011234567' });
  });
});
