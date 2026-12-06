# Платежи в CrewBot

Бот читает ленту бюджета (подписной календарь из Google Таблицы), после 10:00 по Москве
присылает напоминания за день и в день платежа, просроченные ⚠️ — каждый день. Под сообщением кнопки
«✅ Оплатил», «🔄 Продлил» (для подписок), «⏰ Позже». Отметки уходят в лист «Отметки» той же таблицы,
бюджет по ним снимает ❗ и ставит ✅, напоминания прекращаются. Нажатия копятся в базе и догоняются,
если таблица была недоступна.

## .env (docker compose)
```
BUDGET_ICS_URL=https://docs.google.com/spreadsheets/d/<id>/export?format=tsv
BUDGET_MARKS_URL=<адрес веб-приложения Apps Script>
BUDGET_MARKS_TOKEN=<любая длинная случайная строка>
# необязательно: чат для напоминаний, по умолчанию первый из ADMIN_IDS
BUDGET_CHAT_ID=
```
Миграция `0004` создаёт таблицы сама при запуске контейнера.

## Скрипт для таблицы (Расширения → Apps Script)
```js
const TOKEN = 'ТОТ_ЖЕ_СЕКРЕТ_ЧТО_В_.env';
function doPost(e) {
  const d = JSON.parse(e.postData.contents);
  if (d.token !== TOKEN) return ContentService.createTextOutput('denied');
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const sh = ss.getSheetByName('Отметки') || ss.insertSheet('Отметки');
  sh.appendRow([d.at, d.uid, d.action]);
  return ContentService.createTextOutput('ok');
}
```
Развернуть: «Начать развёртывание → Веб-приложение», от своего имени, доступ «Все».
