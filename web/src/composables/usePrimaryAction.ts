import { onScopeDispose, shallowReactive, watchEffect } from 'vue'

import type { Platform, PrimaryAction } from '@/platform'
import { usePlatform } from './platform'

type ActionSource = () => PrimaryAction | null
const stacks = new WeakMap<Platform, ActionSource[]>()

export function usePrimaryAction(source: ActionSource): { inline: boolean } {
  const platform = usePlatform()
  if (!platform.primaryAction.available) return { inline: true }

  let stack = stacks.get(platform)
  if (!stack) {
    stack = shallowReactive<ActionSource[]>([])
    stacks.set(platform, stack)
  }
  const owners = stack
  owners.push(source)
  watchEffect(() => {
    if (owners.at(-1) !== source) return
    const action = source()
    platform.primaryAction.set(action && {
      ...action,
      onClick() {
        platform.haptics.impact('light')
        action.onClick()
      },
    })
  })
  onScopeDispose(() => {
    owners.splice(owners.indexOf(source), 1)
    if (!owners.length) platform.primaryAction.set(null)
  })
  return { inline: false }
}
