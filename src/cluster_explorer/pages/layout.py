"""Search, filters, results and material layout; no data acquisition."""

import dash_ag_grid as dag
import dash_mp_components as mpc
from dash import dcc, html


def build_layout(view):
    def field(label, control, title=None, className="field"):
        return html.Div(
            [
                html.Label(
                    view.scientific_text(label, "unit"),
                    className="label",
                    title=title,
                    htmlFor=control.id if isinstance(control, dcc.Input) else None,
                ),
                control,
            ],
            className=className,
        )

    def dropdown(key, options, value="all", **kwargs):
        return dcc.Dropdown(
            id=view.id(key),
            options=[{"label": a, "value": b} for a, b in options],
            value=value,
            clearable=False,
            optionHeight=44,
            maxHeight=264,
            **kwargs,
        )

    bool_options = [
        ("Any", "all"),
        ("Yes", "true"),
        ("No", "false"),
        ("Unknown", "unknown"),
    ]
    choice_options = {
        "connectivity": [
            ("Any", "all"),
            ("Isolated", "isolated"),
            ("Extended", "extended"),
            ("Shared", "shared"),
        ],
        **{key: bool_options for key in ["polar", "piezoelectric", "enantiomorphic"]},
    }
    advanced = [
        field(
            label,
            dropdown(key, choice_options.get(key, [("Any", "all")]), disabled=True),
        )
        for key, label in view.choice_filters
    ]
    ranges = [
        html.Div(
            [
                html.Label(
                    view.scientific_text(label, "unit"),
                    className="label",
                    title="Full ranges include unknown values; narrowed ranges exclude them.",
                ),
                dcc.RangeSlider(
                    id=view.id(key + "Range"),
                    min=0,
                    max=1,
                    step=0.001,
                    value=[0, 1],
                    marks={},
                    allowCross=False,
                    updatemode="mouseup",
                    disabled=True,
                    className="ce-property-slider",
                ),
                html.Div(id=view.id(key + "RangeValue"), className="ce-range-value"),
            ],
            className="field ce-property-range",
            role="group",
            **{"aria-label": label},
        )
        for key, label, _ in view.numeric_filters
    ]

    return html.Div(
        [
            html.Header(
                [
                    html.Div(
                        [
                            html.H1("Cluster Explorer", className="title is-2"),
                            html.P(
                                "Transition-metal clusters in Materials Project crystals, with cluster geometry, symmetry, dimensionality, and flat-band data.",
                                className="subtitle is-6",
                            ),
                        ]
                    ),
                ],
                className="ce-header",
            ),
            html.Div(id=view.id("project-status"), className="ce-project-status"),
            html.Div(id=view.id("index-warning"), className="help"),
            html.Div(id=view.id("url-warning"), className="help", role="status"),
            html.Div(
                [
                    html.Section(
                        [
                            html.Div(
                                [
                                    html.Div(
                                        [
                                            html.Button(
                                                "Search",
                                                id=view.id("tab-search"),
                                                className="button ce-tab is-active",
                                                role="tab",
                                                **{
                                                    "aria-selected": "true",
                                                    "aria-controls": view.id(
                                                        "search-panel"
                                                    ),
                                                },
                                            ),
                                            html.Button(
                                                [
                                                    "Filters",
                                                    html.Span(
                                                        id=view.id("filter-count")
                                                    ),
                                                ],
                                                id=view.id("tab-filters"),
                                                className="button ce-tab",
                                                role="tab",
                                                **{
                                                    "aria-selected": "false",
                                                    "aria-controls": view.id(
                                                        "filters-panel"
                                                    ),
                                                },
                                            ),
                                        ],
                                        role="tablist",
                                        **{"aria-label": "Search and filters"},
                                    ),
                                    html.Button(
                                        "Reset filters",
                                        id=view.id("reset"),
                                        className="button is-light",
                                    ),
                                ],
                                className="ce-filter-actions ce-search-toolbar",
                            ),
                            html.Div(
                                [
                                    html.Div(
                                        [
                                            field(
                                                "Examples",
                                                dcc.Dropdown(
                                                    id=view.id("example"),
                                                    value=None,
                                                    placeholder="Choose…",
                                                    optionHeight=44,
                                                    maxHeight=264,
                                                    options=[
                                                        {
                                                            "label": html.Span(
                                                                [
                                                                    view.scientific_text(
                                                                        formula,
                                                                        "formula",
                                                                    ),
                                                                    f" · {mid}",
                                                                ]
                                                            ),
                                                            "value": mid,
                                                            "search": f"{formula} {mid}",
                                                        }
                                                        for mid, formula in [
                                                            ("mp-29950", "Nb3Cl8"),
                                                            ("mp-4474", "V4GaS8"),
                                                            (
                                                                "mp-673706",
                                                                "Li7(Mo3Se4)4",
                                                            ),
                                                        ]
                                                    ],
                                                ),
                                            ),
                                            field(
                                                "Search",
                                                dcc.Input(
                                                    id=view.id("search"),
                                                    type="text",
                                                    debounce=0.35,
                                                    className="input",
                                                    placeholder="e.g. Nb3Cl8, mp-1003545, Mn-O",
                                                    maxLength=120,
                                                ),
                                            ),
                                            field(
                                                "Search in",
                                                dropdown(
                                                    "searchMode",
                                                    [
                                                        ("All fields", "all"),
                                                        ("Formula", "formula"),
                                                        ("MP ID", "identifier"),
                                                        ("Chemical system", "chemical"),
                                                    ],
                                                ),
                                            ),
                                        ],
                                        className="ce-search-fields",
                                    ),
                                    html.Details(
                                        [
                                            html.Summary(
                                                "Elements",
                                                className="ce-periodic-summary",
                                                title="Match all selected elements.",
                                            ),
                                            html.Div(
                                                mpc.PeriodicContext(
                                                    mpc.PeriodicTableInput(
                                                        id=view.id("periodic"),
                                                        maxElementSelectable=8,
                                                        forceTableLayout="compact",
                                                    ),
                                                    id=view.id("periodic-context"),
                                                    enabledElements=[],
                                                    forwardOuterChange=True,
                                                ),
                                                id=view.id("periodic-host"),
                                            ),
                                        ],
                                        className="ce-periodic",
                                        open=True,
                                    ),
                                ],
                                id=view.id("search-panel"),
                                role="tabpanel",
                                **{"aria-labelledby": view.id("tab-search")},
                            ),
                            html.Div(
                                [
                                    html.Div(
                                        [
                                            field(
                                                "Additional data",
                                                dcc.Dropdown(
                                                    id=view.id("availability"),
                                                    value="all",
                                                    clearable=False,
                                                    optionHeight=44,
                                                    maxHeight=264,
                                                    options=[
                                                        {"label": a, "value": b}
                                                        for a, b in [
                                                            ("All materials", "all"),
                                                            (
                                                                "Flat-band materials",
                                                                "flat",
                                                            ),
                                                            (
                                                                "Battery materials",
                                                                "battery",
                                                            ),
                                                            (
                                                                "Flat bands + battery",
                                                                "both",
                                                            ),
                                                        ]
                                                    ],
                                                ),
                                            ),
                                            field(
                                                "Sub-lattice dimension",
                                                dcc.Dropdown(
                                                    id=view.id("dimension"),
                                                    value=[],
                                                    multi=True,
                                                    placeholder="Any",
                                                    optionHeight=44,
                                                    maxHeight=264,
                                                    options=[
                                                        {"label": d, "value": d}
                                                        for d in [
                                                            "0D",
                                                            "1D",
                                                            "2D",
                                                            "3D",
                                                        ]
                                                    ],
                                                ),
                                            ),
                                            html.Details(
                                                [
                                                    html.Summary("Clusters & symmetry"),
                                                    *advanced,
                                                ],
                                                className="ce-filter-group",
                                            ),
                                            html.Details(
                                                [
                                                    html.Summary("Property ranges"),
                                                    *ranges,
                                                ],
                                                className="ce-filter-group",
                                            ),
                                        ],
                                        className="ce-filter-grid",
                                    )
                                ],
                                id=view.id("filters-panel"),
                                role="tabpanel",
                                style={"display": "none"},
                                **{"aria-labelledby": view.id("tab-filters")},
                            ),
                            html.Div(
                                id=view.id("elements-label"),
                                className="help is-sr-only",
                            ),
                            html.Div(
                                id=view.id("active-criteria"),
                                className="ce-criteria",
                                role="group",
                                **{"aria-label": "Active search criteria"},
                            ),
                        ],
                        className="box ce-search-controls",
                    ),
                    dcc.Loading(
                        [
                            dcc.Store(id=view.id("index-ready")),
                            html.Div(
                                id=view.id("statistics"),
                                className="ce-statistics",
                                role="status",
                            ),
                        ],
                        id=view.id("index-loading"),
                        type="dot",
                        color="#328086",
                        delay_show=200,
                        parent_style={"minHeight": "3rem"},
                        target_components={
                            view.id("index-ready"): "data",
                            view.id("statistics"): "children",
                        },
                    ),
                    html.Section(
                        [
                            html.Div(
                                [
                                    html.H2(
                                        "Matched cluster materials",
                                        className="title is-4",
                                    ),
                                    html.Span(
                                        id=view.id("result-count"),
                                        className="tag is-light",
                                    ),
                                ],
                                className="ce-section-heading",
                            ),
                            html.Div(
                                [
                                    field(
                                        "Sort by",
                                        dropdown(
                                            "sort",
                                            [
                                                ("MP ID", "identifier"),
                                                ("Formula", "formula"),
                                                ("Clusters", "numberOfClusters"),
                                                ("Cluster size", "smallestClusterSize"),
                                                ("Band gap", "band_gap"),
                                                (
                                                    "Energy above hull",
                                                    "energy_above_hull",
                                                ),
                                                (
                                                    "Minimum mean distance",
                                                    "minimumAverageDistance",
                                                ),
                                            ],
                                            value="identifier",
                                        ),
                                    ),
                                    field(
                                        "Direction",
                                        dropdown(
                                            "direction",
                                            [
                                                ("Ascending", "asc"),
                                                ("Descending", "desc"),
                                            ],
                                            value="asc",
                                        ),
                                    ),
                                ],
                                className="ce-sort",
                            ),
                            html.Div(
                                id=view.id("empty-results"),
                                className="ce-empty-results",
                                role="status",
                            ),
                            dcc.Loading(
                                dag.AgGrid(
                                    id=view.id("results"),
                                    rowData=[],
                                    columnDefs=[
                                        {
                                            "field": "identifier",
                                            "headerName": "MP ID",
                                            "minWidth": 140,
                                        },
                                        {
                                            "field": "formula",
                                            "headerName": "Formula",
                                            "minWidth": 140,
                                            "cellRenderer": "CEScientificText",
                                        },
                                        {
                                            "field": "numberOfClusters",
                                            "headerName": "Clusters",
                                            "minWidth": 100,
                                            "maxWidth": 110,
                                        },
                                        {
                                            "field": "clusterSizes",
                                            "headerName": "Cluster sizes",
                                            "minWidth": 130,
                                            "headerTooltip": "One size per contributed cluster; repeated sizes are retained.",
                                            "wrapText": True,
                                            "autoHeight": True,
                                            "valueFormatter": {
                                                "function": "params.value == null || params.value.length === 0 ? '—' : params.value.join(', ')"
                                            },
                                        },
                                        {
                                            "field": "pointGroups",
                                            "headerName": "Cluster point groups",
                                            "minWidth": 150,
                                            "headerTooltip": "Each distinct recorded point group is shown once; not a one-to-one assignment to individual clusters.",
                                            "wrapText": True,
                                            "autoHeight": True,
                                            "cellRenderer": "CEScientificText",
                                            "valueFormatter": {
                                                "function": "params.value == null || params.value.length === 0 ? '—' : params.value.join(', ')"
                                            },
                                        },
                                        {
                                            "field": "predictedDimensionality",
                                            "headerName": "Dimension",
                                            "minWidth": 110,
                                            "maxWidth": 120,
                                        },
                                        {
                                            "field": "energy_above_hull",
                                            "headerName": "Energy above the hull",
                                            "minWidth": 160,
                                            "cellRenderer": "CEScientificText",
                                            "headerTooltip": "Energy above hull in eV/atom.",
                                        },
                                    ],
                                    defaultColDef={
                                        "flex": 1,
                                        "sortable": False,
                                        "resizable": True,
                                        "wrapHeaderText": True,
                                        "autoHeaderHeight": True,
                                    },
                                    getRowId="params.data.id",
                                    dashGridOptions={
                                        "rowSelection": {
                                            "mode": "singleRow",
                                            "checkboxes": False,
                                            "enableClickSelection": True,
                                        }
                                    },
                                    className="ag-theme-quartz",
                                    style={"height": "360px"},
                                ),
                                id=view.id("results-loading"),
                                type="dot",
                                color="#328086",
                                delay_show=200,
                                target_components={view.id("results"): "rowData"},
                            ),
                            html.Div(
                                [
                                    html.Button(
                                        "Previous",
                                        id=view.id("previous"),
                                        className="button is-small",
                                        disabled=True,
                                    ),
                                    html.Span(id=view.id("page-label")),
                                    html.Button(
                                        "Next",
                                        id=view.id("next"),
                                        className="button is-small",
                                    ),
                                    html.Button(
                                        "Download CSV",
                                        id=view.id("export"),
                                        className="button is-small is-link is-light",
                                        title="All matching materials.",
                                    ),
                                    html.Button(
                                        "Download ZIP",
                                        id=view.id("export-tables"),
                                        className="button is-small",
                                        title="All matching materials, contribution tables and source metadata.",
                                    ),
                                ],
                                className="ce-pagination",
                            ),
                            html.A(
                                "Share search",
                                id=view.id("share-search"),
                                className="ce-share",
                            ),
                            html.Div(
                                id=view.id("export-status"),
                                className="help",
                                role="status",
                            ),
                        ],
                        className="box",
                    ),
                ],
                className="ce-search-layout",
            ),
            html.Section(
                [
                    html.Div(
                        [
                            html.H2(
                                "Selected cluster material", className="title is-4"
                            ),
                            html.Span(
                                id=view.id("selected-badge"),
                                className="tag is-link is-light",
                            ),
                        ],
                        className="ce-section-heading",
                    ),
                    dcc.Loading(
                        [
                            dcc.Store(id=view.id("material-response")),
                            html.Div(id=view.id("material-details")),
                        ],
                        id=view.id("material-loading"),
                        type="dot",
                        color="#328086",
                        delay_show=200,
                        parent_style={"minHeight": "3rem"},
                        target_components={
                            view.id("material-response"): "data",
                            view.id("material-details"): "children",
                        },
                    ),
                    html.Div(
                        id=view.id("structure-status"), className="ce-structure-status"
                    ),
                    html.Details(
                        [
                            html.Summary("Viewer settings"),
                            html.Div(
                                [
                                    html.Fieldset(
                                        [
                                            html.Legend("Supercell", className="label"),
                                            html.Div(
                                                [
                                                    field(
                                                        axis.upper(),
                                                        dcc.Input(
                                                            id=view.id(
                                                                "supercell-" + axis
                                                            ),
                                                            type="number",
                                                            min=1,
                                                            max=3,
                                                            step=1,
                                                            value=1,
                                                            debounce=True,
                                                            className="input",
                                                        ),
                                                    )
                                                    for axis in "xyz"
                                                ],
                                                className="ce-supercell-axes",
                                            ),
                                        ],
                                        className="ce-supercell",
                                    ),
                                    field(
                                        "Style",
                                        dropdown(
                                            "representation",
                                            [
                                                ("Default", "Default"),
                                                ("Ball & stick", "Ball and Stick"),
                                                ("Space filling", "Space Filling"),
                                                ("Wireframe", "Wireframe"),
                                            ],
                                            value="Default",
                                        ),
                                    ),
                                    field(
                                        "Colors",
                                        dropdown(
                                            "colors",
                                            [
                                                ("VESTA", "VESTA"),
                                                ("Jmol", "Jmol"),
                                                ("Colorblind-safe", "accessible"),
                                            ],
                                            value="VESTA",
                                        ),
                                    ),
                                    field(
                                        "View",
                                        dropdown(
                                            "camera",
                                            [
                                                ("Z-up", "Perspective"),
                                                ("Along X", "Cartesian X"),
                                                ("Along Y", "Cartesian Y"),
                                                ("Along Z", "Cartesian Z"),
                                            ],
                                            value="Perspective",
                                        ),
                                    ),
                                    field(
                                        "Atom size",
                                        dcc.Slider(
                                            id=view.id("atom-scale"),
                                            min=0.1,
                                            max=2,
                                            step=0.1,
                                            value=1,
                                            marks={0.1: ".1", 1: "1", 2: "2"},
                                        ),
                                        className="field ce-viewer-scale",
                                    ),
                                    field(
                                        "Bond width",
                                        dcc.Slider(
                                            id=view.id("bond-scale"),
                                            min=0.5,
                                            max=4,
                                            step=0.1,
                                            value=1,
                                            marks={0.5: ".5", 1: "1", 4: "4"},
                                        ),
                                        className="field ce-viewer-scale",
                                    ),
                                    html.Div(
                                        [
                                            html.Label("Show", className="label"),
                                            dcc.Checklist(
                                                id=view.id("draw"),
                                                options=view.viewer_draw_options(
                                                    "Default"
                                                ),
                                                value=[
                                                    "atoms",
                                                    "bonds",
                                                    "unit_cell",
                                                    "legend",
                                                    "clusters",
                                                ],
                                                className="ce-checklist",
                                                labelStyle={
                                                    "display": "flex",
                                                    "alignItems": "center",
                                                    "gap": ".4rem",
                                                },
                                            ),
                                        ],
                                        className="field ce-viewer-display",
                                    ),
                                ],
                                className="ce-viewer-controls",
                            ),
                            html.Div(
                                [
                                    html.Button(
                                        "Reset viewer",
                                        id=view.id("reset-viewer"),
                                        className="button is-small",
                                    ),
                                    html.Button(
                                        "Download CIF",
                                        id=view.id("export-cif"),
                                        className="button is-small",
                                    ),
                                    html.Button(
                                        "Structure JSON",
                                        id=view.id("export-structure"),
                                        className="button is-small",
                                        title="Download the displayed structure.",
                                    ),
                                    html.Button(
                                        "Contribution JSON",
                                        id=view.id("export-material"),
                                        className="button is-small",
                                        title="Download this contribution.",
                                    ),
                                ],
                                className="ce-viewer-actions",
                            ),
                        ],
                        className="ce-filter-group",
                    ),
                    dcc.Loading(
                        [
                            dcc.Store(id=view.id("viewer-response")),
                            html.Div(
                                mpc.CrystalToolkitScene(
                                    [
                                        None,
                                        html.Div(
                                            [
                                                html.Img(
                                                    id=view.id("orientation-axes"),
                                                    className="ce-orientation-axes",
                                                    alt="Cartesian x/y/z orientation",
                                                    style={"display": "none"},
                                                ),
                                                html.Div(
                                                    id=view.id(
                                                        "crystal_legend_container"
                                                    )
                                                ),
                                            ],
                                            className="ce-viewer-bottom",
                                        ),
                                    ],
                                    id=view.id("crystal_scene"),
                                    data={
                                        "name": "cluster-explorer-crystal",
                                        "contents": [],
                                    },
                                    sceneSize="100%",
                                    axisView="HIDDEN",
                                    className="ce-crystal-scene",
                                    # Orbit controls use the current canvas size on each gesture.
                                    # Trackball controls retain zero-size bounds when mounted hidden.
                                    settings={
                                        "renderer": "webgl",
                                        "controls": "orbit",
                                        "enableZoom": True,
                                        "extractAxis": False,
                                        "secondaryObjectView": False,
                                    },
                                    showExportButton=False,
                                    showImageButton=True,
                                    showPositionButton=False,
                                ),
                                id=view.id("viewer-wrapper"),
                                className="ce-viewer",
                                style={"display": "none"},
                                **{"data-scene-key": ""},
                                **{
                                    "aria-label": "Interactive crystal: drag to rotate, Shift-drag to move, scroll to zoom; double-click an atom to change its element color."
                                },
                            ),
                        ],
                        id=view.id("viewer-loading"),
                        type="dot",
                        color="#328086",
                        delay_show=200,
                        parent_style={"minHeight": "3rem"},
                        target_components={view.id("viewer-response"): "data"},
                    ),
                    html.Div(
                        id=view.id("viewer-status"), className="help", role="status"
                    ),
                    html.Div(
                        id=view.id("highlight-status"),
                        className="help ce-highlight-status",
                        role="status",
                    ),
                    html.Dialog(
                        [
                            html.H3(
                                [
                                    "Element color: ",
                                    html.Span(id=view.id("color-element-name")),
                                ],
                                id=view.id("color-dialog-title"),
                                className="title is-5",
                            ),
                            html.Label(
                                "Color",
                                htmlFor=view.id("element-color-input"),
                                className="label",
                            ),
                            html.Div(id=view.id("element-color-input-container")),
                            html.Div(
                                [
                                    html.Button(
                                        "Apply",
                                        id=view.id("apply-element-color"),
                                        type="button",
                                        className="button is-link is-small",
                                    ),
                                    html.Button(
                                        "Reset color",
                                        id=view.id("reset-element-color"),
                                        type="button",
                                        className="button is-small",
                                    ),
                                    html.Button(
                                        "Cancel",
                                        id=view.id("cancel-element-color"),
                                        type="button",
                                        className="button is-small",
                                    ),
                                ],
                                className="ce-color-dialog-actions",
                            ),
                        ],
                        id=view.id("color-dialog"),
                        className="ce-color-dialog",
                        **{"aria-labelledby": view.id("color-dialog-title")},
                    ),
                    html.Div(id=view.id("contribution-tables")),
                    dcc.Loading(
                        [
                            dcc.Store(id=view.id("battery-response")),
                            html.Section(
                                html.Div(id=view.id("battery-details")),
                                id=view.id("battery-section"),
                                className="ce-table-section",
                                **{"aria-live": "polite"},
                            ),
                        ],
                        id=view.id("battery-loading"),
                        type="dot",
                        color="#328086",
                        delay_show=200,
                        parent_style={"minHeight": "3rem"},
                        target_components={
                            view.id("battery-response"): "data",
                            view.id("battery-details"): "children",
                        },
                    ),
                ],
                className="box ce-material",
            ),
            html.Footer(
                [
                    html.Details(
                        [
                            html.Summary("Data notes"),
                            html.P(id=view.id("data-availability")),
                            html.P(
                                "Cluster atoms are highlighted; the rest is muted and translucent. Double-click an atom to change its element color. Point groups describe cluster types; bonds are for display."
                            ),
                            html.P(
                                "Battery filters use the contributed snapshot; battery tables show current MP records. Full property ranges include unknown values; narrowed ranges exclude them."
                            ),
                            html.P(
                                "The viewer uses saved MP structures where available; MP property values remain current."
                            ),
                        ],
                        className="ce-data-notes",
                    ),
                    html.P(
                        [
                            html.A(
                                "Cluster Finder",
                                href="https://github.com/RajbanulAkhond/Cluster_Finder",
                                target="_blank",
                                rel="noopener noreferrer",
                            ),
                            " · ",
                            html.A(
                                "Cluster paper",
                                href="https://arxiv.org/abs/2601.04460",
                                target="_blank",
                                rel="noopener noreferrer",
                            ),
                            " · ",
                            html.A(
                                "Flat-band reference: Neves et al. (2024)",
                                href="https://doi.org/10.1038/s41524-024-01220-x",
                                target="_blank",
                                rel="noopener noreferrer",
                            ),
                        ]
                    ),
                    html.P(
                        "This work was supported by the U.S. Department of Energy, Office of Science, Basic Energy Sciences, under the Early Career Research Program Award DE-SC0026069."
                    ),
                ],
                className="ce-footer",
            ),
            dcc.Store(id=view.id("page"), data=0),
            dcc.Store(id=view.id("selection"), data="mp-1003545"),
            dcc.Store(id=view.id("range-context")),
            dcc.Store(id=view.id("periodic-request")),
            dcc.Store(id=view.id("search-context")),
            dcc.Store(id=view.id("viewer-applied")),
            dcc.Store(id=view.id("element-colors"), data={}, storage_type="memory"),
            dcc.Download(id=view.id("download")),
            dcc.Download(id=view.id("structure-download")),
            dcc.Download(id=view.id("image-download")),
            dcc.Interval(id=view.id("rotation-tick"), interval=150, disabled=True),
        ],
        className="ce-app",
    )
