/* UniUltra 全生命周期跟单中心 · 四合一统一工作台（无 Emoji，字体比例对齐报价订单） */
const ORDER_FUNNEL_STAGES = [
  { id: 'inquiry', label: '1. 询价' },
  { id: 'order', label: '2. 下单' },
  { id: 'payment', label: '3. 收款' },
  { id: 'purchase', label: '4. 采购' },
  { id: 'warehouse', label: '5. 入库' },
  { id: 'shipping', label: '6. 发货' },
  { id: 'rma', label: '7. 退款退货' },
  { id: 'accepted', label: '8. 验收通过' },
];

let activeMainTab = 'order'; // order | ops | agents | charter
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

/* ==================== 顶部四 Tab 切换 ==================== */
function switchMainTab(tab) {
  activeMainTab = tab;
  activeStageFilter = '';
  ['pending', 'order', 'ops', 'archived', 'agents', 'charter'].forEach(k => {
    const btn = document.getElementById('tab-' + k);
    if (btn) btn.classList.toggle('active', k === tab);
  });

  const isCaseView = tab === 'pending' || tab === 'order' || tab === 'ops' || tab === 'archived';
  document.getElementById('ccCaseToolbar').style.display = isCaseView ? 'flex' : 'none';
  document.getElementById('orderStageFunnel').style.display = tab === 'order' ? 'grid' : 'none';
  document.getElementById('ccCaseWorkspace').style.display = isCaseView ? 'grid' : 'none';
  document.getElementById('ccAgentsWorkspace').style.display = tab === 'agents' ? 'flex' : 'none';
  document.getElementById('ccCharterWorkspace').style.display = tab === 'charter' ? 'flex' : 'none';

  const statusSel = document.getElementById('ccStatusFilter');
  if (statusSel) {
    statusSel.style.display = (tab === 'archived' || tab === 'pending') ? 'none' : '';
  }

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
  const ctype = (isArchivedTab || isPendingTab) ? '' : (activeMainTab === 'ops' ? 'ops' : 'order_all');
  const params = new URLSearchParams({ status, search: q });
  if (ctype) params.set('case_type', ctype);
  if (activeStageFilter && activeMainTab === 'order') params.set('stage', activeStageFilter);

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
  document.getElementById('cnt-order').textContent = stats.order_active ?? 0;
  document.getElementById('cnt-ops').textContent = stats.ops_active ?? 0;
  const archEl = document.getElementById('cnt-archived');
  if (archEl) archEl.textContent = stats.archived_total ?? 0;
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
        <div style="font-size:0.8rem;margin-top:0.35rem;">点击右上角 <strong>「+ 录 Case」</strong> 粘贴社媒需求/交办专项，或点击 <strong>「巡查新邮件」</strong> 自动发现。</div>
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
    const stLbl = (stages.find(s => s.id === c.stage) || {}).label || c.stage;
    const isOrder = c.case_type !== 'ops';
    const finBadge = !isOrder ? '' : (c.finance_status === 'warn'
      ? '<span class="cc-tag warn">财务红灯</span>'
      : (c.finance_confirmed ? '<span class="cc-tag ok">财务确认</span>' : '<span class="cc-tag muted">待财务</span>'));
    const trkBadge = (isOrder && c.tracker_confirmed) ? '<span class="cc-tag ok">跟单确认</span>' : '';
    const revBadge = c.pending_review_count > 0 ? `<span class="cc-tag amber"><span class="cc-dot pulse"></span>${c.pending_review_count} 待验收</span>` : '';
    return `
      <div class="cc-case-card ${c.case_id === selectedCaseId ? 'selected' : ''}" style="animation-delay:${Math.min(idx * 35, 240)}ms" onclick="selectCase('${esc(c.case_id)}')">
        <div class="cc-case-top">
          <div style="display:flex;align-items:center;gap:0.4rem;min-width:0;">
            <span class="cc-channel">${esc(c.source_channel || '手动')}</span>
            <strong class="cc-case-client">${esc(c.cli_name || c.case_id)}</strong>
          </div>
          <span class="cc-stage-badge ${c.status === 'closed' ? 'closed' : ''}">${c.status === 'closed' ? '已关闭' : esc(stLbl)}</span>
        </div>
        <div class="cc-case-title">${esc(c.title)}</div>
        <div class="cc-case-foot">
          <div style="display:flex;flex-wrap:wrap;gap:0.3rem;">${revBadge}${finBadge}${trkBadge}</div>
          <span class="cc-mono-id">${esc(c.case_id)}</span>
        </div>
        ${activeMainTab === 'archived' ? `<div style="margin-top:0.45rem;text-align:right;"><button type="button" class="cc-btn sm" onclick="event.stopPropagation();openRestoreModal('${esc(c.case_id)}')">↩ 恢复归档</button></div>` : ''}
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
  const curIdx = stages.findIndex(s => s.id === c.stage);
  const curStageLbl = (stages[curIdx] || stages[0] || { label: c.stage }).label;
  const tasks = c.tasks || [];
  const pendingTasks = tasks.filter(t => t.status === 'pending_review');
  const allAccepted = tasks.length > 0 && tasks.every(t => t.status === 'accepted');
  const isOrder = c.case_type !== 'ops';
  const canClose = c.status !== 'closed' && allAccepted && (!isOrder || (c.tracker_confirmed === 1 && c.finance_confirmed === 1));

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
            ${c.status !== 'closed' ? `<button class="cc-btn ${canClose || c.stage === 'accepted' || c.stage === 'done' ? 'success' : ''}" onclick="openArchiveModal('${esc(c.case_id)}')">一键归档</button>` : ''}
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

      <!-- 阶段进度条（单单支持董事长手动加减节点 + 点击切换） -->
      <div class="cc-section">
        <div class="cc-section-head">
          <span>阶段节点（点击切换当前阶段 · 点 × 移除 · 点 + 新增节点）</span>
          <button class="cc-btn sm" onclick="addStagePrompt('${esc(c.case_id)}')">+ 加节点</button>
        </div>
        <div class="cc-stage-rail">
          ${stages.map((st, idx) => `
            <div class="cc-stage-chip ${idx < curIdx ? 'done' : (idx === curIdx ? 'current' : '')}">
              <button type="button" onclick="setCaseStage('${esc(c.case_id)}', '${esc(st.id)}')">${idx + 1}. ${esc(st.label)}</button>
              ${stages.length > 2 ? `<button type="button" class="rm" title="移除节点" onclick="removeCaseStage('${esc(c.case_id)}', '${esc(st.id)}')">×</button>` : ''}
            </div>`).join('')}
        </div>
      </div>

      <!-- 关联报价编号 -->
      ${isOrder ? `
      <div class="cc-inset">
        <div class="cc-section-head" style="margin-bottom:0.4rem;">
          <strong>关联询价/报价编号（${(c.offer_ids || []).length} 个 · 财务毛利与跟单体检权威基准）</strong>
          <button class="cc-btn sm" onclick="addOfferIdPrompt('${esc(c.case_id)}')">+ 添加报价编号</button>
        </div>
        <div style="display:flex;flex-wrap:wrap;gap:0.35rem;">
          ${(c.offer_ids || []).length ? (c.offer_ids || []).map(oid => `
            <span class="cc-offer-chip">
              ${esc(oid)}
              <button type="button" onclick="removeOfferId('${esc(c.case_id)}', '${esc(oid)}')" title="移除">×</button>
            </span>`).join('') : '<span style="font-size:0.8rem;color:var(--text-muted);">尚未关联报价编号，点击右侧「+ 添加报价编号」绑定</span>'}
        </div>
      </div>` : ''}

      <!-- 财务标准核算红绿灯报告 -->
      ${isOrder ? `
      <div class="cc-finance-banner ${c.finance_status === 'warn' ? 'warn' : (c.finance_status === 'ok' ? 'ok' : '')}">
        <div style="font-size:0.8rem;font-weight:700;margin-bottom:0.2rem;">5. 财务 Agent 标准核算报告（毛利红线 5% · 只算账汇报，由董事长拍板）</div>
        <div style="font-size:0.82rem;line-height:1.5;">${esc(c.finance_report || '尚未触发财务核算，可派发给「5. 财务」运行标准核验。')}</div>
      </div>` : ''}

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
        <div style="display:flex;flex-wrap:wrap;gap:0.45rem;align-items:center;">
          <input id="rej_${esc(t.id)}" class="cc-input" style="flex:1;min-width:200px;" placeholder="如不满意，填写打回重做要求..." />
          <button class="cc-btn danger" onclick="rejectTask('${esc(c.case_id)}', '${esc(t.id)}')">打回重做 (v${(t.version || 1) + 1})</button>
          <button class="cc-btn success" onclick="acceptTask('${esc(c.case_id)}', '${esc(t.id)}')">验收通过</button>
        </div>
      </div>`).join('')}

      <!-- 任务清单 -->
      <div class="cc-section">
        <div class="cc-section-head"><span>本单任务记录（共 ${tasks.length} 项 · 标注完成阶段与验收状态）</span></div>
        <div style="display:flex;flex-direction:column;gap:0.4rem;">
          ${tasks.length ? tasks.map(t => `
            <div class="cc-task-row">
              <div style="flex:1;min-width:200px;">
                <span class="cc-tag primary">[${esc(t.stage)}]</span>
                <strong style="margin:0 5px;">${esc(t.agent_name)}</strong>
                <span style="color:var(--text-muted);">v${t.version || 1} · ${esc((t.summary || '').slice(0, 120))}</span>
              </div>
              <span class="cc-tag ${t.status === 'accepted' ? 'ok' : 'amber'}">${t.status === 'accepted' ? '已验收通过' : '待验收'}</span>
            </div>`).join('') : '<div class="cc-inset" style="font-size:0.8rem;color:var(--text-muted);">暂未派发任务，可在下方持续派发多个任务给对应 AI 员工。</div>'}
        </div>
      </div>

      ${c.status !== 'pending_review' ? `
      <!-- 董事长派发区 -->
      <div class="cc-dispatch-card">
        <div class="cc-section-head" style="margin-bottom:0.45rem;">
          <strong style="color:var(--text-main);">董事长派发任务（自动记录归属当前阶段：【${esc(curStageLbl)}】）</strong>
          <span style="font-size:0.75rem;color:var(--text-muted);">严格仅通过该员工已勾选的 MCP 工具执行</span>
        </div>
        <div class="cc-dispatch-grid">
          <select id="dispatchAgentSel" class="cc-input">${agentOptions}</select>
          <input id="dispatchNoteInput" class="cc-input" placeholder="输入董事长批示（如：查三平台国内现货 / 核算毛利并提交财务确认 / 跑8项体检）" />
          <button id="dispatchRunBtn" class="cc-btn primary" onclick="dispatchTask('${esc(c.case_id)}')">派发</button>
        </div>
      </div>

      <!-- 三门禁关闭条 -->
      <div class="cc-gate-bar">
        <div style="display:flex;flex-wrap:wrap;gap:0.7rem;align-items:center;font-size:0.8rem;">
          <strong>${isOrder ? '关闭三门禁' : '归档门禁'}：</strong>
          <span class="cc-gate-item ${allAccepted ? 'ok' : 'wait'}">${allAccepted ? '[已通过] 全部任务验收' : '[未完成] 尚有未验收/未派发任务'}</span>
          ${isOrder ? `<span class="cc-gate-item ${c.tracker_confirmed ? 'ok' : ''}">${c.tracker_confirmed ? '[已通过] 跟单员 MCP 确认' : '[待确认] 跟单员 MCP 确认'}</span>` : ''}
          ${isOrder ? `<span class="cc-gate-item ${c.finance_confirmed ? 'ok' : ''}">${c.finance_confirmed ? '[已通过] 财务 MCP 确认' : '[待确认] 财务 MCP 确认'}</span>` : ''}
        </div>
        <button class="cc-btn ${c.status === 'closed' ? '' : (canClose ? 'success' : 'primary')}" ${c.status === 'closed' ? 'disabled' : ''} onclick="openArchiveModal('${esc(c.case_id)}')">
          ${c.status === 'closed' ? '已归档' : (canClose ? '归档（加入已归档）' : '一键归档（需填原因）')}
        </button>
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
  const res = await fetch(`/api/case/${encodeURIComponent(caseId)}/update`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ stage: stageId })
  });
  if ((await res.json()).success) await loadCases();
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

async function addOfferIdPrompt(caseId) {
  if (!selectedCaseObj) return;
  const raw = prompt('输入要关联的报价编号（多个用逗号分隔）：');
  if (!raw || !raw.trim()) return;
  const set = new Set(selectedCaseObj.offer_ids || []);
  raw.split(/[,，\s]+/).map(x => x.trim()).filter(Boolean).forEach(x => set.add(x));
  await fetch(`/api/case/${encodeURIComponent(caseId)}/update`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ offer_ids: Array.from(set) })
  });
  await selectCase(caseId);
}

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
  const agentId = document.getElementById('dispatchAgentSel').value;
  const instruction = document.getElementById('dispatchNoteInput').value.trim();
  if (!agentId) return;
  btn.disabled = true;
  btn.textContent = '执行中...';
  try {
    const res = await fetch(`/api/case/${encodeURIComponent(caseId)}/dispatch`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ agent_id: agentId, instruction })
    });
    const d = await res.json();
    if (!d.success) notify(d.message || '派发执行失败', 'error');
    else notify('AI 员工已通过 MCP 完成作业，请验收');
    await loadCases();
  } finally {
    btn.disabled = false;
    btn.textContent = '派发';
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

function openArchiveModal(caseId) {
  archivingCaseId = caseId;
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
  if (!reason) {
    notify('请填写归档原因/备注', 'error');
    if (input) input.focus();
    return;
  }
  const btn = document.getElementById('archiveSubmitBtn');
  btn.disabled = true;
  btn.textContent = '归档中...';
  try {
    const res = await fetch(`/api/case/${encodeURIComponent(archivingCaseId)}/close`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ note: reason, force: true })
    });
    const d = await res.json();
    if (!d.success) {
      notify(d.message || '归档失败', 'error');
      return;
    }
    closeArchiveModal();
    notify('已归档并加入「已归档」列表');
    selectedCaseId = '';
    await loadCases();
  } finally {
    btn.disabled = false;
    btn.textContent = '确认归档';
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

async function triggerMailPatrol() {
  const btn = document.getElementById('patrolMailBtn');
  btn.disabled = true;
  btn.textContent = '巡查中...';
  try {
    const res = await fetch('/api/case/patrol-mail', { method: 'POST' });
    const d = await res.json();
    notify(d.summary || d.message || '巡查完成');
    if (d.created > 0 && activeMainTab !== 'pending') {
      switchMainTab('pending');
    } else {
      await loadCases();
    }
  } finally {
    btn.disabled = false;
    btn.textContent = '巡查新邮件';
  }
}

/* ==================== AI 员工管理 & 公司业务宪章逻辑 ==================== */
async function loadOverview() {
  const res = await fetch('/api/agents/overview');
  const d = await res.json();
  if (!d.success) return;
  overviewData = d;
  document.getElementById('cnt-agents').textContent = (d.agents || []).length;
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

function renderAgentsGrid() {
  const wrap = document.getElementById('agViewAgents');
  if (!wrap) return;
  const runningSet = new Set(overviewData.running_agent_ids || []);
  wrap.innerHTML = (overviewData.agents || []).map((a, idx) => {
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
            <span class="cc-tag primary">已授权 ${(a.allowed_mcp_tools || []).length} 个 MCP</span>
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
  document.getElementById('fMcpGroups').innerHTML = (overviewData.mcp_groups || []).map(g => `
    <div class="cc-inset" style="margin-bottom:0.55rem;">
      <div style="font-size:0.82rem;font-weight:700;margin-bottom:0.4rem;">${esc(g.group)}</div>
      <div class="cc-mcp-grid">
        ${(g.tools || []).map(t => `
          <label class="cc-mcp-opt">
            <input type="checkbox" class="ag-mcp-chk" value="${esc(t.id)}" ${selectedTools.has(t.id) ? 'checked' : ''} onchange="updateMcpCount()" />
            <span style="flex:1;"><strong>${esc(t.id)}</strong> · ${esc(t.label)}</span>
            <span class="cc-tag ${t.rw === '只读' ? 'primary' : (t.rw === '确认' ? 'ok' : 'amber')}">${esc(t.rw)}</span>
          </label>`).join('')}
      </div>
    </div>`).join('');
  updateMcpCount();
  onTimerModeChange();
  document.getElementById('agentModal').style.display = 'flex';
}

function closeAgentModal() { document.getElementById('agentModal').style.display = 'none'; }
function updateMcpCount() {
  document.getElementById('mcpSelCount').textContent = `已勾选 ${document.querySelectorAll('.ag-mcp-chk:checked').length} 个 MCP 工具`;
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
    allowed_mcp_tools: Array.from(document.querySelectorAll('.ag-mcp-chk:checked')).map(el => el.value),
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

document.addEventListener('DOMContentLoaded', async () => {
  await loadOverview();
  const urlTab = new URLSearchParams(window.location.search).get('tab');
  if (urlTab && ['order', 'ops', 'archived', 'agents', 'charter'].includes(urlTab)) {
    switchMainTab(urlTab);
  } else {
    await loadCases();
  }
});
