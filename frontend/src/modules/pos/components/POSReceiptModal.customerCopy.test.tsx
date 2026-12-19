/**
 * What the customer's copy says, and what it does not (#2269, #2270, #2271).
 *
 * The slip that is handed over and printed is the `.print-area` node: the browser prints it, and the desktop bridge
 * prints `receiptRef.current.firstElementChild.outerHTML`. Three things were wrong with it and all three are about
 * what belongs on a document a customer keeps:
 *
 * - the tax was stored on the sale and never printed, so a taxable bill jumped from subtotal to total with the jump
 *   unexplained on a tax document (#2269);
 * - a walk-in sale printed four grey "N/A" lines for a customer it does not have (#2270);
 * - an operational warning for the pharmacist ("E-invoice: switched off in settings. This slip is NOT an
 *   e-receipt.") was printed inside the customer's copy (#2271). It belongs on the screen, not on the paper.
 */
import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSReceiptModal } from '@/modules/pos/components/POSReceiptModal';
import ReceiptEtaNotice from '@/modules/pos/components/ReceiptEtaNotice';
import type { SaleRecord } from '@/shared/types';

function sale(over: Partial<SaleRecord> = {}): SaleRecord {
  return {
    id: 900, invoice_number: 'INV-2026-0700', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي',
    customer_id: null, customer_name_en: '', customer_name_ar: '', cashier_id: 1,
    cashier_name_en: 'Dr. Omar', cashier_name_ar: 'د. عمر',
    subtotal: 22.8, discount_amount: 0, tax_amount: 3.19, total_amount: 25.99,
    total_cost: 15, profit: 10.99, amount_paid: 30, change_amount: 4.01, payment_method: 'cash',
    status: 'completed', loyalty_points_earned: 0, loyalty_points_redeemed: 0, notes: '',
    created_at: '2026-12-07T18:00:00Z',
    items: [{ id: 1, medicine_id: 10, medicine_name_en: 'Sunscreen SPF50', medicine_name_ar: 'واقي شمس',
              batch_number: 'B-1', quantity: 1, unit: 'box', unit_price: 22.8, line_total: 22.8 }],
    ...over,
  } as unknown as SaleRecord;
}

function renderSlip(props: { sale?: SaleRecord; etaNotice?: React.ReactNode } = {}) {
  return render(
    <AppProvider>
      <POSReceiptModal
        sale={props.sale ?? sale()}
        shop={{}}
        onClose={() => {}}
        etaNotice={props.etaNotice}
      />
    </AppProvider>,
  );
}

/** The node that is printed and handed over, which is what these tests are about. */
function printed(container: HTMLElement): HTMLElement {
  const area = container.querySelector('.print-area') as HTMLElement | null;
  if (!area) throw new Error('the slip has no .print-area to print');
  return area;
}

describe('the customer copy says what the bill is', () => {
  it('prints the tax as its own line, so the jump from subtotal to total is explained', () => {
    const { container } = renderSlip();
    const text = printed(container).textContent || '';
    expect(text).toContain('22.80');
    expect(text).toContain('25.99');
    const line = screen.getByTestId('receipt-tax-line');
    expect(line.textContent).toMatch(/Tax/i);
    expect(line.textContent).toContain('3.19');
    // the line sits between the subtotal and the total, where the arithmetic reads top to bottom
    const body = printed(container).textContent || '';
    expect(body.indexOf('3.19')).toBeLessThan(body.indexOf('25.99'));
  });

  it('prints no tax line on a bill that carries no tax', () => {
    const { container } = renderSlip({ sale: sale({ tax_amount: 0, total_amount: 22.8 }) });
    expect(screen.queryByTestId('receipt-tax-line')).toBeNull();
    expect(printed(container).textContent).not.toMatch(/Tax/i);
  });

  it('prints no customer lines at all for a walk-in sale', () => {
    const { container } = renderSlip();
    const text = printed(container).textContent || '';
    expect(text).not.toMatch(/N\/A/);
    expect(text).not.toMatch(/Customer code|Customer:|Phone:|Address:/);
  });

  it('prints the customer name when there is a customer, and no empty line beside it', () => {
    const { container } = renderSlip({
      // customer_name is the field the API sends for the sale's own name (the registered name or one the cashier
      // typed); it is empty on a walk-in, which is the gate the slip uses
      sale: sale({ customer_id: 7, customer_name: 'Hassan Ali', customer_name_en: 'Hassan Ali', customer_name_ar: 'حسن علي' }),
    });
    const text = printed(container).textContent || '';
    expect(text).toContain('Hassan Ali');
    expect(text).not.toMatch(/N\/A/);
  });

  it('keeps the e-invoice warning off the printed copy and on the screen', () => {
    const { container } = renderSlip({ etaNotice: <ReceiptEtaNotice eta={{ state: 'disabled' }} lang="en" /> });
    // on the screen: the pharmacist has to see it
    expect(screen.getByText(/switched off in settings/i)).toBeTruthy();
    // on the paper: no warning at all, and nothing that tells the customer his receipt is not a receipt
    const text = printed(container).textContent || '';
    expect(text).not.toMatch(/E-invoice/i);
    expect(text).not.toMatch(/NOT an e-receipt/i);
  });
});
