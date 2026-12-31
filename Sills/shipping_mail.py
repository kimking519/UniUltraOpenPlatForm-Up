"""
客户订单「通知发货」邮件草稿生成服务：
- 组装韩语（KRW）精美 HTML 发货通知邮件与纯文本回退正文
- 仅保存至草稿箱（is_draft = 1），严禁直接自动发送
- 收件人：所选订单包含的所有客户联系人邮件（若所选订单均未绑定联系人邮件，自动回退 PI 收件人邮箱 / 客户表邮箱）
- 抄送：留空（不自动添加其他人）；草稿不自动发送、不追加签名
"""

from __future__ import annotations

import html
import json
import os
import re
import shutil
from datetime import datetime
from typing import Any, Optional

from Sills.base import get_db_connection

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DRAFT_ATT_ROOT = os.path.join(BASE_DIR, "data", "draft_attachments")
CHANGWOO_HOME_URL = "http://www.changwooair.com/"
CHANGWOO_TRACK_URL_TPL = "http://www.changwooair.com/Home/Tracking?BL_NO={bl_no}"
MAIL_LOGO_WEB_PATH = "/static/images/doc_studio/unicorn_mail_logo.png"


def _esc(val: Any) -> str:
    return html.escape(str(val if val is not None else ""), quote=True)


def _format_ko_month_day(dt: Optional[datetime] = None) -> str:
    now = dt or datetime.now()
    return f"{now.month}월 {now.day}일"


def _build_tracking_url(tracking_no: str, custom_link: str = "") -> str:
    custom = (custom_link or "").strip()
    if custom and custom.lower().startswith(("http://", "https://")):
        return custom
    tn = (tracking_no or "").strip()
    if tn:
        return CHANGWOO_TRACK_URL_TPL.format(bl_no=tn)
    return CHANGWOO_HOME_URL


def _parse_email_list(raw: Any) -> list[str]:
    """清洗并拆分逗号/分号/换行/制表符分隔的邮箱列表（按小写去重，保序）。"""
    if not raw:
        return []
    tokens = re.split(r"[\s,;，；]+", str(raw).strip())
    result: list[str] = []
    seen: set[str] = set()
    for tok in tokens:
        addr = tok.strip().strip("<>\"'")
        if not addr or "@" not in addr:
            continue
        low = addr.lower()
        if low not in seen:
            seen.add(low)
            result.append(addr)
    return result


def _fetch_client_row(cli_id: str) -> dict[str, Any]:
    if not cli_id:
        return {}
    with get_db_connection() as conn:
        row = conn.execute(
            """
            SELECT cli_id, cli_name, cli_full_name, cli_name_en, contact_name, email, send_mail
            FROM uni_cli
            WHERE cli_id = ?
            """,
            (cli_id,),
        ).fetchone()
    return dict(row) if row else {}


def build_krw_shipping_notice_content(
    managers: list[dict[str, Any]],
    items: list[dict[str, Any]],
    client: dict[str, Any],
    send_dt: Optional[datetime] = None,
) -> dict[str, Any]:
    """构建韩语（KRW）发货通知邮件的标题、HTML 正文与纯文本正文。"""
    ko_md = _format_ko_month_day(send_dt)

    # 客户抬头名称：优先取客户表公司全名（cli_full_name）
    greeting_target = (
        (client.get("cli_full_name") or "").strip()
        or (client.get("cli_name_en") or "").strip()
        or (client.get("cli_name") or "").strip()
        or "고객사"
    )

    # 客户专属简称：汇总所选订单关联联系人的简称（保序去重），为空则兜底 담당자님
    short_salutations: list[str] = []
    seen_shorts: set[str] = set()
    for it in items:
        sh = str(it.get("cli_contact_short") or "").strip()
        if not sh:
            continue
        low_sh = sh.lower()
        if low_sh not in seen_shorts:
            seen_shorts.add(low_sh)
            short_salutations.append(sh)
    recipient_salutation = "，".join(short_salutations) if short_salutations else "담당자님"

    # 汇总客户订单号、快递单号与订单备注
    order_nos: list[str] = []
    tracking_entries: list[dict[str, str]] = []
    seen_tracking: set[str] = set()
    order_remarks: list[str] = []

    for m in managers:
        ono = str(m.get("customer_order_no") or "").strip()
        if ono and ono not in order_nos:
            order_nos.append(ono)

        tn = str(m.get("tracking_no") or "").strip()
        qlink = str(m.get("query_link") or "").strip()
        if tn and tn not in seen_tracking:
            seen_tracking.add(tn)
            tracking_entries.append({
                "tracking_no": tn,
                "track_url": _build_tracking_url(tn, qlink),
            })
        elif not tn and qlink and qlink not in seen_tracking:
            seen_tracking.add(qlink)
            tracking_entries.append({
                "tracking_no": "",
                "track_url": qlink,
            })

        rmk = str(m.get("remark") or "").strip()
        if rmk and rmk not in order_remarks:
            order_remarks.append(rmk)

    primary_order_no = " / ".join(order_nos[:3]) + (" 외" if len(order_nos) > 3 else "") if order_nos else ""
    primary_track_url = tracking_entries[0]["track_url"] if tracking_entries else CHANGWOO_HOME_URL

    # 固定韩语标题模板（不包含快递单号）
    ref_suffix = f" ({primary_order_no})" if primary_order_no else ""
    subject = f"[유니콘테크][발송 안내] {ko_md} 화물 발송 및 택배 정보 공유드립니다{ref_suffix}"

    # 物流信息区：快递单号胶囊与一键追踪按钮（支持单号为空占位或多个单号分别展示）
    if tracking_entries:
        tracking_pills_html = " ".join(
            f'<span style="display:inline-block;margin:2px 6px 2px 0;padding:2px 10px;background-color:#EEF2FF;border:1px solid #C7D2FE;border-radius:5px;color:#1E3FE8;font-family:Consolas,\'Courier New\',monospace;font-size:15px;font-weight:700;letter-spacing:0.6px;">{_esc(e["tracking_no"] or "[택배번호 입력]")}</span>'
            for e in tracking_entries
        )
        cta_buttons_html = ""
        for idx, e in enumerate(tracking_entries):
            btn_label = (
                "실시간 택배 추적 바로가기 →"
                if len(tracking_entries) == 1
                else f"실시간 택배 추적 ({_esc(e['tracking_no'] or f'#{idx + 1}')}) →"
            )
            cta_buttons_html += f"""
              <div style="display:inline-block;margin:12px 8px 0 0;">
                <a href="{_esc(e['track_url'])}" target="_blank" style="display:inline-block;padding:10px 22px;background-color:#1E3FE8 !important;border:1px solid #1E3FE8;border-radius:6px;font-size:13.5px;font-weight:700;color:#FFFFFF !important;text-decoration:none;letter-spacing:0.3px;">{btn_label}</a>
              </div>"""
    else:
        tracking_pills_html = '<span style="display:inline-block;padding:2px 10px;background-color:#FEF3C7;border:1px solid #F59E0B;border-radius:5px;color:#92400E;font-family:Consolas,\'Courier New\',monospace;font-size:14px;font-weight:700;">[택배번호 입력]</span>'
        cta_buttons_html = f"""
              <div style="margin-top:12px;">
                <a href="{_esc(CHANGWOO_HOME_URL)}" target="_blank" style="display:inline-block;padding:10px 22px;background-color:#1E3FE8 !important;border:1px solid #1E3FE8;border-radius:6px;font-size:13.5px;font-weight:700;color:#FFFFFF !important;text-decoration:none;letter-spacing:0.3px;">실시간 택배 추적 바로가기 →</a>
              </div>"""

    # 发货明细表
    rows_html = []
    total_qty = 0
    for idx, it in enumerate(items, start=1):
        ono = str(it.get("customer_order_no") or primary_order_no or "-").strip()
        mpn = str(it.get("quoted_mpn") or it.get("inquiry_mpn") or "-").strip()
        brand = str(it.get("quoted_brand") or it.get("inquiry_brand") or "-").strip()
        dc = str(it.get("date_code") or "-").strip() or "-"
        raw_qty = it.get("quoted_qty") if it.get("quoted_qty") not in (None, "", 0) else (it.get("inquiry_qty") or 0)
        try:
            qty_int = int(round(float(raw_qty)))
        except Exception:
            qty_int = 0
        total_qty += qty_int
        remark_val = str(it.get("remark") or "").replace("\n", " / ").strip() or "-"
        bg = "#FFFFFF" if idx % 2 == 1 else "#FAFBFD"
        rows_html.append(
            f"""            <tr style="background-color:{bg};">
              <td align="center" style="padding:8px 8px;border-bottom:1px solid #E2E6F0;color:#525B70;white-space:nowrap;">{idx}</td>
              <td style="padding:8px 10px;border-bottom:1px solid #E2E6F0;color:#374151;font-family:Consolas,monospace;font-size:12px;white-space:nowrap;">{_esc(ono)}</td>
              <td style="padding:8px 10px;border-bottom:1px solid #E2E6F0;color:#080E2B;font-weight:700;white-space:nowrap;">{_esc(mpn)}</td>
              <td style="padding:8px 10px;border-bottom:1px solid #E2E6F0;color:#374151;white-space:nowrap;">{_esc(brand)}</td>
              <td align="center" style="padding:8px 10px;border-bottom:1px solid #E2E6F0;color:#374151;white-space:nowrap;">{_esc(dc)}</td>
              <td align="center" style="padding:8px 10px;border-bottom:1px solid #E2E6F0;color:#080E2B;font-weight:700;text-align:center;white-space:nowrap;">{qty_int:,}</td>
              <td style="padding:8px 10px;border-bottom:1px solid #E2E6F0;color:#525B70;min-width:60px;">{_esc(remark_val)}</td>
            </tr>"""
        )

    items_section_html = ""
    if rows_html:
        items_section_html = f"""    <!-- Shipped Items Table -->
    <tr>
      <td style="padding:4px 28px 18px;">
        <div style="font-size:13px;font-weight:700;color:#080E2B;margin-bottom:8px;letter-spacing:0.2px;">발송 품목 상세 내역</div>
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;border:1px solid #DCE2EE;font-size:12.5px;">
          <thead>
            <tr style="background-color:#080E2B !important;color:#FFFFFF !important;">
              <th align="center" bgcolor="#080E2B" style="padding:9px 8px;background-color:#080E2B !important;color:#FFFFFF !important;border-bottom:2px solid #E8C05A;font-weight:700;font-size:12px;width:44px;white-space:nowrap;">No.</th>
              <th align="left" bgcolor="#080E2B" style="padding:9px 10px;background-color:#080E2B !important;color:#FFFFFF !important;border-bottom:2px solid #E8C05A;font-weight:700;font-size:12px;white-space:nowrap;">주문번호</th>
              <th align="left" bgcolor="#080E2B" style="padding:9px 10px;background-color:#080E2B !important;color:#FFFFFF !important;border-bottom:2px solid #E8C05A;font-weight:700;font-size:12px;white-space:nowrap;">모델명 (Part No.)</th>
              <th align="left" bgcolor="#080E2B" style="padding:9px 10px;background-color:#080E2B !important;color:#FFFFFF !important;border-bottom:2px solid #E8C05A;font-weight:700;font-size:12px;white-space:nowrap;">제조사</th>
              <th align="center" bgcolor="#080E2B" style="padding:9px 10px;background-color:#080E2B !important;color:#FFFFFF !important;border-bottom:2px solid #E8C05A;font-weight:700;font-size:12px;white-space:nowrap;">D/C</th>
              <th align="center" bgcolor="#080E2B" style="padding:9px 10px;background-color:#080E2B !important;color:#FFFFFF !important;border-bottom:2px solid #E8C05A;font-weight:700;font-size:12px;text-align:center;white-space:nowrap;">수량 (PCS)</th>
              <th align="left" bgcolor="#080E2B" style="padding:9px 10px;background-color:#080E2B !important;color:#FFFFFF !important;border-bottom:2px solid #E8C05A;font-weight:700;font-size:12px;white-space:nowrap;">비고</th>
            </tr>
          </thead>
          <tbody>
{chr(10).join(rows_html)}
          </tbody>
          <tfoot>
            <tr style="background-color:#FAF8F2;">
              <td colspan="5" align="right" style="padding:8px 10px;font-weight:700;color:#525B70;white-space:nowrap;">합계 (총 {len(rows_html)}개 품목)</td>
              <td align="center" style="padding:8px 10px;font-weight:700;color:#080E2B;text-align:center;white-space:nowrap;">{total_qty:,} PCS</td>
              <td style="padding:8px 10px;"></td>
            </tr>
          </tfoot>
        </table>
      </td>
    </tr>"""

    order_remark_html = ""
    if order_remarks:
        order_remark_html = f"""    <!-- Order Remark -->
    <tr>
      <td style="padding:0 28px 14px;">
        <div style="padding:9px 14px;background-color:#F8FAFC;border:1px solid #E2E8F0;border-left:3px solid #1E3FE8;border-radius:6px;font-size:12.5px;color:#334155;line-height:1.55;">
          <strong style="color:#080E2B;">비고 (Remark):</strong> {_esc(" / ".join(order_remarks))}
        </div>
      </td>
    </tr>"""

    html_body = f"""<div style="margin:0;padding:12px 0;font-family:'Malgun Gothic','Apple SD Gothic Neo','Segoe UI',Arial,sans-serif;color:#111827;">
  <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="900" style="width:100%;max-width:900px;margin:0 auto;background-color:#FFFFFF;border:1px solid #DCE2EE;border-radius:10px;overflow:hidden;">
    <!-- Top Accent Bar -->
    <tr>
      <td style="padding:0 !important;height:5px;background-color:#080E2B;background-image:linear-gradient(90deg,#080E2B 0%,#1E3FE8 58%,#C99632 100%);font-size:0;line-height:5px;">&nbsp;</td>
    </tr>

    <!-- Prominent White Executive Brand Header -->
    <tr>
      <td style="padding:20px 28px 16px;background-color:#FFFFFF;border-bottom:2px solid #080E2B;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
          <tr>
            <td style="vertical-align:middle;">
              <img src="{MAIL_LOGO_WEB_PATH}" alt="HONGKONG UNICORN TECH" width="275" style="display:block;width:275px;max-width:100%;height:auto;border:0;">
            </td>
            <td align="right" style="vertical-align:middle;padding-left:14px;">
              <div style="font-size:10.5px;font-weight:700;letter-spacing:1.2px;color:#C99632;text-transform:uppercase;">SHIPPING NOTIFICATION</div>
              <div style="font-size:16px;font-weight:800;color:#080E2B;margin-top:3px;">화물 발송 안내</div>
              <span style="display:inline-block;margin-top:5px;padding:3px 10px;border-radius:999px;background-color:#FAF8F2;border:1px solid #C99632;color:#8A6112;font-size:11px;font-weight:700;">{_esc(ko_md)} · 1일항공</span>
            </td>
          </tr>
        </table>
      </td>
    </tr>

    <!-- Greeting & Summary -->
    <tr>
      <td style="padding:20px 28px 10px;font-size:14px;line-height:1.7;color:#1F2937;">
        <p style="margin:0 0 8px 0;"><strong>{_esc(greeting_target)}</strong> {_esc(recipient_salutation)} 안녕하세요.</p>
        <p style="margin:0;">오늘 <strong>({_esc(ko_md)})</strong> 발송된 택배 정보(<strong>1일항공</strong>)를 아래와 같이 공유드립니다.</p>
      </td>
    </tr>

    <!-- Tracking Highlight Card -->
    <tr>
      <td style="padding:10px 28px 16px;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background-color:#FAF8F2;border:1px solid #E5DEC9;border-left:4px solid #C99632;border-radius:8px;">
          <tr>
            <td style="padding:16px 20px;">
              <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="font-size:13.5px;line-height:1.65;">
                <tr>
                  <td width="145" style="padding:4px 12px 4px 0;color:#525B70;font-weight:700;vertical-align:top;white-space:nowrap;">물류회사</td>
                  <td style="padding:4px 0;color:#080E2B;font-weight:700;white-space:nowrap;">창우물류 <span style="font-weight:500;color:#525B70;font-size:12px;">(1일항공)</span></td>
                </tr>
                <tr>
                  <td width="145" style="padding:4px 12px 4px 0;color:#525B70;font-weight:700;vertical-align:top;white-space:nowrap;">택배번호</td>
                  <td style="padding:4px 0;">{tracking_pills_html}</td>
                </tr>
                <tr>
                  <td width="145" style="padding:4px 12px 4px 0;color:#525B70;font-weight:700;vertical-align:top;white-space:nowrap;">택배 추적 사이트</td>
                  <td style="padding:4px 0;white-space:nowrap;">
                    <a href="{_esc(CHANGWOO_HOME_URL)}" target="_blank" style="color:#1E3FE8;text-decoration:underline;font-weight:600;">{_esc(CHANGWOO_HOME_URL)}</a>
                  </td>
                </tr>
                <tr>
                  <td width="145" style="padding:4px 12px 4px 0;color:#525B70;font-weight:700;vertical-align:top;white-space:nowrap;">언어설정</td>
                  <td style="padding:4px 0;color:#374151;font-size:13px;white-space:nowrap;">추적 사이트 우측 상단에서 <strong>한국어 / 中文</strong> 선택 가능</td>
                </tr>
              </table>
              {cta_buttons_html}
            </td>
          </tr>
        </table>
      </td>
    </tr>

{items_section_html}
{order_remark_html}
    <!-- Closing -->
    <tr>
      <td style="padding:0 28px 20px;font-size:13px;line-height:1.65;color:#374151;">
        <p style="margin:0;">화물 수령 후 수량 및 제품 상태를 확인해 주시기 바라며, 추가로 문의 사항이 있으시면 언제든지 회신 부탁드립니다.</p>
      </td>
    </tr>

    <!-- Footer Strip -->
    <tr>
      <td style="padding:10px 28px;background-color:#F8FAFC;border-top:1px solid #E5DEC9;font-size:11px;color:#64748B;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
          <tr>
            <td style="font-weight:700;color:#080E2B;">HONG KONG UNICORN TECHNOLOGY LIMITED</td>
            <td align="right" style="color:#C99632;font-weight:700;">WWW.UNICORNSEMI.COM</td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</div>"""

    # 纯文本回退版本
    lines = [
        f"{greeting_target} {recipient_salutation} 안녕하세요.",
        f"오늘 ({ko_md}) 발송된 택배 정보(1일항공)를 아래와 같이 공유드립니다.",
        "",
        "물류회사: 창우물류 (1일항공)",
        f"택배 추적 사이트: {CHANGWOO_HOME_URL}",
        f"실시간 추적 바로가기: {primary_track_url}",
        "언어설정: 추적 사이트 우측 상단에서 한국어 / 中文 선택 가능",
        f"택배번호: {', '.join(e['tracking_no'] for e in tracking_entries if e['tracking_no']) or '[택배번호 입력]'}",
    ]
    if items:
        lines.append("")
        lines.append("[발송 품목 상세 내역]")
        for idx, it in enumerate(items, start=1):
            mpn = str(it.get("quoted_mpn") or it.get("inquiry_mpn") or "-").strip()
            brand = str(it.get("quoted_brand") or it.get("inquiry_brand") or "-").strip()
            dc = str(it.get("date_code") or "-").strip() or "-"
            raw_qty = it.get("quoted_qty") if it.get("quoted_qty") not in (None, "", 0) else (it.get("inquiry_qty") or 0)
            lines.append(f"{idx}. {mpn} | {brand} | D/C: {dc} | 수량: {raw_qty} PCS")
    lines.extend([
        "",
        "화물 수령 후 수량 및 제품 상태를 확인해 주시기 바라며, 추가로 문의 사항이 있으시면 언제든지 회신 부탁드립니다.",
    ])

    return {
        "subject": subject,
        "html_body": html_body,
        "text_body": "\n".join(lines),
        "tracking_nos": [e["tracking_no"] for e in tracking_entries if e["tracking_no"]],
        "item_count": len(items),
    }


def _attach_pdf_to_draft(draft_id: int, pdf_path: str, filename: str) -> Optional[dict[str, Any]]:
    """将 PDF 持久化到 data/draft_attachments/{draft_id}/manifest.json，与邮件中心草稿附件机制完全兼容。"""
    if not draft_id or not pdf_path or not os.path.isfile(pdf_path):
        return None
    draft_dir = os.path.join(DRAFT_ATT_ROOT, str(int(draft_id)))
    os.makedirs(draft_dir, exist_ok=True)
    safe_base = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", os.path.basename(filename or "CI.pdf").strip())[:180] or "CI.pdf"
    stored_name = f"0_{safe_base}"
    dst_path = os.path.join(draft_dir, stored_name)
    shutil.copy2(pdf_path, dst_path)
    size = os.path.getsize(dst_path)
    entry = {
        "stored_name": stored_name,
        "filename": filename or safe_base,
        "content_type": "application/pdf",
        "size": size,
        "url": f"/api/mail/draft/{int(draft_id)}/attachment/{stored_name}",
    }
    with open(os.path.join(draft_dir, "manifest.json"), "w", encoding="utf-8") as mf:
        json.dump([entry], mf, ensure_ascii=False, indent=2)
    return entry


def validate_shipping_notice_managers(managers: list[dict[str, Any]]) -> Optional[str]:
    """校验发货通知草稿所选客户订单：
    1. 必须是同一个客户（严禁跨客户或混入未关联客户）；
    2. 选择多个订单合并生成草稿时，所有订单必须已填写快递号且快递号完全一致（忽略首尾空格与大小写）。
    校验通过返回 None，不通过返回中文错误提示。
    """
    if not managers:
        return "未找到所选客户订单"

    distinct_clis: list[str] = []
    has_empty_cli = False
    for m in managers:
        cid = str(m.get("cli_id") or "").strip()
        if not cid:
            has_empty_cli = True
        elif cid not in distinct_clis:
            distinct_clis.append(cid)

    if len(distinct_clis) > 1 or (len(distinct_clis) >= 1 and has_empty_cli):
        names = []
        for cid in distinct_clis:
            c_row = _fetch_client_row(cid)
            names.append((c_row.get("cli_name") or c_row.get("cli_full_name") or cid).strip())
        if has_empty_cli:
            names.append("未关联客户")
        return f"不同客户的订单不能合并生成发货通知草稿（检测到 {len(names)} 个客户：{'、'.join(names)}），请只选择同一客户的订单。"

    if len(managers) > 1:
        distinct_trackings: list[str] = []
        has_empty_tracking = False
        details: list[str] = []
        for m in managers:
            ord_no = str(m.get("customer_order_no") or m.get("manager_id") or "-").strip()
            tn = str(m.get("tracking_no") or "").strip()
            if not tn:
                has_empty_tracking = True
                details.append(f"{ord_no}: 未填写")
            else:
                tn_key = tn.upper()
                if tn_key not in distinct_trackings:
                    distinct_trackings.append(tn_key)
                details.append(f"{ord_no}: {tn}")
        if has_empty_tracking or len(distinct_trackings) > 1:
            return (
                "合并生成发货通知草稿仅限同一个客户且快递号完全一致的订单！"
                f"当前所选订单快递号不一致或未填写（{'；'.join(details)}），请核对后再操作。"
            )

    return None


def create_krw_shipping_notice_draft(
    manager_ids: list[str],
    ci_pdf_path: str = "",
    ci_file_name: str = "",
) -> dict[str, Any]:
    """根据勾选的一个或多个客户订单生成韩语发货通知草稿（只保存草稿，不发送，不追加签名，自动附带 KRW CI PDF）。
    若传入已由预览页修改并导出的 ci_pdf_path，则直接复用该最终 PDF 作为附件；否则后台无头生成默认 KRW CI PDF。
    """
    from Sills.db_mail import get_mail_config, save_draft
    from Sills.db_order_manager import get_manager_by_id, get_manager_offers
    from Sills.doc_studio import generate_studio_pdf_headless

    clean_ids = [str(x).strip() for x in (manager_ids or []) if str(x).strip()]
    if not clean_ids:
        return {"success": False, "message": "请先选择要通知发货的客户订单"}

    managers: list[dict[str, Any]] = []
    all_items: list[dict[str, Any]] = []
    for mid in clean_ids:
        mgr = get_manager_by_id(mid)
        if not mgr:
            continue
        managers.append(mgr)
        offers = get_manager_offers(mid) or []
        for off in offers:
            item_copy = dict(off)
            item_copy["customer_order_no"] = mgr.get("customer_order_no") or ""
            all_items.append(item_copy)

    if not managers:
        return {"success": False, "message": "未找到所选客户订单"}

    err_msg = validate_shipping_notice_managers(managers)
    if err_msg:
        return {"success": False, "message": err_msg}

    first_mgr = managers[0]
    warnings: list[str] = []

    client = _fetch_client_row(first_mgr.get("cli_id") or "")
    # 收件人：优先仅汇总所选订单中包含的所有客户联系人邮件（保序去重）
    raw_order_emails: list[str] = []
    for it in all_items:
        em = str(it.get("cli_contact_email") or "").strip()
        if em:
            raw_order_emails.append(em)
    to_list = _parse_email_list(",".join(raw_order_emails))

    # 兜底：若所选订单均未绑定联系人邮件，再回退客户 PI 收件人邮箱 -> uni_cli.email
    if not to_list:
        fallback_used = ""
        cli_id = str(first_mgr.get("cli_id") or "").strip()
        if cli_id:
            try:
                from Sills.db_cli_contact import get_pi_recipient_for_cli
                pi_rec = get_pi_recipient_for_cli(cli_id)
                pi_email = str((pi_rec or {}).get("email") or "").strip()
                if pi_email:
                    to_list = _parse_email_list(pi_email)
                    if to_list:
                        fallback_used = "PI 收件人邮箱"
            except Exception:
                pass
        if not to_list:
            to_list = _parse_email_list(client.get("email"))
            if to_list:
                fallback_used = "客户档案邮箱（uni_cli.email）"
        if fallback_used:
            warnings.append(f"所选订单未绑定客户联系人邮件，已自动回退使用{fallback_used}。")

    account = get_mail_config() or {}
    account_id = account.get("id")
    sender_email = str(account.get("email") or account.get("username") or "").strip()

    to_addr = ", ".join(to_list)
    cc_addr = ""
    if not to_addr:
        warnings.append("所选订单及客户档案中均无可用客户邮箱，请前往草稿箱手动补充收件人。")

    built = build_krw_shipping_notice_content(managers, all_items, client)
    body_text = built["text_body"]
    body_html = built["html_body"]

    if not built["tracking_nos"]:
        warnings.append("所选订单尚未填写「快递编号」，草稿中已预留 [택배번호 입력] 占位符。")

    draft_id = save_draft({
        "subject": built["subject"],
        "from_addr": sender_email,
        "to_addr": to_addr,
        "cc_addr": cc_addr,
        "content": body_text,
        "html_content": body_html,
        "account_id": account_id,
    })

    # 挂载 KRW 版 CI PDF 附件（优先复用预览修改后的最终 PDF）
    attachments: list[dict[str, Any]] = []
    final_ci_path = str(ci_pdf_path or "").strip()
    final_ci_name = str(ci_file_name or "").strip()
    try:
        if final_ci_path and os.path.isfile(final_ci_path):
            att_entry = _attach_pdf_to_draft(draft_id, final_ci_path, final_ci_name or os.path.basename(final_ci_path))
            if att_entry:
                attachments.append(att_entry)
        else:
            ci_res = generate_studio_pdf_headless(
                source="order_manager",
                ids=clean_ids,
                doc_mode="CI",
                currency="KRW",
                attach_to_order=False,
            )
            if ci_res and ci_res.get("success") and ci_res.get("pdf_path"):
                final_ci_path = ci_res["pdf_path"]
                att_entry = _attach_pdf_to_draft(draft_id, final_ci_path, ci_res.get("file_name") or os.path.basename(final_ci_path))
                if att_entry:
                    attachments.append(att_entry)
            else:
                warnings.append("KRW 版 CI PDF 自动生成失败，请手动补充附件。")
    except Exception as e:
        warnings.append(f"KRW 版 CI PDF 附件挂载异常：{str(e)}")

    return {
        "success": True,
        "draft_id": draft_id,
        "subject": built["subject"],
        "to_addr": to_addr,
        "cc_addr": cc_addr,
        "item_count": built["item_count"],
        "tracking_nos": built["tracking_nos"],
        "attachments": attachments,
        "ci_pdf_path": final_ci_path,
        "warnings": warnings,
        "mail_url": f"/mail?draft_id={draft_id}",
    }
