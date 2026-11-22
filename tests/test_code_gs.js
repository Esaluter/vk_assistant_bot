const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const properties = {
  VK_GROUP_TOKEN: 'test-token-never-log',
  VK_API_VERSION: '5.199',
};

const context = {
  PropertiesService: {
    getScriptProperties() {
      return {getProperty: (key) => properties[key] || null};
    },
  },
  UrlFetchApp: {fetch() { throw new Error('mock is not configured'); }},
};
vm.createContext(context);
const source = fs.readFileSync(path.join(__dirname, '..', 'apps_script', 'Code.gs'), 'utf8');
vm.runInContext(source, context);

function response(status, body) {
  return {
    getResponseCode: () => status,
    getContentText: () => body,
  };
}

context.UrlFetchApp.fetch = (_url, options) => {
  assert.strictEqual(options.method, 'post');
  assert.strictEqual(options.contentType, 'application/x-www-form-urlencoded');
  assert.strictEqual(options.payload.peer_id, '2000000002');
  assert.strictEqual(options.payload.v, '5.199');
  assert.strictEqual(options.payload.access_token, properties.VK_GROUP_TOKEN);
  assert.strictEqual(options.payload.random_id, '1234567890123456');
  assert(/^[1-9]\d*$/.test(options.payload.random_id));
  assert(Number.isSafeInteger(Number(options.payload.random_id)));
  return response(200, JSON.stringify({error: {error_code: 917, error_msg: 'You do not have access'}}));
};

const rejected = context.sendVkMessage_('2000000002', 'test', '1234567890123456');
assert.strictEqual(rejected.ok, false);
assert.strictEqual(rejected.errorCode, '917');
assert.strictEqual(rejected.errorMsg, 'You do not have access');
assert.strictEqual(rejected.httpStatus, 200);

context.UrlFetchApp.fetch = () => response(503, JSON.stringify({error: {error_code: 10, error_msg: 'Internal error'}}));
const uncertain = context.sendVkMessage_('2000000002', 'test', '1234567890123456');
assert.strictEqual(uncertain.uncertain, true);
assert.strictEqual(uncertain.httpStatus, 503);

context.UrlFetchApp.fetch = () => response(200, JSON.stringify({response: 321}));
const sent = context.sendVkMessage_('2000000002', 'test', '1234567890123456');
assert.deepStrictEqual(JSON.parse(JSON.stringify(sent)), {ok: true, messageId: 321});

const dirty = 'denied access_token=secret-value https://api.vk.com/method/messages.send';
const details = context.vkFailureDetails_({errorCode: 5, errorMsg: dirty, httpStatus: 200});
assert(details.includes('error_code=5'));
assert(details.includes('http_status=200'));
assert(!details.includes('secret-value'));
assert(!details.includes('https://'));

properties.VK_GROUP_TOKEN = '';
const missingToken = context.sendVkMessage_('2000000002', 'test', '1234567890123456');
assert.strictEqual(missingToken.errorCode, 'missing_token');

properties.VK_GROUP_TOKEN = 'test-token-never-log';
for (let index = 0; index < 100; index += 1) {
  const generated = context.createRandomId_();
  assert(/^[1-9]\d*$/.test(generated));
  assert(!/[.eE+-]/.test(generated));
  assert(Number.isSafeInteger(Number(generated)));
}

const failedState = {status: 'failed', randomId: '1234567890123456'};
assert.strictEqual(context.randomIdForDigestState_(failedState), '1234567890123456');
assert.strictEqual(context.randomIdForDigestState_(failedState), '1234567890123456');
assert.strictEqual(context.normalizeRandomId_('9007199254740992'), null);
assert.strictEqual(context.normalizeRandomId_('1.5'), null);
assert.strictEqual(context.normalizeRandomId_('1e6'), null);

console.log('Code.gs VK error/random_id tests: 7/7 OK');
