export { POSPage } from './pages/POSPage';
export { POSReceiptModal } from './components/POSReceiptModal';
export type { POSReceiptModalProps } from './components/POSReceiptModal';
export { POSReturnModal } from './components/POSReturnModal';
export type { POSReturnModalProps } from './components/POSReturnModal';
export { POSSalesHistoryTable } from './components/POSSalesHistoryTable';
export type { POSSalesHistoryTableProps } from './components/POSSalesHistoryTable';
export { ReturnInvoice, lineProblem } from './components/ReturnInvoice';
export {
  WALLET_FEE_PCT,
  tabsPerBox,
  unitSize,
  unitPrice,
  maxQty,
  stripsOk,
  tabletsOk,
  poolTablets,
  unitsFor,
  lineTabs,
  lineGross,
  lineCount,
  computeTotals,
  splitLineDiscount,
} from './lib/posMath';
export type { Unit, PosLine, TotalsInput } from './lib/posMath';
