import { createApiClient, getApiErrorMessage } from '@labmanager/api'

type LicenseListener = (reason: string) => void
let licenseListener: LicenseListener | null = null
type AuthClearedListener = () => void
let authClearedListener: AuthClearedListener | null = null

export function setH5LicenseReadOnlyListener(fn: LicenseListener) {
  licenseListener = fn
}

export function setH5AuthClearedListener(fn: AuthClearedListener) {
  authClearedListener = fn
}

const client = createApiClient({
  getAccessToken: () => localStorage.getItem('lm_access_token'),
  getRefreshToken: () => localStorage.getItem('lm_refresh_token'),
  getGroupId: () => localStorage.getItem('lm_current_group_id'),
  setTokens: (accessToken, refreshToken) => {
    localStorage.setItem('lm_access_token', accessToken)
    if (refreshToken) {
      localStorage.setItem('lm_refresh_token', refreshToken)
    }
  },
  clearAuth: () => {
    for (const k of ['lm_access_token', 'lm_refresh_token', 'lm_user_id', 'lm_real_name', 'lm_super_admin', 'lm_current_group_id', 'lm_role_code']) {
      localStorage.removeItem(k)
    }
    authClearedListener?.()
  },
  onLicenseReadOnly: (reason) => {
    licenseListener?.(reason)
  }
})

client.http.interceptors.response.use((resp) => {
  if (resp.config.responseType === 'blob') {
    return resp
  }
  return resp.data
})

export const http = client.http
export const downloadWithAuth = client.downloadWithAuth
export const getErrorMessage = getApiErrorMessage
