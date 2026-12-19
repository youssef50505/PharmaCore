import React, { useEffect, useMemo, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import {
  ScanBarcode,
  RotateCcw,
  ShieldCheck,
  ShoppingCart,
  ReceiptText,
  PauseCircle,
  PlayCircle,
  Keyboard,
  AlertTriangle,
  ClipboardList,
} from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { loadCatalogue } from '@/shared/api/catalogue';
import { IdempotencyBanner, refusalOf, IdempotencyRefusalKind } from '@/shared/ui/IdempotencyBanner';
import { qrToDataURL } from '@/shared/lib/qrCode';
import ReceiptEtaNotice, { etaNoticeText } from '../components/ReceiptEtaNotice';
import { useApp } from '@/shared/state/AppContext';
import { formatDate, formatEGP, formatNum, formatPct } from '@/shared/i18n/i18n';
import { matchesSearch, normalizeSearch } from '@/shared/lib/searchText';
import { parseGs1Barcode } from '@/shared/lib/gs1Parser';
import { sameBarcode, unwrapInternalQr } from '@/shared/lib/barcodeCheck';
import { MedicineItem, SaleRecord } from '@/shared/types';
import { ReturnInvoice } from '@/modules/pos/components/ReturnInvoice';
import { ReturnApprovals } from '@/modules/pos/components/ReturnApprovals';
import { POSSalesHistoryTable } from '@/modules/pos/components/POSSalesHistoryTable';
import { POSReturnModal } from '@/modules/pos/components/POSReturnModal';
import { VersionMismatchBanner } from '@/modules/pos/components/VersionMismatchBanner';
import { UnconfirmedSaleBanner } from '@/modules/pos/components/UnconfirmedSaleBanner';
import { ReturnVoucherModal, ReturnVoucherData } from '@/modules/pos/components/ReturnVoucherModal';
import { POSSearchDialog } from '@/modules/pos/components/POSSearchDialog';
import { POSCartTable, CartLine } from '@/modules/pos/components/POSCartTable';
import { lineSignature, quoteFor, quoteLine, LineQuote } from '@/modules/pos/lib/lineQuote';
import { POSInsurancePicker, estimateShare, useEligiblePolicies } from '@/modules/pos/components/POSInsurancePicker';
import { isCompactViewport } from '@/modules/pos/lib/compact';
import { ScanBurst, resolveScan } from '@/modules/pos/lib/scanIntake';
import { getDesktopBridge } from '@/shared/lib/desktop';
import { effectiveViewport } from '@/shared/lib/zoom';
import { useZoom } from '@/shared/hooks/useZoom';
import { POSTotalsCards, POSTenderBar, Pay } from '@/modules/pos/components/POSTotalsPanel';

/** #2535: the register goes compact when the window cannot hold the full stack. The thresholds live in
 * `pos/lib/compact.ts`; this hook feeds them the room the page really has, which shrinks when the app is zoomed in
 * (#2693): a 1366x768 window at 150% is a 911x512 CSS-pixel register. */
const COMPACT_QUERY = '(max-height: 899px), (max-width: 1399px) and (max-height: 949px)';
/** #2696: below this width the invoice grid's columns do not fit and the list scrolls sideways, so the lines become
 *  cards. Measured at 1024: the grid needs 741px in a 696px list; the cards need 696 and no scrolling. */
const NARROW_TILL_QUERY = '(max-width: 1100px)';
function useNarrowTill(): boolean {
  const [narrow, setNarrow] = React.useState(false);
  React.useEffect(() => {
    if (typeof window.matchMedia !== 'function') return;
    const q = window.matchMedia(NARROW_TILL_QUERY);
    const sync = () => setNarrow(q.matches);
    sync();
    q.addEventListener('change', sync);
    return () => q.removeEventListener('change', sync);
  }, []);
  return narrow;
}
function useCompactRegister(): boolean {
  const zoom = useZoom();
  const [compact, setCompact] = React.useState(false);
  React.useEffect(() => {
    // jsdom and older engines have no matchMedia: the register then stays in its full layout, never broken
    if (typeof window.matchMedia !== 'function') return;
    const q = window.matchMedia(COMPACT_QUERY);
    const sync = () => {
      // the query answers for the window as it is; the zoom shrinks the room without moving the query, so the zoomed
      // size is measured too. At 100% the query alone decides, exactly as before.
      const room = effectiveViewport(window.innerWidth, window.innerHeight, zoom);
      setCompact(q.matches || (zoom > 100 && isCompactViewport(room.width, room.height)));
    };
    sync();
    q.addEventListener('change', sync);
    window.addEventListener('resize', sync);
    return () => {
      q.removeEventListener('change', sync);
      window.removeEventListener('resize', sync);
    };
  }, [zoom]);
  return compact;
}

/** #2535 (second pass): under 1100px of window width the invoice header row wraps to two lines, and the wrap is
 * what pushes the totals block out of the scroll area at 1024x768. The customer search and the phone stay out
 * (they are the two the cashier types into); the customer name and the notes fold behind a "details" disclosure
 * that shows a count when something is typed into it. A name that came from picking a customer is never folded. */
const NARROW_HEADER_QUERY = '(max-width: 1099px)';
function useNarrowHeader(): boolean {
  const [narrow, setNarrow] = React.useState(false);
  React.useEffect(() => {
    if (typeof window.matchMedia !== 'function') return;
    const q = window.matchMedia(NARROW_HEADER_QUERY);
    const sync = () => setNarrow(q.matches);
    sync();
    q.addEventListener('change', sync);
    return () => q.removeEventListener('change', sync);
  }, []);
  return narrow;
}
import { POSControlledCapture, controlledMeds, rxComplete, rxPayload, type RxCapture } from '@/modules/pos/components/POSControlledCapture';
import { legsPayload, legsTotal, largestLegMethod, type PayLeg } from '@/modules/pos/components/POSSplitPayments';
import { POSReceiptModal } from '@/modules/pos/components/POSReceiptModal';
import { AlternativesModal, AlternativeMedicine } from '@/modules/catalog/components/AlternativesModal';
import { ClinicalAlertsBanner, ClinicalAlert } from '@/modules/catalog/components/ClinicalAlertsBanner';
import { HeldInvoicesPanel, HeldInvoiceRow } from '@/modules/pos/components/HeldInvoicesPanel';
import { ShortageModal } from '@/modules/inventory/components/ShortageModal';
import { hasAnyRole, isOwnerRole } from '@/shared/lib/roles';
import {
  clampPartCounts,
  computeTotals,
  lineGross,
  lineTabs,
  poolTablets,
  saleBlocked,
  splitLineDiscount,
  stripsOk,
  tabsPerBox,
  unitSize,
} from '@/modules/pos/lib/posMath';


// The invoice being typed survives navigation and refresh. It is reset after a sale, Clear (F8) or Hold.
const DRAFT_KEY = 'pharmacore_pos_tabs_v2';
const loadDraft = (): any => {
  try { return JSON.parse(localStorage.getItem(DRAFT_KEY) || '{}') || {}; } catch { return {}; }
};

const newLid = () => `l-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
// The salt that makes an idempotency key unique per basket is a security value, so it comes from the platform's
// cryptographic generator, not from Math.random.
const newSalt = () => {
  const bytes = new Uint8Array(12);
  crypto.getRandomValues(bytes);
  return `pos-${Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')}`;
};

/** One Idempotency-Key per basket, not per screen.
 *
 * The key used to be minted when the till mounted and rotated only after a sale succeeded. So a sale whose answer
 * was lost left the screen holding a key the server had already used: the pharmacist did what our own timeout
 * message says (check the list, see the invoice, clear the cart), rang a different basket, and was refused for good
 * with idempotency_key_reused - only a reload got out. And after a reload the key was gone, so the restored draft
 * was sent again under a fresh key and the same basket became two invoices with the stock moved twice.
 *
 * The key now follows the basket: the same body under the same salt is the same key, so a retry (or a restored
 * draft) replays instead of selling twice; any change to the basket is a different key, so a new basket is never
 * refused for an old one. The salt is kept in the draft and rotated after a sale, so a basket rung again after a
 * completed sale is a new sale.
 */
type Part = 'boxes' | 'strips' | 'tabs';

/** A sale whose answer never arrived: the exact request that may already be on the server.
 *
 * The till cannot tell "the request never left" from "it was saved and the answer was lost", so it keeps the request
 * itself - the body and the Idempotency-Key that went with it - and asks the cashier one question. Editing the cart
 * and sending again is the only path that turns one sale into two, because a changed basket is a new key; that is why
 * the register is frozen while this is set. It is written into the draft, so a reload does not lose it. */
type UnconfirmedSale = { key: string; body: any; at: number; total: number; lines: number; tabId: string };

export const basketKey = (salt: string, body: unknown): string => {
  const text = JSON.stringify(body);
  let h = 0x811c9dc5;
  for (let i = 0; i < text.length; i++) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return `${salt}-${h.toString(16).padStart(8, '0')}`;
};
/** Max combined discount (% of the invoice) a role may give on screen, mirroring the server's
 *  enforce_discount_caps: an assistant (the retired "cashier" name answers to it) 10%, a pharmacist and the retired
 *  shift/inventory manager names 20%, the owner no cap. A role missing from the table used to fall through to the
 *  cashier's 10%, so a shift manager was held to a stricter cap on screen than the server applies - the till refused
 *  a discount the server would have taken, and the way out was to call an admin. */
export const discountCapFor = (role?: string | null): number => {
  if (isOwnerRole(role)) return 100;
  if (role === 'pharmacist' || role === 'shift_manager' || role === 'inventory_manager') return 20;
  return 10;
};

/** A change the server found under a resumed cart, in both languages, with the figures it is about. */
type HeldNotice = { code: string; message_ar: string; message_en: string; blocking?: boolean; old_coverage_pct?: number; new_coverage_pct?: number; old_customer_share?: number; customer_share?: number };

export const POSPage: React.FC = () => {
  const compactRegister = useCompactRegister();
  const narrowTill = useNarrowTill();
  const zoom = useZoom();
  const narrowHeader = useNarrowHeader();
  const {
    user,
    lang,
    t,
    pick,
    branches,
    selectedBranchId,
    notify,
    refreshGlobal,
    setPage,
    posQuickBarcode,
    setPosQuickBarcode,
  } = useApp();
  // Several invoices can be open at once. State below is the ACTIVE one; the others sit in `tabs` as snapshots.
  const [boot] = useState(() => loadDraft());
  const [tabs, setTabs] = useState<{ id: string; snap: any }[]>(Array.isArray(boot.tabs) && boot.tabs.length ? boot.tabs : [{ id: 't1', snap: null }]);
  const [activeTab, setActiveTab] = useState<string>(boot.activeTab && (boot.tabs || []).some((x: any) => x.id === boot.activeTab) ? boot.activeTab : (tabs[0]?.id || 't1'));
  const DRAFT0: any = (tabs.find((x) => x.id === activeTab) || tabs[0])?.snap || {};
  const L = (ar: string, en: string) => (lang === 'ar' ? ar : en);
  const N = (n: number) => formatNum(n, lang);

  const activeBranchId = selectedBranchId || user?.branch_id || branches[0]?.id || 1;
  const [tab, setTab] = useState<'register' | 'history' | 'return'>('register');
  const [medicines, setMedicines] = useState<MedicineItem[]>([]);
  // The item list is what makes a scan find its product, so the screen says plainly when it is still coming.
  const [catalogueLoading, setCatalogueLoading] = useState(false);
  // Customers and the day's invoices are not needed to sell to a walk-in customer, so they arrive after the till
  // is already usable and the screen says so instead of holding the register back for them.
  const [backgroundLoading, setBackgroundLoading] = useState(false);
  const [customers, setCustomers] = useState<any[]>([]);
  const [recentCusts, setRecentCusts] = useState<any[]>([]);
  const [salesHistory, setSalesHistory] = useState<SaleRecord[]>([]);
  const [search, setSearch] = useState('');
  const [hi, setHi] = useState(0); // highlighted search result
  const [searchOpen, setSearchOpen] = useState(false);
  const [cart, setCart] = useState<CartLine[]>(Array.isArray(DRAFT0.cart) ? DRAFT0.cart : []);
  // the server's price for each line, keyed by lid and stamped with the line it answered (see lib/lineQuote)
  const [quotes, setQuotes] = useState<Record<string, LineQuote>>({});
  const quotesRef = useRef<Record<string, LineQuote>>({});
  quotesRef.current = quotes;
  const [customerId, setCustomerId] = useState<number | ''>(DRAFT0.customerId || '');
  const [policyId, setPolicyId] = useState<number | ''>('');
  const { policies: eligiblePolicies, ready: policiesReady } = useEligiblePolicies(customerId);
  const policy = eligiblePolicies.find((x) => x.id === policyId);
  // drop a policy that is not on the customer's list - but only once that list has loaded. Clearing it on the empty
  // first render would take the insurer off a cart resumed with one, quote the full price and bill the patient for it.
  useEffect(() => {
    if (policiesReady && policyId && !eligiblePolicies.some((x) => x.id === policyId)) setPolicyId('');
  }, [policiesReady, eligiblePolicies, policyId]);
  const [invoiceDiscount, setInvoiceDiscount] = useState<number>(Number(DRAFT0.invoiceDiscount) || 0);
  const [notes, setNotes] = useState<string>(DRAFT0.notes || '');
  const [custQuery, setCustQuery] = useState('');
  // customers the server found for the typed term: the till only loads the first 1000 at start-up
  const [custRemote, setCustRemote] = useState<any[]>([]);
  const [custOpen, setCustOpen] = useState(false);
  // #2535: the folded part of the invoice header (customer name + notes), only reachable under 1100px
  const [headerDetailsOpen, setHeaderDetailsOpen] = useState(false);
  const [custHi, setCustHi] = useState(0);
  const custRef = useRef<HTMLInputElement>(null);
  const [shop, setShop] = useState<Record<string, string>>({});
  const [walkName, setWalkName] = useState<string>(DRAFT0.walkName || '');
  const [walkPhone, setWalkPhone] = useState<string>(DRAFT0.walkPhone || '');
  const [addr, setAddr] = useState<string>(DRAFT0.addr || '');
  const [orderType, setOrderType] = useState<'pickup' | 'delivery'>(DRAFT0.orderType === 'delivery' ? 'delivery' : 'pickup');
  const [driverId, setDriverId] = useState<number | ''>(DRAFT0.driverId || '');
  const [drivers, setDrivers] = useState<any[]>([]);
  useEffect(() => { apiRequest('/api/drivers/sync', { method: 'POST' }).catch(() => {}).then(() => apiRequest<any[]>('/api/drivers')).then((d) => setDrivers(d.filter((x) => x.is_active))).catch(() => {}); }, []);
  const [redeemPoints, setRedeemPoints] = useState<number>(Number(DRAFT0.redeemPoints) || 0);
  const [paymentMethod, setPaymentMethod] = useState<Pay>(DRAFT0.paymentMethod || 'cash');
  const [amountPaid, setAmountPaid] = useState<string>(DRAFT0.amountPaid || '');
  const [collectAtDoor, setCollectAtDoor] = useState<boolean>(!!DRAFT0.collectAtDoor);
  // two or more legs = split-tender sale; empty = one method as before
  const [legs, setLegs] = useState<PayLeg[]>(Array.isArray(DRAFT0.legs) ? DRAFT0.legs : []);
  // prescription details for controlled medicines, by medicine id. Kept in memory only: never written to the saved draft.
  const [rx, setRx] = useState<Record<number, RxCapture>>({});
  const [submitting, setSubmitting] = useState(false);
  // A sale that failed because the server could not be reached stays on the screen until the cashier answers it:
  // a toast is gone in three seconds, and this is the message of the day that must not be missed.
  const [saleFailure, setSaleFailure] = useState<string | null>(null);
  // An unsettled answer about this sale: the first call is still running, the key already belongs to a recorded
  // invoice, or nobody knows whether it was saved. It stays on screen beside the button, because pressing that
  // button again is the wrong move in two of the three states.
  const [idemRefusal, setIdemRefusal] = useState<{ kind: IdempotencyRefusalKind; message: string } | null>(null);
  // A sale whose answer never arrived (see UnconfirmedSale): the cart is frozen and the cashier answers whether it
  // was recorded. Kept in the draft, so a reload does not hand the till back an editable cart that may be a sale.
  const [unconfirmed, setUnconfirmed] = useState<UnconfirmedSale | null>(
    boot.unconfirmed && typeof boot.unconfirmed === 'object' && typeof boot.unconfirmed.key === 'string' ? boot.unconfirmed : null);
  const [resolvingUnconfirmed, setResolvingUnconfirmed] = useState(false);
  // The salt the basket keys are built from, kept in the draft so a reload replays the basket it restores
  const [checkoutSalt, setCheckoutSalt] = useState<string>(() => String(boot.checkoutSalt || newSalt()));
  const [receiptSale, setReceiptSale] = useState<SaleRecord | null>(null);
  // true when the receipt was opened from the history: a copy, which never opens the cash drawer (#1700)
  const [receiptReprint, setReceiptReprint] = useState(false);
  const [returnSale, setReturnSale] = useState<SaleRecord | null>(null);
  const [savedReturn, setSavedReturn] = useState<ReturnVoucherData | null>(null);
  const [currentShift, setCurrentShift] = useState<{ shift?: any } | null | undefined>(undefined);
  // Carts parked at the tills, from the server: a hold survives a refresh, belongs to the branch and can be
  // served from another till. Nothing is reserved by a hold - it is only the cart, waiting.
  const [held, setHeld] = useState<HeldInvoiceRow[]>([]);
  const [heldLoading, setHeldLoading] = useState(false);
  // a failed read must never look like "nothing is waiting": the cashier would tell a customer their cart is gone
  const [heldError, setHeldError] = useState('');
  // what moved under a resumed cart (insurance dropped, customer deactivated, credit over the limit): shown on the
  // cart and the till refuses to submit until the pharmacist acknowledges, so nothing is charged by accident
  const [heldNotices, setHeldNotices] = useState<HeldNotice[]>([]);
  // only a change that can charge the patient by accident stops the till; a named re-price is shown and left alone
  const heldBlocking = heldNotices.some((n) => n.blocking !== false);
  // the notice sentence is built here, from the figures the server sends, so its numbers are in the same digits as
  // the rest of the till: Arabic money and percent render in Arabic-Indic, and a notice that spelled 81.60 beside a
  // cart line reading ٨١٫٦٠ would be a different number to the pharmacist reading it
  const noticeText = (n: HeldNotice) => {
    if (n.code === 'held_coverage_changed') {
      return L(`التغطية اتغيرت من ${formatPct(n.old_coverage_pct ?? 0, 'ar')} لـ${formatPct(n.new_coverage_pct ?? 0, 'ar')}: `
               + `نصيب العميل بقى ${formatEGP(n.customer_share ?? 0, 'ar')}`,
               `The coverage changed from ${formatPct(n.old_coverage_pct ?? 0, 'en')} to ${formatPct(n.new_coverage_pct ?? 0, 'en')}: `
               + `the customer's share is now ${formatEGP(n.customer_share ?? 0, 'en')}`);
    }
    if (n.code === 'held_share_changed') {
      return L(`حصة التأمين من الفاتورة اتغيرت: نصيب العميل بقى ${formatEGP(n.customer_share ?? 0, 'ar')} `
               + `بدل ${formatEGP(n.old_customer_share ?? 0, 'ar')}`,
               `The insurer's share of this invoice changed: the customer now pays ${formatEGP(n.customer_share ?? 0, 'en')} `
               + `instead of ${formatEGP(n.old_customer_share ?? 0, 'en')}`);
    }
    return pick(n.message_en, n.message_ar);  // the rest carry their sentence from the server
  };
  const [showHeld, setShowHeld] = useState(false);
  // Keyboard-first held list: F7 opens the panel straight into the first row,
  // arrows move between rows, Enter resumes, Del removes, Esc closes back to the toggle.
  const [heldSel, setHeldSel] = useState(0);
  const heldToggleRef = useRef<HTMLButtonElement>(null);
  const heldPanelRef = useRef<HTMLDivElement>(null);
  // read at effect time, not captured: a slow list refresh must not pull focus back into a panel the
  // cashier already closed, and must not reset the row they moved to
  const heldOpenRef = useRef(false);
  // Escape closed the list, not a resume: put the cashier back on the toggle they opened it from
  const heldReturnFocus = useRef(false);
  const insuranceSelRef = useRef<HTMLSelectElement>(null);
  const [altMedicineId, setAltMedicineId] = useState<number | null>(null);
  const [altReplaceLid, setAltReplaceLid] = useState<string | null>(null);
  const [clinicalAlerts, setClinicalAlerts] = useState<ClinicalAlert[]>([]);
  const [clinicalLoading, setClinicalLoading] = useState(false);
  const [clinicalNotice, setClinicalNotice] = useState<{ en: string; ar: string } | undefined>();
  // A safety check that could not run must not look like a basket with no interactions: the banner says so.
  const [clinicalCheckFailed, setClinicalCheckFailed] = useState(false);
  const [shortageOpen, setShortageOpen] = useState(false);
  const [shortageSeed, setShortageSeed] = useState<{ itemName?: string; medicineId?: number | null }>({});
  const [receiptQrDataUrl, setReceiptQrDataUrl] = useState('');
  // The slip says what the e-invoice is doing, not just whether a QR could be drawn (#1780): the state comes from
  // the same endpoint that decides the QR, so screen and paper cannot disagree.
  const [receiptEta, setReceiptEta] = useState<{ state: string; detail: string; etaStatus: string } | undefined>();
  // the receipt's UUID, printed on the slip whenever the outbox holds a row (it is how ETA finds the sale)
  const [receiptEtaUuid, setReceiptEtaUuid] = useState('');
  const snapshot = () => ({ cart, customerId, invoiceDiscount, notes, walkName, walkPhone, addr, orderType, driverId, redeemPoints, paymentMethod, amountPaid, legs, collectAtDoor });
  // Draft tabs and snapshots restore the medicine object from when the line was added. Prices and
  // stock move on (another till, an owner edit): swap in the latest snapshot so the screen shows
  // the price the backend will actually charge.
  const refreshLines = (lines: CartLine[]): { lines: CartLine[]; moved: boolean } => {
    let moved = false;
    const out = lines.map((l) => {
      const fresh = medicines.find((m) => m.id === l.medicine.id);
      if (!fresh || fresh === l.medicine) return l;
      if (Number(fresh.selling_price) !== Number(l.medicine.selling_price)) moved = true;
      const swapped = { ...l, medicine: fresh } as CartLine;
      // the shelf that came with the fresh object is the one the quantity has to meet (#2577)
      return l.asked ? clampPart(swapped, l.asked.part, l.asked.value).line : swapped;
    });
    return { lines: out, moved };
  };
  const applySnap = (sn: any) => {
    const d = sn || {};
    setCart(Array.isArray(d.cart) ? refreshLines(d.cart).lines : []); setCustomerId(d.customerId || ''); setInvoiceDiscount(Number(d.invoiceDiscount) || 0);
    setNotes(d.notes || ''); setWalkName(d.walkName || ''); setWalkPhone(d.walkPhone || ''); setAddr(d.addr || '');
    setOrderType(d.orderType === 'delivery' ? 'delivery' : 'pickup'); setDriverId(d.driverId || ''); setRedeemPoints(Number(d.redeemPoints) || 0);
    setPaymentMethod(d.paymentMethod || 'cash'); setAmountPaid(d.amountPaid || ''); setLegs(Array.isArray(d.legs) ? d.legs : []); setCollectAtDoor(!!d.collectAtDoor); setCustQuery('');
  };
  const liveTabs = tabs.map((x) => (x.id === activeTab ? { ...x, snap: snapshot() } : x));
  useEffect(() => {
    try {
      localStorage.setItem(DRAFT_KEY, JSON.stringify({ tabs: liveTabs, activeTab, checkoutSalt, unconfirmed }));
    } catch { /* storage full or blocked: drafts just stay in memory */ }
  }); // runs after every change, cheap
  const newTab = () => {
    // the cart under an unconfirmed sale is evidence: a fresh invoice here would leave it out of sight while the
    // question is still open
    if (unconfirmed) { notify(L('جاوب على سؤال المحاولة اللي فاتت الأول.', 'Answer the open question about the earlier attempt first.'), 'error'); return; }
    const id = `t${Date.now()}`;
    setTabs([...liveTabs, { id, snap: null }]);
    setActiveTab(id);
    applySnap(null);
    setTab('register');
  };
  const switchTab = (id: string) => {
    if (id === activeTab) return;
    const target = liveTabs.find((x) => x.id === id);
    if (!target) return;
    setTabs(liveTabs);
    setActiveTab(id);
    applySnap(target.snap);
  };
  // `force` is for the two paths that have just answered the unconfirmed-sale question: they clear the marker and
  // then close the invoice in the same tick, before the cleared state has been rendered back to them.
  const closeTab = (id: string, force = false) => {
    if (unconfirmed && !force) { notify(L('مش هينفع نقفل الفاتورة دي قبل ما نعرف إذا كانت اتسجلت.', 'This invoice cannot be closed until we know whether it was recorded.'), 'error'); return; }
    if (liveTabs.length <= 1) { applySnap(null); setTabs([{ id: liveTabs[0].id, snap: null }]); return; }
    const idx = liveTabs.findIndex((x) => x.id === id);
    const rest = liveTabs.filter((x) => x.id !== id);
    setTabs(rest);
    if (id === activeTab) {
      const nx = rest[Math.min(idx, rest.length - 1)];
      setActiveTab(nx.id);
      applySnap(nx.snap);
    }
  };
  // tablets of each medicine already taken by the OTHER open invoices (no overselling across tabs)
  const holdElsewhere = (medId: number) =>
    tabs.filter((x) => x.id !== activeTab).reduce(
      (acc, x) => {
        const held = ((x.snap?.cart || []) as CartLine[]).filter((l) => l.medicine.id === medId).reduce((a, l) => a + lineTabs(l), 0);
        return held > 0 ? { tabs: acc.tabs + 1, tablets: acc.tablets + held } : acc;
      },
      { tabs: 0, tablets: 0 },
    );
  const reservedElsewhere = (medId: number) => holdElsewhere(medId).tablets;
  const poolFor = (m: MedicineItem) => Math.max(0, poolTablets(m) - reservedElsewhere(m.id));
  // #2538: a quantity this tab cannot take is cut down to what it can sell, and the cashier is told in words which
  // ceiling did the cutting: the shelf, or another open tab holding the rest of it.
  const shortStockWords = (m: MedicineItem, allowedTablets: number) => {
    const hold = holdElsewhere(m.id);
    const perBox = unitSize(m, 'box');
    const canTake = Math.max(0, Math.floor(allowedTablets / perBox));
    if (hold.tablets <= 0) return L('تجاوزت الكمية المتاحة بالمخزون', 'Exceeds available non-expired stock');
    const heldBoxes = Math.floor(hold.tablets / perBox);
    return canTake > 0
      ? L(
          `محجوز في تبويب تاني: ${N(heldBoxes)} علبة في ${N(hold.tabs)} تبويب. التبويب ده يقدر ياخد ${N(canTake)} علبة بس.`,
          `Held in another tab: ${N(heldBoxes)} box(es) in ${N(hold.tabs)} tab(s). This tab can take ${N(canTake)} box(es) only.`,
        )
      : L(
          `محجوز في تبويب تاني: ${N(heldBoxes)} علبة في ${N(hold.tabs)} تبويب، ومفيش حاجة فاضية للتبويب ده.`,
          `Held in another tab: ${N(heldBoxes)} box(es) in ${N(hold.tabs)} tab(s). Nothing is left for this tab.`,
        );
  };
  const overStock = (l: CartLine) => lineTabs(l) > poolFor(l.medicine);

  // The shelf can move under an open cart: a branch switch after the login answers, a re-login, the reload after a
  // price refusal. The line's medicine object is swapped for the fresh one, and the quantity the cashier typed has to
  // meet the new shelf instead of the one it was clamped against - otherwise a line clamped to zero stays at zero
  // while the row shows stock, and the till refuses a sale it is displaying (#2577).
  // Per-line ceilings and the shelf clamp live in posMath (#2683): the column the cashier typed in wins, and the
  // smaller units on the line give way to it before the typed column is cut.
  const clampPart = (l: CartLine, part: Part, raw: number) => {
    const c = clampPartCounts(l, part, raw, l.medicine, poolFor(l.medicine));
    const next = { ...l, boxes: c.boxes, strips: c.strips, tabs: c.tabs } as CartLine;
    const { overLim, lim, room, freedStrips, freedTabs } = c;
    const maxDisc = lineGross(next);
    // the quantities are the cashier's now: the stock figure the cart was resumed with no longer describes it
    return { line: { ...next, discount: Math.min(next.discount, maxDisc), short: undefined } as CartLine, overLim, lim, room, freedStrips, freedTabs };
  };

  // refresh stock numbers of restored lines once the medicine list is loaded, and put the cashier's last typed
  // quantity through the clamp again when the shelf it lands on is not the one it was clamped against (#2577)
  useEffect(() => {
    if (!medicines.length) return;
    setCart((c) => (c.length ? c.map((l) => {
      const fresh = medicines.find((m) => m.id === l.medicine.id) || l.medicine;
      if (fresh === l.medicine) return l;
      const swapped = { ...l, medicine: fresh } as CartLine;
      // eslint-disable-next-line no-console
      return l.asked ? clampPart(swapped, l.asked.part, l.asked.value).line : swapped;
    }) : c));
  }, [medicines]);
  useEffect(() => {
    // a sale that went through, or a cart the cashier cleared: the acknowledgement belonged to that cart
    if (!cart.length && heldNotices.length) setHeldNotices([]);
  }, [cart.length, heldNotices.length]);
  const resetDraft = () => {
    setCart([]); setInvoiceDiscount(0); setRedeemPoints(0); setAmountPaid(''); setCustomerId(''); setCustQuery('');
    setNotes(''); setWalkName(''); setWalkPhone(''); setAddr(''); setOrderType('pickup'); setDriverId(''); setPaymentMethod('cash'); setLegs([]); setCollectAtDoor(false); setRx({});
    setHeldNotices([]);
  };
  const [showKeys, setShowKeys] = useState(false);
  const [selRow, setSelRow] = useState(-1);
  const scanInputRef = useRef<HTMLInputElement>(null);
  const paidRef = useRef<HTMLInputElement>(null);
  const submittingRef = useRef(false);
  const heldSubmitting = useRef(false);

  // Each load gets a number and only the newest may write state, so a slow answer for a previous branch cannot
  // replace the current branch's stock. A failed load is shown, never thrown: after a sale it would otherwise
  // look as if the sale itself had failed.
  const loadSeq = useRef(0);
  // The shift is read on its own so it can be re-read without reloading the catalogue: a failed read keeps the
  // last answer instead of telling the cashier there is no shift, and the till re-reads when it comes back into
  // view, because the drawer page can open the shift while this till is already on screen.
  const shiftSeq = useRef(0);
  const refreshShift = async () => {
    const mine = ++shiftSeq.current;
    const qs = selectedBranchId ? `?branch_id=${selectedBranchId}` : '';
    try {
      const s = await apiRequest<any>(`/api/shifts/current${qs}`);
      if (mine === shiftSeq.current) setCurrentShift(s);
    } catch {
      if (mine === shiftSeq.current && currentShift === undefined) setCurrentShift(undefined);
    }
  };
  const loadData = async () => {
    const mine = ++loadSeq.current;
    refreshShift();
    // The till is ready when the item list is. Everything else here is for looking things up, not for taking
    // money, and waiting for all of it together made the first scan wait on the slowest of four reads.
    setCatalogueLoading(true);
    loadCatalogue<MedicineItem>(activeBranchId)
      .then((meds) => { if (mine === loadSeq.current) setMedicines(meds); })
      .catch((err: any) => { if (mine === loadSeq.current) notify(err.message, 'error'); })
      .finally(() => { if (mine === loadSeq.current) setCatalogueLoading(false); });
    setBackgroundLoading(true);
    Promise.all([
      apiRequest<any[]>('/api/customers?limit=1000'),
      apiRequest<SaleRecord[]>(`/api/sales?branch_id=${activeBranchId}&limit=40`),
      apiRequest<any[]>('/api/customers/recent').catch(() => [] as any[]),
    ])
      .then(([custs, sales, recent]) => {
        if (mine !== loadSeq.current) return;
        setCustomers(custs);
        setSalesHistory(sales);
        setRecentCusts(recent);
      })
      .catch((err: any) => { if (mine === loadSeq.current) notify(err.message, 'error'); })
      .finally(() => { if (mine === loadSeq.current) setBackgroundLoading(false); });
  };

  useEffect(() => {
    loadData();
  }, [activeBranchId]);

  useEffect(() => {
    const again = () => { refreshShift(); };
    const onVisible = () => { if (document.visibilityState === 'visible') refreshShift(); };
    window.addEventListener('focus', again);
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      window.removeEventListener('focus', again);
      document.removeEventListener('visibilitychange', onVisible);
    };
  }, [selectedBranchId]);

  useEffect(() => {
    apiRequest<Record<string, string>>('/api/settings').then(setShop).catch(() => {});
  }, [receiptSale]);

  useEffect(() => {
    if (medicines.length === 0 || cart.length === 0) return;
    const { lines, moved } = refreshLines(cart);
    if (lines.some((l, i) => l.medicine !== cart[i].medicine)) {
      setCart(lines);
      if (moved) notify(L('اتحدّثت أسعار بعض الأصناف من أحدث قائمة أسعار', 'Some prices were refreshed from the latest price list'), 'info');
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [medicines]);

  // Real-time Clinical Safety Guardrails (DDI, duplicate active ingredient, patient allergy/chronic)
  const cartMedKey = cart.map((l) => l.medicine.id).join(',');
  useEffect(() => {
    if (cart.length === 0) {
      setClinicalAlerts([]);
      setClinicalCheckFailed(false);
      setClinicalLoading(false);
      return;
    }
    const ctl = new AbortController();
    const timer = window.setTimeout(() => {
      setClinicalLoading(true);
      apiRequest<{ alerts: ClinicalAlert[]; notice_en?: string; notice_ar?: string }>('/api/clinical/check', {
        method: 'POST',
        signal: ctl.signal,
        body: JSON.stringify({
          medicine_ids: cart.map((l) => l.medicine.id),
          customer_id: customerId ? Number(customerId) : null,
        }),
      })
        .then((res) => {
          if (!ctl.signal.aborted && Array.isArray(res?.alerts)) {
            setClinicalCheckFailed(false);
            setClinicalAlerts(res.alerts);
            setClinicalNotice(res.notice_en ? { en: res.notice_en, ar: res.notice_ar || res.notice_en } : undefined);
          }
        })
        .catch(() => {
          // offline, a server error, a timeout: the pharmacist must know the basket was never checked
          if (!ctl.signal.aborted) {
            setClinicalAlerts([]);
            setClinicalCheckFailed(true);
          }
        })
        .finally(() => {
          if (!ctl.signal.aborted) setClinicalLoading(false);
        });
    }, 180);
    return () => {
      window.clearTimeout(timer);
      ctl.abort();
    };
  }, [cartMedKey, customerId]);

  // Generate ETA / ZATCA TLV QR on receipt view (lazy-loads qrcode only when viewing receipt)
  useEffect(() => {
    if (!receiptSale || !user || !hasAnyRole(user.role, ['admin', 'pharmacist'])) {
      setReceiptQrDataUrl('');
      setReceiptEtaUuid('');
      setReceiptEta(undefined);
      return;
    }
    const ctl = new AbortController();
    apiRequest<{ qr_tlv?: string; state?: string; state_detail?: string; eta_status?: string; eta_uuid?: string }>(
      `/api/einvoice/sales/${receiptSale.id}/payload`,
      { signal: ctl.signal },
    )
      .then(async (res) => {
        if (ctl.signal.aborted) return;
        setReceiptEta({
          state: res?.state || (res?.qr_tlv ? 'ok' : 'pending'),
          detail: res?.state_detail || '',
          etaStatus: res?.eta_status || '',
        });
        setReceiptEtaUuid(res?.eta_uuid || '');
        if (!res?.qr_tlv) {
          setReceiptQrDataUrl('');
          return;
        }
        const url = await qrToDataURL(res.qr_tlv, { width: 112, margin: 1 });
        if (!ctl.signal.aborted) setReceiptQrDataUrl(url);
      })
      .catch(() => {
        // the till could not ask: the slip must not claim an e-receipt it cannot prove
        if (!ctl.signal.aborted) {
          setReceiptQrDataUrl('');
          setReceiptEtaUuid('');
          setReceiptEta({ state: 'pending', detail: '', etaStatus: 'unknown' });
        }
      });
    return () => ctl.abort();
  }, [receiptSale?.id, user?.role]);

  const handleSelectAlternative = (alt: AlternativeMedicine) => {
    const med = medicines.find((m) => m.id === alt.id);
    if (!med) {
      notify(L('هذا البديل غير متاح في مخزون الفرع الحالي', 'Alternative not available in current branch stock'), 'info');
      return;
    }
    if (altReplaceLid) {
      setCart((prev) => prev.map((l) => (l.lid === altReplaceLid ? { ...l, medicine: med, boxes: stripsOk(med) ? 0 : 1, strips: stripsOk(med) ? 1 : 0, tabs: 0, discount: 0 } : l)));
    } else {
      addToCart(med, insertAt);
      closeSearch();
    }
    setAltMedicineId(null);
    setAltReplaceLid(null);
  };

  const loadHeld = () => {
    setHeldLoading(true);
    apiRequest<{ count: number; held_invoices: HeldInvoiceRow[] }>(`/api/held-invoices?branch_id=${activeBranchId}`)
      .then((r) => { setHeld(Array.isArray(r?.held_invoices) ? r.held_invoices : []); setHeldError(''); })
      .catch((err: any) => setHeldError(err?.message || L('تعذر تحميل الفواتير المعلّقة', 'Could not load held invoices')))
      .finally(() => setHeldLoading(false));
  };
  useEffect(() => {
    loadHeld();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeBranchId]);
  useEffect(() => {
    if (showHeld) loadHeld();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [showHeld]);

  // Opening the held list drops focus on the first row so F7 -> Enter resumes without a
  // mouse; after a Del the focus moves to the next row, or onto the panel itself when the
  // list just emptied, so Escape can still close it.
  heldOpenRef.current = showHeld;
  useEffect(() => {
    if (showHeld || !heldReturnFocus.current) return;
    heldReturnFocus.current = false;
    heldToggleRef.current?.focus();
  }, [showHeld]);
  useEffect(() => {
    if (!heldOpenRef.current) return;
    const wrap = heldPanelRef.current;
    if (!wrap) return;
    const btns = wrap.querySelectorAll<HTMLButtonElement>('[data-held-resume]');
    if (btns.length > 0) {
      // clamp with the live value: a refresh that lands while the cashier is on row 3 keeps them there
      setHeldSel((cur) => Math.min(cur, btns.length - 1));
      if (!wrap.contains(document.activeElement)) btns[Math.min(heldSel, btns.length - 1)]?.focus();
    } else if (!wrap.contains(document.activeElement)) {
      const el = wrap.querySelector<HTMLElement>('[data-testid="held-panel"]') || wrap;
      el.focus();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [showHeld, held]);

  // toasts raised inside a setCart updater must not set the provider's state while React renders POSPage
  // a stock refusal is something the cashier has to read and act on: 3.8s is gone while they are still typing, and a
  // warning nobody saw is not a warning. The default stays 3.8s for every other toast.
  // 6.5s: the e2e assertions wait 5s for a value, and a toast that dies exactly when the assertion times out turns a
  // slow render into a hard red (see #2538 and the #1708 attempt record).
  const STOCK_REFUSAL_MS = 6500;
  const later = (msg: string, ttl = 3800) => queueMicrotask(() => notify(msg, 'error', ttl));

  // A quote is only a price for the branch it was read at (#2640). When the cashier's branch changes, every line's
  // quote stops answering and the effect below asks again - and the cashier is told the figures are being re-read
  // rather than watching them change under their hands.
  const branchSeenRef = useRef<number | null>(null);
  useEffect(() => {
    const seen = branchSeenRef.current;
    branchSeenRef.current = activeBranchId;
    if (seen === null || seen === activeBranchId) return;
    if (cart.length) notify(L('تم تغيير الفرع: بنقرأ أسعار السلة من الفرع الجديد.', 'Branch changed: re-reading the cart prices for this branch.'));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeBranchId]);

  // The price of a line is the server's to say: under batch_price the shop charges the batch's own price and a line
  // can span batches, so the till asks for the line it actually has, and asks again whenever that line changes.
  useEffect(() => {
    let cancelled = false;
    cart.forEach((l) => {
      if (quoteFor(quotesRef.current, l, activeBranchId)) return;
      quoteLine(l.medicine, activeBranchId, l)
        .then((q) => {
          if (!cancelled) setQuotes((prev) => ({ ...prev, [l.lid]: q }));
        })
        .catch(() => {
          if (!cancelled) later(L('مقدرناش نجيب سعر السطر من السيرفر. غيّر الكمية وحاول تاني.', "Could not get this line's price from the server. Change the quantity and try again."));
        });
    });
    return () => {
      cancelled = true;
    };
  }, [cart, activeBranchId]);
  const addToCart = (med: MedicineItem, at: number | null = null) => {
    if (med.available_quantity <= 0 && (med.available_tablets || 0) <= 0) {
      notify(L('هذا الصنف غير متاح (أو منتهي الصلاحية)', 'Out of non-expired stock in this branch!'), 'error');
      return;
    }
    // the shelf has it, but another open tab holds all of it: refuse the line and say who is holding it (#2538)
    if (poolFor(med) <= 0) {
      notify(shortStockWords(med, 0), 'error', STOCK_REFUSAL_MS);
      return;
    }
    setCart((prev) => {
      const existing = prev.find((l) => l.medicine.id === med.id);
      if (existing) {
        if (stripsOk(med) && existing.strips + 1 > Math.max(1, med.strips_per_box || 1)) {
          later(L('الأشرطة وصلت عدد أشرطة العلبة. زوّد العلبة بدل كده.', 'Strips reached the strips in one box. Add a box instead.'));
          return prev;
        }
        const next = stripsOk(med) ? { ...existing, strips: existing.strips + 1 } : { ...existing, boxes: existing.boxes + 1 };
        if (overStock(next)) {
          later(shortStockWords(med, poolFor(med)), STOCK_REFUSAL_MS);
          return prev;
        }
        return prev.map((l) => (l.lid === existing.lid ? next : l));
      }
      // Strip is the default unit. Without strips_per_box the medicine has no strip price, so it falls back to a box.
      const byStrip = stripsOk(med);
      const nl = { lid: newLid(), medicine: med, boxes: byStrip ? 0 : 1, strips: byStrip ? 1 : 0, tabs: 0, discount: 0 };
      if (at !== null && at >= 0 && at <= prev.length) return [...prev.slice(0, at), nl, ...prev.slice(at)];
      return [...prev, nl];
    });
  };

  const setPart = (lid: string, part: Part, raw: number) => {
    if (Number.isNaN(raw)) return;
    let emptied = false;
    setCart((prev) => {
      const next = prev.map((l) => {
        if (l.lid !== lid) return l;
        const typed = Math.max(0, Math.floor(raw || 0));
        const r = clampPart(l, part, typed);
        if (r.overLim) {
          later(
            part === 'strips'
              ? L(`الأشرطة لا تزيد عن عدد أشرطة العلبة (${N(r.lim)}). اكتب علبة بدل كده.`, `Strips cannot exceed the strips in one box (${N(r.lim)}). Use the Box column instead.`)
              : L(`الأقراص لا تزيد عن عدد أقراص الشريط (${N(r.lim)}). اكتب شريط بدل كده.`, `Tablets cannot exceed the tablets in one strip (${N(r.lim)}). Use the Strip column instead.`),
          );
        }
        if (r.room !== undefined) {
          // the clamp is never silent: the cashier sees the number it landed on and the reason for it (#2538)
          const landed = r.line[part];
          const unitWord = part === 'boxes' ? L('علبة', 'box(es)') : part === 'strips' ? L('شريط', 'strip(s)') : L('قرص', 'tablet(s)');
          const heldHere = holdElsewhere(l.medicine.id).tabs > 0;
          // a strip or tablets taken off the line to make room for the column the cashier typed in is a smaller sale
          // than the one they were building, so the till says it happened (#2683)
          const freedWords = r.freedStrips > 0
            ? L(
                ` والشريط اللي كان على السطر (${N(r.freedStrips)}) اتشال عشان العلبة تاخد مكانه.`,
                ` The ${N(r.freedStrips)} strip(s) that were on the line were removed to make room for the box.`,
              )
            : r.freedTabs > 0
              ? L(
                  ` والأقراص اللي كانت على السطر (${N(r.freedTabs)}) اتشالت عشان الشريط ياخد مكانها.`,
                  ` The ${N(r.freedTabs)} tablet(s) that were on the line were removed to make room for the strip.`,
                )
              : '';
          later(
            heldHere
              ? shortStockWords(l.medicine, r.room)
              : landed > 0
                ? L(
                    `المتاح ${N(landed)} ${unitWord} بس، والكمية اتقصرت على المتاح في المخزون.${freedWords}`,
                    `Only ${N(landed)} ${unitWord} available, so the quantity was cut to what the shelf has.${freedWords}`,
                  )
                : L(
                    'لا توجد كمية متاحة من الوحدة دي في المخزون. اكتب الوحدة الأصغر (شريط أو قرص) بدل كده.',
                    'No stock left in that unit. Use the smaller unit (strip or tablet) instead.',
                  ),
            STOCK_REFUSAL_MS,
          );
          // a line this tab cannot sell at all is not left on screen as a row of zeros
          if (lineTabs(r.line) <= 0) emptied = true;
        }
        // what the cashier typed is kept, so a catalogue refresh can put it through the clamp again
        return { ...r.line, asked: { part, value: typed } } as CartLine;
      });
      return emptied ? next.filter((l) => l.lid !== lid || lineTabs(l) > 0) : next;
    });
  };

  const setLineDiscount = (lid: string, raw: number) => {
    if (Number.isNaN(raw)) return;
    setCart((prev) =>
      prev.map((l) => (l.lid === lid ? { ...l, discount: Math.min(lineGross(l), Math.max(0, raw || 0)) } : l))
    );
  };

  const setLineDiscountPct = (lid: string, pct: number) => {
    if (Number.isNaN(pct)) return;
    setCart((prev) =>
      prev.map((l) => {
        if (l.lid !== lid) return l;
        const p = Math.min(100, Math.max(0, pct || 0));
        return { ...l, discount: Math.round(lineGross(l) * p) / 100 };
      })
    );
  };

  const removeLine = (lid: string) => setCart((prev) => prev.filter((l) => l.lid !== lid));

  useEffect(() => {
    if (posQuickBarcode && medicines.length > 0) {
      const found = medicines.find((m) => m.barcode === posQuickBarcode);
      if (found) addToCart(found);
      else notify(L('الباركود ده مش مسجل عندك', 'Barcode not registered'), 'error'); // was a silent no-op
      setPosQuickBarcode(null);
    }
  }, [posQuickBarcode, medicines]);

  // Search results (also used for the product cards), with Arabic normalization + GS1 2D GTIN matching
  const filteredMeds = useMemo(() => {
    const q = search.trim();
    if (!q) return medicines;
    const gs1 = parseGs1Barcode(q);
    if (gs1.isGs1 && (gs1.ean13 || gs1.gtin)) {
      const byGs1 = medicines.filter((m) => m.barcode === gs1.ean13 || m.barcode === gs1.gtin);
      if (byGs1.length > 0) return byGs1;
    }
    return medicines.filter(
      (m) =>
        matchesSearch(m.name_en, q) ||
        matchesSearch(m.name_ar, q) ||
        matchesSearch(m.brand_name, q) ||
        matchesSearch(m.active_ingredient, q) ||
        matchesSearch(m.barcode, q)
    );
  }, [medicines, search]);

  useEffect(() => setHi(0), [search]);

  useEffect(() => {
    const q = custQuery.trim();
    if (q.length < 2) {
      setCustRemote([]);
      return;
    }
    let alive = true;
    const timer = setTimeout(() => {
      apiRequest<any[]>(`/api/customers?search=${encodeURIComponent(q)}&limit=8`)
        .then((rows) => {
          if (alive) setCustRemote(rows);
        })
        .catch(() => {
          if (alive) setCustRemote([]);
        });
    }, 250);
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [custQuery]);

  const custMatches = useMemo(() => {
    const q = normalizeSearch(custQuery);
    if (!q) return [] as any[];
    const digits = q.replace(/^#/, '').replace(/^0+/, '');
    const local = customers.filter(
      (c) =>
        (/^#?\d+$/.test(q) && String(c.id) === digits) ||
        matchesSearch(c.name_en, custQuery) ||
        matchesSearch(c.name_ar, custQuery) ||
        matchesSearch(c.phone, custQuery) ||
        matchesSearch(c.code, custQuery)
    );
    // the till holds the first 1000 customers, so a number or a name past that (or a number spelled
    // another way) is only reachable through the server's own search
    const seen = new Set(local.map((c) => c.id));
    const remote = custRemote.filter((c) => !seen.has(c.id));
    return [...local, ...remote]
      .sort((x, y) => (String(y.id) === digits ? 1 : 0) - (String(x.id) === digits ? 1 : 0))
      .slice(0, 8);
  }, [customers, custRemote, custQuery]);
  const chooseCustomer = (c: any) => {
    // a customer the server search found is not in the list the till loaded: keep it here, or the
    // field and the invoice would show nothing for the person just picked
    setCustomers((prev) => (prev.some((x) => x.id === c.id) ? prev : [...prev, c]));
    setCustomerId(c.id);
    setAddr(c.address || '');
    setCustQuery('');
    setCustOpen(false);
    setRedeemPoints(0);
    custRef.current?.blur();
  };

  // Repeat a chronic customer's last purchase: load the newest history invoice into the cart at today's prices/stock.
  // Box-unit lines map to whole boxes; tablet-unit lines decompose to boxes/strips/tabs. Lines that no longer map to
  // sellable stock in this branch (unknown medicine, nothing non-expired, tablet unit without a strip price) are skipped
  // and named in a notice, never silently added.
  const repeatLastPurchase = async () => {
    if (!customerId) return;
    try {
      const purchases = await apiRequest<any[]>(`/api/customers/${customerId}/purchases`);
      const last = (purchases || []).find((p: any) => p.status === 'completed' && (p.items || []).length > 0);
      if (!last) { notify(L('لا توجد مشتريات سابقة للعميل ده', 'No previous purchases for this customer'), 'error'); return; }
      const skipped: string[] = [];
      // Eager update (not a functional setCart): the skip notice below must know what actually landed.
      {
        let next = [...cart];
        for (const it of last.items as any[]) {
          const qty = Math.max(1, Math.floor(Number(it.quantity) || 0));
          const name = (lang === 'ar' ? it.name_ar || it.name_en : it.name_en || it.name_ar) || `#${it.medicine_id}`;
          const med = medicines.find((m) => m.id === it.medicine_id);
          if (!med || (med.available_quantity <= 0 && (med.available_tablets || 0) <= 0)) { skipped.push(name); continue; }
          // the pack rule is posMath's, so a repeated invoice splits into boxes and strips the same way the till counts them
          const perBox = tabsPerBox(med);
          const tps = unitSize(med, 'strip');
          let boxes = 0; let strips = 0; let tabs = 0;
          if (it.unit === 'tablet') {
            if (!stripsOk(med)) { skipped.push(name); continue; }
            boxes = Math.floor(qty / perBox);
            strips = Math.floor((qty % perBox) / tps);
            tabs = qty % tps;
            if (boxes + strips + tabs === 0) tabs = qty;
          } else {
            boxes = qty;
          }
          const existing = next.find((l) => l.medicine.id === med.id);
          const nl: CartLine = existing
            ? { ...existing, boxes: existing.boxes + boxes, strips: existing.strips + strips, tabs: existing.tabs + tabs }
            : { lid: newLid(), medicine: med, boxes, strips, tabs, discount: 0 };
          if (overStock(nl)) { skipped.push(name); continue; }
          next = existing ? next.map((l) => (l.lid === existing.lid ? nl : l)) : [...next, nl];
        }
        setCart(next);
      }
      if (skipped.length) notify(L(`اتضافت الفاتورة، واتخطّى: ${skipped.join('، ')}`, `Invoice loaded; skipped: ${skipped.join(', ')}`), 'error');
      else notify(L('اتضافت آخر فاتورة للسلة', 'Last purchase added to the cart'));
    } catch (e: any) { notify(e.message, 'error'); }
  };

  const [insertAt, setInsertAt] = useState<number | null>(null);
  const insertBelow = (idx?: number) => {
    const i = idx !== undefined ? idx : selRow >= 0 && selRow < cart.length ? selRow : cart.length - 1;
    setInsertAt(Math.max(0, i + 1));
    setSearch('');
    setSearchOpen(true);
  };
  const navCell = (e: React.KeyboardEvent<HTMLInputElement>, idx: number) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const r = idx + (e.key === 'ArrowDown' ? 1 : -1);
      const c = Number(e.currentTarget.dataset.c);
      const row = (Array.from(document.querySelectorAll(`input[data-r="${r}"]`)) as HTMLInputElement[]).filter((x) => !x.disabled);
      const tgt = row.find((x) => Number(x.dataset.c) === c) || row.reduce((best: HTMLInputElement | null, x) => (!best || Math.abs(Number(x.dataset.c) - c) < Math.abs(Number(best.dataset.c) - c) ? x : best), null);
      if (tgt) { tgt.focus(); tgt.select(); }
      return;
    }
    if (e.key !== 'Enter' || e.shiftKey || e.ctrlKey) return;
    e.preventDefault();
    const all = Array.from(document.querySelectorAll('input[data-r]')) as HTMLInputElement[];
    const cells = all.filter((el) => !el.disabled);
    const at = cells.indexOf(e.currentTarget);
    const next = cells[at + 1];
    if (next) { next.focus(); next.select(); } else insertBelow(idx);
  };

  /**
   * The quantity and money cells take a scanner burst without keeping it.
   *
   * A wedge scanner types into whatever has focus. Before this, a pack scanned while the cashier was on a quantity
   * cell put 13 digits into that cell, and the scanner's Enter moved to the next cell - the wrong quantity stayed on
   * the bill and the sale completed on it, with nothing on the screen saying so. The burst is recognised by key timing
   * (ScanBurst), every character after the first is stopped, and on Enter the cell is put back exactly as it was and
   * the payload is resolved as a barcode.
   *
   * A burst too short to be a barcode is typing: the digits are put back where they were headed, so a cashier who
   * types two digits quickly is not punished for it.
   */
  const scanBurstRef = useRef(new ScanBurst());
  const preBurstRef = useRef<{ idx: number; cell: number; value: string } | null>(null);

  const restoreCell = (idx: number, cell: number, value: string) => {
    const line = cart[idx];
    if (!line) return;
    if (cell === 0) setPart(line.lid, 'boxes', Number(value) || 0);
    else if (cell === 1) setPart(line.lid, 'strips', Number(value) || 0);
    else if (cell === 2) setPart(line.lid, 'tabs', Number(value) || 0);
    else if (cell === 3) setLineDiscount(line.lid, Number(value) || 0);
    else if (cell === 4) setLineDiscountPct(line.lid, Number(value) || 0);
  };

  const handleCellKey = (e: React.KeyboardEvent<HTMLInputElement>, idx: number) => {
    const cell = Number((e.currentTarget as HTMLInputElement).dataset.c);
    const result = scanBurstRef.current.feed(e.key, Date.now(), { control: e.ctrlKey, meta: e.metaKey, alt: e.altKey });

    if (result.type === 'pass') {
      // the value before this key lands is the value the cell must return to if a burst follows
      if (e.key.length === 1) {
        preBurstRef.current = { idx, cell, value: (e.currentTarget as HTMLInputElement).value };
      }
      navCell(e, idx);
      return;
    }

    if (result.type === 'swallow') {
      e.preventDefault();
      return;
    }

    // the burst ended on Enter: the grid must not move, and the cell goes back to what it held
    e.preventDefault();
    const pre = preBurstRef.current;
    preBurstRef.current = null;
    const known = pre && pre.idx === idx;
    if (result.isBarcode) {
      if (known) restoreCell(idx, pre.cell, pre.value);
      applyScanRef.current(result.raw);
      return;
    }
    if (known) restoreCell(idx, pre.cell, `${pre.value}${result.raw}`);
  };

  // A scan the desktop shell already captured (the scanner typed while focus was on the page body, or the pharmacy
  // turned capture on) arrives as one event. It lands in the same resolver as a burst in a cell, so there is one rule.
  useEffect(() => {
    const bridge = getDesktopBridge();
    if (!bridge?.onScannerScan) return undefined;
    const unsubscribe = bridge.onScannerScan((payload) => {
      if (payload && typeof payload.raw === 'string' && payload.raw.trim() !== '') {
        applyScanRef.current(payload.raw);
      }
    });
    return () => { unsubscribe?.(); };
  }, []);
  const openSearch = (seed = '') => {
    setInsertAt(null);
    setSearch(seed);
    setSearchOpen(true);
  };
  const closeSearch = () => {
    setSearchOpen(false);
    setInsertAt(null);
    setSearch('');
    setTimeout(() => { const el = document.querySelector('[data-first-qty]') as HTMLInputElement | null; el?.focus(); el?.select(); }, 60);
  };
  const pickMedicine = (med: MedicineItem, viaScan = false) => {
    addToCart(med, insertAt);
    const newPos = insertAt;
    if (viaScan) {
      // Rapid scanner loop: keep the search dialog open, cleared, with focus in the input.
      // Closing it here would drop focus onto the new row's qty cell, and the next scan's
      // digits would corrupt that quantity instead of adding the next medicine.
      setInsertAt(null);
      setSearch('');
      return;
    }
    closeSearch();
    if (newPos !== null) setSelRow(newPos);
  };

  /**
   * A barcode that arrived without passing through the search box - a burst in a quantity cell, or the desktop
   * bridge's own scan event. It resolves by the same rule the search box uses on Enter (resolveScan), and it never
   * falls back to a name search: a scanner that drops a digit must say "not registered", not add the wrong pack.
   */
  const applyScan = (raw: string) => {
    const res = resolveScan(raw, medicines);
    if (res.kind === 'expired') {
      notify(
        L(
          `محظور البيع: العبوة منتهية الصلاحية حسب باركود GS1 (${res.expiryDate})`,
          `Blocked: Expired pack detected in GS1 2D barcode (${res.expiryDate})`
        ),
        'error'
      );
      return;
    }
    if (res.kind === 'match') {
      addToCart(res.medicine, null);
      return;
    }
    notify(L('الباركود ده مش مسجل عندك', 'Barcode not registered'), 'error');
  };
  const applyScanRef = useRef(applyScan);
  applyScanRef.current = applyScan;

  const handleSearchKey = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setHi((h) => Math.min(h + 1, filteredMeds.length - 1));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setHi((h) => Math.max(h - 1, 0));
    } else if (e.key === 'Escape') {
      e.preventDefault();
      closeSearch();
    } else if (e.key === 'Enter' && search.trim()) {
      e.preventDefault();
      const scanned = unwrapInternalQr(search);
      const gs1 = parseGs1Barcode(scanned);
      if (gs1.isGs1 && gs1.isExpired) {
        notify(
          L(
            `محظور البيع: العبوة منتهية الصلاحية حسب باركود GS1 (${gs1.expiryDate})`,
            `Blocked: Expired pack detected in GS1 2D barcode (${gs1.expiryDate})`
          ),
          'error'
        );
        return;
      }
      const qNorm = normalizeSearch(scanned);
      const exact = medicines.find(
        (m) =>
          m.barcode === scanned.trim() ||
          normalizeSearch(m.barcode) === qNorm ||
          sameBarcode(m.barcode, qNorm) ||
          (gs1.isGs1 && (m.barcode === gs1.ean13 || m.barcode === gs1.gtin))
      );
      if (exact) {
        pickMedicine(exact, true);
        return;
      }
      // A scanned barcode must never fall back to a fuzzy substring match: scanners can drop a
      // digit and a substring of another medicine's barcode would silently add the WRONG item.
      const looksBarcode = gs1.isGs1 || scanned !== search || /^\d{6,}$/.test(qNorm.replace(/\s+/g, ''));
      if (looksBarcode) {
        notify(L('الباركود ده مش مسجل عندك', 'Barcode not registered'), 'error');
        return;
      }
      const pickMed = filteredMeds[hi] || filteredMeds[0];
      if (pickMed) {
        pickMedicine(pickMed);
      } else {
        notify(L('لا يوجد دواء بالاسم ده', 'No medicine matches'), 'error');
      }
    }
  };

  // ---- Totals ----
  // every figure on the screen comes from the server's quote for the line, never from the till's own arithmetic
  const cartPriced = useMemo(
    // the line carries the server's answer itself, not a bare number: lineGross re-checks that the answer still
    // describes this line (units, quantities, and its parts adding up) before the till shows its total
    () => cart.map((l) => { const q = quoteFor(quotes, l, activeBranchId); return q ? { ...l, quote: q } : l; }),
    [cart, quotes, activeBranchId]
  );
  // a line whose price is still in flight has no confirmed total: the sale waits for it rather than ring up a guess
  const priceUpdating = cart.some((l) => !quoteFor(quotes, l, activeBranchId));
  const splitOn = legs.length >= 2;
  const creditOn = paymentMethod === 'credit' && !splitOn; // credit is a whole-sale method; the server refuses a credit leg
  // '' means "paid exactly what is due" for every other method; on a credit sale it means nothing paid yet
  const paidInput = splitOn ? String(legsTotal(legs)) : creditOn && amountPaid.trim() === '' ? '0' : amountPaid;
  const cap = discountCapFor(user?.role);  // the server's own caps, by role
  const selectedCustomer = customers.find((c) => c.id === Number(customerId));
  // #2535: what the folded part of the header hides right now, and what to say about it on the toggle
  const hideNameField = narrowHeader && !headerDetailsOpen && !selectedCustomer;
  const hideNotesField = narrowHeader && !headerDetailsOpen;
  const hiddenHeaderFields = [
    hideNameField && walkName.trim() !== '' ? L('اسم العميل', 'Customer name') : '',
    hideNotesField && notes.trim() !== '' ? L('ملاحظات', 'Notes') : '',
  ].filter(Boolean);
  const hiddenHeaderLabel = hiddenHeaderFields.length
    ? `${L('بيانات مخبأة في التفاصيل', 'Hidden in details')}: ${hiddenHeaderFields.join(' · ')}`
    : '';
  // The shop's rate is only known once its settings have loaded. An unknown rate goes to the server as no field at
  // all, and the server then charges the shop's rate; a zero here would be a stated rate of zero, which on a rated
  // shop is a refusal the cashier cannot get past.
  const shopRateKnown = shop.tax_rate !== undefined && shop.tax_rate !== null && shop.tax_rate !== '';
  const taxRatePct = shopRateKnown ? Number(shop.tax_rate) : 0;
  const walletFeePct = Number(shop.wallet_fee_pct) || 1;
  // the wallet fee is on the bill part the wallet legs settle (server rule), not on the whole invoice
  const splitWallet = splitOn ? legsTotal(legs.filter((l) => l.method === 'wallet')) : undefined;
  const splitOther = splitOn ? legsTotal(legs.filter((l) => l.method !== 'wallet')) : undefined;
  const totalsInput = {
    invoiceDiscount, redeemPoints, cap, taxRatePct, walletFeePct,
    paymentMethod, amountPaid: paidInput,
    splitWallet, splitOther,
  };
  const policyTotal = computeTotals(cartPriced, totalsInput).totalDue;
  const insuranceShare = policy ? estimateShare(policyTotal, policy) : 0;
  const {
    grossSubtotal, lineDiscounts, loyaltyDiscount, discountPct, maxDiscount, overCap, overSubtotal, taxAmount,
    hasCart, walletFee, amountDue, paidNum, diff, changeDue, underpaid,
  } = computeTotals(cartPriced, {
    invoiceDiscount, redeemPoints, cap, insuranceShare, taxRatePct, walletFeePct,
    paymentMethod, amountPaid: paidInput,
    splitWallet, splitOther,
  });
  const atDoor = orderType === 'delivery' && collectAtDoor; // the driver takes the cash at the door, so nothing is paid at the till
  const rxMissing = controlledMeds(cart).some((m) => !rxComplete(rx[m.id]));
  const blocked = saleBlocked({
    hasCart, rxMissing, submitting, overCap, overSubtotal, underpaid, atDoor, creditOn,
    hasCustomer: !!customerId,
    shiftMissing: currentShift !== undefined && !currentShift?.shift,
    customerAddressMissing: !!customerId && !addr.trim(),
    deliveryIncomplete: orderType === 'delivery' && (!driverId || !addr.trim()),
    heldNoticePending: heldBlocking,  // a named re-price is shown, not gated; only a change that can charge by accident stops the till
    priceUpdating,  // a line changed and the server has not priced it yet
  });

  // F9 while the sale is blocked used to die silently. Say why and put focus where the
  // fix goes, so a keyboard-only cashier is never stuck (scanner-first flow).
  const tryCompleteSale = () => {
    if (!hasCart) { notify(L('الفاتورة فاضية', 'The invoice is empty'), 'error'); return; }
    if (priceUpdating) { notify(L('الأسعار لسه بتتأكد من السيرفر، استنى لحظة', 'Prices are still being confirmed by the server, one moment'), 'error'); return; }
    if (heldBlocking) {
      // a resumed cart whose insurance or customer changed: the pharmacist has to confirm the price the customer now
      // owes before anything is charged, so a missed toast can never bill an insured patient the full amount
      notify(L('راجع تنبيه الفاتورة المستكملة وأكّده قبل البيع', 'Review and acknowledge the resumed cart\'s notice before selling'), 'error');
      return;
    }
    if (rxMissing) {
      const m = controlledMeds(cart).find((x) => !rxComplete(rx[x.id]));
      notify(L('كمّل بيانات الروشتة للأدوية المخدرة قبل البيع', 'Finish the prescription details for controlled drugs first'), 'error');
      if (m) setTimeout(() => { (document.querySelector(`fieldset[data-rx-med="${m.id}"] input`) as HTMLInputElement | null)?.focus(); }, 60);
      return;
    }
    if (overCap || overSubtotal) { notify(L('الخصم عدّى الحد المسموح', 'The discount is over the allowed limit'), 'error'); return; }
    if (creditOn && !customerId) {
      notify(L('البيع الآجل محتاج عميل مسجل', 'A credit sale needs a registered customer'), 'error');
      return;
    }
    if (underpaid && !atDoor && !creditOn) {
      notify(L('المدفوع أقل من المطلوب', 'The paid amount is less than the total'), 'error');
      paidRef.current?.focus(); paidRef.current?.select();
      return;
    }
    if (currentShift !== undefined && !currentShift?.shift) {
      // This copy may be stale - the drawer page can have opened the shift since it was read. Re-read it, so the
      // cashier's next press sells instead of the till staying closed on a copy that is out of date.
      void refreshShift();
      notify(L('لا يوجد شفت مفتوح', 'No open shift'), 'error');
      return;
    }
    if (orderType === 'delivery' && (!driverId || !addr.trim())) { notify(L('اختار الطيار واكتب العنوان للتوصيل', 'Pick a driver and enter the delivery address'), 'error'); return; }
    handleCompleteSale(); // nothing blocking (or already submitting, which it guards)
  };

  /** Everything that happens once the server holds the sale: the normal path and the frozen cart's retry share it, so
   *  a sale recovered from an unconfirmed attempt lands on the screen exactly like one that answered first time. */
  const afterSaleRecorded = async (sale: SaleRecord) => {
    if (clinicalAlerts.length) {
      // the pharmacist saw clinical alerts and sold through them: log that for the audit trail.
      // Fire-and-forget - logging must never hold up the till.
      void apiRequest('/api/clinical/acknowledge', {
        method: 'POST',
        body: JSON.stringify({
          sale_id: sale.id,
          customer_id: customerId ? Number(customerId) : null,
          alerts: clinicalAlerts.map((a) => ({ code: a.code, rule_id: a.rule_id ?? '', severity: a.severity, medicine_ids: a.medicine_ids })),
        }),
      }).catch(() => {});
    }
    setRx({});
    setPolicyId('');
    setCheckoutSalt(newSalt()); // this basket is sold: the next one is a new sale
    setReceiptReprint(false);
    setReceiptSale(sale);
    closeTab(activeTab, true);
    notify(L(`تم إصدار الفاتورة ${sale.invoice_number}`, `Sale completed: ${sale.invoice_number}`));
    await Promise.all([loadData(), refreshGlobal()]);
  };

  const handleCompleteSale = async () => {
    if (blocked || idemRefusal || submittingRef.current) return;
    // A previous sale's answer is still unknown: nothing leaves this till until the cashier has answered it, or the
    // same basket would go out under a new key and become a second invoice.
    if (unconfirmed) { notify(L('فيه محاولة بيع لسه مش معروف إذا اتسجلت. جاوب على السؤال فوق الأول.', 'An earlier sale is still unconfirmed. Answer the question above first.'), 'error'); return; }
    submittingRef.current = true; // blocks a second tap before React re-renders
    setSubmitting(true);
    setIdemRefusal(null); // a fresh attempt: the last refusal is answered by this one
    // built inside the try, but the catch needs them: a sale whose answer never arrives is remembered by the exact
    // request that went out, so the retry from the frozen cart sends the same body under the same key
    let saleBody: any = null;
    let saleKey = '';
    try {
      saleBody = {
          branch_id: activeBranchId,
          customer_id: customerId ? Number(customerId) : null,
          // the id the till holds, not the one it managed to look up: a sale must never drop the insurer because the
          // policy list was still loading, and the server refuses a policy that is not this customer's
          ...(policyId ? { insurance_policy_id: Number(policyId) } : {}),
          items: cartPriced.flatMap((l) => splitLineDiscount(l, quoteFor(quotes, l, activeBranchId)?.parts)),
          discount_amount: invoiceDiscount,
          // the shop's own rate, stated: a sale that leaves the rate out is charged the shop's rate, and a zero
          // now means a line priced at zero (#2281). An unknown rate is left out rather than sent as a zero.
          ...(shopRateKnown ? { tax_rate: taxRatePct } : {}),
          payment_method: atDoor ? 'cash' : splitOn ? largestLegMethod(legs) : paymentMethod,
          amount_paid: atDoor ? 0 : paidNum,
          ...(atDoor ? { collect_at_door: true } : splitOn ? { payments: legsPayload(legs) } : {}),
          ...(controlledMeds(cart).length ? { controlled_dispensing: rxPayload(cart, rx) } : {}),
          redeem_loyalty_points: redeemPoints,
          notes: notes.trim(),
          customer_name: customerId ? '' : walkName.trim(),
          customer_phone: customerId ? '' : walkPhone.trim(),
          customer_address: addr.trim(),
          order_type: orderType,
          driver_id: orderType === 'delivery' && driverId ? driverId : null,
      };
      saleKey = basketKey(checkoutSalt, saleBody);
      const sale = await apiRequest<SaleRecord>('/api/sales', {
        method: 'POST',
        // built from the body actually sent: the same basket replays, a changed one is a new sale
        headers: { 'Idempotency-Key': saleKey },
        body: JSON.stringify(saleBody),
      });
      setSaleFailure(null);
      await afterSaleRecorded(sale);
    } catch (err: any) {
      const status = Number(err?.status || 0);
      // The answer never arrived: the request may already be on the server. The proxy says when it is certain the
      // request never left (`maybe_recorded: false`); otherwise a dropped link, a timeout or a 5xx is exactly the
      // case where the sale may exist, and the cart is frozen with the question rather than left editable.
      const neverLeft = err?.detail?.maybe_recorded === false;
      const maybeRecorded = !neverLeft && !err?.recorded
        && (!status || status >= 500 || err?.code === 'idempotency_outcome_unknown');
      if (maybeRecorded) {
        setUnconfirmed({ key: saleKey, body: saleBody, at: Date.now(), total: Number(amountDue) || 0, lines: cartPriced.length, tabId: activeTab });
      }
      // One of the three idempotency refusals: said in the cashier's own words, beside the button, and the day's
      // list is re-read so the invoice the server already holds is on screen instead of in the cashier's memory.
      const refusal = refusalOf(err);
      if (refusal) {
        setIdemRefusal({ kind: refusal.kind, message: refusal.message });
        if (refusal.kind !== 'in-progress') await Promise.all([loadData(), refreshGlobal()]).catch(() => undefined);
      } else if (!maybeRecorded) {
        // The server answered and the sale did not go through, and no other panel speaks for this answer. A toast
        // would be gone in three seconds while the cashier is looking at the customer or the drawer, so it stays on
        // the screen, with the cart untouched, until the cashier retries or dismisses it.
        setSaleFailure(err?.message || L('تعذر إتمام البيع', 'Could not complete the sale'));
      } else {
        notify(err.message, 'error');
      }
      // the catalogue moved under the cart: re-read it and put the new price on the line, so the cashier
      // sees what the till now charges instead of pressing F9 into the same refusal
      if (err?.code === 'price_changed') {
        const fresh = await loadCatalogue<MedicineItem>(activeBranchId, { force: true }).catch(() => null);
        if (fresh) {
          setMedicines(fresh);
          setCart((c) => c.map((l) => ({ ...l, medicine: fresh.find((m) => m.id === l.medicine.id) || l.medicine })));
        }
        // the refusal says a price moved, so no line's answer is a price any more: forget them all and let the till
        // ask again for the lines it is holding. The screen shows no figure (and the sale stays blocked) until the
        // server has answered for the cart that will actually be sent - never the price from before the refusal.
        setQuotes({});
        await loadData();
      }
      // The server is the authority on whether this branch has a shift: whatever it just said, re-read it so the
      // till shows the same state instead of its own stale copy.
      if (err?.code === 'shift_required' || err?.code === 'shift_ambiguous') refreshShift();
    } finally {
      submittingRef.current = false;
      setSubmitting(false);
    }
  };

  // A 409 says the first call is still running, so the answer arrives on its own: clear the banner after a few
  // seconds and the next press replays the same key - the server hands back the invoice it recorded, not a second one.
  useEffect(() => {
    if (idemRefusal?.kind !== 'in-progress') return;
    const t = setTimeout(() => setIdemRefusal(null), 4000);
    return () => clearTimeout(t);
  }, [idemRefusal]);

  /** The cashier looked at the day's list and the invoice is there: this cart is done, and the next basket is a new
   *  sale (fresh salt), never a replay of this one. */
  const unconfirmedLanded = () => {
    setUnconfirmed(null);
    setCheckoutSalt(newSalt());
    setReceiptReprint(false);
    setRx({});
    closeTab(activeTab, true);
    notify(L('تمام — ابدأ فاتورة جديدة.', 'OK - start a new invoice.'));
    void Promise.all([loadData(), refreshGlobal()]).catch(() => undefined);
  };

  /** The cashier looked and the invoice is not there: the same request goes again under the same key. The server
   *  either records it (it never landed) or replays the invoice it already holds (it did) - one sale either way. */
  const unconfirmedNotRecorded = async () => {
    if (!unconfirmed || resolvingUnconfirmed) return;
    setResolvingUnconfirmed(true);
    try {
      const sale = await apiRequest<SaleRecord>('/api/sales', {
        method: 'POST',
        headers: { 'Idempotency-Key': unconfirmed.key },
        body: JSON.stringify(unconfirmed.body),
      });
      setUnconfirmed(null);
      await afterSaleRecorded(sale);
    } catch (err: any) {
      notify(err.message, 'error');
    } finally {
      setResolvingUnconfirmed(false);
    }
  };

  // Return invoice: pick how much of each line goes back
  const openReturn = (sale: SaleRecord) => {
    setReturnSale(sale);
  };

  // ---- Hold / resume ----
  // What the cart is, as the server takes it: the same item list a sale sends, so a held cart and a sold cart
  // price the same way. A hold carries no payment: the money is only settled when the sale is completed.
  const holdBody = () => ({
    branch_id: activeBranchId,
    customer_id: customerId ? Number(customerId) : null,
    ...(policyId ? { insurance_policy_id: Number(policyId) } : {}),
    items: cartPriced.flatMap((l) => splitLineDiscount(l, quoteFor(quotes, l, activeBranchId)?.parts)),
    discount_amount: invoiceDiscount,
    // the same rate the sale will state: a held cart priced at one rate and sold at another is a cart that changes
    // its mind on the way to the drawer (#2281). Unknown rate: left out, so the server charges the shop's.
    ...(shopRateKnown ? { tax_rate: taxRatePct } : {}),
    // the money the cashier chose goes with the cart. Parked as cash no matter what, a credit sale came back as a
    // cash one and the customer who was told to pay later was asked for the money at the counter.
    payment_method: atDoor ? 'cash' : splitOn ? largestLegMethod(legs) : paymentMethod,
    // an untouched paid box means "exactly what is due" on the screen, but a parked cart has settled nothing: only
    // money the cashier actually entered (a deposit, a split tender) goes to the server with the hold
    amount_paid: atDoor ? 0 : splitOn || amountPaid.trim() !== '' ? paidNum : 0,
    ...(atDoor ? { collect_at_door: true } : splitOn ? { payments: legsPayload(legs) } : {}),
    notes: notes.trim(),
    customer_name: customerId ? '' : walkName.trim(),
    customer_phone: customerId ? '' : walkPhone.trim(),
    customer_address: addr.trim(),
    order_type: orderType,
    driver_id: orderType === 'delivery' && driverId ? Number(driverId) : null,
    redeem_loyalty_points: redeemPoints,
  });

  const holdCart = () => {
    // F6 while a sale is on the wire would park a copy of the cart that is being sold: the sale clears the screen and
    // the held row stays behind, ready to be resumed and sold again with the stock already taken. Same gate as F9.
    if (!hasCart || heldSubmitting.current || submittingRef.current) return;
    // the slip and the sale answer to the same money rules: a cart the sale would refuse cannot be parked and handed
    // to the customer as the price. F6 reads this too, not only the button.
    if (overCap || overSubtotal) { notify(L('الخصم عدّى الحد المسموح', 'The discount is over the allowed limit'), 'error'); return; }
    heldSubmitting.current = true;
    apiRequest<HeldInvoiceRow>('/api/held-invoices', { method: 'POST', body: JSON.stringify(holdBody()) })
      .then(() => {
        resetDraft();
        notify(L('تم تعليق الفاتورة', 'Invoice put on hold'), 'info');
        loadHeld();
        openSearch();
      })
      .catch((err: any) => notify(err?.message || L('تعذر تعليق الفاتورة', 'Could not hold the invoice'), 'error'))
      .finally(() => { heldSubmitting.current = false; });
  };

  /** The cart a resumed hold comes back as: today's prices, and a line whose stock fell stays visible. */
  const cartFromPayload = (items: any[]): CartLine[] =>
    (items || []).map((i) => {
      const med = medicines.find((m) => m.id === i.medicine_id);
      return {
        lid: newLid(),
        medicine: med || ({ id: i.medicine_id, name_en: '', name_ar: '', selling_price: i.unit_price } as unknown as MedicineItem),
        boxes: (i.unit || 'box') === 'box' ? Number(i.quantity) || 0 : 0,
        strips: i.unit === 'strip' ? Number(i.quantity) || 0 : 0,
        tabs: i.unit === 'tablet' ? Number(i.quantity) || 0 : 0,
        discount: Number(i.discount_amount) || 0,
      };
    });

  const resumeCart = (row: HeldInvoiceRow) => {
    if (hasCart) {
      notify(L('علّق أو أفرغ الفاتورة الحالية أولاً', 'Hold or clear the current invoice first'), 'error');
      return;
    }
    apiRequest<{ sale_payload: any; held_invoice?: { payment_method?: string; amount_paid?: number; payments?: { method: string; amount: number }[] }; price_changes?: { medicine_id: number; name_en: string; name_ar: string; old_unit_price: number; new_unit_price: number }[]; stock?: { medicine_id: number; name_en?: string; name_ar?: string; available_tablets?: number; needed_tablets?: number; ok?: boolean }[]; notices?: HeldNotice[]; needs_ack?: boolean }>(
      `/api/held-invoices/${row.id}/resume`,
      { method: 'POST' }
    )
      .then((res) => {
        const payload = res?.sale_payload || {};
        // the server re-checks the cart's stock when it resumes it: a line that no longer fits is marked on the line
        // (and said out loud), because otherwise the cashier parks it again thinking it is safe and only learns at F9
        const shortStock = (Array.isArray(res?.stock) ? res.stock : []).filter((s) => s && s.ok === false);
        const shortById = new Map(shortStock.map((s) => [s.medicine_id, s]));
        setCart(cartFromPayload(payload.items).map((l) => {
          const s = shortById.get(l.medicine.id);
          return s ? { ...l, short: { available: Number(s.available_tablets) || 0, needed: Number(s.needed_tablets) || 0 } } : l;
        }));
        // the cart may have come back different from the one that was parked: the server names every change that
        // moves what the customer owes, and the till will not submit until the pharmacist acknowledges it
        const notices = (Array.isArray(res?.notices) ? res.notices : []) as HeldNotice[];
        setHeldNotices(notices);
        if (notices.length) notify(noticeText(notices[0]), notices.some((n) => n.blocking !== false) ? 'error' : 'info');
        if (shortStock.length) {
          const list = shortStock
            .map((s) => `${pick(s.name_en || '', s.name_ar || '') || `#${s.medicine_id}`} ${N(Number(s.available_tablets) || 0)}/${N(Number(s.needed_tablets) || 0)}`)
            .join(' • ');
          notify(L(`المخزون لا يكفي: ${list}`, `Not enough stock: ${list}`), 'error');
        }
        setCustomerId(payload.customer_id ?? '');
        setInvoiceDiscount(Number(payload.discount_amount) || 0);
        setNotes(payload.notes || '');
        // the rest of the draft comes back too: a held delivery order resumed as a pickup would be sent out wrong,
        // and the points or the insurer the customer was promised must not be dropped by a round trip through the till
        setOrderType(payload.order_type === 'delivery' ? 'delivery' : 'pickup');
        setDriverId(payload.driver_id ?? '');
        setWalkName(payload.customer_name || '');
        setWalkPhone(payload.customer_phone || '');
        setAddr(payload.customer_address || '');
        setRedeemPoints(Number(payload.redeem_loyalty_points) || 0);
        setPolicyId(payload.insurance_policy_id ?? '');
        // The money the cart was parked with comes back too, from the held row and not from sale_payload: the server
        // rewrites that payload's amount_paid to "fully paid" for everything but a credit sale, so reading it here
        // would show a cash cart as already paid and let F9 book money nobody took.
        const parked = res?.held_invoice || {};
        setPaymentMethod((parked.payment_method || 'cash') as typeof paymentMethod);
        setAmountPaid(parked.amount_paid ? String(parked.amount_paid) : '');
        setLegs(Array.isArray(parked.payments)
          ? parked.payments.map((l) => ({ method: l.method as typeof paymentMethod, amount: String(l.amount) }))
          : []);
        setShowHeld(false);
        loadHeld();
        const moved = res?.price_changes || [];
        if (moved.length) {
          // name every line that was re-priced: the customer was quoted the old figure, the till now shows today's
          const list = moved
            .map((c) => `${pick(c.name_en, c.name_ar) || `#${c.medicine_id}`} ${formatEGP(c.old_unit_price, lang)} ← ${formatEGP(c.new_unit_price, lang)}`)
            .join(' • ');
          notify(`${L('اتحدّثت أسعار', 'Prices changed')}: ${list}`, 'info');
          // the cart came back priced from today's catalogue, so the screen's copy has to move with it: a line left
          // on the price the till loaded this morning is a figure the cashier quotes and F9 then refuses
          // force: the resumed cart was re-priced, so this read must not answer from a list already in hand
          loadCatalogue<MedicineItem>(activeBranchId, { force: true })
            .then((fresh) => {
              setMedicines(fresh);
              setCart((c) => c.map((l) => ({ ...l, medicine: fresh.find((m) => m.id === l.medicine.id) || l.medicine })));
            })
            .catch(() => notify(
              L('تعذر تحديث قائمة الأسعار. راجع السعر قبل التحصيل.',
                'Could not refresh the price list. Check the price before taking the money.'),
              'error'));
        }
      })
      .catch((err: any) => {
        notify(err?.message || L('تعذر استكمال الفاتورة', 'Could not resume the invoice'), 'error');
        // another till took it, or it expired: re-read the list, or the cashier keeps tapping a cart that is gone
        loadHeld();
      });
  };

  const discardCart = (row: HeldInvoiceRow, reason: string) => {
    apiRequest(`/api/held-invoices/${row.id}/discard`, { method: 'POST', body: JSON.stringify({ reason }) })
      .then(() => {
        notify(L('تم حذف الفاتورة المعلّقة', 'Held invoice discarded'), 'info');
        loadHeld();
      })
      .catch((err: any) => {
        notify(err?.message || L('تعذر حذف الفاتورة المعلّقة', 'Could not discard the held invoice'), 'error');
        loadHeld();
      });
  };

  // ---- Keyboard shortcuts ----
  const keyRef = useRef<((e: KeyboardEvent) => void) | undefined>(undefined);
  keyRef.current = (e: KeyboardEvent) => {
    if (tab !== 'register' || receiptSale) return;
    // A sale whose answer never arrived: the cart is frozen, so every key that would change it, send it, hold it or
    // close it is swallowed. The invoice tabs stay reachable - the day's list is where the cashier finds out.
    if (unconfirmed) {
      if (e.altKey && /^Digit[1-9]$/.test(e.code)) { e.preventDefault(); const t = liveTabs[Number(e.code.slice(5)) - 1]; if (t) switchTab(t.id); }
      return;
    }
    if (searchOpen) {
      if (e.key === 'Escape') { closeSearch(); return; }
      // F-keys (F4 paid, F9 complete, ...) keep working while the search is open:
      // a scanner-only cashier finishes the sale without reaching for Esc first.
      if (!/^F\d{1,2}$/.test(e.key)) return;
    }
    const tag = (e.target as HTMLElement)?.tagName;
    const typing = tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA';
    // match the physical key, not the character the layout types: on an Arabic
    // keyboard Alt+N delivers key "ى" and the "/" key delivers "ظ"/"؟"
    const isSlash = e.key === '/' || e.code === 'Slash';
    const altLetter = (code: string, letter: string) => e.altKey && (e.code === code || e.key === letter || e.key === letter.toUpperCase());
    if (!typing && !e.ctrlKey && !e.metaKey && !e.altKey && (isSlash || (e.key.length === 1 && e.key !== ' '))) {
      e.preventDefault();
      // A scanner types its first character into the page body and React would mount the dialog a tick later, so
      // the rest of the burst lands on nothing. Flushing here means the search box exists and has focus before the
      // next keystroke of the same scan arrives (#2696 follow-up: a scan with no cell focused lost its middle).
      flushSync(() => openSearch(isSlash ? '' : e.key));
      return;
    }
    if (altLetter('KeyN', 'n')) { e.preventDefault(); newTab(); return; }
    if (altLetter('KeyW', 'w')) { e.preventDefault(); closeTab(activeTab); return; }
    if (e.altKey && /^Digit[1-9]$/.test(e.code)) { e.preventDefault(); const t = liveTabs[Number(e.code.slice(5)) - 1]; if (t) switchTab(t.id); return; }
    if (altLetter('KeyD', 'd')) { e.preventDefault(); setOrderType((o) => (o === 'delivery' ? 'pickup' : 'delivery')); return; }
    if (altLetter('KeyC', 'c')) { e.preventDefault(); custRef.current?.focus(); return; }
    if (e.key === 'Insert' || (e.shiftKey && e.key === 'Enter')) { e.preventDefault(); insertBelow(); }
    else if (e.key === 'F2') { e.preventDefault(); openSearch(); }
    else if (e.key === 'F4') { e.preventDefault(); paidRef.current?.focus(); paidRef.current?.select(); }
    else if (e.key === 'F6') { e.preventDefault(); holdCart(); }
    else if (e.key === 'F7') { e.preventDefault(); setShowHeld((s) => !s); }
    else if (altLetter('KeyI', 'i')) { e.preventDefault(); insuranceSelRef.current?.focus(); }
    else if (e.key === 'F8') { e.preventDefault(); resetDraft(); }
    else if (e.key === 'F9' || (e.ctrlKey && e.key === 'Enter')) { e.preventDefault(); tryCompleteSale(); }
    else if (e.key === 'F1') { e.preventDefault(); setPaymentMethod('cash'); }
    else if (e.key === 'F3') { e.preventDefault(); setPaymentMethod('card'); }
    else if (e.key === 'Delete' && selRow >= 0 && selRow < cart.length && (e.target as HTMLElement).tagName !== 'INPUT') {
      removeLine(cart[selRow].lid);
      setSelRow(-1);
    }
  };
  useEffect(() => {
    const fn = (e: KeyboardEvent) => keyRef.current?.(e);
    window.addEventListener('keydown', fn);
    return () => window.removeEventListener('keydown', fn);
  }, []);


  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-hidden">
      {/* A terminal on another major.minor version: the shell refuses the save, and the cashier hears it now. */}
      <VersionMismatchBanner />
      {/* A sale whose answer never arrived: the cart is frozen and the cashier answers one question. */}
      {unconfirmed && (
        <UnconfirmedSaleBanner
          total={unconfirmed.total}
          lines={unconfirmed.lines}
          at={unconfirmed.at}
          busy={resolvingUnconfirmed}
          onLanded={unconfirmedLanded}
          onNotRecorded={unconfirmedNotRecorded}
        />
      )}
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex rounded-xl bg-white border border-slate-200 p-1">
          <button
            onClick={() => setTab('register')}
            className={`px-4 py-2 rounded-lg text-xs font-bold flex items-center gap-2 cursor-pointer ${tab === 'register' ? 'bg-teal-700 text-white' : 'text-slate-600'}`}
          >
            <ShoppingCart className="w-4 h-4" />
            {L('شاشة الكاشير', 'POS Register')}
          </button>
          <button
            onClick={() => setTab('history')}
            className={`px-4 py-2 rounded-lg text-xs font-bold flex items-center gap-2 cursor-pointer ${tab === 'history' ? 'bg-teal-700 text-white' : 'text-slate-600'}`}
          >
            <ReceiptText className="w-4 h-4" />
            {L('سجل الفواتير والمرتجعات', 'Sales History & Refunds')}
          </button>
          {user && user.role !== 'delivery' && (
            <button
              onClick={() => setTab('return')}
              className={`px-4 py-2 rounded-lg text-xs font-bold flex items-center gap-2 cursor-pointer ${tab === 'return' ? 'bg-rose-600 text-white' : 'text-slate-600'}`}
            >
              <RotateCcw className="w-4 h-4" />
              {L('فاتورة مرتجع', 'New Return')}
            </button>
          )}
        </div>
        {/* #2693: at any zoom above 100% the register has fewer real pixels for the cart, and the cart is what the
            cashier is looking at. The two decorative rows (the shortcut chips and the FEFO badge - the shortcuts are
            printed on the table header anyway) give their room to the items. */}
        {zoom <= 100 && (
        <div className="flex flex-wrap items-center gap-2">
          <button
                        onClick={() => { setShortageSeed({}); setShortageOpen(true); }}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-white border border-slate-200 hover:bg-slate-50 text-slate-700 text-xs font-semibold cursor-pointer"
          >
            <ClipboardList className="w-4 h-4 text-teal-700" />
            {L('سجل النواقص', 'Shortages')}
          </button>
          <button ref={heldToggleRef} onClick={() => setShowHeld((s) => !s)} className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-amber-50 border border-amber-200 text-amber-800 text-xs font-semibold cursor-pointer">
            <PlayCircle className="w-4 h-4" />
            {L('فواتير معلّقة', 'Held')} ({N(held.length)}) F7
          </button>
          <button onClick={() => setShowKeys((s) => !s)} className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-white border border-slate-200 text-slate-600 text-xs font-semibold cursor-pointer">
            <Keyboard className="w-4 h-4" />
            {L('اختصارات', 'Shortcuts')}
          </button>
          <div className="inline-flex items-center gap-2 px-3 py-1.5 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-800 text-xs font-semibold">
            <ShieldCheck className="w-4 h-4" />
            {t('fefoActive')}
          </div>
        </div>
        )}
      </div>

      {currentShift !== undefined && !currentShift?.shift && (
        <div
          role="alert"
          data-testid="pos-shift-warning"
          className="rounded-xl bg-amber-50 border border-amber-300 px-4 py-2.5 flex flex-wrap items-center justify-between gap-2 text-xs text-amber-900"
        >
          <div className="flex items-center gap-2 font-semibold">
            <AlertTriangle className="w-4 h-4 text-amber-600 shrink-0" />
            <span>
              {L(
                'لا يمكن إصدار فواتير قبل فتح شيفت لهذا الفرع. افتح الشيفت أولاً ثم أكمل البيع.',
                'Sales are blocked until this branch has an open shift. Open a shift before checkout.'
              )}
            </span>
          </div>
          <button
                        onClick={() => setPage('shifts')}
            className="px-3 py-1 rounded-lg bg-amber-600 hover:bg-amber-700 text-white font-bold cursor-pointer"
          >
            {L('فتح شيفت الآن', 'Open Shift Now')}
          </button>
        </div>
      )}

      {tab === 'register' && (
        <div className="flex items-center gap-1.5 flex-wrap" role="group" aria-label={pick('open invoices', 'فتح الفواتير')}>
          {liveTabs.map((x, i) => {
            const sn = x.snap || {};
            const c = (customers || []).find((cc: any) => cc.id === Number(sn.customerId));
            const label = (c ? (c.name_en || c.name_ar) : sn.walkName) || L(`فاتورة ${N(i + 1)}`, `Invoice ${i + 1}`);
            const count = ((sn.cart || []) as CartLine[]).length;
            const on = x.id === activeTab;
            return (
              <div key={x.id} className={`inline-flex items-center rounded-lg border text-xs font-bold overflow-hidden ${on ? 'bg-teal-700 text-white border-teal-700' : 'bg-white text-slate-600 border-slate-200'}`}>
                <button aria-pressed={on} onClick={() => switchTab(x.id)} className="px-3 py-1.5 cursor-pointer max-w-[180px] truncate" title={`Alt+${i + 1}`}>
                  <span className="opacity-60 me-1">{N(i + 1)}</span>{label}{count > 0 && <span className={`ms-1.5 px-1.5 rounded-full ${on ? 'bg-white/20' : 'bg-slate-100'}`}>{N(count)}</span>}
                </button>
                {liveTabs.length > 1 && <button onClick={() => closeTab(x.id)} className="px-2 py-1.5 opacity-70 hover:opacity-100 cursor-pointer" title="Alt+W">✕</button>}
              </div>
            );
          })}
          <button onClick={newTab} className="px-3 py-1.5 rounded-lg border border-dashed border-teal-400 text-teal-700 text-xs font-bold cursor-pointer">{L('+ فاتورة جديدة (Alt+N)', '+ New invoice (Alt+N)')}</button>
        </div>
      )}

      {showKeys && (
        <div className="rounded-xl bg-slate-800 text-slate-100 text-xs p-3 flex flex-wrap gap-x-6 gap-y-1">
          {([
            ['F2', 'بحث/باركود', 'Search/scan'],
            ['↑ ↓ Enter', 'اختيار وإضافة', 'Pick & add'],
            ['F1', 'نقدي', 'Cash'],
            ['F3', 'كارت', 'Card'],
            ['F4', 'المبلغ المدفوع', 'Amount paid'],
            ['Alt+N', 'فاتورة جديدة', 'New invoice'],
            ['Alt+1..9', 'تبديل الفاتورة', 'Switch invoice'],
            ['Alt+W', 'إغلاق الفاتورة', 'Close invoice'],
            ['F6', 'تعليق الفاتورة', 'Hold'],
            ['F7', 'الفواتير المعلّقة', 'Held list'],
            ['↑↓ Enter Del Esc', 'جوّه المعلّقة', 'Inside held list'],
            ['Alt+I', 'التأمين', 'Insurance'],
            ['F8', 'تفريغ', 'Clear'],
            ['F9 / Ctrl+Enter', 'إتمام البيع', 'Complete sale'],
            ['Enter', 'الخانة التالية', 'Next cell'],
            ['↑ ↓', 'خانة فوق/تحت', 'Cell above/below'],
            ['Insert / Shift+Enter', 'سطر جديد تحت الحالي', 'New row below'],
            ['Del', 'حذف الصنف المحدد', 'Delete selected line']
          ] as const).map(([k, ar, en]) => <span key={k}><b>{k}</b> {L(ar, en)}</span>)}
        </div>
      )}

      {showHeld && (
        <div ref={heldPanelRef} tabIndex={-1} className="outline-none">
          <HeldInvoicesPanel
            rows={held}
            loading={heldLoading}
            error={heldError}
            nameOf={(id) => {
              const m = medicines.find((x) => x.id === id);
              return m ? pick(m.name_en, m.name_ar) : `#${id}`;
            }}
            selectedIndex={heldSel}
            onSelectedIndex={setHeldSel}
            onResume={resumeCart}
            onDiscard={discardCart}
            onClose={() => { heldReturnFocus.current = true; setShowHeld(false); }}
          />
        </div>
      )}

      {tab === 'return' ? (
        <div className="space-y-3">
          <ReturnApprovals />
          <ReturnInvoice branchId={activeBranchId} onDone={(ret) => { setSavedReturn(ret || null); loadData(); }} />
        </div>
      ) : tab === 'register' ? (
        // inert while a sale is unconfirmed: every control inside - the scan box, the quantities, the discount, the
        // paid box, the buttons - stops taking input, which is the one way to be sure the basket cannot change under
        // a request that may already be an invoice. Tab switching above stays live, so the day's list is reachable.
        <div data-testid="pos-register-body" className="flex min-h-0 flex-1 flex-col gap-3" inert={unconfirmed ? true : undefined}>
          {catalogueLoading && medicines.length === 0 && (
            // A cashier who scans into an empty list sees "not found" and blames the barcode. Say what is happening.
            <div data-testid="pos-catalogue-loading" role="status" className="shrink-0 rounded-lg border border-amber-200 bg-amber-50 px-3 py-1.5 text-[11px] font-semibold text-amber-900">
              {L('بيحمّل قائمة الأصناف… استنى لحظة قبل ما تبيع', 'Loading the item list… hold on before selling')}
            </div>
          )}
          {backgroundLoading && medicines.length > 0 && (
            // Selling works; the customer list and the day's invoices are still arriving.
            <div data-testid="pos-background-loading" role="status" className="shrink-0 rounded-lg border border-slate-200 bg-slate-50 px-3 py-1 text-[11px] font-medium text-slate-600">
              {L('بيحمّل العملاء وآخر الفواتير… تقدر تبيع عادي', 'Loading customers and recent invoices… you can sell')}
            </div>
          )}
          <div className={`flex min-h-0 flex-1 flex-col overflow-hidden ${narrowHeader ? 'gap-0.5' : compactRegister ? 'gap-1' : 'gap-2'}`}>
          {/* Invoice header block: one compact row (customer, invoice data, notes) */}
          <div className={`shrink-0 bg-white rounded-xl border border-slate-200 shadow-sm flex flex-wrap items-center text-[11px] ${compactRegister ? 'px-2 py-0.5 gap-x-3 gap-y-1' : 'px-3 py-2 gap-x-4 gap-y-1.5'}`}>
            <div className="relative">
              <input aria-label={L('عميل: رقم / اسم / تليفون (Alt+C)', 'Customer: no. / name / phone (Alt+C)')}
                ref={custRef}
                value={selectedCustomer ? `${selectedCustomer.code || ''} • ${(selectedCustomer.name_en || selectedCustomer.name_ar)}` : custQuery}
                onFocus={(e) => { setCustOpen(true); if (selectedCustomer) e.target.select(); }}
                onBlur={() => setTimeout(() => setCustOpen(false), 150)}
                onChange={(e) => {
                  if (customerId) { setCustomerId(''); setRedeemPoints(0); }
                  setCustQuery(e.target.value);
                  setCustHi(0);
                  setCustOpen(true);
                }}
                onKeyDown={(e) => {
                  if (e.key === 'ArrowDown') { e.preventDefault(); setCustHi((h) => Math.min(h + 1, custMatches.length - 1)); }
                  else if (e.key === 'ArrowUp') { e.preventDefault(); setCustHi((h) => Math.max(h - 1, 0)); }
                  else if (e.key === 'Enter') { e.preventDefault(); if (custMatches[custHi]) chooseCustomer(custMatches[custHi]); }
                  else if (e.key === 'Escape') { setCustOpen(false); (e.target as HTMLInputElement).blur(); }
                }}
                placeholder={L('عميل: رقم / اسم / تليفون (Alt+C)', 'Customer: no. / name / phone (Alt+C)')}
                className="w-full sm:w-56 px-2 py-1 rounded-lg border border-slate-200 bg-white text-xs"
              />
              {selectedCustomer && (
                <>
                  <button data-testid="repeat-last" title={L('كرر آخر شراء', 'Repeat last purchase')} onMouseDown={(e) => e.preventDefault()} onClick={repeatLastPurchase} className="absolute end-6 top-0.5 px-1 text-teal-600 hover:text-teal-800 cursor-pointer text-sm font-bold">↻</button>
                  <button onMouseDown={(e) => e.preventDefault()} onClick={() => { setCustomerId(''); setCustQuery(''); setRedeemPoints(0); setAddr(''); }} className="absolute end-1.5 top-1 text-slate-400 hover:text-rose-600 cursor-pointer text-xs">✕</button>
                </>
              )}
              {custOpen && !selectedCustomer && custQuery.trim() !== '' && (
                <div className="absolute z-40 mt-1 w-72 max-h-64 overflow-y-auto bg-white rounded-xl border border-slate-200 shadow-xl">
                  {custMatches.length === 0 && <div className="px-3 py-2 text-slate-400">{L('لا يوجد عميل بالبيانات دي (هيتسجل كعميل نقدي)', 'No match (kept as walk-in)')}</div>}
                  {custMatches.map((c, i) => (
                    <button
                      key={c.id}
                                            onMouseDown={(e) => e.preventDefault()}
                      onClick={() => chooseCustomer(c)}
                      className={`w-full text-start px-3 py-1.5 flex items-center gap-2 cursor-pointer ${i === custHi ? 'bg-teal-50' : 'hover:bg-slate-50'}`}
                    >
                      <span className="px-1.5 py-0.5 rounded bg-teal-50 text-teal-700 font-bold">{c.code}</span>
                      <span className="flex-1 truncate font-semibold text-slate-800">{(c.name_en || c.name_ar)}</span>
                      <span className="text-slate-400" dir="ltr">{c.phone}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>
            {!selectedCustomer && recentCusts.length > 0 && (
              <div className="flex flex-wrap items-center gap-1 max-w-md" data-testid="recent-customers">
                <span className="text-[10px] text-slate-400 whitespace-nowrap">{L('آخر العملاء:', 'Recent:')}</span>
                {recentCusts.map((c) => (
                  <button
                    key={c.id}
                    type="button"
                    onClick={() => chooseCustomer(c)}
                    className="px-2 py-1 rounded-full bg-teal-50 text-teal-800 text-[11px] font-bold whitespace-nowrap cursor-pointer hover:bg-teal-100"
                  >
                    {(c.name_en || c.name_ar)}
                  </button>
                ))}
              </div>
            )}
            <input aria-label={L('اسم العميل', 'Customer name')}
              id="pos-header-name"
              value={selectedCustomer ? (selectedCustomer.name_en || selectedCustomer.name_ar) : walkName}
              readOnly={!!selectedCustomer}
              onChange={(e) => setWalkName(e.target.value)}
              dir="auto" placeholder={L('اسم العميل', 'Customer name')}
              className={`w-36 px-2 py-1 rounded-lg border bg-white text-xs read-only:bg-slate-50 ${hideNameField ? 'hidden' : 'border-slate-200'}`}
            />
            <input aria-label={L('التليفون', 'Phone')}
              dir="ltr"
              value={selectedCustomer ? selectedCustomer.phone || '' : walkPhone}
              readOnly={!!selectedCustomer}
              onChange={(e) => setWalkPhone(e.target.value)}
              placeholder={L('التليفون', 'Phone')}
              className="w-32 px-2 py-1 rounded-lg border border-slate-200 bg-white text-xs read-only:bg-slate-50"
            />
            {narrowHeader && (
              <button
                type="button"
                data-testid="pos-details-toggle"
                aria-expanded={headerDetailsOpen}
                aria-controls="pos-header-name pos-header-notes"
                onClick={() => setHeaderDetailsOpen((o) => !o)}
                className={`inline-flex items-center gap-1 px-1.5 py-1 rounded-lg border bg-white text-xs font-bold cursor-pointer hover:bg-slate-50 ${hiddenHeaderFields.length > 0 ? 'border-amber-400 text-amber-800' : 'border-slate-200 text-slate-600'}`}
              >
                {L('تفاصيل', 'Details')}
                <span aria-hidden="true" className="text-[9px] leading-none">{headerDetailsOpen ? '▴' : '▾'}</span>
                {hiddenHeaderFields.length > 0 && (
                  <span
                    data-testid="pos-details-badge"
                    title={hiddenHeaderLabel}
                    aria-label={hiddenHeaderLabel}
                    className="ms-0.5 inline-block w-1.5 h-1.5 rounded-full bg-amber-500"
                  />
                )}
              </button>
            )}
            {(orderType === 'delivery' || !!selectedCustomer) && (
              <input aria-label={L('العنوان (إلزامي للعميل المسجل)', 'Address (required for registered customer)')}
                value={addr}
                maxLength={250}
                onChange={(e) => setAddr(e.target.value)}
                dir="auto"
                placeholder={L('العنوان (إلزامي للعميل المسجل)', 'Address (required for registered customer)')}
                className={`w-full sm:w-72 px-2 py-1 rounded-lg border bg-white text-xs ${selectedCustomer && !addr.trim() ? 'border-rose-400' : 'border-slate-200'}`}
              />
            )}
            <div className="inline-flex rounded-lg border border-slate-200 overflow-hidden text-xs font-bold" role="group" aria-label={pick('order type', 'نوع الطلب')}>
              <button onClick={() => setOrderType('pickup')} className={`px-2.5 py-1 cursor-pointer ${orderType === 'pickup' ? 'bg-teal-700 text-white' : 'bg-white text-slate-600'}`}>{L('استلام من الصيدلية', 'Pickup')}</button>
              <button onClick={() => setOrderType('delivery')} className={`px-2.5 py-1 cursor-pointer ${orderType === 'delivery' ? 'bg-amber-700 text-white' : 'bg-white text-slate-600'}`}>{L('توصيل (Alt+D)', 'Delivery (Alt+D)')}</button>
            </div>
            {orderType === 'delivery' && (
              <select
                value={driverId}
                onChange={(e) => setDriverId(e.target.value ? Number(e.target.value) : '')}
                className={`px-2 py-1 rounded-lg border bg-white text-xs ${driverId ? 'border-slate-200' : 'border-rose-400'}`}
              >
                <option value="">{L('اختر السائق *', 'Select driver *')}</option>
                {drivers.map((d) => <option key={d.id} value={d.id}>{d.name}{d.phone ? ` • ${d.phone}` : ''}</option>)}
              </select>
            )}
            {orderType === 'delivery' && (
              <label className="inline-flex items-center gap-1.5 text-xs font-bold text-amber-800 cursor-pointer">
                <input type="checkbox" checked={collectAtDoor} onChange={(e) => setCollectAtDoor(e.target.checked)} className="w-4 h-4 accent-amber-700" />
                {L('الدفع عند التسليم', 'Pay on delivery')}
              </label>
            )}
            {/* Short register (#2535): these four are read-only echoes - points sit on the loyalty row, the invoice
                number is assigned at completion, and the date and cashier are printed on the receipt - so the row
                keeps the fields a cashier types into and drops the echoes to stay on one line. */}
            {!compactRegister && (<>
              <span className="text-slate-600"><b className="text-slate-400 font-semibold">{L('نقاط', 'Points')}</b> {selectedCustomer ? selectedCustomer.loyalty_points : '-'}</span>
              <span className="text-slate-600"><b className="text-slate-400 font-semibold">{L('فاتورة', 'Inv.')}</b> {L('تلقائي', 'Auto')}</span>
              <span className="text-slate-600"><b className="text-slate-400 font-semibold">{L('التاريخ', 'Date')}</b> {formatDate(new Date(), lang)}</span>
              <span className="text-slate-600"><b className="text-slate-400 font-semibold">{L('الكاشير', 'Cashier')}</b> {(lang === 'ar' ? user?.full_name_ar : user?.full_name_en) || user?.username || '-'}</span>
            </>)}
            <input aria-label={L('ملاحظات', 'Notes')}
              id="pos-header-notes"
              value={notes}
              maxLength={200}
              onChange={(e) => setNotes(e.target.value)}
              placeholder={L('ملاحظات', 'Notes')}
              className={`flex-1 min-w-[140px] px-2 py-1 rounded-lg border border-slate-200 bg-white text-xs${hideNotesField ? ' hidden' : ''}`}
            />
          </div>

          {/* Search opens as its own dialog (F2 or "/"), closes with Esc */}
          {searchOpen && (
            <POSSearchDialog
              nearExpiryDays={Number(shop.near_expiry_days) || 60}
              search={search}
              onSearchChange={setSearch}
              filteredMeds={filteredMeds}
              hi={hi}
              inputRef={scanInputRef}
              onKeyDown={handleSearchKey}
              onPick={pickMedicine}
              onAlternatives={(id) => { setAltReplaceLid(null); setAltMedicineId(id); }}
              onLogShortage={(itemName, medicineId) => { setShortageSeed({ itemName, medicineId }); setShortageOpen(true); }}
              onClose={closeSearch}
            />
          )}

          {/* Clinical Safety Guardrails */}
          <ClinicalAlertsBanner alerts={clinicalAlerts} loading={clinicalLoading} notice={clinicalNotice} failed={clinicalCheckFailed} />

          {/* Invoice lines grid */}
          {/* #2696: the list takes every pixel between the header and the totals row instead of stopping at a cap. */}
          <div data-testid="pos-invoice-card" className="flex min-h-0 flex-1 flex-col bg-white rounded-2xl border border-slate-200 shadow-sm">
            <div data-testid="pos-invoice-toolbar" className="sticky top-0 z-20 rounded-t-2xl px-4 py-2.5 bg-slate-700 text-white text-xs font-bold flex items-center justify-between shrink-0">
              {/* the header counts what the bill has on it, one row per medicine: a line of 1 strip + 3 tablets is
                  one item, not four. A count of units is a different figure and would need its own label (#2652) */}
              <span>{L('أصناف الفاتورة', 'Invoice items')} ({N(cart.length)})</span>
              <span className="flex items-center gap-3">
                <button onClick={() => openSearch()} className="inline-flex items-center gap-1 bg-teal-600 hover:bg-teal-500 px-2 py-0.5 rounded-lg cursor-pointer">
                  <ScanBarcode className="w-4 h-4" /> {L('بحث', 'Search')} F2
                </button>
                <button onClick={holdCart} disabled={!hasCart || overCap || overSubtotal} className="inline-flex items-center gap-1 opacity-90 hover:opacity-100 disabled:opacity-40 cursor-pointer">
                  <PauseCircle className="w-4 h-4" /> {L('تعليق', 'Hold')} F6
                </button>
                {hasCart && (
                  <button onClick={() => resetDraft()} className="hover:underline cursor-pointer">
                    {L('تفريغ', 'Clear')} F8
                  </button>
                )}
              </span>
            </div>
            {heldNotices.length > 0 && (
              <div data-held-notice className={`mx-2 mb-2 rounded-xl border p-2.5 text-xs ${heldBlocking ? 'border-rose-200 bg-rose-50 text-rose-800' : 'border-amber-200 bg-amber-50 text-amber-900'}`}>
                <div className="font-bold mb-1">{L('الفاتورة المستكملة اتغيرت — راجع قبل البيع', 'This resumed cart changed — check before selling')}</div>
                <ul className="space-y-1">
                  {heldNotices.map((n) => <li key={n.code}>{noticeText(n)}</li>)}
                </ul>
                <button type="button" onClick={() => setHeldNotices([])}
                  className={`mt-2 px-3 py-1.5 rounded-lg text-white font-bold cursor-pointer ${heldBlocking ? 'bg-rose-600' : 'bg-amber-600'}`}>
                  {heldBlocking
                    ? L('أكّد: كمّل بالسعر الحالي', 'Confirm: continue at this price')
                    : L('تمام، شوفت', 'Got it')}
                </button>
              </div>
            )}
            {saleFailure && (
              <div
                role="alert"
                data-testid="pos-sale-failure"
                className="shrink-0 rounded-xl border-2 border-rose-300 bg-rose-50 px-3 py-2 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-xs"
              >
                <span className="font-extrabold text-rose-800">{saleFailure}</span>
                <span className="text-rose-700">
                  {L('الفاتورة ما اتحفظتش. السلة زي ما هي — دوس «جرّب تاني» لما الشبكة ترجع.',
                    'The invoice was not saved. The cart is untouched - press "Try again" when the network is back.')}
                </span>
                <button
                  type="button"
                  data-testid="pos-sale-failure-retry"
                  onClick={() => { setSaleFailure(null); tryCompleteSale(); }}
                  className="ms-auto px-2.5 py-1 rounded-lg bg-rose-700 hover:bg-rose-800 text-white font-bold cursor-pointer"
                >
                  {L('جرّب تاني', 'Try again')}
                </button>
                <button
                  type="button"
                  data-testid="pos-sale-failure-dismiss"
                  onClick={() => setSaleFailure(null)}
                  className="px-2.5 py-1 rounded-lg border border-rose-300 text-rose-700 font-bold hover:bg-rose-100 cursor-pointer"
                >
                  {L('اقفل', 'Dismiss')}
                </button>
              </div>
            )}
            <POSCartTable
              nearExpiryDays={Number(shop.near_expiry_days) || 60}
              poolFor={poolFor}
              // #2696: the card row only where the wide grid cannot fit at all - a till narrower than 1100px, where the
              // grid's batch and stock columns are 45px past the right edge and the list scrolls sideways to reach
              // them. At 1366 the grid is the layout that was approved, and the card does not add rows there.
              compact={narrowTill}
              cart={cartPriced}
              quotes={quotes}
              searchOpen={searchOpen}
              insertAt={insertAt}
              selRow={selRow}
              setSelRow={setSelRow}
              setPart={setPart}
              setLineDiscount={setLineDiscount}
              setLineDiscountPct={setLineDiscountPct}
              navCell={handleCellKey}
              removeLine={removeLine}
              onAlternatives={(lid, medicineId) => { setAltReplaceLid(lid); setAltMedicineId(medicineId); }}
            />
          </div>

          </div>
          <POSControlledCapture cart={cart} rx={rx} setRx={setRx} />

          <POSInsurancePicker policies={eligiblePolicies} value={policyId} onChange={setPolicyId} total={policyTotal} selectRef={insuranceSelRef} compact={compactRegister} />

          {/* Totals and payment */}
          <POSTotalsCards
            compact={compactRegister}
            cap={cap}
            maxDiscount={maxDiscount}
            invoiceDiscount={invoiceDiscount}
            setInvoiceDiscount={setInvoiceDiscount}
            overCap={overCap}
            overSubtotal={overSubtotal}
            discountPct={discountPct}
            selectedCustomer={selectedCustomer}
            redeemPoints={redeemPoints}
            setRedeemPoints={setRedeemPoints}
            paymentMethod={paymentMethod}
            setPaymentMethod={setPaymentMethod}
            amountPaid={amountPaid}
            setAmountPaid={setAmountPaid}
            paidRef={paidRef}
            collectAtDoor={atDoor}
            hasCart={hasCart}
            amountDue={amountDue}
            changeDue={changeDue}
            underpaid={underpaid}
            diff={diff}
            grossSubtotal={grossSubtotal}
            lineDiscounts={lineDiscounts}
            loyaltyDiscount={loyaltyDiscount}
            walletFee={walletFee}
            taxAmount={taxAmount}
            taxRatePct={taxRatePct}
            walletFeePct={walletFeePct}
            insurance={policy ? { label: policy.label, pct: policy.pct, share: insuranceShare } : null}
            blocked={blocked || !!idemRefusal}
            submitting={submitting}
            onComplete={handleCompleteSale}
            legs={legs}
            setLegs={setLegs}
          />

          {idemRefusal && (
            <div className="px-3 pb-2">
              <IdempotencyBanner
                kind={idemRefusal.kind}
                message={idemRefusal.message}
                reviewLabel={L('راجع القايمة', 'Check the list')}
                onReview={() => { setIdemRefusal(null); setTab('history'); }}
                disableSubmit={idemRefusal.kind === 'in-progress'}
              />
            </div>
          )}
          {/* The key of a sale lives in this window: an app closed in the middle of one starts over with a fresh
              key, so the cashier is told to look at the list before ringing the same basket again. */}
          <p className="px-4 pb-1 text-[11px] text-slate-500">
            {L('قفلت التطبيق في نص بيعة؟ راجع القايمة قبل ما تعيد نفس الفاتورة.', 'Closed the app mid-sale? Check the list before ringing the same invoice again.')}
          </p>
          <POSTenderBar
            cap={cap}
            maxDiscount={maxDiscount}
            invoiceDiscount={invoiceDiscount}
            setInvoiceDiscount={setInvoiceDiscount}
            overCap={overCap}
            overSubtotal={overSubtotal}
            discountPct={discountPct}
            selectedCustomer={selectedCustomer}
            redeemPoints={redeemPoints}
            setRedeemPoints={setRedeemPoints}
            paymentMethod={paymentMethod}
            setPaymentMethod={setPaymentMethod}
            amountPaid={amountPaid}
            setAmountPaid={setAmountPaid}
            paidRef={paidRef}
            collectAtDoor={atDoor}
            hasCart={hasCart}
            amountDue={amountDue}
            changeDue={changeDue}
            underpaid={underpaid}
            diff={diff}
            grossSubtotal={grossSubtotal}
            lineDiscounts={lineDiscounts}
            loyaltyDiscount={loyaltyDiscount}
            walletFee={walletFee}
            taxAmount={taxAmount}
            taxRatePct={taxRatePct}
            walletFeePct={walletFeePct}
            blocked={blocked || !!idemRefusal}
            submitting={submitting}
            onComplete={handleCompleteSale}
            legs={legs}
            setLegs={setLegs}
          />
        </div>
      ) : (
        /* Sales History & Refunds */
        <POSSalesHistoryTable
          sales={salesHistory}
          onViewReceipt={(s) => {
            setReceiptReprint(true);
            setReceiptSale(s);
          }}
          onReturn={openReturn}
        />
      )}

      {/* Return invoice dialog */}
      <POSReturnModal sale={returnSale} onClose={() => setReturnSale(null)} onDone={(ret) => { if (ret) setSavedReturn(ret); loadData(); }} />

      {/* Printable Receipt Modal */}
      <ReturnVoucherModal ret={savedReturn} shop={shop} onClose={() => setSavedReturn(null)} />
      <POSReceiptModal
        sale={receiptSale}
        shop={shop}
        reprint={receiptReprint}
        onClose={() => setReceiptSale(null)}
        etaNotice={etaNoticeText(receiptEta) ? <ReceiptEtaNotice eta={receiptEta} /> : undefined}
        etaUuid={receiptEtaUuid}
        qrSlot={
          receiptQrDataUrl ? (
            <div className="text-center">
              <img src={receiptQrDataUrl} alt={pick('ETA E-Receipt QR', 'QR الإيصال الإلكتروني')} className="w-24 h-24 mx-auto rounded" />
              {/* The code is the ETA portal link for this receipt, not a TLV block: a slip that mislabels it
                  misleads whoever reads it. */}
              <div className="text-[9px] text-slate-400 mt-0.5">{pick('E-invoice — ETA', 'إيصال إلكتروني — مصلحة الضرائب')}</div>
            </div>
          ) : undefined
        }
      />

      {/* Smart Generics / Alternatives Modal */}
      <AlternativesModal
        medicineId={altMedicineId}
        branchId={activeBranchId}
        onClose={() => { setAltMedicineId(null); setAltReplaceLid(null); }}
        onSelect={handleSelectAlternative}
      />

      {/* Shortage Radar Modal */}
      {shortageOpen && (
        <ShortageModal
          onClose={() => setShortageOpen(false)}
          initialItemName={shortageSeed.itemName}
          initialMedicineId={shortageSeed.medicineId ?? null}
          branchId={activeBranchId}
        />
      )}
    </div>
  );
};


