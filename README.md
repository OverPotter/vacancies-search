# vacancies-search

Собирает IT-вакансии из открытых источников и сохраняет отчёт с датами, выдержками и ссылками на объявления. Для поиска нужны Python 3.9+ и интернет. Аккаунт и ключ API не нужны.

## Быстрый старт

В корне проекта выполните команду:

```bash
python3 vacancies_search.py search --keyword Python --age 7d --output python-vacancies.md
```

Откройте `python-vacancies.md`. Отчёт группирует вакансии по давности публикации. Без `--output` результат выводится в терминал. [Пример отчёта](reports/python-vacancies.md)

## Уточнить поиск

Удалённая работа с Python и Django из Беларуси, где английский явно не требуется:

```bash
python3 vacancies_search.py search --keyword Python --keyword Django \
  --age 7d --work-mode remote --belarus yes --english not-required
```

- `--keyword` можно повторять. Вакансия должна совпасть со всеми словами.
- `--age` принимает `24h`, `3d`, `7d` и `all`. По умолчанию действует `all`, включая вакансии без даты.
- `--work-mode` принимает `remote`, `hybrid`, `office` и `unknown`.
- `--belarus` принимает `yes`, `no` и `unknown`. `--english` принимает `required`, `not-required` и `unknown`. Выберите `unknown`, чтобы найти объявления, по которым у фильтра недостаточно данных.
- `--format` меняет формат отчёта на `markdown`, `json`, `csv` или `table`. `--limit` ограничивает число вакансий в отчёте.

Полный список настроек выводит `python3 vacancies_search.py search --help`.

## Выбрать источники

Посмотрите список командой `python3 vacancies_search.py sources`. По умолчанию поиск идёт по всем основным источникам. Каждый `--source` добавляет источник в выбранный список:

```bash
python3 vacancies_search.py search --keyword Python \
  --source habr --source telegram:job_python --source greenhouse:gitlab
```

Для своих источников используйте `--telegram https://t.me/CHANNEL` или `--rss URL`. Если источник недоступен, отчёт показывает ошибку рядом с результатами других источников. [Ограничения источников](.claude/reports/2026-12-04-vacancy-sources.md)

## Локальный API

Запустите сервер командой `python3 vacancies_search.py api`. В другом терминале запросите отчёт:

```bash
curl -fsS 'http://127.0.0.1:8765/report.md?keyword=Python&age=7d' -o python-vacancies.md
```

`/report.md` отдаёт Markdown, `/search` — JSON, `/health` — статус сервера. Для фильтра формата работы в URL используйте `work_mode`. Параметры `keyword` и `source` можно повторять.

## Установка команды и тесты

Чтобы запускать `vacancies-search` как команду, установите проект в виртуальное окружение:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/vacancies-search sources
```

Тесты запускаются командой `python3 -m unittest discover -s tests -v`. [Глоссарий](GLOSSARY.md) · [Архитектурные решения](docs/adr/)
