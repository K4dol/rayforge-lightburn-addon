"""Tests for the LightBurn import. They need the Rayforge runtime."""

import base64
import io
import unittest
from pathlib import Path

import cairo
from rayforge.config import BUILTIN_ADDONS_DIR
from rayforge.core.addon_mgr.module_finder import install_addon_finder
from rayforge.core.import_spec import ImportSpec, LayerImportMode, RunOrder
from rayforge.core.step_registry import step_registry
from rayforge.core.vectorization_spec import LayerSource, PassthroughSpec
from rayforge.pipeline.transformer.registry import transformer_registry

from lightburn_import.gcode import GcodeImporter
from lightburn_import.lightburn import LightBurnImporter

from .test_gcode import LIGHTBURN_IMAGE

install_addon_finder([BUILTIN_ADDONS_DIR])
from rayforge_addons.laser_essentials.laser_essentials import (  # noqa: E402
    worker as laser,
)
from rayforge_addons.post_processors.post_processors import (  # noqa: E402
    worker as post,
)

post.register_transformers(transformer_registry)
laser.register_steps(step_registry)


def _png() -> str:
    buffer = io.BytesIO()
    cairo.ImageSurface(cairo.FORMAT_RGB24, 4, 4).write_to_png(buffer)
    return base64.b64encode(buffer.getvalue()).decode()


def project(image_output=1) -> bytes:
    return f"""<LightBurnProject>
<CutSetting type="Cut"><index Value="0"/><name Value="C00"/>
<maxPower Value="30"/><speed Value="30"/></CutSetting>
<CutSetting type="Cut"><index Value="2"/><name Value="C02"/>
<maxPower Value="20"/><doOutput Value="0"/></CutSetting>
<CutSetting_Img type="Image"><index Value="0"/><name Value="C00"/>
<maxPower Value="20"/><minPower Value="5"/>
<doOutput Value="{image_output}"/></CutSetting_Img>
<Shape Type="Rect" CutIndex="0" W="5" H="5"><XForm>1 0 0 1 9 9</XForm></Shape>
<Shape Type="Rect" CutIndex="2" W="20" H="50"><XForm>1 0 0 1 9 9</XForm></Shape>
<Shape Type="Bitmap" CutIndex="0" W="8" H="8" Data="{_png()}">
<XForm>1 0 0 1 9 9</XForm></Shape>
</LightBurnProject>""".encode()


def spec(source=LayerSource.LAYERS):
    return ImportSpec(
        PassthroughSpec(layer_source=source),
        layer_import_mode=LayerImportMode.MAP_TO_EXISTING,
        target_workflow_uid="existing",
        run_order=RunOrder.LAYER_BY_LAYER,
    )


def load(data, import_spec, cls=LightBurnImporter):
    return cls(data, Path("test")).get_doc_items(import_spec).payload


class LightBurnImportTest(unittest.TestCase):
    def steps(self, data, import_spec):
        (workflow,) = load(data, import_spec).workflows
        return workflow.steps

    def test_steps_follow_the_file_and_tracing_comes_first(self):
        trace, image, cut = self.steps(project(), spec())
        self.assertEqual((trace.power, trace.enabled), (0, True))
        self.assertEqual(type(image).__name__, "EngraveStep")
        self.assertAlmostEqual(image.power, 0.2)
        self.assertEqual(image.max_power_level, 1.0)
        self.assertAlmostEqual(image.min_power_level, 0.25)
        self.assertEqual(image.num_power_levels, 256)
        self.assertAlmostEqual(cut.power, 0.3)
        self.assertEqual(cut.cut_speed, 1800)

    def test_image_without_output_is_not_engraved(self):
        steps = self.steps(project(image_output=0), spec())
        self.assertEqual(
            [s.enabled for s in steps if type(s).__name__ == "EngraveStep"],
            [False],
        )

    def test_import_never_joins_existing_steps(self):
        import_spec = spec()
        load(project(), import_spec)
        self.assertIs(
            import_spec.layer_import_mode, LayerImportMode.NEW_WORKFLOWS
        )
        self.assertIsNone(import_spec.target_workflow_uid)
        self.assertEqual(self.steps(project(), None)[0].power, 0)

    def test_flat_import_leaves_out_shapes_without_output(self):
        payload = load(project(), spec(LayerSource.FLAT))
        (part,) = payload.items
        self.assertAlmostEqual(part.matrix.get_abs_scale()[1], 8)

    def test_gcode_image_becomes_an_engrave_step(self):
        payload = load(LIGHTBURN_IMAGE.encode(), spec(), GcodeImporter)
        (step,) = payload.workflows[0].steps
        self.assertEqual(type(step).__name__, "EngraveStep")
        self.assertAlmostEqual(step.power, 0.6)
        self.assertEqual(step.max_power_level, 1.0)


if __name__ == "__main__":
    unittest.main()
