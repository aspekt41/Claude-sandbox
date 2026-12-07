# printable-backup

`paper-encode` turns one file into a paginated, plain-text document that you can
print and keep as a paper backup. It is meant for small, important files such as
SSH keys, GPG exports and recovery codes.

Each line shows a line number, 40 bytes of the file written as 80 hex digits,
and a CRC-24 checksum of those bytes. The last record on each page is an XOR
parity line, which can rebuild any one missing or unreadable data line on that
page.

`paper-decode` reverses the process. It takes the OCR text of the printed
pages and writes back the original file. It checks every line, corrects common
OCR mix-ups, and uses the parity lines to fill gaps.

Python 3 standard library only. There are no dependencies and nothing to install.

## Usage

```sh
./paper-encode INPUT -o OUTPUT
```

Example:

```console
$ ./paper-encode ./keys/archive.tar.gpg -o archive.paper.txt
$ head -5 archive.paper.txt
File "archive.tar.gpg"
Page 1 of 3 | Bytes 1-2200 of 5000 | Lines 01-55 hold 2200 bytes
LINE# HEX CRC | CRC-24/OpenPGP of decoded bytes | Line 56 = XOR 01-55
01 35F34D906DF89F45EDC867BBC871919969091BEAB153AFD10176C53368D711C88749E92AA953F35E 9AFB83
02 4DFAB5BB5E76A13DBBC7D5983822BEFA12FD703C028C6C90B2E1A4AA47696CF4E4D008D845566AEB B84685
```

On Windows, run `python paper-encode INPUT -o OUTPUT`.

When printing, use **10-point Courier** (or a Courier clone such as FreeMono or
Nimbus Mono) on US Letter with half-inch margins. Turn off the printer's own
headers, footers and line wrapping. Each form feed in the file starts a new
page. The font matters for OCR: in testing, other monospace fonts (DejaVu Sans
Mono, Liberation Mono, JetBrains Mono) were misread far more often.

## Behaviour

- The input is read as raw bytes, so any file type works, including empty files.
- The input path must name a regular file. Directories, FIFOs and missing or
  unreadable files are rejected.
- The output must not already exist. Paths that resolve to the input file, such
  as hard links and symlinks, are rejected too. An existing output is never
  overwritten.
- The output is first written to a hidden `.<name>.*.partial` file in the same
  directory, synced to disk, and only then hard-linked to its final name. If
  anything fails, that temporary file is deleted, so a partial document is never
  left at the output path.
- The output file is created with mode `0600`, because it often contains key
  material.
- Errors are printed to stderr and the exit status is nonzero. The exit status
  is `1` for an encoding failure and `2` for a usage error.
- Memory use stays bounded: the input is read one page (2,200 bytes) at a time.
- Running it again on an unchanged input produces byte-identical output.

## Page format

| Line  | Content |
|-------|---------|
| 1     | `File ` followed by the input basename as a JSON string (`json.dumps(name, ensure_ascii=True)`). This line may exceed 90 columns for a long name. |
| 2     | Where this page fits, with 1-based byte numbers, for example `Page 3 of 3 \| Bytes 4401-5000 of 5000 \| Lines 01-15 hold 600 bytes`. An empty file reads `Page 1 of 1 \| Empty file: 0 bytes, no data lines`. |
| 3     | A one-line decoding key, the same on every page: `LINE# HEX CRC \| CRC-24/OpenPGP of decoded bytes \| Line 56 = XOR 01-55` |
| 4–58  | Data records `01`–`55`: `NN HEX CRC`. Unused slots are empty lines. |
| 59    | Parity record `56`: the XOR of the page's chunks, each zero-padded to 40 bytes |
| 60    | `Page p of n` |

- To get the file back, hex-decode records 01–55 on each page and
  concatenate them, page by page. Line 2 tells you where each page's bytes
  belong and how long the whole file is, so pages can be checked for gaps
  or put back in order.
- The file is split into 40-byte chunks, each written as uppercase hex, and each
  page holds up to 55 chunks (2,200 bytes). Line numbering restarts at `01` on
  every page. A short final chunk is written at its real length.
- A full record is exactly 90 columns: 2 + 1 + 80 + 1 + 6.
- The checksum is CRC-24/OPENPGP (RFC 4880 §6.1) of the raw chunk bytes, printed
  as six uppercase hex digits.
- The output is UTF-8 with no BOM. Every line ends in LF. A single form feed
  separates pages, and there is none after the last page.

## Restoring with paper-decode

Scan the printed pages, run them through any OCR tool, and save all of the
recognized text in one plain-text file, with the pages in order. With
[Tesseract](https://github.com/tesseract-ocr/tesseract), treat each page as a
single block of text (`--psm 6`):

```sh
for page in page*.png; do tesseract "$page" stdout --psm 6; done > scan.txt
./paper-decode scan.txt -o archive.tar.gpg     # or: ... | ./paper-decode - -o FILE
```

```console
$ ./paper-decode scan.txt -o archive.tar.gpg
paper-decode: note: page 2 line 31: rebuilt from line 56 (checksum does not match, even with 3 repairs)
paper-decode: note: repaired OCR mistakes on 56 lines (-v lists them)
paper-decode: restored "archive.tar.gpg": 5000 bytes from 3 pages to archive.tar.gpg
```

What the decoder tolerates:

- **Layout noise.** Missing form feeds, extra blank lines, CRLF line endings,
  added or dropped spaces (even inside the hex), full-width characters,
  duplicated lines, and stray text such as page edges. A lost
  "Page p of n" line is worked out from the line numbers, and a misread line
  number is corrected from its neighbours.
- **Columns.** Some OCR settings split a page into blocks: line numbers, data
  and checksums. The decoder lines these up again by position. If a block lost
  or gained a piece so the blocks no longer line up, it says so and asks for
  single-block OCR (`--psm 6`).
- **Misread characters.** Each character is read as the hex digit it most
  likely stands for (`O`→`0`, `l`/`I`→`1`, `S`→`5`, `Z`→`2`, `G`→`6`,
  `T`→`7`, ...; the full table is `READS_AS`, built partly from mistakes
  Tesseract actually made). If a line fails its checksum, the decoder looks for
  the cheapest repair of at most three edits (`MAX_EDITS`):
  - a less likely reading of a look-alike (`0`/`D`, `8`/`B`, `E`/`F`, `I`→`9`, ...) costs 1;
  - any other single digit costs 2 (one per line);
  - removing a stray character costs 1 (up to two anywhere, or up to eight
    that cannot be printed hex such as `.`, `O`, `S` or `é`, when the line has
    few enough of those that the choices can be tried quickly).

  A repair is accepted only if exactly one result at the lowest cost matches
  the line's checksum. A misread checksum digit counts as an edit too.
- **Lost or hopeless lines.** One unreadable data line per page is rebuilt
  from line 56, then checked against the line's printed checksum (allowing
  two misread digits, since the rebuilt data is already trustworthy).
- **Cross-check.** On every complete page, line 56 must equal the XOR of the
  data lines. A repair that happened to pass the checksum but was wrong is
  caught here and the line is rebuilt from parity instead.
- **Several OCR passes.** Give it the text of more than one OCR run in one file
  (for example with different settings). Each line is taken from whichever
  reading decodes.

If any page cannot be fully recovered, the decoder writes nothing, exits with
status 1, and lists every problem line, for example
`page 1 line 05: line is missing`. Rescan, run OCR again, or retype those lines
and run it again.

The file name on line 1 is only shown on screen, and since it has no checksum
it may itself be misread. The decoder writes only to the path given with `-o`,
so a damaged or hostile scan can't choose where the file goes. Output is
published in the same way as for `paper-encode`: it never overwrites an
existing file, and nothing is left behind if the run fails.

### Real OCR results

Pages were rendered at the spec's geometry, given scan-like damage (blur,
slight tilt, specks), read with Tesseract 5.3.4, and decoded. "Restored" means
byte-identical output.

| Setup | Restored |
|---|---|
| Courier or FreeMono, `--psm 6`, 200–300 dpi, blur up to 2.2 px | 16 of 16 |
| Courier or FreeMono, Tesseract's default layout mode | 5 of 8 (the rest: columns did not line up) |
| DejaVu Sans Mono, Liberation Mono or JetBrains Mono | 3 of 7 |

The files were random binary, a mostly-zero file, an SSH private key, a tar
archive, this README, and the encoder script itself, from 2 to 10 pages. On
Courier pages Tesseract misread 20–60% of lines, depending on blur; nearly all
were repaired, and the parity line covered the rest. An earlier Base64 version of
the format could not be restored at all: 0 of 69 lines were read exactly.

### Example PDFs

[`examples/`](examples/) holds print-ready PDFs of this tool's own two
scripts, encoded as they are and after 7-Zip compression. Compression cuts
the decoder from 13 pages to 4. The folder also has `text-to-pdf`, a
standard-library PDF writer, and a script that rebuilds the PDFs. All four
PDFs were rasterized, run through Tesseract and decoded back to the exact
scripts.

### Recovering one damaged line (by hand)

To rebuild one missing or CRC-failing data line, hex-decode the page's parity
record and XOR it with every other data chunk on that page, zero-padding short
chunks to 40 bytes. If the damaged chunk is the file's last, shorter chunk, keep
only its real length. That length is the page's byte count on line 2 minus
`(line-1)*40`, capped at 40. The tests and `paper-decode` carry out this
procedure.

## Tests

```sh
cd printable-backup
python3 -m unittest discover -s tests -v
```

The tests cover the following:

- The worked `sample.bin` example, byte for byte.
- Every example in the spec's conformance table.
- Lengths 0, 1, 2, 39, 40, 41, 2,199, 2,200, 2,201, 4,400 and 4,401, each
  decoded back to the exact input.
- Rebuilding every slot from parity, including a short final chunk ending in
  zero, and across two different pages.
- Filenames: multiple extensions, dotfiles, Unicode, quotes, newlines and
  undecodable names.
- Failures: missing, unreadable or directory input, an existing or aliased
  output, a failed write and a failed publish.

Decoder tests (`tests/test_paper_decode.py`) cover the following:

- Round trips at every length above.
- Simulated OCR damage: spacing, specks, blank lines, full-width characters,
  lowercase hex, duplicates, misread headers, and missing page headers.
- One and two look-alike swaps, including in line numbers, checksums, the
  parity line and a short final line.
- Mistakes copied from real Tesseract output: stray characters, `9` read as
  `I`, an arbitrary wrong digit, marks before a line number, misread line
  numbers, checksums moved into a block, and three kinds of column split.
- Every line on a page rebuilt from parity in turn.
- A wrong correction caught by the parity cross-check.
- Failures: two bad lines on one page, a bad line plus bad parity, a missing
  page, no header, an existing output, and a failed write.

`tests/test_real_ocr.py` runs the whole path with a real OCR engine: it renders
pages with a Courier font, adds blur and specks, runs Tesseract, and decodes.
It needs Pillow, Tesseract and a Courier-style font, and skips itself when any
is missing; it is the only part of the project that uses anything beyond the
standard library.

The unreadable-input test is skipped when running as root.

## Differences from the original spec

**Hex instead of Base64.** The spec called for Base64 with 60 bytes per line.
Real OCR could not read it: Tesseract confuses `l`/`1`/`I`, `O`/`0` and the
upper- and lower-case forms of letters such as `s`, `k`, `u`, `v` and `z`,
which are different symbols in Base64. Not one Base64 line was read exactly
in any setting tried, while the same bytes in hex were read almost
perfectly. Records now hold 40 bytes as 80 uppercase hex digits, so a page
holds 2,200 bytes instead of 3,300 (about 50% more paper). The checksum,
parity scheme, line count and 90-column width are unchanged.

**Header wording.** The wording of lines 2, 3 and 60 was changed on purpose. The spec gave
`Page p/n | Bytes B`, a `Paper/1 | ...` legend, and `Page p/n`. Line 2 now
shows which bytes of the file the page holds. Line 3 is now only a decoding
key, and the `Paper/1` format tag has been dropped. The footer matches line 2's
`Page p of n` wording. Lines 2 and 3 fit within 90 columns, though line 2 can
run longer for files of several hundred megabytes.

**Restore command.** The spec put a restore command out of scope.
`paper-decode` was added afterwards.

## Out of scope

OCR itself (use any OCR tool and give its text to `paper-decode`), printer
drivers, compression, encryption and any key-specific parsing. Compress or
encrypt the file before encoding it if you want either. PDF output is only an
example helper (`examples/text-to-pdf`), not part of the tools.
