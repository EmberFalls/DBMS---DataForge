"""CSV and TSV input parser."""

import csv
import json
from pathlib import Path

from parsers.base import DataParser


class CsvParser(DataParser):
    def parse(self, file_path: Path) -> list[dict]:
        delimiter = "\t" if file_path.suffix.lower() == ".tsv" else ","
        with file_path.open("r", encoding="utf-8-sig", newline="") as input_file:
            reader = csv.DictReader(input_file, delimiter=delimiter, restkey=None)
            headers = reader.fieldnames
            if not headers:
                return []

            normalized_headers = [header.strip() if header is not None else "" for header in headers]
            if any(not header for header in normalized_headers):
                raise ValueError(f"CSV/TSV input has a blank column name: {file_path}")
            if len(set(normalized_headers)) != len(normalized_headers):
                raise ValueError(f"CSV/TSV input has duplicate column names: {file_path}")
            reader.fieldnames = normalized_headers

            records = []
            for line_number, row in enumerate(reader, start=2):
                extra_values = row.pop(None, None)
                if extra_values:
                    raise ValueError(
                        f"CSV/TSV line {line_number} has {len(extra_values)} extra value(s) "
                        "without matching column names"
                    )
                if all(value is None for value in row.values()):
                    continue
                records.append(self._decode_nested_cells(row))
            return records

    @classmethod
    def _decode_nested_cells(cls, row: dict) -> dict:
        return {key: cls._try_json_decode(value) for key, value in row.items()}

    @staticmethod
    def _try_json_decode(value):
        if value is None or not isinstance(value, str):
            return value
        stripped = value.strip()
        if stripped.startswith(("[", "{")):
            try:
                return json.loads(stripped)
            except json.JSONDecodeError:
                pass
        return value
