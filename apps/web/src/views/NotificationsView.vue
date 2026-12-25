<template>
  <div class="lm-page">
    <el-card>
      <template #header>
        <div class="lm-panel-head">
          <h2 class="lm-panel-title">消息通知中心</h2>
          <div class="lm-panel-actions">
            <el-switch v-model="unreadOnly" active-text="仅看未读" @change="load" />
            <el-button size="small" :disabled="session.licenseReadOnly" @click="markAllRead">全部标记已读</el-button>
            <el-button size="small" @click="load">刷新</el-button>
          </div>
        </div>
      </template>
      <el-table :data="items" size="small" empty-text="暂无通知消息">
        <el-table-column label="状态" width="80">
          <template #default="{ row }">
            <el-tag :type="row.isRead ? 'info' : 'danger'" size="small">{{ row.isRead ? '已读' : '未读' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="category" label="类别" width="110" />
        <el-table-column prop="title" label="标题" min-width="180" />
        <el-table-column prop="content" label="内容" min-width="260" />
        <el-table-column prop="createdAt" label="时间" width="170" />
        <el-table-column label="操作" width="100">
          <template #default="{ row }">
            <el-button v-if="!row.isRead" type="primary" link size="small" :disabled="session.licenseReadOnly" @click="markRead(row.id)">标记已读</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { getErrorMessage, http } from '../api/http'
import { useSessionStore } from '../stores/session'

const session = useSessionStore()
const items = ref<any[]>([])
const unreadOnly = ref(false)

async function load() {
  try {
    const res: any = await http.get('/notifications', { params: { unreadOnly: unreadOnly.value } })
    items.value = res.data || []
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '加载通知失败'))
  }
}

async function markRead(id: number) {
  try {
    await http.post(`/notifications/${id}/read`)
    window.dispatchEvent(new CustomEvent('lm:notifications-updated'))
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '操作失败'))
  }
}

async function markAllRead() {
  try {
    await http.post('/notifications/read-all')
    ElMessage.success('全部通知已标记为已读')
    window.dispatchEvent(new CustomEvent('lm:notifications-updated'))
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '操作失败'))
  }
}

onMounted(load)
</script>
