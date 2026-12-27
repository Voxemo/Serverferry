'use client'

import type { ReactNode } from 'react'
import { cx } from '@/lib/cx'
import { list, shortRepo } from '@/lib/format'
import { tied, type Picks } from '@/lib/picks'
import {
  ACTION_LABEL,
  canChangeTag,
  groupServices,
  groupSuggestion,
  groupTagLine,
  mainContainer,
  statusOf,
  suggestion,
  tagLine,
  type RowAction,
} from '@/lib/services'
import { tip } from '@/lib/tip'
import type { ContainerSummary, Service, ServiceStatusInfo } from '@/lib/types'
import { useFlip } from '@/hooks/use-flip'
import { Button } from '../ui/button'
import { Checkbox } from '../ui/field'
import { Menu } from '../ui/menu'
import { Status } from '../ui/status'
import { TagChange } from '../ui/tag-change'

// Under 768px of table width each row becomes a small grid: name and status, then tag and action.
const cols =
  'gap-x-4 grid-cols-[40px_minmax(110px,1fr)_minmax(200px,3fr)_154px_minmax(0,1.1fr)_auto] @max-5xl:gap-x-3 @max-5xl:grid-cols-[28px_minmax(90px,1fr)_minmax(150px,1.6fr)_154px_auto] @max-3xl:gap-x-2 @max-3xl:grid-cols-[36px_minmax(0,1fr)_auto]'

interface Props {
  services: Service[]
  infoOf: (service: Service) => ServiceStatusInfo | undefined
  picks: Picks
  open: string | null
  lock: string | null
  busyLogin: boolean
  onSelect: (names: string[], on: boolean) => void
  onOpen: (service: Service) => void
  onAction: (service: Service, action: RowAction) => void
  onUndo: (service: Service) => void
  onLogs: (container: ContainerSummary) => void
  menu: (service: Service) => ReactNode
}

export function ServicesTable(props: Props) {
  const { services, picks, onSelect } = props
  const flip = useFlip(services.map((service) => service.name))
  if (!services.length) return null

  const names = services.map((service) => service.name)
  const ticked = names.filter((name) => picks.selected.includes(name)).length

  return (
    <div role="table" aria-label="Services" className="border-t border-ink">
      <div role="rowgroup">
        <div role="row" className={cx('grid h-8 items-center border-b px-4 text-xs text-muted', cols)}>
          <div role="columnheader" className="flex items-center">
            <Checkbox
              aria-label="Select all services"
              checked={ticked === names.length}
              indeterminate={ticked > 0 && ticked < names.length}
              onChange={(event) => onSelect(names, event.target.checked)}
            />
          </div>
          <div role="columnheader">Service</div>
          <div role="columnheader" className="@max-3xl:sr-only">
            Tag
          </div>
          <div role="columnheader" className="@max-3xl:hidden">
            Status
          </div>
          <div role="columnheader" className="@max-5xl:hidden">
            Image
          </div>
          <div role="columnheader" className="w-[326px] @max-5xl:w-[246px] @max-3xl:hidden">
            <span className="sr-only">Actions</span>
          </div>
        </div>
      </div>
      <div role="rowgroup">
        {groupServices(services).map((group) =>
          group.length > 1 ? (
            <Group key={group[0]!.env_var} {...props} group={group} flip={flip} />
          ) : (
            <Row key={group[0]!.name} {...props} service={group[0]!} rowRef={flip(group[0]!.name)} />
          ),
        )}
      </div>
    </div>
  )
}

type RowRef = (node: HTMLElement | null) => void

/** One line of .env that sets the tag of several services: the tag once, with everything that uses it under it. */
function Group({ group, flip, ...props }: Props & { group: Service[]; flip: (name: string) => RowRef }) {
  const { infoOf, picks, open, lock, busyLogin, onSelect, onOpen, onAction, onUndo } = props
  const first = group[0]!
  const envVar = first.env_var!
  const pick = picks.tags[envVar]
  const { line, same } = groupTagLine(group, pick)
  const next = groupSuggestion(group, infoOf, Boolean(pick))
  const names = tied(first)
  const ticked = names.every((name) => picks.selected.includes(name))
  const opened = group.some((service) => service.name === open)
  const long = isLong(line)
  const who = list(group.map((service) => service.display_name))

  return (
    <div role="rowgroup" aria-label={`One tag for ${who}`}>
      <div
        role="row"
        ref={flip(`var ${envVar}`)}
        className={cx(
          'relative grid min-h-12 items-center px-4 @max-3xl:py-2',
          cols,
          ticked ? 'bg-accent-wash' : 'hover:bg-hover',
          opened && 'before:absolute before:inset-y-0 before:left-0 before:w-[3px] before:bg-link',
        )}
      >
        <div role="cell" className="relative flex items-center self-stretch @max-3xl:row-span-2">
          <label className="flex h-full min-w-6 items-center">
            <Checkbox
              aria-label={`Select ${who}`}
              checked={ticked}
              onChange={(event) => onSelect(names, event.target.checked)}
            />
          </label>
          {/* From the tick down to the services. */}
          <span aria-hidden className="absolute top-[calc(50%+11px)] -bottom-px left-[6.5px] border-l border-control @max-3xl:-bottom-2" />
        </div>
        <div role="rowheader" className="min-w-0 py-1 leading-[18px]">
          <span className="block truncate font-medium">Shared tag</span>
          <span className="block truncate font-mono text-xs text-muted" {...tip(`${envVar} in .env`)}>
            {envVar}
          </span>
        </div>
        <div
          role="cell"
          className={cx(
            'flex min-w-0 items-center self-stretch @max-3xl:order-3',
            long && '@max-3xl:col-span-2 @max-3xl:col-start-2',
          )}
        >
          <TagButton
            label={`${envVar} tag, `}
            line={line}
            long={long}
            expanded={opened}
            onClick={() => onOpen(first)}
          />
          {line.from === undefined && (
            <span className="ml-3 min-w-0 shrink-999 truncate text-xs text-muted">
              {names.length === 2 ? 'for both services below' : `for the ${names.length} services below`}
            </span>
          )}
        </div>
        <div role="cell" className="min-w-0 @max-3xl:order-2 @max-3xl:text-right">
          {pick && <Status tone="idle">Picked, not saved</Status>}
        </div>
        <div role="cell" className="@max-5xl:hidden" />
        <div role="cell" className={actionsClass}>
          {pick && (
            <Button size="sm" variant="quiet" onClick={() => onUndo(first)} aria-label={`Undo the change to ${who}`}>
              Undo
            </Button>
          )}
          {next && (
            <Button
              size="sm"
              blocked={next.action !== 'login' && lock}
              busy={next.action === 'login' && busyLogin}
              onClick={() => onAction(next.service, next.action)}
            >
              {ACTION_LABEL[next.action]}
              {next.action !== 'login' && (group.length === 2 ? ' both' : ` all ${group.length}`)}
              <span className="sr-only">: {who}</span>
            </Button>
          )}
          {!pick && (
            <Button
              size="sm"
              variant="quiet"
              className={cx(next && '@max-3xl:hidden')}
              onClick={() => onOpen(first)}
            >
              {canChangeTag(first) ? 'Change tag' : 'Details'}
              <span className="sr-only"> of {who}</span>
            </Button>
          )}
        </div>
      </div>
      {group.map((service, index) => (
        <Row
          key={service.name}
          {...props}
          service={service}
          rowRef={flip(service.name)}
          member={{ last: index === group.length - 1, same }}
        />
      ))}
    </div>
  )
}

const actionsClass =
  'flex items-center justify-end gap-1 @3xl:w-[246px] @5xl:w-[326px] @max-3xl:order-4 @max-3xl:col-start-3'

type Line = ReturnType<typeof tagLine>
/** A long change may take two lines: a tag cut in half says nothing. */
const isLong = (line: Line) => line.from !== undefined && `${line.from}${line.to}`.length > 18

function TagButton({
  label,
  line,
  long,
  expanded,
  onClick,
}: {
  label: string
  line: Line
  long: boolean
  expanded: boolean
  onClick: () => void
}) {
  return (
    <button
      type="button"
      data-opens-panel
      onClick={onClick}
      aria-expanded={expanded}
      className="-mx-1.5 flex min-h-7 max-w-[calc(100%+12px)] min-w-0 items-center rounded px-1.5 py-0.5 text-left hover:bg-sunken"
    >
      <span className="sr-only">{label}</span>
      {line.to ? <TagChange {...line} wrap={long} /> : <span className="text-muted">No tag, built here</span>}
    </button>
  )
}

function Row({
  service,
  infoOf,
  picks,
  open,
  lock,
  busyLogin,
  onSelect,
  onOpen,
  onAction,
  onUndo,
  onLogs,
  menu,
  member,
  rowRef,
}: Props & {
  service: Service
  /** Set when it is under the tag it shares: the tag, its tick and what changes it are in the row above. */
  member?: { last: boolean; same: boolean }
  rowRef: RowRef
}) {
  const info = infoOf(service)
  const pick = service.env_var ? picks.tags[service.env_var] : undefined
  const line = tagLine(service, pick)
  const status = pick && !member ? { label: 'Picked, not saved', tone: 'idle' as const } : statusOf(service, info)
  const suggested = suggestion(service, info, Boolean(pick))
  const action = member && suggested !== 'start' ? null : suggested
  const selected = picks.selected.includes(service.name)
  const editable = canChangeTag(service)
  const container = mainContainer(service)
  const long = isLong(line)

  return (
    <div
      role="row"
      ref={rowRef}
      className={cx(
        'relative grid min-h-9 items-center px-4 @max-3xl:py-2',
        (!member || member.last) && 'border-b',
        cols,
        selected ? 'bg-accent-wash' : 'hover:bg-hover',
        !member && open === service.name && 'before:absolute before:inset-y-0 before:left-0 before:w-[3px] before:bg-link',
      )}
    >
      <div role="cell" className="relative flex items-center self-stretch @max-3xl:row-span-2">
        {member ? (
          <Branch last={member.last} />
        ) : (
          <label className="flex h-full min-w-6 items-center">
            <Checkbox
              aria-label={`Select ${service.display_name}`}
              checked={selected}
              onChange={(event) => onSelect(tied(service), event.target.checked)}
            />
          </label>
        )}
      </div>

      <div role="rowheader" className="flex min-w-0 items-center gap-2 self-stretch">
        <span className="truncate font-medium" {...tip(service.name)}>
          {service.display_name}
        </span>
      </div>

      <div
        role="cell"
        className={cx(
          'flex min-w-0 items-center self-stretch @max-3xl:order-3',
          // A long change gets its own line on phones, so both tags can be read.
          long && '@max-3xl:col-span-2 @max-3xl:col-start-2',
        )}
      >
        {!member ? (
          <TagButton
            label={`${service.display_name} tag, `}
            line={line}
            long={long}
            expanded={open === service.name}
            onClick={() => onOpen(service)}
          />
        ) : member.same ? (
          // The change is written once, in the row above. Here only what it comes down to.
          <span className={cx('truncate text-xs text-muted', line.from === undefined && 'font-mono')}>
            {line.from === undefined ? line.to : 'Same change'}
          </span>
        ) : (
          // It does not run what .env says, or not yet.
          line.to && <TagChange {...line} wrap={long} />
        )}
      </div>

      <div role="cell" className="min-w-0 @max-3xl:order-2 @max-3xl:text-right" {...tip(info?.message)}>
        <Status tone={status.tone} className="max-w-full">
          {status.label}
        </Status>
      </div>

      <div
        role="cell"
        className="truncate font-mono text-xs text-muted @max-5xl:hidden"
        {...tip(service.repo)}
      >
        {service.repo ? shortRepo(service.repo) : 'No image name'}
      </div>

      <div
        role="cell"
        className={actionsClass}
      >
        {pick && !member && (
          <Button
            size="sm"
            variant="quiet"
            onClick={() => onUndo(service)}
            aria-label={`Undo the change to ${service.display_name}`}
          >
            Undo
          </Button>
        )}
        {action && (
          <Button
            size="sm"
            blocked={action !== 'login' && lock}
            busy={action === 'login' && busyLogin}
            onClick={() => onAction(service, action)}
          >
            {ACTION_LABEL[action]}
            <span className="sr-only"> {service.display_name}</span>
          </Button>
        )}
        {!pick && !member && (
          <Button size="sm" variant="quiet" className={cx(action && '@max-3xl:hidden')} onClick={() => onOpen(service)}>
            {editable ? 'Change tag' : 'Details'}
            <span className="sr-only"> of {service.display_name}</span>
          </Button>
        )}
        <Button
          size="sm"
          variant="quiet"
          className="@max-5xl:hidden"
          blocked={!container && 'it has no container yet'}
          onClick={() => container && onLogs(container)}
        >
          Logs<span className="sr-only"> of {service.display_name}</span>
        </Button>
        <Menu label={`More for ${service.display_name}`}>{menu(service)}</Menu>
      </div>
    </div>
  )
}

/** The line from the shared tag to one of its services. */
const Branch = ({ last }: { last: boolean }) => (
  <span aria-hidden className="absolute inset-0 @max-3xl:-inset-y-2">
    <span className={cx('absolute top-0 left-[6.5px] border-l border-control', last ? 'bottom-1/2' : '-bottom-px')} />
    <span className="absolute top-1/2 right-0 left-[6.5px] border-t border-control" />
  </span>
)

export function TableSkeleton() {
  return (
    <div className="px-4 pt-3" role="status">
      <p className="text-muted">Reading the compose file and .env</p>
      <div className="-mx-4 mt-3 border-t border-ink" aria-hidden>
        <div className="h-8 border-b" />
        {[96, 64, 120, 80, 72, 104].map((width) => (
          <div key={width} className="flex h-9 items-center gap-10 border-b px-4">
            <span className="size-3.5 rounded-[2px] bg-sunken" />
            <span className="h-2.5 rounded-[2px] bg-sunken" style={{ width }} />
            <span className="h-2.5 rounded-[2px] bg-sunken" style={{ width: width / 2 + 24 }} />
          </div>
        ))}
      </div>
    </div>
  )
}
