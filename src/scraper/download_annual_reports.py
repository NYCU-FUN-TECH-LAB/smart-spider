# -*- coding: utf-8 -*-
"""背景下載公開資訊觀測站的年報(不開瀏覽器、不佔用滑鼠鍵盤,可以放著去睡覺)。

【年度】--year 指的是「年報的年度」,跟舊資料庫的「合作契約所屬年報年份」一樣。
  2023 年度的年報是 2024 年公布的,所以查詢網站時用民國 113 年(= 2023 - 1910)。
  2026-12 以前的版本用民國 112 年去查,會抓到 2022 年度的年報,已修正。

【流程】(2026-12-28 用真實網站測過)
  1. GET  t57sb01?step=1&co_id=代碼&year=民國公布年&mtype=F   → 文件清單(檔名)
  2. POST t57sb01  step=9, filename=檔名                    → 網站給一個暫時的下載連結,或直接給檔案
  3. GET  /pdf/....pdf                                      → 檔案
  清單上的連結長成 javascript:readfile2("F","2303","...pdf"),不能直接打開,一定要走第 2 步。

【不用顧】
  - 一次只抓一份,每次請求間隔 8 秒。網站會限流,不要改快,也不要同時開兩個。
  - 網站拒絕或斷線:等 2 分鐘,放回去稍後再試;連續 5 次就休息 1 小時再繼續。
  - 中途關掉沒關係,再貼同一行指令會從上次的地方接著跑(紀錄在 data/raw_pdfs/_紀錄.csv)。
  - 早期年報有些是 zip、Word 或 wdl:zip 裡的 PDF 會自動取出;Word、wdl 留在 data/raw_pdfs/_其他格式/。
  - 跑完看 data/raw_pdfs/_缺漏清單.csv,只有「要」和「要找」的才需要手動下載。

用法:
  python -m src.scraper.download_annual_reports --stock 2303 --year 2023        先試一家
  python -m src.scraper.download_annual_reports --year 2023                     全部公司、一個年度
  python -m src.scraper.download_annual_reports --start-year 1998 --end-year 2025
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime
import io
import re
import sys
import time
import zipfile
from pathlib import Path

import requests

HOST = "https://doc.twse.com.tw"
BASE = HOST + "/server-java/t57sb01"
HEADERS = {"User-Agent": "Mozilla/5.0 (academic research on annual reports; one request at a time)"}
PAUSE = 8            # 每次請求之間的秒數
REFUSED_WAIT = 120   # 被拒絕後等幾秒
REST = 3600          # 連續 5 次被拒絕後休息幾秒
MAX_REST = 24        # 休息這麼多次都沒有任何回應就停

REPO_ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = REPO_ROOT / "data" / "raw_pdfs"


class SiteRefused(Exception):
    """網站拒絕或斷線。跟「沒有年報」不同,之後要再試。"""


class NotPdf(Exception):
    """有年報,但不是 PDF(Word、wdl),檔案已存下來。"""


def site_year(fiscal_year: int) -> int:
    """年報年度(西元)→ 網站查詢用的民國公布年。2023 年度 → 113。"""
    return fiscal_year - 1910


def source_link(stock_code: str, fiscal_year: int) -> str:
    """文件清單網址,存在資料裡,檢查的人點一下就能回去看原始年報。"""
    return f"{BASE}?step=1&colorchg=1&co_id={stock_code}&year={site_year(fiscal_year)}&mtype=F&"


def _get(f, *a, **k):
    try:
        r = f(*a, headers=HEADERS, **k)
    except requests.exceptions.RequestException as e:
        raise SiteRefused(type(e).__name__) from e
    if r.status_code in (403, 429, 503):
        raise SiteRefused(f"HTTP {r.status_code}")
    return r


def list_reports(session: requests.Session, stock_code: str, fiscal_year: int) -> list[str]:
    """這家公司這個年度的「股東會年報」檔名(不含英文版與前十大股東表)。"""
    h = _get(session.get, source_link(stock_code, fiscal_year), timeout=90).content.decode("big5", "ignore")
    if "SECURITY" in h:
        raise SiteRefused("網站暫停服務這台電腦")
    pdf, other = [], []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", h, flags=re.S):
        t = re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", row))
        m = re.search(r"\d{4}_\w+?_\w+?\.\w{2,4}", t)
        if m and "年報" in t and "英文" not in t and "前十大" not in t:
            (pdf if m.group(0).lower().endswith(".pdf") else other).append(m.group(0))
    return pdf + other


def fetch_file(session: requests.Session, stock_code: str, filename: str) -> bytes:
    """下載一個檔案。沒有下載連結時回傳 b''。"""
    r = _get(session.post, BASE, data=dict(step=9, kind="F", co_id=stock_code, filename=filename), timeout=300)
    if not r.content[:200].lstrip().lower().startswith(b"<html"):
        return r.content
    h = r.content.decode("big5", "ignore")
    if "SECURITY" in h:
        raise SiteRefused("網站暫停服務這台電腦")
    m = re.search(r"href=['\"](/[^'\"]+\.\w{2,4})['\"]", h)
    if not m:
        return b""
    time.sleep(3)
    c = _get(session.get, HOST + m.group(1), timeout=600).content
    if c[:200].lstrip().lower().startswith(b"<html"):
        if b"SECURITY" in c:
            raise SiteRefused("網站暫停服務這台電腦")
        return b""
    return c


def pdf_from_zip(data: bytes) -> bytes | None:
    """zip 裡的 PDF 依檔名順序合成一份;沒有 PDF 回傳 None。"""
    import pymupdf as fitz
    z = zipfile.ZipFile(io.BytesIO(data))
    parts = [z.read(i) for i in sorted(z.infolist(), key=lambda i: i.filename)
             if not i.is_dir() and i.file_size < 4e8 and i.filename.lower().endswith(".pdf")]
    parts = [p for p in parts if p[:4] == b"%PDF"]
    if len(parts) <= 1:
        return parts[0] if parts else None
    out = fitz.open()
    for p in parts:
        out.insert_pdf(fitz.open("pdf", p))
    return out.tobytes()


def download_one(session: requests.Session, stock_code: str, fiscal_year: int, debug: bool = False,
                 out_dir: Path | None = None) -> Path | None:
    """下載一份年報,存成 代碼_年度.pdf。沒有年報回傳 None;被拒絕丟 SiteRefused;不是 PDF 丟 NotPdf。"""
    out_dir = Path(out_dir) if out_dir else RAW_DIR
    out_path = out_dir / f"{stock_code}_{fiscal_year}.pdf"
    if out_path.exists():
        return out_path
    names = list_reports(session, stock_code, fiscal_year)
    if debug:
        print("   清單:", names)
    time.sleep(PAUSE)
    if not names:
        return None
    data = fetch_file(session, stock_code, names[0])
    time.sleep(PAUSE)
    if not data:
        raise RuntimeError(f"{names[0]} 的下載連結打不開")
    if data[:2] == b"PK" and names[0].lower().endswith(".zip"):
        data = pdf_from_zip(data) or data
    out_dir.mkdir(parents=True, exist_ok=True)
    if data[:4] != b"%PDF":
        other = out_dir / "_其他格式"
        other.mkdir(exist_ok=True)
        p = other / f"{stock_code}_{fiscal_year}.{names[0].rsplit('.', 1)[-1].lower()}"
        p.write_bytes(data)
        raise NotPdf(p.name)
    tmp = out_path.with_suffix(".part")
    tmp.write_bytes(data)
    tmp.replace(out_path)
    return out_path


def load_companies(csv_path: Path) -> list[str]:
    # utf-8-sig:companies.csv 開頭有 BOM(方便 Excel 開),不這樣讀第一欄名稱會錯
    with open(csv_path, encoding="utf-8-sig") as f:
        return [r["stock_code"].strip() for r in csv.DictReader(f) if r["stock_code"].strip()]


# ---------------------------------------------------------------- 放著跑的版本
FINAL = ("成功", "沒有年報", "不是PDF")


def read_log(path: Path) -> tuple[dict, collections.Counter]:
    state, tries = {}, collections.Counter()
    if path.exists():
        with open(path, encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                k = (r["股票代碼"], int(r["年度"]))
                state[k] = (r["狀態"], r["說明"])
                tries[k] += r["狀態"] not in FINAL
    return state, tries


def write_missing(path: Path, stocks: list[str], years: list[int], state: dict) -> collections.Counter:
    have = collections.defaultdict(list)
    for (c, y), (st, _) in state.items():
        if st in ("成功", "不是PDF"):
            have[c].append(y)
    n = collections.Counter()
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["股票代碼", "年度", "狀況", "要不要手動找", "清單網址"])
        for y in years:
            for c in stocks:
                st, msg = state.get((c, y), ("還沒抓到", ""))
                if st == "成功":
                    continue
                if st == "沒有年報":
                    need = "要找:更早的年度有年報" if any(q < y for q in have[c]) else "先不用:可能還沒公開發行"
                elif st == "不是PDF":
                    need = "不用重抓:檔案在 _其他格式,轉成 PDF 即可"
                else:
                    need = "要" if st == "失敗" else "再跑一次程式"
                n[need.split(":")[0]] += 1
                w.writerow([c, y, f"{st} {msg}".strip(), need, source_link(c, y)])
    return n


def keep_awake() -> None:
    """Windows:程式執行期間不自動睡眠,程式結束就恢復,不會改電腦設定。"""
    try:
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
    except Exception:  # noqa: BLE001  不是 Windows
        pass


def run_all(stocks: list[str], years: list[int], out_dir: Path = RAW_DIR, debug: bool = False,
            downloader=download_one) -> collections.Counter:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    log = out_dir / "_紀錄.csv"
    if not log.exists():
        log.write_text("股票代碼,年度,狀態,說明,時間\n", encoding="utf-8-sig")
    keep_awake()
    session, count, t0, bad, rests = requests.Session(), collections.Counter(), time.time(), 0, 0

    def put(code, year, st, msg=""):
        with open(log, "a", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow([code, year, st, msg, time.strftime("%Y-%m-%d %H:%M:%S")])
        count[st] += 1

    while True:
        state, tries = read_log(log)
        todo = [(c, y) for y in years for c in stocks if state.get((c, y), ("",))[0] not in FINAL and tries[(c, y)] < 3]
        print(f"{time.strftime('%m-%d %H:%M')}  還有 {len(todo)} 份要抓", flush=True)
        if not todo:
            break
        for k, (c, y) in enumerate(todo, 1):
            try:
                p = downloader(session, c, y, debug=debug, out_dir=out_dir)
                put(c, y, "成功" if p else "沒有年報")
            except SiteRefused as e:
                bad += 1
                print(f"  {c} {y}:{e}(連續第 {bad} 次),等 2 分鐘,稍後會再試", flush=True)
                time.sleep(REFUSED_WAIT)
                if bad >= 5:
                    bad, rests = 0, rests + 1
                    if rests > MAX_REST:
                        print("網站很久沒有回應,先停。之後再貼同一行指令會接著跑。")
                        write_missing(out_dir / "_缺漏清單.csv", stocks, years, read_log(log)[0])
                        return count
                    print("  連續 5 次,休息 1 小時後自動繼續", flush=True)
                    time.sleep(REST)
                continue
            except NotPdf as e:
                put(c, y, "不是PDF", str(e))
            except Exception as e:  # noqa: BLE001
                put(c, y, "失敗", f"{type(e).__name__} {str(e)[:80]}")
                time.sleep(PAUSE)
            bad = rests = 0
            if k % 20 == 0 or len(todo) <= 5:
                print(f"{time.strftime('%m-%d %H:%M')}  {k}/{len(todo)},已跑 {(time.time() - t0) / 3600:.1f} 小時,"
                      f"{y} 年度,{dict(count)}", flush=True)
    need = write_missing(out_dir / "_缺漏清單.csv", stocks, years, read_log(log)[0])
    print("全部跑完", dict(count), "|缺漏清單", dict(need), "|", out_dir / "_缺漏清單.csv")
    return count


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--stock", nargs="+", help="股票代碼,可以給好幾個;不給就跑 config/companies.csv 全部公司")
    ap.add_argument("--year", type=int, help="只抓一個年度,例如 2023(2024 年公布的那份)")
    ap.add_argument("--start-year", type=int, default=1998)
    ap.add_argument("--end-year", type=int, default=None, help="預設去年,因為年報隔年才公布")
    ap.add_argument("--companies-csv", default=str(REPO_ROOT / "config" / "companies.csv"))
    ap.add_argument("--out-dir", default=str(RAW_DIR))
    ap.add_argument("--debug", action="store_true", help="印出每家公司的檔案清單")
    a = ap.parse_args()
    stocks = a.stock or load_companies(Path(a.companies_csv))
    end = a.end_year or datetime.date.today().year - 1
    years = [a.year] if a.year else list(range(end, a.start_year - 1, -1))
    print(f"{len(stocks)} 家公司 x {len(years)} 個年度,最多 {len(stocks) * len(years)} 份;一份約 25 秒,"
          f"最久約 {len(stocks) * len(years) * 25 / 3600:.1f} 小時")
    run_all(stocks, years, Path(a.out_dir), a.debug)


if __name__ == "__main__":
    sys.exit(main())
