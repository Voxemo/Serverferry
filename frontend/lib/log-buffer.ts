/** Deploy output addressed by byte offset, so replayed and live chunks can overlap without duplicates. */
export interface LogBuffer {
  text: string
  /** Bytes received so far. */
  end: number
}

export const EMPTY_LOG: LogBuffer = { text: '', end: 0 }
const MAX_CHARS = 2_000_000

/** Returns null when bytes are missing between the buffer and the chunk. */
export function appendLog(buffer: LogBuffer, offset: number, text: string, endOffset?: number): LogBuffer | null {
  if (offset > buffer.end) return null
  const bytes = new TextEncoder().encode(text)
  const end = endOffset ?? offset + bytes.length
  if (end <= buffer.end) return buffer
  const fresh = offset === buffer.end ? text : new TextDecoder().decode(bytes.subarray(buffer.end - offset))
  const joined = buffer.text + fresh
  return { text: joined.length > MAX_CHARS ? joined.slice(-MAX_CHARS) : joined, end }
}
