/* UniUltra 全生命周期跟单中心 · 统一工作台（无 Emoji，3 阶段精简 + CEO 指挥会话 + 审批后执行） */
const ORDER_FUNNEL_STAGES = [
  { id: 'presale', label: '1. 售前' },
  { id: 'shipping', label: '2. 发货' },
  { id: 'aftersale', label: '3. 售后' },
];

let activeMainTab = 'work'; // ceo | work | pending | archived | agents | charter
let activeStageFilter = '';
let casesList = [];
let selectedCaseId = '';
let selectedCaseObj = null;
let intakeType = 'order';

let overviewData = {
  agents: [],
  llm_accounts: [],
  mcp_groups: [],
  departments: [],
  capabilities: [],
  running_agent_ids: [],
  scheduler_paused: false,
};
let editingAgentId = '';
let editingCapId = '';

function esc(s) {
  return String(s ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function notify(msg, type = 'success') {
  if (typeof showToast === 'function') showToast(msg, type);
  else alert(msg);
}

/* ==================== 右侧 5 业务 Tab 切换 ==================== */
function switchMainTab(tab) {
  if (tab === 'ceo') {
    document.getElementById('ceoChatInput')?.focus();
    tab = 'work';
  }
  if (tab === 'order' || tab === 'ops') {
    const typeSel = document.getElementById('ccWorkTypeFilter');
    if (typeSel) typeSel.value = tab === 'ops' ? 'ops' : 'order_all';
    tab = 'work';
  }
  activeMainTab = tab;
  activeStageFilter = '';
  ['work', 'pending', 'archived', 'agents', 'charter'].forEach(k => {
    const btn = document.getElementById('tab-' + k);
    if (btn) btn.classList.toggle('active', k === tab);
  });

  const isCaseView = tab === 'work' || tab === 'pending' || tab === 'archived';
  document.getElementById('ccCaseToolbar').style.display = isCaseView ? 'flex' : 'none';
  document.getElementById('orderStageFunnel').style.display = tab === 'work' ? 'grid' : 'none';
  document.getElementById('ccCaseWorkspace').style.display = isCaseView ? 'grid' : 'none';
  document.getElementById('ccAgentsWorkspace').style.display = tab === 'agents' ? 'flex' : 'none';
  document.getElementById('ccCharterWorkspace').style.display = tab === 'charter' ? 'flex' : 'none';

  const typeSel = document.getElementById('ccWorkTypeFilter');
  if (typeSel) typeSel.style.display = tab === 'work' ? '' : 'none';
  const statusSel = document.getElementById('ccStatusFilter');
  if (statusSel) statusSel.style.display = (tab === 'archived' || tab === 'pending') ? 'none' : '';
  const clearPendBtn = document.getElementById('ccClearPendingBtn');
  if (clearPendBtn) clearPendBtn.style.display = tab === 'pending' ? '' : 'none';

  if (isCaseView) {
    selectedCaseId = '';
    loadCases();
  } else {
    loadOverview();
  }
}

/* ==================== 订单 & 专项跟单逻辑 ==================== */
function toggleStageFilter(stId) {
  activeStageFilter = activeStageFilter === stId ? '' : stId;
  loadCases();
}

async function loadCases() {
  const q = (document.getElementById('ccSearch')?.value || '').trim();
  const isArchivedTab = activeMainTab === 'archived';
  const isPendingTab = activeMainTab === 'pending';
  const status = isPendingTab ? 'pending_review' : (isArchivedTab ? 'closed' : (document.getElementById('ccStatusFilter')?.value || ''));
  const workType = document.getElementById('ccWorkTypeFilter')?.value || '';
  const ctype = (isArchivedTab || isPendingTab) ? '' : (activeStageFilter ? 'order_all' : workType);
  const params = new URLSearchParams({ status, search: q });
  if (ctype) params.set('case_type', ctype);
  if (activeStageFilter && activeMainTab === 'work') params.set('stage', activeStageFilter);

  const res = await fetch('/api/case/list?' + params.toString());
  const data = await res.json();
  if (!data.success) return;

  casesList = data.items || [];
  const stats = data.stats || {};
  const cntPend = document.getElementById('cnt-pending');
  if (cntPend) cntPend.textContent = stats.staging_pending ?? 0;
  const pendTabBtn = document.getElementById('tab-pending');
  if (pendTabBtn) {
    pendTabBtn.style.borderColor = (stats.staging_pending || 0) > 0 && activeMainTab !== 'pending' ? 'rgba(245,158,11,0.6)' : '';
  }
  const cntWork = document.getElementById('cnt-work');
  if (cntWork) cntWork.textContent = stats.active_total ?? ((stats.order_active || 0) + (stats.ops_active || 0));
  const archEl = document.getElementById('cnt-archived');
  if (archEl) archEl.textContent = stats.archived_total ?? 0;
  const kpiApprove = document.getElementById('kpi-approve');
  if (kpiApprove) kpiApprove.textContent = stats.pending_approval_tasks ?? 0;
  document.getElementById('kpi-pending').textContent = stats.pending_review ?? 0;
  document.getElementById('kpi-warn').textContent = stats.finance_warn ?? 0;
  document.getElementById('kpi-ready').textContent = stats.ready_to_close ?? 0;
  if (typeof window.refreshApprovalBadge === 'function') {
    window.refreshApprovalBadge(stats.badge_total || 0);
  }

  renderFunnel(stats.stage_counts || {});
  renderCaseList();

  if (selectedCaseId && casesList.some(c => c.case_id === selectedCaseId)) {
    await selectCase(selectedCaseId);
  } else if (casesList.length) {
    await selectCase(casesList[0].case_id);
  } else {
    selectedCaseId = '';
    selectedCaseObj = null;
    document.getElementById('ccDetailPanel').innerHTML = `
      <div class="cc-empty">
        <div style="font-weight:700;font-size:0.95rem;color:var(--text-main);">当前视图暂无跟单记录</div>
        <div style="font-size:0.8rem;margin-top:0.35rem;">可在 <strong>「CEO 指挥会话」</strong> 直接下达指令，或点击右上角 <strong>「+ 录 Case」</strong> 录入跟单。</div>
      </div>`;
  }
}

function renderFunnel(stageCounts) {
  const el = document.getElementById('orderStageFunnel');
  el.innerHTML = ORDER_FUNNEL_STAGES.map(st => `
    <button type="button" class="cc-funnel-card ${activeStageFilter === st.id ? 'active' : ''}" onclick="toggleStageFilter('${st.id}')">
      <span class="cc-funnel-lbl">${st.label}</span>
      <span class="cc-funnel-num">${stageCounts[st.id] || 0}</span>
    </button>
  `).join('');
}

function renderCaseList() {
  const el = document.getElementById('ccCaseList');
  if (!casesList.length) {
    const tip = activeMainTab === 'pending' ? '待转区暂无待审批记录（非手动创建的自动立项都会先汇总到这里）' : '暂无匹配记录';
    el.innerHTML = `<div class="cc-panel" style="text-align:center;color:var(--text-muted);font-size:0.82rem;padding:2rem 1rem;">${tip}</div>`;
    return;
  }
  if (activeMainTab === 'pending') {
    el.innerHTML = casesList.map((c, idx) => {
      const typeLbl = c.case_type === 'ops' ? '专项事务' : (c.case_type === 'rma' ? '售后RMA' : '订单跟单');
      const snippet = (c.raw_requirement || '').replace(/\s+/g, ' ').slice(0, 110);
      return `
        <div class="cc-case-card ${c.case_id === selectedCaseId ? 'selected' : ''}" style="animation-delay:${Math.min(idx * 35, 200)}ms;border-left:3px solid #F59E0B;" onclick="selectCase('${esc(c.case_id)}')">
          <div class="cc-case-top">
            <div style="display:flex;align-items:center;gap:0.4rem;min-width:0;">
              <span class="cc-channel">${esc(c.source_channel || '自动')}</span>
              <span class="cc-tag amber">待审批</span>
              <span class="cc-meta-kv">${typeLbl}</span>
            </div>
            <span class="cc-mono-id">${esc(c.case_id)}</span>
          </div>
          <div class="cc-case-title">${esc(c.title)}</div>
          ${snippet ? `<div style="font-size:0.76rem;color:var(--text-muted);margin:4px 0 6px;line-height:1.45;">${esc(snippet)}</div>` : ''}
          <div style="display:flex;gap:0.45rem;margin-top:0.4rem;">
            <button type="button" class="cc-btn sm success" onclick="event.stopPropagation();approvePendingCase('${esc(c.case_id)}')">✔ 同意进入正式区</button>
            <button type="button" class="cc-btn sm danger" style="color:#DC2626;" onclick="event.stopPropagation();deletePendingCase('${esc(c.case_id)}')">🗑 删除</button>
          </div>
        </div>`;
    }).join('');
    return;
  }
  el.innerHTML = casesList.map((c, idx) => {
    const stages = c.stages || [];
    const isOrder = c.case_type !== 'ops';
    const stLbl = isOrder ? ((stages.find(s => s.id === c.stage) || {}).label || '售前') : '专项';
    const finBadge = (isOrder && c.finance_status === 'warn') ? '<span class="cc-tag warn">财务红灯</span>' : '';
    const appBadge = (c.pending_approval_count || 0) > 0 ? `<span class="cc-tag primary">${c.pending_approval_count} 待批准执行</span>` : '';
    const revBadge = c.pending_review_count > 0 ? `<span class="cc-tag amber"><span class="cc-dot pulse"></span>${c.pending_review_count} 待验收</span>` : '';
    return `
      <div class="cc-case-card ${c.case_id === selectedCaseId ? 'selected' : ''}" style="animation-delay:${Math.min(idx * 35, 240)}ms" onclick="selectCase('${esc(c.case_id)}')">
        <div class="cc-case-top">
          <div style="display:flex;align-items:center;gap:0.4rem;min-width:0;">
            <span class="cc-tag ${isOrder ? 'primary' : 'muted'}">${isOrder ? '订单' : '专项'}</span>
            <span class="cc-channel">${esc(c.source_channel || '手动')}</span>
            <strong class="cc-case-client">${esc(c.cli_name || c.case_id)}</strong>
          </div>
          <span class="cc-stage-badge ${c.status === 'closed' ? 'closed' : ''}">${c.status === 'closed' ? '已关闭' : esc(stLbl)}</span>
        </div>
        <div class="cc-case-title">${esc(c.title)}</div>
        <div class="cc-case-foot">
          <div style="display:flex;flex-wrap:wrap;gap:0.3rem;">${appBadge}${revBadge}${finBadge}</div>
          <span class="cc-mono-id">${esc(c.case_id)}</span>
        </div>
        ${activeMainTab === 'archived' ? `<div style="margin-top:0.45rem;text-align:right;"><button type="button" class="cc-btn sm" onclick="event.stopPropagation();openRestoreModal('${esc(c.case_id)}')">恢复归档</button></div>` : ''}
      </div>`;
  }).join('');
}

async function selectCase(caseId) {
  selectedCaseId = caseId;
  renderCaseList();
  const res = await fetch(`/api/case/${encodeURIComponent(caseId)}`);
  const data = await res.json();
  if (!data.success || !data.case) return;
  selectedCaseObj = data.case;
  if (typeof window.ceoSyncSelectedCase === 'function') window.ceoSyncSelectedCase(data.case);
  renderDetail(data.case);
}

async function approvePendingCase(caseId) {
  const res = await fetch(`/api/case/${encodeURIComponent(caseId)}/approve`, { method: 'POST' });
  const d = await res.json();
  notify(d.message || (d.success ? '已批准进入正式区' : '操作失败'), d.success ? 'success' : 'error');
  if (d.success && activeMainTab === 'pending' && selectedCaseId === caseId) selectedCaseId = '';
  await loadCases();
  if (d.success && activeMainTab === 'pending' && selectedCaseId) await selectCase(selectedCaseId);
}

async function deletePendingCase(caseId) {
  if (!confirm(`确定删除待转记录 ${caseId} 吗？删除后不可恢复（仅删除这条待转记录，不影响邮件原件和其他业务数据）。`)) return;
  const res = await fetch(`/api/case/${encodeURIComponent(caseId)}/delete`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}'
  });
  const d = await res.json();
  notify(d.message || (d.success ? '已删除' : '删除失败'), d.success ? 'success' : 'error');
  if (d.success && selectedCaseId === caseId) {
    selectedCaseId = '';
    selectedCaseObj = null;
  }
  await loadCases();
}

function renderDetail(c) {
  const panel = document.getElementById('ccDetailPanel');
  const stages = c.stages || [];
  const isOrder = c.case_type !== 'ops';
  const curIdx = stages.findIndex(s => s.id === c.stage);
  const curStageLbl = isOrder ? ((stages[curIdx] || stages[0] || { label: '售前' }).label) : '专项';
  const tasks = c.tasks || [];
  const pendingApprovalTasks = tasks.filter(t => t.status === 'pending_approval');
  const pendingTasks = tasks.filter(t => t.status === 'pending_review');
  const activeTasks = tasks.filter(t => t.status !== 'cancelled');
  const allAccepted = activeTasks.length > 0 && activeTasks.every(t => t.status === 'accepted');
  const canClose = c.status !== 'closed' && c.status !== 'pending_review';

  const enabledAgents = (overviewData.agents || []).filter(a => a.is_enabled);
  const agentOptions = enabledAgents.map(a => `<option value="${esc(a.agent_id)}">${esc(a.name)}</option>`).join('');
  const closedEvent = (c.events || []).find(ev => ev.event_type === 'closed');

  panel.innerHTML = `
    <div class="cc-detail-stack">
      <!-- 头部 -->
      <div class="cc-detail-head">
        <div>
          <div style="display:flex;gap:0.4rem;flex-wrap:wrap;align-items:center;">
            <span class="cc-mono-pill">${esc(c.case_id)}</span>
            <span class="cc-tag primary">来源：${esc(c.source_channel || '手动')}</span>
            ${isOrder ? `<span class="cc-meta-kv">订单号：<strong>${esc(c.order_no || '尚未绑定')}</strong> <a href="javascript:void(0)" onclick="editOrderNo('${esc(c.case_id)}')">编辑</a></span>` : '<span class="cc-tag muted">非订单专项与报表</span>'}
            ${c.status === 'closed' ? '<span class="cc-tag ok">已归档</span>' : ''}
          </div>
          <h2 class="cc-detail-title">${esc(c.cli_name ? c.cli_name + ' · ' : '')}${esc(c.title)}</h2>
        </div>
        <div style="display:flex;gap:0.4rem;flex-wrap:wrap;align-items:center;">
          ${c.status === 'pending_review' ? `
            <button class="cc-btn success" onclick="approvePendingCase('${esc(c.case_id)}')">✔ 同意进入正式区</button>
            <button class="cc-btn" style="color:#DC2626;" onclick="deletePendingCase('${esc(c.case_id)}')">🗑 删除</button>
          ` : (c.status === 'closed' ? `
            <button class="cc-btn primary" onclick="openRestoreModal('${esc(c.case_id)}')">↩ 恢复归档</button>
          ` : `
            ${c.status !== 'closed' ? `<button class="cc-btn success" onclick="openArchiveModal('${esc(c.case_id)}', 'close')">关闭</button> <button class="cc-btn primary" onclick="openArchiveModal('${esc(c.case_id)}', 'archive')">归档</button>` : ''}
            ${isOrder && c.status !== 'closed' ? `<button class="cc-btn" onclick="splitPartialCase('${esc(c.case_id)}')">部分成交拆分</button>` : ''}
          `)}
        </div>
      </div>

      ${c.status === 'pending_review' ? `
      <div class="cc-finance-banner warn" style="border-left:4px solid #F59E0B;">
        <div style="font-size:0.85rem;font-weight:700;margin-bottom:0.3rem;">⏳ 待转区 · 等待董事长审批</div>
        <div style="font-size:0.8rem;line-height:1.65;">该 Case 不是由你手动创建（来源：${esc(c.source_channel || '自动')}），因此先放入待转区，<b>不会进入正式跟单列表、不会派发 AI 员工、也不会计入正式关单指标</b>。<br>确认是有价值的需求 → 点击右上角 <b>「✔ 同意进入正式区」</b>；误报或垃圾询盘 → 点击 <b>「🗑 删除」</b> 直接清理。</div>
      </div>` : ''}

      ${c.status === 'closed' && closedEvent ? `
      <div class="cc-finance-banner ok">
        <div style="font-size:0.8rem;font-weight:700;margin-bottom:0.2rem;">${esc(closedEvent.title)} · ${esc(closedEvent.created_at)}</div>
        <div style="font-size:0.82rem;line-height:1.5;white-space:pre-wrap;">${esc(closedEvent.content || '')}</div>
      </div>` : ''}

      <!-- 订单 3 阶段进度条（售前 / 发货 / 售后；专项事务无阶段） -->
      ${isOrder ? `
      <div class="cc-section">
        <div class="cc-section-head">
          <span>订单阶段（点击手动切换 · 也可在 CEO 会话中指令修改）</span>
        </div>
        <div class="cc-stage-rail">
          ${stages.map((st, idx) => `
            <div class="cc-stage-chip ${idx < curIdx ? 'done' : (idx === curIdx ? 'current' : '')}">
              <button type="button" onclick="setCaseStage('${esc(c.case_id)}', '${esc(st.id)}')">${idx + 1}. ${esc(st.label)}</button>
            </div>`).join('')}
        </div>
      </div>` : ''}

      <!-- 关联报价编号 -->
      ${isOrder ? `
      <div class="cc-inset">
        <div class="cc-section-head" style="margin-bottom:0.45rem;">
          <strong>关联询价/报价编号（${(c.offer_ids || []).length} 个 · 财务毛利与跟单体检权威基准）</strong>
          <button class="cc-btn primary sm" onclick="openOfferPickerModal('${esc(c.case_id)}')">+ 一键关联报价</button>
        </div>
        <div style="display:flex;flex-wrap:wrap;gap:0.4rem;align-items:center;">
          ${(c.offer_ids || []).length ? (c.offer_ids || []).map(oid => {
              const m = (c.offer_details_map || {})[oid] || {};
              const labelTxt = (m.mpn ? m.mpn + ' · ' : '') + oid + (m.offer_price_rmb ? ' · ¥' + m.offer_price_rmb : '');
              const tip = m.offer_id ? `报价日期 ${m.offer_date || '-'} | 客户 ${m.cli_name || '-'} | KRW ${m.price_kwr || 0} | 状态 ${m.status || '-'}（点击 × 移除）` : oid;
              return `<span class="cc-offer-chip" style="font-size:0.75rem;padding:3px 9px;" title="${esc(tip)}"><span>${esc(labelTxt)}</span><button type="button" onclick="removeOfferId('${esc(c.case_id)}', '${esc(oid)}')" title="移除该报价关联">×</button></span>`;
            }).join('') : '<span style="font-size:0.8rem;color:var(--text-muted);">尚未关联报价，点击右侧「+ 一键关联报价」可按型号智能推荐并一键勾选</span>'}
        </div>
      </div>` : ''}

      <!-- 财务标准核算红绿灯报告 -->
      ${isOrder ? `
      <div class="cc-finance-banner ${c.finance_status === 'warn' ? 'warn' : (c.finance_status === 'ok' ? 'ok' : '')}">
        <div style="font-size:0.8rem;font-weight:700;margin-bottom:0.2rem;">5. 财务 Agent 标准核算报告（毛利红线 5% · 只算账汇报，由董事长拍板）</div>
        <div style="font-size:0.82rem;line-height:1.5;">${esc(c.finance_report || '尚未触发财务核算，可派发给「5. 财务」运行标准核验。')}</div>
      </div>` : ''}

      <!-- 待董事长批准执行的任务（CEO 分配，批准后才唤醒对应 Agent） -->
      ${pendingApprovalTasks.map(t => `
      <div class="cc-approve-card">
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:0.4rem;margin-bottom:0.4rem;">
          <div style="display:flex;align-items:center;gap:0.4rem;flex-wrap:wrap;">
            <span class="cc-tag primary">待董事长批准执行</span>
            <strong style="font-size:0.86rem;">${esc(t.agent_name)}</strong>
            <span class="cc-tag muted">归属：${esc(t.stage || curStageLbl)}</span>
          </div>
          <span class="cc-mono-id">${esc(t.id)}</span>
        </div>
        <div style="font-size:0.84rem;color:var(--text-main);line-height:1.55;margin-bottom:0.5rem;">
          <div><strong>执行指令：</strong>${esc(t.instruction || t.summary)}</div>
          ${t.propose_reason ? `<div style="font-size:0.78rem;color:var(--text-muted);margin-top:3px;">CEO 安排理由：${esc(t.propose_reason)}</div>` : ''}
          ${t.last_error ? `<div style="font-size:0.78rem;color:var(--cc-warn);margin-top:3px;">上次执行异常：${esc(t.last_error)}</div>` : ''}
        </div>
        <div style="display:flex;gap:0.45rem;flex-wrap:wrap;">
          <button class="cc-btn success" onclick="approveRunTask('${esc(c.case_id)}', '${esc(t.id)}', this)">批准执行</button>
          <button class="cc-btn danger" onclick="cancelProposedTask('${esc(c.case_id)}', '${esc(t.id)}')">驳回取消</button>
        </div>
      </div>`).join('')}

      <!-- 待董事长验收 / 打回重做 -->
      ${pendingTasks.map(t => `
      <div class="cc-review-card">
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:0.4rem;margin-bottom:0.45rem;">
          <div style="display:flex;align-items:center;gap:0.4rem;flex-wrap:wrap;">
            <span class="cc-tag amber-solid">待董事长验收 v${t.version || 1}</span>
            <span class="cc-tag primary">完成阶段：${esc(t.stage)}</span>
            <strong style="font-size:0.85rem;">${esc(t.agent_name)}</strong>
          </div>
          <span class="cc-mono-id">MCP: ${esc((t.mcps || []).join(', ') || '无')}</span>
        </div>
        <div class="cc-review-body">${esc(t.detail || t.summary)}</div>
        ${(t.delegations && t.delegations.length) ? `
        <div class="ceo-delegation-list" style="margin-bottom:0.5rem;">
          <div class="ceo-delegation-title">AI CEO 角色分工处理记录（${t.delegations.length} 个角色）</div>
          ${t.delegations.map((dl, i) => `
            <div class="ceo-delegation-item">
              <div class="ceo-delegation-head">
                <span class="cc-tag primary">${i + 1}. ${esc(dl.agent_name || dl.agent_id)}</span>
                <span class="cc-tag ${dl.success ? 'ok' : 'warn'}">${dl.success ? '已完成' : '异常'}</span>
                <span class="cc-mono-id">MCP: ${esc((dl.mcps || []).join(', ') || '无')}</span>
              </div>
              <div class="ceo-delegation-body">${esc((dl.summary || dl.detail || '').slice(0, 260))}</div>
            </div>`).join('')}
        </div>` : ''}
        ${(t.resource_requests && t.resource_requests.length) ? `
        <div class="ceo-res-req" style="margin-bottom:0.5rem;">
          <div class="ceo-res-req-title">AI CEO 资源 / MCP 申请</div>
          ${t.resource_requests.map(rq => `<div>· <strong>${esc(rq.target_role || '团队')}</strong>：${esc(rq.reason || '')}${rq.missing_mcps && rq.missing_mcps.length ? `（缺 MCP：${esc(rq.missing_mcps.join(', '))}）` : ''}</div>`).join('')}
        </div>` : ''}
        <div style="display:flex;flex-wrap:wrap;gap:0.45rem;align-items:center;">
          <input id="rej_${esc(t.id)}" class="cc-input" style="flex:1;min-width:200px;" placeholder="如不满意，填写打回重做要求..." />
          <button class="cc-btn danger" onclick="rejectTask('${esc(c.case_id)}', '${esc(t.id)}')">打回重做 (v${(t.version || 1) + 1})</button>
          <button class="cc-btn success" onclick="acceptTask('${esc(c.case_id)}', '${esc(t.id)}')">验收通过</button>
        </div>
      </div>`).join('')}

      <!-- 任务清单 -->
      <div class="cc-section">
        <div class="cc-section-head"><span>本单任务记录（共 ${tasks.length} 项）</span></div>
        <div style="display:flex;flex-direction:column;gap:0.4rem;">
          ${tasks.length ? tasks.map(t => {
            const stMap = {
              pending_approval: ['primary', '待批准执行'],
              executing: ['amber', '执行中'],
              pending_review: ['amber', '待验收'],
              reworking: ['amber', '返工中'],
              accepted: ['ok', '已验收通过'],
              cancelled: ['muted', '已取消'],
            };
            const [cls, txt] = stMap[t.status] || ['muted', t.status];
            return `
            <div class="cc-task-row">
              <div style="flex:1;min-width:200px;">
                <span class="cc-tag primary">[${esc(t.stage || curStageLbl)}]</span>
                <strong style="margin:0 5px;">${esc(t.agent_name)}</strong>
                <span style="color:var(--text-muted);">v${t.version || 1} · ${esc((t.summary || t.instruction || '').slice(0, 120))}</span>
              </div>
              <span class="cc-tag ${cls}">${txt}</span>
            </div>`;
          }).join('') : '<div class="cc-inset" style="font-size:0.8rem;color:var(--text-muted);">暂未派发任务，可在「CEO 指挥会话」让 CEO 分配，或在下方直接派发。</div>'}
        </div>
      </div>

      ${c.status !== 'pending_review' ? `
      <!-- 董事长任务下达区（统一交由 AI CEO 拆解并调度下属角色） -->
      <div class="cc-dispatch-card">
        <div class="cc-section-head" style="margin-bottom:0.45rem;">
          <strong style="color:var(--text-main);">正式分派任务给 AI CEO（归属阶段：【${esc(curStageLbl)}】）</strong>
          <span style="font-size:0.75rem;color:var(--text-muted);">CEO 自行拆解分工并调度下属角色完成，最后呈报处理记录与验收方法</span>
        </div>
        <div style="display:flex;gap:0.45rem;align-items:center;flex-wrap:wrap;">
          <input id="dispatchNoteInput" class="cc-input" style="flex:1;min-width:240px;" placeholder="输入要交给 AI CEO 统筹的任务（如：核查现货并出报价 / 核对流水与毛利 / 准备出货单据）" />
          <button id="dispatchRunBtn" class="cc-btn primary" onclick="dispatchTask('${esc(c.case_id)}')">分派给 AI CEO</button>
          <button class="cc-btn" onclick="if(window.ceoSetActiveCase){window.ceoSetActiveCase(selectedCaseObj);document.getElementById('ceoChatInput')?.focus();}">在左侧 CEO 对话框聊这单</button>
        </div>
      </div>

      <!-- 董事长关闭/归档操作条（无需财务或跟单审核） -->
      <div class="cc-gate-bar">
        <div style="display:flex;flex-wrap:wrap;gap:0.7rem;align-items:center;font-size:0.8rem;">
          <strong>关闭 / 归档规则：</strong>
          <span class="cc-gate-item ok">仅需董事长同意即可执行（无需财务、跟单审核）</span>
          <span class="cc-gate-item ${allAccepted ? 'ok' : 'wait'}">任务验收参考：${allAccepted ? '全部任务已验收' : '尚有未验收/未派发任务（不影响董事长关单）'}</span>
        </div>
        <div style="display:flex;gap:0.4rem;flex-shrink:0;">
          ${c.status === 'closed'
            ? `<button class="cc-btn" disabled>已关闭归档</button>`
            : `<button class="cc-btn success" onclick="openArchiveModal('${esc(c.case_id)}', 'close')">关闭</button>
               <button class="cc-btn primary" onclick="openArchiveModal('${esc(c.case_id)}', 'archive')">归档</button>`}
        </div>
      </div>
      ` : ''}

      <!-- 原始需求 -->
      ${c.raw_requirement ? `
      <details class="cc-inset" ${c.status === 'pending_review' ? 'open' : ''}>
        <summary style="font-size:0.8rem;font-weight:700;cursor:pointer;">查看原始需求 / 社媒聊天原文</summary>
        <pre style="margin:0.5rem 0 0;font-size:0.82rem;white-space:pre-wrap;font-family:inherit;color:var(--text-main);">${esc(c.raw_requirement)}</pre>
      </details>` : ''}

      <!-- 完整时间轴 -->
      <div class="cc-section">
        <div class="cc-section-head">
          <span>全生命周期时间轴（共 ${(c.events || []).length} 条）</span>
          <button class="cc-btn sm" onclick="addManualNote('${esc(c.case_id)}')">+ 记一条跟进</button>
        </div>
        <div class="cc-timeline">
          ${(c.events || []).map(ev => `
            <div class="cc-tl-item">
              <div class="cc-tl-head">
                <div><span class="cc-tl-stage">[${esc(ev.stage || '全局')}]</span> <strong>${esc(ev.title)}</strong> ${ev.llm_model ? `<span class="cc-mono-id">(${esc(ev.llm_model)})</span>` : ''}</div>
                <span class="cc-mono-id">${esc(ev.created_at)}</span>
              </div>
              ${ev.content ? `<div class="cc-tl-body">${esc(ev.content)}</div>` : ''}
            </div>`).join('')}
        </div>
      </div>
    </div>
  `;
}

/* ==================== Case 交互动作 ==================== */
function openIntakeModal(type) {
  setIntakeType(type || 'order');
  document.getElementById('inTitle').value = '';
  document.getElementById('inRaw').value = '';
  document.getElementById('inOfferIds').value = '';
  document.getElementById('inDispatchNote').value = '';
  document.getElementById('intakeModal').style.display = 'flex';
}
function closeIntakeModal() { document.getElementById('intakeModal').style.display = 'none'; }
function setIntakeType(t) {
  intakeType = t;
  document.getElementById('inTypeOrderBtn').className = t === 'order' ? 'cc-btn primary' : 'cc-btn';
  document.getElementById('inTypeOpsBtn').className = t === 'ops' ? 'cc-btn primary' : 'cc-btn';
  document.getElementById('inOrderMeta').style.display = t === 'order' ? 'grid' : 'none';
  document.getElementById('inOffersRow').style.display = t === 'order' ? 'block' : 'none';
}

async function submitIntake() {
  const btn = document.getElementById('inSubmitBtn');
  btn.disabled = true;
  try {
    const rawOffers = (document.getElementById('inOfferIds').value || '').split(/[,，\s]+/).map(x => x.trim()).filter(Boolean);
    const payload = {
      case_type: intakeType,
      source_channel: intakeType === 'ops' ? '董事长交办' : document.getElementById('inChannel').value,
      cli_name: intakeType === 'ops' ? '' : document.getElementById('inCliName').value.trim(),
      title: document.getElementById('inTitle').value.trim(),
      raw_requirement: document.getElementById('inRaw').value.trim(),
      offer_ids: rawOffers,
      manual_create: true,
      dispatch_agent_id: document.getElementById('inDispatchAgent').value,
      dispatch_note: document.getElementById('inDispatchNote').value.trim(),
    };
    const res = await fetch('/api/case/intake', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
    const d = await res.json();
    if (!d.success) { notify(d.message || '创建失败', 'error'); return; }
    closeIntakeModal();
    selectedCaseId = d.case.case_id;
    switchMainTab(intakeType === 'ops' ? 'ops' : 'order');
    notify(d.dispatched ? '已创建 Case 并在后台派发 AI 员工执行' : '已创建 Case');
  } finally {
    btn.disabled = false;
  }
}

async function setCaseStage(caseId, stageId) {
  const res = await fetch(`/api/case/${encodeURIComponent(caseId)}/stage`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ stage: stageId })
  });
  const d = await res.json();
  if (d.success) { notify(d.message || '阶段已更新'); await loadCases(); }
  else notify(d.message || '阶段更新失败', 'error');
}

async function addStagePrompt(caseId) {
  if (!selectedCaseObj) return;
  const label = prompt('输入要新增的阶段名称（如：样品测试 / XT结汇 / 会计师复核）：');
  if (!label || !label.trim()) return;
  const stages = (selectedCaseObj.stages || []).slice();
  stages.splice(Math.max(1, stages.length - 1), 0, { id: 'custom_' + Date.now(), label: label.trim() });
  await fetch(`/api/case/${encodeURIComponent(caseId)}/update`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ stages })
  });
  await selectCase(caseId);
}

async function removeCaseStage(caseId, stId) {
  if (!selectedCaseObj) return;
  const stages = (selectedCaseObj.stages || []).filter(s => s.id !== stId);
  if (stages.length < 2) return;
  const body = { stages };
  if (selectedCaseObj.stage === stId) body.stage = stages[0].id;
  await fetch(`/api/case/${encodeURIComponent(caseId)}/update`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body)
  });
  await selectCase(caseId);
}

let opkCaseId = '';
let opkTab = 'recommend';
let opkItems = [];
let opkOfferMap = {};
let opkSelected = new Set();
let opkOriginal = new Set();
let opkModels = [];
let opkLastCheckIdx = -1;
let opkSearchTimer = null;
let opkPasteValidIds = [];

function opkFmtNum(v) {
  const n = Number(v || 0);
  return n.toLocaleString('zh-CN', { maximumFractionDigits: 3 });
}

function addOfferIdPrompt(caseId) {
  openOfferPickerModal(caseId);
}

async function openOfferPickerModal(caseId) {
  if (!caseId) return;
  let c = (selectedCaseObj && selectedCaseObj.case_id === caseId) ? selectedCaseObj : null;
  if (!c) {
    const r = await fetch(`/api/case/${encodeURIComponent(caseId)}`);
    const d = await r.json();
    if (d.success) c = d.case;
  }
  if (!c) { notify('未找到该跟单记录', 'error'); return; }

  opkCaseId = caseId;
  opkOriginal = new Set(c.offer_ids || []);
  opkSelected = new Set(c.offer_ids || []);
  opkOfferMap = Object.assign({}, c.offer_details_map || {});
  opkItems = [];
  opkLastCheckIdx = -1;
  opkPasteValidIds = [];

  const hintEl = document.getElementById('opkCaseHint');
  if (hintEl) hintEl.textContent = `目标跟单：${c.case_id} · ${c.title || ''}${c.cli_name ? '（客户：' + c.cli_name + '）' : ''}`;
  document.getElementById('opkKeyword').value = '';
  document.getElementById('opkPasteInput').value = '';
  document.getElementById('opkPasteResult').innerHTML = '';
  document.getElementById('opkAddPasteValidBtn').style.display = 'none';
  document.getElementById('offerPickerModal').style.display = 'flex';
  setOpkTab('recommend');
}

function closeOfferPickerModal() {
  document.getElementById('offerPickerModal').style.display = 'none';
}

function setOpkTab(tab) {
  opkTab = tab;
  ['Recommend', 'Search', 'Client', 'Paste'].forEach(k => {
    const b = document.getElementById('opkTab' + k);
    if (b) b.classList.toggle('active', k.toLowerCase() === tab);
  });
  document.getElementById('opkSearchBar').style.display = tab === 'search' ? 'flex' : 'none';
  document.getElementById('opkTableWrap').style.display = tab === 'paste' ? 'none' : 'block';
  document.getElementById('opkPasteBox').style.display = tab === 'paste' ? 'block' : 'none';
  document.getElementById('opkQuickRecommendBtn').style.display = tab === 'recommend' ? '' : 'none';
  document.getElementById('opkBanner').style.display = tab === 'paste' ? 'none' : 'block';

  if (tab === 'recommend') loadOpkRecommend();
  else if (tab === 'client') loadOpkClient();
  else if (tab === 'search') doOpkSearch();
  else opkUpdateSummary();
}

function opkCacheItems(items) {
  (items || []).forEach(it => { opkOfferMap[it.offer_id] = it; });
}

async function loadOpkRecommend() {
  opkItems = [];
  opkRenderRows();
  document.getElementById('opkBanner').innerHTML = '正在根据本单原文型号与客户自动匹配报价...';
  const res = await fetch(`/api/case-offers/search?mode=recommend&case_id=${encodeURIComponent(opkCaseId)}&days=90`);
  const d = await res.json();
  if (opkTab !== 'recommend') return;
  if (!d.success) { document.getElementById('opkBanner').textContent = d.message || '匹配失败'; return; }
  opkItems = d.items || [];
  opkModels = d.models_extracted || [];
  opkCacheItems(opkItems);

  const modelHtml = opkModels.length
    ? opkModels.map(m => `<span class="opk-model-pill">${esc(m)}</span>`).join('')
    : '<span style="color:var(--text-muted);">（原文未提取到明确型号编码）</span>';
  const cliTxt = d.cli_name || d.cli_id ? `<b>${esc(d.cli_name || d.cli_id)}</b>` : '未识别客户';
  document.getElementById('opkBanner').innerHTML = `
    <div>识别到本单客户：<b>${cliTxt}</b>；自动提取的疑似型号（前 ${opkModels.length} 个）：</div>
    <div style="margin:4px 0;">${modelHtml}</div>
    <div>已为你匹配出 <b>${opkItems.length}</b> 条候选报价（优先展示「同客户+型号命中」，其次「型号命中」和「同客户近期报价」）。可直接点下方「⚡ 一键关联全部推荐并保存」，也可微调勾选后点「保存关联」。</div>
  `;
  opkRenderRows();
}

async function loadOpkClient() {
  opkItems = [];
  opkRenderRows();
  document.getElementById('opkBanner').innerHTML = '正在加载本客户近 90 天报价...';
  const res = await fetch(`/api/case-offers/search?mode=client&case_id=${encodeURIComponent(opkCaseId)}&days=90`);
  const d = await res.json();
  if (opkTab !== 'client') return;
  opkItems = d.items || [];
  opkCacheItems(opkItems);
  document.getElementById('opkBanner').textContent = opkItems.length
    ? `${d.hint || '本客户近 90 天报价'}，共找到 ${opkItems.length} 条。点击行即可勾选/取消。`
    : (d.hint || '该客户近 90 天没有报价记录，请切换到「搜索报价」扩大查找范围。');
  opkRenderRows();
}

async function doOpkSearch() {
  const kw = (document.getElementById('opkKeyword').value || '').trim();
  opkItems = [];
  opkRenderRows();
  document.getElementById('opkBanner').textContent = kw ? `正在搜索「${kw}」...` : '未输入关键词，显示最近报价记录...';
  const res = await fetch(`/api/case-offers/search?mode=search&keyword=${encodeURIComponent(kw)}`);
  const d = await res.json();
  if (opkTab !== 'search') return;
  opkItems = d.items || [];
  opkCacheItems(opkItems);
  document.getElementById('opkBanner').textContent = kw
    ? `关键词「${kw}」搜索到 ${opkItems.length} 条报价（最多显示前 80 条，可用更精确型号缩小范围）。跨页/换关键词勾选不会丢失。`
    : `显示最近 ${opkItems.length} 条报价。输入型号或客户名可精确查找。`;
  opkRenderRows();
}

function opkStatusTag(it) {
  const st = it.status || '';
  const cls = st === '已报价' ? 'green' : (st === '缺货' ? 'red' : 'amber');
  const tr = it.is_transferred === '已转'
    ? '<span class="opk-tag blue" style="margin-left:4px;">已转</span>'
    : '<span class="opk-tag muted" style="margin-left:4px;">未转</span>';
  return `<span class="opk-tag ${cls}">${esc(st || '-')}</span>${tr}`;
}

function opkRenderRows() {
  const tbody = document.getElementById('opkTableBody');
  if (!opkItems.length) {
    tbody.innerHTML = '<tr><td colspan="8" style="text-align:center;color:var(--text-muted);padding:1.5rem;">暂无候选报价记录</td></tr>';
    document.getElementById('opkCheckAllPage').checked = false;
    opkUpdateSummary();
    return;
  }
  tbody.innerHTML = opkItems.map((it, idx) => {
    const oid = it.offer_id;
    const sel = opkSelected.has(oid);
    const krwLine = Number(it.price_kwr || 0) > 0 ? `<div style="font-size:0.72rem;color:var(--text-muted);margin-top:2px;">KRW ${opkFmtNum(it.price_kwr)}</div>` : '';
    return `
      <tr class="${sel ? 'is-sel' : ''}" data-idx="${idx}">
        <td onclick="event.stopPropagation();opkToggleOne(${idx}, this.querySelector('input').checked, event)" style="cursor:pointer;">
          <input type="checkbox" class="opk-chk" data-idx="${idx}" ${sel ? 'checked' : ''} onclick="event.stopPropagation();opkToggleOne(${idx}, this.checked, event)">
        </td>
        <td onclick="opkRowClick(${idx}, event)">${esc(it.offer_date || '-')}</td>
        <td onclick="opkRowClick(${idx}, event)" style="font-family:ui-monospace,monospace;font-weight:600;color:#0284c7;">${esc(oid)}</td>
        <td onclick="opkRowClick(${idx}, event)">${esc(it.cli_name || '-')}</td>
        <td onclick="opkRowClick(${idx}, event)"><strong>${esc(it.mpn || '-')}</strong>${it.brand ? `<div style="font-size:0.7rem;color:var(--text-muted);">${esc(it.brand)}</div>` : ''}</td>
        <td onclick="opkRowClick(${idx}, event)"><strong>¥${opkFmtNum(it.offer_price_rmb)}</strong>${krwLine}</td>
        <td onclick="opkRowClick(${idx}, event)">${opkStatusTag(it)}</td>
        <td onclick="opkRowClick(${idx}, event)" style="font-size:0.75rem;color:var(--text-muted);">${esc(it.reason || '')}</td>
      </tr>
    `;
  }).join('');

  const allSel = opkItems.every(it => opkSelected.has(it.offer_id));
  document.getElementById('opkCheckAllPage').checked = allSel;
  opkUpdateSummary();
}

function opkApplyCheckToIdx(idx, checked) {
  const it = opkItems[idx];
  if (!it) return;
  if (checked) opkSelected.add(it.offer_id);
  else opkSelected.delete(it.offer_id);
}

function opkToggleOne(idx, checked, evt) {
  const useShift = evt && evt.shiftKey && opkLastCheckIdx >= 0 && opkLastCheckIdx !== idx;
  if (useShift) {
    const a = Math.min(opkLastCheckIdx, idx), b = Math.max(opkLastCheckIdx, idx);
    for (let i = a; i <= b; i++) opkApplyCheckToIdx(i, checked);
  } else {
    opkApplyCheckToIdx(idx, checked);
  }
  opkLastCheckIdx = idx;
  opkRefreshCheckboxStates();
}

function opkRowClick(idx, evt) {
  const nextChecked = !opkSelected.has(opkItems[idx].offer_id);
  opkToggleOne(idx, nextChecked, evt || { shiftKey: false });
}

function opkTogglePageAll(checked) {
  opkItems.forEach(it => {
    if (checked) opkSelected.add(it.offer_id);
    else opkSelected.delete(it.offer_id);
  });
  opkRefreshCheckboxStates();
}

function opkRefreshCheckboxStates() {
  document.querySelectorAll('#opkTableBody tr[data-idx]').forEach(tr => {
    const idx = parseInt(tr.getAttribute('data-idx'), 10);
    const it = opkItems[idx];
    if (!it) return;
    const sel = opkSelected.has(it.offer_id);
    tr.classList.toggle('is-sel', sel);
    const cb = tr.querySelector('input.opk-chk');
    if (cb) cb.checked = sel;
  });
  const allSel = opkItems.length > 0 && opkItems.every(it => opkSelected.has(it.offer_id));
  document.getElementById('opkCheckAllPage').checked = allSel;
  opkUpdateSummary();
}

function opkUpdateSummary() {
  let added = 0, removed = 0;
  opkSelected.forEach(id => { if (!opkOriginal.has(id)) added++; });
  opkOriginal.forEach(id => { if (!opkSelected.has(id)) removed++; });
  document.getElementById('opkSelectionSummary').innerHTML = `
    <span>最终关联：<b>${opkSelected.size}</b> 条报价</span>
    <span style="margin-left:10px;color:#059669;">新增 +${added}</span>
    <span style="margin-left:8px;color:#e11d48;">移除 -${removed}</span>
    <span style="margin-left:10px;font-size:0.72rem;color:var(--text-muted);">（支持 Shift 连选；跨搜索/页签勾选自动保留）</span>
  `;
  document.getElementById('opkSaveBtn').textContent = `保存关联（${opkSelected.size} 条）`;
}

async function opkQuickLinkAllRecommend() {
  if (!opkItems.length) {
    notify('当前没有推荐报价可一键关联，可切换到「搜索报价」手动挑选', 'error');
    return;
  }
  let addedNew = 0;
  opkItems.forEach(it => {
    if (!opkSelected.has(it.offer_id)) { opkSelected.add(it.offer_id); addedNew++; }
  });
  if (addedNew === 0) {
    notify('这些推荐报价已经全部关联过了，无需重复添加');
    return;
  }
  await saveOpkLinks();
}

async function opkParsePaste() {
  const raw = document.getElementById('opkPasteInput').value || '';
  const tokens = raw.split(/[,，;；\s]+/).map(x => x.trim()).filter(Boolean);
  if (!tokens.length) { notify('请先粘贴报价编号', 'error'); return; }
  const resEl = document.getElementById('opkPasteResult');
  const addBtn = document.getElementById('opkAddPasteValidBtn');
  resEl.innerHTML = '正在校验库内报价编号...';
  try {
    const res = await fetch(`/api/case-offers/by-ids?ids=${encodeURIComponent(tokens.slice(0, 500).join(','))}`);
    const d = await res.json();
    opkPasteValidIds = (d.items || []).map(x => x.offer_id);
    opkCacheItems(d.items || []);

    const okHtml = (d.items || []).map(it =>
      `<span class="opk-paste-chip ok" title="客户 ${esc(it.cli_name || '-')} · 报价 ¥${it.offer_price_rmb}">${esc(it.mpn || it.offer_id)} · ${esc(it.offer_id)}</span>`
    ).join('');
    const badHtml = (d.invalid_ids || []).map(x =>
      `<span class="opk-paste-chip bad">${esc(x)}（不存在）</span>`
    ).join('');

    resEl.innerHTML = `
      <div style="margin-bottom:0.35rem;">识别编号共 <b>${d.total_requested}</b> 个：<b style="color:#059669;">有效 ${opkPasteValidIds.length} 个</b>，<b style="color:#e11d48;">无效 ${(d.invalid_ids || []).length} 个</b></div>
      ${okHtml ? `<div style="margin-bottom:0.4rem;"><div style="color:#059669;font-weight:600;margin-bottom:2px;">有效报价预览（含型号）：</div>${okHtml}</div>` : ''}
      ${badHtml ? `<div><div style="color:#e11d48;font-weight:600;margin-bottom:2px;">以下编号在报价库中不存在，保存时会自动忽略，请核对是否抄错：</div>${badHtml}</div>` : ''}
    `;
    if (opkPasteValidIds.length) {
      addBtn.style.display = '';
      addBtn.textContent = `将 ${opkPasteValidIds.length} 条有效报价加入勾选`;
    } else {
      addBtn.style.display = 'none';
    }
  } catch (e) {
    resEl.innerHTML = `<span style="color:#e11d48;">校验失败：${esc(e.message || e)}</span>`;
  }
}

function opkAddPasteValidToSelection() {
  let n = 0;
  opkPasteValidIds.forEach(id => {
    if (!opkSelected.has(id)) { opkSelected.add(id); n++; }
  });
  opkUpdateSummary();
  document.getElementById('opkPasteResult').insertAdjacentHTML('beforeend',
    `<div style="margin-top:0.45rem;color:#059669;font-weight:600;">✅ 已将 ${opkPasteValidIds.length} 条有效报价加入待保存清单（其中新增 ${n} 条），请点击右下角「保存关联」完成写入。</div>`);
}

async function saveOpkLinks() {
  const btn = document.getElementById('opkSaveBtn');
  btn.disabled = true;
  const oldTxt = btn.textContent;
  btn.textContent = '保存中...';
  try {
    const res = await fetch(`/api/case/${encodeURIComponent(opkCaseId)}/update`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ offer_ids: Array.from(opkSelected) })
    });
    const d = await res.json();
    if (!d.success) { notify(d.message || '保存失败', 'error'); return; }
    closeOfferPickerModal();
    const invalid = d.invalid_offer_ids || [];
    notify(invalid.length
      ? `报价关联已保存（共 ${d.case.offer_ids.length} 条；已自动忽略 ${invalid.length} 个库中不存在的编号）`
      : `报价关联已保存，当前共关联 ${d.case.offer_ids.length} 条报价`);
    selectedCaseObj = d.case;
    await selectCase(opkCaseId);
  } catch (e) {
    notify('保存异常：' + (e.message || e), 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = oldTxt;
  }
}

document.addEventListener('input', function (e) {
  if (e.target && e.target.id === 'opkKeyword' && opkTab === 'search') {
    clearTimeout(opkSearchTimer);
    opkSearchTimer = setTimeout(doOpkSearch, 350);
  }
});

async function removeOfferId(caseId, oid) {
  if (!selectedCaseObj) return;
  const next = (selectedCaseObj.offer_ids || []).filter(x => x !== oid);
  await fetch(`/api/case/${encodeURIComponent(caseId)}/update`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ offer_ids: next })
  });
  await selectCase(caseId);
}

async function editOrderNo(caseId) {
  const val = prompt('输入或修改绑定的客户订单号（order_no）：', (selectedCaseObj && selectedCaseObj.order_no) || '');
  if (val === null) return;
  await fetch(`/api/case/${encodeURIComponent(caseId)}/update`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ order_no: val.trim() })
  });
  await selectCase(caseId);
}

async function dispatchTask(caseId) {
  const btn = document.getElementById('dispatchRunBtn');
  const inp = document.getElementById('dispatchNoteInput');
  const instruction = (inp && inp.value || '').trim();
  if (!instruction) { notify('请输入要交给 AI CEO 统筹的任务内容', 'error'); if (inp) inp.focus(); return; }
  btn.disabled = true;
  btn.textContent = 'AI CEO 统筹执行中...';
  try {
    const res = await fetch(`/api/case/${encodeURIComponent(caseId)}/ceo-execute`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ instruction })
    });
    const d = await res.json();
    if (!d.success) notify(d.message || 'AI CEO 执行失败', 'error');
    else notify('AI CEO 已自行拆解并调度下属完成，请按验收方法核对');
    if (inp && d.success) inp.value = '';
    await loadCases();
  } finally {
    btn.disabled = false;
    btn.textContent = '分派给 AI CEO';
  }
}

async function acceptTask(caseId, taskId) {
  const res = await fetch(`/api/case/${encodeURIComponent(caseId)}/task/accept`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ task_id: taskId })
  });
  const d = await res.json();
  if (d.success) { notify('已验收通过'); await loadCases(); }
  else notify(d.message || '验收失败', 'error');
}

async function rejectTask(caseId, taskId) {
  const el = document.getElementById('rej_' + taskId);
  const reason = (el && el.value || '').trim();
  if (!reason) { notify('请先填写打回重做意见', 'error'); if (el) el.focus(); return; }
  const res = await fetch(`/api/case/${encodeURIComponent(caseId)}/task/reject`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ task_id: taskId, reason })
  });
  const d = await res.json();
  if (!d.success) notify(d.message || '打回重做失败', 'error');
  else notify('已打回重做并重新提交待验收');
  await loadCases();
}

async function splitPartialCase(caseId) {
  const offersStr = prompt('输入要拆出成交的报价编号（多个用逗号分隔，可留空）：', (selectedCaseObj && (selectedCaseObj.offer_ids || []).join(',')) || '');
  if (offersStr === null) return;
  const orderNo = prompt('输入新成交订单号（选填）：', '') || '';
  const offer_ids = offersStr.split(/[,，\s]+/).map(x => x.trim()).filter(Boolean);
  const res = await fetch(`/api/case/${encodeURIComponent(caseId)}/split`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ offer_ids, order_no: orderNo.trim() })
  });
  const d = await res.json();
  if (d.success && d.sub_case) {
    selectedCaseId = d.sub_case.case_id;
    notify('已拆出独立成交订单 Case');
    await loadCases();
  }
}

let archivingCaseId = '';
let archiveMode = 'archive';

function openArchiveModal(caseId, mode = 'archive') {
  archivingCaseId = caseId;
  archiveMode = mode === 'close' ? 'close' : 'archive';
  const isClose = archiveMode === 'close';
  const titleEl = document.getElementById('archiveModalTitle');
  if (titleEl) titleEl.textContent = isClose ? '董事长确认关闭（仅需本人同意）' : '董事长确认归档（仅需本人同意）';
  const subEl = document.getElementById('archiveModalRuleTip');
  if (subEl) subEl.textContent = isClose
    ? '关闭后移入「已归档（已关闭归档）」，无需财务或跟单审核。'
    : '归档后移入「已归档（已关闭归档）」，无需财务或跟单审核。';
  const btnSubmit = document.getElementById('archiveSubmitBtn');
  if (btnSubmit) btnSubmit.textContent = isClose ? '确认关闭' : '确认归档';
  const labelEl = document.getElementById('archiveReasonLabel');
  if (labelEl) labelEl.innerHTML = (isClose ? '关闭原因 / 备注' : '归档原因 / 备注') + ' <span style="color:var(--cc-danger);">*</span>';
  const c = selectedCaseObj && selectedCaseObj.case_id === caseId ? selectedCaseObj : null;
  const hint = document.getElementById('archiveCaseHint');
  if (hint) {
    hint.textContent = c
      ? `跟单：${c.case_id} · ${(c.cli_name ? c.cli_name + ' · ' : '')}${c.title}`
      : `跟单：${caseId}`;
  }
  const input = document.getElementById('archiveReasonInput');
  if (input) input.value = '';
  document.getElementById('archiveModal').style.display = 'flex';
  setTimeout(() => { if (input) input.focus(); }, 30);
}

function closeArchiveModal() {
  archivingCaseId = '';
  document.getElementById('archiveModal').style.display = 'none';
}

function fillArchiveReason(text) {
  const input = document.getElementById('archiveReasonInput');
  if (!input) return;
  input.value = text;
  input.focus();
}

async function submitArchiveCase() {
  if (!archivingCaseId) return;
  const input = document.getElementById('archiveReasonInput');
  const reason = (input && input.value || '').trim();
  const isClose = archiveMode === 'close';
  if (!reason) {
    notify(isClose ? '请填写关闭原因/备注' : '请填写归档原因/备注', 'error');
    if (input) input.focus();
    return;
  }
  const btn = document.getElementById('archiveSubmitBtn');
  btn.disabled = true;
  btn.textContent = isClose ? '关闭中...' : '归档中...';
  try {
    const res = await fetch(`/api/case/${encodeURIComponent(archivingCaseId)}/close`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ note: reason, force: true, action: archiveMode })
    });
    const d = await res.json();
    if (!d.success) {
      notify(d.message || (isClose ? '关闭失败' : '归档失败'), 'error');
      return;
    }
    closeArchiveModal();
    notify(d.message || (isClose ? '已关闭并移入「已归档」' : '已归档并加入「已归档」列表'));
    selectedCaseId = '';
    await loadCases();
  } finally {
    btn.disabled = false;
    btn.textContent = isClose ? '确认关闭' : '确认归档';
  }
}

async function addManualNote(caseId) {
  const content = prompt('输入人工跟进记录或社媒新对话摘要：');
  if (!content || !content.trim()) return;
  await fetch(`/api/case/${encodeURIComponent(caseId)}/note`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ content: content.trim() })
  });
  await selectCase(caseId);
}

let restoringCaseId = '';

function openRestoreModal(caseId) {
  restoringCaseId = caseId;
  const c = selectedCaseObj && selectedCaseObj.case_id === caseId ? selectedCaseObj : null;
  const hint = document.getElementById('restoreCaseHint');
  if (hint) {
    hint.textContent = c
      ? `待恢复跟单：${c.case_id} · ${(c.cli_name ? c.cli_name + ' · ' : '')}${c.title}`
      : `待恢复跟单：${caseId}`;
  }
  const input = document.getElementById('restoreReasonInput');
  if (input) input.value = '';
  document.getElementById('restoreModal').style.display = 'flex';
  setTimeout(() => { if (input) input.focus(); }, 30);
}

function closeRestoreModal() {
  restoringCaseId = '';
  document.getElementById('restoreModal').style.display = 'none';
}

function fillRestoreReason(text) {
  const input = document.getElementById('restoreReasonInput');
  if (!input) return;
  input.value = text;
  input.focus();
}

async function submitRestoreCase() {
  if (!restoringCaseId) return;
  const input = document.getElementById('restoreReasonInput');
  const reason = (input && input.value || '').trim();
  if (!reason) {
    notify('请填写恢复原因', 'error');
    if (input) input.focus();
    return;
  }
  const btn = document.getElementById('restoreSubmitBtn');
  btn.disabled = true;
  btn.textContent = '恢复中...';
  try {
    const caseId = restoringCaseId;
    const res = await fetch(`/api/case/${encodeURIComponent(caseId)}/restore`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reason })
    });
    const d = await res.json();
    if (!d.success) {
      notify(d.message || '恢复失败', 'error');
      return;
    }
    closeRestoreModal();
    const ctype = d.case && d.case.case_type ? d.case.case_type : 'order';
    notify(d.message || '已恢复至进行中');
    const targetTab = ctype === 'ops' ? 'ops' : 'order';
    selectedCaseId = caseId;
    switchMainTab(targetTab);
  } catch (e) {
    notify('恢复异常：' + (e.message || e), 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = '确认恢复';
  }
}

async function clearPendingCases() {
  const cntText = document.getElementById('cnt-pending')?.textContent || '0';
  if (Number(cntText) <= 0) {
    notify('待转区当前没有记录');
    return;
  }
  if (!confirm(`确定要一键清空待转区全部 ${cntText} 条待审记录吗？此操作不可恢复（不会影响正式跟单与已归档记录）。`)) return;
  try {
    const res = await fetch('/api/cases/pending/clear', { method: 'POST' });
    const d = await res.json();
    if (d.success) {
      notify(d.message || '待转区已清空');
      await loadCases();
    } else {
      notify(d.message || '清空失败');
    }
  } catch (err) {
    notify('清空请求失败: ' + err.message);
  }
}

async function triggerMailPatrol() {
  const btn = document.getElementById('patrolMailBtn');
  if (btn) {
    btn.disabled = true;
    btn.textContent = '巡查中...';
  }
  try {
    const res = await fetch('/api/case/patrol-mail', { method: 'POST' });
    const d = await res.json();
    const md = d.report_md || d.summary || d.message || '巡查完成';
    if (typeof window.toggleCeoPaneCollapse === 'function') {
      window.toggleCeoPaneCollapse(false);
    }
    if (typeof window.ceoAppendAssistantReport === 'function') {
      window.ceoAppendAssistantReport(md);
    }
    notify(d.summary || d.message || '巡查结果已汇报至左侧 AI CEO 聊天区');
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = '巡查新邮件';
    }
  }
}

/* ==================== AI 员工管理 & 公司业务宪章逻辑 ==================== */
async function loadOverview() {
  const res = await fetch('/api/agents/overview');
  const d = await res.json();
  if (!d.success) return;
  overviewData = d;
  const enabledAgents = (d.agents || []).filter(a => a.is_enabled);
  document.getElementById('cnt-agents').textContent = enabledAgents.length;
  document.getElementById('cnt-charter').textContent = (d.capabilities || []).length;
  const stBtn = document.getElementById('schedToggleBtn');
  if (stBtn) stBtn.textContent = d.scheduler_paused ? '恢复全局定时' : '暂停全局定时';

  const sel = document.getElementById('inDispatchAgent');
  if (sel) {
    const enabled = (d.agents || []).filter(a => a.is_enabled);
    sel.innerHTML = '<option value="">暂不派发（先仅建档）</option>' +
      enabled.map(a => `<option value="${esc(a.agent_id)}">${esc(a.name)}</option>`).join('');
  }
  renderAgentsGrid();
  renderCharter();
}

function getLlmLabel(accId) {
  if (!accId) return '默认（优先 AGY）';
  const a = (overviewData.llm_accounts || []).find(x => x.id === accId);
  return a ? `${a.name} · ${a.model}` : accId;
}

// 6 大 ERP 模块权限映射（底层仍精确映射到具体 MCP 工具，零改表）
const ERP_PERM_MODULES = [
  {
    key: 'mail', icon: '📧', title: '邮件中心', short: '邮件',
    desc: '只读：查邮件与未读数 ｜ 可写：起草/改草稿（自动带签名，永不直发）',
    read: ['mail_list', 'mail_detail', 'mail_unread_count'],
    write: ['mail_draft_create', 'mail_draft_update'],
  },
  {
    key: 'sales', icon: '📋', title: '报价与客户', short: '报价客户',
    desc: '只读：查报价/客户/线索/现货 ｜ 可写：录改报价、出报价单/PI/CI、维护客户',
    read: ['offer_list', 'customer_list', 'customer_profile_read', 'prospect_list', 'contact_list', 'email_template_list', 'platform_price_check'],
    write: ['offer_create', 'offer_update', 'customer_profile_update', 'case_generate_quote_doc', 'case_generate_pi_ci'],
  },
  {
    key: 'buy', icon: '🛒', title: '采购与供应商', short: '采购供应',
    desc: '只读：查采购记录、供应商（含黑名单风控）、三平台现货与汇率',
    read: ['buy_list', 'vendor_list', 'platform_price_check', 'exchange_rates_get'],
    write: [],
  },
  {
    key: 'finance', icon: '💰', title: '订单与财务', short: '订单财务',
    desc: '只读：查客户订单/银行流水/汇率/毛利体检 ｜ 可写：提交财务无误确认',
    read: ['customer_order_list', 'customer_order_detail', 'bank_transaction_list', 'bank_ledger_summary', 'bank_unmatched_list', 'exchange_rates_get', 'case_finance_check'],
    write: ['case_finance_confirm'],
  },
  {
    key: 'case', icon: '📌', title: '跟单与待办', short: '跟单待办',
    desc: '只读：查跟单/8项体检/待办 ｜ 可写：立项进待转区、记时间轴、建待办、跟单确认',
    read: ['case_list', 'case_detail', 'case_tracker_audit', 'todo_list'],
    write: ['case_create_from_intake', 'case_append_event', 'case_tracker_confirm', 'todo_create'],
  },
  {
    key: 'ceo', icon: '👔', title: 'CEO 指挥调度', short: 'CEO调度',
    desc: '只读：查团队花名册 ｜ 可写：调度下属专员执行、向董事长申请资源',
    read: ['agent_list'],
    write: ['delegate_to_employee', 'request_resource_from_chairman'],
  },
];

function getModulePermLevel(mod, toolSet) {
  const hasAnyWrite = (mod.write || []).some(id => toolSet.has(id));
  const hasAnyRead = (mod.read || []).some(id => toolSet.has(id));
  if (hasAnyWrite) return 'write';
  if (hasAnyRead) return 'read';
  return 'off';
}

function renderAgentModuleBadges(allowedTools) {
  const set = new Set(allowedTools || []);
  const badges = [];
  for (const mod of ERP_PERM_MODULES) {
    const lv = getModulePermLevel(mod, set);
    if (lv === 'write') {
      badges.push(`<span class="cc-tag ok">${mod.icon} ${mod.short}(可写)</span>`);
    } else if (lv === 'read') {
      badges.push(`<span class="cc-tag primary">${mod.icon} ${mod.short}(只读)</span>`);
    }
  }
  return badges.length ? badges.join('') : '<span class="cc-tag muted">未分配模块权限</span>';
}

let showDisabledAgents = false;
window.toggleShowDisabledAgents = function () {
  showDisabledAgents = !showDisabledAgents;
  renderAgentsGrid();
};

function renderAgentsGrid() {
  const wrap = document.getElementById('agViewAgents');
  if (!wrap) return;
  const allAgents = overviewData.agents || [];
  const disabledCnt = allAgents.filter(a => !a.is_enabled).length;
  const toggleBtn = document.getElementById('toggleDisabledAgentsBtn');
  if (toggleBtn) {
    if (disabledCnt > 0) {
      toggleBtn.style.display = 'inline-flex';
      toggleBtn.textContent = showDisabledAgents ? `隐藏已停用岗位 (${disabledCnt})` : `显示已停用岗位 (${disabledCnt})`;
    } else {
      toggleBtn.style.display = 'none';
    }
  }
  const visibleAgents = showDisabledAgents ? allAgents : allAgents.filter(a => a.is_enabled);
  const runningSet = new Set(overviewData.running_agent_ids || []);
  wrap.innerHTML = visibleAgents.map((a, idx) => {
    const isRun = runningSet.has(a.agent_id) || a.last_run_status === 'running';
    const timerTxt = !a.timer_enabled
      ? '定时未开（手动/派发）'
      : (a.timer_mode === 'interval' ? `每 ${a.timer_interval_minutes} 分钟` : (a.timer_mode === 'daily' ? `每日 ${a.timer_daily_times}` : '手动'));
    return `
      <div class="cc-agent-card ${!a.is_enabled ? 'disabled' : ''}" style="animation-delay:${Math.min(idx * 35, 280)}ms">
        <div style="display:flex;flex-direction:column;gap:0.48rem;">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:0.4rem;">
            <strong style="font-size:0.95rem;">${esc(a.name)}</strong>
            <span class="cc-tag ${isRun ? 'amber' : (a.is_enabled ? 'ok' : 'muted')}">${isRun ? '<span class="cc-dot pulse"></span>运行中' : (a.is_enabled ? '在岗' : '已停用')}</span>
          </div>
          <div style="font-size:0.8rem;color:var(--text-muted);line-height:1.45;">${esc(a.description || '')}</div>
          <div style="display:flex;flex-wrap:wrap;gap:0.35rem;">
            <span class="cc-tag muted">模型：${esc(getLlmLabel(a.llm_account_id))}</span>
            <span class="cc-tag ${a.timer_enabled ? 'ok' : 'muted'}">定时：${esc(timerTxt)}</span>
          </div>
          <div style="display:flex;flex-wrap:wrap;gap:0.32rem;">
            ${renderAgentModuleBadges(a.allowed_mcp_tools)}
          </div>
          <div class="cc-inset" style="padding:0.48rem 0.65rem;font-size:0.8rem;color:var(--text-muted);">
            <div>上次打卡：${esc(a.last_run_at || '尚未执行')}（累计 ${a.total_runs || 0} 次）</div>
            ${a.last_run_summary ? `<div style="color:var(--text-main);margin-top:3px;">${esc(a.last_run_summary.slice(0, 120))}</div>` : ''}
          </div>
        </div>
        <div style="display:flex;gap:0.4rem;flex-wrap:wrap;padding-top:0.5rem;border-top:1px solid var(--border);">
          <button class="cc-btn primary sm" onclick="openAgentModal('${esc(a.agent_id)}')">分配 MCP / 配置</button>
          <button class="cc-btn sm" onclick="runAgentNow('${esc(a.agent_id)}')">立即执行</button>
          <button class="cc-btn sm" onclick="openLogsModal('${esc(a.agent_id)}', '${esc(a.name)}')">执行日志</button>
        </div>
      </div>`;
  }).join('');
}

function renderCharter() {
  const wrap = document.getElementById('charterContainer');
  if (!wrap) return;
  const depts = overviewData.departments || [];
  const caps = overviewData.capabilities || [];
  const statusMap = {
    active: { txt: '运作中', cls: 'ok' },
    manual: { txt: '人工配合', cls: 'primary' },
    gap: { txt: '待建设缺口', cls: 'warn' },
    disabled: { txt: '已停用', cls: 'muted' },
  };
  wrap.innerHTML = depts.map(d => {
    const items = caps.filter(c => c.dept_code === d.code);
    return `
      <div class="cc-panel">
        <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:0.5rem;flex-wrap:wrap;margin-bottom:0.55rem;">
          <div>
            <strong style="font-size:0.95rem;">${esc(d.name)}</strong>
            <div style="font-size:0.8rem;color:var(--text-muted);margin-top:2px;">业务边界：${esc(d.boundary)}</div>
          </div>
          <button class="cc-btn sm" onclick="openCapModal('', '${esc(d.code)}')">+ 新增能力</button>
        </div>
        <div style="display:flex;flex-direction:column;gap:0.4rem;">
          ${items.map(c => {
            const st = statusMap[c.status] || statusMap.active;
            return `
              <div class="cc-task-row">
                <div style="flex:1;min-width:220px;">
                  <span class="cc-tag ${st.cls}" style="margin-right:6px;">${st.txt}</span>
                  <strong>${esc(c.title)}</strong>
                  <div style="font-size:0.8rem;color:var(--text-muted);margin-top:2px;">${esc(c.description)}</div>
                </div>
                <div style="display:flex;gap:0.35rem;">
                  <button class="cc-btn sm" onclick="openCapModal('${esc(c.cap_id)}')">编辑</button>
                  <button class="cc-btn danger sm" onclick="deleteCap('${esc(c.cap_id)}')">删除</button>
                </div>
              </div>`;
          }).join('')}
        </div>
      </div>`;
  }).join('');
}

function openAgentModal(agentId) {
  editingAgentId = agentId || '';
  const a = agentId ? (overviewData.agents || []).find(x => x.agent_id === agentId) : null;
  document.getElementById('agentModalTitle').textContent = a ? `配置【${a.name}】` : '新建自定义 AI 员工';
  document.getElementById('fDept').innerHTML = (overviewData.departments || []).map(d => `<option value="${esc(d.code)}">${esc(d.name)}</option>`).join('');
  document.getElementById('fLlm').innerHTML = '<option value="">默认（优先 AGY）</option>' +
    (overviewData.llm_accounts || []).map(l => `<option value="${esc(l.id)}">${esc(l.name)} · ${esc(l.model)}</option>`).join('');

  document.getElementById('fName').value = a ? a.name : '';
  document.getElementById('fDept').value = a ? a.dept_code : '0_ceo';
  document.getElementById('fLlm').value = a ? (a.llm_account_id || '') : '';
  document.getElementById('fTimerMode').value = a ? (a.timer_mode || 'manual') : 'manual';
  document.getElementById('fInterval').value = a ? (a.timer_interval_minutes || 15) : 15;
  document.getElementById('fDailyTimes').value = a ? (a.timer_daily_times || '') : '09:00,17:30';
  document.getElementById('fWorkHours').value = a ? (a.work_hours || '08:30-21:00') : '08:30-21:00';
  document.getElementById('fEnabled').checked = a ? !!a.is_enabled : true;
  document.getElementById('fTimerEnabled').checked = a ? !!a.timer_enabled : false;
  document.getElementById('fDesc').value = a ? (a.description || '') : '';
  document.getElementById('fPrompt').value = a ? (a.system_prompt || '') : '';
  document.getElementById('fDeleteBtn').style.display = (a && !a.is_builtin) ? 'inline-flex' : 'none';

  const selectedTools = new Set(a ? (a.allowed_mcp_tools || []) : []);
  const toolMetaMap = {};
  (overviewData.mcp_groups || []).forEach(g => {
    (g.tools || []).forEach(t => { toolMetaMap[t.id] = t; });
  });
  const mappedIds = new Set();
  ERP_PERM_MODULES.forEach(m => {
    (m.read || []).forEach(id => mappedIds.add(id));
    (m.write || []).forEach(id => mappedIds.add(id));
  });

  const renderChkItem = (id, modKey) => {
    const meta = toolMetaMap[id] || { id, label: id, rw: '只读' };
    return `
      <label class="cc-mcp-opt">
        <input type="checkbox" class="ag-mcp-chk" data-mod="${esc(modKey)}" value="${esc(id)}" ${selectedTools.has(id) ? 'checked' : ''} onchange="onSingleMcpChange('${esc(modKey)}')" />
        <span style="flex:1;"><strong>${esc(meta.label)}</strong> <span style="color:var(--text-muted);font-size:0.72rem;">(${esc(id)})</span></span>
        <span class="cc-tag ${meta.rw === '只读' ? 'primary' : (meta.rw === '确认' ? 'ok' : 'amber')}">${esc(meta.rw)}</span>
      </label>`;
  };

  let html = ERP_PERM_MODULES.map(mod => {
    const allIds = Array.from(new Set([...(mod.read || []), ...(mod.write || [])]));
    const hasWrite = (mod.write || []).length > 0;
    const lv = getModulePermLevel(mod, selectedTools);
    return `
      <div class="cc-perm-mod" data-perm-mod="${esc(mod.key)}">
        <div class="cc-perm-mod-head">
          <div style="flex:1;min-width:180px;">
            <div class="cc-perm-mod-title">${mod.icon} ${esc(mod.title)}</div>
            <div class="cc-perm-mod-sub">${esc(mod.desc)}</div>
          </div>
          <div style="display:flex;align-items:center;gap:0.45rem;">
            <div class="cc-seg-group" id="seg_${esc(mod.key)}">
              <button type="button" class="cc-seg-btn ${lv === 'off' ? 'active-off' : ''}" data-lv="off" onclick="setModulePerm('${esc(mod.key)}','off')">关闭</button>
              <button type="button" class="cc-seg-btn ${lv === 'read' ? 'active-read' : ''}" data-lv="read" onclick="setModulePerm('${esc(mod.key)}','read')">只读</button>
              ${hasWrite ? `<button type="button" class="cc-seg-btn ${lv === 'write' ? 'active-write' : ''}" data-lv="write" onclick="setModulePerm('${esc(mod.key)}','write')">可写</button>` : ''}
            </div>
            <button type="button" class="cc-btn sm" style="padding:3px 7px;font-size:0.72rem;" onclick="togglePermDetail('${esc(mod.key)}', this)">细项 ▾</button>
          </div>
        </div>
        <div class="cc-perm-detail" id="permDetail_${esc(mod.key)}">
          <div class="cc-mcp-grid">${allIds.map(id => renderChkItem(id, mod.key)).join('')}</div>
        </div>
      </div>`;
  }).join('');

  // 兜底保留未归类的扩展 MCP 工具
  const extraTools = Object.keys(toolMetaMap).filter(id => !mappedIds.has(id));
  if (extraTools.length) {
    html += `
      <div class="cc-perm-mod">
        <div class="cc-perm-mod-head">
          <div class="cc-perm-mod-title">🧩 其他扩展工具 (${extraTools.length})</div>
          <button type="button" class="cc-btn sm" style="padding:3px 7px;font-size:0.72rem;" onclick="togglePermDetail('_extra', this)">细项 ▾</button>
        </div>
        <div class="cc-perm-detail" id="permDetail__extra">
          <div class="cc-mcp-grid">${extraTools.map(id => renderChkItem(id, '_extra')).join('')}</div>
        </div>
      </div>`;
  }

  document.getElementById('fMcpGroups').innerHTML = html;
  updateMcpCount();
  onTimerModeChange();
  document.getElementById('agentModal').style.display = 'flex';
}

window.togglePermDetail = function (modKey, btn) {
  const el = document.getElementById(`permDetail_${modKey}`);
  if (!el) return;
  const open = el.classList.toggle('open');
  if (btn) btn.textContent = open ? '收起 ▴' : '细项 ▾';
};

function syncModuleSegUI(modKey) {
  const mod = ERP_PERM_MODULES.find(m => m.key === modKey);
  const seg = document.getElementById(`seg_${modKey}`);
  if (!mod || !seg) return;
  const checkedSet = new Set(Array.from(document.querySelectorAll('.ag-mcp-chk:checked')).map(el => el.value));
  const lv = getModulePermLevel(mod, checkedSet);
  seg.querySelectorAll('.cc-seg-btn').forEach(btn => {
    const bLv = btn.getAttribute('data-lv');
    btn.classList.remove('active-off', 'active-read', 'active-write');
    if (bLv === lv) btn.classList.add(`active-${lv}`);
  });
}

window.setModulePerm = function (modKey, level) {
  const mod = ERP_PERM_MODULES.find(m => m.key === modKey);
  if (!mod) return;
  const readSet = new Set(mod.read || []);
  const writeSet = new Set(mod.write || []);
  const allModIds = new Set([...readSet, ...writeSet]);
  document.querySelectorAll('.ag-mcp-chk').forEach(cb => {
    if (!allModIds.has(cb.value)) return;
    if (level === 'off') cb.checked = false;
    else if (level === 'read') cb.checked = readSet.has(cb.value);
    else if (level === 'write') cb.checked = true;
  });
  ERP_PERM_MODULES.forEach(m => syncModuleSegUI(m.key));
  updateMcpCount();
};

window.onSingleMcpChange = function () {
  ERP_PERM_MODULES.forEach(m => syncModuleSegUI(m.key));
  updateMcpCount();
};

function closeAgentModal() { document.getElementById('agentModal').style.display = 'none'; }
function updateMcpCount() {
  const uniq = new Set(Array.from(document.querySelectorAll('.ag-mcp-chk:checked')).map(el => el.value));
  document.getElementById('mcpSelCount').textContent = `已勾选 ${uniq.size} 项底层权限`;
}
function onTimerModeChange() {
  const mode = document.getElementById('fTimerMode').value;
  document.getElementById('fIntervalWrap').style.opacity = mode === 'interval' ? '1' : '0.45';
  document.getElementById('fDailyWrap').style.opacity = mode === 'daily' ? '1' : '0.45';
}

async function saveAgentForm() {
  const payload = {
    name: document.getElementById('fName').value.trim(),
    dept_code: document.getElementById('fDept').value,
    avatar: '',
    llm_account_id: document.getElementById('fLlm').value,
    timer_mode: document.getElementById('fTimerMode').value,
    timer_interval_minutes: parseInt(document.getElementById('fInterval').value || '15', 10),
    timer_daily_times: document.getElementById('fDailyTimes').value.trim(),
    work_hours: document.getElementById('fWorkHours').value.trim(),
    is_enabled: document.getElementById('fEnabled').checked,
    timer_enabled: document.getElementById('fTimerEnabled').checked,
    description: document.getElementById('fDesc').value.trim(),
    system_prompt: document.getElementById('fPrompt').value.trim(),
    allowed_mcp_tools: Array.from(new Set(Array.from(document.querySelectorAll('.ag-mcp-chk:checked')).map(el => el.value))),
  };
  const url = editingAgentId ? `/api/agents/${encodeURIComponent(editingAgentId)}/update` : '/api/agents/create';
  const res = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
  const d = await res.json();
  if (!d.success) { notify(d.message || '保存失败', 'error'); return; }
  closeAgentModal();
  notify('AI 员工配置与 MCP 权限已保存生效');
  await loadOverview();
}

async function deleteCurrentAgent() {
  if (!editingAgentId || !confirm('确认删除该自定义 AI 员工？')) return;
  const res = await fetch(`/api/agents/${encodeURIComponent(editingAgentId)}`, { method: 'DELETE' });
  const d = await res.json();
  if (!d.success) { notify(d.message || '删除失败', 'error'); return; }
  closeAgentModal();
  notify('已删除自定义员工');
  await loadOverview();
}

async function runAgentNow(agentId) {
  const res = await fetch(`/api/agents/${encodeURIComponent(agentId)}/run-now`, { method: 'POST' });
  const d = await res.json();
  notify(d.message || '已在后台触发执行');
  setTimeout(loadOverview, 1500);
}

async function openLogsModal(agentId, name) {
  document.getElementById('logsModalTitle').textContent = `${name} · 打卡与 MCP 调用日志`;
  document.getElementById('logsModal').style.display = 'flex';
  const body = document.getElementById('logsModalBody');
  body.innerHTML = '<div style="font-size:0.85rem;color:var(--text-muted);">加载中...</div>';
  const res = await fetch(`/api/agents/${encodeURIComponent(agentId)}/logs`);
  const d = await res.json();
  const logs = d.logs || [];
  if (!logs.length) { body.innerHTML = '<div style="color:var(--text-muted);font-size:0.85rem;">暂无执行记录</div>'; return; }
  body.innerHTML = logs.map(l => `
    <div class="cc-inset">
      <div style="display:flex;justify-content:space-between;gap:0.5rem;flex-wrap:wrap;margin-bottom:0.25rem;">
        <div>
          <span class="cc-tag ${l.status === 'success' ? 'ok' : (l.status === 'running' ? 'amber' : 'warn')}">${esc(l.status)}</span>
          <strong style="margin-left:5px;font-size:0.82rem;">触发：${esc(l.trigger_type)}</strong>
          ${l.llm_model ? `<span class="cc-mono-id" style="margin-left:5px;">(${esc(l.llm_model)} · ${l.latency_ms}ms)</span>` : ''}
        </div>
        <span class="cc-mono-id">${esc(l.started_at)}</span>
      </div>
      <div style="white-space:pre-wrap;line-height:1.5;font-size:0.82rem;">${esc(l.summary || '')}</div>
      ${(l.mcp_calls || []).length ? `<div class="cc-mono-id" style="margin-top:4px;">调用 MCP：${esc(l.mcp_calls.map(x => x.tool).join(', '))}</div>` : ''}
    </div>`).join('');
}

async function toggleScheduler() {
  await fetch('/api/agents/scheduler/toggle', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ paused: !overviewData.scheduler_paused })
  });
  await loadOverview();
}

function openCapModal(capId, presetDept) {
  editingCapId = capId || '';
  const c = capId ? (overviewData.capabilities || []).find(x => x.cap_id === capId) : null;
  document.getElementById('capModalTitle').textContent = c ? '编辑岗位业务能力' : '新增岗位业务能力';
  document.getElementById('cDept').innerHTML = (overviewData.departments || []).map(d => `<option value="${esc(d.code)}">${esc(d.name)}</option>`).join('');
  document.getElementById('cDept').value = c ? c.dept_code : (presetDept || '0_ceo');
  document.getElementById('cStatus').value = c ? c.status : 'active';
  document.getElementById('cTitle').value = c ? c.title : '';
  document.getElementById('cDesc').value = c ? (c.description || '') : '';
  document.getElementById('capModal').style.display = 'flex';
}

async function saveCapForm() {
  const payload = {
    dept_code: document.getElementById('cDept').value,
    status: document.getElementById('cStatus').value,
    title: document.getElementById('cTitle').value.trim(),
    description: document.getElementById('cDesc').value.trim(),
  };
  const url = editingCapId ? `/api/biz-capabilities/${encodeURIComponent(editingCapId)}/update` : '/api/biz-capabilities/create';
  const res = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
  const d = await res.json();
  if (!d.success) { notify(d.message || '保存失败', 'error'); return; }
  document.getElementById('capModal').style.display = 'none';
  notify('业务宪章已更新，实时同步至对应 AI 员工');
  await loadOverview();
}

async function deleteCap(capId) {
  if (!confirm('确认删除该业务能力项？')) return;
  await fetch(`/api/biz-capabilities/${encodeURIComponent(capId)}`, { method: 'DELETE' });
  notify('已删除能力项');
  await loadOverview();
}

async function approveRunTask(caseId, taskId, btnEl) {
  if (btnEl) { btnEl.disabled = true; btnEl.textContent = '已批准，Agent 执行中...'; }
  try {
    const res = await fetch(`/api/case/${encodeURIComponent(caseId)}/task/approve-run`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ task_id: taskId })
    });
    const d = await res.json();
    if (!d.success) notify(d.message || '执行失败', 'error');
    else notify(`${d.agent_name || 'AI 员工'} 已完成作业，请验收`);
    await loadCases();
  } catch (e) {
    notify('执行异常: ' + e.message, 'error');
    if (btnEl) { btnEl.disabled = false; btnEl.textContent = '批准执行'; }
  }
}

async function cancelProposedTask(caseId, taskId) {
  const reason = prompt('输入驳回取消原因（可选）：', '');
  if (reason === null) return;
  const res = await fetch(`/api/case/${encodeURIComponent(caseId)}/task/cancel`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ task_id: taskId, reason })
  });
  const d = await res.json();
  notify(d.message || (d.success ? '已驳回取消' : '操作失败'), d.success ? 'success' : 'error');
  await loadCases();
}

document.addEventListener('DOMContentLoaded', async () => {
  if (typeof window.initCeoChat === 'function') window.initCeoChat();
  await loadOverview();
  const params = new URLSearchParams(window.location.search);
  const openCaseId = (params.get('open_case') || params.get('case_id') || '').trim();
  if (openCaseId) {
    try {
      const r = await fetch(`/api/case/${encodeURIComponent(openCaseId)}`);
      const d = await r.json();
      if (d.success && d.case) {
        const tab = d.case.status === 'pending_review' ? 'pending' : (d.case.status === 'closed' ? 'archived' : 'work');
        const searchInput = document.getElementById('ccSearch');
        if (searchInput) searchInput.value = openCaseId;
        switchMainTab(tab);
        await loadCases();
        await selectCase(openCaseId);
        return;
      }
    } catch (_) {}
  }
  const urlTab = params.get('tab');
  if (urlTab && ['ceo', 'work', 'order', 'ops', 'pending', 'archived', 'agents', 'charter'].includes(urlTab)) {
    switchMainTab(urlTab);
  } else {
    switchMainTab('work');
  }
});
