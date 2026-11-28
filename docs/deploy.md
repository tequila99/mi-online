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

Перед каждым блоком команд указано, где его выполнять: **локально** (в каталоге проекта
на вашем компьютере) или **на сервере**.

## Что понадобится

- Сервер на Ubuntu 24.04 с пользователем, у которого есть sudo (вход под root не нужен).
  Минимум 4 vCPU и 8 ГБ RAM: этого хватает
  примерно на 2–4 одновременных интервью.
- Домен с A-записью на IP сервера. Пока домена нет, подойдёт `<ip-через-дефисы>.sslip.io`,
  например `10-0-0-10.sslip.io` для сервера `10.0.0.10`. Это бесплатный DNS, который возвращает IP из имени.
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

На локальном компьютере (не на сервере), под своим обычным пользователем, создайте отдельный
ключ, через который GitHub Actions будет заходить на сервер. На сервере ключ будет принадлежать
пользователю `deploy`, его создаст скрипт на шаге 3. Публичная часть (`.pub`) попадёт на сервер
на шаге 3, приватная — в секрет GitHub на шаге 5:

```bash
ssh-keygen -t ed25519 -N '' -C mockint-deploy -f ~/.ssh/mockint_deploy
```

## 3. Подготовка сервера

Скрипт ставит Docker, создаёт пользователя `deploy` с этим ключом, настраивает ufw
(SSH, 80, 443, 7881/tcp, 7882/udp), UDP-буферы для WebRTC, swap на 4 ГБ и ночной бэкап.
Запустите его под своим sudo-пользователем (`admin` и `10.0.0.10` — замените на свои).

**Локально** (скрипт копируется на сервер и там запускается через sudo):

```bash
scp infra/deploy/bootstrap.sh admin@10.0.0.10:/tmp/
ssh -t admin@10.0.0.10 "sudo bash /tmp/bootstrap.sh '$(cat ~/.ssh/mockint_deploy.pub)'"
```

`-t` нужен, чтобы sudo мог спросить пароль. Если SSH слушает не 22-й порт, передайте его:
`sudo SSH_PORT=2222 bash /tmp/bootstrap.sh '...'` (и `scp -P 2222`, `ssh -p 2222`), иначе ufw
закроет доступ. Скрипт можно запускать повторно. Пользователь `deploy` входит только по ключу
и не имеет sudo, у него есть лишь доступ к Docker.

## 4. Настройки на сервере

**Локально** — скопируйте шаблон на сервер и зайдите туда пользователем `deploy`:

```bash
scp -i ~/.ssh/mockint_deploy infra/deploy/env.production.example deploy@10.0.0.10:/opt/mockint/.env
ssh -i ~/.ssh/mockint_deploy deploy@10.0.0.10
```

**На сервере** (в сессии, открытой предыдущей командой) — закройте файл от чужих глаз и заполните его:

```bash
chmod 600 /opt/mockint/.env
nano /opt/mockint/.env
```

Секреты удобно сгенерировать там же: `openssl rand -hex 32`, по одному на каждую строку из таблицы.

| Переменная | Значение |
|---|---|
| `APP_DOMAIN` | Домен без схемы: `mock-interview.online` или `10-0-0-10.sslip.io` |
| `APP_URL` | `https://<APP_DOMAIN>` |
| `LIVEKIT_PUBLIC_URL` | `wss://<APP_DOMAIN>`: сигнализация LiveKit идёт через Caddy по пути `/rtc` |
| `IMAGE_PREFIX` | `ghcr.io/<owner в нижнем регистре>` |
| `POSTGRES_PASSWORD`, `LIVEKIT_API_SECRET`, `AUTH_JWT_SECRET` | Каждый — `openssl rand -hex 32` |
| `AUTH_ALLOWED_EMAILS` | Адреса через запятую. Пустое значение закрывает вход |
| `ADMIN_EMAILS` | Адреса администраторов через запятую (подтверждённые аккаунты): им доступна выгрузка диагностики любого интервью. Пустое значение отключает её. Применяется после перезапуска API |
| `GROQ_API_KEY`, `NOTISEND_API_KEY`, `FROM_EMAIL` | Ключи провайдеров |

`IMAGE_TAG` обновляет `deploy.sh`, вручную его менять не нужно.

## 5. Секреты в GitHub

В репозитории откройте **Settings → Environments**, создайте окружение `production` и добавьте секреты:

| Секрет | Значение |
|---|---|
| `DEPLOY_HOST` | IP сервера, например `10.0.0.10` |
| `DEPLOY_USER` | `deploy` |
| `DEPLOY_SSH_KEY` | Содержимое `~/.ssh/mockint_deploy` (приватный ключ) |
| `DEPLOY_KNOWN_HOSTS` | Вывод `ssh-keyscan -t ed25519 10.0.0.10` (с нестандартным портом: `ssh-keyscan -p 2222 ...`) |
| `DEPLOY_PORT` | Необязательно: порт SSH, если не 22 |

`ssh-keyscan` выполняется **локально**. Его отпечаток (`ssh-keyscan -t ed25519 10.0.0.10 | ssh-keygen -lf -`)
сверьте с отпечатком, который покажет команда **на сервере**: `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`.
В настройках окружения можно включить **Required reviewers**, тогда каждый деплой будет ждать подтверждения.

Образы в GHCR приватные. Сервер скачивает их с токеном текущего запуска workflow и сразу
выходит из реестра, поэтому постоянный токен на сервере не хранится.

## 6. Первый деплой

Откройте **Actions → Deploy → Run workflow**, выберите ветку и оставьте тег пустым.
Первая сборка занимает около 10 минут, следующие быстрее за счёт кэша.

Проверка, **локально**:

```bash
curl https://<APP_DOMAIN>/api/health    # {"status":"ok",...}
ssh -i ~/.ssh/mockint_deploy deploy@10.0.0.10 'cd /opt/mockint && docker compose ps'
# все сервисы Up, api, agent и postgres — healthy
```

Откройте `https://<APP_DOMAIN>`, зарегистрируйтесь с адресом из `AUTH_ALLOWED_EMAILS`,
подтвердите почту и проведите короткое интервью.

## Эксплуатация

Все команды выполняются **на сервере** под пользователем `deploy` из каталога `/opt/mockint`:

```bash
ssh -i ~/.ssh/mockint_deploy deploy@10.0.0.10    # локально
cd /opt/mockint                                  # на сервере
```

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
вне сервера. **Локально** — забрать копию на свой компьютер:

```bash
rsync -av -e "ssh -i ~/.ssh/mockint_deploy" deploy@10.0.0.10:/opt/mockint/backups/ ~/mockint-backups/
```

Восстановление, **на сервере** в `/opt/mockint`:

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
