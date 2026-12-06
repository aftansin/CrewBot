# Платежи в CrewBot

Бот читает ленту бюджета (подписной календарь из Google Таблицы), в 10:00 по Москве (точнее, на первом опросе после 10:00)
присылает напоминания за день и в день платежа, а просроченные ⚠️ — каждый день. Под сообщением кнопки
«✅ Оплатил», «🔄 Продлил» (для подписок), «⏰ Позже». Отметки уходят в лист «Отметки» той же таблицы,
после чего бюджет снимает ❗ и ставит ✅, а напоминания прекращаются.

## .env
```
BUDGET_ICS_URL=https://docs.google.com/spreadsheets/d/<id>/export?format=tsv
BUDGET_MARKS_URL=<адрес веб-приложения Apps Script>
BUDGET_MARKS_TOKEN=<любая длинная случайная строка>
```
Уведомления идут в чат ADMIN_ID.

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
Развернуть: «Начать развёртывание → Веб-приложение», выполнять от своего имени, доступ «Все». Адрес вставить в BUDGET_MARKS_URL.
