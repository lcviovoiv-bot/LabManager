<template>
  <div>
    <el-card>
      <template #header>
        <div style="display: flex; justify-content: space-between; align-items: center">
          <span>M9 科研成果归档与报奖导出</span>
          <div style="display: flex; gap: 8px">
            <el-button size="small" @click="createDialog = true">登记科研成果</el-button>
            <el-button type="primary" size="small" @click="exportReport">一键导出报奖清单 CSV</el-button>
          </div>
        </div>
      </template>
      <el-table :data="achievements" size="small" empty-text="暂无科研成果">
        <el-table-column prop="type" label="类型" width="100" />
        <el-table-column prop="title" label="成果名称" />
        <el-table-column prop="identifier" label="DOI / 专利号" width="180" />
        <el-table-column prop="authors" label="作者 / 发明人" width="180" />
        <el-table-column prop="venue" label="期刊 / 机构" width="160" />
        <el-table-column prop="publishDate" label="日期" width="110" />
      </el-table>
    </el-card>

    <el-dialog v-model="createDialog" title="登记科研成果（同组 DOI/专利号自动防重）" width="480px">
      <el-form :model="form" label-width="96px">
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
        <el-form-item label="作者/发明人"><el-input v-model="form.authors" /></el-form-item>
        <el-form-item label="期刊/机构"><el-input v-model="form.venue" /></el-form-item>
        <el-form-item label="发表/授权日"><el-input v-model="form.publishDate" placeholder="YYYY-MM-DD" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createDialog = false">取消</el-button>
        <el-button type="primary" @click="submitAchievement">提交登记</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { downloadWithAuth, http } from '../api/http'

const achievements = ref<any[]>([])
const createDialog = ref(false)
const form = reactive({
  type: 'PAPER',
  title: '',
  identifier: '',
  authors: '',
  venue: '',
  publishDate: '2026-12-01'
})

async function load() {
  const res: any = await http.get('/achievements')
  achievements.value = res.data || []
}

async function submitAchievement() {
  await http.post('/achievements', {
    ...form,
    identifier: form.identifier.trim() || undefined,
    publishDate: form.publishDate.trim() || undefined
  })
  ElMessage.success('科研成果已登记')
  createDialog.value = false
  load()
}

async function exportReport() {
  await downloadWithAuth('/api/v1/achievements/export', 'achievements.csv')
}

onMounted(load)
</script>
