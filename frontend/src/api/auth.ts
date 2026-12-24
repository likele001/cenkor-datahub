import { http } from '@/api/http'

export interface Profile {
  username: string
  display_name: string
  email: string
  phone: string
  roles: string[]
  permissions: string[]
  scopes: Record<string, string[]>
}

export interface ProfileUpdate {
  display_name: string
  email: string
  phone: string
}

export interface LoginResult {
  access_token: string
  token_type: string
  expires_in: number
  user: { username: string; display_name: string; is_superuser: boolean }
}

export function login(username: string, password: string): Promise<LoginResult> {
  return http.post<LoginResult>('/auth/login', { username, password }, true)
}

export function fetchMe(): Promise<Profile> {
  return http.get<Profile>('/auth/me', undefined, true)
}

export function logout(): Promise<null> {
  return http.post<null>('/auth/logout', undefined, true)
}

export function changePassword(oldPassword: string, newPassword: string): Promise<null> {
  return http.post<null>('/auth/password', {
    old_password: oldPassword,
    new_password: newPassword
  })
}

export function updateProfile(payload: ProfileUpdate): Promise<Profile> {
  return http.put<Profile>('/auth/profile', payload)
}
