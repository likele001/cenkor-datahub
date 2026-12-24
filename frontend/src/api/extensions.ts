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
