<template>
  <div style="min-height: 100vh; background: #f7f8fa; padding-bottom: 64px">
    <van-nav-bar title="LabManager 移动工作台（内网 H5）">
      <template #right v-if="isLoggedIn">
        <van-button size="mini" plain type="danger" @click="doLogout">退出</van-button>
      </template>
    </van-nav-bar>

    <!-- 423 离线 License 只读降级横幅 -->
    <van-notice-bar
      v-if="licenseReadOnly"
      left-icon="warning-o"
      color="#b91c1c"
      background="#fef2f2"
      :text="`只读保护模式：${licenseReason || '离线授权已过期或待激活，仅开放查询与导出'}`"
    />

    <!-- 未登录态：H5 登录面板 -->
    <div v-if="!isLoggedIn" style="padding: 20px 12px">
      <van-cell-group inset title="课题组成员登录">
        <van-field v-model="loginForm.username" label="账号" placeholder="工号 / 学号" />
        <van-field v-model="loginForm.password" type="password" label="密码" placeholder="请输入密码" />
        <div style="padding: 12px">
          <van-button type="primary" block :loading="loggingIn" @click="doLogin">登录</van-button>
        </div>
      </van-cell-group>
    </div>

    <!-- 已登录态：课题组切换栏 + 三大高频场景 -->
    <template v-else>
      <div v-if="groups.length > 0" style="padding: 8px 12px 0">
        <van-cell-group inset>
          <van-cell title="当前课题组">
            <template #value>
              <select
                v-model="currentGroupId"
                @change="onGroupChange"
                style="border: 1px solid #e2e8f0; border-radius: 4px; padding: 2px 6px"
              >
                <option v-for="g in groups" :key="g.groupId" :value="g.groupId">
                  {{ g.groupName }} ({{ g.roleName || g.roleCode }})
                </option>
              </select>
            </template>
          </van-cell>
        </van-cell-group>
      </div>

      <!-- Tab 0: 管理角色显示待办审批；普通成员显示我的申请进度 -->
      <div v-if="activeTab === 0" style="padding: 12px">
        <van-cell-group v-if="isApprover" inset title="我的待办审批">
          <van-empty v-if="pendingApprovals.length === 0" description="暂无待审批事项" />
          <van-cell
            v-for="item in pendingApprovals"
            :key="item.taskId"
            :title="`${item.bizType} · ${item.applicantName} (¥${item.amount ?? '-'})`"
            :label="item.createdAt"
          >
            <template #right-icon>
              <div style="display: flex; gap: 6px">
                <van-button size="mini" type="success" :disabled="licenseReadOnly" @click="handleApproval(item.taskId, true)">通过</van-button>
                <van-button size="mini" type="danger" :disabled="licenseReadOnly" @click="handleApproval(item.taskId, false)">驳回</van-button>
              </div>
            </template>
          </van-cell>
        </van-cell-group>

        <van-cell-group v-else inset title="我的申请进度">
          <van-empty v-if="mySubmissions.length === 0" description="暂无进行中的申请" />
          <van-cell
            v-for="(item, idx) in mySubmissions"
            :key="`${item.bizType}-${item.refId}-${idx}`"
            :title="`${bizLabel(item.bizType)} #${item.refId} · ¥${item.amount ?? '-'}`"
            :label="`当前状态：${item.status}`"
          />
        </van-cell-group>
      </div>

      <!-- Tab 1: 拍照/上传数电票快捷报销 -->
      <div v-if="activeTab === 1" style="padding: 12px">
        <van-cell-group inset title="原生拍照 / 数电票直读报销">
          <div style="padding: 12px">
            <input type="file" accept="image/*,.pdf,.ofd" capture="environment" @change="onCaptureVoucher" />
          </div>
          <van-cell title="预算科目">
            <template #value>
              <select
                v-model="voucher.budgetItemId"
                style="border: 1px solid #e2e8f0; border-radius: 4px; padding: 4px 6px; max-width: 190px"
              >
                <option :value="0" disabled>请选择预算科目</option>
                <option v-for="b in budgetItems" :key="b.id" :value="b.id">
                  {{ b.fundName }} - {{ b.category }}
                </option>
              </select>
            </template>
          </van-cell>
          <van-cell title="关联采购单">
            <template #value>
              <select
                v-model="voucher.purchaseId"
                style="border: 1px solid #e2e8f0; border-radius: 4px; padding: 4px 6px; max-width: 190px"
              >
                <option :value="0">不关联</option>
                <option v-for="p in linkablePurchases" :key="p.id" :value="p.id">
                  #{{ p.id }} {{ p.supplierName || p.purchaseType }} (¥{{ p.estimatedAmount }})
                </option>
              </select>
            </template>
          </van-cell>
          <van-field v-model="voucher.invoiceNo" label="发票号" placeholder="自动识别或手填" />
          <van-field v-model="voucher.invoiceDate" type="date" label="开票日期" />
          <van-field v-model="voucher.sellerName" label="销方" placeholder="自动识别或手填" />
          <van-field v-model="voucher.amount" type="number" label="金额(¥)" placeholder="0.00" />
          <div style="padding: 12px">
            <van-button
              type="primary"
              block
              :disabled="licenseReadOnly || voucher.duplicateWarning"
              @click="submitVoucherReimbursement"
            >
              提交报销单
            </van-button>
          </div>
        </van-cell-group>
        <div style="padding: 12px">
          <van-notice-bar
            v-if="voucher.duplicateWarning"
            color="#ee0a24"
            background="#fff0f0"
            text="警告：该发票号已存在，系统将阻断重复报销！"
          />
        </div>
      </div>

      <!-- Tab 2: 扫码/快捷领用试剂 -->
      <div v-if="activeTab === 2" style="padding: 12px">
        <van-cell-group inset title="试剂瓶二维码即时领用（管控试剂强制审批）">
          <van-field
            v-model="claim.batchCode"
            label="批次二维码"
            placeholder="输入或扫码 LM-B{物料ID}-..."
            @update:model-value="onBatchCodeInput"
          >
            <template #button>
              <van-button size="small" type="primary" plain @click="scanBatchQr">扫码</van-button>
            </template>
          </van-field>
          <van-field v-model="claim.materialId" type="digit" label="物料 ID" placeholder="扫码自动填入或手动输入 ID" />
          <van-field v-model="claim.quantity" type="number" label="领用量" placeholder="基准单位（mL/g/支）" />
          <div style="padding: 12px">
            <van-button type="primary" block :disabled="licenseReadOnly" @click="submitDirectClaim">
              确认即时领用（FEFO 强阻断）
            </van-button>
          </div>
        </van-cell-group>
        <div style="padding: 12px">
          <van-notice-bar
            v-if="lastClaimWarning"
            color="#b45309"
            background="#fffbeb"
            :text="lastClaimWarning"
          />
        </div>
      </div>

      <van-tabbar v-model="activeTab">
        <van-tabbar-item icon="todo-list-o">{{ isApprover ? '待办审批' : '我的申请' }}</van-tabbar-item>
        <van-tabbar-item icon="photograph">拍照报销</van-tabbar-item>
        <van-tabbar-item icon="scan">扫码领用</van-tabbar-item>
      </van-tabbar>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { showFailToast, showSuccessToast, showToast } from 'vant'
import type { GroupMembership } from '@labmanager/types'
import { http, setH5AuthClearedListener, setH5LicenseReadOnlyListener } from './api/http'

const isLoggedIn = ref(Boolean(localStorage.getItem('lm_access_token')))
const loggingIn = ref(false)
const licenseReadOnly = ref(false)
const licenseReason = ref('')
const activeTab = ref(0)
const groups = ref<GroupMembership[]>([])
const currentGroupId = ref<number>(Number(localStorage.getItem('lm_current_group_id') || 0))
const pendingApprovals = ref<any[]>([])
const mySubmissions = ref<any[]>([])
const budgetItems = ref<any[]>([])
const purchases = ref<any[]>([])
const lastClaimWarning = ref('')

const loginForm = reactive({ username: '', password: '' })
const voucher = reactive({
  budgetItemId: 0,
  purchaseId: 0,
  invoiceNo: '',
  invoiceDate: '',
  sellerName: '',
  amount: '',
  sourceChannel: 'EINVOICE',
  duplicateWarning: false
})
const claim = reactive({ batchCode: '', materialId: '', quantity: '' })

function onBatchCodeInput(val: string) {
  const m = /LM-B(\d+)-/i.exec((val || '').trim())
  if (m && m[1]) {
    claim.materialId = m[1]
  }
}

async function scanBatchQr() {
  const Detector = (window as any).BarcodeDetector
  if (!Detector) {
    showToast('当前浏览器不支持原生扫码，请直接粘贴或输入批次号 LM-B{ID}-...')
    return
  }
  const input = document.createElement('input')
  input.type = 'file'
  input.accept = 'image/*'
  input.setAttribute('capture', 'environment')
  input.onchange = async () => {
    const file = input.files?.[0]
    if (!file) return
    try {
      const bitmap = await createImageBitmap(file)
      const detector = new Detector({ formats: ['qr_code'] })
      const codes = await detector.detect(bitmap)
      if (codes.length > 0 && codes[0].rawValue) {
        claim.batchCode = String(codes[0].rawValue)
        onBatchCodeInput(claim.batchCode)
        showSuccessToast('二维码识别成功')
      } else {
        showFailToast('未检测到有效二维码，请重试或手动输入')
      }
    } catch {
      showFailToast('二维码解析失败，请手动输入批次号或物料 ID')
    }
  }
  input.click()
}
let claimIdemKey = ''

const currentRole = computed(() => {
  const g = groups.value.find((x) => x.groupId === currentGroupId.value)
  return g?.roleCode || ''
})
const isApprover = computed(() => ['PI', 'GROUP_ADMIN', 'FINANCE_ADMIN'].includes(currentRole.value))
const linkablePurchases = computed(() =>
  purchases.value.filter((p) => ['APPROVED', 'ORDERED', 'ARRIVED', 'ACCEPTED'].includes(p.status))
)

function bizLabel(bizType: string): string {
  return { REIMBURSEMENT: '报销单', PURCHASE: '采购单', LEAVE: '请假单' }[bizType] || bizType
}

function refreshClaimKey() {
  claimIdemKey = (globalThis.crypto?.randomUUID?.() || `h5-claim-${Date.now()}-${Math.random().toString(36).slice(2)}`).slice(0, 64)
}
refreshClaimKey()

setH5LicenseReadOnlyListener((reason) => {
  licenseReadOnly.value = true
  licenseReason.value = reason
})

setH5AuthClearedListener(() => {
  isLoggedIn.value = false
  groups.value = []
  pendingApprovals.value = []
  mySubmissions.value = []
  budgetItems.value = []
  purchases.value = []
})

async function refreshLicense() {
  try {
    const res: any = await http.get('/admin/license/status')
    const d = res.data || {}
    licenseReadOnly.value = Boolean(d.readOnly ?? d.read_only)
    licenseReason.value = d.reason || ''
  } catch {
    // ignore
  }
}

async function loadDashboard() {
  try {
    const grpRes: any = await http.get('/auth/groups')
    groups.value = grpRes.data || []
    if (groups.value.length > 0 && !groups.value.some((g) => g.groupId === currentGroupId.value)) {
      currentGroupId.value = groups.value[0].groupId
      localStorage.setItem('lm_current_group_id', String(currentGroupId.value))
    }
    if (groups.value.length === 0) {
      pendingApprovals.value = []
      mySubmissions.value = []
      budgetItems.value = []
      purchases.value = []
      await refreshLicense()
      return
    }
    const [sumRes, biRes, pRes]: any = await Promise.all([
      http.get('/dashboard/summary'),
      http.get('/budget-items'),
      http.get('/purchases')
    ])
    pendingApprovals.value = sumRes.data?.pendingApprovals || []
    mySubmissions.value = sumRes.data?.mySubmissions || []
    budgetItems.value = biRes.data || []
    purchases.value = pRes.data || []
    if (budgetItems.value.length > 0 && !budgetItems.value.some((b) => b.id === voucher.budgetItemId)) {
      voucher.budgetItemId = budgetItems.value[0].id
    }
    await refreshLicense()
  } catch (err: any) {
    showFailToast(err?.response?.data?.message || '工作台数据加载失败，请检查网络或权限')
  }
}

onMounted(() => {
  if (isLoggedIn.value) {
    loadDashboard()
  }
})

async function doLogin() {
  if (!loginForm.username || !loginForm.password) {
    showFailToast('请输入账号和密码')
    return
  }
  loggingIn.value = true
  try {
    const res: any = await http.post('/auth/login', loginForm)
    const data = res.data
    localStorage.setItem('lm_access_token', data.accessToken)
    localStorage.setItem('lm_refresh_token', data.refreshToken)
    groups.value = data.groups || []
    if (groups.value.length > 0) {
      currentGroupId.value = groups.value[0].groupId
      localStorage.setItem('lm_current_group_id', String(currentGroupId.value))
    }
    isLoggedIn.value = true
    if (data.user?.isSuperAdmin) {
      showToast('超级管理员不参与课题组业务，请使用 PC 端进行实例与授权管理')
    } else {
      showSuccessToast('登录成功')
    }
    await loadDashboard()
  } catch (err: any) {
    showFailToast(err?.response?.data?.message || '登录失败')
  } finally {
    loggingIn.value = false
  }
}

async function doLogout() {
  try {
    const refreshToken = localStorage.getItem('lm_refresh_token')
    await http.post('/auth/logout', { refreshToken })
  } catch {
    // 即使登出接口异常也清理本地状态
  } finally {
    for (const k of [
      'lm_access_token',
      'lm_refresh_token',
      'lm_user_id',
      'lm_real_name',
      'lm_super_admin',
      'lm_role_code',
      'lm_current_group_id'
    ]) {
      localStorage.removeItem(k)
    }
    isLoggedIn.value = false
    groups.value = []
    pendingApprovals.value = []
    mySubmissions.value = []
    budgetItems.value = []
    purchases.value = []
    licenseReadOnly.value = false
    licenseReason.value = ''
  }
}

function onGroupChange() {
  localStorage.setItem('lm_current_group_id', String(currentGroupId.value))
  voucher.budgetItemId = 0
  voucher.purchaseId = 0
  voucher.invoiceNo = ''
  voucher.invoiceDate = ''
  voucher.sellerName = ''
  voucher.amount = ''
  voucher.duplicateWarning = false
  lastClaimWarning.value = ''
  loadDashboard()
}

async function handleApproval(taskId: string | number, approve: boolean) {
  try {
    const res: any = await http.post(`/approvals/tasks/${taskId}/${approve ? 'approve' : 'reject'}`, {
      reason: approve ? '同意' : '驳回'
    })
    if (res.data?.approvalPendingNextStep) {
      showToast('当前节点已通过，等待下一级审批')
    } else {
      showSuccessToast(approve ? '已通过' : '已驳回')
    }
    await loadDashboard()
  } catch (err: any) {
    showFailToast(err?.response?.data?.message || '审批失败')
  }
}

async function onCaptureVoucher(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0]
  if (!file) return
  try {
    const fd = new FormData()
    fd.append('file', file)
    const res: any = await http.post('/reimbursements/parse-voucher', fd)
    const d = res.data || {}
    voucher.invoiceNo = d.invoiceNo || ''
    voucher.invoiceDate = d.date || ''
    voucher.sellerName = d.sellerName || ''
    voucher.amount = d.amount ? String(d.amount) : ''
    voucher.sourceChannel = d.channel || 'EINVOICE'
    voucher.duplicateWarning = Boolean(d.duplicateWarning)
    if (d.invoiceNo || d.amount) {
      showSuccessToast('凭证解析完成，请核对')
    } else {
      showToast('未识别到发票字段，请手动填写')
    }
  } catch {
    showFailToast('解析失败，请手动核对')
  }
}

async function submitVoucherReimbursement() {
  if (!voucher.budgetItemId || !voucher.invoiceNo || !voucher.amount) {
    showFailToast('请选择预算科目并填写发票号与金额')
    return
  }
  try {
    await http.post('/reimbursements', {
      budgetItemId: Number(voucher.budgetItemId),
      purchaseId: voucher.purchaseId ? Number(voucher.purchaseId) : undefined,
      invoiceNo: voucher.invoiceNo.trim(),
      invoiceDate: voucher.invoiceDate || undefined,
      sellerName: voucher.sellerName.trim() || undefined,
      sourceChannel: voucher.sourceChannel,
      amount: Number(voucher.amount)
    })
    showSuccessToast('报销单已提交')
    voucher.invoiceNo = ''
    voucher.invoiceDate = ''
    voucher.sellerName = ''
    voucher.amount = ''
    voucher.purchaseId = 0
    voucher.duplicateWarning = false
    await loadDashboard()
  } catch (err: any) {
    showFailToast(err?.response?.data?.message || '报销提交失败')
  }
}

async function submitDirectClaim() {
  if (!claim.materialId || !claim.quantity) {
    showFailToast('请填写物料 ID 与领用量')
    return
  }
  lastClaimWarning.value = ''
  try {
    const res: any = await http.post(
      '/stock-usages/claim',
      {
        materialId: Number(claim.materialId),
        quantity: Number(claim.quantity)
      },
      { headers: { 'Idempotency-Key': claimIdemKey } }
    )
    const d = res.data || {}
    if (d.status === 'PENDING_RECONCILE') {
      lastClaimWarning.value = d.tip || '账面余量不足，差额已记为待核对，请联系库管员盘点'
      showToast({ message: lastClaimWarning.value, duration: 4000 })
    } else {
      showSuccessToast('领用扣减成功')
      claim.quantity = ''
    }
    refreshClaimKey()
  } catch (err: any) {
    showFailToast(err?.response?.data?.message || '库存不足或领用失败')
    refreshClaimKey()
  }
}
</script>
