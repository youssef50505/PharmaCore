export type Lang = 'en' | 'ar';

const dict: Record<string, { en: string; ar: string }> = {
  appName: { en: 'PharmaCore', ar: 'فارما كور' },
  appSubtitle: { en: 'Pharmacy Management System', ar: 'نظام إدارة الصيدليات المتكامل' },
  allBranches: { en: 'All Branches', ar: 'جميع الفروع' },
  logout: { en: 'Sign Out', ar: 'تسجيل الخروج' },
  loginTitle: { en: 'Sign in to PharmaCore', ar: 'تسجيل الدخول إلى فارما كور' },
  loginSubtitle: { en: 'Enterprise Pharmacy Operations, POS, Inventory & FEFO Compliance', ar: 'إدارة الصيدليات، نقاط البيع، المخزون وصلاحيات التشغيلات' },
  username: { en: 'Username', ar: 'اسم المستخدم' },
  password: { en: 'Password', ar: 'كلمة المرور' },
  signIn: { en: 'Sign In', ar: 'دخول' },
  demoAccounts: { en: 'Quick Demo Roles (Click to fill)', ar: 'حسابات تجريبية سريعة (اضغط للتعبئة)' },
  // Navigation
  nav_shifts: { en: 'Shift & Cash Drawer', ar: 'الشفت والدرج' },
  nav_hours: { en: 'My Hours', ar: 'ساعات عملي' },
  nav_dashboard: { en: 'Dashboard', ar: 'لوحة التحكم' },
  nav_pos: { en: 'Point of Sale (POS)', ar: 'نقطة البيع (الكاشير)' },
  nav_medicines: { en: 'Medicines', ar: 'إدارة الأدوية' },
  nav_inventory: { en: 'Inventory', ar: 'إدارة المخزون' },
  nav_expirations: { en: 'Expirations (FEFO)', ar: 'تواريخ الصلاحية' },
  nav_suppliers: { en: 'Suppliers & Purchasing', ar: 'الموردون والمشتريات' },
  nav_customers: { en: 'Customers & Patients', ar: 'العملاء والمرضى' },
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
};

export function translate(lang: Lang, key: string): string {
  return dict[key]?.[lang] ?? key;
}

export function pickLang(lang: Lang, en?: string | null, ar?: string | null): string {
  if (lang === 'ar') return ar || en || '';
  return en || ar || '';
}

export function formatEGP(value: number | undefined | null, lang: Lang = 'en'): string {
  const num = Number(value || 0);
  const formatted = num.toLocaleString(lang === 'ar' ? 'ar-EG' : 'en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  return lang === 'ar' ? `${formatted} ج.م` : `EGP ${formatted}`;
}
