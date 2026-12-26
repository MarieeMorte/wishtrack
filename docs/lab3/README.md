# Лабораторная работа № 3 — CI/CD

**Борзова Дарья Максимовна, К3240**  
**Дисциплина:** «Введение в облачные технологии»

## 1. Задание

В предыдущих лабораторных работах я разработала [WishTrack](../../README.md), настроила для него Nginx и упаковала фронтенд, бэкенд и PostgreSQL в отдельные контейнеры. В этой работе я настроила автоматическую проверку изменений, сборку и сканирование Docker-образов, их публикацию в реестре и развёртывание сервиса.

Для этого использовала GitHub Actions, GitHub Container Registry (GHCR) и Trivy. Сначала подготовила намеренно плохой пайплайн, затем исправила его недостатки и проверила, что ошибки тестов и критические уязвимости блокируют публикацию и деплой.

## 2. Подготовка окружения

Работу выполняла в отдельной ветке `lab3-ci-cd`, созданной от актуальной `main` после второй лабораторной.

```powershell
git switch main
git pull --ff-only origin main
git switch -c lab3-ci-cd
```

| Инструмент | Версия |
|---|---|
| ОС | Windows 10 22H2, сборка 19045.6456 |
| PowerShell | 5.1 |
| Python (локально) | 3.13.12 |
| Git | 2.53.0.windows.1 |
| Docker | 29.8.2 |
| Docker Compose | 5.5.1 |

Перед настройкой CI проверила локальное окружение и существующие тесты.

```powershell
git branch --show-current
python --version
git --version
docker --version
docker compose version
docker info --format 'Docker Engine OS: {{.OSType}}'
python -m pytest -q --disable-warnings
```

При первом запуске тестов обнаружилась проблема с настройкой `COOKIE_SECURE`: в локальном `.env` после первой лабораторной был включён флаг Secure для сессионной cookie. Тестовый клиент обращается к приложению по HTTP, поэтому cookie не передавалась в последующих запросах и часть тестов авторизации завершалась ошибками.

В [tests/conftest.py](../../tests/conftest.py) я добавила общую фикстуру, которая задаёт настройки только на время теста:

```python
import pytest


@pytest.fixture(autouse=True)
def configure_test_environment(monkeypatch):
    monkeypatch.setenv("COOKIE_SECURE", "0")
```

Рабочий `.env` менять не пришлось. Тесты по-прежнему используют временные SQLite-базы вместо PostgreSQL. После исправления все 56 тестов прошли; pytest вывел 2 предупреждения. Docker Engine работает в режиме Linux-контейнеров.

[![Проверка окружения и запуск тестов](screenshots/01_environment.png)](screenshots/01_environment.png)

## 3. Плохой пайплайн

Подготовила [`.github/workflows/ci-bad.yml`](../../.github/workflows/ci-bad.yml). Он запускается при изменении собственного файла в ветке `lab3-ci-cd` и состоит из одного задания.

```yaml
name: Bad Pipeline

on:
  push:
    branches:
      - lab3-ci-cd
    paths:
      - '.github/workflows/ci-bad.yml'

permissions:
  contents: read

jobs:
  build:
    runs-on: ubuntu-latest

    steps:
      - name: Checkout repository
        uses: actions/checkout@v6

      - name: Set up Python
        uses: actions/setup-python@v6
        with:
          python-version: '3.13'

      - name: Install dependencies
        run: python -m pip install --no-cache-dir -r requirements.txt

      - name: Run tests
        run: python -m pytest -q --disable-warnings
        continue-on-error: true

      - name: Build Docker image
        run: docker build --no-cache -t wishtrack-backend:latest .
```

Несмотря на то, что такой пайплайн способен собрать образ, в нём есть несколько плохих практик.

| Плохая практика | В чём проблема |
|---|---|
| `ubuntu-latest`, версия Python `3.13` | Окружение может измениться между запусками без изменения исходного кода. |
| Actions указаны как `@v6` | Тег может начать указывать на другую ревизию Action. |
| `pip install --no-cache-dir` без внешнего кеша | Зависимости скачиваются заново в каждом запуске. |
| `docker build --no-cache` | Даже неизменившиеся слои образа приходится пересобирать. |
| `continue-on-error: true` для тестов | Ошибки тестов не мешают перейти к сборке образа. |
| Тег образа `latest` | По тегу нельзя определить, из какого коммита собран образ. |
| Нет линтера и сканирования образа | Пайплайн не проверяет ряд ошибок в коде и уязвимости зависимостей. |

У плохого пайплайна нет публикации и деплоя: я использовала его только как пример небезопасного процесса сборки и не передавала в него секреты.

После коммита `e3c0361` GitHub Actions успешно выполнил [Bad Pipeline #1](https://github.com/MarieeMorte/wishtrack/actions/runs/51899280474). Весь запуск занял 1 минуту 38 секунд, из них задание `build` — 1 минуту 21 секунду.

[![Выполнение плохого пайплайна](screenshots/02_bad_pipeline.png)](screenshots/02_bad_pipeline.png)

## 4. Хороший пайплайн

Вместо одного задания я разделила процесс на несколько зависимых этапов в [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml):

```text
Lint and Test
      │
      ▼
Build, Scan and Publish
      ├── Build backend image
      ├── Build frontend image
      ├── Scan images with Trivy
      ├── Upload Trivy reports
      ├── Security gate
      └── Publish images
      │
      ▼
Deploy and Verify
      ├── Deploy with Docker Compose
      └── Verify deployment
```

Сборка, сканирование и публикация находятся в одном задании, чтобы Trivy мог проверить именно те локальные образы, которые потом будут отправлены в GHCR. Деплой зависит от успешного завершения этого задания, а оно, в свою очередь, зависит от результатов линтера и тестов (`needs`).

### Проверка кода и тестирование

Для линтинга выбрала Ruff. Использовала группы правил `F63`, `F7` и `F82`: они проверяют ошибки в выражениях, синтаксисе и обращениях к неопределённым именам. Перед отправкой workflow проверила проект локально:

```powershell
python -m pip install ruff==0.15.7
python -m ruff check --select F63,F7,F82 app tests
```

Получила `All checks passed!`. В отличие от плохого пайплайна, в хорошем ошибки Ruff и pytest не игнорируются.

В заданиях CI указала `ubuntu-24.04`. Версии Actions закрепила полными SHA коммитов, а для Python, Ruff и Trivy использовала конкретные версии. Для установки Python-зависимостей включила кеш pip по файлу `requirements.txt`.

### Сборка и публикация образов

Использовала оптимизированный [Dockerfile](../../Dockerfile) из второй лабораторной и [Dockerfile.frontend](../../Dockerfile.frontend). Для фронтенда вместо плавающего тега Nginx закрепила `nginx:1.30.9-alpine3.24`.

Образы собираются с помощью Docker Buildx. Настроила кеш GitHub Actions отдельно для каждого образа:

```yaml
cache-from: type=gha,scope=backend
cache-to: type=gha,scope=backend,mode=max
```

Для фронтенда используется `scope=frontend`. Это позволяет переиспользовать неизменившиеся слои между запусками, не смешивая кеши разных образов.

Вместо `latest` назначила каждому образу тег, равный полному SHA коммита:

```yaml
BACKEND_IMAGE: ghcr.io/marieemorte/wishtrack-backend:${{ github.sha }}
FRONTEND_IMAGE: ghcr.io/marieemorte/wishtrack-frontend:${{ github.sha }}
TRIVY_IMAGE: aquasec/trivy:0.77.0
```

Сборка выполняется с `load: true` и `push: false`. Публикация происходит отдельным шагом только после security-gate.

### Сканирование Trivy

Trivy запускается в контейнере `aquasec/trivy:0.77.0` и проверяет образы из локального Docker Engine. Сначала для каждого образа сохраняется JSON-отчёт об уязвимостях HIGH и CRITICAL. На этом этапе указан `--exit-code 0`, чтобы сохранить отчёты по обоим образам даже при наличии уязвимостей. В лог также выводится количество найденных записей по каждой категории.

После загрузки отчётов в артефакт `trivy-reports` выполняется отдельная блокирующая проверка:

```yaml
- name: Security gate
  run: |
    for image in "$BACKEND_IMAGE" "$FRONTEND_IMAGE"; do
      echo "Security gate: $image"

      docker run --rm \
        -v /var/run/docker.sock:/var/run/docker.sock \
        -v "$RUNNER_TEMP/trivy-cache:/root/.cache/trivy" \
        "$TRIVY_IMAGE" image \
        --image-src docker \
        --scanners vuln \
        --severity CRITICAL \
        --exit-code 1 \
        --skip-db-update \
        "$image"
    done
```

Если обнаружена хотя бы одна CRITICAL-уязвимость, Trivy завершает шаг с кодом 1. В этом случае вход в GHCR и отправка образов не выполняются. Для обеих проверок в пределах задания используется одна загруженная база уязвимостей.

## 5. Первое сканирование и исправление уязвимостей

Первый запуск хорошего пайплайна [#1](https://github.com/MarieeMorte/wishtrack/actions/runs/51901146325) (коммит `ef12167`) завершился ошибкой. Линтер, тесты и сборка прошли успешно, но задание `Build, Scan and Publish` остановилось на security-gate.

[![Результат первого запуска хорошего пайплайна](screenshots/03_initial_pipeline.png)](screenshots/03_initial_pipeline.png)

[![Загрузка Trivy и начало сканирования](screenshots/04_trivy_initialization.png)](screenshots/04_trivy_initialization.png)

[![Результаты первого сканирования Trivy](screenshots/05_trivy_before.png)](screenshots/05_trivy_before.png)

В бэкенде Trivy обнаружил 14 записей CRITICAL: 9 относились к системным пакетам Debian 12, ещё 5 — к библиотеке Pillow версии 12.3.0. В образе фронтенда критических уязвимостей не было. Отчёты были сформированы, но публикация образов оказалась заблокирована.

[![Security gate остановил публикацию образов](screenshots/06_security_gate_block.png)](screenshots/06_security_gate_block.png)

Для устранения критических уязвимостей внесла следующие изменения:

- в обеих стадиях основного Dockerfile заменила `python:3.13.12-slim-bookworm` на `python:3.13.18-slim-trixie`, перейдя с Debian 12 на Debian 13;
- добавила обновление системных пакетов в финальной стадии Dockerfile (`apt-get update`, `apt-get upgrade -y` и удаление списков apt);
- обновила ограничение версии Pillow в [requirements.txt](../../requirements.txt) до `Pillow>=13.0.0,<14`;
- синхронизировала версию Python в CI с версией контейнерного образа — `3.13.18`.

Multi-stage сборка, непривилегированный пользователь и HEALTHCHECK сохранились.

В [запуске #3](https://github.com/MarieeMorte/wishtrack/actions/runs/51902652111) (коммит `6f6bf79`) повторное сканирование дало следующие результаты:

| Образ | CRITICAL до | CRITICAL после | HIGH до | HIGH после |
|---|---:|---:|---:|---:|
| Backend | 14 | 0 | 87 | 58 |
| Frontend | 0 | 0 | 9 | 9 |

[![Результаты Trivy после обновления образа и зависимостей](screenshots/07_trivy_after.png)](screenshots/07_trivy_after.png)

Security-gate прошёл, и оба образа были опубликованы в GHCR. В логе `Publish images` появились теги и digest отправленных образов.

[![Публикация образов в GHCR](screenshots/08_publish_images.png)](screenshots/08_publish_images.png)

Оставшиеся HIGH-уязвимости не означают, что образы полностью безопасны. По JSON-отчёту финальной сборки у 53 из 58 записей HIGH бэкенда Trivy не указал исправленную версию системного пакета Debian. Ещё 5 относятся к Python-пакетам (msgpack, setuptools и urllib3). Девять записей фронтенда относятся к пакетам Alpine (busybox, busybox-binsh и ssl_client). Для этих 14 записей исправленные версии указаны, но я их не устранила. В рамках лабораторной блокирующим порогом оставила CRITICAL, а HIGH сохранила в отчётах для дальнейшего контроля. Количество в таблице — число записей Trivy, а не обязательно число уникальных CVE.

## 6. Автоматический деплой

Для развёртывания использовала собственный компьютер с Windows и Docker Desktop. Сборка и проверки по-прежнему выполняются на GitHub-hosted runner, а деплой — на self-hosted runner, которому доступен локальный Docker Engine.

На время подключения runner сделала репозиторий приватным, чтобы не предоставлять посторонним возможность запускать задания на моём компьютере. В настройках репозитория (`Settings → Actions → Runners`) зарегистрировала runner для Windows x64, версия 2.338.2. Назначила имя и дополнительную метку `wishtrack-lab3`. Runner запустила в отдельном окне PowerShell командой:

```powershell
.\run.cmd
```

На странице настроек появился runner со статусом `Idle`.

[![Зарегистрированный self-hosted runner](screenshots/09_self_hosted_runner.png)](screenshots/09_self_hosted_runner.png)

### Секреты и права доступа

| Имя | Назначение |
|---|---|
| `GITHUB_TOKEN` | Автоматически выдаваемый GitHub токен для входа в GHCR. Для публикации задано `packages: write`, для деплоя — `packages: read`. |
| `LAB3_DB_PASSWORD` | Repository secret с паролем отдельной контейнерной PostgreSQL. Передаётся в переменную `DB_PASSWORD` только на этапе деплоя. |
| `LAB3_DEPLOY_ENABLED` | Repository variable, управляющая выполнением задания деплоя. Во время экспериментов установлена в `true`. |

По умолчанию для workflow оставила только `contents: read`. В checkout отключила сохранение учётных данных (`persist-credentials: false`). Пароли, токены Telegram-бота и регистрационный токен runner не добавляла в репозиторий. Для лабораторного деплоя параметры Telegram оставила незаполненными.

### Docker Compose

Для автоматического развёртывания создала отдельный [docker-compose.deploy.yml](../../docker-compose.deploy.yml). В нём нет локальной сборки фронтенда и бэкенда: ссылки на уже опубликованные образы передаются через переменные окружения.

```text
GitHub Container Registry
           │ docker compose pull
           ▼
Windows self-hosted runner (Docker Linux Engine)
           │
           ▼
127.0.0.1:8081 → Nginx → FastAPI → PostgreSQL
                                       │
                    wishtrack-lab3_postgres_data
```

Для PostgreSQL закрепила образ `postgres:16.16-alpine3.25`. Сохранила две сети из второй лабораторной и изоляцию базы в `backend_net`. Проект называется `wishtrack-lab3`, фронтенд слушает `127.0.0.1:8081`, а данные PostgreSQL хранятся в отдельном именованном томе `wishtrack-lab3_postgres_data`. Таким образом, существующий стек второй лабораторной на порту 8080 и его том не пришлось изменять.

<details>
<summary>Конфигурация docker-compose.deploy.yml</summary>

```yaml
name: wishtrack-lab3

services:
  db:
    image: postgres:16.16-alpine3.25
    environment:
      POSTGRES_DB: wishtrack
      POSTGRES_USER: wishtrack_user
      POSTGRES_PASSWORD: ${DB_PASSWORD:?DB_PASSWORD is required}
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
    image: ${BACKEND_IMAGE:?BACKEND_IMAGE is required}
    environment:
      DB_HOST: db
      DB_PORT: "5432"
      DB_NAME: wishtrack
      DB_USER: wishtrack_user
      DB_PASSWORD: ${DB_PASSWORD:?DB_PASSWORD is required}
      COOKIE_SECURE: "0"
      BACKEND_ID: cicd-backend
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
    image: ${FRONTEND_IMAGE:?FRONTEND_IMAGE is required}
    ports:
      - "127.0.0.1:8081:80"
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

</details>

### Проверка развёртывания

В задании `Deploy and Verify` указала метки своего runner: `[self-hosted, Windows, X64, wishtrack-lab3]`. Для исключения одновременного изменения одного Compose-проекта настроила группу `concurrency: wishtrack-lab3` с `cancel-in-progress: false`.

После входа в GHCR runner выполняет следующие команды:

```powershell
docker compose -f docker-compose.deploy.yml pull
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

docker compose -f docker-compose.deploy.yml up -d --no-build --pull never --wait --wait-timeout 120
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

docker compose -f docker-compose.deploy.yml ps
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
```

Флаг `--no-build` исключает повторную сборку образов на runner. После загрузки образов `--pull never` использует локальные копии с заданными тегами, а `--wait` ожидает готовности контейнеров. Затем отдельный шаг проверяет доступность API:

```powershell
curl.exe --noproxy "*" -fsS -i --retry 5 --retry-connrefused --retry-delay 2 http://127.0.0.1:8081/api/health
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
```

Флаг `--noproxy "*"` нужен, чтобы запрос к локальному адресу не отправлялся через прокси. Флаг `-f` позволяет завершить проверку с ошибкой при HTTP-ответе с кодом 400 или выше.

В [запуске #4](https://github.com/MarieeMorte/wishtrack/actions/runs/51905156804) (коммит `83eb8f0`) runner загрузил образы с нужным SHA из GHCR и запустил контейнеры.

[![Загрузка образов при автоматическом деплое](screenshots/10_deploy_pull.png)](screenshots/10_deploy_pull.png)

[![Запуск и проверка состояния контейнеров WishTrack](screenshots/11_deploy_containers.png)](screenshots/11_deploy_containers.png)

Curl получил `HTTP/1.1 200 OK`, заголовок `x-backend-id: cicd-backend` и ответ:

```json
{"status":"ok","database":"ok"}
```

Это подтверждает, что запрос через Nginx дошёл до FastAPI, а бэкенд успешно подключился к PostgreSQL.

[![Автоматическая проверка доступности WishTrack через curl](screenshots/12_healthcheck.png)](screenshots/12_healthcheck.png)

## 7. Проверка блокировки деплоя при падающем тесте

После подключения деплоя я временно создала файл `tests/test_ci_gate.py`:

```python
def test_deployment_gate():
    assert False, "Intentional failure for CI/CD demonstration"
```

Отправила его в репозиторий отдельным коммитом:

```powershell
git add tests/test_ci_gate.py
git commit -m "test: intentionally fail CI deployment gate"
git push
```

В [запуске #5](https://github.com/MarieeMorte/wishtrack/actions/runs/51906338943) (коммит `3d94b00`) результат pytest — 1 failed, 56 passed, 2 warnings. Задание `Lint and Test` завершилось с кодом 1.

[![Намеренно падающий тест в GitHub Actions](screenshots/13_failing_test_log.png)](screenshots/13_failing_test_log.png)

Сборка, сканирование, публикация и деплой были пропущены.

[![Блокировка следующих заданий при ошибке теста](screenshots/14_test_gate_block.png)](screenshots/14_test_gate_block.png)

Чтобы проверить, не затронул ли неудачный запуск уже развёрнутый сервис, посмотрела список его контейнеров и повторила запрос к API:

```powershell
docker ps --filter "label=com.docker.compose.project=wishtrack-lab3" --format "table {{.Names}}\t{{.Image}}\t{{.Status}}"
curl.exe --noproxy "*" -i http://127.0.0.1:8081/api/health
```

Фронтенд и бэкенд продолжили работать на образах предыдущего успешного коммита `83eb8f0`, а API вернул HTTP 200.

[![Предыдущая версия сервиса работает после неудачного теста](screenshots/15_previous_deployment.png)](screenshots/15_previous_deployment.png)

После проверки удалила временный тест и отправила исправление. Следующий [запуск #6](https://github.com/MarieeMorte/wishtrack/actions/runs/51907098580) (коммит `a6c0a6c`) прошёл успешно, включая деплой.

## 8. Проверка блокировки деплоя при CRITICAL-уязвимостях

Первый неудачный запуск уже показал, что Trivy блокирует публикацию, но на тот момент задание деплоя ещё не было подключено. Поэтому после настройки полного пайплайна я отдельно проверила его реакцию на уязвимый образ.

Временно заменила базовый образ в обеих стадиях Dockerfile на `python:3.13.12-bookworm` и убрала обновление системных пакетов из финальной стадии. Обновлённую версию Pillow при этом оставила. Изменения отправила отдельным коммитом `87e7b1e` (`test: demonstrate critical vulnerabilities in full base image`).

В [запуске #7](https://github.com/MarieeMorte/wishtrack/actions/runs/51907649823) все 56 тестов прошли, но Trivy обнаружил значительно больше уязвимостей в полноразмерном образе Debian 12:

- backend: 93 CRITICAL и 2361 HIGH;
- frontend: 0 CRITICAL и 9 HIGH.

[![Результаты сканирования намеренно уязвимого образа](screenshots/16_vulnerable_image.png)](screenshots/16_vulnerable_image.png)

Security-gate завершился с кодом 1. Шаг публикации образов не был выполнен, а `Deploy and Verify` получил статус Skipped. До локального runner этот уязвимый образ не дошёл.

[![Security gate блокирует автоматический деплой](screenshots/17_security_gate_deploy_block.png)](screenshots/17_security_gate_deploy_block.png)

После эксперимента вернула исправленный Dockerfile из предыдущего успешного коммита. Образ снова основан на `python:3.13.18-slim-trixie` с обновлением системных пакетов.

```powershell
git restore --source=a6c0a6c -- Dockerfile
git add Dockerfile
git commit -m "fix: restore patched slim backend image"
git push
```

## 9. Итоговый запуск

После восстановления Dockerfile [запуск #8](https://github.com/MarieeMorte/wishtrack/actions/runs/51908572322) (коммит `46ae88f`) завершился успешно на всех этапах за 4 минуты 4 секунды.

[![Успешное выполнение полного пайплайна WishTrack](screenshots/18_final_pipeline.png)](screenshots/18_final_pipeline.png)

| Этап | Результат |
|---|---|
| Ruff | All checks passed |
| pytest | 56 passed, 2 warnings |
| Сборка | Собраны backend и frontend |
| Trivy (backend) | 0 CRITICAL, 58 HIGH |
| Trivy (frontend) | 0 CRITICAL, 9 HIGH |
| Security gate | Success |
| Публикация | Оба образа отправлены в GHCR |
| Деплой | Контейнеры обновлены на self-hosted runner |
| Проверка доступности | HTTP 200, `{"status":"ok","database":"ok"}` |

В логах финального запуска также проверила работу кеширования: при настройке Python появился вывод `Cache restored successfully`, а Buildx импортировал кеш из GitHub Actions (`importing cache manifest from gha`), в том числе переиспользовал слои фронтенда (`CACHED`).

Оба образа опубликованы с одним и тем же тегом, соответствующим коммиту:

```text
ghcr.io/marieemorte/wishtrack-backend:46ae88f214c551af7ff74c23dc53a4c1271c3328
ghcr.io/marieemorte/wishtrack-frontend:46ae88f214c551af7ff74c23dc53a4c1271c3328
```

PostgreSQL не пересоздавалась при обновлении образов приложения: в финальном запуске контейнер БД уже работал около 33 минут. Данные в именованном томе сохраняются между деплоями.

Сам workflow содержит три задания, каждое из которых отвечает за свой этап. Ниже привела его итоговую конфигурацию.

<details>
<summary>Полная конфигурация ci.yml</summary>

```yaml
name: WishTrack CI/CD

on:
  push:
    branches:
      - lab3-ci-cd
      - main
    paths-ignore:
      - 'docs/**'
      - 'README.md'

permissions:
  contents: read

env:
  BACKEND_IMAGE: ghcr.io/marieemorte/wishtrack-backend:${{ github.sha }}
  FRONTEND_IMAGE: ghcr.io/marieemorte/wishtrack-frontend:${{ github.sha }}
  TRIVY_IMAGE: aquasec/trivy:0.77.0

jobs:
  lint-test:
    name: Lint and Test
    runs-on: ubuntu-24.04
    timeout-minutes: 10

    steps:
      - name: Checkout repository
        uses: actions/checkout@d23441a48e516b6c34aea4fa41551a30e30af803
        with:
          persist-credentials: false

      - name: Set up Python
        uses: actions/setup-python@ece7cb06caefa5fff74198d8649806c4678c61a1
        with:
          python-version: '3.13.18'
          cache: pip
          cache-dependency-path: requirements.txt

      - name: Install dependencies
        run: |
          python -m pip install -r requirements.txt
          python -m pip install ruff==0.15.7

      - name: Run Ruff
        run: python -m ruff check --select F63,F7,F82 app tests

      - name: Run pytest
        run: python -m pytest -q --disable-warnings

  build-scan-publish:
    name: Build, Scan and Publish
    needs: lint-test
    runs-on: ubuntu-24.04
    timeout-minutes: 20

    permissions:
      contents: read
      packages: write

    steps:
      - name: Checkout repository
        uses: actions/checkout@d23441a48e516b6c34aea4fa41551a30e30af803
        with:
          persist-credentials: false

      - name: Set up Docker Buildx
        uses: docker/setup-buildx-action@f87e5991a6d7451dcb8d9637bfbc97413f497069

      - name: Build backend image
        uses: docker/build-push-action@c3c9e263c25d99ce0380d002d59b67737d91b0dc
        with:
          context: .
          file: Dockerfile
          platforms: linux/amd64
          load: true
          push: false
          tags: ${{ env.BACKEND_IMAGE }}
          cache-from: type=gha,scope=backend
          cache-to: type=gha,scope=backend,mode=max

      - name: Build frontend image
        uses: docker/build-push-action@c3c9e263c25d99ce0380d002d59b67737d91b0dc
        with:
          context: .
          file: Dockerfile.frontend
          platforms: linux/amd64
          load: true
          push: false
          tags: ${{ env.FRONTEND_IMAGE }}
          cache-from: type=gha,scope=frontend
          cache-to: type=gha,scope=frontend,mode=max

      - name: Scan images with Trivy
        run: |
          mkdir -p "$RUNNER_TEMP/trivy-cache"

          for component in backend frontend; do
            image="ghcr.io/marieemorte/wishtrack-${component}:${GITHUB_SHA}"
            report="$RUNNER_TEMP/trivy-${component}.json"

            echo "Image: $image"

            docker run --rm \
              -v /var/run/docker.sock:/var/run/docker.sock \
              -v "$RUNNER_TEMP/trivy-cache:/root/.cache/trivy" \
              "$TRIVY_IMAGE" image \
              --image-src docker \
              --scanners vuln \
              --severity HIGH,CRITICAL \
              --format json \
              --exit-code 0 \
              "$image" > "$report"

            jq -r '[.Results[]?.Vulnerabilities[]?] | "CRITICAL: \(map(select(.Severity == "CRITICAL")) | length) | HIGH: \(map(select(.Severity == "HIGH")) | length)"' "$report"
          done

      - name: Upload Trivy reports
        uses: actions/upload-artifact@b7c566a772e6b6bfb58ed0dc250532a479d7789f
        with:
          name: trivy-reports
          path: ${{ runner.temp }}/trivy-*.json
          retention-days: 7

      - name: Security gate
        run: |
          for image in "$BACKEND_IMAGE" "$FRONTEND_IMAGE"; do
            echo "Security gate: $image"

            docker run --rm \
              -v /var/run/docker.sock:/var/run/docker.sock \
              -v "$RUNNER_TEMP/trivy-cache:/root/.cache/trivy" \
              "$TRIVY_IMAGE" image \
              --image-src docker \
              --scanners vuln \
              --severity CRITICAL \
              --exit-code 1 \
              --skip-db-update \
              "$image"
          done

      - name: Log in to GHCR
        uses: docker/login-action@8aa5831fb8d48d8f76594c7ddde61ae58019f550
        with:
          registry: ghcr.io
          username: ${{ github.actor }}
          password: ${{ secrets.GITHUB_TOKEN }}

      - name: Publish images
        run: |
          docker push "$BACKEND_IMAGE"
          docker push "$FRONTEND_IMAGE"


  deploy:
    name: Deploy and Verify
    needs: build-scan-publish
    if: ${{ vars.LAB3_DEPLOY_ENABLED == 'true' }}
    runs-on: [self-hosted, Windows, X64, wishtrack-lab3]
    timeout-minutes: 10

    concurrency:
      group: wishtrack-lab3
      cancel-in-progress: false

    permissions:
      contents: read
      packages: read

    steps:
      - name: Checkout repository
        uses: actions/checkout@d23441a48e516b6c34aea4fa41551a30e30af803
        with:
          persist-credentials: false

      - name: Log in to GHCR
        uses: docker/login-action@8aa5831fb8d48d8f76594c7ddde61ae58019f550
        with:
          registry: ghcr.io
          username: ${{ github.actor }}
          password: ${{ secrets.GITHUB_TOKEN }}

      - name: Deploy with Docker Compose
        shell: powershell
        env:
          DB_PASSWORD: ${{ secrets.LAB3_DB_PASSWORD }}
        run: |
          docker compose -f docker-compose.deploy.yml pull
          if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

          docker compose -f docker-compose.deploy.yml up -d --no-build --pull never --wait --wait-timeout 120
          if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

          docker compose -f docker-compose.deploy.yml ps
          if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

      - name: Verify deployment
        shell: powershell
        run: |
          curl.exe --noproxy "*" -fsS -i --retry 5 --retry-connrefused --retry-delay 2 http://127.0.0.1:8081/api/health
          if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
```

</details>

## 10. Вывод

Настроила CI/CD для WishTrack: при отправке изменений GitHub Actions проверяет код и тесты, собирает два Docker-образа, сканирует их и публикует только после прохождения security-gate. При включённом деплое локальный runner загружает опубликованные образы, обновляет Compose-проект и проверяет доступность API через curl.

Проверила обе причины, по которым развёртывание должно останавливаться: падающий тест и обнаружение CRITICAL-уязвимостей. В обоих случаях задания деплоя не выполнялись. После удаления временного теста и восстановления исправленного базового образа полный пайплайн прошёл успешно.
