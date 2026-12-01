import { nextTick, onScopeDispose, shallowReactive, watchEffect } from 'vue'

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
    // A route change unmounts the old page before the new one claims the button.
    // Hide only if nobody claims it, so Telegram never sees a hide/show pair.
    if (!owners.length) void nextTick(() => { if (!owners.length) platform.primaryAction.set(null) })
  })
  return { inline: false }
}
