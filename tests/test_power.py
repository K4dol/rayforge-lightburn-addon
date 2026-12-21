"""Tests for the image power settings. They need the Rayforge runtime."""

import unittest

from lightburn_import.common import image_power_settings


class ImagePowerSettingsTest(unittest.TestCase):
    def test_darkest_pixel_gets_the_full_layer_power(self):
        settings = image_power_settings(0.2)
        self.assertEqual(settings["max_power_level"], 1.0)
        self.assertEqual(settings["min_power_level"], 0.0)

    def test_minimum_is_relative_to_the_layer_power(self):
        settings = image_power_settings(0.4, 0.1)
        self.assertAlmostEqual(settings["min_power_level"], 0.25)

    def test_minimum_above_maximum_is_clamped(self):
        self.assertEqual(image_power_settings(0.2, 0.5)["min_power_level"], 1)

    def test_unknown_power(self):
        self.assertEqual(image_power_settings(None, 0.1)["min_power_level"], 0)


if __name__ == "__main__":
    unittest.main()
