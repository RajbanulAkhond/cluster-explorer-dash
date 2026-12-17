"""Lazy contribution/index acquisition with injected client and cache."""

import hashlib
import json
import math
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Condition
from cachetools import TTLCache, cached
from pymatgen.core import Composition
from .callbacks_utils import alias, flag, identifier, number, parse_tables, property_domains, scalar

def make_data_index(mp_client, cache, numeric_specs, project_key, logger):
    """Create helpers without fetching data or changing browser state."""
    def contribution_records(client):
        # paginate=True first downloads a second, ID-only index and then
        # re-queries those IDs. Page the public project directly instead.
        operation = client.contributions.queryContributions
        per_page = min(1500, operation.params["per_page"].param_spec["maximum"])
        fields = ["id", "identifier", "formula", "data", "tables", "last_modified"]

        def page(number):
            return operation(project=project_key, is_public=True, per_page=per_page,
                page=number, _fields=fields, _sort="+id",
                _request_options={"connect_timeout": 10, "timeout": 120}).result()

        first = page(1)
        total = first["total_count"]
        if not isinstance(total, int) or isinstance(total, bool) or not 0 < total <= 50000:
            raise ValueError("Project exceeds the reviewed in-memory search budget or is empty")
        count = math.ceil(total / per_page)
        with ThreadPoolExecutor(max_workers=4) as pool:
            pages = [first, *pool.map(page, range(2, count + 1))]
        records = []
        for index, answer in enumerate(pages):
            if answer["total_count"] != total or len(answer["data"]) != min(per_page, total - index * per_page):
                raise ValueError("Incomplete or changing contribution index")
            records.extend(answer["data"])
        if len({r["id"] for r in records}) != total or len({r["identifier"] for r in records}) != total:
            raise ValueError("Duplicate contribution index")
        for record in records:
            # Bravado decodes date-time fields; the old paginated client
            # left their ISO strings intact. Preserve provenance/fingerprints.
            if isinstance(record.get("last_modified"), datetime):
                record["last_modified"] = record["last_modified"].isoformat()
        return records


    def native_batch(batch, summary):
        native, errors = {}, 0
        fields = ["material_id", "formula_pretty", "deprecated", "band_gap", "energy_above_hull",
                  "formation_energy_per_atom", "total_magnetization", "symmetry"]
        wanted = {alias(mid) for mid in batch}
        try:
            # Keep the deprecated fallback and exact AlphaID association.
            for deprecated in [False, True]:
                missing = [mid for mid in batch if alias(mid) not in native]
                if not missing:
                    break
                docs = summary.search(material_ids=missing, deprecated=deprecated, fields=fields)
                for doc in docs:
                    key = alias(doc["material_id"])
                    if key not in wanted or key in native:
                        raise ValueError("Unexpected or duplicate native material alias")
                    native[key] = dict(doc)
        except Exception as error:
            errors = 1
            logger.warning("Native index batch unavailable: %s", type(error).__name__)
        return native, errors


    @cache.memoize(timeout=1800)
    @cached(TTLCache(maxsize=1, ttl=1800), condition=Condition())
    def data_index():
        started = time.perf_counter()
        timings = {}
        rester = mp_client()
        client = rester.contribs
        timings["client"] = round(time.perf_counter() - started, 3)
        stage = time.perf_counter()
        records = contribution_records(client)
        timings["contributions"] = round(time.perf_counter() - stage, 3)
        table_ids = [t["id"] for r in records for t in r["tables"] if t["name"] in {"clusters", "clusterPointGroups"}]
        if len(set(table_ids)) != len(table_ids):
            raise ValueError("A child table is associated with multiple contributions")

        def table_batch(ids):
            result, page = [], 1
            while True:
                answer = client.tables.queryTables(
                    id__in=ids, per_page=100, page=page, data_per_page=1000, _fields=["_all"],
                    _request_options={"connect_timeout": 10, "timeout": 120},
                ).result()
                result.extend(answer["data"])
                if not answer.get("has_more"):
                    break
                page += 1
                if page > 100:
                    raise ValueError("Excessive table pagination")
            if {r["id"] for r in result} != set(ids) or len(result) != len(ids):
                raise ValueError("Incomplete table batch")
            for row in result:
                if len(row["data"]) != row["total_data_rows"]:
                    frame = client.get_table(row["id"])
                    if frame.attrs.get("md5") != row["md5"] or frame.attrs.get("name") != row["name"]:
                        raise ValueError("Source table changed during pagination")
                    row["data"] = frame.astype(object).where(frame.notna(), None).values.tolist()
                    row["columns"] = list(frame.columns)
                    row["index"] = list(frame.index)
            return result

        batches = [table_ids[i:i + 100] for i in range(0, len(table_ids), 100)]
        ids = [r["identifier"] for r in records]
        native_batches = [ids[i:i + 400] for i in range(0, len(ids), 400)]
        # Material endpoints are lazily constructed; initialize once before
        # the workers read them. Network I/O shares one four-worker budget.
        summary = rester.materials.summary
        stage = time.perf_counter()
        table_futures, native_futures = [], []
        with ThreadPoolExecutor(max_workers=4) as pool:
            # Interleave both kinds so neither waits for the other to finish.
            for index in range(max(len(batches), len(native_batches))):
                if index < len(native_batches):
                    native_futures.append(pool.submit(native_batch, native_batches[index], summary))
                if index < len(batches):
                    table_futures.append(pool.submit(table_batch, batches[index]))
            tables = {table["id"]: table for future in table_futures for table in future.result()}
            native, native_errors = {}, 0
            for future in native_futures:
                docs, errors = future.result()
                native_errors += errors
                for key, doc in docs.items():
                    if key in native:
                        raise ValueError("Duplicate native material alias")
                    native[key] = doc
        timings["tablesAndNative"] = round(time.perf_counter() - stage, 3)
        stage = time.perf_counter()
        rows = []
        for record in records:
            mid = identifier(record["identifier"])
            data, child = record["data"], parse_tables(record, tables)
            doc = native.get(alias(mid), {})
            formula = doc.get("formula_pretty") or record.get("formula") or mid
            composition = sorted(str(e) for e in Composition(formula).elements)
            clusters, groups = child["clusters"], child["clusterPointGroups"]
            isolated = (False if any(c["isExtended"] is True or c["isShared"] is True for c in clusters)
                        else True if all(c["isExtended"] is False and c["isShared"] is False for c in clusters) else None)
            flat = data.get("flatBand") or {}
            row = {
                "id": record["id"], "identifier": mid, "formula": formula, "nativeIdentifier": str(doc.get("material_id", mid)),
                "compoundSystem": data["compoundSystem"], "numberOfClusters": int(number(data["numberOfClusters"])),
                "clusterLatticeSpaceGroup": data["clusterLatticeSpaceGroup"],
                "predictedDimensionality": data["predictedDimensionality"],
                "minimumAverageDistance": number(data["minimumAverageDistance"]),
                "hasFlatData": bool(flat), "hasBatteryData": flag(data.get("hasBatteryData")),
                "isPolar": flag(data.get("isPolar")), "isPiezoelectric": flag(data.get("isPiezoelectric")),
                "isEnantiomorphic": flag(data.get("isEnantiomorphic")), "allIsolated": isolated,
                "elements": composition, "clusters": clusters, "clusterPointGroups": groups,
                "clusterSizes": ",".join(str(v) for v in sorted({c["size"] for c in clusters})),
                "smallestClusterSize": min(c["size"] for c in clusters),
                "pointGroups": ",".join(sorted({g["symbol"] for g in groups})),
                "flatBand": {k: scalar(v) for k, v in flat.items()},
                "deprecated": doc.get("deprecated"), "nativeAvailable": bool(doc),
                "nativeSymmetry": doc.get("symmetry"), "lastModified": str(record.get("last_modified", "")),
                "tableChecksums": {t["name"]: t["md5"] for t in record["tables"]},
                "highlightingUnavailableReason": scalar(data.get("highlightingUnavailableReason")),
                "coreStructureId": scalar(data.get("coreStructureId")),
                "membershipTable": next((t for t in record["tables"] if t["name"] == "clusterMemberships"), None),
            }
            for key in ["band_gap", "energy_above_hull", "formation_energy_per_atom", "total_magnetization"]:
                row[key] = number(doc.get(key))
            rows.append(row)
        rows.sort(key=lambda row: row["identifier"])
        revision = hashlib.sha256(json.dumps(rows, sort_keys=True, default=str).encode()).hexdigest()
        timings["projection"] = round(time.perf_counter() - stage, 3)
        return {"rows": tuple(rows), "revision": revision, "builtAt": datetime.now(timezone.utc).isoformat(),
                "nativeKnown": sum(r["nativeAvailable"] for r in rows), "nativeErrors": native_errors,
                "stageSeconds": timings,
                "rangeDomains": property_domains(rows, numeric_specs),
                "coldSeconds": round(time.perf_counter() - started, 3)}


    return data_index
