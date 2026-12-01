# Provenance: WHO ICD-11 MMS, release 2026-01 (simple tabulation, English)

`SimpleTabulation-ICD-11-MMS-en.zip` in this directory is WHO's release file,
**unchanged** — byte for byte as downloaded. Nothing in Citramac edits, re-packs or
re-saves it; the importer (`apps/dha_interop/terminology/icd11.py`) refuses any file
whose SHA-256 differs from the one pinned below.

- **Publisher:** World Health Organization — ICD-11 for Mortality and Morbidity
  Statistics (MMS), English
- **Release:** 2026-01 (the file's own header reads `Version:2026 Jan 17 - 05:30 UTC`)
- **Official URL:** <https://icdcdn.who.int/static/releasefiles/2026-01/SimpleTabulation-ICD-11-MMS-en.zip>
- **Downloaded:** 2026-11-09
- **SHA-256:** `f1356588f40953a83e3af2b662deab47c5e269f944d1ea4ed0cfeb2007c7cd39`
- **Size:** 4,214,980 bytes

## Contents

| File in the zip | What it is |
|---|---|
| `readme.txt` | WHO's column descriptions |
| `SimpleTabulation-ICD-11-MMS-en.txt` | The tabulation, tab-separated, UTF-8 with BOM. Records end with CRLF; a coding note may contain a bare LF inside it. Header columns: Foundation URI, Linearization URI, Code, BlockId, Title, ClassKind, DepthInKind, IsResidual, ChapterNo, BrowserLink, isLeaf, Primary tabulation, Grouping1–5, CodingNote, Parent, and a last header cell carrying the version. |
| `SimpleTabulation-ICD-11-MMS-en.xlsx` | The same tabulation as a spreadsheet (not read by Citramac) |

Counts in the `.txt` (checked when it was vendored): 37,052 entities — 28 chapters,
1,360 blocks, 35,664 coded categories (17,159 of them extension codes in chapter X,
130 in chapter V). 18,375 coded categories are in chapters 01–26.

## Licence and attribution

ICD-11 is published by WHO under the Creative Commons Attribution-NoDerivatives 3.0 IGO
licence (CC BY-ND 3.0 IGO) — see <https://icd.who.int/en/docs/icd11-license.pdf>. It may
be redistributed unchanged, with attribution. It may not be modified, translated, or
used to make derived crosswalks without WHO's agreement.

How Citramac keeps to that:

- This zip is redistributed unchanged.
- Codes, titles and URIs are stored and shown as WHO wrote them. The only presentation
  change is that the depth dashes WHO puts in front of a title ("- - - ") are dropped
  when the title is shown; the title as it appears in the file is kept beside it
  (`IcdCodeIndex.title_raw`).
- Every field Citramac adds (`source`, `pickable`, `block_id` for a category,
  `parent_code`, the stub-review fields) is ours and is documented as ours in
  `apps/dha_interop/terminology/ICD11.md`. None of them is presented as WHO's.

Attribution shown wherever the code list is described:

> ICD-11 for Mortality and Morbidity Statistics, release 2026-01. © World Health
> Organization. Licensed under CC BY-ND 3.0 IGO.
