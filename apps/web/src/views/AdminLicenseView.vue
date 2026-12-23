<template>
  <div>
    <el-card v-if="session.superAdmin" header="M11 离线授权激活（宿主机硬件指纹绑定）" style="margin-bottom: 16px">
      <el-descriptions :column="2" border style="margin-bottom: 16px">
        <el-descriptions-item label="宿主机机器码">{{ machineCode || '未读取' }}</el-descriptions-item>
        <el-descriptions-item label="授权状态">{{ licenseStatus?.status || 'UNLICENSED' }}</el-descriptions-item>
        <el-descriptions-item label="机构名称">{{ licenseStatus?.instanceName || licenseStatus?.institution_name || '-' }}</el-descriptions-item>
        <el-descriptions-item label="有效期至 / 剩余天数">
          {{ licenseStatus?.validUntil || licenseStatus?.expire_at || '-' }}（{{ licenseStatus?.daysRemaining ?? 0 }} 天）
        </el-descriptions-item>
      </el-descriptions>

      <el-form :model="activateForm" label-width="110px">
        <el-form-item label="导入 .lic 文件">
          <input type="file" accept=".lic,.json" @change="onLicFileSelect" />
        </el-form-item>
        <el-form-item label="完整 .lic 或 payload">
          <el-input
            v-model="activateForm.payloadJson"
            type="textarea"
            :rows="4"
            placeholder="可直接粘贴完整 .lic JSON（含 payload 与 signature），或仅粘贴 payload JSON"
          />
        </el-form-item>
        <el-form-item label="RSA 签名">
          <el-input
            v-model="activateForm.signature"
            type="textarea"
            :rows="2"
            placeholder="粘贴 .lic 中的 signature（若上方已粘贴完整 .lic 可留空自动提取）"
          />
        </el-form-item>
        <el-button type="primary" @click="doActivate">导入并激活 License</el-button>
      </el-form>
    </el-card>

    <el-card v-if="!session.superAdmin" header="M12 课题组全量数据归档导出（防数据锁定）">
      <p style="color: #64748b; margin-top: 0">
        支持一键导出本课题组全部课题、进展、三态预算流水、报销与耗材批次 CSV 归档包（ZIP）。即使系统授权到期进入只读模式，本功能仍永久开放。
      </p>
      <el-button type="primary" @click="downloadArchive">下载课题组全量归档 ZIP</el-button>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { downloadWithAuth, http } from '../api/http'
import { useSessionStore } from '../stores/session'

const session = useSessionStore()
const machineCode = ref('')
const licenseStatus = ref<any>(null)
const activateForm = reactive({ payloadJson: '', signature: '' })

onMounted(async () => {
  if (session.superAdmin) {
    const [mcRes, stRes]: any = await Promise.all([
      http.get('/admin/license/fingerprint'),
      http.get('/admin/license/status')
    ])
    machineCode.value = JSON.stringify(mcRes.data || {})
    licenseStatus.value = stRes.data
  }
})

async function onLicFileSelect(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0]
  if (!file) return
  try {
    const text = await file.text()
    const parsed = JSON.parse(text)
    if (parsed && typeof parsed === 'object' && parsed.payload && parsed.signature) {
      activateForm.payloadJson = JSON.stringify(parsed.payload, null, 2)
      activateForm.signature = String(parsed.signature)
      ElMessage.success('已自动解析 .lic 文件')
    } else {
      activateForm.payloadJson = text
      ElMessage.warning('未检测到 signature 字段，请核对 .lic 文件格式')
    }
  } catch {
    ElMessage.error('无法解析该文件，请确认是有效的 JSON/.lic 授权文件')
  }
}

async function doActivate() {
  let parsed: any
  try {
    parsed = JSON.parse(activateForm.payloadJson)
  } catch {
    ElMessage.error('License JSON 格式错误，请检查后重试')
    return
  }

  let body: { payload: any; signature: string }
  if (parsed && typeof parsed === 'object' && parsed.payload && parsed.signature && !activateForm.signature.trim()) {
    body = { payload: parsed.payload, signature: String(parsed.signature) }
  } else {
    if (!activateForm.signature.trim()) {
      ElMessage.warning('请填写 RSA 签名')
      return
    }
    body = { payload: parsed, signature: activateForm.signature.trim() }
  }

  try {
    const res: any = await http.post('/admin/license/upload', body)
    licenseStatus.value = res.data
    ElMessage.success('离线授权激活成功')
  } catch (err: any) {
    ElMessage.error(err?.response?.data?.message || '离线授权激活失败')
  }
}

async function downloadArchive() {
  await downloadWithAuth('/api/v1/group/export-archive', 'group-archive.zip')
}
</script>
