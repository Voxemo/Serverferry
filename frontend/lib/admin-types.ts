// Mirrors the admin part of backend/app/schemas.py. Change both together.
import type { AuditEntry, Deployment, Environment, MappingSource, TagSource } from './types'

export type CloseReason =
  | 'user'
  | 'idle'
  | 'tab_closed'
  | 'connection_lost'
  | 'admin'
  | 'login_failed'
  | 'login_cancelled'
  | 'app_stopped'

export interface AdminSession {
  username: string
  expires_at: string
  default_password: boolean
}

export interface SshSessionEntry {
  id: string
  host: string
  host_key: string
  label: string | null
  environment: Environment
  nickname: string | null
  ssh_user: string
  source_ip: string | null
  user_agent: string | null
  opened_at: string
  connected_at: string | null
  last_activity_at: string | null
  closed_at: string | null
  close_reason: CloseReason | null
  error_code: string | null
  terminals_opened: number
  deployments: number
}

export interface Page<T> {
  items: T[]
  total: number
}

export interface AdminAuditEntry extends AuditEntry {
  host_key: string | null
}

export interface AdminDeployment extends Deployment {
  host_key: string
  label: string | null
}

export interface PersonUsage {
  nickname: string | null
  ssh_user: string
  sessions: number
  failed_logins: number
  connected_seconds: number
  deployments: number
  servers: number
  last_seen_at: string
}

export interface InstanceUsage {
  host: string
  host_key: string
  label: string | null
  environment: Environment
  sessions: number
  failed_logins: number
  deployments: number
  failed_deployments: number
  open_now: number
  last_accessed_at: string | null
}

export interface DayUsage {
  /** YYYY-MM-DD, UTC */
  day: string
  sessions: number
  failed_logins: number
  deployments: number
  failed_deployments: number
}

export interface UsageReport {
  days: DayUsage[]
  people: PersonUsage[]
  instances: InstanceUsage[]
  closed_by: Partial<Record<CloseReason, number>>
}

export interface AdminInstance {
  host: string
  port: number
  ip: string | null
  label: string | null
  environment: Environment
  location: string | null
  notes: string | null
  default_username: string | null
  project_dir: string | null
  env_path: string | null
  compose_file: string | null
  project_name: string | null
  registered: boolean
  enabled: boolean
  last_username: string | null
  last_connected_at: string | null
  host_fingerprint: string | null
  open_now: number
}

export interface AdminInstanceRequest {
  label: string | null
  environment: Environment
  location: string | null
  notes: string | null
  default_username: string | null
  project_dir: string | null
  env_path: string | null
  compose_file: string | null
  project_name: string | null
  enabled: boolean
}

/** One service as its compose file has it, and the own mapping that replaces it. */
export interface FoundMapping {
  name: string
  tag_source: TagSource
  env_var: string | null
  image_line: string | null
  repo: string | null
  mapping: MappingSource
  mapping_id: number | null
  own_repo: string | null
}

export interface FoundProject {
  host_key: string
  working_dir: string
  project: string
  config_files: string[]
  /** The last time someone opened it. */
  seen_at: string
  services: FoundMapping[]
}

export interface AdminMapping {
  id: number
  /** "ip:port", or "" for every server. */
  host_key: string
  /** "" for every project. */
  working_dir: string
  env_var: string
  repo: string
  service_name: string | null
  display_name: string | null
  updated_at: string
}

export type AdminMappingRequest = Omit<AdminMapping, 'id' | 'updated_at'>

export interface RuntimeSettings {
  idle_timeout_minutes: number
  session_grace_minutes: number
  login_failure_limit: number
  login_failure_window_minutes: number
  only_registered_instances: boolean
  require_name: boolean
  retention_days: number
  default_project_name: string
}

export interface AdminUser {
  user_id: string
  display_name: string | null
  enabled: boolean
  must_change_password: boolean
  created_at: string
  updated_at: string
  last_login_at: string | null
  active_sessions: number
}

export interface AdminUserCreateRequest {
  user_id: string
  display_name: string | null
  password: string
  must_change_password: boolean
}

export interface AdminUserUpdateRequest {
  display_name?: string | null
  enabled?: boolean
  must_change_password?: boolean
}

export interface AdminUserPasswordRequest {
  new_password: string
  must_change_password: boolean
}

export const ENV_VAR_PATTERN = /^[A-Za-z_][A-Za-z0-9_.-]*$/
export const SERVICE_PATTERN = /^[a-zA-Z0-9][a-zA-Z0-9._-]*$/
export const USER_ID_PATTERN = /^[A-Za-z0-9][A-Za-z0-9_.-]{1,39}$/
