import { LocalStorage } from 'quasar'

import type { AppLocale } from '@/i18n'

export const LOCALE_KEY = 'mockint.locale'

export function readLocale(): AppLocale {
  return LocalStorage.getItem(LOCALE_KEY) === 'ru-RU' ? 'ru-RU' : 'en-US'
}
