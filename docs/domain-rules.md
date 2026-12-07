# Domain Rules and Invariants

## Global invariants
- Never modify the master workbook unless all required validation rules pass.
- If rules are incomplete, contradictory, or not satisfied, do not write; produce a discrepancy report instead.
- All workflows must be idempotent and safe to rerun.
- Each run must begin from a fixed snapshot of the messages currently present in `working` for that workflow.
- At the start of any write-capable tool run, create a backup of the target yearly master workbook.
- New documents must never overwrite existing local files.
- Focus on new PDFs only.
- All extracted file numbers from an email remain in the report for traceability and must be validated as belonging to the same LC/SC family before processing can continue. Family consistency is determined by LC/SC number, normalized buyer, and LC/SC date.
- Workbook write execution is all-or-nothing per run-level batch.
- Writes are allowed only into target cells that were validated as blank during pre-write validation (including append targets that are blank by construction).
- If a crash/interruption occurs during the write phase, the run must be marked uncertain/incomplete.
- In uncertain/incomplete write state, printing and email moves are hard-blocked.
- Any rerun after uncertain/incomplete write state must begin with a recovery check against the workbook backup and the recorded staged write plan before any new write attempt.

## File storage rules

### Export path
`Year (LC/SC opening year) / Buyer Name / LC Number or Sales Contract Number / All Attachments`

The configured export `document_root` is a stable storage base, not a per-run container. New emails, amendments, and later-arriving related PDFs for the same canonical LC/SC family must resolve back into the same attachment directory under that base path, even when they arrive on different days or reference different file numbers from the same family.

### Import path
The configured import storage base path is a stable root, not a per-run container. Current Full Path PDF bytes must first be persisted as run-scoped source evidence. Import BTB LC attachments that pass deterministic classification/date extraction are then copy-promoted through a same-directory temporary file and atomic rename under `<import_document_root>/<BTB LC year>/`, where the year is derived from the normalized BTB LC date. Failed or unclassified source evidence remains in the run artifact tree and is not promoted. File Picker Path inputs must already resolve beneath `import_document_root`.

### Duplicate rule
A duplicate PDF is defined only by identical filename.
For `import_btb_lc`, an existing destination filename is therefore a storage collision. If SHA-256 also matches, reuse the existing file as the same stored document; if SHA-256 differs, hard-block with an import filename/content conflict and never overwrite either file.

## Subject and naming rules

## Canonicalization profiles (normative)
All matching-critical identifiers must be canonicalized before any equality or family-consistency checks.
If canonicalization fails for any required identifier, the outcome is `hard_block`.

### Shared canonicalization primitives
Apply these primitives only when the identifier profile explicitly references them:
1. trim leading/trailing whitespace
2. collapse internal runs of whitespace to a single space
3. uppercase ASCII letters
4. replace Unicode dashes (`–`, `—`, `‑`) with `-`
5. remove zero-width characters and non-printable control characters
6. normalize slash variants (`\` → `/`) for file-number style tokens
7. reject if result is empty

### File number profile (`P/<yy>/<nnnn>`)
Accepted raw forms (examples): `P/26/0042`, `p-26-42`, ` P\26\0042 `.

Normalization steps (exact order):
1. apply shared primitives 1, 3, 4, 5, 6
2. replace `-` with `/`
3. extract exactly three segments
4. segment 1 must equal `P`
5. segment 2 must be 2 digits (`yy`)
6. segment 3 must be 1-4 digits; left-pad with zeros to 4 digits
7. output canonical as `P/<yy>/<nnnn>`

Invalid patterns:
- missing/extra segments
- non-numeric year/sequence
- sequence longer than 4 digits

Match rule: exact canonical string equality.

### LC/SC number profile
Accepted raw forms must begin with `LC` or `SC` prefix and include a non-empty body.

Normalization steps (exact order):
1. apply shared primitives 1, 2, 3, 4, 5
2. split prefix token (`LC` or `SC`) from the rest
3. strip separators around prefix/body boundaries
4. preserve alphanumeric body characters and internal `-`
5. collapse repeated `-` to single `-`
6. trim trailing separators
7. output canonical as `<PREFIX>-<BODY>`

Invalid patterns:
- prefix not `LC` or `SC`
- empty body after normalization

Match rule: exact canonical equality.

### Export PI number profile
Accepted raw forms are PI references such as `PDL-YY-NNNN` with optional revision token `R<digits>`.
This profile applies only to export-fabric PI references. Import seller PI references used by `import_btb_lc` are governed separately by that workflow's clause-extraction regex rules and must not be normalized as `PDL-YY-NNNN`.

Normalization steps (exact order):
1. apply shared primitives 1, 3, 4, 5
2. parse base tokens `PDL`, `YY`, `NNNN`
3. left-pad numeric serial to 4 digits
4. if revision exists, normalize to `R<digits>` (no leading `+`, no spaces)
5. output canonical as `PDL-<YY>-<NNNN>` optionally followed by `-R<digits>`

Invalid patterns:
- base token not `PDL`
- missing `YY` or serial
- non-numeric `YY`/serial/revision digits

Match rule: exact canonical equality.

### UD / IP / EXP document number profile
Accepted raw forms may include mixed separators and spacing around prefixes (`UD`, `IP`, `EXP`).
BGMEA-issued UD/AM numbers are also accepted in the form `BGMEA/<office>/<UD-or-AM>/...`; the office segment is not limited to `DHK` and may include values such as `CTG`.
For UD workbook writes, the accepted UD/AM number must be extracted from the document as a BGMEA-issued `BGMEA/<office>/<UD-or-AM>/...` number. Attachment filenames such as `UD-LC-...` are guardrails/classification evidence only and must not be used as fallback workbook values; missing or non-matching extracted UD/AM numbers hard-block.
UD/AM document dates and workflow receive dates used for workbook writes must parse as valid dates before staging. Unparseable date text must hard-block rather than being written as raw text.

Normalization steps (exact order):
1. apply shared primitives 1, 2, 3, 4, 5
2. normalize prefix token to one of `UD`, `IP`, `EXP`
3. normalize separators to single `-` between core tokens
4. trim trailing punctuation (`.`, `,`, `;`, `:`)
5. output canonical `<PREFIX>-<NORMALIZED_BODY>`

Invalid patterns:
- unknown prefix
- empty normalized body

Match rule: exact canonical equality for same prefix class.

### Buyer name profile
Accepted raw forms may include trailing punctuation and optional address segment in ERP field.

Normalization steps (exact order):
1. apply shared primitives 1, 2, 3, 4, 5
2. if ERP source contains `\`, keep only segment before first `\`
3. remove trailing periods from resulting buyer text
4. collapse repeated punctuation separators to single space
5. output canonical buyer string

Invalid patterns:
- empty buyer after normalization

Match rule: exact canonical equality.

### Worked examples (raw → canonical)
1. `p/26/42` → `P/26/0042`
2. ` P-26-0042 ` → `P/26/0042`
3. `P\26\7` → `P/26/0007`
4. `LC  -0038` → `LC-0038`
5. `sc-010-pdl-8` → `SC-010-PDL-8`
6. `pdl-26-42` → `PDL-26-0042`
7. `PDL-26-0042-r4` → `PDL-26-0042-R4`
8. `ip lc 0043 vintage denim studio ltd.` → `IP-LC-0043-VINTAGE DENIM STUDIO LTD`
9. `exp-  9981 ;` → `EXP-9981`
10. `Designer Fashion Ltd.\Dhaka.` → `DESIGNER FASHION LTD`

### Export subject parsing targets
- prefix: `LC` or `SC`
- LC/SC number end sequence
- buyer name
- optional suffixes such as `_ACK` and amendment markers

### Supported examples
- `LC-0515-L-DESIGNER FASHION LTD_ACK`
- `LC-0038-ANANTA GARMENTS LTD_AMD_05`
- `SC-010-PDL-8-ZYTA APPARELS LTD`
- `LC-05NU384-DESIGNER FASHION LTD`
- `LC-092387-COMTRADING APPAREL`

### Naming conventions assumed reliable in phase 1
- Export PI: `PDL-YY-NNNN` with optional revision like `R4`
- UD: `UD-LC/SC-LC/SC_ENDSEQ-BUYERNAME_EXTENSION`
- LC standard/amendment/ack patterns as documented
- IP example: `IP-LC-0043-VINTAGE DENIM STUDIO LTD`
- EXP example: `[Invoice]-EXP [Extension]`

## OCR confidence thresholds and fallback policy (normative)
Required-field OCR thresholds are explicit and workflow-bound:

| workflow/document class | required field | min confidence |
|---|---|---:|
| export LC/SC docs | LC/SC number | 0.98 |
| export LC/SC docs | PI reference | 0.95 |
| UD docs | UD number | 0.97 |
| IP docs | IP number | 0.97 |
| EXP docs | EXP number | 0.97 |
| import BTB LC docs | BTB LC number | 0.98 |
| import BTB LC docs | BTB LC date | 0.96 |
| import BTB LC docs | BTB LC value | 0.96 |
| import BTB LC docs | currency | 0.96 |
| import BTB LC docs | seller PI number | 0.95 |
| import BTB LC docs | related export LC | 0.98 |

Extraction order is mandatory:
1. text-layer PDF parse
2. OCR pass for scanned/hybrid pages
3. table extraction fallback for required tabular fields

Decision rules:
- OCR- or parser-derived LC/SC and PI fields are informational only in phase 1 and never hard-block export processing.
- Non-required low-confidence fields may emit `ocr_non_required_field_low_confidence` warning if all required fields pass.

## ERP normalization rules
- ERP report is `RptCommercialExport/DateWiseLCRegisterForDocuments`.
- Headers are read from row 2 of sheet 1.
- Canonical row selection follows ERP row order.
- The first occurrence row is the canonical row for that file number/family context.
- Canonical row fields drive folder path construction, workbook mapping, and reporting metadata.
- ERP `LC No.` is preserved as the canonical family number exactly as exported, after shared string normalization. It is not constrained to mail-subject-style `LC-...` or `SC-...` patterns.
- ERP `LC DT.` is canonicalized to ISO `YYYY-MM-DD` for internal storage/pathing.
- Duplicate true-equivalent ERP rows do not alter canonical selection once the first occurrence is chosen.
- When multiple file numbers are extracted from one email, each must be validated against ERP and all resolved rows must be consistent with the same LC/SC family.
- Any partial family match is a hard block.
- `Buyer Name` may contain an address separated by `\`; normalize by taking the buyer segment, trimming whitespace, and removing trailing periods.
- Mail-subject and PDF comparisons against ERP are advisory only until separately codified; ERP rows selected by extracted file numbers are the final phase-1 source for workbook values and folder path construction.
- `ud_ip_exp` uses the same email-body file-number extraction, ERP row lookup, and one-family consistency contract as `export_lc_sc`; the email subject is not authoritative for any `ud_ip_exp` processing step.
- For `ud_ip_exp`, ERP family fields selected from body file numbers drive attachment storage and workbook-family context. PDF-derived LC/SC values are supporting validation evidence and must hard-block if they contradict the ERP family.
- `ud_ip_exp` processes only PDFs whose filenames match one of the confirmed workflow patterns: names beginning `UD-`, names beginning `IP-`, or filename stems exactly matching one or more digits followed by `-EXP`. Other PDFs are skipped by the `ud_ip_exp` reader and are not used for UD/IP/EXP classification or extraction.
- EXP descriptor variants such as `123-EXP-INVOICE.pdf` are intentionally skipped; `123-EXP.pdf` is the preferred machine-generated text-layer source for extraction.
- For `ud_ip_exp`, an explicit attachment filename pattern `UD-LC-<suffix>-<buyer>` or `UD-SC-<suffix>-<buyer>` is supporting validation evidence only. When the ERP buyer name can be found in the filename, the suffix is the filename text between the explicit `UD-LC`/`UD-SC` prefix and the buyer-name boundary, allowing suffixes such as `1329-L`. If the buyer boundary is not found, legacy first-token suffix extraction is retained. The suffix must match the end of the ERP LC/SC number selected by the email-body file number lookup after separator-insensitive comparison; a mismatch hard-blocks as a likely renamed-against-wrong-family file. Filename suffixes must not be used to select the ERP row, workbook family, or UD LC table row.
- ERP `Ship. Remarks`, together with the ERP LC/SC family context, is the primary linkage input for structured Base UD and UD Amendment PDF property extraction.

Example (canonical selection): if two true-equivalent ERP rows for `P/26/0042` are found at row 118 and row 241, row 118 is canonical and row 241 cannot replace it for pathing, workbook mapping, or reporting metadata.

## Master workbook rules
- One master workbook per year.
- Headers are in row 2 of sheet 1.
- Export workflow generally appends new rows.
- Before appending, check whether the same file number already exists.
- If the same file number exists, skip that file.
- The uniqueness contract for export writes is the canonical workbook file number in `Commercial File No.`.
- Phase-1 operating assumption: once an automation cycle starts, no manual or external workbook edits occur until that cycle finishes.
- Under that operating assumption, duplicate prevention is enforced by canonical file number across:
  - repeated mentions of the same file in one mail body
  - different mails within the same run
  - files already present in the workbook before the run starts
- A duplicate file must never produce a second staged workbook row in the same run.
- A file already present in `Commercial File No.` must never be written again as a new workbook row.
- If required, first attempt to locate an existing row for the same file/amendment to avoid duplicate insertion.
- Operational ordering is row sequence and drives staged write ordering, reporting, and print ordering.
- If a mail resolves only to file numbers already present in `Commercial File No.`, the workflow outcome is `duplicate_only_noop`.
- `duplicate_only_noop` means:
  - no workbook writes
  - no print requirement
  - mail remains eligible for deterministic post-run movement when validation otherwise passes
- This duplicate-only terminal path is valid only because workbook uniqueness by canonical file number is the final contract for export processing.

### Workbook mapping contract (normative)
Implementations must resolve workbook targets from exact row-2 header text on sheet 1 and then stage writes using canonical `column_key` names. Header aliases are allowed only where explicitly listed.
Duplicate header text is disallowed by default unless explicitly declared in this contract with fixed column indexes.

#### Mapping matrix — shared/core fields
| column_key | Required header text (exact) | Allowed aliases | Source | Write mode | Pre-write constraint |
|---|---|---|---|---|---|
| `file_no` | `Commercial File No.` | `File No.`, `FILE NO`, `File Number` | Email body canonical file number | `append_only` (export) / `update_if_blank` (others) | target blank unless explicitly update-only workflow rule allows replacement |
| `lc_sc_no` | `L/C & S/C No.` | `L/C No.`, `LC/SC No.`, `LC No.` | ERP canonical family field | `append_only` / `update_if_blank` | target blank |
| `buyer_name` | `Name of Buyers` | `Buyer Name`, `Buyer` | ERP canonical buyer | `append_only` / `update_if_blank` | target blank |
| `ud_ip_shared` | `UD No. & IP No.` | none | UD direct-write values plus family-wide EXP/IP shared-column values | `update_if_blank` | phase-1 `ud_ip_exp` writes require blank target cells; exact already-recorded matches no-op instead of appending |
| `up_no` | `UP No.` | `UP` | workflow filters only in phase 1 | `never_write` (except future approved workflow) | n/a |

#### Mapping matrix — workflow-specific minimum fields
| workflow_id | column_key | Required header text (exact) | Write mode | Required preconditions |
|---|---|---|---|---|
| `export_lc_sc` | `quantity_fabrics` | `Quantity of Fabrics (Yds/Mtr)` | `append_only` | ERP unit/value available; target blank |
| `export_lc_sc` | `export_amount` | `Amount` (column 6) | `append_only` | ERP current LC value available; target blank |
| `export_lc_sc` | `lc_amnd_no` | `L/C Amnd No.` | `append_only` | ERP `Amd No` value, or `-` when blank/missing/null; target blank |
| `export_lc_sc` | `lc_amnd_date` | `L/C Amnd Date` | `append_only` | ERP `Amd DT` value, or `-` when blank/missing/null; target blank |
| `export_lc_sc` | `master_lc_recv_date` | `Master L/C Recv. Date` | `append_only` | always write `-`; target blank |
| `export_lc_sc` | `bangladesh_bank_ref` | `Bangladesh Bank Ref.` | `append_only` | workbook header and ERP `Ship. Remarks` column required; write only trimmed all-numeric values with at least 10 digits; otherwise skip this cell write |
| `ud_ip_exp` | `ud_ip_shared` | `UD No. & IP No.` | `update_if_blank` | selected UD target rows, or all verified-family rows for EXP-only / EXP+IP mails; exact already-recorded matches no-op instead of appending |
| `ud_ip_exp` | `ud_ip_date` | `UD & IP Date` | `update_if_blank` | selected structured UD/AM target rows, or all verified-family rows for EXP-only / EXP+IP mails; source normalized document date formatted `DD/MM/YYYY` |
| `ud_ip_exp` | `ud_recv_date` | `UD Recv. Date` | `update_if_blank` | selected structured UD/AM target rows, or all verified-family rows for EXP-only / EXP+IP mails; source current workflow date formatted `DD/MM/YYYY` |
| `ud_ip_exp` | `export_amount` | `Amount` (column 6) | `never_write` | structured UD/AM target-row selection by exact LC-value group matching |
| `import_btb_lc` | `export_amount` | `Amount` (column 6) | `never_write` | exact-decimal 40%-80% candidate validation |
| `import_btb_lc` | `btb_lc_no` | `BTB L/C No.` | `update_if_blank` | row matches export LC + BTB value 40%-80% rule; target blank at evaluation, staging, and live pre-write validation; never overwrite |
| `import_btb_lc` | `btb_lc_issue_date` | `BTB LC Issue Date` | `update_if_blank` | row matches export LC + BTB value 40%-80% rule; source BTB LC date normalized to workbook date representation; target blank at evaluation, staging, and live pre-write validation; never overwrite |
| `import_btb_lc` | `import_amount` | `Amount` (column 22) | `update_if_blank` | row passed import LC candidate matching and BTB value validation; target blank at evaluation, staging, and live pre-write validation; never overwrite |
| `import_btb_lc` | `quantity_kgs` | `Quantity (Kgs)` | `update_if_blank` | row passed import LC candidate matching; extracted seller PIs resolved in ERP import PI register; aggregated ERP PI value exactly matches BTB LC value; target blank at evaluation, staging, and live pre-write validation; never overwrite |
| `bb_dashboard_verification` | `dashboard_status` | `Bangladesh Bank Dashboard` | `update_if_blank_or_replace_non_compliant` | row eligible by workflow filters |
| `bb_dashboard_verification` | `shipment_date` | `Shipment Date` | `update_from_erp_after_lookup_comparison` | row eligible by workflow filters and the family reached dashboard lookup/comparison; applies to successful families (`OK`, `OK (KGS)`) and warning/failure families produced after lookup/comparison, but not upstream ERP/input hard-block families; source ERP `Ship. DT.` formatted to workbook date representation |
| `bb_dashboard_verification` | `expiry_date` | `Expiry Date` | `update_from_erp_after_lookup_comparison` | row eligible by workflow filters and the family reached dashboard lookup/comparison; applies to successful families (`OK`, `OK (KGS)`) and warning/failure families produced after lookup/comparison, but not upstream ERP/input hard-block families; source ERP `Expiry DT.` formatted to workbook date representation |

If a required header is missing, duplicated ambiguously, or maps to multiple candidate columns outside an explicitly declared duplicate-header exception, outcome is `hard_block` with discrepancy code `workbook_header_mapping_invalid`.

## Workbook preservation rules
These must remain exactly as-is after writes:
- formulas
- styles
- merged cells
- conditional formatting
- filters
- comments
- validations
- workbook protection

## Quantity formatting rule
For `Quantity of Fabrics (Yds/Mtr)`:
- if ERP `LC Unit` is `YDS`, preserve existing number format
- if ERP `LC Unit` is `MTR`, apply `#,###.00 "Mtr"`

## Export amendment rules
- A new file is typically created for each new export LC/SC or for some amendments.
- A file may contain the base LC and one or more amendments if received together.
- A single file must never contain two different LCs.
- Some amendments create a new file only when they independently increase value/quantity with new PI coverage.
- Dependent amendments may be added to an existing file instead of receiving a new file.

## UD/IP/EXP shared column rule
Current shared-column formatting is:
- UD numbers for local buyers with no prefix
- `EXP: ` prefixed values for EXP
- `IP: ` prefixed values for IP
- EXP listed before IP when both exist
- multiple values separated by line breaks

Mail-shape contract for `ud_ip_exp`:
- a mail may be UD-only, EXP-only, or EXP+IP only
- a mail containing IP must also contain EXP
- a mail must never mix any UD document with any IP/EXP document
- phase 1 allows at most one deterministic EXP payload and at most one deterministic IP payload per mail; additional EXP or IP payloads hard-block as ambiguous duplicate/update evidence

Current phase-1 write behavior is:
- UD values are staged using the row-selection rules below
- EXP-only and EXP+IP mails stage the same shared-column/date values to all rows in the verified LC/SC family
- `ud_ip_exp` does not append to existing shared-column cell values; exact already-recorded matches no-op and unexpected non-blank targets hard-block

## UD candidate combination determinism rule
For structured Base UD and UD Amendment PDFs, target rows are selected by the value-first rule below. Quantity never drives initial row identification.

### Structured UD value-first row selection
- Email body file number selects the canonical ERP row and therefore the ERP LC/SC family, ERP `LC No.`, ERP `Ship. Remarks`, and ERP LC/SC date.
- Structured UD/AM number and document date extraction must locate the page-1 office-use-only row strictly by label: Base UD uses `UD No (For office use only)` and UD Amendment uses `Amendment no. (For office use only)`. The `For office use only` text is mandatory, no alternate row-label fallback is allowed, and both fields must come from that same matched row.
- If the extracted office-use-only UD/AM number does not match the BGMEA `BGMEA/<office>/<UD-or-AM>/...` pattern, the mail hard-blocks; attachment filenames and other PDF rows must not be used as fallback workbook values.
- The structured UD/AM PDF LC table must match a row by ERP `Ship. Remarks` when found; if not found or blank, ERP `LC No.` may be used.
- ERP `Ship. Remarks` and ERP `LC No.` matching are exact first. If exact matching fails, the only permitted fallback is to strip zeros from the left side of the ERP/table identifier strings and compare those results. Leading and trailing spaces around compared values may be trimmed, but internal spaces must remain unchanged. No dashes, slashes, punctuation, internal zeros, or other characters may be modified.
- For structured UD Amendments only, the matched row value normally comes from `Increased/Decreased`. If `Increased/Decreased` is numeric zero, treat the LC as newly included in the amendment and use the same row's `Value` column for workbook row selection. This fallback does not apply to Base UD documents.
- The matched UD/AM LC table date must equal the ERP LC/SC date after date parsing.
- The matched UD/AM LC table value is compared numerically to the sum of workbook `Amount` column 6.
- Before staging a structured UD write, workbook rows in the ERP LC/SC family are checked for an exact already-recorded UD value plus matching `UD & IP Date`; if the recorded rows satisfy the same value and quantity checks, the mail is a successful duplicate no-op and stages no workbook writes or prints.
- For multiple UD/AM documents in the same mail, deterministic processing order is document date first, then BGMEA UD/AM number, then original attachment order.
- Same-mail duplicate UD/AM evidence is resolved first by BGMEA UD/AM number and then by duplicate filename evidence. Later duplicates are ignored only when their required extracted evidence matches exactly; any disagreement in date, LC/SC value, or quantity evidence is a hard block.
- Duplicate attachment filename evidence is business-relevant for `ud_ip_exp`; same-mail repeated filenames must participate in duplicate/conflict checks even when the BGMEA number is unavailable from filename alone.
- Across different mails in the same run, UD evaluation uses the in-memory workbook snapshot after earlier successful staged writes have been applied.
- Otherwise candidate workbook rows are filtered to the ERP LC/SC family and rows with blank `UD No. & IP No.`. Candidate row groups are identified only by exact workbook `Amount` matches to the extracted LC value within the configured tolerance.
- If no exact value-matched candidate group exists, the result is `ud_lc_value_match_unresolved`.
- Once a value-selected row group is found, quantity validation is limited to that row group only; the workflow must not try unrelated row combinations to repair a quantity mismatch.
- Structured UD validation must identify the workbook quantity unit from the workbook cell number format for `Quantity of Fabrics (Yds/Mtr)`: if the format is `#,###.00 "Mtr"`, the unit is `MTR`; otherwise the unit defaults to `YDS`. This mirrors the export workflow, which writes MTR quantities by applying that number format.
- During a multi-mail run, in-memory workbook snapshot advancement after staged writes must preserve row number formats so later mails still evaluate quantity units from the original workbook-authored evidence.
- Workbook quantities in the selected group are summed by unit and compared against structured UD supplier quantities for `PIONEER DENIM LIMITED` / `PIONEER DENIM LTD`.
- Quantity validation passes only when UD quantity equals workbook quantity or UD excess is at least 50 yards/meters. UD quantity below workbook quantity or excess above zero but below 50 is a hard block.
- Selected rows receive `UD No. & IP No.`, `UD & IP Date`, and `UD Recv. Date`; all target cells must be blank before write.
- Cross-mail UD duplicate/conflict rules are row-scoped:
  - A later mail with the same UD/AM number is a duplicate-only/no-write success only when it resolves to the same selected rows and those rows already carry the same UD/AM number plus matching `UD & IP Date`.
  - The same UD/AM number may still be staged independently in a different ERP LC/SC family when it resolves to different workbook rows; phase 1 does not enforce global UD-number uniqueness across families.
  - A later mail with a different UD/AM number in the same LC/SC family may stage only if a different remaining exact value-matched blank row group still exists.
  - Reuse of already-claimed rows by a later different-number UD/AM mail is a hard block with `ud_target_row_conflict`.

### Tie-break key order (normative)
Apply keys in this exact order:
1. **Row-index key (ascending):**
   - Compare each candidate by lexicographically sorted row indexes; smallest wins.
2. **Amendment recency key (older first):**
   - Compare normalized amendment tuples (`L/C Amnd Date` asc with blank oldest, then `L/C Amnd No.` asc with blank = `0`).
3. **Blank-field priority key:**
   - Prefer higher count of pre-write blank UD target cells; if tied, prefer fewer non-target populated optional cells.
4. **Stable candidate-id key:**
   - Candidate id is `"-"`-joined sorted row indexes; lexicographically smallest id wins.

### Equal-score outcome rule
- If all tie-break keys are equal between two or more candidates, the outcome is `hard_block` (no write).
- Required discrepancy code: `ud_candidate_tie_after_full_tiebreak`.
- The discrepancy report must include compared candidates and key values for operator traceability.

### Required report fields for candidate selection
Mail-level report payload must include:
- required quantity + unit
- total candidate count
- per-candidate row list, matched quantities, and each tie-break key value
- selected/non-selected status per candidate and rejection reasons
- final decision + final decision reason

### Worked example (multiple exact value groups)
For extracted UD LC value `1500` and extracted quantity `1500 YDS`, candidate groups in one LC/SC family are:
- `[11,12]` with workbook amounts `1000 + 500` and workbook quantity `1500 YDS`
- `[13,14]` with workbook amounts `700 + 800` and workbook quantity `1500 YDS`

Both groups are valid only because they match the LC value first. Quantity comparison happens only after those groups are identified. If both pass the quantity rule, the tie-break keys select `[11,12]` because its row-index key sorts first.

## Bangladesh Bank rules
Verification uses:
- workbook `L/C & S/C No.` and workbook `Master L/C No.`
- ERP totals across amendments for `Current LC Value`, `LC Qty`, and `Net Weight`
- For BB verification only, duplicate ERP rows must match the existing file/LC/buyer/date/value/quantity/weight/remark signature plus `Amd No` and `Amd DT`. Distinct amendment identities are retained even when amounts match; identical repeated exports of the same amendment count once, regardless of source row index. No new normalization or amendment-value interpretation is introduced.
- ERP `LC DT.`, `Ship. DT.`, and `Expiry DT.` parsed to calendar-date values
- ERP buyer name split using the same logic as `export_lc_sc`

Candidate-row and family rules:
- candidate rows require blank `UP No.`
- `UD No. & IP No.` must be non-blank
- only the first non-empty line of `UD No. & IP No.` is considered for eligibility
- rows whose first non-empty line begins with `EXP` are excluded
- rows whose first non-empty line begins with `IP` are excluded
- `Bangladesh Bank Dashboard` must be blank or contain a value other than `OK` or `OK (KGS)`
- LC-family deduping is by workbook `L/C & S/C No.` only
- verification is performed once per LC family and the resulting value is written only to the filtered rows in that family
- ERP-to-workbook date writeback is staged on those same filtered rows for:
  - successful LC families with final dashboard status `OK` or `OK (KGS)`
  - warning/failure families produced after dashboard lookup/comparison
- ERP-to-workbook date writeback is not staged for upstream ERP/input hard-block families
  - workbook `Shipment Date` <- ERP `Ship. DT.`
  - workbook `Expiry Date` <- ERP `Expiry DT.`
- successful LC family means final dashboard status is `OK` or `OK (KGS)`

Dashboard fetch rules:
- dashboard login is a run-level session-establishment step, not a per-family retry loop
- if dashboard login fails, the browser/page is closed, the authenticated search page becomes unavailable, or an established session redirects to the login page, later LC families must reuse the same latched dashboard fetch failure without another login attempt
- `bb_dashboard_login_failure_timeout_seconds` bounds the post-submit credential wait before login is treated as failed for the run
- the dashboard search key is ERP `Ship. Remarks` when available; otherwise workbook `L/C & S/C No.`
- search-key normalization before submission is limited to trim + whitespace collapse
- if a search using ERP `Ship. Remarks` returns no data, retry once using the same value with `0` inserted immediately before the last 4 characters, then stop with no workbook-LC fallback
- if a search using workbook `L/C & S/C No.` returns no data, retry once using the same value with `0` inserted immediately before the last 4 characters

Comparison rules:
- `Beneficiary's Name` must equal `PIONEER DENIM LIMITED` after normalization
- ERP buyer-name verification passes when both `IRC Details` and `ERC Details` are populated and both contain the normalized ERP split buyer name
- ERP buyer-name verification also passes when exactly one of `IRC Details` or `ERC Details` is populated and that populated section contains the normalized ERP split buyer name
- if both `IRC Details` and `ERC Details` are populated, one passing and one failing rejects the family
- if both `IRC Details` and `ERC Details` are empty, buyer verification fails
- buyer containment normalization may adjust case, whitespace, and special characters
- within buyer containment normalization, `ltd` and `limited` are interchangeable equivalents regardless of position
- within buyer containment normalization, remove the trailing `s` from every normalized word before comparison
- within buyer containment normalization, remove all whitespace before containment comparison
- dashboard `LC Date` must match ERP `LC DT.` by calendar date
- dashboard `Last Date of Shipment` must be on or after ERP `Ship. DT.` and no more than `250` days later
- ERP `Expiry DT.` must be between `5` and `90` days after ERP `Ship. DT.`, inclusive
- dashboard `LC Expiry Date` must be on or after ERP `Expiry DT.` and between `5` and `90` days after dashboard `Last Date of Shipment`, inclusive
- dashboard `LC Value` lower than aggregated ERP `Current LC Value` fails immediately
- workbook `Master L/C No.` may contain one or more line-break-separated values
- workbook `Master L/C No.` is an identifier field and must be treated as text, using live Excel display text when available rather than numeric cell value semantics
- dashboard `Related Foreign LC/Contract Information -> Foreign LC No` may contain one or more rows
- foreign-LC comparison normalizes each workbook/dashboard value using trim, whitespace collapse, case-insensitive comparison, and special-character normalization; numeric-looking identifier text may ignore Excel integer `.0` artifacts and leading-zero padding for overlap comparison
- within foreign-LC normalization, `and` and `&` are interchangeable equivalents anywhere in the value
- foreign-LC comparison passes when at least one normalized workbook `Master L/C No.` value is common with at least one normalized dashboard `Foreign LC No` value
- sum all dashboard `Local LC Commodity Detail -> QUANTITY` rows before quantity comparison
- Skip blank dashboard quantity cells and blank ERP `LC Qty` cells. Sum all populated numeric cells on each side before comparing the two family totals. Blank rows alone are not a failure; an entirely blank list is unavailable, not zero. Populated malformed/nonfinite cells remain invalid input.
- if dashboard `LC Value` exactly matches ERP and summed dashboard quantity exactly matches aggregated ERP `LC Qty`, write `OK`
- if dashboard `LC Value` exceeds ERP by at least `100`, summed dashboard quantity also exceeds ERP `LC Qty`, and quantity excess is between `20%` and `80%` of the value excess inclusive, treat that as compliant and write `OK`
- if only one of dashboard `LC Value` or summed dashboard quantity is higher while the other remains equal to ERP, fail immediately
- `OK (KGS)` remains valid only when dashboard `LC Value` exactly matches ERP, summed dashboard quantity fails the ERP `LC Qty` check, and it matches aggregated ERP `Net Weight`
- numeric comparisons round each input to 2 decimals with absolute tolerance `0.01`, except the existing ERP Net Weight comparison uses absolute tolerance `0.8` for `OK (KGS)`

Result rules:
- write `OK` when all required comparisons pass, including either exact LC value/LC qty agreement or the approved excess rule
- write `OK (KGS)` when all non-quantity comparisons pass, dashboard `LC Value` exactly matches ERP, and quantity fails ERP `LC Qty` but matches ERP `Net Weight`
- otherwise keep verbose mismatch evidence in report `decision_reasons`, but write a compact comma-separated topic label ending in `mismatch` into workbook `Bangladesh Bank Dashboard` and report `final_workbook_value`; example: `Value, Quantity mismatch`
- If LC Value matches ERP and only quantity is excessive after exact/KGS acceptance checks, the existing single-field excess failure contributes `Quantity` only to the mismatch label. An independent foreign-LC failure yields `Foreign LC No, Quantity mismatch`.
- If LC Value is lower but dashboard quantity matches ERP LC Qty within `0.01` or ERP Net Weight within `0.8` (after the existing two-decimal rounding), retain the warning and use `Value mismatch`, adding independent mismatch topics as applicable. Detailed reasons identify the matching quantity reference. A net-weight match alone does not permit `OK (KGS)` with a lower value. All other numeric acceptance, excess, and date-write rules remain unchanged.
- if the dashboard search returns no result or incomplete data, write a clear message specific to that occurrence type
- the current implementation also stages workbook `Shipment Date` and `Expiry Date` updates on warning/failure families produced after dashboard lookup/comparison; upstream ERP/input hard-block families still skip that date writeback
- ERP is authoritative for those two fields whenever this workflow stages those writes
- Both returned dashboard fetch errors and raised lookup exceptions stage status plus ERP shipment/expiry date refresh on eligible rows; the family remains hard-blocked for verification. Each ERP date must be a consistent, parseable calendar date. Missing/conflicting/malformed ERP family dates hard-block upstream with no date refresh.

Reporting rules:
- emit JSON and HTML verification reports for the run
- one report row represents one LC family with grouped workbook `SL.No.` values
- each report row should include compared workbook, ERP, and dashboard values plus the final workbook status written
- for families where this workflow stages date writeback, each report row should also show the ERP shipment/expiry dates written back to workbook `Shipment Date` and `Expiry Date`
- the HTML report should automatically open at the end of the run

The dashboard column is verification-only and should not be used to drive other writes in phase 1.

## Confirmed phase 1 exclusions
- Buyer-type inference for UD/IP/EXP is excluded entirely from phase 1.
- Human-review routing is excluded from the initial live-deployment path; unspecified failures default to hard block with comprehensive reporting until recurring issue categories are formally classified.

## Initial exception-handling rule
- Any naming mismatch, unsupported rule exception, or partially specified case must hard-block and produce a comprehensive discrepancy report during early deployment, except for explicitly documented warning-only cases such as the `import_btb_lc` filename-versus-extracted-number mismatch when all other mandatory checks pass.
- Business-approved exceptions should be implemented only inside workflow-specific rule-pack modules and should run after standard validation rules.
- `warning` decisions are permitted in phase 1 only for explicitly defined, non-blocking exceptions where all required validation parameters still pass.
- Warning-only outcomes may continue through downstream stages (workbook write when applicable, print, and post-run mail move) and must be captured in discrepancy/audit reporting with rule IDs and rationale.
- If both `warning` and `hard_block` are present for the same mail, hard-block takes precedence and no write/print/mail-move is allowed for that mail. `import_btb_lc` is the explicit write exception: independently writable BTB LC documents in that mail may still contribute staged writes, while the parent mail remains blocked from movement.

### Warning-only examples (phase 1)
- Subject/attachment token formatting differs cosmetically (such as extra separators) but required identifiers and normalized entities match ERP/workbook context.
- Buyer text includes harmless punctuation/case variation while canonical normalization confirms an exact business-entity match.
- Email includes an extra non-required PDF that is ignored, while required documents pass extraction and all mandatory write gates.
- For `import_btb_lc`, attachment filename text does not match the extracted BTB LC number, but the extracted BTB LC data remains internally valid and all other deterministic workbook-selection requirements still pass.

## Import relevance rule
- In `import_btb_lc` Current Full Path, fabric-related import emails are identified by case-insensitive substring matching against a versioned Python keyword module: `project/rules/workflows/import_btb_lc/keywords.py`.
- In `import_btb_lc` File Picker Path, the operator-selected stored PDFs are treated as the candidate set directly and this subject-keyword relevance filter does not apply.
- Required module exports:
  - `IMPORT_KEYWORD_REVISION` (string)
  - `IMPORT_SUBJECT_KEYWORDS` (non-empty sequence of non-empty strings)
  - `IMPORT_SUBJECT_EXCLUDE_KEYWORDS` (sequence, optional)
- Subject matching sequence:
  1. normalize subject with trim + whitespace collapse + lowercase
  2. require at least one include-keyword hit from `IMPORT_SUBJECT_KEYWORDS`
  3. reject if any exclude-keyword hit is present
- Every snapshotted Current Full Path mail must persist an `import_relevance` object with normalized subject, include hits, exclude hits, eligibility, and `IMPORT_KEYWORD_REVISION`.
- An ineligible subject is not an error and must not be silently discarded. Persist `processing_disposition=not_applicable` and schema-compatible `final_decision=pass`, perform no attachment acquisition/extraction/write/move, leave the mail in `working`, and exclude it from action-outcome pass/warning/hard-block counts.
- For `import_btb_lc` Current Full Path, startup must hard-fail before run snapshot/side effects if the module is missing, malformed, or the include list is empty.
- For `import_btb_lc` File Picker Path, subject-keyword relevance is not evaluated and `import_keyword_revision` may be `null`.
- The active `IMPORT_KEYWORD_REVISION` value must be stamped as `import_keyword_revision` in run and mail reports for every Current Full Path relevance decision.
- Keyword-list changes must follow code-review and release boundaries; no ad hoc runtime edits.

## Import BTB LC allocation rule
- Import BTB LC value comparison is numeric, not lexical. Implementations must use exact decimal arithmetic for BTB values, workbook export `Amount` column 6, and workbook import `Amount` column 22 before evaluating the 40%-80% rule.
- `import_amount_currency` is required configuration for both launcher paths and defines the single currency represented by workbook export/import amount columns for this workflow. It and the extracted currency must match `^[A-Z]{3}$` after uppercase normalization and must match each other exactly. Phase 1 performs no currency-synonym inference or exchange-rate conversion.
- Monetary text must represent a positive amount. Structurally valid grouping separators may be removed, but ambiguous grouping, negative values, missing currency, non-numeric text, implicit rounding, and float conversion are forbidden.
- Import BTB LC PDFs follow UCP clause structure, but clause placement and page formatting may vary significantly across banks and may show minor discrepancies even within the same bank.
- BTB LC number extraction must validate against these bank-specific identifier shapes after deterministic normalization:
  - The City Bank PLC: `^0742\d{9}$`
  - Mutual Trust Bank Limited: `^0002228\d{9}$`
  - Al-Arafah Islami Bank PLC: `^1080\d{9}$`
  - Brac Bank PLC: `^3085\d{9}$`
  - Standard Chartered Bank: `^41101\d{7}-L$`
- BTB normalization may trim outer whitespace, uppercase ASCII, normalize Unicode dash variants to `-`, and remove zero-width/control characters. It must not remove or repair internal spaces, separators, or digits.
- Internal spaces are forbidden for all approved bank-specific BTB LC number shapes. If a candidate BTB LC number contains any embedded space, validation fails; implementations must not repair the value by removing spaces.
- If an extracted candidate BTB LC number does not satisfy one of the approved bank-specific shapes, the BTB LC number is not valid for deterministic phase-1 write processing.
- PI number extraction for import BTB LC processing must come from LC clauses on pages that contain deterministic LC-message structure. Appended proforma-invoice or other non-LC pages are excluded even when they contain PI-like text. An isolated number that happens to equal a SWIFT field code, such as `20` in payment terms, is not sufficient LC-page evidence; require multiple field codes or a field code paired with its expected SWIFT label. A single BTB LC may reference one or more seller PIs, and every distinct PI found in the applicable LC pages must be preserved in deterministic document-occurrence order.
- Every extracted seller PI must match one of these approved case-insensitive regex patterns:
  - `btl/\d{2}/\d{4,5}`
  - `kyl/\d{2}/\d{4,5}`
- Canonical import PI output uppercases ASCII letters and preserves slash separators, for example `BTL/26/0042`.
- Repeated mentions of the same canonical PI are deduplicated while their occurrence-level provenance remains available.
- If no seller PI is found, or any extracted PI-like candidate from the applicable LC clauses does not satisfy an approved regex pattern, seller PI extraction is not valid for deterministic phase-1 import processing.
- Scanned PI pages are not a deterministic source for quantity in phase 1. After seller PI extraction, `import_btb_lc` must resolve those PI numbers through the ERP import PI register report `RptExportPInLC/PIRegisterCustomsPDL`.
- ERP import PI register `PI Number` values use the same four- or five-digit suffixes and may include a trailing revision marker such as `REVISED-1`. For ERP register matching, the workflow removes the revision marker and preserves all digits of the base seller PI number.
- The ERP import PI register may split one PI across multiple rows. For each extracted PI, sum all matched `Total Amount` values and all matched `Qty.Kg` values using exact decimal arithmetic; then sum those per-PI totals across the ordered PI collection for the document.
- Every extracted PI must have at least one ERP register row. Missing PI rows, invalid ERP `Total Amount`, invalid ERP `Qty.Kg`, or unreadable ERP report data are hard blocks.
- The aggregated ERP PI `Total Amount` for all extracted PIs must exactly equal the extracted BTB LC value. No rounding, tolerance, currency conversion, or scanned-PI fallback is permitted.
- PI-register validation is also required for report evidence when seller PI extraction and BTB LC value extraction pass but another required extraction field, including Related Export LC, hard-blocks. This report-only validation must not downgrade the extraction hard block, enable workbook row allocation, or produce staged writes.
- The HTML `Calculated Quantity (Kgs)` value is the aggregated ERP `Qty.Kg` and may be displayed only when every extracted PI resolves to valid ERP rows and the aggregated ERP PI `Total Amount` exactly equals the extracted BTB LC value. If the ERP report is unavailable or unreadable, any PI row is missing or invalid, or the aggregated amount differs from the BTB LC value, keep the HTML quantity cell blank and preserve the applicable PI discrepancy in the JSON/HTML report evidence.
- Only after that exact match may the aggregated ERP `Qty.Kg` be staged into workbook `Quantity (Kgs)`.
- BTB LC date must parse unambiguously to a valid calendar date and be persisted as ISO `YYYY-MM-DD`; ambiguous numeric dates use day-first interpretation.
- Related export LC must pass the import LC/SC canonicalization profile and match workbook values by exact canonical equality. When an import LC clause omits the `LC` prefix, the extractor supplies that clause-defined prefix. Remove all whitespace from the identifier body, then strip all leading zero digits from that body; apply the same transformation to workbook `L/C & S/C No.` values. Preserve slash and dash separators and preserve the raw clause value and provenance unchanged. For example, `DC BD1184074` canonicalizes to `LC-DCBD1184074`, and `00012345` canonicalizes to `LC-12345`.
- An approved seller PI immediately followed by a date label without whitespace is deterministically bounded before that label; for example, `BTL/26/4271DATED` canonicalizes to `BTL/26/4271`.
- An authoritative related-export-LC clause may span two immediately adjacent inspected pages; the extractor joins only adjacent first-three-page LC-message evidence for this bounded clause match.
- For Mutual Trust Bank Limited `EXPORT LC/SC NO.` clauses, the date boundary may appear as compact `DT` without an intervening space before the date digits, for example `DT21.01.2026`.
- For Standard Chartered Bank clauses, `EXPORT CONTRACT NUMBER/EXPORT L/C NUMBER:` is authoritative. If that label appears at the end of one inspected page and the related value begins the immediately following inspected page, the first continuation value followed by a valid date label is the related export LC. The observed misspelled date label `DTED` is accepted as a deterministic boundary for this SCB clause only.
- For BRAC `ALL SHIPPING DOCUMENTS MUST BEAR...` clauses, the first occurrence of the authoritative clause supplies the related export LC. Supported labels are `L/C NUMBER [WITH DATE]`, `L/C NUMBER WITH DATE [AND] EXPORT LC NO.`, `L/C NUMBER WITH DATE AND EXPORT SALES CONTRACT NO.`, `[THE] EXPORT NO.`, and `[THE] EXPORT SALES CONTRACT NO.`. Punctuation after the label is optional and may contain an observed combination such as `NO.:`. Label words such as `WITH`, `DATE`, `AND`, or `EXPORT` must never be emitted as identifier candidates. The first reference immediately following the complete label is authoritative even when its body resembles a sales-contract identifier. Later `SALES CONTRACT NO.` or repeated contract references are not alternative related-export-LC candidates. The observed date labels `DATE`, `DATED`, `DAT`, and `DT` are valid deterministic boundaries for this extraction rule.
- BRAC also uses `ALL SHIPPING DOCUMENTS MUST BEAR THE EXPORT LC: <identifier> DATE/DATED ...`, without `NO.` or `NUMBER`. Accept this label within the same BRAC authoritative-clause rule, preserving the raw identifier (including leading zeros), existing canonicalization, and first-occurrence precedence over later sales-contract references.
- A single run may contain multiple import BTB LCs tied to the same related export LC, whether they originate from one mail or multiple mails.
- The complete allocation order is canonical related export LC ascending, normalized BTB LC value descending, normalized BTB LC number ascending, `snapshot_index` ascending, then attachment index or normalized synthetic source path ascending.
- Import write eligibility is document-selective before run-level batch atomicity. A hard-blocked BTB LC document contributes no reservation or write, while independently validated BTB LC documents from the same mail retain their reservations and staged writes. The parent mail remains hard-blocked from movement.
- A same-run duplicate classification is valid only when its referenced primary document reached an accepted non-hard-block document outcome; parent-mail hard-block status does not invalidate that accepted document.
- Attachment filename and extracted BTB LC number are expected to match for import BTB LC PDFs. A mismatch is warning-only evidence only when all other required extraction and workbook-selection checks for that import BTB LC pass, and it must be preserved in run/mail reports; filename text must not replace or override extracted BTB LC values.
- Filename comparison uses the entire filename stem after the same safe outer-whitespace/case/dash normalization as the BTB number. Additional prefixes, suffixes, separators, or removed internal spaces do not count as a match.
- Duplicate import BTB LC handling must check both:
  - already-recorded workbook `BTB L/C No.` values
  - import BTB LC values already accepted earlier in the same run, whether from the same mail or a different mail
- Workbook duplicate-only success requires exactly one row containing the normalized BTB LC number, and that row must have the same canonical related export LC plus the same normalized import amount in column 22. PI/date cannot be verified from workbook state and remain source audit evidence only.
- Multiple matching workbook rows, blank/unparseable existing import amount, related-export mismatch, or amount mismatch is conflicting/unprovable duplicate evidence and hard-blocks before candidate filtering.
- Same-run duplicate-only success requires equality of canonical BTB number, BTB date, value, currency, the ordered canonical seller PI collection, and related export LC. Any disagreement is a hard block.
- Candidate workbook rows for a given import BTB LC must satisfy all of:
  - workbook export LC matches the related export LC
  - `UP No.` is blank
  - import `BTB L/C No.` target is blank
  - import `BTB LC Issue Date` target is blank
  - import `Amount` column 22 target is blank
  - row has not already been reserved by an earlier import BTB LC allocation in the same run
- The import workflow may write only `BTB L/C No.`, `BTB LC Issue Date`, import `Amount` column 22, and `Quantity (Kgs)`. Every other workbook cell is read-only evidence for import evaluation.
- The four import destination cells are append-only blank targets. All must remain blank at candidate evaluation, staged-plan construction, target prevalidation, and immediately before live batch apply. The workflow must never clear, append to, merge with, or replace a populated cell.
- Every staged operation for every import destination must use a canonical blank `expected_pre_write_value`. If a staged plan contains a non-blank expected value, the plan is invalid and hard-blocks before apply.
- If a destination cell is observed populated during live prevalidation after it was blank during allocation, emit `import_target_cell_already_populated`, abort the complete atomic write batch before the first mutation, and retain the observed value as discrepancy evidence. Do not convert this race into a duplicate-only outcome.
- The only successful case involving already populated import destination cells is a duplicate proven before candidate allocation under the workbook duplicate rule. That case stages no writes and leaves every existing cell unchanged.
- Within the matching related-export-LC family, a row where only some import destination cells are populated among `BTB L/C No.`, `BTB LC Issue Date`, import `Amount` column 22, and `Quantity (Kgs)` is ineligible for import writes and must remain unchanged. Preserve the partial-target evidence in candidate reporting, but do not let that row hard-block selection of another fully blank eligible row in the same related-export-LC family.
- Any matching-family row whose required export amount cannot be normalized to a positive canonical decimal hard-blocks the affected import document rather than being silently excluded.
- A workbook row is value-eligible only when the normalized import BTB LC value is between 40% and 80% of the normalized workbook export `Amount` value, inclusive.
- If multiple rows are value-eligible for one import BTB LC, choose the row where the normalized import BTB LC value is the highest percentage of the normalized workbook export `Amount` value.
- If multiple remaining rows are still tied after the highest-percentage key, choose the row with the lowest workbook row index.
- Once a workbook row is selected for one import BTB LC in the run, that row must be excluded from all later import BTB LC allocations in the same run.
- One import BTB LC maps to one workbook row only.
- If an extracted import BTB LC produces zero value-eligible workbook rows, the result is `hard_block`; the report must include the normalized BTB LC value, related export LC, and compared candidate-row evidence.
- If no deterministic import BTB LC PDF can be extracted from a relevant import mail, the mail is `hard_block` and the report must include attachment-level extraction-failure evidence.
- Every PDF attachment in an eligible Current Full Path mail must receive a deterministic import/non-import/ambiguous classification from first-three-page evidence. Deterministic non-import PDFs are ignored with audit evidence; import-like PDFs with missing or invalid required fields hard-block; ambiguous classification hard-blocks under `attachment_classification_ambiguous`.
- If one mail contains multiple import BTB LC PDFs, duplicate-only/no-write results for one or more PDFs do not by themselves block post-run mail movement; the mail remains move-eligible only when no import BTB LC in that mail ends in `hard_block`.
- If one mail contains only duplicate-only/no-write import BTB LC PDFs, the mail remains move-eligible after report generation even though it produced zero workbook writes.
- If any document in a mail hard-blocks, that document contributes zero writes. Other writable BTB LC documents in the same mail retain their selected rows and contribute writes; the parent mail remains hard-blocked and stays in `working`.
- Import reporting must preserve one authoritative `import_document_outcome` per processed PDF. Parallel mail-level identifier arrays are compatibility projections only.

## Staged run execution rule
- A run snapshots all candidate emails before validation and side effects begin.
- Validation outcomes are decided per mail, but workbook writes, printing, and email moves execute in controlled post-validation phases.
- One blocked mail does not invalidate unrelated successful mails in the same run.
- Batch atomicity applies only to mails with approved staged write operations, not to all mails in the run snapshot.
- If one mail in the run snapshot is blocked while others are approved, the blocked mail contributes no workbook writes and each approved mail still participates in the same atomic commit of the approved staged write set. For `import_btb_lc`, approved document writes from a mixed-result blocked mail are included in that same atomic commit.
- Example run (3 mails): Mail A = blocked, Mail B = approved (2 staged writes), Mail C = approved (1 staged write) ⇒ batch write outcome: commit Mail B + Mail C writes together (3 total) in one atomic transaction; commit none if that transaction fails; Mail A writes remain zero.
- Duplicate suppression is file-number-driven, not subject/body identity-driven.
- If two mails in the same run resolve to the same canonical file number, only the earliest eligible mail in deterministic `mail_iteration_order` may stage that file; later mails must skip it.
- The run initialization stage must capture both the email snapshot and a master-workbook backup before write-capable phases continue.
- The workbook write stage must commit as an all-or-nothing batch from the approved staged write plan.
- If write state is uncertain/incomplete, downstream print and mail-move stages must not run.
- Rerun entry must perform recovery validation using the backup artifact plus recorded staged write plan before allowing new writes.
- Print execution must persist deterministic per-group progress markers.
- Live PDF printing is a silent submission flow through hidden Acrobat OLE automation plus the `JSObject` bridge; physical paper completion is not a decision gate in phase 1.
- If the machine's Acrobat COM bridge does not expose the `JSObject` print-parameter path, the adapter may fall back to hidden `AVDoc.PrintPagesSilent` submission while preserving deterministic document order.
- If `print_printer_name` is configured in that fallback path, the adapter may temporarily switch the Windows default printer to the configured printer for the silent submission window and must restore the original default printer afterward.
- If a print group is interrupted after some PDFs are printed, recovery/resume may continue only from the remaining document suffix recorded by the partial print marker.
- If physical paper output occurred during an Acrobat timeout, operators may advance the recorded print prefix with `acknowledge-partial-print` before resuming.
- If operators confirm that all PDFs in the planned print group physically printed, `acknowledge-partial-print` may finalize the marker as `completed`; one final `execute-print` pass is still required to close run metadata without sending more print commands.
- If physical print output occurred but no partial/completed print marker was persisted, the run remains a manual recovery boundary and mail moves must stay blocked.
- Terminal run state is determined by phase-status completion markers, not by the absence of older discrepancy records. Historical failed attempts may remain preserved in the run audit trail after a later successful completion.

## Rerun/recovery hash invariants
- Recovery hash algorithm is fixed to **SHA-256** for:
  - run-start backup (`run_start_backup_hash`)
  - current workbook (`current_workbook_hash`)
  - canonical staged write plan (`staged_write_plan_hash`)
- Hash encoding is lowercase hexadecimal (64 chars), not base64.
- Persisted metadata must include:
  - `hash_algorithm` = `sha256`
  - `run_start_backup_hash`
  - `current_workbook_hash`
  - `staged_write_plan_hash`
- Staged write plan hashing must use canonical serialization before SHA-256:
  - deterministic operation ordering by `(mail_iteration_order, operation_index_within_mail)`
  - stable object key order (lexicographic ascending)
  - UTF-8 byte encoding
  - LF (`\n`) normalized line endings
- Any missing hash field, unknown algorithm value, non-hex digest, or canonicalization failure is a hard block for rerun/recovery.

## Outlook post-processing rule
- Blocked emails remain in `working`.
- Successfully processed export-team emails move to `UD and LC` only after batch workbook writes and printing complete.
- Successfully processed `ud_ip_exp` emails use the same staged post-write/post-print movement model as `export_lc_sc`.
- The `ud_ip_exp` HTML print-annotation report is also the operator diagnostic report for processed UD/IP/EXP PDFs. It must include successful printed, successful duplicate/no-print, and hard-blocked evidenced UD/IP/EXP PDFs without changing the UD/Amendment-only annotation checklist.
- If all `ud_ip_exp` processed mails hard-block before workbook write/print planning, the run should still produce/open the HTML diagnostic report so the operator can see the failed PDF evidence.
- `ud_ip_exp` report `SL.No.` values are text business values resolved from the workbook display value, not row indexes or raw numeric conversions.
- In `import_btb_lc` Current Full Path, successfully processed import-team emails move to `Import` only after batch workbook writes complete and the import workflow's JSON/HTML report artifacts are persisted; duplicate-only/no-write import BTB LC PDFs inside an otherwise successful mail do not block that move, mails containing only duplicate-only/no-write import BTB LC PDFs are still move-eligible after report generation, and the generated HTML report opens automatically after terminal mail-move success.
- In `import_btb_lc` File Picker Path, no Outlook post-processing occurs; the same workbook/report decisions apply, but the generated HTML report opens automatically after report generation completes.

## Open questions that remain intentionally unresolved
- Any future business-approved exceptions to the documented value/quantity matching constraints or naming conventions that have not yet been encoded in workflow-specific rule-pack modules.

## Discrepancy code registry reference
- All discrepancy `code` values must come from `docs/discrepancy-codes.md`.
- New codes must be added to the registry before implementation changes that emit them.

## Import keyword lifecycle and release gate (normative)
To keep import relevance deterministic and auditable, keyword changes must follow a documented lifecycle.

### Change control checklist
Every pull request that modifies `project/rules/workflows/import_btb_lc/keywords.py` must include:
1. updated `IMPORT_KEYWORD_REVISION` matching `YYYY-MM-DD.N`
2. rationale for each added/removed keyword
3. business-domain approval note
4. test evidence for positive and negative subject matches
5. impact statement for potential over-broad keyword collisions

### Minimum validation test matrix
At minimum, tests must cover:
- expected-match subjects for every newly added keyword
- expected-non-match subjects that are lexically similar but should not match
- case-insensitive matching behavior
- duplicate keyword normalization behavior
- startup hard-fail paths for missing/malformed `IMPORT_SUBJECT_KEYWORDS`
- startup hard-fail paths for malformed `IMPORT_SUBJECT_EXCLUDE_KEYWORDS`
- startup hard-fail path for malformed `IMPORT_KEYWORD_REVISION`

Suggested fixture location for implementation: `tests/workflows/import_btb_lc/fixtures/`.

### Overlap and breadth policy
- Substring overlaps are allowed only when both keywords are intentionally retained and tested.
- Any newly added generic token (for example, one-word high-frequency terms) requires an explicit false-positive risk note in PR description.
- If risk cannot be mitigated by deterministic keyword constraints, change must be deferred and treated as unresolved requirement.

### Release gate requirements
- Keyword changes become active only after merge + deployment release boundary.
- Runtime/manual editing on operator machines is prohibited.
- For `import_btb_lc` Current Full Path, run-level and mail-level outputs must stamp `import_keyword_revision` for every relevance decision, including blocked mails.
