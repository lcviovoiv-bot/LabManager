<template>
  <div class="lm-login-page">
    <button
      type="button"
      class="lm-login-theme-btn"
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

    <main class="lm-login-card">
      <section class="lm-login-brand" aria-label="系统简介">
        <div class="lm-login-mark-row">
          <svg viewBox="0 0 40 40" width="40" height="40" fill="none" aria-hidden="true">
            <rect width="40" height="40" rx="9" fill="var(--lm-accent)" />
            <path d="M15.5 10h9M17.5 10v7.8l-5.7 10.3a2.4 2.4 0 0 0 2.1 3.6h12.2a2.4 2.4 0 0 0 2.1-3.6L22.5 17.8V10" stroke="var(--lm-accent-on)" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" />
            <path d="M13 25.5h14" stroke="var(--lm-accent-on)" stroke-width="2" stroke-linecap="round" stroke-dasharray="2.5 3" />
          </svg>
          <div>
            <h1 class="lm-login-title">LabManager</h1>
            <p class="lm-login-sub">高校课题组科研全流程管理平台</p>
          </div>
        </div>

        <ul class="lm-login-features" role="list">
          <li>
            <span class="lm-feat-icon" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />
              </svg>
            </span>
            <span>课题组数据隔离与多角色协作</span>
          </li>
          <li>
            <span class="lm-feat-icon" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                <rect x="2" y="5" width="20" height="14" rx="2" />
                <path d="M2 10h20" />
              </svg>
            </span>
            <span>三态预算闭环与数电票核销</span>
          </li>
          <li>
            <span class="lm-feat-icon" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                <rect x="3" y="11" width="18" height="10" rx="2" />
                <path d="M7 11V7a5 5 0 0 1 10 0v4" />
              </svg>
            </span>
            <span>纯内网私有化部署与离线授权</span>
          </li>
        </ul>

        <p class="lm-login-foot">V2.0 · 校园网及 VPN 内网访问</p>
      </section>

      <section class="lm-login-form-pane" aria-labelledby="lm-login-heading">
        <h2 id="lm-login-heading" class="lm-form-heading">内网账号登录</h2>
        <p class="lm-form-desc">使用学院或课题组分配的工号 / 学号登录</p>

        <el-form :model="form" label-position="top" class="lm-login-form" @submit.prevent="onSubmit">
          <el-form-item label="工号 / 学号">
            <el-input
              v-model="form.username"
              size="large"
              placeholder="请输入账号"
              autocomplete="username"
            />
          </el-form-item>
          <el-form-item label="密码">
            <el-input
              v-model="form.password"
              type="password"
              size="large"
              show-password
              placeholder="请输入密码"
              autocomplete="current-password"
            />
          </el-form-item>
          <el-button
            type="primary"
            size="large"
            native-type="submit"
            :loading="loading"
            class="lm-submit-btn"
          >
            登录内网平台
          </el-button>
        </el-form>
      </section>
    </main>
  </div>
</template>

<script setup lang="ts">
import { reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { useTheme } from '../composables/useTheme'
import { useSessionStore } from '../stores/session'

const router = useRouter()
const session = useSessionStore()
const { isDark, themeLabel, toggleTheme } = useTheme()

const loading = ref(false)
const form = reactive({ username: '', password: '' })

async function onSubmit() {
  if (!form.username || !form.password) {
    ElMessage.warning('请输入账号和密码')
    return
  }
  loading.value = true
  try {
    await session.login(form.username, form.password)
    router.replace(session.superAdmin ? '/admin/license' : '/dashboard')
  } catch (err: any) {
    ElMessage.error(err?.response?.data?.message || '登录失败')
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.lm-login-page {
  position: relative;
  min-height: 100vh;
  min-height: 100dvh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background-color: var(--lm-bg-canvas);
  background-image:
    linear-gradient(to right, var(--lm-border-subtle) 1px, transparent 1px),
    linear-gradient(to bottom, var(--lm-border-subtle) 1px, transparent 1px);
  background-size: 40px 40px;
}

.lm-login-theme-btn {
  position: fixed;
  top: 16px;
  right: 16px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 36px;
  height: 36px;
  border: 1px solid var(--lm-border-subtle);
  border-radius: var(--lm-radius-control);
  background-color: var(--lm-bg-surface);
  color: var(--lm-text-secondary);
  cursor: pointer;
  transition: background-color var(--lm-dur) var(--lm-ease),
    border-color var(--lm-dur) var(--lm-ease),
    color var(--lm-dur) var(--lm-ease);
}

.lm-login-theme-btn:hover {
  background-color: var(--lm-bg-subtle);
  border-color: var(--lm-border-strong);
  color: var(--lm-text-primary);
}

.lm-login-card {
  display: grid;
  grid-template-columns: minmax(0, 1.05fr) minmax(0, 1fr);
  width: 100%;
  max-width: 880px;
  border: 1px solid var(--lm-border-subtle);
  border-radius: var(--lm-radius-dialog);
  background-color: var(--lm-bg-surface);
  overflow: hidden;
}

.lm-login-brand {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 32px;
  padding: 36px 34px;
  background-color: var(--lm-accent-tint);
  border-right: 1px solid var(--lm-border-subtle);
}

.lm-login-mark-row {
  display: flex;
  align-items: center;
  gap: 14px;
}

.lm-login-title {
  margin: 0;
  font-size: 1.625rem;
  font-weight: 700;
  letter-spacing: -0.03em;
  line-height: 1.15;
  color: var(--lm-text-primary);
}

.lm-login-sub {
  margin: 4px 0 0;
  font-size: var(--lm-text-body);
  color: var(--lm-text-secondary);
}

.lm-login-features {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.lm-login-features li {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: var(--lm-text-body);
  color: var(--lm-text-secondary);
  font-weight: 500;
}

.lm-feat-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  border-radius: var(--lm-radius-control);
  background-color: var(--lm-bg-surface);
  border: 1px solid var(--lm-accent-border);
  color: var(--lm-accent);
  flex-shrink: 0;
}

.lm-login-foot {
  margin: 0;
  font-size: var(--lm-text-sm);
  color: var(--lm-text-muted);
}

.lm-login-form-pane {
  display: flex;
  flex-direction: column;
  justify-content: center;
  padding: 36px 34px;
}

.lm-form-heading {
  margin: 0;
  font-size: 1.25rem;
  font-weight: 600;
  letter-spacing: -0.015em;
  color: var(--lm-text-primary);
}

.lm-form-desc {
  margin: 6px 0 24px;
  font-size: var(--lm-text-sm);
  color: var(--lm-text-muted);
}

.lm-login-form {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.lm-submit-btn {
  width: 100%;
  margin-top: 8px;
}

@media (max-width: 820px) {
  .lm-login-page {
    padding: 16px;
  }

  .lm-login-card {
    grid-template-columns: minmax(0, 1fr);
    max-width: 440px;
  }

  .lm-login-brand {
    padding: 24px;
    gap: 20px;
    border-right: none;
    border-bottom: 1px solid var(--lm-border-subtle);
  }

  .lm-login-features {
    gap: 10px;
  }

  .lm-login-form-pane {
    padding: 24px;
  }
}
</style>
