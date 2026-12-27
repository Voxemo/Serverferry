'use client'

import { useState } from 'react'
import { api } from '@/lib/api'
import { plural } from '@/lib/format'
import { keys, useResource } from '@/lib/resource'
import type { GitCommit } from '@/lib/types'
import { Button } from '../ui/button'
import { FileList } from './file-list'
import { CommitLine, GitError, Heading, Reading, type Place } from './parts'

const FIRST = 8

/** The commits of a pull or push, newest first. Each can be opened. */
export function CommitList({
  place,
  title,
  commits,
  total,
}: {
  place: Place
  title: string
  commits: GitCommit[]
  /** Set when there are more than the server lists. */
  total?: string
}) {
  const [all, setAll] = useState(false)
  const [open, setOpen] = useState<string[]>([])
  const shown = all ? commits : commits.slice(0, FIRST)
  return (
    <section>
      <Heading>{title}</Heading>
      <ul aria-label={title} className="border-t">
        {shown.map((commit) => {
          const expanded = open.includes(commit.sha)
          return (
            <li key={commit.sha} className="border-b py-1.5">
              <div className="flex items-start gap-2">
                <div className="min-w-0 flex-1">
                  <CommitLine commit={commit} />
                </div>
                <Button
                  size="sm"
                  variant="quiet"
                  aria-expanded={expanded}
                  onClick={() => setOpen(expanded ? open.filter((sha) => sha !== commit.sha) : [...open, commit.sha])}
                >
                  Changes<span className="sr-only"> of {commit.short}</span>
                </Button>
              </div>
              {expanded && (
                <div className="py-2 pl-3">
                  <CommitDetail place={place} commit={commit} />
                </div>
              )}
            </li>
          )
        })}
      </ul>
      {commits.length > shown.length && (
        <Button size="sm" className="mt-2" onClick={() => setAll(true)}>
          Show {plural(commits.length - shown.length, 'more commit')}
        </Button>
      )}
      {commits.length === shown.length && total && (
        <p className="pt-2 text-xs text-muted">
          Only the newest {commits.length} are listed, but all of them are included: {total}.
        </p>
      )}
    </section>
  )
}

/** The message and the files of one commit. */
export function CommitDetail({ place, commit }: { place: Place; commit: GitCommit }) {
  const cid = place.connection.id
  const detail = useResource(`${keys.gitRepo(cid, place.path)}commit/${commit.sha}`, () =>
    api.gitCommit(cid, place.path, commit.sha),
  )
  const { data, error } = detail
  if (!data) {
    return error ? (
      <GitError error={error} place={place} onRetry={() => void detail.reload()} />
    ) : (
      <Reading className="">Reading the commit</Reading>
    )
  }
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-3">
      {data.body.trim() && <p className="max-w-3xl whitespace-pre-wrap wrap-anywhere text-ink-2">{data.body.trim()}</p>}
      {data.files.length ? (
        <FileList
          place={place}
          label={`Files changed by ${commit.short}`}
          files={data.files}
          range={{ sha: commit.sha }}
          truncated={data.files_truncated}
        />
      ) : (
        <p className="text-muted">Git lists no changed files for this commit.</p>
      )}
    </div>
  )
}
