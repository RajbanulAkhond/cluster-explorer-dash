"""Pinned structures and cluster memberships for a selected material."""

import copy
import json
import math
import re
from collections import Counter
from pathlib import Path
from threading import Condition
from types import SimpleNamespace
from cachetools import TTLCache, cached
from emmet.core.mpid import AlphaID
from pymatgen.core import Structure
from pymatgen.core.graphs import StructureGraph
from pymatgen.core.local_env import JmolNN
from .callbacks_utils import ClusterRow, PointGroupRow, alias, identifier, number, scalar

def make_material_services(mp_client, cache, data_index, highlight_directory, project_key, logger):
    """Create helpers without fetching data or changing browser state."""
    @cache.memoize(timeout=1800)
    @cached(TTLCache(maxsize=32, ttl=1800), condition=Condition())
    def material_payload(mid):
        identifier(mid)
        projection = data_index()
        row = next((r for r in projection["rows"] if r["identifier"] == mid), None)
        if row is None:
            raise ValueError("Material is not in the public contributed dataset")
        native, notice = None, ""
        pinned_id, reference, reference_error = None, None, ""
        authoritative = any(row.get(k) is not None for k in ("coreStructureId", "highlightingUnavailableReason", "membershipTable"))
        try:
            binding = row if authoritative else local_highlight_record(mid) if highlight_directory else {}
            if binding and not authoritative:
                # Preview the new column only when all existing source values agree.
                old_rows = [{k:v for k,v in r.items() if k != "symbol"} for r in row["clusters"]]
                new_rows = [{k:v for k,v in r.items() if k != "symbol"} for r in binding["clusters"]]
                if old_rows != new_rows or row["clusterPointGroups"] != binding["clusterPointGroups"]:
                    raise ValueError("Local preview source tables differ")
                row = {**row, "clusters": binding["clusters"],
                       "highlightingUnavailableReason": binding["highlightingUnavailableReason"],
                       "_localHighlightingPreview": True}
            if binding.get("coreStructureId") is not None:
                pinned_id = core_structure_id(binding["coreStructureId"])
                reference = pinned_structure(pinned_id)
            elif binding.get("membershipTable") is not None or binding.get("clusterMemberships"):
                reference_error = "Pinned structure reference is missing; no Summary substitution is used."
        except (FileNotFoundError, ValueError):
            reference_error = "Pinned structure could not be validated; no Summary substitution is used."
        except Exception:
            reference_error = "Pinned structure could not be retrieved; no Summary substitution is used."
        try:
            rester = mp_client()
            for deprecated in [False, True]:
                fields = ["material_id", "formula_pretty", "deprecated", "band_gap", "energy_above_hull",
                          "formation_energy_per_atom", "total_magnetization", "symmetry", "database_IDs"]
                if pinned_id is None and not reference_error:
                    fields.append("structure")
                docs = rester.materials.summary.search(material_ids=[mid], deprecated=deprecated, fields=fields)
                if docs:
                    if len(docs) != 1 or alias(docs[0]["material_id"]) != alias(mid):
                        raise ValueError("Ambiguous material association")
                    native = dict(docs[0])
                    structure = native.get("structure")
                    if isinstance(structure, Structure):
                        native["structure"] = structure.as_dict()
                    if native.get("deprecated"):
                        notice = "Deprecated MP record. The original contribution identifier is retained; native MP may return an encoded alias."
                    break
        except Exception as error:
            logger.warning("Native material read failed: %s", type(error).__name__)
            notice = "Current MP properties could not be retrieved. Contributed results remain accessible."
        if pinned_id is None and not reference_error:
            reference = (native or {}).get("structure")
        row = {**row, "coreStructureId": pinned_id}
        source = None if reference_error else "materials.tasks" if pinned_id else "materials.summary"
        if pinned_id:
            notice = (notice + " " if notice else "") + f"Reference structure: {pinned_id}."
        if reference_error:
            notice = reference_error
            reference = None
        return {"identifier": mid, "row": copy.deepcopy(row), "native": native, "notice": notice,
                "coreStructureId": pinned_id, "referenceStructure": reference,
                "structureSource": source, "structureError": reference_error,
                "revision": projection["revision"], "builtAt": projection["builtAt"]}


    def core_structure_id(value):
        value = scalar(value)
        if not isinstance(value, str) or not re.fullmatch(r"mp-(?:[0-9]{1,12}|[a-z]{1,16})", value):
            raise ValueError("Invalid Core structure task ID")
        return value


    def core_task_key(value):
        value = scalar(value)
        if not isinstance(value, str) or not re.fullmatch(r"(?:mp-)?(?:[0-9]{1,12}|[a-z]{1,16})", value):
            raise ValueError("Invalid task response identifier")
        return str(AlphaID(value.split("-")[-1], padlen=8))


    @cached(TTLCache(maxsize=32, ttl=900), condition=Condition())
    def pinned_structure(core_id):
        docs = mp_client().materials.tasks.search(
            task_ids=[core_structure_id(core_id)],
            fields=["task_id", "structure", "output.outcar.magnetization"], num_chunks=1, chunk_size=10)
        if len(docs) != 1 or core_task_key(docs[0]["task_id"]) != core_task_key(core_id):
            raise ValueError("Missing or ambiguous pinned task")
        raw = docs[0].get("structure")
        structure = raw.copy() if isinstance(raw, Structure) else Structure.from_dict(raw)
        if not 0 < len(structure) <= 2000:
            raise ValueError("Pinned structure exceeds the site budget")
        # Core task geometry can omit site properties. Read moments only
        # from this same task, indexed in its output structure order.
        output = docs[0].get("output") or {}
        moments = (output.get("outcar") or {}).get("magnetization")
        if "magmom" not in structure.site_properties and isinstance(moments, list) and len(moments) == len(structure):
            values = [entry.get("tot") if isinstance(entry, dict) else None for entry in moments]
            if all(type(value) in (int, float) and math.isfinite(value) for value in values):
                structure.add_site_property("magmom", values)
        return structure.as_dict()


    def normalize_memberships(rows, mid):
        if not isinstance(rows, list) or not 0 < len(rows) <= 512:
            raise ValueError("Missing or oversized memberships")
        groups, seen = [], set()
        columns = {"materialId", "clusterIndex", "memberIndex", "siteIndex", "imageA", "imageB", "imageC"}
        for row in rows:
            if not isinstance(row, dict) or set(row) != columns or row["materialId"] != mid:
                raise ValueError("Cross-material or malformed membership")
            clean = {"materialId": mid}
            for key in columns - {"materialId"}:
                value = number(row[key])
                low, high = {
                    "clusterIndex": (0, 31), "memberIndex": (0, 15), "siteIndex": (0, 255),
                    "imageA": (-2, 2), "imageB": (-2, 2), "imageC": (-2, 2),
                }[key]
                if value is None or value != int(value) or not low <= value <= high:
                    raise ValueError("Invalid membership index")
                clean[key] = int(value)
            index = clean["clusterIndex"]
            if index == len(groups):
                groups.append([])
                seen = set()
            if index != len(groups) - 1 or clean["memberIndex"] != len(groups[-1]):
                raise ValueError("Missing, duplicate or reordered cluster/member index")
            group = groups[-1]
            ref = tuple(clean[k] for k in ("siteIndex", "imageA", "imageB", "imageC"))
            if ref in seen:
                raise ValueError("Duplicate cluster member")
            seen.add(ref)
            group.append(clean)
        return groups


    @cached(TTLCache(maxsize=32, ttl=900), condition=Condition())
    def remote_membership_rows(table_id, checksum, count):
        """Fetch only the selected material's viewer table, never at startup."""
        if not re.fullmatch(r"[0-9a-f]{24}", table_id) or not re.fullmatch(r"[0-9a-f]{32}", checksum) or isinstance(count, bool) or not isinstance(count, int) or not 0 < count <= 512:
            raise ValueError("Invalid membership table identity or size")
        client = mp_client().contribs
        answer = client.tables.queryTables(id__in=[table_id], per_page=1, data_per_page=1000,
            _fields=["_all"], _request_options={"connect_timeout": 10, "timeout": 60}).result()
        if len(answer["data"]) != 1:
            raise ValueError("Missing membership table")
        raw = answer["data"][0]
        if raw["id"] != table_id or raw["name"] != "clusterMemberships" or raw["md5"] != checksum or raw["total_data_rows"] != count:
            raise ValueError("Membership table changed")
        columns, values, index = raw["columns"], raw["data"], raw["index"]
        if len(values) != count:
            frame = client.get_table(table_id)
            if frame.attrs.get("md5") != checksum or frame.attrs.get("name") != "clusterMemberships":
                raise ValueError("Membership pagination source changed")
            columns, values, index = list(frame.columns), frame.values.tolist(), list(frame.index)
        if columns != ["materialId", "clusterIndex", "memberIndex", "siteIndex", "imageA", "imageB", "imageC"] or len(values) != count or list(map(str,index)) != [str(i) for i in range(count)] or any(len(v) != len(columns) for v in values):
            raise ValueError("Incomplete or unexpected membership table")
        return [dict(zip(columns, v)) for v in values]


    def validate_highlight_file(record, mid):
        if not isinstance(record, dict) or record.get("project") != project_key or record.get("materialId") != mid:
            raise ValueError("Cross-material preview")
        required = {"project", "materialId", "coreStructureId", "highlightingUnavailableReason",
                    "clusters", "clusterPointGroups", "clusterMemberships"}
        if set(record) != required:
            raise ValueError("Unsupported preview contract")
        if record["coreStructureId"] is not None:
            core_structure_id(record["coreStructureId"])
        if not isinstance(record["clusters"], list) or not 0 < len(record["clusters"]) <= 32:
            raise ValueError("Missing preview clusters")
        if not isinstance(record["clusterPointGroups"], list) or not 0 < len(record["clusterPointGroups"]) <= 32:
            raise ValueError("Missing preview point groups")
        clusters = [ClusterRow.model_validate(r).model_dump() for r in record["clusters"]]
        groups = [PointGroupRow.model_validate(r).model_dump() for r in record["clusterPointGroups"]]
        if any(r["materialId"] != mid for r in clusters + groups):
            raise ValueError("Cross-material preview tables")
        return {**record, "clusters": clusters, "clusterPointGroups": groups}


    def local_highlight_record(mid):
        if not highlight_directory:
            return {}
        identifier(mid)
        root = Path(highlight_directory).expanduser().resolve()
        path = (root / (mid + ".json")).resolve()
        if path.parent != root:
            raise ValueError("Invalid local cache path")
        if not path.is_file():
            return {}
        with path.open("rb") as stream:
            content = stream.read(2000001)
        if len(content) > 2000000:
            raise ValueError("Local cache exceeds reviewed size budget")
        return validate_highlight_file(json.loads(content), mid)


    def highlight_record(mid, row):
        """Membership table presence is authoritative for migrated records."""
        table = row.get("membershipTable")
        if table is not None or row.get("highlightingUnavailableReason") is not None:
            if not isinstance(table, dict) or row.get("highlightingUnavailableReason") is not None:
                raise ValueError("Highlighting unavailable")
            return {"coreStructureId": core_structure_id(row.get("coreStructureId")),
                    "clusterMemberships": remote_membership_rows(table["id"], table["md5"], table["total_data_rows"])}
        if row.get("coreStructureId") is not None and not row.get("_localHighlightingPreview"):
            raise ValueError("Missing membership table")
        record = local_highlight_record(mid)
        if not record or record["highlightingUnavailableReason"] is not None:
            raise ValueError("Highlighting unavailable")
        return record


    def verified_cluster_details(mid, row, structure):
        """Check certified membership mapping; derive symbols/distances from source tables."""
        try:
            record = highlight_record(mid, row)
            if core_task_key(record.get("coreStructureId")) != core_task_key(row.get("coreStructureId")):
                raise ValueError("Pinned task reference differs")
            memberships = normalize_memberships(record["clusterMemberships"], mid)
            clusters, groups = row["clusters"], row["clusterPointGroups"]
            if len(memberships) != len(clusters):
                raise ValueError("Membership instance coverage differs")
            details, symbols = {}, []
            for member_rows in memberships:
                membership = member_rows[0]
                index = membership["clusterIndex"]
                symbol = clusters[index].get("symbol")
                if symbol is None or symbol not in {g["symbol"] for g in groups}:
                    raise ValueError("Missing or unknown cluster symbol")
                refs = [tuple(member[k] for k in ("siteIndex", "imageA", "imageB", "imageC")) for member in member_rows]
                if any(site >= len(structure) or not structure[site].is_ordered for site,*_ in refs):
                    raise ValueError("Membership site out of bounds or disordered")
                elements = [structure[site].specie.symbol for site,*_ in refs]
                cluster = clusters[index]
                if len(refs) != cluster["size"] or sorted(elements) != sorted(cluster["elements"].split(",")):
                    raise ValueError("Cluster size/composition mismatch")
                symbols.append(symbol)
                for site,a,b,c in refs:
                    position = structure.lattice.get_cartesian_coords(structure[site].frac_coords + [a,b,c])
                    details.setdefault(site, []).append({
                        "clusterIndex": index, "pointGroup": symbol,
                        "averageDistance": number(cluster["averageDistance"]), "position": position.tolist(),
                    })
            expected = [g["symbol"] for g in groups]
            if set(symbols) != set(expected) or Counter(expected) - Counter(symbols):
                raise ValueError("Point-group symbol coverage differs")
            return details, ""
        except Exception as error:
            logger.debug("Cluster highlighting unavailable (%s): %s",mid,type(error).__name__)
            return {}, "Cluster highlighting isn't available for this material"


    def verified_cluster_sites(mid, row, structure):
        details, warning = verified_cluster_details(mid, row, structure)
        return set(details), warning


    @cache.memoize(timeout=900)
    @cached(TTLCache(maxsize=12, ttl=900), condition=Condition())
    def display_graph(mid, dimensions, core_id=None):
        payload = material_payload(mid)
        if core_id != payload.get("coreStructureId"):
            raise ValueError("Pinned reference changed during rendering")
        raw = payload.get("referenceStructure")
        if not raw:
            raise ValueError("Native structure is unavailable")
        structure = Structure.from_dict(raw)
        structure.add_site_property("_ce_parent_site", list(range(len(structure))))
        if len(structure) * math.prod(dimensions) > 2000:
            raise ValueError("Supercell exceeds the 2,000-site preview limit")
        if any(v != 1 for v in dimensions):
            structure.make_supercell(dimensions)
        # Use the current public constructor, not CT's removed with_* path.
        graph = StructureGraph.from_local_env_strategy(structure, JmolNN())
        if graph.graph.number_of_edges() > 24000:
            raise ValueError("Structure exceeds the 24,000-edge preview limit")
        return graph.as_dict()


    return SimpleNamespace(material_payload=material_payload, core_structure_id=core_structure_id, core_task_key=core_task_key, pinned_structure=pinned_structure, normalize_memberships=normalize_memberships, remote_membership_rows=remote_membership_rows, validate_highlight_file=validate_highlight_file, local_highlight_record=local_highlight_record, highlight_record=highlight_record, verified_cluster_details=verified_cluster_details, verified_cluster_sites=verified_cluster_sites, display_graph=display_graph)
