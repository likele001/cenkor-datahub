import { http } from '@/api/http'

export interface UserItem {
  id: number
  username: string
  display_name: string
  email: string
  phone: string
  status: string
  is_superuser: boolean
  roles: string[]
  last_login_at: string | null
  created_at: string | null
}

export interface RoleItem {
  code: string
  name: string
  description: string
  is_builtin: boolean
  permissions: string[]
}

export function listUsers(page = 1, pageSize = 20): Promise<{
  items: UserItem[]
  total: number
  page: number
  page_size: number
}> {
  return http.get('/users', { page, page_size: pageSize })
}

export function listRoles(): Promise<{
  items: RoleItem[]
  permissions: { code: string; name: string; domain: string; owner_ext: string }[]
}> {
  return http.get('/roles')
}
