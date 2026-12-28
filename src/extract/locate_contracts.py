"""
從整本年報 PDF 裡,找出「重要契約」那一段的文字,不用把兩三百頁全部
丟給 LLM。

做法:找出所有「重要契約」標題,依標題後面有沒有表格欄名(契約性質、
當事人、起訖日期、主要內容、限制條款)評分,取最高的一處,再往後抓到
下一章為止。目錄頁後面沒有表格欄名,分數低,不會被選到。

【重要 bug 修正記錄,寫給以後維護的人看】
早期版本直接用 `'重要契約' in page_text` 判斷,結果在好幾家公司的
PDF 上完全抓錯頁(抓到目錄頁,或甚至抓不到)。追查後發現:部分
Word/InDesign 匯出的 PDF,中文字用的是 Unicode「CJK 相容表意文字」
區塊(U+F900-U+FAFF)的碼位,長得跟正常字一模一樣,但碼位不同,例如
「契」字在某些字型裡實際編碼是 U+F909 而不是標準的 U+5951,導致字串
比對永遠比不中。解法是先用 unicodedata.normalize('NFKC', text) 把這
些相容碼位轉回標準碼位,再做關鍵字比對。這個問題不只影響「重要契約」
四個字,理論上任何關鍵字比對(公司名稱、地名等)都可能中招,如果之後
遇到「明明肉眼看得到字,程式卻比對不到」的情況,先檢查是不是這個原因。
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

import pymupdf as fitz

SECTION_KEYWORD = "重要契約"
MAX_CONTINUATION_PAGES = 15
TABLE = re.compile(r"契約性質|契約類別|契約種類|契約對象|當\s*事\s*人|契約起[訖迄]|起[訖迄]日期|主要內容|限制條款")
WORDS = re.compile(r"契約|合約|協議|合同|授權|Agreement|License|租賃|借款|聯貸")
NONE = re.compile(r"並無|無重要|未簽訂|未有|除一般商業|^[:：]?無|[:：]無[。.]?")
NEXT = re.compile(r"^\s*(?:[壹貳參肆伍陸柒捌玖拾]{1,2}\s*[、.．]|第[一二三四五六七八九十]+章)\s*\S")  # 下一章標題


def _norm(text: str) -> str:
    """把 CJK 相容表意文字碼位轉回標準碼位,見上面的說明。"""
    return unicodedata.normalize("NFKC", text)


@dataclass
class LocatedSection:
    pdf_path: str
    pages: list[int]          # 0-indexed 頁碼,方便直接對應 fitz
    text: str
    likely_no_contract: bool  # True 代表原文聲明沒有重要契約(或只寫「請參閱財務報告」)


def pick(page_texts: list[str]) -> tuple[list[int], str, bool] | None:
    """在所有出現「重要契約」的地方裡,看標題後面接什麼來評分,挑最像正文的一處。
    目錄、章節頁也會出現這四個字,所以不能取第一個。"""
    txt, best = [_norm(t) for t in page_texts], None
    for i, t in enumerate(txt):
        lines = t.split("\n")
        for k, line in enumerate(lines):
            c = re.sub(r"\s", "", line)
            if SECTION_KEYWORD not in c or "...." in line or "…" in line or "‥" in line \
                    or re.search(r"[.．·]{3,}\s*\d+\s*$", line):
                continue
            after = "\n".join(lines[k + 1:k + 60]) + "\n" + (txt[i + 1][:1500] if i + 1 < len(txt) else "")
            heads = len({re.sub(r"\s", "", m.group(0)) for m in TABLE.finditer(c.split(SECTION_KEYWORD, 1)[1] + "\n" + after)})
            lead = re.match(r"^[（(]?[一二三四五六七八九十\d]{0,3}[)）、.．]?重要契約", c)
            score = heads * 10 + min(len(WORDS.findall(after)), 9) if (len(c) <= 30 or lead) else 0
            tail = re.sub(r"\s", "", c.split(SECTION_KEYWORD, 1)[-1] + "\n".join(lines[k + 1:k + 12]))[:400]
            none = not heads and bool(NONE.search(tail))
            if none:
                score = max(score, 6)
            if best is None or score > best[0]:
                best = (score, i, k, none)
    if best is None or best[0] < 5:
        return None
    _, i, k, none = best
    pages, parts = [i], ["\n".join(txt[i].split("\n")[k:])]
    if none:
        return pages, "\n".join(txt[i].split("\n")[k:k + 25]), True
    for j in range(i + 1, min(i + MAX_CONTINUATION_PAGES, len(txt))):
        lines = txt[j].split("\n")
        if not (len(WORDS.findall(txt[j])) >= 3 or TABLE.search(txt[j])):
            break
        cut = [q for q, line in enumerate(lines) if NEXT.search(line) and q > 0]
        if cut and WORDS.search("\n".join(lines[:cut[0]])):
            pages.append(j)
            parts.append("\n".join(lines[:cut[0]]))
            break
        pages.append(j)
        parts.append(txt[j])
    return pages, "\n".join(parts), False


def locate(pdf_path: str) -> LocatedSection | None:
    with fitz.open(pdf_path) as doc:
        r = pick([page.get_text() for page in doc])
    return LocatedSection(str(pdf_path), *r) if r else None


if __name__ == "__main__":
    import sys
    result = locate(sys.argv[1])
    if result is None:
        print("找不到「重要契約」關鍵字")
    else:
        print(f"頁碼(0-indexed): {result.pages}")
        print(f"疑似無契約聲明: {result.likely_no_contract}")
        print("---")
        print(result.text[:2000])
