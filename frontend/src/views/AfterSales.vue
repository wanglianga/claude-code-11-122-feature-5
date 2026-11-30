<template>
  <div>
    <el-alert type="info" class="page-card" :closable="false"
              title="售后（取回后投诉）：关联原衣物身份与首次交付；顾客照片与门店当时照片分别保留，差异只作核查依据，系统不自动裁定责任。补救为独立作业身份，不改写首洗记录。" />

    <el-row :gutter="16">
      <el-col :span="8">
        <el-card class="page-card">
          <template #header>登记售后申请（收衣员）</template>
          <el-form label-width="90px" size="small">
            <el-form-item label="投诉衣物">
              <el-select v-model="form.garment_id" filterable placeholder="选择已交付衣物" style="width: 100%">
                <el-option v-for="g in deliveredGarments" :key="g.id"
                           :label="`${g.tag} · ${g.description}`" :value="g.id" />
              </el-select>
            </el-form-item>
            <el-form-item label="投诉内容">
              <el-input v-model="form.complaint" type="textarea" :rows="2"
                        placeholder="如：取回后污渍仍在" />
            </el-form-item>
            <el-form-item label="首付金额">
              <el-input-number v-model="form.original_paid_amount" :min="0" :precision="2" style="width: 140px" />
            </el-form-item>
            <el-form-item label="套餐扣次">
              <el-input-number v-model="form.original_package_uses" :min="0" style="width: 140px" />
            </el-form-item>
            <el-form-item label="费用备注">
              <el-input v-model="form.original_charge_note" placeholder="首次已扣次/付款说明" />
            </el-form-item>
            <el-button type="primary" :disabled="!form.garment_id || !form.complaint"
                       @click="createCase">提交售后申请</el-button>
          </el-form>
        </el-card>

        <el-card class="page-card">
          <template #header>案件列表</template>
          <el-table :data="cases" size="small" highlight-current-row @current-change="selectCase" max-height="420">
            <el-table-column prop="code" label="案件" width="90" />
            <el-table-column prop="garment_tag" label="衣物" width="90" />
            <el-table-column label="状态" width="120">
              <template #default="{ row }">
                <el-tag size="small" :type="statusType(row.status)">{{ statusLabel(row.status) }}</el-tag>
              </template>
            </el-table-column>
          </el-table>
        </el-card>
      </el-col>

      <el-col :span="16">
        <el-card v-if="!detail" class="page-card"><el-empty description="选择或新建售后案件" /></el-card>
        <template v-else>
          <el-card class="page-card">
            <template #header>
              <span>案件 {{ detail.code }} · 衣物 {{ detail.garment_tag }} · 订单 {{ detail.order_code }}</span>
              <el-tag size="small" style="margin-left: 8px">{{ statusLabel(detail.status) }}</el-tag>
            </template>
            <el-descriptions :column="3" size="small" border>
              <el-descriptions-item label="投诉内容">{{ detail.complaint }}</el-descriptions-item>
              <el-descriptions-item label="首次交付">{{ detail.first_pickup_id ? `取衣单 #${detail.first_pickup_id} · T+${detail.first_delivered_sim}` : '—' }}</el-descriptions-item>
              <el-descriptions-item label="回店状态">
                <el-tag size="small" :type="detail.return_status === 'RETURNED' ? 'success' : 'warning'">
                  {{ detail.return_status === 'RETURNED' ? '已回店' : '未回店（顾客处）' }}
                </el-tag>
              </el-descriptions-item>
              <el-descriptions-item label="原付款">{{ detail.original_service.paid_amount }} 元</el-descriptions-item>
              <el-descriptions-item label="原套餐扣次">{{ detail.original_service.package_uses }}</el-descriptions-item>
              <el-descriptions-item label="实物归还">
                <el-tag size="small" :type="detail.handback_status === 'HANDED_BACK' ? 'success' : 'info'">
                  {{ handbackLabel(detail.handback_status) }}
                </el-tag>
              </el-descriptions-item>
            </el-descriptions>
            <p class="muted" style="margin-top: 8px">{{ detail.original_service.note }}</p>

            <el-divider content-position="left">照片（顾客 / 门店当时分别保留）</el-divider>
            <el-row :gutter="12">
              <el-col :span="12">
                <div><b>顾客照片</b>（{{ detail.photos.customer.length }}）</div>
                <div style="margin: 6px 0">
                  <el-upload :show-file-list="false" accept="image/*"
                             :http-request="(o) => uploadPhoto('CUSTOMER', o.file)">
                    <el-button size="small">上传顾客照片</el-button>
                  </el-upload>
                </div>
                <el-space wrap>
                  <el-image v-for="p in detail.photos.customer" :key="p.id" :src="p.url"
                            fit="cover" style="width: 64px; height: 64px"
                            :preview-src-list="detail.photos.customer.map(x => x.url)" preview-teleported />
                </el-space>
              </el-col>
              <el-col :span="12">
                <div><b>门店收衣当时照片</b>（{{ detail.photos.store_at_time.length }}）</div>
                <div class="muted" style="font-size: 12px; margin: 6px 0">收衣时自动快照原外观照片</div>
                <el-space wrap>
                  <el-image v-for="p in detail.photos.store_at_time" :key="p.id" :src="p.url"
                            fit="cover" style="width: 64px; height: 64px"
                            :preview-src-list="detail.photos.store_at_time.map(x => x.url)" preview-teleported />
                </el-space>
              </el-col>
            </el-row>

            <el-divider content-position="left">回店实物核验</el-divider>
            <div v-if="detail.return_verification">
              <el-descriptions :column="2" size="small" border>
                <el-descriptions-item label="实物状态">{{ detail.return_verification.return_condition || '—' }}</el-descriptions-item>
                <el-descriptions-item label="标签可识别">{{ detail.return_verification.tag_intact ? '是' : '否' }}</el-descriptions-item>
                <el-descriptions-item label="差异（核查依据）" :span="2">{{ detail.return_verification.differences || '—' }}</el-descriptions-item>
                <el-descriptions-item label="系统定责" :span="2">
                  <el-tag size="small" type="info">不自动裁定（核查依据）</el-tag>
                  <span class="muted"> {{ detail.return_verification.note }}</span>
                </el-descriptions-item>
              </el-descriptions>
            </div>
            <div v-else>
              <el-form :inline="true" size="small">
                <el-form-item label="实物状态">
                  <el-input v-model="ret.return_condition" placeholder="如：完好、标签可识别" />
                </el-form-item>
                <el-form-item label="与当时差异">
                  <el-input v-model="ret.differences" style="width: 320px" placeholder="差异仅作核查依据" />
                </el-form-item>
              </el-form>
              <el-button size="small" type="primary" @click="recordReturn">登记实物回店并核验</el-button>
              <span class="muted" style="margin-left: 8px">衣物只有实际回店后才能开工</span>
            </div>
          </el-card>

          <!-- 补救工单 -->
          <el-card class="page-card">
            <template #header>
              <span>补救工单</span>
              <span class="muted" style="margin-left: 8px">每次补救为独立作业身份；首洗付款/扣次快照保留，免费复洗依据单独记录</span>
            </template>

            <div v-if="!detail.remedy_orders.length">
              <el-form :inline="true" size="small">
                <el-form-item label="组织方式">
                  <el-radio-group v-model="newRo.mode">
                    <el-radio value="WHOLE">整件同意后一次复洗</el-radio>
                    <el-radio value="ZONED">分区处理（工艺独立）</el-radio>
                  </el-radio-group>
                </el-form-item>
                <el-form-item label="免费依据">
                  <el-input v-model="newRo.free_basis" placeholder="如：首检不合格免费复洗，依据质检记录" style="width: 280px" />
                </el-form-item>
              </el-form>
              <div v-if="newRo.mode === 'WHOLE'">
                <p class="muted">整件模式：等齐顾客整件同意后一次复洗；少分段往返但需等齐同意，不能为提早开工默认同意。</p>
                <el-button size="small" type="primary" :disabled="detail.return_status !== 'RETURNED'"
                           @click="createRemedy([])">建立整件补救工单</el-button>
              </div>
              <div v-else>
                <p class="muted">分区模式：仅当各分区工艺相互独立时可用；已同意且无争议的分区先处理，争议/未同意部位标注保护范围暂不处理。</p>
                <el-table :data="newRo.zones" size="small" border style="margin-bottom: 8px">
                  <el-table-column label="分区名" width="120">
                    <template #default="{ row }"><el-input v-model="row.name" size="small" /></template>
                  </el-table-column>
                  <el-table-column label="分钟" width="90">
                    <template #default="{ row }"><el-input-number v-model="row.minutes" :min="1" size="small" /></template>
                  </el-table-column>
                  <el-table-column label="争议部位" width="90">
                    <template #default="{ row }"><el-switch v-model="row.disputed" size="small" /></template>
                  </el-table-column>
                  <el-table-column label="工艺独立" width="90">
                    <template #default="{ row }"><el-switch v-model="row.independent" size="small" /></template>
                  </el-table-column>
                  <el-table-column label="保护范围说明">
                    <template #default="{ row }"><el-input v-model="row.protection_scope" size="small" /></template>
                  </el-table-column>
                </el-table>
                <el-button size="small" @click="newRo.zones.push({ name: '', minutes: 10, disputed: false, independent: true, protection_scope: '' })">+ 分区</el-button>
                <el-button size="small" type="primary" :disabled="detail.return_status !== 'RETURNED'"
                           @click="createRemedy(newRo.zones)">建立分区补救工单</el-button>
              </div>
            </div>

            <div v-for="ro in detail.remedy_orders" :key="ro.id" style="margin-top: 8px">
              <h4>
                工单 {{ ro.code }}（{{ ro.mode === 'WHOLE' ? '整件' : '分区' }}）
                <el-tag size="small" :type="ro.status === 'DONE' ? 'success' : 'warning'">{{ ro.status }}</el-tag>
                <el-tag size="small" type="info">免费复洗：{{ ro.free_basis }}</el-tag>
              </h4>
              <p class="muted">首洗付款快照 {{ ro.paid_snapshot }} 元 / 扣次 {{ ro.package_uses_snapshot }}（保留不复算）</p>

              <template v-if="ro.mode === 'WHOLE'">
                <el-button v-if="ro.whole_consent_status !== 'CONSENTED'" size="small" type="success"
                           @click="consentWhole(ro)">顾客整件同意</el-button>
                <el-tag v-else size="small" type="success">整件已同意 {{ ro.whole_consent_by }}</el-tag>
                <el-button size="small" type="primary" :disabled="ro.whole_consent_status !== 'CONSENTED'"
                           @click="startSegment(ro)">开始整件处理</el-button>
              </template>

              <el-table v-if="ro.zones.length" :data="ro.zones" size="small" border style="margin-top: 6px">
                <el-table-column prop="name" label="分区" width="90" />
                <el-table-column label="同意" width="110">
                  <template #default="{ row }">
                    <el-tag size="small" :type="zoneType(row.consent_status)">{{ row.consent_status }}</el-tag>
                  </template>
                </el-table-column>
                <el-table-column label="处理" width="140">
                  <template #default="{ row }">{{ row.process_status }}</template>
                </el-table-column>
                <el-table-column prop="protection_scope" label="保护范围" show-overflow-tooltip />
                <el-table-column label="操作" width="280">
                  <template #default="{ row }">
                    <el-button v-if="row.consent_status === 'PENDING'" size="small" type="success"
                               @click="consentZone(row)">同意</el-button>
                    <el-button v-if="row.consent_status === 'PENDING'" size="small" type="danger"
                               @click="refuseZone(row)">拒绝</el-button>
                    <el-button v-if="row.consent_status === 'CONSENTED' && row.process_status === 'NOT_STARTED'"
                               size="small" type="warning" @click="withdrawZone(row)">撤回同意</el-button>
                    <el-button v-if="row.consent_status === 'CONSENTED' && (row.process_status === 'NOT_STARTED' || row.process_status === 'REVERIFY_FAILED')"
                               size="small" type="primary" @click="startSegment(ro, row.id)">开始处理</el-button>
                    <el-button v-if="row.process_status === 'AWAITING_REVERIFY'" size="small"
                               type="success" @click="reverifyZone(row)">分区复验</el-button>
                  </template>
                </el-table-column>
              </el-table>
              <div v-if="ro.mode === 'ZONED'" style="margin-top: 6px">
                <el-button size="small" type="success" @click="wholeReverify(ro)">整件复验（分区完工后仍须整件复验）</el-button>
              </div>

              <el-divider content-position="left">处理段（已发生事实，追加不改写）</el-divider>
              <el-table :data="ro.segments" size="small" border>
                <el-table-column prop="zone_name" label="分区" width="90" />
                <el-table-column prop="attempt_no" label="第几次" width="70" />
                <el-table-column prop="minutes" label="分钟" width="70" />
                <el-table-column label="实际起止" width="160">
                  <template #default="{ row }">
                    T+{{ row.actual_start_sim ?? '—' }} ~ T+{{ row.actual_finish_sim ?? '—' }}
                  </template>
                </el-table-column>
                <el-table-column label="状态" width="220">
                  <template #default="{ row }">
                    <el-tag size="small" :type="row.status === 'DONE' ? 'success' : 'warning'">{{ row.status }}</el-tag>
                    <el-button v-if="row.status === 'IN_PROGRESS'" size="small" type="primary"
                               style="margin-left: 6px" @click="finishSegment(row)">结束处理</el-button>
                    <el-tag v-if="row.verify_result" size="small" style="margin-left: 6px"
                            :type="row.verify_result === 'PASS' ? 'success' : 'danger'">复验 {{ row.verify_result }}</el-tag>
                  </template>
                </el-table-column>
              </el-table>
              <p v-if="ro.whole_reverify_result" class="muted">整件复验：{{ ro.whole_reverify_result }}（{{ ro.whole_reverify_by }} T+{{ ro.whole_reverify_sim }}）</p>
            </div>
          </el-card>

          <!-- 处理结果 / 补偿 / 归还 / 结案 -->
          <el-card class="page-card">
            <template #header>处理结果确认 · 补偿 · 归还 · 结案</template>
            <el-form :inline="true" size="small">
              <el-form-item label="顾客结果">
                <template v-if="!detail.customer_result.confirmed_by">
                  <el-input v-model="resultNote.note" placeholder="处理结果备注" style="width: 240px" />
                  <el-button size="small" type="success" style="margin-left: 6px" @click="confirmResult">登记顾客确认</el-button>
                </template>
                <el-tag v-else size="small" type="success">已确认：{{ detail.customer_result.confirmed_by }}（{{ detail.customer_result.note }}）</el-tag>
              </el-form-item>
            </el-form>

            <el-divider content-position="left">补偿 / 退款（金额与接受人须人工确认；质检结论不直接触发付款）</el-divider>
            <div v-if="detail.compensation">
              <el-descriptions :column="4" size="small" border>
                <el-descriptions-item label="类型">{{ detail.compensation.type }}</el-descriptions-item>
                <el-descriptions-item label="金额">{{ detail.compensation.amount }}</el-descriptions-item>
                <el-descriptions-item label="接受人">{{ detail.compensation.recipient }}</el-descriptions-item>
                <el-descriptions-item label="状态">
                  <el-tag size="small" :type="detail.compensation.status === 'PAID' ? 'success' : detail.compensation.status === 'RECEIPT_UNKNOWN' ? 'danger' : 'warning'">
                    {{ detail.compensation.status }}
                  </el-tag>
                </el-descriptions-item>
              </el-descriptions>
              <el-button v-if="detail.compensation.status === 'PROPOSED'" size="small" type="warning"
                         @click="confirmComp">人工确认金额与接受人</el-button>
              <template v-if="detail.compensation.status === 'CONFIRMED'">
                <el-button size="small" type="success" @click="payComp(true)">登记付款（回执已知）</el-button>
                <el-button size="small" type="danger" @click="payComp(false)">登记付款（回执未知）</el-button>
              </template>
              <el-button v-if="detail.compensation.status === 'RECEIPT_UNKNOWN'" size="small" type="warning"
                         @click="confirmReceipt">补登记回执（转为已知）</el-button>
            </div>
            <el-form v-else :inline="true" size="small">
              <el-form-item label="类型">
                <el-select v-model="comp.type" style="width: 120px">
                  <el-option label="退款" value="REFUND" />
                  <el-option label="补偿" value="COMPENSATION" />
                </el-select>
              </el-form-item>
              <el-form-item label="金额"><el-input-number v-model="comp.amount" :min="0" :precision="2" /></el-form-item>
              <el-form-item label="接受人"><el-input v-model="comp.recipient" /></el-form-item>
              <el-button size="small" @click="proposeComp">登记补偿（待人工确认）</el-button>
            </el-form>

            <el-divider content-position="left">归还与结案</el-divider>
            <el-button size="small" type="primary" @click="handback(false)">实物已归还顾客</el-button>
            <el-button size="small" @click="handback(true)">顾客暂留（未归还）</el-button>
            <div style="margin-top: 10px">
              <b>结案前置条件：</b>
              <el-space wrap>
                <el-tag v-for="c in detail.close_readiness.checks" :key="c.key"
                        size="small" :type="c.ok ? 'success' : 'danger'">
                  {{ c.ok ? '✓' : '✗' }} {{ c.label }}
                </el-tag>
              </el-space>
            </div>
            <el-button type="danger" style="margin-top: 8px" :disabled="!detail.close_readiness.ok"
                       @click="closeCase">结案（须满足全部条件）</el-button>
          </el-card>
        </template>
      </el-col>
    </el-row>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import api from '../api'

const cases = ref([])
const detail = ref(null)
const orders = ref([])
const ordersDetail = ref({})
const form = ref({ original_paid_amount: 0, original_package_uses: 0, original_charge_note: '' })
const newRo = ref({ mode: 'WHOLE', free_basis: '', zones: [{ name: '前片', minutes: 10, disputed: false, independent: true, protection_scope: '' }] })
const ret = ref({ return_condition: '', differences: '' })
const resultNote = ref({ note: '' })
const comp = ref({ type: 'REFUND', amount: 0, recipient: '' })

const deliveredGarments = computed(() => {
  const out = []
  Object.values(ordersDetail.value).forEach((d) => {
    d.garments.forEach((g) => {
      if (g.status === 'DELIVERED') out.push(g)
    })
  })
  return out
})

const STATUS = {
  OPEN: '已提交', AWAITING_RETURN: '待回店', RETURNED: '已回店核验',
  AWAITING_CONSENT: '待顾客同意', CONSENT_WITHDRAWN: '顾客撤回同意',
  REMEDY_IN_PROGRESS: '补救处理中', REMEDY_DONE: '补救完成',
  AWAITING_RESULT_CONFIRM: '待顾客确认结果', SETTLING: '待结案', CLOSED: '已结案',
}
function statusLabel(s) { return STATUS[s] || s }
function statusType(s) {
  if (s === 'CLOSED' || s === 'REMEDY_DONE') return 'success'
  if (s === 'CONSENT_WITHDRAWN' || s === 'AWAITING_RETURN') return 'warning'
  return 'info'
}
function handbackLabel(s) {
  return { NOT_HANDED_BACK: '未归还', HANDED_BACK: '已归还', PENDING_CUSTOMER: '顾客暂留未归还' }[s] || s
}
function zoneType(s) {
  return { CONSENTED: 'success', REFUSED: 'danger', WITHDRAWN: 'warning', PENDING: 'info' }[s] || 'info'
}

async function load() {
  const { data } = await api.get('/aftersales/cases')
  cases.value = data
  const { data: os } = await api.get('/orders')
  orders.value = os
  const dets = await Promise.all(os.map((o) => api.get(`/orders/${o.id}`)))
  const map = {}
  dets.forEach(({ data: d }) => (map[d.id] = d))
  ordersDetail.value = map
}

async function loadDetail(id) {
  const { data } = await api.get(`/aftersales/cases/${id}`)
  detail.value = data
}

async function selectCase(row) {
  if (!row) return
  await loadDetail(row.id)
}

async function createCase() {
  const { data } = await api.post('/aftersales/cases', form.value)
  ElMessage.success(`售后案件 ${data.code} 已建立`)
  form.value = { original_paid_amount: 0, original_package_uses: 0, original_charge_note: '' }
  await load()
  await loadDetail(data.id)
}

async function uploadPhoto(source, file) {
  const fd = new FormData()
  fd.append('file', file)
  await api.post(`/aftersales/cases/${detail.value.id}/photos?source=${source}`, fd)
  ElMessage.success('照片已上传')
  await loadDetail(detail.value.id)
}

async function recordReturn() {
  await api.post(`/aftersales/cases/${detail.value.id}/return`, {
    return_condition: ret.value.return_condition,
    differences: ret.value.differences,
    tag_intact: true,
  })
  ElMessage.success('实物已回店并核验（差异仅作核查依据）')
  await loadDetail(detail.value.id)
}

async function createRemedy(zones) {
  const body = { mode: newRo.value.mode, free_basis: newRo.value.free_basis, zones: zones.filter((z) => z.name) }
  await api.post(`/aftersales/cases/${detail.value.id}/remedy-orders`, body)
  ElMessage.success('补救工单已建立（独立作业身份）')
  await loadDetail(detail.value.id)
}

async function consentWhole(ro) {
  const name = await askName()
  await api.post(`/aftersales/remedy-orders/${ro.id}/consent-whole`, { customer_name: name })
  await loadDetail(detail.value.id)
}
async function consentZone(z) {
  const name = await askName()
  await api.post(`/aftersales/zones/${z.id}/consent`, { customer_name: name })
  await loadDetail(detail.value.id)
}
async function withdrawZone(z) {
  const name = await askName()
  await api.post(`/aftersales/zones/${z.id}/withdraw`, { customer_name: name })
  await loadDetail(detail.value.id)
}
async function refuseZone(z) {
  const { value } = await ElMessageBox.prompt('请输入拒绝原因（用于标注保护范围）', '拒绝该部位处理', {
    inputPlaceholder: '如：担心褪色，暂不处理',
  })
  await api.post(`/aftersales/zones/${z.id}/refuse`, { customer_name: detail.value.customer || '顾客', reason: value })
  await loadDetail(detail.value.id)
}
async function startSegment(ro, zoneId = null) {
  await api.post(`/aftersales/remedy-orders/${ro.id}/segments/start`, { zone_id: zoneId })
  ElMessage.success('已开始处理')
  await loadDetail(detail.value.id)
}
async function finishSegment(seg) {
  await api.post(`/aftersales/segments/${seg.id}/finish`)
  ElMessage.success('处理完成，待复验')
  await loadDetail(detail.value.id)
}
async function reverifyZone(z) {
  // 找到该区最近的处理段
  const segs = detail.value.remedy_orders.flatMap((r) => r.segments).filter((s) => s.zone_id === z.id && s.status === 'DONE' && !s.verify_result)
  const seg = segs[segs.length - 1]
  if (!seg) return ElMessage.warning('没有待复验的处理段')
  const { value } = await ElMessageBox.prompt('复验结果 PASS 或 FAIL', '分区复验', { inputValue: 'PASS' })
  await api.post(`/aftersales/segments/${seg.id}/reverify`, { result: value.trim().toUpperCase() })
  await loadDetail(detail.value.id)
}
async function wholeReverify(ro) {
  const { value } = await ElMessageBox.prompt('整件复验结果 PASS 或 FAIL', '整件复验', { inputValue: 'PASS' })
  await api.post(`/aftersales/remedy-orders/${ro.id}/whole-reverify`, { result: value.trim().toUpperCase() })
  await loadDetail(detail.value.id)
}
async function confirmResult() {
  const name = await askName()
  await api.post(`/aftersales/cases/${detail.value.id}/result-confirm`, { customer_name: name, note: resultNote.value.note })
  await loadDetail(detail.value.id)
}
async function proposeComp() {
  await api.post(`/aftersales/cases/${detail.value.id}/compensation`, comp.value)
  ElMessage.success('补偿已登记，待人工确认')
  await loadDetail(detail.value.id)
}
async function confirmComp() {
  const name = await askName()
  await api.post(`/aftersales/compensations/${detail.value.compensation.id}/confirm`, { confirmed_by: name })
  await loadDetail(detail.value.id)
}
async function payComp(known) {
  await api.post(`/aftersales/compensations/${detail.value.compensation.id}/pay`,
    { receipt_known: known, receipt_note: known ? '回执已知' : '回执未知' })
  await loadDetail(detail.value.id)
}
async function confirmReceipt() {
  await api.post(`/aftersales/compensations/${detail.value.compensation.id}/confirm-receipt`,
    { receipt_note: '回执已补登记' })
  await loadDetail(detail.value.id)
}
async function handback(pending) {
  await api.post(`/aftersales/cases/${detail.value.id}/handback`, { pending_customer: pending })
  await loadDetail(detail.value.id)
}
async function closeCase() {
  await api.post(`/aftersales/cases/${detail.value.id}/close`, {})
  ElMessage.success('案件已结案')
  await load()
  await loadDetail(detail.value.id)
}

async function askName() {
  const { value } = await ElMessageBox.prompt('请输入顾客姓名以登记确认', '顾客确认', {
    inputValue: detail.value?.customer || '',
  })
  return value
}

onMounted(load)
</script>
