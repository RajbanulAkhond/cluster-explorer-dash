import math
import re

import pandas as pd
from dash import html

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pymatgen.core import Element
from emmet.core.mpid import AlphaID

from .setup_utils import (
    scientific_tokens
)


class ClusterRow(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    materialId: str
    symbol: str | None = Field(default=None, min_length=1, max_length=16)
    size: int = Field(ge=2, le=4096)
    averageDistance: float = Field(gt=0)
    elements: str
    isExtended: bool | None = None
    isShared: bool | None = None

    @field_validator("symbol", mode="before")
    @classmethod
    def normalize_empty_symbol(cls, value):
        """Normalize blank strings and pandas missing scalars on table readback."""
        if pd.api.types.is_scalar(value) and pd.isna(value):
            return None
        return None if isinstance(value, str) and value == "" else value

class PointGroupRow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    materialId: str
    label: str = Field(min_length=1, max_length=64)
    symbol: str = Field(min_length=1, max_length=32)

def scalar(value):
    return value.get("value") if isinstance(value, dict) and "value" in value else value

def number(value):
    value = scalar(value)
    if value is None or isinstance(value, bool):
        return None
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Nonfinite scientific value")
    return result

def flag(value):
    value = scalar(value)
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.casefold() in {"yes", "true", "y", "no", "false", "n"}:
        return value.casefold() in {"yes", "true", "y"}
    raise ValueError("Invalid boolean data flag")

def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"mp-(?:\d{1,12}|[a-z]{1,16})", value):
        raise ValueError("Invalid material identifier")
    return value

def alias(value):
    return str(AlphaID(identifier(str(value)), padlen=8))

def display(value):
    if isinstance(value, dict):
        return value.get("display", str(scalar(value)))
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, float):
        return f"{value:.6g}"
    return "Unknown" if value is None else str(value)

def icsd_links(native):
    database_ids = (native or {}).get("database_IDs") or {}
    values = database_ids.get("icsd", []) if isinstance(database_ids, dict) else []
    if not isinstance(values, (list, tuple)):
        return []
    links, seen = [], set()
    for value in values:
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            continue
        match = re.fullmatch(r"(?:icsd-)?([0-9]{1,12})", str(value).strip(), re.IGNORECASE)
        if not match:
            continue
        number = str(int(match[1]))
        if number == "0" or number in seen:
            continue
        seen.add(number)
        links.append(html.A(f"ICSD {number}",
            href=f"https://www.ccdc.cam.ac.uk/structures/Search?Ccdcid=%20{number}&DatabaseToSearch=Published",
            target="_blank", rel="noopener noreferrer"))
    return links

def availability_note(projection, rows):
    missing_native = len(projection["rows"]) - projection["nativeKnown"]
    missing_hull = sum(row["energy_above_hull"] is None for row in rows)
    notes = []
    if missing_native:
        notes.append(f"MP properties unavailable for {missing_native:,} material{'s' if missing_native != 1 else ''} overall.")
    if missing_hull:
        notes.append(f"Hull unavailable for {missing_hull:,} current match{'es' if missing_hull != 1 else ''}.")
    return " ".join(notes)

def property_domains(rows, numeric_specs):
    domains = {}
    for key, _, column in numeric_specs:
        known = [number(row.get(column)) for row in rows if row.get(column) is not None]
        if not known:
            domains[key] = {"min": 0, "max": 1, "step": .001, "available": False}
            continue
        low, high = min(known), max(known)
        if low == high:
            low, high = low - .5, high + .5
        step = 10 ** math.floor(math.log10((high - low) / 1000))
        digits = max(0, -int(math.floor(math.log10(step))))
        domains[key] = {"min": round(math.floor(low / step) * step, digits),
                        "max": round(math.ceil(high / step) * step, digits),
                        "step": step, "available": True}
    return domains

def slider_settings(filters, domains, numeric_specs):
    values, properties, context = [], [], {}
    superscript = str.maketrans("0123456789+-−", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻")

    def label(value):
        return "".join(token["text"].translate(superscript) if token["script"] == "sup" else token["text"]
                        for token in scientific_tokens(f"{value:.4g}", "number"))

    for key, _, _ in numeric_specs:
        domain = domains.get(key, {"min": 0, "max": 1, "step": .001, "available": False})
        bounds = [filters[key + "Min"], filters[key + "Max"]]
        # Expand for existing links rather than silently clamp a range.
        low = min([domain["min"]] + [value for value in bounds if value is not None])
        high = max([domain["max"]] + [value for value in bounds if value is not None])
        selected = [low if bounds[0] is None else bounds[0], high if bounds[1] is None else bounds[1]]
        marks = {low: label(low), high: label(high)} if domain["available"] else {low: "Unavailable"}
        values.append(selected)
        properties.extend([low, high, domain["step"], marks, not domain["available"]])
        # Per-browser restoration state preserves exact legacy bounds,
        # including explicit endpoint bounds and out-of-domain links.
        context[key] = {"limits": [low, high], "value": selected, "bounds": bounds}
    return values, properties, context

def elements(state):
    values = (state or {}).get("enabledElements", [])
    if not isinstance(values, list) or len(values) > 8:
        raise ValueError("Invalid element selection")
    return sorted({str(Element(symbol)) for symbol in values})

def parse_tables(record, tables_by_id):
    parsed = {}
    metadata = record.get("tables", [])
    names = [t["name"] for t in metadata]
    if len(names) != len(set(names)) or not {"clusters", "clusterPointGroups"} <= set(names) or set(names) - {"clusters", "clusterPointGroups", "clusterMemberships"}:
        raise ValueError("Expected both named contribution tables")
    for meta in metadata:
        if meta["name"] == "clusterMemberships":
            continue  # Viewer-only: do not bulk-load or render this table.
        raw = tables_by_id[meta["id"]]
        if raw["md5"] != meta["md5"] or raw["name"] != meta["name"]:
            raise ValueError("Table checksum or name mismatch")
        columns, data = raw["columns"], raw["data"]
        if len(data) != meta["total_data_rows"] or any(len(row) != len(columns) for row in data):
            raise ValueError("Incomplete table")
        if list(map(str, raw["index"])) != [str(i) for i in range(len(data))]:
            raise ValueError("Source table row positions changed")
        rows = []
        for values in data:
            row = dict(zip(columns, values))
            if row.get("materialId") != record["identifier"]:
                raise ValueError("Cross-material table association")
            if meta["name"] == "clusters":
                row["size"] = number(row["size"])
                row["averageDistance"] = number(row["averageDistance"])
                for key in ("isExtended", "isShared"):
                    row[key] = flag(row[key])
                row = ClusterRow.model_validate(row).model_dump()
                symbols = row["elements"].split(",")
                if len(symbols) != row["size"] or any(str(Element(s)) != s for s in symbols):
                    raise ValueError("Cluster elements/size mismatch")
                if row["isExtended"] is True and row["isShared"] is True:
                    raise ValueError("Conflicting connectivity flags")
            else:
                row = PointGroupRow.model_validate(row).model_dump()
            rows.append(row)
        parsed[meta["name"]] = rows
    clusters = parsed["clusters"]
    if len(clusters) != number(record["data"]["numberOfClusters"]):
        raise ValueError("Cluster count mismatch")
    if not math.isclose(min(c["averageDistance"] for c in clusters),
                        number(record["data"]["minimumAverageDistance"]), abs_tol=1e-6, rel_tol=1e-9):
        raise ValueError("Minimum distance mismatch")
    labels = [g["label"] for g in parsed["clusterPointGroups"]]
    if not labels or len(set(labels)) != len(labels) or len(labels) > len(clusters):
        raise ValueError("Invalid unique cluster-type labels")
    return parsed
