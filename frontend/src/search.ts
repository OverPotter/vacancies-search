export type Age = 'all' | '24h' | '3d' | '7d'
export type WorkMode = 'remote' | 'hybrid' | 'office' | 'unknown'
export type ApplicationLanguage = 'ru' | 'en'
export type SearchKind = 'vacancies' | 'freelance'
export type Engagement = 'project' | 'part-time' | 'unknown'
export type Payment = 'fixed' | 'hourly' | 'unknown'

export interface Filters {
  locations: string[]
  mode: WorkMode | 'any'
  english: 'any' | 'required' | 'not-required' | 'unknown'
  tag: string
  source: string
  engagement: Engagement | 'any'
  payment: Payment | 'any'
}

export const emptyFilters = (): Filters => ({
  locations: [], mode: 'any', english: 'any', tag: '', source: '', engagement: 'any', payment: 'any',
})

export interface Vacancy {
  key: string
  aliases?: string[]
  title: string
  company: string
  url: string
  source: string
  application_email: string
  application_language: ApplicationLanguage
  apply_url: string
  telegram_url: string
  apply_provider: string
  geography: string
  work_mode: WorkMode
  work_modes: WorkMode[]
  published_at: string | null
  publication_day_only: boolean
  summary: string
  tags: string[]
  engagement: Engagement
  payment: Payment
  budget: string
  duration: string
}

export interface ApplyOptions {
  email: string
  site_url: string
  telegram_url: string
  provider: string
  status: 'pending' | 'checked' | 'unavailable' | 'unsupported' | 'listed'
}

export async function inspectVacancy(job: Vacancy): Promise<ApplyOptions> {
  const { url, title, source, company, apply_url, application_email } = job
  const response = await fetch('/api/apply/inspect', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ url, title, source, company, apply_url, application_email }),
  })
  if (!response.ok) throw new Error('Не удалось проверить страницу вакансии.')
  return response.json()
}

export interface SearchResponse {
  jobs: Vacancy[]
  total: number
  applied_total: number
  page: number
  page_size: number
  counts: Record<'last_24_hours' | 'last_3_days' | 'last_7_days' | 'older' | 'unknown', number>
  facets: Record<'locations' | 'tags' | 'sources', string[]>
  sources_succeeded: string[]
  source_errors: Record<string, string>
  fetched_at: string
  expires_at: string
  cache_status: 'hit' | 'refreshed' | 'stale' | 'unavailable'
}

export interface SearchProgress {
  completed: number
  total: number
}

export const sourceLabel = (name: string) => ({
  habr: 'Хабр Карьера',
  hh: 'HeadHunter',
  trudvsem: 'Работа России',
  pythonorg: 'Python.org',
  jobicy: 'Jobicy',
  remoteok: 'Remote OK',
  remotive: 'Remotive',
  wwr: 'We Work Remotely',
  himalayas: 'Himalayas',
  arbeitnow: 'Arbeitnow',
  workingnomads: 'Working Nomads',
  devitjobs_uk: 'DevITJobs UK',
  devitjobs_na: 'DevITJobs US & Canada',
  germantechjobs: 'GermanTechJobs',
  swissdevjobs: 'SwissDevJobs',
  freelancehunt: 'Freelancehunt',
  freelance_ru: 'Freelance.ru',
  guru: 'Guru',
  jobicy_freelance: 'Jobicy',
  wwr_freelance: 'We Work Remotely',
  'telegram:it_match_private': 'IT MATCH · приватный Telegram',
}[name] ?? name.replace(/^telegram:/, '@'))

export const modeLabels: Record<WorkMode, string> = {
  remote: 'Удалённо', hybrid: 'Гибрид', office: 'Офис', unknown: 'Формат не указан',
}
export const engagementLabels: Record<Engagement, string> = {
  project: 'Проект', 'part-time': 'Частичная занятость', unknown: 'Тип объявления не указан',
}
export const paymentLabels: Record<Payment, string> = {
  fixed: 'За проект', hourly: 'Почасовая оплата', unknown: 'Тип оплаты не указан',
}

export function formatDate(value: string, withTime = false, timeZone?: string) {
  return new Intl.DateTimeFormat('ru', {
    day: 'numeric', month: 'short',
    ...(withTime ? { hour: '2-digit', minute: '2-digit' } : {}),
    timeZone,
  }).format(new Date(value))
}
