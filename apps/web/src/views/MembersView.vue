<template>
  <div>
    <el-card style="margin-bottom: 16px">
      <template #header>
        <div style="display: flex; justify-content: space-between; align-items: center">
          <span>M3 课题组成员与离组清退</span>
          <div style="display: flex; gap: 8px">
            <el-button v-if="session.canManageMember" type="primary" size="small" :disabled="session.licenseReadOnly" @click="openAddMember">
              新增 / 邀请成员
            </el-button>
            <el-button size="small" :disabled="session.licenseReadOnly" @click="noticeDialog = true">发布组内公告</el-button>
            <el-button v-if="session.canManageMember" size="small" @click="exportAttendance">导出成员 CSV</el-button>
          </div>
        </div>
      </template>

      <el-table :data="members" size="small" empty-text="暂无成员">
        <el-table-column prop="username" label="账号" width="120" />
        <el-table-column prop="realName" label="姓名" width="100" />
        <el-table-column label="组内角色" width="130">
          <template #default="{ row }">
            <el-tag size="small" :type="row.roleCode === 'PI' ? 'danger' : row.roleCode === 'MEMBER' ? 'info' : 'warning'">
              {{ row.roleName }}（{{ row.roleCode }}）
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="status" label="状态" width="90" />
        <el-table-column prop="grade" label="年级" width="90" />
        <el-table-column prop="researchTopic" label="研究方向" min-width="140" />
        <el-table-column label="操作" width="220">
          <template #default="{ row }">
            <el-button v-if="session.isPI && row.status === 'ACTIVE'" type="primary" link size="small" :disabled="session.licenseReadOnly" @click="openChangeRole(row)">
              调整角色
            </el-button>
            <el-button
              v-if="session.canManageMember && row.status === 'ACTIVE'"
              type="warning"
              link
              size="small"
              :disabled="session.licenseReadOnly"
              @click="openOffboardCheck(row)"
            >离组清退核查</el-button>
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
            <el-button v-if="session.canManageMember" type="danger" link size="small" :disabled="session.licenseReadOnly" @click="removeNotice(row.id)">
              删除
            </el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-dialog v-model="addDialog" title="新增 / 邀请成员入组" width="480px">
      <el-form :model="addForm" label-width="96px">
        <el-form-item label="账号">
          <el-input v-model="addForm.username" placeholder="新用户将创建账号；已有账号直接填写用户名即可邀请入组" />
        </el-form-item>
        <el-form-item label="姓名">
          <el-input v-model="addForm.realName" placeholder="新用户必填" />
        </el-form-item>
        <el-form-item label="初始密码">
          <el-input v-model="addForm.password" type="password" show-password placeholder="新用户必填（10~128位，含字母和数字）；已有账号留空" />
        </el-form-item>
        <el-form-item label="组内角色">
          <el-select v-model="addForm.roleCode" style="width: 100%">
            <el-option label="学生/成员 (MEMBER)" value="MEMBER" />
            <el-option label="课题组管理员 (GROUP_ADMIN)" value="GROUP_ADMIN" />
            <el-option label="财务管理员 (FINANCE_ADMIN)" value="FINANCE_ADMIN" />
            <el-option v-if="session.isPI" label="导师 (PI)" value="PI" />
          </el-select>
        </el-form-item>
        <el-form-item label="学号"><el-input v-model="addForm.studentNo" placeholder="选填" /></el-form-item>
        <el-form-item label="年级"><el-input v-model="addForm.grade" placeholder="选填，如 2024级" /></el-form-item>
        <el-form-item label="研究方向"><el-input v-model="addForm.researchTopic" placeholder="选填" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="addDialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitAddMember">确认入组</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="roleDialog" :title="`调整角色：${roleTarget?.realName || ''}`" width="380px">
      <el-form label-width="80px">
        <el-form-item label="新角色">
          <el-select v-model="newRoleCode" style="width: 100%">
            <el-option label="导师 (PI)" value="PI" />
            <el-option label="课题组管理员 (GROUP_ADMIN)" value="GROUP_ADMIN" />
            <el-option label="学生/成员 (MEMBER)" value="MEMBER" />
            <el-option label="财务管理员 (FINANCE_ADMIN)" value="FINANCE_ADMIN" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="roleDialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitChangeRole">确认调整</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="offboardDialog" title="成员离组清退 4 项阻断 Checklist" width="460px">
      <el-descriptions :column="1" border v-if="offboardCheck">
        <el-descriptions-item label="未交接在研课题">{{ offboardCheck.unhandedProjects }}</el-descriptions-item>
        <el-descriptions-item label="在途报销 / 采购单">{{ offboardCheck.pendingReimbursementsOrPurchases }}</el-descriptions-item>
        <el-descriptions-item label="未完结仪器预约">{{ offboardCheck.activeInstrumentReservations }}</el-descriptions-item>
        <el-descriptions-item label="库存领用差异盘点核销清零">{{ offboardCheck.unreconciledHazardousClaims }}</el-descriptions-item>
      </el-descriptions>
      <template #footer>
        <el-button @click="offboardDialog = false">取消</el-button>
        <el-button type="danger" :loading="saving" :disabled="!offboardCheck?.canOffboard" @click="confirmOffboard">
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
        <el-button type="primary" :loading="saving" @click="submitNotice">发布</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { downloadWithAuth, getErrorMessage, http } from '../api/http'
import { useSessionStore } from '../stores/session'

const session = useSessionStore()
const saving = ref(false)
const members = ref<any[]>([])
const notices = ref<any[]>([])
const offboardDialog = ref(false)
const offboardCheck = ref<any>(null)
const noticeDialog = ref(false)
const noticeForm = reactive({ title: '', content: '', pinned: false })

const addDialog = ref(false)
const addForm = reactive<any>({
  username: '',
  realName: '',
  password: '',
  roleCode: 'MEMBER',
  studentNo: '',
  grade: '',
  researchTopic: ''
})

const roleDialog = ref(false)
const roleTarget = ref<any>(null)
const newRoleCode = ref('MEMBER')

function currentGroupId(): number | string {
  return session.currentGroupId || localStorage.getItem('lm_current_group_id') || ''
}

async function load() {
  const gid = currentGroupId()
  if (!gid) return
  try {
    const [mRes, nRes]: any = await Promise.all([
      http.get(`/groups/${gid}/members`),
      http.get('/notices')
    ])
    members.value = mRes.data || []
    notices.value = nRes.data || []
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '加载成员数据失败'))
  }
}

function openAddMember() {
  Object.assign(addForm, {
    username: '',
    realName: '',
    password: '',
    roleCode: 'MEMBER',
    studentNo: '',
    grade: '',
    researchTopic: ''
  })
  addDialog.value = true
}

async function submitAddMember() {
  if (!addForm.username.trim()) {
    ElMessage.warning('请填写成员账号')
    return
  }
  saving.value = true
  try {
    const gid = currentGroupId()
    await http.post(`/groups/${gid}/members`, {
      username: addForm.username.trim(),
      realName: addForm.realName.trim() || undefined,
      password: addForm.password || undefined,
      roleCode: addForm.roleCode,
      studentNo: addForm.studentNo.trim() || undefined,
      grade: addForm.grade.trim() || undefined,
      researchTopic: addForm.researchTopic.trim() || undefined
    })
    ElMessage.success('成员已加入课题组')
    addDialog.value = false
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '添加成员失败'))
  } finally {
    saving.value = false
  }
}

function openChangeRole(row: any) {
  roleTarget.value = row
  newRoleCode.value = row.roleCode
  roleDialog.value = true
}

async function submitChangeRole() {
  if (!roleTarget.value) return
  saving.value = true
  try {
    const gid = currentGroupId()
    await http.post(`/groups/${gid}/members/${roleTarget.value.userId}/role`, { roleCode: newRoleCode.value })
    ElMessage.success('成员角色已调整')
    roleDialog.value = false
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '调整角色失败'))
  } finally {
    saving.value = false
  }
}

async function openOffboardCheck(row: any) {
  try {
    const gid = currentGroupId()
    const res: any = await http.get(`/groups/${gid}/members/${row.userId}/offboard-checklist`)
    offboardCheck.value = res.data
    offboardDialog.value = true
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '加载离组核查清单失败'))
  }
}

async function confirmOffboard() {
  saving.value = true
  try {
    const gid = currentGroupId()
    await http.post(`/groups/${gid}/members/${offboardCheck.value.userId}/offboard`)
    ElMessage.success('成员已办理离组，会话令牌已秒级吊销')
    offboardDialog.value = false
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '离组办理失败'))
  } finally {
    saving.value = false
  }
}

async function submitNotice() {
  if (!noticeForm.title.trim() || !noticeForm.content.trim()) {
    ElMessage.warning('请填写公告标题和内容')
    return
  }
  saving.value = true
  try {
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
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '发布公告失败'))
  } finally {
    saving.value = false
  }
}

async function removeNotice(id: number) {
  try {
    await http.delete(`/notices/${id}`)
    ElMessage.success('公告已删除')
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '删除公告失败'))
  }
}

async function exportAttendance() {
  try {
    const gid = currentGroupId()
    await downloadWithAuth(`/api/v1/groups/${gid}/members/export`, `group-${gid}-members.csv`)
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '导出成员 CSV 失败'))
  }
}

onMounted(load)
</script>
