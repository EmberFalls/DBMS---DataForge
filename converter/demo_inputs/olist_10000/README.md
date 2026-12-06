# Olist demonstration with 10000 real orders

Source: https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce

The four inputs contain the same reproducibly selected 10,000 anonymized real orders,
represented as CSV, JSON, XLSX and key-value TXT. This allows comparisons on identical
content. Each input produces seven tables: orders plus customers, items, payments,
products, reviews and sellers. record_counts.json contains the verified row totals.

The original source is CSV. The other formats and nested arrays are prepared versions.
Customer, product and seller records are grouped under each order and can repeat across
orders. Only the order-to-child links become declared foreign keys; source IDs support
other joins. This is not automatic deduplication or full 3NF decomposition.
Review comment text is omitted because the importer currently infers VARCHAR(255).
Only fully linked orders with nonempty order fields are sampled. Source identities,
transaction amounts, scores and dates are preserved. Respect the source dataset's
license and attribution terms when sharing these adapted files.

Run from the repository root using a new table prefix:

```powershell
& '.\.venv\bin\python.exe' '.\converter\main.py' '.\converter\demo_inputs\olist_10000\olist_orders.json' --table-name olist10k_json --database dataforge --user root
```

For CSV, XLSX or TXT, change the extension and use a distinct table prefix, such as
olist10k_csv. Existing tables are not overwritten. Verification covers parsing,
normalization, scalar row values and MySQL SQL generation, not a live server load.

To generate another size, with olist_source.zip present in the repository root:

```powershell
python converter/prepare_olist_demo.py --rows 50000
```

This writes a separate olist_50000 directory. The script rejects counts greater than
the available fully linked orders instead of fabricating or duplicating source orders.
