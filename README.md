<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/skabelkina/ha-wallter/main/custom_components/wallter/brand/dark_logo.png">
  <img alt="Wallter" src="https://raw.githubusercontent.com/skabelkina/ha-wallter/main/custom_components/wallter/brand/logo.png" width="220">
</picture>

# Wallter for Home Assistant

[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=skabelkina&repository=ha-wallter&category=integration)
[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=wallter)

<p><a href="#en">🇬🇧 English version below ↓</a></p>

</div>

---

<a id="ru"></a>

## Интеграция Wallter для Home Assistant

Интеграция Home Assistant для умных электрощитов **Wallter**. Требуется **Home Assistant 2026.12+**.

> [!NOTE]
> Это неофициальная пользовательская интеграция, не аффилированная с компанией Wallter.

Модель контроллера и установленные каналы, краны и датчики определяются автоматически.

### Поддерживаемые контроллеры

#### Контроллер освещения и реле (20Q / 24Q)
- **Релейные каналы:** свет, выключатели, розетки или вентиляторы.
- **События кнопок:** короткое нажатие, начало и окончание долгого нажатия.
- **Физические входы:** диагностические бинарные датчики (отключены по умолчанию).
- **Настройки и диагностика:** длительность долгого нажатия, время работы, счётчик перезагрузок.

#### Контроллер защиты от протечек (4V4S)
- **Краны с электроприводом:** управление установленными кранами.
- **Датчики протечки:** состояние и напряжение для каждого датчика.
- **Защита от протечек:** общий статус, сброс тревоги и временное отключение защиты с таймером.
- **Профилактика кранов:** расписание, выбор даты следующей профилактики, ручной запуск и статистика.
- **Настройки:** задержка срабатывания, время отключения защиты, пороги протечки и обрыва.

### Подключение

1. Установите интеграцию через Marketplace (или скопируйте `custom_components/wallter` в директорию конфигурации Home Assistant) и перезапустите Home Assistant.
2. Контроллеры в локальной сети обнаруживаются автоматически в разделе **Настройки → Устройства и службы**.
3. Для ручного добавления перейдите в **Настройки → Устройства и службы → Добавить интеграцию → Wallter** и укажите IP-адрес или имя хоста контроллера.

---

<a id="en"></a>

## Wallter for Home Assistant

Home Assistant integration for **Wallter** smart electrical panels. Requires **Home Assistant 2026.12+**.

> [!NOTE]
> This is an unofficial community integration and is not affiliated with or endorsed by Wallter.

Controller model and installed channels, valves, and sensors are detected automatically.

### Supported Controllers

#### Light & Relay Controller (20Q / 24Q)
- **Relay channels:** lights, switches, outlets, or fans.
- **Button events:** single press, long press start, and long press end.
- **Physical inputs:** diagnostic binary sensors (disabled by default).
- **Settings & diagnostics:** long press duration, uptime, reboot count.

#### Water Leak Prevention Controller (4V4S)
- **Motorized shutoff valves:** open and close control for installed valves.
- **Leak sensors:** state and voltage for each sensor.
- **Leak protection:** status, alarm reset, and temporary protection disable with timer.
- **Valve exercising:** schedule, next exercise date/time, manual run, and statistics.
- **Settings:** leak delay, protection disable duration, leak and disconnect thresholds.

### Setup

1. Install via Marketplace (or copy `custom_components/wallter` into your Home Assistant config directory) and restart Home Assistant.
2. Controllers on the same local network are discovered automatically under **Settings → Devices & services**.
3. To add manually, go to **Settings → Devices & services → Add integration → Wallter** and enter the controller's IP address or hostname.

---

## Development

```bash
ruff check .
ruff format --check .
pytest --cov=custom_components.wallter --cov-report=term-missing
```

---

Licensed under the [Apache License 2.0](LICENSE).
