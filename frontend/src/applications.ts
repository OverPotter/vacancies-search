import type { SearchKind } from './search'

export const channelLabels = {
  email: 'Почта',
  telegram: 'Telegram',
  site: 'Сайт',
  hh: 'HeadHunter',
  other: 'Другое',
}

export type Channel = keyof typeof channelLabels

export interface Application {
  id: number
  vacancy_key: string
  url: string
  title: string
  company: string
  source: string
  channel: Channel
  recorded_at: string
  automatic: boolean
  kind: SearchKind
}

export function groupApplications(items: Application[]) {
  const groups = new Map<string, Application[]>()
  for (const item of items) {
    const group = groups.get(item.vacancy_key)
    if (group) group.push(item)
    else groups.set(item.vacancy_key, [item])
  }
  return groups
}
