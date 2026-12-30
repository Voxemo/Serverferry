export const PASSWORD_MIN = 12

const ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789!@#$%&*-_'

/** Strong random password without look-alike characters (O/0, I/l/1). */
export function generatePassword(length = 16): string {
  const bytes = new Uint32Array(length)
  crypto.getRandomValues(bytes)
  return Array.from(bytes, (value) => ALPHABET[value % ALPHABET.length] ?? 'a').join('')
}

export function validateNewPassword(
  next: string,
  again: string,
  current?: string,
): { next?: string; again?: string } {
  const problems: { next?: string; again?: string } = {}
  if (next.length < PASSWORD_MIN) {
    problems.next = `Use at least ${PASSWORD_MIN} characters. This has ${next.length}.`
  } else if (current !== undefined && next === current) {
    problems.next = 'This is the current password. Choose a different one.'
  } else if (again !== next) {
    problems.again = 'The two new passwords are not the same.'
  }
  return problems
}
