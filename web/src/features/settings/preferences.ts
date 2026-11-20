import { LocalStorage } from 'quasar'

import type { Schemas } from '@/api/client'
import type { AppLocale } from '@/i18n'

export const LOCALE_KEY = 'mockint.locale'
export const VOICE_KEY = 'mockint.interviewerVoice'

export type InterviewerVoice = Schemas['InterviewerVoice']

export function readLocale(): AppLocale {
  return LocalStorage.getItem(LOCALE_KEY) === 'ru-RU' ? 'ru-RU' : 'en-US'
}

export function readVoice(): InterviewerVoice | null {
  const voice = LocalStorage.getItem(VOICE_KEY)
  switch (voice) {
    case 'american_female':
    case 'american_male':
    case 'british_female':
    case 'british_male':
      return voice
    default:
      return null
  }
}
