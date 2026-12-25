import contextlib
import io
import sqlite3

import openpyxl
import pytest

from Sills import db_vendor


@pytest.fixture
def vendor_db(monkeypatch):
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    cols_sql = ", ".join(f"{k} TEXT" for k in db_vendor.VENDOR_WRITABLE_FIELDS if k not in ("currency", "vendor_name"))
    conn.executescript(f"""
        CREATE TABLE uni_vendor (
            vendor_id TEXT PRIMARY KEY,
            vendor_name TEXT NOT NULL,
            {cols_sql},
            currency TEXT DEFAULT 'RMB',
            updated_at TEXT,
            created_at TEXT
        );
        CREATE TABLE uni_buy (
            buy_id TEXT PRIMARY KEY,
            vendor_id TEXT
        );
    """)

    @contextlib.contextmanager
    def fake_conn():
        yield conn

    monkeypatch.setattr(db_vendor, "get_db_connection", fake_conn)
    yield conn
    conn.close()


def _xlsx_bytes(headers, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _row_vals(d):
    return [d.get(k, "") for k, _ in db_vendor.VENDOR_EXCEL_FIELDS]


def test_template_and_export_headers_identical(vendor_db):
    vendor_db.execute("INSERT INTO uni_vendor (vendor_id, vendor_name, phone) VALUES ('V001', '甲公司', '13800000000')")
    vendor_db.commit()
    tpl_headers = [c.value for c in openpyxl.load_workbook(io.BytesIO(db_vendor.build_vendor_template_xlsx())).worksheets[0][1]]
    exp_ws = openpyxl.load_workbook(io.BytesIO(db_vendor.export_vendors_xlsx())).worksheets[0]
    exp_headers = [c.value for c in exp_ws[1]]
    assert len(tpl_headers) == 28
    assert tpl_headers == exp_headers
    assert exp_ws.max_row == 2


def test_import_upsert_keeps_existing_when_blank(vendor_db):
    labels = [label for _, label in db_vendor.VENDOR_EXCEL_FIELDS]
    f1 = _xlsx_bytes(labels, [_row_vals({"vendor_name": "深圳市恒芯有限公司", "address": "南山地址A", "credit_code": "91440300ABC12345X", "bank_account": "000123456789"})])
    r1 = db_vendor.import_vendor_file_bytes(f1, "a.xlsx")
    assert r1["created"] == 1 and r1["updated"] == 0

    f2 = _xlsx_bytes(labels, [_row_vals({"vendor_name": "深圳市恒芯有限公司", "phone": "13900001111", "address": ""})])
    r2 = db_vendor.import_vendor_file_bytes(f2, "b.xlsx")
    assert r2["created"] == 0 and r2["updated"] == 1

    rows = vendor_db.execute("SELECT * FROM uni_vendor").fetchall()
    assert len(rows) == 1
    row = dict(rows[0])
    assert row["phone"] == "13900001111"
    assert row["address"] == "南山地址A"
    assert row["bank_account"] == "000123456789"


def test_legacy_six_col_csv(vendor_db):
    text = "供应商名称,地址,QQ,微信,邮箱,备注\n老格式公司,福田路1号,12345,wx_old,old@test.com,备注A"
    cnt, errors = db_vendor.batch_import_vendor_text(text)
    assert cnt == 1 and errors == []
    row = dict(vendor_db.execute("SELECT * FROM uni_vendor WHERE vendor_name='老格式公司'").fetchone())
    assert row["address"] == "福田路1号" and row["wechat"] == "wx_old"


def test_ocr_apply_links_buys_and_protects_delete(vendor_db):
    vendor_db.execute("INSERT INTO uni_buy (buy_id, vendor_id) VALUES ('c001', 'V999')")
    vendor_db.commit()
    res = db_vendor.apply_ocr_supplier_and_buys(
        supplier_data={"vendor_name": "新供应商科技", "phone": "13512345678", "contact_name": "陈工"},
        target_vendor_id="", overwrite=False, buy_ids=["c001"],
    )
    assert res["success"] and res["created"] is True and res["linked_buys"] == 1
    vid = res["vendor_id"]
    assert vendor_db.execute("SELECT vendor_id FROM uni_buy WHERE buy_id='c001'").fetchone()[0] == vid

    res2 = db_vendor.apply_ocr_supplier_and_buys(
        supplier_data={"vendor_name": "新供应商科技", "phone": "10000000000", "address": "宝安新地址"},
        target_vendor_id=vid, overwrite=False, buy_ids=[],
    )
    assert res2["success"] and res2["created"] is False
    row = dict(vendor_db.execute("SELECT * FROM uni_vendor WHERE vendor_id=?", (vid,)).fetchone())
    assert row["phone"] == "13512345678" and row["address"] == "宝安新地址"

    ok_del, msg_del = db_vendor.delete_vendor(vid)
    assert ok_del is False and "采购记录" in msg_del

    vendor_db.execute("DELETE FROM uni_buy WHERE buy_id='c001'")
    vendor_db.commit()
    ok_del2, _ = db_vendor.delete_vendor(vid)
    assert ok_del2 is True


def test_blacklist_flag_import_update_and_filter(vendor_db):
    vendor_db.execute("INSERT INTO uni_vendor (vendor_id, vendor_name) VALUES ('V001', '甲黑名单公司')")
    vendor_db.execute("INSERT INTO uni_vendor (vendor_id, vendor_name) VALUES ('V002', '乙正常公司')")
    vendor_db.commit()

    labels = [label for _, label in db_vendor.VENDOR_EXCEL_FIELDS]
    vals = _row_vals({"vendor_name": "甲黑名单公司", "blacklist_flag": "黑名单", "blacklist_reason": "翻新货投诉"})
    ok_import = db_vendor.import_vendor_records(db_vendor._rows_from_matrix([labels, vals]))
    assert ok_import["updated"] == 1

    row1 = db_vendor.get_vendor_by_id("V001")
    assert row1["blacklist_flag"] == "是"
    assert row1["blacklist_reason"] == "翻新货投诉"

    # 空白标记不清除已有标记
    vals_blank = _row_vals({"vendor_name": "甲黑名单公司", "phone": "13800001111"})
    db_vendor.import_vendor_records(db_vendor._rows_from_matrix([labels, vals_blank]))
    row1b = db_vendor.get_vendor_by_id("V001")
    assert row1b["blacklist_flag"] == "是" and row1b["phone"] == "13800001111"

    rows_bl, total_bl = db_vendor.get_vendor_list(blacklist="1")
    assert total_bl == 1 and rows_bl[0]["vendor_id"] == "V001"
    rows_ok, total_ok = db_vendor.get_vendor_list(blacklist="0")
    assert total_ok == 1 and rows_ok[0]["vendor_id"] == "V002"

    # 移出黑名单同时保留原因备查
    ok_u, _ = db_vendor.update_vendor("V001", {"blacklist_flag": ""})
    assert ok_u is True
    assert db_vendor.get_vendor_by_id("V001")["blacklist_flag"] == ""
    _, total_after = db_vendor.get_vendor_list(blacklist="1")
    assert total_after == 0

    # 旧26列中文表头（不含黑名单两列）仍可正常解析导入
    old26 = labels[:26]
    old26_vals = old26 + [""] if len(old26) == 26 else old26
    old26_vals = old26_vals[:26]
    old26_vals[1] = "丙旧表头公司"
    parsed_old = db_vendor._rows_from_matrix([old26, old26_vals])
    assert len(parsed_old) == 1 and parsed_old[0]["vendor_name"] == "丙旧表头公司"
    assert "blacklist_flag" not in parsed_old[0]
