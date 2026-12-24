<template>
  <div>
    <el-alert
      v-if="!session.superAdmin"
      type="error"
      :closable="false"
      title="仅实例级超级管理员可访问租户初始化与用户管理页面"
      style="margin-bottom: 16px"
    />
    <template v-else>
      <el-card header="License 配额概览" style="margin-bottom: 16px">
        <el-descriptions :column="4" border>
          <el-descriptions-item label="授权课题组上限">{{ quota.maxGroups ?? '不限' }}</el-descriptions-item>
          <el-descriptions-item label="当前课题组数">{{ quota.currentGroups }}</el-descriptions-item>
          <el-descriptions-item label="授权用户上限">{{ quota.maxUsers ?? '不限' }}</el-descriptions-item>
          <el-descriptions-item label="当前用户数">{{ quota.currentUsers }}</el-descriptions-item>
        </el-descriptions>
      </el-card>

      <el-card style="margin-bottom: 16px">
        <template #header>
          <div style="display: flex; justify-content: space-between; align-items: center">
            <span>课题组管理（建组并指定 PI）</span>
            <el-button type="primary" size="small" :disabled="session.licenseReadOnly" @click="groupDialog = true">新建课题组</el-button>
          </div>
        </template>
        <el-table :data="groups" size="small" empty-text="暂无课题组">
          <el-table-column prop="id" label="ID" width="70" />
          <el-table-column prop="groupCode" label="课题组编号" width="140" />
          <el-table-column prop="name" label="名称" />
          <el-table-column prop="department" label="院系" width="140" />
          <el-table-column label="PI" width="140">
            <template #default="{ row }">{{ row.piRealName || '-' }}（{{ row.piUsername || '-' }}）</template>
          </el-table-column>
          <el-table-column prop="memberCount" label="活跃成员" width="90" />
          <el-table-column label="状态" width="90">
            <template #default="{ row }">
              <el-tag :type="row.status === 1 ? 'success' : 'info'" size="small">{{ row.status === 1 ? '启用' : '停用' }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="120">
            <template #default="{ row }">
              <el-button
                :type="row.status === 1 ? 'danger' : 'success'"
                link
                size="small"
                :disabled="session.licenseReadOnly"
                @click="toggleGroup(row)"
              >{{ row.status === 1 ? '停用' : '启用' }}</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-card>

      <el-card>
        <template #header>
          <div style="display: flex; justify-content: space-between; align-items: center">
            <span>用户管理（创建用户 / 重置密码）</span>
            <el-button type="primary" size="small" :disabled="session.licenseReadOnly" @click="userDialog = true">创建用户</el-button>
          </div>
        </template>
        <el-table :data="users" size="small" empty-text="暂无用户">
          <el-table-column prop="id" label="ID" width="70" />
          <el-table-column prop="username" label="账号" width="140" />
          <el-table-column prop="realName" label="姓名" width="120" />
          <el-table-column label="所属课题组" min-width="220">
            <template #default="{ row }">
              <el-tag v-for="g in row.groups" :key="g.groupId" size="small" style="margin-right: 6px">
                {{ g.groupName }} · {{ g.roleCode }}
              </el-tag>
              <span v-if="!row.groups || row.groups.length === 0">-</span>
            </template>
          </el-table-column>
          <el-table-column label="超管" width="80">
            <template #default="{ row }">{{ row.isSuperAdmin ? '是' : '否' }}</template>
          </el-table-column>
          <el-table-column label="操作" width="120">
            <template #default="{ row }">
              <el-button type="warning" link size="small" :disabled="session.licenseReadOnly" @click="openResetPwd(row)">重置密码</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-card>

      <el-dialog v-model="groupDialog" title="新建课题组并初始化 PI" width="480px">
        <el-form :model="groupForm" label-width="100px">
          <el-form-item label="课题组编号"><el-input v-model="groupForm.groupCode" placeholder="如 GRP-GAMMA" /></el-form-item>
          <el-form-item label="课题组名称"><el-input v-model="groupForm.name" /></el-form-item>
          <el-form-item label="所属院系"><el-input v-model="groupForm.department" /></el-form-item>
          <el-form-item label="指定已有 PI">
            <el-select v-model="groupForm.piUserId" clearable placeholder="新建 PI 账号时留空" style="width: 100%">
              <el-option v-for="u in users" :key="u.id" :label="`${u.realName}（${u.username}）`" :value="u.id" />
            </el-select>
          </el-form-item>
          <template v-if="!groupForm.piUserId">
            <el-form-item label="PI 账号"><el-input v-model="groupForm.piUsername" /></el-form-item>
            <el-form-item label="PI 姓名"><el-input v-model="groupForm.piRealName" /></el-form-item>
            <el-form-item label="PI 初始密码">
              <el-input v-model="groupForm.piPassword" type="password" show-password placeholder="10~128位，须同时含字母和数字" />
            </el-form-item>
          </template>
        </el-form>
        <template #footer>
          <el-button @click="groupDialog = false">取消</el-button>
          <el-button type="primary" :loading="saving" @click="submitGroup">确认创建</el-button>
        </template>
      </el-dialog>

      <el-dialog v-model="userDialog" title="创建用户" width="440px">
        <el-form :model="userForm" label-width="90px">
          <el-form-item label="账号"><el-input v-model="userForm.username" /></el-form-item>
          <el-form-item label="姓名"><el-input v-model="userForm.realName" /></el-form-item>
          <el-form-item label="初始密码">
            <el-input v-model="userForm.password" type="password" show-password placeholder="10~128位，须同时含字母和数字" />
          </el-form-item>
          <el-form-item label="邮箱"><el-input v-model="userForm.email" /></el-form-item>
          <el-form-item label="手机号"><el-input v-model="userForm.phone" /></el-form-item>
        </el-form>
        <template #footer>
          <el-button @click="userDialog = false">取消</el-button>
          <el-button type="primary" :loading="saving" @click="submitUser">确认创建</el-button>
        </template>
      </el-dialog>

      <el-dialog v-model="pwdDialog" :title="`重置密码：${pwdTarget?.username || ''}`" width="420px">
        <el-form label-width="90px">
          <el-form-item label="新密码">
            <el-input v-model="newPassword" type="password" show-password placeholder="10~128位，须同时含字母和数字" />
          </el-form-item>
        </el-form>
        <template #footer>
          <el-button @click="pwdDialog = false">取消</el-button>
          <el-button type="primary" :loading="saving" @click="submitResetPwd">确认重置</el-button>
        </template>
      </el-dialog>
    </template>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { getErrorMessage, http } from '../api/http'
import { useSessionStore } from '../stores/session'

const session = useSessionStore()
const saving = ref(false)
const quota = reactive<any>({ maxGroups: null, currentGroups: 0, maxUsers: null, currentUsers: 0 })
const groups = ref<any[]>([])
const users = ref<any[]>([])

const groupDialog = ref(false)
const groupForm = reactive<any>({
  groupCode: '',
  name: '',
  department: '',
  piUserId: undefined,
  piUsername: '',
  piRealName: '',
  piPassword: ''
})

const userDialog = ref(false)
const userForm = reactive({ username: '', realName: '', password: '', email: '', phone: '' })

const pwdDialog = ref(false)
const pwdTarget = ref<any>(null)
const newPassword = ref('')

async function load() {
  if (!session.superAdmin) return
  try {
    const [qRes, gRes, uRes]: any = await Promise.all([
      http.get('/admin/quota'),
      http.get('/admin/groups'),
      http.get('/admin/users')
    ])
    Object.assign(quota, qRes.data || {})
    groups.value = gRes.data || []
    users.value = uRes.data || []
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '加载租户数据失败'))
  }
}

async function submitGroup() {
  if (!groupForm.groupCode.trim() || !groupForm.name.trim()) {
    ElMessage.warning('请填写课题组编号与名称')
    return
  }
  const payload: any = {
    groupCode: groupForm.groupCode.trim(),
    name: groupForm.name.trim(),
    department: groupForm.department.trim() || undefined
  }
  if (groupForm.piUserId) {
    payload.piUserId = groupForm.piUserId
  } else {
    if (!groupForm.piUsername.trim() || !groupForm.piRealName.trim() || !groupForm.piPassword) {
      ElMessage.warning('请填写新 PI 账号、姓名与初始密码，或选择已有 PI 用户')
      return
    }
    payload.piUsername = groupForm.piUsername.trim()
    payload.piRealName = groupForm.piRealName.trim()
    payload.piPassword = groupForm.piPassword
  }
  saving.value = true
  try {
    await http.post('/admin/groups', payload)
    ElMessage.success('课题组及 PI 初始化成功')
    groupDialog.value = false
    Object.assign(groupForm, { groupCode: '', name: '', department: '', piUserId: undefined, piUsername: '', piRealName: '', piPassword: '' })
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '创建课题组失败'))
  } finally {
    saving.value = false
  }
}

async function toggleGroup(row: any) {
  try {
    await http.post(`/admin/groups/${row.id}/status`, { status: row.status === 1 ? 0 : 1 })
    ElMessage.success(row.status === 1 ? '课题组已停用' : '课题组已启用')
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '更新课题组状态失败'))
  }
}

async function submitUser() {
  if (!userForm.username.trim() || !userForm.realName.trim() || !userForm.password) {
    ElMessage.warning('请填写账号、姓名与初始密码')
    return
  }
  saving.value = true
  try {
    await http.post('/admin/users', {
      username: userForm.username.trim(),
      realName: userForm.realName.trim(),
      password: userForm.password,
      email: userForm.email.trim() || undefined,
      phone: userForm.phone.trim() || undefined
    })
    ElMessage.success('用户创建成功')
    userDialog.value = false
    Object.assign(userForm, { username: '', realName: '', password: '', email: '', phone: '' })
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '创建用户失败'))
  } finally {
    saving.value = false
  }
}

function openResetPwd(row: any) {
  pwdTarget.value = row
  newPassword.value = ''
  pwdDialog.value = true
}

async function submitResetPwd() {
  if (!pwdTarget.value || !newPassword.value) {
    ElMessage.warning('请输入新密码')
    return
  }
  saving.value = true
  try {
    await http.post(`/admin/users/${pwdTarget.value.id}/reset-password`, { newPassword: newPassword.value })
    ElMessage.success('密码已重置，该用户旧会话已全部失效')
    pwdDialog.value = false
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '重置密码失败'))
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>
