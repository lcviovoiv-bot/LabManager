import axios, { AxiosError, AxiosInstance, InternalAxiosRequestConfig } from "axios";
import type { ApiResponse } from "@labmanager/types";

export interface AuthStorageAdapter {
  getAccessToken: () => string | null;
  getRefreshToken: () => string | null;
  getGroupId: () => string | number | null;
  setTokens: (accessToken: string, refreshToken?: string) => void;
  clearAuth: () => void;
  onLicenseReadOnly?: (reason: string) => void;
}

interface RetriableConfig extends InternalAxiosRequestConfig {
  _retry?: boolean;
}

export function getApiErrorMessage(err: unknown, fallback = "操作失败，请稍后重试"): string {
  const e = err as AxiosError<ApiResponse> | undefined;
  const msg = e?.response?.data?.message;
  if (typeof msg === "string" && msg.trim()) return msg;
  if (e?.message) return e.message;
  return fallback;
}

export function createApiClient(adapter: AuthStorageAdapter, baseURL = "/api/v1") {
  const http: AxiosInstance = axios.create({
    baseURL,
    timeout: 20000,
  });

  let isRefreshing = false;
  let pendingQueue: Array<{
    resolve: (token: string) => void;
    reject: (err: unknown) => void;
  }> = [];

  const flushQueue = (error: unknown, token: string | null) => {
    pendingQueue.forEach((p) => {
      if (error || !token) {
        p.reject(error);
      } else {
        p.resolve(token);
      }
    });
    pendingQueue = [];
  };

  http.interceptors.request.use((config) => {
    const token = adapter.getAccessToken();
    if (token) {
      config.headers.Authorization = `Bearer ${token}`;
    }
    const groupId = adapter.getGroupId();
    if (groupId !== null && groupId !== undefined && String(groupId).trim() !== "") {
      config.headers["X-Group-Id"] = String(groupId);
    }
    return config;
  });

  http.interceptors.response.use(
    (response) => response,
    async (error: AxiosError<ApiResponse>) => {
      const status = error.response?.status;
      const body = error.response?.data;
      const originalConfig = error.config as RetriableConfig | undefined;

      // 423 Locked (42301) -> License read-only downgrade banner
      if (status === 423 || body?.code === 42301) {
        adapter.onLicenseReadOnly?.(body?.message || "离线授权已过期或处于只读保护模式");
        return Promise.reject(error);
      }

      // 401 Unauthorized -> automatic refresh-token retry queue
      if (
        status === 401 &&
        originalConfig &&
        !originalConfig._retry &&
        !originalConfig.url?.includes("/auth/login") &&
        !originalConfig.url?.includes("/auth/refresh") &&
        !originalConfig.url?.includes("/auth/logout")
      ) {
        const refreshToken = adapter.getRefreshToken();
        if (!refreshToken) {
          adapter.clearAuth();
          return Promise.reject(error);
        }

        if (isRefreshing) {
          originalConfig._retry = true;
          return new Promise((resolve, reject) => {
            pendingQueue.push({
              resolve: (newToken: string) => {
                originalConfig.headers.Authorization = `Bearer ${newToken}`;
                resolve(http(originalConfig));
              },
              reject,
            });
          });
        }

        originalConfig._retry = true;
        isRefreshing = true;

        try {
          const resp = await axios.post<ApiResponse<{ accessToken: string; refreshToken: string }>>(
            `${baseURL}/auth/refresh`,
            { refreshToken },
            { timeout: 15000 }
          );
          const payload = resp.data?.data;
          const accessToken = payload?.accessToken;
          const nextRefresh = payload?.refreshToken;
          if (!accessToken || typeof accessToken !== "string") {
            throw new Error("Empty accessToken from refresh endpoint");
          }
          adapter.setTokens(accessToken, nextRefresh);
          flushQueue(null, accessToken);
          originalConfig.headers.Authorization = `Bearer ${accessToken}`;
          return http(originalConfig);
        } catch (refreshErr) {
          flushQueue(refreshErr, null);
          adapter.clearAuth();
          return Promise.reject(refreshErr);
        } finally {
          isRefreshing = false;
        }
      }

      return Promise.reject(error);
    }
  );

  /**
   * Authenticated Blob downloader (replaces window.open which loses Authorization & X-Group-Id headers).
   */
  async function downloadWithAuth(url: string, fallbackFilename = "export.csv"): Promise<void> {
    const normalizedUrl = url.startsWith("/api/v1") ? url.slice("/api/v1".length) : url;
    const response = await http.get<Blob>(normalizedUrl, { responseType: "blob" });
    const disposition = response.headers["content-disposition"] || "";
    const match = /filename\*?=(?:UTF-8''|")?([^";]+)/i.exec(disposition);
    let filename = fallbackFilename;
    if (match && match[1]) {
      const raw = match[1].replace(/"/g, "");
      try {
        filename = decodeURIComponent(raw);
      } catch {
        filename = raw;
      }
    }

    const blobUrl = URL.createObjectURL(response.data);
    try {
      const link = document.createElement("a");
      link.href = blobUrl;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
    } finally {
      // Delay revocation so browsers that open the blob asynchronously can finish reading it
      setTimeout(() => URL.revokeObjectURL(blobUrl), 2000);
    }
  }

  return { http, downloadWithAuth };
}

/**
 * Normalize backend LicenseStatus payload into canonical camelCase fields.
 */
export function normalizeLicenseStatus(raw: Record<string, any> | null | undefined) {
  const d = raw || {};
  return {
    status: String(d.status ?? "UNACTIVATED"),
    readOnly: Boolean(d.readOnly ?? d.read_only ?? false),
    reason: String(d.reason ?? ""),
    licenseId: d.licenseId ?? d.license_id ?? null,
    instanceName: d.instanceName ?? d.institution_name ?? null,
    validUntil: d.validUntil ?? d.expire_at ?? null,
    daysRemaining: typeof d.daysRemaining === "number" ? d.daysRemaining : null,
    maxGroups: d.maxGroups ?? d.max_groups ?? null,
    maxUsers: d.maxUsers ?? d.max_users ?? null,
  };
}
