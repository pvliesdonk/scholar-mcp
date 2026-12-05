"""Tests for citation formatters."""

from __future__ import annotations

import json

from scholar_mcp._bibtex_escape import escape_bibtex
from scholar_mcp._citation_formatter import (
    format_bibtex,
    format_csl_json,
    format_ris,
    generate_bibtex_key,
    infer_entry_type,
)
from scholar_mcp._record_types import PaperRecord


class TestGenerateBibtexKey:
    def test_simple_key(self) -> None:
        paper: PaperRecord = {
            "authors": [{"name": "Ashish Vaswani"}],
            "year": 2017,
        }
        assert generate_bibtex_key(paper, set()) == "vaswani2017"

    def test_deduplication(self) -> None:
        paper: PaperRecord = {
            "authors": [{"name": "John Smith"}],
            "year": 2024,
        }
        seen: set[str] = set()
        k1 = generate_bibtex_key(paper, seen)
        k2 = generate_bibtex_key(paper, seen)
        k3 = generate_bibtex_key(paper, seen)
        assert k1 == "smith2024"
        assert k2 == "smith2024a"
        assert k3 == "smith2024b"

    def test_prefix_in_name(self) -> None:
        paper: PaperRecord = {
            "authors": [{"name": "Jan van Houten"}],
            "year": 2020,
        }
        assert generate_bibtex_key(paper, set()) == "houten2020"

    def test_no_authors(self) -> None:
        paper: PaperRecord = {"authors": [], "year": 2024}
        assert generate_bibtex_key(paper, set()) == "anon2024"

    def test_no_year(self) -> None:
        paper: PaperRecord = {"authors": [{"name": "Smith"}], "year": None}
        assert generate_bibtex_key(paper, set()) == "smith"

    def test_unicode_folding(self) -> None:
        paper: PaperRecord = {
            "authors": [{"name": "José García"}],
            "year": 2023,
        }
        assert generate_bibtex_key(paper, set()) == "garcia2023"


class TestInferEntryType:
    def test_conference_venue(self) -> None:
        assert infer_entry_type({"venue": "NeurIPS Proceedings"}) == "inproceedings"

    def test_workshop_venue(self) -> None:
        assert infer_entry_type({"venue": "ICML Workshop"}) == "inproceedings"

    def test_symposium_venue(self) -> None:
        assert infer_entry_type({"venue": "IEEE Symposium"}) == "inproceedings"

    def test_arxiv_preprint(self) -> None:
        paper: PaperRecord = {"venue": "", "externalIds": {"ArXiv": "2401.00001"}}
        assert infer_entry_type(paper) == "misc"

    def test_journal_fallback(self) -> None:
        assert infer_entry_type({"venue": "Nature"}) == "article"

    def test_empty_venue_no_arxiv(self) -> None:
        assert infer_entry_type({"venue": ""}) == "article"

    def test_none_venue(self) -> None:
        assert infer_entry_type({"venue": None}) == "article"

    def test_book_with_isbn(self) -> None:
        paper: PaperRecord = {
            "book_metadata": {
                "isbn_13": "9780201633610",
                "publisher": "Addison-Wesley",
            },
        }
        assert infer_entry_type(paper) == "book"

    def test_book_with_publisher_only(self) -> None:
        paper: PaperRecord = {
            "book_metadata": {"publisher": "MIT Press"},
        }
        assert infer_entry_type(paper) == "book"

    def test_book_metadata_without_isbn_or_publisher_falls_through(self) -> None:
        paper: PaperRecord = {
            "book_metadata": {"description": "A book"},
            "venue": "Nature",
        }
        assert infer_entry_type(paper) == "article"

    def test_conference_publication_type_without_keyword_venue(self) -> None:
        """S2 marks NeurIPS a conference though its venue has no keyword."""
        paper: PaperRecord = {
            "venue": "Neural Information Processing Systems",
            "publicationTypes": ["JournalArticle", "Conference"],
        }
        assert infer_entry_type(paper) == "inproceedings"

    def test_journal_publication_type_stays_an_article(self) -> None:
        """Membership of Conference is the test, not merely having types."""
        paper: PaperRecord = {"venue": "Nature", "publicationTypes": ["JournalArticle"]}
        assert infer_entry_type(paper) == "article"

    def test_venue_keywords_still_apply_without_publication_types(self) -> None:
        """A record with no publicationTypes still falls back to the venue."""
        paper: PaperRecord = {"venue": "ICML Workshop", "publicationTypes": None}
        assert infer_entry_type(paper) == "inproceedings"

    def test_conference_type_wins_over_arxiv_preprint(self) -> None:
        """A conference paper with an arXiv id is not a misc preprint."""
        paper: PaperRecord = {
            "venue": "",
            "externalIds": {"ArXiv": "2401.00001"},
            "publicationTypes": ["Conference"],
        }
        assert infer_entry_type(paper) == "inproceedings"

    def test_book_metadata_still_wins_over_conference_type(self) -> None:
        """book_metadata keeps precedence over the publication type."""
        paper: PaperRecord = {
            "book_metadata": {"publisher": "MIT Press"},
            "venue": "Neural Information Processing Systems",
            "publicationTypes": ["Conference"],
        }
        assert infer_entry_type(paper) == "book"


class TestEscapeBibtex:
    def test_special_chars(self) -> None:
        assert escape_bibtex("R&D") == r"R\&D"
        assert escape_bibtex("100%") == r"100\%"
        assert escape_bibtex("C#") == r"C\#"

    def test_unicode_accents(self) -> None:
        result = escape_bibtex("José")
        assert result == r"Jos{\'e}"

    def test_umlaut(self) -> None:
        result = escape_bibtex("Müller")
        assert result == r"M{\"u}ller"

    def test_plain_text_unchanged(self) -> None:
        assert escape_bibtex("Hello World") == "Hello World"


class TestFormatBibtex:
    def test_single_article(self) -> None:
        papers: list[PaperRecord] = [
            {
                "paperId": "abc123",
                "title": "Attention Is All You Need",
                "year": 2017,
                "venue": "Neural Information Processing Systems",
                "authors": [
                    {"name": "Ashish Vaswani"},
                    {"name": "Noam Shazeer"},
                ],
                "externalIds": {"DOI": "10.5555/3295222.3295349"},
                "openAccessPdf": {"url": "https://example.com/paper.pdf"},
                "abstract": "The dominant sequence transduction models...",
            }
        ]
        result = format_bibtex(papers, [])
        assert "@article{vaswani2017," in result
        assert "author = {Vaswani, Ashish and Shazeer, Noam}" in result
        assert "title = {{Attention Is All You Need}}" in result
        assert "year = {2017}" in result
        assert "doi = {10.5555/3295222.3295349}" in result

    def test_conference_paper(self) -> None:
        papers: list[PaperRecord] = [
            {
                "title": "BERT",
                "year": 2019,
                "venue": "Conference on NLP",
                "authors": [{"name": "Jacob Devlin"}],
                "externalIds": {},
                "openAccessPdf": None,
                "abstract": None,
            }
        ]
        result = format_bibtex(papers, [])
        assert "@inproceedings{devlin2019," in result
        assert "booktitle = {Conference on NLP}" in result

    def test_arxiv_preprint(self) -> None:
        papers: list[PaperRecord] = [
            {
                "title": "Some Preprint",
                "year": 2024,
                "venue": "",
                "authors": [{"name": "Jane Doe"}],
                "externalIds": {"ArXiv": "2401.00001"},
                "openAccessPdf": None,
                "abstract": None,
            }
        ]
        result = format_bibtex(papers, [])
        assert "@misc{doe2024," in result
        assert "eprint = {2401.00001}" in result
        assert "archivePrefix = {arXiv}" in result

    def test_errors_as_comments(self) -> None:
        errors = [
            {"identifier": "DOI:10.1/missing", "reason": "not found"},
        ]
        result = format_bibtex([], errors)
        assert "% Could not resolve: DOI:10.1/missing (not found)" in result

    def test_prefix_author_formatting(self) -> None:
        papers: list[PaperRecord] = [
            {
                "title": "Test",
                "year": 2024,
                "venue": "",
                "authors": [{"name": "Jan van Houten"}],
                "externalIds": {},
                "openAccessPdf": None,
                "abstract": None,
            }
        ]
        result = format_bibtex(papers, [])
        assert "author = {van Houten, Jan}" in result

    def test_missing_fields_omitted(self) -> None:
        papers: list[PaperRecord] = [
            {
                "title": "Minimal Paper",
                "year": 2024,
                "venue": "",
                "authors": [{"name": "Smith"}],
                "externalIds": {},
                "openAccessPdf": None,
                "abstract": None,
            }
        ]
        result = format_bibtex(papers, [])
        # Should not contain doi or url fields
        lines = result.split("\n")
        field_lines = [line.strip() for line in lines if "=" in line]
        field_names = [line.split("=")[0].strip() for line in field_lines]
        assert "doi" not in field_names
        assert "url" not in field_names


class TestFormatBibtexBook:
    def test_book_entry_type_and_fields(self) -> None:
        papers: list[PaperRecord] = [
            {
                "title": "Deep Learning",
                "authors": [{"name": "Ian Goodfellow"}],
                "year": 2016,
                "venue": "",
                "externalIds": {},
                "book_metadata": {
                    "isbn_13": "9780262035613",
                    "publisher": "MIT Press",
                    "edition": "1st",
                    "authors": [],
                },
            }
        ]
        result = format_bibtex(papers, [])
        assert "@book{goodfellow2016," in result
        assert "publisher = {MIT Press}" in result
        assert "edition = {1st}" in result
        assert "isbn = {9780262035613}" in result
        assert "journal" not in result

    def test_book_author_fallback(self) -> None:
        papers: list[PaperRecord] = [
            {
                "title": "Some Book",
                "authors": [],
                "year": 2020,
                "venue": "",
                "externalIds": {},
                "book_metadata": {
                    "isbn_13": "9781234567890",
                    "publisher": "Publisher",
                    "authors": ["Alice Smith", "Bob Jones"],
                },
            }
        ]
        result = format_bibtex(papers, [])
        assert "@book{" in result
        assert "author = {Smith, Alice and Jones, Bob}" in result


class TestFormatCslJson:
    def test_single_paper(self) -> None:
        papers: list[PaperRecord] = [
            {
                "title": "Attention Is All You Need",
                "year": 2017,
                "venue": "Neural Information Processing Systems",
                "authors": [
                    {"name": "Ashish Vaswani"},
                    {"name": "Jan van Houten"},
                ],
                "externalIds": {"DOI": "10.5555/3295222.3295349"},
                "openAccessPdf": {"url": "https://example.com/paper.pdf"},
                "abstract": "The dominant sequence...",
            }
        ]
        result = json.loads(format_csl_json(papers, []))
        assert len(result["citations"]) == 1
        assert result["errors"] == []
        entry = result["citations"][0]
        assert entry["title"] == "Attention Is All You Need"
        assert entry["type"] == "article-journal"
        assert entry["issued"] == {"date-parts": [[2017]]}
        assert entry["author"][0] == {"family": "Vaswani", "given": "Ashish"}
        assert entry["author"][1] == {
            "family": "Houten",
            "given": "Jan",
            "non-dropping-particle": "van",
        }

    def test_errors_in_output(self) -> None:
        errors = [{"identifier": "bad_id", "reason": "not found"}]
        result = json.loads(format_csl_json([], errors))
        assert result["citations"] == []
        assert len(result["errors"]) == 1
        assert result["errors"][0]["identifier"] == "bad_id"

    def test_missing_year(self) -> None:
        papers: list[PaperRecord] = [
            {
                "title": "No Year",
                "year": None,
                "venue": "",
                "authors": [{"name": "Smith"}],
                "externalIds": {},
                "openAccessPdf": None,
                "abstract": None,
            }
        ]
        result = json.loads(format_csl_json(papers, []))
        assert "issued" not in result["citations"][0]


class TestFormatCslJsonBook:
    def test_book_type_and_fields(self) -> None:
        papers: list[PaperRecord] = [
            {
                "title": "Deep Learning",
                "authors": [{"name": "Ian Goodfellow"}],
                "year": 2016,
                "venue": "",
                "externalIds": {},
                "book_metadata": {
                    "isbn_13": "9780262035613",
                    "publisher": "MIT Press",
                    "authors": [],
                },
            }
        ]
        result_str = format_csl_json(papers, [])
        result = json.loads(result_str)
        entry = result["citations"][0]
        assert entry["type"] == "book"
        assert entry["publisher"] == "MIT Press"
        assert entry["ISBN"] == "9780262035613"

    def test_book_author_fallback_csl(self) -> None:
        papers: list[PaperRecord] = [
            {
                "title": "Some Book",
                "authors": [],
                "year": 2020,
                "venue": "",
                "externalIds": {},
                "book_metadata": {
                    "isbn_13": "9781234567890",
                    "publisher": "Publisher",
                    "authors": ["Alice Smith"],
                },
            }
        ]
        result_str = format_csl_json(papers, [])
        result = json.loads(result_str)
        entry = result["citations"][0]
        assert entry["author"][0]["family"] == "Smith"
        assert entry["author"][0]["given"] == "Alice"

    def test_book_author_prefix_and_suffix_csl(self) -> None:
        """Authors with von-prefix and suffix map to CSL non-dropping-particle and suffix."""
        papers: list[PaperRecord] = [
            {
                "title": "Some Book",
                "authors": [],
                "year": 2020,
                "venue": "",
                "externalIds": {},
                "book_metadata": {
                    "isbn_13": "9781234567890",
                    "publisher": "Publisher",
                    "authors": ["Jan van Houten Jr."],
                },
            }
        ]
        result_str = format_csl_json(papers, [])
        result = json.loads(result_str)
        author = result["citations"][0]["author"][0]
        assert author["family"] == "Houten"
        assert author["given"] == "Jan"
        assert author["non-dropping-particle"] == "van"
        assert author["suffix"] == "Jr."


class TestFormatRis:
    def test_single_journal_article(self) -> None:
        papers: list[PaperRecord] = [
            {
                "title": "Attention Is All You Need",
                "year": 2017,
                "venue": "Nature",
                "authors": [
                    {"name": "Ashish Vaswani"},
                    {"name": "Noam Shazeer"},
                ],
                "externalIds": {"DOI": "10.5555/3295222.3295349"},
                "openAccessPdf": {"url": "https://example.com/paper.pdf"},
                "abstract": "The dominant sequence...",
            }
        ]
        result = format_ris(papers, [])
        assert "TY  - JOUR" in result
        assert "AU  - Vaswani, Ashish" in result
        assert "AU  - Shazeer, Noam" in result
        assert "TI  - Attention Is All You Need" in result
        assert "PY  - 2017///" in result
        assert "JO  - Nature" in result
        assert "DO  - 10.5555/3295222.3295349" in result
        assert "ER  -" in result

    def test_conference_paper(self) -> None:
        papers: list[PaperRecord] = [
            {
                "title": "BERT",
                "year": 2019,
                "venue": "Conference on NLP",
                "authors": [{"name": "Jacob Devlin"}],
                "externalIds": {},
                "openAccessPdf": None,
                "abstract": None,
            }
        ]
        result = format_ris(papers, [])
        assert "TY  - CONF" in result
        assert "BT  - Conference on NLP" in result

    def test_errors_as_comments(self) -> None:
        errors = [{"identifier": "bad_id", "reason": "not found"}]
        result = format_ris([], errors)
        assert "% Could not resolve: bad_id (not found)" in result

    def test_multiple_papers_separated(self) -> None:
        papers: list[PaperRecord] = [
            {
                "title": "Paper 1",
                "year": 2024,
                "venue": "",
                "authors": [{"name": "Smith"}],
                "externalIds": {},
                "openAccessPdf": None,
                "abstract": None,
            },
            {
                "title": "Paper 2",
                "year": 2024,
                "venue": "",
                "authors": [{"name": "Jones"}],
                "externalIds": {},
                "openAccessPdf": None,
                "abstract": None,
            },
        ]
        result = format_ris(papers, [])
        assert result.count("ER  -") == 2


class TestFormatRisBook:
    def test_book_type_and_fields(self) -> None:
        papers: list[PaperRecord] = [
            {
                "title": "Deep Learning",
                "authors": [{"name": "Ian Goodfellow"}],
                "year": 2016,
                "venue": "",
                "externalIds": {},
                "book_metadata": {
                    "isbn_13": "9780262035613",
                    "publisher": "MIT Press",
                    "authors": [],
                },
            }
        ]
        result = format_ris(papers, [])
        assert "TY  - BOOK" in result
        assert "PB  - MIT Press" in result
        assert "SN  - 9780262035613" in result

    def test_book_author_fallback_ris(self) -> None:
        papers: list[PaperRecord] = [
            {
                "title": "Some Book",
                "authors": [],
                "year": 2020,
                "venue": "",
                "externalIds": {},
                "book_metadata": {
                    "isbn_13": "9781234567890",
                    "publisher": "Publisher",
                    "authors": ["Alice Smith"],
                },
            }
        ]
        result = format_ris(papers, [])
        assert "TY  - BOOK" in result
        assert "AU  - Smith, Alice" in result

    def test_book_author_suffix_ris(self) -> None:
        """Authors with a suffix emit Last, First, Suffix in RIS AU field."""
        papers: list[PaperRecord] = [
            {
                "title": "Some Book",
                "authors": [],
                "year": 2020,
                "venue": "",
                "externalIds": {},
                "book_metadata": {
                    "isbn_13": "9781234567890",
                    "publisher": "Publisher",
                    "authors": ["Martin Luther King Jr."],
                },
            }
        ]
        result = format_ris(papers, [])
        assert "AU  - King, Martin Luther, Jr." in result
