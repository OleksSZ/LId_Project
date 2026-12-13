# LeadScope — ШІ-автоматизація збору лідів

Сервіс збирає бізнеси обраної ніші з карт, перевіряє їхні сайти, оцінює їх за допомогою LLM (Cerebras)
і готує персональні SMS та листи українською. Результат можна переглянути у веб-інтерфейсі та завантажити у XLSX.

Бізнеси **без сайту** йдуть окремим сегментом з окремою пропозицією (сайт / лендінг, профіль Google Business,
Telegram-бот). Окремо позначаються ті, у кого замість сайту вказана сторінка в соцмережі, і ті, чий домен
уже не працює.

## Як це працює

```
Пошук бізнесів        Аудит сайту                    Оцінка                  Результат
──────────────        ───────────                    ──────                  ─────────
OpenStreetMap   ──▶   головна + сторінка контактів ──▶ Cerebras LLM       ──▶  веб-інтерфейс
(або Google           детектори інструментів           (або правила,           XLSX
 Places)              технічні перевірки               якщо ключа немає)       SMS (демо, Telnyx)
                      технічна оцінка 0–100
```

1. **Пошук.** Nominatim знаходить межі міста, Overpass повертає бізнеси з потрібним тегом OSM
   (назва, телефон, email, сайт, соцмережі, адреса). Якщо задано ключ Google Places, можна шукати там:
   додаються рейтинг і відгуки.
2. **Сегментація.** Сайт є / сайту немає / замість сайту соцмережа. Мережі з одним доменом аудитуються один раз.
3. **Аудит сайту** без ШІ, детерміновано: ~70 сигнатур (CRM, онлайн-чати, месенджери, віджети дзвінка,
   онлайн-запис, аналітика, онлайн-оплата, email-розсилки, платформа сайту), форма заявки, HTTPS і SSL,
   мобільна версія, швидкість, title / meta / H1, schema.org, sitemap.xml, рік у копірайті, клікабельний телефон.
4. **Оцінка ШІ.** LLM отримує лише зібрані факти у JSON і повертає оцінку, резюме, слабкі місця,
   1–3 послуги з каталогу, SMS (до 130 символів) і лист. Якщо ШІ недоступний, оцінка і тексти будуються за правилами.
5. **Пріоритет.** Гарячий / теплий / холодний — за оцінкою і за тим, чи можна з бізнесом зв'язатися
   (мобільний номер чи стаціонарний, на який SMS не дійде).

### Що перевіряється на сайті

| Категорія | Приклади |
|---|---|
| CRM | Bitrix24, KeyCRM, SalesDrive, Kommo (amoCRM), HubSpot, Pipedrive, Zoho, Uspacy, NetHunt |
| Онлайн-чат | JivoChat, Tawk.to, Tidio, HelpCrunch, Crisp, Intercom, LiveChat, Chatra |
| Месенджери, дзвінки | Telegram, Viber, WhatsApp, Binotel, Ringostat, callback-віджети |
| Онлайн-запис | Altegio, EasyWeek, Dikidi, Booksy, Fresha, Calendly, Helsi, Cleverbox |
| Аналітика | GA4, Universal Analytics (застаріла), GTM, Meta Pixel, Hotjar, Clarity, TikTok Pixel |
| Оплата, розсилки | LiqPay, WayForPay, Fondy, Portmone, Stripe, SendPulse, eSputnik, Mailchimp |
| Платформа | WordPress, Wix, Tilda, Shopify, Horoshop, Prom.ua, Weblium, OpenCart, 1C-Bitrix |

## Запуск

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env          # додайте CEREBRAS_API_KEY
.venv/bin/uvicorn app.main:app --port 8000
```

Відкрийте http://localhost:8000. Без ключа Cerebras усе працює, але оцінка й тексти будуються за правилами.

Docker: `docker build -t leadscope . && docker run -p 8000:8000 --env-file .env leadscope`

Тести (без мережі, зовнішні сервіси замінені фейками): `.venv/bin/python -m pytest`

## Розрахунок на слабкий сервер

- Повністю асинхронний ввід-вивід (asyncio + httpx), один процес uvicorn.
- Обмеження паралельності окремо для сайтів (`HTTP_CONCURRENCY`) і для LLM (`LLM_CONCURRENCY`, під ліміти free tier).
- Сторінка читається потоково й обрізається на 1,5 МБ; максимум 2 запити на сайт + sitemap.
- Без headless-браузера: аудит працює по сирому HTML.
- Парсинг HTML (lxml) виконується у потоці, щоб не блокувати event loop.
- SQLite (stdlib) для історії запусків і кешу відповідей Overpass / Nominatim / Google на 24 год.
- Перебір дзеркал Overpass з експоненційною затримкою; тайм-аути та ретраї з урахуванням `Retry-After` для LLM.

## API

| Метод | Шлях | Опис |
|---|---|---|
| GET | `/api/meta` | ніші, джерела, стан LLM та SMS |
| POST | `/api/runs` | запуск `{niche, city, limit, source, custom_query}` → `{id}` |
| GET | `/api/runs` | історія |
| GET | `/api/runs/{id}` | стан, прогрес і ліди (інтерфейс опитує кожні 1,5 с) |
| GET | `/api/runs/{id}/export.xlsx` | вивантаження |
| POST | `/api/runs/{id}/leads/{lead_id}/sms` | SMS через Telnyx у демо-режимі: формує запит, нічого не надсилає |

## Структура

```
app/
  main.py              FastAPI: API + статика
  pipeline.py          оркестрація: пошук → сегментація → аудит → оцінка
  sources/             OpenStreetMap (Overpass + Nominatim), Google Places
  audit/               завантаження сторінок, детектори, технічна оцінка
  ai/                  клієнт Cerebras, промпти, оцінювач з fallback на правила
  outreach/sms.py      нормалізація номерів UA, підрахунок сегментів SMS, Telnyx (dry-run)
  export/xlsx.py       XLSX: Підсумок / З сайтом / Без сайту
  storage.py           SQLite: запуски та кеш
static/                інтерфейс: HTML + CSS + JS без фреймворків
tests/                 pytest
```

## Обмеження та що далі

- В OpenStreetMap є не всі бізнеси і немає відгуків; Google Places дає повніші дані, але потребує ключа.
- Сайти, що рендеряться лише JavaScript (SPA), аудитуються неповно. Можна підключати Playwright вибірково.
- Можливі наступні кроки: PageSpeed Insights API для реальних Core Web Vitals, експорт в Airtable / CRM
  через webhook, справжнє надсилання SMS (вимкнути `SMS_DRY_RUN` і додати `TELNYX_API_KEY`), A/B-варіанти повідомлень.

Дані OpenStreetMap © OpenStreetMap contributors, ODbL.
