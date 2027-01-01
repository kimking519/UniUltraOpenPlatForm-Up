"""QQ 采集插件在 ego lite 中执行的驱动脚本模板（IC网 / 华强网），支持单型号采集筛选参数。"""

_COMMON_JS_HELPERS = r"""
const fs = await import("node:fs/promises");
const pathMod = await import("node:path");
const sleep = ms => new Promise(r => setTimeout(r, ms));
async function writeJsonAtomic(filePath, obj) {
  try {
    await fs.mkdir(pathMod.dirname(filePath), { recursive: true });
    await fs.writeFile(filePath, JSON.stringify(obj), "utf8");
  } catch (e) {
    console.log("WRITE_FILE_ERR:" + filePath + " -> " + (e && e.message));
  }
}
function cleanQqs(arr) {
  return [...new Set((arr || []).map(q => String(q).trim()).filter(q => /^\d{5,12}$/.test(q)))];
}
async function injectScriptTag(page, src) {
  await page.evaluate((code) => {
    const s = document.createElement("script");
    s.textContent = code;
    document.documentElement.appendChild(s);
    s.remove();
  }, src);
}

// 在页面内执行：对不满足附加筛选条件的行隐藏 QQ 图标（插件只采集可见图标，不修改插件文件）。
// 精确匹配另设本地存储 EXACT_KEY 驱动插件自带过滤；此处对排除关键词/厂商关键词/发布日期做行级兜底。
function applyExtraInPage(cfg) {
  const site = cfg.site, f = cfg.filters || {}, targetModel = String(cfg.part || '').toUpperCase().trim();
  const iconSel = site === 'ic' ? 'a.qqicon' : 'a[qq]';
  const rowSel = site === 'ic' ? '#resultList > li.stair_tr, #resultList > li.result_son' : 'tr.ec-data';
  const normUp = s => String(s || '').replace(/\u00a0/g, ' ').trim().toUpperCase();
  const kws = s => String(s || '').split(/[,，;；\s]+/).map(x => normUp(x)).filter(Boolean);
  const exclKws = kws(f.exclude_kw);
  const brandKws = kws(f.brand_kw);
  const exactOn = f.exact_match !== false;
  const pubDays = parseInt(f.pub_days, 10) || 0;

  function parseDateStr(strs) {
    const joined = strs.join(' ');
    if (!joined.trim()) return null;
    const now = new Date();
    const today0 = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    let y = null, m = null, d = null;
    const full = joined.match(/(20\d{2})\s*[-\/年.]\s*(\d{1,2})\s*[-\/月.]\s*(\d{1,2})/);
    if (full) {
      y = parseInt(full[1], 10); m = parseInt(full[2], 10); d = parseInt(full[3], 10);
    } else {
      const shortM = joined.match(/(?:^|[^\d])(\d{1,2})\s*-\s*(\d{1,2})(?!\d)/);
      if (shortM) {
        y = now.getFullYear(); m = parseInt(shortM[1], 10); d = parseInt(shortM[2], 10);
      }
    }
    if (y === null || m < 1 || m > 12 || d < 1 || d > 31) return null;
    const dt = new Date(y, m - 1, d);
    if (isNaN(dt.getTime()) || dt.getMonth() !== m - 1) return null;
    if (!full && dt.getTime() - today0.getTime() > 2 * 86400000) {
      dt.setFullYear(dt.getFullYear() - 1);
    }
    return dt;
  }

  const now = new Date();
  const today0 = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();

  function hideRowIcons(r) {
    r.querySelectorAll(iconSel).forEach(el => {
      if (el.getAttribute('data-qqExtHidden') !== '1') el.setAttribute('data-qqExtHidden', '1');
      el.style.setProperty('display', 'none', 'important');
    });
  }

  let excluded = 0, kept = 0;
  document.querySelectorAll(rowSel).forEach(r => {
    if (r.id === 'icgoo_info' || r.classList.contains('overstock_tr')) return;
    let model = '', remark = '', brand = '', dateStrs = [];
    if (site === 'ic') {
      const xp = r.querySelector('a.xunjiaIcon[partno]');
      const dk = r.querySelector('a[href*="detail_market"]');
      model = (xp && xp.getAttribute('partno')) || (dk && dk.textContent) || (r.querySelector('.result_id') || {}).textContent || '';
      remark = ((r.querySelector('.result_explain,.result_prompt')) || {}).textContent || '';
      brand = ((r.querySelector('.result_factory')) || {}).textContent || '';
      const de = r.querySelector('.result_date');
      if (de) {
        dateStrs = [de.getAttribute('title') || '', de.innerHTML || '', de.textContent || ''];
      }
    } else {
      const mEl = r.querySelector('td.td-model a.max-name');
      model = mEl ? mEl.textContent : '';
      remark = ((r.querySelector('td.td-premark')) || {}).textContent || '';
      brand = ((r.querySelector('td.td-brand')) || {}).textContent || '';
      r.querySelectorAll('td').forEach(td => {
        if (td.querySelector('a[qq]')) return;
        const t = (td.textContent || '').trim();
        if (/^\d{1,4}\s*-\s*\d{1,2}(?:\s*-\s*\d{1,2})?$/.test(t)) {
          dateStrs.push(td.getAttribute('title') || '', td.innerHTML || '', t);
        }
      });
    }

    let bad = false;
    if (exactOn && (!model || normUp(model) !== targetModel)) bad = true;
    if (!bad && exclKws.length) {
      const rmUp = normUp(remark);
      if (exclKws.some(k => rmUp.includes(k))) bad = true;
    }
    if (!bad && brandKws.length) {
      const bUp = normUp(brand);
      if (!brandKws.some(k => bUp.includes(k))) bad = true;
    }
    if (!bad && pubDays > 0) {
      const dt = parseDateStr(dateStrs);
      if (!dt) bad = true;
      else {
        const diffDays = Math.round((today0 - new Date(dt.getFullYear(), dt.getMonth(), dt.getDate()).getTime()) / 86400000);
        if (diffDays > pubDays || diffDays < -3) bad = true;
      }
    }
    if (bad) { hideRowIcons(r); excluded++; } else { kept++; }
  });
  return { kept, excluded };
}

async function readCollectProgress(page, storeKey, rawKey, partKey) {
  return await page.evaluate(([sKey, rKey, pKey]) => {
    let pg = 0, finished = false;
    try {
      const part = localStorage.getItem(pKey) || '';
      const store = JSON.parse(localStorage.getItem(sKey) || '{}');
      const entry = (part && store[part]) ? store[part] : {};
      pg = parseInt(entry.pg, 10) || 0;
      finished = !!entry.finished;
      const rawStr = localStorage.getItem(rKey);
      if (rawStr) {
        const raw = JSON.parse(rawStr);
        if (raw && raw.pg) { const rpg = parseInt(raw.pg, 10) || 0; if (rpg > 0 && rpg >= pg) pg = rpg; }
      }
      const panel = document.getElementById('_qqp');
      const ptxt = panel ? (panel.innerText || panel.textContent || '') : '';
      if (ptxt) {
        const m = ptxt.match(/采集至第\s*(\d+)\s*页/);
        if (m) pg = parseInt(m[1], 10) || pg;
        if (ptxt.indexOf('全部完成') !== -1) finished = true;
      }
    } catch (e) {}
    return { pg: pg, finished: finished };
  }, [storeKey, rawKey, partKey]);
}

function setupNativeFilterInputsInPage(f) {
  const setChk = (id, val) => {
    const el = document.getElementById(id);
    if (el) { el.checked = !!val; try { el.dispatchEvent(new Event('change')); } catch (e) {} }
  };
  const setVal = (id, val) => {
    const el = document.getElementById(id);
    if (el) el.value = String(val);
  };
  const incKw = String(f.include_kw || '').trim();
  setChk('_qqAllChk', true);
  setChk('_qqKwChk', !!incKw);
  setVal('_qqKwVal', incKw);
  const mb = parseInt(f.min_batch, 10) || 0;
  setChk('_qqMinQtyChk', mb > 0);
  setVal('_qqMinQtyVal', mb);
  const ms = parseInt(f.min_stock, 10) || 0;
  setChk('_qqMinStockChk', ms > 0);
  setVal('_qqMinStockVal', ms);
}

function readRawQqsInDom(cfg) {
  try {
    const raw = localStorage.getItem(cfg.rawKey);
    if (raw) { const j = JSON.parse(raw); if (Array.isArray(j.qq) && j.qq.length) return j.qq; }
  } catch (e) {}
  try {
    const store = JSON.parse(localStorage.getItem(cfg.storeKey) || '{}');
    if (store[cfg.part] && Array.isArray(store[cfg.part].qq)) return store[cfg.part].qq;
  } catch (e) {}
  if (cfg.capKey) {
    try { const arr = JSON.parse(localStorage.getItem(cfg.capKey) || '[]'); if (Array.isArray(arr) && arr.length) return arr; } catch (e) {}
  }
  return [];
}
"""

IC_DRIVER_JS = (
    _COMMON_JS_HELPERS
    + r"""
const EXT_DIR = __EXT_DIR_JSON__;
const PART = __PART_JSON__;
const FILTERS = __FILTERS_JSON__;
const RESULT_FILE = __RESULT_FILE_JSON__;
const PROGRESS_FILE = __PROGRESS_FILE_JSON__;
const MAX_PAGES = parseInt(FILTERS.max_pages, 10) || 0;
const EXACT_LOCAL_KEY = 'icExactModelV1';
const AUTO_TURN_LOCAL_KEY = 'qqAutoTurnEnabledV1';
const helperSrc = await fs.readFile(EXT_DIR + "/helper.js", "utf8");
const origSrc = await fs.readFile(EXT_DIR + "/original.js", "utf8");

const task = await createTaskSpace("ERP-QQ-IC-" + __SPACE_TAG_JSON__, { profileId: __PROFILE_JSON__ });
const p1 = task.page("p1");
let lastWrite = 0;
const prog = async (stage, extra) => {
  const now = Date.now();
  if (extra && extra.force) { lastWrite = now; await writeJsonAtomic(PROGRESS_FILE, { stage, ...extra }); return; }
  if (now - lastWrite < 2000) return;
  lastWrite = now;
  await writeJsonAtomic(PROGRESS_FILE, { stage, ...(extra || {}) });
};

await writeJsonAtomic(PROGRESS_FILE, { stage: "ego lite 打开 IC网 搜索页", progress: 5 });
await p1.goto("https://www.ic.net.cn/search/" + encodeURIComponent(PART) + ".html").catch(() => {});
await sleep(2800);

const initial = await p1.evaluate(() => {
  const bt = document.body.innerText || '';
  const rows = document.querySelectorAll('li.stair_tr, li.result_son').length;
  const noData = rows === 0 && (bt.includes('未能查询到') || bt.includes('抱歉，未能') || (bt.includes('发布求购') && bt.includes('相关数据')));
  return {
    url: location.href,
    noData,
    rateLimit: !noData && (location.href.includes('searchPnCode') || bt.includes('速度太快了') || bt.includes('操作太快') || bt.includes('依次点击')),
    rows
  };
});
await prog("初始搜索完成，结果行数 " + initial.rows, { force: true, rows: initial.rows });

if (!initial.rateLimit && initial.rows === 0) {
  await task.handOff();
  const res = {
    status: 'no_result',
    reason: initial.noData ? 'no_search_data' : 'no_search_rows',
    count: 0, pages: 0, finished: false, qqs: [],
    message: initial.noData ? ('抱歉，未能查询到 ' + PART + ' 的相关数据（IC网无匹配现货数据，请核对型号或简化关键字）') : ('IC网未搜索到 ' + PART + ' 的现货行（直达 URL 未返回结果）'),
    name: ""
  };
  await writeJsonAtomic(RESULT_FILE, res);
  await writeJsonAtomic(PROGRESS_FILE, { stage: res.message, progress: 100 });
  console.log("__QQ_DRIVER_DONE__" + JSON.stringify({ status: res.status, count: 0 }));
} else {
  await p1.evaluate(([part, f]) => {
    localStorage.setItem('icExactModelV1', f.exact_match !== false ? '1' : '0');
    localStorage.setItem('qqAutoTurnEnabledV1', '1');
    localStorage.setItem('qqAutoTurnDelaySecV1', '6');
    localStorage.setItem('qqAutoImportUniAddV1', '0');
    localStorage.setItem('qqCurPartKeyV1', part);
    localStorage.removeItem('qqCollect');
    localStorage.setItem('qqAutoRun', '0');
    localStorage.setItem('qqFilterPresetsV1', JSON.stringify({
      allQQ: true, keyword: String(f.include_kw || '').trim(),
      minQty: parseInt(f.min_batch, 10) || 0, minStock: parseInt(f.min_stock, 10) || 0
    }));
    try { const st = JSON.parse(localStorage.getItem('qqPartsStoreV1') || '{}'); delete st[part]; localStorage.setItem('qqPartsStoreV1', JSON.stringify(st)); } catch (e) {}
    localStorage.removeItem('qqLastSentSigV1');
    const oldP = document.getElementById('_qqp'); if (oldP) oldP.remove();
    if (!window.__uniCapBound) {
      window.__uniCapBound = true;
      window.addEventListener('message', function (ev) {
        if (ev.data && ev.data.source === '__ic_orig_helper__' && ev.data.type === 'importToUniAdd') {
          try { localStorage.setItem('__uniCapResult', JSON.stringify(ev.data.qqs || [])); } catch (e) {}
        }
      }, false);
    }
  }, [PART, FILTERS]);
  // 设了页数上限时关闭 helper 自动点翻页，由外层按页数控制翻页
  if (MAX_PAGES > 0) {
    await p1.evaluate(k => localStorage.setItem(k, '0'), AUTO_TURN_LOCAL_KEY);
  }

  let startedOnce = false;
  let lastInjHref = null;
  let lastNextClickHref = null;
  let lastNextClickAt = 0;
  let finalQqs = null;
  let reason = '';
  let finishedFlag = false;
  let pagesOverride = 0;
  const startAt = Date.now();
  let deadline = startAt + 160000;
  let lastCollectedPg = 0;
  let lastKnownQqCount = 0;
  let humanRounds = 0;

  while (Date.now() < deadline) {
    if (MAX_PAGES > 0) {
      await p1.evaluate(k => localStorage.setItem(k, '0'), AUTO_TURN_LOCAL_KEY).catch(() => {});
    }
    await p1.evaluate(applyExtraInPage, { part: PART, filters: FILTERS, site: 'ic' }).catch(() => {});

    const st = await p1.evaluate(() => {
      const href = location.href;
      const bodyTxt = document.body.innerText || '';
      const rowsNow = document.querySelectorAll('li.stair_tr, li.result_son').length;
      const noData = rowsNow === 0 && (bodyTxt.includes('未能查询到') || bodyTxt.includes('抱歉，未能') || (bodyTxt.includes('发布求购') && bodyTxt.includes('相关数据')));
      const onSearch = href.includes('/search/') || noData;
      const rateLimit = !noData && (!onSearch || bodyTxt.includes('速度太快了') || bodyTxt.includes('操作太快') || bodyTxt.includes('依次点击'));
      const needInj = onSearch && !noData && !rateLimit && rowsNow > 0 && (!window.__icOrigHelperLoaded || typeof window._qqGoNext !== 'function');
      const raw = localStorage.getItem('qqCollect');
      let qqCount = 0, pg = 0;
      if (raw) { try { const j = JSON.parse(raw); qqCount = (j.qq || []).length; pg = j.pg || 0; } catch (e) {} }
      const panel = document.getElementById('_qqp');
      const hasNextBtn = panel ? !!Array.from(panel.querySelectorAll('button')).find(b => (b.getAttribute('onclick') || '').includes('_qqGoNext')) : false;
      return {
        href, onSearch, noData, needInj, pg, qqCount, rateLimit, hasNextBtn,
        hasTxt: !!document.getElementById('_qqtxt'),
        curPageParam: parseInt((href.match(/[?&]page=(\d+)/) || [])[1] || '1', 10)
      };
    });

    if (st.pg > 0) lastCollectedPg = st.pg;
    if (st.qqCount > lastKnownQqCount) lastKnownQqCount = st.qqCount;

    // 1. 结果面板已生成优先判定完成（避免收尾页触发误判）
    if (st.hasTxt) {
      finalQqs = await p1.evaluate(() => (document.getElementById('_qqtxt')?.value || '').split(/\r?\n/).filter(Boolean));
      reason = 'all_done';
      finishedFlag = true;
      break;
    }

    // 1.5 明确显示「抱歉，未能查询到…」的无数据页：立即按无结果结束（不误判成限速等待）
    if (st.noData && st.qqCount === 0) {
      finalQqs = [];
      reason = 'no_search_data';
      finishedFlag = false;
      break;
    }

    // 2. 触发验证码/限速：暂停自动翻页，等待人工在 ego lite 点击验证，通过后自动从下一页续跑
    if (st.rateLimit) {
      humanRounds++;
      if (humanRounds > 5) {
        finalQqs = await p1.evaluate(readRawQqsInDom, { rawKey: 'qqCollect', storeKey: 'qqPartsStoreV1', part: PART, capKey: '__uniCapResult' }).catch(() => []);
        reason = 'rate_limit_partial';
        finishedFlag = false;
        pagesOverride = lastCollectedPg || 1;
        break;
      }

      await p1.evaluate(() => {
        localStorage.setItem('qqAutoRun', '0');
        localStorage.setItem('qqAutoTurnEnabledV1', '0');
      }).catch(() => {});

      const humanStart = Date.now();
      let solved = false;
      let liveRaw = lastKnownQqCount;
      while (Date.now() - humanStart < 15 * 60 * 1000) {
        liveRaw = await p1.evaluate(() => {
          const raw = localStorage.getItem('qqCollect');
          if (raw) { try { return (JSON.parse(raw).qq || []).length; } catch (e) {} }
          return 0;
        }).catch(() => liveRaw) || liveRaw;
        await prog(`需人工验证：请在 ego lite 点击完成验证，通过后自动继续（已保留 ${liveRaw} 个QQ）`, { force: true, needHuman: true, qqCount: liveRaw });
        await sleep(2500);

        const chk = await p1.evaluate(() => {
          const href = location.href;
          const bt = document.body.innerText || '';
          const rows = document.querySelectorAll('#resultList > li.stair_tr, #resultList > li.result_son').length;
          const ok = href.includes('/search/') && rows > 0 && !bt.includes('速度太快了') && !bt.includes('操作太快') && !bt.includes('依次点击');
          return { ok, href, rows };
        }).catch(() => ({ ok: false }));
        if (chk.ok) { solved = true; break; }
      }

      if (!solved) {
        finalQqs = await p1.evaluate(readRawQqsInDom, { rawKey: 'qqCollect', storeKey: 'qqPartsStoreV1', part: PART, capKey: '__uniCapResult' }).catch(() => []);
        reason = 'rate_limit_partial';
        finishedFlag = false;
        pagesOverride = lastCollectedPg || 1;
        break;
      }

      // 人工验证已通过：顺延有效采集超时，从已采页的下一页直接续跑（保留 qqCollect 累计 QQ 与筛选参数）
      deadline += (Date.now() - humanStart);
      const nextPg = (lastCollectedPg || 0) + 1;

      if (MAX_PAGES > 0 && nextPg > MAX_PAGES) {
        finalQqs = await p1.evaluate(readRawQqsInDom, { rawKey: 'qqCollect', storeKey: 'qqPartsStoreV1', part: PART, capKey: '' });
        reason = 'page_limit';
        finishedFlag = false;
        pagesOverride = lastCollectedPg || MAX_PAGES;
        break;
      }

      const targetUrl = "https://www.ic.net.cn/search/" + encodeURIComponent(PART) + ".html" + (nextPg > 1 ? "?page=" + nextPg : "");
      const hasSavedState = await p1.evaluate(() => {
        let has = false;
        try {
          const raw = JSON.parse(localStorage.getItem('qqCollect') || 'null');
          if (raw && Array.isArray(raw.qq) && typeof raw === 'object') {
            has = raw.qq.length > 0;
            raw.done = false;
            localStorage.setItem('qqCollect', JSON.stringify(raw));
          }
        } catch (e) {}
        return has;
      }).catch(() => false);
      await p1.evaluate(([part, exactOn, maxP, autoR]) => {
        localStorage.setItem('icExactModelV1', exactOn ? '1' : '0');
        localStorage.setItem('qqAutoTurnEnabledV1', maxP > 0 ? '0' : '1');
        localStorage.setItem('qqAutoTurnDelaySecV1', '6');
        localStorage.setItem('qqAutoImportUniAddV1', '0');
        localStorage.setItem('qqCurPartKeyV1', part);
        localStorage.setItem('qqAutoRun', autoR ? '1' : '0');
      }, [PART, FILTERS.exact_match !== false, MAX_PAGES, hasSavedState]).catch(() => {});

      await prog(`人工验证已通过，继续从第 ${nextPg} 页采集`, { force: true, needHuman: false, qqCount: lastKnownQqCount });
      await p1.goto(targetUrl).catch(() => {});
      await sleep(2500);
      lastInjHref = null;
      lastNextClickHref = null;
      startedOnce = hasSavedState;
      continue;
    }

    // 3. 页面加载/跨页重注入（首次点击开始，后续页 autoRun 续采）
    if (st.needInj && st.href !== lastInjHref) {
      if (!startedOnce) {
        await injectScriptTag(p1, helperSrc);
        await sleep(150);
        await p1.evaluate(applyExtraInPage, { part: PART, filters: FILTERS, site: 'ic' });
        await injectScriptTag(p1, origSrc);
        await sleep(450);
        await p1.evaluate(f => localStorage.setItem('icExactModelV1', f.exact_match !== false ? '1' : '0'), FILTERS);
        await p1.evaluate(setupNativeFilterInputsInPage, FILTERS);
        await p1.evaluate(applyExtraInPage, { part: PART, filters: FILTERS, site: 'ic' });
        await p1.evaluate(() => { const btn = document.getElementById('_qqStartBtn'); if (btn) btn.click(); });
        startedOnce = true;
      } else {
        await p1.evaluate(() => { localStorage.setItem('qqAutoRun', '1'); });
        await injectScriptTag(p1, helperSrc);
        await sleep(120);
        await p1.evaluate(applyExtraInPage, { part: PART, filters: FILTERS, site: 'ic' });
        await injectScriptTag(p1, origSrc);
      }
      lastInjHref = st.href;
      await prog(`ego lite 插件采集中（第 ${st.curPageParam} 页）`, { force: true, needHuman: false, qqCount: st.qqCount, page: st.curPageParam });
      await sleep(1000);
      continue;
    }

    // 4. 限页数控制（由外层主动点翻页并在第 N 页停止）
    if (MAX_PAGES > 0 && startedOnce && st.hasNextBtn && st.pg > 0) {
      if (st.pg >= MAX_PAGES) {
        finalQqs = await p1.evaluate(readRawQqsInDom, { rawKey: 'qqCollect', storeKey: 'qqPartsStoreV1', part: PART, capKey: '' });
        reason = 'page_limit';
        finishedFlag = false;
        pagesOverride = st.pg || MAX_PAGES;
        break;
      }
      if (lastNextClickHref !== st.href) {
        lastNextClickHref = st.href;
        lastNextClickAt = Date.now();
        const nextUrlPg = (st.curPageParam || st.pg || 1) + 1;
        const targetPageUrl = "https://www.ic.net.cn/search/" + encodeURIComponent(PART) + ".html?page=" + nextUrlPg;
        await p1.evaluate(() => {
          localStorage.setItem('qqAutoRun', '1');
          localStorage.setItem('qqAutoTurnEnabledV1', '0');
        }).catch(() => {});
        await prog(`第 ${st.pg} 页完成，直接 URL 跳转第 ${nextUrlPg} 页`, { force: true, needHuman: false, qqCount: st.qqCount });
        await p1.goto(targetPageUrl).catch(() => {});
        await sleep(2000);
        lastInjHref = null;
        continue;
      } else if (Date.now() - lastNextClickAt > 12000) {
        lastNextClickHref = null;
      }
    }

    await prog(`ego lite 插件采集中（第 ${st.curPageParam} 页）`, { needHuman: false, qqCount: st.qqCount, page: st.curPageParam });
    await sleep(1000);
  }

  if (!finalQqs) {
    finalQqs = await p1.evaluate(readRawQqsInDom, { rawKey: 'qqCollect', storeKey: 'qqPartsStoreV1', part: PART, capKey: '__uniCapResult' }).catch(() => []);
    if (reason !== 'page_limit') reason = reason || 'timeout_partial';
    finishedFlag = false;
  }

  const uniqQqs = cleanQqs(finalQqs);
  const pInfo = await readCollectProgress(p1, 'qqPartsStoreV1', 'qqCollect', 'qqCurPartKeyV1');
  const pages = pagesOverride > 0 ? pagesOverride : (pInfo.pg > 0 ? pInfo.pg : 1);
  const finished = finishedFlag || (reason === 'all_done');
  if (reason === 'rate_limit_partial') {
    await task.handOff();
  } else {
    await task.finish({ keep: [p1.label] }).catch(() => {});
  }
  const res = {
    status: reason === 'no_search_data' && uniqQqs.length === 0 ? 'no_result' : ((finished || reason === 'page_limit') ? 'done' : 'partial'),
    reason, count: uniqQqs.length, pages, finished, qqs: uniqQqs,
    message: reason === 'no_search_data' ? (`抱歉，未能查询到 ${PART} 的相关数据（IC网无匹配现货数据，请核对型号或简化关键字）`) : (reason === 'all_done' ? 'IC网插件采集完成' : (reason === 'page_limit' ? `已按你的页数限制正常完成前 ${pages} 页采集（未取全站剩余页，非报错）` : 'IC网部分结果（超时或遇限速提前结束）'))
  };
  await writeJsonAtomic(RESULT_FILE, res);
  await writeJsonAtomic(PROGRESS_FILE, { stage: res.message, progress: 100 });
  console.log("__QQ_DRIVER_DONE__" + JSON.stringify({ status: res.status, reason, count: res.count, pages, finished }));
}
"""
)

HQEW_DRIVER_JS = (
    _COMMON_JS_HELPERS
    + r"""
const EXT_DIR = __EXT_DIR_JSON__;
const PART = __PART_JSON__;
const FILTERS = __FILTERS_JSON__;
const RESULT_FILE = __RESULT_FILE_JSON__;
const PROGRESS_FILE = __PROGRESS_FILE_JSON__;
const MAX_PAGES = parseInt(FILTERS.max_pages, 10) || 0;
const EXACT_LOCAL_KEY = 'hqExactModelV1';
const AUTO_TURN_LOCAL_KEY = 'hqAutoTurnEnabledV1';
const helperSrc = await fs.readFile(EXT_DIR + "/helper.js", "utf8");
const origSrc = await fs.readFile(EXT_DIR + "/original.js", "utf8");

const task = await createTaskSpace("ERP-QQ-HQ-" + __SPACE_TAG_JSON__, { profileId: __PROFILE_JSON__ });
const p1 = task.page("p1");
let lastWrite = 0;
const prog = async (stage, extra) => {
  const now = Date.now();
  if (extra && extra.force) { lastWrite = now; await writeJsonAtomic(PROGRESS_FILE, { stage, ...extra }); return; }
  if (now - lastWrite < 2000) return;
  lastWrite = now;
  await writeJsonAtomic(PROGRESS_FILE, { stage, ...(extra || {}) });
};

// 直接拼接华强网搜索结果 URL（第 N 页为 _N.html），绝不进入 www.hqew.com 主页填框搜索，避免触发「操作太快」
const buildHqUrl = (pg) => "https://s.hqew.com/" + encodeURIComponent(PART) + (pg > 1 ? "_" + pg : "") + ".html";

const readHqPageState = async () => await p1.evaluate(() => {
  const bt = document.body.innerText || '';
  const rows = document.querySelectorAll('tr.ec-data').length;
  const noData = rows === 0 && (bt.includes('未能查询到') || bt.includes('抱歉，未能') || bt.includes('无结果') || bt.includes('共 0 条') || bt.includes('共0条') || (bt.includes('发布求购') && (bt.includes('相关数据') || bt.includes('关键字'))));
  const captcha = (document.title || '').indexOf('安全验证') !== -1 || bt.includes('请按顺序点击') || bt.includes('拖动滑块') || bt.includes('完成安全验证');
  const rateLimit = !noData && (captcha || bt.includes('速度太快') || bt.includes('操作太快') || bt.includes('访问过于频繁') || bt.includes('请求过于频繁'));
  const pageM = new URL(location.href).pathname.match(/_(\d+)\.html$/i);
  const hasNextHref = !!(document.querySelector('.l-page a[title="下一页"]') || Array.from(document.querySelectorAll('.l-page a')).find(a => (a.textContent || '').trim() === '下一页'));
  return {
    href: location.href, rows, noData, rateLimit,
    curPageParam: pageM ? parseInt(pageM[1], 10) : 1,
    hasNextHref
  };
}).catch(() => ({ href: '', rows: 0, noData: false, rateLimit: false, curPageParam: 1, hasNextHref: false }));

await prog("ego lite 直接 URL 打开华强网 搜索页", { force: true });
await p1.goto(buildHqUrl(1)).catch(() => {});
await sleep(3000);
let initial = await readHqPageState();

// 加载中尚未出结果且非明确无数据/限速：仅原地重试直达 URL 一次，绝不回退主页搜索
if (initial.rows === 0 && !initial.noData && !initial.rateLimit) {
  await sleep(1500);
  await p1.goto(buildHqUrl(1)).catch(() => {});
  await sleep(2500);
  initial = await readHqPageState();
}

await prog("初始搜索完成，结果行数 " + initial.rows, { force: true, rows: initial.rows });

if (initial.rows === 0 && !initial.rateLimit) {
  await task.finish({ keep: [p1.label] }).catch(() => {});
  const isNoData = !!initial.noData;
  const res = {
    status: 'no_result',
    reason: isNoData ? 'no_search_data' : 'no_search_rows',
    count: 0, pages: 0, finished: false, qqs: [], name: "",
    message: isNoData
      ? `抱歉，未搜索到 ${PART} 的相关现货数据（华强网页面显示「无结果」，请核对型号或简化关键字）`
      : `华强网未搜索到 ${PART} 的现货结果行（直达 URL 未返回数据行）`
  };
  await writeJsonAtomic(RESULT_FILE, res);
  await writeJsonAtomic(PROGRESS_FILE, { stage: res.message, progress: 100 });
  console.log("__QQ_DRIVER_DONE__" + JSON.stringify({ status: res.status, count: 0 }));
} else {
  await p1.evaluate(([part, f]) => {
    localStorage.setItem('hqExactModelV1', f.exact_match !== false ? '1' : '0');
    localStorage.setItem('hqAutoTurnEnabledV1', '1');
    localStorage.setItem('hqAutoTurnDelaySecV1', '5');
    localStorage.setItem('hqAutoImportUniAddV1', '0');
    localStorage.setItem('hqCurPartKeyV1', part);
    localStorage.removeItem('qqCollect_hqew');
    localStorage.setItem('qqAutoRun_hqew', '0');
    localStorage.setItem('hqFilterPresetsV1', JSON.stringify({
      allQQ: true, keyword: String(f.include_kw || '').trim(),
      minQty: parseInt(f.min_batch, 10) || 0, minStock: parseInt(f.min_stock, 10) || 0
    }));
    try { const st = JSON.parse(localStorage.getItem('hqPartsStoreV1') || '{}'); delete st[part]; localStorage.setItem('hqPartsStoreV1', JSON.stringify(st)); } catch (e) {}
    localStorage.removeItem('hqLastSentSigV1');
    const oldP = document.getElementById('_qqp'); if (oldP) oldP.remove();
  }, [PART, FILTERS]);
  if (MAX_PAGES > 0) {
    await p1.evaluate(() => localStorage.setItem('hqAutoTurnEnabledV1', '0'));
  }

  let startedOnce = false;
  let lastInjHref = null;
  let finalQqs = null;
  let reason = '';
  let finishedFlag = false;
  let pagesOverride = 0;
  const startAt = Date.now();
  let deadline = startAt + 160000;
  let lastCollectedPg = 0;
  let lastKnownQqCount = 0;
  let humanRounds = 0;
  let zeroRowsSinceHref = '';
  let zeroRowsAt = 0;

  while (Date.now() < deadline) {
    if (MAX_PAGES > 0) {
      await p1.evaluate(() => localStorage.setItem('hqAutoTurnEnabledV1', '0')).catch(() => {});
    }
    await p1.evaluate(applyExtraInPage, { part: PART, filters: FILTERS, site: 'hqew' }).catch(() => {});

    const pgInfo = await readHqPageState();
    const st = await p1.evaluate((pgi) => {
      const raw = localStorage.getItem('qqCollect_hqew');
      let qqCount = 0, pg = 0;
      if (raw) { try { const j = JSON.parse(raw); qqCount = (j.qq || []).length; pg = j.pg || 0; } catch (e) {} }
      const needInj = !pgi.noData && !pgi.rateLimit && pgi.rows > 0 && (!window.__hqewHelperLoaded || typeof window._hqewGoNext !== 'function');
      return Object.assign({}, pgi, {
        qqCount, pg, needInj,
        hasTxt: !!document.getElementById('_qqtxt'),
        pageLabel: (document.querySelector('.l-page')?.innerText || '').replace(/\s+/g, ' ').slice(0, 20)
      });
    }, pgInfo);

    if (st.pg > 0) lastCollectedPg = st.pg;
    if (st.qqCount > lastKnownQqCount) lastKnownQqCount = st.qqCount;

    if (st.hasTxt) {
      finalQqs = await p1.evaluate(() => (document.getElementById('_qqtxt')?.value || '').split(/\r?\n/).filter(Boolean));
      reason = 'all_done';
      finishedFlag = true;
      break;
    }

    // 明确无数据页或已翻到无结果尾页：已有累计 QQ 则按自然完成结束，0 结果按无数据结束
    if (st.noData) {
      if (lastKnownQqCount > 0 || (st.qqCount || 0) > 0) {
        finalQqs = await p1.evaluate(readRawQqsInDom, { rawKey: 'qqCollect_hqew', storeKey: 'hqPartsStoreV1', part: PART, capKey: '' });
        reason = 'all_done';
        finishedFlag = true;
      } else {
        finalQqs = [];
        reason = 'no_search_data';
        finishedFlag = false;
      }
      break;
    }
    if (st.rows === 0 && !st.rateLimit && startedOnce) {
      if (zeroRowsSinceHref !== st.href) { zeroRowsSinceHref = st.href; zeroRowsAt = Date.now(); }
      else if (Date.now() - zeroRowsAt > 6000) {
        finalQqs = await p1.evaluate(readRawQqsInDom, { rawKey: 'qqCollect_hqew', storeKey: 'hqPartsStoreV1', part: PART, capKey: '' });
        reason = finalQqs.length > 0 ? 'all_done' : 'no_search_rows';
        finishedFlag = finalQqs.length > 0;
        break;
      }
    } else {
      zeroRowsSinceHref = '';
    }

    // 触发安全验证/限速：保留累计 QQ 并等待人工在 ego lite 通过验证，通过后从下一页直达 URL 续跑
    if (st.rateLimit) {
      humanRounds++;
      if (humanRounds > 5) {
        finalQqs = await p1.evaluate(readRawQqsInDom, { rawKey: 'qqCollect_hqew', storeKey: 'hqPartsStoreV1', part: PART, capKey: '' }).catch(() => []);
        reason = 'rate_limit_partial';
        finishedFlag = false;
        pagesOverride = lastCollectedPg || 1;
        break;
      }
      await p1.evaluate(() => {
        localStorage.setItem('qqAutoRun_hqew', '0');
        localStorage.setItem('hqAutoTurnEnabledV1', '0');
      }).catch(() => {});

      const humanStart = Date.now();
      let solved = false;
      while (Date.now() - humanStart < 15 * 60 * 1000) {
        const liveRaw = await p1.evaluate(() => {
          const raw = localStorage.getItem('qqCollect_hqew');
          if (raw) { try { return (JSON.parse(raw).qq || []).length; } catch (e) {} }
          return 0;
        }).catch(() => lastKnownQqCount);
        await prog(`需人工验证：请在 ego lite 点击完成验证，通过后自动继续（已保留 ${liveRaw} 个QQ）`, { force: true, needHuman: true, qqCount: liveRaw });
        await sleep(2500);
        const chk = await readHqPageState();
        if (chk.rows > 0 && !chk.rateLimit && !chk.noData) { solved = true; break; }
      }
      if (!solved) {
        finalQqs = await p1.evaluate(readRawQqsInDom, { rawKey: 'qqCollect_hqew', storeKey: 'hqPartsStoreV1', part: PART, capKey: '' }).catch(() => []);
        reason = 'rate_limit_partial';
        finishedFlag = false;
        pagesOverride = lastCollectedPg || 1;
        break;
      }

      deadline += (Date.now() - humanStart);
      const nextPg = (lastCollectedPg || 0) + 1;
      if (MAX_PAGES > 0 && nextPg > MAX_PAGES) {
        finalQqs = await p1.evaluate(readRawQqsInDom, { rawKey: 'qqCollect_hqew', storeKey: 'hqPartsStoreV1', part: PART, capKey: '' });
        reason = 'page_limit';
        finishedFlag = false;
        pagesOverride = lastCollectedPg || MAX_PAGES;
        break;
      }
      const hasSavedState = await p1.evaluate(() => {
        try {
          const raw = JSON.parse(localStorage.getItem('qqCollect_hqew') || 'null');
          if (raw && Array.isArray(raw.qq) && raw.qq.length > 0) {
            raw.done = false;
            localStorage.setItem('qqCollect_hqew', JSON.stringify(raw));
            return true;
          }
        } catch (e) {}
        return false;
      }).catch(() => false);
      await p1.evaluate(([part, exactOn, maxP, autoR]) => {
        localStorage.setItem('hqExactModelV1', exactOn ? '1' : '0');
        localStorage.setItem('hqAutoTurnEnabledV1', maxP > 0 ? '0' : '1');
        localStorage.setItem('hqAutoTurnDelaySecV1', '5');
        localStorage.setItem('hqAutoImportUniAddV1', '0');
        localStorage.setItem('hqCurPartKeyV1', part);
        localStorage.setItem('qqAutoRun_hqew', autoR ? '1' : '0');
      }, [PART, FILTERS.exact_match !== false, MAX_PAGES, hasSavedState]).catch(() => {});

      await prog(`人工验证已通过，直接 URL 跳转第 ${nextPg} 页继续采集`, { force: true, needHuman: false, qqCount: lastKnownQqCount });
      await p1.goto(buildHqUrl(nextPg)).catch(() => {});
      await sleep(2500);
      lastInjHref = null;
      startedOnce = hasSavedState;
      continue;
    }

    if (st.needInj && st.href !== lastInjHref) {
      if (!startedOnce) {
        await injectScriptTag(p1, helperSrc);
        await sleep(150);
        await p1.evaluate(applyExtraInPage, { part: PART, filters: FILTERS, site: 'hqew' });
        await injectScriptTag(p1, origSrc);
        await sleep(450);
        await p1.evaluate(f => localStorage.setItem('hqExactModelV1', f.exact_match !== false ? '1' : '0'), FILTERS);
        await p1.evaluate(setupNativeFilterInputsInPage, FILTERS);
        await p1.evaluate(applyExtraInPage, { part: PART, filters: FILTERS, site: 'hqew' });
        await p1.evaluate(() => { const btn = document.getElementById('_qqStartBtn'); if (btn) btn.click(); });
        startedOnce = true;
      } else {
        await p1.evaluate(() => { localStorage.setItem('qqAutoRun_hqew', '1'); });
        await injectScriptTag(p1, helperSrc);
        await sleep(120);
        await p1.evaluate(applyExtraInPage, { part: PART, filters: FILTERS, site: 'hqew' });
        await injectScriptTag(p1, origSrc);
      }
      lastInjHref = st.href;
      await prog(`ego lite 插件采集中（第 ${st.curPageParam} 页）`, { force: true, qqCount: st.qqCount });
      await sleep(1200);
      continue;
    }

    // 限页数控制：直接拼接下一页 URL 跳转，不点页面按钮
    if (MAX_PAGES > 0 && startedOnce && st.pg > 0 && st.rows > 0) {
      if (st.pg >= MAX_PAGES) {
        finalQqs = await p1.evaluate(readRawQqsInDom, { rawKey: 'qqCollect_hqew', storeKey: 'hqPartsStoreV1', part: PART, capKey: '' });
        reason = 'page_limit';
        finishedFlag = false;
        pagesOverride = st.pg || MAX_PAGES;
        break;
      }
      const nextUrlPg = (st.curPageParam || st.pg || 1) + 1;
      const targetPageUrl = buildHqUrl(nextUrlPg);
      if (lastInjHref !== targetPageUrl && st.href !== targetPageUrl) {
        await p1.evaluate(() => {
          localStorage.setItem('qqAutoRun_hqew', '1');
          localStorage.setItem('hqAutoTurnEnabledV1', '0');
        }).catch(() => {});
        await prog(`第 ${st.pg} 页完成，直接 URL 跳转第 ${nextUrlPg} 页`, { force: true, qqCount: st.qqCount });
        await p1.goto(targetPageUrl).catch(() => {});
        await sleep(2200);
        continue;
      }
    }

    await prog(`ego lite 插件采集中（第 ${st.curPageParam} 页）`, { qqCount: st.qqCount });
    await sleep(1000);
  }

  if (!finalQqs) {
    finalQqs = await p1.evaluate(readRawQqsInDom, { rawKey: 'qqCollect_hqew', storeKey: 'hqPartsStoreV1', part: PART, capKey: '' }).catch(() => []);
    if (reason !== 'page_limit') reason = reason || 'timeout_partial';
    finishedFlag = false;
  }

  const uniqQqs = cleanQqs(finalQqs);
  const pInfo = await readCollectProgress(p1, 'hqPartsStoreV1', 'qqCollect_hqew', 'hqCurPartKeyV1');
  const pages = pagesOverride > 0 ? pagesOverride : (pInfo.pg > 0 ? pInfo.pg : 1);
  const finished = finishedFlag || (reason === 'all_done');
  await task.finish({ keep: [p1.label] }).catch(() => {});
  const isNoResultEnd = uniqQqs.length === 0 && (reason === 'no_search_data' || reason === 'no_search_rows');
  const res = {
    status: isNoResultEnd ? 'no_result' : ((finished || reason === 'page_limit') ? 'done' : 'partial'),
    reason, count: uniqQqs.length, pages, finished, qqs: uniqQqs,
    message: isNoResultEnd
      ? (reason === 'no_search_data' ? `抱歉，未搜索到 ${PART} 的相关现货数据（华强网页面显示「无结果」，请核对型号或简化关键字）` : `抱歉，未能查询到 ${PART} 的相关数据（华强网无匹配现货结果，请核对型号）`)
      : (reason === 'all_done' ? '华强网插件采集完成' : (reason === 'page_limit' ? `已按你的页数限制正常完成前 ${pages} 页采集（未取全站剩余页，非报错）` : '华强网部分结果（超时或限速提前结束）'))
  };
  await writeJsonAtomic(RESULT_FILE, res);
  await writeJsonAtomic(PROGRESS_FILE, { stage: res.message, progress: 100 });
  console.log("__QQ_DRIVER_DONE__" + JSON.stringify({ status: res.status, reason, count: res.count, pages, finished }));
}
"""
)
