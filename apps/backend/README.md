# Backend

Backend — HTTP API приложения на FastAPI. Он принимает LTI 1.1 launch-запросы от Moodle, проверяет роли и JWT, хранит данные и попытки в PostgreSQL, а для проверки работ взаимодействует с ML-сервисом.

Контракт API описан в [api.md](../../api.md). Общий запуск проекта, интеграция с Moodle и описание архитектуры — в [корневом README](../../README.md).

## Технологии

- Python 3.12
- FastAPI
- SQLAlchemy 2 и asyncpg
- Alembic
- PostgreSQL 17

Ограничения версий Python и зависимостей backend заданы в [pyproject.toml](pyproject.toml). Docker-образ использует Python 3.12.

## Запуск в составе проекта

Основной поддерживаемый способ запуска — корневой Docker Compose. Настройте корневой `.env` по [.env.example](../../.env.example), затем из корня репозитория запустите:

```powershell
docker compose --profile ml config --quiet
docker compose --profile ml up --build -d
docker compose --profile ml ps
```

Подробные шаги и значения переменных окружения приведены в [корневом README: быстрый старт](../../README.md#быстрый-старт).

Backend доступен контейнерам по адресу `http://backend:8000`. Порт `8000` не опубликован на хост: локальная проверка идёт через Nginx по адресу <http://localhost:8080/health>. Этот healthcheck проверяет приложение и подключение к PostgreSQL.

Compose передаёт параметры backend из корневого `.env`. Файл `apps/backend/.env` используется только при ручном запуске backend и не читается корневым Compose. Для ручной настройки используйте [локальный шаблон backend](.env.example).

## Конфигурация

Основные параметры backend:

| Переменные | Назначение |
|---|---|
| `DATABASE_URL` | подключение к PostgreSQL |
| `JWT_SECRET`, `JWT_EXPIRE_MINUTES` | подпись и срок действия токена |
| `FRONTEND_URL` | адрес интерфейса для перенаправления после LTI launch |
| `LTI_CONSUMER_KEY`, `LTI_CONSUMER_SECRET` | проверка подписи Moodle LTI 1.1 |
| `MAX_FILE_SIZE_BYTES` | максимальный размер загружаемого файла |
| `ML_URL`, `ML_TOKEN` | адрес ML-сервиса и необязательный общий токен |
| `ML_TIMEOUT_SECONDS`, `ML_MAX_ATTEMPTS`, `ML_RETRY_DELAY_SECONDS`, `ML_PROCESSING_DEADLINE_SECONDS` | таймауты и повторы обработки попытки |
| `ML_POLL_SECONDS` | интервал проверки фоновой очереди |

Полный список параметров ручного запуска и примеры — в [локальном шаблоне backend](.env.example); конфигурация Docker и правила хранения секретов — в [корневом README](../../README.md). Для ML в той же Docker-сети используется `ML_URL=http://ml:8001`; при отдельном ML-сервере задайте его доступный из backend-контейнера URL. Если ML-сервис защищён `ML_TOKEN`, значение должно совпадать на обеих сторонах. Детали подключения Ollama описаны в [документации ML](../ml/README.md).

## LTI, API и авторизация

Moodle отправляет подписанный LTI 1.1 запрос на `/lti/launch`. Backend проверяет подпись и обязательные параметры, определяет роль, связывает запуск с лабораторной и перенаправляет браузер в frontend с JWT. Дальнейшие запросы к API используют Bearer-токен.

Список маршрутов, схемы запросов и ответов, ошибки и правила доступа поддерживаются в [api.md](../../api.md).

В Docker запросы проходят через Nginx: он проксирует `/lti/launch`, `/api/*` и `/health` в backend. Backend доверяет переданным proxy headers в настроенной Compose-сети. При замене Nginx или публикации backend-порта отдельно пересмотрите доверие к proxy headers и сетевые ограничения.

## Данные и миграции

При запуске контейнера backend применяет `alembic upgrade head` и только после успешной миграции запускает Uvicorn.

Данные PostgreSQL сохраняются во внешнем Docker volume `backend_postgres_data`; загруженные файлы хранятся в PostgreSQL и входят в резервную копию БД. Не удаляйте volume для обычной остановки. Перед обновлением схемы или изменением инфраструктуры сохраните и проверьте резервную копию. Существующую базу подключайте только с её фактическими учетными данными.

Проверить состояние миграций и логи:

```powershell
docker compose exec backend alembic current
docker compose exec backend alembic history
docker compose logs --tail 100 backend
```

## Обработка попыток и ML

После сохранения загруженной работы backend возвращает `202 Accepted`; проверка выполняется фоновым consumer’ом. Попытка и снимок настроек преподавателя сохраняются до обращения к ML. Так результат относится к тем материалам, которые были актуальны при загрузке работы.

Consumer запускается в lifespan backend и обрабатывает очередь последовательно. Поэтому в текущей конфигурации используйте один процесс Uvicorn и один экземпляр backend. Не увеличивайте `--workers` и число реплик без отдельного worker-процесса и согласованной защиты от параллельной обработки.

ML-сервис работает отдельно от backend и базы данных. Backend передаёт ему данные попытки и снимок материалов, получает результат и сохраняет его в PostgreSQL. Отсутствующий `ML_URL` означает, что автоматическая проверка не настроена; такая ошибка не является оценкой `0`. Moodle Outcomes для отправки оценок в журнал Moodle не подключён.

## Разработка и тесты

Для локального запуска тестов нужны Python 3.12 и зависимости backend с extra `test`. Команды выполняются из корня репозитория:

```powershell
python -m pip install ./packages/assessment-contract
python -m pip install -e "./apps/backend[test]"
python -m pytest apps/backend/tests -q
```

Тесты backend используют временную SQLite и HTTP-заглушки для ML. Они не требуют доступа к рабочей базе, Moodle или настоящей Ollama и не заменяют интеграционную проверку с PostgreSQL и ML-сервисом.
