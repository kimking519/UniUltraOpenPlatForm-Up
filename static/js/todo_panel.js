/**
 * 任务管理面板前端交互逻辑（嵌入总控制台空白区）
 * 支持：五态分区、主工作台/归档库切换、一级父子缩进、逐个敲入步骤、单击移动 👈 游标、双击原地编辑、排序与搜索
 */
(function () {
    const state = {
        view: 'active',      // 'active' | 'archive'
        keyword: '',
        items: [],
        counts: {
            active: 0, archive: 0,
            not_started: 0, urgent: 0, normal: 0,
            in_progress: 0, long_term: 0,
            completed: 0, abandoned: 0,
        },
        addingTop: false,    // 顶部统一新建栏显隐
        createStatus: 'in_progress',
        createUrgent: 1,     // 切至未开始时默认紧急
        addingChildFor: null, // parent_id | null
        addingStepFor: null,  // { taskId, insertIndex } | null
        editingTitleId: null, // task_id | null
        editingStep: null,    // { taskId, index } | null
    };
    let stepClickTimer = null;
    let isSubmittingStep = false;
    let isSavingInline = false;
    let isCreatingTask = false;

    const $ = (id) => document.getElementById(id);

    function esc(str) {
        return String(str ?? '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function fmtShortDate(dtStr) {
        if (!dtStr) return '-';
        // 'YYYY-MM-DD HH:MM:SS' -> 'MM-DD HH:MM'
        return dtStr.length >= 16 ? dtStr.slice(5, 16) : dtStr;
    }

    function renderDatesBadge(item) {
        const createdFull = item.created_at || '-';
        const statusFull = item.status_updated_at || item.created_at || '-';
        return `
            <div class="todo-item-dates" title="创建时间: ${esc(createdFull)}&#10;最后状态变更: ${esc(statusFull)}">
                <span class="todo-date-chip"><span class="todo-date-label">创建</span>${esc(fmtShortDate(createdFull))}</span>
                <span class="todo-date-chip"><span class="todo-date-label">变更</span>${esc(fmtShortDate(statusFull))}</span>
            </div>
        `;
    }

    function notify(msg, type = 'success') {
        if (typeof Toast !== 'undefined' && Toast[type]) {
            Toast[type](msg);
        }
    }

    async function apiRequest(url, options = {}) {
        const res = await fetch(url, {
            headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
            ...options,
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok || data.success === false) {
            throw new Error(data.message || `请求失败 (${res.status})`);
        }
        return data;
    }

    async function loadTasks() {
        try {
            const params = new URLSearchParams({ view: state.view });
            if (state.keyword.trim()) params.set('keyword', state.keyword.trim());
            const data = await apiRequest(`/api/todo/list?${params.toString()}`);
            state.items = data.items || [];
            state.counts = data.counts || state.counts;
            render();
        } catch (err) {
            notify(err.message || '加载任务失败', 'error');
        }
    }

    function findTask(taskId) {
        for (const p of state.items) {
            if (p.task_id === taskId) return p;
            for (const c of p.children || []) {
                if (c.task_id === taskId) return c;
            }
        }
        return null;
    }

    // ============ 渲染逻辑 ============

    function render() {
        const activeBadge = $('todo-count-active');
        const archiveBadge = $('todo-count-archive');
        if (activeBadge) activeBadge.textContent = state.counts.active ?? 0;
        if (archiveBadge) archiveBadge.textContent = state.counts.archive ?? 0;

        document.querySelectorAll('.todo-view-tab').forEach((btn) => {
            const isActive = btn.dataset.view === state.view;
            btn.classList.toggle('active', isActive);
            btn.setAttribute('aria-selected', isActive ? 'true' : 'false');
        });

        const topCreateSlot = $('todo-top-create-slot');
        if (topCreateSlot) {
            topCreateSlot.innerHTML = state.addingTop ? renderTopCreateBar() : '';
        }

        const container = $('todo-sections');
        if (!container) return;

        if (state.view === 'active') {
            const notStartedUrgent = state.items.filter((x) => x.status === 'not_started' && x.is_urgent === 1);
            const notStartedNormal = state.items.filter((x) => x.status === 'not_started' && x.is_urgent !== 1);
            const notStartedAll = [...notStartedUrgent, ...notStartedNormal];
            const inProgressItems = state.items.filter((x) => x.status === 'in_progress');
            const longTermItems = state.items.filter((x) => x.status === 'long_term');

            container.innerHTML = [
                renderTaskSection('not_started', '1 · 未开始', notStartedAll, '暂无未开始任务，点击顶部「+ 新建任务」添加', notStartedUrgent.length),
                renderTaskSection('in_progress', '2 · 进行中', inProgressItems, '当前无进行中任务，可从上方一键移入或顶部新建'),
                renderTaskSection('long_term', '3 · 长期化', longTermItems, '当前无长期化任务，点击顶部「+ 新建任务」添加'),
            ].join('');
        } else {
            const completedItems = state.items.filter((x) => x.status === 'completed');
            const abandonedItems = state.items.filter((x) => x.status === 'abandoned');
            container.innerHTML = [
                renderArchiveSection('completed', '4 · 已完成', completedItems),
                renderArchiveSection('abandoned', '5 · 已废弃', abandonedItems),
            ].join('');
        }

        focusActiveInput();
    }

    function getSectionIconSvg(status) {
        switch (status) {
            case 'not_started':
                return '<svg width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.2" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path stroke-linecap="round" d="M12 8v4l2.5 1.5"/></svg>';
            case 'in_progress':
                return '<svg width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M13 10V3L4 14h7v7l9-11h-7z"/></svg>';
            case 'long_term':
                return '<svg width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"/></svg>';
            case 'completed':
                return '<svg width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.4" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M5 13l4 4L19 7"/></svg>';
            default:
                return '<svg width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M6 18L18 6M6 6l12 12"/></svg>';
        }
    }

    function renderTopCreateBar() {
        const showUrgent = state.createStatus === 'not_started';
        return `
            <div class="todo-top-create-bar" id="todo-top-create-bar">
                <select id="todo-create-status" class="todo-create-select" aria-label="选择状态">
                    <option value="not_started" ${state.createStatus === 'not_started' ? 'selected' : ''}>未开始</option>
                    <option value="in_progress" ${state.createStatus === 'in_progress' ? 'selected' : ''}>进行中</option>
                    <option value="long_term" ${state.createStatus === 'long_term' ? 'selected' : ''}>长期化</option>
                </select>
                ${showUrgent ? `
                    <select id="todo-create-urgent" class="todo-create-select" aria-label="选择优先级">
                        <option value="1" ${state.createUrgent === 1 ? 'selected' : ''}>紧急</option>
                        <option value="0" ${state.createUrgent === 0 ? 'selected' : ''}>不紧急</option>
                    </select>
                ` : ''}
                <textarea rows="1" id="todo-active-create-input" class="todo-top-create-input" placeholder="输入任务名（Ctrl+Enter换行，回车提交）"></textarea>
                <button type="button" class="todo-inline-create-btn" data-action="submit-create">确定</button>
                <button type="button" class="todo-inline-cancel-btn" data-action="cancel-create">取消</button>
            </div>
        `;
    }

    function renderTaskSection(status, label, list, emptyText, urgentCount = 0) {
        const urgentHeaderBadge = urgentCount > 0
            ? `<span class="todo-header-urgent-badge">紧急 ${urgentCount}</span>`
            : '';

        let bodyHtml = '';
        if (!list.length) {
            bodyHtml = `<div class="todo-list-body"><div class="todo-empty-tip">${emptyText}</div></div>`;
        } else {
            // 为每个任务计算在其同级排序组内的下标和总数
            const renderItemWithOrder = (it, idx) => {
                if (status === 'not_started') {
                    const sameGroup = list.filter((x) => x.is_urgent === it.is_urgent);
                    const gIdx = sameGroup.findIndex((x) => x.task_id === it.task_id);
                    return renderParentItem(it, gIdx, sameGroup.length);
                }
                return renderParentItem(it, idx, list.length);
            };

            if (list.length === 1) {
                bodyHtml = `<div class="todo-list-body">${renderItemWithOrder(list[0], 0)}</div>`;
            } else {
                const leftHtml = [];
                const rightHtml = [];
                list.forEach((it, idx) => {
                    const html = renderItemWithOrder(it, idx);
                    if (leftHtml.length <= rightHtml.length) {
                        leftHtml.push(html);
                    } else {
                        rightHtml.push(html);
                    }
                });
                bodyHtml = `
                    <div class="todo-two-col">
                        <div class="todo-col">${leftHtml.join('')}</div>
                        <div class="todo-col">${rightHtml.join('')}</div>
                    </div>
                `;
            }
        }

        return `
            <div class="todo-section section-${status}">
                <div class="todo-section-header">
                    <div class="todo-section-title">
                        <span class="todo-sec-icon" aria-hidden="true">${getSectionIconSvg(status)}</span>
                        <span>${label}</span>
                        <span class="todo-section-count">${list.length}</span>
                        ${urgentHeaderBadge}
                    </div>
                </div>
                ${bodyHtml}
            </div>
        `;
    }

    function renderArchiveSection(status, label, list) {
        return `
            <div class="todo-section section-${status}">
                <div class="todo-section-header">
                    <div class="todo-section-title">
                        <span class="todo-sec-icon" aria-hidden="true">${getSectionIconSvg(status)}</span>
                        <span>${label}</span>
                        <span class="todo-section-count">${list.length}</span>
                    </div>
                </div>
                <div class="todo-list-body">
                    ${list.length ? list.map((it, idx) => renderParentItem(it, idx, list.length, true)).join('') : '<div class="todo-empty-tip">暂无记录</div>'}
                </div>
            </div>
        `;
    }

    function renderInlineCreateBox(status, urgent, placeholder) {
        return `
            <div class="todo-inline-create">
                <input type="text" id="todo-active-create-input" data-create-status="${status}" data-create-urgent="${urgent}" placeholder="${placeholder}">
                <button type="button" class="todo-inline-create-btn" data-action="submit-create">确定</button>
                <button type="button" class="todo-inline-cancel-btn" data-action="cancel-create">取消</button>
            </div>
        `;
    }

    function renderParentItem(item, index, total, isArchive = false) {
        const children = item.children || [];
        const hasChildren = children.length > 0;
        const collapsed = item.is_collapsed === 1 && !state.keyword.trim();
        const isEditing = state.editingTitleId === item.task_id;
        const addingChild = state.addingChildFor === item.task_id;

        const leadIcon = hasChildren
            ? `<button type="button" class="todo-collapse-btn" data-action="toggle-collapse" data-id="${item.task_id}" title="${collapsed ? '展开子项' : '折叠子项'}">${collapsed ? '▶' : '▼'}</button>`
            : `<span class="todo-bullet" aria-hidden="true"></span>`;

        const titleHtml = isEditing
            ? `<textarea rows="1" class="todo-inline-edit-input" id="todo-active-edit-title" data-id="${item.task_id}">${esc(item.title)}</textarea>`
            : `<span class="todo-title" data-action="edit-title" data-id="${item.task_id}" title="双击修改标题">${esc(item.title)}</span>`;

        const childCountHtml = hasChildren ? `<span class="todo-child-badge">${children.length}</span>` : '';
        const urgentBadgeHtml = !isArchive && item.status === 'not_started' && item.is_urgent === 1
            ? `<span class="todo-urgent-badge">紧急</span>`
            : '';
        const parentOriginHtml = isArchive && item.is_archived_child && item.parent_title
            ? `<span class="todo-origin-badge" title="原所属父任务">来自 · ${esc(item.parent_title)}</span>`
            : '';

        return `
            <div class="todo-item" data-id="${item.task_id}">
                <div class="todo-item-main">
                    <div class="todo-item-left">
                        ${leadIcon}
                        ${urgentBadgeHtml}
                        ${parentOriginHtml}
                        ${titleHtml}
                        ${childCountHtml}
                    </div>
                    <div class="todo-item-actions">
                        ${renderParentActions(item, index, total, isArchive)}
                    </div>
                    ${renderDatesBadge(item)}
                </div>
                ${renderStepsRow(item, isArchive)}
                ${(!collapsed && (hasChildren || addingChild)) ? `
                    <div class="todo-children-wrap">
                        ${children.map((c, cIdx) => renderChildItem(c, cIdx, children.length, isArchive)).join('')}
                        ${addingChild ? `
                            <div class="todo-inline-create" style="margin-bottom:0;">
                                <textarea rows="1" id="todo-active-child-input" data-parent-id="${item.task_id}" placeholder="输入子任务标题（Ctrl+Enter换行，回车添加，Esc取消）..."></textarea>
                                <button type="button" class="todo-inline-create-btn" data-action="submit-child" data-parent-id="${item.task_id}">添加</button>
                                <button type="button" class="todo-inline-cancel-btn" data-action="cancel-child">取消</button>
                            </div>
                        ` : ''}
                    </div>
                ` : ''}
            </div>
        `;
    }

    function renderParentActions(item, index, total, isArchive) {
        const id = item.task_id;
        if (isArchive) {
            if (item.is_archived_child && item.parent_active) {
                return `
                    <button type="button" class="todo-act-btn success" data-action="restore-child" data-id="${id}">恢复回父项</button>
                    <button type="button" class="todo-act-btn danger" data-action="delete-task" data-id="${id}">删除</button>
                    <button type="button" class="todo-act-btn" data-action="copy-title" data-id="${id}" title="复制任务名">复制</button>
                `;
            }
            return `
                <button type="button" class="todo-act-btn" data-action="move-status" data-id="${id}" data-status="not_started">恢复未开始</button>
                <button type="button" class="todo-act-btn" data-action="move-status" data-id="${id}" data-status="in_progress">恢复进行中</button>
                <button type="button" class="todo-act-btn warn" data-action="move-status" data-id="${id}" data-status="long_term">恢复长期化</button>
                <button type="button" class="todo-act-btn danger" data-action="delete-task" data-id="${id}">删除</button>
                <button type="button" class="todo-act-btn" data-action="copy-title" data-id="${id}" title="复制任务名">复制</button>
            `;
        }

        const btns = [
            `<button type="button" class="todo-act-btn" data-action="open-step" data-id="${id}">+步骤</button>`,
            `<button type="button" class="todo-act-btn" data-action="open-child" data-id="${id}">+子项</button>`,
        ];

        if (item.status === 'not_started') {
            btns.push(
                `<button type="button" class="todo-act-btn ${item.is_urgent ? '' : 'danger'}" data-action="toggle-urgent" data-id="${id}" title="切换紧急状态">${item.is_urgent ? '转不紧急' : '标紧急'}</button>`,
                `<button type="button" class="todo-act-btn success" data-action="move-status" data-id="${id}" data-status="in_progress">进行中</button>`,
                `<button type="button" class="todo-act-btn warn" data-action="move-status" data-id="${id}" data-status="long_term">长期化</button>`
            );
        } else if (item.status === 'in_progress') {
            btns.push(
                `<button type="button" class="todo-act-btn warn" data-action="move-status" data-id="${id}" data-status="long_term">长期化</button>`,
                `<button type="button" class="todo-act-btn" data-action="move-status" data-id="${id}" data-status="not_started">未开始</button>`
            );
        } else if (item.status === 'long_term') {
            btns.push(
                `<button type="button" class="todo-act-btn success" data-action="move-status" data-id="${id}" data-status="in_progress">进行中</button>`,
                `<button type="button" class="todo-act-btn" data-action="move-status" data-id="${id}" data-status="not_started">未开始</button>`
            );
        }

        btns.push(
            `<button type="button" class="todo-act-btn success" data-action="move-status" data-id="${id}" data-status="completed" title="移入已完成">✓</button>`,
            `<button type="button" class="todo-act-btn danger" data-action="move-status" data-id="${id}" data-status="abandoned" title="移入已废弃">✕</button>`
        );

        if (index > 0) {
            btns.push(`<button type="button" class="todo-act-btn" data-action="reorder" data-id="${id}" data-dir="-1" title="上移">↑</button>`);
        }
        if (index < total - 1) {
            btns.push(`<button type="button" class="todo-act-btn" data-action="reorder" data-id="${id}" data-dir="1" title="下移">↓</button>`);
        }
        btns.push(`<button type="button" class="todo-act-btn" data-action="copy-title" data-id="${id}" title="复制任务名">复制</button>`);
        btns.push(`<button type="button" class="todo-act-btn" data-action="dispatch-ai" data-id="${id}" title="一键转派为审批台工单，自动唤醒 901 AI CEO (AGY+MCP) 办理" style="color:#4F46E5;border-color:rgba(99,102,241,0.4);background:rgba(99,102,241,0.08);">派AI</button>`);

        return btns.join('');
    }

    function renderChildItem(child, index, total, isArchive) {
        const id = child.task_id;
        const isEditing = state.editingTitleId === id;
        const doneClass = child.is_done_sub === 1 ? 'done-sub' : '';

        const titleHtml = isEditing
            ? `<textarea rows="1" class="todo-inline-edit-input" id="todo-active-edit-title" data-id="${id}">${esc(child.title)}</textarea>`
            : `<span class="todo-title ${doneClass}" data-action="edit-title" data-id="${id}" title="双击修改标题">${esc(child.title)}</span>`;

        const actions = isArchive ? `
            <button type="button" class="todo-act-btn" data-action="copy-title" data-id="${id}" title="复制任务名">复制</button>
        ` : `
            <button type="button" class="todo-act-btn" data-action="open-step" data-id="${id}">+步骤</button>
            <button type="button" class="todo-act-btn" data-action="promote-child" data-id="${id}" title="将该子项转为独立主任务">转主项</button>
            <button type="button" class="todo-act-btn success" data-action="move-status" data-id="${id}" data-status="completed" title="归档至已完成">✓</button>
            <button type="button" class="todo-act-btn danger" data-action="move-status" data-id="${id}" data-status="abandoned" title="归档至已废弃">✕</button>
            ${index > 0 ? `<button type="button" class="todo-act-btn" data-action="reorder-child" data-id="${id}" data-parent-id="${child.parent_id}" data-dir="-1" title="上移">↑</button>` : ''}
            ${index < total - 1 ? `<button type="button" class="todo-act-btn" data-action="reorder-child" data-id="${id}" data-parent-id="${child.parent_id}" data-dir="1" title="下移">↓</button>` : ''}
            <button type="button" class="todo-act-btn" data-action="copy-title" data-id="${id}" title="复制任务名">复制</button>
            <button type="button" class="todo-act-btn" data-action="dispatch-ai" data-id="${id}" title="一键转派为审批台工单，自动唤醒 901 AI CEO 办理" style="color:#4F46E5;border-color:rgba(99,102,241,0.4);background:rgba(99,102,241,0.08);">派AI</button>
        `;

        return `
            <div class="todo-child-item" data-id="${id}">
                <div class="todo-item-main">
                    <div class="todo-item-left">
                        <input type="checkbox" class="todo-sub-check" data-action="toggle-sub-done" data-id="${id}" ${child.is_done_sub === 1 ? 'checked' : ''} ${isArchive ? 'disabled' : ''}>
                        ${titleHtml}
                    </div>
                    <div class="todo-item-actions">${actions}</div>
                    ${renderDatesBadge(child)}
                </div>
                ${renderStepsRow(child, isArchive)}
            </div>
        `;
    }

    function renderStepConnector(taskId, insertIndex, isArchive) {
        const arrowSvg = `<svg width="34" height="12" viewBox="0 0 34 12" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><path stroke-linecap="round" d="M1 6h29"/><path stroke-linecap="round" stroke-linejoin="round" d="M26 2l5 4-5 4"/></svg>`;
        if (isArchive) {
            return `<span class="todo-step-connector is-static"><span class="todo-step-connector-arrow">${arrowSvg}</span></span>`;
        }
        return `
            <button type="button" class="todo-step-connector" data-action="insert-step" data-id="${taskId}" data-insert-index="${insertIndex}" title="点击在此处插入步骤">
                <span class="todo-step-connector-arrow">${arrowSvg}</span>
                <span class="todo-step-connector-plus">+</span>
            </button>
        `;
    }

    function renderStepsRow(task, isArchive) {
        const steps = task.steps || [];
        const addingHere = state.addingStepFor && state.addingStepFor.taskId === task.task_id ? state.addingStepFor : null;
        if (!steps.length && !addingHere) return '';

        const cursor = task.cursor_index ?? -1;
        const parts = [];
        const inputHtml = addingHere && !isArchive
            ? `<input type="text" class="todo-step-inline-input" id="todo-active-step-input" data-id="${task.task_id}" data-insert-index="${addingHere.insertIndex}" placeholder="输入步骤（逗号可分隔多个）">`
            : '';

        steps.forEach((stepText, idx) => {
            if (idx > 0) {
                if (addingHere && addingHere.insertIndex === idx) {
                    parts.push(renderStepConnector(task.task_id, idx, true));
                    parts.push(inputHtml);
                    parts.push(renderStepConnector(task.task_id, idx, true));
                } else {
                    parts.push(renderStepConnector(task.task_id, idx, isArchive));
                }
            }

            const isEditingThis = state.editingStep && state.editingStep.taskId === task.task_id && state.editingStep.index === idx;
            if (isEditingThis) {
                parts.push(
                    `<input type="text" class="todo-step-inline-input" id="todo-active-edit-step" data-id="${task.task_id}" data-step-index="${idx}" value="${esc(stepText)}">`
                );
                return;
            }

            let cls = 'todo-step-pill';
            if (cursor >= 0 && idx < cursor) {
                cls += ' is-done';
            } else if (cursor >= 0 && idx === cursor) {
                cls += ' is-current';
            }

            const delBtn = isArchive
                ? ''
                : `<button type="button" class="todo-step-del" data-action="delete-step" data-id="${task.task_id}" data-step-index="${idx}" title="删除步骤">×</button>`;

            parts.push(`
                <span class="${cls}" data-action="click-step" data-id="${task.task_id}" data-step-index="${idx}" title="单击高亮当前步骤，双击修改文字">
                    <span class="todo-step-text">${esc(stepText)}</span>
                    ${delBtn}
                </span>
            `);
        });

        if (addingHere && !isArchive && addingHere.insertIndex >= steps.length) {
            if (steps.length > 0) parts.push(renderStepConnector(task.task_id, steps.length, true));
            parts.push(inputHtml);
        } else if (!isArchive && steps.length > 0) {
            parts.push(
                `<button type="button" class="todo-step-add-btn" data-action="open-step" data-id="${task.task_id}" title="继续添加步骤">+</button>`
            );
        }

        return `<div class="todo-steps-row">${parts.join('')}</div>`;
    }

    function autoResizeTextarea(el) {
        if (!el || el.tagName !== 'TEXTAREA') return;
        el.style.height = 'auto';
        el.style.height = Math.min(el.scrollHeight, 160) + 'px';
    }

    function insertNewlineAtCursor(el) {
        const start = el.selectionStart ?? el.value.length;
        const end = el.selectionEnd ?? el.value.length;
        el.value = el.value.slice(0, start) + '\n' + el.value.slice(end);
        el.selectionStart = el.selectionEnd = start + 1;
        autoResizeTextarea(el);
    }

    function focusActiveInput() {
        const ids = [
            'todo-active-create-input',
            'todo-active-child-input',
            'todo-active-step-input',
            'todo-active-edit-title',
            'todo-active-edit-step',
        ];
        for (const id of ids) {
            const el = $(id);
            if (el) {
                el.focus();
                if (el.tagName === 'TEXTAREA') autoResizeTextarea(el);
                if (el.value) el.setSelectionRange(el.value.length, el.value.length);
                break;
            }
        }
    }

    // ============ 业务操作 ============

    async function submitCreate() {
        if (isCreatingTask) return;
        const input = $('todo-active-create-input');
        if (!input) return;
        const title = String(input.value || '').trim();
        input.value = '';
        if (!title) {
            state.addingTop = false;
            render();
            return;
        }
        const statusSel = $('todo-create-status');
        const urgentSel = $('todo-create-urgent');
        const status = statusSel ? statusSel.value : state.createStatus;
        const isUrgent = status === 'not_started' ? Number(urgentSel ? urgentSel.value : state.createUrgent) : 0;
        isCreatingTask = true;
        try {
            await apiRequest('/api/todo/add', {
                method: 'POST',
                body: JSON.stringify({
                    title,
                    status,
                    is_urgent: isUrgent,
                    steps: [],
                }),
            });
            state.addingTop = false;
            await loadTasks();
        } catch (err) {
            notify(err.message, 'error');
        } finally {
            isCreatingTask = false;
        }
    }

    async function submitChild(parentId, keepFocus = true) {
        if (isCreatingTask) return;
        const input = $('todo-active-child-input');
        if (!input) return;
        const title = String(input.value || '').trim();
        input.value = '';
        if (!title) {
            state.addingChildFor = null;
            render();
            return;
        }
        isCreatingTask = true;
        try {
            await apiRequest('/api/todo/add', {
                method: 'POST',
                body: JSON.stringify({ title, parent_id: parentId, steps: [] }),
            });
            state.addingChildFor = keepFocus ? parentId : null;
            await loadTasks();
        } catch (err) {
            notify(err.message, 'error');
        } finally {
            isCreatingTask = false;
        }
    }

    async function submitNewStep(taskId, keepFocus = true) {
        if (isSubmittingStep) return;
        const input = $('todo-active-step-input');
        if (!input) return;
        const stepText = input.value.trim();
        // 立即清空输入值，防止重渲染时 focusout 再次触发重复提交
        input.value = '';
        const newSteps = stepText
            .split(/[,，]+/)
            .map((s) => s.trim())
            .filter(Boolean);
        if (!newSteps.length) {
            state.addingStepFor = null;
            render();
            return;
        }
        const task = findTask(taskId);
        if (!task) return;
        const rawIdx = input.dataset.insertIndex;
        const currentSteps = [...(task.steps || [])];
        const insertIndex = rawIdx !== undefined && rawIdx !== '' ? Math.min(Math.max(0, Number(rawIdx)), currentSteps.length) : currentSteps.length;
        const nextSteps = [...currentSteps];
        nextSteps.splice(insertIndex, 0, ...newSteps);
        let nextCursor = task.cursor_index;
        if (nextCursor >= 0 && insertIndex <= nextCursor) {
            nextCursor += newSteps.length;
        }
        isSubmittingStep = true;
        try {
            await apiRequest('/api/todo/steps', {
                method: 'POST',
                body: JSON.stringify({
                    task_id: taskId,
                    steps: nextSteps,
                    cursor_index: nextCursor,
                }),
            });
            state.addingStepFor = keepFocus ? { taskId, insertIndex: insertIndex + newSteps.length } : null;
            await loadTasks();
        } catch (err) {
            notify(err.message, 'error');
        } finally {
            isSubmittingStep = false;
        }
    }

    async function saveTitleEdit(taskId) {
        if (isSavingInline) return;
        const input = $('todo-active-edit-title');
        if (!input) return;
        const newTitle = input.value.trim();
        state.editingTitleId = null;
        if (!newTitle) {
            render();
            return;
        }
        const task = findTask(taskId);
        if (task && task.title === newTitle) {
            render();
            return;
        }
        isSavingInline = true;
        try {
            await apiRequest('/api/todo/update', {
                method: 'POST',
                body: JSON.stringify({ task_id: taskId, title: newTitle }),
            });
            await loadTasks();
        } catch (err) {
            notify(err.message, 'error');
        } finally {
            isSavingInline = false;
        }
    }

    async function saveStepEdit(taskId, idx) {
        if (isSavingInline) return;
        const input = $('todo-active-edit-step');
        if (!input) return;
        const newText = input.value.trim();
        state.editingStep = null;
        const task = findTask(taskId);
        if (!task || !newText || task.steps[idx] === newText) {
            render();
            return;
        }
        const nextSteps = [...task.steps];
        nextSteps[idx] = newText;
        isSavingInline = true;
        try {
            await apiRequest('/api/todo/steps', {
                method: 'POST',
                body: JSON.stringify({
                    task_id: taskId,
                    steps: nextSteps,
                    cursor_index: task.cursor_index,
                }),
            });
            await loadTasks();
        } catch (err) {
            notify(err.message, 'error');
        } finally {
            isSavingInline = false;
        }
    }

    async function handleClickStep(taskId, idx) {
        const task = findTask(taskId);
        if (!task) return;
        const nextCursor = task.cursor_index === idx ? -1 : idx;
        try {
            await apiRequest('/api/todo/cursor', {
                method: 'POST',
                body: JSON.stringify({ task_id: taskId, cursor_index: nextCursor }),
            });
            await loadTasks();
        } catch (err) {
            notify(err.message, 'error');
        }
    }

    async function handleDeleteStep(taskId, idx) {
        const task = findTask(taskId);
        if (!task) return;
        const nextSteps = task.steps.filter((_, i) => i !== idx);
        let nextCursor = task.cursor_index;
        if (idx < nextCursor) nextCursor -= 1;
        else if (idx === nextCursor) nextCursor = Math.min(nextCursor, nextSteps.length - 1);
        if (!nextSteps.length) nextCursor = -1;

        try {
            await apiRequest('/api/todo/steps', {
                method: 'POST',
                body: JSON.stringify({
                    task_id: taskId,
                    steps: nextSteps,
                    cursor_index: nextCursor,
                }),
            });
            await loadTasks();
        } catch (err) {
            notify(err.message, 'error');
        }
    }

    async function handleReorderParent(taskId, dir) {
        const target = state.items.find((x) => x.task_id === taskId);
        if (!target) return;
        const siblings = state.items.filter(
            (x) => x.status === target.status && (target.status !== 'not_started' || x.is_urgent === target.is_urgent)
        );
        const idx = siblings.findIndex((x) => x.task_id === taskId);
        const swapIdx = idx + dir;
        if (idx < 0 || swapIdx < 0 || swapIdx >= siblings.length) return;

        const ids = siblings.map((x) => x.task_id);
        [ids[idx], ids[swapIdx]] = [ids[swapIdx], ids[idx]];
        try {
            await apiRequest('/api/todo/reorder', {
                method: 'POST',
                body: JSON.stringify({ ordered_ids: ids }),
            });
            await loadTasks();
        } catch (err) {
            notify(err.message, 'error');
        }
    }

    async function handleReorderChild(parentId, childId, dir) {
        const parent = state.items.find((x) => x.task_id === parentId);
        if (!parent || !parent.children) return;
        const idx = parent.children.findIndex((c) => c.task_id === childId);
        const swapIdx = idx + dir;
        if (idx < 0 || swapIdx < 0 || swapIdx >= parent.children.length) return;

        const ids = parent.children.map((c) => c.task_id);
        [ids[idx], ids[swapIdx]] = [ids[swapIdx], ids[idx]];
        try {
            await apiRequest('/api/todo/reorder', {
                method: 'POST',
                body: JSON.stringify({ ordered_ids: ids }),
            });
            await loadTasks();
        } catch (err) {
            notify(err.message, 'error');
        }
    }

    function handleDeleteTask(taskId) {
        const task = findTask(taskId);
        if (!task) return;
        const hasChildren = (task.children || []).length > 0;
        const doDelete = async () => {
            try {
                await apiRequest(`/api/todo/${encodeURIComponent(taskId)}`, { method: 'DELETE' });
                notify('任务已删除', 'success');
                await loadTasks();
            } catch (err) {
                notify(err.message, 'error');
            }
        };

        const msg = hasChildren
            ? `确定删除「${task.title}」及其下属 ${task.children.length} 条子任务吗？此操作不可恢复。`
            : `确定删除「${task.title}」吗？`;

        if (typeof Confirm !== 'undefined' && Confirm.delete) {
            Confirm.delete('删除任务', msg, doDelete);
        } else if (window.confirm(msg)) {
            doDelete();
        }
    }

    // ============ 事件绑定 ============

    function bindEvents() {
        const root = $('todo-panel-root');
        if (!root) return;

        // 顶栏视图切换
        root.addEventListener('click', async (e) => {
            const tabBtn = e.target.closest('.todo-view-tab');
            if (tabBtn) {
                state.view = tabBtn.dataset.view;
                state.addingTop = false;
                state.addingChildFor = null;
                state.addingStepFor = null;
                await loadTasks();
                return;
            }

            const actEl = e.target.closest('[data-action]');
            if (!actEl) return;
            const action = actEl.dataset.action;
            const id = actEl.dataset.id;

            if (action === 'open-top-add') {
                if (state.addingTop && state.view === 'active' && $('todo-active-create-input')) {
                    $('todo-active-create-input').focus();
                    return;
                }
                state.addingTop = true;
                state.createStatus = 'in_progress';
                state.createUrgent = 1;
                state.addingChildFor = null;
                state.addingStepFor = null;
                if (state.view !== 'active') {
                    state.view = 'active';
                    await loadTasks();
                } else {
                    render();
                }
            } else if (action === 'submit-create') {
                await submitCreate();
            } else if (action === 'cancel-create') {
                state.addingTop = false;
                render();
            } else if (action === 'open-child') {
                state.addingChildFor = id;
                state.addingTop = false;
                state.addingStepFor = null;
                const parent = findTask(id);
                if (parent && parent.is_collapsed === 1) {
                    await apiRequest('/api/todo/update', {
                        method: 'POST',
                        body: JSON.stringify({ task_id: id, is_collapsed: 0 }),
                    });
                    parent.is_collapsed = 0;
                }
                render();
            } else if (action === 'submit-child') {
                await submitChild(actEl.dataset.parentId);
            } else if (action === 'cancel-child') {
                state.addingChildFor = null;
                render();
            } else if (action === 'open-step') {
                const t = findTask(id);
                const endIdx = t && t.steps ? t.steps.length : 0;
                state.addingStepFor = { taskId: id, insertIndex: endIdx };
                state.addingTop = false;
                state.addingChildFor = null;
                render();
            } else if (action === 'insert-step') {
                state.addingStepFor = { taskId: id, insertIndex: Number(actEl.dataset.insertIndex) };
                state.addingTop = false;
                state.addingChildFor = null;
                render();
            } else if (action === 'delete-step') {
                e.stopPropagation();
                await handleDeleteStep(id, Number(actEl.dataset.stepIndex));
            } else if (action === 'click-step') {
                if (state.view === 'archive') return;
                const stepIdx = Number(actEl.dataset.stepIndex);
                clearTimeout(stepClickTimer);
                stepClickTimer = setTimeout(() => {
                    handleClickStep(id, stepIdx);
                }, 220);
            } else if (action === 'toggle-collapse') {
                const task = findTask(id);
                if (!task) return;
                await apiRequest('/api/todo/update', {
                    method: 'POST',
                    body: JSON.stringify({ task_id: id, is_collapsed: task.is_collapsed === 1 ? 0 : 1 }),
                });
                await loadTasks();
            } else if (action === 'toggle-urgent') {
                const task = findTask(id);
                if (!task) return;
                await apiRequest('/api/todo/update', {
                    method: 'POST',
                    body: JSON.stringify({ task_id: id, is_urgent: task.is_urgent === 1 ? 0 : 1 }),
                });
                await loadTasks();
            } else if (action === 'move-status') {
                const nextStatus = actEl.dataset.status;
                await apiRequest('/api/todo/update', {
                    method: 'POST',
                    body: JSON.stringify({ task_id: id, status: nextStatus }),
                });
                await loadTasks();
            } else if (action === 'promote-child') {
                await apiRequest('/api/todo/update', {
                    method: 'POST',
                    body: JSON.stringify({ task_id: id, promote_to_parent: true }),
                });
                notify('已转为独立主任务', 'success');
                await loadTasks();
            } else if (action === 'restore-child') {
                await apiRequest('/api/todo/update', {
                    method: 'POST',
                    body: JSON.stringify({ task_id: id, restore_to_parent: true }),
                });
                notify('已恢复回父任务下', 'success');
                await loadTasks();
            } else if (action === 'reorder') {
                await handleReorderParent(id, Number(actEl.dataset.dir));
            } else if (action === 'reorder-child') {
                await handleReorderChild(actEl.dataset.parentId, id, Number(actEl.dataset.dir));
            } else if (action === 'delete-task') {
                handleDeleteTask(id);
            } else if (action === 'dispatch-ai') {
                const task = findTask(id);
                if (!task) return;
                if (!confirm(`确定将待办「${task.title}」转派给 901 AI CEO（审批台）并自动唤醒 AGY+MCP 办理吗？`)) {
                    return;
                }
                const stepsText = (Array.isArray(task.steps) && task.steps.length)
                    ? ('\n待办步骤：' + task.steps.map((s, i) => `${i + 1}. ${s}`).join('；'))
                    : '';
                const childrenText = (Array.isArray(task.children) && task.children.length)
                    ? ('\n子项：' + task.children.map((c, i) => `${i + 1}. ${c.title}`).join('；'))
                    : '';
                try {
                    const res = await fetch('/api/approval/create', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({
                            title: task.title,
                            biz_stage: 'inquiry',
                            owner_emp_id: '901',
                            ref_type: 'todo',
                            ref_id: task.task_id,
                            priority: task.is_urgent ? 1 : 2,
                            summary: `来自董事长「我的待办」(${task.task_id}) 转派任务：${task.title}${stepsText}${childrenText}`,
                            submit_immediately: false,
                            auto_dispatch: true
                        })
                    });
                    const data = await res.json();
                    if (data.success) {
                        const wid = data.data && data.data.work_id ? data.data.work_id : '';
                        showToast(`已派发工单 ${wid} 给 AI CEO 并唤醒办理`, 'success');
                        if (window.location.pathname !== '/approval' && confirm(`已生成审批台工单 ${wid} 并唤醒 AI CEO 办理，是否立即前往董事长审批台查看？`)) {
                            window.location.href = '/approval';
                        }
                    } else {
                        showToast(data.message || '转派失败', 'error');
                    }
                } catch (err) {
                    showToast('转派异常: ' + err.message, 'error');
                }
            } else if (action === 'copy-title') {
                const task = findTask(id);
                if (!task) return;
                const text = String(task.title || '');
                let copied = false;
                if (navigator.clipboard && navigator.clipboard.writeText) {
                    try {
                        await navigator.clipboard.writeText(text);
                        copied = true;
                    } catch (_) {}
                }
                if (!copied) {
                    const ta = document.createElement('textarea');
                    ta.value = text;
                    ta.style.position = 'fixed';
                    ta.style.opacity = '0';
                    document.body.appendChild(ta);
                    ta.select();
                    try { copied = document.execCommand('copy'); } catch (_) {}
                    ta.remove();
                }
                if (copied) {
                    const origText = actEl.textContent;
                    actEl.textContent = '已复制';
                    setTimeout(() => { actEl.textContent = origText; }, 1200);
                    notify('已复制任务名', 'success');
                } else {
                    notify('复制失败，请手动复制', 'error');
                }
            }
        });

        // 子项完成勾选 & 顶部新建状态/紧急下拉联动
        root.addEventListener('change', async (e) => {
            if (e.target.id === 'todo-create-status') {
                const prevText = $('todo-active-create-input') ? $('todo-active-create-input').value : '';
                state.createStatus = e.target.value;
                render();
                const inp = $('todo-active-create-input');
                if (inp) {
                    inp.value = prevText;
                    inp.focus();
                }
                return;
            }
            if (e.target.id === 'todo-create-urgent') {
                state.createUrgent = Number(e.target.value);
                const inp = $('todo-active-create-input');
                if (inp) inp.focus();
                return;
            }
            const cb = e.target.closest('[data-action="toggle-sub-done"]');
            if (!cb) return;
            await apiRequest('/api/todo/update', {
                method: 'POST',
                body: JSON.stringify({ task_id: cb.dataset.id, is_done_sub: cb.checked ? 1 : 0 }),
            });
            await loadTasks();
        });

        // 双击标题或步骤胶囊原地编辑
        root.addEventListener('dblclick', (e) => {
            if (state.view === 'archive') return;
            const titleEl = e.target.closest('[data-action="edit-title"]');
            if (titleEl) {
                state.editingTitleId = titleEl.dataset.id;
                state.editingStep = null;
                render();
                return;
            }
            const stepEl = e.target.closest('[data-action="click-step"]');
            if (stepEl) {
                clearTimeout(stepClickTimer);
                state.editingStep = { taskId: stepEl.dataset.id, index: Number(stepEl.dataset.stepIndex) };
                state.editingTitleId = null;
                render();
            }
        });

        // 键盘事件（Ctrl+Enter 任务名换行，Enter 提交，Esc 取消）
        root.addEventListener('keydown', async (e) => {
            const target = e.target;
            if (target.id === 'todo-active-create-input') {
                if (e.key === 'Enter' && e.ctrlKey) { e.preventDefault(); insertNewlineAtCursor(target); }
                else if (e.key === 'Enter') { e.preventDefault(); await submitCreate(); }
                else if (e.key === 'Escape') { state.addingTop = false; render(); }
            } else if (target.id === 'todo-active-child-input') {
                if (e.key === 'Enter' && e.ctrlKey) { e.preventDefault(); insertNewlineAtCursor(target); }
                else if (e.key === 'Enter') { e.preventDefault(); await submitChild(target.dataset.parentId); }
                else if (e.key === 'Escape') { state.addingChildFor = null; render(); }
            } else if (target.id === 'todo-active-step-input') {
                if (e.key === 'Enter') { e.preventDefault(); await submitNewStep(target.dataset.id, true); }
                else if (e.key === 'Escape') { state.addingStepFor = null; render(); }
            } else if (target.id === 'todo-active-edit-title') {
                if (e.key === 'Enter' && e.ctrlKey) { e.preventDefault(); insertNewlineAtCursor(target); }
                else if (e.key === 'Enter') { e.preventDefault(); await saveTitleEdit(target.dataset.id); }
                else if (e.key === 'Escape') { state.editingTitleId = null; render(); }
            } else if (target.id === 'todo-active-edit-step') {
                if (e.key === 'Enter') { e.preventDefault(); await saveStepEdit(target.dataset.id, Number(target.dataset.stepIndex)); }
                else if (e.key === 'Escape') { state.editingStep = null; render(); }
            }
        });

        root.addEventListener('input', (e) => {
            if (e.target && e.target.tagName === 'TEXTAREA') {
                autoResizeTextarea(e.target);
            }
        });

        // 记录是否点击了取消按钮，防止 mousedown 触发 focusout 时误提交
        let cancellingCreate = false;
        let cancellingChild = false;
        root.addEventListener('mousedown', (e) => {
            const actEl = e.target.closest('[data-action]');
            if (!actEl) return;
            if (actEl.dataset.action === 'cancel-create') cancellingCreate = true;
            if (actEl.dataset.action === 'cancel-child') cancellingChild = true;
        });

        // 失焦自动录入 / 空值收起
        root.addEventListener('focusout', async (e) => {
            const target = e.target;
            const nextAction = e.relatedTarget && e.relatedTarget.dataset ? e.relatedTarget.dataset.action : '';

            // 顶部新建条作为整体处理（涵盖输入框、状态下拉框、紧急下拉框）
            if (target.closest && target.closest('#todo-top-create-bar')) {
                setTimeout(async () => {
                    if (cancellingCreate) {
                        cancellingCreate = false;
                        return;
                    }
                    const bar = $('todo-top-create-bar');
                    if (!bar || !state.addingTop) return;
                    if (document.activeElement && bar.contains(document.activeElement)) return;
                    const input = $('todo-active-create-input');
                    if (input && input.value.trim()) {
                        await submitCreate();
                    } else if (!isCreatingTask) {
                        state.addingTop = false;
                        render();
                    }
                }, 0);
                return;
            }

            if (target.id === 'todo-active-child-input') {
                if (nextAction === 'cancel-child' || nextAction === 'submit-child') return;
                const parentId = target.dataset.parentId;
                setTimeout(async () => {
                    if (cancellingChild) {
                        cancellingChild = false;
                        return;
                    }
                    const input = $('todo-active-child-input');
                    if (!input || state.addingChildFor !== parentId) return;
                    if (document.activeElement === input) return;
                    if (input.value.trim()) {
                        await submitChild(parentId, false);
                    } else if (!isCreatingTask) {
                        state.addingChildFor = null;
                        render();
                    }
                }, 0);
            } else if (target.id === 'todo-active-edit-title') {
                await saveTitleEdit(target.dataset.id);
            } else if (target.id === 'todo-active-edit-step') {
                await saveStepEdit(target.dataset.id, Number(target.dataset.stepIndex));
            } else if (target.id === 'todo-active-step-input') {
                if (target.value.trim()) {
                    await submitNewStep(target.dataset.id, false);
                } else {
                    state.addingStepFor = null;
                    render();
                }
            }
        });

        // 搜索防抖
        const searchInput = $('todo-search-input');
        const clearBtn = $('todo-search-clear');
        let searchTimer = null;
        if (searchInput) {
            searchInput.addEventListener('input', () => {
                state.keyword = searchInput.value;
                if (clearBtn) clearBtn.classList.toggle('visible', Boolean(state.keyword.trim()));
                clearTimeout(searchTimer);
                searchTimer = setTimeout(loadTasks, 180);
            });
        }
        if (clearBtn) {
            clearBtn.addEventListener('click', () => {
                searchInput.value = '';
                state.keyword = '';
                clearBtn.classList.remove('visible');
                loadTasks();
            });
        }
    }

    document.addEventListener('DOMContentLoaded', () => {
        if ($('todo-panel-root')) {
            bindEvents();
            loadTasks();
        }
    });
})();
