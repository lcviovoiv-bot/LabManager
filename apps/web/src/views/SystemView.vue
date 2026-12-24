<template>
  <div>
    <el-card>
      <el-tabs v-model="activeTab">
        <el-tab-pane label="审批流配置" name="flows">
          <div style="margin-bottom: 12px; display: flex; justify-content: space-between; align-items: center">
            <span style="color: #64748b; font-size: 13px">
              支持多级节点、按金额条件（minAmount）、跳过申请人本人（skipSelf）与指定审批人（approverIds）。配置仅对后续新提交的审批单生效。
            </span>
            <el-button v-if="session.canConfigureFlow" type="primary" size="small" :disabled="session.licenseReadOnly" @click="openFlowEdit()">
              配置审批流
            </el-button>
          </div>
          <el-table :data="flows" size="small">
            <el-table-column prop="bizType" label="业务类型" width="140" />
            <el-table-column prop="flowName" label="流程名称" width="200" />
            <el-table-column label="是否默认" width="90">
              <template #default="{ row }">
                <el-tag :type="row.isDefault ? 'info' : 'success'" size="small">{{ row.isDefault ? '默认' : '自定义' }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="节点明细" min-width="320">
              <template #default="{ row }">
                <div v-for="n in row.nodes" :key="n.stepOrder" style="font-size: 12px; line-height: 1.7">
                  第 {{ n.stepOrder }} 级：
                  <el-tag v-for="r in n.roleCodes || []" :key="r" size="small" style="margin-right: 4px">{{ r }}</el-tag>
                  <span v-if="n.approverIds && n.approverIds.length">指定用户：{{ n.approverIds.join(', ') }}</span>
                  <span v-if="Number(n.minAmount) > 0">（≥ ¥{{ n.minAmount }} 才触发）</span>
                  <span v-if="n.skipSelf !== false">（自动跳过申请人）</span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="100">
              <template #default="{ row }">
                <el-button v-if="session.canConfigureFlow" type="primary" link size="small" :disabled="session.licenseReadOnly" @click="openFlowEdit(row)">
                  编辑
                </el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>

        <el-tab-pane label="请假申请与审批" name="leaves">
          <div style="margin-bottom: 12px; display: flex; justify-content: space-between; align-items: center">
            <span style="color: #64748b; font-size: 13px">成员提交请假后进入审批流，管理角色（PI / GROUP_ADMIN）可审批，严禁自审。</span>
            <el-button type="primary" size="small" :disabled="session.licenseReadOnly" @click="leaveDialog = true">发起请假</el-button>
          </div>
          <el-table :data="leaves" size="small" empty-text="暂无请假记录">
            <el-table-column prop="applicantName" label="申请人" width="100" />
            <el-table-column prop="leaveType" label="类型" width="100" />
            <el-table-column prop="startTime" label="开始时间" width="180" />
            <el-table-column prop="endTime" label="结束时间" width="180" />
            <el-table-column prop="reason" label="事由" min-width="180" />
            <el-table-column prop="status" label="状态" width="100">
              <template #default="{ row }">
                <el-tag :type="row.status === 'APPROVED' ? 'success' : row.status === 'REJECTED' ? 'danger' : 'warning'" size="small">
                  {{ row.status }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="150">
              <template #default="{ row }">
                <template v-if="row.status === 'PENDING' && session.canManageMember && row.applicantId !== session.userId">
                  <el-button type="success" link size="small" :disabled="session.licenseReadOnly" @click="reviewLeave(row.id, true)">批准</el-button>
                  <el-button type="danger" link size="small" :disabled="session.licenseReadOnly" @click="reviewLeave(row.id, false)">驳回</el-button>
                </template>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>

        <el-tab-pane label="审计日志" name="audit">
          <div v-if="!session.canViewAudit" style="color: #64748b; padding: 12px 0">仅 PI（导师）可查看课题组审计日志。</div>
          <template v-else>
            <div style="margin-bottom: 12px; display: flex; gap: 8px; align-items: center">
              <el-input v-model="auditAction" placeholder="按动作筛选，如 PURCHASE_APPROVE" style="width: 260px" size="small" />
              <el-button size="small" @click="loadAudit">查询</el-button>
            </div>
            <el-table :data="auditLogs" size="small" empty-text="暂无审计日志">
              <el-table-column prop="id" label="ID" width="70" />
              <el-table-column prop="action" label="动作" width="180" />
              <el-table-column prop="resourceType" label="资源类型" width="140" />
              <el-table-column prop="resourceId" label="资源ID" width="100" />
              <el-table-column prop="operatorId" label="操作人ID" width="90" />
              <el-table-column prop="detail" label="详情" min-width="300" show-overflow-tooltip />
              <el-table-column prop="createdAt" label="时间" width="170" />
            </el-table>
          </template>
        </el-tab-pane>
      </el-tabs>
    </el-card>

    <el-dialog v-model="flowDialog" title="配置审批流" width="560px">
      <el-form :model="flowForm" label-width="96px">
        <el-form-item label="业务类型">
          <el-select v-model="flowForm.bizType" :disabled="flowEditing" style="width: 100%">
            <el-option v-for="bt in bizTypes" :key="bt" :label="bt" :value="bt" />
          </el-select>
        </el-form-item>
        <el-form-item label="流程名称"><el-input v-model="flowForm.flowName" /></el-form-item>
        <el-form-item label="节点 JSON">
          <el-input v-model="flowForm.nodesText" type="textarea" :rows="9" />
          <div style="color: #64748b; font-size: 12px; margin-top: 4px">
            示例：[{"roleCodes":["GROUP_ADMIN"],"skipSelf":true},{"roleCodes":["PI"],"minAmount":5000,"skipSelf":true}]
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="flowDialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitFlow">保存配置</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="leaveDialog" title="发起请假申请" width="480px">
      <el-form :model="leaveForm" label-width="96px">
        <el-form-item label="请假类型">
          <el-select v-model="leaveForm.leaveType" style="width: 100%">
            <el-option label="事假 (PERSONAL)" value="PERSONAL" />
            <el-option label="病假 (SICK)" value="SICK" />
            <el-option label="出差 (BUSINESS)" value="BUSINESS" />
          </el-select>
        </el-form-item>
        <el-form-item label="开始时间">
          <el-input v-model="leaveForm.startTime" type="datetime-local" />
        </el-form-item>
        <el-form-item label="结束时间">
          <el-input v-model="leaveForm.endTime" type="datetime-local" />
        </el-form-item>
        <el-form-item label="请假事由">
          <el-input v-model="leaveForm.reason" type="textarea" :rows="3" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="leaveDialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitLeave">提交申请</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { getErrorMessage, http } from '../api/http'
import { useSessionStore } from '../stores/session'

const session = useSessionStore()
const activeTab = ref('flows')
const saving = ref(false)
const bizTypes = ['PURCHASE', 'REIMBURSEMENT', 'LEAVE', 'RESERVATION', 'HANDOVER']

const flows = ref<any[]>([])
const flowDialog = ref(false)
const flowEditing = ref(false)
const flowForm = reactive({ bizType: 'PURCHASE', flowName: '', nodesText: '[]' })

const leaves = ref<any[]>([])
const leaveDialog = ref(false)
const leaveForm = reactive({ leaveType: 'PERSONAL', startTime: '', endTime: '', reason: '' })

const auditLogs = ref<any[]>([])
const auditAction = ref('')

async function loadFlows() {
  try {
    const res: any = await http.get('/approval-flows')
    flows.value = res.data || []
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '加载审批流失败'))
  }
}

async function loadLeaves() {
  try {
    const res: any = await http.get('/leave-requests')
    leaves.value = res.data || []
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '加载请假记录失败'))
  }
}

async function loadAudit() {
  if (!session.canViewAudit) return
  try {
    const res: any = await http.get('/audit-logs', {
      params: { limit: 200, action: auditAction.value.trim() || undefined }
    })
    auditLogs.value = res.data || []
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '加载审计日志失败'))
  }
}

function openFlowEdit(row?: any) {
  if (row) {
    flowEditing.value = true
    flowForm.bizType = row.bizType
    flowForm.flowName = row.flowName
    flowForm.nodesText = JSON.stringify(row.nodes || [], null, 2)
  } else {
    flowEditing.value = false
    flowForm.bizType = 'PURCHASE'
    flowForm.flowName = '采购审批流'
    flowForm.nodesText = JSON.stringify(
      [
        { roleCodes: ['GROUP_ADMIN'], skipSelf: true },
        { roleCodes: ['PI'], skipSelf: true }
      ],
      null,
      2
    )
  }
  flowDialog.value = true
}

async function submitFlow() {
  let nodes: any
  try {
    nodes = JSON.parse(flowForm.nodesText)
  } catch {
    ElMessage.error('节点 JSON 格式错误，请检查后重试')
    return
  }
  if (!Array.isArray(nodes) || nodes.length === 0) {
    ElMessage.warning('节点 JSON 必须是非空数组')
    return
  }
  saving.value = true
  try {
    await http.put(`/approval-flows/${flowForm.bizType}`, { flowName: flowForm.flowName, nodes })
    ElMessage.success('审批流已保存，仅对后续新提交的审批单生效')
    flowDialog.value = false
    await loadFlows()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '保存审批流失败'))
  } finally {
    saving.value = false
  }
}

async function submitLeave() {
  if (!leaveForm.startTime || !leaveForm.endTime || !leaveForm.reason.trim()) {
    ElMessage.warning('请填写完整的请假时间与事由')
    return
  }
  const start = new Date(leaveForm.startTime)
  const end = new Date(leaveForm.endTime)
  if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime()) || end <= start) {
    ElMessage.warning('结束时间必须晚于开始时间')
    return
  }
  saving.value = true
  try {
    await http.post('/leave-requests', {
      leaveType: leaveForm.leaveType,
      startTime: start.toISOString(),
      endTime: end.toISOString(),
      reason: leaveForm.reason.trim()
    })
    ElMessage.success('请假申请已提交')
    leaveDialog.value = false
    leaveForm.reason = ''
    await loadLeaves()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '提交请假申请失败'))
  } finally {
    saving.value = false
  }
}

async function reviewLeave(id: number, approve: boolean) {
  try {
    await http.post(`/leave-requests/${id}/${approve ? 'approve' : 'reject'}`, {
      reason: approve ? '同意' : '请假事由不充分'
    })
    ElMessage.success(approve ? '请假已批准' : '请假已驳回')
    await loadLeaves()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '审批失败'))
  }
}

onMounted(async () => {
  await Promise.all([loadFlows(), loadLeaves(), loadAudit()])
})
</script>
