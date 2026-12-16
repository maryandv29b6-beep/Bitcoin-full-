# FlowLens: установка и запуск в реальной среде

Инструкция для того, кто будет разворачивать проект. Подробности о функциях —
в `README.md`, формулы — в `docs/FORMULAS.md`, устройство — в
`docs/ARCHITECTURE.md`.

## 1. Что в архиве

```
FlowLens/
  INSTALL.md            эта инструкция
  README.md             описание, интерфейс, ограничения источников
  run.bat / run.sh      запуск одной командой (Windows / Linux, macOS)
  Dockerfile, docker-compose.yml
  config/flowlens.config.example.json   образец настроек
  backend/              сервер на Python: сбор данных, хранение, API
    flowlens/static/    уже собранный веб-интерфейс (Node.js не нужен)
    tests/              84 автотеста
    tools/              нагрузочный тест, выгрузка статичного снимка
  frontend/             исходники интерфейса (React + TypeScript)
  docs/                 формулы, архитектура, результаты нагрузки, скриншоты
  legacy/               прежняя одностраничная версия
```

## 2. Требования

* Python **3.10 или новее**. На Windows ставьте с python.org и отметьте
  «Add python.exe to PATH».
* Исходящий доступ к публичным API (ключи не нужны):
  `api.binance.com`, `stream.binance.com:9443`, `fapi.binance.com`,
  `fstream.binance.com`, `api.bybit.com`, `stream.bybit.com`, `www.okx.com`,
  `ws.okx.com` (порт 443; OKX — стакан и сделки инструментов OKX, ликвидации
  по рынку, запасная опорная цена). OKX выводит из работы порт 8443, поэтому
  адрес по умолчанию — `wss://ws.okx.com` без порта.
* Для рыночного контекста (можно выключить, раздел 6):
  `www.deribit.com` (опционы), `api.hyperliquid.xyz` (REST и WebSocket `/ws`),
  `stats-data.hyperliquid.xyz` (leaderboard, ~40 МБ раз в 6 часов),
  `api.exchange.coinbase.com`, `api.upbit.com` (премии), `api.alternative.me`
  (индекс страха и жадности), `nfs.faireconomy.media` (календарь).
* Диск: ~8 МБ в сутки на инструмент. По умолчанию 7 инструментов и
  14 дней хранения, это около 0.8 ГБ.
* Трафик: глубокий снимок стакана OKX (5000 уровней раз в 10 с) — около
  0,5 ГБ входящего трафика в сутки на каждый инструмент OKX. На лимитных
  тарифах уменьшите `okx_deep_levels` / увеличьте `okx_deep_refresh_s` или
  выключите слой (`"okx_deep_levels": 0`).
* Память ~100 МБ, нагрузка на CPU — единицы процентов одного ядра.

## 3. Проверка без бирж (1 минута)

```bat
run.bat --demo          (Windows)
./run.sh --demo         (Linux, macOS)
```

Откройте <http://127.0.0.1:8000>. В шапке должен быть статус **DEMO**. Через
~45 секунд появятся 6 часов синтетической истории. Это проверяет, что Python,
зависимости и интерфейс работают. Остановка — Ctrl+C.

При первом запуске скрипт создаёт `backend/.venv` и ставит зависимость
`aiohttp`, нужен доступ к PyPI.

## 4. Запуск с реальными данными

```bat
run.bat                 (Windows)
./run.sh                (Linux, macOS)
```

Что должно произойти:

1. Через 5–30 секунд статус инструментов сменится с CONNECTING на **LIVE**
   (шапка и точки в правой колонке).
2. Свечи Binance за последние 3 дня с разбивкой покупок/продаж появятся сразу.
3. **История стакана начинает копиться с момента запуска.** Прошлый стакан
   биржи не отдают. Полосы дисбаланса и Z-score раскрасятся после прогрева
   базы: по умолчанию сутки, для проверки выберите в панели «База» 1h.

Сервер работает, пока открыто окно. История пишется только пока сервер
запущен, поэтому для реальной работы его держат включённым постоянно
(раздел 8).

На Windows сначала распакуйте архив целиком (правый щелчок → «Извлечь
всё»): из zip напрямую `run.bat` не запустится. Затем дважды щёлкните
`run.bat` в распакованной папке `FlowLens`. Окно консоли должно
оставаться открытым, пока вы пользуетесь сайтом: закрыли окно — сайт
перестал открываться. Если что-то пошло не так, окно не закроется само и
покажет, что случилось. Адрес `127.0.0.1` означает «этот компьютер»: сайт
открывается только там, где запущен сервер (доступ с других устройств —
раздел 9).

## 5. Проверка, что всё работает

Откройте в браузере <http://127.0.0.1:8000/api/health>. Для каждого
инструмента в `instruments` смотрите:

* `status`: `LIVE`;
* `errors`: пусто или единичные старые записи;
* `sync.resyncs` ≥ 1 и не растёт постоянно; `sync.gaps` — редкие;
* `latency_ms.book` и `latency_ms.trades`: десятки–сотни миллисекунд.

Проект проверялся тестами на эмуляторе протоколов. Против живых бирж его ещё
не запускали, поэтому при первом запуске стоит проверить:

* [ ] все 5 инструментов в статусе LIVE;
* [ ] цена совпадает с биржей;
* [ ] через 5–10 минут у Binance BTCUSDT спот видны линии Bid Dominance
      0.25 % и 0.5 %. Линия 1 % может быть пустой: снимок Binance отдаёт
      5000 уровней, а их не всегда хватает до 1 % (это честное «нет
      покрытия», не ошибка);
* [ ] Binance perp: идут сделки (в шапке задержка «сделки … мс»), есть
      funding в панели «Funding»;
* [ ] Bybit: работают полосы 0.25 %; 1 % обычно пустой, потому что Bybit
      отдаёт только верхние 200 (спот) / 500 (фьючерс) уровней.
* [ ] OKX: у BTCUSDT спот и perp статус LIVE, в списке инструментов у
      perp объём за 24 ч в BTC (OKX не публикует его в USDT). В
      `/api/health` → `instruments` → `okx:…` счётчик `sync.gaps` остаётся 0
      или растёт редко: каждый разрыв — это переподписка на стакан и новый
      снимок. Там же `deep_book`: `levels` около `[5000, 5000]`, `age_ms`
      меньше 10 000–15 000. У «Дельты стакана» OKX на 0.25/0.5/1 % есть
      значения (значок «ⓘ» у панели объясняет источник).
* [ ] в `/api/health` → `market_sources` у `options`, `premiums`, `fng`,
      `hl_positions`, `hl_leaderboard` статус `LIVE`; у `hl_trades` — `LIVE`
      через 10–30 секунд (поток сделок Hyperliquid по WebSocket в среде
      разработки проверить не удалось, только на эмуляторе);
* [ ] вкладка «Опционы»: DVOL и ATM IV близки (обычно в пределах нескольких
      пунктов); «Киты»: через 2–3 минуты есть кошельки и позиции;
      «Сводка»: премии, индекс и календарь;
* [ ] `calendar` может быть `ERROR` с кодом 429 — экспорт календаря
      ограничивает частоту запросов; повтор через 15 минут, после первой
      удачной загрузки копия хранится в базе.

Если что-то не так — пришлите вывод `/api/health` и окно консоли.

## 6. Настройка

Скопируйте образец и правьте копию:

```bash
cp config/flowlens.config.example.json config/flowlens.config.json
```

`run.bat`, `run.sh` и Docker подхватывают `config/flowlens.config.json`
автоматически. Главное:

```json
{
  "instruments": [
    {"exchange": "binance", "market": "spot", "symbol": "BTCUSDT"},
    {"exchange": "binance", "market": "perp", "symbol": "BTCUSDT"},
    {"exchange": "bybit",   "market": "perp", "symbol": "SOLUSDT"}
  ],
  "retention_days": 14,
  "kline_backfill_days": 3
}
```

* `exchange`: `binance`, `bybit` или `okx`; `market`: `spot` или `perp`
  (USDT-бессрочные). Для OKX символ можно писать как у других бирж
  (`BTCUSDT` → `BTC-USDT` и `BTC-USDT-SWAP`) или родным `instId`
  (`ETH-USDC-SWAP`). Поддерживаются только линейные свопы. Поток стакана
  OKX всегда 400 уровней, `depth` для неё не используется; глубже стакан
  достраивается REST-снимком: `okx_deep_levels` (по умолчанию 5000, максимум
  OKX) и `okx_deep_refresh_s` (10 с, не чаще раза в 2 с). Снимок старше трёх
  периодов (и не моложе 30 с) отбрасывается.
* Каждый инструмент — отдельный локальный стакан и WebSocket. 10–20
  инструментов — нормально; сотни — нет.
* Любой параметр можно задать переменной окружения `FLOWLENS_<ИМЯ>`:
  `FLOWLENS_PORT=8080`, `FLOWLENS_RETENTION_DAYS=30`.
* База: `backend/data/flowlens.db` (SQLite). Для резервной копии
  остановите сервер и скопируйте файл.
* Рыночные источники: `"ext_sources": ["options", "hyperliquid", "premiums",
  "fng", "calendar"]` — уберите ненужные или задайте `[]`. Остальные параметры
  (пороги китов, монеты, страны календаря) — в README, раздел «Конфигурация».

## 7. Docker

```bash
docker compose up -d --build            # http://127.0.0.1:8000
docker compose logs -f flowlens          # логи
docker compose --profile demo up -d      # DEMO на :8001
```

Данные лежат в томе `flowlens-data`, конфигурация — в `./config`.

## 8. Работа 24/7

**Linux (systemd).** Пример для папки `/opt/flowlens`:

```bash
cd /opt/flowlens/backend && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
sudo tee /etc/systemd/system/flowlens.service >/dev/null <<'EOF'
[Unit]
Description=FlowLens market data terminal
After=network-online.target
Wants=network-online.target

[Service]
WorkingDirectory=/opt/flowlens/backend
Environment=FLOWLENS_CONFIG=/opt/flowlens/config/flowlens.config.json
ExecStart=/opt/flowlens/backend/.venv/bin/python -m flowlens serve
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload && sudo systemctl enable --now flowlens
journalctl -u flowlens -f
```

**Windows.** Планировщик заданий: задача «При входе в систему» или «При
запуске компьютера», действие — `run.bat` из папки проекта. Либо Docker
Desktop с `docker compose up -d`.

## 9. Доступ с других устройств и безопасность

* По умолчанию сервер слушает только `127.0.0.1`, то есть открывается лишь на
  этом компьютере.
* Для локальной сети: `FLOWLENS_HOST=0.0.0.0` и разрешить порт в брандмауэре.
* **В интернет напрямую не выставлять.** У API нет авторизации. Через него
  можно менять алерты, а в базе хранится токен Telegram. Для внешнего доступа
  ставьте обратный прокси с паролем и HTTPS (nginx с basic auth, Caddy) или
  VPN. WebSocket идёт по `/api/stream`, прокси должен его пропускать.

## 10. Частые проблемы

| Симптом | Причина и что делать |
|---|---|
| Баннер «Коллектор пока не может получить данные бирж», в ошибках `451` или `403` | Биржа закрыта для региона или сети. Используйте другую биржу (например, OKX — она уже в списке по умолчанию), другую сеть или VPN в рамках местных правил. Неработающие инструменты можно убрать из `instruments` |
| `Cannot connect to host` | Нет интернета, DNS или нужен прокси. Прокси задаётся переменными `HTTPS_PROXY` / `HTTP_PROXY`, сервер их учитывает |
| Binance perp долго в STALE | Binance перевёл WebSocket фьючерсов на маршруты `/public` (стакан) и `/market` (сделки, mark price, ликвидации). Если адреса снова сменились, поправьте `binance_perp_ws_public` и `binance_perp_ws_market` в конфигурации |
| Браузер: `ERR_CONNECTION_REFUSED`, «Не удаётся получить доступ к сайту» на `127.0.0.1:8000` | Сервер не запущен на этом компьютере. Запустите `run.bat` (или `./run.sh`) и не закрывайте окно, пока пользуетесь сайтом. Первый запуск ставит зависимости и может занять несколько минут — дождитесь строки `FlowLens LIVE … http://127.0.0.1:8000` |
| Окно `run.bat`: «Системе не удается найти указанный путь», `Could not open requirements file` или `The "backend" folder was not found` | `run.bat` запущен не из распакованной папки, чаще всего прямо из zip. Распакуйте архив целиком (правый щелчок → «Извлечь всё»), откройте папку `FlowLens` — в ней должны быть `backend`, `config`, `docs` — и запустите `run.bat` оттуда. Папку `.venv`, если она появилась рядом с прежним местом запуска, можно удалить |
| Окно `run.bat`: `Python 3.10 or newer was not found` | Установите Python 3.10+ с python.org, отметьте «Add python.exe to PATH» и запустите `run.bat` снова. Если стоял старый Python, удалите папку `backend\.venv` |
| `address already in use` | Порт 8000 занят. Linux/macOS: `FLOWLENS_PORT=8010 ./run.sh`; Windows (cmd): `set FLOWLENS_PORT=8010`, затем `run.bat`. Откройте `http://127.0.0.1:8010` |
| Время на графике «сдвинуто» | Интерфейс показывает местное время браузера, в базе всё в UTC |
| Нет дельты у истории Bybit или OKX | Так и есть: в свечах этих бирж нет разбивки покупок/продаж, дельта копится с момента запуска |
| OKX: в журнале качества `book_gap` и `resync` | Пропущено сообщение стакана (`prevSeqId` не совпал). Коллектор переподписывается и получает новый снимок; если такое повторяется каждые несколько минут, проверьте стабильность сети |
| OKX: `51001` или «no such OKX instrument» | Нет такого `instId` на OKX. Проверьте символ; инверсные свопы (`BTC-USD-SWAP`) не поддерживаются |
| «Киты»: `сделки (WS)` в ERROR | Сеть не пропускает WebSocket к `api.hyperliquid.xyz`. Позиции и leaderboard работают по REST и без него |
| Премии: опорная цена «OKX» | Binance недоступен из вашей сети (451/403), используется запасной источник. Это нормально |

## 11. Для разработчика

```bash
cd backend
pip install -r requirements-dev.txt
python -m pytest -q                  # 84 теста, ~25 с
python tools/loadtest.py --symbols 10 --seconds 120

cd ../frontend                       # только если правите интерфейс; Node.js 18+
npm install
npm run dev                          # http://localhost:5173, API на :8000
npm run build                        # сборка в backend/flowlens/static
```

Тестовая биржа для экспериментов без сети:
`python -m flowlens mock-exchange --port 9100 --symbols BTCUSDT,ETHUSDT`, затем
в конфигурации `binance_spot_rest: "http://127.0.0.1:9100"` и
`binance_spot_ws: "ws://127.0.0.1:9100"`.
