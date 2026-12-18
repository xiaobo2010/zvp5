export const ADMIN_MANAGE_SECTIONS = [
  'keys',
  'engines',
  'models',
  'quota-admin',
  'health',
  'logs',
  'monitor'
] as const

export type AdminManageSection = (typeof ADMIN_MANAGE_SECTIONS)[number]

export const DEFAULT_ADMIN_MANAGE_SECTION: AdminManageSection = 'keys'

export function isAdminManageSection(value: unknown): value is AdminManageSection {
  return (
    typeof value === 'string' &&
    (ADMIN_MANAGE_SECTIONS as readonly string[]).includes(value)
  )
}
