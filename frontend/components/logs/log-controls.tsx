'use client'

import { useState } from 'react'
import { LINE_CHOICES, MAX_LINES, SINCE_CHOICES, type LogOptions } from '@/lib/log-options'
import { tip } from '@/lib/tip'
import { Button } from '../ui/button'
import { Checkbox, inputClass, Select } from '../ui/field'
import { Segmented } from '../ui/segmented'

const ENDS = [
  { id: 'tail', label: 'Last lines' },
  { id: 'head', label: 'First lines' },
] as const

/** Which part of the log to read, from which end, and whether to keep following it. */
export function LogControls({
  options,
  wrap,
  onChange,
  onWrap,
  onReload,
}: {
  options: LogOptions
  wrap: boolean
  onChange: (next: Partial<LogOptions>) => void
  onWrap: (wrap: boolean) => void
  onReload: () => void
}) {
  const listed = LINE_CHOICES.includes(options.lines)
  const [custom, setCustom] = useState(!listed)

  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
      <div className="flex items-center gap-1.5">
        <Segmented
          label="Which end of the log"
          name="log-end"
          value={options.mode}
          options={ENDS}
          onChange={(mode) => onChange({ mode, follow: mode === 'tail' })}
        />
        <Select
          aria-label="How many lines"
          value={custom ? 'custom' : options.lines}
          onChange={(event) => {
            const own = event.target.value === 'custom'
            setCustom(own)
            if (!own) onChange({ lines: Number(event.target.value) })
          }}
        >
          {LINE_CHOICES.map((count) => (
            <option key={count} value={count}>
              {count.toLocaleString()} lines
            </option>
          ))}
          <option value="custom">Other number</option>
        </Select>
        {custom && (
          <input
            type="number"
            aria-label={`Number of lines, up to ${MAX_LINES.toLocaleString()}`}
            {...tip(`Up to ${MAX_LINES.toLocaleString()}. Export gives the whole log.`)}
            min={1}
            max={MAX_LINES}
            defaultValue={options.lines}
            autoFocus={listed}
            onKeyDown={(event) => event.key === 'Enter' && event.currentTarget.blur()}
            onBlur={(event) => {
              const lines = Math.round(Number(event.target.value))
              const valid = Math.min(MAX_LINES, Math.max(1, lines || options.lines))
              event.target.value = String(valid)
              if (valid !== options.lines) onChange({ lines: valid })
            }}
            className={`${inputClass} h-7! w-20! font-mono`}
          />
        )}
      </div>
      <Select
        aria-label="From when"
        value={options.since}
        onChange={(event) => onChange({ since: event.target.value })}
      >
        {SINCE_CHOICES.map(([value, label]) => (
          <option key={value} value={value}>
            {label}
          </option>
        ))}
      </Select>
      {options.mode === 'tail' && (
        <label className="flex items-center gap-2">
          <Checkbox checked={options.follow} onChange={(event) => onChange({ follow: event.target.checked })} />
          Follow live
        </label>
      )}
      <label className="flex items-center gap-2">
        <Checkbox checked={options.timestamps} onChange={(event) => onChange({ timestamps: event.target.checked })} />
        Timestamps
      </label>
      <label className="flex items-center gap-2">
        <Checkbox checked={wrap} onChange={(event) => onWrap(event.target.checked)} />
        Wrap
      </label>
      {!options.follow && (
        <Button size="sm" variant="quiet" className="-mx-2" onClick={onReload}>
          Read again
        </Button>
      )}
    </div>
  )
}
