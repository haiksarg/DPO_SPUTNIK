# Доля растительности в городских парках

Учебный проект по спутниковым данным. Сравниваем долю зелёной растительности в четырёх парках Нью-Йорка по снимкам Sentinel‑2 за 18 марта и 19 июля 2022 года. В проект входят Central Park, Prospect Park, Marcus Garvey Park и Crotona Park.

**Посмотреть результаты.** Скачайте и распакуйте [готовый ZIP](https://github.com/haiksarg/DPO_SPUTNIK/releases/download/v1.0/nyc-v1.0.zip). Откройте `map.png` и таблицы CSV. Для просмотра слоёв откройте `parks.qgz` в QGIS Desktop.

**Пересчитать в Docker.** Понадобятся Docker с Compose v2 и доступ к GitHub. Загрузка входов и расчёт выполняются через Docker. Входные данные доступны без учётной записи.

```bash
git clone https://github.com/haiksarg/DPO_SPUTNIK.git
cd DPO_SPUTNIK
mkdir -p runs
export DPO_UID="$(id -u)" DPO_GID="$(id -g)" DPO_SOURCE_COMMIT="$(git rev-parse HEAD)"
docker compose build analyze
docker compose run --rm inputs
docker compose run --rm analyze
```

Результаты появятся в `runs/nyc-2022/results/`. Команды для Windows, повторный запуск и проверки описаны в [инструкции Docker](docs/docker.md). Источники и условия использования описаны в [паспорте публичных входов](docs/public-inputs.md).

- **[Инструкция для команды и критерии завершения](docs/team-start.md)**
- [План проекта](docs/project-plan.md)
- [Задачи команды](docs/work-packages.md)
- [Форматы входов и результатов](docs/data-contract.md)
- [Источники снимков и покрытие](docs/reference-sources.md)
- [Контрольная разметка и повтор оценки](docs/reference-nyc.md)

## Запуск модуля NDVI

Нужен Python 3.12. Команды установки и тестирования после активации виртуального окружения одинаковы на macOS, Linux и Windows.

```bash
python -m venv .venv
# macOS/Linux: source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m pytest -q
```

Загрузите входы командой из следующего раздела. Порог `0.50` выбран по точкам настройки обеих дат.

```bash
dpo-sputnik mask --scene runs/nyc-inputs/NYC-Data/data/scenes/2022-03-18/scene.json --threshold 0.50 --output runs/nyc/vegetation_spring.tif
dpo-sputnik mask --scene runs/nyc-inputs/NYC-Data/data/scenes/2022-07-19/scene.json --threshold 0.50 --output runs/nyc/vegetation_summer.tif
```

GeoTIFF сохраняет исходную сетку. Коды маски: `1` — растительность, `0` — наблюдаемый фон, `255` — NoData. Тесты создают собственные небольшие растры и проверяют настоящий GeoTIFF.

## Запуск проекта на двух датах

После установки пакета Python загрузите проверенные входы с GitHub и запустите расчёт.

```bash
dpo-sputnik fetch-inputs --manifest configs/nyc-public-inputs.json --destination runs/nyc-inputs
dpo-sputnik run --config configs/nyc-2022.json --run-dir runs/nyc-2022
```

См. [сквозной запуск и проверку релиза](docs/pipeline.md), [переход на Нью-Йорк и подтверждённые результаты](docs/nyc-migration.md) и [текст предзащиты](docs/predefense.md).

## Работа в GitHub

Каждому участнику соответствует одна крупная задача с результатом и критериями приёмки. Ветка участника или форк → PR в `main` → проверка коллегой и CI → интеграция. В PR приложите команду запуска и ссылку на результат проверки. Снимки, исходную разметку и объёмные прогоны храним отдельно. В репозитории сохраняем код, конфигурацию, метаданные и инструкцию восстановления данных.
