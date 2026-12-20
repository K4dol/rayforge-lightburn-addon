"""Tests for the G-code parser. They need the Rayforge runtime."""

import unittest

from lightburn_import.gcode import parse_gcode

LIGHTBURN_CUT = """\
; LightBurn 1.7.08
G00 G17 G40 G21 G54
G91
; Cut @ 1800 mm/min, 30% power
M8
M4
G0 X10 Y5
; Layer C00
G1 X20 S300 F1800
G1 Y10
G0 X5
M5
"""

LIGHTBURN_IMAGE = """\
G90
; Image @ 100 mm/sec, 60% power
M4
G0 X0 Y0
G1 X10 S200 F6000
G1 X20 S600
G0 X0 Y0.1
G1 X20 S400
M5
"""


class ParseGcodeTest(unittest.TestCase):
    def test_relative_cut_with_section_settings(self):
        (section,) = parse_gcode(LIGHTBURN_CUT)
        self.assertFalse(section.is_image)
        self.assertEqual(section.name, "C00")
        self.assertEqual(section.speed, 1800)
        self.assertAlmostEqual(section.power, 0.3)
        self.assertEqual(
            [s[:4] for s in section.segments],
            [(10, 5, 30, 5), (30, 5, 30, 15)],
        )

    def test_image_section(self):
        (section,) = parse_gcode(LIGHTBURN_IMAGE)
        self.assertTrue(section.is_image)
        self.assertEqual(section.speed, 6000)
        self.assertEqual([s[4] for s in section.segments], [200, 600, 400])

    def test_travel_and_laser_off_moves_are_ignored(self):
        self.assertEqual(parse_gcode("G0 X10\nM3 S0\nG1 X20\n"), [])

    def test_arc_is_approximated(self):
        (section,) = parse_gcode("M3 S500\nG0 X0 Y0\nG2 X10 Y0 I5 J0\n")
        end = section.segments[-1]
        self.assertAlmostEqual(end[2], 10)
        self.assertAlmostEqual(end[3], 0)
        top = max(max(s[1], s[3]) for s in section.segments)
        self.assertAlmostEqual(top, 5, places=1)

    def test_inches(self):
        (section,) = parse_gcode("G20\nM3 S500\nG1 X1\n")
        self.assertAlmostEqual(section.segments[0][2], 25.4)

    def test_repeated_passes_are_read_once(self):
        text = (
            "M3 S500\n; Layer C01 Pass 1 of 2\nG1 X10\n"
            "; Layer C01 Pass 2 of 2\nG1 X0\n"
        )
        (section,) = parse_gcode(text)
        self.assertEqual(section.passes, 2)
        self.assertEqual(len(section.segments), 1)


if __name__ == "__main__":
    unittest.main()
