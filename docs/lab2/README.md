# Лабораторная работа № 2 — Docker

**Борзова Дарья Максимовна, К3240**  
**Дисциплина:** «Введение в облачные технологии»

## 1. Задание

В предыдущих лабораторных я разработала [WishTrack](../../README.md) — сервис для ведения вишлистов — и настроила перед ним Nginx. На этот раз предстояло упаковать уже работающий сервис в Docker-образы. У приложения есть три основные части: фронтенд на HTML, CSS и JavaScript, бэкенд на FastAPI и база данных PostgreSQL.

Сначала я собрала два образа бэкенда: намеренно плохой и оптимизированный. Затем сравнила их размер и время пересборки. В конце нужно было запустить весь стек одной командой, проверить сохранение данных при пересоздании контейнера базы и изолировать PostgreSQL от прямых подключений со стороны фронтенда.

Переписывать сам WishTrack не понадобилось: практически все изменения в этой лабораторной касались инфраструктуры. Конфигурацию Nginx из первой лабораторной я оставила без изменений, для Docker подготовила отдельную.

## 2. Подготовка окружения

Продолжаю работать на Windows 10 в PyCharm, поэтому для контейнеров использовала Docker Desktop с WSL 2.

| Инструмент | Версия |
|---|---|
| ОС | Windows 10 22H2, сборка 19045.6456 |
| Docker | 29.8.2 |
| Docker Compose | 5.5.1 |
| WSL | 3.0.5.0 |
| Python | 3.13.12 |
| PowerShell | 5.1 |
| PostgreSQL (в контейнере) | 16, образ `postgres:16-alpine` |

Docker у меня уже был установлен. Правда, первое знакомство с ним в рамках этой лабораторной началось с ошибки подключения к Docker Engine: сам Docker Desktop ещё не был запущен. После запуска приложения команда `docker info` подтвердила, что используются Linux-контейнеры.

Следующая проблема оказалась сетевой: при загрузке `hello-world` из Docker Hub я получила `TLS handshake timeout` на адресе `auth.docker.io`. Проверила доступность сервера авторизации и реестра:

```powershell
curl.exe -I --connect-timeout 10 --max-time 20 https://auth.docker.io/token
curl.exe -I --connect-timeout 10 --max-time 20 https://registry-1.docker.io/v2/
```

Сервер авторизации вернул `405 Method Not Allowed` (HEAD для этого ресурса не поддерживается), а реестр — `401 Unauthorized`. В обоих случаях HTTP-ответ означал, что соединение с сервером устанавливается. После проверки сетевого подключения и параметров прокси Docker Desktop повторный запуск тестового образа прошёл успешно. Happ при этом оставила включённым.

```powershell
docker --version
docker compose version
docker info --format '{{.OSType}}'
docker run --rm hello-world
```

[![Проверка версий Docker, Compose и запуск hello-world](screenshots/01_environment.png)](screenshots/01_environment.png)

Перед внесением изменений в проект создала ветку `lab2-docker`. Так я могла экспериментировать с Docker, не затрагивая рабочую версию сервиса в `main`.

```powershell
git switch main
git pull --ff-only origin main
git switch -c lab2-docker
```

## 3. Плохой Dockerfile

Для начала написала [Dockerfile.bad](../../Dockerfile.bad). Он намеренно простой и содержит несколько решений, которые я бы не стала использовать при нормальном развёртывании.

```dockerfile
FROM python:3.13-bookworm

WORKDIR /app

COPY . .

RUN pip install -r requirements.txt

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

Разберу, что в нём не так:

| Плохая практика | В чём проблема |
|---|---|
| Полноразмерный образ `python:3.13-bookworm` | В образ попадают дополнительные системные компоненты, которые для запуска WishTrack не нужны. |
| Версия Python не закреплена до патча | Тег `3.13-bookworm` может указывать на новую версию образа при очередной сборке. |
| Запуск от `root` | У процесса приложения больше прав внутри контейнера, чем необходимо. |
| `COPY . .` до `pip install` | Даже при изменении одной строки исходного кода слой установки зависимостей нужно выполнить заново. |
| Установка зависимостей без `--no-cache-dir` | Кеш скачанных пакетов pip остаётся в образе, увеличивая его размер. |
| Отсутствие `HEALTHCHECK` | Docker видит, запущен ли процесс, но не проверяет, доступно ли API и есть ли связь с БД. |

Кроме того, в образ копируется весь не исключённый из контекста проект, в том числе файлы, не нужные бэкенду для выполнения его основной задачи. При этом файлы с секретами я исключила из контекста сборки обоих образов: плохой Dockerfile — это учебный пример, а не повод публиковать реальные пароли.

## 4. Хороший Dockerfile

Затем написала основной [Dockerfile](../../Dockerfile). Здесь уже хотелось получить образ, который можно использовать для нормального запуска сервиса.

```dockerfile
FROM python:3.13.12-slim-bookworm AS builder

WORKDIR /build

COPY requirements.txt .

RUN python -m venv /opt/venv && \
    /opt/venv/bin/pip install --no-cache-dir -r requirements.txt

FROM python:3.13.12-slim-bookworm

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN useradd --create-home --uid 10001 wishtrack

COPY --from=builder /opt/venv /opt/venv

COPY --chown=wishtrack:wishtrack app ./app

USER wishtrack

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3).close()"]

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

Вместо полноразмерного образа взяла `python:3.13.12-slim-bookworm`. Это облегчённый вариант с закреплённой версией Python, совпадающей с используемой у меня локально.

Сборку разделила на две стадии (**multi-stage build**):

1. На стадии `builder` в виртуальное окружение `/opt/venv` устанавливаются зависимости из `requirements.txt`. Для установки использую `--no-cache-dir`, чтобы не сохранять кеш pip.
2. В финальную стадию переношу только готовое виртуальное окружение и каталог `app`. Каталог `app/static` здесь также остаётся: при старте FastAPI монтирует его, а само приложение умеет отдавать интерфейс и без внешнего Nginx.

В финальном образе создаю отдельного пользователя `wishtrack` с UID `10001`. Директива `USER wishtrack` устанавливает его в качестве пользователя, от имени которого будет запущен Uvicorn.

Порядок слоёв тоже изменила: `requirements.txt` копируется до исходного кода, поэтому правки в каталоге `app` не должны затрагивать кеш установки зависимостей. Проверю это экспериментально в следующем разделе.

Для `HEALTHCHECK` использую уже существовавший эндпоинт `/api/health`. Он выполняет проверочный запрос к PostgreSQL, поэтому показывает не просто доступность Uvicorn, а работоспособность API вместе с базой. Запрос отправляется через стандартный модуль Python `urllib.request`, отдельный curl в образ устанавливать не пришлось.

### .dockerignore и секреты

Чтобы случайно не перенести в контекст сборки локальное виртуальное окружение, настройки IDE, секреты и скриншоты, создала [.dockerignore](../../.dockerignore):

```gitignore
.git/
.idea/
.venv/
.env
.env.*
**/.env
**/.env.*
**/__pycache__/
**/*.pyc
**/*.pyo
.pytest_cache/
.coverage
*.sqlite3
nginx/runtime/
nginx/tls/
docs/
```

Особенно важно исключить `.env`, `.env.*` и каталоги `nginx/tls/` и `nginx/runtime/`, где находятся локальные файлы предыдущей лабораторной, включая TLS-ключи и данные для Basic Authentication. Правила применяются и к плохому, и к хорошему образу.

## 5. Сравнение образов

### Размер

Собрала оба образа:

```powershell
docker build -f Dockerfile.bad -t wishtrack-backend:bad .
docker build -f Dockerfile -t wishtrack-backend:good .
docker image ls wishtrack-backend

docker image inspect wishtrack-backend:bad --format '{{.Size}}'
docker image inspect wishtrack-backend:good --format '{{.Size}}'
```

[![Сравнение размеров плохого и хорошего образов](screenshots/02_image_sizes.png)](screenshots/02_image_sizes.png)

| Показатель | Плохой образ | Хороший образ |
|---|---:|---:|
| Disk Usage (из вывода Docker) | 1,72 ГБ | 359 МБ |
| Content Size (из вывода Docker) | 456 МБ | 85,4 МБ |
| Размер по `docker image inspect`, байт | 1 719 456 041 | 359 385 996 |

По значению `.Size` хороший образ примерно в **4,78 раза меньше** плохого, то есть его размер сократился на **79,1%**. Даже без удаления каких-либо функций приложения разница получилась довольно впечатляющей.

### Кеширование и время пересборки

Теперь проверила, сколько времени займёт повторная сборка после небольшого изменения кода. В файле `app/main.py` временно изменила только версию API, с `2.8.0` на `2.8.1`:

```python
app = FastAPI(title="WishTrack API", version="2.8.1", lifespan=lifespan)
```

Оба образа уже были собраны, поэтому эксперимент проводила с имеющимся кешем, не используя `--no-cache`. Поскольку я работаю в PowerShell, вместо `time docker build` воспользовалась `Measure-Command`.

Сначала пересобрала плохой образ:

```powershell
$badTime = Measure-Command {
    docker build --progress=plain -f Dockerfile.bad -t wishtrack-backend:bad . | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "Build failed" }
}
Write-Host ("Bad image rebuild: {0:F2} s" -f $badTime.TotalSeconds)
```

[![Пересборка плохого образа с повторной установкой зависимостей](screenshots/03_bad_rebuild.png)](screenshots/03_bad_rebuild.png)

Как и ожидалось, после изменения исходного кода Docker повторно скачал и установил зависимости. Плюс pip отдельно предупредил о запуске установки от `root`. Пересборка заняла **42,68 с**.

Затем, не меняя код повторно, пересобрала хороший образ:

```powershell
$goodTime = Measure-Command {
    docker build --progress=plain -f Dockerfile -t wishtrack-backend:good . | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "Build failed" }
}
Write-Host ("Good image rebuild: {0:F2} s" -f $goodTime.TotalSeconds)
```

[![Пересборка хорошего образа с использованием кеша](screenshots/04_good_rebuild.png)](screenshots/04_good_rebuild.png)

Слой с копированием `requirements.txt`, установка библиотек и перенос виртуального окружения имеют статус `CACHED`. Docker пересобрал изменённый слой с каталогом `app`, а затем экспортировал образ. На этот раз процесс занял всего **2,59 с**.

Посчитала ускорение:

```powershell
Write-Host ("Bad image:  {0:F2} s" -f $badTime.TotalSeconds)
Write-Host ("Good image: {0:F2} s" -f $goodTime.TotalSeconds)
Write-Host ("Speedup:    {0:F2}x" -f ($badTime.TotalSeconds / $goodTime.TotalSeconds))
```

[![Сравнение времени пересборки](screenshots/05_rebuild_comparison.png)](screenshots/05_rebuild_comparison.png)

| Показатель | Плохой образ | Хороший образ |
|---|---:|---:|
| Время пересборки | 42,68 с | 2,59 с |
| Установка зависимостей | Выполнена заново | CACHED |

В этом эксперименте пересборка оптимизированного образа оказалась в **16,48 раза быстрее**. Из-за порядка инструкций в плохом Dockerfile даже безобидное изменение номера версии вынуждает заново выполнять самую затратную часть сборки. В хорошем Dockerfile установка зависимостей отделена от копирования исходного кода.

После эксперимента вернула версию API `2.8.0` и пересобрала хороший образ с исходным кодом.

## 6. Docker Compose

Теперь нужно было собрать все части WishTrack в один стек. Для этого создала отдельный образ фронтенда, использовала оптимизированный образ бэкенда и добавила PostgreSQL на базе официального образа. Схема получилась такой:

```text
Браузер
   │ HTTP (127.0.0.1:8080)
   ▼
[ frontend: Nginx ] ── frontend_net ── [ backend: FastAPI ]
                                                │
                                            backend_net
                                                │
                                                ▼
                                        [ db: PostgreSQL ]
                                                │
                                          postgres_data
```

Наружу опубликован только порт Nginx. Бэкенд подключён к обеим сетям, а PostgreSQL не имеет общей сети с фронтендом.

### Фронтенд

Создала [Dockerfile.frontend](../../Dockerfile.frontend):

```dockerfile
FROM nginx:stable-alpine

COPY nginx/docker.conf /etc/nginx/conf.d/default.conf

COPY app/static/ /usr/share/nginx/html/static/

EXPOSE 80
```

Контейнер Nginx самостоятельно отдаёт статические файлы и проксирует запросы к API. Для него подготовила отдельную [конфигурацию nginx/docker.conf](../../nginx/docker.conf):

```nginx
server {
    listen 80;
    server_name localhost;

    root /usr/share/nginx/html;
    charset utf-8;
    client_max_body_size 64m;
    absolute_redirect off;

    location = / {
        add_header Cache-Control "no-cache, must-revalidate" always;
        try_files /static/index.html =404;
    }

    location ~ ^/(u/[a-zA-Z0-9_]+|wish/[0-9]+)/?$ {
        add_header Cache-Control "no-cache, must-revalidate" always;
        try_files /static/index.html =404;
    }

    location = /static/index.html {
        return 307 /;
    }

    location ^~ /static/ {
        add_header Cache-Control "no-cache, must-revalidate" always;
        try_files $uri =404;
    }

    location = /api {
        return 308 /api/;
    }

    location /api/ {
        proxy_pass http://backend:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $http_host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }

    location = /docs {
        proxy_pass http://backend:8000;
    }

    location = /openapi.json {
        proxy_pass http://backend:8000;
    }

    location = /redoc {
        proxy_pass http://backend:8000;
    }

    location / {
        return 404;
    }
}
```

Вместо локального адреса бэкенда использую `backend:8000` — Docker разрешает имя сервиса внутри общей сети. Помимо маршрута `/`, сохранила обработку адресов `/u/...` и `/wish/...`, чтобы интерфейс просмотра чужих вишлистов и отдельных желаний не сломался после перехода в контейнеры. Запросы к `/api/`, а также документация FastAPI направляются к бэкенду.

Конфигурация первой лабораторной с HTTPS и балансировкой осталась отдельным способом запуска. Для контейнерного локального развёртывания достаточно адреса `http://127.0.0.1:8080`.

### Переменные окружения

У WishTrack уже был локальный файл `.env` с настройками PostgreSQL. Чтобы не менять рабочую базу данных предыдущих лабораторных, завела отдельный `.env.docker`. В репозитории находится только [шаблон .env.docker.example](../../.env.docker.example):

```dotenv
DB_NAME=wishtrack
DB_USER=wishtrack_user
DB_PASSWORD=change_me

TELEGRAM_BOT_USERNAME=
TELEGRAM_BOT_TOKEN=
TELEGRAM_PROXY=
```

Скопировала шаблон, указала свой пароль в локальном файле и добавила `.env.docker` в `.gitignore`. На этом этапе заметила, что PyCharm успел добавить новый файл в индекс Git ещё до завершения настройки. Убрала его из индекса через `git rm --cached -f -- .env.docker`, не удаляя файл с диска, и проверила правило игнорирования с помощью `git check-ignore -v .env.docker`. Реальные значения паролей и токенов в отчёте не привожу.

### Конфигурация Docker Compose

В корне проекта создала [docker-compose.yml](../../docker-compose.yml):

```yaml
name: wishtrack-lab2

services:
  db:
    image: postgres:16-alpine
    environment:
      POSTGRES_DB: ${DB_NAME}
      POSTGRES_USER: ${DB_USER}
      POSTGRES_PASSWORD: ${DB_PASSWORD}
    volumes:
      - postgres_data:/var/lib/postgresql/data
    networks:
      - backend_net
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -h 127.0.0.1 -U $${POSTGRES_USER} -d $${POSTGRES_DB}"]
      interval: 5s
      timeout: 3s
      retries: 20

  backend:
    build:
      context: .
      dockerfile: Dockerfile
    image: wishtrack-backend:good
    environment:
      DB_HOST: db
      DB_PORT: "5432"
      DB_NAME: ${DB_NAME}
      DB_USER: ${DB_USER}
      DB_PASSWORD: ${DB_PASSWORD}
      COOKIE_SECURE: "0"
      BACKEND_ID: docker-backend
      TELEGRAM_BOT_USERNAME: ${TELEGRAM_BOT_USERNAME:-}
      TELEGRAM_BOT_TOKEN: ${TELEGRAM_BOT_TOKEN:-}
      TELEGRAM_PROXY: ${TELEGRAM_PROXY:-}
    depends_on:
      db:
        condition: service_healthy
    networks:
      - frontend_net
      - backend_net

  frontend:
    build:
      context: .
      dockerfile: Dockerfile.frontend
    image: wishtrack-frontend:latest
    ports:
      - "127.0.0.1:8080:80"
    depends_on:
      backend:
        condition: service_healthy
    networks:
      - frontend_net

volumes:
  postgres_data:

networks:
  frontend_net:
    driver: bridge
  backend_net:
    driver: bridge
    internal: true
```

Здесь у меня три сервиса:

- `db` — PostgreSQL с именованным томом `postgres_data`. Параметры подключения берутся из файла переменных окружения, а не записываются с реальными значениями в YAML.
- `backend` — хороший образ бэкенда. Вместо `localhost` в качестве хоста базы данных указан сервис `db`, порт — `5432`. Для локального HTTP установила `COOKIE_SECURE=0`.
- `frontend` — образ Nginx со статикой WishTrack. Контейнерный порт `80` опубликован на адресе `127.0.0.1:8080`.

Для PostgreSQL добавила проверку `pg_isready`. Условие `service_healthy` позволяет сначала дождаться готовности БД и только потом запускать бэкенд, поскольку при старте FastAPI сразу подключается к PostgreSQL и создаёт отсутствующие таблицы. Фронтенд запускается после готовности бэкенда.

Отдельные сети `frontend_net` и `backend_net` обеспечивают разделение сетевых доступов, а параметр `internal: true` изолирует сеть базы от внешнего трафика. Сохранение данных обеспечивает именованный том, примонтированный к каталогу `/var/lib/postgresql/data`. Проверю обе возможности отдельно.

### Запуск

Проверила конфигурацию и запустила стек:

```powershell
docker compose --env-file .env.docker config --quiet
docker compose --env-file .env.docker up -d --build
docker compose --env-file .env.docker ps
```

[![Запуск всех трёх контейнеров и проверка статусов](screenshots/06_compose_up.png)](screenshots/06_compose_up.png)

При запуске Compose создал две сети, именованный том и три контейнера. PostgreSQL и бэкенд получили статус `healthy`, фронтенд запустился. В списке портов видно, что доступ с хоста открыт только к фронтенду через `127.0.0.1:8080`.

## 7. Проверка работоспособности

Первым делом проверила, что приложение действительно запущено от непривилегированного пользователя, а не от `root`.

```powershell
$backendId = docker compose --env-file .env.docker ps -q backend

docker exec $backendId whoami
docker exec $backendId id
docker inspect --format '{{.State.Health.Status}}' $backendId

curl.exe --noproxy "*" -i http://127.0.0.1:8080/api/health
```

[![Проверка непривилегированного пользователя, HEALTHCHECK и API](screenshots/07_backend_checks.png)](screenshots/07_backend_checks.png)

Результаты:

- `whoami` вернула `wishtrack`, а `id` показала UID и GID 10001.
- Статус проверки контейнера — `healthy`.
- Запрос к API через Nginx вернул `HTTP/1.1 200 OK`, заголовок `x-backend-id: docker-backend` и тело ответа `{"status":"ok","database":"ok"}`.

Теперь самое приятное: захотелось увидеть, что WishTrack не просто отвечает на служебный запрос, а действительно работает как приложение. Открыла [http://127.0.0.1:8080/](http://127.0.0.1:8080/) в браузере.

Контейнерный PostgreSQL использует отдельный том, поэтому в нём изначально нет моих старых аккаунтов и желаний. Зарегистрировала тестовый аккаунт `docker_test` и создала желание `Docker volume test` с описанием «Проверка сохранения данных PostgreSQL» и ценой 999 ₽.

[![WishTrack с новым тестовым желанием](screenshots/08_working_application.png)](screenshots/08_working_application.png)

В интерфейсе видны созданное желание, одно предложение и общая стоимость 999 ₽. Таким образом, запрос от браузера проходит через Nginx к FastAPI, а данные сохраняются в новой базе.

## 8. Сохранение данных при пересоздании контейнера

Одним из основных требований этой лабораторной было проверить, что запись переживёт удаление контейнера PostgreSQL. Для этого использовала только что созданное тестовое желание.

### До удаления

Получила идентификатор контейнера, посмотрела примонтированный том и нашла запись в таблице `products`:

```powershell
$oldDbId = docker compose --env-file .env.docker ps -q db

Write-Host "Original container: $oldDbId"
docker inspect --format '{{range .Mounts}}{{println .Name .Destination}}{{end}}' $oldDbId

docker compose --env-file .env.docker exec db psql -U wishtrack_user -d wishtrack -c "SELECT id, name FROM products WHERE name = 'Docker volume test';"
```

[![Запись и именованный том до удаления контейнера](screenshots/09_data_before_removal.png)](screenshots/09_data_before_removal.png)

В базе нашлась одна запись с `id = 1` и названием `Docker volume test`. К контейнеру был подключён том `wishtrack-lab2_postgres_data`.

### Удаление контейнера

Следующим шагом остановила и удалила именно контейнер базы данных:

```powershell
docker stop $oldDbId
docker rm $oldDbId

docker compose --env-file .env.docker ps -a
docker volume ls --filter name=wishtrack-lab2_postgres_data
```

[![Контейнер удалён, именованный том сохранён](screenshots/10_database_removed.png)](screenshots/10_database_removed.png)

После удаления в списке остались только контейнеры фронтенда и бэкенда. Именованный том остался на месте. Именно это и хотелось проверить: удаление контейнера не должно автоматически удалять данные, которые вынесены в отдельный том.

### После пересоздания

Снова подняла PostgreSQL:

```powershell
docker compose --env-file .env.docker up -d --wait db

$newDbId = docker compose --env-file .env.docker ps -q db

Write-Host "Original container: $oldDbId"
Write-Host "New container:      $newDbId"

docker inspect --format '{{range .Mounts}}{{println .Name .Destination}}{{end}}' $newDbId

docker compose --env-file .env.docker exec db psql -U wishtrack_user -d wishtrack -c "SELECT id, name FROM products WHERE name = 'Docker volume test';"
```

[![Сравнение контейнеров и запись после пересоздания PostgreSQL](screenshots/11_data_after_recreation.png)](screenshots/11_data_after_recreation.png)

| Параметр | До удаления | После пересоздания |
|---|---|---|
| ID контейнера (первые 12 символов) | `0451487b9bcc` | `1c777083043c` |
| Именованный том | `wishtrack-lab2_postgres_data` | `wishtrack-lab2_postgres_data` |
| Запись в `products` | `1 — Docker volume test` | `1 — Docker volume test` |

Идентификаторы контейнеров различаются, то есть это действительно другой контейнер. Том сохранился, как и запись в PostgreSQL.

Для окончательной проверки обновила страницу WishTrack в браузере:

[![Вишлист после пересоздания контейнера PostgreSQL](screenshots/12_application_after_recreation.png)](screenshots/12_application_after_recreation.png)

Тестовое желание пережило удаление контейнера: сохранились название, описание, предложение и цена 999 ₽. Пользовательский интерфейс продолжает показывать те же данные.

## 9. Сетевая изоляция

По заданию фронтенд не должен иметь возможности напрямую обратиться к PostgreSQL. Для этого я разделила сервисы на две сети.

Сначала проверила список сетей и состав каждой из них:

```powershell
docker network ls --filter name=wishtrack-lab2

docker network inspect wishtrack-lab2_frontend_net --format '{{range .Containers}}{{println .Name}}{{end}}'

docker network inspect wishtrack-lab2_backend_net --format '{{range .Containers}}{{println .Name}}{{end}}'

docker network inspect wishtrack-lab2_backend_net --format 'Internal: {{.Internal}}'
```

[![Проверка двух сетей и состава контейнеров](screenshots/13_docker_networks.png)](screenshots/13_docker_networks.png)

| Сервис | `frontend_net` | `backend_net` |
|---|:---:|:---:|
| Frontend | Да | Нет |
| Backend | Да | Да |
| PostgreSQL | Нет | Да |

Вывод также подтвердил, что `backend_net` имеет признак `Internal: true`. Но просто показать конфигурацию и список сетей недостаточно — решила проверить соединения на практике.

### Подключение из бэкенда

Выполнила попытку TCP-подключения к `db:5432` из контейнера FastAPI:

```powershell
docker compose --env-file .env.docker exec -T backend python -c "import socket; s=socket.create_connection(('db', 5432), timeout=3); print('Backend -> PostgreSQL: connected'); s.close()"
```

Соединение установилось успешно: `Backend -> PostgreSQL: connected`. Кроме того, убедилась в наличии `nc` и `timeout` в контейнере фронтенда, чтобы результат отрицательных проверок нельзя было объяснить отсутствием этих утилит:

```powershell
docker compose --env-file .env.docker exec -T frontend sh -c 'command -v nc && command -v timeout'
```

[![Подключение Backend к PostgreSQL и проверка наличия утилит во Frontend](screenshots/15_backend_connection.png)](screenshots/15_backend_connection.png)

### Подключение из фронтенда

Сначала попробовала установить соединение с PostgreSQL по имени сервиса:

```powershell
docker compose --env-file .env.docker exec -T frontend sh -c 'timeout 5 nc -w 3 db 5432 </dev/null'
Write-Host "Exit code: $LASTEXITCODE"
```

Команда завершилась с кодом `1`.

Затем получила фактический IP-адрес контейнера PostgreSQL и повторила эксперимент уже по нему. Так я проверила не только доступность по имени сервиса, но и возможность прямого TCP-подключения к адресу БД.

```powershell
$dbId = docker compose --env-file .env.docker ps -q db
$dbIp = docker inspect --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' $dbId

Write-Host "PostgreSQL IP: $dbIp"

docker compose --env-file .env.docker exec -T frontend sh -c "timeout 5 nc -w 3 $dbIp 5432 </dev/null"
Write-Host "Exit code: $LASTEXITCODE"
```

[![Неуспешные попытки подключения из Frontend к PostgreSQL](screenshots/14_network_isolation.png)](screenshots/14_network_isolation.png)

На момент проверки PostgreSQL имел IP-адрес `172.19.0.2`. Попытка подключиться к нему напрямую из фронтенда тоже завершилась с кодом `1`. Подробного сообщения об ошибке в выводе `nc` не было, поэтому результат фиксирую именно по ненулевому коду завершения.

Получается, что бэкенд устанавливает соединение с PostgreSQL, а попытки подключения из фронтенда оказываются неуспешными как по имени, так и по IP. Вместе с проверкой состава сетей это подтверждает требуемую изоляцию.

## 10. Итоги

В первой лабораторной я уже разделила работу фронтенда и API с помощью Nginx, но мне приходилось вручную запускать несколько процессов и следить за путями к конфигурациям. Теперь локальный контейнерный вариант WishTrack можно поднять одной командой Docker Compose — вместе с базой данных и готовыми сетями.

| Что проверяла | Результат |
|---|---|
| Размер оптимизированного образа | 359 МБ против 1,72 ГБ |
| Пересборка после правки одной строки | 2,59 с против 42,68 с, ускорение в 16,48 раза |
| Multi-stage build и закрепление версии Python | Реализованы в основном Dockerfile |
| Пользователь контейнера | `wishtrack`, UID 10001 |
| HEALTHCHECK | `healthy`, API ответил `200 OK` |
| Запуск всего стека | Работают три контейнера |
| Сохранение данных | Запись сохранилась после удаления и пересоздания контейнера PostgreSQL |
| Сетевая изоляция | Прямые подключения из Frontend к PostgreSQL неуспешны; из Backend — успешны |

Больше всего меня впечатлила разница во времени пересборки. До этого порядок строк в Dockerfile мог показаться вопросом оформления, но эксперимент показал, что при частых изменениях приложения от него действительно зависит, сколько времени уходит на повторную сборку. Именованный том оказался не менее полезен: можно удалить контейнер базы данных и создать его заново, не потеряв сохранённый вишлист.

В результате сохранила существующее приложение и получила рабочий контейнерный способ его запуска. Теперь для дальнейшей автоматизации сборки уже есть хороший Dockerfile и готовая конфигурация Docker Compose.
