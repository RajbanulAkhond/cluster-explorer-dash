"""Crystal scene construction."""

import copy
import math
import re
from functools import lru_cache
from numbers import Real
from dash import html
from crystal_toolkit.core.legend import Legend
from pymatgen.core import Element
from .callbacks_utils import number

def supercell_dimensions(values):
    if len(values) != 3 or any(isinstance(v, bool) or v is None or number(v) != int(number(v)) or not 1 <= int(v) <= 3 for v in values):
        raise ValueError("Supercell dimensions must be integers from 1 to 3")
    return tuple(int(v) for v in values)


@lru_cache(maxsize=16)
def context_sphere_mesh(segments, rings, phi_start=0, phi_length=math.tau):
    """Immutable smooth sphere triangles for the public surface primitive.

    The pinned renderer ignores opacity on spheres/cylinders, but honors
    it on surfaces. Cache only unit geometry, never material/user state.
    """
    grid = [[(math.sin(math.pi * i / rings) * math.cos(phi_start + phi_length * j / segments),
              math.sin(math.pi * i / rings) * math.sin(phi_start + phi_length * j / segments),
              math.cos(math.pi * i / rings)) for j in range(segments + 1)] for i in range(rings + 1)]
    triangles = []
    for i in range(rings):
        for j in range(segments):
            if i < rings - 1:
                triangles.extend((grid[i][j], grid[i + 1][j], grid[i + 1][j + 1]))
            if i > 0:
                triangles.extend((grid[i][j], grid[i + 1][j + 1], grid[i][j + 1]))
    return tuple(triangles)


def normalize_element_colors(value):
    if value is None:
        return {}
    if not isinstance(value, dict) or len(value) > 118:
        raise ValueError("Invalid element color overrides")
    for symbol, color in value.items():
        if not isinstance(symbol, str) or str(Element(symbol)) != symbol or not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise ValueError("Element colors must be valid element symbols and hex colors")
    return {symbol: color.lower() for symbol, color in value.items()}


def scene_from_graph(graph, representation, colors, atom_scale, bond_scale, draw, cluster_sites=frozenset(), cluster_details=None, element_colors=None):
    cluster_details = cluster_details or {}
    element_colors = normalize_element_colors(element_colors)
    if representation not in {"Default", "Ball and Stick", "Space Filling", "Wireframe"} or colors not in {"VESTA", "Jmol", "accessible"}:
        raise ValueError("Invalid display style")
    atom_scale, bond_scale = number(atom_scale), number(bond_scale)
    if atom_scale is None or bond_scale is None or not .1 <= atom_scale <= 2 or not .5 <= bond_scale <= 4:
        raise ValueError("Invalid atom/bond scale")
    if not isinstance(draw, list) or not set(draw).issubset({"atoms", "bonds", "unit_cell", "legend", "labels", "axes", "magmoms", "rotate", "clusters"}):
        raise ValueError("Invalid display options")
    class ViewerLegend(Legend):
        def get_color(self, sp, site=None):
            return element_colors.get(sp.symbol) or super().get_color(sp, site=site)

    legend = ViewerLegend(graph.structure, color_scheme=colors,
                    radius_scheme="van_der_waals" if representation == "Space Filling" else "uniform")
    highlighting = bool(cluster_sites and "clusters" in draw and "atoms" in draw and representation != "Wireframe")
    scene = graph.get_scene(legend=legend, draw_image_atoms=True, bonded_sites_outside_unit_cell=False,
                            hide_incomplete_edges=True, bond_radius=.1 * bond_scale,
                            site_get_scene_kwargs={"draw_magmoms": "magmoms" in draw, "draw_polyhedra": False,
                                                   "retain_atom_idx": True},
                            explicitly_calculate_polyhedra_hull=False).to_json()

    def muted_color(color):
        if not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            color = "#c8cdd4"
        return "#" + "".join(f"{round(.5 * int(color[i:i + 2], 16) + .5 * gray):02x}"
                              for i, gray in zip((1, 3, 5), (200, 205, 212)))

    def context_surface(node):
        """Retain picking metadata and real transparency, not a CSS fade.

        Bound tessellation in larger supercells. Cylinder ends meet atom
        cores or the adjacent half-bond, so no extra caps are necessary.
        """
        positions, normals = [], []
        if node["type"] == "spheres":
            segments, rings = (16, 10) if len(graph.structure) <= 128 else (10, 6)
            unit = context_sphere_mesh(segments, rings, node.get("phiStart", 0), node.get("phiEnd", math.tau))
            radius = node["radius"]
            for center in node["positions"]:
                positions.extend([[round(c + radius * n, 6) for c, n in zip(center, normal)] for normal in unit])
                normals.extend(unit)
            reference = "muted-context-atoms"
        else:
            pairs = node["positionPairs"]
            segments = 12 if len(pairs) <= 512 else 6
            circle = [(math.cos(math.tau * i / segments), math.sin(math.tau * i / segments)) for i in range(segments)]
            for index, (start, end) in enumerate(pairs):
                delta = [b - a for a, b in zip(start, end)]
                length = math.sqrt(sum(v * v for v in delta))
                if length < 1e-10:
                    continue
                axis = [v / length for v in delta]
                helper = [1, 0, 0] if abs(axis[0]) < .9 else [0, 1, 0]
                u = [axis[1] * helper[2] - axis[2] * helper[1], axis[2] * helper[0] - axis[0] * helper[2], axis[0] * helper[1] - axis[1] * helper[0]]
                norm = math.sqrt(sum(v * v for v in u))
                u = [v / norm for v in u]
                v = [axis[1] * u[2] - axis[2] * u[1], axis[2] * u[0] - axis[0] * u[2], axis[0] * u[1] - axis[1] * u[0]]
                radial = [[c * a + s * b for a, b in zip(u, v)] for c, s in circle]
                radii = []
                for key in ("radiusBottom", "radiusTop"):
                    value = node.get(key, node.get("radius", 1))
                    radii.append(value[index] if isinstance(value, list) else value)
                ends = [[[c + radius * n for c, n in zip(center, normal)] for normal in radial]
                        for center, radius in zip((start, end), radii)]
                for i in range(segments):
                    j = (i + 1) % segments
                    for side, point in ((0, i), (1, i), (1, j), (0, i), (1, j), (0, j)):
                        positions.append([round(x, 6) for x in ends[side][point]])
                        normals.append(radial[point])
            reference = "muted-context-bonds"
        node["color"] = muted_color(node.get("color"))
        node.update(type="surface", positions=positions, normals=[[round(v, 6) for v in n] for n in normals],
                    opacity=.9 if reference == "muted-context-atoms" else .65, reference=reference)
        for key in ("radius", "radiusTop", "radiusBottom", "positionPairs", "phiStart", "phiEnd"):
            node.pop(key, None)

    def same_cluster_bond(pair, metadata):
        indices = metadata.get("atom_idx", []) if isinstance(metadata, dict) else []
        if len(indices) != 2:
            return False
        left, right = [graph.structure[i].properties["_ce_parent_site"] for i in indices]
        # CT renders each bond as atom -> midpoint. Recover its full
        # displacement and compare member images, so inter-cluster bonds
        # and the wrong periodic copies are never made opaque by color.
        displacement = [2 * (b - a) for a, b in zip(*pair)]
        return any(a["clusterIndex"] == b["clusterIndex"] and
                   math.dist(displacement, [y - x for x, y in zip(a["position"], b["position"])]) < 1e-6
                   for a in cluster_details.get(left, []) for b in cluster_details.get(right, []))

    def split_bonds(node):
        groups = {}
        metadata = node.get("_meta", [])
        for i, pair in enumerate(node["positionPairs"]):
            meta = metadata[i] if i < len(metadata) else {}
            color = None
            if same_cluster_bond(pair, meta):
                element = graph.structure[meta["atom_idx"][0]].specie.symbol
                color = element_colors.get(element, "#f07818")
            groups.setdefault(color, []).append(i)
        result = []
        for color, indices in groups.items():
            if not indices:
                continue
            part = copy.deepcopy(node)
            part["positionPairs"] = [node["positionPairs"][i] for i in indices]
            part["_meta"] = [metadata[i] if i < len(metadata) else {} for i in indices]
            for key in ("radiusTop", "radiusBottom"):
                if isinstance(node.get(key), list):
                    part[key] = [node[key][i] for i in indices]
            if color is not None:
                part.update(reference="cluster-bonds", color=color, opacity=1)
            result.append(part)
        return result

    def style_node(node, parent=""):
        name = node.get("name", parent)
        if name in {"atoms", "bonds", "unit_cell"}:
            node["visible"] = name in draw and not (name == "atoms" and representation == "Wireframe") and not (name == "bonds" and representation == "Space Filling")
        if node.get("type") == "spheres" and node.get("radius") is not None:
            node["radius"] *= atom_scale * (.8 if representation == "Ball and Stick" else 1)
            # CT's documented retained atom index follows each rendered
            # periodic image. Map it to the verified parent, not its color
            # or a nearest-position guess (which can confuse equal elements).
            index = node["_meta"][0]["atom_idx"][0]
            parent_site = graph.structure[index].properties["_ce_parent_site"]
            selected = parent_site in cluster_sites
            # Publish only our own atom tag through the component's public
            # selectedObject prop. Bonds never receive an editable tag.
            match = re.match(r"([A-Z][a-z]?)", node.get("tooltip", ""))
            element = match[1] if match and match[1] in {sp.symbol for sp in graph.structure[index].species} else None
            if element:
                node.update(ceElement=element, ceColor=element_colors.get(element,
                    "#f07818" if highlighting and selected else node["color"]))
            node["tooltip"] = re.sub(r" \(_ce_parent_site = \d+\)", "", node.get("tooltip", ""))
            if selected and cluster_details.get(parent_site):
                # One entry per cluster instance, even when an atom has
                # multiple periodic member images in the same cluster.
                memberships = {m["clusterIndex"]: m for m in cluster_details[parent_site]}
                node["tooltip"] = "\n\n".join(
                    f"{graph.structure[index].species_string} · Cluster {cluster + 1}\n"
                    f"Cluster point group: {m['pointGroup']}\n"
                    f"Mean distance: {m['averageDistance']:.4f} Å"
                    for cluster, m in sorted(memberships.items()))
            if highlighting:
                if selected:
                    node["color"] = element_colors.get(element, "#f07818")
                    node["radius"] *= 1.12 if representation == "Space Filling" else 1.25
                    if not cluster_details.get(parent_site):
                        node["tooltip"] += " · Cluster atom"
                else:
                    context_surface(node)
        if highlighting and name == "bonds" and node.get("type") == "cylinders":
            if node.get("reference") != "cluster-bonds":
                # Half-width context bonds; the width slider still scales
                # both kinds, while intra-cluster bonds keep full width.
                for key in ("radius", "radiusTop", "radiusBottom"):
                    if key in node:
                        value = node[key]
                        node[key] = [v * .5 for v in value] if isinstance(value, list) else value * .5
                context_surface(node)
        if name == "magmoms" and node.get("type") == "arrows":
            node["color"] = "#000000"
        if "contents" in node:
            node["contents"] = [child for child in node["contents"] if child.get("name") != "polyhedra"]
            if highlighting and name == "bonds":
                node["contents"] = [part for child in node["contents"] for part in
                                    (split_bonds(child) if child.get("type") == "cylinders" else [child])]
        for child in node.get("contents", []):
            style_node(child, name)
    style_node(scene)
    scene["name"] = "cluster-explorer-crystal"
    if "labels" in draw:
        # The installed renderer positions label primitives through scene
        # origins; it ignores the Label.position field. Match atom origins.
        scene["contents"].append({"name": "labels", "origin": scene["origin"], "contents": [
            {"name": f"site-label-{i}", "origin": site.coords.tolist(),
             "contents": [{"type": "labels", "label": site.species_string}]}
            for i, site in enumerate(list(graph.structure)[:256])
        ]})
    # The renderer's orbit controller has a fixed Y-up convention.
    # Map display coordinates (x,y,z) -> (x,z,-y), so physical Cartesian
    # z is its up axis. Never rotate the source Structure or exports.
    def viewer_coordinates(value):
        # A batch of three vectors is not itself an x/y/z vector.
        if len(value) == 3 and all(isinstance(v, Real) and number(v) is not None for v in value):
            return [float(value[0]), float(value[2]), -float(value[1])]
        return [viewer_coordinates(v) for v in value]

    def rotate_display(node):
        for key in ("origin", "positions", "positionPairs", "controlPoints", "rotate_to", "normals"):
            if key in node and node[key] is not None:
                node[key] = viewer_coordinates(node[key])
        for child in node.get("contents", []):
            rotate_display(child)
    rotate_display(scene)
    cluster_elements, background_elements = set(), {}
    for site in graph.structure:
        in_cluster = highlighting and site.properties["_ce_parent_site"] in cluster_sites
        for sp in site.species:
            if in_cluster:
                cluster_elements.add(sp.symbol)
            else:
                color = legend.get_color(sp, site=site)
                background_elements.setdefault(sp.symbol, muted_color(color) if highlighting else color)
    chips = []
    if "legend" in draw:
        if cluster_elements:
            swatches = {}
            for symbol in sorted(cluster_elements):
                swatches.setdefault(element_colors.get(symbol, "#f07818"), []).append(symbol)
            chips.append(html.Span([
                *[html.Span("●", title=", ".join(symbols), style={"color": color, "marginRight": ".2rem"})
                  for color, symbols in swatches.items()],
                " Cluster atoms (" + ", ".join(sorted(cluster_elements)) + ")",
            ], className="ce-element-chip"))
        chips.extend(html.Span([html.Span("●", style={"color": color, "opacity": .9 if highlighting else 1}),
                                " " + symbol], className="ce-element-chip")
                     for symbol, color in sorted(background_elements.items()))
    return scene, chips


