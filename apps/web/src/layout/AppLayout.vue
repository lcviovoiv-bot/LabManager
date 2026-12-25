<template>
  <div class="lm-shell" :class="{ 'is-collapsed': sidebarCollapsed, 'is-mobile-open': mobileDrawerOpen }">
    <a href="#lm-main-content" class="lm-skip-link">跳转到主内容</a>

    <div
      v-if="mobileDrawerOpen"
      class="lm-drawer-backdrop"
      aria-hidden="true"
      @click="mobileDrawerOpen = false"
    />

    <aside id="lm-sidebar" class="lm-sidebar lm-scroll" aria-label="侧边栏导航">
      <div class="lm-brand">
        <router-link :to="session.superAdmin ? '/admin/license' : '/dashboard'" class="lm-brand-link">
          <svg
            class="lm-brand-mark"
            viewBox="0 0 32 32"
            width="30"
            height="30"
            fill="none"
            aria-hidden="true"
          >
            <rect width="32" height="32" rx="7" fill="var(--lm-accent)" />
            <path d="M12.5 8h7M14 8v6.2l-4.6 8.3A2 2 0 0 0 11.15 25.5h9.7a2 2 0 0 0 1.75-3L18 14.2V8" stroke="var(--lm-accent-on)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
            <path d="M10.5 20.5h11" stroke="var(--lm-accent-on)" stroke-width="1.75" stroke-linecap="round" stroke-dasharray="2 2.5" />
          </svg>
          <span v-show="!sidebarCollapsed || mobileDrawerOpen" class="lm-brand-text">
            <span class="lm-brand-name">LabManager</span>
            <span class="lm-brand-sub">科研管理系统 V2.0</span>
          </span>
        </router-link>
      </div>

      <div v-if="!session.superAdmin" class="lm-sidebar-group-switcher">
        <label for="lm-sidebar-group-select" class="lm-sidebar-group-label">当前课题组</label>
        <el-select
          id="lm-sidebar-group-select"
          v-model="selectedGroupId"
          placeholder="选择课题组"
          size="small"
          style="width: 100%"
          @change="onGroupChange"
        >
          <el-option
            v-for="g in session.groups"
            :key="g.groupId"
            :label="`${g.groupName} (${g.roleName || roleLabelMap[g.roleCode] || g.roleCode})`"
            :value="g.groupId"
          />
        </el-select>
      </div>

      <nav class="lm-nav" aria-label="主导航">
        <section v-for="group in navGroups" :key="group.label" class="lm-nav-group">
          <div v-show="!sidebarCollapsed || mobileDrawerOpen" class="lm-nav-label">
            {{ group.label }}
          </div>
          <ul class="lm-nav-list" role="list">
            <li v-for="item in group.items" :key="item.to">
              <router-link
                :to="item.to"
                class="lm-nav-link"
                :class="{ 'is-active': isRouteActive(item.to) }"
                :aria-current="isRouteActive(item.to) ? 'page' : undefined"
                :title="sidebarCollapsed && !mobileDrawerOpen ? item.label : undefined"
              >
                <svg
                  class="lm-nav-icon"
                  viewBox="0 0 24 24"
                  width="18"
                  height="18"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.75"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                  aria-hidden="true"
                  v-html="item.icon"
                />
                <span v-show="!sidebarCollapsed || mobileDrawerOpen" class="lm-nav-text">
                  {{ item.label }}
                </span>
                <span
                  v-if="item.to === '/notifications' && unreadCount > 0 && (!sidebarCollapsed || mobileDrawerOpen)"
                  class="lm-nav-count lm-num"
                >
                  {{ unreadCount > 99 ? '99+' : unreadCount }}
                </span>
              </router-link>
            </li>
          </ul>
        </section>
      </nav>

      <div v-show="!sidebarCollapsed || mobileDrawerOpen" class="lm-sidebar-foot">
        <div class="lm-sidebar-foot-line">内网私有化部署</div>
        <div class="lm-sidebar-foot-state">
          <span class="lm-foot-dot" :class="session.licenseReadOnly ? 'is-warning' : 'is-success'" aria-hidden="true" />
          <span>{{ session.licenseReadOnly ? '授权只读保护' : '授权运行正常' }}</span>
        </div>
      </div>
    </aside>

    <div class="lm-body">
      <header class="lm-topbar">
        <div class="lm-topbar-left">
          <button
            type="button"
            class="lm-icon-btn lm-only-mobile"
            :aria-expanded="mobileDrawerOpen"
            aria-controls="lm-sidebar"
            aria-label="展开或收起导航菜单"
            @click="mobileDrawerOpen = !mobileDrawerOpen"
          >
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true">
              <path d="M4 7h16M4 12h16M4 17h16" />
            </svg>
          </button>
          <button
            type="button"
            class="lm-icon-btn lm-only-desktop"
            :aria-expanded="!sidebarCollapsed"
            aria-controls="lm-sidebar"
            :aria-label="sidebarCollapsed ? '展开侧边栏' : '收起侧边栏'"
            @click="sidebarCollapsed = !sidebarCollapsed"
          >
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <rect x="3" y="4" width="18" height="16" rx="2" />
              <path d="M9 4v16" />
            </svg>
          </button>
          <h1 class="lm-topbar-title">{{ pageTitle }}</h1>
        </div>

        <div class="lm-topbar-right">
          <span v-if="session.superAdmin" class="lm-isolation-note">
            实例级超级管理员（业务数据隔离）
          </span>
          <div v-else class="lm-group-switcher">
            <label for="lm-group-select" class="lm-group-label">课题组</label>
            <el-select
              id="lm-group-select"
              v-model="selectedGroupId"
              placeholder="选择课题组"
              size="small"
              class="lm-group-select"
              @change="onGroupChange"
            >
              <el-option
                v-for="g in session.groups"
                :key="g.groupId"
                :label="`${g.groupName} (${g.roleName || roleLabelMap[g.roleCode] || g.roleCode})`"
                :value="g.groupId"
              />
            </el-select>
          </div>

          <button
            type="button"
            class="lm-icon-btn lm-notify-btn"
            :aria-label="unreadCount > 0 ? `消息通知，${unreadCount} 条未读` : '消息通知'"
            @click="router.push('/notifications')"
          >
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9" />
              <path d="M10.3 21a1.94 1.94 0 0 0 3.4 0" />
            </svg>
            <span v-if="unreadCount > 0" class="lm-notify-dot lm-num" aria-hidden="true">
              {{ unreadCount > 99 ? '99+' : unreadCount }}
            </span>
          </button>

          <button
            type="button"
            class="lm-icon-btn"
            :aria-label="themeLabel"
            :title="themeLabel"
            @click="toggleTheme"
          >
            <svg v-if="isDark" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <circle cx="12" cy="12" r="4" />
              <path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41" />
            </svg>
            <svg v-else viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z" />
            </svg>
          </button>

          <el-dropdown trigger="click" @command="onUserCommand">
            <button type="button" class="lm-user-trigger" aria-label="用户账户菜单">
              <span class="lm-avatar" aria-hidden="true">{{ userInitial }}</span>
              <span class="lm-user-meta">
                <span class="lm-user-name">{{ session.realName || '用户' }}</span>
                <span class="lm-user-role">{{ currentRoleLabel }}</span>
              </span>
              <svg class="lm-user-caret" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="m6 9 6 6 6-6" />
              </svg>
            </button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="password">修改密码</el-dropdown-item>
                <el-dropdown-item command="logout" divided>退出登录</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </header>

      <div v-if="session.licenseReadOnly" class="lm-license-banner" role="alert">
        <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z" />
          <path d="M12 9v4M12 17h.01" />
        </svg>
        <span>
          系统当前处于未激活、未生效或授权到期只读保护模式：禁止新增或审批写入，永久保留数据查看与全量归档导出。
          <template v-if="session.licenseReason">（{{ session.licenseReason }}）</template>
        </span>
      </div>

      <main id="lm-main-content" class="lm-main lm-scroll" tabindex="-1">
        <router-view :key="session.currentGroupId" />
      </main>
    </div>

    <el-dialog v-model="pwdDialog" title="修改登录密码" width="420px">
      <el-form :model="pwdForm" label-width="90px">
        <el-form-item label="原密码">
          <el-input v-model="pwdForm.oldPassword" type="password" show-password autocomplete="current-password" />
        </el-form-item>
        <el-form-item label="新密码">
          <el-input
            v-model="pwdForm.newPassword"
            type="password"
            show-password
            autocomplete="new-password"
            placeholder="10~128位，须同时含字母和数字"
          />
        </el-form-item>
        <el-form-item label="确认新密码">
          <el-input v-model="pwdForm.confirmPassword" type="password" show-password autocomplete="new-password" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="pwdDialog = false">取消</el-button>
        <el-button type="primary" :loading="pwdSaving" @click="submitChangePassword">确认修改</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { getErrorMessage, http } from '../api/http'
import { useTheme } from '../composables/useTheme'
import { useSessionStore } from '../stores/session'

interface NavItem {
  to: string
  label: string
  icon: string
}

interface NavGroup {
  label: string
  items: NavItem[]
}

const route = useRoute()
const router = useRouter()
const session = useSessionStore()
const { isDark, themeLabel, toggleTheme } = useTheme()

const selectedGroupId = ref<number>(session.currentGroupId)
const unreadCount = ref(0)
const sidebarCollapsed = ref(false)
const mobileDrawerOpen = ref(false)

const pwdDialog = ref(false)
const pwdSaving = ref(false)
const pwdForm = reactive({ oldPassword: '', newPassword: '', confirmPassword: '' })

const roleLabelMap: Record<string, string> = {
  PI: '导师 PI',
  GROUP_ADMIN: '组管理员',
  FINANCE_ADMIN: '财务管理员',
  MEMBER: '课题组成员'
}

const currentRoleLabel = computed(() => {
  if (session.superAdmin) return '超级管理员'
  return roleLabelMap[session.roleCode] || session.currentMembership?.roleName || session.roleCode || '成员'
})

const userInitial = computed(() => {
  const name = (session.realName || '用').trim()
  return name.slice(0, 1).toUpperCase()
})

const pageTitle = computed(() => {
  const raw = String(route.meta?.title || '工作台')
  return raw.replace(/^M\d+\s+/, '')
})

const canViewLicense = computed(
  () => session.superAdmin || ['PI', 'GROUP_ADMIN', 'FINANCE_ADMIN'].includes(session.roleCode)
)

const navGroups = computed<NavGroup[]>(() => {
  const groups: NavGroup[] = []

  if (!session.superAdmin) {
    groups.push({
      label: '总览',
      items: [
        {
          to: '/dashboard',
          label: '工作台看板',
          icon: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>'
        }
      ]
    })

    groups.push({
      label: '科研执行',
      items: [
        {
          to: '/projects',
          label: '课题与进展',
          icon: '<path d="M9 5H7a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-2"/><rect x="9" y="3" width="6" height="4" rx="1"/><path d="M9 12h6M9 16h4"/>'
        },
        {
          to: '/files',
          label: '共享文件',
          icon: '<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/>'
        },
        {
          to: '/achievements',
          label: '科研成果',
          icon: '<circle cx="12" cy="8" r="5"/><path d="M8.21 13.89 7 22l5-3 5 3-1.21-8.12"/>'
        }
      ]
    })

    groups.push({
      label: '经费与资源',
      items: [
        {
          to: '/finance',
          label: '经费与报销',
          icon: '<rect x="2" y="5" width="20" height="14" rx="2"/><path d="M2 10h20M6 15h4"/>'
        },
        {
          to: '/purchases',
          label: '采购管理',
          icon: '<circle cx="9" cy="20" r="1"/><circle cx="19" cy="20" r="1"/><path d="M2 3h3l2.6 11.5a1 1 0 0 0 1 .8h9.7a1 1 0 0 0 1-.8L21 7H6"/>'
        },
        {
          to: '/instruments',
          label: '仪器设备',
          icon: '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M7 20h10M12 16v4M7 10h3l1.5-2.5L13.5 12 15 10h2"/>'
        },
        {
          to: '/stock',
          label: '耗材与试剂',
          icon: '<path d="M9 3h6M10 3v6.5L5.2 18a2 2 0 0 0 1.75 3h10.1a2 2 0 0 0 1.75-3L14 9.5V3"/><path d="M7.5 15h9"/>'
        }
      ]
    })

    groups.push({
      label: '团队与治理',
      items: [
        {
          to: '/members',
          label: '成员与日常',
          icon: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75"/>'
        },
        {
          to: '/notifications',
          label: '消息通知',
          icon: '<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/>'
        },
        {
          to: '/system',
          label: '审批流与审计',
          icon: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="m9 12 2 2 4-4"/>'
        }
      ]
    })
  }

  if (canViewLicense.value || session.superAdmin) {
    const adminItems: NavItem[] = []
    if (canViewLicense.value) {
      adminItems.push({
        to: '/admin/license',
        label: '离线授权与归档',
        icon: '<rect x="3" y="11" width="18" height="10" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>'
      })
    }
    if (session.superAdmin) {
      adminItems.push({
        to: '/admin/tenant',
        label: '租户与用户管理',
        icon: '<path d="M3 21h18M5 21V7l7-4 7 4v14M9 9h1M14 9h1M9 13h1M14 13h1M10 21v-4h4v4"/>'
      })
    }
    groups.push({ label: '授权与实例', items: adminItems })
  }

  return groups
})

function isRouteActive(path: string): boolean {
  return route.path === path || route.path.startsWith(path + '/')
}

watch(
  () => route.path,
  () => {
    mobileDrawerOpen.value = false
  }
)

watch(
  () => session.currentGroupId,
  (val) => {
    selectedGroupId.value = val
    void loadUnread()
  }
)

async function loadUnread() {
  if (!session.accessToken) return
  try {
    const res: any = await http.get('/notifications', { params: { unreadOnly: true } })
    unreadCount.value = (res.data || []).length
  } catch {
    unreadCount.value = 0
  }
}

function onNotificationsUpdated() {
  void loadUnread()
}

onMounted(async () => {
  window.addEventListener('lm:notifications-updated', onNotificationsUpdated)
  session.bindLicenseInterceptor()
  if (!session.superAdmin && session.groups.length === 0) {
    try {
      await session.loadGroups()
      selectedGroupId.value = session.currentGroupId
    } catch (err) {
      ElMessage.error(getErrorMessage(err, '加载课题组列表失败'))
    }
  }
  await session.refreshLicenseStatus()
  await loadUnread()
})

onBeforeUnmount(() => {
  window.removeEventListener('lm:notifications-updated', onNotificationsUpdated)
})

function onGroupChange(val: number) {
  session.switchGroup(val)
  selectedGroupId.value = val
}

function onUserCommand(cmd: string) {
  if (cmd === 'password') {
    pwdDialog.value = true
  } else if (cmd === 'logout') {
    void onLogout()
  }
}

async function submitChangePassword() {
  if (!pwdForm.oldPassword || !pwdForm.newPassword) {
    ElMessage.warning('请填写原密码与新密码')
    return
  }
  if (pwdForm.newPassword !== pwdForm.confirmPassword) {
    ElMessage.warning('两次输入的新密码不一致')
    return
  }
  pwdSaving.value = true
  try {
    await session.changePassword(pwdForm.oldPassword, pwdForm.newPassword)
    ElMessage.success('密码已修改，其他设备旧会话已全部失效')
    pwdDialog.value = false
    pwdForm.oldPassword = ''
    pwdForm.newPassword = ''
    pwdForm.confirmPassword = ''
  } catch (err) {
    ElMessage.error(getErrorMessage(err, '修改密码失败'))
  } finally {
    pwdSaving.value = false
  }
}

async function onLogout() {
  try {
    await session.logout()
  } finally {
    router.replace('/login')
  }
}
</script>

<style scoped>
.lm-shell {
  display: grid;
  grid-template-columns: var(--lm-sidebar-width) minmax(0, 1fr);
  height: 100vh;
  height: 100dvh;
  background-color: var(--lm-bg-canvas);
  color: var(--lm-text-primary);
  transition: grid-template-columns var(--lm-dur) var(--lm-ease);
}

.lm-shell.is-collapsed {
  grid-template-columns: var(--lm-sidebar-collapsed) minmax(0, 1fr);
}

.lm-sidebar {
  display: flex;
  flex-direction: column;
  height: 100%;
  overflow-y: auto;
  overflow-x: hidden;
  background-color: var(--lm-bg-rail);
  border-right: 1px solid var(--lm-border-subtle);
  z-index: 30;
}

.lm-brand {
  display: flex;
  align-items: center;
  min-height: var(--lm-topbar-height);
  padding: 0 16px;
  border-bottom: 1px solid var(--lm-border-subtle);
  flex-shrink: 0;
}

.lm-shell.is-collapsed .lm-brand {
  justify-content: center;
  padding: 0 12px;
}

.lm-brand-link {
  display: flex;
  align-items: center;
  gap: 10px;
  text-decoration: none;
  color: var(--lm-text-primary);
  min-width: 0;
}

.lm-brand-mark {
  flex-shrink: 0;
}

.lm-brand-text {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.lm-brand-name {
  font-size: 1rem;
  font-weight: 700;
  letter-spacing: -0.02em;
  line-height: 1.2;
  color: var(--lm-text-primary);
  white-space: nowrap;
}

.lm-brand-sub {
  font-size: var(--lm-text-sm);
  line-height: 1.25;
  color: var(--lm-text-muted);
  white-space: nowrap;
}

.lm-nav {
  flex: 1;
  padding: 12px 10px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.lm-nav-group {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.lm-nav-label {
  padding: 0 10px 4px;
  font-size: var(--lm-text-sm);
  font-weight: 600;
  color: var(--lm-text-muted);
  white-space: nowrap;
}

.lm-nav-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.lm-nav-link {
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 36px;
  padding: 7px 10px;
  border-radius: var(--lm-radius-control);
  color: var(--lm-text-secondary);
  text-decoration: none;
  font-size: var(--lm-text-body);
  font-weight: 500;
  white-space: nowrap;
  position: relative;
  transition: background-color var(--lm-dur) var(--lm-ease), color var(--lm-dur) var(--lm-ease);
}

.lm-shell.is-collapsed .lm-nav-link {
  justify-content: center;
  padding: 8px;
}

.lm-nav-link:hover {
  background-color: var(--lm-bg-subtle);
  color: var(--lm-text-primary);
}

.lm-nav-link.is-active {
  background-color: var(--lm-accent-tint);
  color: var(--lm-accent);
  font-weight: 600;
}

.lm-nav-link.is-active::before {
  content: '';
  position: absolute;
  left: -10px;
  top: 7px;
  bottom: 7px;
  width: 3px;
  border-radius: 0 3px 3px 0;
  background-color: var(--lm-accent);
}

.lm-shell.is-collapsed .lm-nav-link.is-active::before {
  left: -10px;
}

.lm-nav-icon {
  flex-shrink: 0;
}

.lm-nav-text {
  overflow: hidden;
  text-overflow: ellipsis;
}

.lm-nav-count {
  margin-left: auto;
  min-width: 20px;
  padding: 0 6px;
  border-radius: 999px;
  background-color: var(--lm-danger-bg);
  color: var(--lm-danger);
  border: 1px solid var(--lm-danger-border);
  font-size: var(--lm-text-sm);
  font-weight: 600;
  line-height: 1.4;
  text-align: center;
}

.lm-sidebar-foot {
  padding: 12px 16px;
  border-top: 1px solid var(--lm-border-subtle);
  font-size: var(--lm-text-sm);
  color: var(--lm-text-muted);
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.lm-sidebar-foot-line {
  font-weight: 500;
  color: var(--lm-text-secondary);
}

.lm-sidebar-foot-state {
  display: flex;
  align-items: center;
  gap: 6px;
}

.lm-foot-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex-shrink: 0;
}

.lm-foot-dot.is-success {
  background-color: var(--lm-success);
}

.lm-foot-dot.is-warning {
  background-color: var(--lm-warning);
}

.lm-body {
  display: flex;
  flex-direction: column;
  min-width: 0;
  height: 100%;
  overflow: hidden;
}

.lm-topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: var(--lm-topbar-height);
  padding: 0 20px;
  background-color: var(--lm-bg-surface);
  border-bottom: 1px solid var(--lm-border-subtle);
  flex-shrink: 0;
}

.lm-topbar-left {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.lm-topbar-title {
  margin: 0;
  font-size: var(--lm-text-title);
  font-weight: 600;
  letter-spacing: -0.015em;
  color: var(--lm-text-primary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.lm-topbar-right {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex-shrink: 0;
}

.lm-isolation-note {
  font-size: var(--lm-text-sm);
  font-weight: 500;
  color: var(--lm-warning);
  white-space: nowrap;
}

.lm-group-switcher {
  display: flex;
  align-items: center;
  gap: 8px;
}

.lm-group-label {
  font-size: var(--lm-text-sm);
  color: var(--lm-text-muted);
  white-space: nowrap;
}

.lm-group-select {
  width: 240px;
}

.lm-icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  padding: 0;
  border: 1px solid var(--lm-border-subtle);
  border-radius: var(--lm-radius-control);
  background-color: var(--lm-bg-surface);
  color: var(--lm-text-secondary);
  cursor: pointer;
  flex-shrink: 0;
  transition: background-color var(--lm-dur) var(--lm-ease),
    border-color var(--lm-dur) var(--lm-ease),
    color var(--lm-dur) var(--lm-ease);
}

.lm-icon-btn:hover {
  background-color: var(--lm-bg-subtle);
  border-color: var(--lm-border-strong);
  color: var(--lm-text-primary);
}

.lm-notify-btn {
  position: relative;
}

.lm-notify-dot {
  position: absolute;
  top: -5px;
  right: -6px;
  min-width: 18px;
  padding: 0 4px;
  border-radius: 999px;
  background-color: #dc2626;
  color: #ffffff;
  font-size: 0.75rem;
  font-weight: 600;
  line-height: 1.4;
  text-align: center;
  border: 2px solid var(--lm-bg-surface);
}

.lm-user-trigger {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 4px 8px 4px 4px;
  border: 1px solid var(--lm-border-subtle);
  border-radius: var(--lm-radius-control);
  background-color: var(--lm-bg-surface);
  color: var(--lm-text-primary);
  cursor: pointer;
  font-family: inherit;
  transition: background-color var(--lm-dur) var(--lm-ease), border-color var(--lm-dur) var(--lm-ease);
}

.lm-user-trigger:hover {
  background-color: var(--lm-bg-subtle);
  border-color: var(--lm-border-strong);
}

.lm-avatar {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  border-radius: 50%;
  background-color: var(--lm-accent-tint);
  color: var(--lm-accent);
  border: 1px solid var(--lm-accent-border);
  font-size: var(--lm-text-sm);
  font-weight: 700;
  flex-shrink: 0;
}

.lm-user-meta {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  line-height: 1.2;
}

.lm-user-name {
  font-size: var(--lm-text-sm);
  font-weight: 600;
  color: var(--lm-text-primary);
  white-space: nowrap;
}

.lm-user-role {
  font-size: var(--lm-text-sm);
  color: var(--lm-text-muted);
  white-space: nowrap;
}

.lm-user-caret {
  color: var(--lm-text-muted);
  flex-shrink: 0;
}

.lm-license-banner {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 20px;
  background-color: var(--lm-warning-bg);
  border-bottom: 1px solid var(--lm-warning-border);
  color: var(--lm-warning);
  font-size: var(--lm-text-sm);
  font-weight: 500;
  flex-shrink: 0;
}

.lm-main {
  flex: 1;
  overflow-y: auto;
  overflow-x: hidden;
  padding: 20px;
  min-width: 0;
}

.lm-only-mobile {
  display: none;
}

.lm-drawer-backdrop {
  display: none;
}

@media (max-width: 1100px) {
  .lm-group-select {
    width: 185px;
  }

  .lm-group-label,
  .lm-user-role {
    display: none;
  }
}

@media (max-width: 960px) {
  .lm-shell,
  .lm-shell.is-collapsed {
    grid-template-columns: minmax(0, 1fr);
  }

  .lm-only-desktop {
    display: none;
  }

  .lm-only-mobile {
    display: inline-flex;
  }

  .lm-sidebar {
    position: fixed;
    top: 0;
    left: 0;
    bottom: 0;
    width: var(--lm-sidebar-width);
    transform: translateX(-100%);
    transition: transform var(--lm-dur) var(--lm-ease);
    z-index: 50;
  }

  .lm-shell.is-mobile-open .lm-sidebar {
    transform: translateX(0);
  }

  .lm-drawer-backdrop {
    display: block;
    position: fixed;
    inset: 0;
    background-color: var(--lm-bg-overlay);
    z-index: 40;
  }

  .lm-topbar {
    padding: 8px 12px;
    flex-wrap: wrap;
    row-gap: 8px;
  }

  .lm-topbar-left {
    flex: 1 1 auto;
    min-width: 0;
  }

  .lm-topbar-right {
    flex: 0 0 auto;
    gap: 6px;
  }

  .lm-main {
    padding: 14px 12px;
  }

  .lm-group-select {
    width: 168px;
  }

  .lm-user-meta,
  .lm-user-caret,
  .lm-isolation-note {
    display: none;
  }
}

.lm-sidebar-group-switcher {
  display: none;
}

@media (max-width: 640px) {
  .lm-group-switcher {
    display: none;
  }

  .lm-sidebar-group-switcher {
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding: 10px 14px;
    border-bottom: 1px solid var(--lm-border-subtle);
  }

  .lm-sidebar-group-label {
    font-size: var(--lm-text-sm);
    font-weight: 600;
    color: var(--lm-text-muted);
  }

  .lm-topbar-title {
    font-size: 1rem;
  }
}
</style>
