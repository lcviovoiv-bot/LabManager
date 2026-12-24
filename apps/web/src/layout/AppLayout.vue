<template>
  <el-container style="height: 100vh">
    <el-aside width="220px" style="background: #0f172a; color: #fff">
      <div style="padding: 20px 16px; font-size: 18px; font-weight: 700; border-bottom: 1px solid #1e293b">
        LabManager V2.0
      </div>
      <el-menu
        :default-active="route.path"
        router
        background-color="#0f172a"
        text-color="#cbd5e1"
        active-text-color="#38bdf8"
        style="border-right: none"
      >
        <template v-if="!session.superAdmin">
          <el-menu-item index="/dashboard">M1 工作台看板</el-menu-item>
          <el-menu-item index="/members">M3 成员与日常</el-menu-item>
          <el-menu-item index="/projects">M4 课题与进展</el-menu-item>
          <el-menu-item index="/finance">M5 经费与报销</el-menu-item>
          <el-menu-item index="/purchases">M6 采购管理</el-menu-item>
          <el-menu-item index="/instruments">M7 仪器设备</el-menu-item>
          <el-menu-item index="/stock">M8 耗材与试剂</el-menu-item>
          <el-menu-item index="/achievements">M9 科研成果</el-menu-item>
          <el-menu-item index="/files">M2 共享文件</el-menu-item>
          <el-menu-item index="/notifications">M10 消息通知</el-menu-item>
          <el-menu-item index="/system">M12 审批流 · 请假 · 审计</el-menu-item>
        </template>
        <el-menu-item index="/admin/license">M11 离线授权与归档</el-menu-item>
        <el-menu-item v-if="session.superAdmin" index="/admin/tenant">租户初始化与用户管理</el-menu-item>
      </el-menu>
    </el-aside>

    <el-container>
      <el-header style="background: #fff; border-bottom: 1px solid #e2e8f0; display: flex; align-items: center; justify-content: space-between">
        <div style="display: flex; align-items: center; gap: 12px">
          <el-tag v-if="session.superAdmin" type="warning">实例级超级管理员（业务数据隔离）</el-tag>
          <template v-else>
            <span style="color: #64748b; font-size: 13px">当前课题组：</span>
            <el-select
              v-model="selectedGroupId"
              placeholder="选择课题组"
              style="width: 260px"
              @change="onGroupChange"
            >
              <el-option
                v-for="g in session.groups"
                :key="g.groupId"
                :label="`${g.groupName} (${g.roleName || g.roleCode})`"
                :value="g.groupId"
              />
            </el-select>
            <el-tag v-if="session.roleCode" size="small" type="info">{{ session.roleCode }}</el-tag>
          </template>
        </div>
        <div style="display: flex; align-items: center; gap: 12px">
          <el-badge :value="unreadCount" :hidden="unreadCount === 0" :max="99">
            <el-button size="small" @click="router.push('/notifications')">通知</el-button>
          </el-badge>
          <span>{{ session.realName }}</span>
          <el-button size="small" @click="pwdDialog = true">修改密码</el-button>
          <el-button size="small" @click="onLogout">退出登录</el-button>
        </div>
      </el-header>

      <el-alert
        v-if="session.licenseReadOnly"
        type="warning"
        :closable="false"
        :title="`系统当前处于未激活、未生效或授权到期只读保护模式：禁止新增/审批写入，永久保留数据查看与全量归档导出。${session.licenseReason ? '（' + session.licenseReason + '）' : ''}`"
      />

      <el-main style="overflow-y: auto">
        <router-view :key="session.currentGroupId" />
      </el-main>
    </el-container>

    <el-dialog v-model="pwdDialog" title="修改登录密码" width="420px">
      <el-form :model="pwdForm" label-width="90px">
        <el-form-item label="原密码">
          <el-input v-model="pwdForm.oldPassword" type="password" show-password />
        </el-form-item>
        <el-form-item label="新密码">
          <el-input v-model="pwdForm.newPassword" type="password" show-password placeholder="10~128位，须同时含字母和数字" />
        </el-form-item>
        <el-form-item label="确认新密码">
          <el-input v-model="pwdForm.confirmPassword" type="password" show-password />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="pwdDialog = false">取消</el-button>
        <el-button type="primary" :loading="pwdSaving" @click="submitChangePassword">确认修改</el-button>
      </template>
    </el-dialog>
  </el-container>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { getErrorMessage, http } from '../api/http'
import { useSessionStore } from '../stores/session'

const route = useRoute()
const router = useRouter()
const session = useSessionStore()
const selectedGroupId = ref<number>(session.currentGroupId)
const unreadCount = ref(0)

const pwdDialog = ref(false)
const pwdSaving = ref(false)
const pwdForm = reactive({ oldPassword: '', newPassword: '', confirmPassword: '' })

async function loadUnread() {
  if (!session.accessToken) return
  try {
    const res: any = await http.get('/notifications', { params: { unreadOnly: true } })
    unreadCount.value = (res.data || []).length
  } catch {
    unreadCount.value = 0
  }
}

onMounted(async () => {
  session.bindLicenseInterceptor()
  if (!session.superAdmin && session.groups.length === 0) {
    try {
      await session.loadGroups()
      selectedGroupId.value = session.currentGroupId
    } catch (err) {
      ElMessage.error(getErrorMessage(err, '加载课题组列表失败'))
    }
  }
  await session.refreshLicenseStatus()
  await loadUnread()
})

function onGroupChange(val: number) {
  session.switchGroup(val)
  selectedGroupId.value = val
}

async function submitChangePassword() {
  if (!pwdForm.oldPassword || !pwdForm.newPassword) {
    ElMessage.warning('请填写原密码与新密码')
    return
  }
  if (pwdForm.newPassword !== pwdForm.confirmPassword) {
    ElMessage.warning('两次输入的新密码不一致')
    return
  }
  pwdSaving.value = true
  try {
    await session.changePassword(pwdForm.oldPassword, pwdForm.newPassword)
    ElMessage.success('密码已修改，其他设备旧会话已全部失效')
    pwdDialog.value = false
    pwdForm.oldPassword = ''
    pwdForm.newPassword = ''
    pwdForm.confirmPassword = ''
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '修改密码失败'))
  } finally {
    pwdSaving.value = false
  }
}

async function onLogout() {
  try {
    await session.logout()
  } finally {
    router.replace('/login')
  }
}
</script>
