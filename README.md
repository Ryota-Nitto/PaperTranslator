# Paper Translator

Paper Translator は英語の PDF を日本語に翻訳し、レイアウトをできるだけ保持したまま翻訳結果を PDF で出力するツールです。

## 概要

- macOS では、Finder の Automator クイックアクションから実行する方法を推奨します。
- Windows では、PowerShell または VS Code から実行できます。
- VS Code のエクスプローラーでも、PDF の右クリックメニューから翻訳できます。
- CLI からローカル PDF を直接翻訳することもできます。
- 翻訳には Google 翻訳を利用します。
- PDF 処理には `PyMuPDF` (`fitz`) を使用します。
- `pymupdf-layout` / `pymupdf4llm` が入っている場合は、ページ領域と読み順の解析に PyMuPDF Layout を優先して使います。

## 主要ファイル

- `translate_pdf.py`  - PDF のページレイアウトを解析し、英語テキストを日本語に翻訳して同じページ領域に描画します。

## 必要条件

- macOS（Automator クイックアクションを使う場合）
- Python 3.10+
- インターネット接続（翻訳時）

日本語の描画には、macOS で利用できる場合はヒラギノ明朝 ProN を使い、Windows では PyMuPDF 内蔵の日本語フォントを使います。フォントの追加インストールは不要です。

## Windows の PowerShell から使う

### 1. Python とソースコードを準備する

Python 3.10 以上をインストールし、PowerShell で `py -3 --version` を実行してバージョンを確認します。

ソースコードを Git で取得する場合は、次を実行します。

```powershell
git clone https://github.com/Ryota-Nitto/PaperTranslator.git
Set-Location .\PaperTranslator
```

GitHub から ZIP をダウンロードした場合は、展開して `pyproject.toml` があるフォルダを PowerShell で開きます。

### 2. 仮想環境を作成してインストールする

`pyproject.toml` があるフォルダで次を実行します。

```powershell
py -3 -m venv .venv
& ".\.venv\Scripts\python.exe" -m pip install -e .
```

`py` が見つからない場合は、`python --version` で Python 3.10 以上であることを確認し、仮想環境を作るコマンドを `python -m venv .venv` に置き換えてください。以降は仮想環境内の実行ファイルを直接使います。

### 3. PDF を翻訳する

```powershell
& ".\.venv\Scripts\translate.exe" --help
& ".\.venv\Scripts\translate.exe" "C:\Users\YourName\Documents\input.pdf"
```

`--help` でインストールを確認できます。2 行目のパスを翻訳したい PDF のパスに置き換えてください。元の PDF と同じフォルダに `元のファイル名_ja.pdf` が作成され、原文と日本語訳が横並びに表示されます。

## macOS の Automator クイックアクションから使う

Finder で PDF を選び、右クリックメニューから翻訳できます。

### 1. インストール

リポジトリのルートで次を実行します。

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -e .
python3 scripts/install_quick_action.py
```

これにより `~/Library/Services/Paper Translator.workflow` が作成されます。ワークフローはこのリポジトリ内のスクリプトを絶対パスで参照するため、インストール後にリポジトリを移動した場合は、同じコマンドを再実行してください。

### 2. Finder から翻訳

1. Finder で翻訳する PDF を選択します。複数の PDF もまとめて選択できます。
2. 右クリックし、「クイックアクション」→「Paper Translator」を選びます。
3. 実行中はメニューバーに `PDF n/N` 形式で進捗が表示されます。
4. 元の PDF と同じフォルダに `元のファイル名_ja.pdf` が作成され、完了後にプレビュー.app で開きます。

出力 PDF は、原文ページと日本語ページを横並びにした 2 ページ/枚レイアウトです。

### 更新と再インストール

リポジトリを更新した後は、依存関係とクイックアクションを再インストールします。

```bash
git pull
source .venv/bin/activate
python3 -m pip install -e .
python3 scripts/install_quick_action.py
```

### ログとトラブルシューティング

実行ログは `~/Library/Logs/PaperTranslator/quick-action.log` に保存されます。
Google 翻訳に接続できない場合や日本語訳を描画できない場合は、エラーを通知します。既存の `_ja.pdf` はそのまま残ります。

「Paper Translator」が Finder に表示されない場合は、次の順に確認してください。

1. `python3 scripts/install_quick_action.py` を再実行する。
2. `/System/Library/CoreServices/pbs -update` を実行し、macOS のサービス一覧を更新する。
3. Finder を再起動するか、macOS に再ログインする。
4. macOS の「システム設定」で、Finder のクイックアクションとして「Paper Translator」が有効になっているか確認する。

## VS Code のエクスプローラーから使う

デスクトップ版 VS Code 1.74 以降で、ローカルの PDF を翻訳できます。リポジトリのルートでセットアップします。

### Windows

[PowerShell のセットアップ](#2-仮想環境を作成してインストールする)を済ませ、同じフォルダで次を実行します。

```powershell
$extensions = Join-Path $HOME ".vscode\extensions"
$target = (Resolve-Path -LiteralPath ".\vscode_extension").Path
New-Item -ItemType Directory -Force -Path $extensions | Out-Null
New-Item -ItemType Junction -Path (Join-Path $extensions "ryota-nitto.paper-translator-0.1.0") -Target $target
```

### macOS

仮想環境をセットアップ済みの場合は、`mkdir` から実行してください。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e .
mkdir -p "$HOME/.vscode/extensions"
ln -s "$PWD/vscode_extension" "$HOME/.vscode/extensions/ryota-nitto.paper-translator-0.1.0"
```

### 翻訳を実行する

VS Code で `Developer: Reload Window` を実行し、エクスプローラーで PDF を右クリックして「PDF を日本語に翻訳」を選びます。複数の PDF を選択すると順番に翻訳し、各 PDF と同じフォルダに `_ja.pdf` を保存します。翻訳ログは「出力」パネルの `Paper Translator` チャンネルで確認できます。

リポジトリを移動した場合は、新しい場所を指すようにジャンクションまたはシンボリックリンクを作り直してください。

## オプション: PyMuPDF Layout を使う

PyMuPDF Layout によるページレイアウト解析を有効にする場合は、仮想環境内で次を実行します。

```bash
python3 -m pip install -e ".[layout]"
```

`pymupdf-layout` は Python 3.10+ が必要です。未インストールまたは実行時に利用できない場合は、通常の PyMuPDF テキストブロック解析に自動で戻ります。

## オプション: CLI で使う

macOS では仮想環境を有効にして翻訳を実行します。Windows の実行方法は[PowerShell の手順](#windows-の-powershell-から使う)を参照してください。

```bash
source .venv/bin/activate
translate input.pdf
```

- `input_ja.pdf` が自動生成されます。出力PDFは原文ページと日本語ページを横並びにした2ページ/枚レイアウトです。
- 出力先を指定したい場合は `translate input.pdf output.pdf` と実行します。

開発用にインストールせず直接実行する場合:

```bash
python translate_pdf.py input.pdf
```

## 注意点

- PyMuPDF Layout は独自ライセンスのパッケージです。利用条件を確認したうえで `.[layout]` extra を入れてください。
- 大きな PDF や長いページは翻訳に時間がかかる場合があります。
- 既存のレイアウトや表、数式などは完全には再現できない場合があります。

## 連絡

このプロジェクトはローカルで PDF を翻訳するためのツールキットです。必要に応じて依存関係や環境設定を追加してください。
