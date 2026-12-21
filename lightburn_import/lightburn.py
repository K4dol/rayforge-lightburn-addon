"""LightBurn importer with separate image and cut layers.

LightBurn numbers image settings (CutSetting_Img) and cut settings
(CutSetting) independently, so both can use index 0. The built-in importer
merges them into one layer and shows the image behind every layer.
"""

from dataclasses import replace
from gettext import gettext as _
from typing import Any, ClassVar
from xml.etree import ElementTree as ET

from raygeo.geo import Matrix

from rayforge.core.layer import Layer
from rayforge.core.vectorization_spec import LayerImportMode
from rayforge.image.base_importer import ImporterFeature
from rayforge.image.lightburn.importer import (
    LightBurnImporter as BuiltinLightBurnImporter,
)
from rayforge.image.lightburn.importer import _parse_xform
from rayforge.image.structures import ImportManifest, LayerInfo
from rayforge.image.svg.renderer import SVG_RENDERER

from .common import (
    build_parsing_result,
    build_svg,
    flip_y,
    image_power_settings,
    image_tag,
    path_tag,
    use_image_power_levels,
    use_own_layers,
)

_IMAGE_OFFSET = 1000


def _use_text_outline(shape: ET.Element) -> None:
    """Turn a text shape into the outline stored with it.

    LightBurn 2 puts the outline directly into BackupPath. The built-in
    importer expects a nested Shape there and drops the text otherwise.
    """
    backup = shape.find("BackupPath")
    if backup is None or backup.find("VertList") is None:
        return
    shape.set("Type", "Path")
    for key in ("VertID", "PrimID"):
        shape.attrib.pop(key, None)
        if key in backup.attrib:
            shape.set(key, backup.attrib[key])
    shape.remove(backup)
    for tag in ("VertList", "PrimList"):
        element = backup.find(tag)
        if element is not None:
            shape.append(element)


def _prepare(data: bytes) -> bytes:
    """Rewrite the project so that the built-in parser reads it correctly.

    Image settings and their bitmaps get indexes of their own, and texts
    are replaced by their outlines.
    """
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return data  # The built-in parser reports the error.
    image_indexes = set()
    for setting in root.iter("CutSetting_Img"):
        index = setting.find("index")
        if index is None:
            continue
        value = int(index.get("Value", "0"))
        image_indexes.add(value)
        index.set("Value", str(value + _IMAGE_OFFSET))
        name = setting.find("name")
        if name is not None:
            name.set(
                "Value",
                _("{name} (image)").format(name=name.get("Value", value)),
            )
    for shape in list(root.iter("Shape")):
        if shape.get("Type") == "Text":
            _use_text_outline(shape)
        elif shape.get("Type") == "Bitmap":
            value = int(shape.get("CutIndex", "0"))
            if value in image_indexes:
                shape.set("CutIndex", str(value + _IMAGE_OFFSET))
    return ET.tostring(root)


def _bitmap_transforms(data: bytes) -> list[Matrix]:
    """Transforms of all bitmaps, including those of enclosing groups."""
    found = []

    def walk(parent, outer):
        for shape in parent.findall("Shape"):
            el = shape.find("XForm")
            own = (
                _parse_xform(el.text)
                if el is not None and el.text
                else Matrix()
            )
            if shape.get("Type") == "Group":
                children = shape.find("Children")
                if children is not None:
                    walk(children, outer @ own)
            elif shape.get("Type") == "Bitmap":
                found.append(outer @ own)

    root = ET.fromstring(data)
    project = root.find("LightBurnProject")
    walk(project if project is not None else root, Matrix())
    return found


class LightBurnImporter(BuiltinLightBurnImporter):
    label = "LightBurn project files"
    features: ClassVar[set[ImporterFeature]] = {
        ImporterFeature.DIRECT_VECTOR,
        ImporterFeature.LAYER_SELECTION,
    }

    def _has_output(self, layer_id: str) -> bool:
        setting = self._cut_settings.get(int(layer_id), {})
        return bool(int(setting.get("doOutput", 1)))

    def _layer_name(self, layer_id: str) -> str:
        setting = self._cut_settings.get(int(layer_id), {})
        name = str(setting.get("name", layer_id))
        if self._has_output(layer_id):
            return name
        return _("{name} (trace only)").format(name=name)

    def _layer_order_key(self, cut_index: int) -> tuple[Any, ...]:
        # Outlines that are only traced come first, for positioning.
        return (
            self._has_output(str(cut_index)),
            *super()._layer_order_key(cut_index),
        )

    def parse(self):
        original = self.raw_data
        self.raw_data = _prepare(original)
        try:
            if super().parse() is None:
                return None
            transforms = _bitmap_transforms(self.raw_data)
        finally:
            self.raw_data = original

        if len(transforms) == len(self._bitmaps):
            for bitmap, transform in zip(self._bitmaps, transforms):
                bitmap.xform = transform

        # SVG coordinates have Y pointing down.
        self._geometries_by_layer = {
            layer_id: flip_y(geo)
            for layer_id, geo in self._geometries_by_layer.items()
        }
        return build_parsing_result(
            self._geometries_by_layer,
            {i: self._layer_name(i) for i in self._geometries_by_layer},
        )

    def scan(self) -> ImportManifest:
        result = self.parse()
        layers = []
        for layer_id in self._geometries_by_layer if result else ():
            setting = self._cut_settings.get(int(layer_id), {})
            layers.append(
                LayerInfo(
                    id=layer_id,
                    name=self._layer_name(layer_id),
                    default_active=self._has_output(layer_id),
                    feature_count=setting.get("shape_count"),
                )
            )
        return ImportManifest(
            title=self.source_file.stem,
            layers=layers,
            warnings=self._warnings,
            errors=self._errors,
        )

    def create_source_asset(self, parse_result):
        source = super().create_source_asset(parse_result)
        images: dict[str, str] = {}
        for bm in self._bitmaps:
            a, b, c, d, tx, ty = bm.xform.for_cairo()
            layer_id = str(bm.cut_index)
            # LightBurn stores bitmaps bottom-up, hence no extra flip.
            images[layer_id] = images.get(layer_id, "") + image_tag(
                bm.png_data,
                -bm.width / 2,
                -bm.height / 2,
                bm.width,
                bm.height,
                f"matrix({a} {-b} {c} {-d} {tx} {-ty})",
            )
        source.renderer = SVG_RENDERER
        source.base_render_data = build_svg(
            parse_result.document_bounds,
            {
                layer_id: images.get(layer_id) or path_tag(geo)
                for layer_id, geo in self._geometries_by_layer.items()
            },
        )
        return source

    def vectorize(self, parse_result, spec):
        use_own_layers(spec)
        # Flattening merges all shapes into one job. An outline without
        # output would be burned along with the rest, so it is left out.
        mode = getattr(spec, "layer_import_mode", None)
        kept = [x for x in parse_result.layers if self._has_output(x.layer_id)]
        if mode == LayerImportMode.FLATTEN and kept:
            parse_result = replace(parse_result, layers=kept)
            ids = {x.layer_id for x in kept}
            self._geometries_by_layer = {
                k: v for k, v in self._geometries_by_layer.items() if k in ids
            }
        result = super().vectorize(parse_result, spec)
        # The built-in importer copies the layer power into Max Power, which
        # Rayforge applies on top of the layer power: an image at 20 % would
        # get at most 4 %, and variable power gives a single flat level.
        for layer_id, config in (result.layer_settings or {}).items():
            if not config.get("_is_image_layer"):
                continue
            setting = self._cut_settings.get(int(layer_id), {})
            power = setting.get("maxPower")
            min_power = setting.get("minPower")
            config.update(
                image_power_settings(
                    float(power) / 100 if power is not None else None,
                    float(min_power) / 100 if min_power is not None else None,
                )
            )
        return result

    def _post_process_payload(self, payload):
        # LightBurn does not output these layers. Their outline is traced
        # with the laser off; an image is not processed at all.
        for item in payload.items:
            if not isinstance(item, Layer):
                continue
            ids = {
                wp.source_segment.layer_id
                for wp in item.all_workpieces
                if wp.source_segment
            }
            if not ids or any(self._has_output(i) for i in ids):
                continue
            is_image = any(int(i) >= _IMAGE_OFFSET for i in ids)
            for step in item.workflow.steps if item.workflow else ():
                if is_image:
                    step.visible = False
                else:
                    step.set_power(0.0)
        return use_image_power_levels(payload)
