import { describe, expect, it } from 'vitest'
import { timeAgo } from './time'

const NOW = Date.parse('2026-12-01T12:00:00Z')
const ago = (s) => new Date(NOW - s * 1000).toISOString()

describe('timeAgo', () => {
  it('handles never and just now', () => {
    expect(timeAgo(null, NOW)).toBe('Never')
    expect(timeAgo(ago(10), NOW)).toBe('Just now')
  })
  it('uses the largest sensible unit', () => {
    expect(timeAgo(ago(60), NOW)).toBe('1 minute ago')
    expect(timeAgo(ago(5 * 60), NOW)).toBe('5 minutes ago')
    expect(timeAgo(ago(3 * 3600), NOW)).toBe('3 hours ago')
    expect(timeAgo(ago(2 * 86400), NOW)).toBe('2 days ago')
    expect(timeAgo(ago(70 * 86400), NOW)).toBe('2 months ago')
    expect(timeAgo(ago(800 * 86400), NOW)).toBe('2 years ago')
  })
})
