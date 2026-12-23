<template>
  <div>
    <el-card style="margin-bottom: 16px">
      <template #header>
        <div style="display: flex; justify-content: space-between; align-items: center">
          <span>M5 三态预算科目看板（预算 / 冻结 / 已用 / 可用）</span>
          <div style="display: flex; gap: 8px">
            <el-button size="small" @click="fundDialog = true">新建经费</el-button>
            <el-button size="small" @click="budgetDialog = true">新增预算科目</el-button>
            <el-button type="primary" size="small" @click="reimbDialog = true">发起报销（数电票直读）</el-button>
            <el-button size="small" @click="exportReconcile">导出对账 CSV</el-button>
          </div>
        </div>
      </template>

      <el-table :data="budgets" size="small">
        <el-table-column prop="fundName" label="所属经费" />
        <el-table-column prop="category" label="预算科目" width="110" />
        <el-table-column prop="budgetAmount" label="预算总额" width="110" />
        <el-table-column prop="frozenAmount" label="采购冻结" width="110" />
        <el-table-column prop="usedAmount" label="已核销" width="110" />
        <el-table-column prop="availableAmount" label="可用余额" width="110" />
        <el-table-column label="执行率" width="160">
          <template #default="{ row }">
            <el-progress
              :percentage="Math.min(100, Number(row.executionRatePct || 0))"
              :status="Number(row.executionRatePct) >= 80 ? 'warning' : ''"
            />
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-card>
      <template #header>
        <span>报销单与影子账流水（支持核销 / 红字冲正）</span>
      </template>
      <el-table :data="reimbursements" size="small">
        <el-table-column prop="id" label="单号" width="70" />
        <el-table-column prop="invoiceNo" label="发票号码" min-width="170" />
        <el-table-column prop="sellerName" label="销方名称" min-width="150" />
        <el-table-column prop="amount" label="报销金额" width="100" />
        <el-table-column prop="reversedAmount" label="已冲正" width="90" />
        <el-table-column prop="status" label="状态" width="130" />
        <el-table-column label="操作" width="220">
          <template #default="{ row }">
            <el-button v-if="row.status === 'PENDING'" size="small" type="success" @click="approve(row.id)">核销</el-button>
            <el-button v-if="row.status === 'PENDING'" size="small" type="danger" @click="reject(row.id)">驳回</el-button>
            <el-button
              v-if="row.status === 'APPROVED' || row.status === 'PAID_BY_SCHOOL'"
              size="small"
              type="warning"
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
        <el-button type="primary" @click="submitFund">创建经费</el-button>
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
        <el-button type="primary" @click="submitBudgetItem">保存科目</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="reimbDialog" title="发起报销（优先数电票 PDF / OFD 直读）" width="500px">
      <el-form :model="reimbForm" label-width="92px">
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
        <el-form-item label="发票号码"><el-input v-model="reimbForm.invoiceNo" /></el-form-item>
        <el-form-item label="销方名称"><el-input v-model="reimbForm.sellerName" /></el-form-item>
        <el-form-item label="报销金额"><el-input-number v-model="reimbForm.amount" :min="0.01" :precision="2" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="reimbDialog = false">取消</el-button>
        <el-button type="primary" :disabled="duplicateWarning" @click="submitReimb">提交报销单</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { downloadWithAuth, http } from '../api/http'

const funds = ref<any[]>([])
const budgets = ref<any[]>([])
const reimbursements = ref<any[]>([])

const fundDialog = ref(false)
const fundForm = reactive({ fundCode: '', name: '', sourceType: 'VERTICAL', totalAmount: 100000 })

const budgetDialog = ref(false)
const budgetForm = reactive({ fundId: undefined as number | undefined, category: '材料费', budgetAmount: 20000 })

const reimbDialog = ref(false)
const duplicateWarning = ref(false)
const reimbForm = reactive({
  budgetItemId: undefined as number | undefined,
  invoiceNo: '',
  sellerName: '',
  sourceChannel: 'EINVOICE',
  amount: 0
})

async function load() {
  const [fRes, bRes, rRes]: any = await Promise.all([
    http.get('/funds'),
    http.get('/budget-items'),
    http.get('/reimbursements')
  ])
  funds.value = fRes.data || []
  budgets.value = bRes.data || []
  reimbursements.value = rRes.data || []
}

async function submitFund() {
  await http.post('/funds', fundForm)
  ElMessage.success('经费已创建')
  fundDialog.value = false
  load()
}

async function submitBudgetItem() {
  await http.post('/budget-items', budgetForm)
  ElMessage.success('预算科目已新增')
  budgetDialog.value = false
  load()
}

async function onVoucherUpload(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0]
  if (!file) return
  const fd = new FormData()
  fd.append('file', file)
  const res: any = await http.post('/reimbursements/parse-voucher', fd)
  const d = res.data || {}
  reimbForm.invoiceNo = d.invoiceNo || ''
  reimbForm.sellerName = d.sellerName || ''
  reimbForm.amount = Number(d.amount || 0)
  reimbForm.sourceChannel = d.channel || 'EINVOICE'
  duplicateWarning.value = Boolean(d.duplicateWarning)
  ElMessage.success('凭证字段已自动解析')
}

async function submitReimb() {
  await http.post('/reimbursements', reimbForm)
  ElMessage.success('报销申请已提交')
  reimbDialog.value = false
  load()
}

async function approve(id: number) {
  await http.post(`/reimbursements/${id}/approve`)
  ElMessage.success('报销已核销')
  load()
}

async function reject(id: number) {
  await http.post(`/reimbursements/${id}/reject`, { reason: '退回修改' })
  ElMessage.success('报销已驳回')
  load()
}

async function reverse(id: number) {
  await http.post(`/reimbursements/${id}/reverse`, { reason: '学校财务退单红字冲正' })
  ElMessage.success('已发起红字冲正')
  load()
}

async function exportReconcile() {
  await downloadWithAuth('/api/v1/reimbursements/reconcile-export', 'shadow_reconcile.csv')
}

onMounted(load)
</script>
