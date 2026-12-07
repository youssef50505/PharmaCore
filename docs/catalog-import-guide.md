# Bringing your medicine list in (step by step)

For the owner. The technical details are in `docs/architecture/catalog-import.md`.

## What the file must look like
One row per product, one header row on top. Excel (`.xlsx`) or CSV both work. The file can be Arabic or English, in any column order.
The system finds the columns by their names. These are the names to use (others in the technical doc work too):

| Column to use | What goes in it | Needed? | Notes |
| --- | --- | --- | --- |
| `Trade name` | the name on the box | yes | Arabic header also works: `اسم الصنف` |
| `Arabic name` | the trade name in Arabic | no | if empty, the English name is used for both and you get a warning |
| `Scientific name` | active ingredient | no | `المادة الفعالة` also works |
| `Dosage form` | Tablet, Capsule, Syrup, Injection... | no | Arabic forms (`قرص`, `شراب`) are understood |
| `Concentration` | `500 mg`, `125 mg/5 ml` | no | `التركيز` also works |
| `Unit` | the pack: `Box of 20 tablets`, `Bottle 100 ml` | no | `العبوة` also works |
| `Strips per box` | how many strips are inside one box, e.g. `2` | no | `عدد الشرائط` also works. See below |
| `Tablets per strip` | how many tablets (or capsules) are on one strip, e.g. `12` | no | `اقراص في الشريط` also works. See below |
| `Price` | the public price | yes, more than 0 | `12.50`, `12,50` and Arabic digits are all read |
| `Barcode` | the number under the barcode | yes, unless you choose "generate in-store barcodes" | see below |

**`Strips per box` and `Tablets per strip` are what let you sell by the strip.** A box of 2 strips of 12 tablets is `Strips per box` = 2 and `Tablets per strip` = 12, so the box holds 24. Leave both columns out and the product comes in as a single unit: the till has no شريط or قرص to offer for it, and there is no price per strip to work out. If you fill only one of the two, the other is taken as 1, which describes a box of one strip, so fill both or neither.

A ready file with the exact headers and three placeholder rows is `backend/scripts/sample_data/catalog_FORMAT_EXAMPLE.csv`.
The example also carries opening stock (`Quantity`, `Expiry date`, `Batch number`), so it previews as a valid stocked row instead of
showing a shape the importer would refuse.
**Every name, price and barcode in it is a placeholder (it says EXAMPLE) and is not medicine data. Do not import it into a real pharmacy.**
An empty template with the right headers can also be downloaded from the import screen.

Barcodes: copy them as text. Excel turns a long number into `6.22E+12` and loses digits; the importer refuses those rows and says why.
If a product has no barcode, tick "generate in-store barcodes": it gets a number that starts with 2 (for use inside your shop only),
and importing the same product again finds it again.

## The three steps
1. **Preview (dry run).** Nothing is written. It tells you: how many products would be created, how many would be updated, how many are
   unchanged, which prices are held for a check (a price that moves by more than 50 percent), which rows need a person (two rows that
   disagree, a possible duplicate) and which rows are rejected, each with the reason and the row number.
   - In the app: Catalog import screen, choose the file, press Preview.
   - On the PC: `python scripts/import_catalog.py catalog your_file.xlsx --dry-run`
2. **Fix the file** for the rows it rejected, and run the preview again until the numbers are what you expect.
3. **Apply.** Take a backup first (Settings, Backups). Apply uses the same file (the app refuses a different file than the one you
   previewed). All good rows are written together; rejected rows are skipped and listed. The run is kept in the history with the file name.
   - On the PC: `python scripts/import_catalog.py catalog your_file.xlsx --apply --user YOUR_USERNAME`

Running the same file twice is safe: the second run finds every product again and reports them as unchanged.

## What an import never does
- It never changes a barcode that is already stored.
- It fills blanks in existing products. It replaces a value that already exists only if you tick "overwrite".
- It never guesses: two products that look like the same one but disagree are left for you to decide.
- It does not add stock. For opening stock, add the columns `Quantity`, `Expiry date`, `Batch number` (one batch per row).
  `Batch number` is required whenever a row has a quantity: it is the lot printed on the pack, and a recall looks stock up by it,
  so a row with stock and no batch number is refused instead of being given a made-up number.

## Official price list
A price list (code or name plus the new public price) is a different job: it never creates products, only updates prices. Same three steps,
choose "Price list". Use the Egyptian Drug Authority export with the `eda_catalog` kind when you have it: its Arabic headers are read as they are,
and since it has no barcodes you tick "generate in-store barcodes".
