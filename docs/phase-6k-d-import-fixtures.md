# Phase 6K-D Import BTB LC external PDF review

At `c39231e`, the isolated regression suite ran 755 tests across 90 modules. It passed 721 and skipped the 34 external cases. The separate review below covers every manifest entry. **22 passed, 2 failed and 10 remain unverified against the original bytes.**

The development collection contained 2,207 readable PDFs with 1,945 distinct SHA-256 digests. Compare the full digest regardless of filename. Use one verified copy per fixture in isolated test directories under its manifest filename. The [extraction tests](../tests/test_import_btb_lc_extraction.py) check the digest before comparing extracted values.

## Reported regression cases

All 24 [reported fixtures](../tests/fixtures/import_btb_lc/reported_regression_pdfs.json) matched by SHA-256. Running the same inputs against an isolated Git archive of `v0.1.0` reproduced the same two failures. The extractor, manifests and extraction test module are unchanged between those revisions.

| PDF | Both revisions |
| --- | --- |
| `0002228260400993.pdf` | Passed |
| `0002228260404815.pdf` | Passed |
| `0742260401357.pdf` | Failed on related export LC |
| `0742260401365.pdf` | Failed on related export LC |
| `3085260400020.pdf` | Passed |
| `3085260400651.pdf` | Passed |
| `3085260400652.pdf` | Passed |
| `3085260401001.pdf` | Passed |
| `3085260401116.pdf` | Passed |
| `3085260401317.pdf` | Passed |
| `3085260401631.pdf` | Passed |
| `3085260403287.pdf` | Passed |
| `3085260403524.pdf` | Passed |
| `3085260403648.pdf` | Passed |
| `3085260403650.pdf` | Passed |
| `3085260403653.pdf` | Passed |
| `3085260404285.pdf` | Passed |
| `3085260404791.pdf` | Passed |
| `3085260404999.pdf` | Passed |
| `411012525148-L.pdf` | Passed |
| `411012567799-L.pdf` | Passed |
| `411012567824-L.pdf` | Passed |
| `411012572435-L.pdf` | Passed |
| `411012612204-L.pdf` | Passed |

| PDF | Raw identifier | Actual canonical value | Manifest |
| --- | --- | --- | --- |
| `0742260401357.pdf` | `DC BD1181690` | `LC-DCBD1181690` | `LC-DC-BD1181690` |
| `0742260401365.pdf` | `DC BD1182670` | `LC-DCBD1182670` | `LC-DC-BD1182670` |

The [domain rule](domain-rules.md) removes whitespace and preserves existing separators. Neither raw identifier contains a dash between DC and BD. The implementation follows that rule. Review the two expected values separately before changing either fixture. Inserting a dash in the extractor would affect exact workbook matching.

## Representative cases

None of the ten [representative fixtures](../tests/fixtures/import_btb_lc/representative_pdfs.json) matched by digest. Each filename had one distinct local digest. In a separate diagnostic comparison, all ten same-name files matched every other manifest field including bank, decision, BTB number, date, value, currency, seller PIs and related export LC. This does not establish file identity. The ten original tests remained skipped in the verified collection.

| PDF | Local SHA-256 prefix (12 hex digits) |
| --- | --- |
| `0002228260403929.pdf` | `21ca462404b4` |
| `0002228260404700.pdf` | `2327994605da` |
| `0742260401049.pdf` | `e970a28ac70a` |
| `0742260401362.pdf` | `dedaac97c6cd` |
| `1080260400315.pdf` | `de52fc0f8458` |
| `1080260400428.pdf` | `4c5fd12118f1` |
| `3085260403867.pdf` | `da20f8a5df31` |
| `3085260404808.pdf` | `fc244c3e14e5` |
| `411012607381-L.pdf` | `6e1241d3a396` |
| `411012632898-L.pdf` | `caae26d17e56` |

## Follow-up verification

Obtain the original ten PDFs or record explicit acceptance of the coverage gap under the [release checklist](phase-6h-release-readiness.md). Keep the two assertion failures visible until the expectations are reviewed. Do not refresh hashes based on filenames or equivalent extraction results.

Set `BTB_LC_SAMPLE_DIR` and `BTB_LC_REPORTED_REGRESSION_DIR` to the verified representative and reported directories respectively. Run the external cases separately and check both failures and skips.

```powershell
uv run --isolated --frozen python -B -m unittest tests.test_import_btb_lc_extraction.RepresentativeImportBTBLCPDFTests tests.test_import_btb_lc_extraction.ReportedImportBTBLCRegressionTests
```
