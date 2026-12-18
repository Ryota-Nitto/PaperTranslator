#!/usr/bin/env python3
"""
PDF Academic Paper Translator
Translates English PDF to Japanese, preserving layout.
Output: English and Japanese pages side by side.
Translation: Google Translate (no Claude API)
Fonts: Hiragino Mincho or PyMuPDF's built-in Japanese font (JP), Helvetica (ASCII)
"""

import io
import json
import os
import sys
import re
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen
import fitz  # PyMuPDF

MINCHO_PATH = "/System/Library/Fonts/ヒラギノ明朝 ProN.ttc"

SKIP_PATTERN = re.compile(
    r'^[\d\s\.\,\;\:\!\?\(\)\[\]\{\}\-\+\=\*\/\\\|\<\>\"\'`~@#$%^&_]+$'
)

_LAYOUT_IMPORT_WARNED = False
_LAYOUT_RUNTIME_WARNED = False
_GOOGLE_TRANSLATE_URL = "https://translate.googleapis.com/translate_a/single"
_JAPANESE_TEXT = re.compile(r"[\u3041-\u30fa\u3400-\u9fff]")
# Preserve PyMuPDF's default dict flags; passing only whitespace/ligature flags
# can make older PDFs decode text as replacement characters.
_TEXT_DICT_FLAGS = getattr(fitz, "TEXTFLAGS_DICT", None)
if _TEXT_DICT_FLAGS is not None:
    _TEXT_DICT_FLAGS |= fitz.TEXT_PRESERVE_WHITESPACE | fitz.TEXT_PRESERVE_LIGATURES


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
    if sys.platform == "darwin" and Path(MINCHO_PATH).is_file():
        mincho = fitz.Font(fontfile=MINCHO_PATH)
        mincho_bold = _load_mincho_bold()
    else:
        mincho = fitz.Font("japan")
        mincho_bold = mincho
    sans = fitz.Font("helv")
    try:
        sans_bold = fitz.Font("hebo")
    except Exception:
        sans_bold = sans
    return mincho, mincho_bold, sans, sans_bold


def char_is_ascii(c: str) -> bool:
    return ord(c) < 128


def get_page_text_dict(page: fitz.Page) -> dict:
    if _TEXT_DICT_FLAGS is None:
        return page.get_text("dict")
    return page.get_text("dict", flags=_TEXT_DICT_FLAGS)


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
    line_height_factor: float = 1.32,
) -> bool:
    """Render mixed JP/ASCII text into rect with per-character font selection.

    \\n in text is treated as a paragraph break (moves to next line).
    Returns True if all text fit, False if clipped.
    """
    line_height = fontsize * line_height_factor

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
    line_height_factor: float = 1.32,
    background_rect: fitz.Rect | None = None,
    *,
    require_width_fit: bool = False,
) -> bool:
    """Render a list of formatted paragraphs into rect.

    Each para dict: {"text": str, "bold": bool, "indent": bool}
    Indented paragraphs get a leading full-width space (Japanese 字下げ).
    Bold paragraphs use heavy font variants.
    Returns True if all text fit, False if clipped.
    """
    line_height = fontsize * line_height_factor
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

            if y > rect.y1 or (require_width_fit and x + w > rect.x1):
                return False

            tw.append((x, y), token, font=font, fontsize=fontsize)
            x += w

    if background_rect is not None:
        page.draw_rect(background_rect, width=0, color=None, fill=(1, 1, 1))
    tw.write_text(page)
    return True


# ---------------------------------------------------------------------------
# Translation helpers
# ---------------------------------------------------------------------------

def should_translate(text: str) -> bool:
    text = text.strip()
    if len(text) < 4:
        return False
    words = re.findall(r"[A-Za-z][A-Za-z'-]*", text)
    if not words or (len(words) == 1 and len(words[0]) < 8):
        return False
    if SKIP_PATTERN.match(text):
        return False
    alpha = sum(c.isalpha() for c in text)
    if alpha / len(text) < 0.3:
        return False
    return True


@dataclass
class TranslationStats:
    requests: int = 0
    cache_hits: int = 0
    skipped: int = 0
    batch_requests: int = 0
    errors: int = 0


class TranslationError(RuntimeError):
    """The translation service did not produce a usable translation."""


class TranslationService:
    """Translate paragraphs with Google Translate's structured response."""

    def __init__(self, source: str = "en", target: str = "ja",
                 throttle_seconds: float = 0.25, max_chars: int = 4000):
        self.source = source
        self.target = target
        self.throttle_seconds = throttle_seconds
        self.max_chars = max_chars
        self.cache: dict[str, str] = {}
        self.stats = TranslationStats()
        self.next_request_at = 0.0

    def _request(self, text: str) -> str:
        url = _GOOGLE_TRANSLATE_URL + "?" + urlencode({
            "client": "gtx", "sl": self.source, "tl": self.target, "dt": "t", "q": text,
        })
        for delay in (1, 3, None):
            time.sleep(max(0.0, self.next_request_at - time.monotonic()))
            try:
                with urlopen(url, timeout=20) as response:
                    payload = json.load(response)
                break
            except HTTPError as exc:
                status = exc.code
                exc.close()
                message = f"Google 翻訳が HTTP {status} を返しました"
                if status not in {408, 429, 500, 502, 503, 504}:
                    delay = None
            except (URLError, OSError):
                message = "Google 翻訳に接続できませんでした"
            except ValueError:
                raise TranslationError("Google 翻訳の応答を読み取れませんでした") from None
            finally:
                self.next_request_at = time.monotonic() + self.throttle_seconds

            self.stats.errors += 1
            if delay is None:
                raise TranslationError(message) from None
            print(f"  [warn] {message}。 {delay} 秒後に再試行します", file=sys.stderr)
            time.sleep(delay)

        try:
            translated = "".join(segment[0] or "" for segment in payload[0]).strip()
        except (IndexError, KeyError, TypeError):
            raise TranslationError("Google 翻訳の応答形式が変わりました") from None
        if not translated:
            raise TranslationError("Google 翻訳から空の応答が返りました")
        self.stats.requests += 1
        return translated

    def translate_one(self, text: str) -> str:
        return self.translate_many([text])[0]

    def translate_many(self, texts: list[str]) -> list[str]:
        result = list(texts)
        pending: list[tuple[int, str]] = []
        for i, text in enumerate(texts):
            if not should_translate(text):
                self.stats.skipped += 1
            elif text in self.cache:
                self.stats.cache_hits += 1
                result[i] = self.cache[text]
            else:
                pending.append((i, text))

        for chunk in self._chunks(pending):
            translated = self._translate_chunk(chunk) if len(chunk) > 1 else {}
            for i, text in chunk:
                value = translated.get(i)
                if not value or _looks_untranslated(text, value):
                    value = self._translate_long_text(text)
                self.cache[text] = result[i] = value

        return result

    def _translate_long_text(self, text: str) -> str:
        if len(text) <= self.max_chars:
            return self._request(text)
        from textwrap import wrap

        parts = wrap(text, width=self.max_chars, break_on_hyphens=False)
        return " ".join(self._request(part) for part in parts)

    def _chunks(self, items: list[tuple[int, str]]) -> list[list[tuple[int, str]]]:
        chunks: list[list[tuple[int, str]]] = []
        current: list[tuple[int, str]] = []
        current_len = 0
        for i, text in items:
            item_len = len(f"<<<PT{i}>>>\n{text}\n")
            if current and current_len + item_len > self.max_chars:
                chunks.append(current)
                current = []
                current_len = 0
            current.append((i, text))
            current_len += item_len
        if current:
            chunks.append(current)
        return chunks

    def _translate_chunk(self, chunk: list[tuple[int, str]]) -> dict[int, str]:
        combined = "\n".join(f"<<<PT{i}>>>\n{text}" for i, text in chunk)
        translated = self._request(combined)
        self.stats.batch_requests += 1
        matches = list(re.finditer(r"<<<PT(\d+)>>>", translated))
        if [int(match.group(1)) for match in matches] != [i for i, _ in chunk]:
            return {}

        parsed: dict[int, str] = {}
        for n, match in enumerate(matches):
            end = matches[n + 1].start() if n + 1 < len(matches) else len(translated)
            parsed[int(match.group(1))] = translated[match.end():end].strip()
        return parsed


def translate_block(translator: TranslationService, text: str) -> str:
    """Translate text, preserving paragraph breaks."""
    return "\n".join(translator.translate_many(text.split("\n")))


def _looks_untranslated(source: str, translated: str) -> bool:
    if source.strip() != translated.strip():
        return False
    words = re.findall(r"[A-Za-z][A-Za-z'-]*", source)
    return len(words) >= 6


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
            # Only clear first-line indents should start a paragraph.
            if indent > max(font_size * 1.6, 10.0) or gap > font_size * 0.5:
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
    lines = _merge_line_fragments(lines)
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
        is_indented = (first_x0 - min_x0) > max(font_size * 1.6, 10.0)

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
    rotation = src_page.rotation
    if rotation:
        # Analyze in text coordinates. find_tables can change the crop box
        # when it derotates a page internally.
        src_page.set_rotation(0)
    try:
        tabs = src_page.find_tables()
        return [fitz.Rect(t.bbox) for t in tabs]
    except Exception:
        return []
    finally:
        if rotation:
            src_page.set_rotation(rotation)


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


def _image_rects(src_page: fitz.Page) -> list[fitz.Rect]:
    rects: list[fitz.Rect] = []
    for image in src_page.get_images(full=True):
        xref = image[0]
        rects.extend(src_page.get_image_rects(xref))
    return rects


def _rect_overlaps_any(rect: fitz.Rect, others: list[fitz.Rect],
                       threshold: float = 0.08) -> bool:
    area = rect.get_area()
    if area <= 0:
        return False
    for other in others:
        inter = rect & other
        if not inter.is_empty and inter.get_area() / area >= threshold:
            return True
    return False


def _block_text(block: dict) -> str:
    return " ".join(
        "".join(span["text"] for span in line["spans"]).strip()
        for line in block.get("lines", [])
    ).strip()


def _is_running_header_or_footer(rect: fitz.Rect, page_rect: fitz.Rect,
                                 text: str) -> bool:
    if rect.y0 < page_rect.y0 + 55 and rect.height < 16:
        return True
    if rect.y1 > page_rect.y1 - 55 and rect.height < 16:
        return True
    return text.strip().isdigit() and len(text.strip()) <= 3


def _is_translatable_block(block: dict, page_rect: fitz.Rect,
                           image_rects: list[fitz.Rect]) -> bool:
    rect = fitz.Rect(block["bbox"])
    text = _block_text(block)
    if not text:
        return False
    if _is_running_header_or_footer(rect, page_rect, text):
        return False
    if _rect_overlaps_any(rect, image_rects):
        return False
    return True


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


def _merge_line_fragments(lines: list[dict]) -> list[dict]:
    if not lines:
        return []

    rows: list[list[dict]] = []
    for line in sorted(lines, key=lambda item: (item["bbox"][1], item["bbox"][0])):
        rect = fitz.Rect(line["bbox"])
        size = line["spans"][0]["size"] if line.get("spans") else 10.0
        if rows:
            prev_rect = fitz.Rect(rows[-1][0]["bbox"])
            if abs(rect.y0 - prev_rect.y0) <= max(2.0, size * 0.35):
                rows[-1].append(line)
                continue
        rows.append([line])

    merged: list[dict] = []
    for row in rows:
        row.sort(key=lambda item: item["bbox"][0])
        if len(row) == 1:
            merged.append(row[0])
            continue

        spans = [
            span
            for line in row
            for span in line.get("spans", [])
            if span.get("text", "").strip()
        ]
        if not spans:
            continue

        bbox = fitz.Rect(row[0]["bbox"])
        for line in row[1:]:
            bbox |= fitz.Rect(line["bbox"])

        merged_span = dict(spans[0])
        merged_span["text"] = " ".join(span["text"].strip() for span in spans)
        merged_span["bbox"] = tuple(bbox)
        merged.append({"bbox": tuple(bbox), "spans": [merged_span]})

    return merged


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

    lines = _merge_line_fragments(lines)
    return {"type": 0, "bbox": tuple(region_rect), "lines": lines}


def _is_pseudo_table_region(region: dict) -> bool:
    text = region.get("text", "").lower()
    return "abstract" in text or "article" in text or "keywords" in text


def _text_blocks_in_region(text_dict: dict, region_rect: fitz.Rect) -> list[dict]:
    blocks: list[dict] = []
    for block in text_dict["blocks"]:
        if block["type"] != 0:
            continue
        block_rect = fitz.Rect(block["bbox"])
        if _line_in_region(block_rect, region_rect):
            blocks.append(block)
    blocks.sort(key=lambda block: (block["bbox"][1], block["bbox"][0]))
    return blocks


def is_scanned_page(page: fitz.Page) -> bool:
    image_area = 0.0
    page_area = page.rect.get_area()
    if page_area <= 0:
        return False
    for image in page.get_images(full=True):
        xref = image[0]
        for rect in page.get_image_rects(xref):
            image_area += rect.get_area()
    return image_area / page_area > 0.65


def _plain_para_is_useful(text: str) -> bool:
    cleaned = text.strip()
    if len(cleaned) < 12:
        return False
    alpha = sum(c.isalpha() for c in cleaned)
    return alpha / max(len(cleaned), 1) >= 0.25


def _line_text(line: dict) -> str:
    return "".join(span["text"] for span in line["spans"]).strip()


def _normalize_ocr_spaces(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s+([,.;:!?)])", r"\1", text)
    text = re.sub(r"([(])\s+", r"\1", text)
    return text


def _join_ocr_lines(lines: list[str]) -> str:
    result = ""
    for line in lines:
        line = _normalize_ocr_spaces(line)
        if not line:
            continue
        if not result:
            result = line
        elif result.endswith("-") and line[:1].islower():
            result = result[:-1] + line
        else:
            result += " " + line
    return _normalize_ocr_spaces(result)


def _is_heading_text(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return False
    uppercase = sum(c.isupper() for c in letters)
    return len(text) < 90 and uppercase / len(letters) > 0.72


def _scanned_block_to_paras(block: dict) -> list[dict]:
    lines = [line for line in block["lines"] if _line_text(line)]
    if not lines:
        return []

    heights = [fitz.Rect(line["bbox"]).height for line in lines]
    median_height = sorted(heights)[len(heights) // 2] if heights else 10.0
    paras: list[dict] = []
    current: list[str] = []
    prev_y1: float | None = None

    for line in lines:
        text = _line_text(line)
        rect = fitz.Rect(line["bbox"])
        gap = rect.y0 - prev_y1 if prev_y1 is not None else 0
        heading = _is_heading_text(text)
        current_is_heading = bool(current) and all(_is_heading_text(t) for t in current)

        if current and (gap > median_height * 1.15 or (heading and not current_is_heading)):
            joined = _join_ocr_lines(current)
            if _plain_para_is_useful(joined):
                paras.append(
                    {
                        "text": joined,
                        "bold": all(_is_heading_text(t) for t in current),
                        "indent": False,
                    }
                )
            current = []

        current.append(text)
        prev_y1 = rect.y1

    if current:
        joined = _join_ocr_lines(current)
        if _plain_para_is_useful(joined):
            paras.append(
                {
                    "text": joined,
                    "bold": all(_is_heading_text(t) for t in current),
                    "indent": False,
                }
            )

    return paras


def extract_scanned_paragraphs(src_page: fitz.Page) -> list[dict]:
    text_dict = get_page_text_dict(src_page)
    page_rect = src_page.rect * src_page.derotation_matrix
    mid_x = (page_rect.x0 + page_rect.x1) / 2
    blocks: list[dict] = []

    for block in text_dict["blocks"]:
        if block["type"] != 0:
            continue
        rect = fitz.Rect(block["bbox"])
        raw_text = _normalize_ocr_spaces(" ".join(_line_text(line) for line in block["lines"]))
        if not _plain_para_is_useful(raw_text):
            continue
        if rect.y1 < page_rect.y0 + 62 and rect.height < 18:
            continue
        if rect.y0 > page_rect.y1 - 120 and rect.x1 < mid_x and rect.height < 45:
            continue
        if rect.y0 > page_rect.y1 - 56 and rect.height < 22:
            continue

        is_column = rect.y0 > page_rect.y0 + 360 or rect.height > 120
        column = 0 if rect.x0 < mid_x else 1
        order = (1, column, rect.y0) if is_column else (0, rect.y0, rect.x0)
        blocks.append({"order": order, "block": block})

    blocks.sort(key=lambda item: item["order"])
    paras: list[dict] = []
    for item in blocks:
        paras.extend(_scanned_block_to_paras(item["block"]))
    return paras


def fill_plain_columns(
    page: fitz.Page,
    rect: fitz.Rect,
    paras: list[dict],
    mincho: fitz.Font,
    mincho_bold: fitz.Font,
    sans: fitz.Font,
    sans_bold: fitz.Font,
    fontsize: float,
    *,
    require_width_fit: bool = False,
) -> bool:
    line_height = fontsize * 1.42
    para_gap = fontsize * 0.82
    tw = fitz.TextWriter(page.rect)
    x = rect.x0
    y = rect.y0 + fontsize

    for para in paras:
        font_jp = mincho_bold if para["bold"] else mincho
        font_asc = sans_bold if para["bold"] else sans
        if y > rect.y1:
            return False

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
            if require_width_fit and x + w > rect.x1:
                return False
            tw.append((x, y), token, font=font, fontsize=fontsize)
            x += w

        x = rect.x0
        y += line_height + para_gap

    page.draw_rect(page.rect, width=0, color=None, fill=(1, 1, 1))
    tw.write_text(page)
    return True


def render_scanned_translation_page(
    trans_page: fitz.Page,
    src_page: fitz.Page,
    translator: TranslationService,
    mincho: fitz.Font,
    mincho_bold: fitz.Font,
    sans: fitz.Font,
    sans_bold: fitz.Font,
) -> bool:
    plain_paras = extract_scanned_paragraphs(src_page)

    texts = [para["text"] for para in plain_paras]
    translated = translator.translate_many(texts)
    if not any(new != old and _JAPANESE_TEXT.search(new) for old, new in zip(texts, translated)):
        return False
    for para, text in zip(plain_paras, translated):
        para["text"] = text

    margin_x = 48
    margin_y = 46
    rect = fitz.Rect(margin_x, margin_y, trans_page.rect.x1 - margin_x,
                     trans_page.rect.y1 - margin_y)
    preferred_size = 12.0
    for size in [preferred_size, 10.8, 10.0, 9.2, 8.4, 7.6, 6.9, 6.3]:
        if fill_plain_columns(trans_page, rect, plain_paras,
                              mincho, mincho_bold, sans, sans_bold, size,
                              require_width_fit=size == preferred_size):
            return True
    return False


def translate_table_block(
    page: fitz.Page,
    block: dict,
    translator: TranslationService,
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
# Page creation
# ---------------------------------------------------------------------------

def translate_text_block(
    page: fitz.Page,
    block: dict,
    block_rect: fitz.Rect,
    translator: TranslationService,
    mincho: fitz.Font,
    mincho_bold: fitz.Font,
    sans: fitz.Font,
    sans_bold: fitz.Font,
) -> None:
    paras = parse_block(block)
    if not paras:
        return

    para_texts = translator.translate_many([p["text"] for p in paras])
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

    render_text_block(page, block, block_rect, translated_paras,
                      mincho, mincho_bold, sans, sans_bold)


def _expanded_text_rect(rect: fitz.Rect, page_rect: fitz.Rect) -> fitz.Rect:
    expanded = fitz.Rect(rect)
    expanded.x0 = max(page_rect.x0 + 2, expanded.x0 - 1.0)
    expanded.x1 = min(page_rect.x1 - 2, expanded.x1 + 1.5)
    expanded.y0 = max(page_rect.y0 + 2, expanded.y0 - 1.0)
    expanded.y1 = min(page_rect.y1 - 2, expanded.y1 + 2.0)
    return expanded


def render_text_block(
    page: fitz.Page,
    block: dict,
    block_rect: fitz.Rect,
    translated_paras: list[dict],
    mincho: fitz.Font,
    mincho_bold: fitz.Font,
    sans: fitz.Font,
    sans_bold: fitz.Font,
) -> bool:
    span = get_dominant_span(block)
    preferred_size = span["size"] if span else 10.0
    base_size = preferred_size * 0.9
    text_rect = _expanded_text_rect(block_rect, page.rect)

    for size, line_height in [
        (preferred_size, 1.30),
        (base_size, 1.30),
        (base_size * 0.92, 1.28),
        (base_size * 0.84, 1.25),
        (base_size * 0.76, 1.22),
        (base_size * 0.68, 1.20),
        (base_size * 0.60, 1.18),
        (base_size * 0.56, 1.15),
    ]:
        if fill_para_list(page, text_rect, translated_paras,
                          mincho, mincho_bold, sans, sans_bold,
                          size, line_height, background_rect=block_rect,
                          require_width_fit=size == preferred_size):
            return True
    return False


def collect_text_ops(
    text_dict: dict,
    src_doc: fitz.Document,
    page_num: int,
    table_rects: list[fitz.Rect],
) -> tuple[list[dict], list[dict]]:
    src_page = src_doc[page_num]
    page_rect = src_page.rect * src_page.derotation_matrix
    image_rects = _image_rects(src_page)
    text_ops: list[dict] = []
    table_ops: list[dict] = []

    for block in text_dict["blocks"]:
        if block["type"] != 0:
            continue

        block_rect = fitz.Rect(block["bbox"])
        if not _is_translatable_block(block, page_rect, image_rects):
            continue

        if block_in_table(block_rect, table_rects):
            table_ops.append({"block": block})
            continue

        paras = parse_block(block)
        if paras:
            text_ops.append({"block": block, "rect": block_rect, "paras": paras})

    return text_ops, table_ops


def create_translated_page(
    trans_page: fitz.Page,
    src_page: fitz.Page,
    translator: TranslationService,
    mincho: fitz.Font,
    mincho_bold: fitz.Font,
    sans: fitz.Font,
    sans_bold: fitz.Font,
) -> bool:
    """Draw translated text and its background masks on a blank overlay page."""
    if is_scanned_page(src_page):
        return render_scanned_translation_page(trans_page, src_page, translator,
                                               mincho, mincho_bold, sans, sans_bold)

    text_dict = get_page_text_dict(src_page)
    table_rects = get_table_rects(src_page)
    text_ops, table_ops = collect_text_ops(
        text_dict, src_page.parent, src_page.number, table_rects
    )

    all_texts: list[str] = []
    slots: list[tuple[dict, int]] = []
    rendered = False
    for op in text_ops:
        for para_index, para in enumerate(op["paras"]):
            slots.append((op, para_index))
            all_texts.append(para["text"])

    translated_texts = translator.translate_many(all_texts)

    for (op, para_index), translated in zip(slots, translated_texts):
        para = op["paras"][para_index]
        para["translated"] = translated

    for op in text_ops:
        translated_paras = []
        changed = False
        for para in op["paras"]:
            translated = para.get("translated", para["text"])
            if translated != para["text"] and _JAPANESE_TEXT.search(translated):
                changed = True
            translated_paras.append(
                {"text": translated, "bold": para["bold"], "indent": para["indent"]}
            )
        if changed:
            if render_text_block(trans_page, op["block"], op["rect"], translated_paras,
                                 mincho, mincho_bold, sans, sans_bold):
                rendered = True
            else:
                print("  [warn] 訳文がテキスト領域に収まりませんでした", file=sys.stderr)

    # Tables and very dense grid-like regions are left untouched. Span-level
    # translation often makes narrow cells unreadable and costs many requests.
    _ = table_ops
    return rendered


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def _fit_rect(src: fitz.Rect, dst: fitz.Rect) -> fitz.Rect:
    scale = min(dst.width / src.width, dst.height / src.height)
    width = src.width * scale
    height = src.height * scale
    x0 = dst.x0 + (dst.width - width) / 2
    y0 = dst.y0 + (dst.height - height) / 2
    return fitz.Rect(x0, y0, x0 + width, y0 + height)


def create_two_up_document(
    source_doc: fitz.Document, translation_doc: fitz.Document
) -> fitz.Document:
    """Place each original page twice and overlay its translation on the right."""
    if len(source_doc) == 0:
        return fitz.open()

    base_rect = source_doc[0].rect
    if base_rect.height >= base_rect.width:
        sheet_width = base_rect.height
        sheet_height = base_rect.width
    else:
        sheet_width = base_rect.width
        sheet_height = base_rect.height

    output_doc = fitz.open()
    for page_num, src_page in enumerate(source_doc):
        sheet = output_doc.new_page(width=sheet_width, height=sheet_height)
        left_cell = fitz.Rect(0, 0, sheet_width / 2, sheet_height)
        right_cell = fitz.Rect(sheet_width / 2, 0, sheet_width, sheet_height)

        left_rect = _fit_rect(src_page.rect, left_cell)
        right_rect = _fit_rect(src_page.rect, right_cell)
        rotation = src_page.rotation
        if src_page.get_contents():
            # show_pdf_page uses the source rectangle as a clip. Place the
            # unrotated page and apply its rotation to both layers explicitly.
            if rotation:
                src_page.set_rotation(0)
            try:
                sheet.show_pdf_page(left_rect, source_doc, page_num, rotate=-rotation)
                sheet.show_pdf_page(right_rect, source_doc, page_num, rotate=-rotation)
            finally:
                if rotation:
                    src_page.set_rotation(rotation)
        if translation_doc[page_num].get_contents():
            sheet.show_pdf_page(right_rect, translation_doc, page_num, rotate=-rotation)

    return output_doc


def translate_pdf(input_path: str, output_path: str) -> None:
    print(f"Opening: {input_path}", flush=True)
    translator = TranslationService()
    fonts = load_fonts()

    with fitz.open(input_path) as source_doc, fitz.open() as translation_doc:
        total = len(source_doc)
        print(f"Pages: {total}", flush=True)

        translated_pages = 0
        for page_num, src_page in enumerate(source_doc):
            print(f"[{page_num + 1}/{total}] Translating...", flush=True)
            src_rect = src_page.rect * src_page.derotation_matrix
            trans_page = translation_doc.new_page(width=src_rect.width, height=src_rect.height)
            if create_translated_page(trans_page, src_page, translator, *fonts):
                translated_pages += 1

        if not translated_pages:
            raise TranslationError("PDF に描画できた日本語訳がありません")

        print("Subsetting translation fonts...", flush=True)
        try:
            # Subsetting a merged document can rewrite the widths of fonts
            # embedded in the source PDF, changing the original typesetting.
            translation_doc.subset_fonts()
        except Exception as e:
            print(f"  [warn] font subsetting failed: {e}", file=sys.stderr)

        print("Creating 2-up layout...", flush=True)
        with create_two_up_document(source_doc, translation_doc) as two_up_doc:
            print(f"Saving: {output_path}", flush=True)
            with tempfile.TemporaryDirectory(dir=Path(output_path).parent,
                                             prefix=".paper-translator-") as temp_dir:
                staged_pdf = Path(temp_dir) / "translation.pdf"
                two_up_doc.save(
                    staged_pdf,
                    garbage=4,
                    deflate=True,
                    deflate_images=True,
                    deflate_fonts=True,
                    use_objstms=1,
                    compression_effort=9,
                )
                os.replace(staged_pdf, output_path)

    stats = translator.stats
    print(
        "Translation stats: "
        f"translated_pages={translated_pages}/{total}, "
        f"requests={stats.requests}, batches={stats.batch_requests}, "
        f"cache_hits={stats.cache_hits}, skipped={stats.skipped}, "
        f"errors={stats.errors}",
        flush=True,
    )
    print("Done.", flush=True)


def default_output_path(input_path: str) -> str:
    path = Path(input_path)
    return str(path.with_name(f"{path.stem}_ja.pdf"))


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

    try:
        translate_pdf(input_path, output_path)
    except TranslationError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
