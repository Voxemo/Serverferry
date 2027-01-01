'use client'

import { useState, type FormEvent } from 'react'
import { api } from '@/lib/api'
import { serverName } from '@/lib/format'
import type { Connection, DbConnection, DbDiscovered, DbEngine } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { EnvironmentMark } from '../shell/environment'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { ErrorNote, Notice } from '../ui/error-note'
import { Checkbox, Field, Select } from '../ui/field'
import { Segmented } from '../ui/segmented'

const ENGINE_OPTIONS: { id: DbEngine; label: string; port: string; user: string; db: string }[] = [
  { id: 'postgres', label: 'PostgreSQL', port: '5432', user: 'postgres', db: 'postgres' },
  { id: 'mysql', label: 'MySQL', port: '3306', user: 'root', db: 'mysql' },
  { id: 'mariadb', label: 'MariaDB', port: '3306', user: 'root', db: 'mysql' },
  { id: 'sqlite', label: 'SQLite (file)', port: '', user: '', db: '/path/to/app.db' },
  { id: 'clickhouse', label: 'ClickHouse (native TCP)', port: '9000', user: 'default', db: 'default' },
  { id: 'redis', label: 'Redis / Valkey', port: '6379', user: '', db: '0' },
  { id: 'mongodb', label: 'MongoDB', port: '27017', user: '', db: 'admin' },
]

const ENGINE_META = Object.fromEntries(ENGINE_OPTIONS.map((o) => [o.id, o])) as Record<
  DbEngine,
  (typeof ENGINE_OPTIONS)[number]
>

const MODES = [
  { id: 'container', label: 'Detected container' },
  { id: 'manual', label: 'Host & port' },
] as const

export function DbConnectDialog({
  connection,
  discovered,
  initial,
  onClose,
  onConnected,
}: {
  connection: Connection
  discovered: DbDiscovered[]
  initial?: DbDiscovered
  onClose: () => void
  onConnected: (db: DbConnection) => void
}) {
  const action = useAction()
  const runningContainers = discovered.filter((d) => d.state === 'running')
  const [source, setSource] = useState<'container' | 'manual'>(
    initial ? 'container' : runningContainers.length ? 'container' : 'manual',
  )
  const [selectedId, setSelectedId] = useState(initial?.container_id ?? runningContainers[0]?.container_id ?? '')
  const selected = initial ?? runningContainers.find((d) => d.container_id === selectedId)
  const [engine, setEngine] = useState<DbEngine>(selected?.engine ?? 'postgres')
  const meta = ENGINE_META[engine]
  const [host, setHost] = useState('127.0.0.1')
  const [port, setPort] = useState(String(selected?.suggested_port ?? meta.port ?? '5432'))
  const [username, setUsername] = useState(selected?.suggested_user ?? meta.user)
  const [database, setDatabase] = useState(selected?.suggested_database ?? meta.db)
  const [password, setPassword] = useState('')
  const [readOnly, setReadOnly] = useState(true)
  const [label, setLabel] = useState('')
  const [error, setError] = useState<string | null>(null)

  const isSqlite = engine === 'sqlite'
  const isRedis = engine === 'redis'

  function pickEngine(next: DbEngine) {
    setEngine(next)
    const m = ENGINE_META[next]
    if (next === 'sqlite') {
      setSource('manual')
      setPort('')
      setUsername('')
      setDatabase('/var/lib/app/data.db')
    } else {
      setPort(m.port)
      setUsername(m.user)
      setDatabase(m.db)
    }
  }

  function pickContainer(id: string) {
    setSelectedId(id)
    const found = runningContainers.find((d) => d.container_id === id)
    if (found) {
      setEngine(found.engine)
      const m = ENGINE_META[found.engine]
      setPort(String(found.suggested_port ?? m.port))
      setUsername(found.suggested_user ?? m.user)
      setDatabase(found.suggested_database ?? m.db)
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (action.busy) return
    if (!isSqlite && source === 'container' && !selectedId) return setError('Pick a running database container.')
    if (!database.trim()) return setError(isSqlite ? 'Enter the SQLite file path.' : 'Database name or index is required.')
    if (isSqlite && !database.trim().startsWith('/')) return setError('SQLite path must start with /.')
    if (!isSqlite && !isRedis && engine !== 'mongodb' && !username.trim()) return setError('User name is required.')
    const parsedPort = Number(port)
    if (!isSqlite && source === 'manual' && (!host.trim() || !Number.isInteger(parsedPort) || parsedPort < 1 || parsedPort > 65535)) {
      return setError('Enter a valid host and port (1–65535).')
    }
    setError(null)
    const created = await action.run('connect', () =>
      api.dbConnect(connection.id, {
        engine,
        container_id: !isSqlite && source === 'container' ? selectedId : null,
        host: !isSqlite && source === 'manual' ? host.trim() : null,
        port: !isSqlite && source === 'manual' ? parsedPort : null,
        username: username.trim(),
        password,
        database: database.trim(),
        read_only: readOnly,
        label: label.trim() || null,
      }),
    )
    if (!created) return
    onConnected(created)
    onClose()
  }

  return (
    <Dialog
      mark={<EnvironmentMark environment={connection.environment} className="h-6 text-xs" />}
      title={`Connect to a database on ${serverName(connection)}`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" form="db-connect-form" variant="primary" busy={Boolean(action.busy)}>
            Connect{readOnly ? ' read only' : ''}
          </Button>
        </>
      }
    >
      <form id="db-connect-form" onSubmit={submit} noValidate className="grid gap-4">
        {error && <Notice tone="action">{error}</Notice>}
        {action.error && <ErrorNote error={action.error} />}
        <p className="text-ink-2">
          {isSqlite
            ? 'Opens the SQLite file over SSH using Python sqlite3. No database port is opened.'
            : 'Connects through a private tunnel inside your SSH session. No database port needs to be open to the internet. Passwords stay in memory only.'}
        </p>

        <div>
          <label htmlFor="db-engine" className="mb-1 block font-medium">
            Database engine
          </label>
          <Select
            id="db-engine"
            tall
            value={engine}
            onChange={(event) => pickEngine(event.target.value as DbEngine)}
            className="w-full"
          >
            {ENGINE_OPTIONS.map((opt) => (
              <option key={opt.id} value={opt.id}>
                {opt.label}
              </option>
            ))}
          </Select>
        </div>

        {!isSqlite && (
          <Segmented
            label="Connection source"
            name="db-source"
            value={source}
            options={MODES}
            onChange={setSource}
            className="h-9! *:flex-1 *:justify-center"
          />
        )}

        {!isSqlite && source === 'container' ? (
          runningContainers.length ? (
            <div>
              <label htmlFor="db-container" className="mb-1 block font-medium">
                Running database container
              </label>
              <Select
                id="db-container"
                tall
                value={selectedId}
                onChange={(event) => pickContainer(event.target.value)}
                className="w-full"
              >
                {runningContainers.map((item) => (
                  <option key={item.container_id} value={item.container_id}>
                    {item.container_name} ({item.engine} · {item.image})
                  </option>
                ))}
              </Select>
            </div>
          ) : (
            <Notice>No running database containers were found. Switch to Host &amp; port to connect manually.</Notice>
          )
        ) : !isSqlite ? (
          <div className="grid grid-cols-[minmax(0,1fr)_96px] gap-3">
            <Field
              label="Host (as seen from server)"
              mono
              value={host}
              onChange={(event) => setHost(event.target.value)}
              placeholder="127.0.0.1"
            />
            <Field
              label="Port"
              mono
              inputMode="numeric"
              value={port}
              onChange={(event) => setPort(event.target.value)}
            />
          </div>
        ) : null}

        {isSqlite ? (
          <Field
            label="SQLite file path on server"
            mono
            autoFocus
            value={database}
            onChange={(event) => setDatabase(event.target.value)}
            placeholder="/opt/app/data.db"
          />
        ) : (
          <>
            <div className="grid gap-3 sm:grid-cols-2">
              <Field
                label={isRedis || engine === 'mongodb' ? 'User (optional)' : 'Database user'}
                mono
                autoComplete="off"
                value={username}
                onChange={(event) => setUsername(event.target.value)}
                placeholder={isRedis ? 'default' : engine === 'mongodb' ? '(none)' : ''}
              />
              <Field
                label={isRedis ? 'DB index (0–15)' : 'Database'}
                mono
                autoComplete="off"
                value={database}
                onChange={(event) => setDatabase(event.target.value)}
              />
            </div>
            <Field
              label={isRedis ? 'Password (optional)' : 'Password'}
              type="password"
              autoFocus
              autoComplete="off"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              note="Kept in memory only while connected. Leave empty when auth is not required."
            />
          </>
        )}

        <Field
          label="Label (optional)"
          value={label}
          maxLength={80}
          onChange={(event) => setLabel(event.target.value)}
          placeholder="Primary app DB"
        />
        <label className="flex gap-2.5">
          <Checkbox
            className="mt-[3px]"
            checked={readOnly}
            onChange={(event) => setReadOnly(event.target.checked)}
          />
          <span>
            Open read only (recommended)
            <span className={`block text-xs ${readOnly ? 'text-muted' : 'text-amber'}`}>
              {readOnly
                ? 'Write statements and destructive actions are blocked in this session.'
                : `Writes will change data on ${serverName(connection)} when committed.`}
            </span>
          </span>
        </label>
      </form>
    </Dialog>
  )
}
