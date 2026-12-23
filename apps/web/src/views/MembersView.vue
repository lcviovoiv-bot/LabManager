<template>
  <div>
    <el-card style="margin-bottom: 16px">
      <template #header>
        <div style="display: flex; justify-content: space-between; align-items: center">
          <span>M3 课题组成员与离组清退</span>
          <div style="display: flex; gap: 8px">
            <el-button type="primary" size="small" @click="noticeDialog = true">发布组内公告</el-button>
            <el-button size="small" @click="exportAttendance">导出成员 CSV</el-button>
          </div>
        </div>
      </template>

      <el-table :data="members" size="small">
        <el-table-column prop="username" label="账号" width="120" />
        <el-table-column prop="realName" label="姓名" width="100" />
        <el-table-column prop="roleName" label="组内角色" width="120" />
        <el-table-column prop="grade" label="年级" width="90" />
        <el-table-column prop="researchTopic" label="研究方向" />
        <el-table-column label="操作" width="160">
          <template #default="{ row }">
            <el-button type="warning" link size="small" @click="openOffboardCheck(row)">离组清退核查</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-card header="组内公告栏">
      <el-table :data="notices" size="small" empty-text="暂无组内公告">
        <el-table-column label="标题" min-width="180">
          <template #default="{ row }">
            <el-tag v-if="row.pinned" type="danger" size="small" style="margin-right: 6px">置顶</el-tag>
            <span>{{ row.title }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="content" label="内容" min-width="260" />
        <el-table-column prop="publisherName" label="发布人" width="100" />
        <el-table-column prop="createdAt" label="发布时间" width="160" />
        <el-table-column label="操作" width="90">
          <template #default="{ row }">
            <el-button type="danger" link size="small" @click="removeNotice(row.id)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-dialog v-model="offboardDialog" title="成员离组清退 4 项阻断 Checklist" width="460px">
      <el-descriptions :column="1" border v-if="offboardCheck">
        <el-descriptions-item label="未交接在研课题">{{ offboardCheck.unhandedProjects }}</el-descriptions-item>
        <el-descriptions-item label="在途报销 / 采购单">{{ offboardCheck.pendingReimbursementsOrPurchases }}</el-descriptions-item>
        <el-descriptions-item label="未完结仪器预约">{{ offboardCheck.activeInstrumentReservations }}</el-descriptions-item>
        <el-descriptions-item label="未核销危化品领用">{{ offboardCheck.unreconciledHazardousClaims }}</el-descriptions-item>
      </el-descriptions>
      <template #footer>
        <el-button @click="offboardDialog = false">取消</el-button>
        <el-button
          type="danger"
          :disabled="!offboardCheck?.canOffboard"
          @click="confirmOffboard"
        >
          确认离组并秒级吊销权限
        </el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="noticeDialog" title="发布组内公告" width="460px">
      <el-form :model="noticeForm" label-width="72px">
        <el-form-item label="标题"><el-input v-model="noticeForm.title" /></el-form-item>
        <el-form-item label="内容"><el-input v-model="noticeForm.content" type="textarea" :rows="4" /></el-form-item>
        <el-form-item label="置顶"><el-switch v-model="noticeForm.pinned" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="noticeDialog = false">取消</el-button>
        <el-button type="primary" @click="submitNotice">发布</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { downloadWithAuth, http } from '../api/http'
import { useSessionStore } from '../stores/session'

const session = useSessionStore()
const members = ref<any[]>([])
const notices = ref<any[]>([])
const offboardDialog = ref(false)
const offboardCheck = ref<any>(null)
const noticeDialog = ref(false)
const noticeForm = reactive({ title: '', content: '', pinned: false })

function currentGroupId(): number | string {
  return session.currentGroupId || localStorage.getItem('lm_current_group_id') || ''
}

async function load() {
  const gid = currentGroupId()
  if (!gid) return
  const [mRes, nRes]: any = await Promise.all([
    http.get(`/groups/${gid}/members`),
    http.get('/notices')
  ])
  members.value = mRes.data || []
  notices.value = nRes.data || []
}

async function openOffboardCheck(row: any) {
  const gid = currentGroupId()
  const res: any = await http.get(`/groups/${gid}/members/${row.userId}/offboard-checklist`)
  offboardCheck.value = res.data
  offboardDialog.value = true
}

async function confirmOffboard() {
  const gid = currentGroupId()
  await http.post(`/groups/${gid}/members/${offboardCheck.value.userId}/offboard`)
  ElMessage.success('成员已办理离组，会话令牌已秒级吊销')
  offboardDialog.value = false
  load()
}

async function submitNotice() {
  if (!noticeForm.title.trim() || !noticeForm.content.trim()) {
    ElMessage.warning('请填写公告标题和内容')
    return
  }
  await http.post('/notices', {
    title: noticeForm.title.trim(),
    content: noticeForm.content.trim(),
    pinned: noticeForm.pinned
  })
  ElMessage.success('组内公告已发布')
  noticeDialog.value = false
  noticeForm.title = ''
  noticeForm.content = ''
  noticeForm.pinned = false
  load()
}

async function removeNotice(id: number) {
  await http.delete(`/notices/${id}`)
  ElMessage.success('公告已删除')
  load()
}

async function exportAttendance() {
  const gid = currentGroupId()
  await downloadWithAuth(`/api/v1/groups/${gid}/members/export`, `group-${gid}-members.csv`)
}

onMounted(load)
</script>
