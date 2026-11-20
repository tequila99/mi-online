# Mock Interviews

Сервис mock-интервью на иностранных языках с AI-интервьюером: живое голосовое интервью и отчёт по двум осям (язык и техника).

Архитектурные решения и планы хранятся в GitHuman, индекс — в [docs/adr/README.md](docs/adr/README.md).

## Структура

```
server/      Python-пакет mockint: API, позже голосовой агент и оценщик
web/         Vue 3 + TS SPA (браузер и Telegram Mini App)
contracts/   openapi.json — сгенерированный контракт API
infra/       конфиги для docker-compose
```

## Требования

- Linux с Docker Engine. LiveKit запускается с `network_mode: host`, а в Docker Desktop это работает иначе.
- `uv` ≥ 0.13, Python 3.12, Node ≥ 22, `pnpm` 10.

## Первый запуск

```bash
cp .env.example .env              # задать LIVEKIT_API_SECRET (≥ 32 символов)
(cd server && uv sync --extra agent)
(cd web && pnpm install)
make up                           # Postgres :5433, LiveKit :7880, API :8000, speaches :8100 (GPU)
(cd web && pnpm dev)              # http://localhost:9000, /api проксируется на :8000
```

## Вход и регистрация

В `.env` задайте `AUTH_JWT_SECRET` (сгенерируйте через `openssl rand -hex 32`),
`APP_URL` (адрес фронтенда, например `http://localhost:9000`).
Письма отправляются через HTTP API NotiSend. Укажите `NOTISEND_API_KEY` из раздела
«Автоматизация → API и SMTP» и `FROM_EMAIL` с адресом на подтверждённом домене.

Для проверки на localhost откройте приложение по адресу `http://localhost:9000`, зарегистрируйтесь
с собственным почтовым ящиком, например Gmail или Яндекс Почтой, и откройте письмо в браузере
на той же машине. Исходящий запрос идёт на сервер NotiSend, а ссылка из письма ведёт в локальный
фронтенд. С телефона такая ссылка откроет localhost телефона. Если почтовый клиент блокирует
переход, скопируйте адрес ссылки целиком в адресную строку браузера на машине с приложением.

Для развёртывания укажите HTTPS-адрес и проксируйте `/api` на том же домене.

Доступ открывается после подтверждения почты и входа с паролем. Ссылка действует 24 часа,
access-токен — 15 минут, refresh-токен — до 30 дней с момента входа. При обновлении
refresh-токен меняется, при выходе сессия отзывается. Оба токена хранятся в HttpOnly cookies,
на HTTPS также с флагом Secure.

Резюме, интервью и отчёты новых аккаунтов привязаны к их владельцам. Исторические данные
остаются под прежним владельцем. Для существующих CLI-интеграций поддерживается `API_KEY`.

## Команды

| Команда | Что делает |
|---|---|
| `make dev` | Всё для живой сессии одной командой: сервисы (`make up`), голосовой агент в фоне (лог `data/agent.log`) и веб-клиент на `http://localhost:9000`. Остановка: Ctrl+C, затем `make dev-stop` |
| `make agent-start` / `make agent-stop` | Голосовой агент в фоне без остального; повторный запуск безопасен |
| `make up` / `make down` | Поднять или остановить Postgres, LiveKit, API и speaches |
| `make migrate` / `make migration MSG="…"` | Применить миграции Alembic (контейнер `api` делает это сам при старте) или сгенерировать новую по моделям `adapters/postgres/tables.py` |
| `make contracts` | Выгрузить `contracts/openapi.json` и сгенерировать `web/src/api/schema.d.ts` |
| `make contracts-check` | Проверить, что контракты соответствуют моделям сервера |
| `make check` | ruff, mypy, import-linter, pytest (тесты БД идут в `mockint_test` и пропускаются без Postgres), contracts-check, eslint, vue-tsc, vitest |
| `make agent-download` | Один раз: модели VAD и детектора конца реплики |
| `make agent-console MIC=… SPEAKER=…` | Голосовой диалог с агентом прямо в терминале (нужен `libportaudio2`). Устройства — по id или части имени из `make agent-devices`; без `MIC` берётся системный вход по умолчанию |
| `make agent-dev` + `make dev-token` | Агент в комнатах LiveKit; подключение через [Agents Playground](https://agents-playground.livekit.io) |
| `make web-dev` | Веб-клиент (Quasar) с hot reload на `http://localhost:9000`, запросы `/api` проксируются на `localhost:8000`. |
| `make web-build` | Сборка клиента в `web/dist` |
| `make worker` | Воркер оценки на хосте (в Docker то же делает сервис `worker`): берёт из очереди Postgres завершённые сессии и строит отчёты |
| `make eval-golden ARGS="--only <id>"` | Регрессия промптов оценщика на размеченных транскриптах `server/tests/golden` с реальными моделями (платные запросы OpenRouter) |
| `make interview-text ARGS="--minutes 15 --speed 30"` | Интервьюер в терминале без голоса, для отладки промптов и сценария |
| `make latency SESSIONS="data/blobs/sessions/*/events.jsonl"` | p50/p95 задержки и вердикт по гейту S1 |

После изменения Pydantic-моделей API нужно выполнить `make contracts`, иначе `make check` упадёт.

## Адреса

`livekit` и `api` работают в host-сети, Postgres публикуется на `127.0.0.1:5433`. Поэтому у процессов на хосте (агент, миграции, тесты) и у контейнеров одни и те же адреса из `.env`: `localhost:5433` и `http://localhost:7880`. Браузер подключается к LiveKit по `LIVEKIT_PUBLIC_URL`.

Сигнальный порт LiveKit (7880), API (8000) и Postgres (5433) слушают только `127.0.0.1`. Медиапорты LiveKit (7881/tcp, 7882/udp) открыты на всех интерфейсах.

Host-сеть выбрана ещё и потому, что ufw на хосте блокирует трафик из Docker-моста к хосту (`host.docker.internal`).
