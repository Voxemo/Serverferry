/** Just enough ANSI for container logs and deploy output: colours, bold, dim, and carriage returns. */
export interface Span {
  text: string
  className: string
}

const NAMES = ['black', 'red', 'green', 'yellow', 'blue', 'magenta', 'cyan', 'white']
const CSI = /\x1b\[([0-9;:?]*)([A-Za-z])|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][A-Z0-9]|\x1b[=>78M]/g

export interface Style {
  color: string | null
  bold: boolean
  dim: boolean
}

export const PLAIN: Style = { color: null, bold: false, dim: false }

function applyCodes(style: Style, codes: number[]): Style {
  const next = { ...style }
  for (let i = 0; i < codes.length; i++) {
    const code = codes[i]!
    if (code === 0) Object.assign(next, PLAIN)
    else if (code === 1) next.bold = true
    else if (code === 2) next.dim = true
    else if (code === 22) next.bold = next.dim = false
    else if (code === 39) next.color = null
    else if (code >= 30 && code <= 37) next.color = NAMES[code - 30]!
    else if (code >= 90 && code <= 97) next.color = NAMES[code - 90]!
    else if (code === 38 || code === 48) {
      // Extended colours: use the 16-colour ones, skip the rest so they stay readable in both themes.
      const wide = codes[i + 1] === 5
      const value = codes[i + 2] ?? 16
      if (code === 38) next.color = wide && value < 16 ? NAMES[value % 8]! : null
      i += wide ? 2 : 4
    }
  }
  return next
}

/** Parse one line, carrying the style over from the line before. */
export function parseLine(raw: string, start: Style): { spans: Span[]; end: Style } {
  const text = raw.replace(/\r+$/, '')
  // A carriage return rewrites the line, as progress bars do. Keep the final version.
  const line = text.slice(text.lastIndexOf('\r') + 1)
  const spans: Span[] = []
  let style = start
  let last = 0
  const push = (part: string) => {
    if (!part) return
    const className = [style.color && `ansi-${style.color}`, style.bold && 'font-semibold', style.dim && 'text-muted']
      .filter(Boolean)
      .join(' ')
    spans.push({ text: part, className })
  }
  for (const match of line.matchAll(CSI)) {
    push(line.slice(last, match.index))
    last = match.index + match[0].length
    if (match[2] === 'm') style = applyCodes(style, (match[1] || '0').split(/[;:]/).map(Number))
  }
  push(line.slice(last))
  return { spans, end: style }
}

export const stripAnsi = (text: string) => text.replace(CSI, '')
