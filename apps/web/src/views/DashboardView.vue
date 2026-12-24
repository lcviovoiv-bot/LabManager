<template>
  <div>
    <el-row :gutter="16" style="margin-bottom: 16px">
      <el-col :span="6">
        <el-card shadow="hover">
          <div style="color: #64748b; font-size: 13px">{{ session.isApprover ? '我的待办审批' : '我的申请进度' }}</div>
          <div style="font-size: 28px; font-weight: 700; margin-top: 8px">
            {{ session.isApprover ? summary.pendingApprovals.length : summary.mySubmissions.length }}
          </div>
        </el-card>
      </el-col>
      <el-col :span="6">
        <el-card shadow="hover">
          <div style="color: #64748b; font-size: 13px">经费执行率 ≥80% 预警</div>
          <div style="font-size: 28px; font-weight: 700; color: #e6a23c; margin-top: 8px">{{ summary.budgetAlerts.length }}</div>
        </el-card>
      </el-col>
      <el-col :span="6">
        <el-card shadow="hover">
          <div style="color: #64748b; font-size: 13px">低库存 / 30天临期批次</div>
          <div style="font-size: 28px; font-weight: 700; color: #f56c6c; margin-top: 8px">
            {{ summary.lowStockAlerts.length }} / {{ summary.expiringBatches.length }}
          </div>
        </el-card>
      </el-col>
      <el-col :span="6">
        <el-card shadow="hover">
          <div style="color: #64748b; font-size: 13px">软阻断库存差异待核对</div>
          <div style="font-size: 28px; font-weight: 700; color: #409eff; margin-top: 8px">{{ summary.pendingReconcileCount }}</div>
        </el-card>
      </el-col>
    </el-row>

    <el-row :gutter="16" style="margin-bottom: 16px">
      <el-col :span="12">
        <el-card :header="session.isApprover ? '待办审批列表' : '我的申请进度'">
          <template v-if="session.isApprover">
            <el-table :data="summary.pendingApprovals" size="small" empty-text="暂无待办审批">
              <el-table-column prop="bizType" label="业务类型" width="130" />
              <el-table-column prop="applicantName" label="发起人" width="100" />
              <el-table-column prop="amount" label="金额(¥)" width="100" />
              <el-table-column prop="createdAt" label="提交时间" />
              <el-table-column label="操作" width="130">
                <template #default="{ row }">
                  <el-button
                    type="success"
                    link
                    size="small"
                    :disabled="session.licenseReadOnly"
                    @click="handleApproval(row.taskId, true)"
                  >通过</el-button>
                  <el-button
                    type="danger"
                    link
                    size="small"
                    :disabled="session.licenseReadOnly"
                    @click="handleApproval(row.taskId, false)"
                  >驳回</el-button>
                </template>
              </el-table-column>
            </el-table>
          </template>
          <template v-else>
            <el-table :data="summary.mySubmissions" size="small" empty-text="暂无进行中的申请">
              <el-table-column prop="bizType" label="业务类型" width="130" />
              <el-table-column prop="refId" label="单号" width="80" />
              <el-table-column prop="amount" label="金额(¥)" width="110" />
              <el-table-column prop="status" label="当前状态" />
            </el-table>
          </template>
        </el-card>
      </el-col>
      <el-col :span="12">
        <el-card header="近期课题进展报告">
          <el-table :data="summary.recentReports" size="small" empty-text="暂无进展记录">
            <el-table-column prop="projectName" label="课题" />
            <el-table-column prop="authorName" label="提交人" width="90" />
            <el-table-column prop="period" label="周期" width="100" />
          </el-table>
        </el-card>
      </el-col>
    </el-row>

    <el-row :gutter="16">
      <el-col :span="12">
        <el-card header="低库存物料预警">
          <el-table :data="summary.lowStockAlerts" size="small" empty-text="库存充足">
            <el-table-column prop="name" label="物料" />
            <el-table-column prop="remaining" label="当前余量" width="100" />
            <el-table-column prop="safetyStock" label="安全库存" width="100" />
            <el-table-column prop="baseUnit" label="单位" width="70" />
          </el-table>
        </el-card>
      </el-col>
      <el-col :span="12">
        <el-card header="30 天内临期批次">
          <el-table :data="summary.expiringBatches" size="small" empty-text="暂无临期批次">
            <el-table-column prop="batchCode" label="批次号" />
            <el-table-column prop="materialName" label="物料" />
            <el-table-column prop="remainingQty" label="余量" width="90" />
            <el-table-column prop="expireDate" label="有效期" width="110" />
          </el-table>
        </el-card>
      </el-col>
    </el-row>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive } from 'vue'
import { ElMessage } from 'element-plus'
import { getErrorMessage, http } from '../api/http'
import { useSessionStore } from '../stores/session'

const session = useSessionStore()
const summary = reactive({
  pendingApprovals: [] as any[],
  mySubmissions: [] as any[],
  budgetAlerts: [] as any[],
  lowStockAlerts: [] as any[],
  expiringBatches: [] as any[],
  pendingReconcileCount: 0,
  recentReports: [] as any[]
})

async function load() {
  try {
    const res: any = await http.get('/dashboard/summary')
    Object.assign(summary, res.data || {})
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '加载工作台数据失败'))
  }
}

async function handleApproval(taskId: string, approve: boolean) {
  try {
    await http.post(`/approvals/tasks/${taskId}/${approve ? 'approve' : 'reject'}`, {
      reason: approve ? '同意' : '驳回'
    })
    ElMessage.success(approve ? '审批已通过' : '已驳回')
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '审批处理失败'))
  }
}

onMounted(load)
</script>
