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
          <el-menu-item index="/files">M10 共享文件</el-menu-item>
        </template>
        <el-menu-item index="/admin/license">M11/M12 授权与归档</el-menu-item>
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
              style="width: 240px"
              @change="onGroupChange"
            >
              <el-option
                v-for="g in session.groups"
                :key="g.groupId"
                :label="`${g.groupName} (${g.roleName})`"
                :value="g.groupId"
              />
            </el-select>
          </template>
        </div>
        <div style="display: flex; align-items: center; gap: 12px">
          <span>{{ session.realName }}</span>
          <el-button size="small" @click="onLogout">退出登录</el-button>
        </div>
      </el-header>

      <el-alert
        v-if="session.licenseReadOnly"
        type="warning"
        :closable="false"
        title="系统当前处于未激活或授权到期只读保护模式：禁止新增/审批写入，永久保留数据查看与全量归档导出。"
      />

      <el-main style="overflow-y: auto">
        <router-view :key="session.currentGroupId" />
      </el-main>
    </el-container>
  </el-container>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useSessionStore } from '../stores/session'

const route = useRoute()
const router = useRouter()
const session = useSessionStore()
const selectedGroupId = ref<number>(session.currentGroupId)

onMounted(async () => {
  session.bindLicenseInterceptor()
  if (!session.superAdmin && session.groups.length === 0) {
    await session.loadGroups()
    selectedGroupId.value = session.currentGroupId
  }
})

function onGroupChange(val: number) {
  session.switchGroup(val)
}

async function onLogout() {
  await session.logout()
  router.replace('/login')
}
</script>
