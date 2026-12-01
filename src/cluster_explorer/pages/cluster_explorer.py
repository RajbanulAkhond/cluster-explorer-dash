"""MPShips application for the public Cluster Materials contribution project."""

import copy
import csv
import hashlib
import io
import json
import logging
import os
import time
import zipfile
from datetime import datetime, timezone
from functools import lru_cache
from urllib.parse import parse_qs

import dash  # Required MPShips import.
import dash_ag_grid as dag
import dash_mp_components as mpc
import crystal_toolkit.renderables  # noqa: F401 - registers pymatgen scene renderers.
from dash import Input, Output, State, ctx, dcc, html
from dash.exceptions import PreventUpdate
from mpships_infra import get_rester, MPShipsApp
from monty.json import MontyEncoder
from pymatgen.core import Structure
from pymatgen.core.graphs import StructureGraph

from .setup_utils import (
    scientific_tokens,
    scientific_text,
    viewer_draw_options
)

from .callbacks_utils import (
    number,
    flag,
    identifier,
    display,
    icsd_links,
    availability_note,
    property_domains,
    slider_settings,
    elements
)

from .data_access import make_data_index
from .search import make_search
from .materials import make_material_services
from .viewer import supercell_dimensions, scene_from_graph
from .battery import make_battery_services

class ClusterExplorer(MPShipsApp):
    def ships_setup(self, *args, **kwargs):
        self.project_key = "cluster_materials"
        # Server-side only. Never ship local data or a workstation path in assets.
        self.highlight_directory = os.environ.get("CLUSTER_EXPLORER_HIGHLIGHT_DIR", "")
        self.scientific_tokens = scientific_tokens
        self.scientific_text = scientific_text
        self.numeric_filters = (
            ("bandGap", "Band gap (eV)", "band_gap"),
            ("hull", "Energy above hull (eV/atom)", "energy_above_hull"),
            ("magnetization", "Magnetization (μB/cell)", "total_magnetization"),
            ("formation", "Formation energy (eV/atom)", "formation_energy_per_atom"),
        )
        self.choice_filters = (
            ("size", "Cluster size"), ("pointGroup", "Cluster point group"),
            ("spaceGroup", "Sub-lattice space group"), ("connectivity", "Connectivity"),
            ("polar", "Polar class"), ("piezoelectric", "Piezoelectric class"),
            ("enantiomorphic", "Enantiomorphic class"),
        )
        self.table_labels = {
            "materialId": "MP ID", "size": "Atoms", "averageDistance": "Mean distance (Å)",
            "elements": "Elements", "isExtended": "Extended", "isShared": "Shared",
            "label": "Cluster label", "symbol": "Cluster point group",
        }
        self.viewer_draw_options = viewer_draw_options

    def ships_layout(self):
        def field(label, control, title=None, className="field"):
            return html.Div([html.Label(self.scientific_text(label, "unit"), className="label", title=title,
                                       htmlFor=control.id if isinstance(control, dcc.Input) else None), control], className=className)

        def dropdown(key, options, value="all", **kwargs):
            return dcc.Dropdown(id=self.id(key), options=[{"label": a, "value": b} for a, b in options],
                                value=value, clearable=False, optionHeight=44, maxHeight=264, **kwargs)

        bool_options = [("Any", "all"), ("Yes", "true"), ("No", "false"), ("Unknown", "unknown")]
        choice_options = {
            "connectivity": [("Any", "all"), ("Isolated", "isolated"),
                             ("Extended", "extended"), ("Shared", "shared")],
            **{key: bool_options for key in ["polar", "piezoelectric", "enantiomorphic"]},
        }
        advanced = [field(label, dropdown(key, choice_options.get(key, [("Any", "all")]), disabled=True))
                    for key, label in self.choice_filters]
        ranges = [html.Div([
            html.Label(self.scientific_text(label, "unit"), className="label",
                       title="Full ranges include unknown values; narrowed ranges exclude them."),
            dcc.RangeSlider(id=self.id(key + "Range"), min=0, max=1, step=.001,
                value=[0, 1], marks={}, allowCross=False, updatemode="mouseup", disabled=True,
                className="ce-property-slider"),
            html.Div(id=self.id(key + "RangeValue"), className="ce-range-value"),
        ], className="field ce-property-range", role="group", **{"aria-label": label})
            for key, label, _ in self.numeric_filters]

        return html.Div([
            html.Header([
                html.Div([
                    html.H1("Cluster Explorer", className="title is-2"),
                    html.P("Transition-metal clusters in Materials Project crystals, with cluster geometry, symmetry, dimensionality, and flat-band data.", className="subtitle is-6"),
                ]),
            ], className="ce-header"),
            html.Div(id=self.id("project-status"), className="ce-project-status"),
            html.Div(id=self.id("index-warning"), className="help"),
            html.Div(id=self.id("url-warning"), className="help", role="status"),
            html.Div([
                html.Aside([
                    html.Section([
                        field("Examples", dcc.Dropdown(
                            id=self.id("example"), value=None, placeholder="Choose…", optionHeight=44, maxHeight=264,
                            options=[{
                                "label": html.Span([self.scientific_text(formula, "formula"), f" · {mid}"]),
                                "value": mid, "search": f"{formula} {mid}",
                            } for mid, formula in [
                                ("mp-29950", "Nb3Cl8"), ("mp-4474", "V4GaS8"),
                                ("mp-673706", "Li7(Mo3Se4)4"),
                            ]],
                        )),
                        html.Button("Reset filters", id=self.id("reset"), className="button is-light is-fullwidth"),
                    ], className="ce-filter-actions box", **{"aria-label": "Filter actions and examples"}),
                    html.Section([
                        html.H2("Find materials", className="title is-5"),
                        field("Search", dcc.Input(
                            id=self.id("search"), type="text", debounce=0.35, className="input",
                            placeholder="e.g. Nb3Cl8, mp-1003545, Mn-O", maxLength=120,
                        )),
                        field("Search in", dropdown("searchMode", [
                            ("All fields", "all"), ("Formula", "formula"),
                            ("MP ID", "identifier"), ("Chemical system", "chemical"),
                        ])),
                        field("Additional data", dcc.Dropdown(
                            id=self.id("availability"), value="all", clearable=False, optionHeight=44, maxHeight=264,
                            options=[{"label": a, "value": b} for a, b in [
                                ("All materials", "all"), ("Flat-band materials", "flat"),
                                ("Battery materials", "battery"), ("Flat bands + battery", "both"),
                            ]],
                        )),
                        field("Sub-lattice dimension", dcc.Dropdown(
                            id=self.id("dimension"), value=[], multi=True, placeholder="Any", optionHeight=44, maxHeight=264,
                            options=[{"label": d, "value": d} for d in ["0D", "1D", "2D", "3D"]],
                        )),
                        html.Details([html.Summary("Clusters & symmetry"), *advanced], className="ce-filter-group"),
                        html.Details([html.Summary("Property ranges"), *ranges], className="ce-filter-group"),
                        html.Div(id=self.id("elements-label"), className="help"),
                    ], className="ce-filters box"),
                ], className="ce-sidebar"),
                html.Main([
                    dcc.Loading([dcc.Store(id=self.id("index-ready")),
                        html.Div(id=self.id("statistics"), className="ce-statistics", role="status")],
                        id=self.id("index-loading"), type="dot", color="#328086", delay_show=200,
                        parent_style={"minHeight": "3rem"},
                        target_components={self.id("index-ready"): "data", self.id("statistics"): "children"}),
                    html.Details([
                        html.Summary("Elements", className="ce-periodic-summary", title="Match all selected elements."),
                        html.Div(mpc.PeriodicContext(mpc.PeriodicTableInput(
                            id=self.id("periodic"), maxElementSelectable=8, forceTableLayout="compact",
                        ), id=self.id("periodic-context"), enabledElements=[], forwardOuterChange=True),
                            id=self.id("periodic-host")),
                    ], className="box ce-periodic", open=True),
                    html.Section([
                        html.Div([
                            html.H2("Matched cluster materials", className="title is-4"),
                            html.Span(id=self.id("result-count"), className="tag is-light"),
                        ], className="ce-section-heading"),
                        html.Div([
                            field("Sort by", dropdown("sort", [
                                ("MP ID", "identifier"), ("Formula", "formula"),
                                ("Clusters", "numberOfClusters"), ("Cluster size", "smallestClusterSize"),
                                ("Band gap", "band_gap"), ("Energy above hull", "energy_above_hull"),
                                ("Minimum mean distance", "minimumAverageDistance"),
                            ], value="identifier")),
                            field("Direction", dropdown("direction", [("Ascending", "asc"), ("Descending", "desc")], value="asc")),
                        ], className="ce-sort"),
                        dcc.Loading(dag.AgGrid(
                            id=self.id("results"), rowData=[],
                            columnDefs=[
                                {"field": "identifier", "headerName": "MP ID", "minWidth": 140},
                                {"field": "formula", "headerName": "Formula", "minWidth": 140,
                                 "cellRenderer": "CEScientificText"},
                                {"field": "numberOfClusters", "headerName": "Clusters", "minWidth": 100, "maxWidth": 110},
                                {"field": "clusterSizes", "headerName": "Cluster sizes", "minWidth": 130,
                                 "headerTooltip": "One size per contributed cluster; repeated sizes are retained.",
                                 "wrapText": True, "autoHeight": True,
                                 "valueFormatter": {"function": "params.value == null || params.value.length === 0 ? '—' : params.value.join(', ')"}},
                                {"field": "pointGroups", "headerName": "Cluster point groups", "minWidth": 150,
                                 "headerTooltip": "Each distinct recorded point group is shown once; not a one-to-one assignment to individual clusters.",
                                 "wrapText": True, "autoHeight": True,
                                 "cellRenderer": "CEScientificText",
                                 "valueFormatter": {"function": "params.value == null || params.value.length === 0 ? '—' : params.value.join(', ')"}},
                                {"field": "predictedDimensionality", "headerName": "Dimension", "minWidth": 110, "maxWidth": 120},
                                {"field": "energy_above_hull", "headerName": "Energy above the hull", "minWidth": 160,
                                 "cellRenderer": "CEScientificText",
                                 "headerTooltip": "Energy above hull in eV/atom."},
                            ],
                            defaultColDef={"flex": 1, "sortable": False, "resizable": True,
                                           "wrapHeaderText": True, "autoHeaderHeight": True},
                            getRowId="params.data.id",
                            dashGridOptions={"rowSelection": {"mode": "singleRow", "checkboxes": False,
                                                               "enableClickSelection": True}},
                            className="ag-theme-quartz", style={"height": "360px"},
                        ), id=self.id("results-loading"), type="dot", color="#328086", delay_show=200,
                            target_components={self.id("results"): "rowData"}),
                        html.Div([
                            html.Button("Previous", id=self.id("previous"), className="button is-small", disabled=True),
                            html.Span(id=self.id("page-label")),
                            html.Button("Next", id=self.id("next"), className="button is-small"),
                            html.Button("Download CSV", id=self.id("export"), className="button is-small is-link is-light", title="All matching materials."),
                            html.Button("Download ZIP", id=self.id("export-tables"), className="button is-small", title="All matching materials, contribution tables and source metadata."),
                        ], className="ce-pagination"),
                        html.A("Share search", id=self.id("share-search"), className="ce-share"),
                        html.Div(id=self.id("export-status"), className="help", role="status"),
                    ], className="box"),
                ]),
            ], className="ce-search-layout"),
            html.Section([
                html.Div([
                    html.H2("Selected cluster material", className="title is-4"),
                    html.Span(id=self.id("selected-badge"), className="tag is-link is-light"),
                ], className="ce-section-heading"),
                dcc.Loading([dcc.Store(id=self.id("material-response")), html.Div(id=self.id("material-details"))],
                    id=self.id("material-loading"), type="dot", color="#328086", delay_show=200,
                    parent_style={"minHeight": "3rem"},
                    target_components={self.id("material-response"): "data", self.id("material-details"): "children"}),
                html.Div(id=self.id("structure-status"), className="ce-structure-status"),
                html.Details([
                    html.Summary("Viewer settings"),
                    html.Div([
                        html.Fieldset([
                            html.Legend("Supercell", className="label"),
                            html.Div([field(axis.upper(), dcc.Input(id=self.id("supercell-" + axis), type="number", min=1, max=3, step=1, value=1,
                                debounce=True, className="input")) for axis in "xyz"], className="ce-supercell-axes"),
                        ], className="ce-supercell"),
                        field("Style", dropdown("representation", [("Default", "Default"), ("Ball & stick", "Ball and Stick"),
                            ("Space filling", "Space Filling"), ("Wireframe", "Wireframe")], value="Default")),
                        field("Colors", dropdown("colors", [("VESTA", "VESTA"), ("Jmol", "Jmol"), ("Colorblind-safe", "accessible")], value="VESTA")),
                        field("View", dropdown("camera", [("Z-up", "Perspective"), ("Along X", "Cartesian X"),
                            ("Along Y", "Cartesian Y"), ("Along Z", "Cartesian Z")], value="Perspective")),
                        field("Atom size", dcc.Slider(id=self.id("atom-scale"), min=.1, max=2, step=.1, value=1, marks={.1: ".1", 1: "1", 2: "2"}), className="field ce-viewer-scale"),
                        field("Bond width", dcc.Slider(id=self.id("bond-scale"), min=.5, max=4, step=.1, value=1, marks={.5: ".5", 1: "1", 4: "4"}), className="field ce-viewer-scale"),
                        html.Div([html.Label("Show", className="label"), dcc.Checklist(id=self.id("draw"), options=self.viewer_draw_options("Default"),
                            value=["atoms", "bonds", "unit_cell", "legend", "clusters"], className="ce-checklist",
                            labelStyle={"display": "flex", "alignItems": "center", "gap": ".4rem"})], className="field ce-viewer-display"),
                    ], className="ce-viewer-controls"),
                    html.Div([
                        html.Button("Reset viewer", id=self.id("reset-viewer"), className="button is-small"),
                        html.Button("Download CIF", id=self.id("export-cif"), className="button is-small"),
                        html.Button("Structure JSON", id=self.id("export-structure"), className="button is-small", title="Download the displayed structure."),
                        html.Button("Contribution JSON", id=self.id("export-material"), className="button is-small", title="Download this contribution."),
                    ], className="ce-viewer-actions"),
                ], className="ce-filter-group"),
                dcc.Loading([dcc.Store(id=self.id("viewer-response")), html.Div(mpc.CrystalToolkitScene([
                    None, html.Div([
                        html.Img(id=self.id("orientation-axes"), className="ce-orientation-axes", alt="Cartesian x/y/z orientation",
                                 style={"display": "none"}),
                        html.Div(id=self.id("crystal_legend_container")),
                    ], className="ce-viewer-bottom"),
                ], id=self.id("crystal_scene"), data={"name": "cluster-explorer-crystal", "contents": []}, sceneSize="100%", axisView="HIDDEN",
                    className="ce-crystal-scene",
                    # Orbit controls use the current canvas size on each gesture.
                    # Trackball controls retain zero-size bounds when mounted hidden.
                    settings={"renderer": "webgl", "controls": "orbit", "enableZoom": True,
                              "extractAxis": False, "secondaryObjectView": False},
                    showExportButton=False, showImageButton=True, showPositionButton=False),
                         id=self.id("viewer-wrapper"), className="ce-viewer", style={"display": "none"},
                         **{"data-scene-key": ""},
                         **{"aria-label": "Interactive crystal: drag to rotate, Shift-drag to move, scroll to zoom; double-click an atom to change its element color."})],
                    id=self.id("viewer-loading"), type="dot", color="#328086", delay_show=200,
                    parent_style={"minHeight": "3rem"}, target_components={self.id("viewer-response"): "data"}),
                html.Div(id=self.id("viewer-status"), className="help", role="status"),
                html.Div(id=self.id("highlight-status"), className="help ce-highlight-status", role="status"),
                html.Dialog([
                    html.H3(["Element color: ", html.Span(id=self.id("color-element-name"))],
                            id=self.id("color-dialog-title"), className="title is-5"),
                    html.Label("Color", htmlFor=self.id("element-color-input"), className="label"),
                    html.Div(id=self.id("element-color-input-container")),
                    html.Div([
                        html.Button("Apply", id=self.id("apply-element-color"), type="button", className="button is-link is-small"),
                        html.Button("Reset color", id=self.id("reset-element-color"), type="button", className="button is-small"),
                        html.Button("Cancel", id=self.id("cancel-element-color"), type="button", className="button is-small"),
                    ], className="ce-color-dialog-actions"),
                ], id=self.id("color-dialog"), className="ce-color-dialog",
                   **{"aria-labelledby": self.id("color-dialog-title")}),
                html.Div(id=self.id("contribution-tables")),
                dcc.Loading([dcc.Store(id=self.id("battery-response")),
                    html.Section(html.Div(id=self.id("battery-details")),
                        id=self.id("battery-section"), className="ce-table-section", **{"aria-live": "polite"})],
                    id=self.id("battery-loading"), type="dot", color="#328086", delay_show=200,
                    parent_style={"minHeight": "3rem"},
                    target_components={self.id("battery-response"): "data", self.id("battery-details"): "children"}),
            ], className="box ce-material"),
            html.Footer([
                html.Details([
                    html.Summary("Data notes"),
                    html.P(id=self.id("data-availability")),
                    html.P("Cluster atoms are highlighted; the rest is muted and translucent. Double-click an atom to change its element color. Point groups describe cluster types; bonds are for display."),
                    html.P("Battery filters use the contributed snapshot; battery tables show current MP records. Full property ranges include unknown values; narrowed ranges exclude them."),
                    html.P("The viewer uses saved MP structures where available; MP property values remain current."),
                ], className="ce-data-notes"),
                html.P([
                    html.A("Cluster Finder", href="https://github.com/RajbanulAkhond/Cluster_Finder", target="_blank", rel="noopener noreferrer"),
                    " · ", html.A("Cluster paper", href="https://arxiv.org/abs/2601.04460", target="_blank", rel="noopener noreferrer"),
                    " · ", html.A("Flat-band reference: Neves et al. (2024)", href="https://doi.org/10.1038/s41524-024-01220-x", target="_blank", rel="noopener noreferrer"),
                ]),
                html.P("This work was supported by the U.S. Department of Energy, Office of Science, Basic Energy Sciences, under the Early Career Research Program Award DE-SC0026069."),
            ], className="ce-footer"),
            dcc.Store(id=self.id("page"), data=0),
            dcc.Store(id=self.id("selection"), data="mp-1003545"),
            dcc.Store(id=self.id("range-context")),
            dcc.Store(id=self.id("periodic-request")),
            dcc.Store(id=self.id("search-context")),
            dcc.Store(id=self.id("viewer-applied")),
            dcc.Store(id=self.id("element-colors"), data={}, storage_type="memory"),
            dcc.Download(id=self.id("download")),
            dcc.Download(id=self.id("structure-download")),
            dcc.Download(id=self.id("image-download")),
            dcc.Interval(id=self.id("rotation-tick"), interval=150, disabled=True),
        ], className="ce-app")

    def ships_callbacks(self, app, cache):
        project_key = self.project_key
        scientific_tokens, scientific_text = self.scientific_tokens, self.scientific_text
        table_labels = self.table_labels
        highlight_directory = self.highlight_directory
        logger = logging.getLogger(__name__)
        numeric_specs, choice_specs = self.numeric_filters, self.choice_filters
        page_size = 50

        @lru_cache(maxsize=1)
        def mp_client():
            return get_rester(use_document_model=False, mute_progress_bars=True)

        data_index = make_data_index(mp_client, cache, numeric_specs, project_key, logger)
        search_service = make_search(data_index, numeric_specs, choice_specs)
        normalize = search_service.normalize
        text_elements = search_service.text_elements
        matching_rows = search_service.matching_rows
        url_state = search_service.url_state
        retired_filter_warning = search_service.retired_filter_warning
        share_url = search_service.share_url
        materials_service = make_material_services(mp_client, cache, data_index, highlight_directory, project_key, logger)
        material_payload = materials_service.material_payload
        verified_cluster_details = materials_service.verified_cluster_details
        display_graph = materials_service.display_graph
        battery_service = make_battery_services(mp_client, cache, material_payload, data_index, logger)
        battery_payload = battery_service.battery_payload


        control_keys = ["query", "searchMode", "availability", "dimension", "sort", "direction"] + [k for k, _ in choice_specs] + [
            key + bound for key, _, _ in numeric_specs for bound in ["Min", "Max"]]
        ui_control_keys = [key for key in control_keys if key not in {name + bound for name, _, _ in numeric_specs for bound in ["Min", "Max"]}] + [
            key + "Range" for key, _, _ in numeric_specs]
        control_ids = [self.id("search" if key == "query" else key) for key in ui_control_keys]
        filter_inputs = [Input(control_id, "value") for control_id in control_ids] + [
            Input(self.id("range-context"), "data"), Input(self.id("search-context"), "data")]
        filter_states = [State(control_id, "value") for control_id in control_ids] + [
            State(self.id("range-context"), "data"), State(self.id("search-context"), "data")]

        def form_state(values, range_context, search_context=None):
            if range_context is not None and not isinstance(range_context, dict):
                raise ValueError("Invalid property range context")
            raw = dict(zip(ui_control_keys, values))
            for key, _, _ in numeric_specs:
                selected, saved = raw.pop(key + "Range", None), (range_context or {}).get(key)
                if not saved:
                    bounds = [None, None]
                else:
                    if not isinstance(saved, dict) or any(not isinstance(saved.get(part), list) or len(saved[part]) != 2
                                                         for part in ["limits", "value", "bounds"]):
                        raise ValueError("Invalid property range context")
                    if not isinstance(selected, list) or len(selected) != 2 or any(number(v) is None for v in selected):
                        raise ValueError("Invalid property range")
                    selected = [number(v) for v in selected]
                    low, high = [number(v) for v in saved["limits"]]
                    if low is None or high is None:
                        raise ValueError("Invalid property range limits")
                    if not low <= selected[0] <= selected[1] <= high:
                        raise ValueError("Property range is outside slider limits")
                    bounds = (saved["bounds"] if selected == saved["value"] else
                              [None if selected[0] == low else selected[0], None if selected[1] == high else selected[1]])
                raw[key + "Min"], raw[key + "Max"] = bounds
            key = [(raw.get("query") or "").strip(), raw.get("searchMode") or "all"]
            # A new query and the periodic-table redraw are separate callbacks.
            # Never let the old element selection narrow the new query meanwhile.
            selected = (elements({"enabledElements": search_context.get("elements", [])})
                        if (search_context or {}).get("key") == key
                        else text_elements(*key))
            return normalize(raw | {"elements": selected})

        for key, _, _ in numeric_specs:
            # Keep value feedback instant during dragging without API callbacks.
            # Readouts avoid overlapping tooltips when the handles are close.
            app.clientside_callback(
                """function(value, dragging) {
                    const trigger=dash_clientside.callback_context.triggered[0]?.prop_id || '';
                    const range=trigger.endsWith('.drag_value') ? dragging : value;
                    if(!Array.isArray(range) || range.length!==2) return '';
                    const format=v=>Number(v).toLocaleString(undefined,{maximumSignificantDigits:6});
                    return format(range[0])+' – '+format(range[1]);
                }""",
                Output(self.id(key + "RangeValue"), "children"),
                Input(self.id(key + "Range"), "value"), Input(self.id(key + "Range"), "drag_value"),
            )


        @app.callback(
            Output(self.id("index-ready"), "data"), Output(self.id("index-warning"), "children"),
            *[Output(self.id(k), "options") for k in ["size", "pointGroup", "spaceGroup"]],
            *[Output(self.id(k), "disabled") for k, _ in choice_specs],
            Input(self.id("index-ready"), "id"),
        )
        def initialize(_):
            try:
                projection = data_index()
                rows = projection["rows"]
                options = [
                    [str(v) for v in sorted({c["size"] for r in rows for c in r["clusters"]})],
                    sorted({g["symbol"] for r in rows for g in r["clusterPointGroups"]}),
                    sorted({r["clusterLatticeSpaceGroup"] for r in rows}),
                ]
                options = [[{"label": "Any", "value": "all"}] + [
                    {"label": scientific_text(v, "point_group" if index == 1 else "space_group"),
                     "value": v, "search": v + " " + "".join(t["text"] for t in scientific_tokens(v, "point_group" if index == 1 else "space_group"))}
                    if index in {1, 2} else {"label": v, "value": v} for v in values]
                    for index, values in enumerate(options)]
                return ({"revision": projection["revision"], "ranges": projection.get("rangeDomains") or property_domains(rows, numeric_specs)}, "", *options,
                        *[False for _ in choice_specs])
            except Exception as error:
                logger.warning("Scientific index unavailable: %s", type(error).__name__)
                return ({"error": True}, "The complete scientific index could not be verified. No partial results are shown. Check the API connection and reload.",
                        *[[{"label": "Any", "value": "all"}] for _ in range(3)],
                        *[True for _ in choice_specs])

        @app.callback(
            *[Output(control_id, "value") for control_id in control_ids],
            *[Output(self.id(key + "Range"), prop) for key, _, _ in numeric_specs for prop in ["min", "max", "step", "marks", "disabled"]],
            Output(self.id("range-context"), "data"),
            Output(self.id("periodic-request"), "data"), Output(self.id("url-warning"), "children"),
            Output(self.id("example"), "value"),
            Input(self.id("reset"), "n_clicks"), Input("mp-url", "hash"), Input(self.id("index-ready"), "data"),
            Input(self.id("example"), "value"),
        )
        def restore(reset_clicks, url_hash, ready, example):
            if ctx.triggered_id == self.id("example") and not example:
                raise PreventUpdate
            try:
                resetting = ctx.triggered_id == self.id("reset")
                choosing_example = ctx.triggered_id == self.id("example")
                filters = (normalize({"query": identifier(example), "searchMode": "identifier"}) if choosing_example
                           else normalize({}) if resetting else url_state(url_hash)[0])
                warning = "" if resetting or choosing_example else retired_filter_warning(url_hash)
                if choosing_example or (filters["query"] and "elements" not in parse_qs((url_hash or "").lstrip("#"))):
                    filters["elements"] = text_elements(filters["query"], filters["searchMode"])
            except (ValueError, TypeError):
                filters, warning = normalize({}), "This search link is invalid or unsupported. Default filters are shown."
            request = {"key": [filters["query"], filters["searchMode"]],
                       "elements": filters["elements"], "revision": str(time.monotonic_ns())}
            values, properties, range_context = slider_settings(filters, (ready or {}).get("ranges", {}), numeric_specs)
            return (*[filters[key] for key in ui_control_keys if not key.endswith("Range")], *values,
                    *properties, range_context, request, warning, example if choosing_example else None)

        @app.callback(
            Output(self.id("periodic-context"), "enabledElements"), Output(self.id("search-context"), "data"),
            Input(self.id("search"), "value"), Input(self.id("searchMode"), "value"),
            Input(self.id("periodic-request"), "data"), Input(self.id("periodic"), "state"),
            Input(self.id("search"), "n_submit"),
            State(self.id("search-context"), "data"),
        )
        def synchronize_elements(query, mode, request, periodic_state, _submitted, previous):
            key = [(query or "").strip(), mode or "all"]
            request, previous = request or {}, previous or {}
            if request.get("key") == key and request.get("revision") != previous.get("request"):
                selected = elements({"enabledElements": request.get("elements", [])})
            elif previous.get("key") == key and ctx.triggered_id == self.id("periodic"):
                selected = elements(periodic_state)
                if selected == previous.get("elements"):
                    raise PreventUpdate
                # Keep the provider controlled, including manual edits. Otherwise
                # returning to the same automatic list can leave old UI choices.
                return selected, {**previous, "elements": selected}
            elif ctx.triggered_id in {self.id("search"), self.id("searchMode")} or previous.get("key") != key:
                # Even A -> B -> A edits replace prior manual choices; do not
                # mistake a returned-to query for an unchanged filter session.
                selected = text_elements(*key)
            else:
                raise PreventUpdate
            context = {"key": key, "request": request.get("revision"), "elements": selected}
            return selected, context

        def result_row(row):
            # Keep one size per cluster, including repeats. Point-group records
            # describe labels, not individual clusters: summarize distinct symbols
            # consistently without changing the underlying label records.
            point_groups = sorted({group["symbol"] for group in row["clusterPointGroups"]})
            fields = ["id", "identifier", "formula", "numberOfClusters", "predictedDimensionality", "energy_above_hull"]
            return {**{key: row[key] for key in fields},
                    "clusterSizes": [cluster["size"] for cluster in row["clusters"]],
                    "pointGroups": point_groups,
                    "scientificParts": {
                        "formula": scientific_tokens(row["formula"], "formula"),
                        "pointGroups": scientific_tokens(point_groups, "point_group"),
                        "energy_above_hull": scientific_tokens(display(row["energy_above_hull"]), "number"),
                    }}

        @app.callback(
            Output(self.id("results"), "rowData"), Output(self.id("result-count"), "children"),
            Output(self.id("page"), "data"), Output(self.id("page-label"), "children"),
            Output(self.id("previous"), "disabled"), Output(self.id("next"), "disabled"),
            Output(self.id("project-status"), "children"), Output(self.id("elements-label"), "children"),
            Output(self.id("statistics"), "children"),
            Output(self.id("data-availability"), "children"),
            *filter_inputs, Input(self.id("index-ready"), "data"),
            Input(self.id("previous"), "n_clicks"), Input(self.id("next"), "n_clicks"),
            State(self.id("page"), "data"), State(self.id("selection"), "data"),
        )
        def search(*args):
            values = args[:len(ui_control_keys)]
            range_context, search_context, ready, previous, next_click, page, selected = args[len(ui_control_keys):]
            if not ready:
                return [], "Loading…", 0, "", True, True, "", "", [], ""
            try:
                if ready.get("error"):
                    raise ValueError("Index unavailable")
                filters = form_state(values, range_context, search_context)
                rows, projection = matching_rows(filters), data_index()
                page = max(0, min(int(page or 0), max(0, (len(rows) - 1) // page_size)))
                if ctx.triggered_id == self.id("next"):
                    page = min(page + 1, max(0, (len(rows) - 1) // page_size))
                elif ctx.triggered_id == self.id("previous"):
                    page = max(0, page - 1)
                else:
                    page = 0
                block = rows[page * page_size:(page + 1) * page_size]
                grid = [result_row(row) for row in block]
                stats = [
                    ("Cluster materials", len(rows)), ("Search pairs", len({r["compoundSystem"] for r in rows})),
                    ("Isolated clusters", sum(r["allIsolated"] is True for r in rows)),
                    ("Stable materials", sum(r["energy_above_hull"] is not None and r["energy_above_hull"] < .01 for r in rows)),
                    ("Flat-band materials", sum(r["hasFlatData"] for r in rows)),
                    ("Battery materials", sum(r["hasBatteryData"] is True for r in rows)),
                ]
                stat_notes = {
                    "Isolated clusters": "Materials for which every contributed cluster is isolated.",
                    "Stable materials": "Materials with known energy above hull < 0.01 eV/atom; unknown values are excluded.",
                }
                cards = []
                for label, value in stats:
                    caption = scientific_text(label, "unit")
                    if label in stat_notes:
                        caption.title = stat_notes[label]
                    cards.append(html.Div([caption, html.Strong(f"{value:,}")],
                                          className="ce-stat", title=stat_notes.get(label)))
                return (grid, f"{len(rows):,} matches", page, f"Page {page + 1} of {max(1, (len(rows) + page_size - 1) // page_size)}",
                        page == 0, (page + 1) * page_size >= len(rows),
                        "",
                        "Elements: " + ", ".join(filters["elements"]) if filters["elements"] else "",
                        cards, availability_note(projection, rows))
            except Exception as error:
                logger.warning("Search failed: %s", type(error).__name__)
                message = "Unable to load the verified MP index." if ready.get("error") else "Invalid filter: check numeric bounds and selections."
                return [], "Unavailable", 0, "", True, True, message, "", [], ""

        app.clientside_callback(
            "function(rows,selected) {return (rows||[]).filter(row=>row.identifier===selected);}",
            Output(self.id("results"), "selectedRows"), Input(self.id("results"), "rowData"),
            Input(self.id("selection"), "data"),
        )

        @app.callback(
            Output(self.id("share-search"), "href"), *filter_inputs,
            Input(self.id("selection"), "data"),
        )
        def search_link(*args):
            try:
                return share_url(form_state(args[:-3], args[-3], args[-2]), args[-1])
            except (ValueError, TypeError):
                return ""

        @app.callback(
            Output(self.id("selection"), "data"),
            Input(self.id("results"), "cellClicked"), Input(self.id("example"), "value"), Input("mp-url", "hash"),
        )
        def select(cell, example, url_hash):
            if ctx.triggered_id == self.id("results") and cell:
                value = next((r["identifier"] for r in data_index()["rows"] if r["id"] == cell.get("rowId")), "invalid")
            elif ctx.triggered_id == self.id("example"):
                if not example:
                    raise PreventUpdate
                value = example
            else:
                try:
                    value = url_state(url_hash)[1]
                except (TypeError, ValueError):
                    value = "mp-1003545"
            try:
                value = identifier(value)
            except ValueError:
                value = "invalid"
            return value


        @app.callback(Output(self.id("material-response"), "data"), Input(self.id("selection"), "data"))
        def fetch_material(mid):
            if not mid:
                raise PreventUpdate
            try:
                return material_payload(mid)
            except Exception as error:
                logger.warning("Material read failed: %s", type(error).__name__)
                return {"identifier": mid, "error": True}

        @app.callback(
            Output(self.id("material-details"), "children"), Output(self.id("contribution-tables"), "children"),
            Output(self.id("structure-status"), "children"), Output(self.id("selected-badge"), "children"),
            Input(self.id("material-response"), "data"), Input(self.id("selection"), "data"),
        )
        def render_material(payload, mid):
            if not payload or payload.get("identifier") != mid:
                if ctx.triggered_id == self.id("selection"):
                    return "Loading selected material…", [], "", mid or ""
                raise PreventUpdate
            if payload.get("error"):
                return html.Div("This material could not be loaded from the contributed dataset. Check the identifier and connection.",
                                className="notification is-warning"), [], "", mid
            row, native = payload["row"], payload.get("native") or {}

            def properties(entries):
                return html.Dl([html.Div([
                    html.Dt(scientific_text(entry[0], "unit"), title=entry[3] if len(entry) > 3 else None),
                    html.Dd(scientific_text(display(entry[1]), entry[2] if len(entry) > 2 else "number")),
                ]) for entry in entries], className="ce-properties")

            def external(label, url):
                return html.A(label, href=url, target="_blank", rel="noopener noreferrer")

            cards = [
                html.Div([
                    html.H3(scientific_text(row["formula"], "formula"), className="title is-3"),
                    html.Div([
                        external("Open MP material", f"https://materialsproject.org/materials/{row['nativeIdentifier']}"),
                        external("Open contribution", f"https://next-gen.materialsproject.org/contribs/contributions/{row['id']}"),
                        html.A("Share this material", href=share_url(normalize({}), mid)),
                        *icsd_links(native),
                    ], className="ce-links"),
                    properties([
                        ("MP ID", mid),
                        ("Search pair", row["compoundSystem"]), ("Clusters", row["numberOfClusters"]),
                        ("Cluster sizes", row["clusterSizes"]), ("Cluster point groups", row["pointGroups"], "point_group", "Each distinct recorded point group is shown once; not one entry per cluster."),
                        ("Sub-lattice space group", row["clusterLatticeSpaceGroup"], "space_group"),
                        ("Sub-lattice dimension", row["predictedDimensionality"]),
                        ("Min. mean distance (Å)", row["minimumAverageDistance"]),
                        ("Polar class", row["isPolar"]), ("Piezoelectric class", row["isPiezoelectric"], "text", "Permitted by crystal symmetry; not a measured response."),
                        ("Enantiomorphic class", row["isEnantiomorphic"]),
                    ]),
                ], className="ce-detail-card"),
                html.Div([
                    html.H3("Materials Project", className="title is-5"),
                    properties([
                        ("Band gap (eV)", row["band_gap"]), ("Energy above hull (eV/atom)", row["energy_above_hull"]),
                        ("Formation energy (eV/atom)", row["formation_energy_per_atom"]),
                        ("Total magnetization (μB/cell)", row["total_magnetization"]),
                        ("Crystal space group", (row.get("nativeSymmetry") or {}).get("symbol"), "space_group"),
                        ("Battery material", row["hasBatteryData"], "text", "Based on the contributed battery snapshot; current MP battery records are fetched separately."),
                    ]),
                    external("Open MP Battery Explorer", "https://materialsproject.org/batteries"),
                ], className="ce-detail-card"),
            ]
            if row["hasFlatData"]:
                flat = row["flatBand"]
                labels = {"sublatticeElement": "Sublattice element", "numberOfFlatBands": "Flat bands", "sitesInSublattice": "Sites",
                          "latticeDimensionalities": "Dimensions", "latticeIds": "Lattice IDs", "remainsFlatWithDecay": "Flat with decay"}
                cards.append(html.Div([
                    html.H3("Flat bands", className="title is-5"),
                    properties([(label, flag(flat.get(key)) if key == "remainsFlatWithDecay" else flat.get(key)) for key, label in labels.items()]),
                    external("Neves et al. (2024)", "https://doi.org/10.1038/s41524-024-01220-x"),
                ], className="ce-detail-card"))
            tables = []
            for name in ["clusters", "clusterPointGroups"]:
                rows = row[name]
                columns = [column for column in rows[0] if column != "materialId"]
                tables.append(html.Section([
                    html.H3("Clusters" if name == "clusters" else "Cluster point groups", className="title is-5"),
                    html.Div(html.Table([
                        html.Thead(html.Tr([html.Th(scientific_text(table_labels[column], "unit")) for column in columns])),
                        html.Tbody([html.Tr([html.Td(scientific_text(display(record[column]), "point_group" if name == "clusterPointGroups" and column == "symbol" else "number")) for column in columns]) for record in rows]),
                    ], className="table is-fullwidth is-striped"), className="table-container"),
                ], className="ce-table-section", **{"data-table": name}))
            return html.Div(cards, className="ce-detail-grid"), tables, payload.get("notice") or "", mid

        def csv_text(records, columns):
            output = io.StringIO()
            writer = csv.DictWriter(output, fieldnames=columns, extrasaction="ignore")
            writer.writeheader()
            for row in records:
                safe = {}
                for key in columns:
                    value = row.get(key)
                    if isinstance(value, (dict, list, tuple)):
                        value = json.dumps(value, ensure_ascii=False, sort_keys=True)
                    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
                        value = "'" + value
                    safe[key] = value
                writer.writerow(safe)
            return output.getvalue()

        @app.callback(
            Output(self.id("download"), "data"), Output(self.id("export-status"), "children"),
            Input(self.id("export"), "n_clicks"), Input(self.id("export-tables"), "n_clicks"),
            *filter_states, prevent_initial_call=True,
        )
        def export(csv_clicks, table_clicks, *args):
            try:
                filters = form_state(args[:-2], args[-2], args[-1])
                rows, projection = matching_rows(filters), data_index()
                columns = ["id", "identifier", "nativeIdentifier", "formula", "compoundSystem", "elements", "numberOfClusters",
                           "clusterSizes", "pointGroups", "clusterLatticeSpaceGroup", "predictedDimensionality", "minimumAverageDistance",
                           "allIsolated", "isPolar", "isPiezoelectric", "isEnantiomorphic", "hasFlatData", "hasBatteryData",
                           "band_gap", "energy_above_hull", "formation_energy_per_atom", "total_magnetization",
                           "nativeAvailable", "deprecated", "flatBand"]
                materials = csv_text(rows, columns)
                if ctx.triggered_id == self.id("export"):
                    return dcc.send_string(materials, "cluster_explorer_matches.csv"), f"Last export: all {len(rows):,} materials matching the filters at download time."
                manifest = {
                    "project": project_key, "schema": "cluster-explorer-export-v1", "indexRevision": projection["revision"],
                    "indexBuiltAt": projection["builtAt"], "exportedAt": datetime.now(timezone.utc).isoformat(),
                    "diagnostics": {"coldIndexSeconds": projection["coldSeconds"], "nativeBatchErrors": projection["nativeErrors"]},
                    "filters": filters, "materials": len(rows), "nativeKnown": sum(r["nativeAvailable"] for r in rows),
                    "units": {"averageDistance": "angstrom", "minimumAverageDistance": "angstrom", "band_gap": "eV",
                              "energy_above_hull": "eV/atom", "formation_energy_per_atom": "eV/atom", "total_magnetization": "mu_B/cell"},
                    "semantics": "Size and connectivity match one cluster row; point groups are material-level coexistence.",
                    "references": ["https://github.com/RajbanulAkhond/Cluster_Finder", "https://arxiv.org/abs/2601.04460", "https://doi.org/10.1038/s41524-024-01220-x"],
                    "sources": [{"identifier": r["identifier"], "contributionId": r["id"], "lastModified": r["lastModified"], "tableChecksums": r["tableChecksums"]} for r in rows],
                }
                buffer = io.BytesIO()
                with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                    archive.writestr("materials.csv", materials)
                    for name, fields in [("clusters", ["materialId", "size", "averageDistance", "elements", "isExtended", "isShared"]),
                                         ("clusterPointGroups", ["materialId", "label", "symbol"])]:
                        archive.writestr(name + ".csv", csv_text([child for r in rows for child in r[name]], fields))
                    archive.writestr("provenance.json", json.dumps(manifest, indent=2))
                return dcc.send_bytes(buffer.getvalue(), "cluster_explorer_matches.zip"), f"Last export: {len(rows):,} materials with both tables and provenance."
            except Exception as error:
                logger.warning("Export unavailable: %s", type(error).__name__)
                return dash.no_update, "Export failed: verify filters and index availability."


        @app.callback(
            Output(self.id("viewer-response"), "data"),
            Input(self.id("material-response"), "data"), Input(self.id("selection"), "data"),
            *[Input(self.id("supercell-" + axis), "value") for axis in "xyz"],
            Input(self.id("representation"), "value"), Input(self.id("colors"), "value"),
            Input(self.id("atom-scale"), "value"), Input(self.id("bond-scale"), "value"), Input(self.id("draw"), "value"),
            Input(self.id("element-colors"), "data"),
        )
        def render_crystal(payload, mid, x, y, z, representation, colors, atom_scale, bond_scale, draw, element_colors):
            color_pairs = sorted(element_colors.items()) if isinstance(element_colors, dict) else []
            response = {"identifier": mid, "params": [x, y, z, representation, colors, atom_scale, bond_scale, draw, color_pairs]}
            if not payload or payload.get("identifier") != mid:
                if ctx.triggered_id == self.id("selection"):
                    return {**response, "error": "Loading selected crystal…"}
                raise PreventUpdate
            if payload.get("error"):
                return {**response, "error": "No crystal is available for this selection."}
            try:
                dims = supercell_dimensions([x, y, z])
                source = material_payload(mid)
                raw = source.get("referenceStructure")
                if raw:
                    cluster_details, highlight_warning = verified_cluster_details(mid, source["row"], Structure.from_dict(raw))
                else:
                    cluster_details, highlight_warning = {}, "Cluster highlighting isn't available for this material"
                cluster_sites = set(cluster_details)
                graph = StructureGraph.from_dict(copy.deepcopy(display_graph(mid, dims, source.get("coreStructureId"))))
                scene, chips = scene_from_graph(graph, representation, colors, atom_scale, bond_scale, draw, cluster_sites, cluster_details, element_colors)
                status = f"{len(graph.structure):,} sites · supercell {dims[0]}×{dims[1]}×{dims[2]}"
                if "labels" in draw and len(graph.structure) > 256:
                    status += " · labels limited to the first 256 sites"
                if "magmoms" in draw and "magmom" not in graph.structure.site_properties:
                    status += " · site magnetic moments unavailable"
                # Browser-side updates use this key to reject stale responses,
                # clean obsolete label overlays and preserve camera-only state.
                scene_key = hashlib.sha256(json.dumps([mid, source.get("coreStructureId"), dims, scene], sort_keys=True, cls=MontyEncoder).encode()).hexdigest()
                def tag_atoms(node):
                    if node.get("ceElement"):
                        node["ceViewTag"] = scene_key
                    for child in node.get("contents", []):
                        tag_atoms(child)
                tag_atoms(scene)
                return {**response, "scene": scene, "sceneKey": scene_key,
                        "coreStructureId": source.get("coreStructureId"), "structureSource": source["structureSource"],
                        "legend": chips, "status": status, "rotate": "rotate" in draw,
                        "highlightWarning": highlight_warning, "highlightedParentSites": len(cluster_sites)}
            except ValueError as error:
                return {**response, "error": str(error)}
            except Exception as error:
                logger.warning("Crystal rendering failed: %s", type(error).__name__)
                return {**response, "error": "Crystal preview is unavailable. Contributed data remain accessible."}

        @app.callback(Output(self.id("highlight-status"), "children"),
            Input(self.id("viewer-response"), "data"), Input(self.id("selection"), "data"))
        def highlight_notice(response, mid):
            if not response or response.get("identifier") != mid:
                return ""
            return response.get("highlightWarning", "Cluster highlighting isn't available for this material" if response.get("error") else "")

        app.clientside_callback(
            dash.ClientsideFunction(namespace="cluster_explorer", function_name="presentViewer"),
            Output(self.id("crystal_scene"), "data"), Output(self.id("crystal_legend_container"), "children"),
            Output(self.id("viewer-wrapper"), "style"), Output(self.id("viewer-status"), "children"),
            Output(self.id("rotation-tick"), "disabled"),
            Output(self.id("crystal_scene"), "toggleVisibility"), Output(self.id("crystal_scene"), "customCameraState"),
            Output(self.id("viewer-applied"), "data"), Output(self.id("viewer-wrapper"), "data-scene-key"),
            Input(self.id("viewer-response"), "data"), Input(self.id("selection"), "data"),
            *[Input(self.id("supercell-" + axis), "value") for axis in "xyz"],
            Input(self.id("representation"), "value"), Input(self.id("colors"), "value"),
            Input(self.id("atom-scale"), "value"), Input(self.id("bond-scale"), "value"), Input(self.id("draw"), "value"),
            Input(self.id("element-colors"), "data"), Input(self.id("crystal_scene"), "selectedObject"),
            Input(self.id("rotation-tick"), "n_intervals"), Input(self.id("camera"), "value"),
            Input(self.id("reset-viewer"), "n_clicks"), State(self.id("crystal_scene"), "currentCameraState"),
            State(self.id("viewer-applied"), "data"),
        )

        app.clientside_callback(
            dash.ClientsideFunction(namespace="cluster_explorer", function_name="orientationCompass"),
            Output(self.id("orientation-axes"), "src"), Output(self.id("orientation-axes"), "style"),
            Input(self.id("crystal_scene"), "currentCameraState"), Input(self.id("draw"), "value"),
        )

        @app.callback(
            *[Output(self.id("supercell-" + axis), "value") for axis in "xyz"],
            Output(self.id("representation"), "value"), Output(self.id("colors"), "value"),
            Output(self.id("atom-scale"), "value"), Output(self.id("bond-scale"), "value"),
            Output(self.id("draw"), "value"), Output(self.id("camera"), "value"),
            Output(self.id("element-colors"), "data"),
            Input(self.id("reset-viewer"), "n_clicks"), prevent_initial_call=True,
        )
        def reset_viewer(_):
            return 1, 1, 1, "Default", "VESTA", 1, 1, ["atoms", "bonds", "unit_cell", "legend", "clusters"], "Perspective", {}

        @app.callback(Output(self.id("draw"), "options"), Input(self.id("representation"), "value"))
        def viewer_options(representation):
            return self.viewer_draw_options(representation)

        @app.callback(
            Output(self.id("structure-download"), "data"),
            Input(self.id("export-cif"), "n_clicks"), Input(self.id("export-structure"), "n_clicks"),
            Input(self.id("export-material"), "n_clicks"), State(self.id("selection"), "data"),
            *[State(self.id("supercell-" + axis), "value") for axis in "xyz"], prevent_initial_call=True,
        )
        def structure_export(cif_clicks, structure_clicks, material_clicks, mid, x, y, z):
            try:
                if ctx.triggered_id == self.id("export-material"):
                    payload = material_payload(identifier(mid))
                    return dcc.send_string(json.dumps({k: v for k, v in payload.items() if k not in {"native", "referenceStructure"}}, indent=2), f"{mid}_contribution.json")
                dims = supercell_dimensions([x, y, z])
                payload = material_payload(identifier(mid))
                structure = StructureGraph.from_dict(copy.deepcopy(display_graph(mid, dims, payload.get("coreStructureId")))).structure
                structure.remove_site_property("_ce_parent_site")
                if ctx.triggered_id == self.id("export-cif"):
                    return dcc.send_string(structure.to(fmt="cif"), f"{mid}_{x}x{y}x{z}.cif")
                return dcc.send_string(json.dumps(structure.as_dict()), f"{mid}_{x}x{y}x{z}.json")
            except Exception:
                raise PreventUpdate

        @app.callback(
            Output(self.id("image-download"), "data"), Input(self.id("crystal_scene"), "imageDataTimestamp"),
            State(self.id("crystal_scene"), "imageData"), State(self.id("selection"), "data"), prevent_initial_call=True,
        )
        def download_image(timestamp, data, mid):
            if not data or not isinstance(data, str) or len(data) > 25000000:
                raise PreventUpdate
            return {"content": data.split(",")[-1], "filename": f"{identifier(mid)}_crystal.png", "type": "image/png", "base64": True}


        @app.callback(
            Output(self.id("battery-response"), "data"), Input(self.id("material-response"), "data"),
            Input(self.id("selection"), "data"),
        )
        def load_battery(material, mid):
            if not material or material.get("identifier") != mid:
                raise PreventUpdate
            if material.get("error"):
                return {"identifier": mid, "unavailable": True}
            try:
                return {"identifier": mid, **battery_payload(identifier(mid))}
            except Exception as error:
                logger.warning("Battery lookup unavailable: %s", type(error).__name__)
                return {"identifier": mid, "error": True}

        @app.callback(
            Output(self.id("battery-details"), "children"), Input(self.id("battery-response"), "data"),
            Input(self.id("selection"), "data"),
        )
        def render_battery(response, mid):
            if not response or response.get("identifier") != mid:
                if ctx.triggered_id in {self.id("selection"), None}:
                    return html.Div([html.P("Loading battery data…", className="help"),
                                     html.Progress(className="progress is-small", **{"aria-label": "Loading battery data"})])
                raise PreventUpdate
            if response.get("unavailable"):
                return []
            if response.get("error"):
                return html.P("Battery data could not be retrieved.", className="help")
            docs = response["rows"]
            warnings = [html.P(message, className="help") for message in response.get("warnings", [])]
            if not docs:
                message = ("No battery records could be confirmed because a lookup is unavailable."
                           if warnings else "No current MP battery records.")
                return html.Div([html.P(message, className="help"), *warnings])
            fields = [("type", "Type"), ("battery_formula", "Formula"), ("working_ion", "Ion"),
                      ("thermo_type", "Energy model"), ("average_voltage", "Voltage (V)"), ("capacity_grav", "Capacity (mAh/g)")]
            return html.Div([
                html.H3("Battery data", className="title is-5", title=f"{len(docs)} current MP electrode models, matched by material ID."),
                *warnings,
                html.Div(html.Table([html.Thead(html.Tr([html.Th(scientific_text(label, "unit")) for key, label in fields])),
                                    html.Tbody([html.Tr([html.Td(scientific_text(display(doc.get(key)), "formula" if key == "battery_formula" else "ion" if key == "working_ion" else "number")) for key, label in fields]) for doc in docs])],
                                   className="table is-fullwidth is-striped"), className="table-container"),
            ])
