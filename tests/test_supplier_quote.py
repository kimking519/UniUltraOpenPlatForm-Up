"""供应商报价记录（uni_supplier_quote）全链路回归测试。"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from Sills.base import get_db_connection
from Sills.db_offer import update_offer
from Sills.db_supplier_quote import (
    add_supplier_quote,
    batch_delete_supplier_quotes,
    get_quote_counts_by_offer_ids,
    get_supplier_quote_by_id,
    init_supplier_quote_table,
    list_supplier_quotes,
    select_supplier_quote,
    update_supplier_quote,
)


def test_supplier_quote_full_lifecycle():
    init_supplier_quote_table()

    # 取一条现有 uni_offer 与一条现有 uni_vendor 做集成验证（测试结束后完整还原）
    with get_db_connection() as conn:
        offer = conn.execute(
            "SELECT offer_id, cost_price_rmb, vendor_id, date_code, delivery_date, quoted_mpn, quoted_brand, remark "
            "FROM uni_offer ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        vendor = conn.execute(
            "SELECT vendor_id, vendor_name, qq, phone FROM uni_vendor ORDER BY created_at DESC LIMIT 1"
        ).fetchone()

    assert offer is not None, "数据库中需至少存在一条 uni_offer 记录"
    assert vendor is not None, "数据库中需至少存在一条 uni_vendor 记录"

    orig_offer = dict(offer)
    offer_id = orig_offer["offer_id"]
    vendor_id = vendor["vendor_id"]
    vendor_name = vendor["vendor_name"]
    created_ids = []

    try:
        # 1. 新增老供应商报价
        ok1, msg1, sq1 = add_supplier_quote(
            {
                "offer_id": offer_id,
                "cost_price_rmb": 12.5,
                "tax_type": "含税13%",
                "quoted_qty": 500,
                "date_code": "25+",
                "delivery_date": "现货",
                "vendor_id": vendor_id,
                "source": "QQ抓取",
                "remark": "老供应商测试报价",
            },
            created_by="pytest",
        )
        assert ok1 and sq1, msg1
        created_ids.append(sq1)

        rec1 = get_supplier_quote_by_id(sq1)
        assert rec1["is_old_vendor"] == 1
        assert rec1["vendor_badge"] == "老供应商"

        # 2. 验证老供应商基础字段锁定不可修改，但报价字段可修改
        ok_u1, _ = update_supplier_quote(
            sq1,
            {
                "cost_price_rmb": 11.8,
                "vendor_name": "试图篡改老供应商名称",
                "qq_no": "999999999",
                "remark": "仅修改报价字段成功",
            },
        )
        assert ok_u1
        rec1_after = get_supplier_quote_by_id(sq1)
        assert abs(float(rec1_after["cost_price_rmb"]) - 11.8) < 1e-6
        assert rec1_after["remark"] == "仅修改报价字段成功"
        assert rec1_after["display_vendor_name"] == vendor_name  # 老供应商名称未被篡改

        # 3. 新增新供应商报价（更低价）
        ok2, msg2, sq2 = add_supplier_quote(
            {
                "offer_id": offer_id,
                "cost_price_rmb": 9.9,
                "tax_type": "未税",
                "quoted_qty": 1000,
                "date_code": "24+",
                "delivery_date": "1~3days",
                "vendor_name": "测试全新贸易商_PYTEST",
                "contact_name": "李小姐",
                "qq_no": "8888777766",
                "phone": "0755-88880000",
                "address": "深圳华强北测试大厦",
                "qq_signature": "主营原装现货",
                "source": "手动录入",
                "remark": "新供应商测试报价",
            },
            created_by="pytest",
        )
        assert ok2 and sq2, msg2
        created_ids.append(sq2)

        rec2 = get_supplier_quote_by_id(sq2)
        assert rec2["is_old_vendor"] == 0
        assert rec2["vendor_badge"] == "新供应商"

        # 4. 验证新供应商字段允许修改
        ok_u2, _ = update_supplier_quote(sq2, {"contact_name": "李经理", "cost_price_rmb": 9.5})
        assert ok_u2
        assert get_supplier_quote_by_id(sq2)["display_contact_name"] == "李经理"

        # 5. 验证列表查询与最低价标记
        items, total = list_supplier_quotes(page=1, page_size=20, offer_id=offer_id)
        assert total >= 2
        by_id = {x["sq_id"]: x for x in items}
        assert by_id[sq2]["is_lowest_price"] == 1
        assert by_id[sq1]["is_lowest_price"] == 0

        # 6. 选定 sq2（默认不自动新建供应商）→ 验证 uni_offer 回填与 1 对 1
        sel2 = select_supplier_quote(sq2, auto_create_vendor=False)
        assert sel2["success"], sel2
        assert get_supplier_quote_by_id(sq2)["is_selected"] == 1
        assert get_supplier_quote_by_id(sq1)["is_selected"] == 0
        assert get_supplier_quote_by_id(sq2)["is_old_vendor"] == 0  # 未自动建供应商

        # 7. 改选 sq1 → 验证 sq2 自动取消选中（严格 1 对 1）
        sel1 = select_supplier_quote(sq1, auto_create_vendor=False)
        assert sel1["success"], sel1
        assert get_supplier_quote_by_id(sq1)["is_selected"] == 1
        assert get_supplier_quote_by_id(sq2)["is_selected"] == 0

        # 8. 批量计数徽章
        cnt_map = get_quote_counts_by_offer_ids([offer_id])
        assert cnt_map[offer_id]["count"] >= 2
        assert cnt_map[offer_id]["has_selected"] == 1
        assert "offer_cli_region" in by_id[sq1]
        assert "offer_cli_email" in by_id[sq1]
    finally:
        if created_ids:
            batch_delete_supplier_quotes(created_ids)
        # 还原 uni_offer 原值
        restore_payload = {
            k: orig_offer[k]
            for k in ("cost_price_rmb", "vendor_id", "date_code", "delivery_date", "quoted_mpn", "quoted_brand", "remark")
            if orig_offer.get(k) is not None
        }
        if restore_payload:
            update_offer(offer_id, restore_payload, manual=True)


def test_screenshot_three_day_retention():
    import time
    from Sills.db_supplier_quote import (
        SHOTS_DIR,
        get_screenshot_file_path,
        purge_expired_screenshots,
        save_quote_screenshot,
    )

    fresh_name = save_quote_screenshot(b"fresh_jpg_bytes", ext="jpg")
    old_name = save_quote_screenshot(b"expired_jpg_bytes", ext="jpg")
    try:
        old_path = SHOTS_DIR / old_name
        four_days_ago = time.time() - (4 * 24 * 3600)
        os.utime(old_path, (four_days_ago, four_days_ago))

        removed = purge_expired_screenshots(force=True)
        assert removed >= 1
        assert not old_path.exists()
        assert get_screenshot_file_path(old_name) is None
        assert get_screenshot_file_path(fresh_name) is not None
    finally:
        for fn in (fresh_name, old_name):
            fp = SHOTS_DIR / fn
            if fp.exists():
                fp.unlink()
