import { defineStore } from 'pinia'
import type { GroupMembership } from '@labmanager/types'
import { http, setLicenseReadOnlyListener } from '../api/http'

export interface GroupRoleItem extends GroupMembership {
  roleName?: string
}

export const useSessionStore = defineStore('session', {
  state: () => ({
    accessToken: localStorage.getItem('lm_access_token') || '',
    refreshToken: localStorage.getItem('lm_refresh_token') || '',
    userId: Number(localStorage.getItem('lm_user_id') || 0),
    realName: localStorage.getItem('lm_real_name') || '',
    superAdmin: localStorage.getItem('lm_super_admin') === 'true',
    currentGroupId: Number(localStorage.getItem('lm_current_group_id') || 0),
    groups: [] as GroupRoleItem[],
    licenseReadOnly: false,
    licenseStatus: 'ACTIVE',
    licenseReason: ''
  }),
  getters: {
    currentMembership(state): GroupRoleItem | undefined {
      return state.groups.find((g) => g.groupId === state.currentGroupId)
    },
    roleCode(): string {
      return this.currentMembership?.roleCode || localStorage.getItem('lm_role_code') || ''
    },
    currentGroupName(): string {
      return this.currentMembership?.groupName || ''
    },
    isPI(): boolean {
      return this.roleCode === 'PI'
    },
    isGroupAdmin(): boolean {
      return this.roleCode === 'GROUP_ADMIN'
    },
    isFinanceAdmin(): boolean {
      return this.roleCode === 'FINANCE_ADMIN'
    },
    isMember(): boolean {
      return this.roleCode === 'MEMBER'
    },
    isApprover(): boolean {
      return ['PI', 'GROUP_ADMIN', 'FINANCE_ADMIN'].includes(this.roleCode)
    },
    canManageBudget(): boolean {
      return ['PI', 'FINANCE_ADMIN'].includes(this.roleCode)
    },
    canManageMember(): boolean {
      return ['PI', 'GROUP_ADMIN'].includes(this.roleCode)
    },
    canConfigureFlow(): boolean {
      return this.roleCode === 'PI'
    },
    canViewAudit(): boolean {
      return this.roleCode === 'PI'
    },
    canExportArchive(): boolean {
      return ['PI', 'GROUP_ADMIN'].includes(this.roleCode)
    }
  },
  actions: {
    bindLicenseInterceptor() {
      setLicenseReadOnlyListener((reason: string) => {
        this.licenseReadOnly = true
        this.licenseStatus = 'READ_ONLY'
        this.licenseReason = reason
      })
    },
    async refreshLicenseStatus() {
      try {
        const res: any = await http.get('/admin/license/status')
        const d = res.data || {}
        this.licenseStatus = d.status || 'UNLICENSED'
        this.licenseReadOnly = Boolean(d.readOnly ?? d.read_only)
        this.licenseReason = d.reason || ''
      } catch {
        // 未登录或网络异常时不阻断主流程
      }
    },
    async login(username: string, password: string) {
      this.bindLicenseInterceptor()
      const res: any = await http.post('/auth/login', { username, password })
      const data = res.data
      this.accessToken = data.accessToken
      this.refreshToken = data.refreshToken
      this.userId = Number(data.user?.id || data.userId || 0)
      this.realName = data.user?.realName || data.realName || username
      this.superAdmin = Boolean(data.user?.isSuperAdmin ?? data.superAdmin)

      localStorage.setItem('lm_access_token', this.accessToken)
      localStorage.setItem('lm_refresh_token', this.refreshToken)
      localStorage.setItem('lm_user_id', String(this.userId))
      localStorage.setItem('lm_real_name', this.realName)
      localStorage.setItem('lm_super_admin', String(this.superAdmin))

      if (!this.superAdmin) {
        if (Array.isArray(data.groups) && data.groups.length > 0) {
          this.groups = data.groups
          this.switchGroup(this.groups[0].groupId)
        } else {
          await this.loadGroups()
        }
      }
      await this.refreshLicenseStatus()
    },
    async loadGroups() {
      const res: any = await http.get('/auth/groups')
      this.groups = res.data || []
      if (this.groups.length > 0 && !this.groups.some((g) => g.groupId === this.currentGroupId)) {
        this.switchGroup(this.groups[0].groupId)
      }
    },
    switchGroup(groupId: number) {
      this.currentGroupId = groupId
      localStorage.setItem('lm_current_group_id', String(groupId))
      const m = this.groups.find((g) => g.groupId === groupId)
      if (m?.roleCode) {
        localStorage.setItem('lm_role_code', m.roleCode)
      }
      void this.refreshLicenseStatus()
    },
    async changePassword(oldPassword: string, newPassword: string) {
      const res: any = await http.post('/auth/change-password', { oldPassword, newPassword })
      const data = res.data || {}
      if (data.accessToken) {
        this.accessToken = data.accessToken
        this.refreshToken = data.refreshToken
        localStorage.setItem('lm_access_token', this.accessToken)
        localStorage.setItem('lm_refresh_token', this.refreshToken)
      }
    },
    async logout() {
      try {
        if (this.accessToken || this.refreshToken) {
          await http.post('/auth/logout', { refreshToken: this.refreshToken || null })
        }
      } finally {
        this.accessToken = ''
        this.refreshToken = ''
        this.userId = 0
        this.realName = ''
        this.superAdmin = false
        this.currentGroupId = 0
        this.groups = []
        this.licenseReadOnly = false
        this.licenseStatus = 'ACTIVE'
        this.licenseReason = ''
        for (const k of ['lm_access_token', 'lm_refresh_token', 'lm_user_id', 'lm_real_name', 'lm_super_admin', 'lm_current_group_id', 'lm_role_code']) {
          localStorage.removeItem(k)
        }
      }
    }
  }
})
