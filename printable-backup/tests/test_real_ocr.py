"""Optional end-to-end test with a real OCR engine.

Renders encoded pages as 300 dpi page images (US Letter, half-inch margins,
10 pt Courier-style font, 12 pt lines), adds mild scan blur and specks, runs
Tesseract on them, and checks that paper-decode restores the exact file.

Skipped unless Pillow, the `tesseract` command and a Courier-style font are
installed. This is the only test that needs anything beyond the standard
library; the tools themselves never do.

    python3 -m unittest tests.test_real_ocr -v
"""

import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
ENCODER = HERE / "paper-encode"
DECODER = HERE / "paper-decode"
DPI = 300

try:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
except ImportError:
    Image = None


def courier_font():
    """Path of a Courier-style font, via fontconfig, or None."""
    if not shutil.which("fc-match"):
        return None
    for family in ("Courier 10 Pitch", "Nimbus Mono PS", "FreeMono", "Courier"):
        found = subprocess.run(["fc-match", "-f", "%{family}\n%{file}", family],
                               capture_output=True, text=True).stdout.split("\n")
        if len(found) == 2 and any(name in found[0] for name in
                                   ("Courier", "Nimbus Mono", "FreeMono")):
            return found[1]
    return None


FONT = courier_font()


def render_page(text, font_path, seed):
    """One page image, slightly blurred and specked like a scan."""
    scale = DPI / 72.0
    image = Image.new("L", (int(8.5 * DPI), 11 * DPI), 255)
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(font_path, 10 * scale)
    for row, line in enumerate(text.split("\n")):
        draw.text((DPI / 2, DPI / 2 + row * 12 * scale), line, font=font, fill=0)
    rng = random.Random(seed)
    image = image.rotate(rng.uniform(-0.4, 0.4), resample=Image.BICUBIC, fillcolor=255)
    image = image.filter(ImageFilter.GaussianBlur(1.0))
    pixels = image.load()
    for _ in range(image.width * image.height // 3000):
        pixels[rng.randrange(image.width), rng.randrange(image.height)] = 0
    return image


@unittest.skipIf(Image is None, "Pillow is not installed")
@unittest.skipIf(shutil.which("tesseract") is None, "tesseract is not installed")
@unittest.skipIf(FONT is None, "no Courier-style font found")
class TestRealOcr(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="paper-ocr-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def scan_and_restore(self, data, name):
        source = self.tmp / name
        source.write_bytes(data)
        document = self.tmp / "doc.txt"
        subprocess.run([sys.executable, str(ENCODER), str(source), "-o", str(document)],
                       check=True)
        texts = []
        for number, page in enumerate(document.read_text().split("\f"), 1):
            png = self.tmp / ("page%d.png" % number)
            render_page(page.rstrip("\n"), FONT, seed=number).save(png, dpi=(DPI, DPI))
            # One thread: Tesseract's thread pool can stall when CPUs are busy.
            texts.append(subprocess.run(["tesseract", str(png), "stdout", "--psm", "6"],
                                        capture_output=True, text=True, check=True,
                                        env=dict(os.environ, OMP_THREAD_LIMIT="1")).stdout)
        scan = self.tmp / "scan.txt"
        scan.write_text("\n".join(texts))
        restored = self.tmp / "restored"
        result = subprocess.run([sys.executable, str(DECODER), str(scan), "-o", str(restored)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(restored.read_bytes(), data)

    def test_random_binary(self):
        self.scan_and_restore(random.Random(1).randbytes(3000), "key.bin")

    def test_mostly_zero_binary(self):
        data = bytearray(3000)
        rng = random.Random(2)
        for _ in range(150):
            data[rng.randrange(len(data))] = rng.randrange(256)
        self.scan_and_restore(bytes(data), "sparse.bin")


if __name__ == "__main__":
    unittest.main()
