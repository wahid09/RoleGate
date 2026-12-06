// "5 minutes ago", "3 days ago", "Never". Pure function so it is easy to test.
export function timeAgo(iso, now = Date.now()) {
  if (!iso) return 'Never'
  const seconds = Math.round((now - new Date(iso).getTime()) / 1000)
  if (seconds < 45) return 'Just now'
  const units = [
    [3600, 'minute', 60],
    [86400, 'hour', 3600],
    [2592000, 'day', 86400],
    [31536000, 'month', 2592000],
  ]
  for (const [limit, name, size] of units) {
    if (seconds < limit) {
      const n = Math.max(1, Math.round(seconds / size))
      return `${n} ${name}${n === 1 ? '' : 's'} ago`
    }
  }
  const years = Math.round(seconds / 31536000)
  return `${years} year${years === 1 ? '' : 's'} ago`
}

export function shortDate(iso) {
  return iso ? new Date(iso).toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' }) : ''
}
