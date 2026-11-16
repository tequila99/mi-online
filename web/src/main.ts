import { createPinia } from 'pinia'
import { createApp } from 'vue'

import App from './App.vue'
import { detectPlatform } from './platform'
import { router } from './router'

const platform = detectPlatform()

createApp(App).use(createPinia()).use(router).provide('platform', platform).mount('#app')
platform.ready()
