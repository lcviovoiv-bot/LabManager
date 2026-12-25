<template>
  <div class="lm-page">
    <el-card>
      <template #header>
        <div class="lm-panel-head">
          <h2 class="lm-panel-title">三态预算科目看板（预算 / 冻结 / 已用 / 可用）</h2>
          <div class="lm-panel-actions">
            <el-button v-if="session.canManageBudget" size="small" :disabled="session.licenseReadOnly" @click="fundDialog = true">新建经费</el-button>
            <el-button v-if="session.canManageBudget" size="small" :disabled="session.licenseReadOnly" @click="budgetDialog = true">新增预算科目</el-button>
            <el-button type="primary" size="small" :disabled="session.licenseReadOnly" @click="reimbDialog = true">发起报销（数电票直读）</el-button>
            <el-button v-if="session.isApprover" size="small" @click="exportReconcile">导出对账 CSV</el-button>
          </div>
        </div>
      </template>

      <el-table :data="budgets" size="small" empty-text="暂无预算科目">
        <el-table-column prop="fundName" label="所属经费" />
        <el-table-column prop="category" label="预算科目" width="110" />
        <template v-if="session.isApprover">
          <el-table-column prop="budgetAmount" label="预算总额" width="110" />
          <el-table-column prop="frozenAmount" label="采购冻结" width="110" />
          <el-table-column prop="usedAmount" label="已核销" width="110" />
          <el-table-column prop="availableAmount" label="可用余额" width="110" />
          <el-table-column label="执行率" width="150">
            <template #default="{ row }">
              <el-progress
                :percentage="Math.min(100, Number(row.executionRatePct || 0))"
                :status="Number(row.executionRatePct) >= 80 ? 'warning' : ''"
              />
            </template>
          </el-table-column>
          <el-table-column label="操作" width="170">
            <template #default="{ row }">
              <el-button type="primary" link size="small" @click="openLedger(row)">流水</el-button>
              <el-button
                v-if="session.canManageBudget"
                type="warning"
                link
                size="small"
                :disabled="session.licenseReadOnly || Number(row.frozenAmount) <= 0"
                @click="openUnfreeze(row)"
              >手动解冻</el-button>
            </template>
          </el-table-column>
        </template>
      </el-table>
    </el-card>

    <el-card>
      <template #header>
        <h2 class="lm-panel-title">报销单与影子账流水（支持核销 / 打款 / 红字冲正）</h2>
      </template>
      <el-table :data="reimbursements" size="small" empty-text="暂无报销单">
        <el-table-column prop="id" label="单号" width="70" />
        <el-table-column prop="invoiceNo" label="发票号码" min-width="170" />
        <el-table-column prop="sellerName" label="销方名称" min-width="150" />
        <el-table-column prop="amount" label="报销金额" width="100" />
        <el-table-column prop="reversedAmount" label="已冲正" width="90" />
        <el-table-column prop="status" label="状态" width="130" />
        <el-table-column label="操作" width="280">
          <template #default="{ row }">
            <template v-if="row.status === 'PENDING' && session.isApprover">
              <el-button size="small" type="success" :disabled="session.licenseReadOnly" @click="approve(row.id)">核销</el-button>
              <el-button size="small" type="danger" :disabled="session.licenseReadOnly" @click="reject(row.id)">驳回</el-button>
            </template>
            <el-button
              v-if="row.status === 'APPROVED' && session.canManageBudget"
              size="small"
              type="primary"
              :disabled="session.licenseReadOnly"
              @click="markPaid(row.id)"
            >标记已打款</el-button>
            <el-button
              v-if="(row.status === 'APPROVED' || row.status === 'PAID_BY_SCHOOL') && session.canManageBudget"
              size="small"
              type="warning"
              :disabled="session.licenseReadOnly"
              @click="reverse(row.id)"
            >红字冲正</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-dialog v-model="fundDialog" title="新建科研经费" width="460px">
      <el-form :model="fundForm" label-width="92px">
        <el-form-item label="经费编号"><el-input v-model="fundForm.fundCode" placeholder="如 NSFC-2026-01" /></el-form-item>
        <el-form-item label="经费名称"><el-input v-model="fundForm.name" /></el-form-item>
        <el-form-item label="来源类型">
          <el-select v-model="fundForm.sourceType" style="width: 100%">
            <el-option label="纵向 (VERTICAL)" value="VERTICAL" />
            <el-option label="横向 (HORIZONTAL)" value="HORIZONTAL" />
            <el-option label="自筹 (SELF)" value="SELF" />
          </el-select>
        </el-form-item>
        <el-form-item label="经费总额"><el-input-number v-model="fundForm.totalAmount" :min="1" :precision="2" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="fundDialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitFund">创建经费</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="budgetDialog" title="新增预算科目" width="460px">
      <el-form :model="budgetForm" label-width="92px">
        <el-form-item label="所属经费">
          <el-select v-model="budgetForm.fundId" style="width: 100%">
            <el-option v-for="f in funds" :key="f.id" :label="`${f.fundCode} - ${f.name}`" :value="f.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="科目名称"><el-input v-model="budgetForm.category" placeholder="材料费 / 测试费 / 差旅费" /></el-form-item>
        <el-form-item label="预算额度"><el-input-number v-model="budgetForm.budgetAmount" :min="1" :precision="2" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="budgetDialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitBudgetItem">保存科目</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="reimbDialog" title="发起报销（优先数电票 PDF / OFD 直读）" width="520px">
      <el-form :model="reimbForm" label-width="96px">
        <el-form-item label="上传凭证">
          <input type="file" accept=".pdf,.ofd,.jpg,.png" @change="onVoucherUpload" />
        </el-form-item>
        <el-alert
          v-if="duplicateWarning"
          type="error"
          :closable="false"
          title="检测到该发票号码已在系统中使用，提交将被全局防重规则拦截！"
          style="margin-bottom: 12px"
        />
        <el-form-item label="预算科目">
          <el-select v-model="reimbForm.budgetItemId" style="width: 100%">
            <el-option v-for="b in budgets" :key="b.id" :label="`${b.fundName} - ${b.category}`" :value="b.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="关联采购单">
          <el-select v-model="reimbForm.purchaseId" clearable placeholder="选填：仅可关联已审批执行的采购单" style="width: 100%">
            <el-option
              v-for="p in linkablePurchases"
              :key="p.id"
              :label="`#${p.id} ${p.supplierName || p.purchaseType}（¥${p.estimatedAmount} · ${p.status}）`"
              :value="p.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="发票号码"><el-input v-model="reimbForm.invoiceNo" /></el-form-item>
        <el-form-item label="开票日期">
          <el-date-picker v-model="reimbForm.invoiceDate" type="date" value-format="YYYY-MM-DD" placeholder="选填" style="width: 100%" />
        </el-form-item>
        <el-form-item label="销方名称"><el-input v-model="reimbForm.sellerName" /></el-form-item>
        <el-form-item label="报销金额"><el-input-number v-model="reimbForm.amount" :min="0.01" :precision="2" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="reimbDialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" :disabled="duplicateWarning" @click="submitReimb">提交报销单</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="ledgerDialog" :title="`预算流水：${ledgerTitle}`" width="680px">
      <el-table :data="ledgerRows" size="small" empty-text="暂无流水">
        <el-table-column prop="id" label="ID" width="70" />
        <el-table-column prop="bizType" label="类型" width="110" />
        <el-table-column prop="refType" label="关联类型" width="120" />
        <el-table-column prop="refId" label="关联ID" width="90" />
        <el-table-column prop="amount" label="金额" width="110" />
        <el-table-column prop="balanceAfter" label="可用余额" width="110" />
        <el-table-column prop="remark" label="备注" />
      </el-table>
    </el-dialog>

    <el-dialog v-model="unfreezeDialog" :title="`手动解冻预算：${unfreezeTarget?.category || ''}`" width="420px">
      <el-form label-width="90px">
        <el-form-item label="当前冻结">
          <span>¥{{ unfreezeTarget?.frozenAmount ?? 0 }}</span>
        </el-form-item>
        <el-form-item label="解冻金额">
          <el-input-number v-model="unfreezeForm.amount" :min="0.01" :max="Number(unfreezeTarget?.frozenAmount || 0)" :precision="2" />
        </el-form-item>
        <el-form-item label="备注"><el-input v-model="unfreezeForm.remark" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="unfreezeDialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitUnfreeze">确认解冻</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { downloadWithAuth, getErrorMessage, http } from '../api/http'
import { useSessionStore } from '../stores/session'

const session = useSessionStore()
const saving = ref(false)
const funds = ref<any[]>([])
const budgets = ref<any[]>([])
const reimbursements = ref<any[]>([])
const purchases = ref<any[]>([])

const fundDialog = ref(false)
const fundForm = reactive({ fundCode: '', name: '', sourceType: 'VERTICAL', totalAmount: 100000 })

const budgetDialog = ref(false)
const budgetForm = reactive({ fundId: undefined as number | undefined, category: '材料费', budgetAmount: 20000 })

const reimbDialog = ref(false)
const duplicateWarning = ref(false)
const reimbForm = reactive({
  budgetItemId: undefined as number | undefined,
  purchaseId: undefined as number | undefined,
  invoiceNo: '',
  invoiceDate: '',
  sellerName: '',
  sourceChannel: 'EINVOICE',
  amount: 0
})

const ledgerDialog = ref(false)
const ledgerTitle = ref('')
const ledgerRows = ref<any[]>([])

const unfreezeDialog = ref(false)
const unfreezeTarget = ref<any>(null)
const unfreezeForm = reactive({ amount: 0.01, remark: '管理员手动解冻预算' })

const linkablePurchases = computed(() =>
  purchases.value.filter((p) => ['APPROVED', 'ORDERED', 'ARRIVED', 'ACCEPTED'].includes(p.status))
)

async function load() {
  try {
    const [fRes, bRes, rRes, pRes]: any = await Promise.all([
      session.isApprover ? http.get('/funds') : Promise.resolve({ data: [] }),
      http.get('/budget-items'),
      http.get('/reimbursements'),
      http.get('/purchases')
    ])
    funds.value = fRes.data || []
    budgets.value = bRes.data || []
    reimbursements.value = rRes.data || []
    purchases.value = pRes.data || []
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '加载经费数据失败'))
  }
}

async function submitFund() {
  if (!fundForm.fundCode.trim() || !fundForm.name.trim()) {
    ElMessage.warning('请填写经费编号与名称')
    return
  }
  saving.value = true
  try {
    await http.post('/funds', fundForm)
    ElMessage.success('经费已创建')
    fundDialog.value = false
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '创建经费失败'))
  } finally {
    saving.value = false
  }
}

async function submitBudgetItem() {
  if (!budgetForm.fundId) {
    ElMessage.warning('请选择所属经费')
    return
  }
  saving.value = true
  try {
    await http.post('/budget-items', budgetForm)
    ElMessage.success('预算科目已新增')
    budgetDialog.value = false
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '新增预算科目失败'))
  } finally {
    saving.value = false
  }
}

async function onVoucherUpload(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0]
  if (!file) return
  const fd = new FormData()
  fd.append('file', file)
  try {
    const res: any = await http.post('/reimbursements/parse-voucher', fd)
    const d = res.data || {}
    reimbForm.invoiceNo = d.invoiceNo || ''
    reimbForm.invoiceDate = d.date || ''
    reimbForm.sellerName = d.sellerName || ''
    reimbForm.amount = Number(d.amount || 0)
    reimbForm.sourceChannel = d.channel || 'EINVOICE'
    duplicateWarning.value = Boolean(d.duplicateWarning)
    if (d.invoiceNo || d.amount) {
      ElMessage.success('凭证字段已自动解析，请核对后提交')
    } else {
      ElMessage.warning('未识别到发票字段，请手动填写发票号与金额')
    }
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '凭证解析失败，请手动填写'))
  }
}

async function submitReimb() {
  if (!reimbForm.budgetItemId || !reimbForm.invoiceNo.trim() || !reimbForm.amount) {
    ElMessage.warning('请选择预算科目并填写发票号与金额')
    return
  }
  saving.value = true
  try {
    await http.post('/reimbursements', {
      budgetItemId: reimbForm.budgetItemId,
      purchaseId: reimbForm.purchaseId || undefined,
      invoiceNo: reimbForm.invoiceNo.trim(),
      invoiceDate: reimbForm.invoiceDate || undefined,
      sellerName: reimbForm.sellerName.trim() || undefined,
      sourceChannel: reimbForm.sourceChannel,
      amount: reimbForm.amount
    })
    ElMessage.success('报销申请已提交')
    reimbDialog.value = false
    reimbForm.invoiceNo = ''
    reimbForm.sellerName = ''
    reimbForm.amount = 0
    reimbForm.invoiceDate = ''
    reimbForm.purchaseId = undefined
    duplicateWarning.value = false
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '提交报销单失败'))
  } finally {
    saving.value = false
  }
}

async function approve(id: number) {
  try {
    const res: any = await http.post(`/reimbursements/${id}/approve`)
    if (res.data?.approvalPendingNextStep) {
      ElMessage.info('当前节点已通过，等待下一级审批人继续处理')
    } else {
      ElMessage.success('报销已核销')
    }
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '报销核销失败'))
  }
}

async function reject(id: number) {
  try {
    await http.post(`/reimbursements/${id}/reject`, { reason: '退回修改' })
    ElMessage.success('报销已驳回')
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '驳回失败'))
  }
}

async function markPaid(id: number) {
  try {
    await http.post(`/reimbursements/${id}/mark-paid`)
    ElMessage.success('已标记为学校财务已打款')
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '标记打款失败'))
  }
}

async function reverse(id: number) {
  try {
    await ElMessageBox.confirm('确认对该报销单发起红字冲正？', '红字冲正确认', { type: 'warning' })
  } catch {
    return
  }
  try {
    await http.post(`/reimbursements/${id}/reverse`, { reason: '学校财务退单红字冲正' })
    ElMessage.success('已发起红字冲正')
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '红字冲正失败'))
  }
}

async function openLedger(row: any) {
  try {
    const res: any = await http.get(`/budget-items/${row.id}/ledger`)
    ledgerRows.value = res.data || []
    ledgerTitle.value = `${row.fundName} - ${row.category}`
    ledgerDialog.value = true
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '加载预算流水失败'))
  }
}

function openUnfreeze(row: any) {
  unfreezeTarget.value = row
  unfreezeForm.amount = Math.min(0.01, Number(row.frozenAmount || 0)) || 0.01
  unfreezeForm.remark = '管理员手动解冻预算'
  unfreezeDialog.value = true
}

async function submitUnfreeze() {
  if (!unfreezeTarget.value || !unfreezeForm.amount) {
    ElMessage.warning('请填写解冻金额')
    return
  }
  saving.value = true
  try {
    await http.post(`/budget-items/${unfreezeTarget.value.id}/unfreeze`, {
      amount: unfreezeForm.amount,
      refType: 'MANUAL',
      refId: 0,
      remark: unfreezeForm.remark || '管理员手动解冻预算'
    })
    ElMessage.success('预算冻结已释放')
    unfreezeDialog.value = false
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '解冻失败'))
  } finally {
    saving.value = false
  }
}

async function exportReconcile() {
  try {
    await downloadWithAuth('/api/v1/reimbursements/reconcile-export', 'shadow_reconcile.csv')
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '导出对账 CSV 失败'))
  }
}

onMounted(load)
</script>
