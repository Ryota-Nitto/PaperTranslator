#!/bin/zsh
set -u

SCRIPT_PATH="${0:A}"
REPO_DIR="${SCRIPT_PATH:h:h}"
PYTHON_BIN="$REPO_DIR/.venv/bin/python"
TRANSLATOR="$REPO_DIR/translate_pdf.py"
PROGRESS_APP="$REPO_DIR/scripts/paper-translator-progress-menubar"
LOG_DIR="$HOME/Library/Logs/PaperTranslator"
LOG_FILE="$LOG_DIR/quick-action.log"

mkdir -p "$LOG_DIR"

notify() {
  /usr/bin/osascript -e 'on run argv' \
    -e 'display notification (item 1 of argv) with title "PDF翻訳"' \
    -e 'end run' "$1" >/dev/null 2>&1 || true
}

open_in_preview() {
  local output_path="$1"
  if [[ -f "$output_path" ]]; then
    /usr/bin/open -a Preview "$output_path" >/dev/null 2>&1 || true
  fi
}

timestamp() {
  /bin/date "+%Y-%m-%d %H:%M:%S"
}

write_progress() {
  local state="$1"
  local current="$2"
  local total="$3"
  local progress_file="$4"
  print "${state}|${current}|${total}" > "$progress_file"
}

start_progress_menu() {
  local progress_file="$1"
  if [[ -x "$PROGRESS_APP" ]]; then
    "$PROGRESS_APP" "$progress_file" >/dev/null 2>&1 &
    print "[$(timestamp)] Started menu bar progress: pid=$!"
  else
    print "[$(timestamp)] Menu bar progress app not found: $PROGRESS_APP"
  fi
}

pdf_page_count() {
  local input_path="$1"
  if [[ -x "$PYTHON_BIN" ]]; then
    "$PYTHON_BIN" -c 'import fitz, sys; doc = fitz.open(sys.argv[1]); print(len(doc)); doc.close()' "$input_path" 2>/dev/null
  else
    print "..."
  fi
}

run_translate_with_progress() {
  local input_path="$1"
  local output_path="$2"
  local progress_file="$3"
  local total_pages="$4"
  local current_page="0"

  write_progress "RUNNING" "$current_page" "$total_pages" "$progress_file"

  "$PYTHON_BIN" -u "$TRANSLATOR" "$input_path" "$output_path" 2>&1 | while IFS= read -r line; do
    print -r -- "$line"

    if [[ "$line" =~ '^Pages: ([0-9]+)' ]]; then
      total_pages="${match[1]}"
      current_page="0"
      write_progress "RUNNING" "$current_page" "$total_pages" "$progress_file"
    elif [[ "$line" =~ '^\[([0-9]+)/([0-9]+)\]' ]]; then
      current_page="${match[1]}"
      total_pages="${match[2]}"
      write_progress "RUNNING" "$current_page" "$total_pages" "$progress_file"
    fi
  done

  return ${pipestatus[1]}
}

{
  print "[$(timestamp)] Quick Action started"

  if [[ ! -x "$PYTHON_BIN" || ! -f "$TRANSLATOR" ]]; then
    notify "Paper Translator の Python またはスクリプトが見つかりません"
    print "[$(timestamp)] ERROR: missing $PYTHON_BIN or $TRANSLATOR"
    exit 1
  fi

  if [[ "$#" -eq 0 ]]; then
    notify "PDFファイルを選択してください"
    print "[$(timestamp)] ERROR: no input files"
    exit 1
  fi

  local translated_count=0
  local failed_count=0

  for input_path in "$@"; do
    if [[ ! -f "$input_path" || "${input_path:l}" != *.pdf ]]; then
      print "[$(timestamp)] SKIP: not a PDF file: $input_path"
      continue
    fi

    local dir_name="${input_path:h}"
    local base_name="${input_path:t:r}"
    local output_path="$dir_name/${base_name}_ja.pdf"
    local progress_file="$TMPDIR/paper-translator-progress-$$-$translated_count-$failed_count.txt"
    local total_pages="$(pdf_page_count "$input_path")"
    [[ -n "$total_pages" ]] || total_pages="..."

    notify "翻訳開始: ${input_path:t}"
    print "[$(timestamp)] Translating: $input_path"
    print "[$(timestamp)] Output: $output_path"
    print "[$(timestamp)] Initial page count: $total_pages"
    write_progress "RUNNING" "0" "$total_pages" "$progress_file"
    start_progress_menu "$progress_file"

    if run_translate_with_progress "$input_path" "$output_path" "$progress_file" "$total_pages"; then
      translated_count=$((translated_count + 1))
      write_progress "DONE" "完了" "完了" "$progress_file"
      notify "翻訳完了: ${output_path:t}"
      print "[$(timestamp)] Done: $output_path"
      open_in_preview "$output_path"
    else
      failed_count=$((failed_count + 1))
      write_progress "ERROR" "失敗" "失敗" "$progress_file"
      notify "翻訳失敗: ${input_path:t}。詳細は quick-action.log に記録しました。"
      print "[$(timestamp)] ERROR: translate failed: $input_path"
    fi
  done

  print "[$(timestamp)] Quick Action finished: translated=$translated_count failed=$failed_count"

  if [[ "$translated_count" -eq 0 && "$failed_count" -eq 0 ]]; then
    notify "PDFファイルが見つかりませんでした"
    exit 1
  fi

  if [[ "$failed_count" -gt 0 ]]; then
    exit 1
  fi
} >>"$LOG_FILE" 2>&1
