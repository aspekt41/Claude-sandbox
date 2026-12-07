"""Conformance tests for paper-encode (Python standard library only).

Run from the printable-backup directory:

    python3 -m unittest discover -s tests -v

The parsing, decoding, CRC and recovery helpers below are written
independently of the encoder, so they check the format rather than echo
the implementation.
"""

import errno
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parent.parent / "paper-encode"

# Load the extension-less script as a module for in-process tests.
pe = types.ModuleType("paper_encode")
pe.__file__ = str(SCRIPT)
exec(compile(SCRIPT.read_bytes(), str(SCRIPT), "exec"), pe.__dict__)

CHUNK = 40                     # bytes per data record
PAGE = 55 * CHUNK              # 2,200 bytes per page
LEGEND = "LINE# HEX CRC | CRC-24/OpenPGP of decoded bytes | Line 56 = XOR 01-55"
RECORD_RE = re.compile(r"(\d\d) ((?:[0-9A-F]{2})+) ([0-9A-F]{6})")
PAGE_RE = re.compile(r"Page (\d+) of (\d+) \| (?:Empty file: 0 bytes, no data lines|"
                     r"Bytes (\d+)-(\d+) of (\d+) \| Lines? 01(?:-(\d\d))? holds? (\d+) bytes?)")


# --- Independent reference helpers -----------------------------------------

def ref_crc24(data):
    """Bit-at-a-time CRC-24/OPENPGP, transcribed from RFC 4880 section 6.1."""
    crc = 0xB704CE
    for byte in data:
        crc ^= byte << 16
        for _ in range(8):
            crc <<= 1
            if crc & 0x1000000:
                crc ^= 0x1864CFB
    return crc & 0xFFFFFF


def sample_bytes(n, seed=b""):
    """Deterministic pseudo-random bytes whose 40-byte chunks are distinct."""
    out = bytearray()
    counter = 0
    while len(out) < n:
        out += hashlib.sha256(seed + counter.to_bytes(8, "big")).digest()
        counter += 1
    return bytes(out[:n])


def xor_bytes(a, b):
    return bytes(x ^ y for x, y in zip(a, b))


class Page:
    def __init__(self, name, number, total, size, records, parity):
        self.name = name            # decoded line-1 filename
        self.number = number
        self.total = total
        self.size = size
        self.records = records      # {slot: chunk bytes} for populated slots
        self.parity = parity        # 40 decoded parity bytes


class EncoderTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="paper-encode-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    # Encoding helpers

    def encode(self, data, name="sample.bin"):
        """Encode data in-process under the given basename; return the bytes."""
        work = Path(tempfile.mkdtemp(dir=self.tmp))
        src = work / name
        src.write_bytes(data)
        out = work / "out.paper.txt"
        pe.encode_file(str(src), str(out))
        return out.read_bytes()

    def run_cli(self, *args, **kwargs):
        return subprocess.run([sys.executable, str(SCRIPT), *args],
                              capture_output=True, timeout=60, **kwargs)

    # Parsing helpers: strict checks of the page format

    def parse(self, doc):
        """Validate the whole document's layout and return a list of Pages."""
        self.assertFalse(doc.startswith(b"\xef\xbb\xbf"), "no BOM allowed")
        self.assertNotIn(b"\r", doc)
        self.assertTrue(doc.endswith(b"\n"), "last footer ends in LF")
        self.assertFalse(doc.endswith(b"\x0c"), "no trailing form feed")
        text = doc.decode("utf-8")

        raw_pages = text.split("\x0c")
        total = len(raw_pages)
        pages = []
        for number, raw in enumerate(raw_pages, 1):
            self.assertTrue(raw.endswith("\n"), "form feed follows a footer LF")
            lines = raw[:-1].split("\n")
            self.assertEqual(len(lines), 60, "60 physical lines per page")
            for line in lines:
                self.assertEqual(line, line.rstrip(" "), "no trailing spaces")

            self.assertTrue(lines[0].startswith("File "))
            name = json.loads(lines[0][len("File "):])
            if pages:
                self.assertEqual(lines[0], first_line, "same header every page")
            else:
                first_line = lines[0]

            m = PAGE_RE.fullmatch(lines[1])
            self.assertIsNotNone(m, lines[1])
            self.assertEqual((int(m[1]), int(m[2])), (number, total))
            if m[3] is None:                        # empty file
                first, last, size, used, held = 1, 0, 0, 0, 0
            else:
                first, last, size = int(m[3]), int(m[4]), int(m[5])
                used, held = int(m[6] or 1), int(m[7])
                self.assertLessEqual(len(lines[1]), 90)
            self.assertEqual(first, (number - 1) * PAGE + 1)
            self.assertEqual(held, last - first + 1)
            self.assertEqual(held, min(PAGE, size - first + 1))
            self.assertEqual(lines[2], LEGEND)
            self.assertLessEqual(len(LEGEND), 90)
            self.assertEqual(lines[59], "Page %d of %d" % (number, total))

            records = {}
            for slot, line in enumerate(lines[3:58], 1):
                if line == "":
                    continue
                self.assertEqual(len(records), slot - 1,
                                 "populated slots are contiguous from 01")
                records[slot] = self.parse_record(line, slot)
            parity_line = lines[58]
            self.assertEqual(len(parity_line), 90)
            parity = self.parse_record(parity_line, 56)
            self.assertEqual(len(parity), CHUNK)
            self.assertEqual(sum(map(len, records.values())), held,
                             "line 2 byte count matches the records")
            self.assertEqual(len(records), used, "line 2 line count matches")
            pages.append(Page(name, number, total, size, records, parity))

        self.assertEqual(total, max(1, (pages[0].size + PAGE - 1) // PAGE))
        return pages

    def parse_record(self, line, slot):
        m = RECORD_RE.fullmatch(line)
        self.assertIsNotNone(m, "malformed record: %r" % line)
        self.assertEqual(int(m[1]), slot)
        chunk = bytes.fromhex(m[2])
        self.assertEqual(chunk.hex().upper(), m[2], "uppercase hex")
        self.assertTrue(1 <= len(chunk) <= CHUNK)
        self.assertEqual(int(m[3], 16), ref_crc24(chunk), "CRC of raw bytes")
        if len(chunk) == CHUNK:
            self.assertEqual(len(line), 90, "full record is 90 columns")
        return chunk

    def decode(self, pages):
        """Concatenate every populated data field, in order."""
        return b"".join(chunk for page in pages
                        for _, chunk in sorted(page.records.items()))

    def recover(self, page, missing_slot):
        """Rebuild one data chunk from parity and the page's other chunks."""
        acc = page.parity
        for slot, chunk in page.records.items():
            if slot != missing_slot:
                acc = xor_bytes(acc, chunk.ljust(CHUNK, b"\x00"))
        offset = (page.number - 1) * PAGE + (missing_slot - 1) * CHUNK
        return acc[:min(CHUNK, page.size - offset)]

    def lines_of(self, doc):
        return doc.decode("utf-8").replace("\x0c", "").split("\n")[:-1]


# --- CRC ----------------------------------------------------------------------

class TestCrc24(EncoderTestCase):
    def test_check_value(self):
        self.assertEqual(pe.crc24(b"123456789"), 0x21CF02)
        self.assertEqual(ref_crc24(b"123456789"), 0x21CF02)

    def test_expected_values(self):
        cases = {
            b"": 0xB704CE,
            bytes(60): 0x09D010,
            bytes(40): 0x1B1774,
            b"\xfb\xff": 0xE5A0FF,
            b"\x3c": 0x9A916B,
            bytes(range(60)): 0x465049,
            bytes(range(40)): 0x074849,
            b"123456789" + bytes(31): 0x9A0A51,
        }
        for data, crc in cases.items():
            with self.subTest(data=data[:12]):
                self.assertEqual(pe.crc24(data), crc)

    def test_matches_reference_bitwise_algorithm(self):
        for n in range(0, 200, 7):
            data = sample_bytes(n, b"crc")
            self.assertEqual(pe.crc24(data), ref_crc24(data))

    def test_not_a_stock_crc(self):
        import binascii
        import zlib
        data = b"123456789"
        self.assertNotEqual(pe.crc24(data), zlib.crc32(data) & 0xFFFFFF)
        self.assertNotEqual(pe.crc24(data), binascii.crc_hqx(data, 0))


# --- Exact output --------------------------------------------------------------

class TestWorkedExample(EncoderTestCase):
    def test_sample_bin_byte_for_byte(self):
        # The spec's worked example, adapted to this project's hex records
        # (40 bytes per line) and revised header wording.
        expected_lines = [
            'File "sample.bin"',
            "Page 1 of 1 | Bytes 1-61 of 61 | Lines 01-02 hold 61 bytes",
            "LINE# HEX CRC | CRC-24/OpenPGP of decoded bytes | Line 56 = XOR 01-55",
            "01 000102030405060708090A0B0C0D0E0F101112131415161718191A1B1C1D1E1F2021222324252627 074849",
            "02 28292A2B2C2D2E2F303132333435363738393A3B3C 647173",
        ] + [""] * 53 + [
            "56 28282828282828283838383838383838282828282815161718191A1B1C1D1E1F2021222324252627 438794",
            "Page 1 of 1",
        ]
        self.assertEqual(len(expected_lines), 60)
        expected = ("\n".join(expected_lines) + "\n").encode("utf-8")

        doc = self.encode(bytes(range(0x3D)), "sample.bin")
        self.assertEqual(doc, expected)
        self.assertTrue(doc.endswith(b"Page 1 of 1\n"))
        self.assertNotIn(b"\x0c", doc)


class TestConformanceTable(EncoderTestCase):
    def test_empty_file(self):
        doc = self.encode(b"")
        lines = self.lines_of(doc)
        self.assertEqual(len(lines), 60)
        self.assertEqual(lines[1], "Page 1 of 1 | Empty file: 0 bytes, no data lines")
        self.assertEqual(lines[3:58], [""] * 55)
        self.assertEqual(lines[58], "56 " + "0" * 80 + " 1B1774")
        pages = self.parse(doc)
        self.assertEqual(pages[0].parity, bytes(CHUNK))
        self.assertEqual(self.decode(pages), b"")

    def test_ascii_123456789(self):
        lines = self.lines_of(self.encode(b"123456789"))
        self.assertEqual(lines[1], "Page 1 of 1 | Bytes 1-9 of 9 | Line 01 holds 9 bytes")
        self.assertEqual(lines[3], "01 313233343536373839 21CF02")
        self.assertTrue(lines[58].startswith("56 313233343536373839" + "0" * 62))
        self.assertTrue(lines[58].endswith(" 9A0A51"))

    def test_fb_ff(self):
        lines = self.lines_of(self.encode(b"\xfb\xff"))
        self.assertEqual(lines[3], "01 FBFF E5A0FF")

    def test_full_page_of_zero_bytes(self):
        doc = self.encode(bytes(PAGE))
        pages = self.parse(doc)
        self.assertEqual(len(pages), 1)
        lines = self.lines_of(doc)
        for line in lines[3:59]:
            self.assertTrue(line.endswith(" 1B1774"), line)
        self.assertEqual(len(pages[0].records), 55)

    def test_full_page_of_zero_bytes_then_3c(self):
        doc = self.encode(bytes(PAGE) + b"\x3c")
        pages = self.parse(doc)
        self.assertEqual(len(pages), 2)
        self.assertEqual(doc.count(b"\x0c"), 1)
        self.assertIn(b"Page 1 of 2\n\x0cFile ", doc)
        page2 = doc.split(b"\x0c")[1].decode().split("\n")
        self.assertEqual(page2[3], "01 3C 9A916B")
        self.assertEqual(self.lines_of(doc)[1],
                         "Page 1 of 2 | Bytes 1-2200 of 2201 | Lines 01-55 hold 2200 bytes")
        self.assertEqual(page2[1], "Page 2 of 2 | Bytes 2201-2201 of 2201 | Line 01 holds 1 byte")
        self.assertEqual(page2[59], "Page 2 of 2")

    def test_identical_chunks_in_slots_01_and_02(self):
        chunk = sample_bytes(CHUNK, b"twin")
        doc = self.encode(chunk + chunk)
        lines = self.lines_of(doc)
        self.assertEqual(lines[3][-6:], lines[4][-6:])
        self.assertEqual(lines[3][3:], lines[4][3:])
        self.assertEqual(self.parse(doc)[0].parity, bytes(CHUNK))


# --- Structure across lengths ---------------------------------------------------

class TestLengths(EncoderTestCase):
    LENGTHS = [0, 1, 2, 39, 40, 41, 2199, 2200, 2201, 4400, 4401]

    def test_layout_and_round_trip(self):
        for n in self.LENGTHS:
            with self.subTest(length=n):
                data = sample_bytes(n, b"len")
                doc = self.encode(data, "data.bin")
                pages = self.parse(doc)

                expected_pages = max(1, (n + PAGE - 1) // PAGE)
                self.assertEqual(len(pages), expected_pages)
                self.assertEqual(doc.count(b"\x0c"), expected_pages - 1)
                self.assertEqual(len(self.lines_of(doc)), 60 * expected_pages)
                self.assertTrue(doc.endswith(
                    ("Page %d of %d\n" % (expected_pages, expected_pages)).encode()))
                for page in pages:
                    self.assertEqual(page.name, "data.bin")
                    self.assertEqual(page.size, n)

                # Hex-decoding and concatenating the data fields gives the input.
                self.assertEqual(self.decode(pages), data)

                # Only the document's final chunk may be short.
                chunks = [c for p in pages for _, c in sorted(p.records.items())]
                for chunk in chunks[:-1]:
                    self.assertEqual(len(chunk), CHUNK)

                # Blank slots on the last page.
                remainder = n - (expected_pages - 1) * PAGE
                used = (remainder + CHUNK - 1) // CHUNK
                self.assertEqual(len(pages[-1].records), used)

    def test_page_count_formula(self):
        for n, pages in [(0, 1), (1, 1), (2199, 1), (2200, 1), (2201, 2),
                         (4400, 2), (4401, 3)]:
            self.assertEqual(pe.page_count(n), pages)

    def test_binary_content_preserved(self):
        data = (b"-----BEGIN PGP PUBLIC KEY BLOCK-----\r\n\r\nmQINBF\n"
                + bytes(range(256)) + b"\x00\x00text\r\n\n\r" + bytes(17))
        pages = self.parse(self.encode(data, "key.asc"))
        self.assertEqual(self.decode(pages), data)

    def test_deterministic_output(self):
        data = sample_bytes(5000, b"det")
        self.assertEqual(self.encode(data), self.encode(data))
        src = self.tmp / "same.bin"
        src.write_bytes(data)
        out1, out2 = self.tmp / "a.txt", self.tmp / "b.txt"
        self.assertEqual(self.run_cli(str(src), "-o", str(out1)).returncode, 0)
        self.assertEqual(self.run_cli(str(src), "-o", str(out2)).returncode, 0)
        self.assertEqual(out1.read_bytes(), out2.read_bytes())

    def test_identical_bytes_identical_crc_anywhere(self):
        chunk = sample_bytes(CHUNK, b"repeat")
        data = bytearray(sample_bytes(2 * PAGE, b"bg"))
        data[2 * CHUNK:3 * CHUNK] = chunk                     # page 1, slot 03
        data[PAGE + 39 * CHUNK:PAGE + 40 * CHUNK] = chunk     # page 2, slot 40
        lines = self.lines_of(self.encode(bytes(data)))
        rec1 = lines[3 + 2]
        rec2 = lines[60 + 3 + 39]
        self.assertTrue(rec1.startswith("03 ") and rec2.startswith("40 "))
        self.assertEqual(rec1[3:], rec2[3:])
        self.assertEqual(rec1[-6:], "%06X" % ref_crc24(chunk))

    def test_record_columns(self):
        doc = self.encode(sample_bytes(PAGE + 1 + 39, b"cols"), "x" * 150)
        for i, line in enumerate(self.lines_of(doc)):
            if i % 60 == 0:
                continue        # line 1 may exceed 90 for a long name
            self.assertLessEqual(len(line), 90, line)


# --- Parity recovery ---------------------------------------------------------------

class TestParityRecovery(EncoderTestCase):
    def assert_every_slot_recovers(self, data):
        pages = self.parse(self.encode(data))
        for page in pages:
            for slot, original in page.records.items():
                with self.subTest(page=page.number, slot=slot):
                    start = (page.number - 1) * PAGE + (slot - 1) * CHUNK
                    self.assertEqual(original, data[start:start + CHUNK])
                    self.assertEqual(self.recover(page, slot), original)
        return pages

    def test_full_page_distinct_chunks(self):
        data = sample_bytes(PAGE, b"full")
        chunks = {data[i:i + CHUNK] for i in range(0, PAGE, CHUNK)}
        self.assertEqual(len(chunks), 55, "test data has distinct chunks")
        self.assert_every_slot_recovers(data)

    def test_short_final_chunk_ending_in_zero(self):
        data = sample_bytes(CHUNK * 20 + 6, b"short") + b"\x00"
        pages = self.assert_every_slot_recovers(data)
        last = pages[0].records[21]
        self.assertEqual(len(last), 7)
        self.assertEqual(self.recover(pages[0], 21)[-1:], b"\x00")

    def test_short_final_chunk_all_zero(self):
        data = sample_bytes(PAGE + 2 * CHUNK, b"zz") + bytes(3)
        pages = self.assert_every_slot_recovers(data)
        self.assertEqual(self.recover(pages[1], 3), b"\x00\x00\x00")

    def test_two_nonidentical_pages_no_carryover(self):
        data = sample_bytes(2 * PAGE, b"two")
        self.assertNotEqual(data[:PAGE], data[PAGE:])
        pages = self.assert_every_slot_recovers(data)
        self.assertNotEqual(pages[0].parity, pages[1].parity)
        # Each page's parity is the XOR of that page's chunks only.
        for page in pages:
            acc = bytes(CHUNK)
            for chunk in page.records.values():
                acc = xor_bytes(acc, chunk.ljust(CHUNK, b"\x00"))
            self.assertEqual(acc, page.parity)

    def test_lost_parity_record_leaves_data_intact(self):
        data = sample_bytes(3000, b"noparity")
        pages = self.parse(self.encode(data))
        self.assertEqual(self.decode(pages), data)


# --- File names ---------------------------------------------------------------

class TestFileNames(EncoderTestCase):
    NAMES = [
        "archive.tar.gpg",
        "backup.2026-12-07.tar.gz.gpg",
        ".bashrc",
        ".hidden.tar.gz",
        "README",
        "résumé-ключ-鍵.txt",   # precomposed
        "café.txt",                                            # decomposed
        "\U0001F511 key.pem",
        'say "hi".txt',
        "line\nbreak.txt",
        "tab\tand\\backslash.txt",
        "x" * 200 + ".bin",
    ]

    def test_names_round_trip_through_line_1(self):
        for name in self.NAMES:
            with self.subTest(name=name):
                work = Path(tempfile.mkdtemp(dir=self.tmp))
                try:
                    (work / name).write_bytes(b"abc")
                except (OSError, ValueError):
                    self.skipTest("filesystem rejects %r" % name)
                if name not in os.listdir(work):
                    self.skipTest("filesystem altered %r" % name)
                out = work / "out.txt"
                pe.encode_file(str(work / name), str(out))
                doc = out.read_bytes()
                first = doc.split(b"\n", 1)[0].decode("ascii")
                self.assertEqual(first, "File " + json.dumps(name, ensure_ascii=True))
                self.assertEqual(json.loads(first[len("File "):]), name)
                self.assertEqual(self.parse(doc)[0].name, name)

    def test_cli_stores_basename_only(self):
        keys = self.tmp / "keys"
        keys.mkdir()
        (keys / "archive.tar.gpg").write_bytes(b"\x00secret\x00")
        result = self.run_cli("./keys/archive.tar.gpg", "-o", "archive.paper.txt",
                              cwd=self.tmp)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, b"")
        doc = (self.tmp / "archive.paper.txt").read_bytes()
        self.assertTrue(doc.startswith(b'File "archive.tar.gpg"\n'))

    def test_long_name_kept_whole(self):
        name = "n" * 120 + ".tar.gz"
        doc = self.encode(b"x", name)
        first = doc.split(b"\n", 1)[0].decode()
        self.assertGreater(len(first), 90)
        self.assertEqual(json.loads(first[5:]), name)

    @unittest.skipUnless(sys.platform.startswith("linux"), "needs byte file names")
    def test_undecodable_name_is_diagnosed(self):
        bad = os.fsencode(str(self.tmp)) + b"/bad-\xff.bin"
        try:
            with open(bad, "wb") as f:
                f.write(b"data")
        except OSError:
            self.skipTest("filesystem rejects non-UTF-8 names")
        out = self.tmp / "out.txt"
        result = subprocess.run([sys.executable, str(SCRIPT), bad, "-o", str(out)],
                                capture_output=True, timeout=60)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"not valid Unicode", result.stderr)
        self.assertFalse(out.exists())


# --- Failures --------------------------------------------------------------------

class TestFailures(EncoderTestCase):
    def setUp(self):
        super().setUp()
        self.src = self.tmp / "input.bin"
        self.data = sample_bytes(10000, b"fail")
        self.src.write_bytes(self.data)
        self.out = self.tmp / "out.paper.txt"

    def assert_failed_cleanly(self, result=None, expect_output=None):
        if result is not None:
            self.assertNotEqual(result.returncode, 0)
            self.assertTrue(result.stderr.strip(), "cause reported on stderr")
        self.assertEqual(self.src.read_bytes(), self.data, "input intact")
        if expect_output is None:
            self.assertFalse(os.path.lexists(self.out), "no output published")
        else:
            self.assertEqual(self.out.read_bytes(), expect_output)
        leftovers = [p for p in os.listdir(self.tmp) if p.endswith(".partial")]
        self.assertEqual(leftovers, [], "temporary file removed")

    def main_quiet(self, *argv):
        with mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            code = pe.main(list(argv))
        return code, err.getvalue()

    def test_success_exit_zero(self):
        result = self.run_cli(str(self.src), "-o", str(self.out))
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, b"")
        self.assertEqual(self.decode(self.parse(self.out.read_bytes())), self.data)

    def test_usage_error(self):
        result = self.run_cli(str(self.src))
        self.assertEqual(result.returncode, 2)
        self.assertIn(b"-o", result.stderr)

    def test_missing_input(self):
        result = self.run_cli(str(self.tmp / "nope.bin"), "-o", str(self.out))
        self.assertIn(b"cannot open input", result.stderr)
        self.assert_failed_cleanly(result)

    @unittest.skipIf(os.name == "nt" or os.geteuid() == 0,
                     "permission bits do not stop this user from reading")
    def test_unreadable_input(self):
        os.chmod(self.src, 0)
        self.addCleanup(os.chmod, self.src, 0o600)
        result = self.run_cli(str(self.src), "-o", str(self.out))
        os.chmod(self.src, 0o600)
        self.assert_failed_cleanly(result)

    def test_read_error_mid_stream(self):
        real_open = pe.open_regular_input

        class FailingReader:
            def __init__(self, f):
                self.f, self.calls = f, 0
            def read(self, n):
                self.calls += 1
                if self.calls > 2:
                    raise OSError(errno.EIO, "Input/output error")
                return self.f.read(n)
            def __enter__(self):
                return self
            def __exit__(self, *exc):
                self.f.close()

        def failing_open(path):
            f, size = real_open(path)
            return FailingReader(f), size

        with mock.patch.object(pe, "open_regular_input", failing_open):
            code, err = self.main_quiet(str(self.src), "-o", str(self.out))
        self.assertEqual(code, 1)
        self.assertIn("Input/output error", err)
        self.assert_failed_cleanly()

    def test_directory_input(self):
        result = self.run_cli(str(self.tmp), "-o", str(self.out))
        self.assertIn(b"directory", result.stderr)
        self.assert_failed_cleanly(result)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs FIFOs")
    def test_fifo_input_rejected_without_blocking(self):
        fifo = self.tmp / "pipe"
        os.mkfifo(fifo)
        result = self.run_cli(str(fifo), "-o", str(self.out))
        self.assertIn(b"not a regular file", result.stderr)
        self.assert_failed_cleanly(result)

    def test_existing_output_untouched(self):
        self.out.write_bytes(b"precious")
        result = self.run_cli(str(self.src), "-o", str(self.out))
        self.assertIn(b"already exists", result.stderr)
        self.assert_failed_cleanly(result, expect_output=b"precious")

    def test_output_is_input(self):
        result = self.run_cli(str(self.src), "-o", str(self.src))
        self.assertIn(b"same file as the input", result.stderr)
        self.assertEqual(self.src.read_bytes(), self.data)

    def test_output_is_alias_of_input(self):
        aliases = []
        try:
            os.link(self.src, self.tmp / "hard.bin")
            aliases.append(self.tmp / "hard.bin")
        except OSError:
            pass
        try:
            os.symlink(self.src, self.tmp / "soft.bin")
            aliases.append(self.tmp / "soft.bin")
        except OSError:
            pass
        aliases.append(Path(str(self.tmp) + "/./input.bin"))
        for alias in aliases:
            with self.subTest(alias=alias.name):
                result = self.run_cli(str(self.src), "-o", str(alias))
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"same file as the input", result.stderr)
                self.assertEqual(self.src.read_bytes(), self.data)

    @unittest.skipUnless(hasattr(os, "symlink"), "needs symlinks")
    def test_dangling_symlink_output_rejected(self):
        target = self.tmp / "target.txt"
        os.symlink(target, self.out)
        result = self.run_cli(str(self.src), "-o", str(self.out))
        self.assertIn(b"already exists", result.stderr)
        self.assertFalse(target.exists())

    def test_missing_output_directory(self):
        result = self.run_cli(str(self.src), "-o", str(self.tmp / "no" / "out.txt"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"cannot create output", result.stderr)

    @unittest.skipUnless(sys.platform.startswith("linux"), "needs RLIMIT_FSIZE")
    def test_failed_write_real_process(self):
        import resource
        import signal

        def limit_file_size():
            resource.setrlimit(resource.RLIMIT_FSIZE, (8192, 8192))
            signal.signal(signal.SIGXFSZ, signal.SIG_IGN)

        result = subprocess.run(
            [sys.executable, str(SCRIPT), str(self.src), "-o", str(self.out)],
            capture_output=True, timeout=60, preexec_fn=limit_file_size)
        self.assert_failed_cleanly(result)

    def test_failed_write_in_process(self):
        def broken_fsync(fd):
            raise OSError(errno.ENOSPC, "No space left on device")

        with mock.patch.object(pe.os, "fsync", broken_fsync):
            code, err = self.main_quiet(str(self.src), "-o", str(self.out))
        self.assertEqual(code, 1)
        self.assertIn("No space left on device", err)
        self.assert_failed_cleanly()

    def test_failed_publish(self):
        def broken_link(src, dst):
            raise OSError(errno.EIO, "Input/output error")

        with mock.patch.object(pe.os, "link", broken_link):
            code, _ = self.main_quiet(str(self.src), "-o", str(self.out))
        self.assertEqual(code, 1)
        self.assert_failed_cleanly()

    def test_output_appearing_mid_run_is_not_replaced(self):
        def late_arrival(output_path, input_path):
            Path(output_path).write_bytes(b"precious")

        with mock.patch.object(pe, "check_output_free", late_arrival):
            code, err = self.main_quiet(str(self.src), "-o", str(self.out))
        self.assertEqual(code, 1)
        self.assertIn("already exists", err)
        self.assert_failed_cleanly(expect_output=b"precious")

    def test_input_changing_size_is_detected(self):
        with self.assertRaisesRegex(pe.EncodeError, "shrank"):
            pe.write_document(io.BytesIO(bytes(100)), io.BytesIO(), "f", 200)
        with self.assertRaisesRegex(pe.EncodeError, "grew"):
            pe.write_document(io.BytesIO(bytes(100)), io.BytesIO(), "f", 50)


# --- Memory bound ---------------------------------------------------------------

class TestStreaming(EncoderTestCase):
    def test_reads_at_most_one_page_at_a_time(self):
        data = sample_bytes(PAGE * 4 + 17, b"stream")

        class RecordingReader(io.BytesIO):
            requests = []
            def read(self, n=-1):
                self.requests.append(n)
                return super().read(n)

        class RecordingWriter(io.BytesIO):
            sizes = []
            def write(self, b):
                self.sizes.append(len(b))
                return super().write(b)

        src, dst = RecordingReader(data), RecordingWriter()
        pe.write_document(src, dst, "s.bin", len(data))
        self.assertTrue(all(0 < n <= PAGE for n in src.requests), src.requests)
        self.assertLessEqual(max(dst.sizes), 60 * 91 + 64)
        self.assertEqual(self.decode(self.parse(dst.getvalue())), data)


if __name__ == "__main__":
    unittest.main()
