"""Importer for laser G-code, in particular files saved by LightBurn.

Cuts become vector layers. Image sections are raster lines; they are drawn
back into a bitmap so that they can be engraved as an image.
"""

import io
import math
import re
from gettext import gettext as _
from dataclasses import dataclass, field
from typing import ClassVar

import cairo
from raygeo.geo import Geometry

from rayforge.core.source_asset import SourceAsset
from rayforge.image.base_importer import Importer, ImporterFeature
from rayforge.image.geo_renderer import render_geometry_to_png
from rayforge.image.structures import (
    ImportManifest,
    LayerInfo,
    VectorizationResult,
)
from rayforge.core.vectorization_spec import LayerImportMode, PassthroughSpec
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

_WORD = re.compile(r"([A-Z])\s*([-+]?(?:\d+\.?\d*|\.\d+))")
_SECTION = re.compile(
    r"^(Cut|Scan\w*|Fill\w*|Image)\b.*?@\s*([\d.]+)\s*(mm/min|mm/sec|mm/s)"
    r"(?:.*?([\d.]+)\s*% power)?",
    re.IGNORECASE,
)
_LAYER = re.compile(r"^Layer\s+(\S+)(?:\s+Pass\s+(\d+)\s+of\s+(\d+))?")
_DEFAULT_MAX_S = 1000.0
_MAX_IMAGE_PX = 6000


@dataclass
class Section:
    is_image: bool = False
    name: str = "G-code"
    speed: float | None = None  # mm/min
    power: float | None = None  # 0-1
    passes: int = 1
    # (x0, y0, x1, y1, S), Y up, in mm
    segments: list[tuple[float, float, float, float, float]] = field(
        default_factory=list
    )


def _arc_points(x0, y0, x1, y1, words, unit, clockwise):
    """Approximate a G2/G3 arc by points; None if it is not defined."""
    if "I" in words or "J" in words:
        cx = x0 + words.get("I", 0.0) * unit
        cy = y0 + words.get("J", 0.0) * unit
    elif "R" in words:
        r = words["R"] * unit
        dx, dy = x1 - x0, y1 - y0
        dist = math.hypot(dx, dy)
        if dist < 1e-9:
            return None
        h = math.sqrt(max(r * r - dist * dist / 4, 0.0))
        if clockwise != (r < 0):
            h = -h
        cx = (x0 + x1) / 2 - dy / dist * h
        cy = (y0 + y1) / 2 + dx / dist * h
    else:
        return None
    radius = math.hypot(x0 - cx, y0 - cy)
    start = math.atan2(y0 - cy, x0 - cx)
    sweep = math.atan2(y1 - cy, x1 - cx) - start
    if clockwise:
        while sweep >= -1e-9:
            sweep -= 2 * math.pi
    else:
        while sweep <= 1e-9:
            sweep += 2 * math.pi
    # Chord error below 0.01 mm
    step = 2 * math.acos(max(1 - 0.01 / max(radius, 0.01), 0.0)) or 0.1
    count = max(2, math.ceil(abs(sweep) / step))
    points = [
        (
            cx + radius * math.cos(start + sweep * i / count),
            cy + radius * math.sin(start + sweep * i / count),
        )
        for i in range(1, count)
    ]
    return [*points, (x1, y1)]


def parse_gcode(text: str) -> list[Section]:
    sections = [Section()]
    x = y = power_s = 0.0
    feed = None
    motion = 0
    relative = False
    unit = 1.0
    laser_on = False
    skip = False  # Repeated pass of a multi-pass layer

    for raw in text.splitlines():
        code, _, comment = raw.partition(";")
        comment = comment.strip()
        if match := _SECTION.match(comment):
            kind, speed, speed_unit, percent = match.groups()
            factor = 1.0 if speed_unit.lower() == "mm/min" else 60.0
            sections.append(
                Section(
                    is_image=kind.lower() == "image",
                    speed=float(speed) * factor,
                    power=float(percent) / 100 if percent else None,
                )
            )
            skip = False
        elif match := _LAYER.match(comment):
            name, number, total = match.groups()
            current = sections[-1]
            if current.segments and current.name != name:
                current = Section(
                    current.is_image, name, current.speed, current.power
                )
                sections.append(current)
            current.name = name
            if total:
                current.passes = int(total)
            skip = number is not None and int(number) > 1

        code = re.sub(r"\([^)]*\)", "", code).upper()
        words: dict[str, float] = {}
        for letter, number in _WORD.findall(code):
            value = float(number)
            if letter == "G":
                if value in (0, 1, 2, 3):
                    motion = int(value)
                elif value == 90:
                    relative = False
                elif value == 91:
                    relative = True
                elif value == 20:
                    unit = 25.4
                elif value == 21:
                    unit = 1.0
            elif letter == "M":
                if value in (3, 4):
                    laser_on = True
                elif value == 5:
                    laser_on = False
            else:
                words[letter] = value
        if "S" in words:
            power_s = words["S"]
        if "F" in words:
            feed = words["F"] * unit
        if "X" not in words and "Y" not in words:
            continue

        if relative:
            nx = x + words.get("X", 0.0) * unit
            ny = y + words.get("Y", 0.0) * unit
        else:
            nx = words["X"] * unit if "X" in words else x
            ny = words["Y"] * unit if "Y" in words else y

        if motion and laser_on and power_s > 0 and not skip:
            section = sections[-1]
            if section.speed is None:
                section.speed = feed
            points = None
            if motion in (2, 3):
                points = _arc_points(x, y, nx, ny, words, unit, motion == 2)
            px, py = x, y
            for qx, qy in points or [(nx, ny)]:
                section.segments.append((px, py, qx, qy, power_s))
                px, py = qx, qy
        x, y = nx, ny

    return [s for s in sections if s.segments]


def _segments_to_geometry(segments) -> Geometry:
    geo = Geometry()
    last = None
    for x0, y0, x1, y1, _s in segments:
        if last is None or math.dist(last, (x0, y0)) > 1e-6:
            geo.move_to(x0, y0)
        geo.line_to(x1, y1)
        last = (x1, y1)
    geo.close_gaps(tolerance=0.005)
    return geo


def _line_interval(segments) -> float:
    """Most common distance between neighbouring raster lines."""
    rows = sorted({round(s[1], 3) for s in segments})
    gaps = [round(b - a, 3) for a, b in zip(rows, rows[1:]) if b - a > 0.01]
    return max(set(gaps), key=gaps.count) if gaps else 0.1


def _draw_image(segments, interval: float):
    """Return (png, (x, y, w, h)) with Y pointing down."""
    half = interval / 2
    x0 = min(min(s[0], s[2]) for s in segments)
    x1 = max(max(s[0], s[2]) for s in segments)
    y0 = min(min(s[1], s[3]) for s in segments) - half
    y1 = max(max(s[1], s[3]) for s in segments) + half
    w, h = max(x1 - x0, interval), y1 - y0
    scale = min(4 / interval, _MAX_IMAGE_PX / max(w, h))
    surface = cairo.ImageSurface(
        cairo.FORMAT_RGB24, math.ceil(w * scale), math.ceil(h * scale)
    )
    ctx = cairo.Context(surface)
    ctx.set_source_rgb(1, 1, 1)
    ctx.paint()
    ctx.scale(surface.get_width() / w, surface.get_height() / h)
    ctx.set_antialias(cairo.ANTIALIAS_NONE)
    ctx.set_line_width(interval)
    max_s = max(s[4] for s in segments)
    for ax, ay, bx, by, power_s in segments:
        grey = 1 - power_s / max_s
        ctx.set_source_rgb(grey, grey, grey)
        ctx.move_to(ax - x0, y1 - ay)
        ctx.line_to(bx - x0, y1 - by)
        ctx.stroke()
    buffer = io.BytesIO()
    surface.write_to_png(buffer)
    return buffer.getvalue(), (x0, -y1, w, h)


class GcodeImporter(Importer):
    label = "G-code"
    mime_types = ("text/x.gcode", "text/x-gcode")
    extensions = (".gc", ".gcode", ".gco", ".nc", ".ngc", ".tap")
    features: ClassVar[set[ImporterFeature]] = {
        ImporterFeature.DIRECT_VECTOR,
        ImporterFeature.LAYER_SELECTION,
    }

    def __init__(self, data, source_file=None):
        super().__init__(data, source_file)
        self._sections: dict[str, Section] = {}
        self._geometries: dict[str, Geometry] = {}
        self._content: dict[str, str] = {}
        self._intervals: dict[str, float] = {}

    def parse(self):
        sections = parse_gcode(self.raw_data.decode("utf-8", "replace"))
        if not sections:
            self.add_error(_("The G-code contains no laser moves."))
            return None
        self._sections = {f"gc{i}": s for i, s in enumerate(sections)}
        self._geometries = {}
        self._content = {}
        for layer_id, section in self._sections.items():
            if section.is_image:
                interval = _line_interval(section.segments)
                png, (x, y, w, h) = _draw_image(section.segments, interval)
                geo = Geometry()
                geo.move_to(x, y)
                geo.line_to(x + w, y)
                geo.line_to(x + w, y + h)
                geo.line_to(x, y + h)
                geo.close_path()
                self._intervals[layer_id] = interval
                self._content[layer_id] = image_tag(png, x, y, w, h)
            else:
                geo = flip_y(_segments_to_geometry(section.segments))
                self._content[layer_id] = path_tag(geo)
            self._geometries[layer_id] = geo
        return build_parsing_result(
            self._geometries, {i: self._name(i) for i in self._sections}
        )

    def _name(self, layer_id: str) -> str:
        section = self._sections[layer_id]
        if section.is_image:
            return _("{name} (image)").format(name=section.name)
        return section.name

    def scan(self) -> ImportManifest:
        self.parse()
        return ImportManifest(
            title=self.source_file.stem,
            layers=[
                LayerInfo(
                    id=layer_id,
                    name=self._name(layer_id),
                    feature_count=len(section.segments),
                )
                for layer_id, section in self._sections.items()
            ],
            warnings=self._warnings,
            errors=self._errors,
        )

    def create_source_asset(self, parse_result) -> SourceAsset:
        _, _, w, h = parse_result.document_bounds
        merged = Geometry()
        for geo in self._geometries.values():
            merged.extend(flip_y(geo))
        return SourceAsset(
            source_file=self.source_file,
            original_data=self.raw_data,
            base_render_data=build_svg(
                parse_result.document_bounds, self._content
            ),
            renderer=SVG_RENDERER,
            thumbnail_data=render_geometry_to_png(
                merged, 256, line_width=2.0, color=(0.2, 0.2, 0.2, 1.0)
            ),
            width_mm=w,
            height_mm=h,
        )

    def _settings(self, layer_id: str) -> dict:
        section = self._sections[layer_id]
        max_s = max(s[4] for s in section.segments)
        power = section.power
        if power is None:
            power = min(max_s / _DEFAULT_MAX_S, 1.0)
        settings = {"power": power, "passes": section.passes}
        if section.speed:
            settings["cut_speed"] = round(section.speed)
        if section.is_image:
            settings |= {
                "_is_image_layer": True,
                "line_interval_mm": self._intervals[layer_id],
                **image_power_settings(power),
            }
            if len({s[4] for s in section.segments}) == 1:
                settings |= {"depth_mode": "CONSTANT_POWER", "threshold": 128}
            else:
                settings["depth_mode"] = "POWER_MODULATION"
        return settings

    def _post_process_payload(self, payload):
        return use_image_power_levels(super()._post_process_payload(payload))

    def vectorize(self, parse_result, spec) -> VectorizationResult:
        use_own_layers(spec)
        geometries = self._geometries
        split = True
        if isinstance(spec, PassthroughSpec):
            split = spec.layer_import_mode != LayerImportMode.FLATTEN
            if spec.active_layer_ids:
                geometries = {
                    i: g
                    for i, g in geometries.items()
                    if i in spec.active_layer_ids
                }
        if not split:
            merged = Geometry()
            for geo in geometries.values():
                merged.extend(geo)
            return VectorizationResult({None: merged}, parse_result)
        return VectorizationResult(
            dict(geometries),
            parse_result,
            layer_settings={i: self._settings(i) for i in geometries},
        )
