"""Shared helpers: one Y-down SVG with a top-level group per layer.

The stock SVG renderer shows only the group that belongs to a workpiece, so
an image appears in its own layer and nowhere else. Projects saved this way
also open without this addon.
"""

import base64
from xml.sax.saxutils import quoteattr

from raygeo.geo import Geometry, Matrix

from rayforge.core.import_spec import ImportSpec, LayerImportMode, RunOrder
from rayforge.core.vectorization_spec import LayerSource, PassthroughSpec
from rayforge.image.engine import NormalizationEngine
from rayforge.image.structures import LayerGeometry, ParsingResult


#: Rayforge spreads the power levels over the laser's full power, so a
#: layer at 20 % gets only a fifth of them. The maximum keeps gradients
#: smooth at low power.
IMAGE_POWER_LEVELS = 256


def image_power_settings(
    power: float | None, min_power: float | None = None
) -> dict:
    """Variable-power settings for an image layer.

    ``power`` and ``min_power`` are fractions of the laser's full power,
    as LightBurn stores them. Rayforge's Min and Max Power of an Engrave
    step are fractions of the step's own power, so the darkest pixel gets
    the full step power and the lightest LightBurn's minimum relative to it.
    """
    min_level = 0.0
    if power and min_power:
        min_level = min(max(min_power / power, 0.0), 1.0)
    return {"min_power_level": min_level, "max_power_level": 1.0}


def use_image_power_levels(payload):
    """Give the imported Engrave steps the full number of power levels.

    Rayforge does not take the number of levels from the import settings,
    so it is set on the steps once they exist.
    """
    for workflow in payload.workflows:
        for step in workflow.steps:
            if hasattr(step, "num_power_levels"):
                step.num_power_levels = IMAGE_POWER_LEVELS
    return payload


def use_own_workflow(spec: ImportSpec | None) -> ImportSpec:
    """Import into a new workflow instead of adding to an existing one.

    Adding to a workflow puts the shapes under whatever steps are already
    there: power and speed from the file are lost, and an outline that is
    only to be traced would be burned. Rayforge reads the mode from the same
    spec object when it adds the parts to the document, so the object is
    changed in place.
    """
    if spec is None:
        return ImportSpec(
            PassthroughSpec(),
            layer_import_mode=LayerImportMode.NEW_WORKFLOWS,
            run_order=RunOrder.LAYER_BY_LAYER,
        )
    source = getattr(spec.vectorization, "layer_source", None)
    if source is LayerSource.LAYERS:
        spec.layer_import_mode = LayerImportMode.NEW_WORKFLOWS
        spec.target_workflow_uid = None
    return spec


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
