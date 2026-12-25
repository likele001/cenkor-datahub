import type { IconName } from './icons'

export interface SelectOption {
  label: string
  value: string | number
  disabled?: boolean
}

export interface TabItem {
  key: string
  label: string
  count?: string | number
  disabled?: boolean
}

export interface DropdownItem {
  key: string
  label: string
  icon?: IconName
  danger?: boolean
  disabled?: boolean
  separatorBefore?: boolean
}

export type BadgeTone = 'ok' | 'warn' | 'danger' | 'info' | 'neutral' | 'cdc'
