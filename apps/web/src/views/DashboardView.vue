<template>
  <div class="lm-page lm-dash">
    <section v-if="session.groups.length > 1 && !session.superAdmin" class="lm-mobile-group-bar" aria-label="移动端课题组切换">
      <label for="lm-mobile-group-select" class="lm-muted">当前课题组</label>
      <el-select
        id="lm-mobile-group-select"
        :model-value="session.currentGroupId"
        size="small"
        style="flex: 1; min-width: 0"
        @change="(val: number) => session.switchGroup(val)"
      >
        <el-option
          v-for="g in session.groups"
          :key="g.groupId"
          :label="g.groupName"
          :value="g.groupId"
        />
      </el-select>
    </section>

    <section class="lm-dash-toolbar" aria-label="工作台快捷操作">
      <div class="lm-dash-context">
        <span class="lm-dash-group">{{ session.currentGroupName || '课题组科研工作台' }}</span>
        <span class="lm-dash-sep" aria-hidden="true">/</span>
        <span class="lm-muted">{{ roleSummary }}</span>
      </div>
      <div class="lm-dash-actions">
        <nav class="lm-quick-links" aria-label="快捷入口">
          <router-link to="/purchases" class="lm-quick-link">发起采购</router-link>
          <router-link to="/finance" class="lm-quick-link">经费报销</router-link>
          <router-link to="/instruments" class="lm-quick-link">预约仪器</router-link>
          <router-link to="/stock" class="lm-quick-link">耗材领用</router-link>
        </nav>
        <el-button size="small" :loading="loading" @click="load">刷新数据</el-button>
      </div>
    </section>

    <section class="lm-kpi-grid" aria-label="关键运行指标">
      <article class="lm-kpi-card" :class="{ 'is-accent': primaryQueueCount > 0 }">
        <div class="lm-kpi-label">{{ session.isApprover ? '待办审批' : '进行中申请' }}</div>
        <div class="lm-kpi-value lm-num">{{ primaryQueueCount }}</div>
        <div class="lm-kpi-foot">
          {{ session.isApprover ? '不含本人发起的申请' : '采购与报销在途单据' }}
        </div>
      </article>

      <article class="lm-kpi-card" :class="{ 'is-warning': summary.budgetAlerts.length > 0 }">
        <div class="lm-kpi-label">经费执行预警</div>
        <div class="lm-kpi-value lm-num">{{ summary.budgetAlerts.length }}</div>
        <div class="lm-kpi-foot">执行率达到或超过 80% 的科目</div>
      </article>

      <article class="lm-kpi-card" :class="{ 'is-danger': stockAlertTotal > 0 }">
        <div class="lm-kpi-label">库存与临期预警</div>
        <div class="lm-kpi-value lm-num">
          {{ summary.lowStockAlerts.length }}<span class="lm-kpi-slash">/</span>{{ summary.expiringBatches.length }}
        </div>
        <div class="lm-kpi-foot">低库存物料 / 30 天内临期批次</div>
      </article>

      <router-link to="/stock" class="lm-kpi-card lm-kpi-link" :class="{ 'is-info': summary.pendingReconcileCount > 0 }">
        <div class="lm-kpi-label">耗材差异待核对</div>
        <div class="lm-kpi-value lm-num">{{ summary.pendingReconcileCount }}</div>
        <div class="lm-kpi-foot">软阻断扣减产生的待盘点差异</div>
      </router-link>
    </section>

    <div class="lm-dash-grid">
      <div class="lm-dash-col">
        <section class="lm-panel">
          <div class="lm-panel-head lm-panel-border">
            <div>
              <h2 class="lm-panel-title">{{ session.isApprover ? '待办审批队列' : '我的申请进度' }}</h2>
              <p class="lm-panel-sub">
                {{ session.isApprover ? '遵循严禁自审规则，处理后即时联动预算冻结或核销' : '实时跟踪本人提交的采购与报销单据' }}
              </p>
            </div>
            <router-link :to="session.isApprover ? '/system' : '/finance'" class="lm-more-link">
              {{ session.isApprover ? '审批流配置' : '前往经费页' }}
            </router-link>
          </div>
          <div class="lm-panel-body">
            <template v-if="session.isApprover">
              <el-table :data="summary.pendingApprovals" size="small" empty-text="暂无待办审批">
                <el-table-column label="业务类型" width="110">
                  <template #default="{ row }">
                    <span>{{ bizTypeLabel(row.bizType) }}</span>
                  </template>
                </el-table-column>
                <el-table-column prop="applicantName" label="发起人" width="96" />
                <el-table-column label="金额" width="116" align="right">
                  <template #default="{ row }">
                    <span class="lm-num lm-strong">{{ formatCurrency(row.amount) }}</span>
                  </template>
                </el-table-column>
                <el-table-column prop="createdAt" label="提交时间" min-width="156" />
                <el-table-column label="操作" width="124" align="right">
                  <template #default="{ row }">
                    <el-button
                      type="primary"
                      link
                      size="small"
                      :disabled="session.licenseReadOnly"
                      @click="handleApproval(row.taskId, true)"
                    >
                      通过
                    </el-button>
                    <el-button
                      type="danger"
                      link
                      size="small"
                      :disabled="session.licenseReadOnly"
                      @click="handleApproval(row.taskId, false)"
                    >
                      驳回
                    </el-button>
                  </template>
                </el-table-column>
              </el-table>
            </template>
            <template v-else>
              <el-table :data="summary.mySubmissions" size="small" empty-text="暂无进行中的申请">
                <el-table-column label="业务类型" width="116">
                  <template #default="{ row }">
                    <span>{{ bizTypeLabel(row.bizType) }}</span>
                  </template>
                </el-table-column>
                <el-table-column label="单号" width="90">
                  <template #default="{ row }">
                    <span class="lm-code">#{{ row.refId }}</span>
                  </template>
                </el-table-column>
                <el-table-column label="金额" width="120" align="right">
                  <template #default="{ row }">
                    <span class="lm-num lm-strong">{{ formatCurrency(row.amount) }}</span>
                  </template>
                </el-table-column>
                <el-table-column label="当前状态" min-width="110">
                  <template #default="{ row }">
                    <span class="lm-status-pill" :class="statusTone(row.status)">
                      {{ statusLabel(row.status) }}
                    </span>
                  </template>
                </el-table-column>
              </el-table>
            </template>
          </div>
        </section>

        <section v-if="session.isApprover" class="lm-panel">
          <div class="lm-panel-head lm-panel-border">
            <div>
              <h2 class="lm-panel-title">经费执行率预警</h2>
              <p class="lm-panel-sub">展示执行率（冻结 + 已用）达到或超过 80% 的预算科目</p>
            </div>
            <router-link to="/finance" class="lm-more-link">查看完整预算</router-link>
          </div>
          <div class="lm-panel-body">
            <div v-if="summary.budgetAlerts.length === 0" class="lm-empty">
              当前各预算科目执行率均低于 80%
            </div>
            <ul v-else class="lm-budget-list" role="list">
              <li v-for="item in summary.budgetAlerts" :key="item.id || `${item.fundName}-${item.category}`" class="lm-budget-item">
                <div class="lm-budget-row">
                  <div class="lm-budget-meta">
                    <span class="lm-budget-name">{{ item.fundName }}</span>
                    <span class="lm-muted">{{ item.category }}</span>
                  </div>
                  <span
                    class="lm-status-pill lm-num"
                    :class="Number(item.executionRatePct) >= 95 ? 'is-danger' : 'is-warning'"
                  >
                    {{ Number(item.executionRatePct || 0).toFixed(1) }}%
                  </span>
                </div>
                <div class="lm-progress-track" role="progressbar" :aria-valuenow="Math.round(Number(item.executionRatePct || 0))" aria-valuemin="0" aria-valuemax="100">
                  <div
                    class="lm-progress-fill"
                    :class="Number(item.executionRatePct) >= 95 ? 'is-danger' : 'is-warning'"
                    :style="{ width: `${Math.min(100, Math.max(0, Number(item.executionRatePct || 0)))}%` }"
                  />
                </div>
                <div class="lm-budget-figures lm-num">
                  <span>预算 {{ formatCurrency(item.budgetAmount) }}</span>
                  <span>冻结 {{ formatCurrency(item.frozenAmount) }}</span>
                  <span>已用 {{ formatCurrency(item.usedAmount) }}</span>
                  <span class="lm-strong">可用 {{ formatCurrency(item.availableAmount) }}</span>
                </div>
              </li>
            </ul>
          </div>
        </section>
      </div>

      <div class="lm-dash-col">
        <section class="lm-panel">
          <div class="lm-panel-head lm-panel-border">
            <div>
              <h2 class="lm-panel-title">近期课题进展</h2>
              <p class="lm-panel-sub">最新提交的周期实验与阶段报告</p>
            </div>
            <router-link to="/projects" class="lm-more-link">查看全部课题</router-link>
          </div>
          <div class="lm-panel-body">
            <el-table :data="summary.recentReports" size="small" empty-text="暂无进展记录">
              <el-table-column prop="projectName" label="课题名称" min-width="140" show-overflow-tooltip />
              <el-table-column prop="authorName" label="提交人" width="88" />
              <el-table-column prop="period" label="周期" width="108" align="right" />
            </el-table>
          </div>
        </section>

        <section class="lm-panel">
          <div class="lm-panel-head lm-panel-border">
            <div class="lm-segmented" role="tablist" aria-label="库存与临期预警切换">
              <button
                type="button"
                role="tab"
                class="lm-seg-btn"
                :class="{ 'is-active': alertTab === 'lowStock' }"
                :aria-selected="alertTab === 'lowStock'"
                @click="alertTab = 'lowStock'"
              >
                低库存物料 <span class="lm-num">({{ summary.lowStockAlerts.length }})</span>
              </button>
              <button
                type="button"
                role="tab"
                class="lm-seg-btn"
                :class="{ 'is-active': alertTab === 'expiring' }"
                :aria-selected="alertTab === 'expiring'"
                @click="alertTab = 'expiring'"
              >
                30天临期 <span class="lm-num">({{ summary.expiringBatches.length }})</span>
              </button>
            </div>
            <router-link to="/stock" class="lm-more-link">前往耗材台账</router-link>
          </div>
          <div class="lm-panel-body">
            <el-table
              v-if="alertTab === 'lowStock'"
              :data="summary.lowStockAlerts"
              size="small"
              empty-text="当前库存充足"
            >
              <el-table-column prop="name" label="物料名称" min-width="130" show-overflow-tooltip />
              <el-table-column label="当前余量" width="94" align="right">
                <template #default="{ row }">
                  <span class="lm-num lm-danger-text">{{ row.remaining }}</span>
                </template>
              </el-table-column>
              <el-table-column label="安全库存" width="90" align="right">
                <template #default="{ row }">
                  <span class="lm-num">{{ row.safetyStock }}</span>
                </template>
              </el-table-column>
              <el-table-column prop="baseUnit" label="单位" width="64" />
            </el-table>

            <el-table
              v-else
              :data="summary.expiringBatches"
              size="small"
              empty-text="暂无 30 天内临期批次"
            >
              <el-table-column label="批次号" min-width="110">
                <template #default="{ row }">
                  <span class="lm-code">{{ row.batchCode }}</span>
                </template>
              </el-table-column>
              <el-table-column prop="materialName" label="物料" min-width="100" show-overflow-tooltip />
              <el-table-column label="余量" width="76" align="right">
                <template #default="{ row }">
                  <span class="lm-num">{{ row.remainingQty }}</span>
                </template>
              </el-table-column>
              <el-table-column label="有效期" width="106" align="right">
                <template #default="{ row }">
                  <span class="lm-num lm-warning-text">{{ row.expireDate }}</span>
                </template>
              </el-table-column>
            </el-table>
          </div>
        </section>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { getErrorMessage, http } from '../api/http'
import { useSessionStore } from '../stores/session'

const session = useSessionStore()
const loading = ref(false)
const alertTab = ref<'lowStock' | 'expiring'>('lowStock')

const summary = reactive({
  pendingApprovals: [] as any[],
  mySubmissions: [] as any[],
  budgetAlerts: [] as any[],
  lowStockAlerts: [] as any[],
  expiringBatches: [] as any[],
  pendingReconcileCount: 0,
  recentReports: [] as any[]
})

const roleMap: Record<string, string> = {
  PI: '导师 PI 视图',
  GROUP_ADMIN: '组管理员视图',
  FINANCE_ADMIN: '财务管理员视图',
  MEMBER: '课题组成员视图'
}

const roleSummary = computed(() => roleMap[session.roleCode] || '实时运行总览')

const primaryQueueCount = computed(() =>
  session.isApprover ? summary.pendingApprovals.length : summary.mySubmissions.length
)

const stockAlertTotal = computed(
  () => summary.lowStockAlerts.length + summary.expiringBatches.length
)

function bizTypeLabel(type: string): string {
  const map: Record<string, string> = {
    REIMBURSEMENT: '经费报销',
    PURCHASE: '采购申请',
    LEAVE: '请假申请',
    RESERVATION: '仪器预约',
    HANDOVER: '课题交接',
    STOCK_CLAIM: '耗材领用'
  }
  return map[type] || type
}

function statusLabel(status: string): string {
  const map: Record<string, string> = {
    PENDING: '待审批',
    APPROVED: '已通过',
    ORDERED: '已下单',
    ARRIVED: '已到货',
    REJECTED: '已驳回',
    CANCELLED: '已取消'
  }
  return map[status] || status
}

function statusTone(status: string): string {
  if (status === 'APPROVED' || status === 'ARRIVED') return 'is-success'
  if (status === 'PENDING') return 'is-warning'
  if (status === 'ORDERED') return 'is-info'
  if (status === 'REJECTED') return 'is-danger'
  return ''
}

function formatCurrency(val: unknown): string {
  const num = Number(val ?? 0)
  if (!Number.isFinite(num)) return '¥0.00'
  return '¥' + num.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

async function load() {
  loading.value = true
  try {
    const res: any = await http.get('/dashboard/summary')
    Object.assign(summary, res.data || {})
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '加载工作台数据失败'))
  } finally {
    loading.value = false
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

<style scoped>
.lm-mobile-group-bar {
  display: none;
}

.lm-dash-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.lm-dash-context {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.lm-dash-group {
  font-size: var(--lm-text-heading);
  font-weight: 600;
  color: var(--lm-text-primary);
}

.lm-dash-sep {
  color: var(--lm-border-strong);
}

.lm-dash-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.lm-quick-links {
  display: inline-flex;
  align-items: center;
  border: 1px solid var(--lm-border-subtle);
  border-radius: var(--lm-radius-control);
  background-color: var(--lm-bg-surface);
  overflow: hidden;
}

.lm-quick-link {
  padding: 5px 12px;
  font-size: var(--lm-text-sm);
  font-weight: 500;
  color: var(--lm-text-secondary);
  text-decoration: none;
  white-space: nowrap;
  border-right: 1px solid var(--lm-border-subtle);
  transition: background-color var(--lm-dur) var(--lm-ease), color var(--lm-dur) var(--lm-ease);
}

.lm-quick-link:last-child {
  border-right: none;
}

.lm-quick-link:hover {
  background-color: var(--lm-accent-tint);
  color: var(--lm-accent);
}

.lm-kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
}

.lm-kpi-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 16px 18px;
  border: 1px solid var(--lm-border-subtle);
  border-top: 2px solid var(--lm-border-strong);
  border-radius: var(--lm-radius-panel);
  background-color: var(--lm-bg-surface);
  color: var(--lm-text-primary);
  text-decoration: none;
  min-width: 0;
  transition: border-color var(--lm-dur) var(--lm-ease), background-color var(--lm-dur) var(--lm-ease);
}

.lm-kpi-card.is-accent {
  border-top-color: var(--lm-accent);
}

.lm-kpi-card.is-warning {
  border-top-color: var(--lm-warning);
}

.lm-kpi-card.is-danger {
  border-top-color: var(--lm-danger);
}

.lm-kpi-card.is-info {
  border-top-color: var(--lm-info);
}

.lm-kpi-link:hover {
  background-color: var(--lm-bg-hover);
  border-color: var(--lm-border-strong);
}

.lm-kpi-label {
  font-size: var(--lm-text-sm);
  font-weight: 500;
  color: var(--lm-text-secondary);
}

.lm-kpi-value {
  font-size: var(--lm-text-kpi);
  font-weight: 700;
  line-height: 1.2;
  letter-spacing: -0.025em;
  color: var(--lm-text-primary);
}

.lm-kpi-card.is-warning .lm-kpi-value {
  color: var(--lm-warning);
}

.lm-kpi-card.is-danger .lm-kpi-value {
  color: var(--lm-danger);
}

.lm-kpi-card.is-info .lm-kpi-value {
  color: var(--lm-info);
}

.lm-kpi-slash {
  margin: 0 4px;
  font-weight: 400;
  color: var(--lm-text-muted);
}

.lm-kpi-foot {
  font-size: var(--lm-text-sm);
  color: var(--lm-text-muted);
}

.lm-dash-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.45fr) minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}

.lm-dash-col {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-width: 0;
}

.lm-panel {
  border: 1px solid var(--lm-border-subtle);
  border-radius: var(--lm-radius-panel);
  background-color: var(--lm-bg-surface);
  overflow: hidden;
  min-width: 0;
}

.lm-panel-border {
  padding: 14px 18px;
  border-bottom: 1px solid var(--lm-border-subtle);
}

.lm-panel-body {
  padding: 12px 18px 16px;
  overflow-x: auto;
}

.lm-more-link {
  font-size: var(--lm-text-sm);
  font-weight: 500;
  color: var(--lm-accent);
  text-decoration: none;
  white-space: nowrap;
}

.lm-more-link:hover {
  text-decoration: underline;
}

.lm-strong {
  font-weight: 600;
  color: var(--lm-text-primary);
}

.lm-danger-text {
  font-weight: 600;
  color: var(--lm-danger);
}

.lm-warning-text {
  font-weight: 500;
  color: var(--lm-warning);
}

.lm-budget-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.lm-budget-item {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--lm-border-subtle);
}

.lm-budget-item:last-child {
  padding-bottom: 0;
  border-bottom: none;
}

.lm-budget-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.lm-budget-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px;
  min-width: 0;
}

.lm-budget-name {
  font-size: var(--lm-text-body);
  font-weight: 600;
  color: var(--lm-text-primary);
}

.lm-progress-track {
  width: 100%;
  height: 7px;
  border-radius: 999px;
  background-color: var(--lm-bg-subtle);
  overflow: hidden;
}

.lm-progress-fill {
  height: 100%;
  border-radius: 999px;
  background-color: var(--lm-warning);
  transition: width var(--lm-dur) var(--lm-ease);
}

.lm-progress-fill.is-danger {
  background-color: var(--lm-danger);
}

.lm-budget-figures {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  font-size: var(--lm-text-sm);
  color: var(--lm-text-muted);
}

.lm-segmented {
  display: inline-flex;
  padding: 2px;
  border-radius: var(--lm-radius-control);
  background-color: var(--lm-bg-subtle);
  border: 1px solid var(--lm-border-subtle);
}

.lm-seg-btn {
  padding: 5px 12px;
  border: none;
  border-radius: 4px;
  background: transparent;
  color: var(--lm-text-secondary);
  font-family: inherit;
  font-size: var(--lm-text-sm);
  font-weight: 500;
  cursor: pointer;
  white-space: nowrap;
  transition: background-color var(--lm-dur) var(--lm-ease), color var(--lm-dur) var(--lm-ease);
}

.lm-seg-btn.is-active {
  background-color: var(--lm-bg-surface);
  color: var(--lm-text-primary);
  font-weight: 600;
}

@media (max-width: 1080px) {
  .lm-dash-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (max-width: 1024px) {
  .lm-kpi-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 640px) {
  .lm-mobile-group-bar {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 8px 12px;
    border: 1px solid var(--lm-border-subtle);
    border-radius: var(--lm-radius-control);
    background-color: var(--lm-bg-surface);
  }
}

@media (max-width: 600px) {
  .lm-kpi-grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .lm-quick-links {
    flex-wrap: wrap;
  }

  .lm-panel-border,
  .lm-panel-body {
    padding-left: 14px;
    padding-right: 14px;
  }
}
</style>
