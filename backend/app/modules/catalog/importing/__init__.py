"""Catalog import pipeline: read a CSV/Excel file, validate it, plan the merge, apply it with an audit trail.

Layers (each one only knows the layer above it in this list):
  schema      canonical field names, header aliases (English and Arabic), length limits
  normalize   text, Arabic, number, GTIN and EGS helpers (pure functions)
  readers     file bytes -> raw rows (CSV and XLSX)
  validation  raw row -> clean row plus errors and warnings
  dedupe      rows of the same product inside one file are merged or reported as a conflict
  matching    clean row -> the medicine it belongs to (GTIN, barcode, EGS code, then name key)
  planner     decides create / update / skip / conflict for every row, without touching the database
  prices      official price rules (selling price follows or is capped) and the price-list plan
  executor    writes a plan to the database in one transaction, with price history and audit
  service     the two entry points the API and the CLI call
"""
