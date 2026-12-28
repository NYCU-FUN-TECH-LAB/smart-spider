import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import compare_with_excel as cmp  # noqa: E402
import import_tej_companies as tej  # noqa: E402
from src.extract import find_hidden_party as fh  # noqa: E402
from src.extract.locate_contracts import pick  # noqa: E402


def test_pick_skips_contents_page_and_reads_statement():
    toc = "目錄\n五、重要契約........ 88\n六、財務概況 90"
    body = "五、重要契約\n契約性質 當事人 契約起訖日期 主要內容 限制條款\n技術授權 某大學 112/1/1~115/1/1 授權 無"
    pages, text, none = pick([toc, "其他", body, "陸、財務概況\n資產"])
    assert pages[0] == 2 and "技術授權" in text and not none
    assert pick([toc, "五、重要契約:本公司目前並無重要契約。"])[2] is True
    assert pick(["沒有這一節"]) is None


def test_hidden_names():
    for x in ("A公司", "s9", "某客戶", "甲", "B", None, "", "ＯＯ公司", "因保密條款不予揭露", "客戶F", "廠商甲", "C 集團"):
        assert fh.is_hidden(x), x
    for x in ("IBM", "聯發科技股份有限公司", "ARM Ltd.", "國立陽明交通大學", "AMD", "甲骨文公司", "BASF", "LG", "HP公司"):
        assert not fh.is_hidden(x), x


def test_guess_never_replaces_disclosed_name_and_needs_source():
    df = pd.DataFrame({"甲方全稱": ["x", "x"], "乙方全稱": ["A公司", "IBM"]})
    out = fh.fill(df, lambda r: ("某某公司", "理由", ["https://a"]), pause=0)
    assert list(out["乙方全稱"]) == ["A公司", "IBM"]
    assert list(out["推測狀態"]) == ["待人工確認", ""] and "推測乙方" not in df
    assert fh.parse_answer("對方:台積電\n理由:新聞", []) == ("", "模型有回答但沒有附來源,不採用")
    assert fh.parse_answer("對方:台積電\n理由:新聞", ["u"])[0] == "台積電"


def rec(c, y, b, s, kind="授權"):
    return {"甲方代碼": c, "合作契約所屬年報年份": y, "乙方全稱": b, "合作契約起年": s, "合作契約類別": kind}


def test_compare():
    human = pd.DataFrame([rec(1, 2023, "臺灣積體電路製造股份有限公司", 2020), rec(1, 2023, "IBM Corp.", 2012), rec(1, 2023, "IBM Corp.", 2013), rec(1, 2023, "甲大學", 2020)])
    ai = pd.DataFrame([rec("1", 2023, "台灣積體電路製造(股)公司", 2020, "移轉"), rec("1", 2023, "IBM", 2013), rec("1", 2023, "Intel", 2024)])
    for d in (human, ai):
        d["_k"] = [(cmp.code(c), y) for c, y in zip(d["甲方代碼"], d["合作契約所屬年報年份"])]
    S, miss, extra, diff = cmp.compare(human, ai)
    assert S.iloc[0]["對上"] == 2 and set(miss["合作契約起年"]) == {2012, 2020} and list(extra["乙方全稱"]) == ["Intel"]
    assert list(diff["欄位"]) == ["合作契約類別"]


def test_tej_split_and_changes(tmp_path):
    a = pd.DataFrame({"公司簡稱": ["2330 台積電", "9999 新公司", "1111 舊公司"], "上市別": ["TSE", "OTC", ""], "下市日期": ["", "", "2026/05/01"], "TEJ產業名": ["M23G 半導體", "M17H 生物科技", "M17H 生物科技"]})
    b = pd.DataFrame({"公司簡稱": ["2330 台積電", "1111 舊公司"], "上市別": ["OTC", "OTC"], "下市日期": ["", ""], "TEJ產業名": ["M23G 半導體", "M17H 生物科技"]})
    a.to_excel(tmp_path / "a.xlsx", index=False)
    b.to_excel(tmp_path / "b.xlsx", index=False)
    n = tej.load(str(tmp_path / "a.xlsx"))
    assert list(n["stock_code"]) == ["2330", "9999", "1111"] and n["short_name"][0] == "台積電"
    c = tej.changes(n, tej.load(str(tmp_path / "b.xlsx")))
    assert dict(zip(c["stock_code"], c["變動"])) == {"9999": "新增", "1111": "下市", "2330": "上市別改變"}


def test_gemini_call_shape():
    """google-genai 的搜尋工具與回傳欄位名稱沒有改(不連網)。"""
    from types import SimpleNamespace as N
    seen = {}

    class M:
        def generate_content(self, **k):
            seen.update(k)
            web = N(web=N(uri="https://news", title="t"))
            return N(text="對方:某公司\n理由:時間相符", candidates=[N(grounding_metadata=N(grounding_chunks=[web]))])
    r = fh.ask_gemini({"甲方全稱": "甲", "乙方全稱": "A公司"}, client=N(models=M()))
    assert r == ("某公司", "時間相符", ["https://news"]) and seen["config"].tools[0].google_search is not None


def test_pipeline_saves_each_pdf_and_resumes(tmp_path, monkeypatch):
    import csv
    import sys as _s

    from test_cloud_flow import fake_extract, make_pdf

    from src.extract import run_pipeline as rp
    src = tmp_path / "raw"
    src.mkdir()
    for c in ("1111", "2222", "3333"):
        make_pdf(src / f"{c}_2023.pdf", "重要契約 契約性質 契約對象 限制條款 產學合作")
    (tmp_path / "c.csv").write_text("stock_code\n1111\n2222\n3333\n", encoding="utf-8")
    n = {"c": 0}

    def quota(text):
        n["c"] += 1
        if n["c"] == 2:
            raise rp.QuotaExceeded("429")
        return fake_extract(text)
    monkeypatch.setattr(rp, "extract", quota)
    out = tmp_path / "o" / "待複核.csv"
    monkeypatch.setattr(_s, "argv", ["x", "--dir", str(src), "--companies-csv", str(tmp_path / "c.csv"), "--out", str(out)])
    rp.main()
    rows = lambda: list(csv.DictReader(open(out, encoding="utf-8-sig")))  # noqa: E731
    assert [r["甲方代碼"] for r in rows()] == ["1111"]          # 額度用完前做完的有存到
    rp.main()
    assert [r["甲方代碼"] for r in rows()] == ["1111", "2222", "3333"] and n["c"] == 4
