export type LiveHint =
  | { state: 'pending' | 'empty' | 'unavailable' }
  | { state: 'ready'; answer: string }

export function decodeLiveHint(payload: Uint8Array): LiveHint | undefined {
  try {
    const message: unknown = JSON.parse(new TextDecoder().decode(payload))
    if (!message || typeof message !== 'object' || !('state' in message)) return
    if (message.state === 'pending' || message.state === 'empty' || message.state === 'unavailable') {
      return { state: message.state }
    }
    if (message.state === 'ready' && 'answer' in message && typeof message.answer === 'string') {
      return { state: 'ready', answer: message.answer }
    }
  } catch {
    return
  }
}
