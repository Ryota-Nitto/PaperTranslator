# Paper Translator

Paper Translator は英語の PDF を日本語に翻訳し、レイアウトをできるだけ保持したまま翻訳結果を PDF で出力するツールです。

## 概要

- `translate_pdf.py` でローカル PDF の直接翻訳ができます。
- `server.py` は Flask サーバーを起動し、Chrome 拡張機能や他のクライアントから PDF をアップロードして翻訳できます。
- 翻訳には `deep-translator` の Google Translate を利用します。
- PDF 処理には `PyMuPDF` (`fitz`) を使用します。

## 主要ファイル

- `translate_pdf.py`  - PDF のページレイアウトを解析し、英語テキストを日本語に翻訳して同じページ領域に描画します。
- `server.py`        - PDF バイト列または URL から PDF を受け取り、翻訳 PDF を返す HTTP API を提供します。
- `chrome_extension/` - Chrome 拡張機能の関連ファイルを置く場所です（現時点では `icons/` を含みます）。

## 必要条件

- Python 3.8+
- macOS では日本語フォント `ヒラギノ明朝 ProN` 系を利用します。

## インストール

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -e .
```

サーバー機能も使う場合:

```bash
python3 -m pip install -e ".[server]"
```

## 使い方

### 1. CLI で直接翻訳

```bash
translate input.pdf
```

- `input_translated.pdf` が自動生成されます。
- 出力先を指定したい場合は `translate input.pdf output.pdf` と実行します。

開発用にインストールせず直接実行する場合:

```bash
python translate_pdf.py input.pdf
```

### 2. サーバー経由で翻訳

```bash
python server.py
```

- デフォルトで `http://127.0.0.1:5050` で起動します。
- `PORT` 環境変数でポートを変更できます。

```bash
PORT=8080 python server.py
```

#### エンドポイント

- `GET /health`  - サーバー稼働確認
- `POST /translate`  - `multipart/form-data` で PDF を送信
  - フィールド名: `pdf`
- `POST /translate-url`  - JSON ボディで PDF URL を送信
  - 例: `{"url": "https://example.com/document.pdf"}`

## 注意点

- `translate_pdf.py` は日本語フォントを明示的に指定しており、macOS 環境向けのパスを前提としています。
- 大きな PDF や長いページは翻訳に時間がかかる場合があります。
- 既存のレイアウトや表、数式などは完全には再現できない場合があります。

## 拡張

- `chrome_extension/` 以下に Chrome 拡張機能のマニフェストや UI を追加すると、ブラウザから直接翻訳 API を呼び出せるようになります。

## 連絡

このプロジェクトはローカルで PDF を翻訳するためのツールキットです。必要に応じて依存関係や環境設定を追加してください。
