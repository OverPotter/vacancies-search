# Исследование открытых источников вакансий

## TL;DR

Для локального агрегатора без аккаунтов и ключей лучше использовать официальные публичные API/RSS, а не универсальный парсинг страниц. Наиболее пригодны Jobicy, Greenhouse Job Board API, Ashby Job Postings API, Lever Postings API, We Work Remotely RSS, Remotive API/RSS и Arbeitnow JSON API. Для Беларуси есть публичная документация rabota.by API, но поиск вакансий через API требует OAuth. Для России полезен портал «Работа России» с открытыми данными и API. HH.ru и LinkedIn нельзя считать гарантированно доступными без авторизации и соблюдения их условий.

## Источники

### Зарубежные

| Источник | Доступ без аккаунта | Дата вакансии | Практическое подключение |
| --- | --- | --- | --- |
| Jobicy | Да, публичный REST без API-ключа | Публичный API ограничивает выдачу вакансиями за последние 7 дней | `GET https://jobicy.com/api/jobs`, параметры `count`, `geo`, `industry`, `tag`, `cursor` |
| Greenhouse | Да для публичных GET-запросов | `first_published` и `updated_at` в Job Board API | `GET https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs?content=true` |
| Ashby | Да для опубликованных вакансий компании | `publishedAt` — время последней публикации | `GET https://api.ashbyhq.com/posting-api/job-board/{JOB_BOARD_NAME}` |
| Lever | Публичные опубликованные postings доступны через JSON API | В публичной схеме используется `createdAt`, отдельное `publishedAt` не гарантируется | `GET https://api.lever.co/v0/postings/{SITE}` или EU endpoint |
| We Work Remotely | Да через RSS, аккаунт не нужен | RSS содержит `pubDate` | `https://weworkremotely.com/remote-jobs.rss` и RSS отдельных категорий, например programming/backend |
| Remotive | Да через public API/RSS | В открытом API вакансии задерживаются на 24 часа | JSON endpoint и RSS, но нужно сохранять ссылку на Remotive и указывать источник |
| Arbeitnow | Да через публичный JSON endpoint | `created_at`/`posted_at` доступны в ответе | `https://www.arbeitnow.com/api/job-board-api`, локальная фильтрация по ключевым словам и дате |
| Jobicy | Да, без ключа | `pubDate`, `expiryDate`; публичное API ограничено последними 7 днями | `GET https://jobicy.com/api/jobs?tag=python&count=100`, есть `geo`, `industry`, `cursor` |
| Himalayas | Публичный поиск без ключа, для полного API могут действовать отдельные API terms | `pubDate` — Unix timestamp последнего обновления | `GET https://himalayas.app/jobs/api/search?q=python&limit=20`; есть фильтры страны, seniority, type, timezone |
| Remote OK | Публичный JSON/RSS, требуется атрибуция при агрегации | `date` и `epoch` | `GET https://remoteok.com/api?tag=python` |
| Python.org Jobs | Да через публичный RSS | RSS `pubDate` | `https://www.python.org/jobs/feed/rss/`, источник узкий, но качественный для Python |

### Русскоязычные и региональные

| Источник | Доступ без аккаунта | Дата вакансии | Практическое подключение |
| --- | --- | --- | --- |
| rabota.by / hh.by | Публичные страницы доступны без входа; официальный API описан отдельно | В поисковых URL есть `search_period`, API работает через OAuth | Для production-адаптера использовать `https://dev.rabota.by/`, не обходить сайт через неофициальный парсер |
| Работа России | Есть открытые данные и API | В данных есть поля публикации/обновления | Использовать официальную документацию и открытые данные `opendata.trudvsem.ru` |
| Хабр Карьера | Публичные страницы поиска доступны без аккаунта | На страницах показывается дата вроде «4 декабря» | Использовать только разрешённый API при наличии доступа или аккуратный RSS/HTML-адаптер после проверки правил. Прямой публичный API в исследовании не подтверждён |
| Хабр Карьера RSS | Да, feed отвечает без входа | `pubDate` | `https://career.habr.com/vacancies/rss`, локально фильтровать по Python и дате |
| SuperJob | API существует, но для всех методов требуется зарегистрированное приложение и `X-Api-App-Id` | API возвращает дату публикации/обновления | Не включать в режим «без ключей», оставить опциональным адаптером |
| dev.by | Публичные страницы есть, отдельный открытый API для поиска вакансий не подтверждён | Дата есть в HTML | Нужна отдельная проверка условий использования и лимитов перед HTML-адаптером |

## Что использовать для фильтра актуальности

Фильтр должен приводить дату источника к UTC и сравнивать её с текущим временем запуска:

- `24h` — возраст публикации не больше 24 часов;
- `3d` — не больше 72 часов;
- `7d` — не больше 168 часов;
- `all` — дата не ограничивает выдачу.

Нужно хранить `published_at`, `updated_at`, `date_source` и `date_quality`. Если источник даёт только `updated_at`, отчёт должен показывать, что это дата обновления, а не гарантированная дата первой публикации. Если дата отсутствует, вакансия попадает только в `all` и помечается как `unknown`.

Remotive нельзя использовать для строгого окна «последние 24 часа», потому что сам источник предупреждает о задержке 24 часа. Jobicy ограничивает публичную выдачу последними 7 днями, поэтому окно `all` там означает «весь доступный источник», а не всю историю вакансий.

## Ограничения и правила

- Публичный GET не означает разрешение на массовое копирование. Для каждого адаптера нужно соблюдать robots.txt, terms of use, attribution и rate limits.
- LinkedIn не включён в список гарантированных источников. Автоматический сбор через браузер или обход ограничений противоречит требованию локального скрипта без аккаунтов.
- HH.ru/rabota.by и SuperJob нужно подключать через официальные API и авторизацию/ключи, если пользователь их предоставит отдельно.
- HTML-поиск через поисковик можно добавить как экспериментальный адаптер, но дата результата и полнота выдачи зависят от поискового индекса и не равны официальной дате вакансии.

## Источники и ссылки

- [Jobicy Jobs API/RSS](https://jobicy.com/jobs-rss-feed)
- [Greenhouse Job Board API](https://docs.greenhouse.io/job-board)
- [Ashby Job Postings API](https://developers.ashbyhq.com/docs/public-job-posting-api)
- [Lever Postings API](https://github.com/lever/postings-api)
- [We Work Remotely public RSS](https://weworkremotely.com/remote-job-rss-feed)
- [Remotive public API and usage terms](https://remotive.com/remote-jobs/api)
- [rabota.by API documentation](https://dev.rabota.by/)
- [SuperJob API](https://api.superjob.ru/)
- [Хабр Карьера API rules](https://career.habr.com/info/legal/api_rules)
- [Хабр Карьера public RSS](https://career.habr.com/vacancies/rss)
- [Python.org Jobs RSS](https://www.python.org/jobs/feed/rss/)
- [Himalayas API](https://himalayas.app/api)
- [Remote OK FAQ/API feed](https://remoteok.com/faq)


## Telegram-каналы

Проверены публичные web preview pages без авторизации:

- `https://t.me/s/job_python`
- `https://t.me/s/pythonrabota`
- `https://t.me/s/workingincrypto`
- `https://t.me/s/python_vakansii_jobs`

Страницы отвечают HTML и содержат `data-post`, текст сообщения, дату в `time[datetime]` и прямую ссылку `https://t.me/{channel}/{post_id}`. Реализован адаптер `TelegramSource`, который работает только с публичным preview, без Bot API, MTProto и входа в аккаунт. Telegram-посты могут быть рекламой или не содержать вакансию, поэтому фильтр по ключевым словам остаётся обязательным.
