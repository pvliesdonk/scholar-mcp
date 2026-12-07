# Docling conversion fixtures

Excerpts of Markdown that docling-serve produced, copied byte for byte from
this project's production Markdown cache on 2026-12-06 for #859:

| File | Source lines | Captured for |
| --- | --- | --- |
| `nist_sp800_207_front_matter.md` | 45-61 | justified text converted with two spaces between words |
| `nist_sp800_207_components.md` | 285-291 | a sentence split into two paragraphs at a page break ("into its" / "two logical components") |
| `nist_sp800_207_references.md` | 720-725 | a hyphen left with a space after it where a line broke: between letters (`us- cert`, `wp- content`) and before a digit (`M- 19-03`) |

The source is the cached conversion of NIST SP 800-207, *Zero Trust
Architecture* (2020, <https://doi.org/10.6028/NIST.SP.800-207>), a work of
the United States government. The cached file was 186,729 bytes, 852 lines,
SHA-256 `185ba41af89d6b44328ad76f04b79bf18c58560594955c6d146d53e01cefbb72`,
last written on 2026-10-01. Each excerpt is a whole-line slice of it
(`sed -n '<first>,<last>p'`), ending in the newline the source line had.

**Do not edit these to make a test pass.** They show what a real conversion
contains. If a test disagrees with them, the test or the code is wrong.

The other artefacts the matcher handles (soft hyphens, no-break spaces,
curly quotes, dashes) occur in this project's
conversions only in documents not cleared for copying here, so those cases
are tested on hand-written strings.
