import { createI18n } from 'vue-i18n'

import enUS from './en-US'
import ruRU from './ru-RU'

export type MessageSchema = typeof enUS
export type AppLocale = 'en-US' | 'ru-RU'

const dateTime: Intl.DateTimeFormatOptions = {
  day: 'numeric',
  month: 'long',
  hour: '2-digit',
  minute: '2-digit',
}

export const i18n = createI18n({
  legacy: false,
  locale: 'en-US' as AppLocale,
  fallbackLocale: 'en-US',
  messages: { 'en-US': enUS, 'ru-RU': ruRU },
  datetimeFormats: {
    'en-US': { dateTime },
    'ru-RU': { dateTime },
  },
})
