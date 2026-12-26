# yell-label-printer-bt

[日本語](README.md)

Print to a Yell **YMP-04** label printer (sold in Japan) straight from a computer over Bluetooth LE. No phone app, no pairing.

![Rendered label](docs/preview.png)

## Usage

You need [uv](https://docs.astral.sh/uv/); dependencies are installed on first run.

```sh
git clone https://github.com/MogamiTsuchikawa/yell-label-printer-bt.git
cd yell-label-printer-bt

uv run yell_print.py info
uv run yell_print.py text "Hello" --size 50
uv run yell_print.py text "line 1\nline 2" --size 36
uv run yell_print.py image photo.png
uv run yell_print.py test
```

Turn the printer on and disconnect the phone app first. Add `--preview out.png` to render without printing, and see `uv run yell_print.py text --help` for the other options. The printable width is 12 mm (96 dots at 8 dots/mm).

## Status

Single-line text is confirmed on one YMP-04 (firmware 2.0.4) from macOS. Multi-line text and pictures are covered by automated tests only. Windows, Linux and other firmware versions are untested; reports are welcome.

## Why a dedicated tool?

The YMP-04 accepts ordinary `GS v 0` raster commands but replaces every image byte through a fixed 256-entry table before printing, so normal data comes out as stripes. This tool sends pre-substituted data. The table was measured by printing all 256 values and solving for the dots from photos; [`tools/calibrate.py`](tools/calibrate.py) reproduces it from the photos in [`calibration/`](calibration). Protocol notes are in [docs/PROTOCOL.md](docs/PROTOCOL.md) (Japanese; tables and hex are readable without it).

## Disclaimer

Unofficial, not affiliated with the manufacturer. Use at your own risk. [MIT](LICENSE) licensed.
