import { cx } from '@/lib/cx'
import { isCancelled, isServiceAction } from '@/lib/format'
import type { Deployment, DeployStep } from '@/lib/types'
import { Mark, Working } from '../ui/status'

const LABEL: Record<DeployStep, string> = {
  save: 'Save tag',
  build: 'Build',
  pull: 'Pull',
  start: 'Start',
  health: 'Health check',
}

function stepsOf(deployment: Deployment): DeployStep[] {
  if (deployment.kind === 'compose_down' || isServiceAction(deployment.kind)) return []
  const steps: DeployStep[] = []
  if (deployment.changes.length) steps.push('save')
  if (deployment.step === 'build') steps.push('build')
  steps.push('pull', 'start', 'health')
  return steps
}

export function DeploySteps({ deployment, className }: { deployment: Deployment; className?: string }) {
  const steps = stepsOf(deployment)
  if (!steps.length) return null
  const at = deployment.step ? steps.indexOf(deployment.step) : -1
  const { state } = deployment
  const cancelled = isCancelled(deployment)

  return (
    <ol className={cx('flex items-center text-xs', className)} aria-label="Steps">
      {steps.map((step, index) => {
        const done = state === 'succeeded' || index < at
        const here = index === at && !done
        const status = done
          ? 'done'
          : here
            ? cancelled
              ? 'cancelled'
              : state === 'failed'
                ? 'failed'
                : 'in progress'
            : 'not started'
        return (
          <li
            key={step}
            aria-current={here && state === 'running' ? 'step' : undefined}
            className={cx(
              'flex items-center gap-1.5 whitespace-nowrap',
              index > 0 && 'before:mx-2 before:h-px before:w-3 before:bg-line-strong',
            )}
          >
            {here && state === 'running' ? (
              <Working className="size-2.5 text-link" />
            ) : (
              <Mark tone={done ? 'ok' : here && state === 'failed' && !cancelled ? 'bad' : 'idle'} className="size-2" />
            )}
            <span className={here ? 'font-medium text-ink' : 'text-muted'}>{LABEL[step]}</span>
            <span className="sr-only">, {status}</span>
          </li>
        )
      })}
    </ol>
  )
}
