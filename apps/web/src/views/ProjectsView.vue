<template>
  <div>
    <el-card style="margin-bottom: 16px">
      <template #header>
        <div style="display: flex; justify-content: space-between; align-items: center">
          <span>M4 课题管理与周期进展报告</span>
          <el-button v-if="session.canManageMember" type="primary" size="small" :disabled="session.licenseReadOnly" @click="createDialog = true">
            新建课题
          </el-button>
        </div>
      </template>

      <el-table :data="projects" size="small" empty-text="暂无课题">
        <el-table-column prop="projectCode" label="课题编号" width="130" />
        <el-table-column prop="name" label="课题名称" min-width="160" />
        <el-table-column prop="sourceType" label="来源" width="90" />
        <el-table-column prop="ownerName" label="负责人" width="100" />
        <el-table-column prop="status" label="状态" width="110">
          <template #default="{ row }">
            <el-tag size="small">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="420">
          <template #default="{ row }">
            <el-button type="primary" link size="small" @click="openProgress(row)">提交周报</el-button>
            <el-button type="primary" link size="small" @click="openExperiment(row)">实验数据</el-button>
            <el-button type="primary" link size="small" @click="openHandover(row)">发起交接</el-button>
            <template v-if="session.canManageMember">
              <el-button v-if="row.status === 'INITIATED'" type="success" link size="small" :disabled="session.licenseReadOnly" @click="changeStatus(row, 'ACTIVE')">启动</el-button>
              <el-button v-if="row.status === 'ACTIVE'" type="warning" link size="small" :disabled="session.licenseReadOnly" @click="changeStatus(row, 'PAUSED')">暂停</el-button>
              <el-button v-if="row.status === 'PAUSED'" type="success" link size="small" :disabled="session.licenseReadOnly" @click="changeStatus(row, 'ACTIVE')">恢复</el-button>
              <el-button v-if="row.status === 'ACTIVE'" type="success" link size="small" :disabled="session.licenseReadOnly" @click="changeStatus(row, 'CLOSED')">结题</el-button>
              <el-button v-if="['INITIATED', 'ACTIVE', 'PAUSED'].includes(row.status)" type="danger" link size="small" :disabled="session.licenseReadOnly" @click="changeStatus(row, 'TERMINATED')">终止</el-button>
            </template>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-row :gutter="16">
      <el-col :span="12">
        <el-card header="周期进展周报（导师批注与评分）">
          <el-table :data="reports" size="small" empty-text="暂无周报">
            <el-table-column prop="projectName" label="课题" min-width="120" />
            <el-table-column prop="authorName" label="提交人" width="80" />
            <el-table-column prop="period" label="周期" width="90" />
            <el-table-column prop="content" label="内容" min-width="150" show-overflow-tooltip />
            <el-table-column label="导师评分" width="90">
              <template #default="{ row }">{{ row.score ?? '-' }}</template>
            </el-table-column>
            <el-table-column label="操作" width="90">
              <template #default="{ row }">
                <el-button v-if="session.canManageMember" type="primary" link size="small" :disabled="session.licenseReadOnly" @click="openReview(row)">批注</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-card>
      </el-col>
      <el-col :span="12">
        <el-card header="课题交接单">
          <el-table :data="handovers" size="small" empty-text="暂无交接单">
            <el-table-column prop="projectName" label="课题" min-width="110" />
            <el-table-column prop="fromUserName" label="移交人" width="80" />
            <el-table-column prop="toUserName" label="接收人" width="80" />
            <el-table-column prop="status" label="状态" width="100" />
            <el-table-column label="操作" width="140">
              <template #default="{ row }">
                <template v-if="row.status === 'PENDING'">
                  <el-button
                    v-if="row.toUserId === session.userId || session.isApprover"
                    type="success"
                    link
                    size="small"
                    :disabled="session.licenseReadOnly"
                    @click="approveHandover(row.id)"
                  >同意交接</el-button>
                  <el-button
                    v-if="row.fromUserId === session.userId || session.canManageMember"
                    type="warning"
                    link
                    size="small"
                    :disabled="session.licenseReadOnly"
                    @click="cancelHandover(row.id)"
                  >撤销</el-button>
                </template>
              </template>
            </el-table-column>
          </el-table>
        </el-card>
      </el-col>
    </el-row>

    <el-dialog v-model="createDialog" title="课题立项" width="480px">
      <el-form :model="projectForm" label-width="96px">
        <el-form-item label="课题编号"><el-input v-model="projectForm.projectCode" /></el-form-item>
        <el-form-item label="课题名称"><el-input v-model="projectForm.name" /></el-form-item>
        <el-form-item label="来源类型">
          <el-select v-model="projectForm.sourceType" style="width: 100%">
            <el-option label="纵向" value="VERTICAL" />
            <el-option label="横向" value="HORIZONTAL" />
            <el-option label="自筹" value="SELF" />
            <el-option label="其他" value="OTHER" />
          </el-select>
        </el-form-item>
        <el-form-item label="负责人">
          <el-select v-model="projectForm.ownerId" clearable placeholder="默认本人" style="width: 100%">
            <el-option v-for="m in members" :key="m.userId" :label="`${m.realName}（${m.roleName || m.roleCode}）`" :value="m.userId" />
          </el-select>
        </el-form-item>
        <el-form-item label="研究目标"><el-input v-model="projectForm.objective" type="textarea" :rows="3" /></el-form-item>
        <el-form-item label="直接启动">
          <el-switch v-model="projectForm.activate" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createDialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitProject">确认立项</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="progressDialog" title="提交周期进展报告（普通耗材软阻断扣减）" width="560px">
      <el-form :model="progressForm" label-width="96px">
        <el-form-item label="周期编号"><el-input v-model="progressForm.period" placeholder="如 2026-W52" /></el-form-item>
        <el-form-item label="进展内容"><el-input v-model="progressForm.content" type="textarea" :rows="4" /></el-form-item>
        <el-form-item label="耗材领用">
          <div v-for="(u, idx) in progressForm.usages" :key="idx" style="display: flex; gap: 8px; margin-bottom: 8px; width: 100%">
            <el-select v-model="u.materialId" placeholder="选择普通耗材" style="flex: 1">
              <el-option
                v-for="m in normalMaterials"
                :key="m.id"
                :label="`${m.name}（余 ${m.totalRemaining}${m.baseUnit}）`"
                :value="m.id"
              />
            </el-select>
            <el-input-number v-model="u.quantity" :min="0.01" :precision="2" style="width: 140px" />
            <el-button type="danger" link @click="progressForm.usages.splice(idx, 1)">删除</el-button>
          </div>
          <el-button size="small" @click="progressForm.usages.push({ materialId: undefined, quantity: 1 })">添加耗材行</el-button>
          <div style="color: #64748b; font-size: 12px; margin-top: 4px">管控试剂（易制毒/易制爆）不可通过周报扣减，请走扫码即时领用。</div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="progressDialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitProgress">提交并锁定哈希</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="experimentDialog" :title="`实验数据上链：${currentProject?.name || ''}`" width="620px">
      <el-form :model="experimentForm" label-width="96px" style="margin-bottom: 12px">
        <el-form-item label="批次标识"><el-input v-model="experimentForm.batchLabel" placeholder="如 XRD-2026-12" /></el-form-item>
        <el-form-item label="原始数据正文">
          <el-input v-model="experimentForm.payloadText" type="textarea" :rows="4" placeholder="粘贴原始表征数据或实验记录正文" />
        </el-form-item>
        <el-button type="primary" size="small" :loading="saving" :disabled="session.licenseReadOnly" @click="submitExperiment">上链锁定</el-button>
      </el-form>
      <el-table :data="experimentList" size="small" empty-text="暂无实验数据记录">
        <el-table-column prop="batchLabel" label="批次" width="120" />
        <el-table-column prop="payloadText" label="数据正文" min-width="220" show-overflow-tooltip />
        <el-table-column prop="uploaderName" label="上传人" width="90" />
        <el-table-column prop="contentHash" label="哈希" width="150" show-overflow-tooltip />
      </el-table>
    </el-dialog>

    <el-dialog v-model="handoverDialog" :title="`发起课题交接：${currentProject?.name || ''}`" width="460px">
      <el-form :model="handoverForm" label-width="96px">
        <el-form-item label="接收人">
          <el-select v-model="handoverForm.toUserId" style="width: 100%">
            <el-option
              v-for="m in members.filter((x) => x.userId !== session.userId)"
              :key="m.userId"
              :label="`${m.realName}（${m.roleName || m.roleCode}）`"
              :value="m.userId"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="交接说明">
          <el-input v-model="handoverForm.note" type="textarea" :rows="2" placeholder="选填" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="handoverDialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitHandover">提交交接</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="reviewDialog" :title="`周报批注：${reviewTarget?.projectName || ''} · ${reviewTarget?.period || ''}`" width="440px">
      <el-form label-width="90px">
        <el-form-item label="导师批注"><el-input v-model="reviewForm.mentorComment" type="textarea" :rows="3" /></el-form-item>
        <el-form-item label="评分(0-100)"><el-input-number v-model="reviewForm.score" :min="0" :max="100" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="reviewDialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitReview">保存批注</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { getErrorMessage, http } from '../api/http'
import { useSessionStore } from '../stores/session'

const session = useSessionStore()
const saving = ref(false)
const projects = ref<any[]>([])
const reports = ref<any[]>([])
const handovers = ref<any[]>([])
const members = ref<any[]>([])
const materials = ref<any[]>([])

const createDialog = ref(false)
const projectForm = reactive<any>({ projectCode: '', name: '', sourceType: 'VERTICAL', ownerId: undefined, objective: '', activate: false })

const progressDialog = ref(false)
const progressForm = reactive<any>({ projectId: 0, period: '', content: '', usages: [] as Array<{ materialId?: number; quantity: number }> })

const experimentDialog = ref(false)
const experimentForm = reactive({ batchLabel: '', payloadText: '' })
const experimentList = ref<any[]>([])

const handoverDialog = ref(false)
const handoverForm = reactive<any>({ toUserId: undefined, note: '' })

const reviewDialog = ref(false)
const reviewTarget = ref<any>(null)
const reviewForm = reactive({ mentorComment: '', score: 85 })

const currentProject = ref<any>(null)
const normalMaterials = computed(() => materials.value.filter((m) => Number(m.hazardLevel) < 2))

async function load() {
  try {
    const [pRes, rRes, hRes, mRes, matRes]: any = await Promise.all([
      http.get('/projects'),
      http.get('/progress-reports'),
      http.get('/project-handovers'),
      http.get(`/groups/${session.currentGroupId}/members`),
      http.get('/materials')
    ])
    projects.value = pRes.data || []
    reports.value = rRes.data || []
    handovers.value = hRes.data || []
    members.value = mRes.data || []
    materials.value = matRes.data || []
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '加载课题数据失败'))
  }
}

async function submitProject() {
  if (!projectForm.projectCode.trim() || !projectForm.name.trim()) {
    ElMessage.warning('请填写课题编号与名称')
    return
  }
  saving.value = true
  try {
    await http.post('/projects', {
      projectCode: projectForm.projectCode.trim(),
      name: projectForm.name.trim(),
      sourceType: projectForm.sourceType,
      ownerId: projectForm.ownerId || undefined,
      objective: projectForm.objective.trim() || undefined,
      activate: projectForm.activate
    })
    ElMessage.success(projectForm.activate ? '课题立项并启动成功' : '课题立项成功，可点击“启动”进入在研状态')
    createDialog.value = false
    Object.assign(projectForm, { projectCode: '', name: '', sourceType: 'VERTICAL', ownerId: undefined, objective: '', activate: false })
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '课题立项失败'))
  } finally {
    saving.value = false
  }
}

async function changeStatus(row: any, target: string) {
  try {
    await http.post(`/projects/${row.id}/status`, { status: target })
    ElMessage.success(`课题状态已更新为 ${target}`)
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '课题状态流转失败'))
  }
}

function openProgress(row: any) {
  currentProject.value = row
  const now = new Date()
  const year = now.getFullYear()
  const week = Math.ceil(((now.getTime() - new Date(year, 0, 1).getTime()) / 86400000 + new Date(year, 0, 1).getDay() + 1) / 7)
  progressForm.projectId = row.id
  progressForm.period = `${year}-W${String(week).padStart(2, '0')}`
  progressForm.content = ''
  progressForm.usages = []
  progressDialog.value = true
}

async function submitProgress() {
  if (!progressForm.period.trim() || !progressForm.content.trim()) {
    ElMessage.warning('请填写周期编号与进展内容')
    return
  }
  const usages = (progressForm.usages as Array<{ materialId?: number; quantity: number }>)
    .filter((u) => Boolean(u.materialId) && Number(u.quantity) > 0)
    .map((u) => ({ materialId: Number(u.materialId), quantity: Number(u.quantity) }))
  saving.value = true
  try {
    const res: any = await http.post('/progress-reports', {
      projectId: progressForm.projectId,
      period: progressForm.period.trim(),
      content: progressForm.content.trim(),
      usages
    })
    const pending = (res.data?.stockDeduction || []).filter((d: any) => d.status === 'PENDING_RECONCILE')
    if (pending.length > 0) {
      ElMessage.warning(pending.map((d: any) => d.tip).filter(Boolean).join('；') || '存在库存差异待核对')
    } else {
      ElMessage.success('进展报告已提交并生成防篡改哈希')
    }
    progressDialog.value = false
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '提交进展报告失败'))
  } finally {
    saving.value = false
  }
}

async function openExperiment(row: any) {
  currentProject.value = row
  experimentForm.batchLabel = ''
  experimentForm.payloadText = ''
  experimentList.value = []
  experimentDialog.value = true
  try {
    const res: any = await http.get(`/projects/${row.id}/experiment-data`)
    experimentList.value = res.data || []
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '加载实验数据失败'))
  }
}

async function submitExperiment() {
  if (!currentProject.value || !experimentForm.batchLabel.trim() || !experimentForm.payloadText.trim()) {
    ElMessage.warning('请填写批次标识与原始数据正文')
    return
  }
  saving.value = true
  try {
    await http.post(`/projects/${currentProject.value.id}/experiment-data`, {
      batchLabel: experimentForm.batchLabel.trim(),
      payloadText: experimentForm.payloadText.trim()
    })
    ElMessage.success('实验数据已上链锁定并持久化正文')
    experimentForm.batchLabel = ''
    experimentForm.payloadText = ''
    const res: any = await http.get(`/projects/${currentProject.value.id}/experiment-data`)
    experimentList.value = res.data || []
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '实验数据上链失败'))
  } finally {
    saving.value = false
  }
}

function openHandover(row: any) {
  currentProject.value = row
  handoverForm.toUserId = undefined
  handoverForm.note = ''
  handoverDialog.value = true
}

async function submitHandover() {
  if (!currentProject.value || !handoverForm.toUserId) {
    ElMessage.warning('请选择接收人')
    return
  }
  saving.value = true
  try {
    await http.post(`/projects/${currentProject.value.id}/handover`, {
      toUserId: handoverForm.toUserId,
      checklist: handoverForm.note.trim() ? { note: handoverForm.note.trim() } : {}
    })
    ElMessage.success('交接单已提交，等待接收人确认')
    handoverDialog.value = false
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '发起交接失败'))
  } finally {
    saving.value = false
  }
}

async function approveHandover(id: number) {
  try {
    await http.post(`/project-handovers/${id}/approve`, {})
    ElMessage.success('交接已确认，课题负责人已变更')
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '审批交接失败'))
  }
}

async function cancelHandover(id: number) {
  try {
    await http.post(`/project-handovers/${id}/cancel`, {})
    ElMessage.success('交接单已撤销')
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '撤销交接失败'))
  }
}

function openReview(row: any) {
  reviewTarget.value = row
  reviewForm.mentorComment = row.mentorComment || ''
  reviewForm.score = row.score ?? 85
  reviewDialog.value = true
}

async function submitReview() {
  if (!reviewTarget.value) return
  saving.value = true
  try {
    await http.post(`/progress-reports/${reviewTarget.value.id}/review`, {
      mentorComment: reviewForm.mentorComment,
      score: reviewForm.score
    })
    ElMessage.success('导师批注已保存')
    reviewDialog.value = false
    await load()
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '保存批注失败'))
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>
