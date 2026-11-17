import { defineBoot } from '#q-app'
import mdi from 'quasar/icon-set/svg-mdi-v7'

// SVG icons from @mdi/js: no icon font is loaded (ADR-002).
export default defineBoot(({ app }) => {
  app.config.globalProperties.$q.iconSet.set(mdi)
})
