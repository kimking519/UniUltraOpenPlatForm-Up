import json
import re
import time
import urllib.parse
import concurrent.futures
from scrapling.fetchers import StealthyFetcher

_PLATFORM_CACHE = {}
_PLATFORM_CACHE_TTL = 600  # 10 分钟内存缓存，避免短时间重复抓取


def _get_html(page) -> str:
    """兼容 Scrapling Response 获取完整 HTML 文本（注意 page.text 仅返回顶层文本节点，为空）"""
    html = getattr(page, "html_content", None)
    if html:
        return str(html)
    body = getattr(page, "body", None)
    if isinstance(body, (bytes, bytearray)):
        return body.decode("utf-8", errors="replace")
    if body:
        return str(body)
    return str(getattr(page, "text", "") or "")


def _is_captcha_page(html: str) -> bool:
    """检测是否遇到平台反爬验证码/人机校验页面（遇到则立即停止并返回人工核验提示，不做绕过）"""
    if not html:
        return False
    low = html[:8000].lower()
    markers = ("captcha", "geetest", "slider", "verify you are human", "安全验证", "人机验证", "滑块验证", "行为验证")
    return any(m in low for m in markers)


def _norm_mpn(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "")).upper()


def _match_mpn(candidate: str, target: str):
    """型号匹配规则：
    - exact: 完全一致（忽略大小写与空格）
    - contains: 候选型号完全包含目标型号且长度更长（需在 UI 展示详细型号并提示）
    - None: 不匹配（过滤替代料/无关型号）
    """
    c = _norm_mpn(candidate)
    t = _norm_mpn(target)
    if not c or not t:
        return None
    if c == t:
        return "exact"
    if t in c and len(c) > len(t):
        return "contains"
    return None


def _format_price_num(val) -> str:
    try:
        p_num = float(str(val).replace("¥", "").replace("￥", "").replace(",", "").strip())
        return f"¥{p_num:.4f}".rstrip("0").rstrip(".")
    except Exception:
        s = str(val or "").strip()
        if not s:
            return ""
        return s if s.startswith(("¥", "￥")) else f"¥{s}"


def _format_tiers(price_list, max_tiers: int = 4):
    """将平台内地含税 RMB 阶梯价列表规整为 [{'qty': '1+', 'price': '¥12.50'}, ...] 及可读字符串"""
    tiers = []
    if isinstance(price_list, list):
        for row in price_list[:max_tiers]:
            if not isinstance(row, dict):
                continue
            qty = row.get("startPurchasedNumber") or row.get("ladder") or row.get("minQty") or row.get("qty") or 1
            price = row.get("productPrice") or row.get("price") or row.get("rmbPrice") or row.get("unitPrice")
            if price is None or str(price).strip() == "":
                continue
            p_str = _format_price_num(price)
            if not p_str:
                continue
            q_str = str(qty).strip()
            if not q_str.endswith("+"):
                q_str = f"{q_str}+"
            tiers.append({"qty": q_str, "price": p_str})
    tiers_text = " / ".join(f"{t['qty']}:{t['price']}" for t in tiers)
    return tiers, tiers_text


def _pick_best_match(items: list):
    """按匹配精度（精确 > 包含）、库存量（高优先）选出最优国内现货记录"""
    if not items:
        return None

    def _score(x):
        m_rank = 0 if x.get("match_type") == "exact" else 1
        try:
            stk = int(re.sub(r"[^\d]", "", str(x.get("stock") or "0")) or 0)
        except Exception:
            stk = 0
        has_tiers = 0 if x.get("tiers") else 1
        return (m_rank, has_tiers, -stk)

    return sorted(items, key=_score)[0]


class PriceEngine:
    def __init__(self):
        self.headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        }

    def _clean_text(self, text):
        if not text:
            return ""
        return re.sub(r"<[^>]+>", "", str(text)).strip()

    def _extract_next_data(self, html: str):
        try:
            match = re.search(r'<script id="__NEXT_DATA__" type="application/json"[^>]*>(.*?)</script>', html, re.S)
            if match:
                return json.loads(match.group(1))
        except Exception:
            pass
        return None

    def check_lcsc(self, part_number: str):
        """查询立创商城（https://so.szlcsc.com/global.html?k=）国内现货库存、DC 与内地含税 RMB 阶梯价"""
        enc = urllib.parse.quote(part_number.strip(), safe="")
        url = f"https://so.szlcsc.com/global.html?k={enc}"
        results = []
        try:
            page = StealthyFetcher.fetch(url, headless=True, timeout=28000)
            html = _get_html(page)
            if _is_captcha_page(html):
                return [{"_captcha": True, "search_url": url}]

            dom_text = re.sub(r"\s+", " ", page.get_all_text() or "")
            data = self._extract_next_data(html)
            if not data:
                return results

            so_data = ((data.get("props") or {}).get("pageProps") or {}).get("soData") or {}
            rec_list = (so_data.get("searchResult") or {}).get("productRecordList") or []

            for rec in rec_list:
                vo = rec.get("productVO") if isinstance(rec, dict) and isinstance(rec.get("productVO"), dict) else rec
                if not isinstance(vo, dict):
                    continue
                mpn = self._clean_text(vo.get("productModel") or vo.get("lightProductModel") or vo.get("productName"))
                mtype = _match_mpn(mpn, part_number)
                if not mtype:
                    continue

                # 仅看国内现货（stockNumber > 0 且满足 4小时发 / 2小时发 / 现货）
                try:
                    stock = int(vo.get("stockNumber") or vo.get("validStockNumber") or 0)
                except Exception:
                    stock = 0
                if stock <= 0:
                    continue

                code = self._clean_text(vo.get("productCode") or "")
                # 在 DOM 中定位该商品片段，校验“4小时发 / 2小时发 / 现货”字样
                slice_txt = ""
                anchor = code or mpn
                if anchor and anchor in dom_text:
                    pos = dom_text.find(anchor)
                    slice_txt = dom_text[max(0, pos - 60):pos + 500]
                elif mpn and mpn in dom_text:
                    pos = dom_text.find(mpn)
                    slice_txt = dom_text[max(0, pos - 60):pos + 500]

                has_spot_kw = any(kw in slice_txt for kw in ("4小时发", "2小时发", "现货"))
                has_stock_now = str(vo.get("hasStockNow") or "").lower() == "yes"
                stock_status = str(vo.get("productStockStatus") or "").lower() == "yes"
                if not (has_spot_kw or has_stock_now or stock_status):
                    continue

                # 仅取内地含 13% 增值税 RMB 阶梯价（productPriceList）
                p_list = vo.get("productPriceList") or []
                tiers, tiers_text = _format_tiers(p_list, max_tiers=4)
                if not tiers:
                    continue

                # 提取批号 DC（无则 '-'）
                dc = "-"
                dc_m = re.search(r"(?:批号|批次|DC)[：:\s]*([0-9]{2,4}\+?)", slice_txt, re.I)
                if dc_m:
                    dc = dc_m.group(1).strip()

                spot_tag = "现货4小时发" if "4小时发" in slice_txt else ("现货2小时发" if "2小时发" in slice_txt else "国内现货")
                pid = vo.get("productId") or ""
                results.append({
                    "source": "立创商城",
                    "spot_tag": spot_tag,
                    "mpn": mpn,
                    "match_type": mtype,
                    "brand": self._clean_text(vo.get("productGradePlateNameWithoutHighlight") or vo.get("productGradePlateName") or ""),
                    "stock": stock,
                    "dc": dc,
                    "price": tiers[0]["price"],
                    "tiers": tiers,
                    "tiers_text": tiers_text,
                    "link": f"https://item.szlcsc.com/{pid}.html" if pid else url,
                })
        except Exception as e:
            print(f"LCSC Error: {e}")
        return results

    def check_ickey(self, part_number: str):
        """查询云汉芯城（https://search.ickey.cn/?keyword=）国内现货库存、DC 与内地含税 RMB 阶梯价"""
        enc = urllib.parse.quote(part_number.strip(), safe="")
        url = f"https://search.ickey.cn/?keyword={enc}"
        results = []
        try:
            page = StealthyFetcher.fetch(url, headless=True, timeout=28000)
            html = _get_html(page)
            if _is_captcha_page(html):
                return [{"_captcha": True, "search_url": url}]

            rows = page.css(".site-product-item")
            for row in rows:
                row_txt = re.sub(r"\s+", " ", row.get_all_text() or "").strip()
                if not row_txt:
                    continue

                # 提取商品链接与型号
                detail_href = ""
                mpn = ""
                for a in row.css("a"):
                    href = (a.attrib.get("href") or "").strip()
                    if "/detail/" in href:
                        detail_href = href
                        a_txt = self._clean_text(a.get_all_text())
                        if a_txt:
                            mpn = a_txt
                            break
                if not mpn and detail_href:
                    # 回退从 URL 末段提取型号
                    m_url = re.search(r"/detail/[^/]+/([^/?#]+)\.html", detail_href)
                    if m_url:
                        mpn = urllib.parse.unquote(m_url.group(1)).strip()

                mtype = _match_mpn(mpn, part_number)
                if not mtype:
                    continue

                # 仅看国内现货（云汉现货 / 2小时发 / 4小时发 / 内地1工作日，排除 3-5/5-7 工作日订货与纯香港仓）
                is_spot = any(kw in row_txt for kw in ("云汉现货", "2小时发", "4小时发", "内地1工作日"))
                if not is_spot:
                    continue

                # 库存数量
                stk_m = re.search(r"库\s*存[：:]\s*([\d,]+)", row_txt)
                stock = int(stk_m.group(1).replace(",", "")) if stk_m else 0
                if stock <= 0:
                    continue

                # 批号 DC
                dc_m = re.search(r"批\s*次[：:]\s*([^\s]+)", row_txt)
                dc = dc_m.group(1).strip() if dc_m else "-"
                if dc in ("数据手册", "起订量", "增量"):
                    dc = "-"

                # 仅取内地交货（含 13% 增值税 RMB）阶梯价（每个 tier 3 列：数量梯度 | 中国香港交货 | 内地交货(含增值税)）
                tiers = []
                for tr in row.css(".site-product-item__tier"):
                    cols = [re.sub(r"\s+", " ", sp.get_all_text() or "").strip() for sp in tr.css("span")]
                    if len(cols) >= 3:
                        qty_col = cols[0]
                        mainland_col = cols[2]
                    elif len(cols) == 2:
                        qty_col = cols[0]
                        mainland_col = cols[1]
                    else:
                        continue
                    pm = re.search(r"[¥￥]\s*([\d.,]+)", mainland_col)
                    qm = re.search(r"(\d+\+?)", qty_col)
                    if pm and qm:
                        q_str = qm.group(1)
                        if not q_str.endswith("+"):
                            q_str += "+"
                        tiers.append({"qty": q_str, "price": _format_price_num(pm.group(1))})
                    if len(tiers) >= 4:
                        break

                if not tiers:
                    continue

                tiers_text = " / ".join(f"{t['qty']}:{t['price']}" for t in tiers)
                if detail_href.startswith("//"):
                    link = f"https:{detail_href}"
                elif detail_href.startswith("http"):
                    link = detail_href
                elif detail_href:
                    link = f"https://www.ickey.cn{detail_href}"
                else:
                    link = url

                spot_tag = "云汉现货2小时发" if "2小时发" in row_txt else ("现货4小时发" if "4小时发" in row_txt else "国内现货")
                results.append({
                    "source": "云汉芯城",
                    "spot_tag": spot_tag,
                    "mpn": mpn,
                    "match_type": mtype,
                    "brand": "",
                    "stock": stock,
                    "dc": dc,
                    "price": tiers[0]["price"],
                    "tiers": tiers,
                    "tiers_text": tiers_text,
                    "link": link,
                })
        except Exception as e:
            print(f"ICKey Error: {e}")
        return results

    def check_bomman(self, part_number: str):
        """查询圣禾堂（https://www.bomman.com/global-search?searchWord=）国内现货库存、DC 与内地含税 RMB 阶梯价"""
        enc = urllib.parse.quote(part_number.strip(), safe="")
        url = f"https://www.bomman.com/global-search?searchWord={enc}"
        results = []
        try:
            # 圣禾堂库存与阶梯价由客户端异步加载，需要等待 network_idle
            page = StealthyFetcher.fetch(url, headless=True, network_idle=True, timeout=28000)
            html = _get_html(page)
            if _is_captcha_page(html):
                return [{"_captcha": True, "search_url": url}]

            dom_text = re.sub(r"\s+", " ", page.get_all_text() or "")
            data = self._extract_next_data(html)

            # 切分自营现货区（位于“供应商 · 合作库存” / “非自营现货”之前）
            coop_idx = dom_text.find("供应商 · 合作库存")
            if coop_idx < 0:
                coop_idx = dom_text.find("非自营现货")
            self_zone_text = dom_text[:coop_idx] if coop_idx > 0 else dom_text

            # 收集 __NEXT_DATA__ 中的商品元信息（以 goodsSn 建立索引）
            meta_by_sn = {}
            if data:
                pp = (data.get("props") or {}).get("pageProps") or {}
                for blk in (pp.get("initialList") or []):
                    blk_type = blk.get("showBlockV2")
                    for rec in (blk.get("records") or []):
                        if not isinstance(rec, dict):
                            continue
                        sn = str(rec.get("goodsSn") or "").strip()
                        if not sn:
                            continue
                        sub_dc = ""
                        sub_list = rec.get("subGoodsList") or []
                        if sub_list and isinstance(sub_list[0], dict):
                            sub_dc = str(sub_list[0].get("batch") or "").strip()
                        meta_by_sn[sn] = {
                            "id": str(rec.get("id") or "").strip(),
                            "mpn": self._clean_text(rec.get("modelName") or rec.get("productModel") or ""),
                            "brand": self._clean_text(rec.get("brandName") or ""),
                            "showBlockV2": rec.get("showBlockV2", blk_type),
                            "dc": sub_dc,
                        }

            # 按 "编码： BM..." 切分渲染后的每个商品区块（优先扫描自营现货区，同时校验 明天/自营/现货/1小时发）
            sn_matches = list(re.finditer(r"编码[：:]\s*(BM[A-Za-z0-9]+)", dom_text))
            for i, sm in enumerate(sn_matches):
                sn = sm.group(1)
                start_pos = sm.start()
                in_self_zone = (coop_idx < 0) or (start_pos < coop_idx)
                end_pos = sn_matches[i + 1].start() if i + 1 < len(sn_matches) else min(len(dom_text), start_pos + 1200)
                if in_self_zone and coop_idx > 0:
                    end_pos = min(end_pos, coop_idx)
                # 往前多看 160 字符以拿到型号文本
                head_txt = dom_text[max(0, start_pos - 180):start_pos]
                body_txt = dom_text[start_pos:end_pos]

                meta = meta_by_sn.get(sn) or {}
                mpn = meta.get("mpn") or ""
                if not mpn:
                    # 从 "型号 复制 品牌：" 前提取型号
                    m_mpn = re.search(r"([A-Za-z0-9][A-Za-z0-9#/_.-]{2,})\s*复制\s*品牌[：:]", head_txt)
                    if m_mpn:
                        mpn = m_mpn.group(1).strip()

                mtype = _match_mpn(mpn, part_number)
                if not mtype:
                    continue

                # 仅看国内现货（圣禾堂：自营 / 明天 / 现货 / 最快1小时发，排除非自营合作库存及多工作日发货）
                is_non_spot = ("非自营现货" in body_txt) or bool(re.search(r"\d+\s*-\s*\d+\s*工作日", body_txt))
                is_spot = (
                    (in_self_zone and meta.get("showBlockV2", 0) == 0)
                    or any(kw in body_txt for kw in ("自营", "明天", "现货", "1小时发", "2小时发", "4小时发", "当天发"))
                )
                if not is_spot or is_non_spot:
                    continue

                # 库存数量
                stk_m = re.search(r"库存[：:]\s*([\d,]+)", body_txt)
                stock = int(stk_m.group(1).replace(",", "")) if stk_m else 0
                if stock <= 0:
                    continue

                # 批号 DC
                dc_m = re.search(r"批次[：:]\s*([^\s]+)", body_txt)
                dc = dc_m.group(1).strip() if dc_m else (meta.get("dc") or "-")
                if not dc or dc in ("0", "秒杀价"):
                    dc = meta.get("dc") or "-"

                # 截取批次之后、合计之前的价格区（避免抓到“￥ 12 领取”优惠券和合计金额）
                price_zone = body_txt
                b_pos = price_zone.find("批次")
                if b_pos >= 0:
                    price_zone = price_zone[b_pos:]
                h_pos = price_zone.find("合计")
                if h_pos > 0:
                    price_zone = price_zone[:h_pos]

                # 提取含税 RMB 阶梯价（秒杀价后紧跟原价时，(\d+)\+\s*[¥￥]\s*([\d.,]+) 天然取第一个当前有效价）
                tier_matches = re.findall(r"(\d+)\+\s*[¥￥]\s*([\d.,]+)", price_zone)
                tiers = []
                seen_q = set()
                for q_num, p_val in tier_matches:
                    if q_num in seen_q:
                        continue
                    seen_q.add(q_num)
                    tiers.append({"qty": f"{q_num}+", "price": _format_price_num(p_val)})
                    if len(tiers) >= 4:
                        break
                if not tiers:
                    continue

                tiers_text = " / ".join(f"{t['qty']}:{t['price']}" for t in tiers)
                gid = meta.get("id") or ""
                link = f"https://www.bomman.com/product/details/{gid}" if gid else url
                spot_tag = "自营现货" if in_self_zone else ("明天发货" if "明天" in body_txt else "国内现货")

                results.append({
                    "source": "圣禾堂",
                    "spot_tag": spot_tag,
                    "mpn": mpn,
                    "match_type": mtype,
                    "brand": meta.get("brand") or "",
                    "stock": stock,
                    "dc": dc,
                    "price": tiers[0]["price"],
                    "tiers": tiers,
                    "tiers_text": tiers_text,
                    "link": link,
                })
        except Exception as e:
            print(f"Bomman Error: {e}")
        return results

    def query_single_mpn_platforms(self, part_number: str, force_refresh: bool = False) -> dict:
        """并发查询单个型号在立创 / 云汉 / 圣禾堂的国内现货库存、批号 DC 与内地含税 RMB 阶梯价（带 10 分钟缓存）"""
        mpn = (part_number or "").strip()
        cache_key = mpn.upper()
        now = time.time()
        if not force_refresh and cache_key in _PLATFORM_CACHE:
            ts, cached_val = _PLATFORM_CACHE[cache_key]
            if now - ts < _PLATFORM_CACHE_TTL:
                return cached_val

        enc = urllib.parse.quote(mpn, safe="")
        search_urls = {
            "lcsc": f"https://so.szlcsc.com/global.html?k={enc}",
            "ickey": f"https://search.ickey.cn/?keyword={enc}",
            "bomman": f"https://www.bomman.com/global-search?searchWord={enc}",
        }

        def _wrap_platform(name: str, fn):
            try:
                items = fn(mpn)
                if items and isinstance(items[0], dict) and items[0].get("_captcha"):
                    return {
                        "status": "captcha",
                        "stock": None,
                        "dc": "-",
                        "tiers": [],
                        "tiers_text": "需人工核验",
                        "link": search_urls[name],
                        "search_url": search_urls[name],
                    }
                best = _pick_best_match(items)
                if not best:
                    return {
                        "status": "no_stock",
                        "stock": 0,
                        "dc": "-",
                        "tiers": [],
                        "tiers_text": "无国内现货",
                        "link": search_urls[name],
                        "search_url": search_urls[name],
                    }
                return {
                    "status": "ok",
                    "mpn": best.get("mpn") or mpn,
                    "match_type": best.get("match_type") or "exact",
                    "spot_tag": best.get("spot_tag") or "国内现货",
                    "brand": best.get("brand") or "",
                    "stock": best.get("stock", 0),
                    "dc": best.get("dc") or "-",
                    "tiers": best.get("tiers") or [],
                    "tiers_text": best.get("tiers_text") or best.get("price") or "询价",
                    "link": best.get("link") or search_urls[name],
                    "search_url": search_urls[name],
                }
            except Exception:
                return {
                    "status": "error",
                    "stock": None,
                    "dc": "-",
                    "tiers": [],
                    "tiers_text": "查询超时",
                    "link": search_urls[name],
                    "search_url": search_urls[name],
                }

        out = {"mpn": mpn}
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            futs = {
                "lcsc": pool.submit(_wrap_platform, "lcsc", self.check_lcsc),
                "ickey": pool.submit(_wrap_platform, "ickey", self.check_ickey),
                "bomman": pool.submit(_wrap_platform, "bomman", self.check_bomman),
            }
            for key, fut in futs.items():
                try:
                    out[key] = fut.result(timeout=35)
                except Exception:
                    out[key] = {
                        "status": "error",
                        "stock": None,
                        "dc": "-",
                        "tiers": [],
                        "tiers_text": "查询超时",
                        "link": search_urls[key],
                        "search_url": search_urls[key],
                    }

        _PLATFORM_CACHE[cache_key] = (now, out)
        return out

    def check_all(self, part_number: str):
        """兼容旧接口：并发查询立创与圣禾堂"""
        all_results = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            tasks = [executor.submit(self.check_lcsc, part_number), executor.submit(self.check_bomman, part_number)]
            for future in concurrent.futures.as_completed(tasks):
                try:
                    res = future.result()
                    if res:
                        all_results.extend(res)
                except Exception:
                    pass
        final = []
        seen = set()
        for r in all_results:
            key = (r.get("source"), r.get("mpn"), r.get("price"))
            if key not in seen:
                seen.add(key)
                final.append(r)
        return final


def query_three_platforms(mpn_list: list, max_mpns: int = 5, force_refresh: bool = False) -> list:
    """批量并发查询最多 max_mpns 个型号在立创 / 云汉 / 圣禾堂的国内现货库存、批号 DC 与内地含税 RMB 阶梯价"""
    cleaned = []
    seen = set()
    for raw in (mpn_list or []):
        m = str(raw or "").strip()
        if not m:
            continue
        k = m.upper()
        if k not in seen:
            seen.add(k)
            cleaned.append(m)
        if len(cleaned) >= max_mpns:
            break
    if not cleaned:
        return []

    engine = PriceEngine()
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(3, len(cleaned))) as pool:
        futs = [pool.submit(engine.query_single_mpn_platforms, m, force_refresh) for m in cleaned]
        for fut in futs:
            try:
                results.append(fut.result(timeout=45))
            except Exception:
                pass
    return results
