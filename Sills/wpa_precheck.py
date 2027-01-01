"""QQ / 企点商通临时会话可用性预检。

直接调用企点商通页面同款的官方接口 gateway.qidian.qq.com/v1/b2b/wpa/getWpaUrl，
按前端公开 JS 中的 SHA1 规则计算 x-sign 请求头：
- code == 0 且返回 data.url（官方带签名 tencent:// 协议链接）= 真正可以发起会话；
- code == 459003（未开通临时会话）等 code != 0 = 确定无法发起临时会话；
- 网络/超时异常返回 ok=None（状态未知，不误报成功也不冒充对方拒绝）。
"""

import hashlib
import json
import re
import time
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

_SIGN_KEY = "wpaIJSOD29whda@hqfD#21"
_UIN_RE = re.compile(r"^\d{5,12}$")
_MAX_BATCH = 100


def _fetch_one(uin: str, timeout_s: float = 8.0) -> dict[str, Any]:
    ts = int(time.time() * 1000)
    nonce = str(uuid.uuid4())
    query = f"terminal=1&uin={uin}&_t={ts}"
    raw = f"{_SIGN_KEY};;{query};{nonce};{ts}"
    x_sign = hashlib.sha1(raw.encode("utf-8")).hexdigest()
    url = f"https://gateway.qidian.qq.com/v1/b2b/wpa/getWpaUrl?{query}"
    req = urllib.request.Request(url, headers={
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0"
        ),
        "Accept": "application/json, text/plain, */*",
        "Origin": "https://admin.qidian.qq.com",
        "Referer": "https://admin.qidian.qq.com/",
        "X-Requested-With": "XMLHttpRequest",
        "x-app-version": "1.0.0",
        "x-platform": "web",
        "x-nonce": nonce,
        "x-ts": str(ts),
        "x-sign": x_sign,
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception as e:
        return {"qq": uin, "ok": None, "url": "", "code": None, "message": f"预检网络异常：{str(e)[:60]}"}

    code = data.get("code")
    msg = str(data.get("message") or "")
    d = data.get("data") or {}
    launch_url = str(d.get("url") or "") if isinstance(d, dict) else ""
    if code == 0 and launch_url:
        return {"qq": uin, "ok": True, "url": launch_url, "code": 0, "message": "可发起会话"}
    friendly_msg = msg
    if code == 459003:
        friendly_msg = "未开通临时会话（需先加好友）"
    return {"qq": uin, "ok": False, "url": "", "code": code, "message": friendly_msg or f"无法发起会话（{code}）"}


def precheck_qqs(qqs: list[Any], timeout_s: float = 8.0) -> list[dict[str, Any]]:
    """并发预检一批 QQ，返回顺序与去重后的输入一致；每项含 ok(True/False/None)、url、code、message。"""
    clean: list[str] = []
    for q in qqs or []:
        s = str(q or "").strip()
        if _UIN_RE.match(s) and s not in clean:
            clean.append(s)
        if len(clean) >= _MAX_BATCH:
            break
    if not clean:
        return []

    out_map: dict[str, dict[str, Any]] = {}
    workers = min(10, max(1, len(clean)))
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="wpa-pre") as pool:
        futs = {pool.submit(_fetch_one, uin, timeout_s): uin for uin in clean}
        for fut in as_completed(futs, timeout=timeout_s * 2 + 5):
            uin = futs[fut]
            try:
                out_map[uin] = fut.result(timeout=1)
            except Exception as e:
                out_map[uin] = {"qq": uin, "ok": None, "url": "", "code": None, "message": f"预检超时：{str(e)[:40]}"}
    return [
        out_map.get(uin) or {"qq": uin, "ok": None, "url": "", "code": None, "message": "预检超时，未获取结果"}
        for uin in clean
    ]
