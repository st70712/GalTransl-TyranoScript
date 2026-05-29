# GalTransl-TyranoScript

TyranoScript 引擎遊戲的文本導出/導入翻譯工具集。

## 環境設置

```bash
conda env create -f environment.yaml
conda activate galtransl-tyranoscript
```

需求：Python 3.11+（純標準庫，無額外依賴）

## 工具說明

### 1. extract_asar.py — 解包 .asar

從 Electron 的 `.asar` 封裝檔中提取遊戲資源。

```bash
python extract_asar.py resources/app.asar -o Game
```

### 2. export_script.py — 導出文本

掃描 `.ks` 腳本檔案，提取可翻譯文本並輸出為 JSON。

```bash
python export_script.py Game -o exported
python export_script.py Game -o exported -s  # 同時輸出按檔案分割的 JSON
```

輸出檔案：
- `exported/script.json` — 完整文本（含所有類型）
- `exported/untranslated_dialog.json` — 僅對話文本
- `exported/untranslated_all.json` — 所有待翻譯文本
- `exported/format_specification.json` — 格式說明（供 AI 翻譯參考）
- `exported/split/` — 按原始檔案分割的 JSON（使用 `-s` 選項）

### 3. import_script.py — 導入翻譯

將翻譯後的 JSON 回寫到 `.ks` 檔案中。

```bash
# 驗證翻譯檔案
python import_script.py validate exported/script.json

# 驗證翻譯檔案，並確認 source_file/location 仍對得上 Game 內的原文
python import_script.py validate exported/script.json --game-dir Game

# 嚴格模式：有任何驗證問題時回傳非 0 exit code
python import_script.py validate exported/script.json --game-dir Game --strict

# 導入翻譯（輸出到新目錄）
python import_script.py import exported/script.json Game -o Game_translated

# 導入時可調整對話自動換行（預設每行約 32 個全形字、每頁最多 2 行）
python import_script.py import exported/script.json Game -o Game_translated --dialog-wrap-width 32 --dialog-lines-per-page 2

# 比較原始與翻譯後的目錄
python import_script.py verify Game Game_translated
```

### 4. pack_asar.py — 打包 .asar

將修改後的遊戲目錄重新打包為 `.asar` 檔案。

```bash
python pack_asar.py Game_translated -o resources_translated/app.asar
```

## 翻譯工作流程

```
resources/app.asar
        │
        ▼ extract_asar.py
      Game/
        │
        ▼ export_script.py
    exported/script.json
        │
        ▼ (翻譯：手動 / AI / GalTransl)
    exported/script.json (填入 translated 欄位)
        │
        ▼ import_script.py import
    Game_translated/
        │
        ▼ pack_asar.py
    resources_translated/app.asar
        │
        ▼ 替換原始 app.asar 即可遊玩
```

## JSON 格式說明

每個文本條目包含以下欄位：

| 欄位 | 說明 |
|------|------|
| `index` | 唯一索引編號 |
| `source_file` | 來源 .ks 檔案路徑 |
| `location` | 精確位置（如 `Line42` 或 `Line15/glink.text`） |
| `original` | 原始文本 |
| `translated` | 翻譯文本（填入此欄位） |
| `context` | 語境分類（dialog/choice/chara_name/game_title/ui_text/display_text/save_title） |
| `speaker` | 說話者名稱（對話適用） |
| `code` | 類型代碼 |

## 支援的文本類型

- **dialog** (code=1)：對話與旁白
- **choice** (code=2)：選項按鈕文本（glink）
- **chara_name** (code=3)：角色顯示名稱（jname）
- **game_title** (code=0)：遊戲標題
- **ui_text** (code=4)：UI 介面文字
- **display_text** (code=5)：畫面顯示文字（ptext/mtext）
- **save_title** (code=6)：存檔標題

## 注意事項

- 文本中的 `[ruby text="xx"]` 等內嵌標記會被保留，翻譯時需維持標記結構
- 導入對話時會按原始 `.ks` 行保留 `[p]`、`[l]`、`[r]` 等顯示控制標記，並可用 `--dialog-wrap-width` / `--dialog-lines-per-page` 調整中文對話換行，避免文字超出對話框
- 建議導入前執行 `validate --game-dir Game`，檢查 `.ks` 檔案是否在導出後被增刪行或修改原文
- 導入時會自動保留原始檔案的編碼（UTF-8/Shift_JIS）和換行格式（CRLF/LF）
- 角色名稱翻譯需在所有出現處保持一致
