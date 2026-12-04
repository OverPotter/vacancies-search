# vacancies-search

Локальный поиск IT-вакансий без ИИ, аккаунтов и ключей API. Один запуск собирает объявления из открытых источников и сохраняет Markdown с заголовками, короткими выдержками и прямыми ссылками.

## Быстрый запуск

Нужны Python 3.9 или новее и интернет. Команды выполняются из корня проекта.

```bash
python3 vacancies_search.py search --keyword Python --output python-vacancies.md
```

По умолчанию выдача разделена на последние 24 часа, от 24 часов до 3 дней, от 3 до 7 дней, старше 7 дней и без даты публикации. Одна вакансия появляется в одном разделе. Для короткого окна добавьте `--age 24h`, `--age 3d` или `--age 7d`. `--age all` возвращает все совпадения из полученной выборки.

```bash
python3 vacancies_search.py search --keyword Python --keyword Django \
  --age 7d --work-mode remote --belarus yes --english not-required
```

Повторяемые ключевые слова работают как «И». Фильтр английского понимает `required`, `not-required`, `unknown` и `any`. Фильтр Беларуси понимает `yes`, `no`, `unknown` и `any`. Оба используют явные признаки объявления. При `unknown` источник не дал достаточно сведений для вывода. Форматы работы включают `remote`, `hybrid` и `office`. Поддерживаются `--limit` и экспорт `--format json` или `--format csv`.

## Источники

По умолчанию включены «Хабр Карьера», «Работа России», Arbeitnow, Jobicy, Remote OK, Himalayas, Remotive, Python.org Jobs, We Work Remotely и четыре канала `job_python`, `pythonrabota`, `workingincrypto`, `python_vakansii_jobs`.

```bash
python3 vacancies_search.py sources
python3 vacancies_search.py search --keyword Python --age 7d \
  --source telegram:job_python --source telegram:pythonrabota \
  --source telegram:workingincrypto --source telegram:python_vakansii_jobs
python3 vacancies_search.py search --keyword Python \
  --source greenhouse:gitlab --source ashby:linear --source lever:spotify
```

Повторяемый `--source` выбирает источники. `--telegram https://t.me/CHANNEL` и `--rss URL` добавляют канал или ленту. Telegram выдаёт до трёх страниц публичного предпросмотра на канал. Jobicy ограничивает выдачу по времени, Remotive предупреждает о задержке 24 часа, а Himalayas отдаёт время обновления. В ленте Python.org дата публикации может отсутствовать. HH.ru можно явно попробовать через `--source hh`. В этом окружении запрос вернул HTTP 403. В исследовании собраны способы доступа, проверенные поля дат и ограничения HH.ru, rabota.by, LinkedIn и других площадок. [Исследование источников](.claude/reports/2026-12-04-vacancy-sources.md)

## Локальный API

```bash
python3 vacancies_search.py api --port 8765
```

```bash
curl -fsS 'http://127.0.0.1:8765/report.md?keyword=Python&age=7d' -o python-vacancies.md
curl -fsS 'http://127.0.0.1:8765/search?keyword=Python&age=3d&source=habr&source=telegram:job_python'
```

`/report.md` возвращает Markdown, `/search` — JSON с категориями и ошибками источников, `/health` — состояние локального сервера. Поддерживаются `keyword`, `english`, `belarus`, `work_mode`, `age`, `limit` и повторяемый `source`. Свои RSS-ленты можно передать при запуске API через `--rss URL`. Если часть источников недоступна, ответ содержит найденные вакансии и ошибки. Если отказали все, API возвращает HTTP 502, а CLI завершается с кодом 1.

## Разработка

```bash
python3 -m unittest discover -s tests -v
python3 -m compileall -q vacancies_search tests
```

Для установки команды `vacancies-search` используйте отдельное окружение.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/vacancies-search sources
```

В `vacancies_search/domain` находятся правила поиска, в `application` — сценарий сбора и дедупликации, в `infrastructure` — адаптеры, в `reporting` и `presentation` — форматы выдачи, CLI и локальный API. [Глоссарий](GLOSSARY.md) · [ADR](docs/adr/) · [Пример отчёта по Python](reports/python-vacancies.md)
