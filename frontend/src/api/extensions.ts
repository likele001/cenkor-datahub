import { http } from '@/api/http'

export interface ExtensionItem {
  key: string
  name: string
  version: string
  status: string
  fail_reason: string
  loaded: boolean
  dependencies: string[]
  hooks: string[]
  permissions: { code: string; name?: string }[]
  menus: unknown[]
  installed_at: string | null
  enabled_at: string | null
  /** 商业扩展标记：true 时加载/启用都要过授权闸门 */
  license_required?: boolean
}

/** 来自 /market/licenses：扩展授权记录与判定结果 */
export interface LicenseRow {
  app_key: string
  name: string
  status: string
  source: string
  license_key: string
  expires_at: string
  activated_at: string
  updated_at: string
  license_required: boolean
  granted: boolean
  days_left: number | null
  expiring: boolean
  reason: string
  installed_version: string
  installed_status: string
  loaded: boolean
}

export function listLicenses(): Promise<{ items: LicenseRow[]; total: number; expiring: LicenseRow[] }> {
  return http.get<{ items: LicenseRow[]; total: number; expiring: LicenseRow[] }>('/market/licenses')
}

export function listExtensions(status?: string): Promise<{ items: ExtensionItem[] }> {
  return http.get<{ items: ExtensionItem[] }>('/extensions', status ? { status } : undefined)
}

export function enableExtension(key: string): Promise<unknown> {
  return http.post<unknown>(`/extensions/${encodeURIComponent(key)}/enable`)
}

export function disableExtension(key: string): Promise<unknown> {
  return http.post<unknown>(`/extensions/${encodeURIComponent(key)}/disable`)
}

export function uninstallExtension(key: string, purge = false): Promise<unknown> {
  return http.del<unknown>(`/extensions/${encodeURIComponent(key)}`, {
    purge: purge ? 'true' : 'false'
  })
}

export function installExtension(file: File): Promise<unknown> {
  const form = new FormData()
  form.append('file', file)
  return http.post<unknown>('/extensions/install', form)
}
