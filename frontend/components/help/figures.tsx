import type { DeployStep, Deployment, Service, ServiceStatus, ServiceStatusInfo } from '@/lib/types'
import { DeploySteps } from '../deploy/deploy-steps'
import { EnvDiff } from '../services/env-diff'
import { ServicesTable } from '../services/services-table'
import { EnvironmentMark } from '../shell/environment'
import { Button } from '../ui/button'
import { Field } from '../ui/field'
import { Mark, Status } from '../ui/status'
import { TagChange } from '../ui/tag-change'
import { UI } from './names'
import { Figure } from './parts'

// Every figure is built from the components of the app, so it cannot show an old look.

const nothing = () => {}
const DAY = '2026-01-15T10:00:00Z'

function service(name: string, display: string, tag: string, running: string, more: Partial<Service> = {}): Service {
  return {
    name,
    display_name: display,
    repo: `registry.example.com/shop/${name}`,
    tag_source: 'env',
    env_var: `${name.toUpperCase()}_TAG`,
    tag,
    running_tag: running,
    shares_tag_with: [],
    image_line: `registry.example.com/shop/${name}:\${${name.toUpperCase()}_TAG}`,
    found_repo: `registry.example.com/shop/${name}`,
    mapping: 'compose',
    containers: [
      { id: name, name: `shop-${name}-1`, state: 'running', health: null, status_text: 'Up 3 days', running_tag: running },
    ],
    ...more,
  }
}

const SERVICES: [Service, ServiceStatus][] = [
  [service('api', 'Api', 'v2.4.1', 'v2.4.0'), 'saved_not_deployed'],
  [service('web', 'Web', 'main', 'main'), 'update_available'],
  [service('worker', 'Worker', 'v2.4.0', 'v2.4.0'), 'up_to_date'],
]

export function ServicesFigure() {
  const infoOf = (item: Service): ServiceStatusInfo => ({
    service: item.name,
    status: SERVICES.find(([other]) => other.name === item.name)![1],
    remote_digest: null,
    local_digest: null,
    message: null,
    checked_at: DAY,
  })
  return (
    <Figure
      caption="Services: the tag in .env, the status, and the one action that makes sense next. An arrow means: running now, then the tag that .env has."
      className="max-xl:max-w-[760px] [&_[role=table]]:border-t-0"
    >
      <ServicesTable
        services={SERVICES.map(([item]) => item)}
        infoOf={infoOf}
        picks={{ tags: {}, selected: [] }}
        open={null}
        lock={null}
        busyLogin={false}
        onSelect={nothing}
        onOpen={nothing}
        onAction={nothing}
        onUndo={nothing}
        onLogs={nothing}
        menu={() => null}
      />
    </Figure>
  )
}

const SHARED = ['worker', 'scheduler'].map((name, index, all) =>
  service(name, name === 'worker' ? 'Worker' : 'Scheduler', 'v2.4.1', 'v2.4.0', {
    repo: 'registry.example.com/shop/worker',
    env_var: 'WORKER_TAG',
    shares_tag_with: all.filter((_, other) => other !== index),
  }),
)

export function SharedTagFigure() {
  return (
    <Figure
      caption="One line in .env, WORKER_TAG, sets the tag of both services. So the tag is shown once."
      className="max-xl:max-w-[760px] [&_[role=table]]:border-t-0"
    >
      <ServicesTable
        services={SHARED}
        infoOf={(item) => ({
          service: item.name,
          status: 'saved_not_deployed',
          remote_digest: null,
          local_digest: null,
          message: null,
          checked_at: DAY,
        })}
        picks={{ tags: {}, selected: [] }}
        open={null}
        lock={null}
        busyLogin={false}
        onSelect={nothing}
        onOpen={nothing}
        onAction={nothing}
        onUndo={nothing}
        onLogs={nothing}
        menu={() => null}
      />
    </Figure>
  )
}

const Part = ({ children, strong }: { children: string; strong?: boolean }) => (
  <span className={strong ? 'font-semibold text-ink' : 'text-ink-2'}>{children}</span>
)

export function MappingFigure() {
  const repo = 'registry.example.com/shop/api:'
  const rows: [string, string, string][] = [
    ['.env', 'API_TAG=', 'v2.4.1'],
    ['docker-compose.yml', `image: ${repo}`, '${API_TAG}'],
    ['So the server runs', repo, 'v2.4.1'],
  ]
  return (
    <Figure caption="Docker puts the value from .env in the place of ${API_TAG}.">
      <dl>
        {rows.map(([name, start, tag]) => (
          <div
            key={name}
            className="grid grid-cols-[150px_minmax(0,1fr)] items-baseline gap-x-4 border-t px-4 py-2.5 first:border-t-0 max-sm:grid-cols-1"
          >
            <dt className="text-xs text-muted">{name}</dt>
            <dd className="font-mono text-xs leading-5 wrap-anywhere">
              <Part>{start}</Part>
              <Part strong>{tag}</Part>
            </dd>
          </div>
        ))}
      </dl>
    </Figure>
  )
}

export function LocationFigure() {
  return (
    <Figure caption="The line above the services. Click a part to copy it in full.">
      <p className="flex flex-wrap gap-x-2 bg-sunken px-4 py-1.5 font-mono text-xs text-ink-2">
        <span>10.20.0.14</span>
        <span className="text-muted">›</span>
        <span>/opt/shop</span>
        <span className="text-muted">›</span>
        <span>docker-compose.yml</span>
        <span className="font-sans text-muted">with</span>
        <span>.env</span>
        <span className="font-sans text-muted">as project</span>
        <span>
          shop<span className="font-sans text-muted">, from the folder name</span>
        </span>
        <span className="font-sans font-medium text-link">{UI.change}</span>
      </p>
    </Figure>
  )
}

export function CodeFigure() {
  return (
    <Figure caption="The app repeats the question of the server word for word. The time left is shown next to the button." className="max-w-[372px]">
      <div className="grid gap-3 p-4">
        <Field label="Verification code" mono defaultValue="492 118" readOnly tabIndex={-1} />
        <div>
          <Button variant="primary">{UI.continue}</Button>
        </div>
      </div>
    </Figure>
  )
}

export function DiffFigure() {
  return (
    <Figure caption="Before anything is written you see the exact line of .env that changes." className="max-w-[560px]">
      <div className="grid gap-3 p-4">
        <TagChange from="v2.4.0" to="v2.4.1" size="lg" />
        <EnvDiff
          lines={[
            { env_var: 'API_TAG', line: 7, before: 'API_TAG=v2.4.0', after: 'API_TAG=v2.4.1', services: ['api'] },
          ]}
        />
        <div className="flex gap-2">
          <Button>{UI.saveTag}</Button>
          <Button variant="primary">
            {UI.deploy} to prod-1
          </Button>
        </div>
      </div>
    </Figure>
  )
}

const deployment = (state: Deployment['state'], step: DeployStep): Deployment => ({
  id: state,
  project: 'shop',
  working_dir: '/opt/shop',
  kind: 'deploy',
  state,
  step,
  changes: [{ env_var: 'API_TAG', from_tag: 'v2.4.0', to_tag: 'v2.4.1', services: ['api'] }],
  services: ['api'],
  recreate: false,
  nickname: 'Asha',
  ssh_user: 'asha',
  error: null,
  can_roll_back: true,
  can_cancel: state === 'running',
  rollback_of: null,
  started_at: DAY,
  finished_at: null,
})

export function DeployFigure() {
  return (
    <Figure caption="The strip at the bottom of every page shows the running or last deploy. Below: one that failed its health check.">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 px-4 py-2">
        <span className="flex items-center gap-2">
          <Mark tone="action" />
          <span>
            You are deploying <span className="font-medium">api</span>
          </span>
          <TagChange from="v2.4.0" to="v2.4.1" size="sm" />
        </span>
        <DeploySteps deployment={deployment('running', 'pull')} />
      </div>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 border-t border-red px-4 py-2">
        <span className="flex items-center gap-2">
          <Mark tone="bad" />
          <span>
            Your deploy of <span className="font-medium">api</span> failed
          </span>
        </span>
        <DeploySteps deployment={deployment('failed', 'health')} />
        <span className="ml-auto flex gap-1">
          <Button size="sm">{UI.rollBack}</Button>
        </span>
      </div>
    </Figure>
  )
}

export function SelectedFigure() {
  return (
    <Figure caption="As soon as you pick a tag or tick a row, this bar appears. Nothing on the server has changed yet.">
      <div className="flex flex-wrap items-center gap-2 px-4 py-2">
        <span className="mr-auto font-medium">1 tag changed, 2 services selected</span>
        <Button variant="quiet">{UI.discard}</Button>
        <Button>{UI.restart}</Button>
        <Button>{UI.stop}</Button>
        <Button>Save 1 tag</Button>
        <Button variant="primary">{UI.deploySelected} to prod-1</Button>
      </div>
    </Figure>
  )
}

export const ProductionMark = () => <EnvironmentMark environment="production" className="h-5 text-xs" />

export function PsqlFigure() {
  return (
    <Figure caption="The line above a terminal always says where your commands go.">
      <p className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b px-4 py-2 text-ink-2">
        <span>
          Database <span className="font-semibold text-ink">shop@shop</span> on prod-1
        </span>
        <Status tone="idle">{UI.readOnly}</Status>
      </p>
      <p className="flex flex-wrap items-center gap-x-4 gap-y-1 px-4 py-2 text-ink-2">
        <span>
          Database <span className="font-semibold text-ink">shop@shop</span> on prod-1
        </span>
        <Status tone="action">Can change data</Status>
      </p>
    </Figure>
  )
}
