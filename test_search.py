#!/usr/bin/env python3
"""ชุดทดสอบครอบคลุมทุกกรณี error และการพิมพ์ค้นหาแบบยืดหยุ่นสำหรับ search.py"""

from __future__ import annotations

import json
import tempfile
import unittest
import urllib.error
from datetime import datetime, timedelta
from pathlib import Path

import search


SAMPLE_ITEMS = [
    {
        "title": "สำเนาสัญญา โครงการก่อสร้างถนนลาดยาง สายโคกแคถึงวัดหนองถ่านใต้ หมู่ที่ 6 ต.หนองบัว อ.บ้านหมอ จ.สระบุรี ….. (20 ก.ย. 67)",
        "pdf_url": "https://archive.saraburipao.go.th/2024/10/1244.pdf",
        "date": "20 ก.ย. 67",
        "period": "ก.ย. 67",
        "year_be": "2567",
        "source_url": "https://www.saraburipao.go.th/home/announce-09-2567",
    },
    {
        "title": "ประกาศผู้ชนะการเสนอราคา โครงการก่อสร้างถนนลาดยาง สายโคกแคถึงวัดหนองถ่านใต้ หมู่ที่ 6 ต.หนองบัว อ.บ้านหมอ จ.สระบุรี ด้วยวิธีประกวดราคาอิเล็กทรอนิกส์ (e-bidding) ….. (27 มิ.ย. 67)",
        "pdf_url": "https://archive.saraburipao.go.th/2024/07/826.pdf",
        "date": "27 มิ.ย. 67",
        "period": "มิ.ย. 67",
        "year_be": "2567",
        "source_url": "https://www.saraburipao.go.th/home/announce-06-2567",
    },
    {
        "title": "ยกเลิกประกาศ โครงการปรับปรุงถนน สาย สบ.ถ1–0012 บ้านหนองน้ำส้ม — บ้านโคกแค ตำบลกุ่มหัก อำเภอหนองแค จังหวัดสระบุรี (15 ต.ค. 67)",
        "pdf_url": "https://archive.saraburipao.go.th/2024/10/999.pdf",
        "date": "15 ต.ค. 67",
        "period": "ต.ค. 67",
        "year_be": "2567",
        "source_url": "https://www.saraburipao.go.th/home/announce-10-2567",
    },
    {
        "title": "สำเนาสัญญา โครงการติดตั้งเสาไฟถนน จำนวน ๑๐ โครงการ ของ อบจ.สระบุรี (17 ก.ค. 69)",
        "pdf_url": "https://w3.saraburipao.go.th/items/2026/07/10.pdf",
        "date": "17 ก.ค. 69",
        "period": "ก.ค. 69",
        "year_be": "2569",
        "source_url": "https://www.saraburipao.go.th/home/",
    },
    {
        "title": "ประกาศผลผู้ชนะการจัดซื้อจัดจ้างและสาระสำคัญของสัญญา งานบริการ รพ.สต.ชะอม (5 ม.ค. 68)",
        "pdf_url": "https://w3.saraburipao.go.th/items/2025/01/5.pdf",
        "date": "5 ม.ค. 68",
        "period": "ม.ค. 68",
        "year_be": "2568",
        "source_url": "https://www.saraburipao.go.th/home/announce-01-2568",
    },
]


class TestSearchUsability(unittest.TestCase):
    def test_empty_and_punctuation_queries(self) -> None:
        for q in ["", "   ", ",,,...", "---", "|", "||", '""']:
            res = search.search_items(SAMPLE_ITEMS, q)
            self.assertEqual(len(res), len(SAMPLE_ITEMS), f"Failed for empty-like query: {q!r}")

    def test_thai_and_arabic_digits(self) -> None:
        self.assertEqual(len(search.search_items(SAMPLE_ITEMS, "จำนวน 10 โครงการ")), 1)
        self.assertEqual(len(search.search_items(SAMPLE_ITEMS, "๒๕๖๗ โคกแค")), 3)
        self.assertEqual(len(search.search_items(SAMPLE_ITEMS, "หมู่ที่ ๖")), 2)

    def test_unicode_nfd_sara_am_and_zero_width(self) -> None:
        # สระอำแบบแยก (นิคหิต + สระอา) และ zero-width space + NBSP
        nfd_query = "ส\u0e4d\u0e32เนาสัญญา\u200b\xa0โคกแค"
        res = search.search_items(SAMPLE_ITEMS, nfd_query)
        self.assertEqual(len(res), 1)
        self.assertIn("1244.pdf", res[0]["pdf_url"])

    def test_thai_abbreviations(self) -> None:
        # พิมพ์ชื่อเต็มค้นหาคำย่อในหัวข้อได้
        self.assertEqual(len(search.search_items(SAMPLE_ITEMS, "ตำบลหนองบัว อำเภอบ้านหมอ จังหวัดสระบุรี")), 2)
        self.assertEqual(len(search.search_items(SAMPLE_ITEMS, "ม.6 หนองบัว")), 2)
        # พิมพ์คำย่อค้นหาชื่อเต็มในหัวข้อได้
        self.assertEqual(len(search.search_items(SAMPLE_ITEMS, "ต.กุ่มหัก อ.หนองแค จ.สระบุรี")), 1)
        self.assertEqual(len(search.search_items(SAMPLE_ITEMS, "องค์การบริหารส่วนจังหวัดสระบุรี")), 1)
        self.assertEqual(len(search.search_items(SAMPLE_ITEMS, "โรงพยาบาลส่งเสริมสุขภาพตำบลชะอม")), 1)
        # ต.ค. ต้องไม่ถูกแปลงเป็น ตำบลค.
        self.assertEqual(len(search.search_items(SAMPLE_ITEMS, "ต.ค. 67")), 1)

    def test_space_and_dash_forgiveness(self) -> None:
        # พิมพ์มีเว้นวรรค vs ไม่มีเว้นวรรค
        self.assertEqual(len(search.search_items(SAMPLE_ITEMS, "สายโคกแค ถึงวัดหนองถ่านใต้")), 2)
        self.assertEqual(len(search.search_items(SAMPLE_ITEMS, "สายโคกแคถึงวัดหนองถ่านใต้")), 2)
        # พิมพ์ขีดธรรมดาค้นหา en-dash / em-dash และช่องว่างต่างกันได้
        self.assertEqual(len(search.search_items(SAMPLE_ITEMS, "สบ.ถ1-0012")), 1)
        self.assertEqual(len(search.search_items(SAMPLE_ITEMS, "สบ.ถ 1 - 0012")), 1)

    def test_operators_and_or_exclude_quotes(self) -> None:
        # Exclude
        res_no_cancel = search.search_items(SAMPLE_ITEMS, "โคกแค -ยกเลิก")
        self.assertEqual(len(res_no_cancel), 2)
        # OR with | and OR keyword
        self.assertEqual(len(search.search_items(SAMPLE_ITEMS, "เสาไฟ | รพ.สต.")), 2)
        self.assertEqual(len(search.search_items(SAMPLE_ITEMS, "เสาไฟ OR รพ.สต.")), 2)
        # Quoted phrase + comma separator
        self.assertEqual(len(search.search_items(SAMPLE_ITEMS, '"สายโคกแค", หนองถ่านใต้')), 2)

    def test_regex_metacharacters_do_not_crash(self) -> None:
        for weird in ["(e-bidding)", ".*+?^${}[]|()", "[2567]", "\\test\\", "((("]:
            res = search.search_items(SAMPLE_ITEMS, weird)
            self.assertIsInstance(res, list)
        self.assertEqual(len(search.search_items(SAMPLE_ITEMS, "(e-bidding)")), 1)

    def test_search_by_year_and_period_in_query(self) -> None:
        self.assertEqual(len(search.search_items(SAMPLE_ITEMS, "สำเนาสัญญา 2567")), 1)
        self.assertEqual(len(search.search_items(SAMPLE_ITEMS, "ก.ย. 67")), 1)


class TestErrorResilience(unittest.TestCase):
    def test_malformed_items_and_filters(self) -> None:
        dirty = [
            None,
            "not a dict",
            {},
            {"title": None, "pdf_url": "x.pdf"},
            {"title": "ไม่มีลิงก์", "pdf_url": ""},
            {"title": "ปกติ", "pdf_url": "https://example.com/a.pdf", "year_be": None, "period": None, "date": None},
        ]
        res = search.search_items(dirty, "ปกติ")
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["title"], "ปกติ")
        self.assertEqual(search.search_items("not a list"), [])

    def test_corrupt_and_missing_cache_auto_rebuild(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "cache.json"
            cache_path.write_text("{corrupt json!!!", encoding="utf-8")
            self.assertIsNone(search.read_cache_safe(cache_path))

            fake_home = (
                '<div id="execphp-2"><h3>ข่าวจัดซื้อจัดจ้าง</h3>'
                '<div id="m-12-2026" class="mytabcontent">'
                '<a href="/items/1.pdf">สำเนาสัญญา ทดสอบ (1 ธ.ค. 69)</a>'
                '</div><div id="m-more"></div></div>'
                '<div id="custom_html-40"></div>'
            )
            data, warn = search.load_index(
                refresh=False,
                cache_path=cache_path,
                fetcher=lambda _u: fake_home,
                verbose=False,
            )
            self.assertIsNone(warn)
            self.assertEqual(data["total"], 1)
            self.assertTrue(cache_path.exists())

    def test_auto_refresh_staleness_and_offline_fallback(self) -> None:
        now = datetime(2026, 12, 9, 10, 0, 0)
        fresh = {"updated_at": (now - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S"), "items": SAMPLE_ITEMS}
        stale = {"updated_at": (now - timedelta(hours=13)).strftime("%Y-%m-%d %H:%M:%S"), "items": SAMPLE_ITEMS}
        broken_dt = {"updated_at": "bad-date", "items": SAMPLE_ITEMS}

        self.assertFalse(search.is_cache_stale(fresh, max_age_hours=12, now=now))
        self.assertTrue(search.is_cache_stale(stale, max_age_hours=12, now=now))
        self.assertTrue(search.is_cache_stale(broken_dt, max_age_hours=12, now=now))
        self.assertFalse(search.is_cache_stale(stale, max_age_hours=-1, now=now))

        # ถ้าเน็ตล่มระหว่าง auto-refresh ต้องคืนแคชเดิมพร้อม warning ไม่ล่ม
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "cache.json"
            old_data = {
                "updated_at": "2020-01-01 00:00:00",
                "total": len(SAMPLE_ITEMS),
                "items": SAMPLE_ITEMS,
            }
            search.save_cache_atomic(old_data, cache_path)

            def failing_fetch(_url: str) -> str:
                raise urllib.error.URLError("offline")

            data, warn = search.load_index(
                refresh=False,
                max_age_hours=12,
                cache_path=cache_path,
                fetcher=failing_fetch,
                verbose=False,
            )
            self.assertIsNotNone(warn)
            self.assertEqual(data["total"], len(SAMPLE_ITEMS))

    def test_partial_archive_404_and_500_resilience(self) -> None:
        home_html = (
            '<div id="execphp-2"><h3>ข่าวจัดซื้อจัดจ้าง</h3>'
            '<div id="m-12-2026" class="mytabcontent">'
            '<a href="https://example.com/home.PDF?v=1"><b>ประกาศ</b> &amp; สัญญา ทดสอบ (1 ธ.ค. 69)</a>'
            '<a href="https://example.com/empty.pdf">   </a>'
            '</div>'
            '<div id="m-more">'
            '<a href="https://www.saraburipao.go.th/home/announce-09-2567">ก.ย. 67</a>'
            '<a href="https://www.saraburipao.go.th/home/announce-08-2567">ส.ค. 67</a>'
            '<a href="https://www.saraburipao.go.th/home/announce-07-2567">ก.ค. 67</a>'
            '</div></div><div id="custom_html-40"></div>'
        )
        ok_archive = (
            '<div class="entry-content">'
            '<a href="/files/ok.pdf">สำเนาสัญญา ย้อนหลัง (20 ก.ย. 67)</a>'
            '<a href="/files/ok.pdf">สำเนาสัญญา ย้อนหลัง (20 ก.ย. 67)</a>'
            '</div><!-- end -->'
        )

        def fake_fetch(url: str) -> str:
            if url == search.HOME_URL:
                return home_html
            if url == search.ARCHIVE_ALL_URL:
                return '<div class="entry-content"></div>'
            if "announce-09-2567" in url:
                return ok_archive
            if "announce-08-2567" in url:
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)  # type: ignore[arg-type]
            raise TimeoutError("simulated timeout")

        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "cache.json"
            data = search.build_index(verbose=False, fetcher=fake_fetch, cache_path=cache_path)
            self.assertEqual(data["total"], 2)
            self.assertEqual(len(data["warnings"]), 1)  # เฉพาะ timeout, 404 ไม่นับเป็น error กวนใจ
            self.assertEqual(data["items"][0]["title"], "ประกาศ & สัญญา ทดสอบ (1 ธ.ค. 69)")

    def test_empty_scrape_does_not_overwrite_valid_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "cache.json"
            search.save_cache_atomic(
                {"updated_at": "2020-01-01 00:00:00", "total": 1, "items": SAMPLE_ITEMS[:1]},
                cache_path,
            )
            data, warn = search.load_index(
                refresh=True,
                cache_path=cache_path,
                fetcher=lambda _u: "<html><body>empty page</body></html>",
                verbose=False,
            )
            self.assertIsNotNone(warn)
            self.assertEqual(data["total"], 1)

    def test_real_cache_search(self) -> None:
        real_cache = Path(__file__).parent / "cache.json"
        if not real_cache.exists():
            self.skipTest("cache.json not present")
        data = search.read_cache_safe(real_cache)
        self.assertIsNotNone(data)
        assert data is not None
        res = search.search_items(data["items"], "โคกแค หนองถ่านใต้", doc_type="สำเนาสัญญา", year_be="2567")
        self.assertEqual(len(res), 1)
        self.assertIn("1244.pdf", res[0]["pdf_url"])
        # ค้นหาด้วยเลขไทย + ชื่อตำบลเต็ม
        res2 = search.search_items(data["items"], "ตำบลหนองบัว โคกแค ๒๕๖๗", doc_type="สำเนาสัญญา")
        self.assertGreaterEqual(len(res2), 1)


class TestWebServer(unittest.TestCase):
    def test_web_api_endpoints_and_auto_refresh(self) -> None:
        import http.server
        import threading
        import time
        import urllib.parse
        import urllib.request

        fake_home = (
            '<div id="execphp-2"><h3>ข่าวจัดซื้อจัดจ้าง</h3>'
            '<div id="m-01-2027" class="mytabcontent">'
            '<a href="https://example.com/2.pdf">ประกาศปีหน้า (5 ม.ค. 70)</a>'
            '</div>'
            '<div id="m-12-2026" class="mytabcontent">'
            '<a href="https://example.com/1.pdf">สำเนาสัญญา สายโคกแคถึงวัดหนองถ่านใต้ (20 ก.ย. 67)</a>'
            '</div><div id="m-more"></div></div>'
            '<div id="custom_html-40"></div>'
        )
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "cache.json"
            # ไม่มีแคชอยู่เลย -> เปิดเว็บต้องอัปเดตอัตโนมัติในพื้นหลังทันที
            handler_cls, _state = search.create_web_app(
                max_age_hours=12,
                cache_path=cache_path,
                fetcher=lambda _u: fake_home,
            )
            srv = http.server.HTTPServer(("127.0.0.1", 0), handler_cls)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{port}"
                # รอให้ background refresh เสร็จ (สูงสุด 2 วินาที)
                for _ in range(20):
                    with urllib.request.urlopen(f"{base}/api/status") as resp:
                        st = json.loads(resp.read().decode("utf-8"))
                    if not st["refreshing"] and st["total"] == 2:
                        break
                    time.sleep(0.05)
                self.assertEqual(st["total"], 2)

                # ทดสอบหน้าแรก HTML
                with urllib.request.urlopen(f"{base}/") as resp:
                    html = resp.read().decode("utf-8")
                    self.assertEqual(resp.status, 200)
                    self.assertIn("ค้นหาข่าวจัดซื้อจัดจ้าง", html)

                # ทดสอบค้นหาคำไทย + ปี 2570 ใน dropdown
                q = urllib.parse.quote("โคกแค หนองถ่านใต้")
                with urllib.request.urlopen(f"{base}/api/search?q={q}") as resp:
                    res = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(res["matches"], 1)
                    self.assertEqual(res["years"], ["2570", "2569"])

                weird_q = urllib.parse.quote("<script>alert(1)</script> (.*?) [")
                with urllib.request.urlopen(f"{base}/api/search?q={weird_q}") as resp:
                    res = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(res["matches"], 0)

                # ทดสอบ POST /api/refresh
                req = urllib.request.Request(f"{base}/api/refresh", data=b"", method="POST")
                with urllib.request.urlopen(req) as resp:
                    res = json.loads(resp.read().decode("utf-8"))
                    self.assertTrue(res["ok"])

                # ทดสอบความปลอดภัย /api/download (ต้องปฏิเสธโดเมนภายนอก)
                self.assertTrue(search.is_allowed_pdf_url("https://archive.saraburipao.go.th/2024/10/1244.pdf"))
                self.assertFalse(search.is_allowed_pdf_url("https://evil.example.com/x.pdf"))
                self.assertFalse(search.is_allowed_pdf_url("http://127.0.0.1:8765/cache.json"))
                self.assertEqual(
                    search.sanitize_pdf_filename('สำเนาสัญญา: ทดสอบ/1', "https://archive.saraburipao.go.th/1.pdf"),
                    "สำเนาสัญญา ทดสอบ 1.pdf",
                )
                bad_dl = urllib.parse.quote("https://evil.example.com/a.pdf")
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f"{base}/api/download?url={bad_dl}")
                self.assertEqual(ctx.exception.code, 400)
                ctx.exception.close()
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
