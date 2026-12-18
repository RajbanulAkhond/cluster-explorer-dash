"""Search normalization, matching and saved-link handling."""

import dash
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode
from pymatgen.core import Element
from .callbacks_utils import alias, elements, identifier, number


def make_search(data_index, numeric_specs, choice_specs):
    """Create helpers without fetching data or changing browser state."""
    control_keys = (
        ["query", "searchMode", "availability", "dimension", "sort", "direction"]
        + [k for k, _ in choice_specs]
        + [key + bound for key, _, _ in numeric_specs for bound in ["Min", "Max"]]
    )

    def normalize(raw):
        if not isinstance(raw, dict):
            raise ValueError("Invalid filter state")
        result = {
            key: raw.get(key, default)
            for key, default in {
                "query": "",
                "searchMode": "all",
                "availability": "all",
                "dimension": [],
                "sort": "identifier",
                "direction": "asc",
                **{k: "all" for k, _ in choice_specs},
                **{
                    key + bound: None
                    for key, _, _ in numeric_specs
                    for bound in ["Min", "Max"]
                },
            }.items()
        }
        if not isinstance(result["query"], str) or len(result["query"]) > 120:
            raise ValueError("Search is limited to 120 characters")
        result["query"] = result["query"].strip()
        selected = raw.get("elements", [])
        result["elements"] = elements({"enabledElements": selected})
        if result["searchMode"] not in {"all", "formula", "identifier", "chemical"}:
            raise ValueError("Invalid search mode")
        if result["availability"] not in {"all", "flat", "battery", "both"}:
            raise ValueError("Invalid additional-data filter")
        dims = result["dimension"]
        if dims in (None, "all"):
            dims = []
        if (
            not isinstance(dims, list)
            or len(dims) > 4
            or any(d not in {"0D", "1D", "2D", "3D"} for d in dims)
        ):
            raise ValueError("Invalid dimensionalities")
        result["dimension"] = sorted(set(dims))
        if result["sort"] not in {
            "identifier",
            "formula",
            "numberOfClusters",
            "smallestClusterSize",
            "band_gap",
            "energy_above_hull",
            "minimumAverageDistance",
        } or result["direction"] not in {"asc", "desc"}:
            raise ValueError("Invalid sort")
        for key, _ in choice_specs:
            if not isinstance(result[key], str) or len(result[key]) > 64:
                raise ValueError("Invalid categorical filter")
        for key in ["polar", "piezoelectric", "enantiomorphic"]:
            if result[key] not in {"all", "true", "false", "unknown"}:
                raise ValueError("Invalid three-state boolean filter")
        if result["connectivity"] not in {"all", "isolated", "extended", "shared"}:
            raise ValueError("Invalid connectivity")
        if result["size"] != "all":
            value = number(result["size"])
            if value is None or value != int(value) or not 2 <= value <= 4096:
                raise ValueError("Cluster size must be an integer")
            result["size"] = str(int(value))
        for key, _, _ in numeric_specs:
            for bound in ["Min", "Max"]:
                value = result[key + bound]
                value = None if value in ("", None) else number(value)
                if value is not None and abs(value) > 1e6:
                    raise ValueError("Numeric range outside supported bounds")
                result[key + bound] = value
            if (
                result[key + "Min"] is not None
                and result[key + "Max"] is not None
                and result[key + "Min"] > result[key + "Max"]
            ):
                raise ValueError("Minimum must not exceed maximum")
        return result

    def boolean_match(value, expected):
        return (
            expected == "all"
            or (expected == "unknown" and value is None)
            or (expected == "true" and value is True)
            or (expected == "false" and value is False)
        )

    def in_range(value, low, high):
        return (low is None and high is None) or (
            value is not None
            and (low is None or value >= low)
            and (high is None or value <= high)
        )

    def text_rows(query, mode):
        """The text search always starts from the complete contributed index."""
        rows = data_index()["rows"]
        query = (query or "").strip().casefold()
        if not query:
            return list(rows)
        if mode in {"all", "identifier"}:
            try:
                key = alias(query)
                exact = [row for row in rows if alias(row["identifier"]) == key]
                if exact:
                    return exact
            except ValueError:
                pass
        if mode == "chemical":
            try:
                wanted = {
                    str(Element(symbol.strip())) for symbol in query.title().split("-")
                }
            except ValueError:
                return []
            return [row for row in rows if wanted == set(row["elements"])]
        columns = (
            [mode]
            if mode in {"formula", "identifier"}
            else [
                "identifier",
                "nativeIdentifier",
                "formula",
                "compoundSystem",
                "clusterLatticeSpaceGroup",
                "pointGroups",
            ]
        )
        if mode == "identifier":
            columns.append("nativeIdentifier")
        return [
            row
            for row in rows
            if any(query in str(row[column]).casefold() for column in columns)
        ]

    def text_elements(query, mode):
        if not (query or "").strip():
            return []
        rows = text_rows(query, mode)
        # An intersection, not a union or guessed formula parse: every text
        # match already contains these elements, so auto-selection is neutral.
        common = (
            set.intersection(*(set(row["elements"]) for row in rows)) if rows else set()
        )
        return sorted(common) if len(common) <= 8 else []

    def matches(row, filters):
        if not set(filters["elements"]).issubset(row["elements"]):
            return False
        if filters["availability"] in {"flat", "both"} and not row["hasFlatData"]:
            return False
        if (
            filters["availability"] in {"battery", "both"}
            and row["hasBatteryData"] is not True
        ):
            return False
        if (
            filters["dimension"]
            and row["predictedDimensionality"] not in filters["dimension"]
        ):
            return False
        if (
            filters["spaceGroup"] != "all"
            and row["clusterLatticeSpaceGroup"] != filters["spaceGroup"]
        ):
            return False
        if filters["pointGroup"] != "all" and filters["pointGroup"] not in {
            g["symbol"] for g in row["clusterPointGroups"]
        }:
            return False
        for key, column in [
            ("polar", "isPolar"),
            ("piezoelectric", "isPiezoelectric"),
            ("enantiomorphic", "isEnantiomorphic"),
        ]:
            if not boolean_match(row[column], filters[key]):
                return False
        for key, _, column in numeric_specs:
            if not in_range(row[column], filters[key + "Min"], filters[key + "Max"]):
                return False
        for cluster in row["clusters"]:
            if filters["size"] != "all" and cluster["size"] != int(filters["size"]):
                continue
            connectivity = filters["connectivity"]
            if connectivity == "isolated" and not (
                cluster["isExtended"] is False and cluster["isShared"] is False
            ):
                continue
            if connectivity == "extended" and cluster["isExtended"] is not True:
                continue
            if connectivity == "shared" and cluster["isShared"] is not True:
                continue
            return True
        return False

    def matching_rows(filters):
        filters = normalize(filters)
        rows = [
            row
            for row in text_rows(filters["query"], filters["searchMode"])
            if matches(row, filters)
        ]
        sort_key, reverse = (
            filters.get("sort", "identifier"),
            filters.get("direction") == "desc",
        )
        known = [r for r in rows if r[sort_key] is not None]
        unknown = [r for r in rows if r[sort_key] is None]
        return sorted(
            known, key=lambda r: (r[sort_key], r["identifier"]), reverse=reverse
        ) + sorted(unknown, key=lambda r: r["identifier"])

    def url_state(url_hash):
        if len(url_hash or "") > 8192:
            raise ValueError("Search link is too long")
        params = parse_qs((url_hash or "").lstrip("#"), max_num_fields=80)
        selected = identifier(params.get("material", ["mp-1003545"])[0])
        if params.get("v", ["1"])[0] != "1":
            raise ValueError("Unsupported search-link version")
        raw = {key: params[key][0] for key in control_keys if key in params}
        raw["elements"] = (
            params.get("elements", [""])[0].split(",")
            if params.get("elements", [""])[0]
            else []
        )
        raw["dimension"] = (
            params.get("dimension", [""])[0].split(",")
            if params.get("dimension", [""])[0]
            else []
        )
        return normalize(raw), selected

    def retired_filter_warning(url_hash):
        params = parse_qs((url_hash or "").lstrip("#"), max_num_fields=80)
        if any(
            any(value != "all" for value in params.get(key, []))
            for key in [
                "pair",
                "isolated",
                "flatElement",
                "flatDecay",
                "countMin",
                "countMax",
                "minimumMin",
                "minimumMax",
                "distanceMin",
                "distanceMax",
                "flatCountMin",
                "flatCountMax",
            ]
        ):
            return "Some filters in this saved search are no longer available and were cleared."
        return ""

    def share_url(filters, selected=None):
        params = {"v": "1"}
        defaults = normalize({})
        for key, value in filters.items():
            if value != defaults.get(key) and value is not None:
                params[key] = ",".join(value) if isinstance(value, list) else value
        if selected:
            params["material"] = identifier(selected)
        return dash.get_relative_path("/") + "#" + urlencode(params)

    def active_criteria(filters):
        """Describe the exact normalized criteria used for results and saved links."""
        items = []

        def add(key, label, value, category="filter", kind="text", group=None):
            items.append(
                dict(
                    key=key,
                    label=label,
                    value=value,
                    category=category,
                    kind=kind,
                    group=group or key,
                )
            )

        if filters["query"]:
            label = {
                "all": "Search",
                "formula": "Formula",
                "identifier": "MP ID",
                "chemical": "Chemical system",
            }[filters["searchMode"]]
            add(
                "query",
                label,
                filters["query"],
                "search",
                "formula" if filters["searchMode"] == "formula" else "text",
            )
        for symbol in filters["elements"]:
            add("element:" + symbol, "Element", symbol, "search", group="elements")
        availability = {
            "flat": "Flat-band materials",
            "battery": "Battery materials",
            "both": "Flat bands + battery",
        }
        if filters["availability"] != "all":
            add(
                "availability", "Additional data", availability[filters["availability"]]
            )
        for dim in filters["dimension"]:
            add("dimension:" + dim, "Sub-lattice dimension", dim, group="dimension")
        for key, label in choice_specs:
            value = filters[key]
            if value == "all":
                continue
            kind = (
                "point_group"
                if key == "pointGroup"
                else "space_group" if key == "spaceGroup" else "text"
            )
            if key in {"polar", "piezoelectric", "enantiomorphic"}:
                value = {"true": "Yes", "false": "No", "unknown": "Unknown"}[value]
            add(key, label, value, kind=kind)
        for key, label, _ in numeric_specs:
            low, high = filters[key + "Min"], filters[key + "Max"]
            if low is None and high is None:
                continue
            value = (
                f"≤ {high:.6g}"
                if low is None
                else f"≥ {low:.6g}" if high is None else f"{low:.6g} – {high:.6g}"
            )
            add("range:" + key, label, value, group=key)
        return items

    def clear_criterion(filters, key):
        """Clear only the selected criterion; retain unrelated search/filter state."""
        result = dict(filters)
        if key == "query":
            result.update(query="", searchMode="all")
        elif key.startswith("element:"):
            result["elements"] = [
                e for e in result["elements"] if e != key.split(":", 1)[1]
            ]
        elif key.startswith("dimension:"):
            result["dimension"] = [
                d for d in result["dimension"] if d != key.split(":", 1)[1]
            ]
        elif key.startswith("range:") and key.split(":", 1)[1] in {
            k for k, _, _ in numeric_specs
        }:
            name = key.split(":", 1)[1]
            result[name + "Min"] = result[name + "Max"] = None
        elif key in {"availability", *[k for k, _ in choice_specs]}:
            result[key] = "all"
        elif key == "all-filters":
            result = {
                k: filters[k]
                for k in ("query", "searchMode", "elements", "sort", "direction")
            }
        else:
            raise ValueError("Unknown criterion")
        return normalize(result)

    return SimpleNamespace(
        active_criteria=active_criteria,
        clear_criterion=clear_criterion,
        normalize=normalize,
        boolean_match=boolean_match,
        in_range=in_range,
        text_rows=text_rows,
        text_elements=text_elements,
        matches=matches,
        matching_rows=matching_rows,
        url_state=url_state,
        retired_filter_warning=retired_filter_warning,
        share_url=share_url,
    )
