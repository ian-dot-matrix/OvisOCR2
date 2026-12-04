# 水陸樂捐表 OCR：Google Cloud OCR API 使用說明（給 FDE 工程師）

本文件說明兩個 OCR API 的呼叫方式、資料處理規則，以及兩者的並排測試方法。

## 專案資訊

| 項目 | 值 |
|---|---|
| GCP 專案 ID | `ljm-shuilu-ocr` |
| 專案編號 | `442363174097` |
| 帳單 | 已連結 |
| 已啟用的 API | Cloud Vision API、Cloud Document AI API |

---

## 一、必須遵守的資料處理規則

樂捐表含有功德主姓名、金額等個資，以下規則適用於兩個 API。

1. **只能用同步（線上）呼叫。**
   - Vision：只用 `images:annotate`（或 `files:annotate`）。**禁止** `asyncBatchAnnotateImages`、`asyncBatchAnnotateFiles`。
   - Document AI：只用 `:process`（`process_document`）。**禁止** `:batchProcess`（`batch_process_documents`）。
   - 影像一律以 base64／bytes 直接放在請求內，**不要**使用 `gs://` 路徑。
   - 原因：同步呼叫的影像只在記憶體中處理、不寫入磁碟；非同步或批次呼叫會讓影像在 Google 端短暫落地（Vision 數小時、Document AI 最長一天）。
2. **Log 不得含個資。** 不得把影像的 base64、辨識出的姓名、金額寫進 log、例外訊息或終端機輸出。Log 只記樣本編號、成功與否、字元數、confidence。
3. **憑證不得外流。** API 金鑰與登入憑證放在環境變數或密鑰管理工具，不得 commit 進 repo，不得貼在群組或文件裡。
4. **用完即釋放。** 處理完的影像 buffer 與原始回應，在程式中明確釋放，不要長期快取。

---

## 二、Cloud Vision API（`DOCUMENT_TEXT_DETECTION`）

### 認證

- 使用 API 金鑰：`shuilu-ocr-vision-fde`，只能呼叫 Cloud Vision API。
- **金鑰：由 Kael 另行私訊提供。** 請存成環境變數 `VISION_API_KEY`。

### 呼叫方式

- 端點：`POST https://vision.googleapis.com/v1/images:annotate`
- 金鑰：放在 `x-goog-api-key` 標頭（或 `?key=` 參數）
- Feature：`DOCUMENT_TEXT_DETECTION`，`model` 設 `"builtin/latest"`
- `languageHints`：不設（Google 建議留空，讓模型自動偵測語言）

`vision_request.json`：

```json
{
  "requests": [
    {
      "image": { "content": "<BASE64_IMAGE>" },
      "features": [
        { "type": "DOCUMENT_TEXT_DETECTION", "model": "builtin/latest" }
      ]
    }
  ]
}
```

```bash
curl -X POST "https://vision.googleapis.com/v1/images:annotate" \
  -H "x-goog-api-key: ${VISION_API_KEY}" \
  -H "Content-Type: application/json; charset=utf-8" \
  -d @vision_request.json
```

Python（`pip install google-cloud-vision`）：

```python
import os
from google.cloud import vision

client = vision.ImageAnnotatorClient(
    client_options={"api_key": os.environ["VISION_API_KEY"]}
)

with open(path, "rb") as f:
    image = vision.Image(content=f.read())

feature = vision.Feature(
    type_=vision.Feature.Type.DOCUMENT_TEXT_DETECTION,
    model="builtin/latest",
)
response = client.annotate_image({"image": image, "features": [feature]})
if response.error.message:
    raise RuntimeError(response.error.message)

annotation = response.full_text_annotation  # pages → blocks → paragraphs → words → symbols，皆有 bounding box 與 confidence
```

### 注意事項

- `builtin/latest` 會隨 Google 更新而改變行為。若需要結果可重現，改用 `builtin/stable`（預設值）。
- 回應的座標值若為 0 會被省略，解析 bounding box 時要補 0。

---

## 三、Document AI Enterprise Document OCR

### 處理器資訊

| 項目 | 值 |
|---|---|
| 處理器名稱 | `shuilu-ocr-enterprise` |
| 處理器 ID | `a1a1f1972651655c` |
| 區域 | `asia-southeast1`（新加坡） |
| 使用版本 | `pretrained-ocr-v2.1.1-2025-01-31`（Release Candidate／預覽版） |

> **注意：** 這個處理器的「預設版本」是 2020 年的 `pretrained-ocr-v1.0-2020-09-23`。請一律呼叫下方**指定 v2.1.1 版本**的網址，不要用不帶版本的預設端點。新加坡區域沒有 v2.1 穩定版，只有 v1.0 穩定版和 v2.1.1 預覽版。

### 認證

Document AI **不支援 API 金鑰**，必須用 Google 帳號認證。

1. 把你的 Google 帳號 email 提供給 Kael，開通以下兩個角色後才能呼叫：
   - `roles/documentai.apiUser`（Document AI API 使用者：只能呼叫處理器，不能修改或刪除）
   - `roles/serviceusage.serviceUsageConsumer`（讓配額記到這個專案）
2. 在你的電腦上設定 Application Default Credentials：

```bash
gcloud auth login
gcloud auth application-default login
gcloud auth application-default set-quota-project ljm-shuilu-ocr
```

### 呼叫方式

端點（同步）：

```
POST https://asia-southeast1-documentai.googleapis.com/v1/projects/442363174097/locations/asia-southeast1/processors/a1a1f1972651655c/processorVersions/pretrained-ocr-v2.1.1-2025-01-31:process
```

`docai_request.json`：

```json
{
  "rawDocument": {
    "mimeType": "image/jpeg",
    "content": "<BASE64_IMAGE>"
  },
  "processOptions": {
    "ocrConfig": {
      "enableImageQualityScores": true
    }
  }
}
```

```bash
curl -X POST \
  -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  -H "Content-Type: application/json; charset=utf-8" \
  -d @docai_request.json \
  "https://asia-southeast1-documentai.googleapis.com/v1/projects/442363174097/locations/asia-southeast1/processors/a1a1f1972651655c/processorVersions/pretrained-ocr-v2.1.1-2025-01-31:process"
```

Python（`pip install google-cloud-documentai`）：

```python
from google.api_core.client_options import ClientOptions
from google.cloud import documentai

LOCATION = "asia-southeast1"
client = documentai.DocumentProcessorServiceClient(
    client_options=ClientOptions(api_endpoint=f"{LOCATION}-documentai.googleapis.com")
)
name = client.processor_version_path(
    "442363174097", LOCATION, "a1a1f1972651655c", "pretrained-ocr-v2.1.1-2025-01-31"
)

with open(path, "rb") as f:
    raw = documentai.RawDocument(content=f.read(), mime_type="image/jpeg")

request = documentai.ProcessRequest(
    name=name,
    raw_document=raw,
    process_options=documentai.ProcessOptions(
        ocr_config=documentai.OcrConfig(enable_image_quality_scores=True)
    ),
)
document = client.process_document(request=request).document  # 同步呼叫

# document.text：全文
# document.pages[].lines / tokens：以 layout.text_anchor 的起訖 offset 對回 document.text
# document.pages[].image_quality_scores：頁面品質分數（模糊、反光等）
```

### 可選設定

| 設定 | 用途 | 備註 |
|---|---|---|
| `enableImageQualityScores` | 回傳頁面品質分數，可把模糊、反光的掃描件挑出來人工處理 | 會增加與 OCR 本身差不多的延遲 |
| `hints.languageHints` | 指定語言，例如 `["zh-Hant"]` | 測試時先不設，再加一組有設的對照 |
| `disableCharacterBoxesDetection` | 關閉「方框內字元」偵測器 | 預設開啟，對格線欄位通常有幫助；只有在格內字辨識變差時才關 |
| `premiumFeatures.enableSelectionMarkDetection` | 勾選框偵測 | 每千頁另加 $6；我們已用自己的座標程式判斷勾選框，**不需要開** |

### 限制

- 同步呼叫：每次最多 15 頁、20 MB。
- 支援 JPEG、PNG、BMP、PDF、TIFF、GIF。
- 若要把回應轉成 Vision 的格式方便比對，可用官方的 [Document AI Toolbox](https://docs.cloud.google.com/document-ai/docs/toolbox) 轉換工具。

---

## 四、兩者比較

| | Vision `DOCUMENT_TEXT_DETECTION` | Document AI Enterprise OCR |
|---|---|---|
| 資料處理（同步呼叫） | 記憶體處理，不寫入磁碟；Google 暫存請求中繼資料（時間、大小） | 同左 |
| 用客戶資料訓練模型 | 不會 | 不會 |
| 基本價格 | 每千張 $1.50（每月前 1,000 張免費） | 每千頁 $1.50（每月前 1,000 頁免費）；附加功能每千頁另加 $6 |
| 處理區域 | 全球，或指定美國、歐盟端點 | asia-southeast1（新加坡） |
| 模型版本 | `builtin/latest` 會隨更新變動；`builtin/stable` 較穩定 | 在網址中指定版本（本案為 v2.1.1 預覽版），不會被自動換掉 |
| 掃描品質把關 | 無 | 有頁面品質分數 |
| 認證 | API 金鑰 | Google 帳號（IAM） |

以每年約 13,000 張計算，兩者的 OCR 費用都只有十幾到二十美元，差異可以忽略。繁體中文手寫的辨識效果，兩者都沒有公開數據，只能靠實測決定。

---

## 五、並排測試（A/B）做法

**目標：** 決定正式上線用 Vision 還是 Document AI。只有在 Document AI 的手寫辨識明顯較準時才換。

1. **樣本：** 30 到 50 張真實樂捐表，涵蓋不同年度表頭版本，以及工整、潦草的筆跡。
2. **正解：** 人工建立每張的欄位正解（日期、原樂捐表編號、功德主姓名 1／2、外壇功德主、自由樂捐總額、姓名）。正解檔只存在本機受控的位置，測試結束後刪除。
3. **執行：** 同一張影像、同樣的前處理，分別呼叫
   - Vision：`DOCUMENT_TEXT_DETECTION` + `builtin/latest`
   - Document AI：v2.1.1，`enableImageQualityScores: true`，不設語言提示
   - （選做）Document AI 再加一組 `languageHints: ["zh-Hant"]`
4. **對應欄位：** 用現有的座標程式切出各欄位區域，再以 bounding box 把兩邊的 OCR 文字對應到欄位。
5. **指標：**
   - 各欄位完全正確率
   - 姓名欄的字元錯誤率（CER）
   - 金額、日期的數字完全一致率
   - 每張平均回應時間
6. **回報：** 以「欄位 × API」表格呈現結果；錯誤案例只列樣本編號與錯誤類型，**不要**在報告中寫出真實姓名或金額。

**判斷原則：**
- Document AI 在手寫姓名上明顯較準 → 改用 Document AI（新加坡區域處理是額外好處；但需留意 v2.1.1 仍是預覽版）。
- 兩者差不多 → 留在 Vision，減少一次整合工作。

---

## 參考資料

- [Cloud Vision API Data Usage FAQ](https://docs.cloud.google.com/vision/docs/data-usage)
- [Detect handwriting in images – Cloud Vision](https://docs.cloud.google.com/vision/docs/handwriting)
- [Cloud Vision pricing](https://cloud.google.com/vision/pricing)
- [Document AI security and compliance](https://docs.cloud.google.com/document-ai/docs/security)
- [Enterprise Document OCR](https://docs.cloud.google.com/document-ai/docs/enterprise-document-ocr)
- [Document AI processor list](https://docs.cloud.google.com/document-ai/docs/processors-list)
- [Document AI pricing](https://cloud.google.com/document-ai/pricing)
- [Manage API keys – Google Cloud authentication](https://docs.cloud.google.com/docs/authentication/api-keys)
