"""A synthetic personal library: a ``.bib`` file and the documents it names.

Every entry, title, author and path here is invented. :func:`write_library`
lays the library out under a folder the test owns, so the personal-library
tests of later layers (fetch, search, standards) can share it.

Layout written under *base*::

    base/
      bib/library.bib             the BibTeX file
      docs/smith2020.pdf          a PDF
      docs/late-header.pdf        a PDF whose header follows leading bytes
      docs/handbook.pdf           named .pdf, but plain text
      docs/std-preview.pdf        a PDF (Zotero form, after an HTML snapshot)
      docs/std-preview.html       the snapshot

``docs/missing.pdf`` is named by an entry and deliberately absent.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

PDF_BYTES = b"%PDF-1.7\n%synthetic\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"

# The file paths are relative to *base*, not to ``bib/``, the way a
# repository that keeps its ``.bib`` in a subfolder lays them out.
BIB_TEXT = r"""
@string{acme = {Acme Research Labs}}

@article{Smith2020,
  author = {Smith, Jane and M{\"u}ller, Andr{\'e} and {Widget and Gadget Consortium}},
  title = {Secure {Widgets}: A {Field} Study},
  journal = {Journal of Synthetic Results},
  year = {2020},
  number = {4},
  doi = {https://doi.org/10.1234/SYNTH.2020.001},
  keywords = {widgets, field study; security},
  url = {https://example.org/smith2020?id=50%25},
  file = {docs/smith2020.pdf}
}

@misc{doe2021,
  author = {Doe, John},
  title = {Preprint on Gadgets},
  year = {2021},
  archivePrefix = {arXiv},
  eprint = {2101.00001v2},
  file = {docs/missing.pdf}
}

@book{handbook2019,
  author = acme,
  title = {The Widget Handbook},
  year = {2019},
  isbn = {0-306-40615-2},
  file = {docs/handbook.pdf}
}

@techreport{std2018,
  author = {{International Widget Commission}},
  title = {IWC Widget Safety, Part 1},
  year = {2018},
  number = {IEC 62443-4-1:2018},
  keywords = {preview},
  file = {Snapshot:docs/std-preview.html:text/html;Full Text:docs/std-preview.pdf:application/pdf}
}

@online{nofile2022,
  author = {Roe, Richard},
  title = {A Note Without a File},
  date = {2022-03-14},
  eprinttype = {arxiv},
  eprint = {arXiv:hep-th/9901001v3},
  number = {4}
}

@misc{late2023,
  author = {Poe, Edgar},
  title = {Late Header},
  year = {2023},
  file = {docs/late-header.pdf}
}

@misc{Smith2020,
  title = {A second entry reusing a citekey},
  year = {1999}
}

@misc{twice2024,
  title = {Twice Dated},
  year = {2024},
  urldate = {2024-01-01},
  urldate = {2024-01-02},
  year = {2025},
  file = {docs/smith2020.pdf}
}

@misc{broken,
  title = {Never closed
"""


def write_library(base: Path) -> Path:
    """Write the synthetic library under *base*.

    Args:
        base: An empty folder the test owns; it becomes the library root.

    Returns:
        The path of the ``.bib`` file.
    """
    docs = base / "docs"
    docs.mkdir(parents=True)
    (docs / "smith2020.pdf").write_bytes(PDF_BYTES)
    (docs / "late-header.pdf").write_bytes(b"\x00" * 16 + PDF_BYTES)
    (docs / "handbook.pdf").write_text("Plain text, not a PDF.\n")
    (docs / "std-preview.pdf").write_bytes(PDF_BYTES)
    (docs / "std-preview.html").write_text("<html></html>\n")
    bib = base / "bib" / "library.bib"
    bib.parent.mkdir()
    bib.write_text(BIB_TEXT, encoding="utf-8")
    return bib
