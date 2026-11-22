const SHEETS = {
  events: 'События', quotes: 'АУФ-цитаты', jokes: 'Анекдоты', settings: 'Настройки', logs: 'Логи',
};
const DEFAULT_TIMEZONE = 'Asia/Yekaterinburg';
const DIGEST_HANDLER = 'runDailyDigest';

function doPost(e) {
  try {
    const request = JSON.parse((e && e.postData && e.postData.contents) || '{}');
    verifySecret_(request.secret);
    let data;
    switch (request.action) {
      case 'get_quotes': data = getActiveRows_(SHEETS.quotes); break;
      case 'get_jokes': data = getActiveRows_(SHEETS.jokes); break;
      case 'get_events': data = getActiveEvents_(); break;
      case 'get_settings': data = getSettings_(); break;
      case 'add_event': data = addEvent_(request); break;
      default: throw new Error('Неизвестная операция');
    }
    log_('gateway:' + request.action, 'ok', '');
    return json_({ok: true, data: data});
  } catch (error) {
    log_('gateway', 'error', safeError_(error));
    return json_({ok: false, error: safeError_(error)});
  }
}

function verifySecret_(provided) {
  const expected = PropertiesService.getScriptProperties().getProperty('GATEWAY_SECRET');
  if (!expected) throw new Error('GATEWAY_SECRET не настроен');
  if (!provided || provided !== expected) throw new Error('Доступ запрещён');
}

function spreadsheet_() {
  const id = PropertiesService.getScriptProperties().getProperty('SPREADSHEET_ID');
  if (!id) throw new Error('SPREADSHEET_ID не настроен');
  return SpreadsheetApp.openById(id);
}

function sheetData_(sheetName) {
  const sheet = spreadsheet_().getSheetByName(sheetName);
  if (!sheet) throw new Error('Лист не найден: ' + sheetName);
  const values = sheet.getDataRange().getValues();
  const headers = values.length ? values[0].map(function (value) { return String(value).trim(); }) : [];
  return {sheet: sheet, values: values, headers: headers};
}

function rowObject_(headers, row, timezone) {
  const object = {};
  headers.forEach(function (header, index) {
    let value = row[index];
    if (value instanceof Date) value = Utilities.formatDate(value, timezone || DEFAULT_TIMEZONE, 'yyyy-MM-dd');
    object[header] = value;
  });
  return object;
}

function rowsAsObjects_(sheetName) {
  const data = sheetData_(sheetName);
  if (data.values.length < 2) return [];
  return data.values.slice(1).filter(function (row) {
    return row.some(function (value) { return value !== ''; });
  }).map(function (row) { return rowObject_(data.headers, row, DEFAULT_TIMEZONE); });
}

function isActive_(value) {
  if (value === true || value === 1) return true;
  return ['true', '1', 'да', 'yes', 'активно'].indexOf(String(value).trim().toLowerCase()) !== -1;
}

function normalizeRepeat_(value) {
  return String(value || '').trim().toLowerCase() === 'ежегодно' ? 'ежегодно' : 'разово';
}

function shouldDeactivateEvent_(eventDate, repeat, today) {
  return normalizeRepeat_(repeat) === 'разово'
    && /^\d{4}-\d{2}-\d{2}$/.test(eventDate)
    && eventDate < today;
}

function getActiveRows_(sheetName) {
  return rowsAsObjects_(sheetName).filter(function (row) { return isActive_(row['активно']); });
}

function getSettings_() {
  const result = {};
  rowsAsObjects_(SHEETS.settings).forEach(function (row) {
    const key = String(row['ключ'] || '').trim();
    if (key) result[key] = String(row['значение'] == null ? '' : row['значение']).trim();
  });
  return result;
}

function getActiveEvents_() {
  const data = sheetData_(SHEETS.events);
  if (data.values.length < 2) return [];
  const settings = getSettings_();
  const timezone = settings.timezone || DEFAULT_TIMEZONE;
  const today = Utilities.formatDate(new Date(), timezone, 'yyyy-MM-dd');
  const activeIndex = data.headers.indexOf('активно');
  const result = [];
  data.values.slice(1).forEach(function (row, offset) {
    if (!isActive_(row[activeIndex])) return;
    const event = rowObject_(data.headers, row, timezone);
    const repeat = normalizeRepeat_(event['повтор']);
    const eventDate = String(event['дата'] || '').slice(0, 10);
    if (shouldDeactivateEvent_(eventDate, repeat, today)) {
      if (activeIndex >= 0) data.sheet.getRange(offset + 2, activeIndex + 1).setValue(false);
      return;
    }
    event['повтор'] = repeat;
    if (event['сообщение'] == null) event['сообщение'] = '';
    result.push(event);
  });
  return result;
}

function addEvent_(request) {
  const name = String(request.name || '').trim();
  const eventDate = String(request.date || '').trim();
  const peerId = String(request.peer_id || '').trim();
  const author = String(request.author || '').trim();
  const repeat = normalizeRepeat_(request.repeat);
  const message = String(request.message || '').trim();
  const requestedId = String(request.event_id || '').trim();
  if (!name || !/^\d{4}-\d{2}-\d{2}$/.test(eventDate) || !peerId || !author) throw new Error('Некорректные данные события');
  const existing = rowsAsObjects_(SHEETS.events);
  if (requestedId) {
    const sameId = existing.filter(function (row) { return String(row['id']) === requestedId; })[0];
    if (sameId) return {id: requestedId, name: sameId['название'], date: sameId['дата'], duplicate: true};
  }
  const duplicate = existing.some(function (row) {
    return String(row['название']).trim().toLowerCase() === name.toLowerCase()
      && String(row['дата']).slice(0, 10) === eventDate
      && String(row['беседа_id']).trim() === peerId
      && normalizeRepeat_(row['повтор']) === repeat;
  });
  if (duplicate) throw new Error('Такое событие уже существует');
  const sheet = spreadsheet_().getSheetByName(SHEETS.events);
  const id = requestedId || Utilities.getUuid();
  sheet.appendRow([id, name, eventDate, peerId, true, author, repeat, message]);
  return {id: id, name: name, date: eventDate, repeat: repeat};
}

function isLeapYear_(year) {
  return year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
}

function annualDateForYear_(eventDate, year) {
  const parts = eventDate.split('-');
  const month = Number(parts[1]);
  let day = Number(parts[2]);
  if (month === 2 && day === 29 && !isLeapYear_(year)) day = 28;
  return String(year) + '-' + String(month).padStart(2, '0') + '-' + String(day).padStart(2, '0');
}

function nextOccurrence_(eventDate, repeat, today) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(eventDate)) return null;
  if (normalizeRepeat_(repeat) !== 'ежегодно') return eventDate >= today ? eventDate : null;
  const year = Number(today.slice(0, 4));
  let occurrence = annualDateForYear_(eventDate, year);
  if (occurrence < today) occurrence = annualDateForYear_(eventDate, year + 1);
  return occurrence;
}

function daysBetween_(fromDate, toDate) {
  const from = fromDate.split('-').map(Number);
  const to = toDate.split('-').map(Number);
  return Math.round((Date.UTC(to[0], to[1] - 1, to[2]) - Date.UTC(from[0], from[1] - 1, from[2])) / 86400000);
}

function displayDate_(ymd) {
  const parts = ymd.split('-');
  return parts[2] + '.' + parts[1] + '.' + parts[0];
}

function buildDailyDigest_(now) {
  const settings = getSettings_();
  const timezone = settings.timezone || DEFAULT_TIMEZONE;
  const today = Utilities.formatDate(now || new Date(), timezone, 'yyyy-MM-dd');
  const events = getActiveEvents_().map(function (event) {
    const eventDate = String(event['дата'] || '').slice(0, 10);
    return {event: event, occurrence: nextOccurrence_(eventDate, event['повтор'], today)};
  }).filter(function (item) {
    return item.occurrence !== null && String(item.event['беседа_id']) === String(settings.target_peer_id);
  }).sort(function (left, right) { return left.occurrence.localeCompare(right.occurrence); });

  const lines = ['Доброе утро! ЕНОТКОРП на связи 🦝', '', 'События:'];
  if (!events.length) lines.push('Активных событий пока нет.');
  events.forEach(function (item) {
    const days = daysBetween_(today, item.occurrence);
    const suffix = days === 0 ? 'Сегодня! 🎉' : 'через ' + days + ' дн.';
    lines.push('• ' + item.event['название'] + ' — ' + displayDate_(item.occurrence) + ' (' + suffix + ')');
  });
  const todayEvents = events.filter(function (item) { return item.occurrence === today; });
  if (todayEvents.length) {
    lines.push('', 'Поздравления:');
    todayEvents.forEach(function (item) {
      const custom = String(item.event['сообщение'] || '').trim();
      lines.push(custom || ('Поздравляем с событием «' + item.event['название'] + '»! 🎉'));
    });
  }
  const quotes = getActiveRows_(SHEETS.quotes);
  const jokes = getActiveRows_(SHEETS.jokes);
  if (quotes.length) lines.push('', '🐺 ' + quotes[Math.floor(Math.random() * quotes.length)]['текст']);
  if (jokes.length) lines.push('', '😂 ' + jokes[Math.floor(Math.random() * jokes.length)]['текст']);
  return {date: today, peerId: String(settings.target_peer_id || ''), text: lines.join('\n')};
}

function shouldBlockDigestState_(state) {
  return state && ['sending', 'sent', 'uncertain'].indexOf(state.status) !== -1;
}

function normalizeRandomId_(value) {
  const text = String(value == null ? '' : value).trim();
  if (!/^[1-9]\d*$/.test(text)) return null;
  const number = Number(text);
  if (!Number.isSafeInteger(number) || number <= 0) return null;
  return String(number);
}

function createRandomId_() {
  const value = Math.floor(Math.random() * (Number.MAX_SAFE_INTEGER - 1)) + 1;
  return String(value);
}

function randomIdForDigestState_(state) {
  return normalizeRandomId_(state && state.randomId) || createRandomId_();
}

function runDailyDigest() {
  const settings = getSettings_();
  if (!isActive_(settings.daily_enabled)) {
    log_('daily_digest', 'disabled', '');
    return;
  }
  const digest = buildDailyDigest_(new Date());
  if (!digest.peerId) throw new Error('target_peer_id не настроен');
  const properties = PropertiesService.getScriptProperties();
  const stateKey = 'DAILY_DIGEST_STATE_' + digest.date;
  const lock = LockService.getScriptLock();
  lock.waitLock(30000);
  try {
    const rawState = properties.getProperty(stateKey);
    const state = rawState ? JSON.parse(rawState) : null;
    if (shouldBlockDigestState_(state)) {
      log_('daily_digest', 'skipped_' + state.status, '');
      return;
    }
    const randomId = randomIdForDigestState_(state);
    properties.setProperty(stateKey, JSON.stringify({
      status: 'sending', startedAt: new Date().toISOString(), randomId: randomId,
    }));
    let sendResult;
    try {
      sendResult = sendVkMessage_(digest.peerId, digest.text, randomId);
    } catch (networkError) {
      properties.setProperty(stateKey, JSON.stringify({
        status: 'uncertain', at: new Date().toISOString(), randomId: randomId,
      }));
      log_('daily_digest', 'uncertain', 'network_error');
      throw new Error('Неопределённый результат отправки VK; автоматический повтор заблокирован');
    }
    if (sendResult.uncertain) {
      const uncertainDetails = vkFailureDetails_(sendResult);
      properties.setProperty(stateKey, JSON.stringify({
        status: 'uncertain', at: new Date().toISOString(),
        errorCode: sendResult.errorCode || '', httpStatus: sendResult.httpStatus || '', randomId: randomId,
      }));
      log_('daily_digest', 'uncertain', uncertainDetails);
      throw new Error('Неопределённый ответ VK; автоматический повтор заблокирован. ' + uncertainDetails);
    }
    if (!sendResult.ok) {
      const failureDetails = vkFailureDetails_(sendResult);
      properties.setProperty(stateKey, JSON.stringify({
        status: 'failed', at: new Date().toISOString(),
        errorCode: sendResult.errorCode || '', httpStatus: sendResult.httpStatus || '', randomId: randomId,
      }));
      log_('daily_digest', 'failed', failureDetails);
      throw new Error('VK отклонил отправку сообщения. ' + failureDetails);
    }
    properties.setProperty(stateKey, JSON.stringify({
      status: 'sent', at: new Date().toISOString(), messageId: sendResult.messageId, randomId: randomId,
    }));
    log_('daily_digest', 'sent', '');
  } finally {
    lock.releaseLock();
  }
}

function sendVkMessage_(peerId, message, randomId) {
  const properties = PropertiesService.getScriptProperties();
  const token = String(properties.getProperty('VK_GROUP_TOKEN') || '').trim();
  const apiVersion = String(properties.getProperty('VK_API_VERSION') || '5.199').trim();
  const normalizedPeerId = String(peerId || '').trim();
  const normalizedRandomId = normalizeRandomId_(randomId);
  if (!token) return {ok: false, errorCode: 'missing_token', errorMsg: 'VK_GROUP_TOKEN не настроен'};
  if (!/^\d+$/.test(normalizedPeerId) || Number(normalizedPeerId) < 2000000000) {
    return {ok: false, errorCode: 'invalid_peer_id', errorMsg: 'target_peer_id не является ID беседы'};
  }
  if (!normalizedRandomId) {
    return {ok: false, errorCode: 'invalid_random_id', errorMsg: 'random_id не является безопасным целым числом'};
  }
  const response = UrlFetchApp.fetch('https://api.vk.com/method/messages.send', {
    method: 'post',
    contentType: 'application/x-www-form-urlencoded',
    payload: {
      access_token: token,
      v: apiVersion || '5.199',
      peer_id: normalizedPeerId,
      random_id: normalizedRandomId,
      message: message,
    },
    muteHttpExceptions: true,
  });
  const status = response.getResponseCode();
  let body;
  try { body = JSON.parse(response.getContentText()); }
  catch (error) {
    return {ok: false, uncertain: true, errorCode: 'invalid_json', errorMsg: 'Ответ VK не является JSON', httpStatus: status};
  }
  const vkError = body && body.error;
  const errorCode = vkError && vkError.error_code != null ? String(vkError.error_code) : '';
  const errorMsg = vkError ? safeVkErrorMessage_(vkError.error_msg) : '';
  if (status >= 500) {
    return {ok: false, uncertain: true, errorCode: errorCode || ('http_' + status), errorMsg: errorMsg, httpStatus: status};
  }
  if (vkError) return {ok: false, errorCode: errorCode || 'vk_error', errorMsg: errorMsg, httpStatus: status};
  if (status < 200 || status >= 300) {
    return {ok: false, errorCode: 'http_' + status, errorMsg: 'VK вернул HTTP-ошибку', httpStatus: status};
  }
  if (body.response == null) {
    return {ok: false, uncertain: true, errorCode: 'missing_response', errorMsg: 'В ответе VK нет поля response', httpStatus: status};
  }
  return {ok: true, messageId: body.response};
}

function safeVkErrorMessage_(value) {
  return String(value || 'нет описания')
    .replace(/(?:access_token|token|secret)\s*[=:]\s*[^\s,&]+/gi, '[REDACTED]')
    .replace(/https?:\/\/[^\s]+/gi, '[URL]')
    .replace(/[\r\n]+/g, ' ')
    .slice(0, 300);
}

function vkFailureDetails_(result) {
  return 'error_code=' + String(result.errorCode || 'unknown')
    + '; error_msg=' + safeVkErrorMessage_(result.errorMsg)
    + '; http_status=' + String(result.httpStatus == null ? 'n/a' : result.httpStatus);
}

function testDailyDigest() {
  const digest = buildDailyDigest_(new Date());
  Logger.log(digest.text);
  return {date: digest.date, peerId: digest.peerId, text: digest.text, sent: false};
}

function resetTodayDailyDigestState() {
  const settings = getSettings_();
  const timezone = settings.timezone || DEFAULT_TIMEZONE;
  const today = Utilities.formatDate(new Date(), timezone, 'yyyy-MM-dd');
  PropertiesService.getScriptProperties().deleteProperty('DAILY_DIGEST_STATE_' + today);
  log_('daily_digest', 'state_reset', '');
}

function createDailyTrigger() {
  const settings = getSettings_();
  const timezone = settings.timezone || DEFAULT_TIMEZONE;
  const hour = Number(String(settings.daily_time || '08:00').split(':')[0]);
  if (!Number.isInteger(hour) || hour < 0 || hour > 23) throw new Error('Некорректная настройка daily_time');
  removeDailyTriggers();
  ScriptApp.newTrigger(DIGEST_HANDLER).timeBased().atHour(hour).nearMinute(0).everyDays(1).inTimezone(timezone).create();
  log_('daily_trigger', 'created', hour + ':00 ' + timezone);
}

function removeDailyTriggers() {
  ScriptApp.getProjectTriggers().forEach(function (trigger) {
    if (trigger.getHandlerFunction() === DIGEST_HANDLER) ScriptApp.deleteTrigger(trigger);
  });
}

function log_(action, result, error) {
  try {
    const sheet = spreadsheet_().getSheetByName(SHEETS.logs);
    if (sheet) sheet.appendRow([new Date(), action, result, error || '']);
  } catch (ignored) {
    // Ошибка журналирования не должна скрывать исходный результат.
  }
}

function safeError_(error) {
  return String(error && error.message || error || 'Ошибка').slice(0, 300);
}

function json_(payload) {
  return ContentService.createTextOutput(JSON.stringify(payload)).setMimeType(ContentService.MimeType.JSON);
}
