"""下載程式:用假的網站回應測,不連網。回應格式照 2026-12-28 真實網站。"""
import io
import sys
import zipfile
from pathlib import Path

import pymupdf
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.scraper import download_annual_reports as d  # noqa: E402


def pdf(text="x"):
    doc = pymupdf.open()
    doc.new_page().insert_text((50, 50), text)
    return doc.tobytes()


class R:
    status_code = 200

    def __init__(self, c):
        self.content = c if isinstance(c, bytes) else c.encode("big5")


class Site:
    """清單 → 暫時連結 → 檔案"""
    def __init__(self, name, data, direct=False):
        self.name, self.data, self.direct, self.years = name, data, direct, []

    def get(self, url, **k):
        if "step=1" in url:
            self.years.append(url.split("&year=")[1].split("&")[0])
            if not self.name:
                return R("<html>查無資料</html>")
            return R(f"""<table><tr><td>股東會年報 英文版</td><td>2023_2303_20240530FE4.pdf</td></tr>
                <tr><td>股東會年報</td><td><a href='javascript:readfile2("F","2303","{self.name}");'>{self.name}</a></td></tr></table>""")
        return R(self.data)

    def post(self, url, data, **k):
        assert data["filename"] == self.name
        return R(self.data) if self.direct else R(f"<html>電子檔案:<a href='/pdf/{self.name}'>{self.name}</a></html>")


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(d.time, "sleep", lambda s: None)


def test_fiscal_year_is_filed_next_year(tmp_path):
    s = Site("2023_2303_20240530F04.pdf", pdf())
    p = d.download_one(s, "2303", 2023, out_dir=tmp_path)
    assert p.name == "2303_2023.pdf" and s.years == ["113"]


def test_zip_with_two_pdfs_is_joined(tmp_path):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("1.pdf", pdf("a"))
        z.writestr("2.pdf", pdf("b"))
    p = d.download_one(Site("2003_2408_20040512F04.zip", b.getvalue(), direct=True), "2408", 2003, out_dir=tmp_path)
    with pymupdf.open(p) as doc:
        assert len(doc) == 2


def test_word_file_is_kept_not_lost(tmp_path):
    with pytest.raises(d.NotPdf):
        d.download_one(Site("2003_2385_20040518F04.doc", b"\xd0\xcf\x11\xe0word", direct=True), "2385", 2003, out_dir=tmp_path)
    assert (tmp_path / "_其他格式" / "2385_2003.doc").exists()


def test_none_and_refused(tmp_path):
    assert d.download_one(Site(None, b""), "1111", 2000, out_dir=tmp_path) is None
    s = Site("x", b"")
    s.get = lambda url, **k: R("<html>THE PAGE CANNOT BE ACCESSED! FOR SECURITY REASONS</html>")
    with pytest.raises(d.SiteRefused):
        d.download_one(s, "1111", 2000, out_dir=tmp_path)


def test_run_all_recovers_and_resumes(tmp_path):
    n = {"c": 0}

    def fake(session, c, y, debug, out_dir):
        n["c"] += 1
        if n["c"] <= 7:
            raise d.SiteRefused("x")
        if c == "3":
            return None if y == 2023 else Path("p")
        if c == "2":
            raise RuntimeError("壞掉")
        return Path("p")
    c = d.run_all(["1", "2", "3"], [2023, 2022], tmp_path, downloader=fake)
    assert c == {"成功": 3, "沒有年報": 1, "失敗": 6}      # 失敗的各試 3 次
    miss = (tmp_path / "_缺漏清單.csv").read_text("utf-8-sig")
    assert "3,2023,沒有年報,要找" in miss and "2,2022" in miss
    before = n["c"]
    d.run_all(["1", "2", "3"], [2023, 2022], tmp_path, downloader=fake)
    assert n["c"] == before                                  # 再跑一次不會重抓
