# Лабораторная работа № 1 — Nginx (обычная часть)

**Борзова Дарья Максимовна, К3240**  
**Дисциплина:** «Введение в облачные технологии»

## 1. Задание

В предыдущей лабораторной я разработала [WishTrack](../../README.md) — сервис для ведения вишлистов и сравнения цен в разных магазинах. В нём уже есть фронтенд на HTML, CSS и JavaScript, бэкенд на FastAPI и отдельная база данных PostgreSQL.

В этой лабораторной нужно было поставить перед сервисом Nginx, настроить HTTPS, разделить обработку запросов к фронтенду и API и добиться того, чтобы приложение продолжало работать при остановке одного из двух экземпляров бэкенда. Помимо этого, требовалось настроить виртуальные хосты, `alias`, ограничение частоты запросов, Basic Authentication и свою страницу 404.

Вместо того чтобы делать ещё один сайт исключительно ради этой лабы, я использовала уже работающий WishTrack. Второй, демонстрационный сайт понадобился только для проверки виртуальных хостов.

## 2. Подготовка окружения

Работаю на Windows 10, поэтому решила использовать нативную Windows-версию Nginx, без Docker и WSL — до Docker ещё успеем добраться.

| Инструмент | Версия |
|---|---|
| ОС | Windows 10 |
| Nginx | 1.31.11 |
| Python | 3.13.12 |
| Git | 2.53.0.windows.1 |
| OpenSSL | 3.5.5 |
| curl | 8.13.0 |
| PowerShell | 5.1 |

Скачала Nginx с [официального сайта](https://nginx.org/en/download.html), распаковала его в `C:\nginx` и проверила версию. В репозитории создала отдельную ветку `lab1-nginx`, чтобы не трогать рабочую версию нулевой лабораторной до завершения изменений.

Для локальной работы выбрала два домена. Добавила их в файл `C:\Windows\System32\drivers\etc\hosts`:

```text
127.0.0.1 wishtrack.test
127.0.0.1 demo.test
```

Таким образом, оба имени указывают на мой компьютер, а Nginx будет различать проекты по имени хоста. Покупать домен и настраивать внешний DNS для этой работы не понадобилось.

![Проверка версий инструментов и локальных доменов](screenshots/01_environment.png)

В проекте создала каталог `nginx/` для дополнительных страниц и локальных файлов настройки. Сгенерированные ключи, сертификат, хеш пароля и логи не должны попадать в репозиторий, поэтому каталоги `nginx/tls/` и `nginx/runtime/` добавила в `.gitignore`. Стандартный файл `mime.types` скопировала из установленного Nginx.

## 3. HTTPS: самоподписанный сертификат

Развёртывание локальное, поэтому решила обойтись одним самоподписанным сертификатом для обоих доменов. В конфигурации [openssl.cnf](../../nginx/openssl.cnf) указала оба имени в Subject Alternative Name (SAN). Это позволяет использовать сертификат и для `wishtrack.test`, и для `demo.test`.

![Конфигурация сертификата OpenSSL](screenshots/02_tls_configuration.png)

Для генерации использовала OpenSSL, который уже входит в Git for Windows:

```powershell
$openssl = "C:\Program Files\Git\usr\bin\openssl.exe"

& $openssl req -x509 -newkey rsa:2048 -sha256 -nodes `
    -days 365 `
    -keyout nginx/tls/wishtrack.key `
    -out nginx/tls/wishtrack.crt `
    -config nginx/openssl.cnf
```

С первой попытки сертификат не создался. OpenSSL с энтузиазмом генерировал ключ, а потом выдал `Error: No objects specified in config file`. Оказалось, что конфигурацию я случайно вставила в `nginx.conf` вместо `openssl.cnf`. Исправила файлы и повторила команду.

Проверила, что сертификат действительно выпущен на нужные домены и действует один год:

```powershell
& $openssl x509 -in nginx/tls/wishtrack.crt `
    -noout -subject -dates -ext subjectAltName
```

![Срок действия сертификата и оба доменных имени](screenshots/03_tls_certificate.png)

Впоследствии браузер закономерно показал предупреждение `ERR_CERT_AUTHORITY_INVALID`. Сертификат выпущен мной, а не доверенным центром сертификации. Для локальной проверки сделала исключение только для своего тестового сайта. В curl использовала флаг `-k`, поскольку проверяю именно локальный самоподписанный сертификат.

## 4. Подготовка двух экземпляров бэкенда

Чтобы видеть, какой из экземпляров FastAPI обработал запрос, добавила в [app/main.py](../../app/main.py) HTTP-заголовок:

```python
response.headers["X-Backend-ID"] = os.getenv("BACKEND_ID", "local")
```

Первому экземпляру присвоила идентификатор `backend-1`, второму — `backend-2`. В остальном это один и тот же бэкенд, использующий общую PostgreSQL.

В `.env` выставила `COOKIE_SECURE=1`, чтобы сессионные cookie передавались по HTTPS.

Запустила экземпляры в двух терминалах.

```powershell
$env:BACKEND_ID = "backend-1"

.\.venv\Scripts\python.exe -m uvicorn app.main:app `
    --host 127.0.0.1 --port 8001
```

```powershell
$env:BACKEND_ID = "backend-2"

.\.venv\Scripts\python.exe -m uvicorn app.main:app `
    --host 127.0.0.1 --port 8002
```

Сначала проверила их напрямую, без Nginx:

```powershell
curl.exe -i http://127.0.0.1:8001/api/health
curl.exe -i http://127.0.0.1:8002/api/health
```

Оба ответили `200 OK`, вернули разные идентификаторы и подтвердили доступность базы данных (`"database":"ok"`). Можно переходить к работе с Nginx.

![Два работающих экземпляра API с разными идентификаторами](screenshots/04_backends.png)

## 5. Конфигурация и запуск Nginx

Полная конфигурация находится в [nginx.conf](../../nginx.conf), а воспроизводимая инструкция запуска — в [основном README проекта](../../README.md).

Итоговая архитектура выглядит так:

```text
Браузер ── HTTPS :443 ── Nginx ── HTML, CSS, JS
                          │
                          ├── FastAPI :8001 ──┐
                          └── FastAPI :8002 ──┴── PostgreSQL
```

Проверила синтаксис файла:

```powershell
$nginx = "C:\nginx\nginx.exe"
$prefix = (Get-Location).Path.Replace('\','/') + '/'

& $nginx -p $prefix -c nginx.conf -t
```

При первой проверке Nginx вывел предупреждение, что не может открыть стандартный файл `logs/error.log` в префиксе проекта. При этом синтаксис конфигурации был корректным, проверка завершилась успешно, а в самой конфигурации предусмотрен собственный путь к журналу — `nginx/runtime/error.log`.

![Проверка синтаксиса конфигурации Nginx](screenshots/05_nginx_config_check.png)

Запустила Nginx отдельным процессом:

```powershell
Start-Process -FilePath $nginx `
    -ArgumentList "-p `"$prefix`" -c nginx.conf" `
    -WorkingDirectory (Get-Location).Path
```

Теперь внешний адрес сервиса — `https://wishtrack.test/`, а сам FastAPI не требуется открывать напрямую в браузере.

### Перенаправление HTTP на HTTPS

Для известных доменов Nginx слушает порт 80 и возвращает постоянный редирект на HTTPS:

```nginx
server {
    listen 127.0.0.1:80;
    server_name wishtrack.test demo.test;

    return 301 https://$host$request_uri;
}
```

Параметр `$request_uri` сохраняет путь и параметры исходного запроса.

```powershell
curl.exe -I http://wishtrack.test/
curl.exe -k -I https://wishtrack.test/
```

В первом случае получила `301 Moved Permanently` и `Location: https://wishtrack.test/`, во втором — `200 OK`. Значит, принудительное перенаправление работает.

![Ответы на HTTP- и HTTPS-запросы](screenshots/06_http_https.png)

## 6. Разделение фронтенда и бэкенда

До этой лабораторной FastAPI обслуживал не только API, но и фронтенд. Теперь HTML, CSS, JavaScript и шрифты отдаёт непосредственно Nginx. Запросы к `/api/`, наоборот, проксируются на бэкенд.

Для главной страницы и статических файлов использовала такие блоки:

```nginx
root app/static;

location = / {
    add_header Cache-Control "no-cache, must-revalidate" always;
    try_files /index.html =404;
}

location ^~ /static/ {
    root app;
    add_header Cache-Control "no-cache, must-revalidate" always;
    try_files $uri =404;
}
```

Отдельно предусмотрела маршруты `/u/username` и `/wish/123`, чтобы не сломать существующие ссылки на чужие вишлисты и отдельные желания.

Проверила отдачу файлов:

```powershell
curl.exe -k -I https://wishtrack.test/static/style.css
curl.exe -k -I https://wishtrack.test/static/script.js
```

Оба получили `200 OK` с корректными MIME-типами (`text/css` и `application/javascript`). В ответах статических файлов нет `X-Backend-ID`: они обслуживаются Nginx, а не одним из экземпляров API.

![Проверка отдачи CSS и JavaScript](screenshots/07_static_files.png)

### Балансировка API

В блоке `upstream` указала два экземпляра бэкенда:

```nginx
upstream wishtrack_backend {
    server 127.0.0.1:8001 max_fails=1 fail_timeout=10s;
    server 127.0.0.1:8002 max_fails=1 fail_timeout=10s;
}
```

В `location /api/` перенаправляю запросы через `proxy_pass http://wishtrack_backend;`. Поскольку отдельный алгоритм не указан, Nginx использует Round Robin — распределение запросов по очереди.

Для проверки отправила шесть запросов к `/api/health` и оставила в выводе статус и идентификатор бэкенда:

```powershell
1..6 | ForEach-Object {
    curl.exe -ksS -D - -o NUL `
        https://wishtrack.test/api/health |
        Select-String "HTTP/|X-Backend-ID"
    Start-Sleep -Milliseconds 200
}
```

Каждый запрос получил `200 OK`. Первым ответил `backend-2`, затем `backend-1`, и так далее. Каждый из двух экземпляров обработал по три запроса.

![Чередование backend-1 и backend-2 при балансировке](screenshots/08_load_balancing.png)

## 7. Alias и виртуальные хосты

Для демонстрации `alias` создала отдельную [страницу документации](../../nginx/public-docs/index.html). Она хранится не в каталоге фронтенда WishTrack, а в `nginx/public-docs/`, но доступна по адресу `https://wishtrack.test/docs/`.

```nginx
location ^~ /docs/ {
    alias nginx/public-docs/;
    index index.html;
}
```

В отличие от `root`, который добавляет URI к корневому каталогу, `alias` заменяет соответствующую часть URI указанным путём.

Для второго виртуального хоста создала [Demo Project](../../nginx/demo/index.html) с отдельным корневым каталогом. В конфигурации у него свой `server_name demo.test`. Оба проекта используют один IP-адрес, порт и сертификат, однако Nginx выбирает нужный блок `server` по доменному имени.

Неизвестный HTTPS-хост обслуживает отдельный блок `default_server`, который возвращает `421`.

Проверила не только то, что страницы открываются, но и то, что API WishTrack нельзя получить через демонстрационный домен.

```powershell
curl.exe -ksS -i https://wishtrack.test/docs/ |
    Select-String "HTTP/|<h1>"

curl.exe -ksS -i https://demo.test/ |
    Select-String "HTTP/|<h1>"

curl.exe -ksS -i https://demo.test/api/health |
    Select-String "HTTP/"

curl.exe -ksS -i https://wishtrack.test/ `
    -H "Host: unknown.test" |
    Select-String "HTTP/"
```

![Проверка alias, двух виртуальных хостов и неизвестного Host](screenshots/09_alias_virtual_hosts.png)

| Запрос | Результат |
|---|---|
| `wishtrack.test/docs/` | 200, WishTrack Documentation |
| `demo.test/` | 200, Demo Project |
| `demo.test/api/health` | 404, API соседнего проекта недоступен |
| Запрос с `Host: unknown.test` | 421 Misdirected Request |

## 8. Ограничение частоты запросов

Следующим шагом было ограничение запросов к API, чтобы один клиент не мог бесконечно нагружать бэкенд.

```nginx
limit_req_zone $binary_remote_addr zone=api_limit:10m rate=10r/s;
limit_req_status 429;
```

Внутри `location /api/` добавила:

```nginx
limit_req zone=api_limit burst=40 nodelay;
```

Средняя допустимая частота — 10 запросов в секунду на IP. `burst=40` разрешает краткий всплеск запросов сверх установленной частоты, а `nodelay` позволяет пропустить допустимые избыточные запросы без искусственной задержки. При превышении лимита сервер возвращает `429 Too Many Requests`.

Отправила 120 запросов с помощью curl (до 25 одновременно):

```powershell
curl.exe -ksS --parallel --parallel-max 25 `
    -o NUL -w "%{http_code}`n" `
    "https://wishtrack.test/api/health?probe=[1-120]" |
    Group-Object |
    Select-Object Name, Count |
    Format-Table -AutoSize
```

В первый раз по транскрипту получилось 47 ответов `200` и 73 ответа `429`. При повторной проверке — 45 и 75 соответственно. Количество ответов зависит от времени поступления запросов, но наличие `429` в обоих тестах подтверждает, что лимит действительно работает.

![Результат повторного теста ограничения частоты запросов](screenshots/10_rate_limit.png)

## 9. Basic Authentication

Для проверки базовой авторизации создала [демонстрационную административную страницу](../../nginx/pages/admin.html). Одноимённый пользователь `admin` относится только к HTTP Basic Authentication в Nginx, а не к аккаунтам WishTrack.

Хеш пароля сгенерировала с помощью OpenSSL:

```powershell
$hash = & $openssl passwd -apr1

"admin:$hash" | Set-Content `
    nginx/runtime/.htpasswd -Encoding ascii
```

В конфигурации:

```nginx
location = /admin {
    auth_basic "WishTrack Administration";
    auth_basic_user_file nginx/runtime/.htpasswd;
    alias nginx/pages/admin.html;
    default_type text/html;
}
```

Изначально после ввода правильного пароля обращение к `/admin` возвращало `200 OK`, но с типом `application/octet-stream`. Поскольку URI не имел расширения `.html`, Nginx мог предложить браузеру скачать страницу вместо её отображения. Добавление `default_type text/html;` исправило тип содержимого. Это изменение сохранила [отдельным коммитом](https://github.com/MarieeMorte/wishtrack/commit/4b28001b5036928e25a70e4c95da5098c2d1cfaa).

Проверила запрос без пароля и с ним:

```powershell
curl.exe -ksS -D - -o NUL https://wishtrack.test/admin |
    Select-String "HTTP/|WWW-Authenticate"

curl.exe -ksS -u admin -D - -o NUL https://wishtrack.test/admin |
    Select-String "HTTP/|Content-Type"
```

Без пароля получила `401 Unauthorized` и заголовок `WWW-Authenticate`, после ввода правильного пароля — `200 OK` и `Content-Type: text/html; charset=utf-8`.

![Проверка Basic Authentication и типа содержимого административной страницы](screenshots/11_basic_auth.png)

## 10. Собственная страница 404

Раз уж у WishTrack есть собственный дизайн, стандартную белую страницу ошибки Nginx тоже не хотелось оставлять. Сделала [страницу 404](../../nginx/pages/404.html) в цветовой палитре сервиса с кнопкой возвращения на главную.

```nginx
error_page 404 /404.html;

location = /404.html {
    internal;
    alias nginx/pages/404.html;
}
```

Директива `internal` не позволяет открывать служебный путь к странице ошибки напрямую. При запросе несуществующего адреса Nginx подставляет её в ответ, сохраняя статус `404 Not Found`.

Проверила это командой `curl.exe -k -i https://wishtrack.test/not-found` и открыла тот же адрес в браузере.

![Собственная страница ошибки 404](screenshots/12_custom_404.png)

## 11. Самое интересное — отказоустойчивость

До этого момента мы знали, что Nginx распределяет запросы, пока оба бэкенда живы. Теперь нужно было убедиться, что он не отправляет половину запросов в никуда, если один из них остановится.

Для этого у серверов в `upstream` выставлены `max_fails=1` и `fail_timeout=10s`. В конфигурации проксирования указаны:

```nginx
proxy_connect_timeout 2s;
proxy_read_timeout 30s;

proxy_next_upstream error timeout http_502 http_503 http_504;
proxy_next_upstream_tries 2;
```

Если один сервер не отвечает, Nginx может повторить запрос на другом доступном сервере и временно исключить недоступный экземпляр из балансировки. Это пассивный механизм: отказ обнаруживается при обработке запросов.

### Останавливаем backend-1

Остановила первый экземпляр через Ctrl+C. Сразу после этого запросила его напрямую:

```powershell
curl.exe -sS --connect-timeout 2 http://127.0.0.1:8001/api/health
```

Curl получил тайм-аут подключения. Затем отправила те же шесть запросов, что и при проверке балансировки, но через Nginx.

Все шесть запросов получили `200 OK`, теперь исключительно от `backend-2`. Вот это уже приятно: половина бэкенда не работает, а API продолжает отвечать.

![Недоступность первого экземпляра и шесть успешных ответов второго](screenshots/13_failover.png)

### Проверяем полноценное приложение

Одного запроса к `/api/health` мало, чтобы убедиться в работе пользовательских сценариев. Поэтому дополнительно открыла WishTrack в браузере при остановленном первом бэкенде.

Тут выяснилось, что со старыми аккаунтами у меня возникла проблема: пароль не принимался, несмотря на то что нужные пользователи находились через поиск. Попытка войти через Telegram тоже оказалась неудобной: Telegram требовал VPN, а локальное доменное имя WishTrack переставало открываться при включённом VPN. Причину ошибки входа со старыми паролями в этой лабораторной я не выясняла и не считаю её устранённой.

Чтобы проверить основное требование задания, использовала отдельный тестовый аккаунт и добавила желание. Рабочий интерфейс и карточка тестового желания видны на скриншоте. Таким образом, при отключении одного экземпляра работал не только проверочный эндпоинт, но и приложение, использующее общую базу данных.

![WishTrack с тестовым желанием при проверке отказоустойчивости](screenshots/14_wishtrack_test_wish.png)

### Возвращаем backend-1 в строй

Снова запустила первый экземпляр FastAPI на порту 8001 и повторила проверку API. В начале серии запросов несколько ответов пришли от второго экземпляра, после чего в выводе вновь появились оба идентификатора: `backend-1` и `backend-2`. Все ответы имели статус `200 OK`.

![Возвращение первого экземпляра в балансировку](screenshots/15_backend_recovery.png)

Таким образом, Nginx пережил остановку одного экземпляра бэкенда и вернул его в балансировку после запуска. Важно, что это не отказоустойчивость всей системы: PostgreSQL и сам Nginx остаются единичными компонентами. В данной лабораторной проверялась именно доступность сервиса при отказе одного экземпляра FastAPI.

## 12. Итоги

Все требования обычной части лабораторной выполнены:

| Требование | Фактический результат |
|---|---|
| HTTPS и редирект HTTP → HTTPS | 301 и 200 |
| Статические файлы и проксирование API | Nginx обслуживает CSS/JS, FastAPI отвечает на API |
| Балансировка | Оба экземпляра участвуют в обработке запросов |
| Alias | Документация доступна по /docs/ |
| Виртуальные хосты | Два раздельных сайта, неизвестный Host отклонён |
| Ограничение частоты запросов | Получены ответы 429 |
| Basic Authentication | Без пароля 401, с паролем 200 |
| Собственная страница 404 | Отдаётся HTML-страница WishTrack со статусом 404 |
| Отказоустойчивость | При остановке backend-1 шесть запросов к API получили 200 от backend-2 |
| Восстановление балансировки | После запуска backend-1 снова обслуживаются запросы обоими экземплярами |

Эта лабораторная оказалась полезнее простого запуска веб-сервера: получилось на уже знакомом приложении разобраться, зачем вообще нужен обратный прокси, как отделить фронтенд от API и почему работающий API может быть доступен даже при остановленном процессе одного из серверов. Особенно приятно было увидеть, что WishTrack продолжает отвечать после Ctrl+C в терминале первого бэкенда.

Лабораторную со звёздочкой не выполняла.

## Материалы

- [Полная конфигурация Nginx](../../nginx.conf).
- [Конфигурация OpenSSL](../../nginx/openssl.cnf).
- [Транскрипт первоначальных проверок curl](../lab1-check.txt). Повторные проверки и исправление MIME-типа административной страницы представлены на скриншотах выше.
- [Инструкция запуска WishTrack](../../README.md).

## Источники

- [Методичка по лабораторным работам](https://docs.google.com/document/d/19LNpEpXeLxTAPDgKczQPlA44Lc7e9Tgt/edit).
- [Nginx для Windows](https://nginx.org/en/docs/windows.html).
- [Балансировка нагрузки в Nginx](https://nginx.org/en/docs/http/load_balancing.html).
- [Модуль ngx_http_limit_req_module](https://nginx.org/en/docs/http/ngx_http_limit_req_module.html).
- [Модуль ngx_http_auth_basic_module](https://nginx.org/en/docs/http/ngx_http_auth_basic_module.html).
