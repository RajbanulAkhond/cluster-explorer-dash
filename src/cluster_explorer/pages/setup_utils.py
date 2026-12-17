import re

from dash import html

def scientific_tokens(value, kind="text"):
    """Presentation tokens only; never alter stored scientific values.

    Explicit kinds prevent IDs, dimensionalities and cluster counts from
    being treated as chemical formulae. Text remains escaped by React.
    """
    if isinstance(value, (list, tuple)):
        tokens = []
        for index, item in enumerate(value):
            if index:
                tokens.append({"text": ", ", "script": "text"})
            tokens.extend(scientific_tokens(item, kind))
        return tokens or [{"text": "Unknown", "script": "text"}]
    text = "Unknown" if value is None else str(value)
    if kind == "point_group":
        if "," in text:
            return scientific_tokens([part.strip() for part in text.split(",")], kind)
        match = re.fullmatch(r"([CDS])_?((?:\d+|[*∞])[hvd]?|[is])|([TOIK])_?([hd])", text)
        if match:
            return [{"text": match[1] or match[3], "script": "text"},
                    {"text": (match[2] or match[4]).replace("*", "∞"), "script": "sub"}]
    if kind == "number":
        match = re.fullmatch(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))[eE]([+-]?\d+)", text)
        if match:
            return [{"text": match[1] + " × 10", "script": "text"},
                    {"text": str(int(match[2])).replace("-", "−"), "script": "sup"}]
    if kind == "unit":
        text = text.replace("μB", "μ_B").replace("mu_B", "μ_B")
        text = re.sub(r"/(atom|cell|g)\b", r" \1^{-1}", text)
    if kind in {"formula", "ion", "unit"}:
        # Charges are explicit (^2-, ^{3+}); the working-ion field also
        # permits unambiguous monatomic ion strings such as Fe3+.
        ion = re.fullmatch(r"([A-Z][a-z]?)(\d*[+−-])", text) if kind == "ion" else None
        if ion:
            return [{"text": ion[1], "script": "text"}, {"text": ion[2].replace("-", "−"), "script": "sup"}]
        pattern = r"\^\{[^{}]+\}|\^[\d+−-]+|_\{[^{}]+\}|_(?:[A-Za-z]+|\d+(?:\.\d+)?)"
        if kind in {"formula", "ion"}:
            pattern += r"|(?<=[A-Za-z)\]])\d+(?:\.\d+)?(?:[-–−]\d+(?:\.\d+)?)?|[+−-]$"
    elif kind == "space_group":
        # In P2_12_12_1, each underscore applies to ONE screw-axis
        # digit, not to the following rotation axis as well.
        pattern = r"_\{\d+\}|_\d|-[12346]"
    else:
        return [{"text": text, "script": "text"}]
    tokens, offset = [], 0
    for match in re.finditer(pattern, text):
        if match.start() > offset:
            tokens.append({"text": text[offset:match.start()], "script": "text"})
        part = match[0]
        script = "sub"
        if kind == "space_group" and part.startswith("-"):
            script, part = "overline", part[1:]
        elif part[0] in "_^":
            script, part = ("sup" if part[0] == "^" else "sub"), part[1:].strip("{}")
        elif part in {"+", "-", "−"}:
            script = "sup"
        tokens.append({"text": part.replace("-", "−") if script == "sup" else part, "script": script})
        offset = match.end()
    if offset < len(text):
        tokens.append({"text": text[offset:], "script": "text"})
    return tokens or [{"text": text, "script": "text"}]

def scientific_text(value, kind="text"):
    tokens = scientific_tokens(value, kind)
    constructors = {"sub": html.Sub, "sup": html.Sup}
    children = [constructors[token["script"]](token["text"]) if token["script"] in constructors
                else html.Span(token["text"], className="ce-overline") if token["script"] == "overline"
                else token["text"] for token in tokens]
    return html.Span(children, className="ce-scientific", title=str(value) if value is not None else None)

def viewer_draw_options(representation):
    restricted = {"Wireframe": "atoms", "Space Filling": "bonds"}.get(representation)
    return [{"label": html.Span(label, title="Not shown in this style." if key == restricted else None),
                "value": key, "disabled": key == restricted} for label, key in [
        ("Atoms", "atoms"), ("Bonds", "bonds"), ("Unit cell", "unit_cell"),
        ("Legend", "legend"), ("Labels", "labels"), ("Axes (x/y/z)", "axes"),
        ("Cluster atoms", "clusters"),
        ("Spin", "magmoms"), ("Auto rotate", "rotate"),
    ]]