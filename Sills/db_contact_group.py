"""
联系人组管理数据库操作模块
用于邮件任务管理中的联系人分组
支持动态组(筛选条件)和静态组(手动邮件列表)
"""
import sqlite3
import json
import re
from datetime import datetime
from Sills.base import get_db_connection
from Sills.db_contact import get_contact_by_email


def _enrich_contacts_with_salutation(contacts):
    """为联系人列表统一关联专属简称（用于 %#：优先手动填写 → uni_cli_contact.salutation_short → salutation；无则按国家兜底：中国=负责人、日本=担当者様、韩国=담당자님、其他=Project Manager）。"""
    if not contacts:
        return contacts
    from Sills.db_cli_contact import ensure_cli_contact_table, resolve_default_salutation

    emails = list({
        str(c.get("email") or "").strip().lower()
        for c in contacts
        if str(c.get("email") or "").strip()
    })
    cc_map = {}
    if emails:
        try:
            ensure_cli_contact_table()
            with get_db_connection() as conn:
                # 分块查询避免超大组参数超限
                chunk_size = 500
                for i in range(0, len(emails), chunk_size):
                    chunk = emails[i:i + chunk_size]
                    ph = ",".join(["?"] * len(chunk))
                    rows = conn.execute(
                        f"""
                        SELECT LOWER(cc.email) AS em, cc.salutation, cc.salutation_short, cc.lang, c.region
                        FROM uni_cli_contact cc
                        LEFT JOIN uni_cli c ON cc.cli_id = c.cli_id
                        WHERE LOWER(cc.email) IN ({ph})
                        """,
                        chunk,
                    ).fetchall()
                    for r in rows:
                        cc_map[str(r["em"] or "").lower()] = dict(r)
        except Exception:
            pass

    for c in contacts:
        em = str(c.get("email") or "").strip().lower()
        explicit = str(c.get("salutation_short") or c.get("salutation") or "").strip()
        cc_info = cc_map.get(em) or {}
        db_short = str(cc_info.get("salutation_short") or "").strip()
        db_sal = str(cc_info.get("salutation") or "").strip()
        country = str(c.get("country") or c.get("region") or cc_info.get("region") or "").strip()
        lang = str(c.get("lang") or cc_info.get("lang") or "").strip()
        fallback = resolve_default_salutation(country, lang)
        resolved_short = explicit or db_short or db_sal or fallback
        c["salutation_short"] = resolved_short
        c["salutation"] = resolved_short
        c["salutation_full"] = db_sal or resolved_short
    return contacts


def get_next_group_id():
    """获取下一个联系人组ID (GP + 微秒时间戳 + 3位计数器, 批量导入安全)"""
    from Sills.base import gen_unique_id
    return gen_unique_id('GP')


def get_group_list(page=1, page_size=20, search_kw=""):
    """获取联系人组列表"""
    offset = (page - 1) * page_size
    where_clause = ""
    params = []

    if search_kw:
        where_clause = "WHERE group_name LIKE ?"
        params = [f"%{search_kw}%"]

    query = f"""
    SELECT * FROM uni_contact_group
    {where_clause}
    ORDER BY created_at DESC
    LIMIT ? OFFSET ?
    """

    count_query = f"SELECT COUNT(*) FROM uni_contact_group {where_clause}"

    with get_db_connection() as conn:
        total = conn.execute(count_query, params).fetchone()[0]
        items = conn.execute(query, params + [page_size, offset]).fetchall()
        results = [
            {k: ("" if v is None else v) for k, v in dict(row).items()}
            for row in items
        ]
        return results, total


def get_group_by_id(group_id):
    """根据ID获取联系人组详情"""
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT * FROM uni_contact_group WHERE group_id = ?",
            (group_id,)
        ).fetchone()
        if row:
            return {k: ("" if v is None else v) for k, v in dict(row).items()}
        return None


def add_group(group_name, filter_criteria=None, manual_emails=None):
    """添加联系人组

    Args:
        group_name: 组名称
        filter_criteria: dict 筛选条件 {country, domain, is_bounced, has_cli}
        manual_emails: list 手动添加的邮件 [{"email": "x@x.com", "company": "公司名"}, ...]

    Returns:
        (success, message) tuple
    """
    try:
        if not group_name or not group_name.strip():
            return False, "组名称不能为空"

        group_id = get_next_group_id()
        criteria_json = json.dumps(filter_criteria) if filter_criteria else ""

        # 处理手动邮件
        manual_emails_json = ""
        manual_count = 0
        if manual_emails:
            # 验证并去重
            unique_emails = {}
            for item in manual_emails:
                email = item.get('email', '').strip().lower()
                if email and '@' in email:
                    unique_emails[email] = {
                        'email': email,
                        'company': item.get('company', ''),
                        'contact_name': item.get('contact_name', ''),
                        'salutation': item.get('salutation', '')
                    }
            manual_emails_json = json.dumps(list(unique_emails.values()))
            manual_count = len(unique_emails)

        # 计算筛选条件匹配的联系人数量
        filter_count = count_contacts_by_criteria(filter_criteria)

        # 总数 = 筛选条件数 + 手动邮件数（可能有重叠，后续获取时会去重）
        total_count = filter_count + manual_count

        with get_db_connection() as conn:
            conn.execute("""
                INSERT INTO uni_contact_group (group_id, group_name, filter_criteria, manual_emails, contact_count)
                VALUES (?, ?, ?, ?, ?)
            """, (group_id, group_name.strip(), criteria_json, manual_emails_json, total_count))
            conn.commit()

        return True, f"联系人组 {group_id} 创建成功，筛选 {filter_count} 个联系人 + 手动添加 {manual_count} 个邮件"
    except Exception as e:
        return False, str(e)


def update_group(group_id, group_name=None, filter_criteria=None, manual_emails=None):
    """更新联系人组（支持筛选条件和手动邮件）"""
    try:
        updates = []
        params = []

        if group_name:
            updates.append("group_name = ?")
            params.append(group_name.strip())

        if filter_criteria is not None:
            updates.append("filter_criteria = ?")
            params.append(json.dumps(filter_criteria) if filter_criteria else "")

        if manual_emails is not None:
            # 验证并去重
            unique_emails = {}
            for item in manual_emails:
                email = item.get('email', '').strip().lower()
                if email and '@' in email:
                    unique_emails[email] = {
                        'email': email,
                        'company': item.get('company', ''),
                        'contact_name': item.get('contact_name', ''),
                        'salutation': item.get('salutation', '')
                    }
            updates.append("manual_emails = ?")
            params.append(json.dumps(list(unique_emails.values())) if unique_emails else "")

        if not updates:
            return True, "无需更新"

        # 重新计算总数（区分组类型）
        group = get_group_by_id(group_id)
        if group:
            if group.get('group_type') == 'cli_group':
                # 客户组：统计 uni_cli 表，使用 excluded_emails
                excluded_emails = get_cli_group_excluded_emails(group_id)
                criteria_obj = json.loads(group.get('filter_criteria', '{}') or '{}')
                filter_count = count_cli_group_contacts(criteria_obj, excluded_emails)
                manual_count = 0
            else:
                # 其他组：统计 uni_contact 表
                filter_count = count_contacts_by_criteria(filter_criteria) if filter_criteria is not None else 0
                manual_count = len(unique_emails) if manual_emails else 0
            updates.append("contact_count = ?")
            params.append(filter_count + manual_count)

        updates.append("updated_at = NOW()")
        params.append(group_id)

        sql = f"UPDATE uni_contact_group SET {', '.join(updates)} WHERE group_id = ?"

        with get_db_connection() as conn:
            conn.execute(sql, params)
            conn.commit()

        return True, "更新成功"
    except Exception as e:
        return False, str(e)


def delete_group(group_id):
    """删除联系人组"""
    try:
        with get_db_connection() as conn:
            conn.execute("DELETE FROM uni_contact_group WHERE group_id = ?", (group_id,))
            conn.commit()
        return True, "删除成功"
    except Exception as e:
        return False, str(e)


def count_contacts_by_criteria(criteria):
    """根据筛选条件统计联系人数量

    Args:
        criteria: dict {country, countries, domain, cli_id, send_status, read_status, bounce_status, send_count, last_sent_days, has_cli}

    Returns:
        int 符合条件的联系人数
    """
    if not criteria:
        with get_db_connection() as conn:
            return conn.execute("SELECT COUNT(*) FROM uni_contact WHERE email IS NOT NULL AND email != ''").fetchone()[0]

    where_clauses = ["email IS NOT NULL AND email != ''"]
    params = []

    # 特定客户筛选（优先级最高）
    if criteria.get('cli_id'):
        where_clauses.append("cli_id = ?")
        params.append(criteria['cli_id'])

    # 是否关联客户（勾选）- 筛选已关联客户的联系人
    if criteria.get('has_cli'):
        where_clauses.append("cli_id IS NOT NULL AND cli_id != ''")
    else:
        # 默认排除已转化客户的联系人（开发信场景）
        # 只有显式勾选 include_converted 时才包含已转化的联系人
        if not criteria.get('include_converted'):
            where_clauses.append("(cli_id IS NULL OR cli_id = '')")

    # 国家筛选（支持单选和多选）
    # 国家筛选需要通过 uni_prospect 表关联，因为 uni_contact.country 都是空的
    country_filter = None
    if criteria.get('countries'):
        countries_list = criteria['countries']
        if isinstance(countries_list, list) and len(countries_list) > 0:
            country_filter = countries_list
    elif criteria.get('country'):
        country_filter = [criteria['country']]

    if country_filter:
        # 先从 uni_prospect 查找该国家对应的 domain
        with get_db_connection() as conn:
            placeholders = ','.join(['?' for _ in country_filter])
            domains = conn.execute(
                f"SELECT DISTINCT domain FROM uni_prospect WHERE country IN ({placeholders}) AND domain IS NOT NULL AND domain != ''",
                country_filter
            ).fetchall()
            domain_list = [d[0] for d in domains if d[0]]

        if domain_list:
            # 再从 uni_contact 查找匹配这些 domain 的联系人
            placeholders = ','.join(['?' for _ in domain_list])
            where_clauses.append(f"domain IN ({placeholders})")
            params.extend(domain_list)
        else:
            # 该国家没有对应的 domain，返回 0
            return 0

    if criteria.get('domain'):
        where_clauses.append("domain LIKE ?")
        params.append(f"%{criteria['domain']}%")

    # 发送状态
    if criteria.get('send_status') is not None:
        if criteria['send_status'] == 0:
            where_clauses.append("send_count = 0")
        else:
            where_clauses.append("send_count > 0")

    # 已读状态
    if criteria.get('read_status') is not None:
        where_clauses.append("is_read = ?")
        params.append(criteria['read_status'])

    # 退信状态
    if criteria.get('bounce_status') is not None:
        where_clauses.append("is_bounced = ?")
        params.append(criteria['bounce_status'])

    # 发送次数范围
    send_count_range = criteria.get('send_count')
    if send_count_range:
        if send_count_range == '0':
            where_clauses.append("send_count = 0")
        elif send_count_range == '1-3':
            where_clauses.append("send_count BETWEEN 1 AND 3")
        elif send_count_range == '4+':
            where_clauses.append("send_count >= 4")

    # 最后联系时间（X天内未联系）
    last_sent_days = criteria.get('last_sent_days')
    if last_sent_days:
        where_clauses.append(
            "(last_sent_at IS NULL OR datetime(last_sent_at) < datetime('now', 'localtime', '-{} days'))".format(last_sent_days)
        )

    # prospect_tag 筛选：仅匹配 pending 状态 prospect 的 tag（与联系人列表"标识"列语义一致）
    # 注意：0 是合法值，必须用 is not None 判断
    prospect_tag = criteria.get('prospect_tag')
    if prospect_tag is not None:
        where_clauses.append(
            "domain IN (SELECT domain FROM uni_prospect WHERE status = 'pending' AND tag = ? AND domain IS NOT NULL AND domain != '')"
        )
        params.append(prospect_tag)

    where_sql = "WHERE " + " AND ".join(where_clauses)

    with get_db_connection() as conn:
        return conn.execute(f"SELECT COUNT(*) FROM uni_contact {where_sql}", params).fetchone()[0]


def get_group_contacts(group_id, page=1, page_size=100, enrich_salutation=True):
    """获取联系人组内的联系人列表

    Args:
        group_id: 组ID
        page: 页码
        page_size: 每页数量

    Returns:
        (contacts_list, total) tuple
    """
    group = get_group_by_id(group_id)
    if not group:
        return [], 0

    criteria = json.loads(group.get('filter_criteria', '{}') or '{}')

    offset = (page - 1) * page_size
    where_clauses = ["c.email IS NOT NULL AND c.email != ''"]
    params = []

    # 特定客户筛选（优先级最高）
    if criteria.get('cli_id'):
        where_clauses.append("c.cli_id = ?")
        params.append(criteria['cli_id'])

    # 是否关联客户（勾选）- 筛选已关联客户的联系人
    if criteria.get('has_cli'):
        where_clauses.append("c.cli_id IS NOT NULL AND c.cli_id != ''")
    else:
        # 默认排除已转化客户的联系人（开发信场景）
        # 只有显式勾选 include_converted 时才包含已转化的联系人
        if not criteria.get('include_converted'):
            where_clauses.append("(c.cli_id IS NULL OR c.cli_id = '')")

    # 国家筛选（支持单选和多选）
    # 国家筛选需要通过 uni_prospect 表关联，因为 uni_contact.country 都是空的
    country_filter = None
    if criteria.get('countries'):
        countries_list = criteria['countries']
        if isinstance(countries_list, list) and len(countries_list) > 0:
            country_filter = countries_list
    elif criteria.get('country'):
        country_filter = [criteria['country']]

    if country_filter:
        # 先从 uni_prospect 查找该国家对应的 domain
        with get_db_connection() as conn:
            placeholders = ','.join(['?' for _ in country_filter])
            domains = conn.execute(
                f"SELECT DISTINCT domain FROM uni_prospect WHERE country IN ({placeholders}) AND domain IS NOT NULL AND domain != ''",
                country_filter
            ).fetchall()
            domain_list = [d[0] for d in domains if d[0]]

        if domain_list:
            # 再从 uni_contact 查找匹配这些 domain 的联系人
            placeholders = ','.join(['?' for _ in domain_list])
            where_clauses.append(f"c.domain IN ({placeholders})")
            params.extend(domain_list)
        else:
            # 该国家没有对应的 domain，返回空结果
            return [], 0

    if criteria.get('domain'):
        where_clauses.append("c.domain LIKE ?")
        params.append(f"%{criteria['domain']}%")

    # 发送状态
    if criteria.get('send_status') is not None:
        if criteria['send_status'] == 0:
            where_clauses.append("c.send_count = 0")
        else:
            where_clauses.append("c.send_count > 0")

    # 已读状态
    if criteria.get('read_status') is not None:
        where_clauses.append("c.is_read = ?")
        params.append(criteria['read_status'])

    # 退信状态
    if criteria.get('bounce_status') is not None:
        where_clauses.append("c.is_bounced = ?")
        params.append(criteria['bounce_status'])

    # 发送次数范围
    send_count_range = criteria.get('send_count')
    if send_count_range:
        if send_count_range == '0':
            where_clauses.append("c.send_count = 0")
        elif send_count_range == '1-3':
            where_clauses.append("c.send_count BETWEEN 1 AND 3")
        elif send_count_range == '4+':
            where_clauses.append("c.send_count >= 4")

    # 最后联系时间
    last_sent_days = criteria.get('last_sent_days')
    if last_sent_days:
        where_clauses.append(
            "(c.last_sent_at IS NULL OR datetime(c.last_sent_at) < datetime('now', 'localtime', '-{} days'))".format(last_sent_days)
        )

    # prospect_tag 筛选：仅匹配 pending 状态 prospect 的 tag（与 count_contacts_by_criteria 对齐）
    # 注意：0 是合法值，必须用 is not None 判断
    prospect_tag = criteria.get('prospect_tag')
    if prospect_tag is not None:
        where_clauses.append(
            "c.domain IN (SELECT domain FROM uni_prospect WHERE status = 'pending' AND tag = ? AND domain IS NOT NULL AND domain != '')"
        )
        params.append(prospect_tag)

    where_sql = "WHERE " + " AND ".join(where_clauses)

    query = f"""
    SELECT c.contact_id, c.cli_id, c.email, c.domain, c.contact_name,
           CASE WHEN c.country IS NOT NULL AND c.country != '' THEN c.country ELSE p.country END as country,
           c.position, c.phone,
           CASE WHEN c.company IS NOT NULL AND c.company != '' THEN c.company
                WHEN p.prospect_name IS NOT NULL AND p.prospect_name != '' THEN p.prospect_name
                ELSE ''
           END as company,
           c.is_bounced, c.is_read,
           c.send_count, c.bounce_count, c.read_count, c.last_sent_at, c.remark,
           p.prospect_name
    FROM uni_contact c
    LEFT JOIN uni_prospect p ON c.domain = p.domain
    {where_sql}
    ORDER BY c.email
    LIMIT ? OFFSET ?
    """

    count_query = f"SELECT COUNT(*) FROM uni_contact c {where_sql}"

    with get_db_connection() as conn:
        total = conn.execute(count_query, params).fetchone()[0]
        items = conn.execute(query, params + [page_size, offset]).fetchall()
        results = [
            {k: ("" if v is None else v) for k, v in dict(row).items()}
            for row in items
        ]
        if enrich_salutation:
            _enrich_contacts_with_salutation(results)
        return results, total


def get_all_groups_contacts(group_ids):
    """获取多个组的合并联系人列表(去重)

    Args:
        group_ids: list 组ID列表

    Returns:
        list 合并去重后的联系人列表
    """
    all_contacts = {}

    for group_id in group_ids:
        # 先获取总数，然后获取全部联系人
        contacts, total = get_group_contacts(group_id, page_size=10000)
        # 如果总数超过10000，继续获取剩余的
        if total > 10000:
            contacts, _ = get_group_contacts(group_id, page_size=total)
        for c in contacts:
            # 以email为key去重
            email = c.get('email', '').lower()
            if email and email not in all_contacts:
                all_contacts[email] = c

    return list(all_contacts.values())


# ==================== 静态邮件组功能 ====================

def add_static_group(group_name, email_list, description=""):
    """添加静态邮件组（手动邮件列表）

    Args:
        group_name: 组名称
        email_list: list 邮件列表 [{"email": "x@x.com", "company": "公司名", "contact_name": "姓名"}, ...]
        description: 组描述

    Returns:
        (success, message) tuple
    """
    try:
        if not group_name or not group_name.strip():
            return False, "组名称不能为空"
        if not email_list or len(email_list) == 0:
            return False, "邮件列表不能为空"

        # 验证邮件格式并去重
        unique_emails = {}
        for item in email_list:
            email = item.get('email', '').strip().lower()
            if email and '@' in email:
                unique_emails[email] = {
                    'email': email,
                    'company': item.get('company', ''),
                    'contact_name': item.get('contact_name', ''),
                    'salutation': item.get('salutation', '')
                }

        if not unique_emails:
            return False, "没有有效的邮箱地址"

        group_id = get_next_group_id()
        email_list_json = json.dumps(list(unique_emails.values()))

        with get_db_connection() as conn:
            conn.execute("""
                INSERT INTO uni_contact_group (group_id, group_name, description, group_type, email_list, contact_count)
                VALUES (?, ?, ?, 'static', ?, ?)
            """, (group_id, group_name.strip(), description, email_list_json, len(unique_emails)))
            conn.commit()

        return True, f"静态邮件组 {group_id} 创建成功，包含 {len(unique_emails)} 个邮箱"
    except Exception as e:
        return False, str(e)


def update_static_group(group_id, group_name=None, email_list=None, description=None):
    """更新静态邮件组"""
    try:
        updates = []
        params = []

        if group_name:
            updates.append("group_name = ?")
            params.append(group_name.strip())

        if description is not None:
            updates.append("description = ?")
            params.append(description)

        if email_list is not None:
            # 验证并去重
            unique_emails = {}
            for item in email_list:
                email = item.get('email', '').strip().lower()
                if email and '@' in email:
                    unique_emails[email] = {
                        'email': email,
                        'company': item.get('company', ''),
                        'contact_name': item.get('contact_name', ''),
                        'salutation': item.get('salutation', '')
                    }
            updates.append("email_list = ?")
            params.append(json.dumps(list(unique_emails.values())))
            updates.append("contact_count = ?")
            params.append(len(unique_emails))

        if not updates:
            return True, "无需更新"

        updates.append("updated_at = NOW()")
        params.append(group_id)

        sql = f"UPDATE uni_contact_group SET {', '.join(updates)} WHERE group_id = ? AND group_type = 'static'"

        with get_db_connection() as conn:
            result = conn.execute(sql, params)
            conn.commit()
            if result.rowcount == 0:
                return False, "静态邮件组不存在"

        return True, "更新成功"
    except Exception as e:
        return False, str(e)


def get_static_group_contacts(group_id):
    """获取静态邮件组的联系人列表

    Returns:
        list 联系人列表（包含email, company, contact_name字段）
    """
    group = get_group_by_id(group_id)
    if not group or group.get('group_type') != 'static':
        return []

    email_list = json.loads(group.get('email_list', '[]') or '[]')

    # 尝试从uni_contact获取更多信息
    results = []
    for item in email_list:
        email = item.get('email', '')
        contact = get_contact_by_email(email)
        if contact:
            # 合并contact表的信息
            results.append({
                'contact_id': contact.get('contact_id', ''),
                'email': email,
                'company': item.get('company') or contact.get('company', ''),
                'contact_name': item.get('contact_name') or contact.get('contact_name', ''),
                'salutation': item.get('salutation', ''),
                'country': contact.get('country', ''),
                'domain': contact.get('domain', ''),
                'position': contact.get('position', ''),
                'phone': contact.get('phone', ''),
                'is_bounced': contact.get('is_bounced', 0),
                'send_count': contact.get('send_count', 0)
            })
        else:
            # 仅使用提供的信息
            results.append({
                'contact_id': '',
                'email': email,
                'company': item.get('company', ''),
                'contact_name': item.get('contact_name', ''),
                'salutation': item.get('salutation', ''),
                'country': '',
                'domain': '',
                'position': '',
                'phone': '',
                'is_bounced': 0,
                'send_count': 0
            })

    _enrich_contacts_with_salutation(results)
    return results


def get_group_contacts_all_types(group_id, page=1, page_size=100):
    """获取联系人组内的联系人列表（支持动态组+静态组+客户组+手动邮件合并）

    Args:
        group_id: 组ID
        page: 页码
        page_size: 每页数量

    Returns:
        (contacts_list, total) tuple
    """
    group = get_group_by_id(group_id)
    if not group:
        return [], 0

    group_type = group.get('group_type', 'dynamic')

    if group_type == 'static':
        # 静态组：从email_list获取
        contacts = get_static_group_contacts(group_id)
        return contacts, len(contacts)
    elif group_type == 'cli_group':
        # 客户组：从uni_cli获取（排除已排除的邮箱）
        criteria = json.loads(group.get('filter_criteria', '{}') or '{}')
        excluded_emails = get_cli_group_excluded_emails(group_id)
        contacts, total = get_cli_group_contacts(criteria, page=page, page_size=page_size, excluded_emails=excluded_emails)
        return contacts, total
    else:
        # 动态组：筛选条件 + 手动邮件合并
        # 1. 从筛选条件获取联系人（批量拉取避免小分页导致循环查询过慢）
        fetch_batch = max(page_size, 5000)
        filter_contacts, filter_total = get_group_contacts(
            group_id, page=1, page_size=fetch_batch, enrich_salutation=False
        )

        # 如果总数超过单批上限，继续拉取剩余联系人
        if filter_total > fetch_batch:
            all_filter_contacts = filter_contacts[:]
            current_page = 2
            while len(all_filter_contacts) < filter_total:
                more_contacts, _ = get_group_contacts(
                    group_id, page=current_page, page_size=fetch_batch, enrich_salutation=False
                )
                if not more_contacts:
                    break
                all_filter_contacts.extend(more_contacts)
                current_page += 1
            filter_contacts = all_filter_contacts

        # 2. 从手动邮件列表获取
        manual_emails = json.loads(group.get('manual_emails', '[]') or '[]')
        manual_contacts = []
        for item in manual_emails:
            email = item.get('email', '').strip().lower()
            if email:
                # 尝试从contact表获取更多信息
                contact = get_contact_by_email(email)
                if contact:
                    manual_contacts.append({
                        'contact_id': contact.get('contact_id', ''),
                        'email': email,
                        'company': item.get('company') or contact.get('company', ''),
                        'contact_name': item.get('contact_name') or contact.get('contact_name', ''),
                        'salutation': item.get('salutation', ''),
                        'country': contact.get('country', ''),
                        'domain': contact.get('domain', ''),
                        'position': contact.get('position', ''),
                        'phone': contact.get('phone', ''),
                        'is_bounced': contact.get('is_bounced', 0),
                        'send_count': contact.get('send_count', 0),
                        'source': 'manual'  # 标记来源为手动添加
                    })
                else:
                    manual_contacts.append({
                        'contact_id': '',
                        'email': email,
                        'company': item.get('company', ''),
                        'contact_name': item.get('contact_name', ''),
                        'salutation': item.get('salutation', ''),
                        'country': '',
                        'domain': '',
                        'position': '',
                        'phone': '',
                        'is_bounced': 0,
                        'send_count': 0,
                        'source': 'manual'
                    })

        # 3. 合并去重
        all_contacts = {}
        for c in filter_contacts:
            email = c.get('email', '').lower()
            if email:
                c['source'] = 'filter'
                all_contacts[email] = c

        for c in manual_contacts:
            email = c.get('email', '').lower()
            if email and email not in all_contacts:
                all_contacts[email] = c

        total = len(all_contacts)
        contacts_list = list(all_contacts.values())

        # 分页处理（仅对当前返回页关联专属称呼，避免全量重复查库）
        offset = (page - 1) * page_size
        paginated = _enrich_contacts_with_salutation(contacts_list[offset:offset + page_size])

        return paginated, total


def add_manual_emails_to_group(group_id, emails):
    """向联系人组添加手动邮件

    Args:
        group_id: 组ID
        emails: list 要添加的邮件 [{"email": "x@x.com", "company": "公司名"}, ...]

    Returns:
        (success, message) tuple
    """
    try:
        group = get_group_by_id(group_id)
        if not group:
            return False, "联系人组不存在"

        # 获取现有手动邮件
        existing_manual = json.loads(group.get('manual_emails', '[]') or '[]')
        existing_emails = {item.get('email', '').lower() for item in existing_manual}

        # 添加新邮件（去重）
        added_count = 0
        for item in emails:
            email = item.get('email', '').strip().lower()
            if email and '@' in email and email not in existing_emails:
                existing_manual.append({
                    'email': email,
                    'company': item.get('company', ''),
                    'contact_name': item.get('contact_name', ''),
                    'salutation': item.get('salutation', '')
                })
                existing_emails.add(email)
                added_count += 1

        if added_count == 0:
            return False, "没有新增邮件（可能都已存在或格式无效）"

        # 更新数据库
        manual_emails_json = json.dumps(existing_manual)

        with get_db_connection() as conn:
            conn.execute("""
                UPDATE uni_contact_group
                SET manual_emails = ?, updated_at = NOW()
                WHERE group_id = ?
            """, (manual_emails_json, group_id))
            conn.commit()

        return True, f"成功添加 {added_count} 个邮件"
    except Exception as e:
        return False, str(e)


def remove_manual_email_from_group(group_id, email):
    """从联系人组移除手动邮件

    Args:
        group_id: 组ID
        email: 要移除的邮箱地址

    Returns:
        (success, message) tuple
    """
    try:
        group = get_group_by_id(group_id)
        if not group:
            return False, "联系人组不存在"

        existing_manual = json.loads(group.get('manual_emails', '[]') or '[]')
        email_lower = email.strip().lower()

        # 过滤掉要移除的邮件
        new_manual = [item for item in existing_manual if item.get('email', '').lower() != email_lower]

        if len(new_manual) == len(existing_manual):
            return False, "该邮件不在手动邮件列表中"

        with get_db_connection() as conn:
            conn.execute("""
                UPDATE uni_contact_group
                SET manual_emails = ?, updated_at = NOW()
                WHERE group_id = ?
            """, (json.dumps(new_manual), group_id))
            conn.commit()

        return True, "邮件已移除"
    except Exception as e:
        return False, str(e)


def get_group_manual_emails(group_id):
    """获取联系人组的手动邮件列表

    Returns:
        list 手动邮件列表 [{"email", "company", "contact_name"}, ...]
    """
    group = get_group_by_id(group_id)
    if not group:
        return []

    return json.loads(group.get('manual_emails', '[]') or '[]')


# ==================== 客户组功能（从客户联系人表 uni_cli_contact 获取） ====================

def _clean_cli_attr(val):
    return str(val or "").replace("\t", "").strip()


def _build_cli_group_where(criteria):
    """构建基于 uni_cli_contact JOIN uni_cli 的统一筛选条件（兼容旧组 filter_criteria 中的制表符/空白）。"""
    criteria = criteria or {}
    where_clauses = ["TRIM(COALESCE(cc.email, '')) != ''"]
    params = []

    # 信用等级筛选（多选，清洗前导空格/制表符去重）
    raw_credits = criteria.get('credit_levels', []) or []
    clean_credits = list(dict.fromkeys(_clean_cli_attr(x).upper() for x in raw_credits if _clean_cli_attr(x)))
    if clean_credits:
        placeholders = ','.join(['?' for _ in clean_credits])
        where_clauses.append(f"UPPER(TRIM(REPLACE(COALESCE(c.credit_level, ''), ?, ''))) IN ({placeholders})")
        params.append("\t")
        params.extend(clean_credits)

    # 区域筛选（多选，清洗前导空格/制表符去重）
    raw_regions = criteria.get('regions', []) or []
    clean_regions = list(dict.fromkeys(_clean_cli_attr(x).lower() for x in raw_regions if _clean_cli_attr(x)))
    if clean_regions:
        placeholders = ','.join(['?' for _ in clean_regions])
        where_clauses.append(f"LOWER(TRIM(REPLACE(COALESCE(c.region, ''), ?, ''))) IN ({placeholders})")
        params.append("\t")
        params.extend(clean_regions)

    # 客户名称搜索
    cli_name = _clean_cli_attr(criteria.get('cli_name', ''))
    if cli_name:
        where_clauses.append("(LOWER(COALESCE(c.cli_name, '')) LIKE ? OR LOWER(COALESCE(c.cli_name_en, '')) LIKE ? OR LOWER(COALESCE(cc.email, '')) LIKE ?)")
        kw = f"%{cli_name.lower()}%"
        params.extend([kw, kw, kw])

    # 重点联系人筛选（''=全部, '1'=重点, '0'=普通）
    is_key_val = criteria.get('is_key', '')
    if str(is_key_val) in ('0', '1'):
        where_clauses.append("COALESCE(cc.is_key, 0) = ?")
        params.append(int(is_key_val))

    # 联系人状态筛选（''=全部, active/inactive/bounced）
    status_val = _clean_cli_attr(criteria.get('status', ''))
    if status_val in ('active', 'inactive', 'bounced'):
        where_clauses.append("COALESCE(cc.status, 'active') = ?")
        params.append(status_val)

    return "WHERE " + " AND ".join(where_clauses), params


def _map_cli_contact_row(row, excluded_emails=None):
    from Sills.db_cli_contact import resolve_default_salutation

    d = dict(row)
    email = str(d.get('email') or '').strip().lower()
    region = _clean_cli_attr(d.get('region'))
    lang = str(d.get('lang') or '').strip()
    sal_short = str(d.get('salutation_short') or '').strip()
    sal_full = str(d.get('salutation') or '').strip()
    effective_short = sal_short or sal_full or resolve_default_salutation(region, lang)
    domain = email.split('@')[-1] if '@' in email else ''
    item = {
        'contact_id': f"CC{d.get('id', '')}",
        'cli_contact_id': d.get('id', ''),
        'cli_id': d.get('cli_id', ''),
        'email': email,
        'domain': domain,
        'company': d.get('cli_name', '') or '',
        'contact_name': d.get('contact_name', '') or d.get('name_en', '') or '',
        'name_en': d.get('name_en', '') or '',
        'salutation': effective_short,
        'salutation_short': effective_short,
        'salutation_full': sal_full or effective_short,
        'position': d.get('position', '') or '',
        'country': region,
        'region': region,
        'lang': lang,
        'credit_level': _clean_cli_attr(d.get('credit_level')),
        'phone': d.get('phone', '') or '',
        'address': d.get('address', '') or '',
        'is_key': int(d.get('is_key') or 0),
        'status': d.get('status') or 'active',
        'is_bounced': 1 if d.get('status') == 'bounced' else 0,
        'send_count': int(d.get('send_count') or 0),
        'source': 'cli_group',
    }
    if excluded_emails is not None:
        item['is_excluded'] = email in excluded_emails
    return item


def get_cli_regions():
    """获取uni_cli中所有的region列表（清洗前导空格/制表符并去重）"""
    with get_db_connection() as conn:
        rows = conn.execute("""
            SELECT DISTINCT region FROM uni_cli
            WHERE region IS NOT NULL AND region != ''
            ORDER BY region
        """).fetchall()
        cleaned = sorted({_clean_cli_attr(r[0]) for r in rows if _clean_cli_attr(r[0])}, key=lambda x: x.lower())
        return cleaned


def get_cli_credit_levels():
    """获取uni_cli中所有的credit_level列表（清洗前导空格/制表符并去重）"""
    with get_db_connection() as conn:
        rows = conn.execute("""
            SELECT DISTINCT credit_level FROM uni_cli
            WHERE credit_level IS NOT NULL AND credit_level != ''
            ORDER BY credit_level
        """).fetchall()
        cleaned = sorted({_clean_cli_attr(r[0]).upper() for r in rows if _clean_cli_attr(r[0])})
        return cleaned


def count_cli_group_contacts(criteria, excluded_emails=None):
    """根据筛选条件从 uni_cli_contact 统计客户组联系人数量"""
    from Sills.db_cli_contact import ensure_cli_contact_table

    ensure_cli_contact_table()
    if excluded_emails is None:
        excluded_emails = set()

    where_sql, params = _build_cli_group_where(criteria)
    with get_db_connection() as conn:
        rows = conn.execute(
            f"""
            SELECT LOWER(TRIM(cc.email)) AS em
            FROM uni_cli_contact cc
            JOIN uni_cli c ON cc.cli_id = c.cli_id
            {where_sql}
            """,
            params,
        ).fetchall()
        seen = set()
        for r in rows:
            em = str(r[0] or '').strip().lower()
            if em and '@' in em and em not in excluded_emails:
                seen.add(em)
        return len(seen)


def get_cli_group_contacts(criteria, page=1, page_size=100, excluded_emails=None):
    """从 uni_cli_contact 获取客户组的联系人列表（含专属简称及中日韩兜底）"""
    from Sills.db_cli_contact import ensure_cli_contact_table

    ensure_cli_contact_table()
    if excluded_emails is None:
        excluded_emails = set()

    where_sql, params = _build_cli_group_where(criteria)
    with get_db_connection() as conn:
        rows = conn.execute(
            f"""
            SELECT cc.id, cc.cli_id, cc.email, cc.contact_name, cc.name_en,
                   cc.salutation, cc.salutation_short, cc.position, cc.phone,
                   cc.lang, cc.is_key, cc.status, cc.send_count,
                   c.cli_name, c.cli_name_en, c.region, c.credit_level, c.address
            FROM uni_cli_contact cc
            JOIN uni_cli c ON cc.cli_id = c.cli_id
            {where_sql}
            ORDER BY c.cli_name, cc.is_key DESC, cc.id ASC
            """,
            params,
        ).fetchall()

        all_contacts = []
        seen = set()
        for r in rows:
            em = str(r['email'] or '').strip().lower()
            if not em or '@' not in em or em in excluded_emails or em in seen:
                continue
            seen.add(em)
            all_contacts.append(_map_cli_contact_row(r))

        total = len(all_contacts)
        offset = max(0, (max(1, int(page or 1)) - 1) * max(1, int(page_size or 100)))
        return all_contacts[offset:offset + int(page_size or 100)], total


def add_cli_group(group_name, criteria, description=""):
    """添加客户组

    Args:
        group_name: 组名称
        criteria: dict {credit_levels: [], regions: [], cli_name: ""}
        description: 组描述

    Returns:
        (success, message) tuple
    """
    try:
        if not group_name or not group_name.strip():
            return False, "组名称不能为空"

        group_id = get_next_group_id()
        criteria_json = json.dumps(criteria) if criteria else ""

        # 计算联系人数量
        contact_count = count_cli_group_contacts(criteria)

        with get_db_connection() as conn:
            conn.execute("""
                INSERT INTO uni_contact_group (group_id, group_name, description, group_type, filter_criteria, contact_count)
                VALUES (?, ?, ?, 'cli_group', ?, ?)
            """, (group_id, group_name.strip(), description, criteria_json, contact_count))
            conn.commit()

        return True, f"客户组 {group_id} 创建成功，包含 {contact_count} 个邮箱"
    except Exception as e:
        return False, str(e)


def update_cli_group(group_id, group_name=None, criteria=None, description=None):
    """更新客户组"""
    try:
        updates = []
        params = []

        if group_name:
            updates.append("group_name = ?")
            params.append(group_name.strip())

        if description is not None:
            updates.append("description = ?")
            params.append(description)

        if criteria is not None:
            updates.append("filter_criteria = ?")
            params.append(json.dumps(criteria) if criteria else "")
            # 重新计算数量（保留已有排除邮箱）
            excluded_emails = get_cli_group_excluded_emails(group_id)
            contact_count = count_cli_group_contacts(criteria, excluded_emails)
            updates.append("contact_count = ?")
            params.append(contact_count)

        if not updates:
            return True, "无需更新"

        updates.append("updated_at = NOW()")
        params.append(group_id)

        sql = f"UPDATE uni_contact_group SET {', '.join(updates)} WHERE group_id = ? AND group_type = 'cli_group'"

        with get_db_connection() as conn:
            result = conn.execute(sql, params)
            conn.commit()
            if result.rowcount == 0:
                return False, "客户组不存在"

        return True, "更新成功"
    except Exception as e:
        return False, str(e)


def get_all_groups_contacts_all_types(group_ids):
    """获取多个组的合并联系人列表(去重，支持动态和静态组)

    Args:
        group_ids: list 组ID列表

    Returns:
        list 合并去重后的联系人列表
    """
    all_contacts = {}

    for group_id in group_ids:
        # 先获取总数，然后获取全部联系人
        contacts, total = get_group_contacts_all_types(group_id, page_size=10000)
        # 如果总数超过10000，继续获取剩余的
        if total > 10000:
            contacts, _ = get_group_contacts_all_types(group_id, page_size=total)
        for c in contacts:
            email = c.get('email', '').lower()
            if email and email not in all_contacts:
                all_contacts[email] = c

    return list(all_contacts.values())


def refresh_all_groups_contact_count():
    """全量刷新所有联系人组的联系人数量

    根据组的类型重新计算contact_count:
    - 动态组: 根据filter_criteria重新查询uni_contact
    - 静态组: 统计email_list中的邮箱数量
    - 客户组: 根据filter_criteria重新查询uni_cli

    Returns:
        (success, message, stats) tuple
        stats: {"updated": int, "errors": int, "details": list}
    """
    try:
        with get_db_connection() as conn:
            groups = conn.execute(
                "SELECT group_id, group_name, group_type, filter_criteria, email_list, manual_emails, excluded_emails FROM uni_contact_group"
            ).fetchall()

        updated_count = 0
        error_count = 0
        details = []

        for group in groups:
            group_id = group[0]
            group_name = group[1]
            group_type = group[2] or 'dynamic'
            filter_criteria_json = group[3] or ''
            email_list_json = group[4] or ''
            manual_emails_json = group[5] or ''
            excluded_emails_json = group[6] or ''

            try:
                new_count = 0

                if group_type == 'static':
                    # 静态组：统计email_list中的邮箱
                    email_list = json.loads(email_list_json) if email_list_json else []
                    new_count = len(email_list)

                elif group_type == 'cli_group':
                    # 客户组：根据筛选条件重新查询uni_cli（排除已排除的邮箱）
                    criteria = json.loads(filter_criteria_json) if filter_criteria_json else {}
                    excluded_emails = set()
                    if excluded_emails_json:
                        try:
                            excluded_list = json.loads(excluded_emails_json)
                            excluded_emails = set(e.lower() for e in excluded_list if e)
                        except:
                            pass
                    new_count = count_cli_group_contacts(criteria, excluded_emails)

                else:
                    # 动态组：根据筛选条件重新查询uni_contact + 手动邮件
                    criteria = json.loads(filter_criteria_json) if filter_criteria_json else {}
                    filter_count = count_contacts_by_criteria(criteria)

                    # 加上手动邮件数量（去重）
                    manual_emails = json.loads(manual_emails_json) if manual_emails_json else []
                    manual_count = len(manual_emails)

                    # 注意：可能有重叠，这里简单相加，实际获取时会去重
                    new_count = filter_count + manual_count

                # 更新数据库
                with get_db_connection() as conn:
                    conn.execute(
                        "UPDATE uni_contact_group SET contact_count = ?, updated_at = NOW() WHERE group_id = ?",
                        (new_count, group_id)
                    )
                    conn.commit()

                updated_count += 1
                details.append({
                    "group_id": group_id,
                    "group_name": group_name,
                    "old_count": None,  # 不查询旧值，节省时间
                    "new_count": new_count,
                    "status": "success"
                })

            except Exception as e:
                error_count += 1
                details.append({
                    "group_id": group_id,
                    "group_name": group_name,
                    "error": str(e),
                    "status": "error"
                })

        return True, f"刷新完成：更新 {updated_count} 个组，失败 {error_count} 个", {
            "updated": updated_count,
            "errors": error_count,
            "details": details
        }

    except Exception as e:
        return False, str(e), {"updated": 0, "errors": 0, "details": []}


# ==================== 客户组排除邮箱功能 ====================

def get_cli_group_excluded_emails(group_id):
    """获取客户组的排除邮箱列表

    Returns:
        set 被排除的邮箱集合（小写）
    """
    group = get_group_by_id(group_id)
    if not group:
        return set()

    excluded_json = group.get('excluded_emails', '') or ''
    if not excluded_json:
        return set()

    try:
        excluded_list = json.loads(excluded_json)
        return set(e.lower() for e in excluded_list if e)
    except:
        return set()


def get_cli_group_contacts_for_edit(group_id, page=1, page_size=50):
    """获取客户组联系人列表（用于编辑弹框展示，从 uni_cli_contact 获取，带排除标记及专属简称）"""
    from Sills.db_cli_contact import ensure_cli_contact_table

    ensure_cli_contact_table()
    group = get_group_by_id(group_id)
    if not group or group.get('group_type') != 'cli_group':
        return [], 0, 0

    criteria = json.loads(group.get('filter_criteria', '{}') or '{}')
    excluded_emails = get_cli_group_excluded_emails(group_id)
    where_sql, params = _build_cli_group_where(criteria)

    with get_db_connection() as conn:
        rows = conn.execute(
            f"""
            SELECT cc.id, cc.cli_id, cc.email, cc.contact_name, cc.name_en,
                   cc.salutation, cc.salutation_short, cc.position, cc.phone,
                   cc.lang, cc.is_key, cc.status, cc.send_count,
                   c.cli_name, c.cli_name_en, c.region, c.credit_level, c.address
            FROM uni_cli_contact cc
            JOIN uni_cli c ON cc.cli_id = c.cli_id
            {where_sql}
            ORDER BY c.cli_name, cc.is_key DESC, cc.id ASC
            """,
            params,
        ).fetchall()

        all_contacts = []
        seen = set()
        for r in rows:
            em = str(r['email'] or '').strip().lower()
            if not em or '@' not in em or em in seen:
                continue
            seen.add(em)
            all_contacts.append(_map_cli_contact_row(r, excluded_emails=excluded_emails))

        total = len(all_contacts)
        excluded_count = sum(1 for c in all_contacts if c.get('is_excluded'))
        offset = max(0, (max(1, int(page or 1)) - 1) * max(1, int(page_size or 50)))
        return all_contacts[offset:offset + int(page_size or 50)], total, excluded_count


def exclude_email_from_cli_group(group_id, email):
    """从客户组排除某个邮箱

    Args:
        group_id: 组ID
        email: 要排除的邮箱地址

    Returns:
        (success, message) tuple
    """
    try:
        group = get_group_by_id(group_id)
        if not group:
            return False, "联系人组不存在"

        if group.get('group_type') != 'cli_group':
            return False, "只有客户组支持排除邮箱"

        email_lower = email.strip().lower()

        # 获取现有排除列表
        excluded_emails = get_cli_group_excluded_emails(group_id)

        if email_lower in excluded_emails:
            return False, "该邮箱已在排除列表中"

        # 添加新邮箱
        excluded_emails.add(email_lower)
        excluded_json = json.dumps(list(excluded_emails))

        # 重新计算联系人数量（排除已排除的邮箱）
        criteria = json.loads(group.get('filter_criteria', '{}') or '{}')
        new_count = count_cli_group_contacts(criteria, excluded_emails)

        with get_db_connection() as conn:
            conn.execute("""
                UPDATE uni_contact_group
                SET excluded_emails = ?, contact_count = ?, updated_at = NOW()
                WHERE group_id = ?
            """, (excluded_json, new_count, group_id))
            conn.commit()

        return True, "邮箱已排除"
    except Exception as e:
        return False, str(e)


def restore_email_to_cli_group(group_id, email):
    """恢复客户组中被排除的邮箱

    Args:
        group_id: 组ID
        email: 要恢复的邮箱地址

    Returns:
        (success, message) tuple
    """
    try:
        group = get_group_by_id(group_id)
        if not group:
            return False, "联系人组不存在"

        if group.get('group_type') != 'cli_group':
            return False, "只有客户组支持恢复邮箱"

        email_lower = email.strip().lower()

        # 获取现有排除列表
        excluded_emails = get_cli_group_excluded_emails(group_id)

        if email_lower not in excluded_emails:
            return False, "该邮箱不在排除列表中"

        # 移除邮箱
        excluded_emails.remove(email_lower)
        excluded_json = json.dumps(list(excluded_emails)) if excluded_emails else ""

        # 重新计算联系人数量（排除已排除的邮箱）
        criteria = json.loads(group.get('filter_criteria', '{}') or '{}')
        new_count = count_cli_group_contacts(criteria, excluded_emails)

        with get_db_connection() as conn:
            conn.execute("""
                UPDATE uni_contact_group
                SET excluded_emails = ?, contact_count = ?, updated_at = NOW()
                WHERE group_id = ?
            """, (excluded_json, new_count, group_id))
            conn.commit()

        return True, "邮箱已恢复"
    except Exception as e:
        return False, str(e)