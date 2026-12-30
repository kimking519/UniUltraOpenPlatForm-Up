/* UniUltra 全生命周期跟单中心 · Gemini 风格 AI CEO 指挥会话（无 Emoji） */
(function () {
  const DRAFT_KEY = 'uni_ceo_chat_draft_v1';
  const SPARK_SVG = '<svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><path d="M12 2L14.6 9.4L22 12L14.6 14.6L12 22L9.4 14.6L2 12L9.4 9.4L12 2Z"/></svg>';

  let ceoInited = false;
  let ceoSessions = [];
  let ceoCurrentSid = '';
  let ceoCurrentMessages = [];
  let ceoEngines = [];
  let ceoStreaming = false;
  let ceoAbortCtrl = null;
  let ceoManualStopped = false;
  let ceoMessageQueue = []; // { id, rawText, sendText }
  let ceoCtxCase = null;
  let ceoCtxEnabled = true;

  function cEsc(s) {
    return String(s ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function copyPlainText(text, okMsg = '已复制') {
    const str = String(text || '');
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(str).then(() => notify(okMsg)).catch(() => fallbackCopy(str, okMsg));
    } else {
      fallbackCopy(str, okMsg);
    }
  }

  function fallbackCopy(str, okMsg) {
    const ta = document.createElement('textarea');
    ta.value = str;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand('copy'); notify(okMsg); } catch (_) {}
    document.body.removeChild(ta);
  }

  function buildLinkHtml(labelHtml, rawUrl) {
    const cleanUrl = String(rawUrl || '').replace(/&amp;/g, '&').trim();
    if (!cleanUrl) return labelHtml;
    // 网页链接（http/https）或站内相对路径（/offer, /mail 等）
    if (/^(https?:\/\/|\/[a-zA-Z0-9_-])/i.test(cleanUrl)) {
      return `<a class="ceo-link" href="${cEsc(cleanUrl)}" target="_blank" rel="noopener noreferrer" title="${cEsc(cleanUrl)}">${labelHtml}</a>`;
    }
    // 本地 file:/// 或 Windows 盘符路径（通过本机后端接口一键打开）
    if (/^(file:\/\/\/|[a-zA-Z]:[\\/])/i.test(cleanUrl)) {
      return `<a class="ceo-link ceo-link-local" href="#" data-local-path="${cEsc(cleanUrl)}" title="点击用本机程序打开：${cEsc(cleanUrl)}" onclick="ceoOpenLocalPath(event, this)">${labelHtml}</a>`;
    }
    return labelHtml;
  }

  function renderMd(text) {
    let s = cEsc(text || '');
    const codeBlocks = [];
    const inlineTokens = [];
    const hold = (html) => {
      const idx = inlineTokens.length;
      inlineTokens.push(html);
      return `@@TOK_${idx}@@`;
    };

    s = s.replace(/```([\w-]*)\n([\s\S]*?)```/g, (_, lang, body) => {
      const idx = codeBlocks.length;
      codeBlocks.push(
        `<div class="ceo-code-wrap"><button type="button" class="ceo-code-copy" onclick="ceoCopyCodeBlock(this)">复制</button><pre class="ceo-pre"><code>${body}</code></pre></div>`
      );
      return `@@CB_${idx}@@`;
    });
    // 保护行内代码，避免内部路径/括号被链接正则误拆
    s = s.replace(/`([^`\n]+)`/g, (_, code) => hold(`<code class="ceo-code">${code}</code>`));

    // Markdown 链接 [文本](地址)，支持 http(s) / 站内 / file:/// / Windows 本地路径
    s = s.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_, label, url) => hold(buildLinkHtml(label, url)));

    // 自动识别裸网页链接和裸 file:/// 链接
    s = s.replace(/\b((?:https?:\/\/|file:\/\/\/)[^\s<>"'）)]+)/gi, (url) => {
      const trimmed = url.replace(/[.,;:!?，。；：！？]+$/, '');
      const trail = url.slice(trimmed.length);
      return hold(buildLinkHtml(trimmed, trimmed)) + trail;
    });

    s = s.replace(/((?:^\|.+\|\s*$\n?){2,})/gm, (tbl) => {
      const hasTrailNl = tbl.endsWith('\n');
      const lines = tbl.trim().split('\n').map(l => l.trim()).filter(Boolean);
      if (lines.length < 2 || !/^\|[\s:|-]+\|$/.test(lines[1])) return tbl;
      const parseRow = (ln) => ln.replace(/^\||\|$/g, '').split('|').map(c => c.trim());
      const ths = parseRow(lines[0]).map(c => `<th>${c}</th>`).join('');
      const trs = lines.slice(2).map(ln => `<tr>${parseRow(ln).map(c => `<td>${c}</td>`).join('')}</tr>`).join('');
      return `<div class="ceo-table-wrap"><table class="ceo-table"><thead><tr>${ths}</tr></thead><tbody>${trs}</tbody></table></div>${hasTrailNl ? '\n' : ''}`;
    });
    s = s.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>');
    s = s.replace(/^### (.+)$/gm, '<h4 class="ceo-h">$1</h4>');
    s = s.replace(/^## (.+)$/gm, '<h3 class="ceo-h">$1</h3>');
    s = s.replace(/^- (.+)$/gm, '<div class="ceo-li">· $1</div>');
    s = s.replace(/\n/g, '<br>');
    inlineTokens.forEach((tok, idx) => { s = s.replace(`@@TOK_${idx}@@`, tok); });
    codeBlocks.forEach((blk, idx) => { s = s.replace(`@@CB_${idx}@@`, blk); });
    return s;
  }

  window.ceoOpenLocalPath = async function (ev, el) {
    if (ev) ev.preventDefault();
    const rawPath = el && el.getAttribute('data-local-path');
    if (!rawPath) return;
    try {
      const r = await fetch('/api/local/open-path', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: rawPath }),
      });
      const d = await r.json();
      if (!d.success) {
        notify(d.message || '打开本地路径失败', 'error');
      }
    } catch (e) {
      notify('打开本地路径失败：' + e.message, 'error');
    }
  };

  window.ceoCopyCodeBlock = function (btn) {
    const code = btn.parentElement?.querySelector('code')?.innerText || '';
    copyPlainText(code, '已复制代码');
  };

  function extractApprovalCards(toolEvents) {
    const cards = [];
    const seen = new Set();
    (toolEvents || []).forEach(ev => {
      const raw = ev.result || ev.output || '';
      if (!raw) return;
      let obj = null;
      if (typeof raw === 'object') obj = raw;
      else { try { obj = JSON.parse(String(raw)); } catch (_) {} }
      if (!obj || typeof obj !== 'object') return;
      if (obj.approval_card && obj.approval_card.kind) {
        const key = obj.approval_card.kind + ':' + (obj.approval_card.case_id || '') + ':' + (obj.approval_card.task_id || '');
        if (!seen.has(key)) { seen.add(key); cards.push(obj.approval_card); }
        return;
      }
      if (ev.tool === 'case_propose_task' && obj.success && obj.task) {
        const t = obj.task;
        const cid = (ev.args && ev.args.case_id) || obj.case_id || '';
        const key = 'pending_task:' + cid + ':' + t.id;
        if (!seen.has(key)) {
          seen.add(key);
          cards.push({
            kind: 'pending_task',
            case_id: cid,
            task_id: t.id,
            agent_id: t.agent_id,
            agent_name: t.agent_name,
            instruction: t.instruction,
            reason: t.propose_reason || '',
          });
        }
      } else if (ev.tool === 'case_create_from_intake' && obj.case_id) {
        const key = 'pending_case:' + obj.case_id;
        if (!seen.has(key)) {
          seen.add(key);
          cards.push({
            kind: 'pending_case',
            case_id: obj.case_id,
            case_type: obj.case_type || 'order',
            title: obj.title || obj.case_id,
            cli_name: obj.cli_name || '',
          });
        }
      }
    });
    return cards;
  }

  function renderApprovalCardsHtml(cards) {
    if (!cards || !cards.length) return '';
    return `<div class="ceo-cards-wrap">${cards.map(card => {
      if (card.kind === 'pending_case') {
        const typeTxt = card.case_type === 'ops' ? '专项事务' : '订单跟单';
        return `
          <div class="ceo-approve-card" data-card-case="${cEsc(card.case_id)}">
            <div class="ceo-approve-head">
              <span class="cc-tag amber-solid">待董事长批准立项</span>
              <span class="cc-tag primary">${typeTxt}</span>
              <span class="cc-mono-id">${cEsc(card.case_id)}</span>
            </div>
            <div class="ceo-approve-body"><strong>${cEsc(card.cli_name ? card.cli_name + ' · ' : '')}${cEsc(card.title)}</strong></div>
            <div class="ceo-approve-actions">
              <button type="button" class="cc-btn sm success" onclick="ceoApproveCase('${cEsc(card.case_id)}', this)">批准立项</button>
              <button type="button" class="cc-btn sm danger" onclick="ceoDeleteCase('${cEsc(card.case_id)}', this)">驳回删除</button>
              <button type="button" class="cc-btn sm" onclick="ceoJumpCase('${cEsc(card.case_id)}')">查看详情</button>
            </div>
          </div>`;
      }
      if (card.kind === 'pending_task') {
        return `
          <div class="ceo-approve-card" data-card-task="${cEsc(card.task_id)}">
            <div class="ceo-approve-head">
              <span class="cc-tag primary">是否正式分派给 AI CEO 执行？</span>
              <span class="cc-mono-id">${cEsc(card.case_id)}</span>
            </div>
            <div class="ceo-approve-body">
              <div><strong>任务内容：</strong>${cEsc(card.instruction || '')}</div>
              ${card.reason ? `<div style="color:var(--text-muted);margin-top:3px;">拆解思路：${cEsc(card.reason)}</div>` : ''}
              <div style="color:var(--text-muted);font-size:0.74rem;margin-top:4px;">点击「是」后，AI CEO 将自行拆解任务、调度下属角色完成作业，并呈报处理记录与验收方法。</div>
            </div>
            <div class="ceo-approve-actions">
              <button type="button" class="cc-btn sm success" onclick="ceoApproveRunTask('${cEsc(card.case_id)}', '${cEsc(card.task_id)}', this)">是，正式分派给 CEO 执行</button>
              <button type="button" class="cc-btn sm" onclick="ceoCancelTask('${cEsc(card.case_id)}', '${cEsc(card.task_id)}', this)">暂不分派，继续聊</button>
              <button type="button" class="cc-btn sm" onclick="ceoJumpCase('${cEsc(card.case_id)}')">查看跟单</button>
            </div>
            <div class="ceo-approve-res" style="display:none;"></div>
          </div>`;
      }
      return '';
    }).join('')}</div>`;
  }

  function renderToolEventsHtml(toolEvents) {
    if (!toolEvents || !toolEvents.length) return '';
    return `<details class="ceo-tools-box"><summary>已调用 ${toolEvents.length} 次工具</summary><div class="ceo-tools-list">${
      toolEvents.map(ev => `<div class="ceo-tool-row"><span class="cc-mono-id">${cEsc(ev.tool || ev.name || 'tool')}</span> <span>${cEsc(String(ev.summary || ev.status || '').slice(0, 120))}</span></div>`).join('')
    }</div></details>`;
  }

  function renderWelcome() {
    const prompts = [
      { title: '立项并安排采购查价', text: '帮我新建一个客户询价跟单，并安排采购员工去查三平台国内现货价格，生成待审批任务等我批准。' },
      { title: '巡检活跃跟单与待审批', text: '汇总当前全生命周期跟单中心的统计情况，列出待转区、待批准任务和售前/发货/售后各阶段重点单。' },
      { title: '核对未核销银行流水', text: '查一下当前所有未核销完的银行流水，按金额从大到小列出表格。' },
    ];
    return `
      <div class="ceo-welcome">
        <div class="ceo-welcome-hi">你好，董事长</div>
        <div class="ceo-welcome-sub">我是 AI CEO（小顾）。直接告诉我需求（支持粘贴/上传图片），我先简短请示确认，再为您查数、建单或调度下属落地执行。</div>
        <div class="ceo-quick-pills">
          ${prompts.map(p => `
            <button type="button" class="ceo-quick-pill" onclick="ceoSendQuickPrompt('${cEsc(p.text)}')">
              <strong>${cEsc(p.title)}</strong>
              <span>${cEsc(p.text)}</span>
            </button>`).join('')}
        </div>
      </div>`;
  }

  let ceoPendingImages = [];

  function formatAttSize(bytes) {
    const n = Number(bytes || 0);
    if (!n) return '';
    if (n < 1024) return n + 'B';
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + 'KB';
    return (n / (1024 * 1024)).toFixed(1) + 'MB';
  }

  function isAttImage(im) {
    if (!im) return false;
    if (typeof im.is_image === 'boolean') return im.is_image;
    const fn = String(im.filename || im.url || '').toLowerCase();
    return /\.(png|jpe?g|webp|gif|bmp)(\?|$)/.test(fn);
  }

  function renderUserImagesHtml(images) {
    if (!Array.isArray(images) || !images.length) return '';
    return `<div class="ceo-msg-images">${images.map(im => {
      const url = cEsc(im.url || '');
      const name = cEsc(im.name || im.filename || '附件');
      if (isAttImage(im)) {
        return `<img class="ceo-msg-img" src="${url}" alt="${name}" title="${name}（点击查看大图）" onclick="openCeoImgLightbox('${url}')" onerror="this.outerHTML='<span class=&quot;ceo-img-expired&quot;>🖼 ${name}（已过期清理）</span>'">`;
      }
      const sz = formatAttSize(im.size);
      return `<a class="ceo-file-chip" href="${url}" target="_blank" rel="noopener" title="点击下载/打开：${name}"><span>📄</span><span class="ceo-file-chip-name">${name}</span>${sz ? `<span class="ceo-file-chip-size">${sz}</span>` : ''}</a>`;
    }).join('')}</div>`;
  }

  function renderPendingImages() {
    const bar = document.getElementById('ceoImgPreviewBar');
    if (!bar) return;
    if (!ceoPendingImages.length) {
      bar.style.display = 'none';
      bar.innerHTML = '';
      autoResizeInput();
      return;
    }
    bar.style.display = 'flex';
    bar.innerHTML = ceoPendingImages.map((im, i) => {
      if (isAttImage(im)) {
        return `
          <div class="ceo-img-thumb" title="${cEsc(im.name || im.filename)}">
            <img src="${cEsc(im.url)}" alt="${cEsc(im.name || '')}" onclick="openCeoImgLightbox('${cEsc(im.url)}')">
            <button type="button" class="ceo-img-remove" onclick="ceoRemovePendingImage(${i})" title="移除">×</button>
          </div>`;
      }
      const sz = formatAttSize(im.size);
      return `
        <div class="ceo-file-chip" title="${cEsc(im.name || im.filename)}">
          <span>📄</span>
          <span class="ceo-file-chip-name">${cEsc(im.name || im.filename)}</span>
          ${sz ? `<span class="ceo-file-chip-size">${sz}</span>` : ''}
          <button type="button" class="ceo-file-chip-del" onclick="ceoRemovePendingImage(${i})" title="移除">×</button>
        </div>`;
    }).join('');
    autoResizeInput();
  }

  window.ceoRemovePendingImage = function (idx) {
    ceoPendingImages.splice(idx, 1);
    renderPendingImages();
  };

  window.openCeoImgLightbox = function (url) {
    const lb = document.getElementById('ceoImgLightbox');
    const img = document.getElementById('ceoImgLightboxImg');
    if (lb && img && url) {
      img.src = url;
      lb.style.display = 'flex';
    }
  };

  window.closeCeoImgLightbox = function () {
    const lb = document.getElementById('ceoImgLightbox');
    if (lb) lb.style.display = 'none';
  };

  async function uploadCeoImageFiles(fileList) {
    const files = Array.from(fileList || []).filter(Boolean);
    if (!files.length) return;
    const remain = 5 - ceoPendingImages.length;
    if (remain <= 0) {
      alert('单条消息最多附加 5 个附件');
      return;
    }
    for (const file of files.slice(0, remain)) {
      const fd = new FormData();
      fd.append('file', file, file.name || `paste_${Date.now()}.png`);
      try {
        const r = await fetch('/api/operator/upload-file', { method: 'POST', body: fd });
        const d = await r.json();
        const att = d.attachment || d.image;
        if (d.success && att) {
          ceoPendingImages.push(att);
          renderPendingImages();
        } else {
          alert(d.message || '附件上传失败');
        }
      } catch (e) {
        alert('附件上传失败：' + e.message);
      }
    }
  }

  function renderFeishuSettingsState(cfg, st) {
    const enabledCb = document.getElementById('feishuEnabledCb');
    const appIdEl = document.getElementById('feishuAppId');
    const secretEl = document.getElementById('feishuAppSecret');
    const openIdsEl = document.getElementById('feishuAllowedOpenIds');
    const badgeEl = document.getElementById('feishuStatusBadge');
    const detailEl = document.getElementById('feishuStatusDetail');
    if (cfg) {
      if (enabledCb) enabledCb.checked = !!cfg.enabled;
      if (appIdEl) appIdEl.value = cfg.app_id || '';
      if (secretEl) secretEl.value = cfg.has_secret ? (cfg.app_secret_masked || '********') : '';
      if (openIdsEl) openIdsEl.value = Array.isArray(cfg.allowed_open_ids) ? cfg.allowed_open_ids.join(', ') : '';
    }
    if (st && badgeEl) {
      const s = st.status || 'stopped';
      const labelMap = { running: '在线监听中', connecting: '连接中...', error: '连接异常', stopped: '未启动' };
      const bgMap = {
        running: 'rgba(16,185,129,0.16)',
        connecting: 'rgba(245,158,11,0.16)',
        error: 'rgba(239,68,68,0.16)',
        stopped: 'rgba(148,163,184,0.16)',
      };
      const colorMap = { running: '#059669', connecting: '#d97706', error: '#dc2626', stopped: 'var(--text-muted)' };
      badgeEl.textContent = labelMap[s] || s;
      badgeEl.style.background = bgMap[s] || bgMap.stopped;
      badgeEl.style.color = colorMap[s] || colorMap.stopped;
    }
    if (st && detailEl) {
      const parts = [];
      if (st.message) parts.push(`状态：${st.message}`);
      if (st.connected_at) parts.push(`连接时间：${st.connected_at}`);
      if (st.msg_received_count || st.msg_sent_count) {
        parts.push(`收 ${st.msg_received_count || 0} / 发 ${st.msg_sent_count || 0}`);
      }
      if (st.last_seen_open_id) parts.push(`最近消息 OpenID：${st.last_seen_open_id}`);
      if (st.last_error) parts.push(`最近错误：${st.last_error}`);
      detailEl.textContent = parts.length
        ? parts.join(' · ')
        : '无需公网域名：保存并启用后，再去飞书后台「事件与回调」选择「使用长连接接收事件」并订阅 im.message.receive_v1 即可。';
    }
  }

  window.openCeoSettingsModal = async function () {
    const modal = document.getElementById('ceoSettingsModal');
    if (!modal) return;
    modal.style.display = 'flex';
    const statsEl = document.getElementById('ceoImgStatsText');
    if (statsEl) statsEl.textContent = '加载中...';
    try {
      const [r1, r2] = await Promise.all([
        fetch('/api/operator/settings'),
        fetch('/api/feishu/config').catch(() => null),
      ]);
      const d = await r1.json();
      if (d.success) {
        const sel = document.getElementById('ceoImgRetentionSel');
        if (sel) sel.value = String(d.retention_days ?? 30);
        if (statsEl) statsEl.textContent = `共 ${d.count || 0} 个附件，占用 ${d.total_mb || 0} MB`;
      }
      if (r2) {
        const fd = await r2.json();
        if (fd && fd.success) {
          renderFeishuSettingsState(fd.config, fd.status);
        }
      }
    } catch (e) {
      if (statsEl) statsEl.textContent = '加载失败';
    }
  };

  window.closeCeoSettingsModal = function () {
    const modal = document.getElementById('ceoSettingsModal');
    if (modal) modal.style.display = 'none';
  };

  window.saveCeoSettings = async function () {
    const sel = document.getElementById('ceoImgRetentionSel');
    const btn = document.getElementById('ceoSettingsSaveBtn');
    const days = parseInt(sel?.value ?? '30', 10);
    const feishuPayload = {
      enabled: !!document.getElementById('feishuEnabledCb')?.checked,
      app_id: (document.getElementById('feishuAppId')?.value || '').trim(),
      app_secret: (document.getElementById('feishuAppSecret')?.value || '').trim(),
      allowed_open_ids: (document.getElementById('feishuAllowedOpenIds')?.value || '').trim(),
    };
    if (btn) btn.disabled = true;
    try {
      const [r1, r2] = await Promise.all([
        fetch('/api/operator/settings', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ retention_days: days }),
        }),
        fetch('/api/feishu/config', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(feishuPayload),
        }),
      ]);
      const d1 = await r1.json();
      const d2 = await r2.json();
      if (d2 && d2.success) {
        renderFeishuSettingsState(d2.config, d2.status);
      }
      if (d1.success && d2.success) {
        closeCeoSettingsModal();
      } else {
        alert((!d1.success ? d1.message : '') || (!d2.success ? d2.message : '') || '保存失败');
      }
    } catch (e) {
      alert('保存失败：' + e.message);
    } finally {
      if (btn) btn.disabled = false;
    }
  };

  function showFeishuFeedback(text, isError) {
    const box = document.getElementById('feishuTestResult');
    if (!box) return;
    box.style.display = 'block';
    box.textContent = text || '';
    if (isError) {
      box.style.borderColor = 'rgba(239,68,68,0.45)';
      box.style.background = 'rgba(239,68,68,0.08)';
      box.style.color = '#dc2626';
    } else {
      box.style.borderColor = 'rgba(16,185,129,0.45)';
      box.style.background = 'rgba(16,185,129,0.08)';
      box.style.color = '#047857';
    }
  }

  window.testFeishuConnection = async function () {
    const btn = document.getElementById('feishuTestConnBtn');
    const appId = (document.getElementById('feishuAppId')?.value || '').trim();
    const appSecret = (document.getElementById('feishuAppSecret')?.value || '').trim();
    if (btn) { btn.disabled = true; btn.textContent = '测试中...'; }
    showFeishuFeedback('正在校验飞书凭证与机器人状态...', false);
    try {
      const r = await fetch('/api/feishu/test-conn', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ app_id: appId, app_secret: appSecret }),
      });
      const d = await r.json();
      if (d.status) renderFeishuSettingsState(null, d.status);
      showFeishuFeedback(d.message || (d.success ? '连通性测试通过' : '测试失败'), !d.success);
    } catch (e) {
      showFeishuFeedback('测试请求失败：' + e.message, true);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = '⚡ 一键测试连通性'; }
    }
  };

  window.bindLatestFeishuUser = async function () {
    const btn = document.getElementById('feishuBindLatestBtn');
    if (btn) btn.disabled = true;
    try {
      const r = await fetch('/api/feishu/bind-latest', { method: 'POST' });
      const d = await r.json();
      if (d.success) {
        renderFeishuSettingsState(d.config, d.status);
        showFeishuFeedback('✅ ' + (d.message || '绑定成功'), false);
      } else {
        showFeishuFeedback('❌ ' + (d.message || '绑定失败'), true);
      }
    } catch (e) {
      showFeishuFeedback('❌ 绑定失败：' + e.message, true);
    } finally {
      if (btn) btn.disabled = false;
    }
  };

  window.reconnectFeishuBot = async function () {
    const btn = document.getElementById('feishuReconnectBtn');
    if (btn) { btn.disabled = true; btn.textContent = '连接中...'; }
    try {
      const r = await fetch('/api/feishu/reconnect', { method: 'POST' });
      const d = await r.json();
      renderFeishuSettingsState(null, d.status);
      showFeishuFeedback((d.success ? '✅ ' : '❌ ') + (d.message || (d.success ? '已重新启动长连接' : '重连失败')), !d.success);
    } catch (e) {
      showFeishuFeedback('❌ 重连失败：' + e.message, true);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = '重新连接'; }
    }
  };

  window.testFeishuPush = async function () {
    const btn = document.getElementById('feishuTestPushBtn');
    if (btn) { btn.disabled = true; btn.textContent = '发送中...'; }
    showFeishuFeedback('正在向飞书发送测试主动推送...', false);
    try {
      const r = await fetch('/api/feishu/test-push', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({}),
      });
      const d = await r.json();
      showFeishuFeedback(
        d.success ? '✅ 测试主动推送已成功发送到您的飞书！请查看飞书消息。' : ('❌ ' + (d.message || '发送失败')),
        !d.success
      );
    } catch (e) {
      showFeishuFeedback('❌ 发送失败：' + e.message, true);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = '发送测试主动推送'; }
    }
  };

  window.cleanupCeoImagesNow = async function () {
    const btn = document.getElementById('ceoImgCleanupBtn');
    const statsEl = document.getElementById('ceoImgStatsText');
    if (btn) { btn.disabled = true; btn.textContent = '清理中...'; }
    try {
      const r = await fetch('/api/operator/images/cleanup', { method: 'POST' });
      const d = await r.json();
      if (d.success) {
        if (statsEl) statsEl.textContent = `共 ${d.count || 0} 个附件，占用 ${d.total_mb || 0} MB`;
        alert(d.retention_days === 0
          ? '当前设置为「永久保留」，未删除任何附件。'
          : `清理完成：已删除 ${d.deleted_count || 0} 个过期附件，剩余 ${d.count || 0} 个（${d.total_mb || 0} MB）。`);
      } else {
        alert(d.message || '清理失败');
      }
    } catch (e) {
      alert('清理失败：' + e.message);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = '立即清理过期'; }
    }
  };

  function renderMessages(messages) {
    ceoCurrentMessages = messages || [];
    const box = document.getElementById('ceoChatMessages');
    if (!box) return;
    if (!ceoCurrentMessages.length) {
      box.innerHTML = renderWelcome();
      return;
    }
    box.innerHTML = ceoCurrentMessages.map((m, idx) => {
      if (m.role === 'user') {
        const imgsHtml = renderUserImagesHtml(m.images);
        return `
          <div class="ceo-msg user">
            <div class="ceo-user-wrap">
              <div class="ceo-bubble user">${imgsHtml}${cEsc(m.content || '').replace(/\n/g, '<br>')}</div>
              <div class="ceo-user-acts">
                <button type="button" class="ceo-mini-act" onclick="ceoEditUserMsg(${idx})">回填编辑</button>
                <button type="button" class="ceo-mini-act" onclick="ceoCopyMsg(${idx})">复制</button>
              </div>
            </div>
          </div>`;
      }
      const cards = extractApprovalCards(m.tool_events || m.tools || []);
      return `
        <div class="ceo-msg assistant">
          <div class="ceo-ai-row">
            <div class="ceo-ai-avatar">${SPARK_SVG}</div>
            <div class="ceo-ai-body">
              ${renderToolEventsHtml(m.tool_events || m.tools || [])}
              <div class="ceo-md">${renderMd(m.content || '')}</div>
              ${renderApprovalCardsHtml(cards)}
              <div class="ceo-ai-foot">
                <button type="button" class="ceo-mini-act" onclick="ceoCopyMsg(${idx})">复制</button>
                <button type="button" class="ceo-mini-act" onclick="ceoRegenerate(${idx})">重新生成</button>
              </div>
            </div>
          </div>
        </div>`;
    }).join('');
    box.scrollTop = box.scrollHeight;
  }

  function getDateGroup(tsStr) {
    if (!tsStr) return '更早';
    const d = new Date(String(tsStr).replace(' ', 'T'));
    if (isNaN(d.getTime())) return '更早';
    const now = new Date();
    const today0 = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    const t = d.getTime();
    if (t >= today0) return '今天';
    if (t >= today0 - 86400000) return '昨天';
    if (t >= today0 - 7 * 86400000) return '7 天内';
    return '更早';
  }

  function renderSessionList() {
    const el = document.getElementById('ceoSessionList');
    if (!el) return;
    if (!ceoSessions.length) {
      el.innerHTML = '<div style="font-size:0.78rem;color:var(--text-muted);padding:0.75rem;text-align:center;">暂无历史会话</div>';
      return;
    }
    const groups = { '今天': [], '昨天': [], '7 天内': [], '更早': [] };
    ceoSessions.forEach(s => { groups[getDateGroup(s.updated_at)].push(s); });
    el.innerHTML = Object.entries(groups).filter(([, arr]) => arr.length).map(([label, arr]) => `
      <div class="ceo-sess-grp">${label}</div>
      ${arr.map(s => `
        <div class="ceo-sess-item ${s.id === ceoCurrentSid ? 'active' : ''}" onclick="ceoSelectSession('${cEsc(s.id)}')">
          <div class="ceo-sess-title">${cEsc(s.title || '新对话')}</div>
          <span class="ceo-sess-meta">${s.message_count || 0}</span>
          <button type="button" class="ceo-sess-del" title="删除会话" onclick="event.stopPropagation();ceoDeleteSession('${cEsc(s.id)}')">×</button>
        </div>`).join('')}
    `).join('');
  }

  function autoResizeInput() {
    const inp = document.getElementById('ceoChatInput');
    if (!inp) return;
    inp.style.height = 'auto';
    inp.style.height = Math.max(40, Math.min(170, inp.scrollHeight)) + 'px';
    const hasVal = !!inp.value.trim() || ceoPendingImages.length > 0;
    const sendBtn = document.getElementById('ceoSendBtn');
    const qBtn = document.getElementById('ceoQueueAddBtn');
    if (sendBtn && !ceoStreaming) sendBtn.disabled = !hasVal;
    if (qBtn) qBtn.disabled = !hasVal;
  }

  function renderQueue() {
    const wrap = document.getElementById('ceoQueueWrap');
    if (!wrap) return;
    if (!ceoMessageQueue.length) {
      wrap.style.display = 'none';
      wrap.innerHTML = '';
      return;
    }
    wrap.style.display = 'flex';
    wrap.innerHTML = `
      <div class="ceo-queue-head">
        <span>待发送队列（${ceoMessageQueue.length} 条 · 当前回复结束后自动依次发送）</span>
        <div style="display:flex;gap:0.3rem;">
          ${!ceoStreaming ? `<button type="button" class="ceo-queue-btn" style="color:#4f46e5;font-weight:600;" onclick="ceoFlushQueue()">立即发送</button>` : ''}
          <button type="button" class="ceo-queue-btn del" onclick="ceoClearQueue()">清空</button>
        </div>
      </div>
      ${ceoMessageQueue.map((item, i) => `
        <div class="ceo-queue-item">
          <span class="ceo-queue-idx">#${i + 1}</span>
          <span class="ceo-queue-txt" title="${cEsc(item.rawText)}">${cEsc(item.rawText.replace(/\s+/g, ' '))}</span>
          <button type="button" class="ceo-queue-btn" onclick="ceoEditQueued(${i})" title="拉回输入框编辑">编辑</button>
          <button type="button" class="ceo-queue-btn del" onclick="ceoRemoveQueued(${i})" title="移出队列">×</button>
        </div>`).join('')}
    `;
  }

  window.ceoRemoveQueued = function (idx) {
    ceoMessageQueue.splice(idx, 1);
    renderQueue();
  };

  window.ceoEditQueued = function (idx) {
    const item = ceoMessageQueue[idx];
    if (!item) return;
    ceoMessageQueue.splice(idx, 1);
    renderQueue();
    const inp = document.getElementById('ceoChatInput');
    if (inp) {
      inp.value = item.rawText;
      autoResizeInput();
      inp.focus();
    }
  };

  window.ceoClearQueue = function () {
    ceoMessageQueue = [];
    renderQueue();
  };

  window.ceoFlushQueue = function () {
    if (ceoStreaming || !ceoMessageQueue.length) return;
    const next = ceoMessageQueue.shift();
    renderQueue();
    runCeoTurn(next.rawText, next.sendText, next.images || []);
  };

  function renderCtxChip() {
    const bar = document.getElementById('ceoCtxBar');
    const chip = document.getElementById('ceoCtxChip');
    if (!bar || !chip) return;
    if (!ceoCtxCase || !ceoCtxCase.case_id) {
      bar.style.display = 'none';
      return;
    }
    bar.style.display = 'flex';
    chip.className = 'ceo-ctx-chip' + (ceoCtxEnabled ? '' : ' off');
    const shortTitle = String(ceoCtxCase.title || '').slice(0, 18);
    chip.textContent = ceoCtxEnabled
      ? `引用当前跟单：${ceoCtxCase.case_id}${shortTitle ? ' · ' + shortTitle : ''} [已开启]`
      : `引用当前跟单：${ceoCtxCase.case_id} [已关闭，点此开启]`;
  }

  window.ceoSyncSelectedCase = function (caseObj) {
    ceoCtxCase = caseObj || null;
    renderCtxChip();
  };

  window.ceoToggleCtxCase = function () {
    ceoCtxEnabled = !ceoCtxEnabled;
    renderCtxChip();
  };

  const CEO_ENGINE_KEY = 'uni_ceo_engine_key_v1';
  const CEO_MODE_KEY = 'uni_ceo_mode_v1';

  async function loadCeoEngines() {
    const sel = document.getElementById('ceoEngineSel');
    if (!sel) return;
    if (!sel._rememberBound) {
      sel._rememberBound = true;
      sel.addEventListener('change', () => {
        if (sel.value) localStorage.setItem(CEO_ENGINE_KEY, sel.value);
      });
    }
    const modeSel = document.getElementById('ceoModeSel');
    if (modeSel && !modeSel._rememberBound) {
      modeSel._rememberBound = true;
      const savedMode = localStorage.getItem(CEO_MODE_KEY);
      if (savedMode && Array.from(modeSel.options).some(o => o.value === savedMode)) {
        modeSel.value = savedMode;
      }
      modeSel.addEventListener('change', () => {
        if (modeSel.value) localStorage.setItem(CEO_MODE_KEY, modeSel.value);
      });
    }
    try {
      const r = await fetch('/api/operator/status');
      const d = await r.json();
      if (!d.success) return;
      ceoEngines = d.engines || [];
      const avail = ceoEngines.filter(e => e.available !== false);
      const list = avail.length ? avail : ceoEngines;
      sel.innerHTML = list.map(e =>
        `<option value="${cEsc(e.key)}">${cEsc(e.label || e.name || e.key)}${e.available === false ? ' (未配置)' : ''}</option>`
      ).join('');
      const savedKey = (localStorage.getItem(CEO_ENGINE_KEY) || '').trim();
      const savedMatch = savedKey && list.find(e => e.key === savedKey);
      const pref = savedMatch || avail.find(e => e.key === 'agy_cli') || list[0];
      if (pref) sel.value = pref.key;
    } catch (_) {}
  }

  const ACTIVE_SID_KEY = 'uni_ceo_active_sid_v1';

  async function loadCeoSessions(autoSelect = true) {
    try {
      const r = await fetch('/api/operator/sessions');
      const d = await r.json();
      if (!d.success) return;
      ceoSessions = d.items || [];
      renderSessionList();
      if (autoSelect && !ceoCurrentSid && ceoSessions.length) {
        let savedSid = '';
        try { savedSid = localStorage.getItem(ACTIVE_SID_KEY) || ''; } catch (_) {}
        const targetSid = (savedSid && ceoSessions.some(s => s.id === savedSid))
          ? savedSid
          : ceoSessions[0].id;
        await window.ceoSelectSession(targetSid);
      } else if (!ceoSessions.length) {
        renderMessages([]);
      }
    } catch (_) {}
  }

  window.toggleCeoSessDropdown = function (ev) {
    if (ev) { ev.preventDefault(); ev.stopPropagation(); }
    const dd = document.getElementById('ceoSessDropdown');
    if (dd) dd.classList.toggle('open');
  };

  window.toggleCeoPaneCollapse = function (forceCollapse) {
    const layout = document.getElementById('ccSplitLayout') || document.querySelector('.cc-split-layout');
    if (!layout) return;
    const nextCollapsed = typeof forceCollapse === 'boolean'
      ? forceCollapse
      : !layout.classList.contains('ceo-collapsed');
    layout.classList.toggle('ceo-collapsed', nextCollapsed);
    if (nextCollapsed) {
      document.getElementById('ceoSessDropdown')?.classList.remove('open');
    }
    try { localStorage.setItem('uni_ceo_pane_collapsed', nextCollapsed ? '1' : '0'); } catch (_) {}
  };

  function initCeoPaneResizer() {
    const pane = document.getElementById('ccCeoPane');
    const bar = document.getElementById('ccSplitResizer');
    if (!pane || !bar) return;
    try {
      if (localStorage.getItem('uni_ceo_pane_collapsed') === '1') {
        window.toggleCeoPaneCollapse(true);
      }
    } catch (_) {}
    const getMaxW = () => Math.max(320, Math.floor(window.innerWidth * 0.8));
    const applyWidth = (w) => {
      const clamped = Math.max(300, Math.min(getMaxW(), w));
      pane.style.width = clamped + 'px';
      return clamped;
    };
    try {
      const saved = parseInt(localStorage.getItem('uni_ceo_pane_width') || '', 10);
      if (saved >= 300) applyWidth(saved);
    } catch (_) {}
    window.addEventListener('resize', () => {
      if (pane.style.width) applyWidth(parseInt(pane.style.width, 10) || pane.offsetWidth);
    });
    let dragging = false, startX = 0, startW = 0;
    bar.addEventListener('mousedown', (e) => {
      dragging = true;
      startX = e.clientX;
      startW = pane.offsetWidth;
      bar.classList.add('dragging');
      document.body.style.cursor = 'col-resize';
      document.body.style.userSelect = 'none';
      e.preventDefault();
    });
    document.addEventListener('mousemove', (e) => {
      if (!dragging) return;
      applyWidth(startW + (e.clientX - startX));
    });
    document.addEventListener('mouseup', () => {
      if (!dragging) return;
      dragging = false;
      bar.classList.remove('dragging');
      document.body.style.cursor = '';
      document.body.style.userSelect = '';
      try { localStorage.setItem('uni_ceo_pane_width', String(pane.offsetWidth)); } catch (_) {}
    });
    document.addEventListener('click', (e) => {
      if (!e.target.closest('.ceo-head-actions')) {
        document.getElementById('ceoSessDropdown')?.classList.remove('open');
      }
    });
  }

  window.initCeoChat = async function () {
    if (ceoInited) return;
    ceoInited = true;
    initCeoPaneResizer();
    const inp = document.getElementById('ceoChatInput');
    if (inp) {
      const HIST_KEY = 'uni_ceo_input_history_v1';
      let ceoHistIdx = -1;
      let ceoHistDraft = '';

      function getSentHistoryList() {
        let saved = [];
        try {
          const raw = JSON.parse(localStorage.getItem(HIST_KEY) || '[]');
          if (Array.isArray(raw)) saved = raw.filter(x => typeof x === 'string' && x.trim());
        } catch (_) {}
        const fromMsgs = (ceoCurrentMessages || [])
          .filter(m => m && m.role === 'user' && m.content && String(m.content).trim())
          .map(m => String(m.content).trim());
        // 合并去重（最新的在数组末尾）
        const merged = [];
        for (const t of [...saved, ...fromMsgs]) {
          const i = merged.indexOf(t);
          if (i >= 0) merged.splice(i, 1);
          merged.push(t);
        }
        return merged.slice(-50);
      }

      window._pushCeoInputHistory = function (text) {
        const clean = String(text || '').trim();
        if (!clean) return;
        const list = getSentHistoryList();
        const i = list.indexOf(clean);
        if (i >= 0) list.splice(i, 1);
        list.push(clean);
        try { localStorage.setItem(HIST_KEY, JSON.stringify(list.slice(-50))); } catch (_) {}
        ceoHistIdx = -1;
        ceoHistDraft = '';
      };

      try { const saved = localStorage.getItem(DRAFT_KEY); if (saved) inp.value = saved; } catch (_) {}
      autoResizeInput();
      inp.addEventListener('input', () => {
        ceoHistIdx = -1;
        try { localStorage.setItem(DRAFT_KEY, inp.value); } catch (_) {}
        autoResizeInput();
      });
      inp.addEventListener('keydown', (e) => {
        if (e.isComposing) return;
        // ↑ / ↓ 方向键调出之前发送过的消息（仅在光标位于首行/末行时触发，不干扰多行编辑）
        if ((e.key === 'ArrowUp' || e.key === 'ArrowDown') && !e.shiftKey && !e.ctrlKey && !e.metaKey && !e.altKey) {
          const s = inp.selectionStart ?? 0;
          const en = inp.selectionEnd ?? 0;
          if (s === en) {
            const hist = getSentHistoryList();
            if (e.key === 'ArrowUp' && !inp.value.slice(0, s).includes('\n') && hist.length) {
              e.preventDefault();
              if (ceoHistIdx === -1) {
                ceoHistDraft = inp.value;
                ceoHistIdx = hist.length - 1;
              } else if (ceoHistIdx > 0) {
                ceoHistIdx -= 1;
              }
              inp.value = hist[ceoHistIdx];
              autoResizeInput();
              inp.selectionStart = inp.selectionEnd = inp.value.length;
              return;
            }
            if (e.key === 'ArrowDown' && ceoHistIdx >= 0 && !inp.value.slice(en).includes('\n')) {
              e.preventDefault();
              if (ceoHistIdx < hist.length - 1) {
                ceoHistIdx += 1;
                inp.value = hist[ceoHistIdx];
              } else {
                ceoHistIdx = -1;
                inp.value = ceoHistDraft;
              }
              autoResizeInput();
              inp.selectionStart = inp.selectionEnd = inp.value.length;
              return;
            }
          }
        }
        if (e.key !== 'Enter') return;
        if (e.ctrlKey || e.metaKey) {
          e.preventDefault();
          const start = inp.selectionStart ?? inp.value.length;
          const end = inp.selectionEnd ?? inp.value.length;
          inp.value = inp.value.slice(0, start) + '\n' + inp.value.slice(end);
          inp.selectionStart = inp.selectionEnd = start + 1;
          try { localStorage.setItem(DRAFT_KEY, inp.value); } catch (_) {}
          autoResizeInput();
          return;
        }
        if (!e.shiftKey) {
          e.preventDefault();
          window.ceoSendMessage();
        }
      });
      inp.addEventListener('paste', (e) => {
        const items = e.clipboardData && e.clipboardData.items;
        if (!items) return;
        const imgFiles = [];
        for (const it of items) {
          if (it.kind === 'file' && it.type && it.type.startsWith('image/')) {
            const f = it.getAsFile();
            if (f) imgFiles.push(f);
          }
        }
        if (imgFiles.length) {
          e.preventDefault();
          uploadCeoImageFiles(imgFiles);
        }
      });
    }
    const fileInp = document.getElementById('ceoImgFileInput');
    if (fileInp) {
      fileInp.addEventListener('change', (e) => {
        if (e.target.files && e.target.files.length) {
          uploadCeoImageFiles(e.target.files);
          e.target.value = '';
        }
      });
    }
    const capBox = document.getElementById('ceoCapsuleBox');
    if (capBox) {
      capBox.addEventListener('dragover', (e) => {
        e.preventDefault();
        capBox.classList.add('drag-over');
      });
      capBox.addEventListener('dragleave', () => capBox.classList.remove('drag-over'));
      capBox.addEventListener('drop', (e) => {
        e.preventDefault();
        capBox.classList.remove('drag-over');
        if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) {
          uploadCeoImageFiles(e.dataTransfer.files);
        }
      });
    }
    await Promise.all([loadCeoEngines(), loadCeoSessions(true)]);
  };

  window.ceoNewSession = async function () {
    const engineKey = document.getElementById('ceoEngineSel')?.value || 'agy_cli';
    const mode = document.getElementById('ceoModeSel')?.value || 'safe';
    const r = await fetch('/api/operator/sessions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title: '新指挥对话', engine_key: engineKey, mode }),
    });
    const d = await r.json();
    if (d.success && d.session) {
      ceoCurrentSid = d.session.id;
      try { localStorage.setItem(ACTIVE_SID_KEY, ceoCurrentSid); } catch (_) {}
      await loadCeoSessions(false);
      renderMessages([]);
      document.getElementById('ceoChatInput')?.focus();
    }
  };

  window.ceoSelectSession = async function (sid) {
    ceoCurrentSid = sid;
    try { localStorage.setItem(ACTIVE_SID_KEY, sid); } catch (_) {}
    renderSessionList();
    document.getElementById('ceoSessDropdown')?.classList.remove('open');
    try {
      const r = await fetch(`/api/operator/sessions/${encodeURIComponent(sid)}`, { cache: 'no-store' });
      const d = await r.json();
      if (d.success && d.session) {
        renderMessages(d.session.messages || []);
        if (d.active_job && d.active_job.running && !ceoStreaming) {
          attachCeoRunningStream(sid, d.active_job.started_at);
        }
      }
    } catch (_) {}
  };

  async function attachCeoRunningStream(sid, startedAtEpoch) {
    const box = document.getElementById('ceoChatMessages');
    if (!box) return;
    const liveId = 'ceoLive_resume_' + Date.now();
    box.insertAdjacentHTML('beforeend', `
      <div class="ceo-msg assistant" id="${liveId}">
        <div class="ceo-ai-row">
          <div class="ceo-ai-avatar spinning">${SPARK_SVG}</div>
          <div class="ceo-ai-body">
            <div class="ceo-thinking-bar">
              <span class="ceo-thinking-label">后台持续执行中</span>
              <span class="ceo-thinking-timer">0.0s</span>
            </div>
            <div class="ceo-live-tools"></div>
            <div class="ceo-md"></div>
            <div class="ceo-live-cards"></div>
          </div>
        </div>
      </div>`);
    box.scrollTop = box.scrollHeight;

    ceoStreaming = true;
    ceoManualStopped = false;
    ceoAbortCtrl = new AbortController();
    document.getElementById('ceoSendBtn').style.display = 'none';
    document.getElementById('ceoStopBtn').style.display = 'inline-flex';
    const qAddBtn = document.getElementById('ceoQueueAddBtn');
    if (qAddBtn) qAddBtn.style.display = 'inline-flex';
    renderQueue();

    const baseMs = startedAtEpoch ? (Date.now() - startedAtEpoch * 1000) : 0;
    const tStart = performance.now() - Math.max(0, baseMs);
    const liveEl = document.getElementById(liveId);
    const avatarEl = liveEl?.querySelector('.ceo-ai-avatar');
    const thinkBar = liveEl?.querySelector('.ceo-thinking-bar');
    const thinkLbl = liveEl?.querySelector('.ceo-thinking-label');
    const thinkTimer = liveEl?.querySelector('.ceo-thinking-timer');
    const toolsEl = liveEl?.querySelector('.ceo-live-tools');
    const mdEl = liveEl?.querySelector('.ceo-md');
    const cardsEl = liveEl?.querySelector('.ceo-live-cards');

    let timerId = setInterval(() => {
      if (thinkTimer) thinkTimer.textContent = ((performance.now() - tStart) / 1000).toFixed(1) + 's';
    }, 100);

    const finishThink = (labelText) => {
      if (timerId) { clearInterval(timerId); timerId = null; }
      avatarEl?.classList.remove('spinning');
      if (thinkBar) {
        thinkBar.classList.add('done');
        const elapsed = ((performance.now() - tStart) / 1000).toFixed(1);
        thinkBar.innerHTML = `<span>${cEsc(labelText || '已思考')}</span><span class="ceo-thinking-timer">${elapsed}s</span>`;
      }
    };

    let accText = '';
    const liveToolEvents = [];
    try {
      const resp = await fetch(`/api/operator/sessions/${encodeURIComponent(sid)}/stream?after=0`, {
        signal: ceoAbortCtrl.signal,
      });
      const reader = resp.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let buf = '';
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const parts = buf.split('\n\n');
        buf = parts.pop() || '';
        for (const chunk of parts) {
          const line = chunk.trim();
          if (!line.startsWith('data:')) continue;
          let ev = null;
          try { ev = JSON.parse(line.slice(5).trim()); } catch (_) { continue; }
          if (!ev || ev.type === 'ping') continue;
          if (ev.type === 'delta' || ev.type === 'text') {
            accText += ev.content || ev.text || '';
            if (thinkLbl && accText.length < 40) thinkLbl.textContent = '正在回复';
            if (mdEl) mdEl.innerHTML = renderMd(accText);
            box.scrollTop = box.scrollHeight;
          } else if (ev.type === 'tool_call') {
            if (thinkLbl) thinkLbl.textContent = `正在调用 ${ev.tool || ev.name || '工具'}`;
          } else if (ev.type === 'tool_result') {
            liveToolEvents.push(ev);
            if (thinkLbl) thinkLbl.textContent = '正在整理结果';
            if (toolsEl) toolsEl.innerHTML = renderToolEventsHtml(liveToolEvents);
            const cards = extractApprovalCards(liveToolEvents);
            if (cardsEl && cards.length) cardsEl.innerHTML = renderApprovalCardsHtml(cards);
            box.scrollTop = box.scrollHeight;
          } else if (ev.type === 'error') {
            finishThink('执行中断');
            accText += `\n\n**执行异常**：${ev.message || ev.error || '未知错误'}`;
            if (mdEl) mdEl.innerHTML = renderMd(accText);
          } else if (ev.type === 'done') {
            finishThink(liveToolEvents.length ? `已思考 · 调用 ${liveToolEvents.length} 次工具` : '已思考');
          }
        }
      }
      finishThink(liveToolEvents.length ? `已思考 · 调用 ${liveToolEvents.length} 次工具` : '已思考');
      await loadCeoSessions(false);
      if (ceoCurrentSid === sid) {
        const rr = await fetch(`/api/operator/sessions/${encodeURIComponent(sid)}`, { cache: 'no-store' });
        const dd = await rr.json();
        if (dd.success && dd.session) renderMessages(dd.session.messages || []);
      }
      if (typeof loadCases === 'function') loadCases();
    } catch (e) {
      finishThink(e.name === 'AbortError' ? '已停止' : '连接中断（后台继续运行）');
    } finally {
      if (timerId) clearInterval(timerId);
      ceoStreaming = false;
      ceoAbortCtrl = null;
      document.getElementById('ceoSendBtn').style.display = 'inline-flex';
      document.getElementById('ceoStopBtn').style.display = 'none';
      const qAddBtn2 = document.getElementById('ceoQueueAddBtn');
      if (qAddBtn2) qAddBtn2.style.display = 'none';
      autoResizeInput();
      renderQueue();
    }
  }

  window.ceoDeleteSession = async function (sid) {
    if (!confirm('确认删除该历史会话？')) return;
    await fetch(`/api/operator/sessions/${encodeURIComponent(sid)}`, { method: 'DELETE' });
    if (ceoCurrentSid === sid) {
      ceoCurrentSid = '';
      try { localStorage.removeItem(ACTIVE_SID_KEY); } catch (_) {}
      renderMessages([]);
    }
    await loadCeoSessions(true);
  };

  window.ceoAppendAssistantReport = function (mdText) {
    const content = String(mdText || '').trim();
    if (!content) return;
    ceoCurrentMessages = Array.isArray(ceoCurrentMessages) ? ceoCurrentMessages.slice() : [];
    ceoCurrentMessages.push({
      role: 'assistant',
      content,
      ts: new Date().toLocaleTimeString('zh-CN', { hour12: false }),
    });
    renderMessages(ceoCurrentMessages);
    const box = document.getElementById('ceoChatMessages');
    if (box) box.scrollTop = box.scrollHeight;
  };

  window.ceoSendQuickPrompt = function (text) {
    const inp = document.getElementById('ceoChatInput');
    if (!inp) return;
    inp.value = text;
    autoResizeInput();
    window.ceoSendMessage();
  };

  window.ceoEditUserMsg = function (idx) {
    const m = ceoCurrentMessages[idx];
    const inp = document.getElementById('ceoChatInput');
    if (!m || !inp) return;
    inp.value = m.content || '';
    autoResizeInput();
    inp.focus();
  };

  window.ceoCopyMsg = function (idx) {
    const m = ceoCurrentMessages[idx];
    if (!m) return;
    copyPlainText(m.content || '', '已复制消息内容');
  };

  window.ceoRegenerate = function (idx) {
    if (ceoStreaming) return;
    for (let i = idx - 1; i >= 0; i--) {
      if (ceoCurrentMessages[i] && ceoCurrentMessages[i].role === 'user') {
        const inp = document.getElementById('ceoChatInput');
        if (inp) {
          inp.value = ceoCurrentMessages[i].content || '';
          autoResizeInput();
          window.ceoSendMessage();
        }
        return;
      }
    }
  };

  window.ceoStopStream = async function () {
    ceoManualStopped = true;
    if (ceoAbortCtrl) ceoAbortCtrl.abort();
    if (ceoCurrentSid) {
      try {
        await fetch('/api/operator/stop', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ session_id: ceoCurrentSid }),
        });
      } catch (_) {}
    }
  };

  window.ceoSendMessage = async function () {
    const inp = document.getElementById('ceoChatInput');
    const rawText = (inp?.value || '').trim();
    const imagesToSend = ceoPendingImages.slice();
    if (!rawText && !imagesToSend.length) return;

    const displayText = rawText || '请查看并分析这些附件内容。';
    const sendText = (ceoCtxCase && ceoCtxEnabled && !displayText.includes(ceoCtxCase.case_id))
      ? `[指定跟单上下文: ${ceoCtxCase.case_id} | 客户: ${ceoCtxCase.cli_name || '未关联'} | 标题: ${ceoCtxCase.title || ''} — 请围绕此跟单聊天和做事，若涉及需要落地执行的任务请调用 case_propose_task 弹出正式分派询问框]\n${displayText}`
      : displayText;

    if (rawText && typeof window._pushCeoInputHistory === 'function') {
      window._pushCeoInputHistory(rawText);
    }
    inp.value = '';
    ceoPendingImages = [];
    renderPendingImages();
    try { localStorage.removeItem(DRAFT_KEY); } catch (_) {}
    autoResizeInput();

    // 若 AI CEO 正在输出，则自动加入待发送队列，支持持续输入连发
    if (ceoStreaming) {
      ceoMessageQueue.push({
        id: 'q_' + Date.now() + '_' + Math.random().toString(36).slice(2, 6),
        rawText: imagesToSend.length ? `[${imagesToSend.length}个附件] ${displayText}` : displayText,
        sendText,
        images: imagesToSend,
      });
      renderQueue();
      return;
    }

    await runCeoTurn(displayText, sendText, imagesToSend);
  };

  async function runCeoTurn(rawText, sendText, images = []) {
    if (!ceoCurrentSid) await window.ceoNewSession();
    if (!ceoCurrentSid) return;

    const box = document.getElementById('ceoChatMessages');
    if (box.querySelector('.ceo-welcome')) box.innerHTML = '';

    box.insertAdjacentHTML('beforeend', `
      <div class="ceo-msg user">
        <div class="ceo-user-wrap">
          <div class="ceo-bubble user">${renderUserImagesHtml(images)}${cEsc(rawText).replace(/\n/g, '<br>')}</div>
        </div>
      </div>`);

    const liveId = 'ceoLive_' + Date.now();
    box.insertAdjacentHTML('beforeend', `
      <div class="ceo-msg assistant" id="${liveId}">
        <div class="ceo-ai-row">
          <div class="ceo-ai-avatar spinning">${SPARK_SVG}</div>
          <div class="ceo-ai-body">
            <div class="ceo-thinking-bar">
              <span class="ceo-thinking-label">正在思考</span>
              <span class="ceo-thinking-timer">0.0s</span>
            </div>
            <div class="ceo-live-tools"></div>
            <div class="ceo-md"></div>
            <div class="ceo-live-cards"></div>
          </div>
        </div>
      </div>`);
    box.scrollTop = box.scrollHeight;

    ceoStreaming = true;
    ceoManualStopped = false;
    ceoAbortCtrl = new AbortController();
    document.getElementById('ceoSendBtn').style.display = 'none';
    document.getElementById('ceoStopBtn').style.display = 'inline-flex';
    const qAddBtn = document.getElementById('ceoQueueAddBtn');
    if (qAddBtn) qAddBtn.style.display = 'inline-flex';
    renderQueue();

    const tStart = performance.now();
    const liveEl = document.getElementById(liveId);
    const avatarEl = liveEl?.querySelector('.ceo-ai-avatar');
    const thinkBar = liveEl?.querySelector('.ceo-thinking-bar');
    const thinkLbl = liveEl?.querySelector('.ceo-thinking-label');
    const thinkTimer = liveEl?.querySelector('.ceo-thinking-timer');
    const toolsEl = liveEl?.querySelector('.ceo-live-tools');
    const mdEl = liveEl?.querySelector('.ceo-md');
    const cardsEl = liveEl?.querySelector('.ceo-live-cards');

    let timerId = setInterval(() => {
      if (thinkTimer) thinkTimer.textContent = ((performance.now() - tStart) / 1000).toFixed(1) + 's';
    }, 100);

    const finishThink = (labelText) => {
      if (timerId) { clearInterval(timerId); timerId = null; }
      avatarEl?.classList.remove('spinning');
      if (thinkBar) {
        thinkBar.classList.add('done');
        const elapsed = ((performance.now() - tStart) / 1000).toFixed(1);
        thinkBar.innerHTML = `<span>${cEsc(labelText || '已思考')}</span><span class="ceo-thinking-timer">${elapsed}s</span>`;
      }
    };

    const engineKey = document.getElementById('ceoEngineSel')?.value || 'agy_cli';
    const mode = document.getElementById('ceoModeSel')?.value || 'safe';
    let accText = '';
    const liveToolEvents = [];

    try {
      const resp = await fetch('/api/operator/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: ceoCurrentSid, message: sendText, engine_key: engineKey, mode, images }),
        signal: ceoAbortCtrl.signal,
      });
      const reader = resp.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let buf = '';

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const parts = buf.split('\n\n');
        buf = parts.pop() || '';
        for (const chunk of parts) {
          const line = chunk.trim();
          if (!line.startsWith('data:')) continue;
          let ev = null;
          try { ev = JSON.parse(line.slice(5).trim()); } catch (_) { continue; }
          if (!ev) continue;
          if (ev.type === 'delta' || ev.type === 'text') {
            accText += ev.content || ev.text || '';
            if (thinkLbl && accText.length < 40) thinkLbl.textContent = '正在回复';
            if (mdEl) mdEl.innerHTML = renderMd(accText);
            box.scrollTop = box.scrollHeight;
          } else if (ev.type === 'tool_call') {
            if (thinkLbl) thinkLbl.textContent = `正在调用 ${ev.tool || ev.name || '工具'}`;
          } else if (ev.type === 'tool_result') {
            liveToolEvents.push(ev);
            if (thinkLbl) thinkLbl.textContent = '正在整理结果';
            if (toolsEl) toolsEl.innerHTML = renderToolEventsHtml(liveToolEvents);
            const cards = extractApprovalCards(liveToolEvents);
            if (cardsEl && cards.length) cardsEl.innerHTML = renderApprovalCardsHtml(cards);
            box.scrollTop = box.scrollHeight;
          } else if (ev.type === 'error') {
            finishThink('执行中断');
            accText += `\n\n**执行异常**：${ev.message || ev.error || '未知错误'}`;
            if (mdEl) mdEl.innerHTML = renderMd(accText);
          } else if (ev.type === 'done') {
            finishThink(liveToolEvents.length ? `已思考 · 调用 ${liveToolEvents.length} 次工具` : '已思考');
            if (!accText && ev.content) { accText = ev.content; if (mdEl) mdEl.innerHTML = renderMd(accText); }
          }
        }
      }
      finishThink(liveToolEvents.length ? `已思考 · 调用 ${liveToolEvents.length} 次工具` : '已思考');
      await loadCeoSessions(false);
      await window.ceoSelectSession(ceoCurrentSid);
      if (typeof loadCases === 'function') loadCases();
    } catch (e) {
      finishThink(e.name === 'AbortError' ? '已停止' : '请求异常');
      if (e.name !== 'AbortError' && mdEl) mdEl.innerHTML = renderMd('**请求异常**：' + e.message);
    } finally {
      if (timerId) clearInterval(timerId);
      ceoStreaming = false;
      ceoAbortCtrl = null;
      document.getElementById('ceoSendBtn').style.display = 'inline-flex';
      document.getElementById('ceoStopBtn').style.display = 'none';
      if (qAddBtn) qAddBtn.style.display = 'none';
      autoResizeInput();
      renderQueue();
      // 非手动中止且队列非空时，自动取出下一条消息继续发送
      if (!ceoManualStopped && ceoMessageQueue.length > 0) {
        setTimeout(() => window.ceoFlushQueue(), 220);
      }
    }
  }

  /* ==================== 会话内联审批动作 ==================== */
  window.ceoApproveCase = async function (caseId, btn) {
    btn.disabled = true;
    btn.textContent = '批准中...';
    const r = await fetch(`/api/case/${encodeURIComponent(caseId)}/approve`, { method: 'POST' });
    const d = await r.json();
    notify(d.message || (d.success ? '已批准立项' : '操作失败'), d.success ? 'success' : 'error');
    if (d.success) {
      btn.textContent = '已批准立项';
      if (typeof loadCases === 'function') loadCases();
    } else {
      btn.disabled = false;
      btn.textContent = '批准立项';
    }
  };

  window.ceoDeleteCase = async function (caseId, btn) {
    if (!confirm(`确定驳回并删除待转记录 ${caseId} 吗？`)) return;
    btn.disabled = true;
    const r = await fetch(`/api/case/${encodeURIComponent(caseId)}/delete`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}',
    });
    const d = await r.json();
    notify(d.message || '已删除', d.success ? 'success' : 'error');
    if (d.success) {
      btn.closest('.ceo-approve-card')?.remove();
      if (typeof loadCases === 'function') loadCases();
    } else btn.disabled = false;
  };

  function renderMissionResultHtml(caseId, taskId, d) {
    const delgs = Array.isArray(d.delegations) ? d.delegations : [];
    const reqs = Array.isArray(d.resource_requests) ? d.resource_requests : [];
    let html = '';
    if (delgs.length) {
      html += `<div class="ceo-delegation-list"><div class="ceo-delegation-title">角色分工处理记录（共调度 ${delgs.length} 个角色）</div>`
        + delgs.map((item, idx) => `
          <div class="ceo-delegation-item">
            <div class="ceo-delegation-head">
              <span class="cc-tag primary">${idx + 1}. ${cEsc(item.agent_name || item.agent_id)}</span>
              <span class="cc-tag ${item.success ? 'ok' : 'warn'}">${item.success ? '已完成' : '异常'}</span>
              <span class="cc-mono-id">MCP: ${cEsc((item.mcps || []).join(', ') || '无')}</span>
            </div>
            <div class="ceo-delegation-body">${cEsc((item.summary || item.detail || '').slice(0, 320))}</div>
          </div>`).join('')
        + `</div>`;
    }
    if (reqs.length) {
      html += `<div class="ceo-res-req"><div class="ceo-res-req-title">AI CEO 向董事长提交的资源 / MCP 权限申请</div>`
        + reqs.map(r => `<div style="margin-top:4px;">· <strong>${cEsc(r.target_role || '团队配置')}</strong>：${cEsc(r.reason || '')}${r.missing_mcps && r.missing_mcps.length ? `（需开通 MCP：<span class="cc-mono-id">${cEsc(r.missing_mcps.join(', '))}</span>）` : ''}</div>`).join('')
        + `<div style="margin-top:6px;"><button type="button" class="cc-btn sm primary" onclick="if(typeof switchTab==='function')switchTab('agents')">前往「AI 员工管理」增配/授权</button></div></div>`;
    }
    html += `<div class="ceo-md" style="margin-top:0.5rem;">${renderMd(d.detail || d.summary || '已完成执行')}</div>`;
    const tid = d.task_id || taskId || '';
    if (tid) {
      html += `
        <div class="ceo-approve-actions" style="margin-top:0.6rem;padding-top:0.5rem;border-top:1px dashed var(--border);">
          <button type="button" class="cc-btn sm success" onclick="ceoAcceptTask('${cEsc(caseId)}', '${cEsc(tid)}', this)">验收通过</button>
          <button type="button" class="cc-btn sm danger" onclick="ceoRejectTask('${cEsc(caseId)}', '${cEsc(tid)}', this)">打回重做</button>
          <button type="button" class="cc-btn sm" onclick="ceoJumpCase('${cEsc(caseId)}')">打开跟单详情</button>
        </div>`;
    }
    return html;
  }

  window.ceoApproveRunTask = async function (caseId, taskId, btn) {
    const card = btn.closest('.ceo-approve-card');
    const resEl = card?.querySelector('.ceo-approve-res');
    btn.disabled = true;
    btn.textContent = 'AI CEO 正在拆解并调度角色执行...';
    if (resEl) {
      resEl.style.display = 'block';
      resEl.innerHTML = `<div style="color:var(--text-muted);font-size:0.78rem;">AI CEO 已接单，正在自主拆解任务并调度下属角色执行，请稍候...</div>`;
    }
    try {
      const r = await fetch(`/api/case/${encodeURIComponent(caseId)}/task/approve-run`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ task_id: taskId }),
      });
      const d = await r.json();
      if (d.success) {
        btn.textContent = '已分派完成（待验收）';
        notify('AI CEO 已统筹完成，请按验收方法核对');
        if (resEl) {
          resEl.style.display = 'block';
          resEl.innerHTML = renderMissionResultHtml(caseId, taskId, d);
        }
        if (typeof loadCases === 'function') loadCases();
      } else {
        notify(d.message || '执行失败', 'error');
        if (resEl) resEl.innerHTML = `<div style="color:#dc2626;">执行失败：${cEsc(d.message || '未知错误')}</div>`;
        btn.disabled = false;
        btn.textContent = '重试分派给 CEO 执行';
      }
    } catch (e) {
      notify('执行异常: ' + e.message, 'error');
      btn.disabled = false;
      btn.textContent = '是，正式分派给 CEO 执行';
    }
  };

  window.ceoAcceptTask = async function (caseId, taskId, btn) {
    btn.disabled = true;
    btn.textContent = '验收中...';
    const r = await fetch(`/api/case/${encodeURIComponent(caseId)}/task/accept`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ task_id: taskId }),
    });
    const d = await r.json();
    notify(d.message || (d.success ? '已验收通过' : '验收失败'), d.success ? 'success' : 'error');
    if (d.success) {
      btn.textContent = '已验收通过';
      if (typeof loadCases === 'function') loadCases();
    } else {
      btn.disabled = false;
      btn.textContent = '验收通过';
    }
  };

  window.ceoRejectTask = async function (caseId, taskId, btn) {
    const reason = prompt('请输入打回重做要求（AI CEO 将据此重新调度修正）：', '');
    if (!reason || !reason.trim()) return;
    const card = btn.closest('.ceo-approve-card');
    const resEl = card?.querySelector('.ceo-approve-res');
    btn.disabled = true;
    btn.textContent = 'CEO 重做中...';
    const r = await fetch(`/api/case/${encodeURIComponent(caseId)}/task/reject`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ task_id: taskId, reason: reason.trim() }),
    });
    const d = await r.json();
    if (d.success) {
      notify('AI CEO 已按整改意见重新完成，请再次验收');
      if (resEl) resEl.innerHTML = renderMissionResultHtml(caseId, taskId, d);
      if (typeof loadCases === 'function') loadCases();
    } else {
      notify(d.message || '打回重做失败', 'error');
      btn.disabled = false;
      btn.textContent = '打回重做';
    }
  };

  window.ceoCancelTask = async function (caseId, taskId, btn) {
    const reason = prompt('输入驳回原因（可选）：', '');
    if (reason === null) return;
    btn.disabled = true;
    const r = await fetch(`/api/case/${encodeURIComponent(caseId)}/task/cancel`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ task_id: taskId, reason }),
    });
    const d = await r.json();
    notify(d.message || '已驳回取消', d.success ? 'success' : 'error');
    if (d.success) {
      btn.textContent = '已驳回取消';
      if (typeof loadCases === 'function') loadCases();
    } else btn.disabled = false;
  };

  window.ceoJumpCase = async function (caseId) {
    const r = await fetch(`/api/case/${encodeURIComponent(caseId)}`);
    const d = await r.json();
    if (!d.success || !d.case) { notify('未找到该跟单', 'error'); return; }
    const tab = d.case.status === 'pending_review' ? 'pending' : (d.case.status === 'closed' ? 'archived' : 'work');
    if (typeof switchMainTab === 'function') {
      switchMainTab(tab);
      setTimeout(() => { if (typeof selectCase === 'function') selectCase(caseId); }, 180);
    }
  };
})();
