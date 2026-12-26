# /// script
# requires-python = ">=3.10"
# dependencies = ["bleak", "pillow"]
# ///
"""Print to a Yell YMP-04 label printer over Bluetooth LE.

  uv run yell_print.py info
  uv run yell_print.py text "こんにちは" --size 50
  uv run yell_print.py image foo.png
  uv run yell_print.py test

Add --preview out.png to render without touching the printer.
The head is 96 dots wide (12 mm, 8 dots/mm); text runs along the tape.
"""
import argparse
import asyncio
import sys
from pathlib import Path

from bleak import BleakClient, BleakScanner
from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError

NAME = "YMP-04_BLE"
U = "0000{}-0000-1000-8000-00805f9b34fb".format
TX, RX, FLOW = U("ff02"), U("ff01"), U("ff03")
HEAD = 96          # dots across the tape
DOTS_PER_MM = 8
WINDOW = 4         # packets the printer accepts before it returns credits
FONTS = [          # first one that exists is used; override with --font
    "/System/Library/Fonts/ヒラギノ角ゴシック W6.ttc",
    "C:/Windows/Fonts/YuGothB.ttc",
    "C:/Windows/Fonts/meiryob.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/google-noto-cjk/NotoSansCJK-Bold.ttc",
]
# The YMP-04 prints each raster byte through a fixed 1:1 substitution table.
# ENCODE[pattern] is the byte to send so that `pattern` (MSB left, 1 = black)
# comes out on paper. Measured from printed charts; see tools/calibrate.py.
# The table is its own inverse: ENCODE[ENCODE[x]] == x.
ENCODE = bytes.fromhex(
    "c24add8097f70f885b5737ec4b866d063afa1829bf281e7312db60b2516416da"
    "7dfdad3d62fb6f70151390f6a3cba29eee4c6159c869a50a8f9610c4d623f28c"
    "bdb650e3e57e76ca79b5010c31d198d2421caae4675ce109c5337c0855c9e8ac"
    "1a3224681dd9d8546335a874ab0ecf2627ccbb176b87468bc648b4ea5a2045e7"
    "03b3a9c3ce8d0d7507fc9d773f8591382a8ee0c0feed39044eebf3a7a68a2fb0"
    "f1ae2e2cd4369c9b6a82526c5f22a1e99fef1b817a4941b9ffb7c172f540d714"
    "93ba00833b5878d0345d472d71f4846ec74d4fe6a4f93cbe66651f19f802dfde"
    "9256f0435344d37f5eaf7b990b9530b1e2a03e9acdbc2b05dcd51125892194b8"
)
STATUS = {1: "printing", 2: "cover open", 4: "out of paper", 8: "low battery",
          16: "overheated", 32: "charging", 64: "overheated"}
NOT_READY = 0b1010111  # everything except low battery and charging


def find_font():
    for f in FONTS:
        if Path(f).exists():
            return f
    sys.exit("no Japanese font found; pass one with --font /path/to/font.ttf")


def rasterize(im, encode=True):
    """Return (bytes per row, data) with MSB = leftmost dot and 1 = black."""
    wb = (im.width + 7) // 8
    canvas = Image.new("L", (wb * 8, im.height), 255)
    canvas.paste(im)
    bits = ImageOps.invert(canvas).convert("1", dither=Image.Dither.NONE).tobytes()
    return wb, bits.translate(ENCODE) if encode else bits


class Printer:
    def __init__(self, client):
        self.c, self.rx = client, asyncio.Queue()
        self.credits, self.packet, self.ready = 0, 20, asyncio.Event()

    def _flow(self, _, d):
        if d[0] == 1:
            self.credits = min(WINDOW, self.credits + d[1])
            self.ready.set()
        elif d[0] == 2:
            self.packet = int.from_bytes(d[1:3], "little")

    async def start(self):
        await self.c.start_notify(RX, lambda _, d: self.rx.put_nowait(bytes(d)))
        await self.c.start_notify(FLOW, self._flow)
        await asyncio.sleep(0.5)

    async def send(self, data):
        for i in range(0, len(data), self.packet):
            while self.credits <= 0:
                self.ready.clear()
                await asyncio.wait_for(self.ready.wait(), 15)
            self.credits -= 1
            await self.c.write_gatt_char(TX, data[i:i + self.packet], response=False)

    async def query(self, hexcmd, timeout=2):
        while not self.rx.empty():
            self.rx.get_nowait()
        await self.send(bytes.fromhex(hexcmd))
        try:
            return await asyncio.wait_for(self.rx.get(), timeout)
        except asyncio.TimeoutError:
            return None

    async def status(self):
        r = await self.query("10ff40")
        if not r:
            sys.exit("no status reply")
        return r[-1], [n for b, n in STATUS.items() if r[-1] & b]

    async def print_image(self, im, encode=True):
        if im.width > HEAD:
            sys.exit(f"image is {im.width} dots wide, the head has only {HEAD}")
        code, names = await self.status()
        if code & NOT_READY:
            sys.exit(f"printer not ready: {', '.join(names)}")
        wb, bits = rasterize(im, encode)
        await self.send(bytes(12))                    # wake up
        await self.send(bytes.fromhex("10fffe01"))    # start job
        await asyncio.sleep(0.05)
        await self.send(b"\x1dv0\0" + wb.to_bytes(2, "little")
                        + im.height.to_bytes(2, "little") + bits)
        await asyncio.sleep(0.5)
        await self.send(b"\x1d\x0c")                  # feed to the next label
        await asyncio.sleep(0.3)
        if await self.query("10fffe45", 20) is None:  # end job
            sys.exit("the printer did not confirm the job")
        code, names = await self.status()
        if code & NOT_READY & ~1:
            sys.exit(f"printer reported a problem: {', '.join(names)}")


def text_image(text, size=None, font=None):
    """Lay text out along the tape, then rotate so it is HEAD dots wide."""
    font = font or find_font()
    probe = ImageDraw.Draw(Image.new("L", (1, 1)))
    def box(n):
        return probe.multiline_textbbox((0, 0), text, font=ImageFont.truetype(font, n))
    if size is None:                  # largest size that fits the tape width
        size = next((n for n in range(96, 5, -1) if box(n)[3] - box(n)[1] <= HEAD - 8), None)
        if size is None:
            sys.exit("too many lines to fit the tape width")
    x0, y0, x1, y1 = box(size)
    if y1 - y0 > HEAD:
        sys.exit(f"text is {y1 - y0:.0f} dots high, limit {HEAD}; use a smaller --size")
    im = Image.new("L", (int(x1 - x0) + 16, HEAD), 255)
    ImageDraw.Draw(im).multiline_text((8 - x0, (HEAD - (y1 - y0)) // 2 - y0), text,
                                      font=ImageFont.truetype(font, size), fill=0)
    return im.rotate(90, expand=True)


def photo_image(path):
    """Scale a picture to the head width, long side along the tape, dithered."""
    im = ImageOps.exif_transpose(Image.open(path)).convert("RGBA")
    im = Image.alpha_composite(Image.new("RGBA", im.size, "white"), im).convert("L")
    if im.width > im.height:
        im = im.rotate(90, expand=True)
    im = im.resize((HEAD, max(1, round(im.height * HEAD / im.width))))
    return im.convert("1").convert("L")


def test_image():
    """Frame, solid block, checks and a diagonal: any encoding error is obvious."""
    im = Image.new("L", (HEAD, 160), 255)
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, HEAD - 1, 159), outline=0, width=4)
    d.ellipse((20, 16, 75, 71), outline=0, width=6)
    d.rectangle((16, 92, 47, 115), fill=0)
    for y in range(3):
        for x in range(4):
            if (x + y) % 2 == 0:
                d.rectangle((56 + x * 8, 92 + y * 8, 63 + x * 8, 99 + y * 8), fill=0)
    d.line((8, 128, 87, 150), fill=0, width=3)
    return im


async def connect_and(job, name=NAME):
    dev = await BleakScanner.find_device_by_name(name, timeout=10)
    if not dev:
        sys.exit(f"{name} not found: is it on, in range, and not connected to a phone?")
    async with BleakClient(dev, timeout=15) as c:
        pr = Printer(c)
        await pr.start()
        return await job(pr)


async def show_info(pr):
    for label, cmd in (("model", "10ff20f0"), ("firmware", "10ff20f1")):
        r = await pr.query(cmd)
        print(f"{label}: {r.decode(errors='replace') if r else 'no reply'}")
    r = await pr.query("10ff50f1")
    print(f"battery: {r[-1]}%" if r else "battery: no reply")
    print("status:", ", ".join((await pr.status())[1]) or "ready")


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Print to a Yell YMP-04 label printer over Bluetooth LE.")
    p.add_argument("--name", default=NAME, help="Bluetooth name (default: %(default)s)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("info", help="show model, firmware, battery and status")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--preview", metavar="PNG", help="write the image to a file instead of printing")
    common.add_argument("--label-length", type=float, default=40, metavar="MM",
                        help="warn when the image is longer than this (default: %(default)g)")
    t = sub.add_parser("text", parents=[common], help="print text")
    t.add_argument("text", help=r"use \n for a line break")
    t.add_argument("--size", type=int, help="font size in dots (default: fill the tape width)")
    t.add_argument("--font", help="path to a TrueType/OpenType font")
    i = sub.add_parser("image", parents=[common], help="print a picture")
    i.add_argument("file")
    sub.add_parser("test", parents=[common], help="print a test pattern")
    return p.parse_args(argv)


def main(argv=None):
    a = parse_args(argv)
    if a.cmd == "info":
        return asyncio.run(connect_and(show_info, a.name))
    try:
        if a.cmd == "text":
            if not a.text.strip():
                sys.exit("text is empty")
            im = text_image(a.text.replace("\\n", "\n"), a.size, a.font)
        elif a.cmd == "image":
            im = photo_image(a.file)
        else:
            im = test_image()
    except (OSError, UnidentifiedImageError) as e:
        sys.exit(f"cannot open font or image: {e}")
    mm = im.height / DOTS_PER_MM
    if mm > a.label_length:
        print(f"warning: {mm:.0f} mm long, label is {a.label_length:g} mm; it will run over",
              file=sys.stderr)
    if a.preview:
        im.save(a.preview)
        return None
    return asyncio.run(connect_and(lambda pr: pr.print_image(im), a.name))


if __name__ == "__main__":
    main()
