<template>
  <div>
    <el-row :gutter="16" style="margin-bottom: 16px">
      <el-col :span="6">
        <el-card shadow="hover">
          <div style="color: #64748b; font-size: 13px">我的待办审批</div>
          <div style="font-size: 28px; font-weight: 700; margin-top: 8px">{{ summary.pendingApprovals.length }}</div>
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

    <el-row :gutter="16">
      <el-col :span="12">
        <el-card header="待办审批列表">
          <el-table :data="summary.pendingApprovals" size="small" empty-text="暂无待办审批">
            <el-table-column prop="bizType" label="业务类型" width="120" />
            <el-table-column prop="applicantName" label="发起人" width="100" />
            <el-table-column prop="createdAt" label="提交时间" />
          </el-table>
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
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive } from 'vue'
import { http } from '../api/http'

const summary = reactive({
  pendingApprovals: [] as any[],
  budgetAlerts: [] as any[],
  lowStockAlerts: [] as any[],
  expiringBatches: [] as any[],
  pendingReconcileCount: 0,
  recentReports: [] as any[]
})

onMounted(async () => {
  const res: any = await http.get('/dashboard/summary')
  Object.assign(summary, res.data || {})
})
</script>
