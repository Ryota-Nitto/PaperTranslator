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
from dataclasses import dataclass
from pathlib import Path
import fitz  # PyMuPDF
from deep_translator import GoogleTranslator

MINCHO_PATH = "/System/Library/Fonts/ヒラギノ明朝 ProN.ttc"

SKIP_PATTERN = re.compile(
    r'^[\d\s\.\,\;\:\!\?\(\)\[\]\{\}\-\+\=\*\/\\\|\<\>\"\'`~@#$%^&_]+$'
)

_LAYOUT_IMPORT_WARNED = False
_LAYOUT_RUNTIME_WARNED = False
_NETWORK_UNAVAILABLE_PATTERNS = (
    "Failed to resolve",
    "nodename nor servname provided",
    "NameResolutionError",
)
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
    words = re.findall(r"[A-Za-z][A-Za-z'-]*", text)
    if len(words) == 1 and len(words[0]) < 8:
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


class TranslationService:
    """Small batching/caching wrapper around GoogleTranslator."""

    # Google's unofficial translate endpoint intermittently rejects a
    # fraction of requests ("No translation was found...") when hit with
    # back-to-back calls and no delay. Retrying after a short backoff nearly
    # always succeeds; a run of consecutive failures gets a longer cooldown
    # so the whole document doesn't degrade into untranslated passthrough.
    MAX_RETRIES = 3
    RETRY_BASE_DELAY = 1.5
    COOLDOWN_THRESHOLD = 4
    COOLDOWN_SECONDS = 15.0

    def __init__(self, source: str = "en", target: str = "ja",
                 throttle_seconds: float = 0.4, max_chars: int = 4200):
        self.source = source
        self.target = target
        self.throttle_seconds = throttle_seconds
        self.max_chars = max_chars
        self.translator = GoogleTranslator(source=source, target=target)
        self.cache: dict[str, str] = {}
        self.stats = TranslationStats()
        self.network_unavailable = False
        self.consecutive_errors = 0

    def _remember_error(self, exc: Exception, context: str) -> None:
        self.stats.errors += 1
        message = _compact_error_message(str(exc))
        print(f"  [warn] {context}: {message}", file=sys.stderr)
        if any(pattern in message for pattern in _NETWORK_UNAVAILABLE_PATTERNS):
            self.network_unavailable = True

    def _throttle(self) -> None:
        if self.throttle_seconds > 0:
            time.sleep(self.throttle_seconds)

    def _call_translate(self, text: str) -> str:
        """Call the underlying translator with retry+backoff.

        Raises the last exception if every attempt fails.
        """
        last_exc: Exception | None = None
        for attempt in range(self.MAX_RETRIES):
            if attempt > 0:
                time.sleep(self.RETRY_BASE_DELAY * (2 ** (attempt - 1)))
            else:
                self._throttle()
            try:
                result = self.translator.translate(text)
                self.consecutive_errors = 0
                return result
            except Exception as e:
                last_exc = e
                self.consecutive_errors += 1
                if self.consecutive_errors >= self.COOLDOWN_THRESHOLD:
                    print(
                        f"  [warn] {self.consecutive_errors} consecutive "
                        f"translation errors, cooling down "
                        f"{self.COOLDOWN_SECONDS:.0f}s...",
                        file=sys.stderr,
                    )
                    time.sleep(self.COOLDOWN_SECONDS)
                    self.consecutive_errors = 0
        raise last_exc

    def translate_one(self, text: str) -> str:
        if not should_translate(text):
            self.stats.skipped += 1
            return text
        if text in self.cache:
            self.stats.cache_hits += 1
            return self.cache[text]
        if self.network_unavailable:
            return text

        try:
            result = self._call_translate(text)
            self.stats.requests += 1
            translated = result if result else text
            self.cache[text] = translated
            return translated
        except Exception as e:
            self._remember_error(e, "translation error")
            return text

    def translate_many(self, texts: list[str]) -> list[str]:
        result = list(texts)
        pending: list[tuple[int, str]] = []
        long_pending: list[tuple[int, str]] = []

        for i, text in enumerate(texts):
            if not should_translate(text):
                self.stats.skipped += 1
            elif text in self.cache:
                self.stats.cache_hits += 1
                result[i] = self.cache[text]
            elif len(text) > self.max_chars // 2:
                long_pending.append((i, text))
            else:
                pending.append((i, text))

        if self.network_unavailable:
            return result

        for chunk in self._chunks(pending):
            translated = self._translate_chunk(chunk)
            if translated is None:
                for i, text in chunk:
                    result[i] = self.translate_one(text)
            else:
                for i, text in chunk:
                    value = translated.get(i, text)
                    if _looks_untranslated(text, value):
                        value = self.translate_one(text)
                    self.cache[text] = value
                    result[i] = value

        for i, text in long_pending:
            result[i] = self.translate_one(text)

        return result

    def _chunks(self, items: list[tuple[int, str]]) -> list[list[tuple[int, str]]]:
        chunks: list[list[tuple[int, str]]] = []
        current: list[tuple[int, str]] = []
        current_len = 0
        for item in items:
            marker_len = len(f"\n<<<PT{item[0]}>>>\n")
            item_len = marker_len + len(item[1])
            if current and current_len + item_len > self.max_chars:
                chunks.append(current)
                current = []
                current_len = 0
            current.append(item)
            current_len += item_len
        if current:
            chunks.append(current)
        return chunks

    def _translate_chunk(self, chunk: list[tuple[int, str]]) -> dict[int, str] | None:
        if len(chunk) == 1:
            i, text = chunk[0]
            return {i: self.translate_one(text)}

        combined = "\n".join(f"<<<PT{i}>>>\n{text}" for i, text in chunk)
        try:
            translated = self._call_translate(combined)
            self.stats.requests += 1
            self.stats.batch_requests += 1
        except Exception as e:
            self._remember_error(e, "batch translation error")
            return None

        parsed: dict[int, str] = {}
        matches = list(re.finditer(r"<<<PT(\d+)>>>", translated or ""))
        if len(matches) != len(chunk):
            return None

        for n, match in enumerate(matches):
            start = match.end()
            end = matches[n + 1].start() if n + 1 < len(matches) else len(translated)
            parsed[int(match.group(1))] = translated[start:end].strip()

        return parsed


def translate_block(translator: GoogleTranslator | TranslationService, text: str) -> str:
    """Translate text, preserving \\n paragraph breaks."""
    if isinstance(translator, TranslationService):
        return "\n".join(translator.translate_many(text.split("\n")))

    paragraphs = text.split("\n")
    translated = []
    for para in paragraphs:
        translated.append(_translate_para(translator, para))
    return "\n".join(translated)


def _compact_error_message(message: str, limit: int = 700) -> str:
    caused_by = message.find(" (Caused by ")
    if len(message) <= limit:
        return message
    if caused_by > 0:
        head = message[:min(caused_by, limit // 2)].rstrip()
        tail = message[caused_by:]
        remaining = max(80, limit - len(head) - 4)
        return head + " ... " + tail[-remaining:].lstrip()
    return message[:limit].rstrip() + "..."


def _looks_untranslated(source: str, translated: str) -> bool:
    if source.strip() != translated.strip():
        return False
    words = re.findall(r"[A-Za-z][A-Za-z'-]*", source)
    return len(words) >= 6


def _translate_para(translator: GoogleTranslator, text: str) -> str:
    if not should_translate(text):
        return text
    try:
        result = translator.translate(text)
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


def _is_figure_or_table_caption(text: str) -> bool:
    return bool(re.match(r"^\s*(figure|fig\.|table)\s+\d+", text, re.I))


def _is_translatable_block(block: dict, page_rect: fitz.Rect,
                           image_rects: list[fitz.Rect]) -> bool:
    rect = fitz.Rect(block["bbox"])
    text = _block_text(block)
    if not text:
        return False
    if _is_running_header_or_footer(rect, page_rect, text):
        return False
    if _is_figure_or_table_caption(text):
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
    page_rect = src_page.rect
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
            tw.append((x, y), token, font=font, fontsize=fontsize)
            x += w

        x = rect.x0
        y += line_height + para_gap

    tw.write_text(page)
    return True


def render_scanned_translation_page(
    trans_page: fitz.Page,
    src_page: fitz.Page,
    translator: GoogleTranslator | TranslationService,
    mincho: fitz.Font,
    mincho_bold: fitz.Font,
    sans: fitz.Font,
    sans_bold: fitz.Font,
) -> None:
    plain_paras = extract_scanned_paragraphs(src_page)

    texts = [para["text"] for para in plain_paras]
    translated = (
        translator.translate_many(texts)
        if isinstance(translator, TranslationService)
        else _translate_paras_batch(translator, texts)
    )
    for para, text in zip(plain_paras, translated):
        para["text"] = text

    trans_page.draw_rect(trans_page.rect, color=(1, 1, 1), fill=(1, 1, 1))
    margin_x = 48
    margin_y = 46
    rect = fitz.Rect(margin_x, margin_y, trans_page.rect.x1 - margin_x,
                     trans_page.rect.y1 - margin_y)
    for size in [10.8, 10.0, 9.2, 8.4, 7.6, 6.9]:
        if fill_plain_columns(trans_page, rect, plain_paras,
                              mincho, mincho_bold, sans, sans_bold, size):
            return
    fill_plain_columns(trans_page, rect, plain_paras,
                       mincho, mincho_bold, sans, sans_bold, 6.3)


def translate_table_block(
    page: fitz.Page,
    block: dict,
    translator: GoogleTranslator | TranslationService,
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
    translator: GoogleTranslator | TranslationService, para_texts: list[str]
) -> list[str]:
    """Translate multiple paragraph texts in a single API call when possible.

    Falls back to individual calls if the batch is too long or the response
    cannot be split back into the original number of paragraphs.
    """
    if isinstance(translator, TranslationService):
        return translator.translate_many(para_texts)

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
    translator: GoogleTranslator | TranslationService,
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
) -> None:
    span = get_dominant_span(block)
    base_size = (span["size"] if span else 10.0) * 0.9
    text_rect = _expanded_text_rect(block_rect, page.rect)

    page.draw_rect(block_rect, color=(1, 1, 1), fill=(1, 1, 1))
    for size, line_height in [
        (base_size, 1.30),
        (base_size * 0.92, 1.28),
        (base_size * 0.84, 1.25),
        (base_size * 0.76, 1.22),
        (base_size * 0.68, 1.20),
        (base_size * 0.60, 1.18),
    ]:
        if fill_para_list(page, text_rect, translated_paras,
                          mincho, mincho_bold, sans, sans_bold,
                          size, line_height):
            break
    else:
        fill_para_list(page, text_rect, translated_paras,
                       mincho, mincho_bold, sans, sans_bold,
                       base_size * 0.56, 1.15)


def collect_text_ops(
    text_dict: dict,
    src_doc: fitz.Document,
    page_num: int,
    table_rects: list[fitz.Rect],
) -> tuple[list[dict], list[dict]]:
    src_page = src_doc[page_num]
    page_rect = src_page.rect
    image_rects = _image_rects(src_page)
    text_ops: list[dict] = []
    table_ops: list[dict] = []

    for block in text_dict["blocks"]:
        if block["type"] != 0:
            continue

        block_rect = fitz.Rect(block["bbox"])
        if not _is_translatable_block(block, src_page.rect, image_rects):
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
    translator: GoogleTranslator | TranslationService,
    mincho: fitz.Font,
    mincho_bold: fitz.Font,
    sans: fitz.Font,
    sans_bold: fitz.Font,
) -> None:
    """Translate text on trans_page (an in-place copy of src_page)."""
    if is_scanned_page(src_page):
        render_scanned_translation_page(trans_page, src_page, translator,
                                        mincho, mincho_bold, sans, sans_bold)
        return

    text_dict = get_page_text_dict(src_page)
    table_rects = get_table_rects(src_page)
    text_ops, table_ops = collect_text_ops(
        text_dict, src_page.parent, src_page.number, table_rects
    )

    all_texts: list[str] = []
    slots: list[tuple[dict, int]] = []
    for op in text_ops:
        for para_index, para in enumerate(op["paras"]):
            slots.append((op, para_index))
            all_texts.append(para["text"])

    translated_texts = (
        translator.translate_many(all_texts)
        if isinstance(translator, TranslationService)
        else _translate_paras_batch(translator, all_texts)
    )

    for (op, para_index), translated in zip(slots, translated_texts):
        para = op["paras"][para_index]
        para["translated"] = translated

    for op in text_ops:
        translated_paras = []
        changed = False
        for para in op["paras"]:
            translated = para.get("translated", para["text"])
            changed = changed or translated != para["text"]
            translated_paras.append(
                {"text": translated, "bold": para["bold"], "indent": para["indent"]}
            )
        if changed:
            render_text_block(trans_page, op["block"], op["rect"], translated_paras,
                              mincho, mincho_bold, sans, sans_bold)

    # Tables and very dense grid-like regions are left untouched. Span-level
    # translation often makes narrow cells unreadable and costs many requests.
    _ = table_ops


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


def _fit_rect(src: fitz.Rect, dst: fitz.Rect) -> fitz.Rect:
    scale = min(dst.width / src.width, dst.height / src.height)
    width = src.width * scale
    height = src.height * scale
    x0 = dst.x0 + (dst.width - width) / 2
    y0 = dst.y0 + (dst.height - height) / 2
    return fitz.Rect(x0, y0, x0 + width, y0 + height)


def create_two_up_document(source_doc: fitz.Document) -> fitz.Document:
    """Place each adjacent pair of pages side-by-side on one full sheet."""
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
    for page_num in range(0, len(source_doc), 2):
        sheet = output_doc.new_page(width=sheet_width, height=sheet_height)
        left_cell = fitz.Rect(0, 0, sheet_width / 2, sheet_height)
        right_cell = fitz.Rect(sheet_width / 2, 0, sheet_width, sheet_height)

        left_rect = _fit_rect(source_doc[page_num].rect, left_cell)
        sheet.show_pdf_page(left_rect, source_doc, page_num, keep_proportion=True)

        if page_num + 1 < len(source_doc):
            right_rect = _fit_rect(source_doc[page_num + 1].rect, right_cell)
            sheet.show_pdf_page(right_rect, source_doc, page_num + 1,
                                keep_proportion=True)

    return output_doc


def translate_pdf(input_path: str, output_path: str) -> None:
    import os
    print(f"Opening: {input_path}", flush=True)
    source_doc = fitz.open(input_path)
    output_doc = fitz.open()
    output_doc.insert_pdf(source_doc)
    translator = TranslationService(source="en", target="ja")
    mincho, mincho_bold, sans, sans_bold = load_fonts()

    total = len(source_doc)
    print(f"Pages: {total}", flush=True)
    notify(f"開始: 全{total}ページ")

    for page_num in reversed(range(total)):
        output_doc.fullcopy_page(
            page_num,
            to=(page_num + 1 if page_num + 1 < total else -1),
        )

    for page_num in range(total):
        print(f"[{page_num + 1}/{total}] Translating...", flush=True)
        trans_page = output_doc[page_num * 2 + 1]
        create_translated_page(trans_page, source_doc[page_num],
                               translator, mincho, mincho_bold, sans, sans_bold)

        notify(f"{page_num + 1}/{total}ページ 翻訳完了")

    print("Creating 2-up layout...", flush=True)
    two_up_doc = create_two_up_document(output_doc)

    print("Subsetting fonts...", flush=True)
    try:
        two_up_doc.subset_fonts()
    except Exception as e:
        print(f"  [warn] font subsetting failed: {e}", file=sys.stderr)

    print(f"Saving: {output_path}", flush=True)
    two_up_doc.save(
        output_path,
        garbage=4,
        deflate=True,
        deflate_images=True,
        deflate_fonts=True,
        use_objstms=1,
        compression_effort=9,
    )
    two_up_doc.close()
    output_doc.close()
    source_doc.close()
    stats = translator.stats
    print(
        "Translation stats: "
        f"requests={stats.requests}, batches={stats.batch_requests}, "
        f"cache_hits={stats.cache_hits}, skipped={stats.skipped}, "
        f"errors={stats.errors}",
        flush=True,
    )
    print("Done.", flush=True)
    notify(f"完了: {os.path.basename(output_path)}")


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

    translate_pdf(input_path, output_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
