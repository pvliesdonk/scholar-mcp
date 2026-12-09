---
type: Reference
title: How docling reports a failed VLM enrichment
description: What a docling-serve conversion returns when the API VLM behind formula, code or picture enrichment fails, and how a client can tell.
subject_version: "docling-serve 1.41.0 (locks docling-slim 2.155.0, docling-core 2.108.0)"
valid_for: "the standard PDF pipeline with do_formula_enrichment, do_code_enrichment and do_picture_description using api_openai engines, docling 2.x"
generated:
  by: process:researching-references
  at: 2026-12-09T12:30:00+01:00
stale_after: 2027-06-09T12:30:00+01:00
verified:
  - by: process:researching-references
    at: 2026-12-09T12:30:00+01:00
status: draft
sources:
  - id: api-image-request
    title: docling 2.155.0 docling/utils/api_image_request.py (_failed_request, api_image_request)
    resource: https://github.com/docling-project/docling/blob/v2.155.0/docling/utils/api_image_request.py
    accessed: 2026-12-09
  - id: code-formula
    title: docling 2.155.0 docling/models/stages/code_formula/code_formula_vlm_model.py
    resource: https://github.com/docling-project/docling/blob/v2.155.0/docling/models/stages/code_formula/code_formula_vlm_model.py
    accessed: 2026-12-09
  - id: picture-description
    title: docling 2.155.0 docling/models/picture_description_base_model.py
    resource: https://github.com/docling-project/docling/blob/v2.155.0/docling/models/picture_description_base_model.py
    accessed: 2026-12-09
  - id: base-pipeline
    title: docling 2.155.0 docling/pipeline/base_pipeline.py (execute, _enrich_document)
    resource: https://github.com/docling-project/docling/blob/v2.155.0/docling/pipeline/base_pipeline.py
    accessed: 2026-12-09
  - id: standard-pipeline
    title: docling 2.155.0 docling/pipeline/standard_pdf_pipeline.py (status determination)
    resource: https://github.com/docling-project/docling/blob/v2.155.0/docling/pipeline/standard_pdf_pipeline.py
    accessed: 2026-12-09
  - id: core-md
    title: docling-core 2.108.0 docling_core/transforms/serializer/markdown.py (FormulaItem)
    resource: https://github.com/docling-project/docling-core/blob/v2.108.0/docling_core/transforms/serializer/markdown.py
    accessed: 2026-12-09
  - id: serve-response
    title: docling-serve 1.41.0 docling_serve/response_preparation.py
    resource: https://github.com/docling-project/docling-serve/blob/v1.41.0/docling_serve/response_preparation.py
    accessed: 2026-12-09
---

# How docling reports a failed VLM enrichment

scholar-mcp's VLM conversion (`_docling_client.py`: `_convert_vlm`,
`_enrichment_counts`) asks docling-serve to enrich formulas, code and
figures through an OpenAI-compatible VLM. This page records what comes back
when those VLM requests fail. Every claim was read in the source tarballs of
the versions named above; none was run against a live server.

## A failed request is an empty answer, not an exception

- `api_image_request` turns an HTTP error or an unusable response into
  `_failed_request(reason)`: a result with `text=""`,
  `stop_reason=INFERENCE_ERROR` and the reason in `error`, so that "one
  failing page does not abort the document". [source: api-image-request]

## The enrichment stages drop the error

- The formula and code stage assigns each answer to `item.text`
  unconditionally (`item.text = output_text`). A failed request therefore
  leaves a formula, which starts with empty `text` and its source in `orig`,
  empty, and replaces a code block's text with the empty answer.
  [source: code-formula]
- If the formula engine raises for a whole batch, the stage logs the error
  and yields the elements unchanged, which for a formula is still empty
  text. [source: code-formula]
- The picture stage stores each answer as
  `item.meta.description = DescriptionMetaField(text=...)`, and as a
  `description` entry in the deprecated `annotations` list when that is
  kept. A failed request is stored as an empty description; a picture the
  stage did not describe has none. [source: picture-description]
- Neither stage reads `stop_reason` or `error`, and neither appends to the
  conversion's `errors`. [source: code-formula] [source: picture-description]

## The task still reports success

- After enrichment, the pipeline sets `PARTIAL_SUCCESS` only when the
  conversion's `errors` is non-empty. [source: base-pipeline]
- The standard PDF pipeline otherwise sets it for failed pages and a stage
  timeout. [source: standard-pipeline]
- So a conversion in which every VLM request failed reports success.
  [source: base-pipeline] [source: code-formula] [source: picture-description]

## What the Markdown shows

- The Markdown serializer renders a formula with empty `text` and a
  non-empty `orig` as `<!-- formula-not-decoded -->`, which is also what a
  conversion without formula enrichment produces. The Markdown cannot tell
  a failed formula enrichment from one never asked for. [source: core-md]

## How a client can tell

- Request `json` alongside `md` (`to_formats: ["md", "json"]`); the
  DoclingDocument arrives in `document.json_content`.
  [pins: tests/test_docling_client.py::test_vlm_conversion_asks_for_the_json_document]
- docling-serve strips `meta` from that JSON only when the request sets
  `target_document_version`; scholar-mcp does not set it.
  [source: serve-response]
- Each `texts` entry labelled `formula` or `code`, and each picture with a
  description, is one attempted enrichment; empty text is a failed one. A
  document with at least one attempt and no text in any of them got nothing
  from the VLM; a document with no attempt shows nothing either way.
  [pins: tests/test_docling_client.py::test_enrichment_counts, tests/test_docling_client.py::test_vlm_outcome_is_read_from_the_document]
