# Validation log

## Automated suite

Command (run from the repository root):

```text
E:\Python\python.exe -m pytest converter\tests -q -p no:cacheprovider --tb=short
```

Result: **51 passed**. This covers CSV/TSV, JSON, TXT and XLSX parsing; nested-table normalization; schema planning and evidence flags; observed-only profiling; SQL generation; dependency decomposition; strict config parsing; and MySQL loader behavior using a fake connector.

Focused check after correcting nested-array parent key propagation:

```text
E:\Python\python.exe -m pytest converter\tests\test_normalizer.py converter\tests\test_database.py converter\tests\test_input_formats.py -q -p no:cacheprovider --tb=short
```

Result: **7 passed**.

## MySQL integration

Not run in this session. Automated database-loader tests use a fake connector; verify a live import only against a disposable MySQL database with the user's own credentials. Check `SHOW TABLES` and each table's `COUNT(*)` after the import.

## Normalization limits

- FD, MVD, and JD rules must be declared and marked complete before advanced normal-form claims.
- Input checks validate declared rules against the finite input instance; they are not proofs that the rules hold for every future database state.
- Exhaustive dependency/key analysis is capped at 16 attributes; JD reconstruction is capped at 100,000 intermediate joined rows.
- Duplicate complete rows are retained at structural 1NF. Higher-normal-form projection is refused where set projection would otherwise collapse duplicate source tuples.
