import asyncio
import random
import sys
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import yell_print as yp  # noqa: E402

needs_font = pytest.mark.skipif(not any(Path(f).exists() for f in yp.FONTS), reason="no Japanese font")


class FakePrinter:
    """Stands in for BleakClient: grants credits, answers queries, records writes."""

    def __init__(self, status=0):
        self.status, self.writes, self.cb, self.in_flight, self.peak = status, [], {}, 0, 0

    async def start_notify(self, uuid, cb):
        self.cb[uuid] = cb
        if uuid == yp.FLOW:
            cb(None, bytes([1, 4]))
            cb(None, bytes([2, 100, 0]))

    async def write_gatt_char(self, uuid, data, response):
        assert uuid == yp.TX and response is False
        self.writes.append(bytes(data))
        self.in_flight += 1
        self.peak = max(self.peak, self.in_flight)
        asyncio.get_running_loop().call_soon(self._consume, bytes(data))

    def _consume(self, data):
        self.in_flight -= 1
        self.cb[yp.FLOW](None, bytes([1, 1]))
        reply = {"10ff40": bytes([self.status]), "10fffe45": b"OK"}.get(data.hex())
        if reply is not None:
            self.cb[yp.RX](None, reply)


def print_with(fake, im, **kw):
    async def go():
        p = yp.Printer(fake)
        await p.start()
        await p.print_image(im, **kw)
    asyncio.run(go())


def noise(h=50):
    return Image.frombytes("L", (96, h), bytes(random.Random(0).choice((0, 255)) for _ in range(96 * h)))


def test_table_is_a_self_inverse_permutation():
    assert sorted(yp.ENCODE) == list(range(256))
    assert all(yp.ENCODE[yp.ENCODE[v]] == v for v in range(256))


def test_rasterize_bit_order_and_polarity():
    im = Image.new("L", (96, 1), 255)
    im.putpixel((0, 0), 0)
    im.putpixel((95, 0), 0)
    assert yp.rasterize(im, encode=False) == (12, b"\x80" + bytes(10) + b"\x01")
    assert yp.rasterize(im)[1].translate(yp.ENCODE) == b"\x80" + bytes(10) + b"\x01"


def test_job_bytes_and_flow_control():
    fake, im = FakePrinter(), noise()
    print_with(fake, im)
    raster = b"\x1dv0\x00\x0c\x00" + bytes([im.height, 0]) + yp.rasterize(im)[1]
    assert b"".join(fake.writes) == (bytes.fromhex("10ff40") + bytes(12) + bytes.fromhex("10fffe01")
                                     + raster + b"\x1d\x0c" + bytes.fromhex("10fffe45") + bytes.fromhex("10ff40"))
    assert max(map(len, fake.writes)) <= 100
    assert fake.peak <= yp.WINDOW


@pytest.mark.parametrize("status", [2, 4, 16])
def test_nothing_is_printed_when_not_ready(status):
    fake = FakePrinter(status)
    with pytest.raises(SystemExit):
        print_with(fake, noise())
    assert fake.writes == [bytes.fromhex("10ff40")]


def test_too_wide_image_is_rejected():
    fake = FakePrinter()
    with pytest.raises(SystemExit):
        print_with(fake, Image.new("L", (97, 10), 255))
    assert fake.writes == []


def test_picture_is_scaled_to_the_head(tmp_path):
    Image.new("RGBA", (400, 200), (0, 0, 0, 0)).save(tmp_path / "a.png")
    im = yp.photo_image(tmp_path / "a.png")
    assert im.size == (96, 192) and im.getextrema() == (255, 255)   # transparent -> white


@needs_font
def test_text_fits_the_tape():
    im = yp.text_image("こんにちは\n2行目")
    assert im.width == yp.HEAD and im.getextrema()[0] < 50
    with pytest.raises(SystemExit):
        yp.text_image("A", 300)


def test_preview_and_length_warning(tmp_path, capsys):
    out = tmp_path / "p.png"
    yp.main(["test", "--preview", str(out), "--label-length", "10"])
    assert Image.open(out).size == (96, 160)
    assert "warning: 20 mm long" in capsys.readouterr().err


@needs_font
def test_newline_escape(tmp_path):
    out = tmp_path / "p.png"
    yp.main(["text", r"あ\nい", "--size", "30", "--preview", str(out)])
    assert Image.open(out).height < 60
