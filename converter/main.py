"""Command-line entry point for the multi-format SQL converter."""

import argparse
import getpass
import os
from pathlib import Path

from database.db_loader import load_mysql
from engine.normalization_engine import normalize
from engine.sql_generator import generate_ddl, generate_dml
from parsers.csv_parser import CsvParser
from parsers.excel_parser import ExcelParser
from parsers.json_parser import JsonParser
from parsers.text_parser import TextParser

PARSER_BY_EXTENSION = {
    ".csv": CsvParser,
    ".tsv": CsvParser,
    ".xlsx": ExcelParser,
    ".txt": TextParser,
    ".json": JsonParser,
}


def get_parser(file_path: Path):
    parser_class = PARSER_BY_EXTENSION.get(file_path.suffix.lower())
    if parser_class is None:
        raise ValueError(f"No parser registered for extension: {file_path.suffix}")
    return parser_class()


def main() -> None:
    argument_parser = argparse.ArgumentParser(description="Convert a data file into a MySQL database.")
    argument_parser.add_argument(
        "input_file", type=Path, nargs="?",
        help="File to convert. Omit this to choose from converter/demo_inputs.",
    )
    argument_parser.add_argument(
        "--demo-dir", type=Path,
        default=Path(__file__).parent / "demo_inputs",
        help="Folder scanned recursively by the interactive picker.",
    )
    argument_parser.add_argument("--table-name", help="Destination table name (defaults to input stem).")
    argument_parser.add_argument("--database", default="dataforge", help="Existing MySQL database name.")
    argument_parser.add_argument("--host", default="localhost", help="MySQL host.")
    argument_parser.add_argument("--port", type=int, default=3306, help="MySQL port.")
    argument_parser.add_argument("--user", default="root", help="MySQL username.")
    args = argument_parser.parse_args()

    if args.input_file is None:
        run_interactive(args)
        return

    if not args.input_file.is_file():
        argument_parser.error(f"Input file does not exist: {args.input_file}")
    convert_file(args.input_file, args.table_name, args)


def find_demo_files(folder: Path) -> list[Path]:
    """Return supported input files in a demo folder, including nested folders."""
    if not folder.is_dir():
        return []
    return sorted(
        (path for path in folder.rglob("*")
         if path.is_file()
         and path.name.lower() != "record_counts.json"
         and path.suffix.lower() in PARSER_BY_EXTENSION),
        key=lambda path: str(path.relative_to(folder)).lower(),
    )


def run_interactive(args: argparse.Namespace) -> None:
    """Let the user pick a demo input, then load it into the configured MySQL DB."""
    files = find_demo_files(args.demo_dir)
    if not files:
        print(f"No supported input files (.csv, .tsv, .xlsx, .txt, .json) found in: {args.demo_dir}")
        return

    print("\nDATAFORGE - SELECT AN INPUT FILE")
    print(f"MySQL database: {args.database}")
    print(f"Files found: {len(files)}  |  Folder: {args.demo_dir}\n")
    rows = []
    for index, file_path in enumerate(files, start=1):
        relative_path = file_path.relative_to(args.demo_dir)
        dataset = relative_path.parts[0] if len(relative_path.parts) > 1 else "Sample data"
        rows.append((
            str(index), dataset, file_path.name,
            file_path.suffix.lstrip(".").upper(), _format_file_size(file_path.stat().st_size),
        ))
    _print_table(("#", "DATASET", "FILE", "FORMAT", "SIZE"), rows)

    while True:
        choice = input("\nChoose a file number (0 or Q to quit): ").strip()
        if choice.lower() in {"0", "q", "quit", "exit"}:
            print("Cancelled; no data was loaded.")
            return
        try:
            selected_index = int(choice)
            if not 1 <= selected_index <= len(files):
                raise ValueError
            selected = files[selected_index - 1]
        except ValueError:
            print(f"Choose a number from 1 to {len(files)}, or enter 0 to quit.")
            continue
        break

    default_table_name = selected.stem
    print(f"\nSelected: {selected.relative_to(args.demo_dir)}")
    table_name = input(
        f"MySQL table prefix (press Enter for '{default_table_name}'): "
    ).strip() or default_table_name
    try:
        convert_file(selected, table_name, args)
    except Exception as error:
        print(f"\nConversion failed: {error}")


def _format_file_size(size_bytes: int) -> str:
    """Format bytes using short, terminal-friendly units."""
    size = float(size_bytes)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if size < 1024 or unit == "GiB":
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GiB"


def _print_table(headers: tuple[str, ...], rows: list[tuple[str, ...]]) -> None:
    """Print rows in a consistently aligned ASCII table."""
    widths = [
        max(len(header), *(len(row[index]) for row in rows))
        for index, header in enumerate(headers)
    ]
    border = "+-" + "-+-".join("-" * width for width in widths) + "-+"

    def render_row(row: tuple[str, ...]) -> str:
        return "| " + " | ".join(value.ljust(widths[index]) for index, value in enumerate(row)) + " |"

    print(border)
    print(render_row(headers))
    print(border)
    for row in rows:
        print(render_row(row))
    print(border)


def convert_file(
    input_file: Path,
    table_name: str | None,
    args: argparse.Namespace,
) -> None:
    """Parse, normalize, and load one input file into MySQL."""
    records = get_parser(input_file).parse(input_file)
    if not records:
        raise ValueError("Input file contains no records")
    root_table_name = table_name or input_file.stem
    schema, table_data = normalize(root_table_name, records)
    ddl = generate_ddl(schema)
    dml = generate_dml(schema, table_data)
    password = os.environ.get("MYSQL_PASSWORD") or getpass.getpass("MySQL password: ")
    load_mysql(ddl, dml, host=args.host, port=args.port, user=args.user,
               password=password, database=args.database)
    row_count = sum(len(rows) for rows in table_data.values())
    print(
        f"Loaded {len(schema.tables)} table(s) and {row_count:,} row(s) "
        f"from '{input_file.name}' into MySQL database '{args.database}'."
    )
    print("\nTables created (SHOW TABLES style):")
    _print_table(
        (f"Tables_in_{args.database}",),
        [(name,) for name in sorted(schema.tables)],
    )


if __name__ == "__main__":
    main()
