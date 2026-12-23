<template>
  <div>
    <el-card>
      <template #header>
        <div style="display: flex; justify-content: space-between; align-items: center">
          <span>M4 课题管理与周期进展报告</span>
          <el-button type="primary" size="small" @click="createDialog = true">新建课题</el-button>
        </div>
      </template>

      <el-table :data="projects" size="small">
        <el-table-column prop="projectCode" label="课题编号" width="130" />
        <el-table-column prop="name" label="课题名称" />
        <el-table-column prop="sourceType" label="来源" width="100" />
        <el-table-column prop="ownerName" label="负责人" width="100" />
        <el-table-column prop="status" label="状态" width="110">
          <template #default="{ row }">
            <el-tag size="small">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="180">
          <template #default="{ row }">
            <el-button type="primary" link size="small" @click="openProgress(row)">提交周报</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-dialog v-model="createDialog" title="课题立项" width="460px">
      <el-form :model="projectForm" label-width="84px">
        <el-form-item label="课题编号"><el-input v-model="projectForm.projectCode" /></el-form-item>
        <el-form-item label="课题名称"><el-input v-model="projectForm.name" /></el-form-item>
        <el-form-item label="来源类型">
          <el-select v-model="projectForm.sourceType" style="width: 100%">
            <el-option label="纵向" value="VERTICAL" />
            <el-option label="横向" value="HORIZONTAL" />
            <el-option label="自筹" value="SELF" />
            <el-option label="其他" value="OTHER" />
          </el-select>
        </el-form-item>
        <el-form-item label="研究目标"><el-input v-model="projectForm.objective" type="textarea" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createDialog = false">取消</el-button>
        <el-button type="primary" @click="submitProject">确认立项</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="progressDialog" title="提交周期进展报告（普通耗材软阻断扣减）" width="520px">
      <el-form :model="progressForm" label-width="84px">
        <el-form-item label="周期编号"><el-input v-model="progressForm.period" placeholder="如 2026-W52" /></el-form-item>
        <el-form-item label="进展内容"><el-input v-model="progressForm.content" type="textarea" :rows="4" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="progressDialog = false">取消</el-button>
        <el-button type="primary" @click="submitProgress">提交并锁定哈希</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { http } from '../api/http'

const projects = ref<any[]>([])
const createDialog = ref(false)
const progressDialog = ref(false)

const projectForm = reactive({ projectCode: '', name: '', sourceType: 'VERTICAL', objective: '' })
const progressForm = reactive({ projectId: 0, period: '2026-W52', content: '' })

async function load() {
  const res: any = await http.get('/projects')
  projects.value = res.data || []
}

async function submitProject() {
  await http.post('/projects', projectForm)
  ElMessage.success('课题立项成功')
  createDialog.value = false
  load()
}

function openProgress(row: any) {
  progressForm.projectId = row.id
  progressForm.content = ''
  progressDialog.value = true
}

async function submitProgress() {
  const res: any = await http.post('/progress-reports', { ...progressForm, usages: [] })
  const tips = (res.data?.stockDeduction || [])
    .filter((d: any) => d.status === 'PENDING_RECONCILE')
    .map((d: any) => d.tip)
  ElMessage.success(tips.length > 0 ? tips.join('；') : '进展报告已提交并生成防篡改哈希')
  progressDialog.value = false
}

onMounted(load)
</script>
