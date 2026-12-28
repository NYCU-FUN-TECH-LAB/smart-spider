# -*- coding: utf-8 -*-
"""乙方匿名(A公司、某客戶、s9…)時,用 Gemini + Google 搜尋找「可能是誰」,附來源網址給人查。

年報沒有寫名字,查到的只是推測。所以:
  - 不會改「乙方全稱」,只寫在另外四欄:推測乙方、推測理由、推測來源網址、推測狀態
  - 沒有來源網址的推測一律不採用
  - 推測狀態一律是「待人工確認」。人打開網址確認後,自己改成「已確認」或「不對」
  - 寫論文時,推測的名字不能當成年報揭露的資料

用法(吃抽取結果的 CSV 或 Excel,另存新檔,不動原檔):
  python -m src.extract.find_hidden_party --in data/extracted/待複核.csv --limit 5     先試 5 筆
  python -m src.extract.find_hidden_party --in 資料.xlsx
沒有 GEMINI_API_KEY 時,只列出 Google 新聞的標題和網址,不猜名字。
"""
from __future__ import annotations

import argparse
import re
import sys
import time
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path

import pandas as pd
import requests

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
from src.settings import get_secret  # noqa: E402

NEW_COLUMNS = ["推測乙方", "推測理由", "推測來源網址", "推測狀態"]
HIDDEN = re.compile(r"^(?:[A-Za-z]{1,2}\d{0,3}|\d{1,3}|[甲乙丙丁戊己庚辛])$"
                    r"|^(?:[A-Za-z]{1,2}\d{0,3}|[甲乙丙丁戊己庚辛]|某\S{0,6}|[○〇ＯO*＊xX]{2,})\s*(?:公司|客戶|廠商|供應商|大廠|機構|銀行|集團)?$"
                    r"|^(?:客戶|廠商|供應商|加工廠|代工廠)\s*[A-Za-z甲乙丙丁]\d?$"
                    r"|不得揭露|不予揭露|未揭露|保密|匿名")
REAL_SHORT = {"HP", "LG", "TI", "GE", "GM", "BP", "NS", "SK"}   # 兩個字母但真的是公司名

PROMPT = """台灣上市櫃公司「{a}」({code})的年報「重要契約」有一筆沒有寫出對方名稱。
年報年度:{year}
契約類別:{kind}
契約內容:{content}
契約期間:{start} 到 {end}
年報寫的對方:{b}

請用 Google 搜尋公開新聞、公司公告、重大訊息,找出對方可能是哪一家公司或機構。
只有在公開資料同時提到「{a}」、時間相近、內容相符時才回答。找不到就回答「找不到」,不要猜。
只輸出兩行:
對方:<正式全稱,或 找不到>
理由:<一句話,說明哪個資料的時間和內容對得上>"""


def is_hidden(name) -> bool:
    s = unicodedata.normalize("NFKC", "" if name is None or pd.isna(name) else str(name)).strip()
    if re.sub(r"\s*(公司|集團)$", "", s).upper() in REAL_SHORT:
        return False
    return not s or s.lower() == "nan" or bool(HIDDEN.search(s))


def parse_answer(text: str, sources: list[str]) -> tuple[str, str]:
    a = re.search(r"對方\s*[::]\s*(.+)", text or "")
    b = re.search(r"理由\s*[::]\s*(.+)", text or "")
    name, why = (a.group(1).strip() if a else ""), (b.group(1).strip() if b else "")
    if not name or "找不到" in name:
        return "", why or "找不到"
    if not sources:
        return "", "模型有回答但沒有附來源,不採用"
    return name, why


def ask_gemini(row: dict, client=None) -> tuple[str, str, list[str]]:
    from google import genai
    from google.genai import types
    client = client or genai.Client(api_key=get_secret("GEMINI_API_KEY"))
    v = {k: ("" if pd.isna(row.get(c)) else row.get(c)) for k, c in dict(
        a="甲方全稱", code="甲方代碼", year="合作契約所屬年報年份", kind="合作契約類別", content="合作契約內容",
        start="合作契約起年", end="合作契約訖年", b="乙方全稱").items()}
    r = client.models.generate_content(
        model=get_secret("GEMINI_MODEL") or "gemini-flash-latest", contents=PROMPT.format(**v),
        config=types.GenerateContentConfig(tools=[types.Tool(google_search=types.GoogleSearch())], temperature=0))
    meta = r.candidates[0].grounding_metadata if r.candidates else None
    src = [c.web.uri for c in (meta.grounding_chunks or []) if c.web and c.web.uri] if meta else []
    name, why = parse_answer(r.text, src)
    return name, why, src[:5]


def news_only(row: dict) -> tuple[str, str, list[str]]:
    q = " ".join(str(row.get(c)) for c in ("甲方簡稱", "合作契約類別", "合作契約起年") if not pd.isna(row.get(c)))
    r = requests.get("https://news.google.com/rss/search", timeout=20, headers={"User-Agent": "Mozilla/5.0"},
                     params=dict(q=q, hl="zh-TW", gl="TW", ceid="TW:zh"))
    r.raise_for_status()
    items = ET.fromstring(r.content).findall(".//item")[:5]
    return "", "沒有金鑰,只列新聞:" + "|".join(i.findtext("title") or "" for i in items), [i.findtext("link") or "" for i in items]


def fill(df: pd.DataFrame, finder, limit: int = 0, pause: float = 5) -> pd.DataFrame:
    df = df.copy()
    for c in NEW_COLUMNS:
        if c not in df.columns:
            df[c] = ""
        df[c] = df[c].astype(object).where(df[c].notna(), "")
    todo = [i for i in df.index if is_hidden(df.at[i, "乙方全稱"]) and not df.at[i, "推測狀態"]]
    print(f"{len(df)} 筆中有 {len(todo)} 筆乙方匿名,還沒查過")
    for n, i in enumerate(todo[:limit] if limit else todo, 1):
        try:
            name, why, src = finder(df.loc[i].to_dict())
        except Exception as e:  # noqa: BLE001
            print(f"  第 {n} 筆查詢失敗:{str(e)[:120]}")
            if "429" in str(e) or "RESOURCE_EXHAUSTED" in str(e):
                print("  額度用完,先存檔;明天用輸出檔再跑一次,會接著查。")
                break
            continue
        df.loc[i, NEW_COLUMNS] = [name, why, "\n".join(src), "待人工確認" if name else "查無"]
        print(f"  {n} {df.at[i, '甲方全稱']}|{df.at[i, '乙方全稱']} → {name or '查無'}")
        time.sleep(pause)
    return df


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--in", dest="src", required=True)
    ap.add_argument("--out", help="預設在原檔旁邊存成 _查匿名.xlsx")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    p = Path(a.src)
    df = pd.read_csv(p, encoding="utf-8-sig") if p.suffix.lower() == ".csv" else pd.read_excel(p)
    out = Path(a.out) if a.out else p.with_name(p.stem.replace("_查匿名", "") + "_查匿名.xlsx")
    fill(df, ask_gemini if get_secret("GEMINI_API_KEY") else news_only, a.limit).to_excel(out, index=False)
    print("已存到", out)


if __name__ == "__main__":
    main()
