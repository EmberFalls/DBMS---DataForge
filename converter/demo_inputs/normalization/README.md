# Normalization demonstrations

This folder is designed to make decomposition visible in DataForge.

## Real e-commerce data: 2NF, 3NF, and BCNF

`olist_line_items.csv`, `.json`, `.xlsx`, and `.txt` contain the same **10,000 sampled Olist orders expanded to 11,389 order-item rows**. The current project already includes the Olist source-derived sample in `../olist_10000/olist_orders.json`; this script flattens each item together with selected order, customer, product, and seller attributes. The resulting relation has 10 columns, including the composite key `(order_id, order_item_id)`. Repeated facts create a useful denormalized input while keeping the dependency search responsive.

The source is the [Olist Brazilian E-Commerce Public Dataset on Kaggle](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce). The full release has a composite order-item grain `(order_id, order_item_id)` and separate order, customer, product, and seller facts. This demo uses a local 10,000-order sample and a reduced set of columns to keep the dependency search within DataForge's exhaustive-analysis limit. The file `record_counts.json` records the exact generated row counts.

Run the same CSV through the 2NF and 3NF plans with different table prefixes:

```bat
python converter\main.py converter\demo_inputs\normalization\olist_line_items.csv --table-name olist_2nf --schema-config converter\demo_inputs\normalization\olist_2nf_config.json --database dataforge --user root
python converter\main.py converter\demo_inputs\normalization\olist_line_items.csv --table-name olist_3nf --schema-config converter\demo_inputs\normalization\olist_3nf_config.json --database dataforge --user root
```

You can replace the config with `olist_bcnf_config.json` and use `--table-name olist_bcnf` to inspect BCNF too. To compare input formats, replace `olist_line_items.csv` with the `.json`, `.xlsx`, or `.txt` version.

Expected difference: 2NF produces **2 tables**, extracting attributes that depend on only `order_id`, a proper subset of the composite key. 3NF produces **5 tables**, also extracting facts determined by `customer_id`, `product_id`, and `seller_id`, leaving the line-item relation with item-level attributes and keys. BCNF also previews as 5 tables for this sample. DataForge prints the resulting table names after each successful MySQL load. DDL previews for these files completed with reconstruction checks passing.

The functional dependencies in these demo configs are reviewed against this sample, but finite data cannot prove that a business rule holds for every possible order. The configs set the completeness flag so the tool can demonstrate the declared transformations; treat them as an educational model of the Olist snapshot.

## Constructed examples: 4NF and 5NF

These small, explicitly constructed examples illustrate dependency patterns that do not appear naturally in the denormalized Olist line-item relation:

- `student_independent_facts.json` has independent hobbies and languages for each student. Its complete hobby/language combinations demonstrate an MVD and 4NF decomposition.
- `supplier_part_project.json` demonstrates a declared three-way join dependency and 5NF decomposition into pairwise projections. The input is the full small Cartesian relation, so the tool can check that the projected tables reconstruct this finite instance.

The supplied previews yield 2 tables for the 4NF example and 3 tables for the 5NF example; both reconstruction checks pass for the supplied rows.

Run them with:

```bat
python converter\main.py converter\demo_inputs\normalization\student_independent_facts.json --table-name student_independent_facts --schema-config converter\demo_inputs\normalization\student_4nf_config.json --database dataforge --user root
python converter\main.py converter\demo_inputs\normalization\supplier_part_project.json --table-name supplier_part_project --schema-config converter\demo_inputs\normalization\supplier_5nf_config.json --database dataforge --user root
```

These examples show what the declared MVD/JD operations do; they are not real-world observations. A successful reconstruction checks only the supplied rows, not universal validity of the business dependency.

## Inspect the result

After each import, DataForge prints the created table names. In MySQL Workbench or a MySQL client, inspect the names and row counts:

```sql
USE dataforge;
SHOW TABLES LIKE 'olist_2nf%';
SHOW TABLES LIKE 'olist_3nf%';
```

Use a fresh database or a new prefix for reruns. DataForge intentionally stops if a destination table already exists and does not overwrite it.

## Regenerate

From the repository root, regenerate the four Olist format variants, the three Olist configs, and both constructed examples with:

```bat
python converter\prepare_normalization_demos.py
```

The script reads the existing `converter\demo_inputs\olist_10000\olist_orders.json`; it does not download data or overwrite the source sample.
