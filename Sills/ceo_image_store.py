"""AI CEO 聊天图片持久化、保留期配置与过期自动清理（uploads/ceo_chat/）。"""

from __future__ import annotations

import base64
import mimetypes
import re
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from Sills.base import get_db_connection

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CEO_IMAGE_DIR = PROJECT_ROOT / "uploads" / "ceo_chat"
SETTINGS_KEY = "ceo_chat_image_retention_days"
DEFAULT_RETENTION_DAYS = 30
MAX_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_FILE_BYTES = 20 * 1024 * 1024   # 20 MB
ALLOWED_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
ALLOWED_FILE_EXTS = ALLOWED_EXTS | {
    ".xlsx", ".xls", ".csv", ".pdf", ".docx",
    ".txt", ".md", ".json", ".xml", ".log", ".zip",
}
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{4,120}$")
_LAST_AUTO_CLEAN_TS = 0.0


def _ensure_dir() -> Path:
    CEO_IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    return CEO_IMAGE_DIR


def get_image_retention_days() -> int:
    """读取图片保留天数（0 = 永久保留，默认 30 天）。"""
    try:
        with get_db_connection() as conn:
            row = conn.execute(
                "SELECT value FROM global_settings WHERE key = ?",
                (SETTINGS_KEY,),
            ).fetchone()
            if row and row[0] is not None and str(row[0]).strip() != "":
                val = int(str(row[0]).strip())
                if 0 <= val <= 3650:
                    return val
    except Exception:
        pass
    return DEFAULT_RETENTION_DAYS


def set_image_retention_days(days: int) -> int:
    """保存图片保留天数（0 = 永久保留）。"""
    val = max(0, min(3650, int(days)))
    now_iso = datetime.now().replace(microsecond=0).isoformat()
    with get_db_connection() as conn:
        conn.execute(
            """
            INSERT INTO global_settings (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
            """,
            (SETTINGS_KEY, str(val), now_iso),
        )
        conn.commit()
    return val


def cleanup_expired_ceo_images(days: Optional[int] = None) -> dict[str, Any]:
    """按保留天数清理过期图片；days == 0 表示永久保留不清理。"""
    keep_days = get_image_retention_days() if days is None else max(0, int(days))
    root = _ensure_dir()
    deleted_count = 0
    freed_bytes = 0
    remaining_count = 0
    remaining_bytes = 0
    cutoff = time.time() - keep_days * 86400 if keep_days > 0 else None

    for p in root.iterdir():
        if not p.is_file():
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        if cutoff is not None and st.st_mtime < cutoff:
            try:
                p.unlink()
                deleted_count += 1
                freed_bytes += st.st_size
                continue
            except OSError:
                pass
        remaining_count += 1
        remaining_bytes += st.st_size

    return {
        "retention_days": keep_days,
        "deleted_count": deleted_count,
        "freed_bytes": freed_bytes,
        "remaining_count": remaining_count,
        "remaining_bytes": remaining_bytes,
        "remaining_mb": round(remaining_bytes / (1024 * 1024), 2),
    }


def _maybe_auto_cleanup() -> None:
    global _LAST_AUTO_CLEAN_TS
    now = time.time()
    if now - _LAST_AUTO_CLEAN_TS < 3600:
        return
    _LAST_AUTO_CLEAN_TS = now
    try:
        cleanup_expired_ceo_images()
    except Exception:
        pass


def get_ceo_image_stats() -> dict[str, Any]:
    root = _ensure_dir()
    count = 0
    total_bytes = 0
    for p in root.iterdir():
        if p.is_file():
            try:
                count += 1
                total_bytes += p.stat().st_size
            except OSError:
                pass
    return {
        "retention_days": get_image_retention_days(),
        "count": count,
        "total_bytes": total_bytes,
        "total_mb": round(total_bytes / (1024 * 1024), 2),
    }


def save_ceo_image(orig_name: str, data: bytes, content_type: str = "") -> dict[str, Any]:
    if not data:
        raise ValueError("图片内容为空")
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("单张图片大小不能超过 10MB")

    ext = Path(orig_name or "").suffix.lower()
    if ext not in ALLOWED_EXTS:
        guessed = mimetypes.guess_extension((content_type or "").split(";")[0].strip().lower()) or ""
        ext = ".jpg" if guessed == ".jpe" else guessed.lower()
    if ext not in ALLOWED_EXTS:
        raise ValueError("仅支持 png / jpg / jpeg / webp / gif / bmp 格式图片")

    _maybe_auto_cleanup()
    root = _ensure_dir()
    fname = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}{ext}"
    target = root / fname
    target.write_bytes(data)
    return {
        "filename": fname,
        "name": (orig_name or fname)[:80],
        "url": f"/api/operator/image/{fname}",
        "size": len(data),
    }


def get_ceo_image_path(filename: str) -> Optional[Path]:
    name = str(filename or "").strip()
    if not name or not _SAFE_NAME_RE.match(name) or "/" in name or "\\" in name or ".." in name:
        return None
    p = (CEO_IMAGE_DIR / name).resolve()
    try:
        p.relative_to(CEO_IMAGE_DIR.resolve())
    except ValueError:
        return None
    return p if p.is_file() else None


def is_image_filename(filename: str) -> bool:
    return Path(str(filename or "")).suffix.lower() in ALLOWED_EXTS


def save_ceo_attachment(orig_name: str, data: bytes, content_type: str = "") -> dict[str, Any]:
    """保存 AI CEO 聊天附件（图片或文档）到 uploads/ceo_chat/。"""
    if not data:
        raise ValueError("文件内容为空")
    ext = Path(orig_name or "").suffix.lower()
    if ext not in ALLOWED_FILE_EXTS:
        guessed = mimetypes.guess_extension((content_type or "").split(";")[0].strip().lower()) or ""
        ext = ".jpg" if guessed == ".jpe" else guessed.lower()
    if ext not in ALLOWED_FILE_EXTS:
        raise ValueError("不支持的文件格式（支持图片、Excel/CSV、PDF、Word、TXT/MD/JSON/XML/LOG、ZIP）")

    is_img = ext in ALLOWED_EXTS
    limit = MAX_IMAGE_BYTES if is_img else MAX_FILE_BYTES
    if len(data) > limit:
        raise ValueError(f"单个文件大小不能超过 {limit // (1024 * 1024)}MB")

    _maybe_auto_cleanup()
    root = _ensure_dir()
    fname = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}{ext}"
    target = root / fname
    target.write_bytes(data)
    return {
        "filename": fname,
        "name": (orig_name or fname)[:100],
        "url": f"/api/operator/{'image' if is_img else 'file'}/{fname}",
        "size": len(data),
        "is_image": is_img,
        "ext": ext,
    }


def extract_file_text_preview(filename: str, max_chars: int = 12000) -> str:
    """为 API Key 多模态/文本模型提取非图片附件的结构化文本摘要。"""
    p = get_ceo_image_path(filename)
    if not p:
        return ""
    ext = p.suffix.lower()
    try:
        if ext in (".txt", ".md", ".json", ".xml", ".log", ".csv"):
            raw = p.read_bytes()
            for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
                try:
                    txt = raw.decode(enc)
                    break
                except Exception:
                    continue
            else:
                txt = raw.decode("utf-8", errors="replace")
            return txt[:max_chars] + ("\n...(已截断)" if len(txt) > max_chars else "")

        if ext == ".xlsx":
            import openpyxl
            wb = openpyxl.load_workbook(str(p), data_only=True, read_only=True)
            chunks = []
            for sname in wb.sheetnames[:5]:
                ws = wb[sname]
                rows_txt = []
                for idx, row in enumerate(ws.iter_rows(values_only=True)):
                    if idx >= 200:
                        rows_txt.append("...(超过200行已省略)")
                        break
                    vals = [("" if v is None else str(v).replace("\n", " ").strip()) for v in row]
                    if any(vals):
                        rows_txt.append(" | ".join(vals[:20]))
                if rows_txt:
                    chunks.append(f"[Sheet: {sname}]\n" + "\n".join(rows_txt))
            wb.close()
            out = "\n\n".join(chunks)
            return out[:max_chars] + ("\n...(已截断)" if len(out) > max_chars else "")

        if ext == ".pdf":
            import pdfplumber
            pages = []
            with pdfplumber.open(str(p)) as pdf:
                for i, pg in enumerate(pdf.pages[:25], 1):
                    t = (pg.extract_text() or "").strip()
                    if t:
                        pages.append(f"[第{i}页]\n{t}")
            out = "\n\n".join(pages)
            return out[:max_chars] + ("\n...(已截断)" if len(out) > max_chars else "")

        if ext == ".docx":
            import xml.etree.ElementTree as ET
            import zipfile
            with zipfile.ZipFile(str(p), "r") as zf:
                xml_bytes = zf.read("word/document.xml")
            root = ET.fromstring(xml_bytes)
            paras = []
            for para in root.iter():
                if para.tag.endswith("}p"):
                    texts = [el.text for el in para.iter() if el.tag.endswith("}t") and el.text]
                    line = "".join(texts).strip()
                    if line:
                        paras.append(line)
            out = "\n".join(paras)
            return out[:max_chars] + ("\n...(已截断)" if len(out) > max_chars else "")

        if ext == ".zip":
            import zipfile
            with zipfile.ZipFile(str(p), "r") as zf:
                lines = [f"- {zi.filename} ({zi.file_size} bytes)" for zi in zf.infolist()[:80]]
            return "ZIP 压缩包目录：\n" + "\n".join(lines)
    except Exception as e:
        return f"[文件内容解析异常: {e}]"
    return f"[二进制文件 {p.name}，大小 {p.stat().st_size} bytes]"


def build_image_data_url(filename: str) -> Optional[str]:
    p = get_ceo_image_path(filename)
    if not p:
        return None
    mime, _ = mimetypes.guess_type(str(p))
    if not mime or not mime.startswith("image/"):
        mime = "image/png"
    b64 = base64.b64encode(p.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"
