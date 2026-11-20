import { defineBoot } from '#q-app'
import { LocalStorage, Quasar } from 'quasar'
import enUS from 'quasar/lang/en-US'
import ru from 'quasar/lang/ru'
import { watch } from 'vue'

import { LOCALE_KEY, readLocale } from '@/features/settings/preferences'
import { i18n } from '@/i18n'

export default defineBoot(({ app }) => {
  i18n.global.locale.value = readLocale()
  app.use(i18n)
  watch(i18n.global.locale, (locale) => {
    LocalStorage.set(LOCALE_KEY, locale)
    Quasar.lang.set(locale === 'ru-RU' ? ru : enUS)
    document.documentElement.lang = locale
  }, { immediate: true })
})
