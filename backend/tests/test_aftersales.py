"""售后（交付后投诉）场景测试，覆盖题目全部要求：

1. 建立售后申请，关联原衣物身份与首次交付；顾客照片与门店当时照片分别保留。
2. 双方照片差异只作核查依据，系统不自动裁定责任（responsibility_determined=False）。
3. 衣物只有实际回店后才能开工；顾客暂留家中不可开工（不记机内）。
4. 一次不合格后复洗：处理段追加式保留“已经发生的事实”，不覆盖历史。
5. WHOLE：等齐整件同意后一次复洗；未同意不能开工。
6. ZONED：仅当各分区工艺相互独立且顾客明确授权时，先处理无争议区；争议区保护不动。
7. 不独立分区不能分区处理。
8. 排程比较数学：样例前片去渍 0 分钟同意、里衬 120 分钟同意、各 10 分钟、共用一工位；
   整件模式 T+140，分区模式前片 T+10 完成、里衬同意后 T+130 完成；且不得默认同意里衬。
9. 撤回尚未开始的同意 → 该区保护、不可开工；已开始的处理不能撤回覆盖。
10. 已处理区域再次不合格：旧段保留 + 新增段（attempt_no+1）。
11. 同一投诉重复提交被拒绝。
12. 不同部位意见相反（一区同意、一区拒绝）可共存并正确保护。
13. 补偿回执未知不可结案；质检结论不直接触发付款（须人工确认+付款回执）。
14. 结案须同时满足：补救完成 + 顾客结果确认 + 实物归还 + 款项状态；不能凭“已沟通”关闭。
15. 补救独立作业身份：首次付款/套餐快照保留，免费复洗依据单独记录。
16. 分区完工后仍要整件复验并取得顾客处理结果确认。
"""
import threading

import pytest
from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.models import Garment


def auth(client: TestClient, username="admin", password="admin123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def program_id(client, h, code):
    programs = client.get("/api/programs", headers=h).json()
    return next(p["id"] for p in programs if p["code"] == code)


def make_delivered(client, h, tags, program_code="BLUE", phone="13900000001", name="王五"):
    """收衣→确认→批准→建批→运行→质检→取衣交付，返回 (order, garments)。"""
    pid = program_id(client, h, program_code)
    r = client.post("/api/orders", json={"customer_name": name, "customer_phone": phone}, headers=h)
    order = r.json()
    garments = []
    for i, tag in enumerate(tags):
        r = client.post(f"/api/orders/{order['id']}/garments", headers=h, json={
            "tag": tag, "description": f"衣物{i+1}", "fabric": "云绒（虚构）", "color": "蓝",
            "damage_notes": "无", "stain_estimate": "预估可淡化，不作保证",
            "proposed_program_id": pid,
        })
        garments.append(r.json())
    client.post(f"/api/orders/{order['id']}/confirm-count", json={"customer_name": name}, headers=h)
    for g in garments:
        client.post(f"/api/garments/{g['id']}/approve", json={"customer_name": name}, headers=h)
    # 批次
    b = client.post("/api/batches", json={"program_id": pid, "deadline_sim": 100}, headers=h).json()
    client.post(f"/api/batches/{b['id']}/items",
                json={"garment_ids": [g["id"] for g in garments]}, headers=h)
    client.post(f"/api/batches/{b['id']}/ready", headers=h)
    run = client.post("/api/machines/1/schedule/commit", json={"criterion": "FCFS"}, headers=h).json()[0]
    run = client.post("/api/machines/1/runs/start-next", headers=h).json()
    if run["status"] == "CLEANING_PENDING":
        client.post(f"/api/runs/{run['id']}/device/start-cleaning", headers=h)
        client.post("/api/sim/tick", json={"minutes": run["planned_cleaning_minutes"]}, headers=h)
        client.post(f"/api/runs/{run['id']}/device/confirm-cleaning", headers=h)
    client.post(f"/api/runs/{run['id']}/device/accept", headers=h)
    client.post("/api/sim/tick", json={"minutes": run["program_minutes"]}, headers=h)
    client.post(f"/api/runs/{run['id']}/device/finish", json={"lose_receipt": False}, headers=h)
    for g in garments:
        client.post(f"/api/garments/{g['id']}/qc", json={"result": "DELIVERABLE", "note": "合格"}, headers=h)
    p = client.post("/api/pickups", json={"order_id": order["id"]}, headers=h).json()
    client.post(f"/api/pickups/{p['id']}/scan-all", headers=h)
    client.post(f"/api/pickups/{p['id']}/close", headers=h)
    return order, garments


def open_case(client, h, garment_id, complaint="取回后发现污渍仍在", paid=88.0, pkg=1):
    r = client.post("/api/aftersales/cases", headers=h, json={
        "garment_id": garment_id, "complaint": complaint,
        "original_paid_amount": paid, "original_package_uses": pkg,
        "original_charge_note": "首次服务已按套餐扣次 1 次并付款 88 元",
    })
    assert r.status_code == 200, r.text
    return r.json()


def return_garment(client, h, case_id, differences="顾客照片污渍位置与门店当时照片一致，额定为核查依据"):
    r = client.post(f"/api/aftersales/cases/{case_id}/return", headers=h, json={
        "return_condition": "实物完好、标签可识别", "differences": differences, "tag_intact": True,
    })
    assert r.status_code == 200, r.text
    return r.json()


# =============== 1 & 2 & 15：申请关联首次交付、照片分列、不自动定责、快照保留 ===============

def test_case_links_first_delivery_and_keeps_evidence(client):
    h = auth(client)
    order, garments = make_delivered(client, h, ["AS-1"])
    gid = garments[0]["id"]
    case = open_case(client, h, gid)
    assert case["status"] == "AWAITING_RETURN"
    assert case["return_status"] == "NOT_RETURNED"
    # 关联首次交付：记录了 first_pickup_id 与交付时刻
    assert case["first_pickup_id"] is not None
    assert case["first_delivered_sim"] is not None
    # 首次付款/套餐快照保留
    assert case["original_service"]["paid_amount"] == 88.0
    assert case["original_service"]["package_uses"] == 1
    # 门店收衣当时照片被自动快照（原衣物有照片则存在；这里无照片也能分列返回）
    assert "customer" in case["photos"] and "store_at_time" in case["photos"]
    # 回店核验不自动定责
    rv = return_garment(client, h, case["id"])
    assert rv["case"]["return_verification"]["responsibility_determined"] is False
    assert "核查依据" in rv["case"]["return_verification"]["note"]


def test_cannot_open_aftersales_before_delivery(client):
    h = auth(client)
    pid = program_id(client, h, "BLUE")
    order = client.post("/api/orders", json={"customer_name": "未交付客", "customer_phone": "13911110000"},
                        headers=h).json()
    g = client.post(f"/api/orders/{order['id']}/garments", headers=h,
                    json={"tag": "NOT-DELIVERED", "proposed_program_id": pid}).json()
    r = client.post("/api/aftersales/cases", headers=h,
                    json={"garment_id": g["id"], "complaint": "污渍仍在"})
    assert r.status_code == 409 and "已交付" in r.json()["detail"]


# =============== 11：同一投诉重复提交 ===============

def test_duplicate_complaint_rejected(client):
    h = auth(client)
    _, garments = make_delivered(client, h, ["AS-DUP"])
    gid = garments[0]["id"]
    open_case(client, h, gid)
    r = client.post("/api/aftersales/cases", headers=h,
                    json={"garment_id": gid, "complaint": "再次投诉同一污渍"})
    assert r.status_code == 409 and "重复" in r.json()["detail"]


# =============== 3：未回店不可开工 ===============

def test_cannot_start_before_return(client):
    h = auth(client)
    _, garments = make_delivered(client, h, ["AS-NR"])
    case = open_case(client, h, garments[0]["id"])
    # 未回店就尝试建立补救工单 → 拒绝（顾客暂留家中不可记入处理）
    r = client.post(f"/api/aftersales/cases/{case['id']}/remedy-orders", headers=h,
                    json={"mode": "WHOLE"})
    assert r.status_code == 409 and "回店" in r.json()["detail"]


# =============== 5：整件须先同意，不能为提早开工默认同意 ===============

def test_whole_requires_consent_before_start(client):
    h = auth(client)
    _, garments = make_delivered(client, h, ["AS-W"])
    case = open_case(client, h, garments[0]["id"])
    return_garment(client, h, case["id"])
    ro = client.post(f"/api/aftersales/cases/{case['id']}/remedy-orders", headers=h,
                     json={"mode": "WHOLE", "free_basis": "一次不合格后免费复洗"}).json()
    assert ro["status"] == "AWAITING_CONSENT"
    # 未同意就开工 → 拒绝
    r = client.post(f"/api/aftersales/remedy-orders/{ro['id']}/segments/start", headers=h, json={})
    assert r.status_code == 409 and "同意" in r.json()["detail"]
    # 整件同意后可开工
    client.post(f"/api/aftersales/remedy-orders/{ro['id']}/consent-whole", headers=h,
                json={"customer_name": "王五"})
    r = client.post(f"/api/aftersales/remedy-orders/{ro['id']}/segments/start", headers=h, json={})
    assert r.status_code == 200 and r.json()["status"] == "IN_PROGRESS"


# =============== 6 & 12：分区模式 + 不同部位意见相反 ===============

def _zoned_setup(client, h, tag="AS-Z"):
    _, garments = make_delivered(client, h, [tag])
    case = open_case(client, h, garments[0]["id"])
    return_garment(client, h, case["id"])
    ro = client.post(f"/api/aftersales/cases/{case['id']}/remedy-orders", headers=h, json={
        "mode": "ZONED",
        "free_basis": "一次不合格后免费分区复洗",
        "zones": [
            {"name": "前片", "minutes": 10, "disputed": False, "independent": True},
            {"name": "里衬", "minutes": 10, "disputed": True, "independent": True,
             "protection_scope": "里衬褪色风险待答复，暂不处理"},
        ],
    }).json()
    return case, ro


def test_zoned_consent_conflicting_and_protection(client):
    h = auth(client)
    case, ro = _zoned_setup(client, h)
    assert ro["mode"] == "ZONED"
    zones = {z["name"]: z for z in ro["zones"]}
    assert zones["里衬"]["protection_scope"]  # 争议部位默认保护
    # 前片同意、里衬拒绝：意见相反可共存
    client.post(f"/api/aftersales/zones/{zones['前片']['id']}/consent", headers=h,
                json={"customer_name": "王五"})
    client.post(f"/api/aftersales/zones/{zones['里衬']['id']}/refuse", headers=h,
                json={"customer_name": "王五", "reason": "担心褪色，里衬暂不处理"})
    detail = client.get(f"/api/aftersales/cases/{case['id']}", headers=h).json()
    z = {x["name"]: x for x in detail["remedy_orders"][0]["zones"]}
    assert z["前片"]["consent_status"] == "CONSENTED"
    assert z["里衬"]["consent_status"] == "REFUSED"
    # 前片可开工；里衬（拒绝）不可开工
    r = client.post(f"/api/aftersales/remedy-orders/{ro['id']}/segments/start", headers=h,
                    json={"zone_id": z["前片"]["id"]})
    assert r.status_code == 200
    r = client.post(f"/api/aftersales/remedy-orders/{ro['id']}/segments/start", headers=h,
                    json={"zone_id": z["里衬"]["id"]})
    # 已有一个进行中处理段（共用工位）或被保护；无论哪种都不可开工
    assert r.status_code == 409


def test_zoned_requires_independent_zones(client):
    h = auth(client)
    _, garments = make_delivered(client, h, ["AS-IND"])
    case = open_case(client, h, garments[0]["id"])
    return_garment(client, h, case["id"])
    r = client.post(f"/api/aftersales/cases/{case['id']}/remedy-orders", headers=h, json={
        "mode": "ZONED",
        "zones": [
            {"name": "前片", "minutes": 10, "independent": True},
            {"name": "里衬", "minutes": 10, "independent": False},
        ],
    })
    assert r.status_code == 409 and "独立" in r.json()["detail"]


# =============== 8：排程比较数学（样例） ===============

def test_plan_math_front_panel_vs_lining(client):
    h = auth(client)
    # 第0分钟已接回；前片第0分钟同意；里衬第120分钟获同意；各10分钟；共用工位
    r = client.post("/api/aftersales/plan", headers=h, json={
        "return_sim": 0,
        "zones": [
            {"name": "前片", "minutes": 10, "consent_sim": 0, "disputed": False, "independent": True},
            {"name": "里衬", "minutes": 10, "consent_sim": 120, "disputed": True, "independent": True},
        ],
    })
    assert r.status_code == 200, r.text
    plan = r.json()
    # WHOLE：等齐同意（max(0, 120)=120）后依次处理至 140
    assert plan["whole"]["completion_sim"] == 140
    w_entries = {e["zone"]: e for e in plan["whole"]["entries"]}
    assert w_entries["前片"]["start_sim"] == 120
    assert w_entries["里衬"]["finish_sim"] == 140
    # ZONED：前片第 10 分钟完成；里衬获同意后做到 130
    z_entries = {e["zone"]: e for e in plan["zoned"]["entries"]}
    assert z_entries["前片"]["finish_sim"] == 10
    assert z_entries["里衬"]["start_sim"] == 120
    assert z_entries["里衬"]["finish_sim"] == 130
    assert plan["zoned"]["completion_sim"] == 130
    # 分区早 10 分钟完成，且必须提示不得默认同意里衬
    assert plan["delta_zoned_earlier_by"] == 10
    assert "默认同意" in plan["zoned"]["warning"]
    # 复验项差异：分区需逐区 + 整件复验
    assert any("分区" in x for x in plan["zoned"]["reverify_items"])
    assert any("整件复验" in x for x in plan["zoned"]["reverify_items"])


def test_plan_whole_when_not_independent(client):
    h = auth(client)
    plan = client.post("/api/aftersales/plan", headers=h, json={
        "return_sim": 0,
        "zones": [
            {"name": "前片", "minutes": 10, "consent_sim": 0, "independent": True},
            {"name": "里衬", "minutes": 10, "consent_sim": 120, "independent": False},
        ],
    }).json()
    assert plan["zoned"]["possible"] is False
    assert "独立" in plan["zoned"]["reason"]
    assert plan["whole"]["completion_sim"] == 140


# =============== 9：撤回尚未开始的同意 ===============

def test_withdraw_unstarted_consent_then_protected(client):
    h = auth(client)
    _, garments = make_delivered(client, h, ["AS-WD"])
    case = open_case(client, h, garments[0]["id"])
    return_garment(client, h, case["id"])
    ro = client.post(f"/api/aftersales/cases/{case['id']}/remedy-orders", headers=h, json={
        "mode": "ZONED",
        "zones": [{"name": "前片", "minutes": 10, "independent": True},
                  {"name": "里衬", "minutes": 10, "disputed": True, "independent": True}],
    }).json()
    zones = {z["name"]: z for z in ro["zones"]}
    client.post(f"/api/aftersales/zones/{zones['里衬']['id']}/consent", headers=h,
                json={"customer_name": "王五"})
    # 撤回里衬尚未开始的同意
    r = client.post(f"/api/aftersales/zones/{zones['里衬']['id']}/withdraw", headers=h,
                    json={"customer_name": "王五"})
    assert r.status_code == 200
    z = {x["name"]: x for x in r.json()["zones"]}
    assert z["里衬"]["consent_status"] == "WITHDRAWN"
    assert z["里衬"]["protection_scope"]  # 标出保护范围
    # 撤回后里衬不可开工
    r = client.post(f"/api/aftersales/remedy-orders/{ro['id']}/segments/start", headers=h,
                    json={"zone_id": zones["里衬"]["id"]})
    assert r.status_code == 409


def test_cannot_withdraw_after_started(client):
    h = auth(client)
    _, garments = make_delivered(client, h, ["AS-WD2"])
    case = open_case(client, h, garments[0]["id"])
    return_garment(client, h, case["id"])
    ro = client.post(f"/api/aftersales/cases/{case['id']}/remedy-orders", headers=h, json={
        "mode": "ZONED", "zones": [{"name": "前片", "minutes": 10, "independent": True}],
    }).json()
    zid = ro["zones"][0]["id"]
    client.post(f"/api/aftersales/zones/{zid}/consent", headers=h, json={"customer_name": "王五"})
    client.post(f"/api/aftersales/remedy-orders/{ro['id']}/segments/start", headers=h,
                json={"zone_id": zid})
    r = client.post(f"/api/aftersales/zones/{zid}/withdraw", headers=h, json={"customer_name": "王五"})
    assert r.status_code == 409  # 已开始处理，事实已发生不能撤回覆盖


# =============== 4 & 10：复洗保留历史事实、再次不合格追加新段 ===============

def test_rework_keeps_history_and_appends_segment(client):
    h = auth(client)
    _, garments = make_delivered(client, h, ["AS-HIST"])
    case = open_case(client, h, garments[0]["id"])
    return_garment(client, h, case["id"])
    ro = client.post(f"/api/aftersales/cases/{case['id']}/remedy-orders", headers=h,
                     json={"mode": "ZONED",
                           "zones": [{"name": "前片", "minutes": 10, "independent": True}]}).json()
    zid = ro["zones"][0]["id"]
    client.post(f"/api/aftersales/zones/{zid}/consent", headers=h, json={"customer_name": "王五"})
    seg1 = client.post(f"/api/aftersales/remedy-orders/{ro['id']}/segments/start", headers=h,
                       json={"zone_id": zid}).json()
    client.post("/api/sim/tick", json={"minutes": 10}, headers=h)
    client.post(f"/api/aftersales/segments/{seg1['id']}/finish", headers=h)
    # 第一次复验不合格
    client.post(f"/api/aftersales/segments/{seg1['id']}/reverify", headers=h, json={"result": "FAIL"})
    # 再次处理 → 新段 attempt_no=2，旧段保留
    seg2 = client.post(f"/api/aftersales/remedy-orders/{ro['id']}/segments/start", headers=h,
                       json={"zone_id": zid}).json()
    assert seg2["attempt_no"] == 2
    detail = client.get(f"/api/aftersales/cases/{case['id']}", headers=h).json()
    segs = detail["remedy_orders"][0]["segments"]
    assert len(segs) == 2
    assert segs[0]["attempt_no"] == 1 and segs[0]["status"] == "DONE"
    assert segs[0]["verify_result"] == "FAIL"
    assert segs[1]["attempt_no"] == 2
    # 旧段的历史事实（实际起止）未被覆盖
    assert segs[0]["actual_finish_sim"] is not None


# =============== 16：分区完工后仍要整件复验 + 顾客结果确认 ===============
def test_whole_rework_appends_history(client):
    """整件模式一次不合格后再复洗：旧整件段保留，追加新段；整件复验仅看最近段。"""
    h = auth(client)
    _, garments = make_delivered(client, h, ["AS-WHOLE-HIST"])
    case = open_case(client, h, garments[0]["id"])
    return_garment(client, h, case["id"])
    ro = client.post(f"/api/aftersales/cases/{case['id']}/remedy-orders", headers=h,
                     json={"mode": "WHOLE"}).json()
    client.post(f"/api/aftersales/remedy-orders/{ro['id']}/consent-whole", headers=h,
                json={"customer_name": "王五"})
    seg1 = client.post(f"/api/aftersales/remedy-orders/{ro['id']}/segments/start", headers=h, json={}).json()
    client.post("/api/sim/tick", json={"minutes": seg1["minutes"]}, headers=h)
    client.post(f"/api/aftersales/segments/{seg1['id']}/finish", headers=h)
    client.post(f"/api/aftersales/remedy-orders/{ro['id']}/whole-reverify", headers=h,
                json={"result": "FAIL"})
    seg2 = client.post(f"/api/aftersales/remedy-orders/{ro['id']}/segments/start", headers=h, json={}).json()
    assert seg2["attempt_no"] == 2
    # 处理未结束不能整件复验
    r = client.post(f"/api/aftersales/remedy-orders/{ro['id']}/whole-reverify", headers=h,
                    json={"result": "PASS"})
    assert r.status_code == 409
    client.post("/api/sim/tick", json={"minutes": seg2["minutes"]}, headers=h)
    client.post(f"/api/aftersales/segments/{seg2['id']}/finish", headers=h)
    detail = client.get(f"/api/aftersales/cases/{case['id']}", headers=h).json()
    segs = detail["remedy_orders"][0]["segments"]
    assert len(segs) == 2 and segs[0]["attempt_no"] == 1 and segs[1]["attempt_no"] == 2
    # 整件模式的处理段不能走分区复验
    r = client.post(f"/api/aftersales/segments/{seg2['id']}/reverify", headers=h, json={"result": "PASS"})
    assert r.status_code == 409
    r = client.post(f"/api/aftersales/remedy-orders/{ro['id']}/whole-reverify", headers=h,
                    json={"result": "PASS"})
    assert r.status_code == 200 and r.json()["status"] == "DONE"


def test_zoned_then_whole_reverify_and_result(client):
    h = auth(client)
    case, ro = _zoned_setup(client, h, tag="AS-WR")
    zones = {z["name"]: z for z in ro["zones"]}
    client.post(f"/api/aftersales/zones/{zones['前片']['id']}/consent", headers=h,
                json={"customer_name": "王五"})
    client.post(f"/api/aftersales/zones/{zones['里衬']['id']}/refuse", headers=h,
                json={"customer_name": "王五", "reason": "褪色风险，暂不处理"})
    seg = client.post(f"/api/aftersales/remedy-orders/{ro['id']}/segments/start", headers=h,
                      json={"zone_id": zones["前片"]["id"]}).json()
    client.post("/api/sim/tick", json={"minutes": 10}, headers=h)
    client.post(f"/api/aftersales/segments/{seg['id']}/finish", headers=h)
    client.post(f"/api/aftersales/segments/{seg['id']}/reverify", headers=h, json={"result": "PASS"})
    # 整件复验通过
    r = client.post(f"/api/aftersales/remedy-orders/{ro['id']}/whole-reverify", headers=h,
                    json={"result": "PASS"})
    assert r.status_code == 200 and r.json()["status"] == "DONE"
    # 顾客处理结果确认
    r = client.post(f"/api/aftersales/cases/{case['id']}/result-confirm", headers=h,
                    json={"customer_name": "王五", "note": "接受前片处理结果"})
    assert r.status_code == 200


# =============== 13 & 14：补偿、回执未知、严格结案 ===============

def _drive_to_done(client, h, tag="AS-CLOSE"):
    _, garments = make_delivered(client, h, [tag])
    case = open_case(client, h, garments[0]["id"])
    return_garment(client, h, case["id"])
    ro = client.post(f"/api/aftersales/cases/{case['id']}/remedy-orders", headers=h,
                     json={"mode": "WHOLE", "free_basis": "一次不合格后免费整件复洗"}).json()
    client.post(f"/api/aftersales/remedy-orders/{ro['id']}/consent-whole", headers=h,
                json={"customer_name": "王五"})
    seg = client.post(f"/api/aftersales/remedy-orders/{ro['id']}/segments/start", headers=h, json={}).json()
    client.post("/api/sim/tick", json={"minutes": seg["minutes"]}, headers=h)
    client.post(f"/api/aftersales/segments/{seg['id']}/finish", headers=h)
    client.post(f"/api/aftersales/remedy-orders/{ro['id']}/whole-reverify", headers=h,
                json={"result": "PASS"})
    client.post(f"/api/aftersales/cases/{case['id']}/result-confirm", headers=h,
                json={"customer_name": "王五", "note": "接受"})
    return case


def test_close_requires_all_conditions(client):
    h = auth(client)
    case = _drive_to_done(client, h)
    cid = case["id"]
    # 仅“已沟通”不够：此时实物未归还
    r = client.post(f"/api/aftersales/cases/{cid}/close", headers=h, json={"note": "已沟通"})
    assert r.status_code == 409
    checks = client.get(f"/api/aftersales/cases/{cid}", headers=h).json()["close_readiness"]["checks"]
    keys = {c["key"]: c["ok"] for c in checks}
    assert keys["remedy_complete"] is True
    assert keys["customer_result"] is True
    assert keys["handback"] is False
    # 归还后仍须处理款项（未提补偿=无需补偿，可结案）
    client.post(f"/api/aftersales/cases/{cid}/handback", headers=h, json={})
    r = client.post(f"/api/aftersales/cases/{cid}/close", headers=h, json={})
    assert r.status_code == 200
    assert r.json()["status"] == "CLOSED"


def test_compensation_receipt_unknown_blocks_close(client):
    h = auth(client)
    case = _drive_to_done(client, h, tag="AS-COMP")
    cid = case["id"]
    client.post(f"/api/aftersales/cases/{cid}/handback", headers=h, json={})
    # 提出退款（金额/接受人登记）
    comp = client.post(f"/api/aftersales/cases/{cid}/compensation", headers=h, json={
        "type": "REFUND", "amount": 88.0, "recipient": "王五", "note": "退首次费用"}).json()
    assert comp["status"] == "PROPOSED"
    # 未人工确认不能付款（质检结论不直接触发付款）
    r = client.post(f"/api/aftersales/compensations/{comp['id']}/pay", headers=h,
                    json={"receipt_known": True})
    assert r.status_code == 409
    # 人工确认
    client.post(f"/api/aftersales/compensations/{comp['id']}/confirm", headers=h,
                json={"confirmed_by": "店长"})
    # 回执未知 → 不可结案
    client.post(f"/api/aftersales/compensations/{comp['id']}/pay", headers=h,
                json={"receipt_known": False, "receipt_note": "已转账但回执未回"})
    r = client.post(f"/api/aftersales/cases/{cid}/close", headers=h, json={})
    assert r.status_code == 409
    checks = client.get(f"/api/aftersales/cases/{cid}", headers=h).json()["close_readiness"]["checks"]
    comp_check = next(c for c in checks if c["key"] == "compensation")
    assert comp_check["ok"] is False
    # 事后补登记回执 → 可结案
    r = client.post(f"/api/aftersales/compensations/{comp['id']}/confirm-receipt", headers=h,
                    json={"receipt_note": "回执已补登记"})
    assert r.status_code == 200 and r.json()["status"] == "PAID"
    r = client.post(f"/api/aftersales/cases/{cid}/close", headers=h, json={})
    assert r.status_code == 200


def test_compensation_paid_allows_close(client):
    h = auth(client)
    case = _drive_to_done(client, h, tag="AS-COMP2")
    cid = case["id"]
    client.post(f"/api/aftersales/cases/{cid}/handback", headers=h, json={})
    comp = client.post(f"/api/aftersales/cases/{cid}/compensation", headers=h, json={
        "type": "COMPENSATION", "amount": 30.0, "recipient": "王五"}).json()
    client.post(f"/api/aftersales/compensations/{comp['id']}/confirm", headers=h,
                json={"confirmed_by": "店长"})
    client.post(f"/api/aftersales/compensations/{comp['id']}/pay", headers=h,
                json={"receipt_known": True, "receipt_note": "已转账，回执已回"})
    r = client.post(f"/api/aftersales/cases/{cid}/close", headers=h, json={})
    assert r.status_code == 200 and r.json()["status"] == "CLOSED"


# =============== 15 & 订单责任：售后不掩盖订单完成、免费依据独立 ===============

def test_aftersales_blocks_order_completion_until_closed(client):
    h = auth(client)
    order, garments = make_delivered(client, h, ["AS-ORD"])
    # 首次交付后订单已 COMPLETED
    d = client.get(f"/api/orders/{order['id']}", headers=h).json()
    assert d["status"] == "COMPLETED"
    case = open_case(client, h, garments[0]["id"])
    d = client.get(f"/api/orders/{order['id']}", headers=h).json()
    assert d["status"] != "COMPLETED"
    assert d["open_aftersales_count"] == 1
    # 免费复洗依据与首次付款快照独立保存
    return_garment(client, h, case["id"])
    ro = client.post(f"/api/aftersales/cases/{case['id']}/remedy-orders", headers=h,
                     json={"mode": "WHOLE", "free_basis": "一次不合格后免费复洗（依据：首检质检记录 #x）"}).json()
    assert ro["free_of_charge"] is True
    assert "免费复洗" in ro["free_basis"]
    assert ro["paid_snapshot"] == 88.0
    assert ro["package_uses_snapshot"] == 1


def test_role_guards(client):
    # 机台员不能登记投诉（须收衣员）
    op = auth(client, "operator", "operator123")
    _, garments = make_delivered(client, auth(client), ["AS-ROLE"])
    r = client.post("/api/aftersales/cases", headers=op,
                    json={"garment_id": garments[0]["id"], "complaint": "x"})
    assert r.status_code == 403
