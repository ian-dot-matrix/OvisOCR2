# 法會捐款表辨識 — 模板鎖定辨識

靈鷲山各法會紙本捐款／認捐表的表單辨識：從水陸空大法會「內壇樂捐表」起家，現已涵蓋水陸先修、
清明等法會的認捐表；一年 20 多場法會，每場可有一種以上的印刷版式（例：2025 先修三另有緬甸地震專用表）。
**每種版式一份模板**：在網頁「模板」頁校準後發佈，同版式的表單都對位到該模板的座標系；新增表種不必改程式。
對不上任何已登錄模板（格線結構＋表頭識別區）的影像一律拒收，不做通用 OCR 猜測。

## 應用程式（地端版／雲端版，測試開發中，尚未打包）

依信服部回覆信的需求做成的桌面用網頁應用：上傳掃描檔或**直接指定本機資料夾**（含子資料夾、PDF 逐頁拆）→ 自動對位 → **先遮蔽身分證字號** →
逐欄辨識 → 低信心欄位標紅交人工確認 → 匯出 CSV/JSON；並內建同批盲測的四指標評測
（精準度／需覆核比例／速度／成本）。同一套程式以啟動參數決定版本：

| 版本 | 啟動 | 需要 |
|---|---|---|
| 地端版 | `python -m app --engine local` | torch + `models/OvisOCR2` 權重（資料不離機） |
| 雲端版 | `python -m app --engine cloud` | `.env` 的 `OPENROUTER_API_KEY`（不需 torch、不需權重） |
| 評測版 | `python -m app --engine both` | 兩者皆備；多一個「混合」引擎（雲端讀勾選/金額/日期/編號，地端讀姓名） |

雲端版與評測版另可選 **Google Document AI** 引擎（`docai`，處理器 `pretrained-ocr-v2.1.1`）：
需先 `gcloud auth application-default login` 並設定配額專案（見 `shuilu-ocr-fde-guide.md`），
不收 API 金鑰。只用同步 `:process`、影像 base64 內嵌（Google 端不落地）；它只回傳整頁文字與字框，
依模板座標把每個字分配到欄位，勾選欄改由地端墨跡密度判定，之後與 Gemini 走同一套規則與評分。
預設 2 讀（原圖＋對比強化，不一致即送覆核），每讀 US$0.0015。
2026-10 A/B（2005 欄，以覆核值為基準）：Gemini 95.2%／靜默 1.7%，Document AI 78.8%／靜默 4.1%、
姓名字元錯誤率 42.6% —— 定位為對照與低成本選項，不是預設引擎。Cloud Vision 只在 `tests/google_ab.py` 使用。

```bash
source .venv/bin/activate
uv pip install fastapi uvicorn python-multipart pydantic python-dotenv pymupdf pillow-heif
cp .env.example .env            # 填入 OpenRouter 金鑰「信眾服務部-OCR-隱私端點」
python -m app --engine both --open   # → http://127.0.0.1:8765
```

雲端版預設模型 `google/gemini-3.8-flash`（OpenRouter），請求固定帶 `provider.zdr=true`、
`data_collection=deny`、JSON schema 結構化輸出、推理內容不回傳；每張回傳實際費用。
金鑰只存在後端（環境變數或 `data/settings.json`），前端只看得到末四碼。

**隱私設計（對應信件第三點）**

1. 對不上模板的影像直接拒收，不落地、不外送。
2. 身分證字號區域塗灰後才存檔，任何引擎都不辨識、不儲存；原始上傳檔處理完即刪除。
3. 外送影像只裁到模板欄位聯集範圍；「強化」等級再塗灰四個姓名欄，姓名改由人工填寫或地端模型辨識（混合模式）。
4. 覆核頁每一張都可檢視「實際外送影像」。
5. 資料依保存天數自動刪除，設定頁可一鍵清除全部。

**評測（對應信件第四、五點）**：同一批影像可用「重跑」交給另一個引擎（可標記盲測），
評測頁以真值檔（CSV 範本可下載）或覆核確認值為基準，並排精準度、靜默錯誤、需覆核比例、
每張秒數與吞吐、每張費用與年成本推估、外送範圍與供應端。

**目前驗證狀態**：地端路線已用三張實填樣本跑過，結果與 CLI 版完全一致（身分證字號已排除）。
雲端路線的 HTTP／JSON／費用／錯誤處理是用 `tests/fake_openrouter.py` 假伺服器測通的，
**尚未用真實金鑰對 OpenRouter 發過請求**；拿到金鑰後第一件事是在設定頁「檢查金鑰」再跑一張。
Document AI 引擎的網頁端串接同樣以 `tests/fake_docai.py` 測通（假字格點，不代表辨識能力）：
`python tests/fake_docai.py 8798`，再以 `DOCAI_ACCESS_TOKEN=test OCR_DOCAI_BASE_URL=http://127.0.0.1:8798/v1` 啟動 app。

```
app/server.py            FastAPI：批次、覆核、匯出、評測、設定
app/runner.py            批次流程：對位 → 遮蔽 → 存檔 → 引擎 → 共用規則後處理
app/engines/local_engine.py   包 src/run.py（延遲載入 torch）
app/engines/cloud_engine.py   OpenRouter Gemini：外送遮蔽影像、多讀共識、費用；build_fields 為所有雲端引擎共用
app/engines/google_engine.py  Google Document AI（網頁端）與 Cloud Vision（僅 A/B 腳本）：字框 → 欄位
app/imaging.py           解碼（PNG/JPG/PDF/HEIC）、遮蔽、外送裁切
app/formtpl.py           模板登錄：載入 template/*.json、法會（event）正規化
app/tpledit.py           模板編輯器後端：草稿、校準、互撞測試、發佈／新版／停用／刪除
app/scoring.py           四指標計分（口徑同 tests/score.py）
app/static/              前端（單頁、無建置）
src/rules.py             欄位規則層（自 run.py 抽出，不依賴 torch，兩引擎共用）
data/                    執行資料（遮蔽後影像、結果、覆核值、設定；已 gitignore）
```

## 執行環境

在 Apple Silicon（本機 M5 Max / 36GB / macOS 26.6）實測可跑。

- 模型：[`ATH-MaaS/OvisOCR2`](https://huggingface.co/ATH-MaaS/OvisOCR2)，0.9B（Qwen3.5-0.8B 底），權重 1.7GB
- **官方建議的 `vLLM + gdn_prefill_backend="triton"` 是 CUDA 路線，macOS 不可用**，本專案改走 `transformers` + MPS
- torch 2.13 / transformers 5.16（原生支援 `Qwen3_5ForConditionalGeneration`）
- 模型載入 0.6s，單張 24–30s（每欄 3 個前處理變體，失敗欄位再升級重試）

```bash
uv venv --python 3.12 .venv && source .venv/bin/activate
uv pip install torch torchvision transformers accelerate pillow opencv-python numpy huggingface_hub opencc-python-reimplemented
python -c "from huggingface_hub import snapshot_download; snapshot_download('ATH-MaaS/OvisOCR2', local_dir='models/OvisOCR2')"
```

## 用法

以下是早期單一表種（內壇樂捐表）時代的 CLI 流程，`src/run.py` 預設用 `template/neitan_renew_v1.json`；
其他表種請用上面的網頁應用。

```bash
source .venv/bin/activate
PYTHONPATH=src python src/calibrate.py          # 空白表校準（改 ROI 後才需重跑）
PYTHONPATH=src python src/run.py                # 辨識 待識別資料/*.png → out/result.json
PYTHONPATH=src python src/review.py             # → out/review.html 人工覆核頁
PYTHONPATH=src python src/compare.py            # → out/compare/*.png 比較圖
PYTHONPATH=src python tests/score.py            # 對地面真值計分（需自備 tests/gt.json）
```

## 為什麼這樣設計

通用 OCR 對這種表最大的問題是「錯了看不出來」。本專案把辨識拆成
**對位 → 欄位裁切 → 受約束辨識 → 多重驗證**，每一關都能獨立否決結果。

**1. 用印刷表格線對位，不用特徵點匹配**
表格外框與列線是這張表最穩定的結構。以「表左/表右」定 x 軸、「表上緣→金額列下緣」
定 y 軸，並用長寬比預測列線位置後做最小平方擬合。三張測試圖 `table_w` 與 `y_unit`
完全一致，僅 y 偏移不同。對位前先用長橫線的主導角度自動糾偏，可容忍 **±12° 傾斜**。

**2. 每個欄位有型別，型別決定合法字集**
`cjk_num`（金額大寫）**不接受阿拉伯數字** —— 這條規則直接擋掉模型把印刷刪節線
吐成 `1` 而污染金額的錯誤。`roc_id` 走身分證檢查碼驗證。打勾用影像密度判定，不進 OCR。

**3. 三個獨立訊號互相制衡**

| 訊號 | 抓什麼 | 實例 |
|---|---|---|
| 三變體共識 | 模型不穩定 | img3 民國年 7 個變體只 1 個讀對 → 信心 0.14 |
| 連通元件字數 | 模型漏字／多字 | img1「22」被讀成「2」，字數測得 2 → 逐字切開重讀，救回 22 |
| 跨區域交叉校驗 | 單一區域誤判 | 同組人名在內壇/外壇各出現一次，單區誤判可由逐字投票救回 |

**4. 不確定就說不確定**
跨區投票勝出字元同意度低於 0.65 視同僵持，標記待覆核而非硬選。
影像被裁切導致欄位未入鏡時回報 `out_of_frame`，不拿殘缺條帶硬 OCR。

## 實測結果

以下是 CLI 地端路線在內壇樂捐表上的結果；以 3 張實際填寫的表單驗證（表單含個資，未隨版本庫發布）：

**69 欄位 / 68 正確（98.6%）／靜默錯誤 0。**

唯一一筆錯誤是某個手寫人名的姓氏誤判，系統以
`兩區讀法僵持 6:5` 標記待人工確認 —— 錯誤有被攔下，沒有靜默混入資料。
日期與金額（各 3/3 全對）是這張表的兩個關鍵欄位，兩者皆有多重驗證把關。

評估口徑以【靜默錯誤】為主：答錯又沒被旗標攔下的數量。
`tests/score.py` 在靜默錯誤 > 0 時以非零碼結束，可直接掛 CI。

> 驗證用的 `tests/gt.json`（人工判讀真值）含真實姓名與身分證字號，
> 未納入版本庫。要跑 `tests/score.py` 需自行依該格式建立真值檔。

## 比較圖

`out/compare/` 下四張 PNG：

- `00_總覽.png` — 三張表的關鍵欄位並排，含整體正確率長條（綠=正確、黃=錯誤但已標記、紅=靜默錯誤）
- 每張表各一張 — 上半為原件並依狀態上色框出各欄位（綠通過／藍跨區調解／紅需覆核／橙未入鏡／灰空白），
  下半逐欄列出「手寫原件 → 辨識值 → 人工真值 → 判定」

錯誤在兩個地方同時可見：表格列標紅，且原件上對應的框也是紅色。

## 已知限制

- **只認已登錄的表。** 每種印刷版式都要有自己的模板；換版本、換表種、同一場法會多一種表，都要在「模板」頁新增
  （CLI 則改 `src/calibrate.py` 的 `PX` 後重跑）。
- **測試影像是表單上半部的截圖**，`姓名/身分證字號` 列在 8.56.59 未入鏡；完整紙本掃描
  可涵蓋更多欄位，但下半部欄位的 ROI **尚未以完整表單校準過**。
- **寫在設計欄位外的邊緣加註無法保證擷取。** 8.57.16 有 5 組手寫編號散落表頭，
  系統擷取 4 組，第 5 組緊貼法會 logo 邊界，放大 3 倍仍讀不出（已標記 `partial_len_mismatch`）。
- 模型原生輸出簡體字，已用 OpenCC `s2twp` 轉正體；罕用字轉換有殘留風險。
- 手寫人名仍是最弱環節。交叉校驗只在人名出現兩次時有效（內壇+外壇皆填寫）。

## 專案結構

```
template/*.json           模板：每種版式一份（正規化 ROI + 型別 + 值域 + 法會 + 識別區）；
                          neitan_v1.json.legacy 為最初的內壇樂捐表模板（22 欄位）
src/calibrate.py          空白表校準 → 產生模板
src/align.py              糾偏 + 表格線對位 + 不符即拒收
src/fields.py             欄位型別解析、驗證、打勾偵測、連通元件字數
src/engine.py             OvisOCR2 推論（MPS、重複輸出截斷、多變體、逐字辨識）
src/rules.py              欄位規則層（投票、約束、整表後處理；不依賴 torch）
src/run.py                主流程：共識投票、約束重試、交叉校驗
src/review.py             人工覆核頁（HTML）
src/compare.py            比較圖：原件框選 + 手寫/辨識/真值/判定 逐欄對照（PNG）
src/roi_picker.py         互動量測工具：滑鼠框選/點選直接印出像素座標（新表校準用）
src/roi_probe.py          已填座標的目視校驗（裁切拼圖，確認框沒歪）
tests/gt.json             人工判讀地面真值（含個資，未納入版本庫）
tests/score.py            計分（靜默錯誤 >0 則 exit 1）
```

## 換新表單怎麼做

> **建議用網頁的「模板」頁**（`app/static/tpleditor.js`，後端 `app/tpledit.py`）：上傳樣本 → 複製最像的
> 既有模板 → 拖曳調整欄位框（吸附格線）、點選錨定列線 → 框選表頭**識別區** → 加入實際填寫過的樣本 →
> **互撞測試** → 發佈，不必寫校準腳本。格線相同的不同法會／年度靠識別區（表頭印刷字樣比對）區分；
> 發佈前必須通過互撞測試（不誤收其他模板的樣本、也不被其他模板誤收）。已發佈的模板不再修改，
> 要改就「建立新版」，舊版停用但保留給舊紀錄（唯一例外：法會標記可在清單上直接改，它不影響對位）。
> **每個批次必須先選法會**（年度＋類型＋場次），只在該法會的模板之間判斷；混進來的別場法會表單會被拒收，
> 並註明它看起來屬於哪一場。所以模板一定要標法會，同一場法會的模板要標得一樣（場次「3」「第3場」會自動
> 統一成「第三場」）。
>
> **同一場法會有兩種以上的表**（例：2025 先修三的一般表 A 與緬甸地震表 B）：各建一個模板、標同一個法會即可。
> 這種表通常表頭印得一模一樣，所以：
> - **識別區要框各表獨有的印刷字**，不要只框表頭。例：A 表框左側「牌位內容」直排字（A 表樣本 0.94–1.00、
>   B 表 0.32），B 表框緬甸那行說明文字。
> - **錨定列線挑對方沒有的線。** 兩表共用的區塊（緣金總額、捐贈者資料、信用卡）的列線在對方表上也對得上，
>   加再多也分不開；A 表 v2 多加了三條線仍誤收 B 表，就是因為其中兩條在 B 表上也有。v3 改用 A 表獨有的
>   牌位內容區列線（9 條，至少對上 7 條）才分開。
> - 互撞測試失敗時看失敗列的 `rows_matched` 與 `identity` 分數：是列線太寬鬆還是識別區分不出來，修法不同。
>
> 以下是原本的腳本流程，供沒有網頁時使用。

1. 拿一張**空白表**掃描，放進 `待識別資料/`
2. `python src/roi_picker.py 待識別資料/新表.png --mode point`，
   依序點「表左緣→表右緣→表上緣→金額列下緣」，印出的座標填進
   `src/calibrate.py` 的 `AX0/AX1/AY0/AY1`
3. `python src/roi_picker.py 待識別資料/新表.png --mode box`，拖曳框選每個欄位、
   逐一輸入欄位名稱，印出的 `"欄位名": (x1,y1,x2,y2),` 直接貼進 `PX`
4. 在 `FIELDS` 指定每欄的型別、值域、字數（`roi_picker.py` 只給座標，不推型別）
5. `python src/calibrate.py` 產生新模板
6. 用 `src/roi_probe.py` 目視覆核每個框有沒有裁歪，再拿去跑 `align.py`
