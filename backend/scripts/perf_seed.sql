-- Bulk seed for load measurements. Run AFTER the app created the schema and the base seed
-- (branches and users exist). Defaults: 50k medicines, 200k sales over 365 days, ~2 items per sale.
\set meds 50000
\set sales 200000
INSERT INTO medicines (name_en,name_ar,brand_name,active_ingredient,barcode,category,manufacturer,dosage_form,strength,package_size,
  purchase_price,selling_price,min_stock,storage_requirements,image_url,requires_prescription,strips_per_box,tablets_per_strip,is_active,created_at,updated_at)
SELECT 'Perf Med '||g, 'دواء '||g, '', 'ingredient '||(g%500), 'PERF'||lpad(g::text,9,'0'), 'Cat'||(g%40), 'Mfr', 'Tablet','500mg','10',
  5+(g%50), 8+(g%80), 15, '', '', false, 1, 10, true, now(), now()
FROM generate_series(1,:meds) g;
INSERT INTO medicine_batches (medicine_id,branch_id,batch_number,expiry_date,quantity,loose_units,initial_quantity,purchase_price,status,created_at)
SELECT m.id, b.id, 'B'||m.id||'-'||b.id, current_date + ((m.id*7+b.id*13)%900 - 100), (m.id*3+b.id)%200, 0, 200, m.purchase_price, 'active', now()
FROM medicines m CROSS JOIN (SELECT id FROM branches ORDER BY id LIMIT 2) b WHERE m.barcode LIKE 'PERF%';
INSERT INTO sales (invoice_number,wallet_fee,branch_id,cashier_id,subtotal,discount_amount,tax_amount,total_amount,total_cost,amount_paid,change_amount,
  payment_method,status,loyalty_points_earned,loyalty_points_redeemed,notes,customer_name,customer_phone,customer_address,order_type,driver_name,created_at)
SELECT 'PERF-'||g, 0, 1+(g%2), 1+(g%6), 50+(g%200), 0, 0, 50+(g%200), 30+(g%120), 50+(g%200), 0,
  CASE g%5 WHEN 0 THEN 'card' ELSE 'cash' END, CASE WHEN g%97=0 THEN 'refunded' ELSE 'completed' END, 0,0,'','','','','pickup','',
  now() - (g::numeric/:sales*365||' days')::interval
FROM generate_series(1,:sales) g;
INSERT INTO sale_items (sale_id,medicine_id,medicine_name_en,medicine_name_ar,batch_number,quantity,unit,unit_price,unit_cost,discount_amount,line_total)
SELECT s.id, 1+((s.id*37+k*1009)%:meds), 'Perf Med', 'دواء', '', 1+(s.id%3), 'box', 25+(s.id%60), 15+(s.id%40), 0, (25+(s.id%60))*(1+(s.id%3))
FROM sales s CROSS JOIN generate_series(1,2) k WHERE s.invoice_number LIKE 'PERF-%';
-- 50k customers (name_ar/name_en/phone/address) so the customer search can be measured too
INSERT INTO customers (name_en,name_ar,phone,email,address,allergies,chronic_conditions,notes,loyalty_points,debt_balance,is_active,created_at)
SELECT 'Perf Customer '||g, 'عميل '||g||' '||(ARRAY['أحمد','محمد','إيمان','فاطمة','مصطفى'])[1+g%5], '01'||lpad(g::text,9,'0'), '', 'شارع '||(g%900)||' الإسماعيلية', '', '', '', 0, 0, true, now()
FROM generate_series(1,50000) g;
ANALYZE;
