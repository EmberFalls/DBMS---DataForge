"""JSON input parser."""

import json
from pathlib import Path

from parsers.base import DataParser


class JsonParser(DataParser):
    def parse(self, file_path: Path) -> list[dict]:
        try:
            with file_path.open("r", encoding="utf-8-sig") as input_file:
                data = json.load(input_file, object_pairs_hook=_reject_duplicate_keys)
        except json.JSONDecodeError as error:
            raise ValueError(
                f"Invalid JSON in {file_path} at line {error.lineno}, column {error.colno}: "
                f"{error.msg}"
            ) from error

        if isinstance(data, dict):
            return [data]
        if isinstance(data, list):
            for index, record in enumerate(data, start=1):
                if not isinstance(record, dict):
                    raise ValueError(f"JSON record {index} in {file_path} is not an object")
            return data
        raise ValueError("JSON input must be an object or an array of objects")


def _reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"JSON object contains duplicate key {key!r}")
        result[key] = value
    return result
