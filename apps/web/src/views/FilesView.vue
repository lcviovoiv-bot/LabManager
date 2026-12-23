<template>
  <div>
    <el-card style="margin-bottom: 16px">
      <template #header>
        <div style="display: flex; justify-content: space-between; align-items: center">
          <span>M10 组内共享文件（版本管理 · 动态水印预览 · 鉴权下载）</span>
          <div style="display: flex; gap: 8px">
            <el-button size="small" @click="folderDialog = true">新建文件夹</el-button>
            <el-button type="primary" size="small" @click="uploadDialog = true">上传文件</el-button>
          </div>
        </div>
      </template>

      <div style="margin-bottom: 12px; display: flex; align-items: center; gap: 8px">
        <span style="color: #64748b; font-size: 13px">目录筛选：</span>
        <el-select v-model="selectedFolderId" clearable placeholder="全部文件" style="width: 220px" @change="loadFiles">
          <el-option v-for="f in folders" :key="f.id" :label="f.name" :value="f.id" />
        </el-select>
      </div>

      <el-table :data="files" size="small" empty-text="暂无共享文件">
        <el-table-column prop="fileName" label="文件名" min-width="200" />
        <el-table-column prop="currentVersion" label="当前版本" width="90">
          <template #default="{ row }">v{{ row.currentVersion }}</template>
        </el-table-column>
        <el-table-column prop="sizeBytes" label="大小(Bytes)" width="120" />
        <el-table-column label="水印保护" width="100">
          <template #default="{ row }">
            <el-tag :type="row.watermarkEnabled ? 'warning' : 'info'" size="small">
              {{ row.watermarkEnabled ? '已开启' : '关闭' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="180">
          <template #default="{ row }">
            <el-button type="primary" link size="small" @click="openPreview(row)">水印预览</el-button>
            <el-button type="success" link size="small" @click="downloadFile(row)">下载</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-dialog v-model="folderDialog" title="新建文件夹" width="400px">
      <el-form :model="folderForm" label-width="80px">
        <el-form-item label="目录名称">
          <el-input v-model="folderForm.name" placeholder="如：SOP与实验规程" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="folderDialog = false">取消</el-button>
        <el-button type="primary" @click="createFolder">创建</el-button>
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
        <el-button type="primary" :disabled="!pickedFile" @click="doUpload">开始上传</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { downloadWithAuth, http } from '../api/http'

const folders = ref<any[]>([])
const files = ref<any[]>([])
const selectedFolderId = ref<number | undefined>(undefined)

const folderDialog = ref(false)
const folderForm = reactive({ name: '' })

const uploadDialog = ref(false)
const uploadFolderId = ref<number | undefined>(undefined)
const watermarkEnabled = ref(true)
const pickedFile = ref<File | null>(null)

async function loadFolders() {
  const res: any = await http.get('/files/folders')
  folders.value = res.data || []
}

async function loadFiles() {
  const params = selectedFolderId.value ? { folderId: selectedFolderId.value } : {}
  const res: any = await http.get('/files', { params })
  files.value = res.data || []
}

async function createFolder() {
  if (!folderForm.name.trim()) return
  await http.post('/files/folders', { name: folderForm.name.trim() })
  ElMessage.success('文件夹已创建')
  folderForm.name = ''
  folderDialog.value = false
  await loadFolders()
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
  const res: any = await http.post('/files/upload', fd)
  ElMessage.success(`上传成功（当前版本 v${res.data?.currentVersion}）`)
  pickedFile.value = null
  uploadDialog.value = false
  await loadFiles()
}

async function openPreview(row: any) {
  const res: any = await http.get(`/files/${row.id}/preview-token`)
  const previewUrl = res.data?.previewUrl
  if (previewUrl) {
    window.open(previewUrl, '_blank', 'noopener')
  }
}

async function downloadFile(row: any) {
  await downloadWithAuth(`/api/v1/files/${row.id}/download`, row.fileName)
}

onMounted(async () => {
  await Promise.all([loadFolders(), loadFiles()])
})
</script>
