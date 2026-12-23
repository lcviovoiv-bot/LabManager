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
    realName: localStorage.getItem('lm_real_name') || '',
    superAdmin: localStorage.getItem('lm_super_admin') === 'true',
    currentGroupId: Number(localStorage.getItem('lm_current_group_id') || 0),
    groups: [] as GroupRoleItem[],
    licenseReadOnly: false,
    licenseStatus: 'ACTIVE',
    licenseReason: ''
  }),
  actions: {
    bindLicenseInterceptor() {
      setLicenseReadOnlyListener((reason: string) => {
        this.licenseReadOnly = true
        this.licenseStatus = 'READ_ONLY'
        this.licenseReason = reason
      })
    },
    async login(username: string, password: string) {
      this.bindLicenseInterceptor()
      const res: any = await http.post('/auth/login', { username, password })
      const data = res.data
      this.accessToken = data.accessToken
      this.refreshToken = data.refreshToken
      this.realName = data.user?.realName || data.realName || username
      this.superAdmin = Boolean(data.user?.isSuperAdmin ?? data.superAdmin)

      localStorage.setItem('lm_access_token', this.accessToken)
      localStorage.setItem('lm_refresh_token', this.refreshToken)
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
    },
    async logout() {
      try {
        if (this.refreshToken) {
          await http.post('/auth/logout', { refreshToken: this.refreshToken })
        }
      } finally {
        this.accessToken = ''
        this.refreshToken = ''
        this.realName = ''
        this.superAdmin = false
        this.currentGroupId = 0
        this.groups = []
        this.licenseReadOnly = false
        this.licenseReason = ''
        localStorage.clear()
      }
    }
  }
})
