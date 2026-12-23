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

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/login', name: 'login', component: LoginView },
    {
      path: '/',
      component: AppLayout,
      redirect: '/dashboard',
      children: [
        { path: 'dashboard', name: 'dashboard', component: DashboardView, meta: { title: '工作台' } },
        { path: 'members', name: 'members', component: MembersView, meta: { title: '成员与日常' } },
        { path: 'projects', name: 'projects', component: ProjectsView, meta: { title: '课题与进展' } },
        { path: 'finance', name: 'finance', component: FinanceView, meta: { title: '经费与报销' } },
        { path: 'purchases', name: 'purchases', component: PurchasesView, meta: { title: '采购管理' } },
        { path: 'instruments', name: 'instruments', component: InstrumentsView, meta: { title: '仪器设备' } },
        { path: 'stock', name: 'stock', component: StockView, meta: { title: '耗材与试剂' } },
        { path: 'achievements', name: 'achievements', component: AchievementsView, meta: { title: '科研成果' } },
        { path: 'files', name: 'files', component: FilesView, meta: { title: '共享文件' } },
        { path: 'admin/license', name: 'admin-license', component: AdminLicenseView, meta: { title: '授权与归档' } }
      ]
    }
  ]
})

router.beforeEach((to) => {
  const token = localStorage.getItem('lm_access_token')
  if (to.path !== '/login' && !token) {
    return '/login'
  }
  return true
})

export default router
