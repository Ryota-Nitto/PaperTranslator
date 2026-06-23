#!/usr/bin/env python3
"""
PDF Academic Paper Translator
Translates English PDF to Japanese, preserving layout.
Output: English p1, Japanese p1, English p2, Japanese p2, ...
Translation: Google Translate (no Claude API)
Fonts: Hiragino Mincho (JP) + Helvetica (ASCII)
"""

import io
import sys
import re
import time
from pathlib import Path
import fitz  # PyMuPDF
from deep_translator import GoogleTranslator

MINCHO_PATH = "/System/Library/Fonts/ヒラギノ明朝 ProN.ttc"

SKIP_PATTERN = re.compile(
    r'^[\d\s\.\,\;\:\!\?\(\)\[\]\{\}\-\+\=\*\/\\\|\<\>\"\'`~@#$%^&_]+$'
)

_LAYOUT_IMPORT_WARNED = False
_LAYOUT_RUNTIME_WARNED = False


# ---------------------------------------------------------------------------
# Font helpers
# ---------------------------------------------------------------------------

def _load_mincho_bold() -> fitz.Font:
    """Extract HiraMinProN-W6 (index 2) from the TTC via fonttools."""
    try:
        from fontTools.ttLib import TTCollection
        ttc = TTCollection(MINCHO_PATH)
        buf = io.BytesIO()
        ttc.fonts[2].save(buf)
        return fitz.Font(fontbuffer=buf.getvalue())
    except Exception:
        pass
    # Fallback: separate W6 file or Gothic W6
    for path in [
        "/System/Library/Fonts/ヒラギノ明朝 ProN W6.ttc",
        "/System/Library/Fonts/ヒラギノ角ゴシック W6.ttc",
    ]:
        try:
            return fitz.Font(fontfile=path)
        except Exception:
            continue
    return fitz.Font(fontfile=MINCHO_PATH)  # last resort: same as regular


def load_fonts():
    mincho = fitz.Font(fontfile=MINCHO_PATH)
    mincho_bold = _load_mincho_bold()
    sans = fitz.Font("helv")
    try:
        sans_bold = fitz.Font("hebo")
    except Exception:
        sans_bold = sans
    return mincho, mincho_bold, sans, sans_bold


def char_is_ascii(c: str) -> bool:
    return ord(c) < 128


def tokenize_mixed(text: str) -> list[tuple[str, bool]]:
    """Split text into (segment, is_ascii) tokens.

    ASCII: each space-delimited word (with trailing spaces) is a separate token,
    so line-wrapping can occur at word boundaries.
    CJK: each character is its own token (allows line-break anywhere).
    """
    tokens: list[tuple[str, bool]] = []
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if ord(c) < 128:
            j = i
            while j < n and ord(text[j]) < 128 and text[j] != " ":
                j += 1
            while j < n and text[j] == " ":
                j += 1
            tokens.append((text[i:j], True))
            i = j
        else:
            tokens.append((c, False))
            i += 1
    return tokens


def fill_textbox_mixed(
    page: fitz.Page,
    rect: fitz.Rect,
    text: str,
    mincho: fitz.Font,
    sans: fitz.Font,
    fontsize: float,
) -> bool:
    """Render mixed JP/ASCII text into rect with per-character font selection.

    \\n in text is treated as a paragraph break (moves to next line).
    Returns True if all text fit, False if clipped.
    """
    line_height = fontsize * 1.45

    tw = fitz.TextWriter(page.rect)
    x = rect.x0
    y = rect.y0 + fontsize  # baseline of first line

    for pi, para in enumerate(text.split("\n")):
        if pi > 0:
            x = rect.x0
            y += line_height
            if y > rect.y1:
                return False

        for token, is_ascii in tokenize_mixed(para):
            font = sans if is_ascii else mincho
            w = font.text_length(token, fontsize)

            if x + w > rect.x1 and x > rect.x0:
                x = rect.x0
                y += line_height
                if y > rect.y1:
                    return False
                if is_ascii and token.startswith(" "):
                    token = token.lstrip(" ")
                    if not token:
                        continue
                    w = font.text_length(token, fontsize)

            if y > rect.y1:
                return False

            tw.append((x, y), token, font=font, fontsize=fontsize)
            x += w

    tw.write_text(page)
    return True


def fill_para_list(
    page: fitz.Page,
    rect: fitz.Rect,
    paras: list[dict],
    mincho: fitz.Font,
    mincho_bold: fitz.Font,
    sans: fitz.Font,
    sans_bold: fitz.Font,
    fontsize: float,
) -> bool:
    """Render a list of formatted paragraphs into rect.

    Each para dict: {"text": str, "bold": bool, "indent": bool}
    Indented paragraphs get a leading full-width space (Japanese 字下げ).
    Bold paragraphs use heavy font variants.
    Returns True if all text fit, False if clipped.
    """
    line_height = fontsize * 1.45
    tw = fitz.TextWriter(page.rect)
    x = rect.x0
    y = rect.y0 + fontsize

    for pi, para in enumerate(paras):
        if pi > 0:
            x = rect.x0
            y += line_height
            if y > rect.y1:
                return False

        font_jp = mincho_bold if para["bold"] else mincho
        font_asc = sans_bold if para["bold"] else sans

        # Japanese first-line indent (字下げ) when original was indented
        if para["indent"]:
            em = "　"  # U+3000 IDEOGRAPHIC SPACE
            tw.append((x, y), em, font=font_jp, fontsize=fontsize)
            x += font_jp.text_length(em, fontsize)

        for token, is_ascii in tokenize_mixed(para["text"]):
            font = font_asc if is_ascii else font_jp
            w = font.text_length(token, fontsize)

            if x + w > rect.x1 and x > rect.x0:
                x = rect.x0
                y += line_height
                if y > rect.y1:
                    return False
                if is_ascii and token.startswith(" "):
                    token = token.lstrip(" ")
                    if not token:
                        continue
                    w = font.text_length(token, fontsize)

            if y > rect.y1:
                return False

            tw.append((x, y), token, font=font, fontsize=fontsize)
            x += w

    tw.write_text(page)
    return True


# ---------------------------------------------------------------------------
# Translation helpers
# ---------------------------------------------------------------------------

def should_translate(text: str) -> bool:
    text = text.strip()
    if len(text) < 4:
        return False
    if SKIP_PATTERN.match(text):
        return False
    alpha = sum(c.isalpha() for c in text)
    if alpha / len(text) < 0.3:
        return False
    return True


def translate_block(translator: GoogleTranslator, text: str) -> str:
    """Translate text, preserving \\n paragraph breaks."""
    paragraphs = text.split("\n")
    translated = []
    for para in paragraphs:
        translated.append(_translate_para(translator, para))
    return "\n".join(translated)


def _translate_para(translator: GoogleTranslator, text: str) -> str:
    if not should_translate(text):
        return text
    try:
        result = translator.translate(text)
        time.sleep(0.05)
        return result if result else text
    except Exception as e:
        print(f"  [warn] translation error: {e}", file=sys.stderr)
        return text


def get_block_text(block: dict) -> str:
    """Join lines into text, inserting \\n where a new paragraph is detected.

    A new paragraph is detected when the first span of a line is indented
    further right than the block's minimum left margin, or when there is
    extra vertical space between consecutive lines.
    """
    lines = [
        line for line in block["lines"]
        if any(span["text"].strip() for span in line["spans"])
    ]
    if not lines:
        return ""

    # Compute the true left margin as the minimum first-span x0 across lines.
    min_x0 = min(
        line["spans"][0]["bbox"][0]
        for line in lines if line["spans"]
    )

    parts: list[str] = []
    prev_y1: float | None = None

    for line in lines:
        line_text = "".join(span["text"] for span in line["spans"]).strip()
        line_y0: float = line["bbox"][1]
        line_y1: float = line["bbox"][3]
        font_size: float = line["spans"][0]["size"] if line["spans"] else 10.0

        if parts and line["spans"]:
            first_x0 = line["spans"][0]["bbox"][0]
            indent = first_x0 - min_x0
            gap = (line_y0 - prev_y1) if prev_y1 is not None else 0.0
            # Indent > ~30% of font size, or gap > ~50% of font size → new para
            if indent > font_size * 0.3 or gap > font_size * 0.5:
                parts.append("\n")

        parts.append(line_text)
        prev_y1 = line_y1

    result = ""
    for part in parts:
        if part == "\n":
            result = result.rstrip() + "\n"
        elif result and not result.endswith("\n"):
            result += " " + part
        else:
            result += part
    return result


def get_dominant_span(block: dict) -> dict | None:
    best, best_len = None, 0
    for line in block["lines"]:
        for span in line["spans"]:
            if len(span["text"]) > best_len:
                best, best_len = span, len(span["text"])
    return best


def parse_block(block: dict) -> list[dict]:
    """Parse a PDF block into formatted paragraphs.

    Returns list of dicts: {"text": str, "bold": bool, "indent": bool}

    New paragraphs start when bold status changes (title→body),
    when a line is indented (first-line indent), or on large vertical gaps.
    """
    lines = [
        line for line in block["lines"]
        if any(span["text"].strip() for span in line["spans"])
    ]
    if not lines:
        return []

    min_x0 = min(
        line["spans"][0]["bbox"][0] for line in lines if line["spans"]
    )

    segments: list[tuple[str, bool, bool, bool]] = []
    prev_y1: float | None = None

    for line in lines:
        line_text = "".join(span["text"] for span in line["spans"]).strip()
        line_y0: float = line["bbox"][1]
        line_y1: float = line["bbox"][3]
        font_size: float = line["spans"][0]["size"] if line["spans"] else 10.0

        # Bold: majority of non-space chars are in bold spans
        total = sum(len(s["text"].strip()) for s in line["spans"])
        bold_n = sum(
            len(s["text"].strip()) for s in line["spans"]
            if (s.get("flags", 0) & 16) or "bold" in s.get("font", "").lower()
        )
        is_bold = total > 0 and bold_n / total > 0.5

        # Indentation (first span starts right of the block's min margin)
        first_x0 = line["spans"][0]["bbox"][0] if line["spans"] else min_x0
        is_indented = (first_x0 - min_x0) > font_size * 0.3

        # Large vertical gap between lines
        gap = (line_y0 - prev_y1) if prev_y1 is not None else 0.0
        large_gap = gap > font_size * 0.5

        segments.append((line_text, is_bold, is_indented, large_gap))
        prev_y1 = line_y1

    paras: list[dict] = []
    cur: dict | None = None

    for text, is_bold, is_indented, large_gap in segments:
        new_para = (
            cur is None
            or is_bold != cur["bold"]  # bold/non-bold transition (title↔body)
            or is_indented             # indented line = new paragraph
            or large_gap               # extra vertical spacing
        )
        if new_para:
            if cur:
                paras.append(cur)
            cur = {"text": text, "bold": is_bold, "indent": is_indented}
        else:
            cur["text"] += " " + text

    if cur:
        paras.append(cur)

    return paras


# ---------------------------------------------------------------------------
# Table detection helpers
# ---------------------------------------------------------------------------

def get_table_rects(src_page: fitz.Page) -> list[fitz.Rect]:
    """Return bounding rects of all tables detected on the page."""
    try:
        tabs = src_page.find_tables()
        return [fitz.Rect(t.bbox) for t in tabs]
    except Exception:
        return []


def block_in_table(block_rect: fitz.Rect, table_rects: list[fitz.Rect],
                   threshold: float = 0.5) -> bool:
    """Return True if block significantly overlaps a detected table."""
    block_area = block_rect.get_area()
    if block_area == 0:
        return False
    for tr in table_rects:
        inter = block_rect & tr
        if not inter.is_empty and inter.get_area() / block_area >= threshold:
            return True
    return False


# ---------------------------------------------------------------------------
# Optional PyMuPDF Layout helpers
# ---------------------------------------------------------------------------

_TEXT_LAYOUT_CLASSES = {
    "text",
    "caption",
    "title",
    "section-header",
    "page-header",
    "page-footer",
    "list-item",
    "footnote",
}

_SKIP_LAYOUT_CLASSES = {"picture", "formula"}


def get_layout_regions(src_doc: fitz.Document, page_num: int) -> list[dict] | None:
    """Return layout-analysis regions in reading order when available.

    The optional `pymupdf-layout` package activates PyMuPDF4LLM's layout
    analyser. If either optional dependency is missing or fails, callers should
    keep using regular PyMuPDF text blocks.
    """
    global _LAYOUT_IMPORT_WARNED, _LAYOUT_RUNTIME_WARNED
    try:
        import pymupdf.layout  # noqa: F401  # activates layout support
        import pymupdf4llm
    except Exception as e:
        if not _LAYOUT_IMPORT_WARNED:
            print(f"  [info] PyMuPDF Layout unavailable, using PyMuPDF blocks: {e}")
            _LAYOUT_IMPORT_WARNED = True
        return None

    try:
        chunks = pymupdf4llm.to_text(
            src_doc,
            pages=[page_num],
            page_chunks=True,
            use_ocr=False,
            force_text=True,
        )
    except Exception as e:
        if not _LAYOUT_RUNTIME_WARNED:
            print(f"  [warn] PyMuPDF Layout failed, using PyMuPDF blocks: {e}",
                  file=sys.stderr)
            _LAYOUT_RUNTIME_WARNED = True
        return None

    if not chunks:
        return None

    chunk = chunks[0]
    page_text = chunk.get("text", "")
    regions: list[dict] = []
    for box in chunk.get("page_boxes", []):
        bbox = box.get("bbox")
        if not bbox:
            continue
        rect = fitz.Rect(bbox)
        if rect.is_empty or rect.width <= 1 or rect.height <= 1:
            continue

        pos = box.get("pos")
        box_text = ""
        if (
            isinstance(pos, (tuple, list))
            and len(pos) == 2
            and all(isinstance(p, int) for p in pos)
        ):
            box_text = page_text[pos[0]:pos[1]].strip()

        regions.append(
            {
                "index": box.get("index", len(regions)),
                "class": box.get("class") or box.get("boxclass") or "text",
                "rect": rect,
                "text": box_text,
            }
        )

    regions.sort(key=lambda region: region["index"])
    return regions or None


def _line_in_region(line_rect: fitz.Rect, region_rect: fitz.Rect) -> bool:
    inter = line_rect & region_rect
    if inter.is_empty:
        return False
    if line_rect.get_area() == 0:
        return False
    if inter.get_area() / line_rect.get_area() >= 0.45:
        return True
    center = (line_rect.tl + line_rect.br) / 2
    return center in region_rect


def block_from_layout_region(text_dict: dict, region_rect: fitz.Rect) -> dict | None:
    """Build a PyMuPDF-like text block from lines inside a layout region."""
    lines: list[dict] = []
    for block in text_dict["blocks"]:
        if block["type"] != 0:
            continue
        for line in block["lines"]:
            line_rect = fitz.Rect(line["bbox"])
            if _line_in_region(line_rect, region_rect):
                lines.append(line)

    if not lines:
        return None

    lines.sort(key=lambda line: (line["bbox"][1], line["bbox"][0]))
    return {"type": 0, "bbox": tuple(region_rect), "lines": lines}


def translate_table_block(
    page: fitz.Page,
    block: dict,
    translator: GoogleTranslator,
    mincho: fitz.Font,
    mincho_bold: fitz.Font,
    sans: fitz.Font,
    sans_bold: fitz.Font,
) -> None:
    """Translate a table block span-by-span; skip spans whose text is unchanged."""
    for line in block["lines"]:
        line_rect = fitz.Rect(line["bbox"])
        spans = line["spans"]
        for i, span in enumerate(spans):
            text = span["text"]
            if not text.strip():
                continue
            translated = translate_block(translator, text.strip())
            if translated == text.strip():
                continue  # number / formula – leave original untouched
            is_bold = (span.get("flags", 0) & 16) or "bold" in span.get("font", "").lower()
            font_jp = mincho_bold if is_bold else mincho
            font_asc = sans_bold if is_bold else sans
            span_rect = fitz.Rect(span["bbox"])
            page.draw_rect(span_rect, color=(1, 1, 1), fill=(1, 1, 1))
            x1 = fitz.Rect(spans[i + 1]["bbox"]).x0 if i + 1 < len(spans) else line_rect.x1
            text_rect = fitz.Rect(span_rect.x0, line_rect.y0, x1, line_rect.y1)
            if text_rect.is_empty or text_rect.width <= 2:
                text_rect = fitz.Rect(span_rect.x0, line_rect.y0, line_rect.x1, line_rect.y1)
            fontsize = span["size"] * 0.88
            for size in [fontsize, fontsize * 0.9, fontsize * 0.8,
                         fontsize * 0.7, fontsize * 0.6]:
                if fill_textbox_mixed(page, text_rect, translated, font_jp, font_asc, size):
                    break
            else:
                fill_textbox_mixed(page, text_rect, translated, font_jp, font_asc, fontsize * 0.6)


# ---------------------------------------------------------------------------
# Batch translation (reduces API calls per block)
# ---------------------------------------------------------------------------

_BATCH_SEP = "\n\n"


def _translate_paras_batch(
    translator: GoogleTranslator, para_texts: list[str]
) -> list[str]:
    """Translate multiple paragraph texts in a single API call when possible.

    Falls back to individual calls if the batch is too long or the response
    cannot be split back into the original number of paragraphs.
    """
    needs = [should_translate(t) for t in para_texts]
    if not any(needs):
        return list(para_texts)

    to_translate = [(i, t) for i, (t, n) in enumerate(zip(para_texts, needs)) if n]
    result = list(para_texts)

    combined = _BATCH_SEP.join(t for _, t in to_translate)
    if len(combined) <= 4000 and len(to_translate) > 1:
        try:
            translated = translator.translate(combined)
            time.sleep(0.05)
            parts = [p for p in translated.split(_BATCH_SEP) if p.strip()]
            if len(parts) == len(to_translate):
                for (i, _), part in zip(to_translate, parts):
                    result[i] = part.strip()
                return result
        except Exception as e:
            print(f"  [warn] batch translation error: {e}", file=sys.stderr)

    # Fallback: translate individually
    for i, t in to_translate:
        result[i] = _translate_para(translator, t)
    return result


# ---------------------------------------------------------------------------
# Page creation
# ---------------------------------------------------------------------------

def translate_text_block(
    page: fitz.Page,
    block: dict,
    block_rect: fitz.Rect,
    translator: GoogleTranslator,
    mincho: fitz.Font,
    mincho_bold: fitz.Font,
    sans: fitz.Font,
    sans_bold: fitz.Font,
) -> None:
    paras = parse_block(block)
    if not paras:
        return

    para_texts = _translate_paras_batch(translator, [p["text"] for p in paras])
    translated_paras: list[dict] = []
    changed = False
    for para, t in zip(paras, para_texts):
        if t != para["text"]:
            changed = True
        translated_paras.append(
            {"text": t, "bold": para["bold"], "indent": para["indent"]}
        )
    if not changed:
        return

    span = get_dominant_span(block)
    base_size = (span["size"] if span else 10.0) * 0.88

    page.draw_rect(block_rect, color=(1, 1, 1), fill=(1, 1, 1))
    for size in [base_size, base_size * 0.9, base_size * 0.8,
                 base_size * 0.7, base_size * 0.6]:
        if fill_para_list(page, block_rect, translated_paras,
                          mincho, mincho_bold, sans, sans_bold, size):
            break
    else:
        fill_para_list(page, block_rect, translated_paras,
                       mincho, mincho_bold, sans, sans_bold, base_size * 0.6)


def create_translated_page(
    trans_page: fitz.Page,
    src_page: fitz.Page,
    translator: GoogleTranslator,
    mincho: fitz.Font,
    mincho_bold: fitz.Font,
    sans: fitz.Font,
    sans_bold: fitz.Font,
) -> None:
    """Translate text on trans_page (an in-place copy of src_page)."""
    text_dict = src_page.get_text(
        "dict",
        flags=fitz.TEXT_PRESERVE_WHITESPACE | fitz.TEXT_PRESERVE_LIGATURES,
    )
    table_rects = get_table_rects(src_page)
    layout_regions = get_layout_regions(src_page.parent, src_page.number)

    if layout_regions:
        for region in layout_regions:
            layout_class = region["class"]
            if layout_class in _SKIP_LAYOUT_CLASSES:
                continue

            block_rect = region["rect"]
            block = block_from_layout_region(text_dict, block_rect)
            if block is None:
                continue

            if layout_class == "table" or block_in_table(block_rect, table_rects):
                translate_table_block(trans_page, block, translator,
                                      mincho, mincho_bold, sans, sans_bold)
                continue

            if layout_class in _TEXT_LAYOUT_CLASSES:
                translate_text_block(trans_page, block, block_rect, translator,
                                     mincho, mincho_bold, sans, sans_bold)
        return

    for block in text_dict["blocks"]:
        if block["type"] != 0:
            continue

        block_rect = fitz.Rect(block["bbox"])

        if block_in_table(block_rect, table_rects):
            translate_table_block(trans_page, block, translator,
                                  mincho, mincho_bold, sans, sans_bold)
            continue

        translate_text_block(trans_page, block, block_rect, translator,
                             mincho, mincho_bold, sans, sans_bold)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def notify(message: str) -> None:
    """Send a macOS notification center message."""
    try:
        import subprocess
        subprocess.run(
            ["osascript", "-e",
             f'display notification "{message}" with title "PDF翻訳"'],
            check=False, capture_output=True,
        )
    except Exception:
        pass


def translate_pdf(input_path: str, output_path: str) -> None:
    import os
    print(f"Opening: {input_path}")
    source_doc = fitz.open(input_path)
    output_doc = fitz.open()
    translator = GoogleTranslator(source="en", target="ja")
    mincho, mincho_bold, sans, sans_bold = load_fonts()

    total = len(source_doc)
    print(f"Pages: {total}")
    notify(f"開始: 全{total}ページ")

    for page_num in range(total):
        print(f"[{page_num + 1}/{total}] Copying original...")
        output_doc.insert_pdf(source_doc, from_page=page_num, to_page=page_num)

        print(f"[{page_num + 1}/{total}] Translating...")
        output_doc.insert_pdf(source_doc, from_page=page_num, to_page=page_num)
        trans_page = output_doc[-1]
        create_translated_page(trans_page, source_doc[page_num],
                               translator, mincho, mincho_bold, sans, sans_bold)

        notify(f"{page_num + 1}/{total}ページ 翻訳完了")

    print(f"Saving: {output_path}")
    output_doc.save(output_path, garbage=4, deflate=True)
    output_doc.close()
    source_doc.close()
    print("Done.")
    notify(f"完了: {os.path.basename(output_path)}")


def default_output_path(input_path: str) -> str:
    path = Path(input_path)
    return str(path.with_name(f"{path.stem}_translated.pdf"))


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in {"-h", "--help"}:
        print("Usage: translate <input.pdf> [output.pdf]")
        return 0 if argv and argv[0] in {"-h", "--help"} else 1

    input_path = argv[0]
    output_path = argv[1] if len(argv) > 1 else default_output_path(input_path)

    if len(argv) > 2:
        print("Error: too many arguments", file=sys.stderr)
        print("Usage: translate <input.pdf> [output.pdf]", file=sys.stderr)
        return 2

    if not input_path.lower().endswith(".pdf"):
        print("Error: input file must be a PDF", file=sys.stderr)
        return 2

    if not Path(input_path).is_file():
        print(f"Error: input file not found: {input_path}", file=sys.stderr)
        return 2

    translate_pdf(input_path, output_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
