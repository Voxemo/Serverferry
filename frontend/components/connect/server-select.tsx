'use client'

import { useId, useState } from 'react'
import { api } from '@/lib/api'
import { serverName } from '@/lib/format'
import { keys, useResource } from '@/lib/resource'
import { Select } from '../ui/field'
import type { Prefill } from './connect-form'

/** Replaces the address fields when an admin allows only the servers on the list. */
export function ServerSelect({ prefill, error }: { prefill: Prefill; error?: string }) {
  const id = useId()
  const instances = useResource(keys.instances, api.instances)
  const listed = (instances.data ?? []).filter((item) => item.registered)
  const address = `${prefill.host}:${prefill.port}`
  const [chosen, setChosen] = useState(prefill.host ? address : '')
  const current = listed.find((item) => `${item.host}:${item.port}` === chosen)

  return (
    <div className="col-span-2">
      <label htmlFor={id} className="mb-1 block font-medium">
        Server
      </label>
      <Select
        tall
        id={id}
        value={current ? chosen : ''}
        onChange={(event) => setChosen(event.target.value)}
        aria-invalid={error ? true : undefined}
        aria-describedby={`${id}-note`}
        className="w-full"
      >
        <option value="" disabled>
          {listed.length || !instances.data ? 'Choose a server' : 'No servers yet'}
        </option>
        {listed.map((item) => (
          <option key={`${item.host}:${item.port}`} value={`${item.host}:${item.port}`}>
            {serverName(item)}
            {item.label ? ` (${item.host})` : ''}
            {item.location ? `, ${item.location}` : ''}
          </option>
        ))}
      </Select>
      <input type="hidden" name="host" value={current?.host ?? ''} />
      <input type="hidden" name="port" value={current?.port ?? 22} />
      <p id={`${id}-note`} className={`mt-1 text-xs ${error ? 'text-red' : 'text-muted'}`}>
        {error
          ? 'Choose a server from the list.'
          : instances.data && !listed.length
            ? 'An administrator has to add a server in the admin panel first.'
            : 'Only servers added by an administrator can be used.'}
      </p>
    </div>
  )
}
