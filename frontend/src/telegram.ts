export function telegramContact(value: string) {
  const match = /^(?:@|https:\/\/(?:t\.me|telegram\.me)\/)?([a-z][a-z0-9_]{4,31})\/?(?:\?start=([a-z0-9_-]{1,64}))?$/i.exec(value.trim())
  if (!match) return null
  const handle = match[1].toLowerCase()
  const start = match[2]
  return { handle, start, url: `https://t.me/${handle}${start ? `?start=${start}` : ''}`, manual: !!start || handle.endsWith('bot') }
}
