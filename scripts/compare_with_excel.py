# -*- coding: utf-8 -*-
"""把程式抽取的結果跟人工整理的 Excel 比對,看漏了什麼、多了什麼。

  python scripts/compare_with_excel.py --ai data/extracted/待複核.csv --human 人工整理.xlsx --year 2022 2023

比對方式:同一家甲方、同一個年報年度,乙方名稱相同或很像就算同一筆,一筆只配一筆;名稱一樣時優先配起年相同的。
輸出 Excel 四張表:摘要(每家公司每年)、人工有程式沒有、程式有人工沒有、對上但欄位不同。
只比兩邊都有處理過的公司與年度。人工那份不一定全對,「程式有人工沒有」要翻年報看,不要直接當成程式錯。
"""
from __future__ import annotations

import argparse
import collections
import difflib
import re
import unicodedata
from pathlib import Path

import pandas as pd

FIELDS = ["合作契約類別", "合作契約起年", "合作契約訖年", "是否有合作方向", "乙方國", "乙方機構類別"]
SUFFIX = re.compile(r"股份有限公司|有限公司|\((?:股|有)\)公司|公司|集團|\b(?:incorporated|inc|corporation|corp|limited|ltd|llc|co|company|gmbh|ag|sa|plc|bv|nv)\b", re.I)


def norm(s) -> str:
    s = unicodedata.normalize("NFKC", "" if pd.isna(s) else str(s)).lower().replace("臺", "台")
    return re.sub(r"[\W_]+", "", SUFFIX.sub("", s))


def code(v) -> str:
    return re.sub(r"\.0$", "", str(v).strip())


def num(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def similar(a, b) -> float:
    """兩筆的乙方像不像(0 到 1)。全稱、簡稱都比,取最高。"""
    best = 0.0
    for x in {norm(a.get("乙方全稱")), norm(a.get("乙方簡稱"))} - {""}:
        for y in {norm(b.get("乙方全稱")), norm(b.get("乙方簡稱"))} - {""}:
            short, long = sorted((x, y), key=len)
            r = 1.0 if x == y else 0.9 if len(short) >= 3 and short in long else difflib.SequenceMatcher(None, x, y).ratio()
            best = max(best, r)
    return best


def match(human: list[dict], ai: list[dict], cut: float = 0.8):
    pairs = []
    for i, h in enumerate(human):
        for j, a in enumerate(ai):
            s = similar(h, a)
            if s >= cut:
                same = sum(num(h.get(c)) == num(a.get(c)) and num(h.get(c)) is not None for c in ("合作契約起年", "合作契約訖年"))
                pairs.append((s + 0.2 * same, i, j))
    used_h, used_a, out = set(), set(), []
    for _, i, j in sorted(pairs, reverse=True):
        if i not in used_h and j not in used_a:
            used_h.add(i)
            used_a.add(j)
            out.append((i, j))
    return out, [i for i in range(len(human)) if i not in used_h], [j for j in range(len(ai)) if j not in used_a]


def load(path: str) -> pd.DataFrame:
    df = pd.read_csv(path, encoding="utf-8-sig") if path.lower().endswith(".csv") else pd.read_excel(path)
    need = {"甲方代碼", "乙方全稱", "合作契約所屬年報年份"} - set(df.columns)
    if need:
        raise SystemExit(f"{path} 缺少欄位:{'、'.join(sorted(need))}")
    df["_k"] = [(code(c), num(y)) for c, y in zip(df["甲方代碼"], df["合作契約所屬年報年份"])]
    return df[df["乙方全稱"].notna()]


def compare(human: pd.DataFrame, ai: pd.DataFrame, years=None):
    H, A = collections.defaultdict(list), collections.defaultdict(list)
    for df, D in ((human, H), (ai, A)):
        for r in df.to_dict("records"):
            if not years or r["_k"][1] in years:
                D[r["_k"]].append(r)
    firms = {k[0] for k in A}
    keys = sorted(k for k in set(H) | set(A) if k[0] in firms)
    S, miss, extra, diff = [], [], [], []
    for k in keys:
        pairs, mh, ma = match(H[k], A[k])
        S.append({"甲方代碼": k[0], "年報年度": k[1], "人工筆數": len(H[k]), "程式筆數": len(A[k]), "對上": len(pairs),
                  "人工有程式沒有": len(mh), "程式有人工沒有": len(ma)})
        miss += [H[k][i] for i in mh]
        extra += [A[k][j] for j in ma]
        for i, j in pairs:
            for c in FIELDS:
                h, a = H[k][i].get(c), A[k][j].get(c)
                if pd.isna(h) or pd.isna(a):
                    continue
                if (num(h), str(h).strip()) != (num(a), str(a).strip()) and (num(h) is None or num(h) != num(a)):
                    diff.append({"甲方代碼": k[0], "年報年度": k[1], "乙方(人工)": H[k][i]["乙方全稱"], "乙方(程式)": A[k][j]["乙方全稱"],
                                 "欄位": c, "人工": h, "程式": a})
    return tuple(pd.DataFrame(x) for x in (S, miss, extra, diff))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ai", required=True)
    ap.add_argument("--human", required=True)
    ap.add_argument("--year", type=int, nargs="+")
    ap.add_argument("--out", default="比對結果.xlsx")
    a = ap.parse_args()
    human, ai, years = load(a.human), load(a.ai), set(a.year) if a.year else None
    S, miss, extra, diff = compare(human, ai, years)
    none = sorted({k[0] for k in human["_k"] if not years or k[1] in years} - {k[0] for k in ai["_k"]})
    if S.empty:
        raise SystemExit("兩份檔案沒有共同的公司,請檢查股票代碼與年度")
    h, p, m = S["人工筆數"].sum(), S["程式筆數"].sum(), S["對上"].sum()
    print(f"{S['甲方代碼'].nunique()} 家、{len(S)} 個公司年度:人工 {h} 筆、程式 {p} 筆、對上 {m} 筆")
    print(f"  人工的有 {m / max(h, 1):.0%} 被程式找到;程式的有 {m / max(p, 1):.0%} 在人工那份裡")
    if none:
        print(f"  注意:有 {len(none)} 家在人工那份有資料、程式這份一筆都沒有,沒有算進上面的比例:{'、'.join(none[:30])}"
              + ("…" if len(none) > 30 else "") + "。沒跑過就算了;跑過卻沒有,就是漏抓。")
    with pd.ExcelWriter(Path(a.out)) as w:
        for name, df in (("摘要", S), ("人工有程式沒有", miss), ("程式有人工沒有", extra), ("對上但欄位不同", diff)):
            df.drop(columns=["_k"], errors="ignore").to_excel(w, sheet_name=name, index=False)
    print("已存到", a.out)


if __name__ == "__main__":
    main()
