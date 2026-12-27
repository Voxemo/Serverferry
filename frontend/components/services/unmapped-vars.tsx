import type { Project, UnmappedVar } from '@/lib/types'
import { HelpLink } from '../ui/help-link'

/** Variables in .env that look like tags but that no image line uses. Changing them would change nothing. */
export function UnmappedVars({ project, unmapped }: { project: Project; unmapped: UnmappedVar[] }) {
  const example = unmapped[0]!.env_var
  return (
    <section className="mt-10 pb-8" aria-labelledby="unmapped">
      <div className="max-w-3xl px-4 pb-2">
        <h2 id="unmapped" className="font-semibold">
          Tags in .env that no service uses
        </h2>
        <p className="text-muted">
          No image line in{' '}
          <span className="font-mono text-xs">{project.config_files[0]?.split('/').pop() ?? 'the compose file'}</span> uses
          them, so changing them would not change any container. To use one, write it in the image line of its service, for
          example <span className="font-mono text-xs">{`image: team/app:\${${example}}`}</span>.{' '}
          <HelpLink to="mapping">How tags and images are connected</HelpLink>
        </p>
      </div>
      <ul className="border-t">
        {unmapped.map((item) => (
          <li key={item.env_var} className="flex min-h-9 items-center gap-x-4 border-b px-4">
            <span className="min-w-0 truncate font-mono text-[14px] font-semibold">{item.tag}</span>
            <span className="min-w-0 flex-1 truncate font-mono text-xs text-muted">{item.env_var}</span>
          </li>
        ))}
      </ul>
    </section>
  )
}
