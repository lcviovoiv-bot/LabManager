<template>
  <div>
    <el-card>
      <template #header>
        <div style="display: flex; justify-content: space-between; align-items: center">
          <span>M6 采购管理（≥¥5,000 强制 3 家比价 · 审批冻结预算 · 执行状态流转）</span>
          <div style="display: flex; gap: 8px">
            <el-button type="primary" size="small" :disabled="session.licenseReadOnly" @click="createDialog = true">发起采购申请</el-button>
            <el-button size="small" @click="load">刷新列表</el-button>
          </div>
        </div>
      </template>
      <el-table :data="purchases" size="small" empty-text="暂无采购申请">
        <el-table-column prop="id" label="单号" width="70" />
        <el-table-column prop="purchaseType" label="类型" width="120" />
        <el-table-column prop="supplierName" label="推荐供应商" min-width="130" />
        <el-table-column prop="estimatedAmount" label="预估金额(¥)" width="110" />
        <el-table-column prop="actualAmount" label="实付金额(¥)" width="110" />
        <el-table-column prop="status" label="状态" width="110">
          <template #default="{ row }">
            <el-tag size="small">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="冻结" width="90">
          <template #default="{ row }">
            <el-tag v-if="row.status !== 'PENDING' && row.status !== 'REJECTED'" :type="row.freezeReleased ? 'info' : 'warning'" size="small">
              {{ row.freezeReleased ? '已释放' : '冻结中' }}
            </el-tag>
            <span v-else>-</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="290">
          <template #default="{ row }">
            <template v-if="row.status === 'PENDING' && session.isApprover && row.applicantId !== session.userId">
              <el-button type="primary" link size="small" :disabled="session.licenseReadOnly" @click="approve(row.id)">
                审批并冻结预算
              </el-button>
              <el-button type="danger" link size="small" :disabled="session.licenseReadOnly" @click="reject(row.id)">
                驳回
              </el-button>
            </template>
            <el-button
              v-if="canTransition(row, 'ORDERED')"
              type="primary"
              link
              size="small"
              :disabled="session.licenseReadOnly"
              @click="openTransition(row, 'ORDERED')"
            >下单</el-button>
            <el-button
              v-if="canTransition(row, 'ARRIVED')"
              type="primary"
              link
              size="small"
              :disabled="session.licenseReadOnly"
              @click="openTransition(row, 'ARRIVED')"
            >到货</el-button>
            <el-button
              v-if="canTransition(row, 'ACCEPTED')"
              type="primary"
              link
              size="small"
              :disabled="session.licenseReadOnly"
              @click="openTransition(row, 'ACCEPTED')"
            >验收</el-button>
            <el-button
              v-if="canTransition(row, 'CLOSED')"
              type="success"
              link
              size="small"
              :disabled="session.licenseReadOnly"
              @click="openTransition(row, 'CLOSED')"
            >结案</el-button>
            <el-button
              v-if="canTransition(row, 'CANCELLED')"
              type="warning"
              link
              size="small"
              :disabled="session.licenseReadOnly"
              @click="openTransition(row, 'CANCELLED')"
            >取消</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-dialog v-model="createDialog" title="发起采购申请" width="560px">
      <el-form :model="form" label-width="100px">
        <el-form-item label="预算科目">
          <el-select v-model="form.budgetItemId" style="width: 100%">
            <el-option v-for="b in budgetItems" :key="b.id" :label="`${b.fundName} - ${b.category}`" :value="b.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="关联课题">
          <el-select v-model="form.projectId" clearable placeholder="选填" style="width: 100%">
            <el-option v-for="p in projects" :key="p.id" :label="`${p.projectCode} ${p.name}`" :value="p.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="采购类型">
          <el-select v-model="form.purchaseType" style="width: 100%">
            <el-option label="耗材 (CONSUMABLE)" value="CONSUMABLE" />
            <el-option label="试剂 (REAGENT)" value="REAGENT" />
            <el-option label="测试服务 (TEST_SERVICE)" value="TEST_SERVICE" />
            <el-option label="仪器设备 (EQUIPMENT)" value="EQUIPMENT" />
          </el-select>
        </el-form-item>
        <el-form-item label="推荐供应商"><el-input v-model="form.supplierName" /></el-form-item>
        <el-form-item label="预估金额(¥)"><el-input-number v-model="form.estimatedAmount" :min="1" :precision="2" /></el-form-item>
        <template v-if="form.estimatedAmount >= 5000">
          <el-alert type="warning" :closable="false" title="金额 ≥ ¥5,000 须填写 3 家不同供应商比价单，并勾选推荐成交供应商" style="margin-bottom: 12px" />
          <div v-for="(q, idx) in form.quotes" :key="idx" style="display: flex; gap: 8px; margin-bottom: 8px; align-items: center">
            <el-radio v-model="selectedQuoteIdx" :value="idx" style="margin-right: 4px" />
            <el-input v-model="q.supplierName" :placeholder="`供应商 ${idx + 1}`" />
            <el-input-number v-model="q.quoteAmount" :min="1" :precision="2" style="width: 160px" />
          </div>
        </template>
      </el-form>
      <template #footer>
        <el-button @click="createDialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitPurchase">提交采购申请</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="transDialog" :title="`采购状态流转：${transRow?.status || ''} → ${transTarget}`" width="440px">
      <el-form label-width="100px">
        <el-form-item label="采购单号">#{{ transRow?.id }}</el-form-item>
        <el-form-item v-if="transTarget === 'ACCEPTED' || transTarget === 'CLOSED'" label="实付金额(¥)">
          <el-input-number v-model="transForm.actualAmount" :min="0.01" :precision="2" placeholder="选填" />
        </el-form-item>
        <el-form-item label="备注/原因">
          <el-input v-model="transForm.reason" type="textarea" :rows="2" placeholder="选填" />
        </el-form-item>
        <el-alert
          v-if="transTarget === 'CANCELLED' || transTarget === 'CLOSED'"
          type="info"
          :closable="false"
          title="取消或结案时，系统会自动释放该采购单尚未核销的预算冻结额度。"
        />
      </el-form>
      <template #footer>
        <el-button @click="transDialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitTransition">确认流转</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { getErrorMessage, http } from '../api/http'
import { useSessionStore } from '../stores/session'

const session = useSessionStore()
const saving = ref(false)
const purchases = ref<any[]>([])
const budgetItems = ref<any[]>([])
const projects = ref<any[]>([])
const createDialog = ref(false)
const selectedQuoteIdx = ref(0)

const form = reactive({
  budgetItemId: undefined as number | undefined,
  projectId: undefined as number | undefined,
  purchaseType: 'REAGENT',
  supplierName: '',
  estimatedAmount: 1000,
  quotes: [
    { supplierName: '', quoteAmount: 5000 },
    { supplierName: '', quoteAmount: 5200 },
    { supplierName: '', quoteAmount: 5500 }
  ]
})

const transDialog = ref(false)
const transRow = ref<any>(null)
const transTarget = ref('')
const transForm = reactive({ actualAmount: undefined as number | undefined, reason: '' })

const MANAGER_TRANSITIONS: Record<string, string[]> = {
  APPROVED: ['ORDERED', 'CANCELLED'],
  ORDERED: ['ARRIVED', 'CANCELLED'],
  ARRIVED: ['ACCEPTED', 'CLOSED'],
  ACCEPTED: ['CLOSED']
}

function canTransition(row: any, target: string): boolean {
  if (row.status === 'CANCELLED' || row.status === 'CLOSED' || row.status === 'REJECTED') return false
  if (session.isApprover) {
    return (MANAGER_TRANSITIONS[row.status] || []).includes(target)
  }
  // Applicants may cancel their own purchase only before ordering
  return target === 'CANCELLED' && row.applicantId === session.userId && ['PENDING', 'APPROVED'].includes(row.status)
}

async function load() {
  try {
    const [pRes, bRes, prRes]: any = await Promise.all([
      http.get('/purchases'),
      http.get('/budget-items'),
      http.get('/projects')
    ])
    purchases.value = pRes.data || []
    budgetItems.value = bRes.data || []
    projects.value = prRes.data || []
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '加载采购数据失败'))
  }
}

async function submitPurchase() {
  if (!form.budgetItemId) {
    ElMessage.warning('请选择预算科目')
    return
  }
  let quotes: any[] = []
  if (form.estimatedAmount >= 5000) {
    const filled = form.quotes
      .map((q, idx) => ({ ...q, supplierName: q.supplierName.trim(), isSelected: idx === selectedQuoteIdx.value }))
      .filter((q) => q.supplierName)
    const uniqueNames = new Set(filled.map((q) => q.supplierName.toLowerCase()))
    if (filled.length < 3 || uniqueNames.size < 3) {
      ElMessage.warning('金额 ≥ ¥5,000 须填写至少 3 家不同供应商的比价信息')
      return
    }
    quotes = filled
  }
  saving.value = true
  try {
    const res: any = await http.post('/purchases', {
      budgetItemId: form.budgetItemId,
      projectId: form.projectId || undefined,
      purchaseType: form.purchaseType,
      supplierName: form.supplierName.trim() || undefined,
      estimatedAmount: form.estimatedAmount,
      quotes
    })
    if (res.data?.approvalPendingNextStep) {
      ElMessage.info('采购申请已提交，当前节点审批通过，等待下一级审批')
    } else {
      ElMessage.success('采购申请已提交')
    }
    createDialog.value = false
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '提交采购申请失败'))
  } finally {
    saving.value = false
  }
}

async function approve(id: number) {
  try {
    const res: any = await http.post(`/purchases/${id}/approve`, {})
    if (res.data?.approvalPendingNextStep) {
      ElMessage.info('当前节点已通过，等待下一级审批人继续处理')
    } else {
      ElMessage.success('采购审批通过，对应预算科目已冻结')
    }
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '采购审批失败'))
  }
}

async function reject(id: number) {
  try {
    await http.post(`/purchases/${id}/reject`, { reason: '审批驳回' })
    ElMessage.success('采购申请已驳回')
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '驳回失败'))
  }
}

function openTransition(row: any, target: string) {
  transRow.value = row
  transTarget.value = target
  transForm.actualAmount = target === 'ACCEPTED' ? Number(row.actualAmount || row.estimatedAmount || 0) || undefined : undefined
  transForm.reason = ''
  transDialog.value = true
}

async function submitTransition() {
  if (!transRow.value) return
  saving.value = true
  try {
    await http.post(`/purchases/${transRow.value.id}/status`, {
      status: transTarget.value,
      actualAmount: transForm.actualAmount || undefined,
      reason: transForm.reason.trim()
    })
    ElMessage.success(`采购单已流转为 ${transTarget.value}`)
    transDialog.value = false
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '状态流转失败'))
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>
