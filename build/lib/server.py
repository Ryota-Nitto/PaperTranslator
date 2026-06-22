#!/usr/bin/env python3
"""
Local Flask server for the PDF Translator Chrome extension.

Usage:
    python server.py
    PORT=8080 python server.py  # custom port

Endpoints:
    GET  /health          — liveness check
    POST /translate       — translate PDF bytes (multipart/form-data, field: "pdf")
    POST /translate-url   — translate PDF at a URL (JSON: {"url": "https://..."})
"""

import io
import os
import sys
import urllib.request
import urllib.error
from http import HTTPStatus

try:
    from flask import Flask, request, send_file, jsonify
except ImportError:
    sys.exit("Missing flask. Run: pip install flask")

# Import translation helpers from translate_pdf.py (same directory)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import translate_pdf as _tp
except ImportError:
    sys.exit("translate_pdf.py not found next to server.py")

app = Flask(__name__)


# ---------------------------------------------------------------------------
# CORS (allow Chrome extension origin and localhost)
# ---------------------------------------------------------------------------

@app.after_request
def _cors(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    return response


@app.route("/health", methods=["GET", "OPTIONS"])
def health():
    if request.method == "OPTIONS":
        return "", HTTPStatus.NO_CONTENT
    return jsonify({"status": "ok"})


# ---------------------------------------------------------------------------
# Shared translation logic
# ---------------------------------------------------------------------------

def _translate_bytes(pdf_bytes: bytes) -> bytes:
    """Run the full translation pipeline on raw PDF bytes."""
    import fitz
    from deep_translator import GoogleTranslator

    source_doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    output_doc = fitz.open()
    translator = GoogleTranslator(source="en", target="ja")
    mincho, mincho_bold, sans, sans_bold = _tp.load_fonts()

    total = len(source_doc)
    print(f"Pages: {total}", flush=True)

    for page_num in range(total):
        print(f"[{page_num + 1}/{total}] Copying original...", flush=True)
        output_doc.insert_pdf(source_doc, from_page=page_num, to_page=page_num)
        print(f"[{page_num + 1}/{total}] Translating...", flush=True)
        _tp.create_translated_page(
            output_doc, source_doc, page_num,
            translator, mincho, mincho_bold, sans, sans_bold,
        )

    buf = io.BytesIO()
    output_doc.save(buf, garbage=4, deflate=True)
    output_doc.close()
    source_doc.close()
    return buf.getvalue()


def _send_pdf(pdf_bytes: bytes, filename: str = "translated.pdf"):
    return send_file(
        io.BytesIO(pdf_bytes),
        mimetype="application/pdf",
        as_attachment=True,
        download_name=filename,
    )


# ---------------------------------------------------------------------------
# POST /translate  — multipart upload
# ---------------------------------------------------------------------------

@app.route("/translate", methods=["POST", "OPTIONS"])
def translate():
    if request.method == "OPTIONS":
        return "", HTTPStatus.NO_CONTENT

    if "pdf" not in request.files:
        return jsonify({"error": "'pdf' field required"}), HTTPStatus.BAD_REQUEST

    pdf_bytes = request.files["pdf"].read()
    if not pdf_bytes:
        return jsonify({"error": "empty file"}), HTTPStatus.BAD_REQUEST

    original_name = request.files["pdf"].filename or "document.pdf"
    out_name = original_name.replace(".pdf", "_translated.pdf")

    try:
        result = _translate_bytes(pdf_bytes)
        return _send_pdf(result, out_name)
    except Exception as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return jsonify({"error": str(exc)}), HTTPStatus.INTERNAL_SERVER_ERROR


# ---------------------------------------------------------------------------
# POST /translate-url  — server fetches PDF from URL (avoids browser CORS)
# ---------------------------------------------------------------------------

@app.route("/translate-url", methods=["POST", "OPTIONS"])
def translate_url():
    if request.method == "OPTIONS":
        return "", HTTPStatus.NO_CONTENT

    data = request.get_json(silent=True)
    if not data or "url" not in data:
        return jsonify({"error": "'url' field required"}), HTTPStatus.BAD_REQUEST

    pdf_url = data["url"]
    print(f"Fetching: {pdf_url}", flush=True)

    try:
        req = urllib.request.Request(
            pdf_url,
            headers={"User-Agent": "Mozilla/5.0 (compatible; PDFTranslator/1.0)"},
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            pdf_bytes = resp.read()
    except urllib.error.HTTPError as exc:
        return jsonify({"error": f"URL fetch failed: HTTP {exc.code}"}), HTTPStatus.BAD_REQUEST
    except Exception as exc:
        return jsonify({"error": f"URL fetch failed: {exc}"}), HTTPStatus.BAD_REQUEST

    if not pdf_bytes:
        return jsonify({"error": "Downloaded PDF is empty"}), HTTPStatus.BAD_REQUEST

    filename = pdf_url.rstrip("/").split("/")[-1].split("?")[0] or "document.pdf"
    if not filename.lower().endswith(".pdf"):
        filename += ".pdf"
    out_name = filename.replace(".pdf", "_translated.pdf")

    try:
        result = _translate_bytes(pdf_bytes)
        return _send_pdf(result, out_name)
    except Exception as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return jsonify({"error": str(exc)}), HTTPStatus.INTERNAL_SERVER_ERROR


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5050))
    print(f"PDF Translation Server → http://localhost:{port}")
    print("Press Ctrl+C to stop.\n")
    # threaded=False: translation is CPU/IO heavy; concurrent requests would compete
    app.run(host="127.0.0.1", port=port, debug=False, threaded=False)
