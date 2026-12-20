"""Registers the improved LightBurn importer and the G-code importer."""

from rayforge.core.hooks import hookimpl


@hookimpl
def register_importers(importer_registry):
    from .gcode import GcodeImporter
    from .lightburn import LightBurnImporter

    # Same class name and extensions as the built-in importer: replaces it.
    importer_registry.register(LightBurnImporter)
    importer_registry.register(GcodeImporter)
