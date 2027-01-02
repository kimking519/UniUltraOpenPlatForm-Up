# 错误记录与修复方案

## 2026-12-25: 供应商批量导入模板链接 404 与导入/资料编辑隐患修复

### 问题与根因
1. 旧供应商页「下载CSV模板」链接指向 `/static/template_vendor.csv`，仓库中该文件不存在（点击 404）；CSV 解析直接 `split(',')` 且无条件跳过第一行，无表头文件会丢第一条数据，文本含英文逗号也会错位。
2. 新版导入测试中暴露出：若 Excel 单元格留空，空字符串进入 `update_vendor` 会覆盖系统原有非空字段。
3. 供应商页传给前端 `tojson` 的行字典含 `datetime` 字段（`created_at`/`updated_at`）导致 Jinja 渲染 `TypeError: Object of type datetime is not JSON serializable`（HTTP 500）。

### 修复方案
- 改为后端动态生成 `.xlsx` 模板 `/api/vendor/template.xlsx`（无示例脏数据行、带批注与下拉验证、附填写说明 Sheet）；CSV 用 `csv.reader` 解析并只在检测到表头行时跳过；导入前过滤空白值仅传非空字段到 `update_vendor`，保证空白格不清空原数据。
- 路由层将 `row_items` 所有值预先转成字符串再 `tojson` 传给前端 `ROW_DATA`；弹窗布局补 `min-height:0` 与作用域 CSS 覆盖全局竖排样式。已用内存单测与 8001 浏览器测试验证。

## 2026-12-25: 订单详情手动改 KRW/USD/JPY 后外币价格被重算变化

### 根因分析
1. Sills/db_offer.py 的 update_offer 在修改 price_kwr/price_usd/price_jpy 时，反算 RMB 后又用 RMB 把另外两个外币字段重算覆盖写库；导致改 KRW 会改掉手填的 USD/JPY，改总报价分摊单价时也会覆盖其它币种。
2. /api/offer/update（main.py 与 routes/offer.py）返回 prices 时对 price_kwr 强制 round(...,1)、price_jpy round(...,2)，前端 applyReturnedPrices 用该返回值覆盖整行 4 个价格单元格（含刚编辑的单元格），导致刚输入的原币小数位被舍入变化。

### 修复方案
- update_offer：修改任一外币字段时原币值按输入原样写库，仅反算 offer_price_rmb 供利润/汇总联动；不再覆盖其它两个外币字段。手动改 offer_price_rmb 时的 RMB→外汇联动保留（原有测试 test_rmb_update_recalculates_only_current_offer 依赖此行为）。
- 两处 /api/offer/update 的 prices 改为返回未舍入 float；订单详情前端 applyReturnedPrices 增加 editedField 参数跳过刚编辑的单元格，编辑框失焦后原样显示用户输入值；改行总报价弹窗提示同步去掉「自动回算其它币种」。
- 新增单元测试 test_fx_update_preserves_other_currencies_and_exact_input，pytest 6/6 通过。

## 2026-12-25: 客户订单详情银行流水金额显示 241,006.04 而非 477,000 韩元

### 根因分析
订单 OM2026121801395413CA（UNI2026012102，总价 KRW 477,000）关联的银行流水 BT-20261218011338-998F 原始金额确为 KRW 477,000。因两个订单的 transaction_code 填了同一交易编号（2025 年老单 UNI2025012102 的前导 0 在 Excel 中丢失为 19901...），历史导入（2026-12-18 01:39:54）将同一笔流水同时关联到两单并拆分了 allocation_amount：本单 241,006.04 + 老单 UNI2025012102 235,993.96 = 477,000.00。详情卡片原本展示 allocation_amount（分摊额）故显示非全额。

### 处理方案
1. 展示层（已完成）：卡片主金额改为银行流水总额 transaction_amount，部分分摊时附橙色「本单分摊」小字说明。
2. 数据层（已按用户确认执行完成）：通过 `delete_ledger('LED-20261218013954-4BFEAE96')` 先解除老单 UNI2025012102 的分摊，再 `update_ledger('LED-20261218013954-85158D35', allocation_amount=477000)` 将本单分摊改为全额。结果：本单 `paid_amount` 241006.04→477000.0、老单 `paid_amount` 235993.96→0.0，两单总价缓存与 `is_paid`/`is_finished` 人工标记均未变动；流水 `BT-20261218011338-998F` `is_matched=1`、`matched_amount=477000`。注意老单的 `transaction_code` 仍保留 `1990100019000026030422726243`（未按用户指示清空），手动再次执行「批量补关联流水」时仍可能按交易编码重新挂上该笔流水。

## 2026-12-25: 已完结历史订单在「管理器台账差额」体检中误报（客户先付款/合并打款）

### 问题描述
客户订单如 `UNI2025090801`（`OM2026121801395362B7`）标记已完结，管理器汇总 RMB 118,473.87，但体检报台账已分摊折算只有 RMB 70,549.78，差额 RMB 47,924.09。

### 根因分析
业务上客户先合并/预付打款，历史允许一笔银行流水对应多个订单；历史导入时受「一单一交易编码」限制只关联了部分流水，差额挂在其他流水或未补挂。所有 43 条报警单经核查 100% 均为 `is_paid=1 且 is_finished=1`，属于人工已确认收款的历史账务状态，并非未收款风险。而体检未过滤 `is_paid`/`is_finished`，把历史已人工确认完结的单重新报为风险。

### 修复方案（用户最终确认：按订单日期过滤）
先按用户选定改动 A 加了 `is_paid=0 AND is_finished=0`，随后用户要求改为「不要忽略已付款/已完结，只忽略 2026-01-01 以前的数据」。最终 SQL 过滤条件为：`COALESCE(m.total_price_rmb, 0) > 0 AND m.order_date >= '2026-01-01'`，同步更新 `rule_desc`/`how_to_fix` 与函数 docstring；不放开一单多流水补关联逻辑，不修改任何历史订单、流水或台账数据。验证结果：报警 9 条，全部为 2026-01 至 2026-07 订单（含已付款已完结单），2025 年订单 `UNI2025090801` 已排除。

## 2026-12-25: 跳转客户订单详情页时闪出大图标（FOUC 未套样式先渲染）

### 问题描述
打开/跳转到 `/order_manager/{id}` 详情页瞬间会闪出一个大图标。

### 根因分析
详情页 `<style>` 块放在第 549 行（在所有页面正文和 `#addOrderModal`/`#purchaseModal` 两个弹窗 HTML 之后），且两个弹窗没有内联 `display:none`（只靠后面的 CSS 隐藏），其中添加报价弹窗内的放大镜 SVG `.om-search-icon` 等多个 `<svg>` 标签没有写 `width`/`height` 属性。浏览器流式解析 HTML 在读到第 549 行样式前会先绘制页面，导致弹窗短暂可见且 SVG 按浏览器默认大尺寸（300×150）渲染，形成大图标闪现。

### 修复方案
1. `layout.html` 的 `<head>` 末尾新增通用 `{% block extra_css %}` 槽位（对其他页面默认空块无影响）；将详情页整个 `<style>` 块移入该槽位（在 `<head>` 内先于首屏绘制加载）。
2. `#addOrderModal`、`#purchaseModal` 直接加内联 `style="display: none;"` 兜底（弹窗打开/关闭 JS 直接写 `style.display` 完全兼容）。
3. 详情页所有缺少宽高的 `<svg>` 补齐固定像素属性（搜索图标 18×18，其余小图标 16×16）。

### 验证结果
模板热更新在 8001 生效（无需重启）。用 MutationObserver + RAF 在普通模式与 6 倍 CPU 降速下全程监测：首屏可见 SVG 最大宽度仅 26px、无任何 >60px 的大图标出现；两个弹窗打开（display=flex）与关闭（display=none）均正常。

---

## 2026-12-25: 体检「管理器台账差额」把美元/韩元原币当人民币相减致误报与漏报，台账自动匹配混算币种

### 问题描述
客户订单 `UNI2026101501`（USD 单，RMB 总价 5,064.84）在银行流水有 `772.21` 分配额，体检报「台账已分摊RMB 772.21、差额RMB 4,292.63」。实际该笔分配是 **USD 772.21 美元**（按汇率 6.5589 折算 RMB 5,064.85，与总价仅差 0.01 元汇率尾差），货款早已收齐。

### 根因分析
1. `_build_manager_ledger_gap` SQL 直接 `SUM(bl.allocation_amount)` 不区分币种，把原币数当 RMB 与 `total_price_rmb` 相减，阈值仅 `> 0.01` 无汇率容差；且未过滤 `biz_type`，退款/退邮流水也会被算入分摊。结果：对小额 USD/JPY 原币单造出假缺口（旧口径当前 8 条全是此类误报）；对几十万/上百万的 KRW 流水又误判已超额收齐，掩盖了约数十单真实收款缺口。
2. 同类币种混算：`get_ledger_summary` 将原币 `total_received` 与 RMB `total_price` 比较计算 `payment_progress` 和 `is_paid`；`auto_match_by_payer_name` 拿原币 `tx_amount` 和「RMB总价 − 原币paid_amount」做金额相近比较，且 SQL 中字面量 `'%'` 在 PostgreSQL psycopg3 下触发占位符转义错误直接崩溃；`batch_link_transactions` 拿订单 RMB 金额与流水原币剩余额做 `min()`/分摊，导致单订单只分摊到一千多原币。

### 修复方案
1. 体检 `_build_manager_ledger_gap`：逐笔按流水币种 `convert_currency_to_rmb` 折算 RMB 汇总，只统计 `biz_type='payment'` 货款流水；差额需 `> max(10元, 订单总额0.5%)` 容差才预警；详情同时展示折算 RMB、原币分摊明细与允许容差，按钮直达 `/order_manager/{manager_id}`；`rule_desc` 与修改建议同步更新。
2. `get_ledger_summary` 用货款流水 RMB 合计计算进度与已付判定并返回 `total_received_rmb`。
3. `auto_match_by_payer_name` 将订单未收尾款 RMB 用 `convert_currency` 换算到流水原币后再做 ±10% 相近比较；SQL 中 `'%'` 改为绑定参数避免 psycopg3 转义报错；创建关联时分配额不超过流水剩余可分配原币额。
4. `batch_link_transactions` 将未分配订单的 RMB 金额先换算到流水原币币种，再计算分摊权重与 `min()` 分配上限。

### 影响模块与验证
- `Sills/tracker_health_check.py`、`Sills/db_bank_ledger.py`、`Sills/db_order_manager.py`（不改表结构、不改任何真实数据；修复后 `UNI2026101501` 等 8 条外币误报全部消除，25 项体检 SQL 报错为 0，mock 测试未产生任何真实台账写入）

---

## 2026-12-25: 订单详情顶部汇总卡「已收款 (RMB)」一直显示 `--` 空白

### 问题描述
订单详情页顶部第 4 张汇总卡「已收款 (RMB)」金额位置一直显示 `--`，而左下方银行流水卡的「已收款」正常有值。

### 根因分析
重构流水加载与汇总实时重算时，进度条与百分比胶囊已改为在 `recalcDetailDOM()` 中通过 `window._lastRecvRmb` 更新，但大数字元素 `#sumReceivedRmb` 的 `textContent` 赋值在替换 `loadBankLedgers` 时被遗漏，DOM 初始占位符 `--` 无人覆盖。

### 修复方案
在 `recalcDetailDOM()` 中补充 `setTxt('sumReceivedRmb', fmtComma(recvRmb))`，并同步注释说明。已在运行中的 8001 实测 KRW 单显示 4,331.28、USD 单显示 5,064.85（均与左侧流水卡折算 RMB 一致）。

### 影响模块
- `templates/order_manager_detail.html`

---

## 2026-12-25: 客户订单管理生成PI/CI币种错误（USD单生成成KRW的PI/CI）

### 问题描述
客户订单管理列表中币种（`transaction_currency`）为 USD 的订单（如 `UNI2026101501`），勾选后点「生成PI」实际生成的是 KRW 模板的 PI；JPY 订单同理也会先命中 KRW。

### 根因分析
`/api/order_manager/generate_pi` 与 `/api/order_manager/generate_ci` 的币种判断为：`if total_price_kwr > 0: KRW elif total_price_usd > 0: USD elif total_price_jpy > 0: JPY`（报价行价格字段也同样先判 `price_kwr > 0`）。但系统里每条报价单都会被汇率换算自动填上 `price_kwr`/`total_price_kwr`，导致所有币种非零的 KRW 值永远优先命中，USD/JPY 订单几乎全部走错为 KRW。

### 修复方案
1. `Sills/db_order_manager.py` 新增 `resolve_doc_currency(manager)`：直接取订单交易币种 `transaction_currency`（经 `resolve_order_currency` 归一化为 KRW/USD/JPY，与列表「币种」列完全一致；模板无对应币种时兜底 KRW）。
2. `main.py` 两个接口统一改为 `currency_type = resolve_doc_currency(manager)` 并映射对应生成器：PI 分别走 `generate_pi_from_offers`（KRW）/`generate_pi_us_from_offers`（USD）/`generate_pi_jp_from_offers`（JPY）；CI 分别走 `generate_ci_kr_from_offers`/`generate_ci_us_from_offers`/`generate_ci_jp_from_offers`。生成器内部各自正确读取 `price_kwr`/`price_usd`/`price_jpy`。
3. 返回 `message` 附带币种数量分布（如 `币种：USD:1`），文件名保留 `_USD/_KRW/_JPY` 后缀；前端确认弹窗提示按订单币种选模板，结果弹窗展示生成的文件名与失败明细。

### 影响模块
- `main.py`、`Sills/db_order_manager.py`、`templates/order_manager.html`（未改表结构）

---

## 2026-12-25: 订单详情页 UI 改造时银行卡上移导致 `_orders_total_rmb` 未定义 500

### 问题描述
重构 `order_manager_detail.html` 侧边卡片顺序后，`/order_manager/{id}` 全部返回 HTTP 500，浏览器看不到 `.om-detail-layout`。

### 根因分析
`{% set _ns_tot %}` 与 `{% set _orders_total_rmb %}` 定义块原先放在 `<!-- 银行流水卡片 -->` 正上方；上移脚本按注释锚点切片移动卡片时只包含注释本身，把这 3 行 `set` 留在了原位置，导致前移后的银行卡片引用 `_orders_total_rmb` 时变量尚未定义（`jinja2.exceptions.UndefinedError: '_orders_total_rmb' is undefined`）。

### 修复方案
将所有汇总与币种派生变量（`_oc`、`_cur_pf`、`_ns_row`、`_orders_total_native`、`_orders_total_rmb`）统一放到 `{% block content %}` 内 `.om-cockpit` 容器顶部只定义一次，删除下方残留定义；所有模板变量均带 `is defined` 兜底以兼容未重启旧进程上下文。用 `TestClient(raise_server_exceptions=True)` 与真实新进程 uvicorn 双重验证返回 200。

---

## 2026-12-25: 客户订单详情页汇总利润与明细利润矛盾（如明细赚5.1万汇总却亏125万）

### 问题描述
客户订单详情页 `UNI2026100701`：明细行成本 140、报价 213.1792、数量 700，明细利润 `+51,225.44 RMB`；但顶部「订单汇总」卡却显示总成本 `1,400,000 RMB`、利润(RMB) `-1,250,711`，体检也因此误报亏本。

### 根因分析
1. `uni_order_manager` 的 `total_cost_rmb`/`total_price_rmb`/`profit_rmb` 是关联/取消关联报价那一刻写入的缓存快照（当时成本误录为 2000，2000×700=1,400,000），后来报价单成本改为 140、单价微调后，缓存未更新。
2. 重算函数 `recalculate_manager_totals` 之前只在关联/移除报价时触发；后续补的挂钩只挂在网页路由 `/api/offer/update` 上，而「最优现货价」「历史报价覆盖」（直接 SQL UPDATE uni_offer）等入口绕过路由直接调 `Sills.db_offer.update_offer` 或直接写 SQL，全部漏掉重算。
3. 页面两套口径并存：明细行 `get_manager_offers` 用当前 `uni_offer` 现算利润（+5.1 万），而汇总卡读存储的 `manager.profit_rmb`（-125 万），同一页自相矛盾。全库 118 单排查：14 单存储总成本失真、34 单存储利润失真。

### 修复方案
1. 统一计算函数 `_compute_totals_from_rows` 与批量查询 `_fetch_live_totals_map`（与 `get_manager_offers` 同一 JOIN 链，按明细行四舍五入到分求和，`profit_rmb = round(总价-总成本, 2)`），同时供 `recalculate_manager_totals` 落库和读取覆盖使用；`get_manager_list`、`get_manager_by_id` 读取时统一用实时明细汇总覆盖存储字段，外列表、详情汇总卡、银行订单总额永远自洽。
2. 联动重算下沉到 `Sills/db_offer.py`：`update_offer` 在改价格/成本/数量字段提交成功后自动调 `recalculate_managers_for_offer`（覆盖最优现货、网页编辑等所有走 `update_offer` 的入口），`copy_offer_from_history` 直接 SQL 更新后也补挂钩；`main.py` 路由里重复挂钩移除。
3. 存量数据修复：全库 118 单原汇总字段先备份至 `.backups/manager_totals_before_profit_fix_20261225_164025.json`，再执行 `recalculate_all_manager_totals()` 全量重算（重算后 118/118 校验零偏差）。

### 影响模块
- `Sills/db_order_manager.py`、`Sills/db_offer.py`、`main.py`（未改表结构）

---

## 2026-12-25: 客户订单详情总价格币种与列表不一致、银行流水订单总额与明细总价格不一致

### 问题描述
1. 客户订单管理列表 `/order_manager` 显示 `总价(RMB)`，点进详情 `/order_manager/{id}` 后明细表「总价格」显示的却是韩元数值。
2. 详情页「银行流水」卡片中的「订单总额」（RMB）与明细表「总价格」列合计对不上。

### 根因分析
1. `order_manager_detail.html` 明细「总价格」列模板优先取 `order.price_kwr`（非零时优先 KRW，再 USD/JPY）乘 `quoted_qty`，表头只写「总价格」未标币种；而外列表与详情汇总卡取的是 `offer_price_rmb` 计算的 RMB 总价，币种单位不同导致数值相差上百倍。另有 `报价(KWR)` 拼写错误（应为 KRW）。
2. 银行流水「订单总额」直接读存储字段 `uni_order_manager.total_price_rmb`，该字段只在关联/取消关联报价时重算；行内改价或改数量走 `/api/offer/update` 只更新 `uni_offer` 不重算客户订单汇总，改价后存储总额与明细实际合计失真。

### 修复方案
1. 明细「总价格(RMB)」列改用 `order.total_price`（`offer_price_rmb * quoted_qty`），表头统一标明币种：`成本价(RMB)`、`报价(RMB)`、`报价(KRW)`、`报价(USD)`、`报价(JPY)`、`利润(RMB)`、`总价格(RMB)`。
2. 后端详情路由计算 `orders_total_rmb`（明细 `total_price` 之和），银行流水「订单总额」（`#bankOrderTotalRmb`）与汇总卡「总价(RMB)」（`#summaryTotalRmb`）统一使用该合计，保证与明细列之和精确相等。
3. 新增 `Sills/db_order_manager.py::recalculate_managers_for_offer(offer_id)`，在 `/api/offer/update` 中价格/成本/报价数量字段更新成功后（放在价格提前 return 之前）自动重算所有通过 `uni_order` 关联到该报价的客户订单汇总字段。

### 影响模块
- `templates/order_manager_detail.html`、`main.py`、`Sills/db_order_manager.py`（未改表结构）

### 二次根因补充（同日：用户反馈问题仍在）
1. **服务进程未重启**：当时 8001 进程为 12:57 启动，而 `main.py` 新计算在 15:45 之后才写入，后端 `orders_total_rmb` 未加载，模板走了 `manager.total_price_rmb` 旧存储字段兜底。
2. **更深的币种混标根因**：银行台账 `uni_bank_ledger.allocation_amount` 存的是**原币金额**（如 KRW 286000），`get_ledger_by_manager` 直接把原币 `allocation_amount` 累加为 `total_received` 并在前端标成 `RMB`；同时 `loadBankLedgers()` 把该原币合计塞入后缀写死 `RMB` 的「已付金额」输入框（DB `paid_amount` 同样存的是原币值，外列表币种列显示 KRW 才对应）。导致银行卡里显示「已收款 286000 RMB vs 订单总额 1355.45 RMB」的荒谬对比。
3. 详情页改外币单价反算 RMB 时 `newRmb = newValue * exchangeRate` 对 KRW/JPY 方向写反（KRW/JPY 汇率为每 RMB 对应外币数，应该除；USD 汇率为每 USD 对应 RMB 数，应该乘）。

### 二次修复
1. `Sills/db_bank_ledger.py` 新增 `convert_currency_to_rmb`（CNY 原值、KRW/汇率、USD×汇率、JPY/汇率）并为每条台账附加 `allocation_rmb`，新增 `summarize_ledgers_rmb`；`/api/ledger/by_order` 返回 `total_received_rmb`、`currency_totals`、`paid_currency`（保持原 `total_received` 字段兼容其它调用方）。
2. 银行流水卡「已收款」显示 `total_received_rmb`（RMB）并附原币小字，「订单总额」与汇总卡「总价(RMB)」统一使用模板内由明细 `total_price` 现算的 `_orders_total_rmb`（即使旧进程未重启也会与明细「总价格(RMB)」列之和相等）；每条流水行同时显示原币金额与 `≈ RMB` 折算值。
3. 「已付金额」后缀改为动态 `#paidCurrencySuffix` 跟随流水真实币种（KRW/USD/多币种），不再硬编码 RMB；详情 `makeEditablePrice` 反算 RMB 修正为 USD 乘汇率、KRW/JPY 除汇率。

---

## 2026-12-25: 报价订单双击客户名称无法编辑（makeEditableSelect 未定义）

### 问题描述
/offer 报价订单列表双击「客户名称」单元格无任何反应，无法修改客户。

### 根因分析
1. 客户列与供应商列的 `<td ondblclick="makeEditableSelect(...)">` 调用了 `makeEditableSelect`，但全模板与静态 JS 中该函数从未定义（此前将行内下拉改为 `createFloatingEditor` 文本悬浮框时遗漏了下拉型编辑器实现），双击直接抛 `ReferenceError: makeEditableSelect is not defined`。
2. 客户 `<td>` 缺少 `data-field="cli_id"`，导致 `applySpotRowToDom` 等按 `data-field` 定位的逻辑找不到该列。
3. 隐藏外键坑：`uni_offer.cli_id` 有引用 `uni_cli(cli_id)` 的外键（库内空值均为 NULL），若下拉选「清空」传 `''` 空串写库会触发外键约束失败。

### 修复方案
1. 新增全局 `makeEditableSelect(td, offerId, field, currentId, optionsHtml)`：悬浮可搜索下拉面板（支持名称/编号模糊过滤、单击即选、↑↓ 移动、Enter 确认、Esc/点击外部取消），保存成功后更新 `data-current-val`、单元格文字与 `<tr data-cli-id>`；供应商列 `makeEditableSelect` 一并恢复正常。
2. 客户 `<td>` 补 `data-field="cli_id"`、`data-current-val` 和 `title="双击修改客户"`。
3. `main.py` `/api/offer/update` 对 `cli_id`/`vendor_id`/`quote_id` 收到空字符串时统一转 `None` 写 NULL，避免外键报错；`update_offer` 改客户不触发价格/汇率重算。

### 影响模块
- `templates/offer.html`、`main.py`（未改表结构）

### 二次补充（同日：修改后未保存，刷新变回旧值）
用户按页面文本输入框习惯「双击→输入名称→点击外部」操作时，下拉编辑器原先将点击外部定义为「取消不保存」，导致输入内容被静默丢弃；输入不完全匹配名称时按 Enter 也可能无反馈或取非预期项。修正：输入内容有改动后点击外部若唯一匹配（精确名称或仅1条候选）自动保存；输入空白点外部自动清空为 NULL；匹配多条歧义时不静默丢弃，保持弹窗打开并在底部红字提示匹配条数；Enter 优先全库精确名称匹配；提交加 `committing` 锁防重复提交。已在 8001 实测输入后点外部自动落库、刷新页面保持新值。

---

## 2026-12-25: OP 收到一句「在吗」竟调用 53 次 ERP 工具并卡在「正在整理结果」72 秒

### 问题描述
向 AI 系统操作员（Kimi Code k3.2-flash）发送「在吗」，界面显示「正在整理结果 72.1s」「已调用 53 次 ERP 工具」。

### 根因分析
1. 系统提示词原规则写「接到指令后，优先调用 ERP 工具」，未区分闲聊与业务指令，导致模型对「在吗」也去查业务统计；且所有请求都挂 `tools` + `tool_choice=auto`。
2. 工具循环仅限制 8 轮步数，未限制单轮并行 `tool_calls` 个数与累计执行总数（8 轮 × 每轮 7 个并行调用 ≈ 53 次）。
3. 8 轮耗尽后进入 `_forced_summary_text`（16384→32768 token 预算），叠加前 8 轮抓取耗时形成 72 秒「正在整理结果」长等待。

### 修复方案
1. `OPERATOR_SYSTEM_PROMPT` 第 1 条改为「按需调用工具：仅业务数据查询/操作才调用工具；打招呼、寒暄、闲聊直接简短友好回复，严禁调用任何工具」。
2. 新增 `_is_simple_chitchat`（≤20 字纯寒暄精确匹配，避免误伤「在吗？帮我查报价」）：命中后走**不带 `tools`/`tool_choice`** 的直连请求，`max_tokens=2048`，`tool_events=[]` 落库。
3. 业务工具循环限制 `MAX_TOOL_STEPS=6`、`MAX_TOOL_CALLS_PER_TURN=15`：超出预算的 `tool_calls` 不实际执行也不发前端工具事件，但按 OpenAI 协议补写 `role="tool"` 的 `_skipped` 占位响应，随后立即走无工具汇总并结束本轮。

### 影响模块
- `Sills/ai_operator.py`（API Function Calling 分支；未改表结构）

---

## 2026-12-25: AI系统操作员(OP)查完工具后只回复「已完成处理。」不做格式化汇报

### 问题描述
在 AI 系统操作员中使用 Kimi Code（k3.2-flash）询问「总结一下今天的情况」「目前的利润率如何？」，工具正常执行并返回 `[success]` 后，最终回答只有一句「已完成处理。」。

### 根因分析
1. 主因（已真实复现）：`k3.2-flash` 属推理模型，思考链 `reasoning_tokens` 计入 `max_tokens`。原 `_stream_openai_compat_agent` 对 `kimi_code` 只给 `max_tokens=4096`（其他模型甚至 2048），第 3 步实测 `completion_tokens=4096` 中 `reasoning_tokens=4093`，`finish_reason="length"` 且 `content=""`。
2. 直接诱因：循环内 `if not tool_calls` 分支直接执行 `final_text = content.strip() or "已完成处理。"` 并 `break`，把「正文为空的异常/截断响应」当成正常完成落库并展示，且写入历史后模型后续模仿该回复。
3. 次要因素：单次工具结果高达 20~34KB 被 `t_out[:8000]` 硬截断成残缺 JSON，导致模型多轮反复补查工具，进一步拉长推理链。

### 修复方案
1. 推理模型初始 `max_tokens` 提至 8192（非推理 4096）；系统提示词要求「先给核心结论，数据足够立即汇报，避免重复查询」；历史上下文中过滤掉旧的「已完成处理。」假回复防止模仿。
2. 正文为空（含 `finish_reason='length'`）或工具轮次（8轮）用尽时，自动调用 `_forced_summary_text`：**不携带 tools 参数**、追加「立即基于已查数据直接输出中文汇报（Markdown表格），禁止只回已完成处理」指令，预算 16384→32768 递增最多重试 2 次；仍失败才给出明确原因说明而非「已完成处理。」。
3. 新增 `_extract_msg_text` 兼容分块列表 `content`；新增 `_compact_tool_result_json` 对超 7000 字符工具结果按整条记录裁剪并附 `_note` 保持合法 JSON。

### 影响模块
- `Sills/ai_operator.py`（仅 API Function Calling 分支 `_stream_openai_compat_agent`，不影响 CLI 引擎；未改表结构）

---

## 2026-12-25: 最优现货接口500前端报非JSON、滑块弹窗连环卡慢与云汉极验误判无货

### 问题描述
1. 报价「最优现货价格」初查/复核显示通过后接口偶发 HTTP 500 `Internal Server Error`，前端 JSON 解析报 `Unexpected token 'I'`。
2. 加入人工滑块验证后单次查询从几十秒拉长到数分钟：桌面连环弹验证窗、同一型号两轮重复弹、进度条长期停 0%。
3. 人工滑块通过后重查仍判失败（原 `_is_captcha_page` 只搜前 8KB 漏检圣禾堂 6 万字符后的滑块；后补裸词「安全验证」又误伤圣禾堂正常页分类链接「安全验证/加密芯片」）。
4. 云汉无头高频搜索触发极验点选验证时返回「相关的结果约 0 条」，被误判为「无国内现货」并写入 10 分钟缓存，导致少算云汉比价平台。

### 根因分析
1. 抽取两轮核验函数时漏带回 `p1/p2/s1/s2/m1/plat1` 局部变量，落库分支 `NameError`；接口未做非 JSON 兜底。
2. 每次 `StealthyFetcher.fetch` 重开浏览器且等 `load`/`network_idle`（圣禾堂单次 20.5s）；嵌套 `ThreadPoolExecutor` 同时开最多 9 个浏览器触发风控；弹窗全局锁串行排队且超时设置在 `with` 退出 `shutdown(wait=True)` 时失效；第 2 轮重新无头抓取再次触发验证码。
3. 云汉极验提示为英文隐藏 DOM（`Click to verify` / `geetest_subitem`），未被 `_is_captcha_page` 识别。

### 修复方案
1. 修正变量引用，前端改用 `res.text()` + try JSON 解析兜底；新增 `/api/offer/best-spot-progress` 阶段进度与前端 120ms 平滑进度、开始/已用/总耗时显示。
2. 新增 `utils/spot_browser_pool.py`：每平台专属线程常驻 `StealthySession` 与持久用户目录，条件就绪即返回不等 `network_idle`；立创每次清理一次性 `ft_rid`；去掉嵌套线程池改 3 平台并行。
3. 人工弹窗与无头共用同一 `user_data_dir`，0.8s 轮询商品就绪自动关窗；同一 `job_id` 每平台最多弹一次窗（`utils/interactive_captcha.py`）。
4. `_is_captcha_page` 剥离 script/style 后精确匹配滑块短语；云汉单独识别极验标记并返回 `captcha` 状态，绝不缓存为无货。
5. 按用户最新要求去掉第二轮重复抓取核验，报价与邮件 AI 均改为单次实时现货优选直接写入/推荐（报价数量仅在库存小于原数量时下调）。

### 影响模块
- `utils/price_engine.py`、`utils/spot_browser_pool.py`、`utils/interactive_captcha.py`、`Sills/spot_price_service.py`、`main.py`、`templates/offer.html`、`templates/mail.html`（未改表结构）

---

## 2026-09-09: 报价生成的 PI/CI 文件型号为询价型号，应为报价型号

### 问题描述
/offer 报价页生成 PI（韩国版/美国版）和 CI（韩国版/美国版）时，文件中的"型号"列
取的是询价型号(inquiry_mpn)，而不是报价型号(quoted_mpn)。

### 根因分析
报价数据适配/写入时型号字段的取值优先级写反：
`offer.get("inquiry_mpn") or offer.get("quoted_mpn")` —— 询价型号优先，
报价型号只在询价型号为空时才兜底使用。正确逻辑应与品牌字段一致：报价型号优先。

### 修复方案
将优先级统一改为 `quoted_mpn or inquiry_mpn`：
- `Sills/ci_generator.py`：CI韩国版、CI日本版的报价适配（2处）
- `Sills/document_generator.py`：PI美国版、CI美国版、PI日本版的报价适配（3处），
  以及 PI韩国版、PI日本版的直接写入单元格处（2处）

订单路径（/order 生成的 PI/CI）不受影响：创建订单时 uni_order.inquiry_mpn
已按 `quoted_mpn or inquiry_mpn` 写入（db_order_manager.py）。

### 影响模块
- `Sills/ci_generator.py`、`Sills/document_generator.py`（仅取值优先级，无表结构改动）

---

## 2026-08-10: 开发信任务创建提示"请选择发件账号和联系人组"，但实际已选择

### 问题描述
/email_task 任务管理中创建任务时，明明已选择发件账号和联系人组，点击"创建任务"仍弹出
"请填写完整任务信息并选择至少一个发件账号和联系人组"。

### 根因分析
1. **误导性校验提示（主因）**：`createTask()` 把任务名称、发件账号、联系人组、邮件主题、邮件正文
   5 个校验合并成一个 `if`，任何一个为空都弹同一条提示。提示文案只提"发件账号和联系人组"，
   实际是邮件主题/正文为空（典型场景：下拉框选了模板但没点"使用模板"，主题和正文为空），
   用户误以为账号/组的选择丢失。
2. **正文判空不严谨**：`taskBody` 是 contenteditable，空内容可能是 `<br>`，直接判 `innerHTML`
   会把空正文当成已填写。
3. **联系人组选择器分页截断**：`loadGroupsForTask()` 调 `/api/group/list` 未传分页参数，
   后端默认 page_size=20，超过 20 个组时部分组在选择器中不可见。

### 修复方案
- `templates/email_task.html` `createTask()`：校验拆分为逐项检查，各自给出具体提示
  （任务名称/发件账号/联系人组/邮件主题/邮件内容）；名称和主题增加 trim；
  正文去 HTML 标签和 `&nbsp;` 后判空。
- `loadGroupsForTask()`：请求加 `?page=1&page_size=1000`，选择器加载全量组。

### 影响模块
- `templates/email_task.html`（仅此一个文件，前端校验与组加载，无后端/表结构改动）

---

## 2026-07-16: 邮件任务ET20260716180355315913001初始化SMTP连接超时导致任务失败

### 问题描述
邮件任务"0716 德国"（2753个联系人）启动后立即失败，错误信息为"timed out"，一封邮件都没发出去(sent_count=0)。

### 根因分析
1. SMTP_SSL timeout设置为20秒，但实际连接+登录耗时约9.7秒，接近边界
2. 当天已有2个大任务完成（日本4114封+越南378封），SMTP服务器可能限速
3. 初始化阶段每个账号只尝试1次连接，无重试机制
4. 不跳过已达日限的账号，浪费时间连接无法发送的账号
5. 发送中连接错误时，所有账号无法重连就直接终止任务，没有timeout阈值切换机制

### 修复方案
1. SMTP timeout 20→60秒（connect_smtp + send_test_email 两处）
2. 初始化阶段每个账号重试3次（5s/15s/45s指数退避）
3. 初始化时跳过已达日限的账号(can_send_today检查)
4. 发送循环中增加consecutive_timeout_count，连续3次timeout后切换到下一个账号，不终止任务
5. 所有发送成功时重置consecutive_timeout_count=0

### 影响模块
- `Sills/email_sender.py`（仅此一个文件）

---

## 2026-06-20: 联系人导出国家为空（国家相关 bug 第 2 次）⚠️ 重复 bug

### 问题描述
联系人管理 → 导出 Excel，"国家"列大部分为空，但联系人列表页能正常显示国家。

### 根本原因
**SQL `COALESCE` 与前端 JS `||` 对空字符串处理不一致**：
- `uni_contact.country` 字段存的是**空字符串 `''`**（不是 NULL）
- 导出 SQL：`COALESCE(c.country, p.country)` —— COALESCE 只在 NULL 时回退，空字符串 `''` 不回退 → 返回 `''`
- 列表前端 JS：`item.country || item.prospect_country` —— JS `||` 把空字符串当 falsy → 正确回退到 prospect_country

### 修复方案
导出改用复用 `get_contact_list` 取数据，国家在 **Python 层用 `r.get('country') or r.get('prospect_country') or ''`**（与前端 `||` 语义完全一致），不再用 SQL COALESCE。

### ⚠️ 重复 bug 警示（CLAUDE.md：出现 2 次以上的 bug 要记录）
| 时间 | 现象 | 根因 |
|---|---|---|
| 2026-06-19 (`84a056d`) | 导出 Excel 没有国家列 | 原 SQL 只查 uni_contact 没 JOIN prospect |
| **2026-06-20 (本次)** | 导出国家大部分为空 | JOIN 用了 COALESCE，空字符串不回退；且多余 `AND p.status='pending'` 排除了已转化 prospect |

**教训**：导出/列表同一字段必须用**完全相同的取值逻辑**，跨语言（SQL vs Python vs JS）的空值语义差异是高发 bug 源。后续涉及"列表/导出一致性"应直接复用同一数据获取函数，禁止各自写 SQL。

---

## 2026-02-28: Session 筛选条件导致"全部状态"不生效

### 问题描述
在需求管理页面中，选择"全部状态"时，数据没有变化，仍然显示之前选择的状态（如"询价中"）的数据。

### 现象
- 选择"询价中" → 正常显示询价中的数据 ✓
- 选择"缺货" → 正常显示缺货数据 ✓
- 选择"已报价" → 正常显示已报价数据 ✓
- 选择"全部状态" → **数据不变，仍显示之前的状态** ✗

### 根本原因

**问题代码模式：**
```python
@app.get("/quote")
async def quote_page(..., status: str = ""):
    session = request.session
    if not search and not status and not ...:  # ← 问题在这里
        # 从 session 读取旧值
        status = session.get("quote_status", "")
    else:
        # 保存到 session
        session["quote_status"] = status
```

**问题分析：**
1. 前端选择"全部状态"时，`status=""`（空字符串）
2. 后端条件 `if not status` 判断为空字符串为 True
3. 但其他参数也为空时，整个条件为 True
4. 从 session 读取了**之前保存的 status 值**（如"询价中"）
5. 导致实际查询的还是"询价中"的数据

### 正确修复方案

**使用 `request.query_params` 检查 URL 中是否有参数：**

```python
@app.get("/quote")
async def quote_page(request: Request, ..., status: str = "", ...):
    session = request.session

    # 检查 URL 中是否有筛选参数（包括空值）
    has_params = any(k in request.query_params for k in [
        'search', 'start_date', 'end_date', 'cli_id', 'status', 'is_transferred'
    ])

    if not has_params:
        # 首次访问：从 session 读取
        status = session.get("quote_status", "")
    else:
        # 有参数（包括空值）：保存到 session
        session["quote_status"] = status

    # 使用 status 进行查询
    results, total = get_quote_list(..., status=status, ...)
```

### 关键知识点

1. **空字符串 vs 不存在**：
   - `status=""`（空字符串）是有意义的参数，表示"全部"
   - `status` 不在 URL 中表示没有该参数

2. **检查参数是否存在**：
   ```python
   # 错误方式
   if not status:  # 空字符串也会被认为是"无参数"

   # 正确方式
   if 'status' not in request.query_params:  # 只检查是否存在
   ```

3. **Session 使用原则**：
   - 只有当 URL 中**完全没有参数**时，才从 session 读取
   - 一旦有参数（包括空值），就以 URL 参数为准，并更新 session

### 前端配合

始终传递参数（即使是空值）：
```javascript
// 正确方式
let url = `/quote?status=${encodeURIComponent(status)}&is_transferred=${encodeURIComponent(is_transferred)}`;

// 错误方式（不要这样做）
if (status) url += `&status=${status}`;  // 空值时不传递
```

### 类似场景

此问题适用于所有带筛选条件 + Session 持久化的场景：
- 订单管理筛选
- 客户管理筛选
- 供应商管理筛选
- 任何使用 `?key=value` 进行筛选的页面

### 检查清单

下次做类似修改时，请检查：
- [ ] 空值参数是否被正确传递到后端
- [ ] 后端是否区分"空值"和"无参数"
- [ ] Session 是否只在首次访问时读取
- [ ] 前端是否始终传递所有筛选参数

---

## 2026-02-28: 报价管理"全部"状态前端选中逻辑错误

### 问题描述
在报价管理页面中，选择"全部"状态时，下拉框仍然显示"未转"被选中，数据也显示"未转"的数据。

### 现象
- 选择"未转" → 正常显示未转数据，下拉框选中"未转" ✓
- 选择"已转" → 正常显示已转数据，下拉框选中"已转" ✓
- 选择"全部" → **下拉框仍选中"未转"，数据显示"未转"** ✗

### 根本原因

**问题代码模式（templates/offer.html）：**
```html
<option value="">全部</option>
<option value="未转" {% if is_transferred=='未转' or is_transferred=='' %}selected{% endif %}>未转</option>
<option value="已转" {% if is_transferred=='已转' %}selected{% endif %}>已转</option>
```

**问题分析：**
1. 当用户选择"全部"时，`is_transferred=""`（空字符串）
2. 模板条件 `is_transferred=='未转' or is_transferred==''` 判断为空字符串为 True
3. 导致"未转"选项被加上 `selected` 属性
4. 虽然后端查询逻辑正确，但前端显示状态错误，用户体验混乱

### 正确修复方案

**每个选项只对应一个明确的值：**

```html
<option value="" {% if is_transferred=='' %}selected{% endif %}>全部</option>
<option value="未转" {% if is_transferred=='未转' %}selected{% endif %}>未转</option>
<option value="已转" {% if is_transferred=='已转' %}selected{% endif %}>已转</option>
```

### 关键知识点

1. **互斥条件**：
   - 每个选项的 `selected` 条件应该是**互斥的**
   - 不要使用 `or` 连接多个条件，除非确实需要多选

2. **空值处理**：
   - `value=""` 表示"全部"或"无筛选"
   - 空值也是有意义的值，需要单独处理

3. **前后端一致性**：
   - 后端：空字符串 → 查询全部（不添加 WHERE 条件）
   - 前端：空字符串 → 选中"全部"选项

### 完整的 Session + 筛选逻辑

**后端（main.py）：**
```python
@app.get("/offer", response_class=HTMLResponse)
async def offer_page(request: Request, ..., is_transferred: str = ""):
    session = request.session

    # 检查 URL 中是否有筛选参数（包括空值）
    has_params = any(k in request.query_params for k in [
        'search', 'start_date', 'end_date', 'cli_id', 'is_transferred'
    ])

    if not has_params:
        # 首次访问：从 session 读取默认值
        is_transferred = session.get("offer_is_transferred", "未转")
    else:
        # 有参数（包括空值）：保存到 session
        session["offer_is_transferred"] = is_transferred

    # 查询时使用 URL 传递的值（空字符串表示全部）
    results, total = get_offer_list(..., is_transferred=is_transferred)

    return templates.TemplateResponse("offer.html", {
        "is_transferred": is_transferred,
        ...
    })
```

**前端模板：**
```html
<!-- 下拉框：每个选项独立判断 -->
<select id="is_transferred">
    <option value="" {% if is_transferred=='' %}selected{% endif %}>全部</option>
    <option value="未转" {% if is_transferred=='未转' %}selected{% endif %}>未转</option>
    <option value="已转" {% if is_transferred=='已转' %}selected{% endif %}>已转</option>
</select>

<!-- JavaScript：始终传递参数 -->
<script>
function applyFilters() {
    const is_transferred = document.getElementById('is_transferred').value;
    let url = `/offer?page=1&is_transferred=${encodeURIComponent(is_transferred)}`;
    // 其他参数...
    window.location.href = url;
}
</script>
```

### 检查清单

修改带筛选条件的页面时，请检查：
- [ ] 后端是否使用 `request.query_params` 区分"空值"和"无参数"
- [ ] Session 是否只在首次访问（无参数）时读取
- [ ] 前端每个选项的 `selected` 条件是否互斥
- [ ] 空值选项（如"全部"）是否有独立的 `value=""` 和判断条件
- [ ] JavaScript 是否始终传递所有参数（包括空值）
- [ ] 分页链接是否包含所有筛选参数

---

## 2026-03-10: 文档生成系列 Bug（出现2次以上）

### Bug 1: 报价单生成 Excel 报错 - `no such column: o.offer_no`

#### 问题描述
在报价订单中生成 Excel 报价时报错：`生成失败: 生成异常: no such column: o.offer_no`

#### 根本原因
`document_generator.py` 中的 SQL 查询引用了不存在的列 `offer_no`：
```sql
SELECT o.offer_id, o.offer_no, o.offer_date, ...
FROM uni_offer o
```

但实际上 `uni_offer` 表并没有 `offer_no` 列。表结构如下：
- `offer_id` (主键)
- `offer_date`
- `quote_id`
- `inquiry_mpn` / `quoted_mpn`
- ...

#### 修复方案
移除 SQL 查询中不存在的 `offer_no` 列：
```python
# document_generator.py - get_offers_for_document()
rows = conn.execute(f"""
    SELECT o.offer_id, o.offer_date, o.cli_id,
           o.quoted_mpn, o.quoted_brand, o.offer_price_rmb, o.price_usd as offer_price_usd,
           ...
    FROM uni_offer o
    ...
""")
```

---

### Bug 2: PI 生成报错 - `'MergedCell' object attribute 'value' is read-only`

#### 问题描述
在销售订单中生成 PI 报错：`生成失败: 生成异常: 'MergedCell' object attribute 'value' is read-only`

#### 根本原因
PI 模板（`templates/pi/ProformaInvoice_template.xlsx`）中的 Total 行预设了合并单元格。
当代码尝试向合并单元格的非主单元格写入值时，会触发 `MergedCell` 只读错误。

```python
# 问题代码
ws.cell(actual_total_row, 1).value = "Total Amount:"  # 如果该单元格是合并单元格的一部分
```

#### 修复方案
在写入数据前，先取消该行可能存在的合并单元格：
```python
# 先取消可能存在的合并单元格
merged_ranges_to_remove = []
for merged_range in ws.merged_cells.ranges:
    if merged_range.min_row == actual_total_row:
        merged_ranges_to_remove.append(merged_range)
for mr in merged_ranges_to_remove:
    ws.unmerge_cells(str(mr))

# 然后写入数据
ws.cell(actual_total_row, 1).value = "Total Amount:"
ws.cell(actual_total_row, 8).value = f"=SUM(H{first_data_row}:H{last_data_row})"

# 最后重新合并
ws.merge_cells(f"A{actual_total_row}:G{actual_total_row}")
```

#### 关键知识点
1. **MergedCell 只读**：合并单元格中只有左上角的主单元格可以写入，其他单元格是只读的
2. **正确处理流程**：先取消合并 → 写入数据 → 重新合并
3. **遍历合并区域**：使用 `ws.merged_cells.ranges` 获取所有合并区域

---

### Bug 3: 文档输出路径错误

#### 问题描述
销售订单中生成 PI 和 CI 的路径应该是 `E:\1_Business\1_Auto\{客户名}\yyyymmdd`，
但代码中默认输出到项目目录下的 `Trans` 文件夹。

#### 根本原因
多个文档生成函数中的默认输出路径不一致：
- `document_generator.py`: 默认使用 `os.path.join(project_root, "Trans")`
- `ci_generator.py`: 同样使用 `Trans` 目录

#### 修复方案
1. 定义统一的默认输出路径常量：
```python
# document_generator.py
DEFAULT_OUTPUT_BASE = r"E:\1_Business\1_Auto"

def _get_output_base():
    """获取输出基础目录"""
    output_base = os.environ.get('UNIULTRA_OUTPUT_DIR')
    if output_base:
        return output_base
    return DEFAULT_OUTPUT_BASE
```

2. 在所有文档生成函数中使用统一的路径逻辑：
```python
if not output_base:
    output_base = _get_output_base()
```

3. 同时修复 `ci_generator.py` 中的 `generate_ci_kr()` 函数。

#### 影响范围
- `document_generator.py`: `generate_ci_us()`, `generate_pi()`, `generate_koquote()`
- `ci_generator.py`: `generate_ci_kr()`

---

### Bug 4: 文档输出路径在 WSL2 下不兼容

#### 问题描述
在 WSL2 环境下运行时，文档生成失败，因为路径使用 Windows 格式 `E:\1_Business\1_Auto`，而 WSL2 需要 `/mnt/e/1_Business/1_Auto`。

#### 根本原因
路径硬编码为 Windows 格式：
```python
DEFAULT_OUTPUT_BASE = r"E:\1_Business\1_Auto"
```

#### 修复方案
使用 `platform.system()` 动态检测操作系统：
```python
import platform

def _get_default_output_base():
    """获取默认输出目录 - 兼容 Windows 和 WSL2"""
    if platform.system() == "Windows":
        return r"E:\1_Business\1_Auto"
    else:
        # WSL2 或其他 Linux 系统
        return "/mnt/e/1_Business/1_Auto"
```

#### 影响范围
- `document_generator.py`
- `ci_generator.py`

---

### 检查清单

修改文档生成相关代码时，请检查：
- [ ] SQL 查询中的列名是否与表结构一致
- [ ] 处理 Excel 模板时是否考虑了合并单元格
- [ ] 输出路径是否使用 `_get_output_base()` 函数（兼容 Windows 和 WSL2）
- [ ] 环境变量 `UNIULTRA_OUTPUT_DIR` 是否正确使用

---

## 2026-03-19: 报价导出精度丢失问题

### Bug 1: CSV导出报价和成本价只保留2位小数

#### 问题描述
通过CSV导出按钮，导出来的报价(RMB)和成本价只显示2位小数，丢失了精度。

#### 根本原因
`main.py:1184-1185` 使用格式化字符串强制截取为2位小数：
```python
f"{cost_price_rmb:.2f}",
f"{offer_price_rmb:.2f}",
```

#### 修复方案
直接输出原始数值，不进行格式化截取：
```python
cost_price_rmb,
offer_price_rmb,
```

---

### Bug 2: Excel报价单KWR价格只保留1位小数

#### 问题描述
通过生成Excel报价单按钮，导出来的报价(KWR)只显示1位小数，丢失了精度。

#### 根本原因
`document_generator.py:1424` 使用 `round()` 强制截取为1位小数：
```python
price_kwr = round(float(price_rmb) * exchange_rate_krw, 1)
```

#### 修复方案
保留完整精度，不进行round截取：
```python
price_kwr = float(price_rmb) * exchange_rate_krw
```

---

### 检查清单

修改导出/文档生成相关代码时，请检查：
- [ ] 数值输出是否保留了原始精度
- [ ] 避免使用 `.Nf` 格式化字符串截取小数
- [ ] 避免使用 `round()` 函数截取小数位数
- [ ] 确认业务需求是否真的需要截取精度

---

### Bug 3: 待开发客户批量导入 95 条数据丢失（prospect_id 主键冲突）

**发生日期**: 2026-06-16

#### 问题描述
用户通过"联系人管理-待开发客户"页面批量导入 2093 条 Excel 数据，导入后页面只显示 1998 条，**95 条数据被静默丢弃，无任何提示**。

#### 根本原因
`Sills/db_prospect.py::get_next_prospect_id()` 用 **秒级时间戳 + 4位随机数** 生成 ID：

```python
timestamp = datetime.now().strftime('%Y%m%d%H%M%S')   # 秒级
rand_suffix = random.randint(1000, 9999)              # 9000 个值
return f"PK{timestamp}{rand_suffix}"
```

**冲突链路**：
1. 2093 条插入仅耗时 2.65 秒 → 同一秒内并发 700+ 条
2. 同一秒内 4 位随机只有 9000 个空间 → **必然碰撞**（实测 2093 次调用产生 206 个重复 ID）
3. 第二条 INSERT 抛 `duplicate key value violates unique constraint "uni_prospect_pkey"`
4. `import_prospects` except 分支识别到 `duplicate key` 关键词 → 归为 `skipped_count` 而非 `errors`
5. 后端返回 `{success:True, imported:1998, skipped:95}`
6. 前端 `importFile` 当时 toast 已显示但用户没注意到

#### 修复方案
1. **`Sills/base.py`**: 新增公共函数 `gen_unique_id(prefix)` ——
   微秒级时间戳(20 位) + 进程内自增计数器(3 位) + 线程锁。实测 5000 次调用零重复。
2. **统一替换以下 6 个 ID 生成器**为调用 `gen_unique_id`：
   - `get_next_prospect_id` (PK)
   - `get_next_contact_id` (CT)
   - `get_next_group_id` (GP)
   - `get_next_task_id` (ET)
   - `get_next_template_id` (TPL)
   - `get_next_account_id` (EA)
3. **前端 `templates/contact.html`**: ProspectManager.importFile/importText
   - 加全屏 loading 遮罩（`showLoadingMask`/`hideLoadingMask`）
   - 完成后弹出 alert 显示 imported/skipped/errors 明细
   - skipped/errors > 0 时 toast 改用 warning 颜色而非 success

#### 影响功能模块
- 待开发客户批量导入（核心修复）
- 联系人批量导入（同类风险，预防性修复）
- 邮件任务、模板、账号 ID 生成（一致性优化）

#### 检查清单
- [x] ID 生成函数在批量场景下产生唯一值（5000 次零重复）
- [x] 7 个修改的 Python 模块 import 通过
- [x] HTML JS 括号匹配（{ 345/345, ( 807/807）
- [x] 端到端回归: 100 条批量导入零跳过零错误
- [x] 用户操作流程: 重新上传 Excel 即可补齐 95 条

---

## 2026-06-21: 联系人标识筛选两个 Bug

### Bug 1: 切换标识下拉，列表数据不变
**现象**: 联系人页"标识"下拉切到 100/1/无标识，下方列表 total 始终 12864 不变，统计数字也不联动。
**根因**: `main.py::api_contact_list`（`/api/contact/list`）路由函数签名漏了 `prospect_tag`/`no_prospect_tag` 参数。前端发 `?prospect_tag=100`，FastAPI 对未声明的 query 参数静默丢弃 → 后端用空 filters 查全量。
**排查关键**: 直接调 `get_contact_list(filters={'prospect_tag':'100'})` 返回 484 条（db 层正确），浏览器抓包响应却 12864 → 断点在 HTTP 路由层，不在 db 层。
**修复**: `api_contact_list` 补 `prospect_tag`/`no_prospect_tag` 2 个可选参数 + filters 赋值，抄已验证的 `api_contact_stats` 同款写法。
**教训**: 同一批功能（stats/export/list 三端点都要支持 prospect_tag），改了 stats 和 export 却漏了 list。**多端点同步加参数时，必须逐个核对端点清单，不能只改"看到的那几个"。**

### Bug 2: "无标识"筛选包含 tag=0 的联系人
**现象**: 选"无标识"，结果里混入了标识为 0 的联系人；"无标识"和"0"两个选项数据完全重合（均 11037 条）。
**根因**: `db_contact.py::_build_contact_filter_clauses` 的 `no_prospect_tag` 条件为 `(p.prospect_id IS NULL OR p.tag IS NULL OR p.tag = 0)`，把 tag=0 也算入"无标识"。而 tag=0 是 prospect 建表默认值，是一个具体的标识值，不该归入"无标识"。
**修复**: 条件改为只 `p.prospect_id IS NULL`。语义对齐：无标识=未关联任何 prospect；0=关联了 tag=0 的 prospect。
**教训**: "默认值"≠"空值"。tag 默认 0，但 0 是合法标识值。**筛选条件里把默认值当"无"处理，会与"值为默认值"的真实数据混淆。** 设计筛选语义时必须明确区分"未关联"和"关联了默认值"。

### 死代码发现（未处理，记录在案）
`routes/contact.py` 整个文件未被 `main.py` import/注册，是死代码。其 `api_contact_list` 参数齐全但从不生效。后续若清理，需确认无其他入口引用。

---

### 测试踩坑（2026-07-03）

**现象**: 为 `reexecute_task` 写 SQLite 临时库单元测试时，`reexecute_task` 在 completed/error 任务上返回失败，错误信息 `no such function: NOW`。
**根因**: `Sills/db_config.py::get_datetime_now()` 按 DB 模式返回——PG 模式返回 `'NOW()'`，SQLite 模式返回 `"datetime('now','localtime')"`。测试环境变量命中了 PG 模式，但临时库是原生 sqlite3，不认识 `NOW()`。`reexecute_task` / `start_task` / `complete_task` 都用 `started_at = {dt_now}` 这个模式，生产中按模式自动切换是对的，**不是代码 bug**。
**处理**: 测试 fixture 里 `monkeypatch.setattr(db_email_task, "get_datetime_now", lambda: "datetime('now','localtime')")` 强制 SQLite 变体。
**教训**: 写隔离单测时，凡是被测函数依赖了「按运行环境切换输出」的工具函数（如 get_datetime_now、get_db_connection），必须在 fixture 里一并 patch 到与测试库匹配的变体，否则会误报代码 bug。

---

## 2026-07-03: 重新执行任务绕过 7 天跳过规则

### 问题描述
开发信任务设置"7 天内不重发"跳过规则后，点击「重新执行」按钮，7 天内已发送的邮箱仍被重发，跳过规则未生效。

### 根本原因
`Sills/email_sender.py` 在引入重新执行功能（commit `2de9e7a`）时，在两处对 `reexecute_mode` 做了特殊处理，与跳过规则的产品预期冲突：

1. **第 374 行**（加载 7 天已发送集合）：
   ```python
   if skip_enabled == 1 and not self.retry_mode and not self.reexecute_mode:
       recently_sent_set = get_recently_sent_emails(skip_days)
   ```
   重新执行时条件不成立 → `recently_sent_set` 为空集 → 第 480 行的 7 天跳过判断永远不命中 → 全部重发。

2. **第 470 行**（当前任务已发送去重，连带 bug）：`reexecute_task` 重置计数但**不清理旧日志**，`sent_email_set`（第 365 行）仍含上次运行的全部已发送邮箱；而该判断**未**对 reexecute 做绕过 → 重新执行 `completed` 任务时所有联系人被按"当前任务已发送"跳过、0 封发出，7 天规则根本没机会生效。

### 修复方案
- 第 374 行：去掉 `and not self.reexecute_mode`，重新执行时也加载 7 天已发送集合并跳过。
- 第 470 行：加 `not self.reexecute_mode` 守卫，重新执行时绕过"当前任务已发送"去重，统一交由 7 天规则判定。
- 效果：重新执行 = 重发全部联系人，但 7 天内已发送（任意任务）的跳过并计入 `skipped_count`；`skip_enabled=0` 时不跳过。

### 教训
- "重新执行"语义是"重发全部联系人"，但不等于"无视一切跳过规则"。**跳过规则（7 天内不重发）是防骚扰的硬性约束，应在所有发送路径生效**，除非用户显式关闭（skip_enabled=0）。
- 新增模式（reexecute_mode）时，必须同步审视所有与该模式相关的既有判断（374 行跳过、470 行去重），不能只改一处。
- 该 bug 是上一个需求（重新执行功能）引入的回归。当时单测只覆盖了 `reexecute_task` 的 DB 重置逻辑，**未覆盖 worker 发送循环的跳过行为**，导致漏网。已补 4 个 worker 跳过逻辑单测（reexecute 7 天内跳过 / skip 关闭全发 / reexecute 绕过当前任务去重 / 普通模式去重不破坏）。

---

### 高频 Bug 模式记录（出现 2 次以上）

#### 模式 A: 静默吞错（出现 2 次）
- Bug 1（联系人导出 500）和 Bug 3 都因为后端把异常归到不显眼的字段，前端没显示
- **预防原则**: 后端任何 errors 字段，前端必须显示出来；toast 只用 success 表示真正全部成功

## 2026-07-09: 更新报价-当天判断跨库SQL不兼容

### 问题描述
新增"更新报价"功能，最初用 `date(created_at) = date('now','localtime')` 判断当天，PostgreSQL 下报 `UndefinedFunction: function date(unknown, unknown) does not exist`。

### 根本原因
**项目同时支持 SQLite 和 PostgreSQL，但 `base.py` 的 SQL 翻译器只翻译 `datetime()`、`IFNULL`、`GROUP_CONCAT` 等部分函数，不翻译 `date()` 函数**。`date()` 是 SQLite 专有语法，PG 不支持。

后续尝试也踩坑：
1. `created_at LIKE ? || '%'` → SQL 翻译器把 `?` 换成 `%s` 后，psycopg 把 `'%'` 误识别为占位符 → `only '%s', '%b', '%t' are allowed as placeholders`
2. `SUBSTR(created_at, 1, 10) = ?` → PG 的 `SUBSTR` 不能直接作用于 `timestamp` 类型 → `function substr(timestamp without time zone, integer, integer) does not exist`

### 最终修复方案
**当天判断完全放到 Python 层**：SQL 只按型号查候选（`ORDER BY created_at DESC`），用 Python 的 `isinstance(created_at, datetime)` + `strftime` 比较日期（参考 `db_task_board.is_today`）。彻底规避 SQL 日期函数方言与 SQL 翻译器占位符冲突。

### 经验（跨库兼容规则）
- ❌ 禁用：`date()`、`SUBSTR(timestamp,...)`、`LIKE ? || '%'`（带 `%` 的拼接）
- ✅ 推荐：日期类过滤尽量在 Python 层做；SQL 里只做等值/范围比较
- ✅ 跨库安全：`LOWER(TRIM(col))`、`COALESCE`、`ORDER BY`、`LIMIT`、普通 `=` 比较
- 测试里改 created_at 也不要用 `datetime('now','-1 day')`，改用 Python 算昨天 ISO 字符串直接赋值

### ⚠️ 重复 bug 警示（CLAUDE.md：出现 2 次以上的 bug 要记录）
| 时间 | 现象 | 根因 |
|---|---|---|
| 2026-06 多次 | 各类跨库 SQL 不兼容 | 写了 SQLite 专有语法，PG 不认 |
| **2026-07-09 (本次)** | date()/SUBSTR(timestamp)/LIKE拼接 三连失败 | 同属"SQL 日期函数方言"问题族 |

**教训**：跨库项目写 SQL 日期逻辑前，先确认该函数在翻译器覆盖范围内（base.py 翻译表），不在范围内的日期/字符串函数一律移到 Python 层处理。

## 2026-07-09: 更新报价-安全审查修复(XSS+IDOR)

### 安全审查发现 2 个问题

#### 1. XSS (templates/offer.html) - MEDIUM
**问题**：`showUpdateCostModal` 用模板字符串把 `item.mpn`/批号/交期等直接 innerHTML 插入，型号含 `<script>` 等会被执行。
**修复**：新增 `esc(v)` HTML 转义函数（`& < > " '`），所有动态文本插值经 `esc()` 包裹。
**影响**：仅本次新增的更新报价预览弹窗，既有代码不动。

#### 2. IDOR (Sills/db_offer.py) - MEDIUM
**问题**：`execute_update_today_cost` 直接信任前端回传 `preview_list` 里的 `offer_id`，不校验是否当天记录。攻击者可篡改 offer_id 指向任意历史报价，绕过"只更新当天"核心约束，改历史成本价。
**修复**：执行 UPDATE 前重新 `SELECT created_at FROM uni_offer WHERE offer_id=?`，用 Python 判定当天（`_is_today`），非当天直接拒绝并计入 errors，不执行 UPDATE。
**验证**：新增 `test_update_cost_idor_history_rejected` 用例，伪造 offer_id 指向昨天记录，断言 updated_count=0 且库值不变。

## 2026-07-14: 默认原始汇率可配置化（关联 LRU 缓存坑）

### 背景
用户要求在 /settings 为韩元/美元/欧元/日元独立配置 fallback 默认原始汇率。原默认值（180.0/7.0/20.0 等）硬编码散落于多处。

### 关键风险点：LRU 缓存
`get_cached_rate` 带 `@lru_cache`，保存默认汇率后若不清缓存，`get_cached_rate` 会持续返回旧值（7/13 总控制台汇率显示问题同源）。

### 处理
`set_default_rates` 保存 JSON 后主动调 `clear_cache()`，确保新默认值立即生效。回归测试 TC-DR-001/003 验证"保存后立即读到新值"。

### 本次未引入新 bug
所有用例（读写、缓存清除、非法值、空参数、非管理员、未登录）一次通过。仅记录 LRU 缓存这个已知关联坑，供后续涉及汇率默认值修改时注意。

### 经验
- 任何"按前端传 ID 执行写操作"的接口，必须服务端重新校验该 ID 满足业务约束（如"当天""本人""特定状态"），不能假设前端传来的就是 preview 当时的合法值。
- 模板字符串 innerHTML 拼接动态数据，一律先转义；尤其型号/批号这类用户可输入字段。

## 2026-07-09: 报价客户过滤只显示4月前数据(展示/过滤不一致)

### 问题描述
报价订单页面用客户过滤，只显示今年4月份之前的数据，4月后的报价查不到。

### 根本原因
**展示逻辑与过滤逻辑取的客户字段不一致**：
- 展示/SELECT：`COALESCE(o.cli_id, c.cli_id)` —— 优先报价自己的客户
- 过滤/WHERE：`q.cli_id = ?` —— 只查询价表的客户

4月后报价多为直接录入（无 quote_id），客户存在 `o.cli_id`，`q.cli_id` 为空 -> 被过滤掉。
4月前报价通过询价转来，客户在 `q.cli_id` -> 正常显示。

### 修复方案
过滤条件改为 `COALESCE(o.cli_id, q.cli_id) = ?`，与展示逻辑完全一致。

### ⚠️ 重复 bug 模式（CLAUDE.md：出现 2 次以上的 bug 要记录）
| 时间 | 现象 | 根因 |
|---|---|---|
| 2026-06-20 | 联系人导出国家为空 | 导出用 SQL COALESCE，列表用 JS \|\|，空值语义不一致 |
| **2026-07-09 (本次)** | 报价客户过滤漏4月后数据 | 展示用 COALESCE(o.cli_id,...)，过滤用 q.cli_id，取字段不一致 |

**教训**：同一字段在"列表展示"和"筛选过滤"必须用**完全相同的取值逻辑**（同 COALESCE/同回退顺序）。凡是有"主字段+回退字段"设计的，过滤条件必须照搬展示的表达式，禁止各写各的。这是高频 bug 源，后续涉及"过滤/导出/列表一致性"应直接复用展示的字段表达式。

## 2026-10-01: 开发信任务"编辑名单"点击后页面卡死10分钟以上

### 问题描述
/email_task 点击"编辑名单"后页面无响应持续10分钟以上，所有任务必现（名单规模几千人）。

### 根本原因
前端渲染名单时在 forEach 循环里使用 `listEl.innerHTML += rowHtml`：
每次 += 都会把整个列表 DOM 序列化为字符串、拼接后再全量重新解析渲染，复杂度 O(n²)。
3666 行时需要约 3666 次全量重解析，浏览器主线程被长时间占满，表现为页面卡死。

### 修复方案
1. 循环内改为 `rows.push(...)` 收集字符串，循环结束后一次性 `listEl.innerHTML = rows.join('')`（只解析一次）。
2. 搜索框加 300ms 防抖（原来每个按键都触发一次全量加载，卡顿时会叠加请求）。

### 验证
Playwright 实测：3666 人名单打开弹窗渲染耗时约 1.03 秒，搜索防抖正常。

### 经验
- 循环里禁止 `innerHTML +=`，一律数组收集 + join 后单次赋值；数据量上千时这是致命的。
- 搜索输入触发全量加载必须加防抖。

## 2026-11-14: 报价联动汇率与底部换算结果不一致

### 问题描述
修改报价 RMB 后，KRW 使用的比例与底部汇率换算器的“比例后”结果不一致。实测报价联动仍用 209.78，底部最新推荐汇率为 206.42。

### 根本原因
`get_cached_rate` 使用 LRU 缓存，但实时汇率保存、推荐比例调整和手工汇率维护后均未清除缓存。底部换算器直接读取数据库最新值，报价/订单联动则继续读取旧缓存。这是 2026-07-14 已记录的 LRU 缓存问题在其它汇率写入路径上的重复出现。

### 修复方案
- 所有标准汇率写入路径提交成功后调用 `clear_cache()`，覆盖 KRW/USD/JPY/EUR。
- 修改报价 RMB 时，按最新推荐汇率重算当前记录的 KRW/USD/JPY，并返回给页面即时刷新。
- 不批量重算已有报价，只有用户后续编辑的记录会更新。

### 验证
`tests/test_exchange_rate_cache.py` 5 项隔离测试通过；Playwright 验证报价页联动显示与接口返回值一致，测试请求被拦截，未修改已有报价。

## 2026-12-10: 任务管理面板添加步骤重复出现 2 个相同步骤

### 问题描述
在总控制台任务管理面板中，点击 `+步骤` 或步骤末尾 `+` 号后输入步骤名称并按回车提交，同一个步骤会重复出现 2 次。

### 根本原因
`static/js/todo_panel.js` 中，步骤内联输入框同时绑定了 `keydown(Enter)` 和 `focusout` 两个提交入口。按 `Enter` 触发 `submitNewStep()` 后，在列表重新渲染移除旧输入框时会立即触发 `focusout`，此时旧输入框的 `value` 尚未清空，`focusout` 误将同一文本再次提交至 `/api/todo/steps`。

### 修复方案
- 在 `submitNewStep()` 读取完文本后立即执行 `input.value = ''` 清空输入框，并增加防重入标志 `isSubmittingStep`（同时对 `saveTitleEdit` / `saveStepEdit` 增加 `isSavingInline` 锁）。
- 递增 `templates/partials/todo_panel.html` 的 JS 版本号至 `v=1.3` 以避免浏览器缓存旧脚本。

### 经验
- 内联输入框同时监听 `Enter` 与 `blur/focusout` 提交时，必须在读取值后立即清空 `input.value` 并加防重入锁，防止 DOM 重绘触发二次提交。

## 重点记录：报价 RMB/USD/KRW/JPY 非手动原因被联动改价（发生 ≥3 次，2026-12-26 彻底收口）
- **现象**：未手动修改某币种报价时，另一币种或报价KRW刷新后发生变化（如 KRW 被按「报价RMB×当前汇率」重算，或 KRW 为 0 时页面显示临时折算值随汇率变动）。
- **根因**：① `update_offer` 内部对 RMB 与外币做无条件汇率互算，自动写价场景（最优现货价回填等）调用 `update_offer` 也会误触发联动；② `get_offer_list` / `get_all_offers` 在读取展示时对 `price_kwr`/`price_usd` 为 0 的行临时按当前汇率补算显示值，导致数据库未变但页面/导出随汇率波动。
- **收口方案**：`update_offer(offer_id, data, manual=False)` 新增 `manual` 开关且**默认 False（不联动）**；仅手动改价入口（`/api/offer/update` 页面双击/手动API、`routes/offer.py` 对应接口、客户订单详情手动重算/分摊单价）显式传 `manual=True` 保留原联动规则（手动改 RMB 重算外币；手动改某外币保留该原币值并反算 RMB，不动其余外币）。去掉列表与全量导出的显示时汇率补算，原样展示数据库值。新增回归单测 `test_system_update_offer_does_not_trigger_fx_linkage`，`tests/test_exchange_rate_cache.py` + 供应商单测共 12/12 通过，线上非订单关联报价自还原测试通过（改前原值 100% 还原）。

## 2026-12-26 历史导入报价型号截短并传导至采购型号（已修复）
- **现象**：客户订单 `UNI2025120401` 中 `AC0201KRX7R8BB222` 转采购后变成 `AC0201KRX7R8BB22`（末尾少 `2`）。
- **根因**：
  1. 非数据库字段长度问题（`inquiry_mpn`/`quoted_mpn`/`buy_mpn` 均为 `TEXT`）。12-18 历史导入 Excel「历史订单导入模板」中的「报价型号」列单元格原值本身已被截短（与 12-17 报价导出表相比被改短），`db_history_import.py` 原样写入 `uni_offer.quoted_mpn`。
  2. `get_manager_orders_for_purchase` / `get_all_manager_orders_for_purchase` SQL 写成 `o.quoted_mpn as inquiry_mpn`（把报价型号取别名询价型号），`batch_to_purchase` 再取 `offer['inquiry_mpn']` 写入 `buy_mpn` 与新建 `uni_order.inquiry_mpn`，导致截短型号一路传导。
- **修复**：
  - 存量：先备份再改——24 条被截短的 `uni_offer.quoted_mpn` 恢复为完整 `inquiry_mpn`（排除 `TCA6408 APWR(TSSOP-16)`->`TCA6408 APWR` 正常去括号封装后缀的 1 条）；同步修正对应 11 条 `uni_order.inquiry_mpn` 与 11 条 `uni_buy.buy_mpn`（仅改仍等于旧截短值的行）。备份与恢复脚本在 `temp_wpt_work/backup/`，明细表在 `C:\Users\96272\Desktop\tmp\截短型号修复明细_报价24_采购11.xlsx`。
  - 逻辑：两处采购查询 SQL 改为 `o.inquiry_mpn AS inquiry_mpn` 并单独返回 `o.quoted_mpn AS quoted_mpn`，`buy_brand` 取 `COALESCE(NULLIF(o.quoted_brand,''), o.inquiry_brand)`；`batch_to_purchase` 采购型号固定取询价型号 `inquiry_mpn` 并 `.strip()`。

## 2026-12-26 采购管理修改行内供应商后整页刷新跳回顶部（已修复）
- **现象**：在采购管理表格「供应商」列选择供应商后，页面自动刷新并滑回顶部，打断连续操作。
- **根因**：`templates/buy.html` 的 `updateVendorChange` 在 `/api/buy/update` 成功后执行 `window.location.reload()`。
- **修复**：改为局部更新不刷新页面：成功后仅更新当前行隐藏 select 的已保存值（`data-saved-vendor`）、自定义下拉按钮文字与供应商地址单元格，并以浅绿闪烁提示已保存，保留原纵向/横向滚动位置；并发重复提交去重（`data-saving`）；失败或网络异常时自动回滚到上次已保存的供应商、按钮文字与地址并提示。已用 Playwright 验证成功与失败回滚场景下页面零导航、目标行视口坐标完全不变。

## 2027-01-01：邮件中心草稿箱群发草稿收件人串换行撑高整行

### 问题现象
草稿箱里群发草稿把 `to_addr` 整串十几个收件人原样塞进左侧 `.sender-email`，在窄列里换行十余行，整行高度被撑到 400 多像素，邮件主题与日期被挤到右侧垂直居中位置，列表严重错位难以浏览；「复制」按钮复制的也是整段多人字符串。

### 根因
1. CSS `.sender-email` 设置了 `overflow: hidden; text-overflow: ellipsis` 却**缺少 `white-space: nowrap`**，导致文本可任意折行，省略失效；
2. `renderSingleMailRow` 的草稿分支直接把 `email.to_addr` 原值赋给 `displayAddr`，未像已发送邮件（`isSentRow`）那样按引号感知的分隔符拆分首位收件人。

### 修复方案（templates/mail.html）
- CSS `.sender-email` 及 `.sender-email-row .sender-email` 增加 `display: block; white-space: nowrap; min-width: 0`（`.sender-email-row` 加 `overflow: hidden`），所有邮件行发件人邮箱强制单行省略，防同类撑高。
- JS 新增 `isDraft` 分支：按引号感知正则 `/[,;](?=(?:[^"]*"[^"]*")*[^"]*$)/` 拆分 `to_addr`，提取首位收件人纯邮箱赋给 `displayAddr`（复制按钮只复制该邮箱），保留「草稿收件人」标签与「草」头像；多人时右侧显示蓝金「共N人」徽标，徽标与邮箱的 `title` 悬停展示完整编号收件人名单；独立 `.draft-recip-count-badge` CSS 类适配深浅模式（深色用亮金 `#f4d38c` 字）。

### 回归验证
Playwright 在 2000px 宽视口对真实 8001 草稿箱（20 封含 5 个群发草稿）测试：浅色/深色全部行高统一 74px，首位邮箱无逗号多行、`white-space=nowrap`、主题与日期在同一行高度内、徽标对比度正常，0 JS 报错。

## PERF-MON-CHROME-TREE-01 性能监控「UniUltra.exe 进程树」内存异常偏高（2674.8 MB）

### 现象
数据中心「系统性能监控」中 UniUltra.exe 进程树内存显示 2674.8 MB，但磁盘 UniUltra.exe 文件仅 15 MB，用户反馈客户端似乎占用过大。

### 根因
1. `_refresh_client_process_tree()` 按父进程链收集 UniUltra.exe 所有后代（最多 8 层）时未按进程类型过滤：客户端于 2027-01-01 23:05:09 外部拉起的 Chrome 浏览器（PID 15584，URL `http://127.0.0.1:8001/#health-check`）及其 GPU/渲染器/扩展/网络等 14 个子进程共约 1.6–1.7GB 全部被算进进程树。
2. 采样使用 `memory_info().rss`（工作集）直接相加，多个 WebView2 进程共享的 DLL/内核映射被重复计算（实测当时 RSS 总和 2386.6 MB，去重 USS 仅 1105.6 MB）。

### 修复
- `Sills/perf_monitor.py` 新增 `_EXTERNAL_BROWSER_NAMES` 常量，在 `_refresh_client_process_tree()` 中剔除外部浏览器进程及整棵后代子树；客户端内存改用 `memory_info().private`（Private Bytes 私有内存口径，不含共享重复）。
- `templates/datacenter.html` KPI 增加口径悬停说明，进程明细标题改为「仅客户端 + WebView2 · 私有内存口径」。

### 回归验证
- 直接运行 `_sample_once(force_rescan=True)` 与线上 `/api/datacenter/perf/snapshot`：在 Chrome 15584 仍开着的情况下，进程树仅剩 8 个进程（UniUltra.exe + msedgewebview2.exe），`chrome.exe` 数量为 0，客户端内存由 2674.8 MB 降至约 726–955 MB（随 WebView2 实时私有分配波动）。
- 已确认这是统计口径问题而非 EXE 内存泄漏；外部 Chrome 关闭后亦可手动释放约 1.5GB 物理内存。

## OFFER-DARK-ROW-FOUC-01 夜间模式报价订单首屏先白行/半白半透明行再渐变变深蓝

### 现象
夜间模式点击顶部「报价订单」加载瞬间，表头已是深蓝金线，但部分行或部分列呈白色/白底半透明，过约 200ms 后才全部变深蓝。用户截图确认。

### 根因
1. 服务端 `<tr>` 未输出 `offer-batch-even/odd/start` 与 `offer-row-today` 类，靠 `DOMContentLoaded` 的 `applyOfferBatchGrouping()` 与 `highlightTodayOfferRows()` 后补。
2. 补类前 `style.css` / 原表格 CSS 的 `tr:nth-child(even)` 等规则给 `<tr>` 铺白底，部分 `td` 背景透明或半透（`rgba(99,102,241,0.05)`），透出白底；补类后深蓝规则生效，`.data-table td { transition: background ... }` 将背景从白色渐变到 `rgba(17,26,44,0.74)→0.992→1`（探针实测 t=269ms tr 白底 → t=424ms 74% 过渡 → t=508ms 纯深色）。

### 修复
- `main.py` `/offer` 路由按与 JS `applyOfferBatchGrouping` 完全一致的口径（同客户 + 同报价日期 + created_at 间隔 ≤5 秒）在服务端计算 `offer_row_cls_map`，并传入 `offer_today_str`。
- `templates/offer.html` 在 `<tr>` 直接渲染批次类与 `offer-row-today`，日期单元格直接渲染 `.offer-today-badge`（JS 徽标存在性检查幂等跳过，不重复插入）；`offerNavyGoldTheme` 增加无批次类行 `td` 深色兜底规则。JS 原函数保留用于兼容，DOMContentLoaded 后不再改变任何行的类名。

### 回归验证
- 5ms 间隔探针记录真实点击 `/offer` 从解析到 +1.5s 的行背景序列：深色模式全程仅 1 种状态（`rgb(17,26,44)` / `rgb(23,36,60)` 纯深色），无白色、无过渡 alpha 中间值；DOMContentLoaded 前后所有行 `className` 完全一致，无重复今日徽标。
- 浅色模式同样首帧即最终浅底色（`rgb(255,255,255)` / `rgb(240,245,252)`），右键菜单正常，浅/深色 pageerror 均为 0。

## HEADER-FILTER-WIDTH-REG-01 客户订单/老订单/报价顶部筛选栏下拉异常拉宽或按钮裁切

### 现象
1. 客户订单管理顶部从搜索到筛选按钮出现 1000px 级超宽下拉、横向滚动条细条和按钮折行裁切。
2. 报价订单顶部在 1920px 甚至更窄窗口下「关联」后的筛选控件被裁掉，只显示半截下拉。

### 根因
1. `static/style.css` 全局表单规则含 `select { width: 100% }`；`order_manager.html` 与 `order.html` 的 `.header-filters select` 只设 `min-width: 80px` 未设宽度，下拉基准宽度变成父容器宽度。此前靠 `flex-shrink:1` 硬挤，方案A为防止筛选压缩加了全局 `.header-filters > select { flex-shrink: 0 !important }` 后，下拉按 ~1148px 原宽展开撑爆筛选栏。
2. 报价页 `offerNavyGoldTheme` 中位于后半部分的旧「单行指挥台」规则（`.page-header{flex-wrap:nowrap!important}` 等）覆盖了先插入的响应式规则；同时右侧 `.page-actions-group` 锁定 `flex-shrink:0`、AI 框固定 262px 导致总宽超 2200px，中间 `.header-filters`（overflow-x:auto + scrollbar-width:none）被挤进隐藏滚动区。

### 修复
- `orderManagerNavyGoldTheme` 内（末位顺序）为筛选下拉显式设定紧凑宽度（80~134px）与禁止换行隐藏滚动细条，右侧按钮收紧内边距；`order.html` 筛选 select 同样显式设宽。
- 报价顶栏响应式规则移到 `offerNavyGoldTheme` 末尾（覆盖旧「单行指挥台」规则）且置于 HTML 之前：窗口 ≥1850px 紧凑单行全展示；窗口 <1850px 自动整洁两行（第1行标题+全部操作按钮，第2行全部10个筛选控件宽松平铺），彻底取消筛选栏内部隐藏横向滚动。

### 回归验证
- Playwright 浅/深双模式：客户订单筛选下拉全部在 78~134px 之间，最后控件右缘 ≤ 筛选栏右缘（scrollW == clientW），页头单行 35px，选择付款状态真实跳转 `?page_size=20&is_paid=1`；`/order` 老订单下拉同样恢复紧凑无溢出。
- 报价页在 1920/1880/1860/1850/1840/1680/1536/1440/1320 全宽度实测筛选 scrollW == clientW、操作组右缘 ≤ 窗口宽度；宽屏单行中心线一致，窄屏两行完整展示；截图目视复核清晰可读，pageerror=0。

## SEARCH-WRAP-OVERLAP-01 报价顶部搜索框与开始日期重叠 34px

### 现象
用户反馈报价订单顶部搜索框与开始日期重叠。

### 根因
全局搜索包装器（.global-search-wrap）被设为 122px，而内部 #search 继承了报价原 CSS `.header-filters input[type="text"] { flex: 1 1 160px }` 及 `flex-shrink:0`，flex-basis 锁死 160px，使输入框超出外层包装器 38px、压到右侧开始日期 34px（探针实测包装器右缘 365.9、输入框右缘 403.9、日期左缘 369.9）。

### 修复
`layout.html` 全局搜索包装器内 input 规则增加 `flex: 1 1 0 !important`，使输入框始终按外层包装器实际宽度伸缩，不再受原页面 flex-basis 撑出。

### 回归验证
Playwright 浅/深双模式对 offer（10 档宽度 1920~1200）、order_manager（4 档）、order、buy、cli 检测所有可见筛选栏相邻子元素矩形零重叠、输入框右缘不超出包装器右缘，全部通过，0 pageerror；输入型号后实测搜索框与日期框间距正常。

## TOPBAR-FX-BOX-OVERLAP-01 顶栏汇率框与右侧图标/导航项重叠

### 现象
顶栏 Logo 改名「天聚ERP平台」后检测发现实时汇率框右端与右侧主题/头像图标重叠约 110px，部分窗口宽度下导航末项也被 FX 框盖住。

### 根因
FX 框原本放在 `<nav class="topbar-nav">`（flex:1; min-width:0）内部，内部子项不可压缩导致 FX 框溢出到 `.topbar-right` 下方。

### 修复
将 FX 框及预填脚本移出 topbar-nav，作为 `.topbar` 直接 flex 子项放在 nav 与 topbar-right 之间，并配置分档紧凑规则（≤1840 隐藏实时汇率文字标签、≤1700 隐藏导航图标、≤1460 隐藏汇率时间、1261–1340 窄带再收字号）。

### 回归验证
138 档窗口宽度扫描 bad=0；Playwright 12 档宽度 × 多页面 × 浅/深双模式零重叠，基础档案下拉菜单完整显示。
