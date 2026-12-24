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
        <el-descriptions-item label="授权课题组/用户上限">
          {{ licenseStatus?.maxGroups ?? licenseStatus?.max_groups ?? '不限' }} / {{ licenseStatus?.maxUsers ?? licenseStatus?.max_users ?? '不限' }}
        </el-descriptions-item>
        <el-descriptions-item label="只读保护">
          {{ licenseStatus?.readOnly ?? licenseStatus?.read_only ? '是' : '否' }}
        </el-descriptions-item>
      </el-descriptions>

      <el-alert
        v-if="licenseStatus?.status === 'NOT_YET_VALID'"
        type="info"
        :closable="false"
        title="当前 License 尚未到达生效日期（validFrom），系统暂处于只读保护模式"
        style="margin-bottom: 12px"
      />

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
        <el-button type="primary" :loading="saving" @click="doActivate">导入并激活 License</el-button>
      </el-form>
    </el-card>

    <el-card v-if="!session.superAdmin" header="M12 课题组全量数据归档导出（防数据锁定）">
      <p style="color: #64748b; margin-top: 0">
        支持一键导出本课题组全部课题、进展、实验数据正文、三态预算流水、报销、采购比价、耗材批次/领用、仪器预约、公告、交接单、审计日志 CSV 与文件原件，并附带 SHA256 清单
        manifest.json（ZIP）。即使系统授权到期进入只读模式，本功能仍永久开放（仅 PI / GROUP_ADMIN 可导出）。
      </p>
      <el-button v-if="session.canExportArchive" type="primary" :loading="downloading" @click="downloadArchive">
        下载课题组全量归档 ZIP
      </el-button>
      <el-alert
        v-else
        type="info"
        :closable="false"
        title="仅 PI（导师）与 GROUP_ADMIN（课题组管理员）可导出全量归档包"
      />
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { downloadWithAuth, getErrorMessage, http } from '../api/http'
import { useSessionStore } from '../stores/session'

const session = useSessionStore()
const saving = ref(false)
const downloading = ref(false)
const machineCode = ref('')
const licenseStatus = ref<any>(null)
const activateForm = reactive({ payloadJson: '', signature: '' })

async function loadStatus() {
  try {
    if (session.superAdmin) {
      const [mcRes, stRes]: any = await Promise.all([
        http.get('/admin/license/fingerprint'),
        http.get('/admin/license/status')
      ])
      machineCode.value = JSON.stringify(mcRes.data || {})
      licenseStatus.value = stRes.data
    } else {
      const stRes: any = await http.get('/admin/license/status')
      licenseStatus.value = stRes.data
    }
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '读取授权状态失败'))
  }
}

onMounted(loadStatus)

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

  saving.value = true
  try {
    const res: any = await http.post('/admin/license/upload', body)
    licenseStatus.value = res.data
    await session.refreshLicenseStatus()
    ElMessage.success('离线授权激活成功')
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '离线授权激活失败'))
  } finally {
    saving.value = false
  }
}

async function downloadArchive() {
  downloading.value = true
  try {
    await downloadWithAuth('/api/v1/group/export-archive', 'group-archive.zip')
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '导出归档包失败'))
  } finally {
    downloading.value = false
  }
}
</script>
