<template>
  <div>
    <el-card>
      <template #header>
        <div style="display: flex; justify-content: space-between; align-items: center">
          <span>M7 仪器设备与跨组共享预约</span>
          <div style="display: flex; gap: 8px">
            <el-button size="small" @click="instDialog = true">登记仪器</el-button>
            <el-button type="primary" size="small" @click="load">刷新仪器</el-button>
          </div>
        </div>
      </template>
      <el-table :data="instruments" size="small" empty-text="暂无可用仪器">
        <el-table-column prop="assetCode" label="资产编号" width="120" />
        <el-table-column prop="name" label="仪器名称" />
        <el-table-column prop="model" label="型号" width="140" />
        <el-table-column prop="location" label="存放位置" width="140" />
        <el-table-column label="共享范围" width="110">
          <template #default="{ row }">
            <el-tag :type="row.visibility === 'INSTANCE' ? 'success' : 'info'" size="small">
              {{ row.visibility === 'INSTANCE' ? '实例共享' : '本组专用' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="maxHoursOnce" label="单次上限(h)" width="110" />
        <el-table-column label="操作" width="110">
          <template #default="{ row }">
            <el-button type="primary" link size="small" @click="openReserve(row)">预约机时</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-dialog v-model="instDialog" title="登记仪器设备" width="460px">
      <el-form :model="instForm" label-width="96px">
        <el-form-item label="资产编号"><el-input v-model="instForm.assetCode" placeholder="如 SEM-001" /></el-form-item>
        <el-form-item label="仪器名称"><el-input v-model="instForm.name" /></el-form-item>
        <el-form-item label="型号"><el-input v-model="instForm.model" /></el-form-item>
        <el-form-item label="存放位置"><el-input v-model="instForm.location" /></el-form-item>
        <el-form-item label="共享范围">
          <el-select v-model="instForm.visibility" style="width: 100%">
            <el-option label="本组专用 (GROUP)" value="GROUP" />
            <el-option label="实例共享 (INSTANCE)" value="INSTANCE" />
          </el-select>
        </el-form-item>
        <el-form-item label="单次上限(h)"><el-input-number v-model="instForm.maxHoursOnce" :min="1" :max="48" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="instDialog = false">取消</el-button>
        <el-button type="primary" @click="submitInstrument">保存仪器</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="resvDialog" :title="`预约机时：${currentInst?.name || ''}`" width="460px">
      <el-form :model="resvForm" label-width="96px">
        <el-form-item label="开始时间"><el-input v-model="resvForm.startTime" placeholder="YYYY-MM-DDTHH:MM:SS" /></el-form-item>
        <el-form-item label="结束时间"><el-input v-model="resvForm.endTime" placeholder="YYYY-MM-DDTHH:MM:SS" /></el-form-item>
        <el-form-item label="实验备注"><el-input v-model="resvForm.note" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="resvDialog = false">取消</el-button>
        <el-button type="primary" @click="submitReservation">提交预约</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { http } from '../api/http'

const instruments = ref<any[]>([])
const instDialog = ref(false)
const instForm = reactive({ assetCode: '', name: '', model: '', location: '', visibility: 'GROUP', maxHoursOnce: 4 })

const resvDialog = ref(false)
const currentInst = ref<any>(null)
const resvForm = reactive({ startTime: '2026-12-25T09:00:00', endTime: '2026-12-25T11:00:00', note: '' })

async function load() {
  const res: any = await http.get('/instruments')
  instruments.value = res.data || []
}

async function submitInstrument() {
  await http.post('/instruments', instForm)
  ElMessage.success('仪器设备已登记')
  instDialog.value = false
  load()
}

function openReserve(row: any) {
  currentInst.value = row
  resvDialog.value = true
}

async function submitReservation() {
  if (!currentInst.value) return
  await http.post('/reservations', {
    instrumentId: currentInst.value.id,
    startTime: resvForm.startTime,
    endTime: resvForm.endTime,
    note: resvForm.note || undefined
  })
  ElMessage.success('预约已提交')
  resvDialog.value = false
}

onMounted(load)
</script>
