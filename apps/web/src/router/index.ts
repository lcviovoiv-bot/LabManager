import { createRouter, createWebHistory } from 'vue-router'
import AppLayout from '../layout/AppLayout.vue'
import LoginView from '../views/LoginView.vue'
import DashboardView from '../views/DashboardView.vue'
import MembersView from '../views/MembersView.vue'
import ProjectsView from '../views/ProjectsView.vue'
import FinanceView from '../views/FinanceView.vue'
import PurchasesView from '../views/PurchasesView.vue'
import InstrumentsView from '../views/InstrumentsView.vue'
import StockView from '../views/StockView.vue'
import AchievementsView from '../views/AchievementsView.vue'
import FilesView from '../views/FilesView.vue'
import AdminLicenseView from '../views/AdminLicenseView.vue'
import NotificationsView from '../views/NotificationsView.vue'
import AdminTenantView from '../views/AdminTenantView.vue'
import SystemView from '../views/SystemView.vue'
import { useSessionStore } from '../stores/session'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/login', name: 'login', component: LoginView },
    {
      path: '/',
      component: AppLayout,
      redirect: '/dashboard',
      children: [
        { path: 'dashboard', name: 'dashboard', component: DashboardView, meta: { title: 'M1 工作台', groupOnly: true } },
        { path: 'members', name: 'members', component: MembersView, meta: { title: 'M3 成员与日常', groupOnly: true } },
        { path: 'projects', name: 'projects', component: ProjectsView, meta: { title: 'M4 课题与进展', groupOnly: true } },
        { path: 'finance', name: 'finance', component: FinanceView, meta: { title: 'M5 经费与报销', groupOnly: true } },
        { path: 'purchases', name: 'purchases', component: PurchasesView, meta: { title: 'M6 采购管理', groupOnly: true } },
        { path: 'instruments', name: 'instruments', component: InstrumentsView, meta: { title: 'M7 仪器设备', groupOnly: true } },
        { path: 'stock', name: 'stock', component: StockView, meta: { title: 'M8 耗材与试剂', groupOnly: true } },
        { path: 'achievements', name: 'achievements', component: AchievementsView, meta: { title: 'M9 科研成果', groupOnly: true } },
        { path: 'files', name: 'files', component: FilesView, meta: { title: 'M2 共享文件', groupOnly: true } },
        { path: 'notifications', name: 'notifications', component: NotificationsView, meta: { title: 'M10 消息通知', groupOnly: true } },
        { path: 'system', name: 'system', component: SystemView, meta: { title: 'M12 系统设置与审计', groupOnly: true } },
        {
          path: 'admin/license',
          name: 'admin-license',
          component: AdminLicenseView,
          meta: { title: 'M11 离线授权与归档', allowSuperAdmin: true, roles: ['PI', 'GROUP_ADMIN', 'FINANCE_ADMIN'] }
        },
        {
          path: 'admin/tenant',
          name: 'admin-tenant',
          component: AdminTenantView,
          meta: { title: '租户初始化与用户管理', superAdminOnly: true }
        }
      ]
    }
  ]
})

router.beforeEach(async (to) => {
  const token = localStorage.getItem('lm_access_token')
  if (to.path !== '/login' && !token) {
    return '/login'
  }
  if (to.path === '/login') {
    return true
  }
  const session = useSessionStore()
  if (session.superAdmin) {
    if (to.meta?.groupOnly) {
      return '/admin/license'
    }
    return true
  }
  if (to.meta?.superAdminOnly) {
    return '/dashboard'
  }
  const allowedRoles = to.meta?.roles as string[] | undefined
  if (allowedRoles) {
    if (!session.roleCode) {
      try {
        await session.loadGroups()
      } catch {
        return '/dashboard'
      }
    }
    if (!session.roleCode || !allowedRoles.includes(session.roleCode)) {
      return '/dashboard'
    }
  }
  return true
})

export default router
