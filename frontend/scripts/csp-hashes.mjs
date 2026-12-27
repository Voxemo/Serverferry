// The exported pages contain a few inline scripts (theme, Next.js data). Listing their hashes lets the
// Content-Security-Policy forbid every other inline script. The Dockerfile hands the result to Caddy.
import { createHash } from 'node:crypto'
import { readdir, readFile, writeFile } from 'node:fs/promises'
import { join } from 'node:path'

const hashes = new Set()
for (const entry of await readdir('out', { recursive: true })) {
  if (!entry.endsWith('.html')) continue
  const html = await readFile(join('out', entry), 'utf8')
  for (const [, attributes, body] of html.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/g)) {
    if (/\ssrc=/.test(attributes) || !body) continue
    hashes.add(`'sha256-${createHash('sha256').update(body).digest('base64')}'`)
  }
}

const policy = [
  "default-src 'self'",
  `script-src 'self' ${[...hashes].join(' ')}`,
  // xterm.js adds its own <style> elements at run time.
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data:",
  "object-src 'none'",
  "base-uri 'none'",
  "form-action 'self'",
  "frame-ancestors 'none'",
].join('; ')

await writeFile('csp.caddy', `header Content-Security-Policy "${policy}"\n`)
console.log(`csp.caddy: ${hashes.size} inline script hashes`)
