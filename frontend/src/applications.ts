export const channelLabels = {
  email: 'Почта',
  telegram: 'Telegram',
  site: 'Сайт',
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
}
