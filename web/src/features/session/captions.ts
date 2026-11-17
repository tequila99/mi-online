/** Live subtitles: the agent streams transcription as text streams, one per segment. */

export interface Caption {
  /** The LiveKit segment id; later chunks of the same segment replace the earlier text. */
  id: string
  who: 'you' | 'interviewer'
  text: string
  final: boolean
}

/** Insert or update a caption, keeping only the latest `max` lines in arrival order. */
export function upsertCaption(list: readonly Caption[], incoming: Caption, max = 4): Caption[] {
  const index = list.findIndex((c) => c.id === incoming.id)
  const next =
    index === -1 ? [...list, incoming] : list.map((c, i) => (i === index ? incoming : c))
  return next.slice(-max)
}

export type RequestKind = 'repeat' | 'simplify'

/** The payload of the RPC the agent understands (see mockint.agent.controls). */
export function requestPayload(kind: RequestKind): string {
  return JSON.stringify({ kind })
}
