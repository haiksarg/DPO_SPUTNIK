# Воспроизведение в Docker

Загрузчик устанавливает [NYC Inputs v1](https://github.com/haiksarg/DPO_SPUTNIK/releases/tag/nyc-inputs-v1) в `runs/nyc-inputs/` после проверки SHA-256 архива и входных файлов. Сервис расчёта читает этот набор и сохраняет результаты в папку `runs/` на компьютере. Подключение к сети нужно при сборке и загрузке входов. Расчёт выполняется с отключённой сетью.

## Запуск

Для macOS и Linux выполните команды из [README](../README.md) от обычного пользователя. Переменные `DPO_UID` и `DPO_GID` дают контейнеру право записывать результаты от имени владельца папки на хосте.

В Windows запустите Docker Desktop с Linux-контейнерами и выполните в PowerShell.

```powershell
git clone https://github.com/haiksarg/DPO_SPUTNIK.git
Set-Location DPO_SPUTNIK
New-Item -ItemType Directory -Force runs | Out-Null
$env:DPO_SOURCE_COMMIT = git rev-parse HEAD
docker compose build analyze
docker compose run --rm inputs
docker compose run --rm analyze
```

В `runs/nyc-2022/results/` появятся `parks.qgz`, `map.png`, две маски GeoTIFF, две таблицы CSV, отчёт `evaluation.json` и паспорт `run.json`. Чтобы открыть карту в QGIS Desktop, перенесите весь каталог результатов вместе с `map_data/` и масками.

Для следующего прогона укажите новую папку. Повторная загрузка проверяет существующие входы по контрольным суммам. При повреждении набора перенесите папку `runs/nyc-inputs/` и запустите сервис `inputs` ещё раз.

```bash
docker compose run --rm analyze run --config configs/nyc-2022.json --run-dir runs/nyc-repeat
```

## Практики ЛР6 и ЛР8

| Практика | Реализация |
|---|---|
| Проверки до выпуска образа | Стадия `quality` запускает Ruff и pytest, затем собирает wheel проекта и runtime-зависимостей. Стадия `runtime` устанавливает их без сети. |
| Минимальный runtime | Образ содержит проект, конфигурацию и рабочие зависимости. Данные, Git, тесты и инструменты разработки исключены из рабочего образа. |
| Права и доступ | Образ запускается от UID 10001. Compose позволяет указать идентификатор владельца папки, отключает Linux capabilities и повышение привилегий. Корень доступен для чтения, запись идёт в `runs/` и временную файловую систему `/tmp`. |
| Привязка к коду | Если задан `DPO_SOURCE_COMMIT`, Compose использует полный SHA как тег и записывает его в OCI-метку и паспорт запуска. При сборке из исходного ZIP без Git используйте команды без этой переменной. |
| Сквозная проверка | CI проверяет ограничения образа, загружает публичные входы, запускает офлайн-расчёт и сравнивает маски, таблицы и метрики с `v1.0`. Отдельный сценарий с отсутствующим входом проверяет код ошибки и диагностический паспорт. |

У проекта пакетный запуск. Успех определяется кодом завершения и файлами результата. Healthcheck и публикация порта нужны для постоянно работающего сервиса. [ЛР6 курса MLOps](https://github.com/haiksarg/T26_MLOps/blob/codex/lr11-observability/docs/container.md) · [ЛР8 курса MLOps](https://github.com/haiksarg/T26_MLOps/blob/codex/lr11-observability/docs/ci.md)
