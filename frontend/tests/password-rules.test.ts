import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import { generatePassword, PASSWORD_MIN, validateNewPassword } from '../components/auth/password-rules'

describe('password-rules', () => {
  it('generates strong passwords of the requested length without look-alike characters', () => {
    const first = generatePassword()
    const second = generatePassword(20)
    assert.equal(first.length, 16)
    assert.equal(second.length, 20)
    assert.notEqual(first, second)
    assert.equal(/[O0Il1]/.test(first), false)
    assert.equal(/[O0Il1]/.test(second), false)
  })

  it('validates minimum length, reuse, and confirmation', () => {
    const short = 'a'.repeat(PASSWORD_MIN - 1)
    assert.ok(validateNewPassword(short, short).next)
    assert.ok(validateNewPassword('same-password-123', 'same-password-123', 'same-password-123').next)
    assert.ok(validateNewPassword('valid-password-123', 'different-123456', 'old-password-123').again)
    assert.deepEqual(validateNewPassword('valid-password-123', 'valid-password-123', 'old-password-123'), {})
  })
})
