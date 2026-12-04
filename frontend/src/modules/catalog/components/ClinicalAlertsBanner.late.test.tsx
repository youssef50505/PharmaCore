import React from 'react';
import { beforeEach, describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ClinicalAlertsBanner, ClinicalAlert } from '@/modules/catalog/components/ClinicalAlertsBanner';

const warning: ClinicalAlert = { severity: 'warning', code: 'interaction', title_ar: 'تفاعل', title_en: 'Interaction', detail_ar: 'تفاصيل', detail_en: 'Take care with this pair', medicine_ids: [1] };

// D54: the banner opens by itself for a warning when it starts with one, but alerts reach it after the cart changes,
// so it started empty (collapsed) and a later warning stayed hidden behind the header.
describe('ClinicalAlertsBanner late alerts', () => {
  beforeEach(() => { localStorage.clear(); localStorage.setItem('pharmacore_lang', 'en'); });
  it('shows the detail of a warning that arrives after the first render', () => {
    const { rerender } = render(<AppProvider><ClinicalAlertsBanner alerts={[]} /></AppProvider>);
    rerender(<AppProvider><ClinicalAlertsBanner alerts={[warning]} /></AppProvider>);
    expect(screen.getByText('Take care with this pair')).toBeInTheDocument();
  });
});
