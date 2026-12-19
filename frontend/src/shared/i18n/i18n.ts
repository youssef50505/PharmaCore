export type Lang = 'en' | 'ar';

const dict: Record<string, { en: string; ar: string }> = {
  appName: { en: 'PharmaCore', ar: 'فارما كور' },
  appSubtitle: { en: 'Pharmacy Management System', ar: 'نظام إدارة الصيدليات المتكامل' },
  allBranches: { en: 'All Branches', ar: 'جميع الفروع' },
  user_changed_notice: { en: 'Someone else is signed in on this device now. The screen was refreshed and your last action was not saved.', ar: 'حد تاني دخل على الجهاز. الشاشة اتحدثت والعملية الأخيرة ما اتسجلتش.' },
  logout: { en: 'Sign Out', ar: 'تسجيل الخروج' },
  loginTitle: { en: 'Sign in to PharmaCore', ar: 'تسجيل الدخول إلى فارما كور' },
  loginSubtitle: { en: 'Enterprise Pharmacy Operations, POS, Inventory & FEFO Compliance', ar: 'إدارة الصيدليات، نقاط البيع، المخزون وصلاحيات التشغيلات' },
  username: { en: 'Username', ar: 'اسم المستخدم' },
  password: { en: 'Password', ar: 'كلمة المرور' },
  signIn: { en: 'Sign In', ar: 'دخول' },
  demoAccounts: { en: 'Quick Demo Roles (Click to fill)', ar: 'حسابات تجريبية سريعة (اضغط للتعبئة)' },
  // Navigation
  nav_shifts: { en: 'Shift & Cash Drawer', ar: 'الشفت والدرج' },
  nav_rota: { en: 'Shift Rota', ar: 'جدول المناوبات' },
  nav_payroll: { en: 'Payroll Run', ar: 'صرف المرتبات' },
  nav_advances: { en: 'Advances & Loans', ar: 'السلف والقروض' },
  nav_digest: { en: 'Owner Digest', ar: 'ملخص المالك' },
  nav_hours: { en: 'My Hours', ar: 'ساعات عملي' },
  nav_dashboard: { en: 'Dashboard', ar: 'لوحة التحكم' },
  nav_pos: { en: 'Point of Sale (POS)', ar: 'نقطة البيع (الكاشير)' },
  nav_medicines: { en: 'Medicines', ar: 'إدارة الأدوية' },
  nav_inventory: { en: 'Inventory', ar: 'إدارة المخزون' },
  nav_expirations: { en: 'Expirations (FEFO)', ar: 'تواريخ الصلاحية' },
  nav_suppliers: { en: 'Suppliers & Purchasing', ar: 'الموردون والمشتريات' },
  nav_customers: { en: 'Customers & Patients', ar: 'العملاء والمرضى' },
  nav_insurance: { en: 'Insurance Accounts', ar: 'حسابات التأمين' },
  nav_ledger: { en: 'General Ledger', ar: 'دفتر الأستاذ' },
  nav_transfers: { en: 'Stock Transfers', ar: 'تحويلات المخزون' },
  nav_controlled: { en: 'Controlled Drugs', ar: 'سجل المخدرة' },
  nav_delivery: { en: 'Delivery', ar: 'التوصيل' },
  nav_stockledger: { en: 'Stock Ledger', ar: 'كارت الصنف' },
  nav_recalls: { en: 'Lot Recalls', ar: 'سحب التشغيلات' },
  nav_finance: { en: 'Financial Management', ar: 'الإدارة المالية' },
  nav_employees: { en: 'Employees & Shifts', ar: 'الموظفون والورديات' },
  nav_reports: { en: 'Reports & Analytics', ar: 'التقارير والتحليلات' },
  nav_notifications: { en: 'Notifications & Alerts', ar: 'التنبيهات والإشعارات' },
  nav_barcodes: { en: 'Barcode & QR Studio', ar: 'الباركود والـ QR' },
  nav_branches: { en: 'Branch Management', ar: 'إدارة الفروع' },
  nav_security: { en: 'Security & Backup', ar: 'الأمان والنسخ الاحتياطي' },
  nav_settings: { en: 'Settings', ar: 'الإعدادات' },
  // Common actions
  search: { en: 'Search...', ar: 'بحث...' },
  add: { en: 'Add', ar: 'إضافة' },
  save: { en: 'Save', ar: 'حفظ' },
  cancel: { en: 'Cancel', ar: 'إلغاء' },
  edit: { en: 'Edit', ar: 'تعديل' },
  delete: { en: 'Deactivate', ar: 'إيقاف' },
  print: { en: 'Print', ar: 'طباعة' },
  exportPdf: { en: 'Export PDF', ar: 'تصدير PDF' },
  exportExcel: { en: 'Export Excel', ar: 'تصدير Excel' },
  exportCsv: { en: 'Export CSV', ar: 'تصدير CSV' },
  importCsv: { en: 'Import CSV', ar: 'استيراد CSV' },
  refresh: { en: 'Refresh', ar: 'تحديث' },
  actions: { en: 'Actions', ar: 'إجراءات' },
  status: { en: 'Status', ar: 'الحالة' },
  date: { en: 'Date', ar: 'التاريخ' },
  notes: { en: 'Notes', ar: 'ملاحظات' },
  // Dashboard
  salesToday: { en: 'Sales Today', ar: 'مبيعات اليوم' },
  profitToday: { en: 'Gross Profit Today', ar: 'ربح اليوم' },
  transactionsToday: { en: 'Transactions Today', ar: 'فواتير اليوم' },
  medicinesInStock: { en: 'Medicines / Units', ar: 'الأصناف / العبوات' },
  lowStockAlerts: { en: 'Low Stock Alerts', ar: 'تنبيهات نقص المخزون' },
  expiredNearExpiry: { en: 'Expired / Near Expiry', ar: 'منتهي / قرب الانتهاء' },
  pendingOrders: { en: 'Pending Orders', ar: 'أوامر شراء معلقة' },
  inventoryValuation: { en: 'Stock Cost Value', ar: 'قيمة المخزون بالتكلفة' },
  salesOverview: { en: 'Sales & Profit Performance', ar: 'أداء المبيعات والأرباح' },
  bestSelling: { en: 'Best-Selling Medicines', ar: 'الأدوية الأكثر مبيعاً' },
  recentTransactions: { en: 'Recent Transactions', ar: 'أحدث الفواتير' },
  daily: { en: 'Daily', ar: 'يومي' },
  weekly: { en: 'Weekly', ar: 'أسبوعي' },
  monthly: { en: 'Monthly', ar: 'شهري' },
  // POS
  scanOrSearch: { en: 'Scan barcode or search medicine (AR / EN / Ingredient)...', ar: 'امسح الباركود أو ابحث بالاسم أو المادة الفعالة...' },
  cart: { en: 'Active Cart', ar: 'سلة المبيعات' },
  emptyCart: { en: 'Scan a barcode or click any medicine to start a sale', ar: 'امسح الباركود أو اختر دواء لبدء الفاتورة' },
  subtotal: { en: 'Subtotal', ar: 'الإجمالي الفرعي' },
  discount: { en: 'Discount', ar: 'الخصم' },
  total: { en: 'Total Due', ar: 'الإجمالي المطلوب' },
  amountPaid: { en: 'Amount Paid', ar: 'المبلغ المدفوع' },
  changeDue: { en: 'Change', ar: 'الباقي للعميل' },
  completeSale: { en: 'Complete Sale & Print', ar: 'إتمام البيع والطباعة' },
  paymentMethod: { en: 'Payment Method', ar: 'طريقة الدفع' },
  rxRequired: { en: 'Rx Required', ar: 'يستلزم روشتة' },
  fefoActive: { en: 'FEFO Auto-Batch Enabled • Expired Blocked', ar: 'نظام FEFO مفعل • حظر تلقائي للمنتهي' },
  checkInOut: { en: 'Shift Check-in/Out', ar: 'تسجيل حضور/انصراف' },
  // Roles
  role_admin: { en: 'Owner / Admin', ar: 'المدير العام (صاحب الصيدلية)' },
  role_shift_manager: { en: 'Shift Manager (Doctor)', ar: 'مدير الشفت (دكتور)' },
  role_assistant: { en: 'Pharmacist Assistant', ar: 'مساعد صيدلي' },
  role_delivery: { en: 'Delivery', ar: 'دليفري' },
  role_pharmacist: { en: 'Pharmacist (Doctor)', ar: 'صيدلي (دكتور)' },
  role_cashier: { en: 'Cashier', ar: 'كاشير' },
  role_inventory_manager: { en: 'Inventory Manager', ar: 'مدير المخزون' },
  // Per-employee permission overrides
  customPermissions: { en: 'Custom permissions', ar: 'صلاحيات مخصصة' },
  permHint: { en: 'Extra allow or deny on top of the role. "Default" follows the role.', ar: 'سماح أو منع إضافي فوق صلاحيات الوظيفة. "افتراضي" يتبع الوظيفة.' },
  permDefault: { en: 'Default', ar: 'افتراضي' },
  permAllow: { en: 'Allow', ar: 'سماح' },
  permDeny: { en: 'Deny', ar: 'منع' },
  capabilitiesSection: { en: 'Capabilities', ar: 'القدرات' },
  pagesSection: { en: 'Pages', ar: 'الصفحات' },
  permSaved: { en: 'Permissions updated', ar: 'تم تحديث الصلاحيات' },
  cap_see_profit: { en: 'See pharmacy profit & stock value', ar: 'يشوف ربح الصيدلية وقيمة المخزون' },
  cap_close_shift: { en: 'Open & close shifts', ar: 'يفتح ويقفل الشفت' },
  cap_see_expected_cash: { en: 'See expected cash before closing', ar: 'يشوف المبلغ المتوقع قبل قفل الدرج' },
  cap_manage_staff: { en: 'Manage staff accounts', ar: 'يدير حسابات الموظفين' },
  cap_view_staff: { en: 'View the staff list', ar: 'يشوف قائمة الموظفين' },
  cap_purchases: { en: 'Handle purchases', ar: 'يتعامل مع المشتريات' },
  cap_finance: { en: 'Financial management', ar: 'الإدارة المالية' },
  // Role dashboards
  mySalesToday: { en: 'My sales today', ar: 'مبيعاتي النهارده' },
  myTransactionsToday: { en: 'My invoices today', ar: 'فواتيري النهارده' },
  myRecentSales: { en: 'My recent sales', ar: 'أحدث مبيعاتي' },
  mySalesOverview: { en: 'My sales over time', ar: 'مبيعاتي مع الوقت' },
  noSalesYet: { en: 'No sales yet.', ar: 'لا توجد مبيعات بعد.' },
  myHoursThisMonth: { en: 'My hours this month', ar: 'ساعاتي الشهر ده' },
  daysWorked: { en: 'Days worked', ar: 'أيام العمل' },
  checkedInNow: { en: 'Checked in now', ar: 'مسجل حضور الآن' },
  notCheckedIn: { en: 'Not checked in', ar: 'مش مسجل حضور' },
  myAttendance: { en: 'My attendance', ar: 'حضوري وانصرافي' },
  openMyHours: { en: 'Open my hours', ar: 'فتح ساعات عملي' },
  shiftResults: { en: 'Shift results', ar: 'نتائج الشفتات' },
  openedByCol: { en: 'Opened by', ar: 'اتفتح بواسطة' },
  salesTotalCol: { en: 'Sales', ar: 'المبيعات' },
  openNow: { en: 'Open now', ar: 'مفتوح الآن' },
  closedState: { en: 'Closed', ar: 'مقفول' },
  noShiftsYet: { en: 'No shifts yet.', ar: 'لا توجد شفتات بعد.' },
  noAttendanceYet: { en: 'No attendance records yet.', ar: 'لا يوجد تسجيل حضور بعد.' },
  inCol: { en: 'In', ar: 'حضور' },
  outCol: { en: 'Out', ar: 'انصراف' },
  hoursCol: { en: 'Hours', ar: 'الساعات' },
};

export function translate(lang: Lang, key: string): string {
  return dict[key]?.[lang] ?? key;
}

export function pickLang(lang: Lang, en?: string | null, ar?: string | null): string {
  if (lang === 'ar') return ar || en || '';
  return en || ar || '';
}

/** `decimals` exists for one caller: a unit price that has to print at four decimals so its row multiplies out (#2458). */
export function formatEGP(value: number | undefined | null, lang: Lang = 'en', decimals = 2): string {
  const num = Number(value || 0);
  // format the absolute value and add the sign ourselves: the locale puts invisible direction marks around "-" and it jumps to the wrong side in RTL
  const formatted = Math.abs(num).toLocaleString(lang === 'ar' ? 'ar-EG' : 'en-US', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  });
  const neg = num <= -0.005 ? '-' : '';
  // Arabic: isolate the whole amount as left-to-right (LRI ... PDI) so the sign stays in front of the digits and the currency after them, whatever the surrounding RTL text does
  // NBSP between the amount and the currency, and a word joiner inside the currency: a money token must never split across two lines
  return lang === 'ar' ? `\u2066${neg}${formatted}\u200E\u00A0ج.\u2060م\u2069` : `${neg}EGP ${formatted}`;
}

/** Percent in the same digit style as formatEGP. In Arabic it is isolated left-to-right like the money format, so the sign stays in front of the digits. */
export function formatPct(value: number | undefined | null, lang: Lang = 'en', withSign = false): string {
  const num = Number(value || 0);
  const body = Math.abs(num).toLocaleString(lang === 'ar' ? 'ar-EG' : 'en-US', { minimumFractionDigits: 0, maximumFractionDigits: 1 });
  const rounded = Math.round(Math.abs(num) * 10) / 10;
  const sign = num < 0 ? (rounded > 0 ? '-' : '') : withSign ? '+' : '';
  return lang === 'ar' ? `\u2066${sign}${body}٪\u2069` : `${sign}${body}%`;
}

/** Plain number in the same digit style as formatEGP (Arabic-Indic digits in the Arabic UI). Use it for counts, quantities and amounts without a currency. */
export function formatNum(value: number | undefined | null, lang: Lang = 'en', maxFractionDigits = 0): string {
  return Number(value || 0).toLocaleString(lang === 'ar' ? 'ar-EG' : 'en-US', { maximumFractionDigits: maxFractionDigits });
}

/**
 * A file or database size, in one place so every screen words it the same way.
 *
 * Before this, four screens each did their own: the health panel printed "MB" with two decimals, the backup page
 * printed "ك.ب" with none, the first-run restore printed a Latin "KB" inside an Arabic sentence, and the desktop
 * panel had its own local helper. The same backup could read three different ways depending on the page.
 *
 * Digits stay Latin in both languages: a size is a technical figure and reads the same in Arabic and English. Only the
 * unit is translated.
 */
export function formatSize(bytes: number | undefined | null, lang: Lang = 'en'): string {
  const n = Math.max(Number(bytes || 0), 0);
  const units = lang === 'ar' ? ['ب', 'ك.ب', 'م.ب', 'ج.ب'] : ['B', 'KB', 'MB', 'GB'];
  let value = n;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  // Whole bytes need no decimals; anything scaled keeps at most two, and drops a trailing zero pair.
  const digits = unit === 0 ? 0 : value < 10 ? 2 : value < 100 ? 1 : 0;
  return `${formatNum(value, 'en', digits)} ${units[unit]}`;
}

/** Compact day/month in the same digit style as formatEGP ('٢٧/١١' in Arabic). For tight ranges like chart spans. */
export function formatDayMonth(value: string | Date, lang: Lang = 'en'): string {
  const d = value instanceof Date ? value : new Date(typeof value === 'string' && value.length === 10 ? `${value}T00:00:00` : value);
  if (isNaN(d.getTime())) return String(value);
  return d.toLocaleDateString(lang === 'ar' ? 'ar-EG' : 'en-GB', { month: 'numeric', day: 'numeric' });
}

export { formatDate, formatDateLong, formatTime } from '@/shared/i18n/dateFormat';

/** Server-written text (notifications, alerts) carries Western digits like "1,392.00". In the Arabic UI show them as Arabic-Indic digits with Arabic separators, the same style as formatEGP. English text is returned unchanged. */
export function localizeDigits(text: string | null | undefined, lang: Lang): string {
  const s = text ?? '';
  if (lang !== 'ar') return s;
  const digits = '٠١٢٣٤٥٦٧٨٩';
  return s
    .replace(/(\d),(?=\d)/g, '$1٬')
    .replace(/(\d)\.(?=\d)/g, '$1٫')
    .replace(/\d/g, (d) => digits[Number(d)]);
}
