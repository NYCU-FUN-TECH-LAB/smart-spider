# -*- coding: utf-8 -*-
"""從 TEJ 匯出的「公司基本資料」挑產業,產生程式用的公司清單;也可以跟去年的名單比,看誰新增、轉板、下市。

  python scripts/import_tej_companies.py --tej 台灣公司基本資料.xlsx --list                       看有哪些產業名稱
  python scripts/import_tej_companies.py --tej 台灣公司基本資料.xlsx --industry 生技 醫療          挑產業(名稱含這些字就算)
  python scripts/import_tej_companies.py --tej 今年.xlsx --last-year 去年.xlsx                      名單變動

- 「2330 台積電」這種代碼和簡稱黏在一起的,會自動分成兩欄。
- 上市別空白的不會亂填,會列出來;有下市日期的標「已下市」。
- TEJ 是付費資料庫:匯出檔與公司總表留在實驗室電腦或雲端硬碟,不要放上公開的 GitHub(已加進 .gitignore)。
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def find(df, *words, required=True):
    for w in words:
        for c in df.columns:
            if isinstance(c, str) and w in c.replace(" ", ""):
                return c
    if required:
        raise SystemExit(f"找不到欄位:{' / '.join(words)}。現有欄位:{', '.join(map(str, df.columns))}")
    return None


def load(path: str) -> pd.DataFrame:
    df = pd.read_excel(path, dtype=str)
    key = find(df, "證期會代碼", "股票代碼", "公司代碼", "公司簡稱", "代號")
    short = find(df, "中文簡稱", "公司簡稱", "簡稱")
    full = find(df, "中文全稱", "全稱", required=False)
    market = find(df, "上市別", required=False)
    delist = find(df, "下市日", required=False)
    ind = [c for c in df.columns if isinstance(c, str) and re.search(r"產業|子業", c)]
    if not ind:
        raise SystemExit("找不到產業欄位")
    get = lambda c: df[c].fillna("").str.strip() if c else pd.Series("", index=df.index)  # noqa: E731
    split = lambda s: s.str.extract(r"^\s*(\d{4,6}[A-Z]?)?\s*(.*)$")  # noqa: E731
    k, n = split(get(key)), split(get(short))
    out = pd.DataFrame({"stock_code": k[0].fillna(n[0]), "short_name": n[1].str.strip(), "full_name": get(full),
                        "上市別": get(market), "下市日期": get(delist)})
    out["產業"] = df[ind].fillna("").agg("|".join, axis=1)
    out = out[out["stock_code"].notna()].drop_duplicates("stock_code")
    out["狀態"] = ["已下市" if d else (m or "上市別空白,要查") for m, d in zip(out["上市別"], out["下市日期"])]
    return out.reset_index(drop=True)


def changes(new: pd.DataFrame, old: pd.DataFrame) -> pd.DataFrame:
    m = old.merge(new, on="stock_code", how="outer", suffixes=("_去年", "_今年"), indicator=True)
    kind = []
    for r in m.to_dict("records"):
        a, b = r.get("狀態_去年"), r.get("狀態_今年")
        kind.append("新增" if r["_merge"] == "right_only" else "今年名單沒有" if r["_merge"] == "left_only"
                    else "下市" if b == "已下市" and a != b else "上市別改變" if a != b
                    else "改名" if r["short_name_去年"] != r["short_name_今年"] else "")
    m["變動"] = kind
    cols = ["變動", "stock_code", "short_name_去年", "short_name_今年", "狀態_去年", "狀態_今年", "產業_今年"]
    return m.loc[m["變動"] != "", cols].sort_values(["變動", "stock_code"])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tej", required=True)
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--industry", nargs="+")
    ap.add_argument("--last-year")
    ap.add_argument("--out", help="預設 config/companies_產業.csv;要讓程式直接用,就指定 config/companies.csv")
    a = ap.parse_args()
    df = load(a.tej)
    print(f"{len(df)} 家:", df["狀態"].value_counts().to_dict())
    if a.list:
        print(df["產業"].value_counts().to_string())
    if a.last_year:
        c = changes(df, load(a.last_year))
        c.to_excel("名單變動.xlsx", index=False)
        print("名單變動:", c["變動"].value_counts().to_dict(), "→ 名單變動.xlsx")
    if a.industry:
        s = df[df["產業"].str.contains("|".join(map(re.escape, a.industry)))]
        out = Path(a.out) if a.out else ROOT / "config" / f"companies_{'_'.join(a.industry)}.csv"
        s.to_csv(out, index=False, encoding="utf-8-sig")
        print(f"{'、'.join(a.industry)}:{len(s)} 家 → {out}(已下市的也留著,舊年度的年報還是要抓)")


if __name__ == "__main__":
    main()
