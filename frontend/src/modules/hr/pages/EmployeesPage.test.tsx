import React from 'react';
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { EmployeesPage } from '@/modules/hr/pages/EmployeesPage';
import { json } from '@/test/helpers';


const staff = [
  { id: 1, username: 'admin', full_name_en: 'Boss', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', phone: '', salary: 0, is_active: true, shift_schedule: '' },
  { id: 2, username: 'cashier', full_name_en: 'Cash', full_name_ar: 'كاشير', role: 'assistant', has_pin: true, branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', phone: '', salary: 5000, is_active: true, shift_schedule: '' },
];

function setup(manageStaff: boolean) {
  const user = {
    id: 1, username: 'admin', full_name_en: 'Boss', full_name_ar: 'المدير', role: manageStaff ? 'admin' : 'shift_manager',
    branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '',
    permissions: { pages: ['employees'], manage_staff: manageStaff, view_staff: true },
  };
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/users')) return Promise.resolve(json(200, staff));
    if (url.includes('/api/branches')) return Promise.resolve(json(200, []));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
    return Promise.resolve(json(200, []));
  }));
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', 'en');
  render(<AppProvider><EmployeesPage /></AppProvider>);
}

describe('EmployeesPage staff management', () => {
  beforeEach(() => localStorage.clear());

  it('lets a manager change roles with named selects, but never his own', async () => {
    setup(true);
    await waitFor(() => expect(screen.getByLabelText('Role for Cash')).toBeInTheDocument());
    expect(screen.queryByLabelText('Role for Boss')).not.toBeInTheDocument();
  });


  it('saving an unchanged attendance correction sends no PUT (same-minute records)', async () => {
    const rec = {
      id: 9, user_id: 2, user_name_en: 'Cash', user_name_ar: 'كاشير', role: 'assistant',
      branch_name_en: 'Main', work_date: '2026-11-27',
      check_in: '2026-11-27T09:15:38.622', check_out: '2026-11-27T09:15:40.100',
      hours: 0, open: false, shift_name: 'Morning', status: 'present',
    };
    const puts: string[] = [];
    const user = {
      id: 1, username: 'admin', full_name_en: 'Boss', full_name_ar: 'المدير', role: 'admin',
      branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '',
      permissions: { pages: ['employees'], manage_staff: true, view_staff: true },
    };
    vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/api/users')) return Promise.resolve(json(200, staff));
      if (url.includes('/api/branches')) return Promise.resolve(json(200, []));
      if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
      if (url.includes('/api/attendance')) {
        if (init?.method === 'PUT') { puts.push(url); return Promise.resolve(json(200, rec)); }
        return Promise.resolve(json(200, [rec]));
      }
      return Promise.resolve(json(200, []));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
    render(<AppProvider><EmployeesPage /></AppProvider>);

    const pencil = await screen.findByTitle('Correct times');
    pencil.click();
    const save = await screen.findByRole('button', { name: 'Save' });
    save.click();
    await screen.findByText('Attendance corrected');
    expect(puts).toHaveLength(0);
  });

  it('sends the wall clock the owner typed, not a browser-timezone instant', async () => {
    const rec = {
      id: 9, user_id: 2, user_name_en: 'Cash', user_name_ar: 'كاشير', role: 'assistant',
      branch_name_en: 'Main', work_date: '2026-11-27',
      check_in: '2026-11-27T09:15:00', check_out: '2026-11-27T17:00:00',
      hours: 7.75, open: false, shift_name: 'Morning', status: 'present',
    };
    const bodies: any[] = [];
    const user = {
      id: 1, username: 'admin', full_name_en: 'Boss', full_name_ar: 'المدير', role: 'admin',
      branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '',
      permissions: { pages: ['employees'], manage_staff: true, view_staff: true },
    };
    vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/api/users')) return Promise.resolve(json(200, staff));
      if (url.includes('/api/branches')) return Promise.resolve(json(200, []));
      if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
      if (url.includes('/api/attendance')) {
        if (init?.method === 'PUT') { bodies.push(JSON.parse(String(init.body))); return Promise.resolve(json(200, rec)); }
        return Promise.resolve(json(200, [rec]));
      }
      return Promise.resolve(json(200, []));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
    render(<AppProvider><EmployeesPage /></AppProvider>);

    (await screen.findByTitle('Correct times')).click();
    const save = await screen.findByRole('button', { name: 'Save' });
    const checkIn = document.querySelector('input[type="datetime-local"]') as HTMLInputElement;
    fireEvent.change(checkIn, { target: { value: '2026-11-27T08:15' } });
    fireEvent.click(save);
    await screen.findByText('Attendance corrected');

    // the pharmacy's wall clock goes over as typed; a timezone instant would shift the time
    expect(bodies).toHaveLength(1);
    expect(bodies[0].check_in).toBe('2026-11-27T08:15');
  });

  it('reopening the leave dialog never shows leaves left over from the previous open', async () => {
    setup(true);
    const leave = { id: 5, user_id: 2, date_from: '2026-11-20', date_to: '2026-11-21', kind: 'vacation', hours: null, note: 'old-note-xyz' };
    let leaveCalls = 0;
    const base = (fetch as any).getMockImplementation();
    vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
      if (String(url).includes('/api/leaves?')) {
        leaveCalls += 1;
        return leaveCalls === 1 ? Promise.resolve(json(200, [leave])) : Promise.resolve(json(500, { detail: 'boom' }));
      }
      return base(url, init);
    }));
    const open = await screen.findByRole('button', { name: 'Leave cashier' });
    open.click();
    await screen.findByText('old-note-xyz');
    screen.getByRole('button', { name: 'Close' }).click();
    await waitFor(() => expect(screen.queryByText('old-note-xyz')).not.toBeInTheDocument());
    open.click();
    await waitFor(() => expect(leaveCalls).toBe(2));
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.queryByText('old-note-xyz')).not.toBeInTheDocument();
  });

  it('a double click on Clear PIN sends one DELETE and asks once', async () => {
    setup(true);
    const base = (fetch as any).getMockImplementation();
    let deletes = 0;
    vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
      if (String(url).includes('/api/auth/pin/2') && init?.method === 'DELETE') {
        deletes += 1;
        return new Promise((r) => setTimeout(() => r(json(200, {})), 80));
      }
      return base(url, init);
    }));
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    const btn = await screen.findByRole('button', { name: 'Clear PIN cashier' });
    btn.click();
    btn.click();
    await waitFor(() => expect(deletes).toBe(1));
    await new Promise((r) => setTimeout(r, 150));
    expect(deletes).toBe(1);
    expect(confirm).toHaveBeenCalledTimes(1);
  });

  it('a double click on the status pill sends one update', async () => {
    setup(true);
    const base = (fetch as any).getMockImplementation();
    let puts = 0;
    vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
      if (/\/api\/users\/2$/.test(String(url)) && init?.method === 'PUT') {
        puts += 1;
        return new Promise((r) => setTimeout(() => r(json(200, {})), 80));
      }
      return base(url, init);
    }));
    await screen.findByLabelText('Role for Cash');
    const pill = screen.getAllByRole('button', { name: 'Active' })[1];
    pill.click();
    pill.click();
    await new Promise((r) => setTimeout(r, 200));
    expect(puts).toBe(1);
  });

  it('hides role selects and the add button from non-managers', async () => {
    setup(false);
    await waitFor(() => expect(screen.getByText('Cash')).toBeInTheDocument());
    expect(screen.queryByLabelText('Role for Cash')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add Employee' })).not.toBeInTheDocument();
  });

  it('owner can clear a PIN after confirming; managers cannot', async () => {
    setup(true);
    const btn = await screen.findByRole('button', { name: 'Clear PIN cashier' });
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    btn.click();
    await waitFor(() => expect((fetch as any).mock.calls.some((c: any[]) => String(c[0]).includes('/api/auth/pin/2') && c[1]?.method === 'DELETE')).toBe(true));
  });

  it('does not show Clear PIN to a non-owner', async () => {
    setup(false);
    await waitFor(() => expect(screen.getByText('Cash')).toBeInTheDocument());
    expect(screen.queryByRole('button', { name: 'Clear PIN cashier' })).not.toBeInTheDocument();
  });

  it('accepts Arabic-Indic digits in the overtime limit input', async () => {
    const calls: any[] = [];
    const user = {
      id: 1, username: 'admin', full_name_en: 'Boss', full_name_ar: 'المدير', role: 'admin',
      branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '',
      permissions: { pages: ['employees'], manage_staff: true, view_staff: true },
    };
    vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
      if (init?.method === 'PUT') calls.push({ url, body: JSON.parse(init.body) });
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/api/users')) return Promise.resolve(json(200, staff));
      if (url.includes('/api/branches')) return Promise.resolve(json(200, []));
      if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
      return Promise.resolve(json(200, []));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
    render(<AppProvider><EmployeesPage /></AppProvider>);
    const input = await screen.findByLabelText('حد الساعات قبل الإضافي cashier');
    fireEvent.change(input, { target: { value: '١٦٠' } });
    fireEvent.blur(input);
    await waitFor(() => expect(calls.some((c) => c.body.overtime_limit_hours === 160)).toBe(true));
  });
});

describe('EmployeesPage attendance Arabic date', () => {
  beforeEach(() => localStorage.clear());

  it('shows the attendance work date localized, not raw ISO', async () => {
    const user = {
      id: 1, username: 'admin', full_name_en: 'Boss', full_name_ar: 'المدير', role: 'admin',
      branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '',
      permissions: { pages: ['employees'], manage_staff: true, view_staff: true },
    };
    const row = { id: 1, user_id: 1, user_name_en: 'Mona', user_name_ar: 'منى', role: 'cashier', branch_name_en: 'Main', work_date: '2026-11-27', check_in: '2026-11-27T09:00:00', check_out: '2026-11-27T17:00:00', hours: 8, open: false, shift_name: 'Morning', status: 'present' };
    const attRes = new Response(JSON.stringify([row]), { status: 200, headers: { 'content-type': 'application/json', 'X-Total-Count': '1' } });
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/api/users')) return Promise.resolve(json(200, []));
      if (url.includes('/api/branches')) return Promise.resolve(json(200, []));
      if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
      if (url.includes('/api/attendance')) return Promise.resolve(attRes.clone());
      return Promise.resolve(json(200, []));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
    render(<AppProvider><EmployeesPage /></AppProvider>);
    await screen.findByText('منى');
    const txt = (document.body.textContent || '').replace(/[\u061C\u200E\u200F\u2066-\u2069]/g, '');
    expect(txt).toContain('٢٧/١١/٢٠٢٦');
    expect(txt).not.toContain('2026-11-27');
  });
});

describe('EmployeesPage attendance paging', () => {
  beforeEach(() => localStorage.clear());

  it('shows the X-Total-Count total and loads the next page on demand', async () => {
    const user = {
      id: 1, username: 'admin', full_name_en: 'Boss', full_name_ar: 'المدير', role: 'admin',
      branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '',
      permissions: { pages: ['employees'], manage_staff: true, view_staff: true },
    };
    const row = (id: number, name: string) => ({
      id, user_id: id, user_name_en: name, user_name_ar: name, role: 'cashier', branch_name_en: 'Main',
      work_date: '2026-11-27', check_in: '2026-11-27T09:00:00', check_out: '2026-11-27T17:00:00',
      hours: 8, open: false, shift_name: 'Morning', status: 'present',
    });
    const attRes = (rows: any[]) => new Response(JSON.stringify(rows), { status: 200, headers: { 'content-type': 'application/json', 'X-Total-Count': '3' } });
    const fetchMock = vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/api/users')) return Promise.resolve(json(200, staff));
      if (url.includes('/api/branches')) return Promise.resolve(json(200, []));
      if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
      if (url.includes('/api/attendance')) return Promise.resolve(url.includes('offset=2') ? attRes([row(3, 'Third')]) : attRes([row(1, 'First'), row(2, 'Second')]));
      return Promise.resolve(json(200, []));
    });
    vi.stubGlobal('fetch', fetchMock);
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
    render(<AppProvider><EmployeesPage /></AppProvider>);
    await waitFor(() => expect(screen.getByText('Showing 2 of 3')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Load more' }));
    await waitFor(() => expect(screen.getByText('Showing 3 of 3')).toBeInTheDocument());
    expect(screen.getByText(/Third/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Load more' })).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.some((c) => String(c[0]).includes('/api/attendance?offset=2'))).toBe(true);
  });
});
