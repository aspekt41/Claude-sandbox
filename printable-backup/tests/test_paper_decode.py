"""Tests for paper-decode: round trips and simulated OCR damage.

Run from the printable-backup directory:

    python3 -m unittest discover -s tests -v
"""

import hashlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
ENCODER = HERE / "paper-encode"
DECODER = HERE / "paper-decode"


def load(path, name):
    module = types.ModuleType(name)
    module.__file__ = str(path)
    exec(compile(path.read_bytes(), str(path), "exec"), module.__dict__)
    return module


pe = load(ENCODER, "paper_encode")
pd = load(DECODER, "paper_decode")

# Look-alike swaps a test may apply to a printed character.
MISREAD = {"0": "O", "O": "0", "1": "l", "l": "1", "I": "l", "S": "5",
           "5": "S", "B": "8", "8": "B", "Z": "2", "2": "Z"}


def sample_bytes(n, seed=b""):
    out = bytearray()
    counter = 0
    while len(out) < n:
        out += hashlib.sha256(seed + counter.to_bytes(8, "big")).digest()
        counter += 1
    return bytes(out[:n])


class DecoderTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="paper-decode-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def encode(self, data, name="data.bin"):
        """Return the encoder's document as a list of pages of lines."""
        work = Path(tempfile.mkdtemp(dir=self.tmp))
        (work / name).write_bytes(data)
        pe.encode_file(str(work / name), str(work / "doc.txt"))
        text = (work / "doc.txt").read_text("utf-8")
        return [page.rstrip("\n").split("\n") for page in text.split("\f")]

    @staticmethod
    def join(pages, separator="\n"):
        """Flatten pages to OCR-like text: no form feeds."""
        return separator.join(line for page in pages for line in page) + separator

    @staticmethod
    def misread(line, count=1, start=3):
        """Swap the first count look-alike characters in a record's payload."""
        chars = list(line)
        swapped = 0
        for i in range(start, len(line) - 7):
            if chars[i] in MISREAD and swapped < count:
                chars[i] = MISREAD[chars[i]]
                swapped += 1
        assert swapped == count, "test line lacks look-alike characters"
        return "".join(chars)

    def restore(self, text):
        return pd.restore(text)

    def assert_fails(self, text, *fragments):
        with self.assertRaises(pd.DecodeError) as caught:
            pd.restore(text)
        for fragment in fragments:
            self.assertIn(fragment, str(caught.exception))
        return str(caught.exception)


class TestRoundTrip(DecoderTestCase):
    def test_lengths(self):
        for n in [0, 1, 2, 59, 60, 61, 3299, 3300, 3301, 6600, 6601]:
            with self.subTest(length=n):
                data = sample_bytes(n, b"rt")
                pages = self.encode(data)
                result = self.restore("\f".join("\n".join(p) + "\n" for p in pages))
                self.assertEqual(result.data, data)
                self.assertEqual(result.name, "data.bin")
                self.assertEqual(result.notes, [])

    def test_zero_heavy_data(self):
        data = bytes(3300) + b"\x3c" + bytes(70)
        self.assertEqual(self.restore(self.join(self.encode(data))).data, data)

    def test_restores_the_encoder_itself(self):
        data = ENCODER.read_bytes()
        result = self.restore(self.join(self.encode(data, "paper-encode")))
        self.assertEqual(result.data, data)
        self.assertEqual(result.name, "paper-encode")

    def test_unicode_name_reported(self):
        name = "clé 鍵.gpg"
        result = self.restore(self.join(self.encode(b"x", name)))
        self.assertEqual(result.name, name)


class TestOcrNoise(DecoderTestCase):
    def setUp(self):
        super().setUp()
        self.data = sample_bytes(3300 * 2 + 1234, b"noise")
        self.pages = self.encode(self.data)

    def test_layout_noise(self):
        noisy = []
        for page in self.pages:
            for line in page:
                if line[:2].isdigit():
                    line = "  " + line.replace(" ", "   ", 1).replace(" ", "", 1) + "  "
                noisy.append(line)
                noisy.append("")                      # extra blank lines
            noisy.append("~ ,")                       # specks at the page edge
        result = self.restore("\r\n".join(noisy))
        self.assertEqual(result.data, self.data)

    def test_spaces_inside_payload(self):
        page = self.pages[0]
        page[5] = page[5][:20] + " " + page[5][20:40] + "  " + page[5][40:]
        self.assertEqual(self.restore(self.join(self.pages)).data, self.data)

    def test_fullwidth_and_ligature_characters(self):
        page = self.pages[1]
        page[10] = page[10].replace("0", "０").replace("A", "Ａ")
        self.assertEqual(self.restore(self.join(self.pages)).data, self.data)

    def test_speck_inside_payload(self):
        page = self.pages[0]
        page[8] = page[8][:30] + "." + page[8][30:]
        self.assertEqual(self.restore(self.join(self.pages)).data, self.data)

    def test_duplicate_line_is_ignored(self):
        self.pages[0].insert(10, self.pages[0][9])
        self.assertEqual(self.restore(self.join(self.pages)).data, self.data)

    def test_missing_page_header_is_inferred(self):
        del self.pages[1][1]                          # page 2's line 2
        self.assertEqual(self.restore(self.join(self.pages)).data, self.data)

    def test_header_digits_misread(self):
        self.pages[0][1] = self.pages[0][1].replace("1", "l").replace("0", "O")
        self.pages[1][1] = self.pages[1][1].replace("2", "Z")
        self.assertEqual(self.restore(self.join(self.pages)).data, self.data)


class TestCorrections(DecoderTestCase):
    def setUp(self):
        super().setUp()
        self.data = sample_bytes(3300 + 1000, b"fix")
        self.pages = self.encode(self.data)

    def test_one_lookalike(self):
        self.pages[0][3 + 6] = self.misread(self.pages[0][3 + 6], 1)
        result = self.restore(self.join(self.pages))
        self.assertEqual(result.data, self.data)
        self.assertTrue(any("page 1 line 07: corrected" in n for n in result.notes))

    def test_two_lookalikes_in_one_line(self):
        self.pages[1][3 + 2] = self.misread(self.pages[1][3 + 2], 2)
        result = self.restore(self.join(self.pages))
        self.assertEqual(result.data, self.data)
        self.assertTrue(any("page 2 line 03: corrected" in n for n in result.notes))

    def test_lookalikes_on_many_lines(self):
        for slot in range(1, 56, 3):
            self.pages[0][2 + slot] = self.misread(self.pages[0][2 + slot], 1)
        self.assertEqual(self.restore(self.join(self.pages)).data, self.data)

    def test_lookalike_in_line_number_and_crc(self):
        line = self.pages[0][3 + 9]                   # "10 ... CRC"
        crc = line[-6:]
        fuzzy = crc.replace("0", "O").replace("8", "B").replace("1", "l")
        self.pages[0][3 + 9] = "lO" + line[2:-6] + fuzzy
        self.assertEqual(self.restore(self.join(self.pages)).data, self.data)

    def test_lookalike_in_parity_line(self):
        self.pages[0][58] = self.misread(self.pages[0][58], 1)
        self.assertEqual(self.restore(self.join(self.pages)).data, self.data)

    def test_lookalike_in_short_final_line(self):
        # 1000 bytes on page 2: line 17 holds 40 bytes.
        line = self.pages[1][3 + 16]
        self.assertTrue(line.startswith("17 "))
        self.pages[1][3 + 16] = self.misread(line, 1)
        self.assertEqual(self.restore(self.join(self.pages)).data, self.data)


class TestParityRepair(DecoderTestCase):
    def test_each_missing_line_rebuilt(self):
        data = sample_bytes(3300, b"each")
        for slot in range(1, 56):
            with self.subTest(slot=slot):
                pages = self.encode(data)
                del pages[0][2 + slot]
                result = self.restore(self.join(pages))
                self.assertEqual(result.data, data)
                self.assertIn("page 1 line %02d: rebuilt from line 56" % slot,
                              " ".join(result.notes))

    def test_garbled_line_rebuilt(self):
        data = sample_bytes(5000, b"garble")
        pages = self.encode(data)
        line = pages[1][3 + 4]
        pages[1][3 + 4] = line[:10] + "xyzzy" + line[15:]    # not a look-alike
        result = self.restore(self.join(pages))
        self.assertEqual(result.data, data)

    def test_short_final_line_ending_in_zero(self):
        data = sample_bytes(60 * 30 + 6, b"tail") + b"\x00"
        pages = self.encode(data)
        del pages[0][3 + 30]                          # line 31 holds 7 bytes
        self.assertEqual(self.restore(self.join(pages)).data, data)

    def test_one_line_per_page_on_every_page(self):
        data = sample_bytes(3300 * 3, b"multi")
        pages = self.encode(data)
        for i, page in enumerate(pages):
            del page[3 + 10 * i]
        self.assertEqual(self.restore(self.join(pages)).data, data)

    def test_missing_parity_line_is_fine(self):
        data = sample_bytes(2000, b"np")
        pages = self.encode(data)
        del pages[0][58]
        result = self.restore(self.join(pages))
        self.assertEqual(result.data, data)
        self.assertIn("not cross-checked", " ".join(result.notes))

    def test_wrong_correction_caught_by_parity(self):
        data = sample_bytes(3300, b"wrong")
        pages = self.encode(data)
        pages[0][3 + 4] = self.misread(pages[0][3 + 4], 1)
        real = pd.decode_record

        def bad_guess(payload, crc_text, length):
            chunk, changes = real(payload, crc_text, length)
            if changes:                       # pretend the "fix" was wrong
                chunk = bytes([chunk[0] ^ 1]) + chunk[1:]
            return chunk, changes

        with mock.patch.object(pd, "decode_record", bad_guess):
            result = pd.restore(self.join(pages))
        self.assertEqual(result.data, data)
        self.assertIn("correction was wrong", " ".join(result.notes))


class TestFailures(DecoderTestCase):
    def test_two_bad_lines_on_one_page(self):
        data = sample_bytes(4000, b"two")
        pages = self.encode(data)
        del pages[0][3 + 20]
        del pages[0][3 + 4]
        self.assert_fails(self.join(pages), "page 1 line 05", "page 1 line 21",
                          "parity can rebuild only one")

    def test_bad_line_and_bad_parity(self):
        pages = self.encode(sample_bytes(1000, b"bp"))
        del pages[0][58]
        del pages[0][3]
        self.assert_fails(self.join(pages), "page 1 line 01", "page 1 line 56")

    def test_missing_page(self):
        pages = self.encode(sample_bytes(8000, b"mp"))
        del pages[1]
        # Without page 2's header the records of page 3 would be taken
        # for page 2, but the header of page 3 is still there.
        self.assert_fails(self.join(pages), "page 2: missing")

    def test_no_header(self):
        pages = self.encode(b"hello")
        del pages[0][1]
        self.assert_fails(self.join(pages), "file size is unknown")

    def test_garbage_input(self):
        self.assert_fails("this is not a paper backup\n", "file size is unknown")


class TestCli(DecoderTestCase):
    def setUp(self):
        super().setUp()
        self.data = sample_bytes(5000, b"cli")
        self.src = self.tmp / "secret.key"
        self.src.write_bytes(self.data)
        self.doc = self.tmp / "secret.paper.txt"
        subprocess.run([sys.executable, str(ENCODER), str(self.src), "-o",
                        str(self.doc)], check=True)
        self.out = self.tmp / "restored.key"

    def run_cli(self, *args, **kwargs):
        return subprocess.run([sys.executable, str(DECODER), *args],
                              capture_output=True, timeout=60, **kwargs)

    def test_success(self):
        result = self.run_cli(str(self.doc), "-o", str(self.out))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.out.read_bytes(), self.data)
        self.assertIn(b'restored "secret.key": 5000 bytes from 2 pages', result.stderr)

    def test_stdin(self):
        result = self.run_cli("-", "-o", str(self.out), input=self.doc.read_bytes())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.out.read_bytes(), self.data)

    def test_writes_only_to_output_path(self):
        text = self.doc.read_text().replace('File "secret.key"', 'File "../evil"')
        result = self.run_cli("-", "-o", str(self.out), input=text.encode(),
                              cwd=self.tmp)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b'"../evil"', result.stderr)
        self.assertFalse((self.tmp.parent / "evil").exists())
        self.assertEqual(self.out.read_bytes(), self.data)

    def test_failure_writes_nothing(self):
        lines = self.doc.read_text().split("\n")
        del lines[10], lines[5]
        bad = self.tmp / "bad.txt"
        bad.write_text("\n".join(lines))
        result = self.run_cli(str(bad), "-o", str(self.out))
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"cannot restore", result.stderr)
        self.assertFalse(self.out.exists())
        self.assertEqual([p for p in os.listdir(self.tmp) if p.endswith(".partial")], [])

    def test_existing_output_untouched(self):
        self.out.write_bytes(b"precious")
        result = self.run_cli(str(self.doc), "-o", str(self.out))
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"already exists", result.stderr)
        self.assertEqual(self.out.read_bytes(), b"precious")

    def test_output_is_input(self):
        before = self.doc.read_bytes()
        result = self.run_cli(str(self.doc), "-o", str(self.doc))
        self.assertIn(b"same file as the input", result.stderr)
        self.assertEqual(self.doc.read_bytes(), before)

    def test_missing_input_and_directory(self):
        for path, message in [(self.tmp / "nope.txt", b"cannot open input"),
                              (self.tmp, b"directory")]:
            with self.subTest(path=path.name):
                result = self.run_cli(str(path), "-o", str(self.out))
                self.assertEqual(result.returncode, 1)
                self.assertIn(message, result.stderr)
                self.assertFalse(self.out.exists())

    def test_failed_write(self):
        def broken_fsync(fd):
            raise OSError(28, "No space left on device")

        with mock.patch.object(pd.os, "fsync", broken_fsync), \
                mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            code = pd.main([str(self.doc), "-o", str(self.out)])
        self.assertEqual(code, 1)
        self.assertIn("No space left", err.getvalue())
        self.assertFalse(self.out.exists())
        self.assertEqual([p for p in os.listdir(self.tmp) if p.endswith(".partial")], [])


if __name__ == "__main__":
    unittest.main()
