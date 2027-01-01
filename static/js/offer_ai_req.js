/**
 * 报价订单 - 独立 AI 需求分析弹窗（支持任意粘贴文本 + 多张聊天截图视觉识别）
 * 复用后端 /api/ai/requirement-models、/api/ai/analyze-requirement、/api/ai/requirement-spot-prices
 * 分析结果一键带入 #smartInput 并可直通 batchInsertSmart() 预览插入 uni_offer。
 */
(function () {
    const MAX_IMAGES = 6;
    const STORAGE_TEXT_MODEL = 'offer_ai_req_text_model';
    const STORAGE_VISION_MODEL = 'offer_ai_req_vision_model';

    let _modelsLoaded = false;
    let _attachedImages = []; // [{ dataUrl, name, size }]
    let _lastAnalysis = null;
    let _followupHistory = [];
    let _timerHandle = null;
    let _timerStart = 0;
    let _isAnalyzing = false;

    function esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function getSelectedReqClient() {
        const sel = document.getElementById('aiReqCliId');
        if (!sel || !sel.value) return { cliId: '', cliName: '' };
        const opt = sel.selectedOptions && sel.selectedOptions[0];
        return {
            cliId: sel.value,
            cliName: opt ? opt.text.trim() : '',
        };
    }

    function tryMatchClientInOfferForm(clientHint) {
        const hint = String(clientHint || '').trim();
        if (!hint) return '';
        const sel = document.getElementById('formCliId');
        if (!sel || sel.value) return ''; // 已有选中客户时不覆盖
        const lower = hint.toLowerCase();
        for (let i = 0; i < sel.options.length; i++) {
            const opt = sel.options[i];
            if (!opt.value) continue;
            const txt = opt.text.trim().toLowerCase();
            if (txt && (txt.includes(lower) || lower.includes(txt))) {
                sel.value = opt.value;
                return opt.text.trim();
            }
        }
        return '';
    }

    async function loadRequirementModels(force) {
        if (_modelsLoaded && !force) return;
        const textSel = document.getElementById('aiReqTextModel');
        const visionSel = document.getElementById('aiReqVisionModel');
        try {
            const res = await fetch('/api/ai/requirement-models');
            const data = await res.json();
            if (!data || !data.success) return;

            const textModels = Array.isArray(data.text_models) ? data.text_models : [];
            const visionModels = Array.isArray(data.vision_models) ? data.vision_models : [];

            if (textSel) {
                const saved = localStorage.getItem(STORAGE_TEXT_MODEL) || '';
                let html = '<option value="">自动默认模型</option>';
                textModels.forEach(m => {
                    const label = m.label || `${m.name || m.provider}（${m.model || ''}）`;
                    html += `<option value="${esc(m.id)}">${esc(label)}</option>`;
                });
                textSel.innerHTML = html;
                if (saved && textModels.some(m => String(m.id) === saved)) {
                    textSel.value = saved;
                }
            }

            if (visionSel) {
                const savedV = localStorage.getItem(STORAGE_VISION_MODEL) || '';
                if (!visionModels.length) {
                    visionSel.innerHTML = '<option value="">未配置视觉模型（请启用 Kimi / Gemini）</option>';
                } else {
                    let html = '';
                    visionModels.forEach(m => {
                        html += `<option value="${esc(m.id)}">${esc(m.label || m.name)}</option>`;
                    });
                    visionSel.innerHTML = html;
                    if (savedV && visionModels.some(m => String(m.id) === savedV)) {
                        visionSel.value = savedV;
                    }
                }
            }
            _modelsLoaded = true;
        } catch (err) {
            console.error('加载 AI 需求分析模型失败:', err);
        }
    }

    function updateImagePreviewUI() {
        const listEl = document.getElementById('aiReqImageList');
        const countEl = document.getElementById('aiReqImageCount');
        const visionWrap = document.getElementById('aiReqVisionWrap');
        if (countEl) {
            countEl.textContent = _attachedImages.length
                ? `已附加 ${_attachedImages.length}/${MAX_IMAGES} 张截图`
                : '支持 Ctrl+V 直接粘贴聊天截图，或点击/拖拽上传（最多 6 张）';
        }
        if (visionWrap) {
            visionWrap.style.opacity = _attachedImages.length ? '1' : '0.72';
        }
        if (!listEl) return;
        if (!_attachedImages.length) {
            listEl.innerHTML = '';
            listEl.style.display = 'none';
            return;
        }
        listEl.style.display = 'flex';
        listEl.innerHTML = _attachedImages.map((img, idx) => `
            <div class="ai-req-thumb">
                <img src="${img.dataUrl}" alt="${esc(img.name || '截图')}" title="点击查看大图" onclick="window.openAiReqImagePreview(${idx})">
                <button type="button" class="ai-req-thumb-del" title="移除截图" onclick="window.removeAiReqImage(${idx})">&times;</button>
            </div>
        `).join('');
    }

    function addImageFiles(files) {
        if (!files || !files.length) return;
        const arr = Array.from(files);
        arr.forEach(file => {
            if (!file || !file.type || !file.type.startsWith('image/')) return;
            if (_attachedImages.length >= MAX_IMAGES) return;
            const reader = new FileReader();
            reader.onload = function (ev) {
                if (_attachedImages.length >= MAX_IMAGES) return;
                _attachedImages.push({
                    dataUrl: String(ev.target.result || ''),
                    name: file.name || `screenshot_${Date.now()}.png`,
                    size: file.size || 0,
                });
                updateImagePreviewUI();
            };
            reader.readAsDataURL(file);
        });
    }

    function handleModalPaste(e) {
        const modal = document.getElementById('aiReqModal');
        if (!modal || modal.style.display === 'none') return;
        const cb = e.clipboardData || window.clipboardData;
        if (!cb || !cb.items) return;
        const imgFiles = [];
        for (let i = 0; i < cb.items.length; i++) {
            const item = cb.items[i];
            if (item && item.type && item.type.startsWith('image/')) {
                const f = item.getAsFile();
                if (f) imgFiles.push(f);
            }
        }
        if (imgFiles.length) {
            e.preventDefault();
            addImageFiles(imgFiles);
        }
    }

    function startTimer(labelText) {
        stopTimer();
        _timerStart = Date.now();
        const statusEl = document.getElementById('aiReqStatus');
        const render = () => {
            if (!statusEl) return;
            const sec = ((Date.now() - _timerStart) / 1000).toFixed(1);
            statusEl.innerHTML = `<span class="ai-req-spinner"></span><span>${esc(labelText)}（${sec}s）</span>`;
            statusEl.style.display = 'flex';
            statusEl.style.color = '#2563eb';
        };
        render();
        _timerHandle = setInterval(render, 100);
    }

    function stopTimer(msg, isError) {
        if (_timerHandle) {
            clearInterval(_timerHandle);
            _timerHandle = null;
        }
        const statusEl = document.getElementById('aiReqStatus');
        if (!statusEl) return;
        if (!msg) {
            statusEl.style.display = 'none';
            statusEl.innerHTML = '';
            return;
        }
        statusEl.style.display = 'flex';
        statusEl.style.color = isError ? '#dc2626' : '#059669';
        statusEl.textContent = msg;
    }

    function parseLinesQtyMap(text) {
        const map = {};
        const mpns = [];
        String(text || '').split('\n').forEach(raw => {
            const line = raw.trim();
            if (!line) return;
            const parts = line.split(/[;；\t|\s]+/).filter(Boolean);
            if (!parts.length) return;
            const mpn = parts[0].trim();
            if (!mpn) return;
            const key = mpn.toUpperCase();
            if (!mpns.includes(mpn)) mpns.push(mpn);
            let qty = 0;
            if (parts.length >= 3) {
                const m = String(parts[2]).match(/(\d[\d,]*)/);
                if (m) qty = parseInt(m[1].replace(/,/g, ''), 10) || 0;
            } else if (parts.length === 2) {
                const m = String(parts[1]).match(/^(\d[\d,]*)/);
                if (m) qty = parseInt(m[1].replace(/,/g, ''), 10) || 0;
            }
            if (qty > 0) map[key] = qty;
        });
        return { mpns, qtyMap: map };
    }

    function pickTierForQty(tiers, reqQty) {
        if (!Array.isArray(tiers) || !tiers.length) return null;
        const parsed = tiers.map(t => {
            const qNum = parseInt(String(t.qty || '1').replace(/[^\d]/g, ''), 10) || 1;
            const pNum = parseFloat(String(t.price || '').replace(/[^\d.]/g, ''));
            return { qty: t.qty || `${qNum}+`, qNum, price: t.price || '', pNum };
        }).filter(x => !Number.isNaN(x.pNum) && x.pNum > 0);
        if (!parsed.length) return null;
        parsed.sort((a, b) => a.qNum - b.qNum);
        const target = reqQty > 0 ? reqQty : 1;
        let chosen = parsed[0];
        for (const item of parsed) {
            if (item.qNum <= target) chosen = item;
            else break;
        }
        return chosen;
    }

    function renderSpotCell(info, reqQty) {
        if (!info) return '<span style="color:var(--secondary);">-</span>';
        const link = info.link || info.search_url || '';
        const linkHtml = link ? ` <a href="${esc(link)}" target="_blank" rel="noopener" style="color:#2563eb;text-decoration:none;font-size:0.72rem;">核对</a>` : '';
        if (info.status === 'ok') {
            const stk = info.stock_text || (info.stock != null ? String(info.stock) : '-');
            const stkNum = Number(info.stock || 0);
            const enough = !reqQty || stkNum >= reqQty;
            const stkColor = enough ? '#059669' : '#d97706';
            const dcText = info.dc || '-';
            const matchWarn = info.match_type === 'contains' && info.mpn
                ? `<div style="font-size:0.7rem;color:#b45309;background:rgba(245,158,11,0.12);padding:1px 5px;border-radius:4px;margin-bottom:3px;display:inline-block;">包含匹配：<strong>${esc(info.mpn)}</strong></div>`
                : '';
            let tiersInner = '';
            if (Array.isArray(info.tiers) && info.tiers.length) {
                const matched = reqQty > 0 ? pickTierForQty(info.tiers, reqQty) : null;
                tiersInner = info.tiers.map(t => {
                    const lbl = `${t.qty || ''}:${t.price || ''}`;
                    const tq = parseInt(String(t.qty || '1').replace(/[^\d]/g, ''), 10) || 1;
                    if (matched && tq === matched.qNum) {
                        return `<strong style="color:#b91c1c;background:rgba(239,68,68,0.09);padding:0 3px;border-radius:3px;">${esc(lbl)}</strong>`;
                    }
                    return `<span>${esc(lbl)}</span>`;
                }).join(' / ');
            } else if (info.tiers_text) {
                tiersInner = esc(info.tiers_text);
            }
            return `
                <div>
                    ${matchWarn}
                    <div><strong style="color:${stkColor};">库存 ${esc(stk)}</strong> <span style="color:var(--secondary);font-size:0.72rem;margin-left:4px;">DC: ${esc(dcText)}</span>${linkHtml}</div>
                    ${tiersInner ? `<div style="font-size:0.72rem;margin-top:3px;line-height:1.45;">${tiersInner}</div>` : ''}
                </div>
            `;
        }
        if (info.status === 'captcha') return `<span style="color:#d97706;">需人工核验</span>${linkHtml}`;
        if (info.status === 'no_stock') return `<span style="color:var(--secondary);">无国内现货</span>${linkHtml}`;
        return `<span style="color:var(--secondary);">${esc(info.tiers_text || '查询超时')}</span>${linkHtml}`;
    }

    function renderRecommendCell(row) {
        const v = row && row.verify;
        if (!v) return '<span style="color:var(--secondary);font-size:0.74rem;">待查询</span>';
        if (v.passed) {
            const linkHtml = v.link ? ` <a href="${esc(v.link)}" target="_blank" rel="noopener" style="color:#2563eb;text-decoration:none;font-size:0.72rem;">现货页</a>` : '';
            return `
                <div style="background:rgba(16,185,129,0.08);border:1px solid rgba(16,185,129,0.32);border-radius:6px;padding:0.35rem 0.5rem;">
                    <div><span style="display:inline-block;padding:1px 5px;border-radius:4px;background:#059669;color:#fff;font-size:0.68rem;font-weight:700;margin-right:4px;">实时优选</span><strong>${esc(v.platform_label)}</strong>${linkHtml}</div>
                    <div style="margin-top:3px;font-size:0.76rem;">参考单价：<strong style="color:#b91c1c;">¥${Number(v.unit_price).toFixed(4)}</strong></div>
                    <div style="font-size:0.72rem;margin-top:2px;">库存 <strong style="color:#059669;">${Number(v.stock).toLocaleString()}</strong> · DC <strong>${esc(v.dc || '-')}</strong></div>
                    <div style="font-size:0.68rem;color:var(--secondary);margin-top:2px;">档位 ${esc(v.tier_qty_label || '')} · ${esc(v.matched_mpn || '')}</div>
                </div>
            `;
        }
        return `
            <div style="background:rgba(245,158,11,0.09);border:1px solid rgba(245,158,11,0.35);border-radius:6px;padding:0.35rem 0.5rem;">
                <span style="display:inline-block;padding:1px 5px;border-radius:4px;background:#d97706;color:#fff;font-size:0.68rem;font-weight:700;">暂无优选</span>
                <div style="color:#b45309;font-size:0.72rem;margin-top:3px;">${esc(v.reason || '暂无国内现货，请人工核对')}</div>
            </div>
        `;
    }

    function renderAnalysisResult(analysis, meta) {
        const box = document.getElementById('aiReqResultBox');
        if (!box) return;
        box.style.display = 'block';

        const prioColor = {
            '紧急': '#dc2626',
            '高': '#ea580c',
            '普通': '#2563eb',
            '低': '#64748b',
        }[analysis.priority] || '#2563eb';

        const keyInfo = Array.isArray(analysis.key_info) ? analysis.key_info : [];
        const risks = Array.isArray(analysis.risks) ? analysis.risks : [];
        const suggestions = Array.isArray(analysis.suggestions) ? analysis.suggestions : [];
        const lines = Array.isArray(analysis.inquiry_lines) ? analysis.inquiry_lines : [];
        const detectedClient = String(analysis.detected_client || '').trim();
        const ocrText = String(analysis.ocr_text || '').trim();
        const modelInfo = meta ? `${meta.account_name || meta.provider || ''} · ${meta.model || ''}${meta.elapsed_ms ? ` · ${(meta.elapsed_ms / 1000).toFixed(1)}s` : ''}` : '';

        box.innerHTML = `
            <div class="ai-req-result-card">
                <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:0.4rem;margin-bottom:0.6rem;">
                    <div style="display:flex;align-items:center;flex-wrap:wrap;gap:0.4rem;">
                        <span class="ai-req-badge" style="background:rgba(37,99,235,0.12);color:#2563eb;">${esc(analysis.intent || '客户需求')}</span>
                        <span class="ai-req-badge" style="background:${prioColor};color:#fff;">优先级：${esc(analysis.priority || '普通')}</span>
                        ${analysis.recommended_role ? `<span class="ai-req-badge" style="background:rgba(15,23,42,0.08);color:var(--text-main);">建议岗位：${esc(analysis.recommended_role)}</span>` : ''}
                        ${detectedClient ? `<span class="ai-req-badge" style="background:rgba(16,185,129,0.12);color:#047857;">识别客户：${esc(detectedClient)}</span>` : ''}
                    </div>
                    ${modelInfo ? `<span style="font-size:0.74rem;color:var(--secondary);">${esc(modelInfo)}</span>` : ''}
                </div>

                ${analysis.summary ? `<div style="font-size:0.86rem;line-height:1.55;margin-bottom:0.65rem;color:var(--text-main);">${esc(analysis.summary)}</div>` : ''}

                ${keyInfo.length ? `
                    <div style="margin-bottom:0.6rem;">
                        <div class="ai-req-subhead">关键信息</div>
                        <div style="display:flex;flex-wrap:wrap;gap:0.35rem;">
                            ${keyInfo.map(k => `<span class="ai-req-chip">${esc(k)}</span>`).join('')}
                        </div>
                    </div>
                ` : ''}

                ${risks.length ? `
                    <div style="margin-bottom:0.6rem;padding:0.5rem 0.65rem;border-radius:6px;background:rgba(245,158,11,0.1);border:1px solid rgba(245,158,11,0.3);">
                        <div class="ai-req-subhead" style="color:#b45309;margin-bottom:0.25rem;">排坑与风险提示</div>
                        <ul style="margin:0;padding-left:1.1rem;font-size:0.8rem;line-height:1.5;color:var(--text-main);">
                            ${risks.map(r => `<li>${esc(r)}</li>`).join('')}
                        </ul>
                    </div>
                ` : ''}

                ${suggestions.length ? `
                    <div style="margin-bottom:0.7rem;">
                        <div class="ai-req-subhead">下一步建议</div>
                        <ul style="margin:0;padding-left:1.1rem;font-size:0.8rem;line-height:1.5;color:var(--text-main);">
                            ${suggestions.map(s => `<li>${esc(s)}</li>`).join('')}
                        </ul>
                    </div>
                ` : ''}

                ${ocrText ? `
                    <details style="margin-bottom:0.7rem;font-size:0.78rem;color:var(--secondary);">
                        <summary style="cursor:pointer;user-select:none;">查看截图识别原文</summary>
                        <pre style="margin:0.4rem 0 0;padding:0.5rem;border-radius:4px;background:var(--light);border:1px solid var(--border);white-space:pre-wrap;font-family:Consolas,monospace;font-size:0.76rem;color:var(--text-main);">${esc(ocrText)}</pre>
                    </details>
                ` : ''}

                <div style="border-top:1px solid var(--border);padding-top:0.7rem;">
                    <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:0.4rem;margin-bottom:0.4rem;">
                        <label for="aiReqLinesEdit" style="font-weight:600;font-size:0.84rem;color:var(--text-main);">
                            标准询价明细（可手动微调，每行格式：型号 品牌 数量）
                        </label>
                        <button type="button" id="aiReqSpotBtn" class="btn" style="padding:0.28rem 0.65rem;font-size:0.78rem;" onclick="window.runAiReqSpotCheck()">
                            查三平台国内现货
                        </button>
                    </div>
                    <textarea id="aiReqLinesEdit" rows="${Math.min(8, Math.max(3, lines.length + 1))}"
                        placeholder="未识别到具体型号行，可在此手动补充：型号 品牌 数量"
                        style="width:100%;padding:0.5rem;border:1px solid var(--border);border-radius:4px;font-family:Consolas,monospace;font-size:0.84rem;resize:vertical;">${esc(lines.join('\n'))}</textarea>
                    <div id="aiReqSpotBox" style="margin-top:0.65rem;display:none;"></div>
                </div>

                <div style="margin-top:0.75rem;padding-top:0.7rem;border-top:1px dashed var(--border);">
                    <div style="display:flex;align-items:center;justify-content:space-between;gap:0.4rem;margin-bottom:0.35rem;">
                        <label for="aiReqFollowupInput" style="font-weight:600;font-size:0.82rem;color:var(--text-main);">
                            继续追问 / 修正分析结果
                        </label>
                        <span style="font-size:0.72rem;color:var(--secondary);">Enter 发送追问 · Ctrl+Enter 换行</span>
                    </div>
                    ${_followupHistory.length ? `
                        <div style="display:flex;flex-wrap:wrap;gap:0.35rem;margin-bottom:0.45rem;">
                            ${_followupHistory.map((q, idx) => `<span class="ai-req-chip" style="background:rgba(37,99,235,0.08);border-color:rgba(37,99,235,0.25);">第${idx + 1}轮：${esc(q)}</span>`).join('')}
                        </div>
                    ` : ''}
                    <div style="display:flex;gap:0.5rem;align-items:flex-end;">
                        <textarea id="aiReqFollowupInput" rows="2"
                            placeholder="例如：把第2个型号数量改成500；或者：客户要求原厂标签且按美元报价，重新评估风险和建议..."
                            onkeydown="window.handleAiReqFollowupKeydown(event)"
                            style="flex:1;padding:0.48rem 0.55rem;border:1px solid var(--border);border-radius:6px;font-size:0.82rem;line-height:1.45;resize:vertical;box-sizing:border-box;"></textarea>
                        <button type="button" id="aiReqFollowupBtn" class="btn btn-primary" onclick="window.runAiReqFollowup()"
                            style="padding:0.48rem 0.9rem;font-size:0.82rem;font-weight:600;white-space:nowrap;">
                            追问并重新分析
                        </button>
                    </div>
                </div>

                <div style="display:flex;justify-content:flex-end;flex-wrap:wrap;gap:0.55rem;margin-top:0.85rem;padding-top:0.7rem;border-top:1px solid var(--border);">
                    <button type="button" class="btn" onclick="window.applyAiReqToOffer(false)">仅带入智能输入框</button>
                    <button type="button" class="btn btn-primary" onclick="window.applyAiReqToOffer(true)">带入并预览插入报价</button>
                </div>
            </div>
        `;
    }

    window.openAiReqModal = function () {
        const modal = document.getElementById('aiReqModal');
        if (!modal) return;
        // 若新增报价弹窗已选了客户，直接同步到需求分析客户下拉
        const offerCli = document.getElementById('formCliId');
        const reqCli = document.getElementById('aiReqCliId');
        if (reqCli && offerCli && offerCli.value) {
            reqCli.value = offerCli.value;
        }
        modal.style.display = 'flex';
        loadRequirementModels(false);
        setTimeout(() => {
            if (reqCli && !reqCli.value) {
                reqCli.focus();
            } else {
                const ta = document.getElementById('aiReqTextInput');
                if (ta) ta.focus();
            }
        }, 60);
    };

    window.closeAiReqModal = function () {
        const modal = document.getElementById('aiReqModal');
        if (modal) modal.style.display = 'none';
        stopTimer();
    };

    window.clearAiReqInput = function () {
        const ta = document.getElementById('aiReqTextInput');
        if (ta) ta.value = '';
        _attachedImages = [];
        _lastAnalysis = null;
        _followupHistory = [];
        updateImagePreviewUI();
        const box = document.getElementById('aiReqResultBox');
        if (box) {
            box.style.display = 'none';
            box.innerHTML = '';
        }
        stopTimer();
    };

    window.removeAiReqImage = function (idx) {
        _attachedImages.splice(idx, 1);
        updateImagePreviewUI();
    };

    window.openAiReqImagePreview = function (idx) {
        const img = _attachedImages[idx];
        if (!img || !img.dataUrl) return;
        const w = window.open('', '_blank');
        if (w) {
            w.document.write(`<title>${esc(img.name || '截图预览')}</title><body style="margin:0;background:#111;display:flex;align-items:center;justify-content:center;min-height:100vh;"><img src="${img.dataUrl}" style="max-width:96vw;max-height:96vh;"></body>`);
        }
    };

    window.runAiReqAnalysis = async function () {
        if (_isAnalyzing) return;
        const cliSel = document.getElementById('aiReqCliId');
        const textEl = document.getElementById('aiReqTextInput');
        const channelEl = document.getElementById('aiReqChannel');
        const textModelEl = document.getElementById('aiReqTextModel');
        const visionModelEl = document.getElementById('aiReqVisionModel');
        const runBtn = document.getElementById('aiReqRunBtn');

        const { cliId, cliName } = getSelectedReqClient();
        if (!cliId) {
            stopTimer('请先选择客户（必填），AI 将结合客户档案与历史报价进行分析', true);
            if (cliSel) cliSel.focus();
            return;
        }

        const text = (textEl ? textEl.value : '').trim();
        const images = _attachedImages.map(x => x.dataUrl);
        if (!text && !images.length) {
            stopTimer('请先粘贴需求文本，或按 Ctrl+V 粘贴至少一张聊天截图', true);
            return;
        }

        let accountId = textModelEl ? textModelEl.value : '';
        if (typeof window.getOfferUnifiedAgentId === 'function' && window.getOfferUnifiedAgentId()) { accountId = window.getOfferUnifiedAgentId(); }
        const visionAccountId = visionModelEl ? visionModelEl.value : '';
        if (accountId) localStorage.setItem(STORAGE_TEXT_MODEL, accountId);
        if (visionAccountId) localStorage.setItem(STORAGE_VISION_MODEL, visionAccountId);

        _isAnalyzing = true;
        if (runBtn) {
            runBtn.disabled = true;
            runBtn.setAttribute('aria-disabled', 'true');
            runBtn.textContent = '分析中...';
        }
        startTimer(images.length
            ? `正在结合客户「${cliName}」档案识别 ${images.length} 张截图并分析需求`
            : `正在结合客户「${cliName}」档案与历史报价分析需求`);

        try {
            const res = await fetch('/api/ai/analyze-requirement', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    text,
                    images,
                    cli_id: cliId,
                    cli_name: cliName,
                    source_channel: channelEl ? channelEl.value : '社媒/粘贴',
                    account_id: accountId,
                    vision_account_id: visionAccountId,
                }),
            });
            const data = await res.json();
            if (!data || !data.success) {
                stopTimer((data && data.message) || 'AI 需求分析失败', true);
                return;
            }
            _lastAnalysis = data.analysis || {};
            _followupHistory = [];
            const cnt = Array.isArray(_lastAnalysis.inquiry_lines) ? _lastAnalysis.inquiry_lines.length : 0;
            stopTimer(`分析完成，共提取 ${cnt} 条型号明细`, false);
            renderAnalysisResult(_lastAnalysis, data.meta);
        } catch (err) {
            stopTimer(`请求异常：${err.message || err}`, true);
        } finally {
            _isAnalyzing = false;
            if (runBtn) {
                runBtn.disabled = false;
                runBtn.removeAttribute('aria-disabled');
                runBtn.textContent = '开始 AI 分析';
            }
        }
    };

    window.handleAiReqFollowupKeydown = function (e) {
        if (e.key === 'Enter' && !e.ctrlKey && !e.shiftKey && !e.metaKey && !e.isComposing) {
            e.preventDefault();
            window.runAiReqFollowup();
        } else if (e.key === 'Enter' && e.ctrlKey) {
            const el = e.target;
            const start = el.selectionStart;
            const end = el.selectionEnd;
            el.value = el.value.slice(0, start) + '\n' + el.value.slice(end);
            el.selectionStart = el.selectionEnd = start + 1;
            e.preventDefault();
        }
    };

    window.runAiReqFollowup = async function () {
        if (_isAnalyzing) return;
        const inputEl = document.getElementById('aiReqFollowupInput');
        const followupBtn = document.getElementById('aiReqFollowupBtn');
        const runBtn = document.getElementById('aiReqRunBtn');
        const linesEl = document.getElementById('aiReqLinesEdit');
        const textEl = document.getElementById('aiReqTextInput');
        const channelEl = document.getElementById('aiReqChannel');
        const textModelEl = document.getElementById('aiReqTextModel');

        const question = (inputEl ? inputEl.value : '').trim();
        if (!question) {
            stopTimer('请先输入追问内容或修改要求', true);
            if (inputEl) inputEl.focus();
            return;
        }
        const { cliId, cliName } = getSelectedReqClient();
        if (!cliId) {
            stopTimer('请先选择客户（必填）', true);
            return;
        }
        if (!_lastAnalysis) {
            stopTimer('请先执行一次 AI 分析后再追问', true);
            return;
        }

        // 将用户手动微调后的标准明细同步到 previous_analysis
        const prevPayload = Object.assign({}, _lastAnalysis);
        if (linesEl) {
            prevPayload.inquiry_lines = linesEl.value
                .split('\n')
                .map(s => s.trim())
                .filter(Boolean);
        }

        let accountId = textModelEl ? textModelEl.value : '';
        if (typeof window.getOfferUnifiedAgentId === 'function' && window.getOfferUnifiedAgentId()) { accountId = window.getOfferUnifiedAgentId(); }
        if (accountId) localStorage.setItem(STORAGE_TEXT_MODEL, accountId);

        _isAnalyzing = true;
        if (followupBtn) {
            followupBtn.disabled = true;
            followupBtn.setAttribute('aria-disabled', 'true');
            followupBtn.textContent = '重新分析中...';
        }
        if (runBtn) {
            runBtn.disabled = true;
            runBtn.setAttribute('aria-disabled', 'true');
        }
        startTimer(`正在根据第 ${_followupHistory.length + 1} 轮追问重新分析`);

        try {
            const res = await fetch('/api/ai/analyze-requirement', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    text: (textEl ? textEl.value : '').trim(),
                    images: [],
                    cli_id: cliId,
                    cli_name: cliName,
                    source_channel: channelEl ? channelEl.value : '社媒/粘贴',
                    account_id: accountId,
                    followup: question,
                    previous_analysis: prevPayload,
                    followup_history: _followupHistory,
                }),
            });
            const data = await res.json();
            if (!data || !data.success) {
                stopTimer((data && data.message) || '追问重新分析失败', true);
                return;
            }
            _followupHistory.push(question);
            _lastAnalysis = data.analysis || {};
            const cnt = Array.isArray(_lastAnalysis.inquiry_lines) ? _lastAnalysis.inquiry_lines.length : 0;
            stopTimer(`第 ${_followupHistory.length} 轮追问已完成，当前共 ${cnt} 条型号明细`, false);
            renderAnalysisResult(_lastAnalysis, data.meta);
            setTimeout(() => {
                const nextInput = document.getElementById('aiReqFollowupInput');
                if (nextInput) nextInput.focus();
            }, 60);
        } catch (err) {
            stopTimer(`追问请求异常：${err.message || err}`, true);
        } finally {
            _isAnalyzing = false;
            const curFollowupBtn = document.getElementById('aiReqFollowupBtn');
            if (curFollowupBtn) {
                curFollowupBtn.disabled = false;
                curFollowupBtn.removeAttribute('aria-disabled');
                curFollowupBtn.textContent = '追问并重新分析';
            }
            if (runBtn) {
                runBtn.disabled = false;
                runBtn.removeAttribute('aria-disabled');
                runBtn.textContent = '开始 AI 分析';
            }
        }
    };

    window.runAiReqSpotCheck = async function () {
        const linesEl = document.getElementById('aiReqLinesEdit');
        const spotBox = document.getElementById('aiReqSpotBox');
        const spotBtn = document.getElementById('aiReqSpotBtn');
        if (!linesEl || !spotBox) return;

        const { mpns, qtyMap } = parseLinesQtyMap(linesEl.value);
        if (!mpns.length) {
            spotBox.style.display = 'block';
            spotBox.innerHTML = '<div style="color:#d97706;font-size:0.78rem;">当前没有可查询的型号，请先确认上方明细。</div>';
            return;
        }
        if (spotBtn) spotBtn.disabled = true;
        spotBox.style.display = 'block';
        spotBox.innerHTML = '<div style="display:flex;align-items:center;gap:0.45rem;color:#2563eb;font-size:0.78rem;"><span class="ai-req-spinner"></span><span>正在实时查询立创 / 云汉 / 圣禾堂国内现货（最多前 5 个型号）...</span></div>';

        try {
            const res = await fetch('/api/ai/requirement-spot-prices', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ mpns: mpns.slice(0, 5), req_qty_map: qtyMap }),
            });
            const data = await res.json();
            if (!data || !data.success || !Array.isArray(data.items)) {
                spotBox.innerHTML = `<div style="color:#dc2626;font-size:0.78rem;">查价失败：${esc((data && data.message) || '未知错误')}</div>`;
                return;
            }
            spotBox.innerHTML = `
                <div style="overflow-x:auto;border:1px solid var(--border);border-radius:6px;">
                    <table style="width:100%;border-collapse:collapse;font-size:0.75rem;">
                        <thead>
                            <tr style="background:var(--light);">
                                <th style="padding:0.4rem 0.5rem;text-align:left;border-bottom:1px solid var(--border);white-space:nowrap;">型号 / 需求量</th>
                                <th style="padding:0.4rem 0.5rem;text-align:left;border-bottom:1px solid var(--border);min-width:190px;">现货优选推荐（含税RMB）</th>
                                <th style="padding:0.4rem 0.5rem;text-align:left;border-bottom:1px solid var(--border);">立创 (LCSC)</th>
                                <th style="padding:0.4rem 0.5rem;text-align:left;border-bottom:1px solid var(--border);">云汉 (ICKey)</th>
                                <th style="padding:0.4rem 0.5rem;text-align:left;border-bottom:1px solid var(--border);">圣禾堂 (Bomman)</th>
                            </tr>
                        </thead>
                        <tbody>
                            ${data.items.map(row => {
                                const key = String(row.mpn || '').trim().toUpperCase();
                                const reqQty = qtyMap[key] || 0;
                                const qtyTag = reqQty > 0
                                    ? `<div style="margin-top:2px;"><span style="display:inline-block;padding:0 5px;border-radius:4px;background:rgba(59,130,246,0.12);color:#1d4ed8;font-size:0.68rem;font-weight:600;">需求 ${reqQty}</span></div>`
                                    : '';
                                return `
                                    <tr>
                                        <td style="padding:0.4rem 0.5rem;border-bottom:1px solid var(--border);font-family:Consolas,monospace;font-weight:600;white-space:nowrap;vertical-align:top;">${esc(row.mpn || '')}${qtyTag}</td>
                                        <td style="padding:0.4rem 0.5rem;border-bottom:1px solid var(--border);vertical-align:top;">${renderRecommendCell(row)}</td>
                                        <td style="padding:0.4rem 0.5rem;border-bottom:1px solid var(--border);vertical-align:top;">${renderSpotCell(row.lcsc, reqQty)}</td>
                                        <td style="padding:0.4rem 0.5rem;border-bottom:1px solid var(--border);vertical-align:top;">${renderSpotCell(row.ickey, reqQty)}</td>
                                        <td style="padding:0.4rem 0.5rem;border-bottom:1px solid var(--border);vertical-align:top;">${renderSpotCell(row.bomman, reqQty)}</td>
                                    </tr>
                                `;
                            }).join('')}
                        </tbody>
                    </table>
                </div>
            `;
        } catch (err) {
            spotBox.innerHTML = `<div style="color:#dc2626;font-size:0.78rem;">查价请求异常：${esc(err.message || err)}</div>`;
        } finally {
            if (spotBtn) spotBtn.disabled = false;
        }
    };

    window.applyAiReqToOffer = function (openPreview) {
        const linesEl = document.getElementById('aiReqLinesEdit');
        const smartEl = document.getElementById('smartInput');
        const msgEl = document.getElementById('smartMsg');
        const cliSel = document.getElementById('formCliId');

        const linesText = (linesEl ? linesEl.value : '').trim();
        if (!linesText) {
            stopTimer('请先确保「标准询价明细」中至少有一行型号', true);
            return;
        }
        if (smartEl) {
            smartEl.value = linesText;
        }

        // 将需求分析里必选的客户同步到新增报价弹窗的客户下拉
        const { cliId, cliName } = getSelectedReqClient();
        let syncedCli = '';
        if (cliSel && cliId) {
            cliSel.value = cliId;
            syncedCli = cliName;
        } else if (_lastAnalysis && _lastAnalysis.detected_client) {
            syncedCli = tryMatchClientInOfferForm(_lastAnalysis.detected_client);
        }

        window.closeAiReqModal();

        const addModal = document.getElementById('addModal');
        const lineCount = linesText.split('\n').filter(l => l.trim()).length;
        if (msgEl) {
            msgEl.textContent = `已从 AI 需求分析带入 ${lineCount} 条明细` + (syncedCli ? `（客户：${syncedCli}）` : '');
            msgEl.style.color = '#059669';
        }

        if (openPreview) {
            if (cliSel && !cliSel.value) {
                if (addModal) addModal.style.display = 'flex';
                if (msgEl) {
                    msgEl.textContent = `已带入 ${lineCount} 条明细，请先选择客户后再点击「提交」预览插入`;
                    msgEl.style.color = '#d97706';
                }
                cliSel.focus();
                return;
            }
            if (typeof window.batchInsertSmart === 'function') {
                window.batchInsertSmart();
            }
        } else {
            if (addModal) addModal.style.display = 'flex';
        }
    };

    document.addEventListener('DOMContentLoaded', () => {
        const modal = document.getElementById('aiReqModal');
        if (modal) {
            modal.addEventListener('click', (e) => {
                if (e.target === modal) window.closeAiReqModal();
            });
        }
        document.addEventListener('paste', handleModalPaste);

        const fileInput = document.getElementById('aiReqImageFile');
        if (fileInput) {
            fileInput.addEventListener('change', (e) => {
                addImageFiles(e.target.files);
                e.target.value = '';
            });
        }

        const dropzone = document.getElementById('aiReqDropzone');
        if (dropzone) {
            dropzone.addEventListener('dragover', (e) => {
                e.preventDefault();
                dropzone.classList.add('is-dragover');
            });
            dropzone.addEventListener('dragleave', () => {
                dropzone.classList.remove('is-dragover');
            });
            dropzone.addEventListener('drop', (e) => {
                e.preventDefault();
                dropzone.classList.remove('is-dragover');
                if (e.dataTransfer && e.dataTransfer.files) {
                    addImageFiles(e.dataTransfer.files);
                }
            });
        }
    });
})();
