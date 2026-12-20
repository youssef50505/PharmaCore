/** Inventory refusals, said in the reader's language: [Arabic, English] per server error code. */
export const INVENTORY_ERRORS: Record<string, [string, string]> = {
  stock_insufficient: ['الكمية المطلوبة أكبر من المتاح في التشغيلة.', 'That is more than the batch has in stock.'],
  batch_not_active: ['مينفعش تضيف مخزون على تشغيلة منتهية أو معدومة أو مرتجعة.', 'Stock cannot be added to an expired, disposed or returned batch.'],
  batch_not_found: ['التشغيلة دي مش موجودة.', 'Batch not found.'],
  batch_mismatch: ['التشغيلة دي مش تابعة للدواء والفرع المختارين.', 'This batch does not belong to that medicine and branch.'],
  batch_empty: ['التشغيلة دي رصيدها صفر بالفعل.', 'The batch already has zero stock.'],
  use_supplier_return: ['مرتجع المورد بيتسجل من صفحة المورد عشان إشعار الدائن يتعمل.', 'Return stock to a supplier from the supplier page, so the credit note is booked.'],
  movement_type_invalid: ['نوع الحركة مش مدعوم.', 'Unsupported movement type.'],
  stocktake_empty: ['اكتب كمية لتشغيلة واحدة على الأقل.', 'Enter a count for at least one batch.'],
  stocktake_duplicate_batch: ['نفس التشغيلة موجودة مرتين في الجرد بكميات مختلفة.', 'The same batch appears twice in the count with different quantities.'],
  count_empty: ['اعمل سكان لصنف واحد على الأقل قبل اعتماد الجرد.', 'Scan at least one item before applying the count.'],
  count_not_found: ['الجرد ده مش موجود.', 'Stock count not found.'],
  medicine_not_found: ['لا يوجد دواء بالباركود ده.', 'No medicine has this barcode.'],
  branch_forbidden: ['تقدر تشتغل في فرعك بس.', 'You can only work in your own branch.'],
};
