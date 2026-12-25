<template>
  <div class="lm-page">
    <el-card>
      <template #header>
        <div class="lm-panel-head">
          <h2 class="lm-panel-title">组内共享文件（版本管理 · 动态水印预览 · 鉴权下载 · 回收站）</h2>
          <div class="lm-panel-actions">
            <el-button size="small" :disabled="session.licenseReadOnly" @click="folderDialog = true">新建文件夹</el-button>
            <el-button type="primary" size="small" :disabled="session.licenseReadOnly" @click="uploadDialog = true">上传文件</el-button>
            <el-button size="small" @click="loadAll">刷新</el-button>
          </div>
        </div>
      </template>

      <el-tabs v-model="activeTab" @tab-change="onTabChange">
        <el-tab-pane label="文件列表" name="files">
          <div style="margin-bottom: 12px; display: flex; align-items: center; gap: 8px">
            <span class="lm-muted">目录筛选：</span>
            <el-select v-model="selectedFolderId" clearable placeholder="全部文件" style="width: 220px" @change="loadFiles">
              <el-option v-for="f in folders" :key="f.id" :label="f.name" :value="f.id" />
            </el-select>
          </div>

          <el-table :data="files" size="small" empty-text="暂无共享文件">
            <el-table-column prop="fileName" label="文件名" min-width="200" />
            <el-table-column prop="currentVersion" label="当前版本" width="90">
              <template #default="{ row }">v{{ row.currentVersion }}</template>
            </el-table-column>
            <el-table-column prop="sizeBytes" label="大小(Bytes)" width="110" />
            <el-table-column label="水印保护" width="100">
              <template #default="{ row }">
                <el-tag :type="row.watermarkEnabled ? 'warning' : 'info'" size="small">
                  {{ row.watermarkEnabled ? '已开启' : '关闭' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="270">
              <template #default="{ row }">
                <el-button type="primary" link size="small" @click="openPreview(row)">水印预览</el-button>
                <el-button type="info" link size="small" @click="openVersions(row)">版本</el-button>
                <el-button type="success" link size="small" @click="downloadFile(row)">下载</el-button>
                <el-button type="danger" link size="small" :disabled="session.licenseReadOnly" @click="deleteFile(row)">删除</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>

        <el-tab-pane label="回收站" name="recycle">
          <el-table :data="deletedFiles" size="small" empty-text="回收站为空">
            <el-table-column prop="fileName" label="文件名" min-width="200" />
            <el-table-column prop="currentVersion" label="版本" width="80">
              <template #default="{ row }">v{{ row.currentVersion }}</template>
            </el-table-column>
            <el-table-column prop="sizeBytes" label="大小(Bytes)" width="110" />
            <el-table-column label="操作" width="120">
              <template #default="{ row }">
                <el-button type="success" link size="small" :disabled="session.licenseReadOnly" @click="restoreFile(row)">还原</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>
      </el-tabs>
    </el-card>

    <el-dialog v-model="folderDialog" title="新建文件夹" width="400px">
      <el-form :model="folderForm" label-width="80px">
        <el-form-item label="目录名称">
          <el-input v-model="folderForm.name" placeholder="如：SOP与实验规程" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="folderDialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="createFolder">创建</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="uploadDialog" title="上传组内共享文件（同名自动递增版本号）" width="460px">
      <el-form label-width="90px">
        <el-form-item label="目标目录">
          <el-select v-model="uploadFolderId" clearable placeholder="根目录" style="width: 100%">
            <el-option v-for="f in folders" :key="f.id" :label="f.name" :value="f.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="选择文件">
          <input type="file" @change="onFilePick" />
        </el-form-item>
        <el-form-item label="动态水印">
          <el-switch v-model="watermarkEnabled" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="uploadDialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" :disabled="!pickedFile" @click="doUpload">开始上传</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="previewDialog" :title="`水印预览：${previewData?.fileName || ''}`" width="860px" top="5vh">
      <div v-if="previewData" style="position: relative; min-height: 420px; border: 1px solid var(--lm-border-subtle); border-radius: var(--lm-radius-control); overflow: hidden; background: var(--lm-bg-subtle)">
        <img
          v-if="isImageFile(previewData)"
          :src="previewData.inlinePreviewUrl"
          :alt="previewData.fileName"
          style="width: 100%; display: block"
        />
        <iframe
          v-else
          :src="previewData.inlinePreviewUrl"
          :title="previewData.fileName"
          style="width: 100%; height: 68vh; border: 0; background: var(--lm-bg-surface)"
        />
        <div
          v-if="previewData.watermarkEnabled"
          style="pointer-events: none; position: absolute; inset: 0; display: flex; align-items: center; justify-content: center"
        >
          <span
            style="transform: rotate(-24deg); font-size: 20px; font-weight: 700; color: var(--lm-text-primary); opacity: 0.16; white-space: nowrap; user-select: none"
          >{{ previewData.watermarkText }}</span>
        </div>
      </div>
      <template #footer>
        <el-button @click="previewDialog = false">关闭</el-button>
        <el-button type="primary" @click="downloadFile(previewData)">下载原文件</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="versionsDialog" :title="`版本历史：${versionsTarget?.fileName || ''}`" width="640px">
      <el-table :data="versions" size="small" empty-text="暂无版本记录">
        <el-table-column label="版本" width="90">
          <template #default="{ row }">
            v{{ row.versionNo }}
            <el-tag v-if="row.isCurrent" type="success" size="small" style="margin-left: 4px">当前</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="sizeBytes" label="大小(Bytes)" width="110" />
        <el-table-column prop="uploaderName" label="上传人" width="100" />
        <el-table-column prop="createdAt" label="上传时间" width="170" />
        <el-table-column label="操作" width="160">
          <template #default="{ row }">
            <el-button type="primary" link size="small" @click="downloadVersion(row)">下载</el-button>
            <el-button type="warning" link size="small" :disabled="session.licenseReadOnly || row.isCurrent" @click="restoreVersion(row)">
              回滚为此版本
            </el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { downloadWithAuth, getErrorMessage, http } from '../api/http'
import { useSessionStore } from '../stores/session'

const session = useSessionStore()
const saving = ref(false)
const activeTab = ref('files')
const folders = ref<any[]>([])
const files = ref<any[]>([])
const deletedFiles = ref<any[]>([])
const selectedFolderId = ref<number | undefined>(undefined)

const folderDialog = ref(false)
const folderForm = reactive({ name: '' })

const uploadDialog = ref(false)
const uploadFolderId = ref<number | undefined>(undefined)
const watermarkEnabled = ref(true)
const pickedFile = ref<File | null>(null)

const previewDialog = ref(false)
const previewData = ref<any>(null)

const versionsDialog = ref(false)
const versionsTarget = ref<any>(null)
const versions = ref<any[]>([])

function isImageFile(f: any): boolean {
  return String(f?.mimeType || '').startsWith('image/') && !String(f?.mimeType || '').includes('svg')
}

async function loadFolders() {
  const res: any = await http.get('/files/folders')
  folders.value = res.data || []
}

async function loadFiles() {
  const params = selectedFolderId.value ? { folderId: selectedFolderId.value } : {}
  const res: any = await http.get('/files', { params })
  files.value = res.data || []
}

async function loadRecycle() {
  const res: any = await http.get('/files/recycle-bin')
  deletedFiles.value = res.data || []
}

async function loadAll() {
  try {
    await Promise.all([loadFolders(), loadFiles(), loadRecycle()])
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '加载文件数据失败'))
  }
}

function onTabChange() {
  if (activeTab.value === 'recycle') {
    loadRecycle().catch((err) => ElMessage.error(getErrorMessage(err, '加载回收站失败')))
  }
}

async function createFolder() {
  if (!folderForm.name.trim()) {
    ElMessage.warning('请输入目录名称')
    return
  }
  saving.value = true
  try {
    await http.post('/files/folders', { name: folderForm.name.trim() })
    ElMessage.success('文件夹已创建')
    folderForm.name = ''
    folderDialog.value = false
    await loadFolders()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '创建文件夹失败'))
  } finally {
    saving.value = false
  }
}

function onFilePick(e: Event) {
  pickedFile.value = (e.target as HTMLInputElement).files?.[0] || null
}

async function doUpload() {
  if (!pickedFile.value) return
  const fd = new FormData()
  fd.append('file', pickedFile.value)
  if (uploadFolderId.value) fd.append('folderId', String(uploadFolderId.value))
  fd.append('watermarkEnabled', String(watermarkEnabled.value))
  saving.value = true
  try {
    const res: any = await http.post('/files/upload', fd)
    ElMessage.success(`上传成功（当前版本 v${res.data?.currentVersion}）`)
    pickedFile.value = null
    uploadDialog.value = false
    await Promise.all([loadFiles(), loadRecycle()])
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '上传失败'))
  } finally {
    saving.value = false
  }
}

async function openPreview(row: any) {
  try {
    const res: any = await http.get(`/files/${row.id}/preview-token`)
    previewData.value = res.data
    previewDialog.value = true
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '获取水印预览失败'))
  }
}

async function downloadFile(row: any) {
  const fileId = row?.id ?? row?.fileId
  if (!fileId) return
  try {
    await downloadWithAuth(`/api/v1/files/${fileId}/download`, row.fileName)
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '下载失败'))
  }
}

async function deleteFile(row: any) {
  try {
    await ElMessageBox.confirm(`确认将「${row.fileName}」移入回收站？`, '删除确认', { type: 'warning' })
  } catch {
    return
  }
  try {
    await http.post(`/files/${row.id}/delete`)
    ElMessage.success('文件已移入回收站')
    await Promise.all([loadFiles(), loadRecycle()])
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '删除失败'))
  }
}

async function restoreFile(row: any) {
  try {
    await http.post(`/files/${row.id}/restore`)
    ElMessage.success('文件已还原')
    await Promise.all([loadFiles(), loadRecycle()])
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '还原失败'))
  }
}

async function openVersions(row: any) {
  versionsTarget.value = row
  try {
    const res: any = await http.get(`/files/${row.id}/versions`)
    versions.value = res.data || []
    versionsDialog.value = true
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '加载版本历史失败'))
  }
}

async function downloadVersion(row: any) {
  if (!versionsTarget.value) return
  try {
    await downloadWithAuth(
      `/api/v1/files/${versionsTarget.value.id}/versions/${row.versionNo}/download`,
      versionsTarget.value.fileName
    )
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '下载历史版本失败'))
  }
}

async function restoreVersion(row: any) {
  if (!versionsTarget.value) return
  try {
    await ElMessageBox.confirm(`确认将 v${row.versionNo} 内容回滚并生成新版本？`, '版本回滚确认', { type: 'warning' })
  } catch {
    return
  }
  try {
    const res: any = await http.post(`/files/${versionsTarget.value.id}/versions/${row.versionNo}/restore`)
    ElMessage.success(`已回滚并生成新版本 v${res.data?.currentVersion}`)
    versionsDialog.value = false
    await Promise.all([loadFiles(), loadRecycle()])
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '版本回滚失败'))
  }
}

onMounted(loadAll)
</script>
