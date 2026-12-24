<template>
  <div>
    <el-card style="margin-bottom: 16px">
      <template #header>
        <div style="display: flex; justify-content: space-between; align-items: center">
          <span>M7 仪器设备与跨组共享预约</span>
          <div style="display: flex; gap: 8px">
            <el-button v-if="session.canManageMember" size="small" :disabled="session.licenseReadOnly" @click="instDialog = true">登记仪器</el-button>
            <el-button type="primary" size="small" @click="load">刷新</el-button>
          </div>
        </div>
      </template>
      <el-table :data="instruments" size="small" empty-text="暂无仪器设备">
        <el-table-column prop="assetCode" label="资产编号" width="120" />
        <el-table-column prop="name" label="仪器名称" min-width="130" />
        <el-table-column prop="model" label="型号" width="130" />
        <el-table-column prop="location" label="存放位置" width="130" />
        <el-table-column label="共享范围" width="110">
          <template #default="{ row }">
            <el-tag :type="row.visibility === 'INSTANCE' ? 'success' : 'info'" size="small">
              {{ row.visibility === 'INSTANCE' ? '实例共享' : '本组专用' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="需审批" width="80">
          <template #default="{ row }">{{ row.needApproval ? '是' : '否' }}</template>
        </el-table-column>
        <el-table-column label="状态" width="110">
          <template #default="{ row }">
            <el-tag :type="row.status === 'AVAILABLE' ? 'success' : 'warning'" size="small">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="maxHoursOnce" label="单次上限(h)" width="100" />
        <el-table-column label="操作" width="200">
          <template #default="{ row }">
            <el-button type="primary" link size="small" :disabled="row.status !== 'AVAILABLE' || session.licenseReadOnly" @click="openReserve(row)">
              预约机时
            </el-button>
            <template v-if="session.canManageMember && row.groupId === session.currentGroupId">
              <el-button
                v-if="row.status === 'AVAILABLE'"
                type="warning"
                link
                size="small"
                :disabled="session.licenseReadOnly"
                @click="setInstrumentStatus(row, 'MAINTENANCE')"
              >维护中</el-button>
              <el-button
                v-if="row.status !== 'AVAILABLE'"
                type="success"
                link
                size="small"
                :disabled="session.licenseReadOnly"
                @click="setInstrumentStatus(row, 'AVAILABLE')"
              >恢复可用</el-button>
            </template>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-card header="仪器预约列表（审批 / 上机签到 / 结束使用 / 取消）">
      <el-table :data="reservations" size="small" empty-text="暂无预约记录">
        <el-table-column prop="id" label="单号" width="70" />
        <el-table-column prop="instrumentName" label="仪器" min-width="120" />
        <el-table-column prop="userName" label="预约人" width="90" />
        <el-table-column label="开始时间" width="170">
          <template #default="{ row }">{{ formatLocal(row.startTime) }}</template>
        </el-table-column>
        <el-table-column label="结束时间" width="170">
          <template #default="{ row }">{{ formatLocal(row.endTime) }}</template>
        </el-table-column>
        <el-table-column prop="status" label="状态" width="110">
          <template #default="{ row }">
            <el-tag :type="row.status === 'CONFIRMED' ? 'success' : row.status === 'PENDING' ? 'warning' : 'info'" size="small">
              {{ row.status }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="签到时间" width="170">
          <template #default="{ row }">{{ row.checkedInAt ? formatLocal(row.checkedInAt) : '-' }}</template>
        </el-table-column>
        <el-table-column label="操作" width="240">
          <template #default="{ row }">
            <el-button
              v-if="row.status === 'PENDING' && session.isApprover && row.userId !== session.userId"
              type="success"
              link
              size="small"
              :disabled="session.licenseReadOnly"
              @click="approveReservation(row.id)"
            >通过</el-button>
            <el-button
              v-if="row.status === 'CONFIRMED' && row.userId === session.userId && !row.checkedInAt"
              type="primary"
              link
              size="small"
              :disabled="session.licenseReadOnly"
              @click="checkIn(row.id)"
            >上机签到</el-button>
            <el-button
              v-if="row.status === 'CONFIRMED' && row.userId === session.userId && row.checkedInAt"
              type="success"
              link
              size="small"
              :disabled="session.licenseReadOnly"
              @click="completeReservation(row.id)"
            >结束使用</el-button>
            <el-button
              v-if="['PENDING', 'CONFIRMED'].includes(row.status) && (row.userId === session.userId || session.canManageMember)"
              type="danger"
              link
              size="small"
              :disabled="session.licenseReadOnly"
              @click="cancelReservation(row.id)"
            >取消</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-dialog v-model="instDialog" title="登记仪器设备" width="460px">
      <el-form :model="instForm" label-width="100px">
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
        <el-form-item label="预约需审批">
          <el-switch v-model="instForm.needApproval" />
        </el-form-item>
        <el-form-item label="单次上限(h)"><el-input-number v-model="instForm.maxHoursOnce" :min="1" :max="72" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="instDialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitInstrument">保存仪器</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="resvDialog" :title="`预约机时：${currentInst?.name || ''}`" width="480px">
      <el-form :model="resvForm" label-width="96px">
        <el-form-item label="开始时间">
          <el-date-picker
            v-model="resvForm.startTime"
            type="datetime"
            value-format="YYYY-MM-DDTHH:mm:ss"
            placeholder="选择开始时间"
            style="width: 100%"
          />
        </el-form-item>
        <el-form-item label="结束时间">
          <el-date-picker
            v-model="resvForm.endTime"
            type="datetime"
            value-format="YYYY-MM-DDTHH:mm:ss"
            placeholder="选择结束时间"
            style="width: 100%"
          />
        </el-form-item>
        <el-form-item label="实验备注"><el-input v-model="resvForm.note" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="resvDialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitReservation">提交预约</el-button>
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
const instruments = ref<any[]>([])
const reservations = ref<any[]>([])

const instDialog = ref(false)
const instForm = reactive({ assetCode: '', name: '', model: '', location: '', visibility: 'GROUP', needApproval: false, maxHoursOnce: 4 })

const resvDialog = ref(false)
const currentInst = ref<any>(null)
const resvForm = reactive({ startTime: '', endTime: '', note: '' })

function formatLocal(iso: string | null | undefined): string {
  if (!iso) return '-'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function toLocalInput(d: Date): string {
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}:00`
}

async function load() {
  try {
    const [iRes, rRes]: any = await Promise.all([
      http.get('/instruments'),
      http.get('/reservations')
    ])
    instruments.value = iRes.data || []
    reservations.value = rRes.data || []
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '加载仪器数据失败'))
  }
}

async function submitInstrument() {
  if (!instForm.assetCode.trim() || !instForm.name.trim()) {
    ElMessage.warning('请填写资产编号与仪器名称')
    return
  }
  saving.value = true
  try {
    await http.post('/instruments', { ...instForm, assetCode: instForm.assetCode.trim(), name: instForm.name.trim() })
    ElMessage.success('仪器设备已登记')
    instDialog.value = false
    instForm.assetCode = ''
    instForm.name = ''
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '登记仪器失败'))
  } finally {
    saving.value = false
  }
}

async function setInstrumentStatus(row: any, status: string) {
  try {
    await http.post(`/instruments/${row.id}/status`, { status })
    ElMessage.success(`仪器状态已更新为 ${status}`)
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '更新仪器状态失败'))
  }
}

function openReserve(row: any) {
  currentInst.value = row
  const start = new Date(Date.now() + 60 * 60 * 1000)
  start.setMinutes(0, 0, 0)
  const end = new Date(start.getTime() + 2 * 60 * 60 * 1000)
  resvForm.startTime = toLocalInput(start)
  resvForm.endTime = toLocalInput(end)
  resvForm.note = ''
  resvDialog.value = true
}

async function submitReservation() {
  if (!currentInst.value) return
  if (!resvForm.startTime || !resvForm.endTime) {
    ElMessage.warning('请选择开始与结束时间')
    return
  }
  const startIso = new Date(resvForm.startTime).toISOString()
  const endIso = new Date(resvForm.endTime).toISOString()
  if (new Date(endIso) <= new Date(startIso)) {
    ElMessage.warning('结束时间必须晚于开始时间')
    return
  }
  saving.value = true
  try {
    const res: any = await http.post('/reservations', {
      instrumentId: currentInst.value.id,
      startTime: startIso,
      endTime: endIso,
      note: resvForm.note || undefined
    })
    ElMessage.success(res.data?.status === 'PENDING' ? '预约已提交，等待仪器管理员审批' : '预约已确认')
    resvDialog.value = false
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '提交预约失败'))
  } finally {
    saving.value = false
  }
}

async function approveReservation(id: number) {
  try {
    await http.post(`/reservations/${id}/approve`)
    ElMessage.success('预约已通过审批')
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '审批预约失败'))
  }
}

async function checkIn(id: number) {
  try {
    await http.post(`/reservations/${id}/check-in`)
    ElMessage.success('上机签到成功')
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '签到失败'))
  }
}

async function completeReservation(id: number) {
  try {
    await http.post(`/reservations/${id}/complete`)
    ElMessage.success('已结束使用')
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '结束使用失败'))
  }
}

async function cancelReservation(id: number) {
  try {
    await http.post(`/reservations/${id}/cancel`)
    ElMessage.success('预约已取消')
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '取消预约失败'))
  }
}

onMounted(load)
</script>
