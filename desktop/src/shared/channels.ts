export const IPC_CHANNELS = {
  GET_CONFIG: 'pharmacore:get-config',
  SAVE_CONFIG: 'pharmacore:save-config',
  GET_STATUS: 'pharmacore:get-status',
  LIST_PRINTERS: 'pharmacore:list-printers',
  PRINT_SILENT: 'pharmacore:print-silent',
  PRINT_RECEIPT_HTML: 'pharmacore:print-receipt-html',
  PRINT_TEST_RECEIPT: 'pharmacore:print-test-receipt',
  OPEN_CASH_DRAWER: 'pharmacore:open-cash-drawer',
  OPEN_PATH: 'pharmacore:open-path',
  GET_LOGS: 'pharmacore:get-logs',
  LIST_LOCAL_BACKUPS: 'pharmacore:list-local-backups',
  EXPORT_BACKUP_TO_DISK: 'pharmacore:export-backup-to-disk',
  CHECK_CONNECTION: 'pharmacore:check-connection',
  DISCOVER_LAN_SERVERS: 'pharmacore:discover-lan-servers',
  RESTART_BACKEND: 'pharmacore:restart-backend',
  CHECK_FOR_UPDATES: 'pharmacore:check-for-updates',
  STATUS_CHANGED: 'pharmacore:status-changed',
  NAVIGATE: 'pharmacore:navigate',
} as const;

export type IpcChannel = (typeof IPC_CHANNELS)[keyof typeof IPC_CHANNELS];
