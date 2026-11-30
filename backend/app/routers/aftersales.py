"""售后 API：投诉申请 / 回店核验 / 补救同意 / 复洗执行 / 结案。

角色约定：
- INTAKE 收衣员：登记投诉、上传照片、回店核验、方案与补偿登记；
- OPERATOR 机台员：执行处理段、复验、整件复验；
- CLERK 取衣员：归还实物、结案（门店交付/结算）；
- ADMIN 全权限。
"""
import os
import uuid

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import aftersales_service as svc
from ..config import UPLOAD_DIR
from ..db import get_db
from ..deps import current_user, require_roles
from ..events import log_event
from ..models import (
    AfterSalesCase, AfterSalesPhoto, Compensation, Garment, RemedyOrder, RemedySegment,
    RemedyZone, ReturnVerification, User,
)

router = APIRouter(prefix="/api/aftersales", tags=["aftersales"])


def _case(db: Session, case_id: int) -> AfterSalesCase:
    c = db.get(AfterSalesCase, case_id)
    if not c:
        raise HTTPException(404, "售后案件不存在")
    return c


def _ro(db: Session, ro_id: int) -> RemedyOrder:
    ro = db.get(RemedyOrder, ro_id)
    if not ro:
        raise HTTPException(404, "补救工单不存在")
    return ro


def _zone(db: Session, zone_id: int) -> RemedyZone:
    z = db.get(RemedyZone, zone_id)
    if not z:
        raise HTTPException(404, "分区不存在")
    return z


def _seg(db: Session, seg_id: int) -> RemedySegment:
    s = db.get(RemedySegment, seg_id)
    if not s:
        raise HTTPException(404, "处理段不存在")
    return s


def _comp(db: Session, comp_id: int) -> Compensation:
    c = db.get(Compensation, comp_id)
    if not c:
        raise HTTPException(404, "补偿记录不存在")
    return c


# ---------- 列表 / 详情 ----------

@router.get("/cases")
def list_cases(db: Session = Depends(get_db), _: User = Depends(current_user)):
    cases = db.query(AfterSalesCase).order_by(AfterSalesCase.id.desc()).all()
    return [svc.case_summary(db, c) for c in cases]


@router.get("/cases/{case_id}")
def get_case(case_id: int, db: Session = Depends(get_db), _: User = Depends(current_user)):
    return svc.case_detail(db, _case(db, case_id))


class CaseCreateIn(BaseModel):
    garment_id: int
    complaint: str
    original_paid_amount: float = 0.0
    original_package_uses: int = 0
    original_charge_note: str = ""


@router.post("/cases")
def create_case(body: CaseCreateIn, db: Session = Depends(get_db),
                user: User = Depends(require_roles("INTAKE"))):
    g = db.get(Garment, body.garment_id)
    if not g:
        raise HTTPException(404, "衣物不存在")
    if not body.complaint.strip():
        raise HTTPException(400, "请填写投诉内容（如：取回后污渍仍在）")
    case = svc.create_case(
        db, g, body.complaint.strip(), user.name,
        original_paid_amount=body.original_paid_amount,
        original_package_uses=body.original_package_uses,
        original_charge_note=body.original_charge_note,
    )
    db.commit()
    return svc.case_detail(db, case)


# ---------- 照片（顾客 / 门店当时分别保留） ----------

@router.post("/cases/{case_id}/photos")
def upload_photo(case_id: int, source: str, file: UploadFile,
                 note: str = "", db: Session = Depends(get_db),
                 user: User = Depends(require_roles("INTAKE"))):
    c = _case(db, case_id)
    if source not in ("CUSTOMER", "STORE_AT_TIME"):
        raise HTTPException(400, "来源须为 CUSTOMER 或 STORE_AT_TIME")
    ext = os.path.splitext(file.filename or "")[1].lower() or ".jpg"
    if ext not in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg"):
        raise HTTPException(400, "仅支持常见图片格式")
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    name = f"aftersales-{case_id}-{source.lower()}-{uuid.uuid4().hex[:8]}{ext}"
    with open(os.path.join(UPLOAD_DIR, name), "wb") as f:
        f.write(file.file.read())
    svc.add_photo(db, c, source, name, note, user.name)
    db.commit()
    return svc.case_detail(db, c)


# ---------- 回店核验 ----------

class ReturnIn(BaseModel):
    return_condition: str = ""
    differences: str = ""
    tag_intact: bool = True


@router.post("/cases/{case_id}/return")
def record_return(case_id: int, body: ReturnIn, db: Session = Depends(get_db),
                  user: User = Depends(require_roles("INTAKE"))):
    c = _case(db, case_id)
    rv = svc.record_return(db, c, body.return_condition, body.differences,
                           body.tag_intact, user.name)
    db.commit()
    return {"verification_id": rv.id, "case": svc.case_detail(db, c)}


# ---------- 补救工单 ----------

class ZoneIn(BaseModel):
    name: str
    description: str = ""
    minutes: int = 10
    program_id: int | None = None
    disputed: bool = False
    independent: bool = True
    protection_scope: str = ""


class RemedyCreateIn(BaseModel):
    mode: str = "WHOLE"
    free_basis: str = ""
    note: str = ""
    zones: list[ZoneIn] = []


@router.post("/cases/{case_id}/remedy-orders")
def create_remedy(case_id: int, body: RemedyCreateIn, db: Session = Depends(get_db),
                  user: User = Depends(require_roles("INTAKE"))):
    c = _case(db, case_id)
    zones = [z.model_dump() for z in body.zones]
    ro = svc.create_remedy_order(db, c, body.mode, user.name,
                                 free_basis=body.free_basis, note=body.note, zones=zones)
    db.commit()
    return svc.remedy_order_dict(db, ro)


@router.get("/remedy-orders/{ro_id}")
def get_remedy(ro_id: int, db: Session = Depends(get_db), _: User = Depends(current_user)):
    return svc.remedy_order_dict(db, _ro(db, ro_id))


class ConsentIn(BaseModel):
    customer_name: str


@router.post("/remedy-orders/{ro_id}/consent-whole")
def consent_whole(ro_id: int, body: ConsentIn, db: Session = Depends(get_db),
                  user: User = Depends(require_roles("INTAKE"))):
    ro = svc.consent_whole(db, _ro(db, ro_id), body.customer_name)
    db.commit()
    return svc.remedy_order_dict(db, ro)


class ZoneConsentIn(BaseModel):
    customer_name: str


@router.post("/zones/{zone_id}/consent")
def consent_zone(zone_id: int, body: ZoneConsentIn, db: Session = Depends(get_db),
                 user: User = Depends(require_roles("INTAKE"))):
    z = svc.consent_zone(db, _zone(db, zone_id), body.customer_name)
    db.commit()
    return svc.remedy_order_dict(db, z.remedy_order)


@router.post("/zones/{zone_id}/withdraw")
def withdraw_zone(zone_id: int, body: ZoneConsentIn, db: Session = Depends(get_db),
                  user: User = Depends(require_roles("INTAKE"))):
    z = svc.withdraw_zone_consent(db, _zone(db, zone_id), body.customer_name)
    db.commit()
    return svc.remedy_order_dict(db, z.remedy_order)


class ZoneRefuseIn(BaseModel):
    customer_name: str
    reason: str = ""


@router.post("/zones/{zone_id}/refuse")
def refuse_zone(zone_id: int, body: ZoneRefuseIn, db: Session = Depends(get_db),
                user: User = Depends(require_roles("INTAKE"))):
    z = svc.refuse_zone(db, _zone(db, zone_id), body.customer_name, body.reason)
    db.commit()
    return svc.remedy_order_dict(db, z.remedy_order)


# ---------- 执行处理段（机台员） ----------

class StartSegmentIn(BaseModel):
    zone_id: int | None = None


@router.post("/remedy-orders/{ro_id}/segments/start")
def start_segment(ro_id: int, body: StartSegmentIn, db: Session = Depends(get_db),
                  user: User = Depends(require_roles("OPERATOR"))):
    seg = svc.start_segment(db, _ro(db, ro_id), body.zone_id, user.name)
    db.commit()
    return svc.segment_dict(seg)


@router.post("/segments/{seg_id}/finish")
def finish_segment(seg_id: int, db: Session = Depends(get_db),
                   user: User = Depends(require_roles("OPERATOR"))):
    seg = svc.finish_segment(db, _seg(db, seg_id), user.name)
    db.commit()
    return svc.segment_dict(seg)


class VerifyIn(BaseModel):
    result: str  # PASS / FAIL


@router.post("/segments/{seg_id}/reverify")
def reverify_segment(seg_id: int, body: VerifyIn, db: Session = Depends(get_db),
                     user: User = Depends(require_roles("OPERATOR", "QC"))):
    seg = svc.reverify_zone(db, _seg(db, seg_id), body.result, user.name)
    db.commit()
    return svc.segment_dict(seg)


@router.post("/remedy-orders/{ro_id}/whole-reverify")
def whole_reverify(ro_id: int, body: VerifyIn, db: Session = Depends(get_db),
                   user: User = Depends(require_roles("OPERATOR", "QC"))):
    ro = svc.whole_reverify(db, _ro(db, ro_id), body.result, user.name)
    db.commit()
    return svc.remedy_order_dict(db, ro)


# ---------- 顾客处理结果确认 ----------

class ResultConfirmIn(BaseModel):
    customer_name: str
    note: str = ""


@router.post("/cases/{case_id}/result-confirm")
def result_confirm(case_id: int, body: ResultConfirmIn, db: Session = Depends(get_db),
                   user: User = Depends(require_roles("INTAKE"))):
    c = svc.confirm_customer_result(db, _case(db, case_id), body.customer_name, body.note, user.name)
    db.commit()
    return svc.case_detail(db, c)


# ---------- 补偿 / 退款 ----------

class CompensationIn(BaseModel):
    type: str = "NONE"
    amount: float = 0.0
    recipient: str = ""
    note: str = ""


@router.post("/cases/{case_id}/compensation")
def propose_compensation(case_id: int, body: CompensationIn, db: Session = Depends(get_db),
                         user: User = Depends(require_roles("INTAKE"))):
    c = svc.propose_compensation(db, _case(db, case_id), body.type, body.amount,
                                 body.recipient, body.note, user.name)
    db.commit()
    return svc.compensation_dict(db, c)


class CompConfirmIn(BaseModel):
    confirmed_by: str


@router.post("/compensations/{comp_id}/confirm")
def confirm_comp(comp_id: int, body: CompConfirmIn, db: Session = Depends(get_db),
                 user: User = Depends(require_roles("ADMIN", "INTAKE"))):
    c = svc.confirm_compensation(db, _comp(db, comp_id), body.confirmed_by or user.name)
    db.commit()
    return svc.compensation_dict(db, c)


class CompPayIn(BaseModel):
    receipt_known: bool = True
    receipt_note: str = ""


@router.post("/compensations/{comp_id}/pay")
def pay_comp(comp_id: int, body: CompPayIn, db: Session = Depends(get_db),
             user: User = Depends(require_roles("ADMIN", "CLERK"))):
    c = svc.pay_compensation(db, _comp(db, comp_id), body.receipt_known, body.receipt_note, user.name)
    db.commit()
    return svc.compensation_dict(db, c)


class ReceiptIn(BaseModel):
    receipt_note: str = ""


@router.post("/compensations/{comp_id}/confirm-receipt")
def confirm_receipt(comp_id: int, body: ReceiptIn, db: Session = Depends(get_db),
                    user: User = Depends(require_roles("ADMIN", "CLERK"))):
    """付款回执此前未知，事后补登记为已知，使案件可结案。"""
    c = svc.confirm_receipt(db, _comp(db, comp_id), body.receipt_note, user.name)
    db.commit()
    return svc.compensation_dict(db, c)


# ---------- 归还 / 结案 ----------

class HandbackIn(BaseModel):
    pending_customer: bool = False


@router.post("/cases/{case_id}/handback")
def handback(case_id: int, body: HandbackIn, db: Session = Depends(get_db),
             user: User = Depends(require_roles("CLERK"))):
    c = svc.handback(db, _case(db, case_id), user.name, body.pending_customer)
    db.commit()
    return svc.case_detail(db, c)


class CloseIn(BaseModel):
    note: str = ""


@router.post("/cases/{case_id}/close")
def close_case(case_id: int, body: CloseIn, db: Session = Depends(get_db),
               user: User = Depends(require_roles("CLERK", "ADMIN"))):
    c = svc.close_case(db, _case(db, case_id), user.name)
    db.commit()
    return svc.case_detail(db, c)


# ---------- 方案比较引擎（纯计算） ----------

class PlanZoneIn(BaseModel):
    name: str
    minutes: int = 10
    consent_sim: float | None = None
    disputed: bool = False
    independent: bool = True


class PlanIn(BaseModel):
    return_sim: float = 0.0
    zones: list[PlanZoneIn]


@router.post("/plan")
def plan(body: PlanIn, db: Session = Depends(get_db), _: User = Depends(current_user)):
    zones = [z.model_dump() for z in body.zones]
    return svc.plan_remedy(body.return_sim, zones)
