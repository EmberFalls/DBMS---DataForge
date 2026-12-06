# DataForge

DataForge is a terminal-based Python tool that reads CSV, TSV, XLSX, TXT, or JSON records, infers a relational schema, optionally plans normalization using confirmed dependency declarations, and loads the result into MySQL. It does not create a SQLite file or create the MySQL database itself. No front end is included.

## Requirements

- Python 3.11 or later
- A running MySQL server and an existing target database (default: `dataforge`)
- Python packages from `converter/requirements.txt`

From Windows Command Prompt, at the project root:

```bat
cd /d "E:\python_projects\DBMS - DataForge"
.venv_cmd\Scripts\activate.bat
python -m pip install -r converter\requirements.txt
```

If your environment folder is named `.venv`, activate `.venv\Scripts\activate.bat` instead. In PowerShell, use `.\.venv_cmd\Scripts\Activate.ps1` (or the corresponding `.venv` path).

## Start the interactive picker

```bat
python converter\main.py
```

The picker lists supported files under `converter\demo_inputs`, lets you select one, then asks for a table-name prefix. It prompts for the MySQL password unless `MYSQL_PASSWORD` is set. It lists created table names after a verified import. The database must already exist and the MySQL account needs permission to create tables, insert rows, and add foreign keys.

## Convert one file

```bat
python converter\main.py converter\demo_inputs\sample_records.csv --table-name sample_records --database dataforge --host localhost --port 3306 --user root
```

The same command accepts `.tsv`, `.xlsx`, `.txt`, and `.json`. The import fails safely if any final table name already exists; choose a new table prefix to keep the existing tables. DataForge does not overwrite existing destination tables.

To create one table per nonempty worksheet in an Excel workbook, add `--excel-all-sheets`:

```bat
python converter\main.py path\to\workbook.xlsx --table-name workbook --excel-all-sheets --database dataforge --user root
```

By default, Excel input must have at most one nonempty worksheet so data is never silently skipped.

## Preview and profile

Preview inferred MySQL DDL without connecting to MySQL:

```bat
python converter\main.py converter\demo_inputs\sample_records.json --table-name sample_records --preview
```

Print a full-input schema profile and dependency suggestions (suggestions are observations, not confirmed business rules):

```bat
python converter\main.py converter\demo_inputs\sample_records.json --profile --profile-output profile.json
```

## Normalization configuration

Start from `converter/schema_config.example.json` and pass it with `--schema-config`. Configuration may declare primary keys, functional dependencies, multivalued dependencies, join dependencies, uniqueness/nullability rules, checks, indexes, and foreign keys. Column names in rules refer to the scalar columns after nested objects are flattened. Arrays become child tables with parent foreign keys.

To request a normal form above 1NF, provide the complete dependency declarations and explicitly set the matching completion flags. For example, 3NF requires `dependencies_complete: true`. 4NF also requires `multivalued_dependencies_complete: true`; 5NF also requires `join_dependencies_complete: true`. These flags mean the declarations were reviewed as complete business rules. DataForge checks them against the finite input and reports that this does not prove they hold for every possible database state. If it cannot validate a lossless reconstruction or preserve a referenced key safely, it stops with an error.

The CLI can override per-table normal forms with `--normal-form 1NF|2NF|3NF|BCNF|4NF|5NF`; required declarations and completion flags still apply.

For a ready-to-run real Olist example that visibly decomposes at 2NF/3NF/BCNF, plus constructed 4NF/5NF examples, see `converter/demo_inputs/normalization/README.md`.

## MySQL safety and verification

DataForge checks for final-name conflicts before loading, uses unique staging table names, inserts parent tables before dependent tables, verifies each inserted row count, adds foreign-key constraints, then publishes final table names. A failed load removes only staging tables created by that run. Existing final tables are never dropped or replaced. MySQL DDL may auto-commit; if the connection fails during the final publish, inspect `SHOW TABLES` before retrying.

After import, inspect the database in MySQL Workbench or a MySQL client:

```sql
USE dataforge;
SHOW TABLES;
SELECT COUNT(*) FROM sample_records;
```

## Tests

Run the project tests from the repository root:

```bat
python -m pytest converter\tests -v -p no:cacheprovider
```

The loader tests use a fake MySQL connector. A successful automated suite does not replace a live import into a disposable MySQL database. No live MySQL test should use production data.

## Throughput benchmark

Conversion-only benchmark:

```bat
python converter\benchmark.py --rows 10000 --repeats 3
```

To include MySQL loading, add `--mysql --database dataforge --user root`. Benchmark table names are unique and are retained for inspection. Use a separate benchmark database if you do not want benchmark tables in `dataforge`.
