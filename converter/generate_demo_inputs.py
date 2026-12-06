"""Generate four demo inputs with independent random record counts of 40–73."""

from pathlib import Path
from random import SystemRandom

from benchmark import FORMATS, make_input
from engine.normalization_engine import normalize
from engine.sql_generator import generate_ddl, generate_dml
from main import get_parser


def main() -> None:
    output_dir = Path(__file__).parent / "demo_inputs"
    output_dir.mkdir(exist_ok=True)
    random = SystemRandom()
    for format_name in FORMATS:
        count = random.randint(40, 73)
        path = output_dir / f"sample_records.{format_name}"
        make_input(path, count)
        records = get_parser(path).parse(path)
        assert len(records) == count
        schema, data = normalize("demo_records", records)
        assert generate_ddl(schema)
        assert len(generate_dml(schema, data)["demo_records"][1]) == count
        print(f"{path.name}: {count} records (verified through SQL generation)")


if __name__ == "__main__":
    main()
