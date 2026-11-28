"""
skills/file_reader.py — File attachment & document reading for DODO
Handles PDF, Word (.docx), images, and plain text files.

Dependencies:
    pip install pypdf python-docx Pillow chardet
"""

from __future__ import annotations

import base64
import os
import re
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Optional dependency guards
# ---------------------------------------------------------------------------

def _try_import(module: str, package: str | None = None):
    """Return (module, None) or (None, install_hint) string."""
    import importlib
    pkg = package or module
    try:
        return importlib.import_module(module), None
    except ImportError:
        return None, f"Install {pkg}: pip install {pkg}"


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

MAX_FILE_SIZE_BYTES = 50 * 1024 * 1024  # 50 MB
TEXT_CONTENT_LIMIT = 15_000            # chars sent to AI
PREVIEW_DEFAULT_MAX = 500

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}
TEXT_EXTENSIONS = {
    ".txt", ".md", ".py", ".js", ".ts", ".css", ".html", ".htm",
    ".csv", ".json", ".xml", ".yaml", ".yml", ".toml", ".ini",
    ".sh", ".bat", ".ps1", ".rs", ".go", ".c", ".cpp", ".h",
    ".java", ".rb", ".php", ".swift", ".kt",
}
CODE_EXTENSIONS = {
    ".py", ".js", ".ts", ".css", ".html", ".htm", ".sh", ".bat",
    ".ps1", ".rs", ".go", ".c", ".cpp", ".h", ".java", ".rb",
    ".php", ".swift", ".kt",
}


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _check_size(file_path: str) -> str | None:
    """Return an error string if the file exceeds MAX_FILE_SIZE_BYTES, else None."""
    try:
        size = os.path.getsize(file_path)
    except OSError as e:
        return f"Cannot read file: {e}"
    if size > MAX_FILE_SIZE_BYTES:
        mb = size / (1024 * 1024)
        return f"File too large ({mb:.1f} MB). Maximum supported size is 50 MB."
    return None


def _detect_encoding(raw: bytes) -> str:
    """Detect byte-string encoding using chardet, falling back to utf-8."""
    chardet_mod, _ = _try_import("chardet")
    if chardet_mod:
        result = chardet_mod.detect(raw)
        enc = result.get("encoding") or "utf-8"
        return enc
    # Heuristic fallback: try utf-8 then latin-1
    for enc in ("utf-8", "utf-8-sig", "latin-1", "cp1252"):
        try:
            raw.decode(enc)
            return enc
        except (UnicodeDecodeError, LookupError):
            continue
    return "utf-8"


def _word_count(text: str) -> int:
    return len(re.findall(r"\S+", text))


def _make_error_result(filename: str, message: str) -> dict:
    return {
        "type": "error",
        "content": message,
        "summary": message,
        "pages": 0,
        "word_count": 0,
        "filename": filename,
        "error": True,
    }


# ---------------------------------------------------------------------------
# File-type readers
# ---------------------------------------------------------------------------

def _read_pdf(file_path: str, filename: str) -> dict:
    """Extract text from a PDF using pypdf (preferred) or PyPDF2."""
    # Try pypdf first, then PyPDF2
    pypdf_mod, hint1 = _try_import("pypdf")
    pyPDF2_mod, hint2 = _try_import("PyPDF2")

    reader_mod = pypdf_mod or pyPDF2_mod
    if reader_mod is None:
        install_hint = "Install pypdf: pip install pypdf"
        return _make_error_result(filename, install_hint)

    try:
        with open(file_path, "rb") as fh:
            reader = reader_mod.PdfReader(fh)
            pages = len(reader.pages)
            page_texts: list[str] = []
            total_chars = 0
            for i, page in enumerate(reader.pages):
                try:
                    text = page.extract_text() or ""
                except Exception:
                    text = ""
                page_texts.append(text)
                total_chars += len(text)

        full_text = "\n\n".join(
            f"[Page {i+1}]\n{t}" for i, t in enumerate(page_texts)
        ).strip()

        # Heuristic: if fewer than 100 chars per page on average, likely image-heavy
        avg_chars = total_chars / max(pages, 1)
        content_type = "text"
        summary_note = ""
        if avg_chars < 100:
            content_type = "mixed"
            summary_note = " ⚠️ This PDF appears to be mostly images (low text density). Vision model recommended."

        words = _word_count(full_text)
        summary = (
            f"PDF document · {pages} page{'s' if pages != 1 else ''} · {words:,} words"
            + summary_note
        )

        return {
            "type": content_type,
            "content": full_text,
            "summary": summary,
            "pages": pages,
            "word_count": words,
            "filename": filename,
            "needs_vision": avg_chars < 100,
        }

    except Exception as e:
        return _make_error_result(filename, f"Failed to read PDF: {e}")


def _read_docx(file_path: str, filename: str) -> dict:
    """Extract text from a Word .docx file using python-docx."""
    docx_mod, hint = _try_import("docx", "python-docx")
    if docx_mod is None:
        return _make_error_result(filename, hint)

    try:
        doc = docx_mod.Document(file_path)
        sections: list[str] = []

        # Paragraphs (including headings)
        for para in doc.paragraphs:
            text = para.text.strip()
            if not text:
                continue
            style = para.style.name if para.style else ""
            if "Heading" in style:
                level = "".join(filter(str.isdigit, style)) or "1"
                prefix = "#" * min(int(level), 6)
                sections.append(f"{prefix} {text}")
            else:
                sections.append(text)

        # Tables
        for table in doc.tables:
            rows: list[str] = []
            for row in table.rows:
                cells = [cell.text.strip() for cell in row.cells]
                rows.append(" | ".join(cells))
            if rows:
                sections.append("\n[Table]\n" + "\n".join(rows))

        full_text = "\n\n".join(sections).strip()
        words = _word_count(full_text)
        # DOCX has no concept of "pages" without rendering; approximate
        approx_pages = max(1, words // 300)
        summary = (
            f"Word document · ~{approx_pages} page{'s' if approx_pages != 1 else ''}"
            f" · {words:,} words · {len(doc.tables)} table{'s' if len(doc.tables) != 1 else ''}"
        )

        return {
            "type": "text",
            "content": full_text,
            "summary": summary,
            "pages": approx_pages,
            "word_count": words,
            "filename": filename,
        }

    except Exception as e:
        return _make_error_result(filename, f"Failed to read DOCX: {e}")


def _read_image(file_path: str, filename: str) -> dict:
    """Encode image as base64 for multimodal AI."""
    pil_mod, hint = _try_import("PIL.Image", "Pillow")
    if pil_mod is None:
        pil_mod, hint = _try_import("PIL", "Pillow")

    ext = Path(file_path).suffix.lower().lstrip(".")
    mime_map = {
        "jpg": "image/jpeg", "jpeg": "image/jpeg",
        "png": "image/png", "gif": "image/gif",
        "webp": "image/webp", "bmp": "image/bmp",
    }
    mime = mime_map.get(ext, "image/jpeg")

    # Gather image metadata if Pillow available
    width = height = None
    mode = None
    if pil_mod is not None:
        try:
            import PIL.Image as PILImage
            with PILImage.open(file_path) as img:
                width, height = img.size
                mode = img.mode
        except Exception:
            pass

    try:
        with open(file_path, "rb") as fh:
            raw = fh.read()
        b64 = base64.b64encode(raw).decode("ascii")
    except Exception as e:
        return _make_error_result(filename, f"Failed to read image: {e}")

    size_kb = os.path.getsize(file_path) / 1024
    dim_str = f"{width}×{height}" if width and height else "unknown dimensions"
    summary = f"Image file · {ext.upper()} · {dim_str} · {size_kb:.1f} KB"

    return {
        "type": "image",
        "content": b64,
        "mime_type": mime,
        "summary": summary,
        "pages": 1,
        "word_count": 0,
        "filename": filename,
        "width": width,
        "height": height,
        "mode": mode,
    }


def _read_text(file_path: str, filename: str) -> dict:
    """Read a plain text / code / data file with encoding detection."""
    try:
        with open(file_path, "rb") as fh:
            raw = fh.read()
    except Exception as e:
        return _make_error_result(filename, f"Failed to read file: {e}")

    encoding = _detect_encoding(raw)
    try:
        text = raw.decode(encoding, errors="replace")
    except Exception:
        text = raw.decode("utf-8", errors="replace")

    words = _word_count(text)
    lines = text.count("\n") + 1
    ext = Path(file_path).suffix.lower()
    kind = "code" if ext in CODE_EXTENSIONS else "text"
    summary = f"{kind.capitalize()} file · {lines:,} lines · {words:,} words · {encoding}"

    return {
        "type": "text",
        "content": text,
        "summary": summary,
        "pages": 1,
        "word_count": words,
        "filename": filename,
        "encoding": encoding,
        "line_count": lines,
    }


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def read_file_for_ai(file_path: str) -> dict:
    """
    Read and parse a file, returning a dict ready for the AI layer.

    Returns:
        {
            "type": "text" | "image" | "mixed" | "error",
            "content": str,          # text content or base64 for images
            "summary": str,          # human-readable description
            "pages": int,
            "word_count": int,
            "filename": str,
            # extra keys depending on type (mime_type, encoding, needs_vision, …)
        }
    """
    path = Path(file_path)
    filename = path.name
    ext = path.suffix.lower()

    # --- existence check ---
    if not path.exists():
        return _make_error_result(filename, f"File not found: {file_path}")
    if not path.is_file():
        return _make_error_result(filename, f"Path is not a file: {file_path}")

    # --- size guard ---
    size_err = _check_size(file_path)
    if size_err:
        return _make_error_result(filename, size_err)

    # --- dispatch by extension ---
    if ext == ".pdf":
        return _read_pdf(file_path, filename)
    elif ext == ".docx":
        return _read_docx(file_path, filename)
    elif ext in IMAGE_EXTENSIONS:
        return _read_image(file_path, filename)
    elif ext in TEXT_EXTENSIONS:
        return _read_text(file_path, filename)
    else:
        # Try reading as text anyway (UTF-8) for unknown extensions
        try:
            with open(file_path, "rb") as fh:
                raw = fh.read(4096)
            # Cheap binary check: more than 30% non-printable → binary
            printable = sum(1 for b in raw if 32 <= b < 127 or b in (9, 10, 13))
            ratio = printable / max(len(raw), 1)
            if ratio > 0.70:
                return _read_text(file_path, filename)
        except Exception:
            pass
        return _make_error_result(
            filename,
            f"Unsupported file type '{ext}'. "
            "Supported: PDF, DOCX, images (jpg/png/gif/webp/bmp), "
            "and text files (txt/md/py/js/json/csv/xml/html…)"
        )


def prepare_messages_with_file(
    user_message: str,
    file_path: str,
    model_has_vision: bool,
) -> list[dict[str, Any]]:
    """
    Build an OpenAI-compatible messages list that includes the attached file.

    Args:
        user_message:     The user's text prompt.
        file_path:        Path to the attached file.
        model_has_vision: Whether the active model supports image inputs.

    Returns:
        List of message dicts ready for openai.ChatCompletion / client.chat.completions.
    """
    file_data = read_file_for_ai(file_path)
    filename = file_data.get("filename", Path(file_path).name)

    # ── Error / unsupported ───────────────────────────────────────────────
    if file_data.get("error") or file_data["type"] == "error":
        system_msg = {
            "role": "system",
            "content": (
                f"The user tried to attach '{filename}', but it could not be read.\n"
                f"Reason: {file_data['content']}\n"
                "Let the user know and suggest a fix."
            ),
        }
        return [system_msg, {"role": "user", "content": user_message}]

    # ── Image file ────────────────────────────────────────────────────────
    if file_data["type"] == "image":
        if model_has_vision:
            mime = file_data.get("mime_type", "image/jpeg")
            b64 = file_data["content"]
            return [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:{mime};base64,{b64}",
                                "detail": "auto",
                            },
                        },
                        {"type": "text", "text": user_message or "What is in this image?"},
                    ],
                }
            ]
        else:
            # No vision: guide the model with metadata
            dim_info = ""
            if file_data.get("width") and file_data.get("height"):
                dim_info = f" ({file_data['width']}×{file_data['height']} px)"
            blind_prompt = (
                f"User attached an image: '{filename}'{dim_info}. "
                "Since vision is not available, describe what you can infer from the "
                "filename and any context. If you need to see the image to help, "
                "let the user know they should use a vision-capable model."
            )
            return [
                {"role": "system", "content": blind_prompt},
                {"role": "user", "content": user_message},
            ]

    # ── Text / PDF / DOCX / mixed ─────────────────────────────────────────
    content = file_data["content"]
    summary = file_data.get("summary", "")
    truncated = False

    if len(content) > TEXT_CONTENT_LIMIT:
        content = content[:TEXT_CONTENT_LIMIT]
        truncated = True

    trunc_note = (
        f"\n\n[Note: Content truncated to {TEXT_CONTENT_LIMIT:,} characters. "
        "The full document is longer.]"
        if truncated
        else ""
    )

    needs_vision_note = (
        "\n\n⚠️ This PDF appears to contain mostly images/scans. "
        "Text extraction may be incomplete. A vision-capable model may give better results."
        if file_data.get("needs_vision")
        else ""
    )

    system_content = (
        f"The user has attached a file: '{filename}'\n"
        f"Summary: {summary}\n"
        f"{needs_vision_note}\n"
        "--- FILE CONTENT START ---\n"
        f"{content}"
        f"{trunc_note}\n"
        "--- FILE CONTENT END ---\n\n"
        "Answer the user's question using the file content above as context."
    )

    return [
        {"role": "system", "content": system_content},
        {"role": "user", "content": user_message},
    ]


def get_file_icon(file_path: str) -> str:
    """
    Return an emoji icon for the given file path based on extension.

    Returns:
        📄 PDF  |  📝 DOCX  |  🖼️ image  |  📊 CSV  |  💻 code  |  📃 text
    """
    ext = Path(file_path).suffix.lower()

    if ext == ".pdf":
        return "📄"
    if ext in {".docx", ".doc", ".odt", ".rtf"}:
        return "📝"
    if ext in IMAGE_EXTENSIONS:
        return "🖼️"
    if ext == ".csv":
        return "📊"
    if ext in CODE_EXTENSIONS:
        return "💻"
    if ext in TEXT_EXTENSIONS:
        return "📃"
    # Spreadsheets / data
    if ext in {".xlsx", ".xls", ".ods"}:
        return "📊"
    # Archives
    if ext in {".zip", ".tar", ".gz", ".7z", ".rar"}:
        return "🗜️"
    return "📎"


def extract_text_preview(file_path: str, max_chars: int = PREVIEW_DEFAULT_MAX) -> str:
    """
    Return a short text preview (up to max_chars) for display in the chat bubble.

    For images, returns a metadata summary instead of raw bytes.
    For errors, returns the error message.
    """
    path = Path(file_path)
    ext = path.suffix.lower()

    if not path.exists():
        return f"⚠️ File not found: {path.name}"

    size_err = _check_size(file_path)
    if size_err:
        return f"⚠️ {size_err}"

    # Images: return metadata only
    if ext in IMAGE_EXTENSIONS:
        pil_mod = None
        try:
            import PIL.Image as PILImage
            pil_mod = PILImage
        except ImportError:
            pass

        size_kb = path.stat().st_size / 1024
        if pil_mod:
            try:
                with pil_mod.open(file_path) as img:
                    w, h = img.size
                    mode = img.mode
                return f"🖼️ Image: {path.name} · {w}×{h} · {mode} · {size_kb:.1f} KB"
            except Exception:
                pass
        return f"🖼️ Image: {path.name} · {size_kb:.1f} KB"

    # PDF preview: first N chars of extracted text
    if ext == ".pdf":
        result = _read_pdf(file_path, path.name)
        if result.get("error"):
            return f"⚠️ {result['content']}"
        text = result["content"]
        preview = text[:max_chars].strip()
        if len(text) > max_chars:
            preview += "…"
        return preview or f"[PDF: {path.name} — no extractable text]"

    # DOCX preview
    if ext == ".docx":
        result = _read_docx(file_path, path.name)
        if result.get("error"):
            return f"⚠️ {result['content']}"
        text = result["content"]
        preview = text[:max_chars].strip()
        if len(text) > max_chars:
            preview += "…"
        return preview or f"[DOCX: {path.name} — empty document]"

    # Plain text / code / data
    try:
        with open(file_path, "rb") as fh:
            raw = fh.read(max_chars * 4)  # read extra for multi-byte encodings
        encoding = _detect_encoding(raw)
        text = raw.decode(encoding, errors="replace")
        preview = text[:max_chars].strip()
        if len(raw) >= max_chars * 4 or len(text) > max_chars:
            preview = text[:max_chars].rstrip() + "…"
        return preview
    except Exception as e:
        return f"⚠️ Could not preview file: {e}"


# ---------------------------------------------------------------------------
# CLI self-test (python -m skills.file_reader <path>)
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys
    import json

    if len(sys.argv) < 2:
        print("Usage: python file_reader.py <file_path>")
        sys.exit(1)

    fp = sys.argv[1]
    print(f"\n{'='*60}")
    print(f"Icon:    {get_file_icon(fp)}")
    print(f"Preview: {extract_text_preview(fp, 200)}")
    print(f"{'='*60}")

    result = read_file_for_ai(fp)
    # Don't dump full base64 for images
    display = {k: (v[:80] + "…" if k == "content" and len(str(v)) > 80 else v)
               for k, v in result.items()}
    print(json.dumps(display, indent=2, ensure_ascii=False))

    print(f"\n--- prepare_messages_with_file (vision=True) ---")
    msgs = prepare_messages_with_file("What is in this file?", fp, model_has_vision=True)
    for m in msgs:
        role = m["role"]
        content = m["content"]
        if isinstance(content, list):
            print(f"[{role}] <multimodal with {len(content)} parts>")
        else:
            snippet = content[:200].replace("\n", "\\n")
            print(f"[{role}] {snippet}…")
