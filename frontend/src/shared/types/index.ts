// 'owner' is the older name for the owner account: the API still accepts it as an owner
// (OWNER_ROLES in backend/app/core/permissions.py) and maps it to the admin page set, so a
// legacy row can come back from /api/auth/me with it. Owner checks must use isOwnerRole().
export type Role = 'admin' | 'owner' | 'pharmacist' | 'assistant' | 'delivery';

export interface Permissions {
  pages: string[];
  see_profit: boolean;
  close_shift: boolean;
  see_expected_cash: boolean;
  manage_drawer?: boolean;
  manage_staff: boolean;
  view_staff: boolean;
  purchases: boolean;
  finance: boolean;
}

export interface AuthUser {
  id: number;
  username: string;
  full_name_en: string;
  full_name_ar: string;
  role: Role;
  branch_id: number | null;
  branch_name_en: string;
  branch_name_ar: string;
  email: string;
  permissions?: Permissions;
}

export interface BranchItem {
  id: number;
  name_en: string;
  name_ar: string;
  code: string;
  address: string;
  phone: string;
  manager_name: string;
  is_main: boolean;
  is_active: boolean;
  etag?: string;
  total_sales: number;
  total_transactions: number;
  active_stock_units: number;
}

export interface BatchItem {
  id: number;
  branch_id: number;
  branch_name_en: string;
  branch_name_ar: string;
  batch_number: string;
  manufacture_date: string | null;
  expiry_date: string;
  quantity: number;
  initial_quantity: number;
  purchase_price: number;
  status: string;
  days_left: number;
}

export interface MedicineItem {
  id: number;
  name_en: string;
  name_ar: string;
  brand_name: string;
  active_ingredient: string;
  barcode: string;
  category: string;
  manufacturer: string;
  dosage_form: string;
  strength: string;
  package_size: string;
  purchase_price: number;
  selling_price: number;
  /** official public price from the price list; null until a list was loaded */
  official_price?: number | null;
  margin_percent: number;
  /** "shop" carries the shop's VAT rate; any other treatment (an exempt medicine) carries none of it (#2163) */
  tax_treatment?: string;
  tax_reason_code?: string;
  min_stock: number;
  storage_requirements: string;
  image_url: string;
  strips_per_box: number;
  tablets_per_strip: number;
  available_tablets: number;
  requires_prescription: boolean;
  controlled_class?: string;
  is_active: boolean;
  available_quantity: number;
  expired_quantity: number;
  is_low_stock: boolean;
  nearest_expiry: string | null;
  nearest_batch_number: string | null;
  days_to_expiry: number | null;
  is_near_expiry: boolean;
  batches: BatchItem[];
}

export interface SaleRecord {
  id: number;
  invoice_number: string;
  /** the customer's account before and after this invoice; the checkout answer carries both (#1473) */
  customer_debt_before?: number | null;
  customer_debt_balance?: number | null;
  branch_id: number;
  branch_name_en: string;
  branch_name_ar: string;
  /** the shop identity frozen on this sale when it was issued, so a reprint prints the company the customer was
   *  handed and not the settings of the day (#2429, #2245) */
  shop?: {
    pharmacy_name_en?: string;
    pharmacy_name_ar?: string;
    phone?: string;
    tax_number?: string;
    /** false on a sale written before the identity was frozen: the numbers above are today's settings, not the
     *  ones the paper was issued under */
    frozen?: boolean;
  } | null;
  customer_id: number | null;
  customer_name_en: string;
  customer_name_ar: string;
  cashier_id: number;
  cashier_name_en: string;
  cashier_name_ar: string;
  subtotal: number;
  discount_amount: number;
  tax_amount: number;
  /** the shop rate this sale was taxed at; printed beside the tax line, and only when the sale carries it, so a
   * reprint never shows today's setting instead of the rate the customer was charged (#2269, #2245) */
  tax_rate?: number;
  total_amount: number;
  total_cost: number;
  profit: number;
  amount_paid: number;
  change_amount: number;
  payment_method: string;
  /** split-tender legs; empty on sales saved before split payments existed (show payment_method then) */
  payments?: { method: string; amount: number }[];
  /** insurance split of the invoice; null when the sale was not insured */
  insurance?: { company_name_en: string; company_name_ar: string; member_no: string; coverage_pct: number; company_share: number; customer_share: number; outstanding: number } | null;
  status: string;
  /** what came back on this invoice: the money the returns posted (the sum of `sale_returns.refund_amount`) and
   *  whether every line came back, so the history row can say "partially refunded 68.00" instead of "completed"
   *  (#2393). Absent on payloads that do not carry it, such as the checkout answer. */
  refund?: { state: 'none' | 'partial' | 'full'; count: number; amount: number } | null;
  loyalty_points_earned: number;
  loyalty_points_redeemed: number;
  notes: string;
  cash_at_door?: boolean;
  delivery_collected?: number;
  customer_name?: string;
  customer_phone?: string;
  customer_address?: string;
  customer_code?: string;
  order_type?: string;
  driver_id?: number | null;
  driver_name?: string;
  wallet_fee?: number;
  created_at: string;
  items: {
    id: number;
    medicine_id: number;
    medicine_name_en: string;
    medicine_name_ar: string;
    batch_number: string;
    quantity: number;
    unit?: string;
    /** the unit the cashier rang (box / strip / tablet); absent on lines sold before it was recorded */
    sold_unit?: string | null;
    /** how many of that unit, so a strip line reads 1 rather than its 12 tablets */
    sold_quantity?: number | null;
    /** the price of one of that unit, so the printed row multiplies out to its own total */
    sold_unit_price?: number | null;
    unit_price: number;
    unit_cost: number;
    discount_amount: number;
    line_total: number;
    returned_quantity?: number;
    // return figures in tablets, so a box line can be returned as strips or tablets
    returned_tablets?: number;
    line_tablets?: number;
    tablets_per_box?: number;
    tablets_per_strip?: number;
  }[];
}

export interface NotificationItem {
  id: number;
  title_en: string;
  title_ar: string;
  message_en: string;
  message_ar: string;
  category: string;
  severity: 'critical' | 'warning' | 'info';
  is_read: boolean;
  branch_id?: number | null;
  created_at: string;
}

export type PageId =
  | 'dashboard'
  | 'medicines'
  | 'pos'
  | 'inventory'
  | 'expirations'
  | 'suppliers'
  | 'customers'
  | 'finance'
  | 'employees'
  | 'shifts'
  | 'hours'
  | 'advances'
  | 'rota'
  | 'reports'
  | 'notifications'
  | 'barcodes'
  | 'branches'
  | 'security'
  | 'settings'
  | 'digest'
  | 'ledger'
  | 'payroll'
  | 'controlled'
  | 'transfers'
  | 'stockledger'
  | 'recalls'
  | 'delivery'
  | 'insurance';


