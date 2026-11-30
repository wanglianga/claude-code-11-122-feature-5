"""售后（交付后投诉）领域服务。

设计要点（与首次服务严格分离，不改写首洗记录）：
- 售后案件关联“原衣物身份 + 首次交付”快照；首洗的批次/机台运行/取衣/质检一律不改动。
- 顾客照片（CUSTOMER）与门店收衣当时照片（STORE_AT_TIME）分别留存；
  两方照片差异只登记为“核查依据”，系统固定 responsibility_determined=False，
  不自动裁定责任或真实损坏原因。
- 每次补救有独立作业身份（RemedyOrder），免费复洗依据单独记录；
  首次已消耗的套餐次数/付款以快照保留，不复算、不覆盖。
- 衣物只有实际回店（return_status=RETURNED）后才能开工；
  顾客暂留家中时开局/上工一律拒绝（不记机内）。
- 合同允许两种可执行工单组织：
    WHOLE  ：等齐所有分区同意后整件一次复洗（少分段往返，但需等齐同意）；
    ZONED  ：仅在“各分区工艺相互独立 + 顾客明确授权”时，先处理无争议且已同意的分区，
             争议/未同意部位标出保护范围暂不处理，完工后仍需分区复验 + 整件复验。
  绝不能为了提早开工而默认同意尚未答复的部位。
- 处理段（RemedySegment）追加式记录“已经发生的事实”，复洗不合格重新处理时
  保留旧段并新增下一段（attempt_no+1），不覆盖历史。
- 结案必须同时满足：补救完成（整件复验通过）+ 顾客处理结果确认 + 实物已归还顾客 +
  承诺款项状态已确认（无补偿或已付款且回执已知）。不得凭“已沟通”关闭。
"""
import json

from fastapi import HTTPException
from sqlalchemy.orm import Session

from .clock import sim_now
from .events import log_event
from .models import (
    CASE_AWAITING_CONSENT, CASE_AWAITING_RESULT, CASE_AWAITING_RETURN, CASE_CLOSED,
    CASE_CONSENT_WITHDRAWN, CASE_OPEN, CASE_REMEDY_DONE, CASE_REMEDY_IN_PROGRESS,
    CASE_RETURNED, CASE_SETTLING,
    COMP_CONFIRMED, COMP_NONE, COMP_PAID, COMP_PROPOSED, COMP_RECEIPT_UNKNOWN,
    Compensation, Customer,
    G_DELIVERED,
    HANDBACK_HANDED, HANDBACK_NOT_HANDED, HANDBACK_PENDING_CUSTOMER,
    AfterSalesCase, AfterSalesPhoto, Garment, Order, Pickup, PickupItem,
    REMEDY_WHOLE, REMEDY_ZONED,
    RETURN_NOT_RETURNED, RETURN_RETURNED,
    RO_AWAITING_CONSENT, RO_CANCELLED, RO_CONSENTED, RO_DONE, RO_IN_PROGRESS,
    RemedyOrder, RemedySegment, RemedyZone, ReturnVerification,
    SEG_DONE, SEG_IN_PROGRESS,
    VERIFY_FAIL, VERIFY_PASS,
    ZC_CONSENTED, ZC_PENDING, ZC_REFUSED, ZC_WITHDRAWN,
    ZP_AWAITING_REVERIFY, ZP_DONE, ZP_IN_PROGRESS, ZP_NOT_STARTED, ZP_REVERIFY_FAILED,
)


# =====================================================================
# 序列化
# =====================================================================

def _photo_url(p: str | None) -> str | None:
    return f"/uploads/{p}" if p else None


def zone_dict(z: RemedyZone) -> dict:
    return {
        "id": z.id,
        "name": z.name,
        "description": z.description,
        "seq": z.seq,
        "minutes": z.minutes,
        "disputed": bool(z.disputed),
        "independent": bool(z.independent),
        "program": z.program and {"id": z.program.id, "name": z.program.name},
        "consent_status": z.consent_status,
        "consent_by": z.consent_by,
        "consent_sim": z.consent_sim,
        "withdraw_sim": z.withdraw_sim,
        "protection_scope": z.protection_scope,
        "process_status": z.process_status,
        "planned_start_sim": z.planned_start_sim,
        "planned_finish_sim": z.planned_finish_sim,
    }


def segment_dict(s: RemedySegment) -> dict:
    return {
        "id": s.id,
        "zone_id": s.zone_id,
        "zone_name": s.zone.name if s.zone else "整件",
        "attempt_no": s.attempt_no,
        "program": s.program and {"id": s.program.id, "name": s.program.name},
        "minutes": s.minutes,
        "planned_start_sim": s.planned_start_sim,
        "planned_finish_sim": s.planned_finish_sim,
        "actual_start_sim": s.actual_start_sim,
        "actual_finish_sim": s.actual_finish_sim,
        "status": s.status,
        "verify_result": s.verify_result,
        "worker": s.worker,
    }


def remedy_order_dict(db: Session, ro: RemedyOrder) -> dict:
    zones = (
        db.query(RemedyZone)
        .filter_by(remedy_order_id=ro.id)
        .order_by(RemedyZone.seq, RemedyZone.id)
        .all()
    )
    segs = (
        db.query(RemedySegment)
        .filter_by(remedy_order_id=ro.id)
        .order_by(RemedySegment.id)
        .all()
    )
    return {
        "id": ro.id,
        "code": ro.code,
        "case_id": ro.case_id,
        "mode": ro.mode,
        "status": ro.status,
        "free_of_charge": bool(ro.free_of_charge),
        "free_basis": ro.free_basis,
        "paid_snapshot": ro.paid_snapshot,
        "package_uses_snapshot": ro.package_uses_snapshot,
        "whole_consent_status": ro.whole_consent_status,
        "whole_consent_by": ro.whole_consent_by,
        "whole_consent_sim": ro.whole_consent_sim,
        "protection_scope": ro.protection_scope,
        "whole_reverify_result": ro.whole_reverify_result,
        "whole_reverify_by": ro.whole_reverify_by,
        "whole_reverify_sim": ro.whole_reverify_sim,
        "planned_finish_sim": ro.planned_finish_sim,
        "note": ro.note,
        "created_sim": ro.created_sim,
        "zones": [zone_dict(z) for z in zones],
        "segments": [segment_dict(s) for s in segs],
    }


def compensation_dict(db: Session, c: Compensation | None) -> dict | None:
    if not c:
        return None
    return {
        "id": c.id,
        "type": c.type,
        "amount": c.amount,
        "recipient": c.recipient,
        "status": c.status,
        "note": c.note,
        "proposed_by": c.proposed_by,
        "proposed_sim": c.proposed_sim,
        "confirmed_by": c.confirmed_by,
        "confirmed_sim": c.confirmed_sim,
        "paid_sim": c.paid_sim,
        "receipt_note": c.receipt_note,
    }


def case_summary(db: Session, c: AfterSalesCase) -> dict:
    g = db.get(Garment, c.garment_id)
    o = db.get(Order, c.order_id)
    return {
        "id": c.id,
        "code": c.code,
        "order_id": c.order_id,
        "order_code": o.code if o else None,
        "garment_id": c.garment_id,
        "garment_tag": g.tag if g else None,
        "garment_description": g.description if g else None,
        "customer": db.get(Customer, o.customer_id).name if o else None,
        "complaint": c.complaint,
        "status": c.status,
        "return_status": c.return_status,
        "returned_sim": c.returned_sim,
        "handback_status": c.handback_status,
        "handback_sim": c.handback_sim,
        "first_pickup_id": c.first_pickup_id,
        "first_delivered_sim": c.first_delivered_sim,
        "customer_result_confirmed_by": c.customer_result_confirmed_by,
        "customer_result_confirmed_sim": c.customer_result_confirmed_sim,
        "created_by": c.created_by,
        "created_sim": c.created_sim,
        "closed_sim": c.closed_sim,
    }


def case_detail(db: Session, c: AfterSalesCase) -> dict:
    data = case_summary(db, c)
    g = db.get(Garment, c.garment_id)
    data["garment"] = {
        "id": g.id,
        "tag": g.tag,
        "description": g.description,
        "fabric": g.fabric,
        "color": g.color,
        "damage_notes": g.damage_notes,
        "stain_estimate": g.stain_estimate,
        "store_photo_url": _photo_url(g.photo_path),
        "status": g.status,
    }
    data["original_service"] = {
        "paid_amount": c.original_paid_amount,
        "package_uses": c.original_package_uses,
        "charge_note": c.original_charge_note,
        "first_pickup_id": c.first_pickup_id,
        "first_delivered_sim": c.first_delivered_sim,
        "note": "首次服务的批次/机台/取衣/质检记录均保持原样，补救不改写首洗事实。",
    }
    photos = (
        db.query(AfterSalesPhoto)
        .filter_by(case_id=c.id)
        .order_by(AfterSalesPhoto.id)
        .all()
    )
    data["photos"] = {
        "customer": [
            {"id": p.id, "url": _photo_url(p.path), "note": p.note,
             "uploaded_by": p.uploaded_by, "uploaded_sim": p.uploaded_sim}
            for p in photos if p.source == "CUSTOMER"
        ],
        "store_at_time": [
            {"id": p.id, "url": _photo_url(p.path), "note": p.note,
             "uploaded_by": p.uploaded_by, "uploaded_sim": p.uploaded_sim}
            for p in photos if p.source == "STORE_AT_TIME"
        ],
    }
    rv = (
        db.query(ReturnVerification)
        .filter_by(case_id=c.id)
        .order_by(ReturnVerification.id.desc())
        .first()
    )
    data["return_verification"] = rv and {
        "id": rv.id,
        "return_condition": rv.return_condition,
        "differences": rv.differences,
        "tag_intact": bool(rv.tag_intact),
        "responsibility_determined": bool(rv.responsibility_determined),
        "verified_by": rv.verified_by,
        "verified_sim": rv.verified_sim,
        "note": "差异仅为核查依据，系统不自动裁定责任或真实损坏原因。",
    }
    remedy_orders = (
        db.query(RemedyOrder)
        .filter_by(case_id=c.id)
        .order_by(RemedyOrder.id)
        .all()
    )
    data["remedy_orders"] = [remedy_order_dict(db, ro) for ro in remedy_orders]
    comp = (
        db.query(Compensation)
        .filter_by(case_id=c.id)
        .order_by(Compensation.id.desc())
        .first()
    )
    data["compensation"] = compensation_dict(db, comp)
    data["customer_result"] = {
        "confirmed_by": c.customer_result_confirmed_by,
        "confirmed_sim": c.customer_result_confirmed_sim,
        "note": c.customer_result_note,
    }
    data["close_readiness"] = close_readiness(db, c)
    return data


# =====================================================================
# 结案前置条件
# =====================================================================

def _remedy_complete(db: Session, c: AfterSalesCase) -> tuple[bool, str]:
    orders = (
        db.query(RemedyOrder)
        .filter_by(case_id=c.id)
        .filter(RemedyOrder.status != RO_CANCELLED)
        .order_by(RemedyOrder.id.desc())
        .all()
    )
    if not orders:
        return False, "尚无补救工单"
    ro = orders[0]
    if ro.whole_reverify_result != VERIFY_PASS:
        return False, "整件复验尚未通过"
    zones = db.query(RemedyZone).filter_by(remedy_order_id=ro.id).all()
    for z in zones:
        if z.consent_status in (ZC_REFUSED, ZC_WITHDRAWN):
            continue  # 已拒绝/撤回：保护部位，不处理
        if z.process_status != ZP_DONE:
            return False, f"分区「{z.name}」尚未处理复验完成"
    return True, "补救完成"


def close_readiness(db: Session, c: AfterSalesCase) -> dict:
    remedy_ok, remedy_msg = _remedy_complete(db, c)
    result_ok = c.customer_result_confirmed_by is not None
    handback_ok = c.handback_status == HANDBACK_HANDED
    comp = (
        db.query(Compensation)
        .filter_by(case_id=c.id)
        .order_by(Compensation.id.desc())
        .first()
    )
    if comp is None or comp.status == COMP_NONE:
        comp_ok, comp_msg = True, "无需补偿/退款"
    elif comp.status == COMP_PAID:
        comp_ok, comp_msg = True, "已付款且回执已知"
    elif comp.status == COMP_RECEIPT_UNKNOWN:
        comp_ok, comp_msg = False, "已声称付款但回执未知"
    elif comp.status == COMP_CONFIRMED:
        comp_ok, comp_msg = False, "款项已人工确认但尚未付款"
    elif comp.status == COMP_PROPOSED:
        comp_ok, comp_msg = False, "补偿尚未人工确认"
    else:
        comp_ok, comp_msg = False, f"款项状态 {comp.status}"
    checks = [
        {"key": "remedy_complete", "ok": remedy_ok, "label": "补救完成（整件复验通过）", "detail": remedy_msg},
        {"key": "customer_result", "ok": result_ok, "label": "顾客已确认处理结果",
         "detail": "已确认" if result_ok else "待顾客确认处理结果"},
        {"key": "handback", "ok": handback_ok, "label": "实物已归还顾客",
         "detail": "已归还" if handback_ok else "实物尚未归还顾客"},
        {"key": "compensation", "ok": comp_ok, "label": "承诺款项状态已确认", "detail": comp_msg},
    ]
    return {"ok": all(x["ok"] for x in checks), "checks": checks,
            "blocked_by": [x["key"] for x in checks if not x["ok"]]}


# =====================================================================
# 售后案件创建 / 回店核验
# =====================================================================

def _first_delivery(db: Session, garment: Garment) -> tuple[int | None, float | None]:
    item = db.query(PickupItem).filter_by(garment_id=garment.id).first()
    if item:
        return item.pickup_id, item.delivered_sim
    return garment.delivered_pickup_id, None


def recompute_order_status(db: Session, order: Order) -> None:
    """订单完成只能由“无未完成责任”推导：未交付衣物或未结案售后都算未完成。"""
    outstanding = (
        db.query(Garment)
        .filter(Garment.order_id == order.id, Garment.status.notin_(["DELIVERED", "WITHDRAWN"]))
        .count()
    )
    open_cases = (
        db.query(AfterSalesCase)
        .filter(AfterSalesCase.order_id == order.id, AfterSalesCase.status != CASE_CLOSED)
        .count()
    )
    if outstanding == 0 and open_cases == 0:
        if order.status != "COMPLETED":
            order.status = "COMPLETED"
    elif open_cases:
        # 存在未结案售后：订单不得显示为已完成
        if order.status == "COMPLETED":
            order.status = "AFTERSALES"
    db.flush()


def create_case(
    db: Session, garment: Garment, complaint: str, actor: str,
    original_paid_amount: float = 0.0, original_package_uses: int = 0,
    original_charge_note: str = "",
) -> AfterSalesCase:
    if garment.status != G_DELIVERED:
        raise HTTPException(409, "只有已交付顾客的衣物才能发起售后（污渍投诉发生在取回后）")
    existing = (
        db.query(AfterSalesCase)
        .filter_by(garment_id=garment.id)
        .filter(AfterSalesCase.status != CASE_CLOSED)
        .count()
    )
    if existing:
        raise HTTPException(409, "该衣物已有未结案的售后案件，请勿重复提交同一投诉")
    pickup_id, delivered_sim = _first_delivery(db, garment)
    if delivered_sim is None and pickup_id is None:
        raise HTTPException(409, "未能关联首次交付记录，无法建立售后")
    n = db.query(AfterSalesCase).count() + 1
    code = f"AS-{n:04d}"
    while db.query(AfterSalesCase).filter_by(code=code).count():
        n += 1
        code = f"AS-{n:04d}"
    case = AfterSalesCase(
        code=code, order_id=garment.order_id, garment_id=garment.id,
        first_pickup_id=pickup_id, first_delivered_sim=delivered_sim,
        complaint=complaint, status=CASE_AWAITING_RETURN,
        return_status=RETURN_NOT_RETURNED, handback_status=HANDBACK_NOT_HANDED,
        original_paid_amount=original_paid_amount,
        original_package_uses=original_package_uses,
        original_charge_note=original_charge_note,
        created_by=actor, created_sim=sim_now(db),
    )
    db.add(case)
    db.flush()
    # 门店收衣当时照片：自动快照原衣物外观照片，与顾客照片分列留存
    if garment.photo_path:
        db.add(AfterSalesPhoto(
            case_id=case.id, source="STORE_AT_TIME", path=garment.photo_path,
            note="门店收衣当时照片（快照）", uploaded_by=actor, uploaded_sim=sim_now(db),
        ))
    log_event(db, actor, "AFTERSALES_CASE_CREATE",
              f"售后案件 {code}：衣物 {garment.tag} 投诉「{complaint or '未填写'}」，关联首次交付 #{pickup_id}",
              order_id=garment.order_id, garment_id=garment.id)
    recompute_order_status(db, db.get(Order, garment.order_id))
    return case


def add_photo(db: Session, case: AfterSalesCase, source: str, path: str,
              note: str, actor: str) -> AfterSalesPhoto:
    if source not in ("CUSTOMER", "STORE_AT_TIME"):
        raise HTTPException(400, "照片来源须为 CUSTOMER 或 STORE_AT_TIME")
    p = AfterSalesPhoto(
        case_id=case.id, source=source, path=path, note=note,
        uploaded_by=actor, uploaded_sim=sim_now(db),
    )
    db.add(p)
    db.flush()
    log_event(db, actor, "AFTERSALES_PHOTO",
              f"售后案件 {case.code} 上传{'顾客' if source == 'CUSTOMER' else '门店当时'}照片",
              order_id=case.order_id, garment_id=case.garment_id)
    return p


def record_return(db: Session, case: AfterSalesCase, return_condition: str,
                  differences: str, tag_intact: bool, actor: str) -> ReturnVerification:
    if case.return_status == RETURN_RETURNED:
        raise HTTPException(409, "实物已登记回店，无需重复核验")
    now = sim_now(db)
    rv = ReturnVerification(
        case_id=case.id, return_condition=return_condition, differences=differences,
        tag_intact=1 if tag_intact else 0, responsibility_determined=0,
        verified_by=actor, verified_sim=now,
    )
    db.add(rv)
    case.return_status = RETURN_RETURNED
    case.returned_sim = now
    case.status = CASE_RETURNED
    log_event(db, actor, "AFTERSALES_RETURN",
              f"售后案件 {case.code} 实物已回店并核验；差异仅作核查依据，系统不自动裁定责任",
              order_id=case.order_id, garment_id=case.garment_id)
    db.flush()
    return rv


# =====================================================================
# 补救工单（独立作业身份）
# =====================================================================

def create_remedy_order(
    db: Session, case: AfterSalesCase, mode: str, actor: str,
    free_basis: str = "", note: str = "", zones: list[dict] | None = None,
) -> RemedyOrder:
    if case.return_status != RETURN_RETURNED:
        raise HTTPException(409, "衣物尚未实际回店并核验，不能开工/建立补救工单（顾客暂留家中不可记入处理）")
    if mode not in (REMEDY_WHOLE, REMEDY_ZONED):
        raise HTTPException(400, "补救模式须为 WHOLE 或 ZONED")
    zones = zones or []
    if mode == REMEDY_ZONED:
        if not zones:
            raise HTTPException(400, "分区补救须至少提供一个分区")
        bad = [z["name"] for z in zones if not z.get("independent", True)]
        if bad:
            raise HTTPException(
                409, "分区补救要求各分区工艺相互独立；存在不独立分区（"
                     + "、".join(bad) + "），请改用整件补救")
    if mode == REMEDY_WHOLE:
        zones = [z for z in zones if z.get("name")]
    n = db.query(RemedyOrder).count() + 1
    code = f"RW-{n:04d}"
    while db.query(RemedyOrder).filter_by(code=code).count():
        n += 1
        code = f"RW-{n:04d}"
    ro = RemedyOrder(
        code=code, case_id=case.id, mode=mode, status=RO_AWAITING_CONSENT,
        free_of_charge=1, free_basis=free_basis or "一次不合格后的免费复洗（依据单独记录）",
        paid_snapshot=case.original_paid_amount,
        package_uses_snapshot=case.original_package_uses,
        whole_consent_status=ZC_PENDING, note=note,
        created_by=actor, created_sim=sim_now(db),
    )
    db.add(ro)
    db.flush()
    for i, z in enumerate(zones, start=1):
        zr = RemedyZone(
            remedy_order_id=ro.id, name=z["name"],
            description=z.get("description", ""), seq=i,
            program_id=z.get("program_id"), minutes=int(z.get("minutes", 10)),
            disputed=1 if z.get("disputed") else 0,
            independent=1 if z.get("independent", True) else 0,
            consent_status=ZC_PENDING, process_status=ZP_NOT_STARTED,
        )
        if z.get("disputed"):
            zr.protection_scope = z.get("protection_scope") or "争议部位，未获顾客明确同意前暂不处理"
        db.add(zr)
    case.status = CASE_AWAITING_CONSENT
    log_event(db, actor, "REMEDY_ORDER_CREATE",
              f"案件 {case.code} 建立补救工单 {code}（{'整件' if mode == REMEDY_WHOLE else '分区'}，独立作业身份，免费依据单独记录）",
              order_id=case.order_id, garment_id=case.garment_id)
    db.flush()
    return ro


def consent_whole(db: Session, ro: RemedyOrder, customer_name: str) -> RemedyOrder:
    if ro.status != RO_AWAITING_CONSENT:
        raise HTTPException(409, f"补救工单状态 {ro.status} 不能整件同意")
    ro.whole_consent_status = ZC_CONSENTED
    ro.whole_consent_by = customer_name
    ro.whole_consent_sim = sim_now(db)
    ro.status = RO_CONSENTED
    ro.case.status = CASE_REMEDY_IN_PROGRESS
    log_event(db, customer_name, "REMEDY_WHOLE_CONSENT",
              f"顾客 {customer_name} 同意整件补救（工单 {ro.code}）",
              order_id=ro.case.order_id, garment_id=ro.case.garment_id)
    db.flush()
    return ro


def _zone(db: Session, zone_id: int) -> RemedyZone:
    z = db.get(RemedyZone, zone_id)
    if not z:
        raise HTTPException(404, "分区不存在")
    return z


def consent_zone(db: Session, z: RemedyZone, customer_name: str) -> RemedyZone:
    ro = z.remedy_order
    if ro.status not in (RO_AWAITING_CONSENT, RO_CONSENTED, RO_IN_PROGRESS):
        raise HTTPException(409, f"工单状态 {ro.status} 不能同意分区")
    if z.consent_status == ZC_CONSENTED:
        raise HTTPException(409, "该分区已同意")
    z.consent_status = ZC_CONSENTED
    z.consent_by = customer_name
    z.consent_sim = sim_now(db)
    z.protection_scope = ""
    ro.case.status = CASE_REMEDY_IN_PROGRESS
    log_event(db, customer_name, "REMEDY_ZONE_CONSENT",
              f"顾客 {customer_name} 同意分区「{z.name}」处理（工单 {ro.code}）",
              order_id=ro.case.order_id, garment_id=ro.case.garment_id)
    db.flush()
    return z


def withdraw_zone_consent(db: Session, z: RemedyZone, customer_name: str) -> RemedyZone:
    if z.consent_status != ZC_CONSENTED:
        raise HTTPException(409, "该分区当前没有可撤回的同意")
    # 尚未开始处理的同意才可撤回；一旦处理中/已处理，事实已发生不能撤回覆盖
    if z.process_status != ZP_NOT_STARTED:
        raise HTTPException(409, "该分区已开始或已完成处理，已发生的处理事实不能撤回覆盖")
    if db.query(RemedySegment).filter_by(zone_id=z.id).count():
        raise HTTPException(409, "该分区已存在处理段记录，不能撤回同意")
    z.consent_status = ZC_WITHDRAWN
    z.withdraw_sim = sim_now(db)
    z.protection_scope = z.protection_scope or "顾客撤回了尚未开始的同意，该部位保护、暂不处理"
    z.remedy_order.case.status = CASE_CONSENT_WITHDRAWN
    log_event(db, customer_name, "REMEDY_ZONE_WITHDRAW",
              f"顾客 {customer_name} 撤回分区「{z.name}」尚未开始的同意",
              order_id=z.remedy_order.case.order_id, garment_id=z.remedy_order.case.garment_id)
    db.flush()
    return z


def refuse_zone(db: Session, z: RemedyZone, customer_name: str, reason: str = "") -> RemedyZone:
    if z.process_status != ZP_NOT_STARTED:
        raise HTTPException(409, "该分区已开始处理，不能改为拒绝")
    z.consent_status = ZC_REFUSED
    z.withdraw_sim = sim_now(db)
    z.protection_scope = reason or "顾客不同意该部位处理，标注保护范围、暂不处理"
    log_event(db, customer_name, "REMEDY_ZONE_REFUSE",
              f"顾客 {customer_name} 拒绝分区「{z.name}」处理：{z.protection_scope}",
              order_id=z.remedy_order.case.order_id, garment_id=z.remedy_order.case.garment_id)
    db.flush()
    return z


# =====================================================================
# 执行处理段
# =====================================================================

def _active_segment(db: Session, remedy_order_id: int) -> RemedySegment | None:
    return (
        db.query(RemedySegment)
        .filter_by(remedy_order_id=remedy_order_id, status=SEG_IN_PROGRESS)
        .first()
    )


def start_segment(db: Session, ro: RemedyOrder, zone_id: int | None, actor: str) -> RemedySegment:
    case = ro.case
    if case.return_status != RETURN_RETURNED:
        raise HTTPException(409, "衣物未实际回店，不能开工（顾客暂留家中不可记入处理/机内）")
    if ro.status in (RO_CANCELLED, RO_DONE):
        raise HTTPException(409, f"工单状态 {ro.status} 不能开工")
    if _active_segment(db, ro.id):
        raise HTTPException(409, "该工位已有进行中的处理段（共用一个工位，须先完成当前段）")
    now = sim_now(db)
    if ro.mode == REMEDY_WHOLE:
        if ro.whole_consent_status != ZC_CONSENTED:
            raise HTTPException(409, "整件补救须先获得顾客整件同意，不能为提早开工默认同意")
        if zone_id is not None:
            raise HTTPException(400, "整件补救不应指定分区")
        attempt = db.query(RemedySegment).filter_by(remedy_order_id=ro.id, zone_id=None).count() + 1
        seg = RemedySegment(
            remedy_order_id=ro.id, zone_id=None, attempt_no=attempt,
            minutes=_whole_minutes(db, ro),
            actual_start_sim=now, status=SEG_IN_PROGRESS, worker=actor,
            created_sim=now,
        )
        ro.status = RO_IN_PROGRESS
        case.status = CASE_REMEDY_IN_PROGRESS
        db.add(seg)
        log_event(db, actor, "REMEDY_SEGMENT_START",
                  f"工单 {ro.code} 整件补救第 {attempt} 次处理开始",
                  order_id=case.order_id, garment_id=case.garment_id)
        db.flush()
        return seg
    # ZONED
    if zone_id is None:
        raise HTTPException(400, "分区补救须指定分区")
    z = _zone(db, zone_id)
    if z.remedy_order_id != ro.id:
        raise HTTPException(400, "分区不属于该工单")
    if z.consent_status != ZC_CONSENTED:
        raise HTTPException(409, f"分区「{z.name}」未获顾客明确同意，不能开工（不得默认同意争议/未答复部位）")
    if not z.independent:
        raise HTTPException(409, f"分区「{z.name}」与其它区工艺不独立，不能单独分区处理")
    if z.process_status in (ZP_IN_PROGRESS, ZP_AWAITING_REVERIFY):
        raise HTTPException(409, f"分区「{z.name}」处理未结束")
    attempt = db.query(RemedySegment).filter_by(remedy_order_id=ro.id, zone_id=z.id).count() + 1
    seg = RemedySegment(
        remedy_order_id=ro.id, zone_id=z.id, attempt_no=attempt, minutes=z.minutes,
        actual_start_sim=now, status=SEG_IN_PROGRESS, worker=actor, created_sim=now,
    )
    z.process_status = ZP_IN_PROGRESS
    ro.status = RO_IN_PROGRESS
    case.status = CASE_REMEDY_IN_PROGRESS
    db.add(seg)
    log_event(db, actor, "REMEDY_SEGMENT_START",
              f"工单 {ro.code} 分区「{z.name}」第 {attempt} 次处理开始（{z.minutes} 分钟）",
              order_id=case.order_id, garment_id=case.garment_id)
    db.flush()
    return seg


def _whole_minutes(db: Session, ro: RemedyOrder) -> int:
    zones = db.query(RemedyZone).filter_by(remedy_order_id=ro.id).all()
    total = sum(z.minutes for z in zones) if zones else 0
    return total or 10


def finish_segment(db: Session, seg: RemedySegment, actor: str) -> RemedySegment:
    if seg.status != SEG_IN_PROGRESS:
        raise HTTPException(409, "该处理段不在进行中")
    now = sim_now(db)
    elapsed = now - (seg.actual_start_sim or now)
    if elapsed < seg.minutes:
        raise HTTPException(409, f"处理时长不足：已 {elapsed:.0f}/{seg.minutes} 分钟，不能结束")
    seg.actual_finish_sim = now
    seg.status = SEG_DONE
    if seg.zone:
        seg.zone.process_status = ZP_AWAITING_REVERIFY
    log_event(db, actor, "REMEDY_SEGMENT_FINISH",
              f"工单 #{seg.remedy_order_id} {'整件' if not seg.zone else '分区「'+seg.zone.name+'」'}第 {seg.attempt_no} 次处理完成，待复验",
              order_id=seg.remedy_order.case.order_id, garment_id=seg.remedy_order.case.garment_id)
    db.flush()
    return seg


def reverify_zone(db: Session, seg: RemedySegment, result: str, actor: str) -> RemedySegment:
    if seg.zone is None:
        raise HTTPException(409, "整件处理段请使用整件复验，不做分区复验")
    if seg.status != SEG_DONE:
        raise HTTPException(409, "该处理段尚未完成，不能复验")
    if seg.verify_result:
        raise HTTPException(409, "该处理段已复验")
    if result not in (VERIFY_PASS, VERIFY_FAIL):
        raise HTTPException(400, "复验结果须为 PASS 或 FAIL")
    seg.verify_result = result
    z = seg.zone
    if z is not None:
        if result == VERIFY_PASS:
            z.process_status = ZP_DONE
        else:
            z.process_status = ZP_REVERIFY_FAILED
    log_event(db, actor, "REMEDY_ZONE_REVERIFY",
              f"处理段 #{seg.id} 复验 {'通过' if result == VERIFY_PASS else '不合格（需再处理，旧段事实保留）'}",
              order_id=seg.remedy_order.case.order_id, garment_id=seg.remedy_order.case.garment_id)
    db.flush()
    return seg


def whole_reverify(db: Session, ro: RemedyOrder, result: str, actor: str) -> RemedyOrder:
    """分区完工后仍要整件复验。"""
    if result not in (VERIFY_PASS, VERIFY_FAIL):
        raise HTTPException(400, "整件复验结果须为 PASS 或 FAIL")
    if ro.mode == REMEDY_ZONED:
        for z in db.query(RemedyZone).filter_by(remedy_order_id=ro.id).all():
            if z.consent_status in (ZC_REFUSED, ZC_WITHDRAWN):
                continue
            if z.process_status != ZP_DONE:
                raise HTTPException(409, f"分区「{z.name}」尚未处理并复验通过，不能整件复验")
    else:
        if ro.whole_consent_status != ZC_CONSENTED:
            raise HTTPException(409, "整件补救须先获整件同意")
        active = _active_segment(db, ro.id)
        if active:
            raise HTTPException(409, "整件处理尚有进行中的处理段，不能整件复验")
        segs = (
            db.query(RemedySegment)
            .filter_by(remedy_order_id=ro.id, zone_id=None)
            .order_by(RemedySegment.attempt_no)
            .all()
        )
        if not segs:
            raise HTTPException(409, "整件处理尚未完成，不能整件复验")
        # 仅最近一次整件处理段已结束（且未被分段标注复验）时才可整件复验
        latest = segs[-1]
        if latest.status != SEG_DONE:
            raise HTTPException(409, "整件最近一次处理尚未结束，不能整件复验")
    now = sim_now(db)
    ro.whole_reverify_result = result
    ro.whole_reverify_by = actor
    ro.whole_reverify_sim = now
    if result == VERIFY_PASS:
        ro.status = RO_DONE
        ro.case.status = CASE_AWAITING_RESULT
        log_event(db, actor, "REMEDY_WHOLE_REVERIFY",
                  f"工单 {ro.code} 整件复验通过，待顾客确认处理结果",
                  order_id=ro.case.order_id, garment_id=ro.case.garment_id)
    else:
        ro.status = RO_IN_PROGRESS
        ro.case.status = CASE_REMEDY_IN_PROGRESS
        log_event(db, actor, "REMEDY_WHOLE_REVERIFY",
                  f"工单 {ro.code} 整件复验不合格，需继续处理",
                  order_id=ro.case.order_id, garment_id=ro.case.garment_id)
    db.flush()
    return ro


def confirm_customer_result(db: Session, case: AfterSalesCase, customer_name: str,
                            note: str, actor: str) -> AfterSalesCase:
    ro = (
        db.query(RemedyOrder)
        .filter_by(case_id=case.id)
        .filter(RemedyOrder.status != RO_CANCELLED)
        .order_by(RemedyOrder.id.desc())
        .first()
    )
    if not ro or ro.whole_reverify_result != VERIFY_PASS:
        raise HTTPException(409, "整件复验尚未通过，不能登记顾客处理结果确认")
    now = sim_now(db)
    case.customer_result_confirmed_by = customer_name
    case.customer_result_confirmed_sim = now
    case.customer_result_note = note
    case.status = CASE_SETTLING
    log_event(db, actor, "AFTERSALES_RESULT_CONFIRM",
              f"顾客 {customer_name} 确认案件 {case.code} 处理结果：{note or '无备注'}",
              order_id=case.order_id, garment_id=case.garment_id)
    db.flush()
    return case


# =====================================================================
# 补偿 / 归还 / 结案
# =====================================================================

def propose_compensation(db: Session, case: AfterSalesCase, type_: str, amount: float,
                         recipient: str, note: str, actor: str) -> Compensation:
    if type_ not in ("NONE", "REFUND", "COMPENSATION"):
        raise HTTPException(400, "补偿类型须为 NONE / REFUND / COMPENSATION")
    if type_ in ("REFUND", "COMPENSATION"):
        if amount <= 0:
            raise HTTPException(400, "退款/补偿金额须大于 0")
        if not recipient.strip():
            raise HTTPException(400, "须登记接受人（人工确认金额与接受人）")
    existing = (
        db.query(Compensation)
        .filter_by(case_id=case.id)
        .filter(Compensation.status.in_([COMP_PROPOSED, COMP_CONFIRMED, COMP_PAID, COMP_RECEIPT_UNKNOWN]))
        .first()
    )
    if existing:
        raise HTTPException(409, "该案件已有未处置的补偿/退款记录")
    now = sim_now(db)
    c = Compensation(
        case_id=case.id, type=type_, amount=amount if type_ != "NONE" else 0.0,
        recipient=recipient, note=note,
        status=COMP_PROPOSED if type_ != "NONE" else COMP_NONE,
        proposed_by=actor, proposed_sim=now,
    )
    db.add(c)
    db.flush()
    log_event(db, actor, "COMPENSATION_PROPOSE",
              f"案件 {case.code} 提出{('退款' if type_=='REFUND' else '补偿' if type_=='COMPENSATION' else '无需补偿')}"
              f" 金额 {c.amount} 接受人 {recipient}（待人工确认，质检结论不直接触发付款）",
              order_id=case.order_id, garment_id=case.garment_id)
    return c


def confirm_compensation(db: Session, c: Compensation, confirmed_by: str) -> Compensation:
    if c.status != COMP_PROPOSED:
        raise HTTPException(409, f"补偿状态 {c.status} 不能人工确认")
    if c.amount <= 0 or not (c.recipient or "").strip():
        raise HTTPException(400, "金额与接受人须齐全后才能确认")
    c.status = COMP_CONFIRMED
    c.confirmed_by = confirmed_by
    c.confirmed_sim = sim_now(db)
    log_event(db, confirmed_by, "COMPENSATION_CONFIRM",
              f"补偿 #{c.id} 经人工确认：金额 {c.amount} 接受人 {c.recipient}",
              order_id=c.case.order_id, garment_id=c.case.garment_id)
    db.flush()
    return c


def pay_compensation(db: Session, c: Compensation, receipt_known: bool,
                     receipt_note: str, actor: str) -> Compensation:
    if c.status != COMP_CONFIRMED:
        raise HTTPException(409, "补偿须先经人工确认金额与接受人，才能登记付款")
    now = sim_now(db)
    if receipt_known:
        c.status = COMP_PAID
        c.paid_sim = now
        c.receipt_note = receipt_note or "回执已知"
    else:
        c.status = COMP_RECEIPT_UNKNOWN
        c.paid_sim = now
        c.receipt_note = receipt_note or "已声称付款但回执未知"
    log_event(db, actor, "COMPENSATION_PAY",
              f"补偿 #{c.id} 登记付款，回执{'已知' if receipt_known else '未知（不可结案）'}",
              order_id=c.case.order_id, garment_id=c.case.garment_id)
    db.flush()
    return c


def confirm_receipt(db: Session, c: Compensation, receipt_note: str, actor: str) -> Compensation:
    """付款回执此前未知，事后补登记回执：仅允许把 RECEIPT_UNKNOWN 转为 PAID。"""
    if c.status != COMP_RECEIPT_UNKNOWN:
        raise HTTPException(409, f"补偿状态 {c.status} 无需补登记回执")
    c.status = COMP_PAID
    c.receipt_note = receipt_note or "回执已补登记"
    log_event(db, actor, "COMPENSATION_RECEIPT_CONFIRM",
              f"补偿 #{c.id} 付款回执已补登记，可参与结案",
              order_id=c.case.order_id, garment_id=c.case.garment_id)
    db.flush()
    return c


def handback(db: Session, case: AfterSalesCase, by: str, pending_customer: bool = False) -> AfterSalesCase:
    ro = (
        db.query(RemedyOrder)
        .filter_by(case_id=case.id)
        .filter(RemedyOrder.status != RO_CANCELLED)
        .order_by(RemedyOrder.id.desc())
        .first()
    )
    if not ro or ro.whole_reverify_result != VERIFY_PASS:
        raise HTTPException(409, "整件复验尚未通过，不能归还实物")
    if case.customer_result_confirmed_by is None:
        raise HTTPException(409, "须先取得顾客处理结果确认，才能归还实物")
    now = sim_now(db)
    if pending_customer:
        case.handback_status = HANDBACK_PENDING_CUSTOMER
        log_event(db, by, "AFTERSALES_HANDBACK_PENDING",
                  f"案件 {case.code} 待顾客取回实物（仍未完成归还）",
                  order_id=case.order_id, garment_id=case.garment_id)
    else:
        case.handback_status = HANDBACK_HANDED
        case.handback_sim = now
        case.handback_by = by
        log_event(db, by, "AFTERSALES_HANDBACK",
                  f"案件 {case.code} 实物已归还顾客",
                  order_id=case.order_id, garment_id=case.garment_id)
    db.flush()
    return case


def close_case(db: Session, case: AfterSalesCase, actor: str) -> AfterSalesCase:
    readiness = close_readiness(db, case)
    if not readiness["ok"]:
        labels = "；".join(c["label"] + "：" + c["detail"] for c in readiness["checks"] if not c["ok"])
        raise HTTPException(409, "尚不能结案（不得凭『已沟通』关闭）：" + labels)
    now = sim_now(db)
    case.status = CASE_CLOSED
    case.closed_by = actor
    case.closed_sim = now
    log_event(db, actor, "AFTERSALES_CLOSE",
              f"案件 {case.code} 结案：补救完成、实物归还、款项状态均已确认",
              order_id=case.order_id, garment_id=case.garment_id)
    recompute_order_status(db, db.get(Order, case.order_id))
    db.flush()
    return case


# =====================================================================
# 排程比较引擎（整件 vs 分区）
# =====================================================================

def plan_remedy(return_sim: float, zones: list[dict]) -> dict:
    """计算 WHOLE 与 ZONED 两种组织的完成时刻、交接与复验项。

    zones: [{name, minutes, consent_sim(可 None), disputed, independent}]
    假设一个共用工位（同一时刻只做一件事），接回与复验即时。
    """
    names = [z["name"] for z in zones]
    any_not_independent = any(not z.get("independent", True) for z in zones)

    def _fmt(t):
        return None if t is None else round(float(t), 2)

    # ---- WHOLE：等齐所有同意后，按顺序一次处理 ----
    consents = [z.get("consent_sim") for z in zones]
    if any(c is None for c in consents):
        whole_start = None
        whole_note_start = "需等齐全部部位同意后才能整件处理（不能为提早开工默认同意未答复部位）"
    else:
        whole_start = max([return_sim] + consents)
        whole_note_start = None
    whole_entries = []
    t = whole_start
    for z in zones:
        if t is None:
            whole_entries.append({"zone": z["name"], "start_sim": None,
                                  "finish_sim": None, "minutes": z["minutes"]})
            continue
        s = t
        f = s + z["minutes"]
        whole_entries.append({"zone": z["name"], "start_sim": _fmt(s), "finish_sim": _fmt(f),
                              "minutes": z["minutes"]})
        t = f
    whole_completion = whole_entries[-1]["finish_sim"] if whole_entries and whole_start is not None else None

    # ---- ZONED：已同意且独立的区先做；未答复/争议区保护、等同意后补做；共用一个工位 ----
    zoned_entries = []
    station_free = return_sim
    protected_at_start = []
    if any_not_independent:
        zoned_possible = False
        zoned_reason = "存在不独立分区，不能分区处理，必须整件同意后一次复洗"
    else:
        zoned_possible = True
        zoned_reason = None
        # 按 zone 顺序贪心：可开工时间 = max(归还, 该区同意时刻, 工位空闲)
        for z in zones:
            c = z.get("consent_sim")
            if c is None or z.get("disputed") and c is None:
                # 未同意：保护，不处理（记录保护范围）
                protected_at_start.append(z["name"])
                zoned_entries.append({
                    "zone": z["name"], "start_sim": None, "finish_sim": None,
                    "minutes": z["minutes"], "protected": True,
                    "protection_scope": "未获顾客明确同意前暂不处理，标注保护范围",
                })
                continue
            s = max(return_sim, float(c), station_free)
            f = s + z["minutes"]
            zoned_entries.append({"zone": z["name"], "start_sim": _fmt(s),
                                  "finish_sim": _fmt(f), "minutes": z["minutes"],
                                  "protected": False})
            station_free = f
    unfinished = [e for e in zoned_entries if e["start_sim"] is None]
    if zoned_possible:
        known = [e["finish_sim"] for e in zoned_entries if e["finish_sim"] is not None]
        zoned_completion = max(known) if known and not unfinished else None
    else:
        zoned_completion = None

    whole_plan = {
        "mode": REMEDY_WHOLE,
        "possible": whole_start is not None,
        "start_note": whole_note_start,
        "entries": whole_entries,
        "completion_sim": whole_completion,
        "handover": ("整件一次复洗后整件交接，无分区保护范围；但需等齐全部同意，分段往返少"
                     if whole_completion is not None else "等齐全部同意后才能整件交接"),
        "reverify_items": ["整件复验（整件一次）", "顾客处理结果确认"],
    }
    zoned_plan = {
        "mode": REMEDY_ZONED,
        "possible": zoned_possible,
        "reason": zoned_reason,
        "entries": zoned_entries,
        "completion_sim": zoned_completion,
        "protected_at_start": protected_at_start,
        "handover": ("已同意分区先处理并分区交接；未同意/争议部位标注保护范围、暂不交接处理"
                     if zoned_possible else "不可分区处理"),
        "reverify_items": ["各已处理分区逐区复验", "整件复验（分区完工后仍须整件复验）", "顾客处理结果确认"],
        "warning": "不得为了提早开工而默认同意尚未答复/争议部位的处理",
    }
    delta = None
    if whole_completion is not None and zoned_completion is not None:
        delta = round(whole_completion - zoned_completion, 2)
    return {
        "return_sim": _fmt(return_sim),
        "zones": [{"name": z["name"], "minutes": z["minutes"],
                   "consent_sim": _fmt(z.get("consent_sim")),
                   "disputed": bool(z.get("disputed")),
                   "independent": bool(z.get("independent", True))} for z in zones],
        "whole": whole_plan,
        "zoned": zoned_plan,
        "delta_zoned_earlier_by": delta,
        "conclusion": _conclusion(whole_completion, zoned_completion, protected_at_start,
                                  any_not_independent),
    }


def _conclusion(whole_c, zoned_c, protected, any_not_independent):
    if any_not_independent:
        return "工艺不独立：只能整件同意后一次复洗，分区模式不可用。"
    if whole_c is None and zoned_c is None:
        return "两种组织均需等待顾客同意后才能完成。"
    if zoned_c is not None and whole_c is not None:
        diff = round(whole_c - zoned_c, 2)
        if diff > 0:
            return (f"分区模式完成于 T+{zoned_c:.0f}，早于整件模式 T+{whole_c:.0f}（提前 {diff:.0f} 分钟）；"
                    f"但未同意部位（{'、'.join(protected) or '无'}）须标注保护范围，完工后仍要整件复验。")
        return f"两种模式几乎同时完成（整件 T+{whole_c:.0f} / 分区 T+{zoned_c:.0f}）。"
    if zoned_c is not None:
        return f"分区模式可于 T+{zoned_c:.0f} 完成已同意分区；整件模式仍需等齐同意。"
    return "整件模式可完成；分区模式缺少可独立处理的分区。"
