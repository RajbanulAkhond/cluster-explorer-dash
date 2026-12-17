"""Lazy battery data services."""

import copy
import math
from threading import Condition
from types import SimpleNamespace
from cachetools import TTLCache, cached
from .callbacks_utils import alias, identifier, number

def make_battery_services(mp_client, cache, material_payload, data_index, logger):
    """Create lazy helpers with explicit dependencies."""
    battery_fields = ["material_ids", "battery_formula", "average_voltage", "capacity_grav", "working_ion", "thermo_type"]

    def battery_row(doc, kind):
        # Retain distinct electrode models/working ions, not just one
        # arbitrary value for a material. Quantities remain native MP data.
        return {"type": kind, "battery_formula": str(doc.get("battery_formula") or "Unknown"),
                "working_ion": str(doc.get("working_ion") or "Unknown"),
                "thermo_type": str(doc.get("thermo_type") or "Unknown"),
                "average_voltage": number(doc.get("average_voltage")),
                "capacity_grav": number(doc.get("capacity_grav"))}


    @cache.memoize(timeout=900)
    @cached(TTLCache(maxsize=32, ttl=900), condition=Condition())
    def insertion_battery_rows(mid):
        row = material_payload(mid)["row"]
        route = mp_client().materials.insertion_electrodes
        docs = route.search(formula=row["formula"], fields=battery_fields, chunk_size=100, num_chunks=5)
        if len(docs) >= 500:
            raise ValueError("Insertion lookup exceeds its bounded result limit")
        return [battery_row(doc, "Insertion") for doc in docs
                if any(alias(str(value)) == alias(mid) for value in (doc.get("material_ids") or []))]


    @cache.memoize(timeout=900)
    @cached(TTLCache(maxsize=1, ttl=900), condition=Condition())
    def conversion_battery_index(revision):
        projection = data_index()
        if projection["revision"] != revision:
            raise ValueError("Contribution index changed during battery lookup")
        wanted = {alias(row["identifier"]) for row in projection["rows"]}
        route = mp_client().materials.conversion_electrodes
        total = route.count()
        if not isinstance(total, int) or not 0 <= total <= 50000:
            raise ValueError("Conversion collection exceeds its reviewed lookup budget")
        if not total:
            return {}
        # Conversion formula/material filters are not supported by this
        # client. Read the slim collection once, with explicit bounded REST
        # pagination. num_chunks must not be None: that switches this client
        # to a full S3/Delta download and potentially writes a local dataset.
        docs = route.search(fields=battery_fields, chunk_size=1000, num_chunks=math.ceil(total / 1000))
        if len(docs) != total or route.count() != total:
            raise ValueError("Incomplete or changing conversion collection")
        result = {}
        for doc in docs:
            matches = {alias(str(value)) for value in (doc.get("material_ids") or [])} & wanted
            if matches:
                row = battery_row(doc, "Conversion")
                for key in matches:
                    result.setdefault(key, []).append(row)
        return result


    def battery_payload(mid):
        identifier(mid)
        projection = data_index()
        if not any(row["identifier"] == mid for row in projection["rows"]):
            raise ValueError("Material is not in the public contributed dataset")
        rows, warnings = [], []
        for kind, fetch in [
            ("Insertion", lambda: insertion_battery_rows(mid)),
            ("Conversion", lambda: conversion_battery_index(projection["revision"]).get(alias(mid), [])),
        ]:
            try:
                rows.extend(copy.deepcopy(fetch()))
            except Exception as error:
                logger.warning("%s battery lookup unavailable: %s", kind, type(error).__name__)
                warnings.append(f"{kind} battery data could not be fully retrieved; the results below may be incomplete.")
        # Failed requests are not cached as empty/no-battery results. The
        # successful per-route caches remain reusable across selections.
        return {"rows": rows, "warnings": warnings}


    return SimpleNamespace(battery_row=battery_row, insertion_battery_rows=insertion_battery_rows, conversion_battery_index=conversion_battery_index, battery_payload=battery_payload)
