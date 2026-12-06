# Real Olist ecommerce demo inputs

Source: Brazilian E-Commerce Public Dataset by Olist
https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce

These are adapted samples of actual anonymized commercial records, not synthetic
people or transactions. Consult the source dataset's license and attribution terms
before redistributing or using the data beyond this educational demonstration.

Each format contains 40–73 parent orders selected with a fixed seed for reproducibility.
The nested arrays create seven tables: orders, customers, items, payments, reviews,
products and sellers. Related customer/product/seller records are grouped under each
order; they may repeat across orders. This is a structural normalization demo, not a
deduplicated shared customer/product master database. Cross-entity source IDs remain
available for joins, but DataForge only declares foreign keys back to the parent order.

Adaptations: order_id becomes the parent id; redundant order_id fields are removed
from child arrays because the normalizer generates their parent link. Product and
seller IDs are unique within each order's arrays. Review comment text is omitted to
avoid the current 255-character inferred text limit; scores and dates are retained.
Only fully linked orders with nonempty order fields are selected. The original dataset
is CSV; JSON, XLSX and key-value TXT versions are derived representations, with arrays
encoded as JSON inside CSV/XLSX/TXT cells. Row counts are in record_counts.json.

From the repository root, import one file using an unused table prefix:

```powershell
& '.\.venv\bin\python.exe' '.\converter\main.py' '.\converter\demo_inputs\olist\olist_orders.json' --table-name olist_json --database dataforge --user root
```

For other formats replace .json with .csv, .xlsx or .txt and use a different
table prefix (olist_csv, olist_xlsx or olist_txt). Do not reuse a prefix already loaded.
Verification performed: parsing, scalar normalized values, seven-table creation SQL,
and insert row counts. Live MySQL execution is not included in that verification.

Regenerate with `python converter/prepare_olist_demo.py` after downloading the Kaggle
archive as olist_source.zip in the repository root. The script overwrites these samples.
