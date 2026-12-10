# vacancies-search

Локальный поиск IT-вакансий. Дашборд собирает объявления из открытых источников, фильтрует выдачу, скачивает Markdown и ведёт журнал откликов.

## Запуск через Docker

Установите Docker с Compose и `make`. Из корня проекта выполните:

```bash
make up
```

Откройте адрес из вывода команды. По умолчанию это [127.0.0.1:32780](http://127.0.0.1:32780/). Введите вакансию или навык, выберите период и нажмите «Найти вакансии». Кнопка Markdown скачивает всю отфильтрованную выдачу.

- `make url` показывает адрес, `make ps` — состояние, `make logs` — логи.
- `make down` останавливает контейнеры. История откликов, настройки и кэш остаются в томе `vacancies-data`.
- `make up VACANCIES_PORT=18765` меняет порт на один запуск. Чтобы сохранить порт, задайте `VACANCIES_PORT` в `.env`.

## Настроить `.env`

Базовый поиск запускается без `.env`. Для дополнительных источников и каналов отклика создайте файл в корне проекта:

```bash
cp -n .env.example .env
```

Заполните только параметры нужных функций. После изменений снова выполните `make up`. Шаблон со всеми переменными доступен в [.env.example](.env.example).

### Gmail или другой SMTP

- `VACANCIES_SMTP_HOST`, `VACANCIES_SMTP_PORT`, `VACANCIES_SMTP_SECURITY` возьмите из документации почтового провайдера. Для Gmail укажите `smtp.gmail.com`, `587` и `starttls`. Для подключения с TLS через порт `465` укажите `tls`.
- `VACANCIES_SMTP_USER` — логин почтового ящика. `VACANCIES_SMTP_FROM` — адрес отправителя. Если они совпадают, можно заполнить только логин.
- `VACANCIES_SMTP_PASSWORD` — пароль приложения у провайдера. В Gmail включите двухэтапную аутентификацию и создайте пароль приложения в настройках Google. [Пароли приложений Google](https://support.google.com/accounts/answer/185833?hl=ru)
- `VACANCIES_SMTP_FALLBACK_TLS_PORT=465` позволяет попробовать тот же SMTP-сервер через TLS, если порт `587` недоступен.

### Telegram

Откройте **API development tools** на my.telegram.org, создайте приложение и получите `api_id` и `api_hash`. `VACANCIES_TELEGRAM_PHONE` — номер аккаунта с кодом страны. [Инструкция Telegram](https://core.telegram.org/api/obtaining_api_id)

- В дашборде откройте «Отправка» → «Подключить Telegram» и введите API ID, API Hash и номер. Код и пароль 2FA, если он включён, вводятся в форме.
- Для входа из терминала заполните `VACANCIES_TELEGRAM_API_ID`, `VACANCIES_TELEGRAM_API_HASH` и `VACANCIES_TELEGRAM_PHONE` в `.env`. Выполните `make up`, затем `make telegram-login`.

### HH.ru

Укажите `HH_CLIENT_ID` и `HH_CLIENT_SECRET` зарегистрированного приложения в локальном `.env`. Сервер получает OAuth-токен при первом запросе к HH.ru. Если задан `HH_ACCESS_TOKEN`, сервер использует его. В `HH_USER_AGENT` укажите имя приложения и контакт, например `"vacancies-search/0.2 (you@example.com)"`. [Кабинет разработчика](https://dev.hh.ru/admin) · [Авторизация приложения](https://api.hh.ru/openapi/redoc#tag/Avtorizaciya-prilozheniya/operation/authorize)

Укажите `HH_AREAS=113,16` для поиска по России и Беларуси. Для отдельного запроса используйте `--area 113 --area 16` в CLI или `area=113&area=16` в локальном API. HH.ru возвращает до 2000 результатов на запрос. Для запуска CLI вне Docker передайте настройки HH в окружение терминала.

В «Способах отклика» на карточке HH есть команда Playwright для выбранной вакансии. Установите локально `python3 -m pip install '.[browser]'` и `python3 -m playwright install chromium`. Один раз войдите через `vacancies-search hh-login` или `vacancies-search hh-login --site rabota.by`. Затем выполните команду из карточки. Она использует сохранённую сессию браузера и резюме по умолчанию. Если сайт просит заполнить анкету или пройти проверку, откройте форму по ссылке из карточки.

## Отклики

- **Журнал.** Нажмите «Записать отклик» в карточке и выберите канал. Записи хранятся отдельно от кэша поиска.
- **Почта.** В разделе «Отправка» добавьте PDF до 5 МБ и настройте шаблон. В карточке нажмите «Подготовить отклик», выберите почту и проверьте адрес и текст. Можно выбрать время отправки или отменить письмо до начала отправки.
- **Telegram.** В карточке выберите Telegram и проверьте получателя и текст. PDF отправляется с сопроводительным в подписи длиной до 1024 символов.
- **Массовый отклик.** Выберите SMTP или Telegram и период 24 часа, 3 или 7 дней. Проверьте получателей и подтвердите отправку. Выборка охватывает все страницы текущего поиска. Вакансии без подходящего контакта и повторные отклики пропускаются.
- **Форма на сайте.** Перейдите по ссылке из карточки. Для Greenhouse, Lever и гостевой формы Хабра доступно локальное заполнение через `apply-form`. [Поддерживаемые формы](docs/apply-source-research.md)

## Поиск из терминала

Нужен Python 3.9+. Команды выполняются из корня проекта.

```bash
python3 vacancies_search.py search --keyword Python --age 7d --output python-vacancies.md
```

Откройте `python-vacancies.md`. Без `--output` отчёт выводится в терминал.

- `--keyword` можно повторять. Вакансия должна совпасть со всеми словами.
- `--age` принимает `24h`, `3d`, `7d` и `all`. По умолчанию `all` включает вакансии без даты.
- `--work-mode remote`, `--english not-required`, `--location Poland` и `--location-status known` уточняют выдачу. Повторяемый `--location` допускает любое из указанных мест.
- `--format json`, `--format csv` и `--format table` меняют формат. `--limit` ограничивает число вакансий.
- `python3 vacancies_search.py sources` показывает источники. Используйте повторяемый `--source`, чтобы выбрать конкретные, например `--source habr --source telegram:job_python --source greenhouse:gitlab`. Для своих источников есть `--telegram https://t.me/CHANNEL` и `--rss URL`.

Полный список настроек выводит `python3 vacancies_search.py search --help`.

## Локальный API и разработка

После `make up` документация доступна по адресу `http://127.0.0.1:32780/docs`. `/health` показывает состояние, `/search` возвращает JSON, `/report.md` — Markdown. Дашборд использует `/api/search`, `/api/refresh` и `/api/report.md`. Поиск использует сохранённый снимок до 24 часов. Кнопка «Обновить источники» запрашивает свежие данные.

Для запуска без Docker установите Python 3.9+ и Node.js 22.12+.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[web,test]'
npm --prefix frontend ci
npm --prefix frontend run build
.venv/bin/python -m vacancies_search api --port 8765
```

Откройте [127.0.0.1:8765](http://127.0.0.1:8765/). Для разработки фронтенда вместо сборки можно запустить `npm --prefix frontend run dev`. Чтобы пользоваться браузерным заполнением форм, добавьте зависимость `.[browser]`, установите Chromium командой `.venv/bin/python -m playwright install chromium` и посмотрите `.venv/bin/vacancies-search apply-form --help`.

Тесты запускаются командой `.venv/bin/python -m unittest discover -s tests -v`. [Глоссарий](GLOSSARY.md) · [Архитектурные решения](docs/adr/)
