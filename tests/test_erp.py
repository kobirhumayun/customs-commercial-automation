from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import project.erp.import_pi as import_pi_module
from project.erp import (
    DelimitedERPExportRowProvider,
    DelimitedImportPIRegisterProvider,
    inspect_playwright_report_download,
    inspect_playwright_report_page,
    ImportPIRegisterRow,
    JsonManifestERPRowProvider,
    PlaywrightImportPIRegisterProvider,
    PlaywrightERPRowProvider,
)
from project.erp.import_pi import format_import_pi_decimal, parse_import_pi_decimal
from project.erp.normalization import normalize_lc_sc_date
from project.erp.providers import _build_download_receipt, _collect_field_readbacks, _fill_report_field
from project.workflows.erp_inspection import inspect_erp_rows


class ERPProviderTests(unittest.TestCase):
    def test_normalize_lc_sc_date_rejects_unparseable_dates(self) -> None:
        self.assertIsNone(normalize_lc_sc_date("2026-99-99"))
        self.assertIsNone(normalize_lc_sc_date("not a date"))
        self.assertEqual(normalize_lc_sc_date("2026-04-16T00:00:00"), "2026-04-16")

    def test_inspect_playwright_report_download_saves_debug_artifacts_and_download(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir) / "erp-debug"

            class FakeDownload:
                suggested_filename = "report.csv"

                def save_as(self, path: str) -> None:
                    Path(path).write_text("downloaded", encoding="utf-8")

            class FakeDownloadContext:
                def __init__(self) -> None:
                    self.value = FakeDownload()

                def __enter__(self):
                    return self

                def __exit__(self, exc_type, exc, tb):
                    return False

            class FakeLocator:
                def __init__(self, page, selector: str) -> None:
                    self.page = page
                    self.selector = selector
                    self.value = None

                @property
                def first(self):
                    return self

                def count(self) -> int:
                    return 1

                def fill(self, value: str) -> None:
                    self.page.fills.append((self.selector, value))
                    self.value = value

                def click(self, **kwargs) -> None:
                    self.page.clicks.append((self.selector, kwargs))

                def wait_for(self, state: str, timeout: int) -> None:
                    self.page.waits.append((self.selector, state, timeout))

                def input_value(self) -> str:
                    return self.value or ""

            class FakePage:
                def __init__(self) -> None:
                    self.url = "https://erp.local/final"
                    self.fills: list[tuple[str, str]] = []
                    self.clicks: list[tuple[str, dict[str, object]]] = []
                    self.waits: list[tuple[str, str, int]] = []
                    self.locators: dict[str, FakeLocator] = {}

                def goto(self, url: str, wait_until: str, timeout: int) -> None:
                    self.goto_call = (url, wait_until, timeout)

                def wait_for_load_state(self, state: str, timeout: int) -> None:
                    self.load_state_call = (state, timeout)

                def locator(self, selector: str):
                    if selector not in self.locators:
                        self.locators[selector] = FakeLocator(self, selector)
                    return self.locators[selector]

                def expect_download(self, timeout: int):
                    self.download_timeout = timeout
                    return FakeDownloadContext()

                def title(self) -> str:
                    return "ERP Report"

                def content(self) -> str:
                    return "<html>report</html>"

                def screenshot(self, path: str, full_page: bool) -> None:
                    Path(path).write_bytes(b"png")

            class FakeContext:
                def __init__(self) -> None:
                    self.page = FakePage()

                def new_page(self):
                    return self.page

                def close(self) -> None:
                    return None

            class FakeBrowser:
                def new_context(self, **_kwargs):
                    return FakeContext()

                def close(self) -> None:
                    return None

            class FakeChromium:
                def launch(self, **_kwargs):
                    return FakeBrowser()

            class FakePlaywright:
                chromium = FakeChromium()

            class FakeSyncPlaywright:
                def __call__(self):
                    return self

                def __enter__(self):
                    return FakePlaywright()

                def __exit__(self, exc_type, exc, tb):
                    return False

            with patch("project.erp.providers._load_playwright_sync_api", return_value=FakeSyncPlaywright()):
                payload = inspect_playwright_report_download(
                    base_url="https://erp.local",
                    report_relative_url="/report",
                    browser_channel="msedge",
                    storage_state_path=None,
                    timeout_ms=30_000,
                    headless=False,
                    output_dir=output_dir,
                    field_values=[("#fromDate", "2026-03-01"), ("#toDate", "2026-03-31")],
                    username="user",
                    password="secret",
                    username_selector="#username",
                    password_selector="#password",
                    login_submit_selector="#login",
                    post_login_wait_selector="#fromDate",
                    submit_selector="#show",
                    post_submit_wait_selector="#downloadDropdown",
                    download_menu_selector="#downloadDropdown",
                    download_format_selector="text=CSV",
                )

            self.assertEqual(payload["status"], "ready")
            self.assertEqual(payload["page_title"], "ERP Report")
            self.assertTrue(Path(str(payload["html_path"])).exists())
            self.assertTrue(Path(str(payload["screenshot_path"])).exists())
            self.assertTrue(Path(str(payload["downloaded_file_path"])).exists())
            self.assertEqual(len(payload["field_readbacks"]), 2)
            self.assertTrue(payload["field_readbacks"][0]["matched"])
            self.assertEqual(payload["login"]["status"], "submitted")
            self.assertNotIn("secret", json.dumps(payload))
            self.assertIsNotNone(payload["download_receipt"])
            self.assertEqual(payload["download_receipt"]["saved_filename"], "report.csv")
            self.assertGreater(payload["download_receipt"]["size_bytes"], 0)
            self.assertEqual(payload["download_receipt"]["content_kind"], "delimited_text")

    def test_inspect_playwright_report_page_only_waits_for_report_selector(self) -> None:
        page = MagicMock()
        page.url = "https://erp.local/report"
        page.title.return_value = "ERP Report"
        browser = MagicMock()
        context = MagicMock()
        browser.new_context.return_value = context
        context.new_page.return_value = page
        playwright = MagicMock()
        playwright.chromium.launch.return_value = browser
        sync_context = MagicMock()
        sync_context.__enter__.return_value = playwright

        with patch("project.erp.providers._load_playwright_sync_api", return_value=lambda: sync_context):
            payload = inspect_playwright_report_page(
                base_url="https://erp.local",
                report_relative_url="/report",
                browser_channel="msedge",
                storage_state_path=None,
                timeout_ms=30_000,
                headless=True,
                readiness_selector='role=button[name="Submit"]',
            )

        self.assertEqual(payload["status"], "ready")
        self.assertEqual(payload["probe_mode"], "page_access")
        page.goto.assert_called_once_with(
            "https://erp.local/report",
            wait_until="domcontentloaded",
            timeout=30_000,
        )
        page.locator.return_value.first.wait_for.assert_called_once_with(
            state="visible",
            timeout=30_000,
        )
        page.expect_download.assert_not_called()

    def test_import_pi_download_receipt_uses_import_register_headers(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            report_path = Path(temp_dir) / "rptPIRegisterCustomsPDL.csv"
            report_path.write_text(
                "\n".join(
                    [
                        "SL.,Unit,PI Number,Qty.Kg,Total Amount",
                        '1,BADSHA TEXTILES LTD.,BTL/26/3920,"1,709","5,127."',
                    ]
                ),
                encoding="utf-8",
            )

            receipt = _build_download_receipt(
                downloaded_path=report_path,
                suggested_filename="rptPIRegisterCustomsPDL.csv",
                header_profile="import_pi_register",
            )

        self.assertTrue(receipt["has_required_erp_headers"])
        self.assertEqual(receipt["erp_header_missing"], [])

    def test_fill_report_field_uses_devexpress_datebox_when_plain_fill_does_not_stick(self) -> None:
        class FakePage:
            def __init__(self) -> None:
                self.waits: list[int] = []

            def wait_for_timeout(self, timeout: int) -> None:
                self.waits.append(timeout)

        class FakeDateLocator:
            def __init__(self) -> None:
                self.value = ""
                self.evaluated_iso_value = None
                self.clicks: list[dict[str, object]] = []

            @property
            def first(self):
                return self

            def wait_for(self, state: str, timeout: int) -> None:
                self.wait_call = (state, timeout)

            def click(self, **kwargs) -> None:
                self.clicks.append(kwargs)

            def fill(self, value: str) -> None:
                self.filled_value = value
                self.value = ""

            def press(self, key: str) -> None:
                self.last_key = key

            def input_value(self) -> str:
                return self.value

            def evaluate(self, _script: str, iso_value: str) -> bool:
                self.evaluated_iso_value = iso_value
                self.value = "24-Mar-2026"
                return True

        page = FakePage()
        locator = FakeDateLocator()

        _fill_report_field(page, locator, "24-Mar-2026", timeout_ms=30_000)

        self.assertEqual(locator.evaluated_iso_value, "2026-03-24T00:00:00")
        self.assertEqual(locator.value, "24-Mar-2026")
        self.assertEqual(page.waits, [250])

    def test_live_import_pi_provider_rejects_unretained_report_parameters(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            report_path = Path(temp_dir) / "rptPIRegisterCustomsPDL.csv"
            report_path.write_text(
                "\n".join(
                    [
                        "SL.,Unit,PI Number,Qty.Kg,Total Amount",
                        "1,BADSHA TEXTILES LTD.,BTL/26/3920,1709,5127",
                    ]
                ),
                encoding="utf-8",
            )

            with patch(
                "project.erp.import_pi.inspect_playwright_report_download",
                return_value={
                    "status": "ready",
                    "downloaded_file_path": str(report_path),
                    "field_readbacks": [
                        {"selector": "#buyerName", "matched": False},
                    ],
                },
            ):
                provider = PlaywrightImportPIRegisterProvider(
                    base_url="https://import-erp.local",
                    download_format_selector="text=CSV",
                )

                with self.assertRaisesRegex(ValueError, "did not retain"):
                    provider.load_rows()

    def test_field_readback_captures_devexpress_tagbox_selection_without_changing_input_match(self) -> None:
        class FakeLocator:
            @property
            def first(self):
                return self

            def count(self) -> int:
                return 1

            def input_value(self) -> str:
                return ""

            def evaluate(self, _script: str) -> list[str]:
                return ["PIONEER DENIM LIMITED"]

        class FakePage:
            def locator(self, _selector: str) -> FakeLocator:
                return FakeLocator()

        records = _collect_field_readbacks(
            FakePage(),
            [("#buyerName", "PIONEER DENIM LIMITED")],
        )

        self.assertEqual(records[0]["observed_value"], "")
        self.assertEqual(records[0]["selected_display_values"], ["PIONEER DENIM LIMITED"])
        self.assertFalse(records[0]["matched"])

    def test_live_import_pi_provider_accepts_exact_devexpress_tagbox_selection(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            report_path = Path(temp_dir) / "rptPIRegisterCustomsPDL.csv"
            report_path.write_text(
                "\n".join(
                    [
                        "SL.,Unit,PI Number,Qty.Kg,Total Amount",
                        "1,BADSHA TEXTILES LTD.,BTL/26/3920,1709,5127",
                    ]
                ),
                encoding="utf-8",
            )

            with patch(
                "project.erp.import_pi.inspect_playwright_report_download",
                return_value={
                    "status": "ready",
                    "downloaded_file_path": str(report_path),
                    "field_readbacks": [
                        {
                            "selector": "#buyerName",
                            "expected_value": "PIONEER DENIM LIMITED",
                            "observed_value": "",
                            "selected_display_values": ["PIONEER DENIM LIMITED"],
                            "matched": False,
                        },
                    ],
                },
            ):
                provider = PlaywrightImportPIRegisterProvider(
                    base_url="https://import-erp.local",
                    download_format_selector="text=CSV",
                )

                rows = provider.load_rows()

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].pi_number, "BTL/26/3920")

    def test_live_import_pi_provider_accepts_equivalent_september_date_readback(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            report_path = Path(temp_dir) / "rptPIRegisterCustomsPDL.csv"
            report_path.write_text(
                "\n".join(
                    [
                        "SL.,Unit,PI Number,Qty.Kg,Total Amount",
                        "1,BADSHA TEXTILES LTD.,BTL/26/3920,1709,5127",
                    ]
                ),
                encoding="utf-8",
            )

            with patch(
                "project.erp.import_pi.inspect_playwright_report_download",
                return_value={
                    "status": "ready",
                    "downloaded_file_path": str(report_path),
                    "field_readbacks": [
                        {
                            "selector": 'input[aria-label="To Date :"]',
                            "expected_value": "02-Sep-2026",
                            "observed_value": "02-Sept-2026",
                            "selected_display_values": [],
                            "matched": False,
                        },
                    ],
                },
            ):
                provider = PlaywrightImportPIRegisterProvider(
                    base_url="https://import-erp.local",
                    download_format_selector="text=CSV",
                )

                rows = provider.load_rows()

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].pi_number, "BTL/26/3920")

    def test_live_import_pi_provider_rejects_different_date_readback(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            report_path = Path(temp_dir) / "rptPIRegisterCustomsPDL.csv"
            report_path.write_text(
                "\n".join(
                    [
                        "SL.,Unit,PI Number,Qty.Kg,Total Amount",
                        "1,BADSHA TEXTILES LTD.,BTL/26/3920,1709,5127",
                    ]
                ),
                encoding="utf-8",
            )

            with patch(
                "project.erp.import_pi.inspect_playwright_report_download",
                return_value={
                    "status": "ready",
                    "downloaded_file_path": str(report_path),
                    "field_readbacks": [
                        {
                            "selector": 'input[aria-label="To Date :"]',
                            "expected_value": "02-Sep-2026",
                            "observed_value": "03-Sept-2026",
                            "selected_display_values": [],
                            "matched": False,
                        },
                    ],
                },
            ):
                provider = PlaywrightImportPIRegisterProvider(
                    base_url="https://import-erp.local",
                    download_format_selector="text=CSV",
                )

                with self.assertRaisesRegex(ValueError, "did not retain"):
                    provider.load_rows()

    def test_live_import_pi_provider_rejects_multiple_tagbox_selections(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            report_path = Path(temp_dir) / "rptPIRegisterCustomsPDL.csv"
            report_path.write_text(
                "\n".join(
                    [
                        "SL.,Unit,PI Number,Qty.Kg,Total Amount",
                        "1,BADSHA TEXTILES LTD.,BTL/26/3920,1709,5127",
                    ]
                ),
                encoding="utf-8",
            )

            with patch(
                "project.erp.import_pi.inspect_playwright_report_download",
                return_value={
                    "status": "ready",
                    "downloaded_file_path": str(report_path),
                    "field_readbacks": [
                        {
                            "selector": "#buyerName",
                            "expected_value": "PIONEER DENIM LIMITED",
                            "observed_value": "",
                            "selected_display_values": [
                                "PIONEER DENIM LIMITED",
                                "ANOTHER BUYER",
                            ],
                            "matched": False,
                        },
                    ],
                },
            ):
                provider = PlaywrightImportPIRegisterProvider(
                    base_url="https://import-erp.local",
                    download_format_selector="text=CSV",
                )

                with self.assertRaisesRegex(ValueError, "did not retain"):
                    provider.load_rows()

    def test_inspect_playwright_report_download_retries_force_click_when_pointer_events_intercept(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir) / "erp-debug"
            captured_pages: list[object] = []

            class FakeDownload:
                suggested_filename = "report.csv"

                def save_as(self, path: str) -> None:
                    Path(path).write_text("downloaded", encoding="utf-8")

            class FakeDownloadContext:
                def __init__(self) -> None:
                    self.value = FakeDownload()

                def __enter__(self):
                    return self

                def __exit__(self, exc_type, exc, tb):
                    return False

            class FakeLocator:
                def __init__(self, page, selector: str) -> None:
                    self.page = page
                    self.selector = selector
                    self.value = None
                    self.click_attempts = 0

                @property
                def first(self):
                    return self

                def count(self) -> int:
                    if self.selector == "input[type=\"text\"]":
                        return 2
                    return 1

                def fill(self, value: str) -> None:
                    self.page.fills.append((self.selector, value))
                    self.value = value

                def click(self, **kwargs) -> None:
                    self.click_attempts += 1
                    self.page.clicks.append((self.selector, kwargs))
                    if (
                        self.selector == "#downloadDropdown"
                        and self.click_attempts == 1
                        and not kwargs.get("force", False)
                    ):
                        raise Exception("Locator.click: element intercepts pointer events")

                def wait_for(self, state: str, timeout: int) -> None:
                    self.page.waits.append((self.selector, state, timeout))

                def input_value(self) -> str:
                    return self.value or ""

            class FakePage:
                def __init__(self) -> None:
                    self.url = "https://erp.local/final"
                    self.fills: list[tuple[str, str]] = []
                    self.clicks: list[tuple[str, dict[str, object]]] = []
                    self.waits: list[tuple[str, str, int]] = []
                    self.locators: dict[str, FakeLocator] = {}

                def goto(self, url: str, wait_until: str, timeout: int) -> None:
                    self.goto_call = (url, wait_until, timeout)

                def wait_for_load_state(self, state: str, timeout: int) -> None:
                    self.load_state_call = (state, timeout)

                def locator(self, selector: str):
                    if selector not in self.locators:
                        self.locators[selector] = FakeLocator(self, selector)
                    return self.locators[selector]

                def expect_download(self, timeout: int):
                    self.download_timeout = timeout
                    return FakeDownloadContext()

                def title(self) -> str:
                    return "ERP Report"

                def content(self) -> str:
                    return "<html>report</html>"

                def screenshot(self, path: str, full_page: bool) -> None:
                    Path(path).write_bytes(b"png")

            class FakeContext:
                def __init__(self) -> None:
                    self.page = FakePage()
                    captured_pages.append(self.page)

                def new_page(self):
                    return self.page

                def close(self) -> None:
                    return None

            class FakeBrowser:
                def new_context(self, **_kwargs):
                    return FakeContext()

                def close(self) -> None:
                    return None

            class FakeChromium:
                def launch(self, **_kwargs):
                    return FakeBrowser()

            class FakePlaywright:
                chromium = FakeChromium()

            class FakeSyncPlaywright:
                def __call__(self):
                    return self

                def __enter__(self):
                    return FakePlaywright()

                def __exit__(self, exc_type, exc, tb):
                    return False

            with patch("project.erp.providers._load_playwright_sync_api", return_value=FakeSyncPlaywright()):
                payload = inspect_playwright_report_download(
                    base_url="https://erp.local",
                    report_relative_url="/report",
                    browser_channel="msedge",
                    storage_state_path=None,
                    timeout_ms=30_000,
                    headless=False,
                    output_dir=output_dir,
                    field_values=[("#fromDate", "2026-03-01"), ("#toDate", "2026-03-31")],
                    submit_selector="#show",
                    post_submit_wait_selector="#downloadDropdown",
                    download_menu_selector="#downloadDropdown",
                    download_format_selector="text=CSV",
                )

            self.assertEqual(payload["status"], "ready")
            self.assertEqual(len(captured_pages), 1)
            download_dropdown_clicks = [
                kwargs
                for selector, kwargs in captured_pages[0].clicks
                if selector == "#downloadDropdown"
            ]
            self.assertEqual(
                download_dropdown_clicks,
                [
                    {"timeout": 30000},
                    {"timeout": 30000, "force": True},
                ],
            )

    def test_playwright_provider_defaults_to_live_documents_report_path(self) -> None:
        tables = [
            [
                ["DateWiseLCRegisterForDocuments"],
                ["File No.", "L/C No.", "Buyer Name", "LC DT.", "Ship. Remarks"],
                ["P/26/42", "LC-0038", "Ananta Garments Ltd.\\Dhaka.", "2026-01-10", "BB-REF-42"],
            ],
        ]

        with patch("project.erp.providers._fetch_playwright_report_tables", return_value=tables) as fetch_mock:
            provider = PlaywrightERPRowProvider(base_url="https://erp.local")
            provider.lookup_rows(file_numbers=["P/26/0042"])

        self.assertEqual(
            fetch_mock.call_args.kwargs["report_relative_url"],
            "/RptCommercialExport/DateWiseLCRegisterForDocuments",
        )

    def test_playwright_provider_can_download_and_parse_export_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            export_path = Path(temp_dir) / "report.csv"
            export_path.write_text(
                "\n".join(
                    [
                        "rptDateWiseLCRegister",
                        "File No.,L/C No.,Buyer Name,LC DT.,Current LC Value,Ship. Remarks",
                        "P/26/42,LC-0038,Ananta Garments Ltd.\\Dhaka.,2026-01-10,12345.00,BB-REF-42",
                    ]
                ),
                encoding="utf-8",
            )

            with patch(
                "project.erp.providers.inspect_playwright_report_download",
                return_value={
                    "status": "ready",
                    "downloaded_file_path": str(export_path),
                    "field_readbacks": [
                        {"selector": "#fromDate", "matched": True},
                        {"selector": "#toDate", "matched": True},
                    ],
                    "download_receipt": {
                        "exists": True,
                        "is_empty": False,
                        "looks_like_html": False,
                        "has_required_erp_headers": True,
                    },
                },
            ) as inspect_mock:
                provider = PlaywrightERPRowProvider(
                    base_url="https://erp.local",
                    field_values=(("#fromDate", "01-Apr-2025"), ("#toDate", "31-Mar-2026")),
                    submit_selector="#show",
                    post_submit_wait_selector="#downloadDropdown",
                    download_menu_selector="#downloadDropdown",
                    download_format_selector="text=CSV",
                    browser_channel="msedge",
                )
                rows = provider.lookup_rows(file_numbers=["P/26/0042"])

        self.assertEqual(len(rows["P/26/0042"]), 1)
        self.assertEqual(rows["P/26/0042"][0].lc_sc_number, "LC-0038")
        self.assertEqual(rows["P/26/0042"][0].current_lc_value, "12345.00")
        self.assertEqual(
            inspect_mock.call_args.kwargs["field_values"],
            [("#fromDate", "01-Apr-2025"), ("#toDate", "31-Mar-2026")],
        )
        self.assertEqual(inspect_mock.call_args.kwargs["download_format_selector"], "text=CSV")

    def test_playwright_provider_caches_download_rows_across_multiple_lookups(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            export_path = Path(temp_dir) / "report.csv"
            export_path.write_text(
                "\n".join(
                    [
                        "rptDateWiseLCRegister",
                        "File No.,L/C No.,Buyer Name,LC DT.,Current LC Value,Ship. Remarks",
                        "P/26/709,DPCBD1176747,Sterling Creations Ltd.,2026-04-09,172702.40,BB-REF-709",
                        "P/26/710,1475260403666,Tusuka Trousers Ltd.,2026-04-08,150595.50,BB-REF-710",
                    ]
                ),
                encoding="utf-8",
            )

            with patch(
                "project.erp.providers.inspect_playwright_report_download",
                return_value={
                    "status": "ready",
                    "downloaded_file_path": str(export_path),
                    "field_readbacks": [],
                    "download_receipt": {
                        "exists": True,
                        "is_empty": False,
                        "looks_like_html": False,
                        "has_required_erp_headers": True,
                    },
                },
            ) as inspect_mock:
                provider = PlaywrightERPRowProvider(
                    base_url="https://erp.local",
                    field_values=(("#fromDate", "01-Apr-2025"), ("#toDate", "31-Mar-2026")),
                    submit_selector="#show",
                    post_submit_wait_selector="#downloadDropdown",
                    download_menu_selector="#downloadDropdown",
                    download_format_selector="text=CSV",
                )

                first_rows = provider.lookup_rows(file_numbers=["P/26/0709"])
                second_rows = provider.lookup_rows(file_numbers=["P/26/0710"])

        self.assertEqual(inspect_mock.call_count, 1)
        self.assertEqual(first_rows["P/26/0709"][0].lc_sc_number, "DPCBD1176747")
        self.assertEqual(second_rows["P/26/0710"][0].lc_sc_number, "1475260403666")

    def test_json_manifest_provider_normalizes_and_sorts_rows(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            manifest_path = Path(temp_dir) / "erp.json"
            manifest_path.write_text(
                json.dumps(
                    [
                        {
                            "file_number": "P/26/42",
                            "lc_sc_number": "LC  -0038",
                            "buyer_name": "Ananta Garments Ltd.\\Dhaka.",
                            "lc_sc_date": "2026-01-10",
                            "source_row_index": 9,
                        },
                        {
                            "file_number": "P-26-0042",
                            "lc_sc_number": "LC-0038",
                            "buyer_name": "ANANTA GARMENTS LTD",
                            "lc_sc_date": "2026-01-10",
                            "source_row_index": 4,
                        },
                    ]
                ),
                encoding="utf-8",
            )

            provider = JsonManifestERPRowProvider(manifest_path)
            rows = provider.lookup_rows(file_numbers=["P/26/0042"])

        self.assertEqual([row.source_row_index for row in rows["P/26/0042"]], [4, 9])
        self.assertEqual(rows["P/26/0042"][0].lc_sc_number, "LC-0038")
        self.assertEqual(rows["P/26/0042"][0].buyer_name, "ANANTA GARMENTS LTD")
        self.assertEqual(rows["P/26/0042"][0].folder_buyer_name, "ANANTA GARMENTS LTD")

    def test_delimited_export_provider_reads_row_two_headers_and_optional_fields(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            export_path = Path(temp_dir) / "erp.csv"
            export_path.write_text(
                "\n".join(
                    [
                        "rptDateWiseLCRegister",
                        "File No.,L/C No.,Buyer Name,LC DT.,Current LC Value,LC Qty,LC Unit,Amd No,Amd DT,Nego Bank,Ship. Remarks",
                        "P/26/42,LC  -0038,Ananta Garments Ltd.\\Dhaka.,2026-01-10,12345.00,4000,MTR,05,2026-01-15,ABC Bank,BB-REF-42",
                    ]
                ),
                encoding="utf-8",
            )

            provider = DelimitedERPExportRowProvider(export_path)
            rows = provider.lookup_rows(file_numbers=["P/26/0042"])

        self.assertEqual(len(rows["P/26/0042"]), 1)
        self.assertEqual(rows["P/26/0042"][0].source_row_index, 3)
        self.assertEqual(rows["P/26/0042"][0].lc_sc_number, "LC-0038")
        self.assertEqual(rows["P/26/0042"][0].buyer_name, "ANANTA GARMENTS LTD.\\DHAKA.")
        self.assertEqual(rows["P/26/0042"][0].folder_buyer_name, "ANANTA GARMENTS LTD")
        self.assertEqual(rows["P/26/0042"][0].current_lc_value, "12345.00")
        self.assertEqual(rows["P/26/0042"][0].lc_unit, "MTR")
        self.assertEqual(rows["P/26/0042"][0].amd_no, "05")

    def test_delimited_import_pi_register_reads_sample_style_headers_and_rows(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            export_path = Path(temp_dir) / "rptPIRegisterCustomsPDL.csv"
            export_path.write_text(
                "\n".join(
                    [
                        "SL.,Unit,PI Number,PI Date,Buyer Name,Description of Goods,Tenor,Bankers,HS Code,Qty.Bag,Qty.Kg,Price/KG,Total Amount,File No,LC Number",
                        '3,BADSHA TEXTILES LTD.,BTL/26/3920,20/06/2026,PIONEER DENIM LIMITED,YARN,120,HSBC,5203,35,"1,709",3.,"5,127.",B3043/26,',
                        "4,BADSHA TEXTILES LTD.,BTL/26/3920,20/06/2026,PIONEER DENIM LIMITED,YARN,120,HSBC,5203,35,20,3.,60.,B3043/26,",
                    ]
                ),
                encoding="utf-8",
            )

            rows = DelimitedImportPIRegisterProvider(export_path).lookup_pi_numbers(pi_numbers=["BTL/26/3920"])

        self.assertEqual([row.source_row_index for row in rows["BTL/26/3920"]], [2, 3])
        self.assertEqual(rows["BTL/26/3920"][0].quantity_kg, "1709")
        self.assertEqual(rows["BTL/26/3920"][0].total_amount, "5127")
        self.assertEqual(parse_import_pi_decimal("1,50,000."), parse_import_pi_decimal("150000"))
        self.assertEqual(format_import_pi_decimal(parse_import_pi_decimal("1,709") or 0), "1709")

    def test_delimited_import_pi_provider_caches_rows_and_pi_index(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            export_path = Path(temp_dir) / "rptPIRegisterCustomsPDL.csv"
            export_path.write_text(
                "\n".join(
                    [
                        "SL.,Unit,PI Number,Qty.Kg,Total Amount",
                        "1,BADSHA TEXTILES LTD.,BTL/26/3920,1709,5127",
                        "2,KAMAL YARN LIMITED,KYL/26/1925,300,900",
                    ]
                ),
                encoding="utf-8",
            )

            provider = DelimitedImportPIRegisterProvider(export_path)
            with patch(
                "project.erp.import_pi._load_import_pi_rows_from_matrix",
                wraps=import_pi_module._load_import_pi_rows_from_matrix,
            ) as load_mock:
                with patch(
                    "project.erp.import_pi._build_pi_row_index",
                    wraps=import_pi_module._build_pi_row_index,
                ) as index_mock:
                    first_rows = provider.lookup_pi_numbers(pi_numbers=["BTL/26/3920"])
                    second_rows = provider.lookup_pi_numbers(pi_numbers=["KYL/26/1925"])

        self.assertEqual(load_mock.call_count, 1)
        self.assertEqual(index_mock.call_count, 1)
        self.assertEqual(first_rows["BTL/26/3920"][0].quantity_kg, "1709")
        self.assertEqual(second_rows["KYL/26/1925"][0].quantity_kg, "300")

    def test_playwright_import_pi_provider_caches_download_rows_and_pi_index(self) -> None:
        rows = [
            ImportPIRegisterRow(
                pi_number="BTL/26/3920",
                quantity_kg="1709",
                total_amount="5127",
                source_row_index=2,
            ),
            ImportPIRegisterRow(
                pi_number="KYL/26/1925",
                quantity_kg="300",
                total_amount="900",
                source_row_index=3,
            ),
        ]
        provider = PlaywrightImportPIRegisterProvider(
            base_url="https://import-erp.local",
            download_format_selector="text=CSV",
        )

        with patch(
            "project.erp.import_pi._load_import_pi_rows_from_playwright_download",
            return_value=rows,
        ) as download_mock:
            with patch(
                "project.erp.import_pi._build_pi_row_index",
                wraps=import_pi_module._build_pi_row_index,
            ) as index_mock:
                first_rows = provider.lookup_pi_numbers(pi_numbers=["BTL/26/3920"])
                second_rows = provider.lookup_pi_numbers(pi_numbers=["KYL/26/1925"])

        self.assertEqual(download_mock.call_count, 1)
        self.assertEqual(index_mock.call_count, 1)
        self.assertEqual(first_rows["BTL/26/3920"][0].quantity_kg, "1709")
        self.assertEqual(second_rows["KYL/26/1925"][0].quantity_kg, "300")

    def test_delimited_import_pi_register_accepts_erp_revision_suffixes(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            export_path = Path(temp_dir) / "rptPIRegisterCustomsPDL.csv"
            export_path.write_text(
                "\n".join(
                    [
                        "SL.,Unit,PI Number,PI Date,Buyer Name,Description of Goods,Tenor,Bankers,HS Code,Qty.Bag,Qty.Kg,Price/KG,Total Amount,File No,LC Number",
                        '2,BADSHA TEXTILES LTD.,BTL/26/3761 REVISED-1,13.06.26,ARGON DENIMS LTD.,YARN,,Mercantile Bank PLC.,5510,13,650,3.35,"2,177.5",,',
                        '612,KAMAL YARN LIMITED,KYL/26/1925,18.06.26,ANANTA GARMENTS LTD.,YARN,120,Mutual Trust Bank PLC.,5203,80,"3,992",3.7,"14,770.4",K1653/26,0002228260404850',
                        "613,BADSHA TEXTILES LTD.,BTL/26/10017 REVISED-1,19.06.26,ARGON DENIMS LTD.,YARN,,Mercantile Bank PLC.,5510,13,650,3,1950,,",
                    ]
                ),
                encoding="utf-8",
            )

            rows = DelimitedImportPIRegisterProvider(export_path).lookup_pi_numbers(
                pi_numbers=["KYL/26/1925", "BTL/26/3761", "BTL/26/10017"]
            )

        self.assertEqual(len(rows["KYL/26/1925"]), 1)
        self.assertEqual(rows["KYL/26/1925"][0].total_amount, "14770.4")
        self.assertEqual([row.pi_number for row in rows["BTL/26/3761"]], ["BTL/26/3761"])
        self.assertEqual([row.pi_number for row in rows["BTL/26/10017"]], ["BTL/26/10017"])

    def test_delimited_export_provider_requires_ship_remarks_header_but_allows_blank_values(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            missing_header_path = Path(temp_dir) / "missing_ship_remarks.csv"
            missing_header_path.write_text(
                "\n".join(
                    [
                        "rptDateWiseLCRegister",
                        "File No.,L/C No.,Buyer Name,LC DT.",
                        "P/26/42,LC-0038,Ananta Garments Ltd.\\Dhaka.,2026-01-10",
                    ]
                ),
                encoding="utf-8",
            )
            blank_value_path = Path(temp_dir) / "blank_ship_remarks.csv"
            blank_value_path.write_text(
                "\n".join(
                    [
                        "rptDateWiseLCRegister",
                        "File No.,L/C No.,Buyer Name,LC DT.,Ship. Remarks",
                        "P/26/42,LC-0038,Ananta Garments Ltd.\\Dhaka.,2026-01-10,",
                    ]
                ),
                encoding="utf-8",
            )

            with self.assertRaisesRegex(ValueError, "ship_remarks"):
                DelimitedERPExportRowProvider(missing_header_path).lookup_rows(file_numbers=["P/26/0042"])

            rows = DelimitedERPExportRowProvider(blank_value_path).lookup_rows(file_numbers=["P/26/0042"])

        self.assertEqual(len(rows["P/26/0042"]), 1)
        self.assertEqual(rows["P/26/0042"][0].ship_remarks, "")

    def test_download_receipt_detects_required_headers_when_csv_header_contains_newline(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            export_path = Path(temp_dir) / "rptDateWiseLCRegister.csv"
            export_path.write_text(
                "\n".join(
                    [
                        "L/C Register For Documents Between 16-Apr-2025 To 16-Apr-2026,,,,,,",
                        'SL,File No.,Buyer Name,LC No.,LC DT.,"UD R&C',
                        'Sub DT.",Ship. Remarks',
                        "1,P/26/42,Ananta Garments Ltd.,LC-0038,2026-01-10,2026-01-11,BB-REF-42",
                    ]
                ),
                encoding="utf-8",
            )

            receipt = _build_download_receipt(
                downloaded_path=export_path,
                suggested_filename="rptDateWiseLCRegister.csv",
            )

        self.assertTrue(receipt["has_required_erp_headers"])
        self.assertEqual(receipt["erp_header_missing"], [])

    def test_delimited_export_provider_accepts_live_erp_style_lc_numbers_and_dates(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            export_path = Path(temp_dir) / "erp.csv"
            export_path.write_text(
                "\n".join(
                    [
                        "L/C Register For Documents",
                        "File No.,LC No.,Buyer Name,LC DT.,Current LC Value,Ship. Remarks",
                        "P/26/0624,DPCBD1175392,CUTTING EDGE INDUSTRIES LTD.\\1612,30-Mar-26,36467.20,BB-REF-0624",
                    ]
                ),
                encoding="utf-8",
            )

            provider = DelimitedERPExportRowProvider(export_path)
            rows = provider.lookup_rows(file_numbers=["P/26/0624"])

        self.assertEqual(len(rows["P/26/0624"]), 1)
        self.assertEqual(rows["P/26/0624"][0].lc_sc_number, "DPCBD1175392")
        self.assertEqual(rows["P/26/0624"][0].buyer_name, "CUTTING EDGE INDUSTRIES LTD.\\1612")
        self.assertEqual(rows["P/26/0624"][0].folder_buyer_name, "CUTTING EDGE INDUSTRIES LTD")
        self.assertEqual(rows["P/26/0624"][0].lc_sc_date, "2026-03-30")

    def test_delimited_export_provider_falls_back_to_windows_encoding(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            export_path = Path(temp_dir) / "erp.csv"
            export_path.write_bytes(
                "\n".join(
                    [
                        "rptDateWiseLCRegister",
                        "File No.,L/C No.,Buyer Name,LC DT.,Ship. Remarks",
                        "P/26/42,LC-0038,Ananta Garments “Test”,2026-01-10",
                    ]
                ).encode("cp1252")
            )

            provider = DelimitedERPExportRowProvider(export_path)
            rows = provider.lookup_rows(file_numbers=["P/26/0042"])

        self.assertEqual(len(rows["P/26/0042"]), 1)
        self.assertIn("ANANTA GARMENTS", rows["P/26/0042"][0].buyer_name)

    def test_delimited_export_provider_rejects_invalid_required_field(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            export_path = Path(temp_dir) / "erp.csv"
            export_path.write_text(
                "\n".join(
                    [
                        "rptDateWiseLCRegister",
                        "File No.,L/C No.,Buyer Name,LC DT.,Ship. Remarks",
                        "NOT-A-FILE,LC-0038,Ananta Garments Ltd,2026-01-10,BB-REF-42",
                    ]
                ),
                encoding="utf-8",
            )

            provider = DelimitedERPExportRowProvider(export_path)
            with self.assertRaisesRegex(ValueError, "invalid canonical ERP field"):
                provider.lookup_rows(file_numbers=["P/26/0042"])

    def test_playwright_provider_uses_first_parseable_table(self) -> None:
        tables = [
            [["not", "a", "register"]],
            [
                ["rptDateWiseLCRegister"],
                ["File No.", "L/C No.", "Buyer Name", "LC DT.", "Current LC Value", "Ship. Remarks"],
                ["P/26/42", "LC-0038", "Ananta Garments Ltd.\\Dhaka.", "2026-01-10", "12345.00", "BB-REF-42"],
            ],
        ]

        with patch("project.erp.providers._fetch_playwright_report_tables", return_value=tables) as fetch_mock:
            provider = PlaywrightERPRowProvider(
                base_url="https://erp.local",
                report_relative_url="/reports/rptDateWiseLCRegister",
                browser_channel="msedge",
            )
            rows = provider.lookup_rows(file_numbers=["P/26/0042"])

        self.assertEqual(len(rows["P/26/0042"]), 1)
        self.assertEqual(rows["P/26/0042"][0].buyer_name, "ANANTA GARMENTS LTD.\\DHAKA.")
        self.assertEqual(rows["P/26/0042"][0].folder_buyer_name, "ANANTA GARMENTS LTD")
        fetch_mock.assert_called_once()
        self.assertEqual(fetch_mock.call_args.kwargs["base_url"], "https://erp.local")
        self.assertEqual(fetch_mock.call_args.kwargs["report_relative_url"], "/reports/rptDateWiseLCRegister")

    def test_inspect_erp_rows_normalizes_and_deduplicates_requested_numbers(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            manifest_path = Path(temp_dir) / "erp.json"
            manifest_path.write_text(
                json.dumps(
                    [
                        {
                            "file_number": "P/26/42",
                            "lc_sc_number": "LC-0038",
                            "buyer_name": "Ananta Garments Ltd.",
                            "lc_sc_date": "2026-01-10",
                            "source_row_index": 4,
                        }
                    ]
                ),
                encoding="utf-8",
            )

            payload = inspect_erp_rows(
                provider=JsonManifestERPRowProvider(manifest_path),
                requested_file_numbers=["P/26/42", "P-26-0042"],
            )

        self.assertEqual(payload["canonical_file_numbers"], ["P/26/0042"])
        self.assertEqual(payload["match_count"], 1)
        self.assertEqual(payload["rows_by_file_number"]["P/26/0042"][0].source_row_index, 4)


if __name__ == "__main__":
    unittest.main()
