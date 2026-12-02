/** Delivery and driver refusals, said in the reader's language: [Arabic, English] per server error code. */
export const DELIVERY_ERRORS: Record<string, [string, string]> = {
  delivery_state_invalid: ['الخطوة دي مش مسموحة في حالة الطلب الحالية.', 'That step is not allowed from the delivery\'s current state.'],
  not_a_delivery_order: ['الفاتورة دي مش طلب توصيل.', 'This sale is not a delivery order.'],
  delivery_already_done: ['التوصيل اتقفل قبل كده.', 'The delivery is already completed.'],
  delivery_cancelled: ['طلب التوصيل ده اتلغى.', 'This delivery was cancelled.'],
  delivery_sale_not_active: ['الفاتورة دي اتسترجعت أو اتعمل لها استرداد، فمينفعش تتوصل.', 'This invoice was refunded or returned, so it cannot be delivered.'],
  delivery_in_progress: ['البضاعة مع السائق. اقفل التوصيل الأول قبل الاسترجاع.', 'The goods are with the driver. Close the delivery before refunding them.'],
  collect_at_door_not_delivery: ['التحصيل عند الباب لطلبات التوصيل بس.', 'Cash at the door only applies to a delivery order.'],
  remittance_exceeds_collected: ['المبلغ المسلّم أكبر من اللي لسه على السائق في الطلب ده.', 'The handover is more than the driver still owes on this delivery.'],
  delivery_overcollected: ['السائق مستحيل يكون حصّل أكتر من الفاتورة. سجّل قيمة الفاتورة والباقي يرجع للعميل نقدًا.', 'The driver cannot have collected more than the bill. Enter the bill amount and give the change back at the door.'],
  delivery_shortfall_needs_customer: ['السائق حصّل أقل من الفاتورة والطلب من غير عميل يتسجل عليه الفرق.', 'The driver collected less than the bill and the order has no customer to carry the difference.'],
  delivery_driver_required: ['طلب التوصيل لازم يكون له سائق.', 'A delivery sale needs a driver.'],
  delivery_driver_invalid: ['السائق مش موجود أو متوقف.', 'That driver is unknown or inactive.'],
  delivery_address_required: ['طلب التوصيل لازم يكون له عنوان.', 'A delivery sale needs an address.'],
  driver_forbidden: ['إدارة السائقين للمالك أو الصيدلي بس.', 'Only the owner or a pharmacist may manage drivers.'],
  driver_name_required: ['اسم السائق لازم يكون حرفين على الأقل.', 'A driver needs a name of at least 2 characters.'],
  driver_not_found: ['السائق ده مش موجود.', 'No such driver.'],
};
