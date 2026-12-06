"""Dependency-aware relational decomposition for declared 1NF–5NF rules.

Dependencies in this module are premises supplied by the user. Passing a finite-row
check confirms consistency with the imported instance; it does not prove a business
rule for all possible database states.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from itertools import combinations
from typing import Iterable

from models.column_schema import ColumnSchema, ForeignKeyConstraint, SqlType
from models.table_schema import TableSchema


NORMAL_FORM_ORDER = {"1NF": 1, "2NF": 2, "3NF": 3, "BCNF": 4, "4NF": 5, "5NF": 6}
MAX_EXHAUSTIVE_COLUMNS = 16
MAX_JOIN_ROWS = 100_000


class NormalizationError(ValueError):
    """A declared normalization operation cannot be performed safely."""


@dataclass
class _Fragment:
    attributes: tuple[str, ...]
    rows: list[dict]
    key: tuple[str, ...] = ()
    name: str = ""


def decompose_relation(
    table_schema: TableSchema,
    rows: list[dict],
    table_options: dict,
    target_nf: str,
) -> tuple[list[TableSchema], dict[str, list[dict]], list[dict]]:
    """Decompose a relation through the requested form using only declared rules.

    Returns ``(schemas, table_data_by_name, report_entries)``. Projection follows set
    semantics, so repeated complete source records are rejected before any projection
    rather than silently changing their multiplicity.
    """
    target = str(target_nf).upper()
    if target not in NORMAL_FORM_ORDER:
        raise NormalizationError(f"Unsupported target normal form: {target_nf!r}")
    if not isinstance(table_options, dict):
        raise NormalizationError("Table normalization options must be an object")
    attributes = tuple(column.name for column in table_schema.columns)
    if not attributes:
        raise NormalizationError(f"Table {table_schema.name!r} has no columns")
    if not rows:
        raise NormalizationError(f"Table {table_schema.name!r} has no rows to normalize")
    if any(not isinstance(row, dict) for row in rows):
        raise NormalizationError("Every relational row must be an object")
    _validate_row_attributes(attributes, rows)
    if any(isinstance(value, (dict, list, tuple, set)) for row in rows for value in row.values()):
        raise NormalizationError(
            "Nested values remain in this table. Run structural 1NF relationalization before dependency decomposition."
        )
    if target == "1NF":
        schema = deepcopy(table_schema)
        configured_pk = tuple(table_options.get("primary_key", ()))
        if configured_pk:
            _require_attributes(configured_pk, attributes, "primary key")
            _validate_key(configured_pk, rows, "configured primary key")
            schema.primary_key = configured_pk
            for column in schema.columns:
                column.is_primary_key = column.name in configured_pk
                if column.is_primary_key:
                    column.nullable = False
        copied_rows = [dict(row) for row in rows]
        return [schema], {table_schema.name: copied_rows}, [{
            "table": table_schema.name,
            "target_normal_form": "1NF",
            "steps": [{"normal_form": "1NF", "rule": "atomic values and no repeating groups", "status": "verified_for_this_table"}],
            "source_row_count": len(rows),
            "output_row_count": len(copied_rows),
            "duplicate_source_rows_preserved": True,
            "result_tables": [table_schema.name],
            "normal_form_certification": {"requested": "1NF", "certified": True},
        }]
    if len(attributes) > MAX_EXHAUSTIVE_COLUMNS and NORMAL_FORM_ORDER[target] >= 2:
        raise NormalizationError(
            f"Cannot certify {target} for {table_schema.name!r}: exhaustive key/dependency "
            f"analysis is limited to {MAX_EXHAUSTIVE_COLUMNS} columns; the table has {len(attributes)}"
        )

    if _has_duplicate_complete_rows(attributes, rows) and NORMAL_FORM_ORDER[target] >= 2:
        raise NormalizationError(
            "Duplicate complete source rows are present. Higher-normal-form projections use "
            "relational set semantics; resolve or identify these duplicates first to preserve multiplicity."
        )

    configured_pk = table_options.get("primary_key")
    source_key = tuple(configured_pk or table_schema.get_primary_key_columns())
    if not source_key:
        raise NormalizationError(
            f"Table {table_schema.name!r} needs a declared or generated primary key before normalization"
        )
    _validate_key(source_key, rows, "primary key")
    _require_attributes(source_key, attributes, "primary key")

    fds = _parse_fds(table_options.get("functional_dependencies", []), attributes)
    # A verified primary key is itself a confirmed dependency on this relation.
    fds.extend((source_key, name) for name in attributes if name not in source_key)
    fds = _minimal_cover(fds)
    _validate_fds_on_rows(fds, rows)

    initial = _Fragment(attributes, [dict(row) for row in rows], source_key, table_schema.name)
    fragments = [initial]
    report: list[dict] = [{
        "table": table_schema.name,
        "target_normal_form": target,
        "dependencies_used": [
            {"determinant": list(lhs), "dependent": [rhs], "provenance": "user_declared_or_primary_key"}
            for lhs, rhs in fds
        ],
        "duplicate_source_rows": False,
        "assurance": "conditional_on_declared_dependencies",
    }]

    level = NORMAL_FORM_ORDER[target]
    if level >= NORMAL_FORM_ORDER["2NF"]:
        fragments, steps = _to_2nf(fragments, fds)
        report[0]["steps"] = report[0].get("steps", []) + steps
    if level >= NORMAL_FORM_ORDER["3NF"]:
        fragments, steps = _to_3nf(fragments, fds)
        report[0]["steps"] = report[0].get("steps", []) + steps
        report[0]["dependency_preservation"] = _check_dependency_preservation(fragments, fds)
    if level >= NORMAL_FORM_ORDER["BCNF"]:
        fragments, steps = _to_bcnf(fragments, fds)
        report[0]["steps"] = report[0].get("steps", []) + steps
        report[0]["dependency_preservation"] = _check_dependency_preservation(fragments, fds)

    if level >= NORMAL_FORM_ORDER["4NF"]:
        mvds = _parse_mvds(table_options.get("multivalued_dependencies", []), attributes)
        fragments, steps = _to_4nf(fragments, fds, mvds)
        report[0]["steps"] = report[0].get("steps", []) + steps
        report[0]["4nf_scope"] = "declared multivalued dependencies only"
        report[0]["multivalued_dependencies_complete"] = bool(
            table_options.get("multivalued_dependencies_complete", False)
        )

    if level >= NORMAL_FORM_ORDER["5NF"]:
        jds = table_options.get("join_dependencies", [])
        fragments, steps = _to_5nf(fragments, jds, attributes)
        report[0]["steps"] = report[0].get("steps", []) + steps
        report[0]["5nf_scope"] = "declared join dependencies only"
        report[0]["join_dependencies_complete"] = bool(
            table_options.get("join_dependencies_complete", False)
        )

    # Preserve the relation's original name for the fragment carrying its original key.
    for fragment in fragments:
        projected_fds = _project_fds(fragment.attributes, fds)
        if set(source_key) <= set(fragment.attributes) and _closure(source_key, projected_fds) >= set(fragment.attributes):
            fragment.key = source_key
    source_key_fragment = next((fragment for fragment in fragments
                                if set(source_key) <= set(fragment.attributes)
                                and _rows_have_key(fragment.rows, source_key)), None)
    if table_options.get("incoming_foreign_keys", False) and source_key_fragment is None:
        raise NormalizationError(
            f"Cannot normalize {table_schema.name!r} safely: another table references its primary key, "
            "but no output relation retains that complete key as a unique projection."
        )
    named_fragments = _assign_fragment_names(fragments, table_schema.name, source_key, target)
    reconstruction_status = _verify_projection_reconstruction(attributes, rows, named_fragments)
    schemas, data = _materialize_fragments(table_schema, named_fragments)
    _add_inter_fragment_foreign_keys(schemas, data)

    report[0]["result_tables"] = list(data)
    report[0]["reconstruction_check"] = {
        "status": reconstruction_status,
        "scope": "this finite input instance, using null-safe equality",
        "not_a_universal_dependency_proof": True,
    }
    if target in {"4NF", "5NF"}:
        report[0]["normal_form_claim"] = "conditional on the completeness and truth of the user-declared dependencies"
    level = NORMAL_FORM_ORDER[target]
    dependencies_complete = bool(table_options.get("dependencies_complete", False))
    report[0]["dependencies_complete"] = dependencies_complete
    report[0]["source_primary_key_preserved"] = source_key_fragment is not None
    report[0]["normal_form_certification"] = {
        "requested": target,
        "certified": dependencies_complete
        and (level < NORMAL_FORM_ORDER["4NF"]
             or bool(table_options.get("multivalued_dependencies_complete", False)))
        and (level < NORMAL_FORM_ORDER["5NF"]
             or bool(table_options.get("join_dependencies_complete", False))),
        "premises": {
            "dependencies_complete": dependencies_complete,
            "multivalued_dependencies_complete": bool(
                table_options.get("multivalued_dependencies_complete", False)
            ),
            "join_dependencies_complete": bool(table_options.get("join_dependencies_complete", False)),
        },
        "scope": "conditional on declared dependency completeness and truth; sample checks do not prove universal validity",
    }
    return schemas, data, report


def _validate_row_attributes(attributes, rows):
    expected = set(attributes)
    for index, row in enumerate(rows, start=1):
        missing = expected - set(row)
        extra = set(row) - expected
        if missing or extra:
            raise NormalizationError(
                f"Row {index} does not match schema (missing={sorted(missing)}, extra={sorted(extra)})"
            )


def _parse_fds(rules, attributes):
    result = []
    for index, rule in enumerate(rules, start=1):
        if not isinstance(rule, dict):
            raise NormalizationError(f"functional_dependencies[{index}] must be an object")
        lhs = tuple(rule.get("determinant", ()))
        rhs = tuple(rule.get("dependent", ()))
        _require_attributes(lhs, attributes, f"FD {index} determinant")
        _require_attributes(rhs, attributes, f"FD {index} dependent")
        if not lhs or not rhs:
            raise NormalizationError(f"Functional dependency {index} needs determinant and dependent columns")
        for attribute in rhs:
            if attribute not in lhs:
                result.append((tuple(sorted(set(lhs))), attribute))
    return result


def _parse_mvds(rules, attributes):
    result = []
    for index, rule in enumerate(rules, start=1):
        if not isinstance(rule, dict):
            raise NormalizationError(f"multivalued_dependencies[{index}] must be an object")
        determinant = tuple(rule.get("determinant", ()))
        dependent = tuple(rule.get("dependent", ()))
        _require_attributes(determinant, attributes, f"MVD {index} determinant")
        _require_attributes(dependent, attributes, f"MVD {index} dependent")
        if not determinant or not dependent or set(determinant) & set(dependent):
            raise NormalizationError(f"MVD {index} needs nonempty, disjoint determinant and dependent columns")
        result.append((tuple(sorted(set(determinant))), tuple(sorted(set(dependent)))))
    return result


def _require_attributes(names: Iterable[str], available: Iterable[str], label: str):
    missing = set(names) - set(available)
    if missing:
        raise NormalizationError(f"{label} contains unknown column(s): {sorted(missing)}")


def _validate_key(key, rows, label):
    if not key:
        raise NormalizationError(f"{label} cannot be empty")
    if any(any(row.get(name) is None for name in key) for row in rows):
        raise NormalizationError(f"{label} contains NULL values")
    values = [_row_key(row, key) for row in rows]
    if len(set(values)) != len(values):
        raise NormalizationError(f"{label} is not unique in the input data")


def _validate_fds_on_rows(fds, rows):
    for lhs, rhs in fds:
        groups = {}
        for row in rows:
            key = _row_key(row, lhs)
            if any(row.get(name) is None for name in lhs):
                raise NormalizationError(
                    f"Functional dependency determinant {list(lhs)} contains NULL; "
                    "declare a non-null determinant or keep this relation un-decomposed"
                )
            groups.setdefault(key, set()).add(_value_key(row.get(rhs)))
        if any(len(values) > 1 for values in groups.values()):
            raise NormalizationError(
                f"Declared dependency {list(lhs)} -> {rhs} is contradicted by the input rows"
            )


def _minimal_cover(fds):
    cover = []
    for lhs, rhs in fds:
        lhs = set(lhs)
        if rhs not in lhs:
            item = (lhs, rhs)
            if item not in cover:
                cover.append(item)
    # Remove extraneous determinant attributes.
    index = 0
    while index < len(cover):
        lhs, rhs = cover[index]
        for attribute in sorted(lhs):
            reduced = lhs - {attribute}
            if rhs in _closure(reduced, cover):
                lhs.remove(attribute)
        cover[index] = (lhs, rhs)
        index += 1
    # Remove dependencies implied by the rest of the cover.
    index = 0
    while index < len(cover):
        lhs, rhs = cover[index]
        others = cover[:index] + cover[index + 1:]
        if rhs in _closure(lhs, others):
            cover.pop(index)
        else:
            index += 1
    return [(tuple(sorted(lhs)), rhs) for lhs, rhs in sorted(cover, key=lambda item: (tuple(sorted(item[0])), item[1]))]


def _closure(attributes, fds):
    result = set(attributes)
    changed = True
    while changed:
        changed = False
        for lhs, rhs in fds:
            if set(lhs) <= result and rhs not in result:
                result.add(rhs)
                changed = True
    return result


def _project_fds(attributes, fds):
    attributes = tuple(sorted(set(attributes)))
    if len(attributes) > MAX_EXHAUSTIVE_COLUMNS:
        raise NormalizationError(
            f"Exact dependency projection is limited to {MAX_EXHAUSTIVE_COLUMNS} columns"
        )
    projected = []
    for size in range(1, len(attributes) + 1):
        for lhs in combinations(attributes, size):
            closure = _closure(lhs, fds) & set(attributes)
            for rhs in sorted(closure - set(lhs)):
                projected.append((lhs, rhs))
    return _minimal_cover(projected)


def _candidate_keys(attributes, fds):
    attributes = tuple(sorted(set(attributes)))
    if len(attributes) > MAX_EXHAUSTIVE_COLUMNS:
        raise NormalizationError(
            f"Exact candidate-key search is limited to {MAX_EXHAUSTIVE_COLUMNS} columns"
        )
    rhs = {right for _, right in fds}
    required = set(attributes) - rhs
    optional = [name for name in attributes if name not in required]
    keys = []
    for size in range(len(optional) + 1):
        for subset in combinations(optional, size):
            candidate = required | set(subset)
            if any(set(key) <= candidate for key in keys):
                continue
            if _closure(candidate, fds) >= set(attributes):
                keys.append(tuple(sorted(candidate)))
    return keys


def _to_2nf(fragments, fds):
    steps = []
    queue = list(fragments)
    output = []
    while queue:
        fragment = queue.pop(0)
        projected = _project_fds(fragment.attributes, fds)
        keys = _candidate_keys(fragment.attributes, projected)
        prime = set().union(*(set(key) for key in keys)) if keys else set()
        violation = None
        for key in keys:
            for size in range(1, len(key)):
                for determinant in combinations(key, size):
                    dependent = _closure(determinant, projected) & (set(fragment.attributes) - prime)
                    dependent -= set(determinant)
                    if dependent:
                        violation = (tuple(determinant), tuple(sorted(dependent)), key)
                        break
                if violation:
                    break
            if violation:
                break
        if not violation:
            output.append(fragment)
            continue
        determinant, dependent, original_key = violation
        _validate_fds_on_rows([(determinant, attribute) for attribute in dependent], fragment.rows)
        first_attrs = _ordered_union(fragment.attributes, determinant, dependent)
        second_attrs = tuple(name for name in fragment.attributes if name not in set(dependent))
        first_rows = _project_rows(fragment.rows, first_attrs)
        second_rows = _project_rows(fragment.rows, second_attrs)
        first = _Fragment(first_attrs, first_rows, determinant)
        second_key = original_key if set(original_key) <= set(second_attrs) else _choose_key(second_attrs, projected)
        second = _Fragment(second_attrs, second_rows, second_key)
        queue.extend((first, second))
        steps.append({
            "normal_form": "2NF",
            "rule": "remove partial dependency of non-prime attributes on a proper candidate-key subset",
            "determinant": list(determinant),
            "dependent": list(dependent),
            "candidate_key": list(original_key),
            "result_attributes": [list(first_attrs), list(second_attrs)],
            "lossless_basis": "declared FD determinant determines the extracted dependent attributes",
            "dependency_preservation": "checked after decomposition",
        })
    return output, steps


def _to_3nf(fragments, fds):
    steps = []
    output = []
    for fragment in fragments:
        projected = _project_fds(fragment.attributes, fds)
        cover = _minimal_cover(projected)
        grouped = {}
        for lhs, rhs in cover:
            grouped.setdefault(lhs, set(lhs)).add(rhs)
        relation_sets = [set(lhs) | rhs for lhs, rhs in grouped.items()]
        relation_sets = [item for item in relation_sets
                         if not any(item < other for other in relation_sets)]
        keys = _candidate_keys(fragment.attributes, projected)
        if not any(set(key) <= relation for key in keys for relation in relation_sets):
            if not keys:
                raise NormalizationError(f"Could not identify a key for 3NF synthesis of {fragment.name!r}")
            relation_sets.append(set(keys[0]))
        if not relation_sets:
            relation_sets = [set(fragment.attributes)]

        new_fragments = []
        for relation in sorted(relation_sets, key=lambda attrs: (len(attrs), tuple(sorted(attrs)))):
            attrs = tuple(name for name in fragment.attributes if name in relation)
            rows = _project_rows(fragment.rows, attrs)
            sub_fds = _project_fds(attrs, projected)
            key = _choose_key(attrs, sub_fds)
            new_fragments.append(_Fragment(attrs, rows, key))

        if len(new_fragments) == 1 and set(new_fragments[0].attributes) == set(fragment.attributes):
            output.append(fragment)
            continue
        output.extend(new_fragments)
        steps.append({
            "normal_form": "3NF",
            "rule": "dependency-preserving 3NF synthesis from a minimal FD cover",
            "minimal_cover": [
                {"determinant": list(lhs), "dependent": [rhs]} for lhs, rhs in cover
            ],
            "result_attributes": [list(item.attributes) for item in new_fragments],
            "lossless_basis": "synthesis includes a candidate-key relation",
            "dependency_preservation": "3NF synthesis preserves the projected minimal cover",
        })
    return output, steps


def _to_bcnf(fragments, fds):
    steps = []
    result = []
    def split(fragment, depth=0):
        if depth > 2 * len(fragment.attributes):
            raise NormalizationError("BCNF decomposition exceeded its deterministic recursion bound")
        projected = _project_fds(fragment.attributes, fds)
        violations = []
        universe = set(fragment.attributes)
        for lhs, rhs in projected:
            if rhs in lhs:
                continue
            if not _closure(lhs, projected) >= universe:
                violations.append((lhs, rhs))
        if not violations:
            result.append(fragment)
            return
        lhs, rhs = min(violations, key=lambda item: (len(item[0]), item[0], item[1]))
        _validate_fds_on_rows([(lhs, rhs)], fragment.rows)
        left_attrs = _ordered_union(fragment.attributes, lhs, (rhs,))
        right_attrs = tuple(name for name in fragment.attributes if name not in {rhs} or name in lhs)
        left_rows = _project_rows(fragment.rows, left_attrs)
        right_rows = _project_rows(fragment.rows, right_attrs)
        left = _Fragment(left_attrs, left_rows, lhs)
        right = _Fragment(right_attrs, right_rows, _choose_key(right_attrs, projected))
        steps.append({
            "normal_form": "BCNF",
            "rule": "decompose on a nontrivial FD whose determinant is not a superkey",
            "determinant": list(lhs),
            "dependent": [rhs],
            "result_attributes": [list(left_attrs), list(right_attrs)],
            "lossless_basis": "binary FD decomposition with determinant -> extracted attribute",
        })
        split(left, depth + 1)
        split(right, depth + 1)
    for fragment in fragments:
        split(fragment)
    return result, steps


def _to_4nf(fragments, fds, mvds):
    if not mvds:
        return fragments, [{
            "normal_form": "4NF",
            "rule": "no multivalued dependencies were declared",
            "status": "not_certified_without_a_complete_MVD_declaration",
        }]
    steps = []
    current = list(fragments)
    for determinant, dependent in mvds:
        candidates = [fragment for fragment in current
                      if set(determinant) | set(dependent) <= set(fragment.attributes)]
        if not candidates:
            raise NormalizationError(
                f"MVD {list(determinant)} ->> {list(dependent)} no longer applies to one relation "
                "after the preceding decomposition"
            )
        fragment = candidates[0]
        attrs = set(fragment.attributes)
        complement = tuple(name for name in fragment.attributes
                           if name not in set(determinant) | set(dependent))
        if not complement:
            steps.append({"normal_form": "4NF", "rule": "trivial MVD", "status": "no_decomposition"})
            continue
        projected_fds = _project_fds(fragment.attributes, fds)
        if _closure(determinant, projected_fds) >= attrs:
            steps.append({
                "normal_form": "4NF", "rule": "MVD determinant is a superkey",
                "determinant": list(determinant), "status": "no_decomposition",
            })
            continue
        _validate_mvd_on_rows(fragment.rows, determinant, dependent, complement)
        left_attrs = _ordered_union(fragment.attributes, determinant, dependent)
        right_attrs = _ordered_union(fragment.attributes, determinant, complement)
        left = _Fragment(left_attrs, _project_rows(fragment.rows, left_attrs), left_attrs)
        right = _Fragment(right_attrs, _project_rows(fragment.rows, right_attrs), right_attrs)
        current.remove(fragment)
        current.extend((left, right))
        steps.append({
            "normal_form": "4NF",
            "rule": "decompose a nontrivial MVD whose determinant is not a superkey",
            "determinant": list(determinant), "dependent": list(dependent),
            "result_attributes": [list(left_attrs), list(right_attrs)],
            "lossless_basis": "conditional on the user-declared MVD, checked against this instance",
            "universal_validity_inferred_from_sample": False,
        })
    return current, steps


def _validate_mvd_on_rows(rows, determinant, dependent, complement):
    groups = {}
    for row in rows:
        if any(row.get(name) is None for name in determinant):
            raise NormalizationError(f"MVD determinant {list(determinant)} contains NULL values")
        key = _row_key(row, determinant)
        y = _row_key(row, dependent)
        z = _row_key(row, complement)
        groups.setdefault(key, {"y": set(), "z": set(), "pairs": set()})
        groups[key]["y"].add(y)
        groups[key]["z"].add(z)
        groups[key]["pairs"].add((y, z))
    for group in groups.values():
        expected = len(group["y"]) * len(group["z"])
        if len(group["pairs"]) != expected:
            raise NormalizationError(
                "The declared MVD is contradicted by this instance: not every dependent/complement "
                "combination is present for a determinant value"
            )


def _to_5nf(fragments, join_dependencies, source_attributes):
    if not join_dependencies:
        return fragments, [{
            "normal_form": "5NF",
            "rule": "no join dependencies were declared",
            "status": "not_certified_without_a_complete_JD_declaration",
        }]
    steps = []
    current = list(fragments)
    for index, rule in enumerate(join_dependencies, start=1):
        projections = rule.get("projections") if isinstance(rule, dict) else None
        if not isinstance(projections, list) or len(projections) < 2:
            raise NormalizationError(f"Join dependency {index} needs at least two attribute projections")
        projection_sets = [tuple(projection) for projection in projections]
        for projection in projection_sets:
            if not projection:
                raise NormalizationError(f"Join dependency {index} contains an empty projection")
            if len(set(projection)) != len(projection):
                raise NormalizationError(f"Join dependency {index} repeats an attribute")
        union = set().union(*(set(projection) for projection in projection_sets))
        if union != set(source_attributes):
            raise NormalizationError(
                f"Join dependency {index} projections must cover exactly the source relation attributes"
            )
        if any(set(projection) == set(source_attributes) for projection in projection_sets):
            raise NormalizationError(f"Join dependency {index} is trivial")
        candidates = [fragment for fragment in current
                      if set(source_attributes) <= set(fragment.attributes)]
        if not candidates:
            raise NormalizationError(
                f"Join dependency {index} cannot be applied after the preceding decomposition; "
                "no single relation contains its declared attributes"
            )
        fragment = candidates[0]
        _verify_declared_jd_instance(fragment, projection_sets, index)
        new_fragments = []
        for projection in projection_sets:
            attrs = tuple(name for name in fragment.attributes if name in set(projection))
            if set(attrs) != set(projection):
                raise NormalizationError(f"Join dependency {index} references an unknown column")
            new_fragments.append(_Fragment(attrs, _project_rows(fragment.rows, attrs), attrs))
        current.remove(fragment)
        current.extend(new_fragments)
        steps.append({
            "normal_form": "5NF",
            "rule": "decompose by an explicitly declared join dependency",
            "projections": [list(item) for item in projection_sets],
            "lossless_basis": "conditional on the user-declared join dependency",
            "instance_reconstruction_check": "passed",
            "universal_validity_inferred_from_sample": False,
        })
    return current, steps


def _verify_declared_jd_instance(fragment, projections, index):
    original = {_row_key(row, fragment.attributes) for row in fragment.rows}
    projected = [_project_rows(fragment.rows, projection) for projection in projections]
    joined = [dict(row) for row in projected[0]]
    joined_names = set(projections[0])
    for projection, projection_rows in zip(projections[1:], projected[1:]):
        shared = tuple(name for name in fragment.attributes if name in joined_names & set(projection))
        if any(row.get(name) is None for row in fragment.rows for name in shared):
            raise NormalizationError(
                f"Join dependency {index} uses NULL in shared columns; MySQL joins cannot "
                "reconstruct those rows reliably"
            )
        index_by_key = {}
        for row in projection_rows:
            key = _row_key(row, shared)
            index_by_key.setdefault(key, []).append(row)
        next_join = []
        for row in joined:
            key = _row_key(row, shared)
            for other in index_by_key.get(key, []):
                combined = dict(row)
                combined.update(other)
                next_join.append(combined)
                if len(next_join) > MAX_JOIN_ROWS:
                    raise NormalizationError(
                        f"Join dependency {index} reconstruction exceeds the {MAX_JOIN_ROWS:,}-row safety limit"
                    )
        joined = next_join
        joined_names.update(projection)
    reconstructed = {_row_key(row, fragment.attributes) for row in joined}
    if reconstructed != original:
        raise NormalizationError(
            f"Declared join dependency {index} does not reconstruct this input instance losslessly"
        )


def _verify_projection_reconstruction(attributes, original_rows, fragments):
    # A single unchanged relation reconstructs trivially.
    if len(fragments) <= 1:
        return "passed"
    projected = [fragment.rows for fragment in fragments]
    joined = [dict(row) for row in projected[0]]
    joined_attributes = set(fragments[0].attributes)
    for fragment in fragments[1:]:
        shared = tuple(name for name in attributes if name in joined_attributes and name in fragment.attributes)
        index_by_key = {}
        for row in fragment.rows:
            index_by_key.setdefault(_row_key(row, shared), []).append(row)
        next_join = []
        for row in joined:
            for other in index_by_key.get(_row_key(row, shared), []):
                combined = dict(row)
                combined.update(other)
                next_join.append(combined)
                if len(next_join) > MAX_JOIN_ROWS:
                    # The schema-level decomposition theorem remains the assurance; the
                    # finite-instance check is explicitly reported as unavailable.
                    return "not_run_row_limit"
        joined = next_join
        joined_attributes.update(fragment.attributes)
    expected = {_row_key(row, attributes) for row in original_rows}
    actual = {_row_key(row, attributes) for row in joined}
    if actual != expected:
        raise NormalizationError(
            "The decomposed projections do not reconstruct the original input rows; refusing to continue"
        )
    return "passed"


def _assign_fragment_names(fragments, base_name, source_key, target):
    def carries_key(fragment):
        return set(source_key) <= set(fragment.attributes) and set(source_key) <= set(fragment.key)

    preserved = next((index for index, fragment in enumerate(fragments) if carries_key(fragment)), None)
    if preserved is None:
        # Prefer the relation containing the original key, even when it also needs a surrogate.
        preserved = next((index for index, fragment in enumerate(fragments)
                          if set(source_key) <= set(fragment.attributes)), 0)
    output = []
    sequence = 1
    for index, fragment in enumerate(fragments):
        if index == preserved:
            fragment.name = base_name
        else:
            fragment.name = _fragment_name(base_name, target.lower(), sequence)
            sequence += 1
        output.append(fragment)
    return output


def _fragment_name(base, suffix, sequence):
    text = f"{base}__{suffix}_{sequence:02d}"
    if len(text) <= 64:
        return text
    from hashlib import sha1
    digest = sha1(text.encode("utf-8")).hexdigest()[:8]
    return text[:55] + "_" + digest


def _materialize_fragments(source_schema, fragments):
    by_column = {column.name: column for column in source_schema.columns}
    schemas = []
    data = {}
    for fragment in fragments:
        columns = [deepcopy(by_column[name]) for name in fragment.attributes]
        # Keep valid existing references/constraints on projections that retain them.
        table = TableSchema(name=fragment.name, columns=columns)
        table.primary_key = _select_pk(fragment, columns)
        for column in columns:
            column.is_primary_key = column.name in table.primary_key
            if column.is_primary_key:
                column.nullable = False
        table.candidate_keys = [tuple(fragment.key)] if fragment.key else []
        table.unique_constraints = [tuple(cols) for cols in source_schema.unique_constraints
                                    if set(cols) <= set(fragment.attributes)]
        table.check_constraints = [item for item in source_schema.check_constraints
                                   if item.column in fragment.attributes]
        table.indexes = [item for item in source_schema.indexes
                         if set(item.columns) <= set(fragment.attributes)]
        table.foreign_keys = [item for item in source_schema.foreign_keys
                              if set(item.columns) <= set(fragment.attributes)]
        fragment_data = {fragment.name: _project_rows(fragment.rows, fragment.attributes)}

        pk = table.primary_key
        if not pk or not _rows_have_key(fragment_data[fragment.name], pk):
            synthetic_name = _surrogate_name(fragment.name, set(fragment.attributes))
            synthetic = ColumnSchema(
                synthetic_name, SqlType.INTEGER, nullable=False, is_primary_key=True
            )
            table.columns.insert(0, synthetic)
            table.primary_key = (synthetic_name,)
            table.candidate_keys.append((synthetic_name,))
            for row_number, row in enumerate(fragment_data[fragment.name], start=1):
                row[synthetic_name] = row_number
        schemas.append(table)
        data.update(fragment_data)
    return schemas, data


def _select_pk(fragment, columns):
    names = {column.name for column in columns}
    if fragment.key and set(fragment.key) <= names and _rows_have_key(fragment.rows, fragment.key):
        return tuple(fragment.key)
    return ()


def _surrogate_name(table_name, existing):
    candidate = f"{table_name}_id"
    if len(candidate) > 64:
        candidate = candidate[:64]
    if candidate not in existing:
        return candidate
    for index in range(2, 1000):
        candidate = f"df_row_id_{index}"
        if candidate not in existing:
            return candidate
    raise NormalizationError("Could not generate a unique surrogate key column name")


def _add_inter_fragment_foreign_keys(schemas, table_data):
    for child in schemas:
        for parent in schemas:
            if parent is child:
                continue
            key = parent.get_primary_key_columns()
            if not key or not set(key) <= {column.name for column in child.columns}:
                continue
            if any(fk.columns == key and fk.referenced_table == parent.name for fk in child.foreign_keys):
                continue
            parent_rows = table_data[parent.name]
            child_rows = table_data[child.name]
            try:
                _validate_key(key, parent_rows, "fragment key")
            except NormalizationError:
                continue
            parent_values = {_row_key(row, key) for row in parent_rows}
            if any(any(row.get(name) is None for name in key) or _row_key(row, key) not in parent_values
                   for row in child_rows):
                continue
            child.foreign_keys.append(ForeignKeyConstraint(
                name=f"fk_{child.name}_{parent.name}",
                columns=tuple(key), referenced_table=parent.name,
                referenced_columns=tuple(key),
            ))
            for column in child.columns:
                if column.name in key:
                    column.is_foreign_key = True
                    column.references = f"{parent.name}({column.name})"
            break


def _rows_have_key(rows, key):
    if not key or any(any(row.get(name) is None for name in key) for row in rows):
        return False
    values = [_row_key(row, key) for row in rows]
    return len(set(values)) == len(values)


def _choose_key(attributes, fds):
    keys = _candidate_keys(attributes, _project_fds(attributes, fds))
    return keys[0] if keys else ()


def _check_dependency_preservation(fragments, fds):
    projected = []
    for fragment in fragments:
        projected.extend(_project_fds(fragment.attributes, fds))
    lost = []
    for lhs, rhs in fds:
        if rhs not in _closure(lhs, projected):
            lost.append({"determinant": list(lhs), "dependent": [rhs]})
    return {"preserved": not lost, "not_preserved": lost}


def _ordered_union(source_order, *groups):
    selected = set().union(*(set(group) for group in groups))
    return tuple(name for name in source_order if name in selected)


def _project_rows(rows, attributes):
    seen = set()
    result = []
    for row in rows:
        projected = {name: row.get(name) for name in attributes}
        key = _row_key(projected, attributes)
        if key not in seen:
            seen.add(key)
            result.append(projected)
    return result


def _has_duplicate_complete_rows(attributes, rows):
    keys = [_row_key(row, attributes) for row in rows]
    return len(set(keys)) != len(keys)


def _row_key(row, attributes):
    return tuple(_value_key(row.get(name)) for name in attributes)


def _value_key(value):
    if isinstance(value, dict):
        return ("dict", tuple(sorted((key, _value_key(item)) for key, item in value.items())))
    if isinstance(value, (list, tuple)):
        return ("list", tuple(_value_key(item) for item in value))
    try:
        hash(value)
    except TypeError:
        return (type(value).__name__, repr(value))
    return (type(value).__name__, value)
