/**
 * 将 ISO 字符串或秒级时间戳格式化为本地可读时间。
 */
export function fmtTime(val) {
  if (!val) return '—'
  const d = typeof val === 'number'
    ? new Date(val > 1e12 ? val : val * 1000)
    : new Date(val)
  if (Number.isNaN(d.getTime())) return String(val)
  return d.toLocaleString('zh-CN', { hour12: false })
}
