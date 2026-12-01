import { defineConfigWithVueTs, vueTsConfigs } from '@vue/eslint-config-typescript'
import pluginVue from 'eslint-plugin-vue'

const usePlatform = 'Telegram APIs are reachable only through @/platform (ADR-001 R10).'
const telegramSyntax = [
  { selector: "MemberExpression[property.name='Telegram']", message: usePlatform },
  { selector: "MemberExpression[property.value='Telegram']", message: usePlatform },
  { selector: "Property[key.name='Telegram']", message: usePlatform },
]
const sdkImport = { selector: 'ImportExpression[source.value=/^@tma[.]js/]', message: usePlatform }

export default defineConfigWithVueTs(
  { ignores: ['dist/**', 'node_modules/**', '.quasar/**', 'src/api/schema.d.ts'] },
  pluginVue.configs['flat/recommended'],
  vueTsConfigs.recommended,
  {
    rules: {
      // Template layout is a formatter's job; Quasar templates have many attributes per tag.
      'vue/max-attributes-per-line': 'off',
      'vue/singleline-html-element-content-newline': 'off',
      'vue/html-self-closing': 'off',
      'vue/html-closing-bracket-newline': 'off',
      'vue/html-indent': 'off',
      'vue/multiline-html-element-content-newline': 'off',
      // The core must not touch Telegram directly, however it is spelled.
      'no-restricted-globals': ['error', { name: 'Telegram', message: usePlatform }],
      'no-restricted-syntax': ['error', ...telegramSyntax, sdkImport],
      'no-restricted-imports': [
        'error',
        { patterns: [{ group: ['@telegram-apps/*', '@twa-dev/*', '@tma.js/*'], message: usePlatform }] },
      ],
    },
  },
  {
    files: ['**/*.test.ts'],
    rules: { 'no-restricted-imports': 'off', 'no-restricted-syntax': ['error', ...telegramSyntax] },
  },
  {
    // Only the Telegram adapter loads the SDK; the rest of the platform layer stays SDK-free.
    files: ['src/platform/**'],
    rules: { 'no-restricted-globals': 'off', 'no-restricted-syntax': ['error', sdkImport] },
  },
  {
    files: ['src/platform/telegram.ts', 'src/platform/**/*.test.ts'],
    rules: { 'no-restricted-imports': 'off', 'no-restricted-syntax': 'off' },
  },
)
