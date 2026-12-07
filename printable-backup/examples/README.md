# Examples

Print-ready PDFs of `paper-encode` and `paper-decode` themselves, run through
`paper-encode`, once as they are and once compressed with 7-Zip first.

| PDF | Input | Input bytes | Pages | PDF bytes |
|---|---|---:|---:|---:|
| `paper-encode.pdf`    | the encoder script            |  7,473 |  4 | 48,644 |
| `paper-encode.7z.pdf` | the encoder, 7-Zip compressed |  2,993 |  2 | 46,017 |
| `paper-decode.pdf`    | the decoder script            | 27,766 | 13 | 67,134 |
| `paper-decode.7z.pdf` | the decoder, 7-Zip compressed |  8,617 |  4 | 54,513 |

The page count is what matters on paper. 7-Zip (`-mx=9`) makes the decoder
3.2 times smaller, so its printout drops from 13 pages to 4, and the encoder
drops from 4 pages to 2. Each page holds 2,200 bytes whatever the input.

The PDF file size says little about paper. About 40 KB of every PDF is the
embedded Courier font. Without it (`text-to-pdf` with no `--font`) the PDFs are
8,018, 5,391, 26,509 and 13,888 bytes. The page text is Flate-compressed
inside the PDF, which squeezes most of the hex back out, so a PDF ends up about
the size of its input. Compressed input does not shrink again, so the `.7z`
PDFs gain less.

## How they were made

```sh
./build-examples.sh        # needs 7z and the Courier 10 Pitch font; see the script
```

`text-to-pdf` (Python standard library only) lays each page out at the
format's geometry: US Letter, half-inch margins, 10 pt Courier on 12 pt lines,
with characters exactly 6 pt apart so a 90-column record fills the line. The
text is vector text, sharp at any zoom or print resolution. It embeds Courier
10 Pitch (Bitstream, freely redistributable) because a PDF that only names
"Courier" gets whatever font the viewer substitutes. poppler, for example,
uses Liberation Mono, which OCR misreads far more often. The builds are
reproducible: same scripts in, same PDFs out.

## Checked with real OCR

Each PDF was rasterized at 300 dpi (`pdftoppm -r 300 -gray`), read with
Tesseract 5.3.4 (`--psm 6`) and decoded with `paper-decode`. The `.7z`
results were then extracted. All four gave back the exact scripts in this
repository. Tesseract misread 25 to 82 lines per document, and the checksums
and parity lines repaired all of them.

To restore one yourself:

```sh
pdftoppm -r 300 -gray -png paper-decode.7z.pdf page
for p in page-*.png; do tesseract "$p" stdout --psm 6; done > scan.txt
../paper-decode scan.txt -o paper-decode.7z && 7z x paper-decode.7z
```

(Set `OMP_THREAD_LIMIT=1` if Tesseract runs slowly. Its thread pool can stall
when the CPUs are busy.)
