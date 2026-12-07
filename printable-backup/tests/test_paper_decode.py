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

CHUNK = 40                     # bytes per data record
PAGE = 55 * CHUNK              # 2,200 bytes per page

# Misreadings a test may apply to a printed hex digit.
MISREAD = {"0": "O", "1": "l", "5": "S", "8": "B", "2": "Z", "B": "8",
           "D": "0", "6": "G"}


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
        for n in [0, 1, 2, 39, 40, 41, 2199, 2200, 2201, 4400, 4401]:
            with self.subTest(length=n):
                data = sample_bytes(n, b"rt")
                pages = self.encode(data)
                result = self.restore("\f".join("\n".join(p) + "\n" for p in pages))
                self.assertEqual(result.data, data)
                self.assertEqual(result.name, "data.bin")
                self.assertEqual(result.notes, [])

    def test_zero_heavy_data(self):
        data = bytes(PAGE) + b"\x3c" + bytes(70)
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
        self.data = sample_bytes(PAGE * 2 + 1234, b"noise")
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

    def test_lowercase_hex(self):
        for page in self.pages:
            for i in range(3, 59):
                page[i] = page[i].lower()
        self.assertEqual(self.restore(self.join(self.pages)).data, self.data)

    def test_columns_split_by_ocr(self):
        # Tesseract's default layout analysis emits each column as a block:
        # all line numbers, then all payloads, then all checksums.
        text = []
        for page in self.pages:
            records = [line.split(" ") for line in page[3:59] if line]
            text += page[:3]
            for column in range(3):
                text.append("")
                text += [fields[column] for fields in records]
            text.append(page[59])
        result = self.restore("\n".join(text))
        self.assertEqual(result.data, self.data)
        self.assertIn("split the page into columns", " ".join(result.notes))

    def test_columns_that_do_not_line_up(self):
        page = self.pages[0]
        records = [line.split(" ") for line in page[3:59] if line]
        text = page[:3] + [f[0] for f in records] + [f[1] for f in records[:-3]] \
            + [f[2] for f in records]
        for other in self.pages[1:]:
            text += other
        self.assert_fails("\n".join(text), "--psm 6")

    def test_header_digits_misread(self):
        self.pages[0][1] = self.pages[0][1].replace("1", "l").replace("0", "O")
        self.pages[1][1] = self.pages[1][1].replace("2", "Z")
        self.assertEqual(self.restore(self.join(self.pages)).data, self.data)


class TestCorrections(DecoderTestCase):
    def setUp(self):
        super().setUp()
        self.data = sample_bytes(PAGE + 985, b"fix")
        self.pages = self.encode(self.data)

    def test_one_lookalike(self):
        self.pages[0][3 + 6] = self.misread(self.pages[0][3 + 6], 1)
        result = self.restore(self.join(self.pages))
        self.assertEqual(result.data, self.data)
        self.assertTrue(any("page 1 line 07: repaired" in n for n in result.notes))

    def test_two_lookalikes_in_one_line(self):
        self.pages[1][3 + 2] = self.misread(self.pages[1][3 + 2], 2)
        result = self.restore(self.join(self.pages))
        self.assertEqual(result.data, self.data)
        self.assertTrue(any("page 2 line 03: repaired" in n for n in result.notes))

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
        # 985 bytes on page 2: line 25 holds 25 bytes.
        line = self.pages[1][3 + 24]
        self.assertTrue(line.startswith("25 "))
        self.assertEqual(len(line), 3 + 50 + 7)
        self.pages[1][3 + 24] = self.misread(line, 1)
        self.assertEqual(self.restore(self.join(self.pages)).data, self.data)


class TestRealOcrMistakes(DecoderTestCase):
    """Mistakes Tesseract actually made on rendered Courier printouts."""

    def setUp(self):
        super().setUp()
        self.data = sample_bytes(PAGE + 900, b"real")
        self.pages = self.encode(self.data)

    def edit(self, page, slot, func):
        index = 58 if slot == 56 else 2 + slot
        self.pages[page - 1][index] = func(self.pages[page - 1][index])

    def assert_restored(self, *note_fragments):
        result = self.restore(self.join(self.pages))
        self.assertEqual(result.data, self.data)
        notes = " ".join(result.notes)
        for fragment in note_fragments:
            self.assertIn(fragment, notes)
        return result

    @staticmethod
    def at(line, column, new, old_must_be=None):
        """Replace the character at a payload column (1-based)."""
        i = 2 + column
        if old_must_be is not None:
            assert line[i] in old_must_be, (line[i], old_must_be)
        return line[:i] + new + line[i + 1:]

    def test_stray_characters_inserted(self):
        self.edit(1, 4, lambda l: l[:20] + "I" + l[20:])
        self.edit(1, 9, lambda l: l[:30] + "." + l[30:50] + "S" + l[50:])
        self.assert_restored("page 1 line 04: repaired removed 'I'")

    def test_many_non_hex_strays(self):
        # 7C684C read as 7Ccé6é84Cc
        self.edit(1, 12, lambda l: l[:-4] + "\u00e9" + l[-4:-2] + "c" + l[-2:] + "c")
        self.edit(1, 12, lambda l: l[:30] + "\u00e9" + l[30:])
        self.assert_restored("page 1 line 12: repaired")

    def test_nine_read_as_i(self):
        line = self.pages[0][3 + 6]
        column = next(i for i, c in enumerate(line[3:-7], 1) if c == "9")
        self.edit(1, 7, lambda l: self.at(l, column, "I", "9"))
        self.assert_restored("page 1 line 07: repaired 'I'->'9'")

    def test_any_single_digit_misread(self):
        # E read as 8, A read as 0: not look-alikes, but one per line is fine.
        line = self.pages[0][3 + 2]
        column = next(i for i, c in enumerate(line[3:-7], 1) if c not in "8E")
        wrong = "8" if line[2 + column] != "8" else "E"
        self.edit(1, 3, lambda l: self.at(l, column, wrong))
        self.assert_restored("page 1 line 03: repaired")

    def test_stray_mark_before_line_number(self):
        self.edit(1, 37, lambda l: "| " + l)
        self.edit(1, 20, lambda l: "' " + l)
        result = self.assert_restored()
        self.assertFalse(any("rebuilt" in n for n in result.notes))

    def test_misread_line_number(self):
        self.edit(1, 38, lambda l: "13" + l[2:])     # lower than the line before
        self.edit(1, 11, lambda l: "41" + l[2:])     # higher than the line after
        result = self.assert_restored()
        self.assertFalse(any("rebuilt" in n for n in result.notes))

    def test_checksums_moved_into_a_block(self):
        page = self.pages[0]
        rows = [line for line in page[3:59] if line]
        page[3:59] = [line[:-7] for line in rows[:-1]] + [rows[-1]]
        page[59:59] = [line[-6:] for line in rows[:-1]]
        self.assert_restored("moved 55 checksums")

    def test_columns_with_data_and_checksum_together(self):
        page = self.pages[0]
        rows = [line for line in page[3:59] if line]
        page[3:59] = [line[:2] for line in rows] + [line[3:] for line in rows]
        self.assert_restored("split the page into columns")

    def test_columns_with_line_56_left_whole(self):
        page = self.pages[1]
        rows = [line for line in page[3:59] if line]
        data, parity = rows[:-1], rows[-1]
        page[3:59] = ([line[:2] for line in data] + [line[3:-7] for line in data]
                      + [line[-6:] for line in data] + [parity])
        self.assert_restored("split the page into columns")

    def test_rebuilt_line_with_misread_checksum(self):
        # The line is beyond repair and its printed CRC has an unusual misread;
        # parity still rebuilds it and the near-match confirms it.
        self.edit(1, 9, lambda l: l[:10] + "XYXYXY" + l[16:-6] + l[-6] + "?" + l[-4:])
        self.assert_restored("page 1 line 09: rebuilt from line 56")


class TestParityRepair(DecoderTestCase):
    def test_each_missing_line_rebuilt(self):
        data = sample_bytes(PAGE, b"each")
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
        data = sample_bytes(CHUNK * 30 + 6, b"tail") + b"\x00"
        pages = self.encode(data)
        del pages[0][3 + 30]                          # line 31 holds 7 bytes
        self.assertEqual(self.restore(self.join(pages)).data, data)

    def test_one_line_per_page_on_every_page(self):
        data = sample_bytes(PAGE * 3, b"multi")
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
        data = sample_bytes(PAGE, b"wrong")
        pages = self.encode(data)
        pages[0][3 + 4] = self.misread(pages[0][3 + 4], 1)
        real = pd.decode_record

        def bad_guess(text, length):
            chunk, changes = real(text, length)
            if changes:                       # pretend the "fix" was wrong
                chunk = bytes([chunk[0] ^ 1]) + chunk[1:]
            return chunk, changes

        with mock.patch.object(pd, "decode_record", bad_guess):
            result = pd.restore(self.join(pages))
        self.assertEqual(result.data, data)
        self.assertIn("repair was wrong", " ".join(result.notes))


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
        self.assertIn(b'restored "secret.key": 5000 bytes from 3 pages', result.stderr)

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
