# Доля растительности в городских парках

Учебный проект по спутниковым данным. Сравниваем долю зелёной растительности в четырёх парках Нью-Йорка по снимкам Sentinel‑2 за 18 марта и 19 июля 2022 года. В проект входят Central Park, Prospect Park, Marcus Garvey Park и Crotona Park. Для защиты готовим маски NDVI, карту QGIS, таблицы площадей и независимую оценку по аэрофотосъёмке.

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

Распакуйте `NYC-Data.zip`. В примере путь `NYC-Data` указывает на распакованный каталог. Порог `0.50` выбран по точкам настройки обеих дат.

```bash
dpo-sputnik mask --scene NYC-Data/data/scenes/2022-03-18/scene.json --threshold 0.50 --output runs/nyc/vegetation_spring.tif
dpo-sputnik mask --scene NYC-Data/data/scenes/2022-07-19/scene.json --threshold 0.50 --output runs/nyc/vegetation_summer.tif
```

GeoTIFF сохраняет исходную сетку. Коды маски: `1` — растительность, `0` — наблюдаемый фон, `255` — NoData. Тесты создают собственные небольшие растры и проверяют настоящий GeoTIFF.

## Запуск проекта на двух датах

Распакуйте `NYC-Data.zip` и `NYC-Evaluation.zip` в `runs/nyc-inputs/`. Затем запустите расчёт.

```bash
dpo-sputnik run --config configs/nyc-2022.json --run-dir runs/nyc-2022
```

См. [сквозной запуск и проверку релиза](docs/pipeline.md), [переход на Нью-Йорк и подтверждённые результаты](docs/nyc-migration.md) и [текст предзащиты](docs/predefense.md).

## Работа в GitHub

Каждому участнику соответствует одна крупная задача с результатом и критериями приёмки. Ветка участника или форк → PR в `main` → проверка коллегой и CI → интеграция. В PR приложите команду запуска и ссылку на результат проверки. Снимки, исходную разметку и объёмные прогоны храним отдельно. В репозитории сохраняем код, конфигурацию, метаданные и инструкцию восстановления данных.
