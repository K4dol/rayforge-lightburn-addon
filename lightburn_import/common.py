"""Shared helpers: one Y-down SVG with a top-level group per layer.

The stock SVG renderer shows only the group that belongs to a workpiece, so
an image appears in its own layer and nowhere else. Projects saved this way
also open without this addon.
"""

import base64
from xml.sax.saxutils import quoteattr

from raygeo.geo import Geometry, Matrix

from rayforge.core.vectorization_spec import LayerImportMode
from rayforge.image.engine import NormalizationEngine
from rayforge.image.structures import LayerGeometry, ParsingResult


def use_own_layers(spec) -> None:
    """Import into new layers instead of mapping onto existing ones.

    Mapping puts the shapes under the steps of whatever layer is already
    there: power and speed from the file are lost, and an outline that is
    only to be traced would be burned. Rayforge reads the mode from the same
    spec object when it adds the layers to the document.
    """
    if getattr(spec, "layer_import_mode", None) == (
        LayerImportMode.MAP_TO_EXISTING
    ):
        spec.layer_import_mode = LayerImportMode.NEW_LAYERS


def flip_y(geo: Geometry) -> Geometry:
    flipped = geo.copy()
    flipped.transform(Matrix.scale(1, -1))
    return flipped


def geometry_to_path(geo: Geometry) -> str:
    geo = geo.copy()
    geo.convert_arcs_to_beziers()
    parts = []
    for cmd in geo.to_dict()["commands"]:
        kind = cmd[0]
        x, y = cmd[1], cmd[2]
        if kind in ("M", "L"):
            parts.append(f"{kind}{x:.5f} {y:.5f}")
        elif kind == "B":
            c1x, c1y, c2x, c2y = cmd[4], cmd[5], cmd[7], cmd[8]
            parts.append(
                f"C{c1x:.5f} {c1y:.5f} {c2x:.5f} {c2y:.5f} {x:.5f} {y:.5f}"
            )
        else:
            raise ValueError(f"Unexpected geometry command {kind}")
    return "".join(parts)


def image_tag(png: bytes, x, y, w, h, transform: str = "") -> str:
    url = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    attr = f" transform={quoteattr(transform)}" if transform else ""
    return (
        f'<image x="{x}" y="{y}" width="{w}" height="{h}" '
        f'preserveAspectRatio="none"{attr} xlink:href="{url}"/>'
    )


def build_svg(bounds, content_by_layer: dict[str, str]) -> bytes:
    x, y, w, h = bounds
    groups = "".join(
        f"<g id={quoteattr(layer_id)}>{content}</g>"
        for layer_id, content in content_by_layer.items()
    )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" '
        'xmlns:xlink="http://www.w3.org/1999/xlink" '
        f'viewBox="{x} {y} {w} {h}">{groups}</svg>'
    ).encode("utf-8")


def path_tag(geo: Geometry) -> str:
    return (
        f'<path d="{geometry_to_path(geo)}" fill="none" stroke="black" '
        'stroke-width="0.1" stroke-linecap="round" stroke-linejoin="round"/>'
    )


def _bounds(geo: Geometry):
    x0, y0, x1, y1 = geo.rect()
    return (x0, y0, max(x1 - x0, 1e-9), max(y1 - y0, 1e-9))


def build_parsing_result(
    geometries: dict[str, Geometry], names: dict[str, str]
) -> ParsingResult:
    """Describe Y-down geometry in mm, one entry per layer."""
    merged = Geometry()
    for geo in geometries.values():
        merged.extend(geo)
    doc = (0.0, 0.0, 0.0, 0.0) if merged.is_empty() else _bounds(merged)
    result = ParsingResult(
        document_bounds=doc,
        native_unit_to_mm=1.0,
        is_y_down=True,
        layers=[
            LayerGeometry(
                layer_id=layer_id,
                name=names.get(layer_id, layer_id),
                content_bounds=_bounds(geo),
            )
            for layer_id, geo in geometries.items()
            if not geo.is_empty()
        ],
        world_frame_of_reference=(doc[0], 0.0, doc[2], doc[3]),
        background_world_transform=Matrix.identity(),
    )
    result.background_world_transform = (
        NormalizationEngine.calculate_layout_item(doc, result).world_matrix
    )
    return result
