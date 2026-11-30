# 门店洗护管理系统（虚构演示）

Vue 3 + FastAPI + PostgreSQL 的门店洗护应用，覆盖 **收衣 → 顾客确认 → 机台与排程 → 质检 → 取衣 → 售后处置** 全流程。

> ⚠️ 本系统中的织物（云绒/星麻/幻丝/雾棉）、洗护程序（蓝程序/浅色程序/柔护程序/强净程序）、
> 设备（XY-01 星云洗护机）与清机规则**全部为虚构的本地模拟规则**，仅用于业务逻辑演示，
> **不构成任何真实化学处理或洗护建议**。污渍处理效果在系统中一律记为“预估”，不能写成保证。

## 核心规则

- **每件衣物**：独立标签（全店唯一，重复拒绝）、所属订单、外观照片、原有破损记录、已批准程序。
- **数量固定**：收衣数量经顾客确认后固定；新增件/撤件只登记变更申请，双方确认后才生效，不直接改原清单。
- **程序锁定**：程序经顾客批准后不能直接改动；改动须发起“程序变更”并经顾客再次确认。
- **洗衣批**：批次就绪后成员与程序固定，系统不自动合并洗衣批；开机前逐件核实“已批准且未被别批占用”。
- **机台模拟端**：设备实际接收后衣物才记入机内；清机需设备确认、中断须重新清机；结束回执 ≠ 已质检；
  回执丢失时衣物滞留机内，不能质检、不能开下一批，需请求重发回执。
- **排程**：一台设备 + 按前后程序确定的清机表。可选“先到先做”或“期限内调序少清机”，
  只调顺序、绝不替顾客改方案；显示各批开始/完成/清机/顾客等待。
- **质检**：逐件记录 可交付 / 返工 / 待顾客决定；返工件回到待入批。
- **取衣**：可一次领全部已就绪衣物，也可明确领部分；扫描交付只减少实际领走的件，
  余件仍由门店负责；同一衣物并发交付由数据库唯一约束兜底，只有一人成功。
- **订单追踪**：展开每件的当前位置、质量状态、批准依据（程序/批准人/时刻）与仍未完成的责任；
  订单“完成”只能由“无未完成责任”推导，不能人工掩盖少件。

## 售后处置（取回后污渍投诉 / 补救 / 结案）

顾客取回衣物后发现污渍仍在等情形，进入“售后处置”：

- **申请关联首次服务**：售后案件关联**原衣物身份 + 首次交付（取衣单/交付时刻）**，并快照首次付款金额与套餐扣次。
  首洗的批次、机台运行、质检、取衣记录**一律不改写**；订单存在未结案售后时不再显示“完成”。
- **照片分别保留**：顾客照片（`CUSTOMER`）与**门店收衣当时照片**（`STORE_AT_TIME`）分列留存；
  两方照片差异只登记为**核查依据**，系统固定 `responsibility_determined=False`，**不自动裁定责任或真实损坏原因**。
- **实物回店后才能开工**：回店须登记实物核验（`return_status=RETURNED`）；顾客暂留家中时开工/建单一律拒绝，
  不会把家中衣物记入机内。
- **独立作业身份 + 免费依据**：每次补救新建补救工单（`RW-xxxx`），首次已消耗的套餐次数/付款以快照保留、不复算；
  免费复洗的依据单独记录（`free_basis`）。
- **两种可执行工单组织**（合同允许二选一）：
  - **整件模式（WHOLE）**：等齐整件同意后一次复洗，**未获同意不得开工**，不为提早开工默认同意；
  - **分区模式（ZONED）**：仅当**各分区工艺相互独立**时可用；顾客明确授权后先处理无争议且已同意的分区，
    争议/未同意部位**标注保护范围暂不处理**，不得默认同意里衬等尚未答复部位。
- **处理段追加式记录**：每次处理生成处理段（`RemedySegment`，含 `attempt_no`、实际起止）；一次不合格后复洗时
  **保留旧段事实、追加新段**，不覆盖第一次处理。
- **撤回 / 相反意见**：可撤回“尚未开始”的分区同意（撤回后该区保护、不可开工）；已开始处理的事实不能撤回覆盖；
  不同部位意见相反（一区同意、一区拒绝）可共存并按各自状态处理。
- **分区完工后仍整件复验**：分区逐区复验后仍须整件复验，并取得**顾客处理结果确认**。
- **补偿人工确认**：退款/补偿须登记金额与接受人并**人工确认**后才可登记付款；质检结论不直接触发付款。
  付款回执未知（`RECEIPT_UNKNOWN`）不可结案。
- **严格结案**：结案须**同时**满足：补救完成（整件复验通过）+ 顾客结果确认 + 实物已归还顾客 + 承诺款项状态已确认
  （无补偿或已付款且回执已知）；**不得凭“已沟通”关闭**。

## 一键启动（Docker Compose）

```bash
docker compose up --build
```

- 前端：http://localhost:8080
- 后端 API / OpenAPI 文档：http://localhost:8000/docs

## 本地开发启动

需要容器内预装的 Python 3.12、Node 22、PostgreSQL（127.0.0.1:5432，库/用户/密码 `ccdev`）。

```bash
# 后端（端口 8000）
cd backend
/opt/python-3.12/bin/python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000

# 前端（端口 5173，已配置 /api 代理到 8000）
cd frontend
npm install
npm run dev
```

打开 http://localhost:5173 。首次启动自动建表并写入种子数据（账号/虚构程序/清机表/设备）。

## 测试账号

| 账号 | 密码 | 角色 |
| --- | --- | --- |
| admin | admin123 | 店长·管理员（全权限） |
| intake | intake123 | 收衣员（收衣/确认/变更） |
| operator | operator123 | 机台员（批次/排程/设备模拟端） |
| qc | qc123 | 质检员 |
| clerk | clerk123 | 取衣员 |

## 验证方式（以下均为实际执行过的验证）

### 1. 自动化场景测试（30 项全部通过）

```bash
cd backend
.venv/bin/python -m pytest tests/ -q
```

首洗流程 11 项（`test_scenarios.py`）覆盖题目原有验证点：

| 场景 | 测试 |
| --- | --- |
| 衣物标签重复 | `test_duplicate_tag_rejected`（409，标签唯一） |
| 数量确认后固定、新增/撤件双方确认 | `test_count_fixed_and_changes_need_both_sides` |
| 程序批准后改动 | `test_program_locked_after_approval`（直接改 409；变更+再确认生效） |
| 清机中断 | `test_cleaning_interruption_must_restart`（中断后须重新清机，不足时拒绝确认） |
| 结束回执丢失 | `test_lost_receipt_blocks_qc_and_next_batch`（滞留机内、禁质检、禁开下一批、重发后恢复） |
| 少件取衣 | `test_partial_pickup_keeps_responsibility`（订单不完成，余件责任在门店） |
| 两人同时交付同件 | `test_double_delivery_rejected_sequential` + `test_double_delivery_rejected_concurrent`（真实并发，仅一人成功） |
| AB/BA 调度数学 | `test_ab_ba_schedule_math`（FCFS：A T+6/B T+17；少清机：B T+6/A T+12，两路均 ≤T+20） |
| 开机核实 | `test_batch_and_start_verification`（未批准拒入批、一件不可入两批、就绪后成员固定） |
| 订单责任展开 | `test_order_detail_shows_responsibility`（位置/质量/批准依据/责任/事件流水） |

售后处置 19 项（`test_aftersales.py`）覆盖本题要求：

| 场景 | 测试 |
| --- | --- |
| 申请关联首次交付、照片分列、不自动定责 | `test_case_links_first_delivery_and_keeps_evidence`（`responsibility_determined=False`） |
| 未交付不得售后 | `test_cannot_open_aftersales_before_delivery`（409） |
| 同一投诉重复提交 | `test_duplicate_complaint_rejected`（409） |
| 未回店不可开工 | `test_cannot_start_before_return`（建单被拒，顾客暂留不可记机内） |
| 整件须先同意、不默认同意 | `test_whole_requires_consent_before_start`（未同意开工 409） |
| 分区同意 + 不同部位意见相反 + 保护 | `test_zoned_consent_conflicting_and_protection` |
| 不独立分区不可分区 | `test_zoned_requires_independent_zones`（409） |
| 排程比较数学 | `test_plan_math_front_panel_vs_lining`（整件 T+140、分区 T+130、前片 T+10、里衬 T+130、早 10 分钟、不得默认同意里衬） |
| 工艺不独立只能整件 | `test_plan_whole_when_not_independent` |
| 撤回未开始的同意后保护 | `test_withdraw_unstarted_consent_then_protected` |
| 已开始的处理不能撤回覆盖 | `test_cannot_withdraw_after_started`（409） |
| 复洗保留历史、再不合格追加新段 | `test_rework_keeps_history_and_appends_segment`（旧段 DONE/FAIL 保留，新段 attempt_no=2） |
| 整件复洗同样追加历史、整件复验只认最近段 | `test_whole_rework_appends_history` |
| 分区完工后整件复验 + 顾客结果确认 | `test_zoned_then_whole_reverify_and_result` |
| 严格结案（不能凭“已沟通”） | `test_close_requires_all_conditions`（缺归还有 409，逐项 checks） |
| 补偿回执未知不可结案 | `test_compensation_receipt_unknown_blocks_close`（未人工确认不能付款） |
| 补偿已付款可结案 | `test_compensation_paid_allows_close` |
| 售后不掩盖订单完成 + 免费依据独立 | `test_aftersales_blocks_order_completion_until_closed`（首付/扣次快照保留） |
| 角色守卫 | `test_role_guards`（机台员不能登记投诉 403） |

### 2. 端到端冒烟（curl 实际执行）

后端启动后执行了完整链路：登录 → 载入演示场景 → 两种准则预览 → 提交排程 → 设备模拟端
（接收/走钟/回执）→ 质检 → 扫描交付。实测输出：

- FCFS(AB)：A 完成 T+6、B 完成 T+17，总清机 5 分钟，顾客等待 6′/17′；
- MIN_CLEANING(BA)：B 完成 T+6、A 完成 T+12，总清机 0 分钟，顾客等待 6′/12′；
- 交付订单 1 的唯一衣物后订单状态变为 COMPLETED，订单 2 仍有 1 件未完成责任。

售后流程另行用 curl 实测（交付后开案 → 重复投诉 409 → 未回店建单 409 → 回店核验 → 方案比较 →
整件补救→整件复验→结果确认→未归还不能结案 409→归还→结案 200）：

- 方案比较 `/api/aftersales/plan`：整件完成 **T+140**、分区完成 **T+130**（前片 T+10、里衬同意后 T+130），
  分区早 10 分钟完成并提示“不得默认同意里衬”；
- 结案在实物未归还时返回 409，归还后返回 200 并置为 `CLOSED`。

### 3. 前端构建与代理

`npm run build` 构建通过（含新增「售后处置」页 `AfterSales.vue`）；`npm run dev` 下页面与 `/api` 代理实测可用。
后端 OpenAPI（`/openapi.json`）实际暴露 23 个售后端点段（含补登记回执）。

### 4. 界面操作演示路径（题目样例 A/B 批 + 售后）

1. 用 `operator/operator123` 登录 → 「机台与排程」→「载入题目样例 A/B 批」
   （A 蓝程序较早接收、B 浅色程序，各运行 6 分钟，承诺 T+20 前完成）。
2. 分别选择「先到先做」与「期限内调序少清机」点「预览」，对比上表数字。
3. 选定准则「提交排程」→「启动下一批」（开机核实）→ 在设备模拟端按需
   「开始清机/确认清机完成/设备接收装载」，用「+1′/+5′/自动走钟」推进虚拟时钟，
   「程序结束，发送回执」完成批次；也可「模拟清机中断」「模拟回执丢失」验证异常路径。
4. 「质检」页逐件记录结论；「取衣」页开取衣单扫描交付（可部分领取）；
   「订单追踪」页展开任意订单查看每件位置/质量/批准依据/责任与事件流水。
5. 「售后处置」页：选择已交付衣物登记投诉 → 上传顾客照片（门店当时照片为收衣快照，自动分列）→
   「登记实物回店并核验」（差异仅作核查依据，不定责）→ 建立整件/分区补救工单 → 顾客同意后开始处理、
   走钟、结束、复验 → 整件复验 → 登记顾客结果 → 登记补偿（人工确认+付款回执）→ 归还 → 结案。
   （未回店不能开工、未获同意不能开工、未归还/回执未知不能结案，均会给出中文提示。）

## 目录结构

```
backend/            FastAPI 后端
  app/models.py     数据模型（订单/衣物/批次/机台运行/质检/取衣/事件 + 售后案件/照片/回店核验/补救工单/分区/处理段/补偿）
  app/scheduler.py  排程（FCFS / 期限内调序少清机）
  app/machine_service.py  机台运行状态机（本地设备模拟端）
  app/aftersales_service.py  售后领域服务（状态机、结案前置条件、WHOLE/ZONED 排程比较）
  app/routers/      收衣/确认/批次/机台/质检/取衣/售后/演示 API
  tests/            场景测试（首洗 11 项 + 售后 19 项）
frontend/           Vue 3 + Element Plus 前端（六大界面 + 设备模拟面板 + 售后处置）
docker-compose.yml  一键启动（db + backend + frontend）
```

## 新增数据表

| 表 | 说明 |
| --- | --- |
| `aftersales_cases` | 售后案件：关联衣物/首次交付，状态机，回店/归还/首付快照 |
| `aftersales_photos` | 售后照片，`source` 区分顾客 / 门店当时 |
| `return_verifications` | 回店实物核验，`responsibility_determined` 固定为 0（不定责） |
| `remedy_orders` | 补救工单（独立作业身份），免费依据、首付快照、整件同意/复验 |
| `remedy_zones` | 补救分区：同意状态、独立标记、争议保护范围、处理状态 |
| `remedy_segments` | 处理段（追加式）：`attempt_no`、实际起止、分区复验结果 |
| `compensations` | 退款/补偿：金额+接受人人工确认、付款与回执状态 |
