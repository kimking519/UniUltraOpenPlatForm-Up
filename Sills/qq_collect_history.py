"""QQ 采集结果本地历史管理：同一平台+型号只保留最新有 QQ 的结果，支持独立窗口随时按参数重开。"""

import json
import os
import re
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
JOB_DIR = Path(os.environ.get("QQ_COLLECT_JOB_DIR") or (_PROJECT_ROOT / "data" / "qq_collect_jobs"))
_BUILTIN_UNIADD_HTML = _PROJECT_ROOT / "static" / "uniqq" / "qq-session-tool.html"
UNIADD_HTML_PATH = Path(
    os.environ.get("QQ_COLLECT_UNIADD_HTML") or str(_BUILTIN_UNIADD_HTML)
)
JOB_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

_CLEANUP_LOCK = threading.Lock()


def _read_json_dict(p: Path) -> Optional[dict[str, Any]]:
    try:
        if p.stat().st_size > 20 * 1024 * 1024:
            return None
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _parse_record_meta(p: Path, data: dict[str, Any]) -> tuple[str, str, int, str, float]:
    try:
        mtime = p.stat().st_mtime
    except OSError:
        mtime = 0.0
    name = str(data.get("name") or "").strip()
    qqs = data.get("qqs")
    qqs_list = [str(q).strip() for q in qqs if str(q).strip()] if isinstance(qqs, list) else []
    count = len(qqs_list)
    mpn = str(data.get("mpn") or "").strip()
    if not mpn and " | " in name:
        mpn = name.split(" | ", 1)[0].strip()
    source = str(data.get("source") or "").strip().lower()
    if source not in ("ic", "hqew"):
        source = "hqew" if "华强" in name else "ic"
    return mpn, source, count, name, mtime


def _iter_result_files() -> list[Path]:
    if not JOB_DIR.is_dir():
        return []
    out: list[Path] = []
    for p in JOB_DIR.iterdir():
        if not p.is_file():
            continue
        fn = p.name
        if not fn.endswith(".json") or fn.endswith(".progress.json") or fn.endswith(".job.json"):
            continue
        if not JOB_ID_RE.match(p.stem):
            continue
        out.append(p)
    return out


def _delete_result_with_sidecars(p: Path) -> None:
    for target in (Path(str(p) + ".progress.json"), Path(str(p) + ".job.json"), p):
        try:
            if target.exists():
                target.unlink()
        except OSError:
            pass


def prune_superseded_results(source: str, mpn: str, keep_job_id: str) -> None:
    """新结果已成功采到 QQ 后，删除同平台同型号其余旧结果文件。"""
    source = str(source or "").strip().lower()
    mpn = str(mpn or "").strip().upper()
    keep_job_id = str(keep_job_id or "")
    if not source or not mpn:
        return
    with _CLEANUP_LOCK:
        for p in _iter_result_files():
            if p.stem == keep_job_id:
                continue
            data = _read_json_dict(p)
            if data is None:
                continue
            old_mpn, old_source, _, _, _ = _parse_record_meta(p, data)
            if old_source == source and old_mpn.upper() == mpn:
                _delete_result_with_sidecars(p)


def cleanup_history_duplicates() -> None:
    """存量历史去重：同 (source, mpn) 只留最新一份非空结果，淘汰多余文件。"""
    with _CLEANUP_LOCK:
        groups: dict[tuple[str, str], list[tuple[float, int, Path]]] = {}
        for p in _iter_result_files():
            data = _read_json_dict(p)
            if data is None:
                continue
            mpn, source, count, _, mtime = _parse_record_meta(p, data)
            if not mpn:
                continue
            groups.setdefault((source, mpn.upper()), []).append((mtime, count, p))
        for items in groups.values():
            if len(items) <= 1:
                continue
            non_empty = [it for it in items if it[1] > 0]
            pool = non_empty or items
            keep = max(pool, key=lambda it: it[0])[2]
            for _, _, p in items:
                if p != keep:
                    _delete_result_with_sidecars(p)


def list_qq_collect_history(limit: int = 50, mpn: str = "") -> list[dict[str, Any]]:
    """返回去重后的最新结果轻量列表（不含完整 qqs 数组）。"""
    try:
        cleanup_history_duplicates()
    except Exception:
        pass
    try:
        lim = max(1, min(int(limit or 50), 200))
    except Exception:
        lim = 50
    kw = str(mpn or "").strip().upper()
    rows: list[tuple[float, dict[str, Any]]] = []
    for p in _iter_result_files():
        data = _read_json_dict(p)
        if data is None:
            continue
        rec_mpn, source, count, name, mtime = _parse_record_meta(p, data)
        if not rec_mpn or count <= 0:
            continue
        if kw and kw not in rec_mpn.upper():
            continue
        saved_at = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S") if mtime else ""
        rows.append((mtime, {
            "job_id": p.stem,
            "mpn": rec_mpn,
            "source": source,
            "count": count,
            "name": name,
            "saved_at": saved_at,
        }))
    rows.sort(key=lambda it: it[0], reverse=True)
    return [r for _, r in rows[:lim]]


def get_latest_collect_result(source: str, mpn: str, days: float = 3) -> Optional[dict[str, Any]]:
    """查找指定平台+型号最近 days 天内最新一份非空结果元数据（不返回 qqs 大数组）。"""
    src = str(source or "").strip().lower()
    target_mpn = str(mpn or "").strip().upper()
    if src not in ("ic", "hqew") or not target_mpn:
        return None
    try:
        d_days = float(days)
    except Exception:
        d_days = 3.0
    cutoff = __import__("time").time() - max(0.0, d_days) * 86400

    best = None
    for p in _iter_result_files():
        data = _read_json_dict(p)
        if data is None:
            continue
        rec_mpn, rec_src, count, name, mtime = _parse_record_meta(p, data)
        if not rec_mpn or rec_mpn.upper() != target_mpn or rec_src != src or count <= 0:
            continue
        if mtime < cutoff:
            continue
        if best is None or mtime > best[0]:
            saved_at = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S") if mtime else ""
            best = (mtime, {
                "job_id": p.stem,
                "mpn": rec_mpn,
                "source": rec_src,
                "count": count,
                "name": name,
                "saved_at": saved_at,
            })
    return best[1] if best else None


def get_qq_collect_record(job_id: str) -> Optional[dict[str, Any]]:
    """按 job_id 从磁盘读取单批完整参数（含 qqs），带严格路径防穿越校验。"""
    jid = str(job_id or "").strip()
    if not JOB_ID_RE.match(jid):
        return None
    base = JOB_DIR.resolve()
    p = (base / f"{jid}.json").resolve()
    if p.parent != base or not p.is_file():
        return None
    data = _read_json_dict(p)
    if data is None:
        return None
    mpn, source, count, name, mtime = _parse_record_meta(p, data)
    qqs_raw = data.get("qqs")
    qqs = [str(q).strip() for q in qqs_raw if str(q).strip()] if isinstance(qqs_raw, list) else []
    if not name and mpn:
        name = f"{mpn} | QQ采集"
    saved_at = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S") if mtime else ""
    inquiry = str(data.get("inquiry") or "").strip()[:500] or (f"你好，{mpn}，这个料有吗？" if mpn else "")
    return {
        "job_id": jid,
        "mpn": mpn,
        "source": source,
        "name": name,
        "count": count,
        "qqs": qqs,
        "inquiry": inquiry,
        "saved_at": saved_at,
    }
