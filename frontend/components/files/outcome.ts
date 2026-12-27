import type { FileResult } from '@/lib/types'

/** What a copy, move, delete or restore did. */
export interface Outcome {
  results: FileResult[]
  /** What was wanted, for the heading when some did not work: "Move 3 items". */
  title: string
  /** What to say when everything worked. */
  done: string
  /** Offer to take it back out of the trash. */
  undo?: boolean
}
