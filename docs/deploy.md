# Деплой

Весь сервис работает на одном сервере под docker compose. Образы собирает GitHub Actions
и публикует в GitHub Container Registry (GHCR). Пока деплой запускается только вручную.

```
браузер ──HTTPS 443──> Caddy ──/api──> api ──> Postgres
                         │   ──/rtc──> LiveKit (сигнализация)
                         └── статика SPA
браузер ──UDP 7882 / TCP 7881──> LiveKit <── agent ──> Groq
                                              worker ──> Groq
```

| Сервис | Образ | Назначение |
|---|---|---|
| `caddy` | `mockint-web` | TLS-сертификат, статика фронтенда, прокси на `/api` и `/rtc` |
| `api` | `mockint-api` | API; при старте применяет миграции |
| `worker` | `mockint-api` | Очередь отчётов, reaper |
| `agent` | `mockint-agent` | Голосовой агент, модели VAD и детектора конца реплики вшиты в образ |
| `livekit` | `livekit/livekit-server` | WebRTC |
| `postgres` | `postgres:17` | База данных |

Файлы стека лежат в `infra/deploy/`, на сервере — в `/opt/mockint`.

## Что понадобится

- Сервер на Ubuntu 24.04 с root-доступом по SSH. Минимум 4 vCPU и 8 ГБ RAM: этого хватает
  примерно на 2–4 одновременных интервью.
- Домен с A-записью на IP сервера. Пока домена нет, подойдёт `<ip-через-дефисы>.sslip.io`,
  например `195-96-156-193.sslip.io`. Это бесплатный DNS, который возвращает IP из имени.
  Сертификат для такого имени Caddy тоже получит. Без HTTPS браузер не даст доступ к микрофону.
- Приватный репозиторий на GitHub.
- Ключи `GROQ_API_KEY` и `NOTISEND_API_KEY`, а также адрес отправителя на домене, подтверждённом в NotiSend.

## 1. Репозиторий на GitHub

```bash
git remote add origin git@github.com:<owner>/mock-interviews-service.git
git push -u origin main develop
```

Workflow `CI` запускает `make check` на push в `develop` и на pull request. Workflow `Deploy`
запускается вручную (**Actions → Deploy → Run workflow**) для выбранной ветки: проверки,
сборка трёх образов, выкладка на сервер. Автоматический деплой при push в `main` отключён
на время отладки; чтобы вернуть его, добавьте в `on:` блок `push: { branches: [main] }`.

## 2. Ключ для деплоя

На своей машине создайте отдельный ключ, через который GitHub Actions будет заходить на сервер:

```bash
ssh-keygen -t ed25519 -N '' -C mockint-deploy -f ~/.ssh/mockint_deploy
```

## 3. Подготовка сервера

Скрипт ставит Docker, создаёт пользователя `deploy` с этим ключом, настраивает ufw
(22, 80, 443, 7881/tcp, 7882/udp), UDP-буферы для WebRTC, swap на 4 ГБ и ночной бэкап:

```bash
ssh root@195.96.156.193 "bash -s -- '$(cat ~/.ssh/mockint_deploy.pub)'" < infra/deploy/bootstrap.sh
```

Скрипт можно запускать повторно. Рекомендуется также зайти по своему ключу и отключить
вход по паролю: `PasswordAuthentication no` в `/etc/ssh/sshd_config`, затем `systemctl reload ssh`.

## 4. Настройки на сервере

Скопируйте шаблон и заполните его:

```bash
scp -i ~/.ssh/mockint_deploy infra/deploy/env.production.example deploy@195.96.156.193:/opt/mockint/.env
ssh -i ~/.ssh/mockint_deploy deploy@195.96.156.193
chmod 600 /opt/mockint/.env && nano /opt/mockint/.env
```

| Переменная | Значение |
|---|---|
| `APP_DOMAIN` | Домен без схемы: `mock-interview.online` или `195-96-156-193.sslip.io` |
| `APP_URL` | `https://<APP_DOMAIN>` |
| `LIVEKIT_PUBLIC_URL` | `wss://<APP_DOMAIN>`: сигнализация LiveKit идёт через Caddy по пути `/rtc` |
| `IMAGE_PREFIX` | `ghcr.io/<owner в нижнем регистре>` |
| `POSTGRES_PASSWORD`, `LIVEKIT_API_SECRET`, `AUTH_JWT_SECRET` | Каждый — `openssl rand -hex 32` |
| `AUTH_ALLOWED_EMAILS` | Адреса через запятую. Пустое значение закрывает вход |
| `GROQ_API_KEY`, `NOTISEND_API_KEY`, `FROM_EMAIL` | Ключи провайдеров |

`IMAGE_TAG` обновляет `deploy.sh`, вручную его менять не нужно.

## 5. Секреты в GitHub

В репозитории откройте **Settings → Environments**, создайте окружение `production` и добавьте секреты:

| Секрет | Значение |
|---|---|
| `DEPLOY_HOST` | `195.96.156.193` |
| `DEPLOY_USER` | `deploy` |
| `DEPLOY_SSH_KEY` | Содержимое `~/.ssh/mockint_deploy` (приватный ключ) |
| `DEPLOY_KNOWN_HOSTS` | Вывод `ssh-keyscan -t ed25519 195.96.156.193` |

Отпечаток из `ssh-keyscan` сверьте с отпечатком на сервере: `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`.
В настройках окружения можно включить **Required reviewers**, тогда каждый деплой будет ждать подтверждения.

Образы в GHCR приватные. Сервер скачивает их с токеном текущего запуска workflow и сразу
выходит из реестра, поэтому постоянный токен на сервере не хранится.

## 6. Первый деплой

Откройте **Actions → Deploy → Run workflow**, выберите ветку и оставьте тег пустым.
Первая сборка занимает около 10 минут, следующие быстрее за счёт кэша.

Проверка:

```bash
curl https://<APP_DOMAIN>/api/health                     # {"status":"ok",...}
ssh deploy@<ip> 'cd /opt/mockint && docker compose ps'   # все сервисы Up, api/agent/postgres healthy
```

Откройте `https://<APP_DOMAIN>`, зарегистрируйтесь с адресом из `AUTH_ALLOWED_EMAILS`,
подтвердите почту и проведите короткое интервью.

## Эксплуатация

Все команды выполняются на сервере в `/opt/mockint`.

| Задача | Команда |
|---|---|
| Статус | `docker compose ps` |
| Логи | `docker compose logs -f --tail=200 api agent` |
| Изменить настройки, например список адресов | Отредактировать `.env`, затем `docker compose up -d`: пересоздаются только затронутые сервисы |
| Откатить версию | **Actions → Deploy → Run workflow** с тегом (SHA коммита) или `./deploy.sh <sha>` на сервере |
| Перезапустить сервис | `docker compose restart api` |
| Ручной бэкап | `./backup.sh` |

**Обновление агента** не обрывает идущие интервью. Старый контейнер перестаёт брать новые сессии
и ждёт завершения текущих до 30 минут (`stop_grace_period`), поэтому деплой во время интервью
может затянуться.

### Бэкапы

`backup.sh` запускается по cron в 03:30. Он сохраняет дамп БД (`db-*.dump`) и архив аудио
(`blobs-*.tar.gz`) в `/opt/mockint/backups` и хранит их 14 дней (`KEEP_DAYS`). Копию стоит держать
вне сервера, например забирать её на свою машину:

```bash
rsync -av -e "ssh -i ~/.ssh/mockint_deploy" deploy@<ip>:/opt/mockint/backups/ ~/mockint-backups/
```

Восстановление:

```bash
docker compose stop api worker agent
docker compose exec -T postgres sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists' < backups/db-<stamp>.dump
docker run --rm -v mockint_blobs:/data -v "$PWD/backups:/in" alpine tar -xzf /in/blobs-<stamp>.tar.gz -C /data
docker compose up -d
```

## Если что-то не работает

| Симптом | Что проверить |
|---|---|
| Нет сертификата, браузер ругается | A-запись указывает на сервер, порты 80 и 443 открыты: `docker compose logs caddy` |
| Страница открывается, но вход отвечает 403 | Адреса нет в `AUTH_ALLOWED_EMAILS` или `APP_URL` не совпадает с адресом в браузере (проверка `Origin`) |
| Письмо не приходит | `NOTISEND_API_KEY`, `FROM_EMAIL` на подтверждённом домене, `docker compose logs api` |
| Интервью не соединяется, нет звука | Порты 7882/udp и 7881/tcp открыты в ufw и у провайдера. В `docker compose logs livekit` должен быть правильный внешний IP (`nodeIP`) |
| Агент не заходит в комнату | `docker compose logs agent`: `registered worker` при старте и ошибки при подключении к комнате. Агент подключается к медиапорту LiveKit по внешнему IP сервера, это требует hairpin NAT; Docker обычно справляется |
| Ошибки распознавания или озвучки | `GROQ_API_KEY`, лимиты в консоли Groq |

## Ограничения текущей схемы

- Один сервер: Postgres, аудио и все сервисы на одной машине. Отказ сервера останавливает
  сервис, данные восстанавливаются из бэкапа.
- TURN/TLS на 443 не настроен. Сети, где закрыт и UDP, и нестандартный TCP-порт 7881, не смогут
  передавать звук.
- Масштабирование только вертикальное. Чтобы разнести сервисы по машинам, журнал событий
  нужно перенести из файлов в Postgres, а аудио — в S3.
- До работы с реальными пользователями включите в консоли Groq режим Zero Data Retention.
