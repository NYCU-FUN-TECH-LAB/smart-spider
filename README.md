# smart-spider:年報「重要契約」研發合作資料庫

從公開資訊觀測站抓年報 → 找出「重要契約」→ AI 整理成跟舊資料庫一樣的欄位 → 人檢查 → Excel。

| 你要做什麼 | 看這份 |
|---|---|
| 第一次用、不會寫程式 | [docs/照著做.md](docs/照著做.md) |
| 接手的人:流程、提示詞、判斷規則為什麼這樣定 | [docs/流程與提示詞.md](docs/流程與提示詞.md) |
| 用網頁版檢查結果 | [docs/使用手冊.md](docs/使用手冊.md) |
| 架設網頁版(做一次) | [docs/管理者設定手冊.md](docs/管理者設定手冊.md) |

## 五個步驟,各一行指令

```bash
python scripts/import_tej_companies.py --tej 公司基本資料.xlsx --industry 生技 醫療 --out config/companies.csv
python -m src.scraper.download_annual_reports --start-year 2022 --end-year 2023
python -m src.extract.run_pipeline --dir data/raw_pdfs
python -m src.extract.find_hidden_party --in data/extracted/待複核.csv
python scripts/compare_with_excel.py --ai data/extracted/待複核_查匿名.xlsx --human 人工整理.xlsx --year 2022 2023
```

## 哪些測過、哪些還沒

| 部分 | 狀況 |
|---|---|
| 下載年報 | 2026-12-28 用真實網站測 3 份:2023 年度 PDF、2003 年度 zip 都成功;1998 年度那份 zip 裡沒有 PDF,有留下檔案 |
| 找「重要契約」章節 | 41 份真年報中 38 份找到,起始頁和舊版相同;另 3 份找不到,要人工看 |
| Gemini 判讀契約 | 程式流程測過,**還沒有正式的正確率**。請用步驟 5 跟人工整理的 Excel 比對 |
| 查匿名乙方 | 呼叫格式測過,**還沒用真的金鑰跑過**。結果只是推測,一定要人工確認 |
| 雲端排程、網頁 | 要先照管理者手冊填金鑰。雲端主機可能被公開資訊觀測站擋,被擋就在自己電腦跑 |

## 2026-12-29 更新

- **修正:下載程式原本一家都抓不到。** 網站的連結是 `javascript:` 格式,舊版會直接當掉。
- **修正:年度差一年。** 舊版要 2023 年度,會抓到 2022 年度的年報。現在的年度跟舊資料庫的「合作契約所屬年報年份」一致。用舊版抓過的檔案,請翻封面核對年度。
- 可以放著跑:被網站擋會自己等,斷線會接著抓,Windows 不會自動睡眠,跑完給缺漏清單。
- 早期年報的 zip 會自動解開;Word、wdl 會留下來等人轉檔。
- 找「重要契約」:表格很長時不再截在第 6 頁;「無重要契約」的判斷改為只看標題後面那幾行。
- 新增:查匿名乙方、跟人工 Excel 比對、從 TEJ 匯出檔挑產業與比較每年名單變動。
- AI 整理改成每做完一份就存檔,額度用完隔天可以接著做。
- 補上原本缺的 `.github/workflows/update.yml`、`.env.example`、`.gitignore`。

## 限制

1. TEJ 沒有自動登入抓資料,要自己匯出 Excel。TEJ 是付費資料庫,**匯出檔不要放上公開的 GitHub**。
2. 掃描檔與亂碼 PDF 需要文字辨識(OCR),還沒做;會標「找不到重要契約章節」。
3. 「是否有合作方向」1–4 的定義是從舊資料反推的,要請老師確認(`config/schema.py`)。
4. 同一份契約在有效期內,每年的年報都會出現一次,這是刻意保留的。

測試:`python -m pytest tests -q`
