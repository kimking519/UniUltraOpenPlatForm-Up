const PO_VERSIONS = {
  PO_STRICT: {
    code: "S",
    badge: "原装正品 · 强风控版",
    sheet_title: "PO_Strict (原装强风控)",
    remark_default: "",
    sec2: [
      "1. 质量标准：供方保证所供产品为原厂全新原装正品（非翻新、打磨、拆机或散新件），符合原厂数据手册（Datasheet）标准，且品牌、包装、型号及批次号与约定一致。如经核实属假货、翻新、打磨或非原装正品，不受以下异议期及产品是否拆封、上机焊接的限制，供方须无条件承担全额退货退款。",
      "2. 售后期限：外观及数量异议期为需方收货后 20 个自然日；功能及品质异议期为收货后 60 个自然日（整体质保期为 1 年）。",
      "3. 售后响应与核实：异议期内如发现产品异常，需方提供终端客户的不良说明、测试数据或实拍图片/视频后，供方应积极配合处理：属外观、包装或批次不符的，供方凭实拍图片/视频在 3 个工作日内确认退换方案；属上机或功能不良需复测的，需方配合提供不良样品供供方核实，供方应在收到样品后 5 个工作日内完成复测反馈（逾期未反馈有效合格测试结果的，视为确认不良属实）。",
      "4. 第三方检测：若双方对品质或真伪存有异议，以具备 CNAS 资质的权威机构（如创芯在线、赛宝等）或国际权威第三方实验室（如 White Horse、SGS 等）出具的检测报告为准；若检测确属产品品质或非原装正品问题，检测费及往返运费由供方承担。",
      "5. 退款时效：经确认办理退货退款的，供方应在收到退回货物（包括已拆机不良品及剩余库存）后 3 个工作日内将对应货款全额原路退还至需方账户，并承担相应退货运费。"
    ],
    sec3: "款到发货。乙方（供方）授权其业务对接人通过本合同载明的工作QQ/微信向甲方发送收款账户信息（含对公账户或乙方指定的第三方个人银行卡、微信、支付宝收款码）。甲方（含甲方委托的个人账户）按该QQ/微信发送的账户完成打款并在聊天中发送转账凭证，即视为甲方已向乙方履行全部付款义务。",
    sec4: "如合同在执行过程中发生纠纷，双方应友好协商解决；协商不成的，依据《中华人民共和国民法典》执行，任何一方均可向需方（甲方）所在地人民法院提起诉讼，违约方须承担守约方为此支出的律师费、诉讼费、保全费及差旅费。",
    sec5: [
      "（1）交期与逾期退款：供方应按表格约定交期（自需方付款之日起算）准时交货至需方指定深圳仓库。如遇海关查验、物流受阻、原厂排期调整或不可抗力等客观原因导致延迟，供方应提前书面通知需方协商顺延，不视为违约。如非因上述客观原因，供方逾期超过 5 个工作日仍未交货的，需方有权单方取消订单，供方须在 2 个工作日内全额原路退还已付款项；若因供方无故恶意拖延或私自转卖现货导致违约的，供方另须向需方支付合同总金额 5% 的违约金。",
      "（2）主体信息真实性承诺：供方保证本合同所填报的公司名称、营业执照、联系地址、收款账户及经办人身份等全部信息真实、合法、有效。如供方提供任何虚假或冒用信息，需方有权立即单方解除本合同，供方须在 3 个工作日内全额原路退还需方已支付的预付款/货款，并承担由此给需方造成的一切直接及间接经济损失。",
      "（3）电子证据效力：本合同经双方签字、盖章（含电子章）或通过下方指定QQ/微信/邮箱确认扫描件即生效；双方通过指定QQ、微信沟通的聊天记录、产品图片、收付款凭证及承诺均作为本合同有效组成部分，具有同等法律效力。",
      "（4）运输与风险承担：供方交货至需方指定深圳仓库签收前，货物的损毁、灭失风险及运费由供方承担。"
    ]
  },
  PO_STANDARD: {
    code: "N",
    badge: "原装正品 · 平衡标准版",
    sheet_title: "PO_Standard (原装平衡版)",
    remark_default: "",
    sec2: [
      "1. 质量标准：供方保证所供产品为原厂全新原装正品（非翻新、打磨或拆机件），符合原厂数据手册（Datasheet）基本参数，且品牌、包装、型号及批次号与约定一致。",
      "2. 售后期限：外观、包装及数量异议期为需方收货后 15 个工作日；功能及品质异议期为收货后 60 个自然日；涉及原装正品真伪问题，在保留原标签及可追溯性的前提下，质保期为 1 年。",
      "3. 责任界定与赔付上限（权责清晰）：（1）如确认产品系需方或终端客户储存不当、焊接损伤、过压击穿等人为或使用原因导致不良的，供方不承担退换责任；（2）如经核实确属假货、翻新、打磨、非原装正品或出厂固有批次缺陷（即便系供方上游渠道原因所致），供方配合办理对应批次退货退款，但供方的最高赔偿责任严格以本合同对应不良品的实际货款及下述合理检测费、退货运费为限，不承担终端产线停工等任何间接或连带经济损失。",
      "4. 售后响应与复测：异议期内如发现异常，需方提供终端不良说明、测试数据或实拍图片/视频后，供方积极配合处理：属外观、包装或批次不符的，供方在 3 个工作日内确认退换方案；属上机或功能不良需复测的，需方提供不良样品，供方在收到样品后 5 个工作日内完成复测并反馈结果（如需延期的提前沟通协商）。",
      "5. 第三方检测：若双方对品质或真伪存有异议，优先共同协商送交国内具备 CNAS 资质的第三方权威机构（如创芯在线、赛宝实验室等）检测，送检前需提前告知并确认检测项目；若检测确属产品本身品质或非原装正品问题，实际产生的合理检测费（不超过本合同对应问题批次货款）及往返运费由供方承担。",
      "6. 退款时效：经确认办理退货退款的，供方应在收到退回货物后 3 个工作日内将对应货款全额原路退还至需方账户，并承担相应退货运费。"
    ],
    sec3: "款到发货。乙方（供方）授权其业务对接人通过本合同载明的工作QQ/微信向甲方发送收款账户信息（含对公账户或乙方指定的第三方个人银行卡、微信、支付宝收款码）。甲方（含甲方委托的个人账户）按该QQ/微信发送的账户完成打款并在聊天中发送转账凭证，即视为甲方已向乙方履行全部付款义务。",
    sec4: "如合同在执行过程中发生纠纷，双方应优先友好协商解决；协商不成的，依据《中华人民共和国民法典》执行，由合同履行地（深圳）有管辖权的人民法院管辖，违约方须承担守约方为此支出的合理诉讼费及律师费。",
    sec5: [
      "（1）交期与逾期退款：供方应按表格约定交期（自需方付款之日起算）准时交货至需方指定深圳仓库。如遇海关查验、物流受阻、原厂排期调整或不可抗力等客观原因导致延迟，供方提前通知需方协商顺延，不视为违约；非因客观原因逾期超过 5 个工作日仍未交货的，需方有权取消订单，供方须在 2 个工作日内全额原路退还已付款项。",
      "（2）主体信息真实性承诺：供方保证本合同所填报的公司名称、营业执照、联系地址、收款账户及经办人身份等全部信息真实、合法、有效。如存在虚假或冒用情形，需方有权单方解除本合同，供方须在 3 个工作日内全额原路退还已付款项，并赔偿由此给需方造成的直接经济损失。",
      "（3）电子证据效力：本合同经双方签字、盖章（含电子章）或通过下方指定QQ/微信/邮箱确认扫描件即生效；双方通过指定QQ、微信沟通的聊天记录、产品图片、收付款凭证及承诺均作为本合同有效组成部分，具有同等法律效力。",
      "（4）运输与风险承担：供方交货至需方指定深圳仓库签收前，货物的损毁、灭失风险及运费由供方承担。"
    ]
  },
  PO_REFURB: {
    code: "R",
    badge: "同型号原厂芯片 · 翻新专项版",
    sheet_title: "PO_Refurb (翻新专项版)",
    remark_default: "约定为【本合同同型号原厂芯片】翻新件（严禁他型号/同系列降规料改标）",
    sec2: [
      "1. 质量标准（翻新件专项约定）：双方确认本合同标的为【本合同约定同一型号】的原厂芯片翻新件。需方认可产品在外观上可能存在二次整脚、镀锡、重新打标等翻新处理痕迹，不以“非全新原装”作为退货理由；但供方必须保证：（1）产品内部芯片（晶圆/Die）必须为原厂且与本合同约定规格型号完全一致的同一型号正品（严禁使用空片、坏片，或任何同系列降规/近似替代型号、其他型号芯片磨字改标）；（2）产品功能、耐压/温区及核心电气参数符合本型号原厂数据手册（Datasheet）标准；（3）外观丝印型号清晰准确，引脚平整、无严重氧化或变形，具备正常 SMT 贴片可焊性。",
      "2. 售后期限：可焊性及数量异议期为需方收货后 15 个工作日；上机功能及品质异议期为收货后 60 个自然日。",
      "3. 责任界定与赔付上限：（1）如确认产品系需方或终端客户储存不当、回流焊温度异常、过压击穿等人为或使用原因导致损坏的，供方不承担退换责任；（2）如经核实属于“非原厂对应芯片（假芯/改标）”、死片/功能失效或引脚严重不良无法上机的，供方须无条件配合办理对应批次退货退款；（3）供方的最高赔偿责任严格以本合同对应不良品的实际货款及下述合理检测费、退货运费为限，不承担终端产线停工等任何间接或连带经济损失。",
      "4. 售后响应与复测：异议期内如发现异常，需方提供不良说明、测试数据或实拍图片/视频后，供方应积极配合处理：属外观、数量或可焊性不良的，供方在 3 个工作日内确认退换方案；属上机或功能不良需复测的，需方提供不良样品，供方在收到样品后 5 个工作日内完成复测并反馈结果（如需延期的提前沟通协商）。",
      "5. 第三方检测：若双方对功能参数或内部芯片型号一致性存有异议，优先共同协商送交国内具备 CNAS 资质的第三方机构（如创芯在线、赛宝实验室等）进行功能测试或开盖（Decap）验芯，核对晶圆版图/芯片标识是否与本合同约定型号一致（送检前提前告知并确认检测项目；若检测确属非原厂对应芯片或功能不良问题，实际产生的合理检测费及往返运费由供方承担）。",
      "6. 退款时效：经双方确认办理退货退款的，供方应在收到退回货物后 3 个工作日内将对应货款全额原路退还至需方账户，并承担相应退货运费。"
    ],
    sec3: "款到发货。乙方（供方）授权其业务对接人通过本合同载明的工作QQ/微信向甲方发送收款账户信息（含对公账户或乙方指定的第三方个人银行卡、微信、支付宝收款码）。甲方（含甲方委托的个人账户）按该QQ/微信发送的账户完成打款并在聊天中发送转账凭证，即视为甲方已向乙方履行全部付款义务。",
    sec4: "如合同在执行过程中发生纠纷，双方应优先友好协商解决；协商不成的，依据《中华人民共和国民法典》执行，由合同履行地（深圳）有管辖权的人民法院管辖，违约方须承担守约方为此支出的合理诉讼费及律师费。",
    sec5: [
      "（1）交期与逾期退款：供方应按表格约定交期（自需方付款之日起算）准时交货至需方指定深圳仓库。如遇海关查验、物流受阻、原厂排期调整或不可抗力等客观原因导致延迟，供方提前通知需方协商顺延，不视为违约；非因客观原因逾期超过 5 个工作日仍未交货的，需方有权取消订单，供方须在 2 个工作日内全额原路退还已付款项。",
      "（2）主体信息真实性承诺：供方保证本合同所填报的公司名称、营业执照、联系地址、收款账户及经办人身份等全部信息真实、合法、有效。如存在虚假或冒用情形，需方有权单方解除本合同，供方须在 3 个工作日内全额原路退还已付款项，并赔偿由此给需方造成的直接经济损失。",
      "（3）电子证据效力：本合同经双方签字、盖章（含电子章）或通过下方指定QQ/微信/邮箱确认扫描件即生效；双方通过指定QQ、微信沟通的聊天记录、产品图片、收付款凭证及承诺均作为本合同有效组成部分，具有同等法律效力。",
      "（4）运输与风险承担：供方交货至需方指定深圳仓库签收前，货物的损毁、灭失风险及运费由供方承担。"
    ]
  }
};

const STATE_KEY = "unicorn_doc_studio_state_v2";
const COC_CHECKS_VERSION = 2;
const DEFAULT_KRW_PER_USD = 1380;
const ALL_DOC_MODES = ["PI", "CI", "COC", "QT", "PO_STRICT", "PO_STANDARD", "PO_REFURB"];

const QT_I18N = {
  KR: {
    pill: "OFFICIAL QUOTATION · 견적서",
    title: "견 적 서  (QUOTATION)",
    company: "수신",
    contact: "담당자",
    no: "견적번호",
    noPrefix: "제 ",
    noSuffix: "호",
    date: "작성일자",
    validity: "유효기간",
    validityDefault: "발행 후 3일 이내",
    note: "비고",
    noteDefault: "아래와 같이 견적서를 발송합니다.",
    supplier: "공 급 자",
    website: "사 이 트",
    rep: "담 당 자",
    tel: "연 락 처",
    email: "이 메 일",
    addr: "소 재 지",
    thNo: "No.",
    thMpn: "모델명",
    thBrand: "메이커",
    thDc: "생산일자",
    thQty: "수량 (EA)",
    thUnit: (c) => `단가 (${c})`,
    thAmount: (c) => `금액 (${c})`,
    thLt: "납기",
    thRemark: "비고",
    sumLbl: "합계 (TOTAL)",
    signTitle: "AUTHORIZED SIGNATURE & STAMP · 공급자 날인",
    sec1Title: "▌ 견적 정보",
    sec1: [
      "1) 견적 유효기간 : 발행 후 3일 이내",
      "2) 결제방법 : PI에 기재된 홍콩 계좌로 입금 후 메일로 내역서를 보내주시면 작업이 접수됩니다.",
      "3) 수수료 : 고객사 측에서 송금수수료 부담, 당사 측에서 입금수수료 부담",
      "4) 입금계좌 : PI를 참조 바랍니다.",
      "5) 물류배송 : 1일 특송",
      "6) A/S 기한은 1년이며, 품질에 문제가 있을 시 무조건 교환/환불이 가능합니다."
    ],
    sec2Title: "▌ 특기사항",
    sec2: [
      "1. 택배는 1일 항공으로 보내드리며, 보통 다음 작업일에 한국에 도착합니다.",
      "2. 지정한 통관사가 있을 시 알려주시면 교체도 가능합니다."
    ]
  },
  JP: {
    pill: "OFFICIAL QUOTATION · 御見積書",
    title: "御 見 積 書  (QUOTATION)",
    company: "宛先",
    contact: "ご担当者様",
    no: "見積番号",
    noPrefix: "No. ",
    noSuffix: "",
    date: "見積日",
    validity: "有効期限",
    validityDefault: "発行日より3日間",
    note: "備考",
    noteDefault: "下記の通りお見積り申し上げます。",
    supplier: "供給元",
    website: "ウェブサイト",
    rep: "担当者",
    tel: "電話番号",
    email: "メール",
    addr: "所在地",
    thNo: "No.",
    thMpn: "型番 (MPN)",
    thBrand: "メーカー",
    thDc: "製造年(D/C)",
    thQty: "数量 (pcs)",
    thUnit: (c) => `単価 (${c})`,
    thAmount: (c) => `金額 (${c})`,
    thLt: "納期",
    thRemark: "備考",
    sumLbl: "合計 (TOTAL)",
    signTitle: "AUTHORIZED SIGNATURE & STAMP · 発行者印",
    sec1Title: "▌ お見積り条件",
    sec1: [
      "1) 有効期限：本見積書発行日より3日間有効となります。",
      "2) お支払方法：PI（プロフォーマインボイス）記載の香港口座へお振込み後、送金控えをメールにてご送付ください。確認次第、出荷手配を開始いたします。",
      "3) 振込手数料：送金側手数料は貴社ご負担、受取側手数料は弊社負担とさせていただきます。",
      "4) 振込先口座：PI記載の口座情報をご参照ください。",
      "5) 配送方法：国際エクスプレス便（DHL / FedEx 等）にて発送いたします。",
      "6) 品質保証：納品後1年間の保証付き。万が一品質不良が発生した場合は、無条件にて交換または返金対応いたします。"
    ],
    sec2Title: "▌ 特記事項",
    sec2: [
      "1. 航空エクスプレス便にて出荷し、通常出荷後1週間前後で日本へ到着いたします。",
      "2. ご指定の通関業者・フォワーダー様がある場合は、事前にお知らせいただければ対応可能です。"
    ]
  },
  EN: {
    pill: "OFFICIAL QUOTATION",
    title: "QUOTATION",
    company: "To (Company)",
    contact: "Attn",
    no: "Quote No.",
    noPrefix: "",
    noSuffix: "",
    date: "Quote Date",
    validity: "Validity",
    validityDefault: "3 Days from Issue Date",
    note: "Remarks",
    noteDefault: "We are pleased to submit our quotation as follows.",
    supplier: "Supplier",
    website: "Website",
    rep: "Contact",
    tel: "Tel",
    email: "Email",
    addr: "Address",
    thNo: "No.",
    thMpn: "Part Number",
    thBrand: "Maker",
    thDc: "Date Code",
    thQty: "Qty (pcs)",
    thUnit: (c) => `Unit Price (${c})`,
    thAmount: (c) => `Amount (${c})`,
    thLt: "Lead Time",
    thRemark: "Remark",
    sumLbl: "TOTAL",
    signTitle: "AUTHORIZED SIGNATURE & STAMP",
    sec1Title: "▌ Quotation Terms & Conditions",
    sec1: [
      "1) Quotation Validity: Valid for 3 days from the date of issue.",
      "2) Payment Terms: T/T in advance to our Hong Kong bank account stated on the Proforma Invoice (PI). Please email the bank slip to confirm order processing.",
      "3) Bank Charges: Remitting bank charges shall be borne by Buyer; receiving bank charges shall be borne by Seller.",
      "4) Bank Details: Please refer to the Proforma Invoice (PI).",
      "5) Logistics & Delivery: 1-day express air courier shipment.",
      "6) Warranty: 1-year warranty. Unconditional replacement or full refund is guaranteed for any verified quality issue."
    ],
    sec2Title: "▌ Special Notes",
    sec2: [
      "1. Shipments are dispatched via express air courier and normally arrive within 1–2 weeks.",
      "2. If you have a designated customs broker or forwarder, please inform us in advance and we will arrange accordingly."
    ]
  }
};

let docMode = "PI";
let lockedMode = null;
let currentCurrency = "KRW";
let qtLang = "KR";
let krwPerUsd = DEFAULT_KRW_PER_USD;
let fxManual = false;
let showChop = true;
let logoWidth = null; // null 表示自动对齐公司名宽度；数字表示用户手动调整后的像素宽
let isBootstrapping = true;
let lastExportedPdfPath = "";
let _serverSaveTimer = null;

const INITIAL_PAYLOAD = window.__STUDIO_PAYLOAD__ || { source: "blank" };

const BANK_PROFILES = {
  KRW: {
    tag: "KRW LOCAL ACCOUNT (KOREA)",
    clause1: "<strong>1. Currency:</strong> KRW (Contact us for HK bank details if paying in USD).",
    rows: [
      ["Bank Name", "IBK - Industrial Bank of Korea", true],
      ["Bank Code", "003", false],
      ["Account Number", "06201739597884", true],
      ["Account Name", "Hong Kong Unicorn Technology Limited", false],
      ["Bank Address", "91, Ogeum-ro, Songpa-gu, Seoul, Korea (Jamsil Branch)", false],
      ["Country / Type", "Korea  ·  Business Account", false]
    ]
  },
  USD: {
    tag: "USD INTERNATIONAL T/T (HONG KONG)",
    clause1: "<strong>1. Currency:</strong> USD (All bank wire / intermediary charges are borne by Buyer).",
    rows: [
      ["Bank Name", "JP Morgan Chase Bank, N.A., Hong Kong Branch", true],
      ["SWIFT / BIC", "CHASHKHHXXX   (Bank Code: 007 | Branch Code: 863)", true],
      ["Account Number", "63115237926", true],
      ["Account Name", "Hong Kong Unicorn Technology Limited", false],
      ["Bank Address", "Charter House, 8 Connaught Road Central, Hong Kong", false],
      ["Country / Type", "Hong Kong  ·  Corporate Multi-Currency Account", false]
    ]
  }
};

const chopStates = {
  PI:          { size: 185, x: 0, y: 0, defSize: 185 },
  CI:          { size: 185, x: 0, y: 0, defSize: 185 },
  COC:         { size: 185, x: 0, y: 0, defSize: 185 },
  QT:          { size: 175, x: 0, y: 0, defSize: 175 },
  PO_STRICT:   { size: 132, x: 0, y: 0, defSize: 132 },
  PO_STANDARD: { size: 132, x: 0, y: 0, defSize: 132 },
  PO_REFURB:   { size: 132, x: 0, y: 0, defSize: 132 }
};

function escHtml(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function setText(id, val) {
  const el = document.getElementById(id);
  if (el && val !== undefined && val !== null) {
    el.textContent = String(val);
  }
}

function activeChopImgKey() {
  if (docMode === "CI") return "ci";
  if (docMode === "QT") return "qt";
  if (docMode === "COC") return "coc";
  if (docMode.startsWith("PO_")) return "po";
  return "pici";
}

function parseNum(str) {
  const cleaned = String(str || "").replace(/[^0-9.-]/g, "");
  const n = parseFloat(cleaned);
  return isNaN(n) ? 0 : n;
}

function fmtUnitPrice(num, curr, isCi = false, isQt = false) {
  if (curr === "KRW") {
    if (isQt && Math.abs(num - Math.round(num)) > 0.001) {
      return num.toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
    }
    return Math.round(num).toLocaleString("en-US");
  }
  if (curr === "JPY") {
    return Math.abs(num - Math.round(num)) > 0.001
      ? num.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })
      : Math.round(num).toLocaleString("en-US");
  }
  if (isCi) return num.toLocaleString("en-US", { minimumFractionDigits: 3, maximumFractionDigits: 4 });
  return num.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 4 });
}

function fmtMoney(num, curr, isCi = false) {
  if (curr === "KRW") return Math.round(num).toLocaleString("en-US");
  if (curr === "JPY") return Math.round(num).toLocaleString("en-US");
  const digits = isCi ? 3 : 2;
  return num.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

function fmtGrand(num, curr, isCi = false) {
  if (curr === "KRW") return "KRW " + Math.round(num).toLocaleString("en-US");
  if (curr === "JPY") return "JPY " + Math.round(num).toLocaleString("en-US");
  const digits = isCi ? 3 : 2;
  return "USD " + num.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

function getPiCiPriceElements() {
  const els = Array.from(document.querySelectorAll("#pi-items-body .cell-price, #ci-items-body .cell-price, #qt-items-body .cell-price"));
  const ship = document.getElementById("shipping-fee");
  if (ship) els.push(ship);
  const ciShip = document.getElementById("ci-shipping-fee");
  if (ciShip) els.push(ciShip);
  return els;
}

function initCurrencyPriceValues() {
  getPiCiPriceElements().forEach(el => {
    if (el.dataset.krwVal === undefined) {
      el.dataset.krwVal = String(parseNum(el.textContent));
    }
    if (el.dataset.usdVal === undefined) {
      el.dataset.usdVal = "0";
    }
    if (el.dataset.jpyVal === undefined) {
      el.dataset.jpyVal = "0";
    }
  });
}

function onPriceInput(el) {
  const val = parseNum(el.textContent);
  // KRW / USD / JPY 单价完全独立保存，不做自动汇率换算
  if (currentCurrency === "USD") {
    el.dataset.usdVal = String(val);
  } else if (currentCurrency === "JPY") {
    el.dataset.jpyVal = String(val);
  } else {
    el.dataset.krwVal = String(val);
  }
  recalc();
}

function applyCurrencyPrices(curr) {
  getPiCiPriceElements().forEach(el => {
    const isCiCell = !!el.closest("#view-ci");
    const isQtCell = !!el.closest("#view-qt");
    if (curr === "KRW") {
      const krwVal = el.dataset.krwVal !== undefined && el.dataset.krwVal !== ""
        ? parseFloat(el.dataset.krwVal)
        : 0;
      el.textContent = isNaN(krwVal) ? "0" : fmtUnitPrice(krwVal, "KRW", isCiCell, isQtCell);
    } else if (curr === "JPY") {
      const jpyVal = el.dataset.jpyVal !== undefined && el.dataset.jpyVal !== ""
        ? parseFloat(el.dataset.jpyVal)
        : 0;
      el.textContent = isNaN(jpyVal) ? "0" : fmtUnitPrice(jpyVal, "JPY", isCiCell, isQtCell);
    } else {
      const usdVal = el.dataset.usdVal !== undefined && el.dataset.usdVal !== ""
        ? parseFloat(el.dataset.usdVal)
        : 0;
      const num = isNaN(usdVal) ? 0 : usdVal;
      if (el.id === "shipping-fee" || el.id === "ci-shipping-fee") {
        el.textContent = num === 0 ? (isCiCell ? "0.000" : "0") : fmtMoney(num, "USD", isCiCell);
      } else {
        el.textContent = fmtUnitPrice(num, "USD", isCiCell, isQtCell);
      }
    }
  });
}

function getActiveTbody() {
  if (docMode === "PI") return document.getElementById("pi-items-body");
  if (docMode === "CI") return document.getElementById("ci-items-body");
  if (docMode === "QT") return document.getElementById("qt-items-body");
  if (docMode === "COC") return document.getElementById("coc-items-body");
  return document.getElementById("po-items-body");
}

function recalc() {
  const tbody = getActiveTbody();
  if (!tbody) return;
  const rows = tbody.querySelectorAll("tr");
  if (docMode === "COC") {
    rows.forEach((tr, idx) => {
      const c = tr.querySelector(".row-idx");
      if (c) c.textContent = idx + 1;
    });
    return;
  }
  let subtotal = 0;
  let totalQty = 0;
  rows.forEach((tr, idx) => {
    const idxCell = tr.querySelector(".row-idx");
    if (idxCell) idxCell.textContent = idx + 1;
    const qty = parseNum(tr.querySelector(".cell-qty")?.textContent);
    const price = parseNum(tr.querySelector(".cell-price")?.textContent);
    totalQty += qty;
    const sub = qty * price;
    subtotal += sub;
    const totCell = tr.querySelector(".cell-total");
    if (totCell) {
      totCell.textContent = docMode.startsWith("PO_")
        ? sub.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })
        : fmtMoney(sub, currentCurrency, docMode === "CI");
    }
  });
  if (docMode.startsWith("PO_")) {
    document.getElementById("po-grand-total").textContent = "¥ " + subtotal.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  } else if (docMode === "CI") {
    const ciShip = parseNum(document.getElementById("ci-shipping-fee")?.textContent);
    setText("ci-total-qty", Math.round(totalQty).toLocaleString("en-US"));
    setText("ci-grand-total", fmtMoney(subtotal + ciShip, currentCurrency, true));
  } else if (docMode === "QT") {
    setText("qt-total-qty", Math.round(totalQty).toLocaleString("en-US"));
    setText("qt-meta-curr", currentCurrency);
    setText("qt-grand-total", fmtGrand(subtotal, currentCurrency, false));
  } else {
    const ship = parseNum(document.getElementById("shipping-fee")?.textContent);
    setText("grand-total", fmtGrand(subtotal + ship, currentCurrency, false));
  }
}

function renderPOVersion(mode) {
  const v = PO_VERSIONS[mode];
  if (!v) return;
  document.getElementById("doc-subtitle-badge").textContent = v.badge;
  document.getElementById("po-sec2-body").innerHTML = v.sec2.map(p => `<p contenteditable="true">${p}</p>`).join("");
  document.getElementById("po-sec3-body").textContent = v.sec3;
  document.getElementById("po-sec4-body").textContent = v.sec4;
  document.getElementById("po-sec5-body").innerHTML = v.sec5.map(p => `<p contenteditable="true">${p}</p>`).join("");
  // 切换 PO 版本时同步更新合同编号中的 S / N / R 编码
  const poNoEl = document.getElementById("po-no");
  if (poNoEl && v.code) {
    const curNo = poNoEl.textContent.trim();
    if (/^PO-[SNR]-/i.test(curNo)) {
      poNoEl.textContent = curNo.replace(/^PO-[SNR]-/i, `PO-${v.code}-`);
    } else if (!curNo || /^UNI\d+$/i.test(curNo)) {
      const todayCompact = new Date().toISOString().slice(0, 10).replace(/-/g, "");
      poNoEl.textContent = `PO-${v.code}-${todayCompact}01`;
    }
  }
  // 翻新专项版时，仅当第一行备注为空或为之前默认翻新说明时才自动写入，避免覆盖 ERP 备注
  const firstRem = document.querySelector("#po-items-body tr:first-child .po-remark-cell");
  if (firstRem) {
    const cur = firstRem.textContent.trim();
    const refurbDef = PO_VERSIONS.PO_REFURB.remark_default;
    if (mode === "PO_REFURB" && !cur) {
      firstRem.textContent = refurbDef;
    } else if (mode !== "PO_REFURB" && cur === refurbDef) {
      firstRem.textContent = "";
    }
  }
}

function syncChopUI() {
  const imgKey = activeChopImgKey();
  const st = chopStates[docMode] || chopStates.PI;
  const slider = document.getElementById("chop-size");
  if (slider) slider.value = st.size;
  setText("chop-size-val", st.size + "px");
  const img = document.getElementById("chop-img-" + imgKey);
  if (img) {
    img.style.width = st.size + "px";
    img.style.transform = `translate(${st.x}px, ${st.y}px)`;
    img.style.display = showChop ? "block" : "none";
  }
  const ph = document.getElementById("chop-ph-" + imgKey);
  if (ph) ph.style.display = showChop ? "none" : "flex";
}

function setDocMode(mode) {
  if (lockedMode && mode !== lockedMode) return;
  docMode = mode;
  ALL_DOC_MODES.forEach(m => {
    const b = document.getElementById("btn-mode-" + m);
    if (!b) return;
    b.classList.toggle("active-gold", m === mode);
    if (lockedMode) {
      const isOther = m !== lockedMode;
      b.disabled = isOther;
      b.title = isOther ? "当前为指定单据导出模式，其他选项已置灰锁定" : "";
    } else {
      b.disabled = false;
    }
  });

  const isPI = mode === "PI";
  const isCI = mode === "CI";
  const isQT = mode === "QT";
  const isCOC = mode === "COC";
  const isPO = mode.startsWith("PO_");

  document.getElementById("curr-switcher").classList.toggle("hidden", !(isPI || isCI || isQT));
  const jpyBtn = document.getElementById("btn-jpy");
  if (jpyBtn) jpyBtn.classList.toggle("hidden", !isQT);
  const langSw = document.getElementById("qt-lang-switcher");
  if (langSw) langSw.classList.toggle("hidden", !isQT);
  if (!isQT && currentCurrency === "JPY") {
    setCurrency("KRW");
  }

  const logoCtrl = document.getElementById("logo-ctrl");
  if (logoCtrl) logoCtrl.classList.toggle("hidden", isPO);

  // CI 与 QT 使用独立表头与页脚，隐藏 PI/COC/PO 共用抬头与页脚
  const sheetEl = document.getElementById("a4-sheet");
  if (sheetEl) {
    sheetEl.classList.toggle("is-ci-mode", isCI);
    sheetEl.classList.toggle("is-qt-mode", isQT);
  }
  const sharedHdr = document.getElementById("shared-doc-header");
  if (sharedHdr) sharedHdr.classList.toggle("hidden", isCI || isQT);
  const sharedFoot = document.getElementById("shared-doc-footer");
  if (sharedFoot) sharedFoot.classList.toggle("hidden", isCI || isQT);

  // 核心要求：国内采购合同（PO）严禁显示左上角香港公司图标
  const hkLogo = document.getElementById("seller-logo-hk");
  if (hkLogo) hkLogo.classList.toggle("hidden", isPO);
  document.getElementById("hdr-hk").classList.toggle("hidden", isPO);
  document.getElementById("hdr-sz").classList.toggle("hidden", !isPO);

  // Title & Meta (PI / COC / PO)
  document.getElementById("doc-subtitle-badge").classList.toggle("hidden", !isPO);
  document.getElementById("meta-pi-ci").classList.toggle("hidden", !isPI);
  document.getElementById("meta-coc").classList.toggle("hidden", !isCOC);
  document.getElementById("meta-po").classList.toggle("hidden", !isPO);

  // Views
  document.getElementById("view-pi").classList.toggle("hidden", !isPI);
  document.getElementById("view-ci").classList.toggle("hidden", !isCI);
  document.getElementById("view-qt").classList.toggle("hidden", !isQT);
  document.getElementById("view-coc").classList.toggle("hidden", !isCOC);
  document.getElementById("view-po").classList.toggle("hidden", !isPO);

  if (isPI) {
    document.getElementById("doc-title").textContent = "PROFORMA INVOICE";
    document.getElementById("meta-date-lbl").textContent = "Date";
    document.getElementById("meta-row-validity").classList.remove("hidden");
    document.getElementById("meta-row-origin").classList.add("hidden");
    document.getElementById("footer-left").textContent = "THANK YOU FOR YOUR BUSINESS!";
  } else if (isCOC) {
    document.getElementById("doc-title").textContent = "CERTIFICATE OF CONFORMANCE";
    document.getElementById("footer-left").textContent = "HONG KONG UNICORN TECHNOLOGY LIMITED";
  } else if (isPO) {
    document.getElementById("doc-title").textContent = "电子元器件采购合同";
    renderPOVersion(mode);
    document.getElementById("footer-left").textContent = "深圳市优尼肯电子有限公司  ·  电子元器件供应链采购合同";
  }

  applyLogoSizeUI();
  syncChopUI();
  recalc();
  saveState();
}

function setQtLang(lang, autoSwitchCurrency = true) {
  const norm = (lang === "JP" || lang === "EN") ? lang : "KR";
  qtLang = norm;
  ["KR", "JP", "EN"].forEach(l => {
    const b = document.getElementById("btn-lang-" + l);
    if (b) b.classList.toggle("active", l === norm);
  });
  const t = QT_I18N[norm];
  setText("qt-brand-pill", t.pill);
  setText("qt-title-main", t.title);
  setText("qt-lbl-company", t.company);
  setText("qt-lbl-contact", t.contact);
  setText("qt-lbl-no", t.no);
  setText("qt-no-prefix", t.noPrefix);
  setText("qt-no-suffix", t.noSuffix);
  setText("qt-lbl-date", t.date);
  setText("qt-lbl-validity", t.validity);
  setText("qt-lbl-note", t.note);
  setText("qt-lbl-supplier", t.supplier);
  setText("qt-lbl-website", t.website);
  setText("qt-lbl-rep", t.rep);
  setText("qt-lbl-tel", t.tel);
  setText("qt-lbl-email", t.email);
  setText("qt-lbl-addr", t.addr);
  setText("qt-th-no", t.thNo);
  setText("qt-th-mpn", t.thMpn);
  setText("qt-th-brand", t.thBrand);
  setText("qt-th-dc", t.thDc);
  setText("qt-th-qty", t.thQty);
  setText("qt-th-unit", t.thUnit(currentCurrency));
  setText("qt-th-amount", t.thAmount(currentCurrency));
  setText("qt-th-lt", t.thLt);
  setText("qt-th-remark", t.thRemark);
  setText("qt-card-buyer-title", norm === "KR" ? "수신 / TO" : (norm === "JP" ? "宛先 / TO" : "TO / RECIPIENT"));
  setText("qt-card-supplier-title", norm === "KR" ? "공급자 / SUPPLIER" : (norm === "JP" ? "供給元 / SUPPLIER" : "SUPPLIER / FROM"));
  setText("qt-lbl-curr", norm === "KR" ? "통화" : (norm === "JP" ? "通貨" : "Currency"));
  setText("qt-sum-qty-lbl", norm === "KR" ? "총 수량 (TOTAL QTY)" : (norm === "JP" ? "合計数量 (TOTAL QTY)" : "TOTAL QTY"));
  setText("qt-sum-total-lbl", norm === "KR" ? "총 합계 (TOTAL)" : (norm === "JP" ? "合計金額 (TOTAL)" : "TOTAL AMOUNT"));
  setText("qt-sec1-title", t.sec1Title.replace(/^▌\s*/, ""));
  setText("qt-sec2-title", t.sec2Title.replace(/^▌\s*/, ""));
  setText("qt-sign-title", norm === "KR" ? "Authorized Chop · 날인" : (norm === "JP" ? "Authorized Chop · 発行者印" : "Authorized Chop"));

  const valDefaults = [QT_I18N.KR.validityDefault, QT_I18N.JP.validityDefault, QT_I18N.EN.validityDefault, ""];
  const valEl = document.getElementById("qt-validity");
  if (valEl && valDefaults.includes(valEl.textContent.trim())) {
    valEl.textContent = t.validityDefault;
  }
  const noteDefaults = [QT_I18N.KR.noteDefault, QT_I18N.JP.noteDefault, QT_I18N.EN.noteDefault, ""];
  const noteEl = document.getElementById("qt-note");
  if (noteEl && noteDefaults.includes(noteEl.textContent.trim())) {
    noteEl.textContent = t.noteDefault;
  }

  const s1 = document.getElementById("qt-sec1-body");
  if (s1) s1.innerHTML = t.sec1.map(line => `<p contenteditable="true">${escHtml(line)}</p>`).join("");
  const s2 = document.getElementById("qt-sec2-body");
  if (s2) s2.innerHTML = t.sec2.map(line => `<p contenteditable="true">${escHtml(line)}</p>`).join("");

  if (autoSwitchCurrency && !isBootstrapping && docMode === "QT") {
    const targetCurr = norm === "KR" ? "KRW" : "USD";
    if (currentCurrency !== targetCurr) {
      setCurrency(targetCurr);
      return;
    }
  }
  recalc();
}

function setCurrency(curr) {
  currentCurrency = (curr === "USD" || curr === "JPY") ? curr : "KRW";
  document.getElementById("btn-krw").classList.toggle("active", currentCurrency === "KRW");
  document.getElementById("btn-usd").classList.toggle("active", currentCurrency === "USD");
  const jpyBtn = document.getElementById("btn-jpy");
  if (jpyBtn) jpyBtn.classList.toggle("active", currentCurrency === "JPY");
  document.getElementById("meta-curr").textContent = currentCurrency;

  document.getElementById("pi-th-unit").textContent = `Unit Price (${currentCurrency})`;
  document.getElementById("pi-th-total").textContent = `Total (${currentCurrency})`;

  const ciUnitTh = document.getElementById("ci-th-unit");
  if (ciUnitTh) {
    const unitTitle = currentCurrency === "KRW" ? "Price (KRW)" : "Unit Price (USD)";
    ciUnitTh.innerHTML = `${unitTitle}<span class="ci-th-cn">单价</span>`;
  }
  const ciTotTh = document.getElementById("ci-th-total");
  if (ciTotTh) {
    ciTotTh.innerHTML = `Total (${currentCurrency})<span class="ci-th-cn">总价</span>`;
  }

  const qtT = QT_I18N[qtLang] || QT_I18N.KR;
  setText("qt-th-unit", qtT.thUnit(currentCurrency));
  setText("qt-th-amount", qtT.thAmount(currentCurrency));
  setText("qt-meta-curr", currentCurrency);

  const bp = BANK_PROFILES[currentCurrency === "USD" ? "USD" : "KRW"];
  document.getElementById("bank-tag").textContent = bp.tag;
  document.getElementById("clause-1").innerHTML = bp.clause1;
  document.getElementById("bank-table-body").innerHTML = bp.rows.map(r =>
    `<tr><td class="bk">${r[0]}</td><td class="bv ${r[2] ? "strong" : ""}" contenteditable="true">${r[1]}</td></tr>`
  ).join("");

  applyCurrencyPrices(currentCurrency);
  recalc();
  saveState();
}

function addRow() {
  const tbody = getActiveTbody();
  const tr = document.createElement("tr");
  if (docMode === "PI") {
    tr.innerHTML = `
      <td class="col-center row-idx"></td>
      <td class="part-no" contenteditable="true">PART-NUMBER</td>
      <td contenteditable="true">MAKER</td>
      <td contenteditable="true">Within 3 years</td>
      <td class="col-right cell-qty" contenteditable="true" oninput="recalc()">100</td>
      <td class="col-center" contenteditable="true">1-3 days</td>
      <td class="col-right cell-price" contenteditable="true" data-krw-val="0" data-usd-val="0" oninput="onPriceInput(this)">0</td>
      <td class="col-right part-no cell-total">0</td>
      <td class="no-print col-center"><button class="row-del" title="Remove row" onclick="removeRow(this)">×</button></td>
    `;
  } else if (docMode === "CI") {
    tr.innerHTML = `
      <td class="col-center row-idx"></td>
      <td class="col-center" contenteditable="true">集成电路/IC</td>
      <td class="part-no" contenteditable="true">PART-NUMBER</td>
      <td class="col-center" contenteditable="true">8542399000</td>
      <td class="col-right cell-qty" contenteditable="true" oninput="recalc()">100</td>
      <td class="col-right cell-price" contenteditable="true" data-krw-val="0" data-usd-val="0" oninput="onPriceInput(this)">0</td>
      <td class="col-right part-no cell-total-wrap"><span class="cell-total">0</span><button class="row-del no-print" title="Remove row" onclick="removeRow(this)" style="margin-left:4px;">×</button></td>
    `;
  } else if (docMode === "QT") {
    tr.innerHTML = `
      <td class="col-center row-idx"></td>
      <td class="part-no" contenteditable="true">PART-NUMBER</td>
      <td class="col-center" contenteditable="true">MAKER</td>
      <td class="col-center" contenteditable="true">26+</td>
      <td class="col-right cell-qty" contenteditable="true" oninput="recalc()">100</td>
      <td class="col-right cell-price" contenteditable="true" data-krw-val="0" data-usd-val="0" data-jpy-val="0" oninput="onPriceInput(this)">0</td>
      <td class="col-right part-no cell-total">0</td>
      <td class="col-center" contenteditable="true">1-3 days</td>
      <td class="qt-remark-cell"><div class="qt-remark-inner"><span contenteditable="true"></span><button class="row-del no-print" title="Remove row" onclick="removeRow(this)">×</button></div></td>
    `;
  } else if (docMode === "COC") {
    tr.innerHTML = `
      <td class="col-center row-idx"></td>
      <td class="part-no" contenteditable="true">PART-NUMBER</td>
      <td contenteditable="true">Electronic Component</td>
      <td contenteditable="true">MAKER</td>
      <td class="col-right" contenteditable="true">100</td>
      <td class="col-center" contenteditable="true">-</td>
      <td class="col-center" contenteditable="true">25+</td>
      <td class="no-print col-center"><button class="row-del" title="Remove row" onclick="removeRow(this)">×</button></td>
    `;
  } else {
    tr.innerHTML = `
      <td class="part-no" contenteditable="true">PART-NUMBER</td>
      <td contenteditable="true">品牌</td>
      <td class="col-center" contenteditable="true">25+</td>
      <td class="col-right cell-qty" contenteditable="true" oninput="recalc()">1,000</td>
      <td class="col-center" contenteditable="true">1-3 工作日</td>
      <td class="col-right cell-price" contenteditable="true" oninput="recalc()">0</td>
      <td class="col-right part-no cell-total">0.00</td>
      <td class="po-remark-cell" contenteditable="true"></td>
      <td class="no-print col-center"><button class="row-del" title="删除行" onclick="removeRow(this)">×</button></td>
    `;
  }
  tbody.appendChild(tr);
  recalc();
}

function removeRow(btn) {
  const tbody = getActiveTbody();
  if (tbody.querySelectorAll("tr").length <= 1) return;
  btn.closest("tr").remove();
  recalc();
}

function getCocCheckboxes() {
  return Array.from(document.querySelectorAll("#view-coc .coc-check-item input[type='checkbox']"));
}

function buildPrefsPayload() {
  const savedChops = {};
  ALL_DOC_MODES.forEach(m => {
    savedChops[m] = { size: chopStates[m].size, x: chopStates[m].x, y: chopStates[m].y };
  });
  return {
    docMode,
    currentCurrency,
    showChop,
    logoWidth,
    chopStates: savedChops,
    cocChecksVersion: COC_CHECKS_VERSION,
    cocChecks: getCocCheckboxes().map(cb => cb.checked)
  };
}

function saveState(syncServer = true) {
  if (isBootstrapping) return;
  const payload = buildPrefsPayload();
  try {
    localStorage.setItem(STATE_KEY, JSON.stringify(payload));
  } catch (e) {}

  if (syncServer && typeof fetch === "function" && location.protocol.startsWith("http")) {
    clearTimeout(_serverSaveTimer);
    _serverSaveTimer = setTimeout(() => {
      fetch("/api/doc-studio/prefs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          showChop: payload.showChop,
          logoWidth: payload.logoWidth,
          chopStates: payload.chopStates,
          cocChecksVersion: payload.cocChecksVersion,
          cocChecks: payload.cocChecks
        })
      }).catch(() => {});
    }, 300);
  }
}

function applyLogoSizeUI() {
  const logo = document.getElementById("seller-logo-hk");
  const ciLogo = document.getElementById("ci-brand-logo");
  const qtLogo = document.getElementById("qt-brand-logo");
  const slider = document.getElementById("logo-size");
  const lbl = document.getElementById("logo-size-val");
  if (typeof logoWidth === "number" && logoWidth >= 120) {
    if (logo) logo.style.width = logoWidth + "px";
    if (ciLogo) ciLogo.style.width = logoWidth + "px";
    if (qtLogo) qtLogo.style.width = logoWidth + "px";
    if (slider) slider.value = logoWidth;
    if (lbl) lbl.textContent = logoWidth + "px";
  } else {
    if (ciLogo) ciLogo.style.width = "248px";
    if (qtLogo) qtLogo.style.width = "220px";
    syncLogoWidth();
    const activeLogo = docMode === "CI" ? ciLogo : (docMode === "QT" ? qtLogo : logo);
    const curW = activeLogo ? Math.round(parseFloat(activeLogo.style.width) || activeLogo.getBoundingClientRect().width || 248) : 248;
    if (slider && curW >= 120 && curW <= 380) slider.value = curW;
    if (lbl) lbl.textContent = "自动";
  }
}

function updateLogoSize(val) {
  const w = parseInt(val, 10);
  if (!isNaN(w) && w >= 120 && w <= 380) {
    logoWidth = w;
    applyLogoSizeUI();
    saveState(true);
  }
}

function resetLogoSize() {
  logoWidth = null;
  applyLogoSizeUI();
  saveState(true);
}

function loadState() {
  try {
    const raw = localStorage.getItem(STATE_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch (e) {
    return null;
  }
}

function toggleChop() {
  showChop = !showChop;
  document.getElementById("btn-chop").textContent = showChop ? "Chop: ON" : "Chop: OFF";
  syncChopUI();
  saveState();
}

function updateChopSize(val) {
  const st = chopStates[docMode];
  if (!st) return;
  st.size = parseInt(val, 10) || st.defSize;
  syncChopUI();
  saveState();
}

function resetChopPos() {
  const st = chopStates[docMode];
  if (!st) return;
  st.x = 0;
  st.y = 0;
  st.size = st.defSize;
  syncChopUI();
  saveState();
}

function hydrateFromPayload(p) {
  if (!p || p.source === "blank") return;

  if (p.krw_per_usd && Number(p.krw_per_usd) > 100) {
    krwPerUsd = Number(p.krw_per_usd);
    const fxInput = document.getElementById("fx-rate-input");
    if (fxInput) fxInput.value = krwPerUsd;
  }

  // Meta fields
  if (p.doc_no) {
    setText("pi-no", p.doc_no);
    setText("ci-no", p.doc_no);
    setText("coc-inv-no", p.doc_no);
    setText("po-no", p.doc_no);
  }
  if (p.coc_no) setText("coc-no", p.coc_no);
  if (p.qt_no) setText("qt-no", p.qt_no);
  if (p.date) {
    setText("pi-date", p.date);
    setText("ci-date", p.date);
    setText("qt-date", p.date);
    setText("coc-date", p.date);
    setText("coc-sig-date", "Date: " + p.date);
    setText("po-date", p.date);
  }
  if (p.customer_po_no) setText("coc-po-no", p.customer_po_no);

  // Buyer block (PI / CI / QT / COC)
  if (p.buyer) {
    const b = p.buyer;
    setText("pi-buyer-company", b.company);
    setText("pi-buyer-contact", b.contact || "-");
    setText("pi-buyer-email", b.email || "-");
    setText("pi-buyer-phone", b.phone || "-");
    setText("pi-buyer-addr", b.address || "-");

    setText("ci-buyer-company", b.company);
    setText("ci-buyer-contact", b.contact || "-");
    setText("ci-buyer-country", b.country || "Republic of Korea");
    setText("ci-buyer-phone", b.phone || "-");
    setText("ci-buyer-addr", b.address || "-");

    setText("qt-buyer-company", b.company);
    // 客户表公司全名（与英文名不同时展示在第二行，方便韩/日/中本地全称与英文名同时呈现）
    const fullName = (b.cli_full_name || "").trim();
    setText("qt-buyer-full-name", fullName && fullName !== (b.company || "").trim() ? fullName : "");
    // 报价单 담당자 仅取所选报价订单中绑定的客户专属简称，没有则留空
    setText("qt-buyer-contact", (p.qt_contact_short || "").trim());

    setText("coc-customer", b.company);
  }

  // Shipping fee (sync both PI & CI shipping fee cells)
  ["shipping-fee", "ci-shipping-fee"].forEach(sid => {
    const shipEl = document.getElementById(sid);
    if (shipEl) {
      shipEl.dataset.krwVal = String(Number(p.shipping_fee_krw || 0));
      shipEl.dataset.usdVal = String(Number(p.shipping_fee_usd || 0));
      shipEl.textContent = String(Math.round(Number(p.shipping_fee_krw || 0)));
    }
  });

  // PI / CI / COC items
  if (Array.isArray(p.items) && p.items.length > 0) {
    const piBody = document.getElementById("pi-items-body");
    const ciBody = document.getElementById("ci-items-body");
    const qtBody = document.getElementById("qt-items-body");
    const cocBody = document.getElementById("coc-items-body");

    piBody.innerHTML = p.items.map((it, idx) => `
      <tr>
        <td class="col-center row-idx">${idx + 1}</td>
        <td class="part-no" contenteditable="true">${escHtml(it.part_no)}</td>
        <td contenteditable="true">${escHtml(it.manufacturer)}</td>
        <td contenteditable="true">${escHtml(it.dc || "Within 3 years")}</td>
        <td class="col-right cell-qty" contenteditable="true" oninput="recalc()">${Number(it.qty || 0).toLocaleString("en-US")}</td>
        <td class="col-center" contenteditable="true">${escHtml(it.lead_time || "1-3 days")}</td>
        <td class="col-right cell-price" contenteditable="true" data-krw-val="${Number(it.price_krw || 0)}" data-usd-val="${Number(it.price_usd || 0)}" oninput="onPriceInput(this)">${Math.round(Number(it.price_krw || 0)).toLocaleString("en-US")}</td>
        <td class="col-right part-no cell-total">0</td>
        <td class="no-print col-center"><button class="row-del" title="Remove row" onclick="removeRow(this)">×</button></td>
      </tr>
    `).join("");

    ciBody.innerHTML = p.items.map((it, idx) => `
      <tr>
        <td class="col-center row-idx">${idx + 1}</td>
        <td class="col-center" contenteditable="true">${escHtml((it.description && it.description !== "Integrated Circuit (IC)") ? it.description : "集成电路/IC")}</td>
        <td class="part-no" contenteditable="true">${escHtml(it.part_no)}</td>
        <td class="col-center" contenteditable="true">${escHtml(it.hs_code || "8542399000")}</td>
        <td class="col-right cell-qty" contenteditable="true" oninput="recalc()">${Number(it.qty || 0).toLocaleString("en-US")}</td>
        <td class="col-right cell-price" contenteditable="true" data-krw-val="${Number(it.price_krw || 0)}" data-usd-val="${Number(it.price_usd || 0)}" oninput="onPriceInput(this)">${Math.round(Number(it.price_krw || 0)).toLocaleString("en-US")}</td>
        <td class="col-right part-no cell-total-wrap"><span class="cell-total">0</span><button class="row-del no-print" title="Remove row" onclick="removeRow(this)" style="margin-left:4px;">×</button></td>
      </tr>
    `).join("");

    cocBody.innerHTML = p.items.map((it, idx) => `
      <tr>
        <td class="col-center row-idx">${idx + 1}</td>
        <td class="part-no" contenteditable="true">${escHtml(it.part_no)}</td>
        <td contenteditable="true">${escHtml(it.description || "Integrated Circuit (IC)")}</td>
        <td contenteditable="true">${escHtml(it.manufacturer)}</td>
        <td class="col-right" contenteditable="true">${Number(it.qty || 0).toLocaleString("en-US")}</td>
        <td class="col-center" contenteditable="true">${escHtml(it.lot_no || "-")}</td>
        <td class="col-center" contenteditable="true">${escHtml(it.dc || "25+")}</td>
        <td class="no-print col-center"><button class="row-del" title="Remove row" onclick="removeRow(this)">×</button></td>
      </tr>
    `).join("");

    if (qtBody) {
      qtBody.innerHTML = p.items.map((it, idx) => `
        <tr>
          <td class="col-center row-idx">${idx + 1}</td>
          <td class="part-no" contenteditable="true">${escHtml(it.part_no)}</td>
          <td class="col-center" contenteditable="true">${escHtml(it.manufacturer)}</td>
          <td class="col-center" contenteditable="true">${escHtml(it.dc || "26+")}</td>
          <td class="col-right cell-qty" contenteditable="true" oninput="recalc()">${Number(it.qty || 0).toLocaleString("en-US")}</td>
          <td class="col-right cell-price" contenteditable="true" data-krw-val="${Number(it.price_krw || 0)}" data-usd-val="${Number(it.price_usd || 0)}" data-jpy-val="${Number(it.price_jpy || 0)}" oninput="onPriceInput(this)">${fmtUnitPrice(Number(it.price_krw || 0), "KRW", false, true)}</td>
          <td class="col-right part-no cell-total">0</td>
          <td class="col-center" contenteditable="true">${escHtml(it.lead_time || "1-3 days")}</td>
          <td class="qt-remark-cell"><div class="qt-remark-inner"><span contenteditable="true">${escHtml(it.remark || "")}</span><button class="row-del no-print" title="Remove row" onclick="removeRow(this)">×</button></div></td>
        </tr>
      `).join("");
    }
  }

  // Domestic PO Vendor & Items
  if (p.vendor) {
    const v = p.vendor;
    setText("po-vendor-company", v.vendor_name);
    setText("po-vendor-credit", v.credit_code);
    setText("po-vendor-contact-summary", v.contact_summary);

    setText("po-sig-vendor-company", v.vendor_name);
    setText("po-sig-vendor-credit", v.credit_code);
    setText("po-sig-vendor-addr", v.address || "\u00A0");
    setText("po-sig-vendor-qq", v.qq || "\u00A0");
    setText("po-sig-vendor-phone", v.phone_wechat || "\u00A0");
    setText("po-sig-vendor-contact", v.contact_name || "\u00A0");
  }

  if (Array.isArray(p.po_items) && p.po_items.length > 0) {
    const poBody = document.getElementById("po-items-body");
    poBody.innerHTML = p.po_items.map((it) => `
      <tr>
        <td class="part-no" contenteditable="true">${escHtml(it.part_no)}</td>
        <td contenteditable="true">${escHtml(it.brand)}</td>
        <td class="col-center" contenteditable="true">${escHtml(it.dc || "25+")}</td>
        <td class="col-right cell-qty" contenteditable="true" oninput="recalc()">${Number(it.qty || 0).toLocaleString("en-US")}</td>
        <td class="col-center" contenteditable="true">${escHtml(it.lead_time || "1-3 工作日")}</td>
        <td class="col-right cell-price" contenteditable="true" oninput="recalc()">${Number(it.unit_price || 0)}</td>
        <td class="col-right part-no cell-total">0.00</td>
        <td class="po-remark-cell" contenteditable="true">${escHtml(it.remark || "")}</td>
        <td class="no-print col-center"><button class="row-del" title="删除行" onclick="removeRow(this)">×</button></td>
      </tr>
    `).join("");
  }

  // ERP Source badge & attach checkbox
  const badge = document.getElementById("erp-source-badge");
  if (badge) {
    const labels = { offer: "报价汇总", order_manager: "客户订单", buy: "采购合同" };
    const cnt = (p.source === "buy" ? (p.po_items || []).length : (p.items || []).length);
    badge.textContent = `${labels[p.source] || "ERP"} · ${cnt} 项`;
    badge.classList.remove("hidden");
  }
  const attachWrap = document.getElementById("attach-order-wrap");
  if (attachWrap && Array.isArray(p.manager_ids) && p.manager_ids.length > 0) {
    attachWrap.classList.remove("hidden");
  }
  const resetBtn = document.getElementById("btn-reset-erp");
  if (resetBtn) resetBtn.classList.remove("hidden");

  // 发货通知协同模式：先预览修改 CI，再确认生成 PDF 并挂入韩语发货草稿附件
  if (p.ship_notice === "krw" && Array.isArray(p.manager_ids) && p.manager_ids.length > 0) {
    const shipBtn = document.getElementById("btn-confirm-ship-draft");
    const expBtn = document.getElementById("btn-export-pdf");
    if (shipBtn) shipBtn.classList.remove("hidden");
    if (expBtn) expBtn.classList.remove("btn-primary");
    const extraWarn = (Array.isArray(p.warnings) && p.warnings.length > 0) ? ("；" + p.warnings.join("；")) : "";
    showNotice("warn", `<strong>发货通知 CI 预览模式：</strong>请先核对或修改下方 CI 内容，确认无误后点击右上角蓝色按钮 <strong>「确认 CI 并生成发货草稿」</strong> 导出 PDF 并自动添加到草稿附件${escHtml(extraWarn)}。`);
    return;
  }

  // Warnings
  if (Array.isArray(p.warnings) && p.warnings.length > 0) {
    showNotice("warn", p.warnings.join("；"));
  }
}

function showNotice(type, htmlMsg, actionsHtml) {
  const wrap = document.getElementById("studio-banner-wrap");
  if (!wrap) return;
  const div = document.createElement("div");
  div.className = `studio-notice ${type}`;
  div.innerHTML = `
    <div style="flex:1;word-break:break-all;">${htmlMsg}</div>
    <div class="studio-notice-actions">
      ${actionsHtml || ""}
      <button type="button" class="btn" style="padding:2px 7px;" onclick="this.closest('.studio-notice').remove()">关闭</button>
    </div>
  `;
  wrap.innerHTML = "";
  wrap.appendChild(div);
}

function getCurrentDocMetaForExport() {
  let docNo = "";
  let dateStr = "";
  let entityName = (INITIAL_PAYLOAD && INITIAL_PAYLOAD.entity_name) || "";

  if (docMode === "COC") {
    docNo = (document.getElementById("coc-no")?.textContent || document.getElementById("coc-inv-no")?.textContent || "").trim().replace(/^#+/, "").toUpperCase();
    dateStr = (document.getElementById("coc-date")?.textContent || "").trim();
    if (!entityName || entityName === "Unicorn_Doc") {
      entityName = (document.getElementById("coc-customer")?.textContent || "").trim();
    }
  } else if (docMode.startsWith("PO_")) {
    docNo = (document.getElementById("po-no")?.textContent || "").trim();
    dateStr = (document.getElementById("po-date")?.textContent || "").trim();
    const vName = (document.getElementById("po-vendor-company")?.textContent || "").trim();
    if (vName && !vName.startsWith("（请填写")) entityName = vName;
  } else if (docMode === "CI") {
    docNo = (document.getElementById("ci-no")?.textContent || "").trim().toUpperCase();
    dateStr = (document.getElementById("ci-date")?.textContent || "").trim();
    if (!entityName || entityName === "Unicorn_Doc") {
      entityName = (document.getElementById("ci-buyer-company")?.textContent || "").trim();
    }
  } else if (docMode === "QT") {
    docNo = (document.getElementById("qt-no")?.textContent || "").trim().toUpperCase();
    dateStr = (document.getElementById("qt-date")?.textContent || "").trim();
    if (!entityName || entityName === "Unicorn_Doc") {
      entityName = (document.getElementById("qt-buyer-company")?.textContent || "").trim();
    }
  } else {
    docNo = (document.getElementById("pi-no")?.textContent || "").trim().toUpperCase();
    dateStr = (document.getElementById("pi-date")?.textContent || "").trim();
    if (!entityName || entityName === "Unicorn_Doc") {
      entityName = (document.getElementById("pi-buyer-company")?.textContent || "").trim();
    }
  }
  return { docNo, dateStr, entityName: entityName || "Unicorn", currency: currentCurrency };
}

function serializeCurrentDocumentHtml() {
  // 先把 checkbox 实时选中状态同步到 DOM attribute，避免 innerHTML 丢失勾选状态
  document.querySelectorAll('input[type="checkbox"]').forEach(cb => {
    if (cb.checked) cb.setAttribute("checked", "checked");
    else cb.removeAttribute("checked");
  });

  const cloneDoc = document.documentElement.cloneNode(true);
  // 移除脚本与屏幕专属工具栏/提示条
  cloneDoc.querySelectorAll("script, .no-print").forEach(el => el.remove());
  cloneDoc.querySelectorAll("[contenteditable]").forEach(el => el.removeAttribute("contenteditable"));
  return "<!DOCTYPE html>\n" + cloneDoc.outerHTML;
}

function _isEmptyDocVal(v) {
  const s = String(v || "").trim();
  return !s || s === "-" || s === "—" || s === "CUSTOMER NAME";
}

function getBuyerMissingFieldsForExport() {
  if (docMode !== "PI" && docMode !== "CI") return [];
  const p = INITIAL_PAYLOAD || {};
  const b = p.buyer || {};
  const missing = [];

  const hasClient = !!(b.cli_id || (p.source && p.source !== "blank"));
  if (hasClient && !b.has_pi_recipient) {
    missing.push("当前公司未标记 PI 收件人（客户联系人表中无有效 PI 标记）");
  }

  const phoneId = docMode === "CI" ? "ci-buyer-phone" : "pi-buyer-phone";
  const addrId = docMode === "CI" ? "ci-buyer-addr" : "pi-buyer-addr";
  const compId = docMode === "CI" ? "ci-buyer-company" : "pi-buyer-company";

  const phoneDom = document.getElementById(phoneId)?.textContent || "";
  const phoneVal = _isEmptyDocVal(phoneDom) ? (b.phone || "") : phoneDom;
  if (_isEmptyDocVal(phoneVal)) {
    missing.push("电话为空");
  }

  const emailDom = document.getElementById("pi-buyer-email")?.textContent || "";
  const emailVal = docMode === "PI"
    ? (_isEmptyDocVal(emailDom) ? "" : emailDom)
    : (b.email || emailDom);
  if (_isEmptyDocVal(emailVal)) {
    missing.push("邮件为空");
  }

  const addrDom = document.getElementById(addrId)?.textContent || "";
  const addrVal = _isEmptyDocVal(addrDom) ? (b.address || "") : addrDom;
  if (_isEmptyDocVal(addrVal)) {
    missing.push("地址为空");
  }

  const compDom = String(document.getElementById(compId)?.textContent || "").trim();
  const rawNameEn = String(b.cli_name_en || "").trim();
  const compFallback = String(b.company || "").trim();
  const userEditedCompany = !!compDom && compDom !== compFallback && !_isEmptyDocVal(compDom);
  if (!rawNameEn && !userEditedCompany) {
    missing.push("公司英文名为空（uni_cli.cli_name_en 未填写）");
  }

  return missing;
}

function confirmBuyerInfoBeforeGenerate(actionLabel) {
  const missing = getBuyerMissingFieldsForExport();
  if (!missing.length) return Promise.resolve(true);

  const modal = document.getElementById("buyer-check-modal");
  const desc = document.getElementById("buyer-check-modal-desc");
  const list = document.getElementById("buyer-check-missing-list");
  const cancelBtn = document.getElementById("buyer-check-cancel-btn");
  const confirmBtn = document.getElementById("buyer-check-confirm-btn");

  if (!modal || !list || !cancelBtn || !confirmBtn) {
    return Promise.resolve(
      window.confirm(`当前客户资料存在以下缺失项，是否仍继续${actionLabel || "生成"}？\n\n- ${missing.join("\n- ")}`)
    );
  }

  const compName = (INITIAL_PAYLOAD?.buyer?.cli_name || INITIAL_PAYLOAD?.buyer?.company || "当前客户");
  if (desc) {
    desc.textContent = `「${compName}」在生成 ${docMode} 时检测到以下信息缺失：`;
  }
  list.innerHTML = missing.map(m => `<li>${escHtml(m)}</li>`).join("");
  modal.style.display = "flex";

  return new Promise(resolve => {
    const cleanup = (ok) => {
      modal.style.display = "none";
      cancelBtn.onclick = null;
      confirmBtn.onclick = null;
      modal.onclick = null;
      resolve(ok);
    };
    cancelBtn.onclick = () => cleanup(false);
    confirmBtn.onclick = () => cleanup(true);
    modal.onclick = (e) => { if (e.target === modal) cleanup(false); };
  });
}

async function exportPdfToServer() {
  const okToProceed = await confirmBuyerInfoBeforeGenerate(`生成 ${docMode}`);
  if (!okToProceed) return;

  const btn = document.getElementById("btn-export-pdf");
  const origText = btn.textContent;
  btn.disabled = true;
  btn.textContent = "正在生成 PDF...";

  try {
    const meta = getCurrentDocMetaForExport();
    const attachChk = document.getElementById("chk-attach-order");
    const attachToOrder = !!(attachChk && attachChk.checked && Array.isArray(INITIAL_PAYLOAD.manager_ids) && INITIAL_PAYLOAD.manager_ids.length > 0);
    const htmlSnapshot = serializeCurrentDocumentHtml();

    const res = await fetch("/api/doc-studio/export-pdf", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        html: htmlSnapshot,
        doc_mode: docMode,
        entity_name: meta.entityName,
        doc_no: meta.docNo,
        date: meta.dateStr,
        currency: meta.currency,
        qt_lang: qtLang,
        attach_to_order: attachToOrder,
        manager_ids: INITIAL_PAYLOAD.manager_ids || []
      })
    });
    const data = await res.json();
    if (!data.success) {
      showNotice("err", `PDF 导出失败：${escHtml(data.message || "未知错误")}`);
      return;
    }

    lastExportedPdfPath = data.pdf_path || "";
    if (data.doc_no) {
      if (docMode.startsWith("PO_")) {
        setText("po-no", data.doc_no);
      } else if (docMode === "COC") {
        setText("coc-no", data.doc_no);
      } else if (docMode === "CI") {
        setText("ci-no", data.doc_no);
      } else if (docMode === "QT") {
        setText("qt-no", data.doc_no);
      } else {
        setText("pi-no", data.doc_no);
      }
    }
    const kb = Math.max(1, Math.round((data.size_bytes || 0) / 1024));
    const attachMsg = data.attached_count > 0 ? ` · 已自动挂载为 ${data.attached_count} 个客户订单附件` : "";
    const actionsHtml = `
      <a class="btn btn-primary" style="text-decoration:none;padding:3px 9px;" href="${escHtml(data.download_url)}">下载 PDF</a>
      <button type="button" class="btn" style="padding:3px 9px;" onclick="openArchivedFolder()">打开文件夹</button>
    `;
    showNotice("ok", `<strong>已导出并归档（${kb} KB）${attachMsg}：</strong> ${escHtml(data.pdf_path)}`, actionsHtml);
  } catch (e) {
    showNotice("err", `请求异常：${escHtml(e.message || e)}`);
  } finally {
    btn.disabled = false;
    btn.textContent = origText;
  }
}

async function confirmCiAndCreateShippingDraft() {
  const okToProceed = await confirmBuyerInfoBeforeGenerate("生成 CI 与发货草稿");
  if (!okToProceed) return;

  const btn = document.getElementById("btn-confirm-ship-draft");
  if (!btn) return;
  const origText = btn.textContent;
  btn.disabled = true;
  btn.textContent = "正在生成 CI 与发货草稿...";

  try {
    const meta = getCurrentDocMetaForExport();
    const attachChk = document.getElementById("chk-attach-order");
    const attachToOrder = !!(attachChk && attachChk.checked && Array.isArray(INITIAL_PAYLOAD.manager_ids) && INITIAL_PAYLOAD.manager_ids.length > 0);
    const htmlSnapshot = serializeCurrentDocumentHtml();

    const res = await fetch("/api/order_manager/create-shipping-draft-krw", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        manager_ids: INITIAL_PAYLOAD.manager_ids || [],
        html: htmlSnapshot,
        entity_name: meta.entityName,
        doc_no: meta.docNo,
        date: meta.dateStr,
        currency: meta.currency,
        attach_to_order: attachToOrder
      })
    });
    const data = await res.json();
    if (!data.success) {
      showNotice("err", `生成发货草稿失败：${escHtml(data.message || "未知错误")}`);
      return;
    }

    lastExportedPdfPath = data.pdf_path || data.ci_pdf_path || "";
    if (data.doc_no) {
      setText("ci-no", data.doc_no);
      setText("pi-no", data.doc_no);
    }
    const kb = Math.max(1, Math.round((data.size_bytes || 0) / 1024));
    const attNames = (Array.isArray(data.attachments) ? data.attachments : []).map(a => a.filename).filter(Boolean);
    const attachOrdMsg = data.attached_order_count > 0 ? ` · 已同步存为 ${data.attached_order_count} 个订单附件` : "";
    const warnMsg = (Array.isArray(data.warnings) && data.warnings.length)
      ? `<div style="margin-top:4px;color:#92400E;">提示：${escHtml(data.warnings.join("；"))}</div>`
      : "";
    const mailUrl = data.mail_url || `/mail?draft_id=${data.draft_id}`;
    const actionsHtml = `
      <a class="btn" style="background:#1E3FE8;border-color:#1E3FE8;color:#FFFFFF;text-decoration:none;padding:3px 10px;" href="${escHtml(mailUrl)}" target="_blank">前往草稿箱查看</a>
      ${data.download_url ? `<a class="btn" style="text-decoration:none;padding:3px 9px;" href="${escHtml(data.download_url)}">下载 CI PDF</a>` : ""}
      ${lastExportedPdfPath ? `<button type="button" class="btn" style="padding:3px 9px;" onclick="openArchivedFolder()">打开文件夹</button>` : ""}
    `;
    showNotice(
      "ok",
      `<strong>✅ 已生成韩语发货通知草稿并挂载最终版 CI PDF（${kb} KB）${attachOrdMsg}</strong><br>收件人：${escHtml(data.to_addr || "（待补充）")} ｜ 抄送：${escHtml(data.cc_addr || "（无）")} ｜ 附件：${escHtml(attNames.join("、") || "无")}${warnMsg}`,
      actionsHtml
    );
  } catch (e) {
    showNotice("err", `请求异常：${escHtml(e.message || e)}`);
  } finally {
    btn.disabled = false;
    btn.textContent = origText;
  }
}

async function openArchivedFolder() {
  if (!lastExportedPdfPath) return;
  try {
    await fetch("/api/doc-studio/open-folder", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path: lastExportedPdfPath })
    });
  } catch (e) {}
}

function resetToErpData() {
  if (!confirm("确定重置当前页面修改并重新载入 ERP 原始数据吗？")) return;
  window.location.reload();
}

function syncLogoWidth() {
  if (typeof logoWidth === "number" && logoWidth >= 120) return;
  const logo = document.getElementById("seller-logo-hk");
  const hdrHk = document.getElementById("hdr-hk");
  const nameEl = hdrHk && hdrHk.querySelector(".seller-name");
  if (!logo || !nameEl) return;
  const wasHidden = hdrHk.classList.contains("hidden");
  if (wasHidden) {
    hdrHk.style.visibility = "hidden";
    hdrHk.style.position = "absolute";
    hdrHk.classList.remove("hidden");
  }
  const range = document.createRange();
  range.selectNodeContents(nameEl);
  const rect = range.getBoundingClientRect();
  if (wasHidden) {
    hdrHk.classList.add("hidden");
    hdrHk.style.visibility = "";
    hdrHk.style.position = "";
  }
  if (rect && rect.width > 120) {
    logo.style.width = Math.round(rect.width) + "px";
  }
}

// 印章自由拖拽定位（独立记忆每种单据类型的坐标与大小）
["pici", "ci", "qt", "coc", "po"].forEach(imgKey => {
  const img = document.getElementById("chop-img-" + imgKey);
  if (!img) return;
  let dragging = false, startX = 0, startY = 0, baseX = 0, baseY = 0, dragMode = null;
  img.addEventListener("mousedown", (e) => {
    dragMode = docMode;
    const st = chopStates[dragMode];
    if (!st) return;
    dragging = true; startX = e.clientX; startY = e.clientY;
    baseX = st.x; baseY = st.y; e.preventDefault();
  });
  window.addEventListener("mousemove", (e) => {
    if (!dragging || !dragMode) return;
    const st = chopStates[dragMode];
    st.x = baseX + (e.clientX - startX);
    st.y = baseY + (e.clientY - startY);
    img.style.transform = `translate(${st.x}px, ${st.y}px)`;
  });
  window.addEventListener("mouseup", () => {
    if (dragging) {
      dragging = false;
      dragMode = null;
      saveState();
    }
  });
});

getCocCheckboxes().forEach(cb => cb.addEventListener("change", saveState));

// 初始化启动流程
(function bootstrapStudio() {
  const HASH_MAP = {
    "#pi": "PI",
    "#ci": "CI",
    "#coc": "COC",
    "#qt": "QT",
    "#po-strict": "PO_STRICT",
    "#po-standard": "PO_STANDARD",
    "#po-refurb": "PO_REFURB"
  };
  const VALID_MODES = new Set(ALL_DOC_MODES);
  const localSaved = loadState() || {};
  const serverPrefs = (INITIAL_PAYLOAD && typeof INITIAL_PAYLOAD.prefs === "object" && INITIAL_PAYLOAD.prefs) ? INITIAL_PAYLOAD.prefs : {};
  // 服务端持久化偏好优先，兜底兼容本地 localStorage
  const saved = { ...localSaved, ...serverPrefs };
  const hasErpData = INITIAL_PAYLOAD && INITIAL_PAYLOAD.source && INITIAL_PAYLOAD.source !== "blank";

  if (saved) {
    if (typeof saved.showChop === "boolean") showChop = saved.showChop;
    if (typeof saved.logoWidth === "number" && saved.logoWidth >= 120 && saved.logoWidth <= 380) {
      logoWidth = saved.logoWidth;
    } else if (serverPrefs.logoWidth === null) {
      logoWidth = null;
    }
    if (saved.chopStates) {
      const legacyMap = { PI: "pici", CI: "pici", COC: "coc", PO_STRICT: "po", PO_STANDARD: "po", PO_REFURB: "po" };
      ALL_DOC_MODES.forEach(m => {
        const src = saved.chopStates[m] || saved.chopStates[legacyMap[m]];
        if (src) {
          if (typeof src.size === "number") chopStates[m].size = src.size;
          if (typeof src.x === "number") chopStates[m].x = src.x;
          if (typeof src.y === "number") chopStates[m].y = src.y;
        }
      });
    }
    if (saved.cocChecksVersion === COC_CHECKS_VERSION && Array.isArray(saved.cocChecks)) {
      getCocCheckboxes().forEach((cb, i) => {
        if (typeof saved.cocChecks[i] === "boolean") cb.checked = saved.cocChecks[i];
      });
    }
  }

  document.getElementById("btn-chop").textContent = showChop ? "Chop: ON" : "Chop: OFF";

  // 1) 注入 ERP 业务数据（如有）
  hydrateFromPayload(INITIAL_PAYLOAD);

  initCurrencyPriceValues();

  // 2) 确定初始币种、语言与单据模式（来自 ERP 指定单据导出时锁定模板，其余模式选项置灰）
  const hashMode = HASH_MAP[window.location.hash.toLowerCase()];
  let initLang = (INITIAL_PAYLOAD && ["KR", "JP", "EN"].includes(INITIAL_PAYLOAD.qt_lang)) ? INITIAL_PAYLOAD.qt_lang : "KR";
  let initCurr = "KRW";
  if (hasErpData && ["KRW", "USD", "JPY"].includes(INITIAL_PAYLOAD.currency)) {
    initCurr = INITIAL_PAYLOAD.currency;
  } else if (INITIAL_PAYLOAD && INITIAL_PAYLOAD.mode === "QT" && ["KRW", "USD", "JPY"].includes(INITIAL_PAYLOAD.currency)) {
    initCurr = INITIAL_PAYLOAD.currency;
  } else if (localSaved && (localSaved.currentCurrency === "KRW" || localSaved.currentCurrency === "USD")) {
    initCurr = localSaved.currentCurrency;
  }

  let initMode = "PI";
  if (hasErpData && INITIAL_PAYLOAD && VALID_MODES.has(INITIAL_PAYLOAD.mode)) {
    initMode = INITIAL_PAYLOAD.mode;
    lockedMode = initMode;
  } else if (hashMode) {
    initMode = hashMode;
  } else if (INITIAL_PAYLOAD && VALID_MODES.has(INITIAL_PAYLOAD.mode)) {
    initMode = INITIAL_PAYLOAD.mode;
  } else if (localSaved && VALID_MODES.has(localSaved.docMode)) {
    initMode = localSaved.docMode;
  }

  const hkNameEl = document.querySelector("#hdr-hk .seller-name");
  if (hkNameEl) hkNameEl.addEventListener("input", syncLogoWidth);

  setQtLang(initLang, false);
  setCurrency(initCurr);
  setDocMode(initMode);
  applyLogoSizeUI();
  if (document.fonts && document.fonts.ready) {
    document.fonts.ready.then(applyLogoSizeUI);
  }
  isBootstrapping = false;
  saveState(false);
  window.__STUDIO_READY__ = true;
})();
