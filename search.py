#!/usr/bin/env python3
"""
เครื่องมือค้นหาข่าวจัดซื้อจัดจ้างและสัญญา อบจ.สระบุรี (saraburipao.go.th)
พัฒนาโดย: นายมานิตย์ ชูศรีจันทร์ ตำแหน่ง วิศวกรโยธาชำนาญการ
หน่วยงาน: สำนักช่าง องค์การบริหารส่วนจังหวัดสระบุรี
ติดต่อ: โทร. 0969797458 | LINE (เพิ่มเพื่อนด้วยเบอร์): 0840107035

- อัปเดตข้อมูลอัตโนมัติเมื่อเปิดโปรแกรม (หากแคชเก่าเกินกำหนด หรือยังไม่มีแคช)
- รองรับการพิมพ์ค้นหาแบบยืดหยุ่น (เลขไทย/อารบิก, ช่องว่าง, ตัวย่อ ต./อ./จ./ม., OR ด้วย |, ตัดคำด้วย -)
- ใช้งานได้ทั้งแบบ Command Line (CLI) และหน้าเว็บเบราว์เซอร์ (--web)
"""

from __future__ import annotations

import argparse
import concurrent.futures
import html as html_lib
import http.server
import json
import os
import re
import socketserver
import sys
import threading
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

HOME_URL = "https://www.saraburipao.go.th/home/"
ARCHIVE_ALL_URL = "https://www.saraburipao.go.th/home/news-archive"
CACHE_FILE = Path(__file__).parent / "cache.json"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) SaraburiPAO-Search/2.0"
DEFAULT_MAX_AGE_HOURS = 12.0
TH_TZ = timezone(timedelta(hours=7))

THAI_DIGITS = str.maketrans("๐๑๒๓๔๕๖๗๘๙", "0123456789")
DASH_CHARS = str.maketrans({"–": "-", "—": "-", "−": "-", "‐": "-", "‑": "-"})
ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff\u00ad\xa0]")
WHITESPACE_RE = re.compile(r"\s+")

THAI_MONTHS = {
    "01": "ม.ค.", "02": "ก.พ.", "03": "มี.ค.", "04": "เม.ย.",
    "05": "พ.ค.", "06": "มิ.ย.", "07": "ก.ค.", "08": "ส.ค.",
    "09": "ก.ย.", "10": "ต.ค.", "11": "พ.ย.", "12": "ธ.ค.",
}

# แผนที่คำย่อไทยที่ใช้บ่อยในชื่อโครงการจัดซื้อจัดจ้าง
ABBREV_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?:^|(?<=[\s(/]))ต\.\s*(?!ค\.)"), "ตำบล"),
    (re.compile(r"(?:^|(?<=[\s(/]))อ\.\s*"), "อำเภอ"),
    (re.compile(r"(?:^|(?<=[\s(/]))จ\.\s*"), "จังหวัด"),
    (re.compile(r"(?:^|(?<=[\s(/]))หมู่ที่\s*(\d+)"), r"หมู่ที่ \1"),
    (re.compile(r"(?:^|(?<=[\s(/]))หมู่\s*(\d+)"), r"หมู่ที่ \1"),
    (re.compile(r"(?:^|(?<=[\s(/]))ม\.(?!ค\.|ย\.)\s*(\d+)"), r"หมู่ที่ \1"),
    (re.compile(r"อบจ\."), "องค์การบริหารส่วนจังหวัด"),
    (re.compile(r"รพ\.?\s*สต\."), "โรงพยาบาลส่งเสริมสุขภาพตำบล"),
]

_refresh_lock = threading.Lock()


def normalize_text(text: Any) -> str:
    """ปรับมาตรฐานข้อความภาษาไทย/ตัวเลข/เครื่องหมาย ให้ค้นหาง่ายและไม่พลาดเพราะอักขระซ่อน"""
    if not isinstance(text, str):
        text = "" if text is None else str(text)
    s = ZERO_WIDTH_RE.sub(" ", text)
    s = unicodedata.normalize("NFC", s)
    # แก้กรณีสระอำแบบ NFD (นิคหิต + สระอา) ให้เป็น ำ ตัวเดียวกันเสมอ
    s = s.replace("\u0e4d\u0e32", "\u0e33")
    s = s.translate(THAI_DIGITS)
    s = s.translate(DASH_CHARS)
    s = WHITESPACE_RE.sub(" ", s).strip()
    return s


def expand_thai_abbrev(text: str) -> str:
    """ขยายคำย่อภาษาไทยให้เป็นรูปแบบกลางสำหรับการจับคู่คำค้น"""
    s = normalize_text(text).lower()
    for pat, repl in ABBREV_PATTERNS:
        s = pat.sub(repl, s)
    return WHITESPACE_RE.sub(" ", s).strip()


def make_searchable_forms(text: str) -> tuple[str, str]:
    """คืนค่า (ข้อความขยายคำย่อ, ข้อความขยายคำย่อแบบตัดช่องว่าง/ขีด) เพื่อรองรับการพิมพ์ติดกันหรือเว้นวรรคต่างกัน"""
    expanded = expand_thai_abbrev(text)
    compact = re.sub(r"[\s\-_./,()]+", "", expanded)
    return expanded, compact


def clean_display_text(text: Any) -> str:
    """ทำความสะอาดข้อความสำหรับแสดงผลและทำ Text Fragment โดยคงเลขไทยและขีดเดิมของเว็บไว้"""
    if not isinstance(text, str):
        text = "" if text is None else str(text)
    s = ZERO_WIDTH_RE.sub(" ", text)
    s = unicodedata.normalize("NFC", s).replace("\u0e4d\u0e32", "\u0e33")
    return WHITESPACE_RE.sub(" ", s).strip()


def clean_html_text(raw: str) -> str:
    text = re.sub(r"<[^>]+>", " ", raw)
    text = html_lib.unescape(text)
    return clean_display_text(text)


def fetch_html(url: str, timeout: int = 20) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def extract_pdf_links(
    chunk: str,
    source_url: str,
    period_label: str,
    year_be: str,
) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    seen: set[str] = set()
    for href, inner in re.findall(
        r'<a[^>]+href=["\']([^"\']+\.pdf(?:\?[^"\']*)?)["\'][^>]*>(.*?)</a>',
        chunk,
        flags=re.S | re.I,
    ):
        title = clean_html_text(inner)
        if not title:
            continue
        url = urllib.parse.urljoin(source_url, href.strip())
        key = f"{url}|{title}"
        if key in seen:
            continue
        seen.add(key)

        date_match = re.search(r"\(([^()]+)\)\s*$", title)
        date_str = date_match.group(1).strip() if date_match else ""
        items.append({
            "title": title,
            "pdf_url": url,
            "date": date_str,
            "period": period_label,
            "year_be": year_be,
            "source_url": source_url,
        })
    return items


def parse_archive_links(chunk: str, base_url: str) -> list[tuple[str, str, str]]:
    archive_pages: list[tuple[str, str, str]] = []
    seen_urls: set[str] = set()
    for href, _inner in re.findall(
        r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
        chunk,
        flags=re.S | re.I,
    ):
        url = urllib.parse.urljoin(base_url, href.strip())
        if url in seen_urls:
            continue
        if "news?ym=" in url:
            m = re.search(r"ym=(\d{4})-(\d{2})", url)
            if m:
                year_be = str(int(m.group(1)) + 543)
                month = m.group(2)
                period = f"{THAI_MONTHS.get(month, month)} {year_be[2:]}"
                seen_urls.add(url)
                archive_pages.append((url, period, year_be))
        elif "announce-" in url:
            m = re.search(r"announce-(\d{2})-(\d{4})", url)
            if m:
                month, year_be = m.group(1), m.group(2)
                period = f"{THAI_MONTHS.get(month, month)} {year_be[2:]}"
                seen_urls.add(url)
                archive_pages.append((url, period, year_be))
    return archive_pages


def parse_home_widget(home_html: str) -> tuple[list[dict[str, str]], list[tuple[str, str, str]]]:
    """คืนค่า (รายการจากแท็บหน้าแรก 6 เดือนล่าสุด, รายการ URL คลังข่าวย้อนหลัง)"""
    start = home_html.find('id="execphp-2"')
    if start == -1:
        start = home_html.find("ข่าวจัดซื้อจัดจ้าง</h3>")
    end = home_html.find('id="custom_html-40"', start) if start != -1 else -1
    widget = home_html[start:end] if start != -1 and end != -1 else home_html

    items: list[dict[str, str]] = []
    for month, year_ce, body in re.findall(
        r'<div\s+id="m-(\d{2})-(\d{4})"\s+class="mytabcontent"[^>]*>(.*?)</div>\s*(?=<div\s+id="m-|<script)',
        widget,
        flags=re.S,
    ):
        year_be = str(int(year_ce) + 543)
        period = f"{THAI_MONTHS.get(month, month)} {year_be[2:]}"
        month_url = f"{HOME_URL}news?ym={year_ce}-{month}"
        items.extend(extract_pdf_links(body, month_url, period, year_be))

    more_match = re.search(r'<div\s+id="m-more"[^>]*>(.*?)</div>\s*</div>', widget, flags=re.S)
    more_chunk = more_match.group(1) if more_match else widget
    archive_pages = parse_archive_links(more_chunk, HOME_URL)
    return items, archive_pages


def extract_entry_content(page_html: str) -> str:
    m = re.search(
        r'<div[^>]+class="[^"]*entry-content[^"]*"[^>]*>(.*?)</div>\s*(?:<!--|<div[^>]+class="[^"]*post-|<footer)',
        page_html,
        flags=re.S,
    )
    return m.group(1) if m else page_html


def fetch_archive_page(
    args: tuple[str, str, str],
    fetcher: Callable[[str], str] = fetch_html,
) -> tuple[list[dict[str, str]], str | None]:
    url, period, year_be = args
    try:
        page_html = fetcher(url)
        chunk = extract_entry_content(page_html)
        return extract_pdf_links(chunk, url, period, year_be), None
    except urllib.error.HTTPError as exc:
        code = exc.code
        exc.close()
        if code == 404:
            return [], None
        return [], f"{url}: HTTP {code}"
    except Exception as exc:
        return [], f"{url}: {exc}"


def build_index(
    verbose: bool = True,
    include_old_archive: bool = True,
    fetcher: Callable[[str], str] = fetch_html,
    cache_path: Path = CACHE_FILE,
) -> dict[str, Any]:
    with _refresh_lock:
        if verbose:
            print("กำลังดึงข้อมูลหน้าแรก saraburipao.go.th ...")
        home_html = fetcher(HOME_URL)
        items, archive_pages = parse_home_widget(home_html)

        if include_old_archive:
            try:
                old_html = fetcher(ARCHIVE_ALL_URL)
                old_pages = parse_archive_links(extract_entry_content(old_html), ARCHIVE_ALL_URL)
                existing_urls = {u for u, _, _ in archive_pages}
                for entry in old_pages:
                    if entry[0] not in existing_urls:
                        archive_pages.append(entry)
                        existing_urls.add(entry[0])
            except Exception as exc:
                if verbose:
                    print(f"[warn] ดึงรายการคลังปีเก่าไม่สำเร็จ: {exc}", file=sys.stderr)

        if verbose:
            print(f"พบข้อมูลหน้าแรก {len(items)} รายการ และคลังย้อนหลัง {len(archive_pages)} เดือน — กำลังโหลด...")

        errors: list[str] = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
            for page_items, err in pool.map(lambda a: fetch_archive_page(a, fetcher), archive_pages):
                items.extend(page_items)
                if err:
                    errors.append(err)

        deduped: list[dict[str, str]] = []
        seen: set[str] = set()
        for it in items:
            k = f"{it['pdf_url']}|{it['title']}"
            if k not in seen:
                seen.add(k)
                deduped.append(it)

        if not deduped:
            raise RuntimeError("ไม่พบรายการข่าวจัดซื้อจัดจ้างจากเว็บไซต์ (โครงสร้างหน้าเว็บอาจเปลี่ยนแปลง)")

        data: dict[str, Any] = {
            "updated_at": datetime.now(TH_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "total": len(deduped),
            "warnings": errors[:10],
            "items": deduped,
        }
        save_cache_atomic(data, cache_path)
        if verbose:
            print(f"บันทึกดัชนีเรียบร้อย: {len(deduped)} รายการ -> {cache_path}")
            if errors:
                print(f"[warn] มีบางเดือนที่โหลดไม่สำเร็จ ({len(errors)} รายการ)", file=sys.stderr)
        return data


def save_cache_atomic(data: dict[str, Any], cache_path: Path = CACHE_FILE) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = cache_path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_path, cache_path)


def read_cache_safe(cache_path: Path = CACHE_FILE) -> dict[str, Any] | None:
    if not cache_path.exists():
        return None
    try:
        raw = cache_path.read_text(encoding="utf-8")
        data = json.loads(raw)
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            return None
        # ทำความสะอาดโครงสร้างเบื้องต้นป้องกันฟิลด์ขาดหาย
        valid_items = []
        for it in data["items"]:
            if isinstance(it, dict) and it.get("title") and it.get("pdf_url"):
                valid_items.append({
                    "title": clean_display_text(it.get("title", "")),
                    "pdf_url": str(it.get("pdf_url", "")),
                    "date": normalize_text(it.get("date", "")),
                    "period": normalize_text(it.get("period", "")),
                    "year_be": normalize_text(it.get("year_be", "")),
                    "source_url": str(it.get("source_url", "")),
                })
        if not valid_items:
            return None
        data["items"] = valid_items
        data["total"] = len(valid_items)
        data.setdefault("updated_at", "")
        return data
    except Exception:
        return None


def is_cache_stale(
    data: dict[str, Any] | None,
    max_age_hours: float = DEFAULT_MAX_AGE_HOURS,
    now: datetime | None = None,
) -> bool:
    if data is None:
        return True
    if max_age_hours < 0:
        return False
    if max_age_hours == 0:
        return True
    updated_str = str(data.get("updated_at", "")).strip()
    if not updated_str:
        return True
    try:
        updated_dt = datetime.strptime(updated_str, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return True
    current_dt = now or datetime.now(TH_TZ).replace(tzinfo=None)
    if current_dt.tzinfo is not None:
        current_dt = current_dt.astimezone(TH_TZ).replace(tzinfo=None)
    return (current_dt - updated_dt) >= timedelta(hours=max_age_hours)


def load_index(
    refresh: bool = False,
    max_age_hours: float = DEFAULT_MAX_AGE_HOURS,
    include_old_archive: bool = True,
    verbose: bool = True,
    cache_path: Path = CACHE_FILE,
    fetcher: Callable[[str], str] = fetch_html,
) -> tuple[dict[str, Any], str | None]:
    """
    โหลดดัชนี พร้อมอัปเดตอัตโนมัติถ้าแคชหาย เสีย หรือเก่าเกินกำหนด
    คืนค่า (data, warning_message) — หากเน็ตล่มขณะอัปเดต จะคืนแคชเดิมพร้อม warning แทนการล่ม
    """
    cached = read_cache_safe(cache_path)
    need_refresh = refresh or is_cache_stale(cached, max_age_hours=max_age_hours)

    if not need_refresh and cached is not None:
        return cached, None

    try:
        fresh = build_index(
            verbose=verbose,
            include_old_archive=include_old_archive,
            fetcher=fetcher,
            cache_path=cache_path,
        )
        return fresh, None
    except Exception as exc:
        if cached is not None:
            warn = f"อัปเดตข้อมูลล่าสุดไม่สำเร็จ ({exc}) — ใช้ข้อมูลแคชเดิมแทน"
            if verbose:
                print(f"[warn] {warn}", file=sys.stderr)
            return cached, warn
        raise


def _tokenize_group(group_str: str) -> tuple[list[str], list[str]]:
    """แยกกลุ่มคำค้นเป็น (คำที่ต้องมี, คำที่ห้ามมี) โดยรองรับ \"วลี\" และเครื่องหมาย ,"""
    include_terms: list[str] = []
    exclude_terms: list[str] = []

    # แยกข้อความในเครื่องหมายคำพูดออกก่อน เพื่อรักษาคำค้นที่เป็นวลี
    pattern = re.compile(r'(-?"[^"]+"|\S+)')
    for raw_tok in pattern.findall(group_str):
        tok = raw_tok.strip(",; ")
        if not tok:
            continue
        is_exclude = False
        if tok.startswith("-") and len(tok) > 1:
            is_exclude = True
            tok = tok[1:]
        tok = tok.strip('"').strip(",; ")
        if not tok or set(tok) <= set("-.,;/()[]{}*+?^$|\\"):
            continue
        if is_exclude:
            exclude_terms.append(tok)
        else:
            include_terms.append(tok)
    return include_terms, exclude_terms


def parse_query(query: str) -> list[tuple[list[str], list[str]]]:
    """
    แปลงคำค้นหาเป็น OR-groups ของ (include_terms, exclude_terms)
    ตัวอย่าง: 'โคกแค หนองถ่านใต้ -ยกเลิก | หนองน้ำส้ม'
    """
    norm = normalize_text(query)
    if not norm:
        return []
    # รองรับทั้ง | และคำว่า OR (ที่มีช่องว่างล้อมรอบ)
    raw_groups = re.split(r"\s*\|\s*|\s+OR\s+", norm)
    groups: list[tuple[list[str], list[str]]] = []
    for g in raw_groups:
        inc, exc = _tokenize_group(g)
        if inc or exc:
            groups.append((inc, exc))
    return groups


def _term_in_forms(term: str, expanded_blob: str, compact_blob: str) -> bool:
    t_exp, t_cmp = make_searchable_forms(term)
    if not t_exp and not t_cmp:
        return True
    if t_exp and t_exp in expanded_blob:
        return True
    if t_cmp and t_cmp in compact_blob:
        return True
    return False


def search_items(
    items: list[dict[str, Any]],
    query: str = "",
    doc_type: str = "",
    year_be: str = "",
) -> list[dict[str, str]]:
    if not isinstance(items, list):
        return []

    dt_raw = normalize_text(doc_type).lower()
    if dt_raw in ("ทั้งหมด", "all", "ทุกประเภทเอกสาร"):
        dt_raw = ""
    dt_exp, dt_cmp = make_searchable_forms(dt_raw) if dt_raw else ("", "")

    yr_raw = normalize_text(year_be)
    if yr_raw in ("ทั้งหมด", "all", "ทุกปี"):
        yr_raw = ""

    or_groups = parse_query(query)
    results: list[dict[str, str]] = []

    for raw_it in items:
        if not isinstance(raw_it, dict):
            continue
        title = clean_display_text(raw_it.get("title", ""))
        pdf_url = str(raw_it.get("pdf_url", "") or "").strip()
        if not title or not pdf_url:
            continue
        item_year = normalize_text(raw_it.get("year_be", ""))
        item_period = normalize_text(raw_it.get("period", ""))
        item_date = normalize_text(raw_it.get("date", ""))

        if yr_raw and item_year != yr_raw:
            continue

        title_exp, title_cmp = make_searchable_forms(title)
        if dt_exp and (dt_exp not in title_exp and (not dt_cmp or dt_cmp not in title_cmp)):
            continue

        if or_groups:
            blob_text = f"{title} {item_year} {item_period} {item_date}"
            blob_exp, blob_cmp = make_searchable_forms(blob_text)

            matched_any_group = False
            for inc_terms, exc_terms in or_groups:
                if inc_terms and not all(_term_in_forms(t, blob_exp, blob_cmp) for t in inc_terms):
                    continue
                if exc_terms and any(_term_in_forms(t, blob_exp, blob_cmp) for t in exc_terms):
                    continue
                matched_any_group = True
                break
            if not matched_any_group:
                continue

        results.append({
            "title": title,
            "pdf_url": pdf_url,
            "date": item_date,
            "period": item_period,
            "year_be": item_year,
            "source_url": str(raw_it.get("source_url", "") or ""),
        })
    return results


HTML_PAGE = """<!doctype html>
<html lang="th">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ค้นหาข่าวจัดซื้อจัดจ้าง อบจ.สระบุรี</title>
<style>
  :root {
    --bg:#0b1120; --card:#131c31; --input:#0f172a; --pri:#3b82f6; --pri-h:#2563eb;
    --txt:#f1f5f9; --mut:#94a3b8; --bd:#26334d; --chip-bg:#1e293b; --chip-txt:#cbd5e1;
    --badge-bg:#1e3a5f; --badge-txt:#93c5fd; --yr-bg:#1e293b; --yr-txt:#cbd5e1;
    --mark-bg:#f59e0b; --mark-txt:#0f172a; --code-bg:#1e293b;
  }
  html[data-theme="light"] {
    --bg:#f5f7fb; --card:#ffffff; --input:#ffffff; --pri:#1d4ed8; --pri-h:#1e40af;
    --txt:#1e293b; --mut:#64748b; --bd:#e2e8f0; --chip-bg:#f1f5f9; --chip-txt:#334155;
    --badge-bg:#eff6ff; --badge-txt:#1d4ed8; --yr-bg:#f1f5f9; --yr-txt:#475569;
    --mark-bg:#fef08a; --mark-txt:#1e293b; --code-bg:#f1f5f9;
  }
  * { box-sizing:border-box; }
  body { margin:0; font-family:'Sarabun','Segoe UI',sans-serif; background:var(--bg); color:var(--txt); transition:background .15s, color .15s; }
  .wrap { max-width:1080px; margin:22px auto; padding:0 16px; }
  .header { display:flex; justify-content:space-between; align-items:flex-start; gap:16px; margin-bottom:14px; }
  .header-info { flex:1 1 0; min-width:0; }
  .header-actions { display:flex; gap:8px; align-items:center; flex-shrink:0; }
  @media (max-width:720px){ .header { flex-wrap:wrap; } .header-actions { width:100%; justify-content:flex-end; } }
  h1 { margin:0; font-size:22px; }
  .meta { font-size:13px; color:var(--mut); margin-top:2px; }
  .status-pill { display:inline-block; margin-left:8px; padding:2px 8px; border-radius:999px; font-size:12px; background:#78350f; color:#fde68a; }
  html[data-theme="light"] .status-pill { background:#fef3c7; color:#92400e; }
  .warn-banner { background:#450a0a; border:1px solid #991b1b; color:#fecaca; padding:8px 12px; border-radius:8px; margin-bottom:12px; font-size:13px; display:none; }
  html[data-theme="light"] .warn-banner { background:#fef2f2; border-color:#fecaca; color:#991b1b; }
  .panel { background:var(--card); border:1px solid var(--bd); border-radius:12px; padding:16px; box-shadow:0 2px 8px rgba(0,0,0,.18); }
  .controls { display:grid; grid-template-columns:1fr 195px 120px auto; gap:10px; }
  @media (max-width:760px){ .controls { grid-template-columns:1fr; } }
  .search-box { position:relative; display:flex; align-items:center; }
  .search-box input { width:100%; padding-right:34px; }
  .clear-btn { position:absolute; right:8px; background:transparent; border:none; color:var(--mut); cursor:pointer; font-size:16px; padding:4px 6px; display:none; }
  .clear-btn:hover { color:var(--txt); background:transparent; }
  input, select, button { font:inherit; padding:10px 12px; border-radius:8px; border:1px solid var(--bd); background:var(--input); color:var(--txt); }
  input::placeholder { color:var(--mut); }
  input:focus, select:focus { outline:2px solid var(--pri); border-color:var(--pri); }
  button.pri { background:var(--pri); color:#fff; border:none; cursor:pointer; font-weight:600; }
  button.pri:hover { background:var(--pri-h); }
  button.sec { background:var(--chip-bg); color:var(--txt); border:1px solid var(--bd); cursor:pointer; font-weight:600; }
  button.sec:hover { border-color:var(--pri); }
  .chips { display:flex; flex-wrap:wrap; gap:6px; margin-top:10px; align-items:center; }
  .chip-label { font-size:12px; color:var(--mut); margin-right:2px; }
  .chip { font-size:12px; padding:4px 10px; border-radius:999px; background:var(--chip-bg); color:var(--chip-txt); border:1px solid var(--bd); cursor:pointer; }
  .chip:hover { border-color:var(--pri); color:var(--pri); }
  .tips { font-size:12px; color:var(--mut); margin-top:8px; line-height:1.5; }
  .tips code { background:var(--code-bg); padding:1px 5px; border-radius:4px; }
  .stats { margin:12px 0; font-size:14px; color:var(--mut); display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px; }
  .list { display:flex; flex-direction:column; gap:8px; }
  .item { background:var(--card); border:1px solid var(--bd); border-radius:10px; padding:12px 14px; display:flex; justify-content:space-between; align-items:center; gap:12px; }
  @media (max-width:760px){ .item { flex-direction:column; align-items:stretch; } .actions { justify-content:flex-end; flex-wrap:wrap; } }
  .item:hover { border-color:var(--pri); }
  .title { font-size:15px; line-height:1.5; }
  .badges { display:flex; gap:6px; margin-top:6px; flex-wrap:wrap; align-items:center; }
  .badge { font-size:12px; padding:2px 8px; border-radius:999px; background:var(--badge-bg); color:var(--badge-txt); }
  .badge.yr { background:var(--yr-bg); color:var(--yr-txt); }
  .actions { display:flex; gap:6px; flex-shrink:0; align-items:center; }
  .btn-pdf { white-space:nowrap; text-decoration:none; background:#dc2626; color:#fff; padding:8px 12px; border-radius:8px; font-size:13px; font-weight:600; }
  .btn-pdf:hover { background:#b91c1c; }
  .btn-copy, .btn-src { white-space:nowrap; text-decoration:none; background:var(--chip-bg); color:var(--txt); border:1px solid var(--bd); padding:8px 10px; border-radius:8px; font-size:13px; cursor:pointer; font-weight:600; }
  .btn-copy:hover, .btn-src:hover { border-color:var(--pri); color:var(--pri); }
  .empty { text-align:center; padding:36px 16px; color:var(--mut); background:var(--card); border:1px dashed var(--bd); border-radius:10px; }
  .dev-sub { font-size:12px; color:var(--mut); margin-top:4px; line-height:1.5; }
  .dev-sub a { color:var(--pri); text-decoration:none; }
  .dev-sub a:hover { text-decoration:underline; }
  .footer { margin-top:24px; padding-top:14px; border-top:1px solid var(--bd); font-size:12px; color:var(--mut); line-height:1.6; display:flex; flex-wrap:wrap; justify-content:space-between; gap:8px; }
  mark { background:var(--mark-bg); color:var(--mark-txt); padding:0 3px; border-radius:3px; font-weight:600; }
</style>
</head>
<body>
<div class="wrap">
  <div class="header">
    <div class="header-info">
      <h1>ค้นหาข่าวจัดซื้อจัดจ้างและสัญญา อบจ.สระบุรี</h1>
      <div class="dev-sub">
        สำนักช่าง องค์การบริหารส่วนจังหวัดสระบุรี · ผู้พัฒนา: นายมานิตย์ ชูศรีจันทร์ (วิศวกรโยธาชำนาญการ)<br>
        แจ้งปัญหาการใช้งาน โทร. <a href="tel:0969797458">0969797458</a>
        · LINE (เพิ่มเพื่อนด้วยเบอร์): <strong>0840107035</strong>
      </div>
      <div class="meta">
        <span id="meta">กำลังโหลด...</span>
        <span id="refreshPill" class="status-pill" style="display:none">กำลังอัปเดตข้อมูลล่าสุด...</span>
      </div>
    </div>
    <div class="header-actions">
      <button class="sec" id="themeBtn" onclick="toggleTheme()">☀️ โหมดสว่าง</button>
      <button class="sec" id="refreshBtn" onclick="refreshData()">อัปเดตข้อมูลล่าสุดจากเว็บ</button>
    </div>
  </div>
  <div id="warnBanner" class="warn-banner"></div>
  <div class="panel">
    <div class="controls">
      <div class="search-box">
        <input id="q" type="text" placeholder="พิมพ์คำค้น เช่น โคกแค หนองถ่านใต้, ก่อสร้างถนน 2567..." autofocus>
        <button id="clearBtn" class="clear-btn" title="ล้างคำค้น (Esc)" onclick="clearQuery()">✕</button>
      </div>
      <select id="docType">
        <option value="">ทุกประเภทเอกสาร</option>
        <option value="สำเนาสัญญา">สำเนาสัญญา</option>
        <option value="ผู้ชนะ">ประกาศผู้ชนะ</option>
        <option value="ประกาศประกวดราคา">ประกาศประกวดราคา</option>
        <option value="ร่างประกาศ">ร่างประกาศ</option>
        <option value="ราคากลาง">ราคากลาง</option>
        <option value="เผยแพร่แผน">เผยแพร่แผน</option>
        <option value="ยกเลิกประกาศ">ยกเลิกประกาศ</option>
      </select>
      <select id="year"><option value="">ทุกปี</option></select>
      <button class="pri" onclick="doSearch()">ค้นหา</button>
    </div>
    <div class="chips">
      <span class="chip-label">ค้นด่วน:</span>
      <button class="chip" onclick="quickFilter('','สำเนาสัญญา')">เฉพาะสำเนาสัญญา</button>
      <button class="chip" onclick="quickFilter('ก่อสร้างถนน','')">ก่อสร้างถนน</button>
      <button class="chip" onclick="quickFilter('ลาดยาง','')">ถนนลาดยาง</button>
      <button class="chip" onclick="quickFilter('คอนกรีต','')">ถนนคอนกรีต</button>
      <button class="chip" onclick="quickFilter('e-bidding','')">e-bidding</button>
      <button class="chip" onclick="quickFilter('เฉพาะเจาะจง','')">เฉพาะเจาะจง</button>
    </div>
    <div class="tips">
      💡 <strong>วิธีค้นหา:</strong> พิมพ์หลายคำคั่นด้วยเว้นวรรค เช่น <code>โคกแค 2567</code>, หาอย่างใดอย่างหนึ่งใช้ <code>|</code> เช่น <code>โคกแค | หนองน้ำส้ม</code>, ตัดคำที่ไม่ต้องการใช้ <code>-</code> เช่น <code>โคกแค -ยกเลิก</code>, กด <code>/</code> เพื่อเริ่มพิมพ์ค้นหา
    </div>
  </div>
  <div class="stats"><span id="count"></span></div>
  <div class="list" id="results"></div>
  <footer class="footer">
    <div>
      ผู้พัฒนาโปรแกรม: นายมานิตย์ ชูศรีจันทร์ ตำแหน่ง วิศวกรโยธาชำนาญการ · สำนักช่าง องค์การบริหารส่วนจังหวัดสระบุรี<br>
      แจ้งปัญหาการใช้งาน โทร. <a href="tel:0969797458" style="color:var(--pri)">0969797458</a> | LINE (เพิ่มเพื่อนด้วยเบอร์): 0840107035
    </div>
    <div>ดึงข้อมูลจาก <a href="https://www.saraburipao.go.th/home/" target="_blank" rel="noopener" style="color:var(--pri)">saraburipao.go.th</a></div>
  </footer>
</div>
<script>
let timer = null;
let pollTimer = null;
const qEl = document.getElementById('q');
const dtEl = document.getElementById('docType');
const yrEl = document.getElementById('year');
const clearBtn = document.getElementById('clearBtn');
const themeBtn = document.getElementById('themeBtn');

function applyTheme(theme) {
  document.documentElement.setAttribute('data-theme', theme);
  localStorage.setItem('saraburipao_theme', theme);
  themeBtn.textContent = theme === 'dark' ? '☀️ โหมดสว่าง' : '🌙 โหมดมืด';
}
function toggleTheme() {
  const cur = document.documentElement.getAttribute('data-theme') || 'dark';
  applyTheme(cur === 'dark' ? 'light' : 'dark');
}
applyTheme(localStorage.getItem('saraburipao_theme') || 'dark');

qEl.addEventListener('input', () => {
  clearBtn.style.display = qEl.value ? 'block' : 'none';
  clearTimeout(timer);
  timer = setTimeout(doSearch, 160);
});
dtEl.addEventListener('change', doSearch);
yrEl.addEventListener('change', doSearch);
qEl.addEventListener('keydown', e => {
  if (e.key === 'Enter') doSearch();
  if (e.key === 'Escape') clearQuery();
});
document.addEventListener('keydown', e => {
  if (e.key === '/' && document.activeElement !== qEl) {
    e.preventDefault();
    qEl.focus();
  }
});

function clearQuery() {
  qEl.value = '';
  clearBtn.style.display = 'none';
  doSearch();
  qEl.focus();
}

function quickFilter(qVal, dtVal) {
  if (qVal) qEl.value = qVal;
  if (dtVal !== undefined && dtVal !== '') dtEl.value = dtVal;
  clearBtn.style.display = qEl.value ? 'block' : 'none';
  doSearch();
}

function esc(s) {
  return String(s || '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

function highlight(text, query) {
  const raw = String(text || '');
  const cleaned = String(query || '').replace(/["|,;]/g, ' ');
  const terms = [...new Set(
    cleaned.split(/\\s+/).map(t => t.trim()).filter(t => t && !t.startsWith('-'))
  )];
  if (!terms.length) return esc(raw);
  const escaped = terms
    .map(t => t.replace(/[.*+?^${}()|[\\]\\\\]/g, '\\\\$&'))
    .filter(Boolean);
  if (!escaped.length) return esc(raw);
  const re = new RegExp('(' + escaped.join('|') + ')', 'gi');
  let out = '';
  let last = 0;
  for (const m of raw.matchAll(re)) {
    const idx = m.index ?? 0;
    if (idx > last) out += esc(raw.slice(last, idx));
    out += '<mark>' + esc(m[0]) + '</mark>';
    last = idx + m[0].length;
  }
  if (last < raw.length) out += esc(raw.slice(last));
  return out;
}

function encodeFragmentTerm(s) {
  return encodeURIComponent(s).replace(/-/g, '%2D');
}

function getWordBoundaries(text) {
  if (typeof Intl !== 'undefined' && Intl.Segmenter) {
    const seg = new Intl.Segmenter('th', { granularity: 'word' });
    const bounds = [0];
    for (const part of seg.segment(text)) {
      bounds.push(part.index + part.segment.length);
    }
    return bounds;
  }
  const bounds = [0];
  for (let i = 0; i < text.length; i++) {
    if (text[i] === ' ') bounds.push(i);
  }
  bounds.push(text.length);
  return bounds;
}

function buildSourceUrl(sourceUrl, title) {
  if (!sourceUrl) return '';
  const base = String(sourceUrl).split('#')[0];
  const frag = String(title || '')
    .replace(/[\\s.…]*\\([^()]+\\)\\s*$/, '')
    .replace(/[\\s.…-]+$/, '')
    .replace(/^-+/, '')
    .trim();
  if (!frag) return base;
  if (frag.length <= 200) {
    return base + '#:~:text=' + encodeFragmentTerm(frag);
  }
  const bounds = getWordBoundaries(frag);
  let endIdx = 130;
  for (const b of bounds) {
    if (b <= 135) endIdx = b;
  }
  if (endIdx < 30) endIdx = 130;
  const startTarget = Math.max(endIdx + 10, frag.length - 70);
  let tailIdx = startTarget;
  for (const b of bounds) {
    if (b >= startTarget) {
      tailIdx = b;
      break;
    }
  }
  const startPart = frag.slice(0, endIdx).replace(/[\\s.…-]+$/, '').trim();
  const endPart = frag.slice(tailIdx).replace(/^[\\s.…-]+/, '').trim();
  if (!startPart || !endPart || tailIdx <= endIdx) {
    return base + '#:~:text=' + encodeFragmentTerm(frag.slice(0, 180).trim());
  }
  return base + '#:~:text=' + encodeFragmentTerm(startPart) + ',' + encodeFragmentTerm(endPart);
}

async function copyUrl(url, btn) {
  try {
    await navigator.clipboard.writeText(url);
    const old = btn.textContent;
    btn.textContent = 'คัดลอกแล้ว ✓';
    setTimeout(() => btn.textContent = old, 1400);
  } catch {
    prompt('คัดลอกลิงก์ PDF:', url);
  }
}

async function doSearch() {
  try {
    const params = new URLSearchParams({ q: qEl.value, type: dtEl.value, year: yrEl.value });
    const res = await fetch('/api/search?' + params.toString());
    const data = await res.json();

    document.getElementById('meta').textContent =
      `อัปเดตล่าสุด: ${data.updated_at ? data.updated_at + ' น.' : '-'} | ข้อมูลทั้งหมด ${(data.total || 0).toLocaleString()} รายการ`;

    const pill = document.getElementById('refreshPill');
    pill.style.display = data.refreshing ? 'inline-block' : 'none';
    if (data.refreshing && !pollTimer) {
      pollTimer = setInterval(checkRefreshDone, 1200);
    }

    const warnEl = document.getElementById('warnBanner');
    if (data.warning) {
      warnEl.textContent = data.warning;
      warnEl.style.display = 'block';
    } else {
      warnEl.style.display = 'none';
    }

    if (data.years) {
      const nextKey = data.years.join(',');
      if (yrEl.dataset.yearsKey !== nextKey) {
        const prev = yrEl.value;
        yrEl.innerHTML = '<option value="">ทุกปี</option>';
        for (const y of data.years) {
          const opt = document.createElement('option');
          opt.value = y; opt.textContent = 'ปี ' + y;
          yrEl.appendChild(opt);
        }
        yrEl.value = data.years.includes(prev) ? prev : '';
        yrEl.dataset.yearsKey = nextKey;
      }
    }

    document.getElementById('count').textContent =
      `พบ ${(data.matches || 0).toLocaleString()} รายการ` + (data.matches > 200 ? ' (แสดงสูงสุด 200 รายการ)' : '');

    const list = document.getElementById('results');
    if (!data.items || data.items.length === 0) {
      list.innerHTML = `<div class="empty">ไม่พบรายการที่ตรงกับคำค้นหา ลองลดคำค้นหรือเปลี่ยนตัวกรองปี/ประเภทเอกสารดูครับ</div>`;
      return;
    }

    list.innerHTML = data.items.map(it => {
      const srcUrl = buildSourceUrl(it.source_url, it.title);
      return `
      <div class="item">
        <div>
          <div class="title">${highlight(it.title, qEl.value)}</div>
          <div class="badges">
            <span class="badge yr">ปี ${esc(it.year_be)} (${esc(it.period)})</span>
            ${it.date ? `<span class="badge">${esc(it.date)}</span>` : ''}
          </div>
        </div>
        <div class="actions">
          ${srcUrl ? `<a class="btn-src" href="${esc(srcUrl)}" target="_blank" rel="noopener">หน้าเว็บต้นทาง ↗</a>` : ''}
          <button class="btn-copy" data-url="${esc(it.pdf_url)}" onclick="copyUrl(this.dataset.url, this)">คัดลอกลิงก์</button>
          <a class="btn-pdf" href="${esc(it.pdf_url)}" target="_blank" rel="noopener">เปิด PDF</a>
        </div>
      </div>`;
    }).join('');
  } catch (err) {
    document.getElementById('warnBanner').textContent = 'เชื่อมต่อเซิร์ฟเวอร์ค้นหาไม่สำเร็จ: ' + err;
    document.getElementById('warnBanner').style.display = 'block';
  }
}

async function checkRefreshDone() {
  try {
    const res = await fetch('/api/status');
    const st = await res.json();
    if (!st.refreshing) {
      clearInterval(pollTimer);
      pollTimer = null;
      await doSearch();
    }
  } catch {}
}

async function refreshData() {
  const btn = document.getElementById('refreshBtn');
  btn.disabled = true; btn.textContent = 'กำลังอัปเดต...';
  try {
    await fetch('/api/refresh', { method: 'POST' });
    await doSearch();
  } finally {
    btn.disabled = false; btn.textContent = 'อัปเดตข้อมูลล่าสุดจากเว็บ';
  }
}

doSearch();
</script>
</body>
</html>
"""


def create_web_app(
    max_age_hours: float = DEFAULT_MAX_AGE_HOURS,
    include_old_archive: bool = True,
    cache_path: Path = CACHE_FILE,
    fetcher: Callable[[str], str] = fetch_html,
) -> tuple[type[http.server.BaseHTTPRequestHandler], dict[str, Any]]:
    cached = read_cache_safe(cache_path)
    state: dict[str, Any] = {
        "data": cached or {"updated_at": "", "total": 0, "items": []},
        "refreshing": False,
        "warning": None,
    }
    state_lock = threading.Lock()

    def do_background_refresh() -> None:
        with state_lock:
            if state["refreshing"]:
                return
            state["refreshing"] = True
            state["warning"] = None
        try:
            fresh = build_index(
                verbose=True,
                include_old_archive=include_old_archive,
                fetcher=fetcher,
                cache_path=cache_path,
            )
            with state_lock:
                state["data"] = fresh
                state["warning"] = None
        except Exception as exc:
            with state_lock:
                state["warning"] = f"อัปเดตข้อมูลอัตโนมัติไม่สำเร็จ ({exc}) — แสดงข้อมูลแคชเดิม"
                if not state["data"]["items"]:
                    state["warning"] = f"ไม่สามารถดึงข้อมูลจากเว็บไซต์ได้ ({exc})"
        finally:
            with state_lock:
                state["refreshing"] = False

    if is_cache_stale(cached, max_age_hours=max_age_hours):
        threading.Thread(target=do_background_refresh, daemon=True).start()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, code: int, obj: Any) -> None:
            payload = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/":
                body = HTML_PAGE.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if parsed.path == "/api/status":
                with state_lock:
                    self._send_json(200, {
                        "refreshing": state["refreshing"],
                        "updated_at": state["data"].get("updated_at", ""),
                        "total": state["data"].get("total", 0),
                        "warning": state["warning"],
                    })
                return

            if parsed.path == "/api/search":
                qs = urllib.parse.parse_qs(parsed.query)
                q = qs.get("q", [""])[0]
                dt = qs.get("type", [""])[0]
                yr = qs.get("year", [""])[0]
                with state_lock:
                    data = state["data"]
                    refreshing = state["refreshing"]
                    warning = state["warning"]
                matches = search_items(data.get("items", []), q, dt, yr)
                years = sorted(
                    {it.get("year_be", "") for it in data.get("items", []) if it.get("year_be")},
                    reverse=True,
                )
                self._send_json(200, {
                    "updated_at": data.get("updated_at", ""),
                    "total": data.get("total", 0),
                    "matches": len(matches),
                    "years": years,
                    "refreshing": refreshing,
                    "warning": warning,
                    "items": matches[:200],
                })
                return

            self.send_error(404)

        def do_POST(self) -> None:
            if self.path == "/api/refresh":
                do_background_refresh()
                with state_lock:
                    self._send_json(200, {
                        "ok": state["warning"] is None,
                        "total": state["data"].get("total", 0),
                        "warning": state["warning"],
                    })
                return
            self.send_error(404)

    return Handler, state


def run_web_server(
    port: int = 8765,
    max_age_hours: float = DEFAULT_MAX_AGE_HOURS,
    include_old_archive: bool = True,
    open_browser: bool = True,
) -> None:
    handler_cls, _state = create_web_app(
        max_age_hours=max_age_hours,
        include_old_archive=include_old_archive,
    )

    class ReusableServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
        allow_reuse_address = True

    srv = None
    bound_port = port
    for candidate in range(port, port + 20):
        try:
            srv = ReusableServer(("127.0.0.1", candidate), handler_cls)
            bound_port = candidate
            break
        except OSError:
            continue

    if srv is None:
        raise RuntimeError(f"ไม่พบพอร์ตว่างในช่วง {port}-{port + 19}")

    url = f"http://127.0.0.1:{bound_port}/"
    print(f"เปิดหน้าเว็บค้นหาที่ {url} (กด Ctrl+C เพื่อปิด)")
    if open_browser:
        webbrowser.open(url)
    with srv:
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            print("\nปิดเซิร์ฟเวอร์เรียบร้อย")


def main() -> None:
    parser = argparse.ArgumentParser(description="ค้นหาข่าวจัดซื้อจัดจ้าง อบจ.สระบุรี")
    parser.add_argument("query", nargs="*", help="คำค้นหา เช่น โคกแค หนองถ่านใต้")
    parser.add_argument("-t", "--type", default="", help="ประเภทเอกสาร เช่น สำเนาสัญญา, ผู้ชนะ, ราคากลาง")
    parser.add_argument("-y", "--year", default="", help="ปี พ.ศ. เช่น 2567")
    parser.add_argument("--refresh", action="store_true", help="บังคับดึงข้อมูลใหม่จากเว็บไซต์ทันที")
    parser.add_argument(
        "--max-age",
        type=float,
        default=DEFAULT_MAX_AGE_HOURS,
        help=f"อายุแคชสูงสุด (ชั่วโมง) ก่อนอัปเดตอัตโนมัติ (ค่าเริ่มต้น {DEFAULT_MAX_AGE_HOURS}, ใส่ -1 เพื่อปิดการอัปเดตอัตโนมัติ)",
    )
    parser.add_argument("--recent-only", action="store_true", help="ดึงเฉพาะปี 2566-2569 (ข้ามคลังเก่าปี 2561-2565)")
    parser.add_argument("--all-years", action="store_true", help="รวมคลังข่าวย้อนหลังปี 2561-2565 ด้วย (ค่าเริ่มต้น: รวมทั้งหมด)")
    parser.add_argument("--web", action="store_true", help="เปิดหน้าเว็บค้นหาในเบราว์เซอร์")
    parser.add_argument("--port", type=int, default=8765, help="พอร์ตสำหรับโหมด --web (ค่าเริ่มต้น 8765)")
    parser.add_argument("--export-json", default="", help="ส่งออกไฟล์ JSON ขนาดกะทัดรัด (เช่น docs/data.json สำหรับ GitHub Pages)")
    args = parser.parse_args()

    include_old = not args.recent_only

    if args.web:
        run_web_server(
            port=args.port,
            max_age_hours=0 if args.refresh else args.max_age,
            include_old_archive=include_old,
        )
        return

    data, warning = load_index(
        refresh=args.refresh,
        max_age_hours=args.max_age,
        include_old_archive=include_old,
        verbose=True,
    )
    if warning:
        print(f"[แจ้งเตือน] {warning}", file=sys.stderr)

    if args.export_json:
        out_path = Path(args.export_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(data, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        print(f"ส่งออกข้อมูลไปยัง {out_path} เรียบร้อย ({data['total']} รายการ)")
        return

    query_str = " ".join(args.query)
    matches = search_items(data["items"], query_str, args.type, args.year)

    print(f"\nพบ {len(matches)} รายการ (จากทั้งหมด {data['total']} รายการ, อัปเดต {data['updated_at']}):\n")
    for idx, it in enumerate(matches, 1):
        print(f"{idx}. [{it['year_be']} | {it['period']}] {it['title']}")
        print(f"   PDF: {it['pdf_url']}\n")


if __name__ == "__main__":
    main()
