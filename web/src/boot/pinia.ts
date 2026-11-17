import { defineBoot } from '#q-app'
import { createPinia } from 'pinia'

// Installed by hand, as in the reference repo: Pinia must exist before any boot file uses a store.
export default defineBoot(({ app }) => {
  app.use(createPinia())
})
