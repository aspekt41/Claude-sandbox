# printable-backup

`paper-encode` turns one file into a paginated, plain-text document that you can
print and keep as a paper backup. It is meant for small, important files such as
SSH keys, GPG exports and recovery codes.

Each line shows a line number, a Base64 encoding of 60 bytes of the file, and a
CRC-24 checksum of those bytes. The last record on each page is an XOR parity
line, which can rebuild any one missing or unreadable data line on that page.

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
Page 1 of 2 | Bytes 1-3300 of 5000 | Lines 01-55 hold 3300 bytes
LINE# BASE64 CRC | CRC-24/OpenPGP of decoded bytes | Line 56 = XOR 01-55
01 BsgHF0/JdeGFmwHZeUuGtxnXmHV0Kb1YYrh01Srk+idCFGzNmP+iuebdJQShZTMoXejHkfxJSmhkvXff 19A3A7
02 QCsOApZy1Fq/2hJeIwbWv5aEfuePhlOT8TV8ow5eATCD2LT/0VhKDSc5DdxTt+5k+NkmDoIp+vz6J/+n A0C5A8
```

On Windows, run `python paper-encode INPUT -o OUTPUT`.

When printing, use 10-point Courier on US Letter with half-inch margins. Turn
off the printer's own headers, footers and line wrapping. Each form feed in the
file starts a new page.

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
- Memory use stays bounded: the input is read one page (3,300 bytes) at a time.
- Running it again on an unchanged input produces byte-identical output.

## Page format

| Line  | Content |
|-------|---------|
| 1     | `File ` followed by the input basename as a JSON string (`json.dumps(name, ensure_ascii=True)`). This line may exceed 90 columns for a long name. |
| 2     | Where this page fits, with 1-based byte numbers, for example `Page 2 of 2 \| Bytes 3301-5000 of 5000 \| Lines 01-29 hold 1700 bytes`. An empty file reads `Page 1 of 1 \| Empty file: 0 bytes, no data lines`. |
| 3     | A one-line decoding key, the same on every page: `LINE# BASE64 CRC \| CRC-24/OpenPGP of decoded bytes \| Line 56 = XOR 01-55` |
| 4–58  | Data records `01`–`55`: `NN BASE64 CRC`. Unused slots are empty lines. |
| 59    | Parity record `56`: the XOR of the page's chunks, each zero-padded to 60 bytes |
| 60    | `Page p of n` |

- To get the file back, Base64-decode records 01–55 on each page and
  concatenate them, page by page. Line 2 tells you where each page's bytes
  belong and how long the whole file is, so pages can be checked for gaps
  or put back in order.
- The file is split into 60-byte chunks, and each page holds up to 55 chunks
  (3,300 bytes). Line numbering restarts at `01` on every page.
- A full record is exactly 90 columns: 2 + 1 + 80 + 1 + 6.
- The checksum is CRC-24/OPENPGP (RFC 4880 §6.1) of the raw chunk bytes, printed
  as six uppercase hex digits.
- The output is UTF-8 with no BOM. Every line ends in LF. A single form feed
  separates pages, and there is none after the last page.

### Recovering one damaged line (by hand)

To rebuild one missing or CRC-failing data line, Base64-decode the page's parity
record and XOR it with every other data chunk on that page, zero-padding short
chunks to 60 bytes. If the damaged chunk is the file's last, shorter chunk, keep
only its real length. That length is the page's byte count on line 2 minus
`(line-1)*60`, capped at 60. A restore command is out of scope for version 1.
The tests carry out this procedure.

## Tests

```sh
cd printable-backup
python3 -m unittest discover -s tests -v
```

The tests cover the following:

- The worked `sample.bin` example, byte for byte.
- Every example in the spec's conformance table.
- Lengths 0, 1, 2, 59, 60, 61, 3,299, 3,300, 3,301, 6,600 and 6,601, each
  decoded back to the exact input.
- Rebuilding every slot from parity, including a short final chunk ending in
  zero, and across two different pages.
- Filenames: multiple extensions, dotfiles, Unicode, quotes, newlines and
  undecodable names.
- Failures: missing, unreadable or directory input, an existing or aliased
  output, a failed write and a failed publish.

The unreadable-input test is skipped when running as root.

## Differences from the original spec

The records, checksums, parity and page geometry follow the spec exactly. The
wording of lines 2, 3 and 60 was changed on purpose. The spec gave
`Page p/n | Bytes B`, a `Paper/1 | ...` legend, and `Page p/n`. Line 2 now
shows which bytes of the file the page holds. Line 3 is now only a decoding
key, and the `Paper/1` format tag has been dropped. The footer matches line 2's
`Page p of n` wording. Lines 2 and 3 fit within 90 columns, though line 2 can
run longer for files of several hundred megabytes.

## Out of scope (v1)

OCR, a restore command, PDF generation, printer drivers, compression,
encryption and any key-specific parsing.
