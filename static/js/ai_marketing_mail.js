/* 老客户 AI 个性化营销邮件（单轮 MVP：固定骨架 + AI微槽位 + 5封试跑 + 6道自动质检分流） */
(function () {
  let _inited = false;
  let _presets = {};
  let _models = [];
  let _accounts = [];
  let _selectedAccountIds = [];
  let _samples = [];
  let _activeSampleIdx = 0;
  let _currentTaskId = '';
  let _pollTimer = null;
  let _currentItemsFilter = 'warning';
  let _lastStats = { total: 0, approved: 0, warning: 0, skipped: 0, sent: 0, failed: 0 };

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function showToast(msg, isErr) {
    const el = document.getElementById('aimStatusBanner');
    if (!el) return;
    el.textContent = msg;
    el.style.display = 'block';
    el.style.background = isErr ? 'rgba(239,68,68,0.12)' : 'rgba(16,185,129,0.12)';
    el.style.color = isErr ? '#DC2626' : '#059669';
    el.style.borderColor = isErr ? 'rgba(239,68,68,0.35)' : 'rgba(16,185,129,0.35)';
  }

  window.initAiMarketingTab = async function () {
    if (_inited) {
      loadAimAudience();
      return;
    }
    _inited = true;
    await Promise.all([loadAimPresets(), loadAimAccounts()]);
    await loadAimAudience();
  };

  async function loadAimPresets() {
    try {
      const res = await fetch('/api/marketing-mail/presets');
      const data = await res.json();
      if (!data.success) return;
      _presets = data.skeletons || {};
      _models = data.models || [];

      const modelSel = document.getElementById('aimModelSel');
      if (modelSel) {
        modelSel.innerHTML = '<option value="">默认已启用模型</option>' + _models.map(m => {
          const tag = m.model ? ` · ${m.model}` : '';
          return `<option value="${esc(m.id)}">${esc(m.name)}${esc(tag)}</option>`;
        }).join('');
        // 优先默认选中非 AGY 的高速 API 模型（如 Kimi / DeepSeek），方便批量并发
        const fastApi = _models.find(m => m.provider !== 'agy');
        if (fastApi) modelSel.value = fastApi.id;
      }

      const sigHint = document.getElementById('aimSigStatusHint');
      if (sigHint) {
        sigHint.textContent = data.has_signature
          ? '已检测到邮件设置中的 HTML 签名，发送时自动附加'
          : '提示：尚未在邮件设置中配置签名，可随时前往补充';
      }
      applyAimStrategyPreset('old_reactivate');
    } catch (e) {
      console.error('加载 AI 营销预设失败:', e);
    }
  }

  async function loadAimAccounts() {
    try {
      const res = await fetch('/api/mail/accounts');
      const data = await res.json();
      _accounts = data.accounts || [];
      if (_accounts.length && !_selectedAccountIds.length) {
        _selectedAccountIds = [_accounts[0].account_id];
      }
      renderAimAccounts();
    } catch (e) {
      console.error('加载发件账号失败:', e);
    }
  }

  function renderAimAccounts() {
    const box = document.getElementById('aimAccountsBox');
    if (!box) return;
    if (!_accounts.length) {
      box.innerHTML = '<span style="font-size:12px;color:var(--text-muted);">暂无发件账号，请先在邮件设置添加</span>';
      return;
    }
    box.innerHTML = _accounts.map(acc => {
      const checked = _selectedAccountIds.includes(acc.account_id);
      const label = acc.account_name ? `${acc.account_name} (${acc.email})` : acc.email;
      return `
        <label class="aim-acc-chip ${checked ? 'active' : ''}" onclick="toggleAimAccount('${esc(acc.account_id)}', event)">
          <input type="checkbox" ${checked ? 'checked' : ''} style="pointer-events:none;">
          <span>${esc(label)}</span>
        </label>
      `;
    }).join('');
  }

  window.toggleAimAccount = function (accountId, ev) {
    if (ev) ev.preventDefault();
    const idx = _selectedAccountIds.indexOf(accountId);
    if (idx >= 0) _selectedAccountIds.splice(idx, 1);
    else _selectedAccountIds.push(accountId);
    renderAimAccounts();
  };

  window.applyAimStrategyPreset = function (strategyKey) {
    const sel = document.getElementById('aimStrategySel');
    if (sel && sel.value !== strategyKey) sel.value = strategyKey;
    const p = _presets[strategyKey];
    if (!p) return;
    const subjEl = document.getElementById('aimSubjectTpl');
    const bodyEl = document.getElementById('aimBodyTpl');
    if (subjEl) subjEl.value = p.subject_tpl || '';
    if (bodyEl) bodyEl.value = p.body_tpl || '';
  };

  window.insertAimSlot = function (token) {
    const el = document.getElementById('aimBodyTpl');
    if (!el) return;
    const start = el.selectionStart || 0;
    const end = el.selectionEnd || 0;
    el.value = el.value.slice(0, start) + token + el.value.slice(end);
    el.focus();
    el.setSelectionRange(start + token.length, start + token.length);
  };

  window.loadAimAudience = async function () {
    const region = (document.getElementById('aimRegionSel')?.value || '').trim();
    const hasProfile = document.getElementById('aimOnlyProfile')?.checked ? 1 : 0;
    const hasHistory = document.getElementById('aimOnlyHistory')?.checked ? 1 : 0;
    const kw = (document.getElementById('aimSearchKw')?.value || '').trim();
    const statsEl = document.getElementById('aimAudienceStats');
    if (statsEl) statsEl.textContent = '正在统计符合条件的老客户...';

    try {
      const qs = new URLSearchParams({
        region,
        has_profile_only: String(hasProfile),
        has_history_only: String(hasHistory),
        search_kw: kw,
      });
      const res = await fetch('/api/marketing-mail/audience?' + qs.toString());
      const data = await res.json();
      if (!data.success) return;

      const regSel = document.getElementById('aimRegionSel');
      if (regSel && regSel.options.length <= 1 && Array.isArray(data.regions)) {
        regSel.innerHTML = '<option value="">全部地区</option>' + data.regions.map(r =>
          `<option value="${esc(r)}">${esc(r)}</option>`
        ).join('');
      }
      if (statsEl) {
        statsEl.innerHTML = `
          命中 <strong>${data.total}</strong> 个老客户邮箱
          <span class="aim-stat-pill">有客户档案 ${data.profile_count}</span>
          <span class="aim-stat-pill">有历史报价/订单 ${data.history_count}</span>
        `;
      }
    } catch (e) {
      if (statsEl) statsEl.textContent = '加载老客户统计失败';
    }
  };

  function collectAimPayload() {
    return {
      task_name: (document.getElementById('aimTaskName')?.value || '').trim(),
      account_ids: _selectedAccountIds.slice(),
      region: (document.getElementById('aimRegionSel')?.value || '').trim(),
      has_profile_only: Boolean(document.getElementById('aimOnlyProfile')?.checked),
      has_history_only: Boolean(document.getElementById('aimOnlyHistory')?.checked),
      search_kw: (document.getElementById('aimSearchKw')?.value || '').trim(),
      strategy: document.getElementById('aimStrategySel')?.value || 'old_reactivate',
      language_mode: document.getElementById('aimLangSel')?.value || 'auto',
      account_id: document.getElementById('aimModelSel')?.value || '',
      campaign_brief: (document.getElementById('aimBrief')?.value || '').trim(),
      subject_tpl: (document.getElementById('aimSubjectTpl')?.value || '').trim(),
      body_tpl: (document.getElementById('aimBodyTpl')?.value || '').trim(),
      fallback_hook_tpl: (document.getElementById('aimFallbackHook')?.value || '').trim(),
      append_signature: Boolean(document.getElementById('aimAppendSig')?.checked),
      interval_min: parseInt(document.getElementById('aimIntervalMin')?.value || '25', 10) || 25,
      interval_max: parseInt(document.getElementById('aimIntervalMax')?.value || '75', 10) || 75,
      skip_enabled: Boolean(document.getElementById('aimSkipEnabled')?.checked),
      skip_days: parseInt(document.getElementById('aimSkipDays')?.value || '7', 10) || 7,
      replied_skip_days: parseInt(document.getElementById('aimRepliedSkipDays')?.value || '14', 10) || 14,
      daily_limit_per_account: parseInt(document.getElementById('aimDailyLimit')?.value || '200', 10) || 200,
    };
  }

  // Step 2: 试跑 5 封样本
  window.runAimSamplePreview = async function () {
    const payload = collectAimPayload();
    if (!payload.subject_tpl || !payload.body_tpl) {
      alert('请先填写邮件主题骨架和正文骨架');
      return;
    }
    const btn = document.getElementById('aimSampleBtn');
    if (btn) { btn.disabled = true; btn.textContent = '正在生成 5 封样本...'; }
    showToast('正在抽取最多 5 位代表性老客户生成试跑样本（淡蓝高亮为 AI 填写的 1 句话）...', false);

    try {
      const res = await fetch('/api/marketing-mail/sample-preview', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!data.success) {
        showToast(data.message || '样本生成失败', true);
        return;
      }
      _samples = data.samples || [];
      _activeSampleIdx = 0;
      renderAimSamplesModal(data.total_matched || 0);
      showToast(`已生成 ${_samples.length} 封试跑样本，确认口吻满意后即可一键全量生成`, false);
    } catch (e) {
      showToast('试跑样本请求异常: ' + e.message, true);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = '① 先试跑 5 封样本'; }
    }
  };

  function renderAimSamplesModal(totalMatched) {
    const modal = document.getElementById('aimSampleModal');
    const titleEl = document.getElementById('aimSampleModalSub');
    if (titleEl) {
      titleEl.textContent = `当前共命中 ${totalMatched} 位老客户，以下为自动抽取的 ${_samples.length} 封样本；淡蓝高亮处为 AI 生成的 1 句定制开场，其余为锁死骨架`;
    }
    renderSampleListAndPreview();
    if (modal) modal.style.display = 'flex';
  }

  function renderSampleListAndPreview() {
    const listEl = document.getElementById('aimSampleList');
    const previewEl = document.getElementById('aimSamplePreviewPane');
    if (!listEl || !previewEl) return;

    listEl.innerHTML = _samples.map((s, idx) => {
      const qBadge = s.quality_status === 'pass'
        ? '<span class="aim-badge pass">质检通过</span>'
        : '<span class="aim-badge warn">预警</span>';
      const fbBadge = s.used_fallback ? '<span class="aim-badge muted">安全兜底</span>' : '';
      return `
        <div class="aim-sample-card ${idx === _activeSampleIdx ? 'active' : ''}" onclick="selectAimSample(${idx})">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
            <strong style="font-size:13px;color:var(--text-main);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(s.company_name || s.cli_id)}</strong>
            <span style="font-size:11px;color:var(--text-muted);">${esc(s.language.toUpperCase())}</span>
          </div>
          <div style="font-size:11px;color:var(--text-muted);margin:3px 0;">${esc(s.email)}</div>
          <div style="display:flex;gap:4px;flex-wrap:wrap;margin-top:4px;">
            ${qBadge}${fbBadge}
            ${(s.source_badges || []).map(b => `<span class="aim-badge info">${esc(b)}</span>`).join('')}
          </div>
        </div>
      `;
    }).join('');

    const cur = _samples[_activeSampleIdx];
    if (!cur) {
      previewEl.innerHTML = '<div style="padding:2rem;text-align:center;color:var(--text-muted);">暂无样本</div>';
      return;
    }
    const warnHtml = (cur.quality_warnings || []).length
      ? `<div style="margin-bottom:10px;padding:8px 10px;border-radius:8px;background:rgba(245,158,11,0.12);border:1px solid rgba(245,158,11,0.35);color:#b45309;font-size:12px;">
           <strong>质检提示：</strong>${cur.quality_warnings.map(esc).join('；')}
         </div>`
      : '';
    previewEl.innerHTML = `
      <div style="margin-bottom:10px;padding-bottom:8px;border-bottom:1px solid var(--border);font-size:12.5px;line-height:1.6;">
        <div><strong>收件人：</strong>${esc(cur.company_name)} &lt;${esc(cur.email)}&gt;（${esc(cur.region || '未知地区')} / ${esc(cur.language.toUpperCase())}）</div>
        <div><strong>主题：</strong>${esc(cur.subject)}</div>
        <div style="color:var(--text-muted);font-size:12px;"><strong>资料依据：</strong>${esc(cur.context_summary)} · <strong>引擎：</strong>${esc(cur.ai_model)}</div>
      </div>
      ${warnHtml}
      <div style="background:#ffffff;color:#111827;padding:14px 16px;border-radius:8px;border:1px solid var(--border);max-height:46vh;overflow-y:auto;">
        ${cur.body_html}
      </div>
    `;
  }

  window.selectAimSample = function (idx) {
    _activeSampleIdx = idx;
    renderSampleListAndPreview();
  };

  window.closeAimSampleModal = function () {
    const modal = document.getElementById('aimSampleModal');
    if (modal) modal.style.display = 'none';
  };

  // Step 3: 全量并发生成 + 自动质检分流
  window.startAimBatchGenerate = async function () {
    const payload = collectAimPayload();
    if (!payload.account_ids.length) {
      alert('请至少选择一个发件人账号');
      return;
    }
    if (!payload.subject_tpl || !payload.body_tpl) {
      alert('请先填写邮件主题骨架和正文骨架');
      return;
    }
    closeAimSampleModal();
    showToast('已启动后台批量生成与 6 道自动质检，请稍候...', false);

    try {
      const res = await fetch('/api/marketing-mail/generate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!data.success) {
        showToast(data.message || '启动批量生成失败', true);
        return;
      }
      _currentTaskId = data.task_id;
      const board = document.getElementById('aimTriageBoard');
      if (board) board.style.display = 'block';
      const stopBtn = document.getElementById('aimStopGenBtn');
      if (stopBtn) stopBtn.style.display = 'inline-flex';
      pollAimProgress();
    } catch (e) {
      showToast('启动批量生成异常: ' + e.message, true);
    }
  };

  async function pollAimProgress() {
    if (_pollTimer) clearTimeout(_pollTimer);
    if (!_currentTaskId) return;
    try {
      const res = await fetch(`/api/marketing-mail/${encodeURIComponent(_currentTaskId)}/progress`);
      const data = await res.json();
      if (!data.success) return;

      const msgEl = document.getElementById('aimProgressText');
      if (msgEl) msgEl.textContent = data.message || `进度 ${data.done}/${data.total}`;

      const barEl = document.getElementById('aimProgressBar');
      if (barEl) {
        const pct = data.total > 0 ? Math.min(100, Math.round((data.done / data.total) * 100)) : 0;
        barEl.style.width = pct + '%';
      }

      const st = data.stats || {};
      updateAimKpiCards({
        total: data.running ? data.total : (st.total || data.total),
        approved: data.running ? data.approved : (st.approved ?? data.approved),
        warning: data.running ? data.warning : (st.warning ?? data.warning),
        skipped: data.running ? data.skipped : (st.skipped ?? data.skipped),
        sent: st.sent || 0,
        failed: st.failed || 0,
      });

      if (data.running) {
        _pollTimer = setTimeout(pollAimProgress, 1500);
      } else {
        const stopBtn = document.getElementById('aimStopGenBtn');
        if (stopBtn) stopBtn.style.display = 'none';
        showToast(data.message || '批量生成与质检已完成', data.status === 'error');
        // 默认优先展示预警列表；若 0 预警则展示自动通过列表
        _currentItemsFilter = (_lastStats.warning > 0) ? 'warning' : 'approved';
        await loadAimItems();
        if (typeof loadTaskHistory === 'function') loadTaskHistory();
      }
    } catch (e) {
      console.error('轮询生成进度失败:', e);
    }
  }

  window.stopAimGeneration = async function () {
    if (!_currentTaskId) return;
    await fetch(`/api/marketing-mail/${encodeURIComponent(_currentTaskId)}/stop-generate`, { method: 'POST' });
    showToast('已请求中止生成，正在收尾保存已生成的草稿...', false);
  };

  function updateAimKpiCards(stats) {
    _lastStats = stats;
    const setTxt = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = String(v ?? 0); };
    setTxt('aimKpiApproved', stats.approved);
    setTxt('aimKpiWarning', stats.warning);
    setTxt('aimKpiSkipped', stats.skipped);

    const sendBtn = document.getElementById('aimStartSendBtn');
    if (sendBtn) {
      sendBtn.textContent = `确认启动限速发送（共 ${stats.approved} 封已放行）`;
      sendBtn.disabled = (stats.approved <= 0);
    }
    const warnActs = document.getElementById('aimWarningBatchActions');
    if (warnActs) {
      warnActs.style.display = (stats.warning > 0) ? 'flex' : 'none';
    }
  }

  window.switchAimItemsFilter = function (status) {
    _currentItemsFilter = status;
    ['approved', 'warning', 'skipped'].forEach(k => {
      const card = document.getElementById('aimKpiCard_' + k);
      if (card) card.classList.toggle('active', k === status);
    });
    loadAimItems();
  };

  async function loadAimItems() {
    if (!_currentTaskId) return;
    const listEl = document.getElementById('aimItemsList');
    if (!listEl) return;
    listEl.innerHTML = '<div style="padding:1rem;text-align:center;color:var(--text-muted);">加载中...</div>';

    try {
      const qs = new URLSearchParams({ status: _currentItemsFilter, page: '1', page_size: '80' });
      const res = await fetch(`/api/marketing-mail/${encodeURIComponent(_currentTaskId)}/items?` + qs.toString());
      const data = await res.json();
      if (!data.success) return;
      if (data.stats) updateAimKpiCards(data.stats);

      const items = data.items || [];
      if (!items.length) {
        const emptyHint = _currentItemsFilter === 'warning'
          ? '太棒了！当前没有任何规则预警邮件，可直接点右下角启动限速发送。'
          : '该分类下暂无记录';
        listEl.innerHTML = `<div style="padding:1.5rem;text-align:center;color:var(--text-muted);">${emptyHint}</div>`;
        return;
      }

      listEl.innerHTML = items.map(it => {
        const warns = (it.quality_warnings || []).length
          ? `<div style="color:#d97706;font-size:12px;margin-top:4px;">⚠ ${it.quality_warnings.map(esc).join('；')}</div>`
          : '';
        const actionBtns = it.review_status === 'warning'
          ? `
            <button type="button" class="btn btn-sm" style="background:#059669;color:#fff;" onclick="aimItemFallback('${esc(it.item_id)}')">改用安全模板</button>
            <button type="button" class="btn btn-sm" onclick="aimItemRewrite('${esc(it.item_id)}')">AI 重写</button>
            <button type="button" class="btn btn-ghost btn-sm" onclick="aimItemSetStatus('${esc(it.item_id)}','skipped')">跳过不发</button>
          `
          : (it.review_status === 'approved'
            ? `
              <button type="button" class="btn btn-sm" onclick="aimItemRewrite('${esc(it.item_id)}')">重写</button>
              <button type="button" class="btn btn-ghost btn-sm" onclick="aimItemSetStatus('${esc(it.item_id)}','skipped')">移出发送</button>
            `
            : `<button type="button" class="btn btn-ghost btn-sm" onclick="aimItemFallback('${esc(it.item_id)}')">改用安全模板恢复</button>`);

        return `
          <div class="aim-item-row">
            <div style="flex:1;min-width:260px;">
              <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                <strong style="font-size:13px;color:var(--text-main);">${esc(it.company_name || it.cli_id)}</strong>
                <span style="font-size:12px;color:var(--text-muted);">&lt;${esc(it.email)}&gt;</span>
                <span class="aim-badge info">${esc((it.language || 'en').toUpperCase())}</span>
                ${it.used_fallback ? '<span class="aim-badge muted">安全兜底</span>' : ''}
              </div>
              <div style="font-size:12.5px;color:var(--text-main);margin-top:4px;"><strong>主题：</strong>${esc(it.subject)}</div>
              <div style="font-size:12px;color:var(--text-muted);margin-top:3px;"><strong>定制句：</strong>${esc(it.ai_hook || '（无）')}</div>
              ${warns}
            </div>
            <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">
              ${actionBtns}
            </div>
          </div>
        `;
      }).join('');
    } catch (e) {
      listEl.innerHTML = '<div style="padding:1rem;color:#DC2626;">加载列表失败</div>';
    }
  }

  window.aimItemFallback = async function (itemId) {
    const res = await fetch(`/api/marketing-mail/item/${encodeURIComponent(itemId)}/fallback`, { method: 'POST' });
    const data = await res.json();
    showToast(data.message || '', !data.success);
    await loadAimItems();
  };

  window.aimItemRewrite = async function (itemId) {
    const note = prompt('可选：输入重写要求（留空则按原策略重新生成）', '');
    if (note === null) return;
    showToast('正在单封 AI 重写并重新质检...', false);
    const res = await fetch(`/api/marketing-mail/item/${encodeURIComponent(itemId)}/rewrite`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ instruction: note }),
    });
    const data = await res.json();
    showToast(data.message || '', !data.success);
    await loadAimItems();
  };

  window.aimItemSetStatus = async function (itemId, status) {
    const res = await fetch(`/api/marketing-mail/item/${encodeURIComponent(itemId)}/update`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ review_status: status }),
    });
    const data = await res.json();
    if (data.success) await loadAimItems();
  };

  window.aimWarningsFallbackAll = async function () {
    if (!_currentTaskId) return;
    const res = await fetch(`/api/marketing-mail/${encodeURIComponent(_currentTaskId)}/warnings/fallback-all`, { method: 'POST' });
    const data = await res.json();
    showToast(data.message || '', !data.success);
    _currentItemsFilter = 'approved';
    await loadAimItems();
  };

  window.aimWarningsSkipAll = async function () {
    if (!_currentTaskId) return;
    const res = await fetch(`/api/marketing-mail/${encodeURIComponent(_currentTaskId)}/warnings/skip-all`, { method: 'POST' });
    const data = await res.json();
    showToast(data.message || '', !data.success);
    _currentItemsFilter = 'approved';
    await loadAimItems();
  };

  window.startAimSendTask = async function () {
    if (!_currentTaskId) return;
    if (!confirm(`确认立即启动后台限速发送（共 ${_lastStats.approved} 封已放行邮件）？`)) return;
    const res = await fetch(`/api/marketing-mail/${encodeURIComponent(_currentTaskId)}/start-send`, { method: 'POST' });
    const data = await res.json();
    showToast(data.message || '', !data.success);
    if (data.success && typeof loadTaskHistory === 'function') {
      loadTaskHistory();
    }
  };
})();
