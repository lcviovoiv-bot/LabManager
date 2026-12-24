export interface ApiResponse<T = unknown> {
  code: number;
  message: string;
  data: T;
}

export interface UserSummary {
  id: number;
  username: string;
  realName: string;
  isSuperAdmin: boolean;
}

export interface GroupMembership {
  groupId: number;
  groupCode: string;
  groupName: string;
  roleCode: "PI" | "GROUP_ADMIN" | "MEMBER" | "FINANCE_ADMIN" | string;
  roleName?: string;
}

export interface LoginPayload {
  accessToken: string;
  refreshToken: string;
  expiresIn: number;
  user: UserSummary;
  groups: GroupMembership[];
}

export interface LicenseStatus {
  status:
    | "ACTIVE"
    | "GRACE_PERIOD"
    | "NOT_YET_VALID"
    | "READ_ONLY"
    | "UNLICENSED"
    | "CLOCK_ROLLBACK"
    | "INVALID"
    | string;
  read_only: boolean;
  readOnly?: boolean;
  reason: string;
  license_id?: string | null;
  licenseId?: string | null;
  institution_name?: string | null;
  instanceName?: string | null;
  expire_at?: string | null;
  validUntil?: string | null;
  daysRemaining?: number;
  max_groups?: number | null;
  maxGroups?: number | null;
  max_users?: number | null;
  maxUsers?: number | null;
}
