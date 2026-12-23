<template>
  <div>
    <el-card>
      <template #header>
        <div style="display: flex; justify-content: space-between; align-items: center">
          <span>M6 采购管理（≥¥5,000 强制 3 家比价 · 审批冻结预算）</span>
          <div style="display: flex; gap: 8px">
            <el-button type="primary" size="small" @click="createDialog = true">发起采购申请</el-button>
            <el-button size="small" @click="load">刷新列表</el-button>
          </div>
        </div>
      </template>
      <el-table :data="purchases" size="small" empty-text="暂无采购申请">
        <el-table-column prop="id" label="单号" width="80" />
        <el-table-column prop="purchaseType" label="类型" width="120" />
        <el-table-column prop="supplierName" label="推荐供应商" />
        <el-table-column prop="estimatedAmount" label="预估金额(¥)" width="120" />
        <el-table-column prop="actualAmount" label="实付金额(¥)" width="120" />
        <el-table-column prop="status" label="状态" width="110">
          <template #default="{ row }">
            <el-tag size="small">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="200">
          <template #default="{ row }">
            <el-button v-if="row.status === 'PENDING'" type="primary" link size="small" @click="approve(row.id)">
              审批并冻结预算
            </el-button>
            <el-button v-if="row.status === 'PENDING'" type="danger" link size="small" @click="reject(row.id)">
              驳回
            </el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-dialog v-model="createDialog" title="发起采购申请" width="540px">
      <el-form :model="form" label-width="96px">
        <el-form-item label="预算科目">
          <el-select v-model="form.budgetItemId" style="width: 100%">
            <el-option v-for="b in budgetItems" :key="b.id" :label="`${b.fundName} - ${b.category}`" :value="b.id" />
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
          <el-alert type="warning" :closable="false" title="金额 ≥ ¥5,000 须填写 3 家供应商比价单" style="margin-bottom: 12px" />
          <div v-for="(q, idx) in form.quotes" :key="idx" style="display: flex; gap: 8px; margin-bottom: 8px">
            <el-input v-model="q.supplierName" :placeholder="`供应商 ${idx + 1}`" />
            <el-input-number v-model="q.quoteAmount" :min="1" :precision="2" />
          </div>
        </template>
      </el-form>
      <template #footer>
        <el-button @click="createDialog = false">取消</el-button>
        <el-button type="primary" @click="submitPurchase">提交采购申请</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { http } from '../api/http'

const purchases = ref<any[]>([])
const budgetItems = ref<any[]>([])
const createDialog = ref(false)
const form = reactive({
  budgetItemId: undefined as number | undefined,
  purchaseType: 'REAGENT',
  supplierName: '',
  estimatedAmount: 1000,
  quotes: [
    { supplierName: '', quoteAmount: 5000, isSelected: true },
    { supplierName: '', quoteAmount: 5200, isSelected: false },
    { supplierName: '', quoteAmount: 5500, isSelected: false }
  ]
})

async function load() {
  const [pRes, bRes]: any = await Promise.all([
    http.get('/purchases'),
    http.get('/budget-items')
  ])
  purchases.value = pRes.data || []
  budgetItems.value = bRes.data || []
}

async function submitPurchase() {
  const quotes = form.estimatedAmount >= 5000
    ? form.quotes.filter((q) => q.supplierName.trim())
    : []
  await http.post('/purchases', {
    budgetItemId: form.budgetItemId,
    purchaseType: form.purchaseType,
    supplierName: form.supplierName || undefined,
    estimatedAmount: form.estimatedAmount,
    quotes
  })
  ElMessage.success('采购申请已提交')
  createDialog.value = false
  load()
}

async function approve(id: number) {
  await http.post(`/purchases/${id}/approve`)
  ElMessage.success('采购审批通过，对应预算科目已冻结')
  load()
}

async function reject(id: number) {
  await http.post(`/purchases/${id}/reject`)
  ElMessage.success('采购申请已驳回')
  load()
}

onMounted(load)
</script>
