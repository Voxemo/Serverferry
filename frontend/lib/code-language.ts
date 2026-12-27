import type { Extension } from '@codemirror/state'
import type { StreamParser } from '@codemirror/language'
import { nameOf } from './files'

type Language =
  | 'nginx'
  | 'yaml'
  | 'json'
  | 'shell'
  | 'properties'
  | 'dockerfile'
  | 'sql'
  | 'python'
  | 'javascript'
  | 'typescript'
  | 'xml'
  | 'html'
  | 'css'
  | 'toml'

const ENDINGS: Record<string, Language> = {
  yml: 'yaml',
  yaml: 'yaml',
  json: 'json',
  sh: 'shell',
  bash: 'shell',
  zsh: 'shell',
  env: 'properties',
  ini: 'properties',
  properties: 'properties',
  conf: 'properties',
  cfg: 'properties',
  cnf: 'properties',
  service: 'properties',
  socket: 'properties',
  timer: 'properties',
  target: 'properties',
  mount: 'properties',
  network: 'properties',
  toml: 'toml',
  sql: 'sql',
  py: 'python',
  js: 'javascript',
  mjs: 'javascript',
  cjs: 'javascript',
  jsx: 'javascript',
  ts: 'typescript',
  tsx: 'typescript',
  xml: 'xml',
  svg: 'xml',
  html: 'html',
  htm: 'html',
  css: 'css',
}

const SHELL_NAMES =
  /^(\.?(bashrc|bash_profile|bash_aliases|bash_logout|profile|zshrc|zprofile)|crontab|(pre|post|commit|update|prepare)-[a-z-]+)$/

/** By the name and place of the file, or by the first line of a script. Null: plain text. */
export function languageOf(path: string, firstLine = ''): Language | null {
  const name = nameOf(path).toLowerCase()
  if (/^(dockerfile|containerfile)(\.|$)|\.dockerfile$/.test(name)) return 'dockerfile'
  if (/^\.env|\.env(\.|$)/.test(name)) return 'shell' // the same comments and quotes
  if (SHELL_NAMES.test(name)) return 'shell'
  // .bak and .old hide what it really is.
  const ending = name.replace(/\.(bak|old|orig|save|dist|example|sample|template|tmpl)(\..*)?$/, '').split('.').pop()!
  const known = name.includes('.') && Object.hasOwn(ENDINGS, ending) ? ENDINGS[ending]! : null
  // The files of its sites often have no ending, or the one of a domain.
  const ofNginx = /\/(nginx|openresty)\//.test(path) || /^nginx.*\.conf|\.nginx$/.test(name)
  if (ofNginx && (!known || ending === 'conf') && !/\.(lua|pem|key|crt)$/.test(name)) return 'nginx'
  if (known) return known
  if (/^\.(gitconfig|editorconfig|npmrc)$|^sshd?_config$/.test(name)) return 'properties'
  if (/^#!.*\b(ba|da|z|k)?sh\b/.test(firstLine)) return 'shell'
  if (/^#!.*\bpython/.test(firstLine)) return 'python'
  if (/^#!.*\bnode\b/.test(firstLine)) return 'javascript'
  if (/^<\?xml/.test(firstLine)) return 'xml'
  return null
}

/** Each one is only loaded when a file needs it. */
const PARSERS: Record<Exclude<Language, 'yaml' | 'json'>, () => Promise<StreamParser<unknown>>> = {
  nginx: async () => (await import('@codemirror/legacy-modes/mode/nginx')).nginx,
  shell: async () => (await import('@codemirror/legacy-modes/mode/shell')).shell,
  properties: async () => (await import('@codemirror/legacy-modes/mode/properties')).properties,
  dockerfile: async () => (await import('@codemirror/legacy-modes/mode/dockerfile')).dockerFile,
  sql: async () => (await import('@codemirror/legacy-modes/mode/sql')).standardSQL,
  python: async () => (await import('@codemirror/legacy-modes/mode/python')).python,
  javascript: async () => (await import('@codemirror/legacy-modes/mode/javascript')).javascript,
  typescript: async () => (await import('@codemirror/legacy-modes/mode/javascript')).typescript,
  xml: async () => (await import('@codemirror/legacy-modes/mode/xml')).xml,
  html: async () => (await import('@codemirror/legacy-modes/mode/xml')).html,
  css: async () => (await import('@codemirror/legacy-modes/mode/css')).css,
  toml: async () => (await import('@codemirror/legacy-modes/mode/toml')).toml,
}

export async function loadLanguage(path: string, firstLine: string): Promise<Extension> {
  const language = languageOf(path, firstLine)
  if (!language) return []
  if (language === 'yaml') return (await import('@codemirror/lang-yaml')).yaml()
  if (language === 'json') return (await import('@codemirror/lang-json')).json()
  const [{ StreamLanguage }, parser] = await Promise.all([import('@codemirror/language'), PARSERS[language]()])
  return StreamLanguage.define(parser)
}
