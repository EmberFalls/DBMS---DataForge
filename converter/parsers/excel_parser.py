"""Excel workbook input parser."""

from pathlib import Path

from openpyxl import load_workbook

from parsers.base import DataParser
from parsers.csv_parser import CsvParser


class ExcelParser(DataParser):
    def parse(self, file_path: Path) -> list[dict]:
        """Parse a single-sheet workbook; refuse to silently skip other populated sheets."""
        sheets = self.parse_all_sheets(file_path)
        populated = [(name, rows) for name, rows in sheets.items() if rows]
        if len(populated) > 1:
            names = ", ".join(name for name, _ in populated)
            raise ValueError(
                f"Workbook {file_path} contains multiple non-empty worksheets ({names}). "
                "Select a sheet or use the explicit all-sheets import option."
            )
        return populated[0][1] if populated else []

    def parse_all_sheets(self, file_path: Path) -> dict[str, list[dict]]:
        """Parse each worksheet independently, preserving even empty sheet entries."""
        workbook = load_workbook(file_path, data_only=True, read_only=True)
        try:
            return {name: self._sheet_to_records(workbook[name]) for name in workbook.sheetnames}
        finally:
            workbook.close()

    @staticmethod
    def _sheet_to_records(sheet) -> list[dict]:
        rows = sheet.iter_rows(values_only=True)
        first_row = next((row for row in rows if any(value is not None for value in row)), None)
        if first_row is None:
            return []

        headers = [str(value).strip() if value is not None else f"column_{index + 1}"
                   for index, value in enumerate(first_row)]
        if len(set(headers)) != len(headers):
            raise ValueError(f"Worksheet {sheet.title!r} has duplicate or ambiguous headers")
        records = []
        for row in rows:
            if all(value is None for value in row):
                continue
            record = {header: row[index] if index < len(row) else None
                      for index, header in enumerate(headers)}
            records.append(CsvParser._decode_nested_cells(record))
        return records
