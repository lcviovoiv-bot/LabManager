<template>
  <div class="lm-page">
    <el-card>
      <template #header>
        <div class="lm-panel-head">
          <h2 class="lm-panel-title">耗材试剂物料台账</h2>
          <div class="lm-panel-actions">
            <el-button v-if="session.canManageMember" size="small" :disabled="session.licenseReadOnly" @click="materialDialog = true">新增物料主档</el-button>
            <el-button v-if="session.canManageMember" type="primary" size="small" :disabled="session.licenseReadOnly" @click="batchDialog = true">新批次入库（生成二维码）</el-button>
            <el-button type="success" size="small" :disabled="session.licenseReadOnly" @click="openClaim()">即时领用（FEFO）</el-button>
            <el-button size="small" @click="load">刷新</el-button>
          </div>
        </div>
      </template>

      <el-table :data="materials" size="small" empty-text="暂无物料主档">
        <el-table-column prop="name" label="物料名称" min-width="140" />
        <el-table-column prop="casNo" label="CAS 号" width="120" />
        <el-table-column prop="brand" label="品牌" width="110" />
        <el-table-column prop="totalRemaining" label="当前总余量" width="110" />
        <el-table-column prop="baseUnit" label="单位" width="70" />
        <el-table-column label="管控等级" width="120">
          <template #default="{ row }">
            <el-tag :type="row.hazardLevel >= 2 ? 'danger' : row.hazardLevel === 1 ? 'warning' : 'info'" size="small">
              {{ row.hazardLevel >= 2 ? '管控试剂' : row.hazardLevel === 1 ? '一般危化品' : '普通耗材' }}
            </el-tag>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-card>
      <template #header>
        <div class="lm-panel-head">
          <h2 class="lm-panel-title">批次库存与容器二维码标签</h2>
          <el-select v-model="batchFilterMaterialId" clearable placeholder="按物料筛选" size="small" style="width: 220px" @change="loadBatches">
            <el-option v-for="m in materials" :key="m.id" :label="m.name" :value="m.id" />
          </el-select>
        </div>
      </template>
      <el-table :data="batches" size="small" empty-text="暂无批次">
        <el-table-column prop="batchCode" label="批次编号" min-width="150" />
        <el-table-column prop="materialName" label="物料" width="130" />
        <el-table-column prop="remainingQty" label="剩余数量" width="100" />
        <el-table-column prop="baseUnit" label="单位" width="70" />
        <el-table-column prop="location" label="库位" width="120" />
        <el-table-column prop="expireDate" label="有效期" width="110" />
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag :type="statusTagType(row.status)" size="small">{{ statusLabel(row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="140">
          <template #default="{ row }">
            <el-button type="primary" link size="small" @click="showLabel(row)">标签预览/打印</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-card header="软阻断库存差异待核对队列（库管员盘点补录）">
      <el-table :data="pendingReconcile" size="small" empty-text="暂无库存差异记录">
        <el-table-column prop="materialName" label="物料" />
        <el-table-column prop="shortageQty" label="差额" width="100" />
        <el-table-column prop="baseUnit" label="单位" width="70" />
        <el-table-column prop="operatorName" label="提交人" width="100" />
        <el-table-column prop="createdAt" label="发生时间" />
        <el-table-column label="操作" width="110">
          <template #default="{ row }">
            <el-button v-if="session.canManageMember" type="success" link size="small" :disabled="session.licenseReadOnly" @click="openReconcile(row)">
              盘点核销
            </el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-dialog v-model="materialDialog" title="新增物料主档" width="460px">
      <el-form :model="materialForm" label-width="84px">
        <el-form-item label="物料名称"><el-input v-model="materialForm.name" /></el-form-item>
        <el-form-item label="CAS 号"><el-input v-model="materialForm.casNo" placeholder="选填，如 64-17-5" /></el-form-item>
        <el-form-item label="品牌"><el-input v-model="materialForm.brand" /></el-form-item>
        <el-form-item label="基准单位"><el-input v-model="materialForm.baseUnit" placeholder="mL / g / 支" /></el-form-item>
        <el-form-item label="安全库存"><el-input-number v-model="materialForm.safetyStock" :min="0" /></el-form-item>
        <el-form-item label="管控等级">
          <el-select v-model="materialForm.hazardLevel" style="width: 100%">
            <el-option label="0 - 普通耗材" :value="0" />
            <el-option label="1 - 一般危化品" :value="1" />
            <el-option label="2 - 管控试剂（易制毒/爆）" :value="2" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="materialDialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitMaterial">保存物料</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="batchDialog" title="新批次入库" width="480px">
      <el-form :model="batchForm" label-width="90px">
        <el-form-item label="选择物料">
          <el-select v-model="batchForm.materialId" style="width: 100%">
            <el-option v-for="m in materials" :key="m.id" :label="`${m.name} (${m.baseUnit})`" :value="m.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="初始数量"><el-input-number v-model="batchForm.initialQty" :min="1" /></el-form-item>
        <el-form-item label="存放位置"><el-input v-model="batchForm.location" placeholder="如 302室-A柜-2层" /></el-form-item>
        <el-form-item label="入库日期">
          <el-date-picker v-model="batchForm.inDate" type="date" value-format="YYYY-MM-DD" placeholder="默认今天" style="width: 100%" />
        </el-form-item>
        <el-form-item label="有效期至">
          <el-date-picker v-model="batchForm.expireDate" type="date" value-format="YYYY-MM-DD" placeholder="YYYY-MM-DD" style="width: 100%" />
        </el-form-item>
        <el-form-item label="批次编号"><el-input v-model="batchForm.batchCode" placeholder="选填，留空自动生成" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="batchDialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitBatch">确认入库</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="claimDialog" title="即时领用（FEFO 先到期先扣）" width="440px">
      <el-form :model="claimForm" label-width="84px">
        <el-form-item label="选择物料">
          <el-select v-model="claimForm.materialId" style="width: 100%">
            <el-option v-for="m in materials" :key="m.id" :label="`${m.name} (余量 ${m.totalRemaining}${m.baseUnit})`" :value="m.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="领用数量"><el-input-number v-model="claimForm.quantity" :min="0.01" :precision="2" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="claimDialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitClaim">确认领用</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="labelDialog" :title="`容器标签：${labelBatch?.batchCode || ''}`" width="520px">
      <div v-if="labelBlobUrl" style="border: 1px solid var(--lm-border-subtle); background: #fff; padding: 8px; border-radius: var(--lm-radius-control); text-align: center">
        <img :src="labelBlobUrl" alt="容器二维码标签" style="max-width: 100%; height: auto; display: inline-block" />
      </div>
      <template #footer>
        <el-button @click="labelDialog = false">关闭</el-button>
        <el-button type="primary" :disabled="!labelBlobUrl" @click="printLabel">打印标签</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="reconcileDialog" :title="`库存差异核销：${reconcileTarget?.materialName || ''}`" width="460px">
      <el-form :model="reconcileForm" label-width="110px">
        <el-form-item label="差额数量">
          <span>{{ reconcileTarget?.shortageQty }} {{ reconcileTarget?.baseUnit }}</span>
        </el-form-item>
        <el-form-item label="处理方式">
          <el-radio-group v-model="reconcileForm.mode">
            <el-radio label="WRITE_OFF" value="WRITE_OFF">盘亏销账关闭</el-radio>
            <el-radio label="DEDUCT_STOCK" value="DEDUCT_STOCK">补扣现有库存</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="reconcileForm.remark" type="textarea" :rows="2" placeholder="盘点说明" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="reconcileDialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitReconcile">确认核销</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { getErrorMessage, http } from '../api/http'
import { useSessionStore } from '../stores/session'

const session = useSessionStore()
const saving = ref(false)
const materials = ref<any[]>([])
const batches = ref<any[]>([])
const batchFilterMaterialId = ref<number | undefined>(undefined)
const pendingReconcile = ref<any[]>([])

const materialDialog = ref(false)
const materialForm = reactive({ name: '', casNo: '', brand: '', baseUnit: 'mL', safetyStock: 100, hazardLevel: 0 })

const batchDialog = ref(false)
const batchForm = reactive({
  materialId: undefined as number | undefined,
  initialQty: 500,
  location: '',
  inDate: '',
  expireDate: '2027-12-31',
  batchCode: ''
})

const claimDialog = ref(false)
const claimForm = reactive({ materialId: undefined as number | undefined, quantity: 10 })
const claimIdemKey = ref('')

const labelDialog = ref(false)
const labelBatch = ref<any>(null)
const labelBlobUrl = ref('')

function revokeLabelBlobUrl() {
  if (labelBlobUrl.value) {
    URL.revokeObjectURL(labelBlobUrl.value)
    labelBlobUrl.value = ''
  }
}

watch(labelDialog, (open) => {
  if (!open) {
    revokeLabelBlobUrl()
  }
})

onBeforeUnmount(() => {
  revokeLabelBlobUrl()
})

const reconcileDialog = ref(false)
const reconcileTarget = ref<any>(null)
const reconcileForm = reactive({ mode: 'WRITE_OFF', remark: '' })

function statusLabel(status: number): string {
  return { 1: '在库可用', 2: '已用完', 3: '已过期', 4: '已报废' }[status] || String(status)
}
function statusTagType(status: number): string {
  if (status === 1) return 'success'
  if (status === 3) return 'danger'
  return 'info'
}

async function load() {
  try {
    const [mRes, pRes]: any = await Promise.all([
      http.get('/materials'),
      http.get('/stock-usages/pending-reconcile')
    ])
    materials.value = mRes.data || []
    pendingReconcile.value = pRes.data || []
    await loadBatches()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '加载库存数据失败'))
  }
}

async function loadBatches() {
  try {
    const params = batchFilterMaterialId.value ? { materialId: batchFilterMaterialId.value } : {}
    const res: any = await http.get('/stock-batches', { params })
    batches.value = res.data || []
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '加载批次列表失败'))
  }
}

async function submitMaterial() {
  if (!materialForm.name.trim() || !materialForm.baseUnit.trim()) {
    ElMessage.warning('请填写物料名称与基准单位')
    return
  }
  saving.value = true
  try {
    await http.post('/materials', {
      ...materialForm,
      name: materialForm.name.trim(),
      casNo: materialForm.casNo.trim() || undefined
    })
    ElMessage.success('物料主档已创建')
    materialDialog.value = false
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '创建物料失败'))
  } finally {
    saving.value = false
  }
}

async function submitBatch() {
  if (!batchForm.materialId || !batchForm.expireDate) {
    ElMessage.warning('请选择物料并填写有效期')
    return
  }
  saving.value = true
  try {
    const res: any = await http.post('/stock-batches', {
      materialId: batchForm.materialId,
      initialQty: batchForm.initialQty,
      location: batchForm.location.trim() || undefined,
      inDate: batchForm.inDate || undefined,
      expireDate: batchForm.expireDate,
      batchCode: batchForm.batchCode.trim() || undefined
    })
    if (res.data?.isExpired) {
      ElMessage.warning(`已登记历史过期批次（${res.data.batchCode}），状态标记为已过期且不可被 FEFO 扣减`)
    } else {
      ElMessage.success(`入库成功，容器二维码编号：${res.data?.batchCode}`)
    }
    batchDialog.value = false
    batchForm.batchCode = ''
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '批次入库失败'))
  } finally {
    saving.value = false
  }
}

function openClaim() {
  claimIdemKey.value = (globalThis.crypto?.randomUUID?.() || `claim-${Date.now()}-${Math.random().toString(36).slice(2)}`).slice(0, 64)
  claimDialog.value = true
}

async function submitClaim() {
  if (!claimForm.materialId || !claimForm.quantity) {
    ElMessage.warning('请选择物料并填写领用数量')
    return
  }
  saving.value = true
  try {
    const res: any = await http.post(
      '/stock-usages/claim',
      { materialId: claimForm.materialId, quantity: claimForm.quantity },
      { headers: { 'Idempotency-Key': claimIdemKey.value } }
    )
    const d = res.data || {}
    if (d.status === 'PENDING_RECONCILE') {
      ElMessage.warning(d.tip || '账面余量不足，差额已记为待核对并通知库管员盘点')
    } else {
      ElMessage.success('FEFO 领用扣减成功')
    }
    claimDialog.value = false
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '领用失败'))
  } finally {
    saving.value = false
  }
}

async function showLabel(row: any) {
  try {
    const svg: any = await http.get(`/stock-batches/${row.id}/label.svg`, { responseType: 'text' })
    const svgText = typeof svg === 'string' ? svg : String(svg?.data || '')
    revokeLabelBlobUrl()
    labelBlobUrl.value = URL.createObjectURL(new Blob([svgText], { type: 'image/svg+xml;charset=utf-8' }))
    labelBatch.value = row
    labelDialog.value = true
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '生成标签失败'))
  }
}

function printLabel() {
  if (!labelBlobUrl.value) return
  const iframe = document.createElement('iframe')
  iframe.style.position = 'fixed'
  iframe.style.right = '0'
  iframe.style.bottom = '0'
  iframe.style.width = '0'
  iframe.style.height = '0'
  iframe.style.border = '0'
  document.body.appendChild(iframe)
  const doc = iframe.contentDocument
  if (!doc) {
    document.body.removeChild(iframe)
    return
  }
  doc.title = String(labelBatch.value?.batchCode || 'label')
  doc.body.style.margin = '0'
  const img = doc.createElement('img')
  img.alt = '容器二维码标签'
  img.style.maxWidth = '100%'
  img.style.display = 'block'
  img.onload = () => {
    iframe.contentWindow?.focus()
    iframe.contentWindow?.print()
    setTimeout(() => {
      if (iframe.parentNode) iframe.parentNode.removeChild(iframe)
    }, 1000)
  }
  img.src = labelBlobUrl.value
  doc.body.appendChild(img)
}

function openReconcile(row: any) {
  reconcileTarget.value = row
  reconcileForm.mode = 'WRITE_OFF'
  reconcileForm.remark = '库管盘点核销'
  reconcileDialog.value = true
}

async function submitReconcile() {
  if (!reconcileTarget.value) return
  saving.value = true
  try {
    const res: any = await http.post(`/stock-usages/${reconcileTarget.value.id}/reconcile`, {
      mode: reconcileForm.mode,
      adjustStock: reconcileForm.mode === 'DEDUCT_STOCK',
      remark: reconcileForm.remark
    })
    const d = res.data || {}
    if (d.mode === 'DEDUCT_STOCK') {
      ElMessage.success(`库存差异已核销，已补扣现有库存 ${d.supplementDeductedQty} ${reconcileTarget.value.baseUnit}`)
    } else {
      ElMessage.success('库存差异已销账关闭')
    }
    reconcileDialog.value = false
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '核销失败'))
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>
