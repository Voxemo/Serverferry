/** Hands text to the browser as a .txt file. */
export function downloadText(name: string, text: string) {
  const url = URL.createObjectURL(new Blob([text], { type: 'text/plain;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = `${name.replace(/[^A-Za-z0-9._-]+/g, '_')}.txt`
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 10_000)
}
