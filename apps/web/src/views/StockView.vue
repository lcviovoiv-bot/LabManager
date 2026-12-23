<template>
  <div>
    <el-card style="margin-bottom: 16px">
      <template #header>
        <div style="display: flex; justify-content: space-between; align-items: center">
          <span>M8 耗材试剂物料台账</span>
          <div style="display: flex; gap: 8px">
            <el-button size="small" @click="materialDialog = true">新增物料主档</el-button>
            <el-button type="primary" size="small" @click="batchDialog = true">新批次入库（生成二维码）</el-button>
            <el-button type="success" size="small" @click="claimDialog = true">即时领用（FEFO）</el-button>
          </div>
        </div>
      </template>

      <el-table :data="materials" size="small">
        <el-table-column prop="name" label="物料名称" />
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

    <el-card header="软阻断库存差异待核对队列（库管员盘点补录）">
      <el-table :data="pendingReconcile" size="small" empty-text="暂无库存差异记录">
        <el-table-column prop="materialName" label="物料" />
        <el-table-column prop="shortageQty" label="差额" width="100" />
        <el-table-column prop="baseUnit" label="单位" width="70" />
        <el-table-column prop="operatorName" label="提交人" width="100" />
        <el-table-column prop="createdAt" label="发生时间" />
        <el-table-column label="操作" width="110">
          <template #default="{ row }">
            <el-button type="success" link size="small" @click="reconcileUsage(row.id)">确认核销</el-button>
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
        <el-button type="primary" @click="submitMaterial">保存物料</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="batchDialog" title="新批次入库" width="460px">
      <el-form :model="batchForm" label-width="84px">
        <el-form-item label="选择物料">
          <el-select v-model="batchForm.materialId" style="width: 100%">
            <el-option v-for="m in materials" :key="m.id" :label="`${m.name} (${m.baseUnit})`" :value="m.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="初始数量"><el-input-number v-model="batchForm.initialQty" :min="1" /></el-form-item>
        <el-form-item label="存放位置"><el-input v-model="batchForm.location" placeholder="如 302室-A柜-2层" /></el-form-item>
        <el-form-item label="有效期"><el-input v-model="batchForm.expireDate" placeholder="YYYY-MM-DD" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="batchDialog = false">取消</el-button>
        <el-button type="primary" @click="submitBatch">确认入库</el-button>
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
        <el-button type="primary" @click="submitClaim">确认领用</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { http } from '../api/http'

const materials = ref<any[]>([])
const pendingReconcile = ref<any[]>([])

const materialDialog = ref(false)
const materialForm = reactive({ name: '', casNo: '', brand: '', baseUnit: 'mL', safetyStock: 100, hazardLevel: 0 })

const batchDialog = ref(false)
const batchForm = reactive({ materialId: undefined as number | undefined, initialQty: 500, location: '', expireDate: '2027-12-31' })

const claimDialog = ref(false)
const claimForm = reactive({ materialId: undefined as number | undefined, quantity: 10 })

async function load() {
  const [mRes, pRes]: any = await Promise.all([
    http.get('/materials'),
    http.get('/stock-usages/pending-reconcile')
  ])
  materials.value = mRes.data || []
  pendingReconcile.value = pRes.data || []
}

async function submitMaterial() {
  await http.post('/materials', {
    ...materialForm,
    casNo: materialForm.casNo.trim() || undefined
  })
  ElMessage.success('物料主档已创建')
  materialDialog.value = false
  load()
}

async function submitBatch() {
  const res: any = await http.post('/stock-batches', batchForm)
  ElMessage.success(`入库成功，容器二维码编号：${res.data?.batchCode}`)
  batchDialog.value = false
  load()
}

async function submitClaim() {
  await http.post('/stock-usages/claim', claimForm)
  ElMessage.success('FEFO 领用扣减成功')
  claimDialog.value = false
  load()
}

async function reconcileUsage(id: number) {
  await http.post(`/stock-usages/${id}/reconcile`, { remark: '库管盘点核销' })
  ElMessage.success('库存差异已核销关闭')
  load()
}

onMounted(load)
</script>
