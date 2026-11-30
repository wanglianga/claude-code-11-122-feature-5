"""数据模型。所有“时间”字段（*_sim）均为虚拟时钟分钟数（T+分钟），
真实墙钟时间仅用于审计（created_at）。"""
from datetime import datetime, timezone

from sqlalchemy import (
    Column, Integer, String, Text, Float, ForeignKey, DateTime, UniqueConstraint
)
from sqlalchemy.orm import relationship

from .db import Base


def utcnow():
    return datetime.now(timezone.utc)


# ---------- 角色 ----------
ROLE_ADMIN = "ADMIN"
ROLE_INTAKE = "INTAKE"      # 收衣员
ROLE_OPERATOR = "OPERATOR"  # 机台员
ROLE_QC = "QC"              # 质检员
ROLE_CLERK = "CLERK"        # 取衣员
ALL_ROLES = [ROLE_ADMIN, ROLE_INTAKE, ROLE_OPERATOR, ROLE_QC, ROLE_CLERK]

# ---------- 衣物状态 ----------
G_RECEIVED = "RECEIVED"                # 已收衣（待顾客批准程序）
G_APPROVED = "APPROVED"                # 程序已批准，待入批
G_BATCHED = "BATCHED"                  # 已入批（被该批占用）
G_IN_MACHINE = "IN_MACHINE"            # 设备已实际接收，机内
G_WASHED = "WASHED"                    # 结束回执已登记，待质检（回执≠已质检）
G_READY_PICKUP = "READY_PICKUP"        # 质检可交付，待领取
G_PENDING_CUSTOMER = "PENDING_CUSTOMER"  # 质检存疑，待顾客决定
G_DELIVERED = "DELIVERED"              # 已交付
G_WITHDRAWN = "WITHDRAWN"              # 已撤件（双方确认）

GARMENT_LOCATION = {
    G_RECEIVED: "门店待办区（待批准程序）",
    G_APPROVED: "门店待洗区",
    G_BATCHED: "门店待洗区（已入批）",
    G_IN_MACHINE: "机内",
    G_WASHED: "待检区",
    G_READY_PICKUP: "可取区",
    G_PENDING_CUSTOMER: "待检区（待顾客决定）",
    G_DELIVERED: "已交顾客",
    G_WITHDRAWN: "已撤件交还",
}

# 订单仍未完成的责任（按衣物状态）
GARMENT_RESPONSIBILITY = {
    G_RECEIVED: "待顾客批准洗护程序",
    G_APPROVED: "待编入洗衣批",
    G_BATCHED: "待上机洗护",
    G_IN_MACHINE: "机内洗护中，门店保管责任",
    G_WASHED: "待质检（结束回执不等于已质检）",
    G_READY_PICKUP: "待顾客领取，门店保管责任",
    G_PENDING_CUSTOMER: "质检存疑，待顾客决定",
    G_DELIVERED: "已完成交付",
    G_WITHDRAWN: "已撤件（双方确认）",
}

# ---------- 批次状态 ----------
B_DRAFT = "DRAFT"
B_READY = "READY"
B_QUEUED = "QUEUED"
B_IN_PROGRESS = "IN_PROGRESS"
B_DONE = "DONE"
B_CANCELLED = "CANCELLED"

# ---------- 机台运行状态 ----------
R_PLANNED = "PLANNED"                    # 已排程未启动
R_CLEANING_PENDING = "CLEANING_PENDING"  # 待清机
R_CLEANING = "CLEANING"                  # 清机中
R_AWAIT_ACCEPT = "AWAIT_ACCEPT"          # 待设备接收装载
R_RUNNING = "RUNNING"                    # 程序运行中
R_AWAIT_RECEIPT = "AWAIT_RECEIPT"        # 程序已结束但结束回执缺失
R_DONE = "DONE"

# ---------- 质检结果 ----------
QC_DELIVERABLE = "DELIVERABLE"
QC_REWORK = "REWORK"
QC_PENDING = "PENDING_CUSTOMER"


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    username = Column(String(64), unique=True, nullable=False)
    password_hash = Column(String(256), nullable=False)
    name = Column(String(64), nullable=False)
    role = Column(String(16), nullable=False)


class Customer(Base):
    __tablename__ = "customers"
    id = Column(Integer, primary_key=True)
    name = Column(String(64), nullable=False)
    phone = Column(String(32), unique=True, nullable=False)


class Program(Base):
    """虚构洗护程序，不构成真实化学处理建议。"""
    __tablename__ = "programs"
    id = Column(Integer, primary_key=True)
    code = Column(String(32), unique=True, nullable=False)
    name = Column(String(64), nullable=False)
    minutes = Column(Integer, nullable=False)  # 程序运行时长（虚拟分钟）
    description = Column(String(256), default="")


class CleaningRule(Base):
    """清机表：前一程序 → 后一程序 所需清机分钟数。"""
    __tablename__ = "cleaning_rules"
    id = Column(Integer, primary_key=True)
    from_program_id = Column(Integer, ForeignKey("programs.id"), nullable=False)
    to_program_id = Column(Integer, ForeignKey("programs.id"), nullable=False)
    minutes = Column(Integer, nullable=False)
    __table_args__ = (UniqueConstraint("from_program_id", "to_program_id"),)


class Machine(Base):
    __tablename__ = "machines"
    id = Column(Integer, primary_key=True)
    name = Column(String(64), nullable=False)
    last_program_id = Column(Integer, ForeignKey("programs.id"), nullable=True)  # 初始为空：允许任一程序
    state = Column(String(16), nullable=False, default="IDLE")  # IDLE / BUSY


class Order(Base):
    __tablename__ = "orders"
    id = Column(Integer, primary_key=True)
    code = Column(String(32), unique=True, nullable=False)
    customer_id = Column(Integer, ForeignKey("customers.id"), nullable=False)
    status = Column(String(16), nullable=False, default="OPEN")  # OPEN/CONFIRMED/COMPLETED
    intake_count = Column(Integer, nullable=True)  # 顾客确认后固定
    count_confirmed_by = Column(String(64), nullable=True)
    count_confirmed_sim = Column(Float, nullable=True)
    created_sim = Column(Float, nullable=False, default=0.0)
    customer = relationship("Customer")


class Garment(Base):
    __tablename__ = "garments"
    id = Column(Integer, primary_key=True)
    tag = Column(String(64), unique=True, nullable=False)  # 每件独立标签，全店唯一
    order_id = Column(Integer, ForeignKey("orders.id"), nullable=False)
    description = Column(String(128), nullable=False, default="")
    fabric = Column(String(64), default="")      # 虚构织物
    color = Column(String(32), default="")
    photo_path = Column(String(256), nullable=True)  # 外观照片
    damage_notes = Column(Text, default="")      # 原有破损记录
    stain_estimate = Column(Text, default="")    # 污渍效果预估（非保证）
    proposed_program_id = Column(Integer, ForeignKey("programs.id"), nullable=True)   # 门店建议程序
    approved_program_id = Column(Integer, ForeignKey("programs.id"), nullable=True)   # 顾客批准快照
    approved_by = Column(String(64), nullable=True)
    approved_sim = Column(Float, nullable=True)
    status = Column(String(24), nullable=False, default=G_RECEIVED)
    rework_count = Column(Integer, nullable=False, default=0)
    delivered_pickup_id = Column(Integer, ForeignKey("pickups.id"), nullable=True)
    created_sim = Column(Float, nullable=False, default=0.0)
    order = relationship("Order")
    approved_program = relationship("Program", foreign_keys=[approved_program_id])
    proposed_program = relationship("Program", foreign_keys=[proposed_program_id])


class OrderChange(Base):
    """收衣数量确认后的新增件/撤件，需双方确认，不直接改原清单。"""
    __tablename__ = "order_changes"
    id = Column(Integer, primary_key=True)
    order_id = Column(Integer, ForeignKey("orders.id"), nullable=False)
    type = Column(String(8), nullable=False)  # ADD / REMOVE
    status = Column(String(16), nullable=False, default="PENDING")  # PENDING/CONFIRMED/REJECTED
    payload = Column(Text, nullable=False, default="[]")  # JSON
    created_by = Column(String(64), nullable=False)
    created_sim = Column(Float, nullable=False, default=0.0)
    confirmed_by = Column(String(64), nullable=True)
    confirmed_sim = Column(Float, nullable=True)
    order = relationship("Order")


class ProgramChange(Base):
    """程序批准后的改动：必须重新经顾客确认。"""
    __tablename__ = "program_changes"
    id = Column(Integer, primary_key=True)
    garment_id = Column(Integer, ForeignKey("garments.id"), nullable=False)
    old_program_id = Column(Integer, ForeignKey("programs.id"), nullable=False)
    new_program_id = Column(Integer, ForeignKey("programs.id"), nullable=False)
    reason = Column(String(256), default="")
    status = Column(String(16), nullable=False, default="PENDING")
    created_by = Column(String(64), nullable=False)
    created_sim = Column(Float, nullable=False, default=0.0)
    confirmed_by = Column(String(64), nullable=True)
    confirmed_sim = Column(Float, nullable=True)
    garment = relationship("Garment")


class Batch(Base):
    """洗衣批：READY 后成员与程序固定，不自动合并。"""
    __tablename__ = "batches"
    id = Column(Integer, primary_key=True)
    code = Column(String(32), unique=True, nullable=False)
    program_id = Column(Integer, ForeignKey("programs.id"), nullable=False)
    status = Column(String(16), nullable=False, default=B_DRAFT)
    ready_at_sim = Column(Float, nullable=True)
    ready_seq = Column(Integer, nullable=True)  # 就绪先后（先到先做依据）
    deadline_sim = Column(Float, nullable=False)  # 承诺最迟完成（虚拟分钟，绝对时刻）
    note = Column(String(256), default="")
    created_sim = Column(Float, nullable=False, default=0.0)
    program = relationship("Program")


class BatchItem(Base):
    __tablename__ = "batch_items"
    id = Column(Integer, primary_key=True)
    batch_id = Column(Integer, ForeignKey("batches.id"), nullable=False)
    garment_id = Column(Integer, ForeignKey("garments.id"), nullable=False)
    __table_args__ = (UniqueConstraint("batch_id", "garment_id"),)


class MachineRun(Base):
    """一次上机运行：计划时间 + 实际事件时间分列。"""
    __tablename__ = "machine_runs"
    id = Column(Integer, primary_key=True)
    machine_id = Column(Integer, ForeignKey("machines.id"), nullable=False)
    batch_id = Column(Integer, ForeignKey("batches.id"), nullable=False)
    seq = Column(Integer, nullable=False)  # 队列顺序，未完成不能跳到下一批
    planned_cleaning_minutes = Column(Integer, nullable=False, default=0)
    planned_start = Column(Float, nullable=False)   # 计划开始（含清机）
    planned_finish = Column(Float, nullable=False)  # 计划完成
    status = Column(String(20), nullable=False, default=R_PLANNED)
    cleaning_started_sim = Column(Float, nullable=True)
    cleaning_done_sim = Column(Float, nullable=True)
    cleaning_interruptions = Column(Integer, nullable=False, default=0)
    accept_sim = Column(Float, nullable=True)      # 设备实际接收时刻
    run_ended_sim = Column(Float, nullable=True)   # 程序结束时刻
    receipt_sim = Column(Float, nullable=True)     # 结束回执登记时刻
    finish_sim = Column(Float, nullable=True)      # 运行完成（回执登记）
    batch = relationship("Batch")


class QCRecord(Base):
    __tablename__ = "qc_records"
    id = Column(Integer, primary_key=True)
    garment_id = Column(Integer, ForeignKey("garments.id"), nullable=False)
    run_id = Column(Integer, ForeignKey("machine_runs.id"), nullable=True)
    result = Column(String(20), nullable=False)  # DELIVERABLE/REWORK/PENDING_CUSTOMER
    note = Column(String(256), default="")
    inspector = Column(String(64), nullable=False)
    created_sim = Column(Float, nullable=False, default=0.0)


class Pickup(Base):
    __tablename__ = "pickups"
    id = Column(Integer, primary_key=True)
    order_id = Column(Integer, ForeignKey("orders.id"), nullable=False)
    clerk = Column(String(64), nullable=False)
    status = Column(String(8), nullable=False, default="OPEN")  # OPEN/CLOSED
    created_sim = Column(Float, nullable=False, default=0.0)
    closed_sim = Column(Float, nullable=True)
    order = relationship("Order")


class PickupItem(Base):
    __tablename__ = "pickup_items"
    id = Column(Integer, primary_key=True)
    pickup_id = Column(Integer, ForeignKey("pickups.id"), nullable=False)
    garment_id = Column(Integer, ForeignKey("garments.id"), nullable=False)
    delivered_sim = Column(Float, nullable=False, default=0.0)
    # 一件衣物全系统只能被交付一次：并发交付由该唯一约束兜底
    __table_args__ = (UniqueConstraint("garment_id", name="uq_pickup_items_garment"),)


class SimClock(Base):
    __tablename__ = "sim_clock"
    id = Column(Integer, primary_key=True)
    now = Column(Float, nullable=False, default=0.0)


class Event(Base):
    """事件日志：责任追踪依据。"""
    __tablename__ = "events"
    id = Column(Integer, primary_key=True)
    sim_now = Column(Float, nullable=False, default=0.0)
    actor = Column(String(64), nullable=False)
    action = Column(String(64), nullable=False)
    detail = Column(Text, default="")
    order_id = Column(Integer, ForeignKey("orders.id"), nullable=True)
    garment_id = Column(Integer, ForeignKey("garments.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)


# =====================================================================
# 售后（交付后顾客投诉：污渍仍在 / 需补救）
# ---------------------------------------------------------------------
# 与“交付前质检返工”严格区分：售后补救不修改首次服务的批次 / 机台运行 /
# 取衣记录，也不覆盖首次交付事实；每次补救有独立作业身份（RemedyOrder）。
# 顾客照片与门店收衣当时照片分别留存；双方照片差异只作为核查依据，
# 系统不据此自动裁定责任或真实损坏原因。
# =====================================================================

# ---------- 售后案件状态 ----------
CASE_OPEN = "OPEN"                          # 已提交投诉
CASE_AWAITING_RETURN = "AWAITING_RETURN"    # 等待衣物实际回店
CASE_RETURNED = "RETURNED"                  # 实物已回店并完成核验
CASE_AWAITING_CONSENT = "AWAITING_CONSENT"  # 已提出补救方案，待顾客同意
CASE_CONSENT_WITHDRAWN = "CONSENT_WITHDRAWN"  # 顾客撤回尚未开始的同意
CASE_REMEDY_IN_PROGRESS = "REMEDY_IN_PROGRESS"
CASE_REMEDY_DONE = "REMEDY_DONE"            # 所有分区处理并分区复验通过
CASE_AWAITING_RESULT = "AWAITING_RESULT_CONFIRM"  # 整件复验完成，待顾客确认结果
CASE_SETTLING = "SETTLING"                  # 顾客已确认结果，待结案（款项/归还）
CASE_CLOSED = "CLOSED"

# ---------- 实物回店状态 ----------
RETURN_NOT_RETURNED = "NOT_RETURNED"        # 顾客暂留家中，不可开工
RETURN_RETURNED = "RETURNED"                # 实物已回店

# ---------- 实物归还（交给顾客）状态 ----------
HANDBACK_NOT_HANDED = "NOT_HANDED_BACK"
HANDBACK_HANDED = "HANDED_BACK"
HANDBACK_PENDING_CUSTOMER = "PENDING_CUSTOMER"  # 顾客暂未取回

# ---------- 照片来源：分别保留 ----------
PHOTO_CUSTOMER = "CUSTOMER"                 # 顾客提供（投诉时）
PHOTO_STORE_AT_TIME = "STORE_AT_TIME"       # 门店收衣当时照片

# ---------- 补救工单模式 ----------
REMEDY_WHOLE = "WHOLE"                      # 整件同意后一次复洗
REMEDY_ZONED = "ZONED"                      # 分区处理（需相互独立 + 分区同意）

# ---------- 补救工单状态 ----------
RO_AWAITING_CONSENT = "AWAITING_CONSENT"
RO_CONSENTED = "CONSENTED"
RO_IN_PROGRESS = "IN_PROGRESS"
RO_DONE = "DONE"
RO_CANCELLED = "CANCELLED"

# ---------- 分区同意状态 ----------
ZC_PENDING = "PENDING"
ZC_CONSENTED = "CONSENTED"
ZC_WITHDRAWN = "WITHDRAWN"
ZC_REFUSED = "REFUSED"

# ---------- 分区处理状态 ----------
ZP_NOT_STARTED = "NOT_STARTED"
ZP_IN_PROGRESS = "IN_PROGRESS"
ZP_AWAITING_REVERIFY = "AWAITING_REVERIFY"
ZP_DONE = "DONE"
ZP_REVERIFY_FAILED = "REVERIFY_FAILED"

# ---------- 处理段状态（每段为一次“已经发生”的事实，追加不改写） ----------
SEG_IN_PROGRESS = "IN_PROGRESS"
SEG_DONE = "DONE"

# ---------- 复验结果 ----------
VERIFY_PASS = "PASS"
VERIFY_FAIL = "FAIL"

# ---------- 补偿 / 退款状态 ----------
COMP_NONE = "NONE"                          # 无需补偿
COMP_PROPOSED = "PROPOSED"                  # 金额/接受人已录入，待人工确认
COMP_CONFIRMED = "CONFIRMED"               # 人工确认，待付款
COMP_PAID = "PAID"                          # 已付款且回执已知
COMP_RECEIPT_UNKNOWN = "RECEIPT_UNKNOWN"    # 已声称付款但回执未知（不可结案）


class AfterSalesCase(Base):
    """售后案件：关联原衣物身份与首次交付；不修改首次服务记录。"""
    __tablename__ = "aftersales_cases"
    id = Column(Integer, primary_key=True)
    code = Column(String(32), unique=True, nullable=False)
    order_id = Column(Integer, ForeignKey("orders.id"), nullable=False)
    garment_id = Column(Integer, ForeignKey("garments.id"), nullable=False)
    first_pickup_id = Column(Integer, ForeignKey("pickups.id"), nullable=True)
    first_delivered_sim = Column(Float, nullable=True)  # 首次交付时刻快照
    complaint = Column(Text, nullable=False, default="")
    status = Column(String(24), nullable=False, default=CASE_OPEN)
    # 实物回店
    return_status = Column(String(16), nullable=False, default=RETURN_NOT_RETURNED)
    returned_sim = Column(Float, nullable=True)
    # 实物归还（结案前置条件之一）
    handback_status = Column(String(20), nullable=False, default=HANDBACK_NOT_HANDED)
    handback_sim = Column(Float, nullable=True)
    handback_by = Column(String(64), nullable=True)
    # 原服务快照（付款与套餐消耗保留，补救不修改）
    original_paid_amount = Column(Float, nullable=False, default=0.0)
    original_package_uses = Column(Integer, nullable=False, default=0)
    original_charge_note = Column(String(256), default="")
    # 顾客处理结果确认（整件复验后）
    customer_result_confirmed_by = Column(String(64), nullable=True)
    customer_result_confirmed_sim = Column(Float, nullable=True)
    customer_result_note = Column(Text, default="")
    created_by = Column(String(64), nullable=False)
    created_sim = Column(Float, nullable=False, default=0.0)
    closed_by = Column(String(64), nullable=True)
    closed_sim = Column(Float, nullable=True)
    order = relationship("Order")
    garment = relationship("Garment")


class AfterSalesPhoto(Base):
    """售后照片：顾客照片与门店当时照片分别保留（source 区分）。"""
    __tablename__ = "aftersales_photos"
    id = Column(Integer, primary_key=True)
    case_id = Column(Integer, ForeignKey("aftersales_cases.id"), nullable=False)
    source = Column(String(16), nullable=False)  # CUSTOMER / STORE_AT_TIME
    path = Column(String(256), nullable=False)
    note = Column(String(256), default="")
    uploaded_by = Column(String(64), nullable=False)
    uploaded_sim = Column(Float, nullable=False, default=0.0)
    case = relationship("AfterSalesCase")


class ReturnVerification(Base):
    """回店实物核验：记录差异作为核查依据，不自动裁定责任/真实损坏原因。"""
    __tablename__ = "return_verifications"
    id = Column(Integer, primary_key=True)
    case_id = Column(Integer, ForeignKey("aftersales_cases.id"), nullable=False)
    return_condition = Column(Text, default="")     # 回店实物状态
    differences = Column(Text, default="")          # 与门店当时照片/原记录的差异（核查依据）
    tag_intact = Column(Integer, nullable=False, default=1)  # 标签是否可识别
    # 固定为 False：系统不自动判定责任
    responsibility_determined = Column(Integer, nullable=False, default=0)
    verified_by = Column(String(64), nullable=False)
    verified_sim = Column(Float, nullable=False, default=0.0)
    case = relationship("AfterSalesCase")


class RemedyOrder(Base):
    """补救工单：每次补救的独立作业身份（与首次服务批次/机台运行分离）。"""
    __tablename__ = "remedy_orders"
    id = Column(Integer, primary_key=True)
    code = Column(String(32), unique=True, nullable=False)  # 独立作业号
    case_id = Column(Integer, ForeignKey("aftersales_cases.id"), nullable=False)
    mode = Column(String(8), nullable=False, default=REMEDY_WHOLE)
    status = Column(String(20), nullable=False, default=RO_AWAITING_CONSENT)
    # 免费复洗依据（独立记录，不计入首次付款）
    free_of_charge = Column(Integer, nullable=False, default=1)
    free_basis = Column(Text, default="")
    # 首次服务的付款/套餐消耗快照（保留，不复算）
    paid_snapshot = Column(Float, nullable=False, default=0.0)
    package_uses_snapshot = Column(Integer, nullable=False, default=0)
    # 整件同意（WHOLE 模式）
    whole_consent_status = Column(String(12), nullable=False, default=ZC_PENDING)
    whole_consent_by = Column(String(64), nullable=True)
    whole_consent_sim = Column(Float, nullable=True)
    # 保护范围（分区模式下未获同意/争议部位的保护声明）
    protection_scope = Column(Text, default="")
    # 整件复验
    whole_reverify_result = Column(String(8), nullable=True)
    whole_reverify_by = Column(String(64), nullable=True)
    whole_reverify_sim = Column(Float, nullable=True)
    planned_finish_sim = Column(Float, nullable=True)
    note = Column(String(256), default="")
    created_by = Column(String(64), nullable=False)
    created_sim = Column(Float, nullable=False, default=0.0)
    case = relationship("AfterSalesCase")


class RemedyZone(Base):
    """补救分区：每区的同意与处理相互独立；独立=false 时不得走分区模式。"""
    __tablename__ = "remedy_zones"
    id = Column(Integer, primary_key=True)
    remedy_order_id = Column(Integer, ForeignKey("remedy_orders.id"), nullable=False)
    name = Column(String(64), nullable=False)
    description = Column(String(256), default="")
    seq = Column(Integer, nullable=False, default=1)
    program_id = Column(Integer, ForeignKey("programs.id"), nullable=True)
    minutes = Column(Integer, nullable=False, default=10)
    disputed = Column(Integer, nullable=False, default=0)   # 是否为争议部位
    independent = Column(Integer, nullable=False, default=1)  # 与其它区工艺是否相互独立
    consent_status = Column(String(12), nullable=False, default=ZC_PENDING)
    consent_by = Column(String(64), nullable=True)
    consent_sim = Column(Float, nullable=True)
    withdraw_sim = Column(Float, nullable=True)
    protection_scope = Column(Text, default="")  # 未同意时对该区的保护声明
    process_status = Column(String(20), nullable=False, default=ZP_NOT_STARTED)
    planned_start_sim = Column(Float, nullable=True)
    planned_finish_sim = Column(Float, nullable=True)
    program = relationship("Program")
    remedy_order = relationship("RemedyOrder")


class RemedySegment(Base):
    """处理段：一次已经发生的处理事实（追加式，不改写历史）。"""
    __tablename__ = "remedy_segments"
    id = Column(Integer, primary_key=True)
    remedy_order_id = Column(Integer, ForeignKey("remedy_orders.id"), nullable=False)
    zone_id = Column(Integer, ForeignKey("remedy_zones.id"), nullable=True)
    attempt_no = Column(Integer, nullable=False, default=1)
    program_id = Column(Integer, ForeignKey("programs.id"), nullable=True)
    minutes = Column(Integer, nullable=False, default=0)
    planned_start_sim = Column(Float, nullable=True)
    planned_finish_sim = Column(Float, nullable=True)
    actual_start_sim = Column(Float, nullable=True)
    actual_finish_sim = Column(Float, nullable=True)
    status = Column(String(16), nullable=False, default=SEG_IN_PROGRESS)
    verify_result = Column(String(8), nullable=True)  # 分区复验结果
    worker = Column(String(64), nullable=True)
    created_sim = Column(Float, nullable=False, default=0.0)
    program = relationship("Program")
    zone = relationship("RemedyZone")
    remedy_order = relationship("RemedyOrder")


class Compensation(Base):
    """退款/补偿：金额与接受人须人工确认；质检结论不直接触发付款。"""
    __tablename__ = "compensations"
    id = Column(Integer, primary_key=True)
    case_id = Column(Integer, ForeignKey("aftersales_cases.id"), nullable=False)
    type = Column(String(16), nullable=False, default=COMP_NONE)  # NONE/REFUND/COMPENSATION
    amount = Column(Float, nullable=False, default=0.0)
    recipient = Column(String(64), default="")
    status = Column(String(20), nullable=False, default=COMP_NONE)
    note = Column(String(256), default="")
    proposed_by = Column(String(64), nullable=True)
    proposed_sim = Column(Float, nullable=True)
    confirmed_by = Column(String(64), nullable=True)
    confirmed_sim = Column(Float, nullable=True)
    paid_sim = Column(Float, nullable=True)
    receipt_note = Column(String(256), default="")
    case = relationship("AfterSalesCase")
