import { ACTION_LABEL, STATUS } from '@/lib/services'
import { TABS } from '@/lib/route'

const tab = (id: (typeof TABS)[number]['id']) => TABS.find((item) => item.id === id)!.label

/** The words on the buttons, in one place. Whatever the app exports is taken from there. */
export const UI = {
  services: tab('services'),
  containers: tab('containers'),
  systemctl: tab('systemctl'),
  files: tab('files'),
  git: tab('git'),
  terminal: tab('terminal'),
  history: tab('history'),

  connect: 'Connect',
  sshKey: 'SSH key',
  chooseFile: 'Choose file',
  trust: 'Trust this server',
  stopConnecting: 'Stop connecting',
  trustNew: 'Trust the new key',
  continue: 'Continue',
  disconnect: 'Disconnect',
  stay: 'Stay connected',

  changeTag: 'Change tag',
  details: 'Details',
  saveTag: 'Save tag',
  deploy: ACTION_LABEL.deploy,
  pullLatest: ACTION_LABEL.pull,
  rebuild: ACTION_LABEL.rebuild,
  start: ACTION_LABEL.start,
  registryLogin: ACTION_LABEL.login,
  deploySelected: 'Deploy selected',
  deployAll: 'Deploy all',
  recreate: 'Recreate everything',
  undo: 'Undo',
  discard: 'Discard',
  checkAgain: 'Check again',
  change: 'Change',
  openFolder: 'Open folder',
  nameAutomatic: 'Automatic (recommended)',
  nameTyped: 'Use this name',
  nameNone: 'No project name',
  installCrane: 'Install crane',
  stop: 'Stop',
  restart: 'Restart',
  takeDownAll: 'Take down all',

  viewOutput: 'View output',
  output: 'Output',
  rollBack: 'Roll back',
  restore: 'Restore',

  logs: 'Logs',
  openShell: 'Open shell',
  openPsql: 'Open psql',
  newTerminal: 'New server terminal',
  openAsRoot: 'Open as root',
  readOnly: 'Read only',
  searchLog: 'Search the whole log',
  export: 'Export .txt',
} as const

export { STATUS }
