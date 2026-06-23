# Paper Translator

Paper Translator は英語の PDF を日本語に翻訳し、レイアウトをできるだけ保持したまま翻訳結果を PDF で出力するツールです。

## 概要

- `translate_pdf.py` でローカル PDF の直接翻訳ができます。
- 翻訳には `deep-translator` の Google Translate を利用します。
- PDF 処理には `PyMuPDF` (`fitz`) を使用します。
- `pymupdf-layout` / `pymupdf4llm` が入っている場合は、ページ領域と読み順の解析に PyMuPDF Layout を優先して使います。

## 主要ファイル

- `translate_pdf.py`  - PDF のページレイアウトを解析し、英語テキストを日本語に翻訳して同じページ領域に描画します。

## 必要条件

- Python 3.8+
- macOS では日本語フォント `ヒラギノ明朝 ProN` 系を利用します。

## インストール

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -e .
```

PyMuPDF Layout によるページレイアウト解析を使う場合:

```bash
python3 -m pip install -e ".[layout]"
```

`pymupdf-layout` は Python 3.10+ が必要です。未インストールまたは実行時に利用できない場合は、通常の PyMuPDF テキストブロック解析に自動で戻ります。

## 使い方

### CLI で翻訳

```bash
translate input.pdf
```

- `input_ja.pdf` が自動生成されます。出力PDFは原文ページと日本語ページを横並びにした2ページ/枚レイアウトです。
- 出力先を指定したい場合は `translate input.pdf output.pdf` と実行します。

開発用にインストールせず直接実行する場合:

```bash
python translate_pdf.py input.pdf
```

### macOS クイックアクション

Finder で PDF を選択し、右クリックメニューの「クイックアクション」から翻訳を実行できます。

```bash
python3 scripts/install_quick_action.py
```

インストール後:

1. Finder で PDF ファイルを選択します。
2. 右クリックして「クイックアクション」→「Paper Translator」を選びます。
3. 実行中はメニューバーに `PDF n/N` の形式でページ進捗が表示されます。
4. 同じフォルダに `*_ja.pdf` が作成され、完了後にプレビュー.appで開きます。

ログは `~/Library/Logs/PaperTranslator/quick-action.log` に保存されます。

## 注意点

- `translate_pdf.py` は日本語フォントを明示的に指定しており、macOS 環境向けのパスを前提としています。
- PyMuPDF Layout は独自ライセンスのパッケージです。利用条件を確認したうえで `.[layout]` extra を入れてください。
- 大きな PDF や長いページは翻訳に時間がかかる場合があります。
- 既存のレイアウトや表、数式などは完全には再現できない場合があります。

## 連絡

このプロジェクトはローカルで PDF を翻訳するためのツールキットです。必要に応じて依存関係や環境設定を追加してください。
