<template>
  <div>
    <el-card>
      <template #header>
        <div style="display: flex; justify-content: space-between; align-items: center">
          <span>M9 科研成果归档与报奖导出</span>
          <div style="display: flex; gap: 8px">
            <el-button size="small" :disabled="session.licenseReadOnly" @click="createDialog = true">登记科研成果</el-button>
            <el-button v-if="session.canManageMember" type="primary" size="small" @click="exportReport">一键导出报奖清单 CSV</el-button>
          </div>
        </div>
      </template>
      <el-table :data="achievements" size="small" empty-text="暂无科研成果">
        <el-table-column prop="type" label="类型" width="100" />
        <el-table-column prop="title" label="成果名称" min-width="200" />
        <el-table-column prop="identifier" label="DOI / 专利号" width="180" />
        <el-table-column prop="authors" label="作者 / 发明人" width="160" />
        <el-table-column prop="venue" label="期刊 / 机构" width="140" />
        <el-table-column prop="publishDate" label="日期" width="110" />
      </el-table>
    </el-card>

    <el-dialog v-model="createDialog" title="登记科研成果（同组 DOI/专利号与标题自动防重）" width="480px">
      <el-form :model="form" label-width="100px">
        <el-form-item label="成果类型">
          <el-select v-model="form.type" style="width: 100%">
            <el-option label="论文 (PAPER)" value="PAPER" />
            <el-option label="专利 (PATENT)" value="PATENT" />
            <el-option label="奖项 (AWARD)" value="AWARD" />
            <el-option label="其他 (OTHER)" value="OTHER" />
          </el-select>
        </el-form-item>
        <el-form-item label="成果名称"><el-input v-model="form.title" /></el-form-item>
        <el-form-item label="DOI/专利号"><el-input v-model="form.identifier" /></el-form-item>
        <el-form-item label="关联课题">
          <el-select v-model="form.projectId" clearable placeholder="选填" style="width: 100%">
            <el-option v-for="p in projects" :key="p.id" :label="`${p.projectCode} ${p.name}`" :value="p.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="作者/发明人"><el-input v-model="form.authors" /></el-form-item>
        <el-form-item label="期刊/机构"><el-input v-model="form.venue" /></el-form-item>
        <el-form-item label="发表/授权日">
          <el-date-picker v-model="form.publishDate" type="date" value-format="YYYY-MM-DD" placeholder="选填" style="width: 100%" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createDialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitAchievement">提交登记</el-button>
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
const achievements = ref<any[]>([])
const projects = ref<any[]>([])
const createDialog = ref(false)
const form = reactive<any>({
  type: 'PAPER',
  title: '',
  identifier: '',
  projectId: undefined,
  authors: '',
  venue: '',
  publishDate: ''
})

async function load() {
  try {
    const [aRes, pRes]: any = await Promise.all([
      http.get('/achievements'),
      http.get('/projects')
    ])
    achievements.value = aRes.data || []
    projects.value = pRes.data || []
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '加载成果数据失败'))
  }
}

async function submitAchievement() {
  if (!form.title.trim()) {
    ElMessage.warning('请填写成果名称')
    return
  }
  saving.value = true
  try {
    await http.post('/achievements', {
      type: form.type,
      title: form.title.trim(),
      identifier: form.identifier.trim() || undefined,
      projectId: form.projectId || undefined,
      authors: form.authors.trim() || undefined,
      venue: form.venue.trim() || undefined,
      publishDate: form.publishDate || undefined
    })
    ElMessage.success('科研成果已登记')
    createDialog.value = false
    form.title = ''
    form.identifier = ''
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '登记成果失败'))
  } finally {
    saving.value = false
  }
}

async function exportReport() {
  try {
    await downloadWithAuth('/api/v1/achievements/export', 'achievements.csv')
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '导出成果 CSV 失败'))
  }
}

onMounted(load)
</script>
