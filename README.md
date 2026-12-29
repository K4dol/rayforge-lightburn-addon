# LightBurn & G-code Import for Rayforge

An addon for [Rayforge](https://github.com/barebaric/rayforge) that makes
projects from LightBurn usable:

- **LightBurn projects (`.lbrn2`, `.lbrn`)**: images and cuts end up on
  separate layers. The built-in importer merges an image setting and a cut
  setting that share the same index, and shows the image behind every shape.
- **Texts from LightBurn 2** are imported as their outlines instead of being
  dropped.
- **Layers with output switched off** (for example an outline you only trace
  to position the material) become their own step at 0 % power, placed first
  in the job. Image layers without output are kept as a disabled step.
- **Image layers keep their gradients** in "Variable Power" mode. The
  built-in importer sets the step's Max Power to the layer power, and Rayforge
  applies it on top of that power: an image at 20 % got at most 4 % and one
  flat level. The addon sets Max Power to 100 % and uses 256 power levels.
- **G-code (`.gc`, `.gcode`, `.gco`, `.nc`, `.ngc`, `.tap`)**, in particular
  files saved by LightBurn: cuts become vector layers with their speed, power
  and passes; image sections are redrawn as a bitmap so they can be engraved
  again.

Imports always bring their own steps, so the power and speed from the file are
kept (adding to an existing workflow would put the shapes under whatever steps
are already there). Only "flat" imports join an existing workflow.

## Installation

1. In Rayforge open **Settings → Addons**.
2. Choose **Install from URL...** and enter
   `https://github.com/K4dol/rayforge-lightburn-addon`
3. Restart Rayforge.

Requires Rayforge with addon API 27 (tested with Rayforge 1.15.0).

The addon replaces the built-in LightBurn importer while it is enabled.
Disable or uninstall it to get the built-in one back.

## Limitations

- Exported LightBurn G-code does not contain layers without output, so a
  trace-only outline is only available from the `.lbrn2` project.
- G-code images are reconstructed from the raster lines; the result has the
  resolution of the line interval.

## Deutsch

Ein Addon für Rayforge, das LightBurn-Projekte richtig importiert: Bilder und
Schnitte landen auf getrennten Ebenen, Texte aus LightBurn 2 bleiben erhalten,
Ebenen ohne Ausgabe (z. B. eine Kontur zum Abfahren) werden als eigene Ebene
mit 0 % Leistung übernommen, Bilder behalten bei „Variable Power“ ihren
Graustufenverlauf (Max Power 100 %, 256 Leistungsstufen), und G-Code-Dateien (`.gc`, `.gcode`, `.nc` …)
lassen sich importieren. Installation: **Einstellungen → Erweiterungen → Von
URL installieren...** mit `https://github.com/K4dol/rayforge-lightburn-addon`,
danach Rayforge neu starten. Die Oberfläche erscheint bei deutschem Rayforge
auf Deutsch.

## Tests

The tests need the Rayforge runtime. With the Flatpak:

```sh
flatpak run --filesystem="$PWD" --command=python3 org.rayforge.rayforge \
    -m unittest discover -s tests -t .
```

## License

MIT
