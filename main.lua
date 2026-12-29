--[[
MIT License

Copyright (c) 2026 YaJarvis Hermes contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
]]

-- YaJarvis owns recognition and speech. The bridge owns the conversation.
-- The VPS installer pins this constant and the manifest to the same HTTPS origin.
local VPS_ORIGIN = nil
local VPS = VPS_ORIGIN ~= nil
local INVALID_ADDRESS = VPS and "Нажмите «Подключить по коду» и введите код сервера."
  or "Нажмите «Подключить по коду» или укажите адрес моста и порт вручную."
local INVALID_TOKEN = VPS and "Сервер отклонил токен колонки. Проверьте привязку в мастере на сервере."
  or "Проверьте токен колонки в настройках плагина."
local NEW_TOKEN = "Адрес моста изменился. Укажите новый токен колонки или подключитесь по коду."
local STORAGE_ERROR = "Не удалось проверить привязку на колонке. Проверьте хранилище плагина и подключитесь заново."
local BAD_CODE = "Проверьте 12 символов кода в мастере. Пробелы и дефисы можно пропустить."
local PAIRED = "Привязка сохранена. Нажмите «Проверить связь»."
local RETRY_PAIR = VPS and "Проверьте привязку на сервере и получите новый код в мастере."
  or "Если мастер уже сохранил привязку, выполните remove на компьютере. Запустите setup заново и введите новый код."
local PAIR_ERRORS = {
  [400] = BAD_CODE,
  [403] = "Код не подошёл. Сверьте его с кодом в мастере.",
  [409] = "Код уже использован. Получите новый код в мастере.",
  [410] = "Срок действия кода истёк. Получите новый код в мастере.",
  [429] = "Слишком много попыток. Подождите и получите новый код в мастере."
}
local VERIFY = " Если просили что-то сделать, проверьте результат перед повтором."
local INVALID_REPLY = "Не удалось прочитать ответ моста." .. VERIFY
local UNAVAILABLE = "Мост Гермеса не отвечает. Проверьте соединение." .. VERIFY
local PENDING = "Ответ ещё готовится. Через несколько секунд спросите «Готово?»."
local RESET = "Начинаем новый разговор."
local CONNECTED = "Связь с Гермесом установлена."
local BAD_INPUT = "Не удалось разобрать вопрос. Повторите его, пожалуйста."
local ERRORS = {
  [401] = INVALID_TOKEN,
  [403] = "Права или набор инструментов сервера не совпадают с разрешёнными. Проверьте настройки моста.",
  [409] = "Гермес занят предыдущим вопросом. Спросите «Готово?» через несколько секунд.",
  [413] = "Вопрос слишком длинный. Сформулируйте его короче.",
  [428] = "Задача требует внимания в самом Гермесе. Проверьте там запрос на подтверждение или уточнение.",
  [429] = "Слишком много запросов." .. VERIFY,
  [502] = "Не удалось получить ответ. Проверьте настройки Гермеса." .. VERIFY,
  [503] = "Гермес временно недоступен. Проверьте связь с сервером." .. VERIFY,
  [504] = "Гермес не успел ответить." .. VERIFY
}

-- The build validates the server name. Fail closed if the template is malformed.
local function server_name(url)
  if type(url) ~= "string" then return end
  local host, port = url:match("^https://([a-z0-9.%-]+):([1-9][0-9]*)$")
  if port and (#port > 5 or tonumber(port) > 65535 or port == "443") then return end
  host = host or url:match("^https://([a-z0-9.%-]+)$")
  if not host or #host > 253 or not host:match("%.[a-z][a-z0-9%-]*$") or host:find("..", 1, true)
      or host:sub(1, 1) == "." then return end
  for part in host:gmatch("[^.]+") do
    if #part > 63 or part:sub(1, 1) == "-" or part:sub(-1) == "-" then return end
  end
  return host
end
local VPS_HOST = server_name(VPS_ORIGIN)

-- Accept only canonical decimal IPv4 literals. Do not let the URL parser
-- reinterpret shorthand, leading zeroes, credentials or a user-supplied path.
local function valid_origin(url)
  if VPS then return VPS_HOST ~= nil and url == VPS_ORIGIN end
  if type(url) ~= "string" or #url > 29 then return false end
  local a, b, c, d, port = url:match(
    "^https?://([0-9]+)%.([0-9]+)%.([0-9]+)%.([0-9]+):([0-9]+)$")
  if not port or #port > 5 or port:sub(1, 1) == "0" or tonumber(port) > 65535 then
    return false
  end
  for _, part in ipairs({a, b, c, d}) do
    if #part > 3 or part:match("^0.") or tonumber(part) > 255 then return false end
  end
  return a == "10" or (a == "192" and b == "168")
    or (a == "172" and tonumber(b) >= 16 and tonumber(b) <= 31)
end

local function problem(settings)
  if type(settings) ~= "table" or not valid_origin(settings.bridge_url) then
    return INVALID_ADDRESS
  end
  local token = settings.station_token
  if type(token) ~= "string" or #token < 32 or #token > 128
      or not token:match("^[A-Za-z0-9_%-]+$") then
    return INVALID_TOKEN
  end
end

-- Saving a blank password in the panel keeps the old secret. Remember the
-- origin of that manual credential, even across restarts. The checksum is
-- only a change detector, never a credential or an authentication check.
local last_manual
local function manual_issue(settings)
  if VPS then return INVALID_ADDRESS end
  local issue = problem(settings)
  if issue then return issue end
  local origin, token = settings.bridge_url, settings.station_token
  if jarvis.store and jarvis.md5 then
    local stamp = jarvis.md5(token)
    local pin = jarvis.store.get("manual_origin")
    if pin and pin.stamp == stamp then
      if pin.origin ~= origin then return NEW_TOKEN end
    else
      jarvis.store.set("manual_origin", {origin = origin, stamp = stamp})
    end
  else
    -- Compatibility with hosts that only expose the manual settings.
    if last_manual and last_manual.token == token and last_manual.origin ~= origin then
      return NEW_TOKEN
    end
    last_manual = {origin = origin, token = token}
  end
end

local function binding()
  if jarvis.store then return jarvis.store.get("binding") end
end

local function valid_pair(item)
  if problem(item) or #item.station_token ~= 43 then return false end
  if VPS then return true end
  local port = tonumber(item.bridge_url:match("^http://[0-9.]+:([0-9]+)$"))
  return port and port >= 8787 and port <= 8818
end

-- Never merge stored and manual fields, or fall back on transport errors.
local function connection(settings)
  local item = binding()
  if item ~= nil then
    if not valid_pair(item) or item.pending ~= nil then return nil, STORAGE_ERROR end
    return item
  end
  return settings, manual_issue(settings)
end

local function configure(settings)
  local ok, message = pcall(function()
    local issue = manual_issue(settings)
    local item = binding()
    if item == nil then return issue or "Настройки сохранены. Нажмите «Проверить связь»." end
    return valid_pair(item) and item.pending == nil and PAIRED or STORAGE_ERROR
  end)
  jarvis.status(ok and message or STORAGE_ERROR)
end

-- jarvis.random takes two inclusive integer bounds. A local sequence also
-- distinguishes consecutive utterances within one VM, even at the same time.
local sequence = 0
local function request_id()
  sequence = sequence + 1
  local function part() return jarvis.random(0, 0x7fffffff) end
  return string.format("%08x%08x%08x%08x-%x", part(), part(), part(), part(), sequence)
end

local function clean_text(s)
  if type(s) ~= "string" or s:find("[%z\1-\8\11\12\14-\31\127]") then return nil end
  return s:match("^%s*(.-)%s*$")
end

local function spoken_text(value, settings)
  if type(value) ~= "string" or #value > 4800 or (utf8.len(value) or 1201) > 1200 then
    return INVALID_REPLY
  end
  local text = clean_text(value)
  if not text or text == "" then return INVALID_REPLY end
  local lower = text:lower()
  local host = VPS_HOST or settings.bridge_url:match("://([0-9.]+)")
  if text:find(settings.station_token, 1, true) or lower:find(host, 1, true)
      or text:find("://", 1, true) or lower:find("www.", 1, true)
      or lower:find("bearer%s") or lower:find("authorization%s*:") then
    return INVALID_REPLY
  end
  return (text:gsub("%s+", " "))
end

local function valid_ticket(id)
  return type(id) == "string" and #id >= 16 and #id <= 80 and id:match("^[a-zA-Z0-9_%-]+$")
end

local function send(settings, route, text, live, ticket)
  local body = "{}"
  local id = ticket
  if ticket ~= nil then
    body = jarvis.json.encode({request_id = ticket})
  elseif route == "turn" then
    -- Deliberately project only these two fields. No caller-provided options,
    -- model, tools, prompt, history or station identity enter the JSON body.
    id = request_id()
    body = jarvis.json.encode({text = text, request_id = id})
  end
  if type(body) ~= "string" then return BAD_INPUT end
  local ok, res = pcall(jarvis.fetch, settings.bridge_url .. "/v1/" .. route, {
    method = "POST",
    headers = {
      ["Authorization"] = "Bearer " .. settings.station_token,
      ["Content-Type"] = "application/json"
    },
    timeout_ms = (route == "turn" or ticket ~= nil) and 16000 or 6000,
    body = body
  })
  -- Never echo transport errors or decode a non-success response as speech.
  if not ok or type(res) ~= "table" then return UNAVAILABLE end
  if type(res.status) ~= "number" or res.status % 1 ~= 0 then return INVALID_REPLY end
  if res.ok ~= true or res.status < 200 or res.status >= 300 then
    return ERRORS[res.status] or UNAVAILABLE
  end
  if type(res.body) ~= "string" or #res.body > 32768 then return INVALID_REPLY end
  local decoded, data = pcall(jarvis.json.decode, res.body)
  if not decoded or type(data) ~= "table" or data.error ~= nil then return INVALID_REPLY end
  if route == "check" or route == "reset" then
    if res.status ~= 200 or data.status ~= "ok" then return INVALID_REPLY end
    return route == "check" and CONNECTED or RESET
  end
  if data.status == "pending" then
    if res.status ~= 202 then return INVALID_REPLY end
    -- Older cores expect a string. Older bridges cannot pin a poll to a turn.
    if not live or data.request_id == nil then return PENDING end
    -- A follow-up may join an earlier turn. Once polling, never switch IDs.
    local next_id = data.request_id
    if not valid_ticket(next_id) or next_id:find(settings.station_token, 1, true)
        or (ticket and next_id ~= ticket) then return INVALID_REPLY end
    return {text = PENDING, pending_id = next_id}
  end
  if res.status ~= 200 then return INVALID_REPLY end
  if data.status == "empty" then return "Пока нет ответа для этой колонки." end
  if data.status == "done" then
    if data.request_id ~= nil and data.request_id ~= id then return INVALID_REPLY end
    local answer = spoken_text(data.text, settings)
    if id and answer:find(id, 1, true) then return INVALID_REPLY end
    return answer
  end
  return INVALID_REPLY
end

local function post(route, text, live, ticket)
  local ok, settings, issue = pcall(connection, jarvis.settings)
  if not ok then return STORAGE_ERROR end
  if issue then return issue end
  return send(settings, route, text, live, ticket)
end

local ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
local function decode_code(value)
  if type(value) ~= "string" or #value > 1024 then return end
  local code = value:gsub("[%s%-]", ""):upper()
  if #code ~= 12 then return end
  local n = 0
  for i = 1, 12 do
    local digit = ALPHABET:find(code:sub(i, i), 1, true)
    if not digit then return end
    if not VPS and i <= 6 then n = n * 32 + digit - 1 end
  end
  if VPS then
    if VPS_HOST then return code, VPS_ORIGIN end
    return
  end
  -- Five port bits and a compact index into the three private IPv4 ranges.
  local port, addr = 8787 + n // 33554432, n % 33554432
  local a, b
  if addr < 16777216 then
    a, b = 10, addr // 65536
  elseif addr < 17825792 then
    a, b = 172, 16 + (addr - 16777216) // 65536
  elseif addr < 17891328 then
    a, b = 192, 168
  else
    return
  end
  local url = string.format("http://%d.%d.%d.%d:%d", a, b, addr // 256 % 256, addr % 256, port)
  if valid_origin(url) then return code, url end
end

local function write_binding(item)
  jarvis.store.set("binding", item)
  local saved = binding()
  if item == nil then return saved == nil end
  return type(saved) == "table" and saved.bridge_url == item.bridge_url
    and saved.station_token == item.station_token and saved.pending == item.pending
end

local function pair(value)
  local code, url = decode_code(value)
  if not code then return BAD_CODE end
  local previous = binding()
  -- The only unauthenticated request. Do not reuse headers, settings or
  -- credentials from the previous connection. The code is consumed once.
  local ok, res = pcall(jarvis.fetch, url .. "/v1/pair", {
    method = "POST", timeout_ms = 3500,
    headers = {["Content-Type"] = "application/json"},
    body = jarvis.json.encode({code = code})
  })
  if not ok or type(res) ~= "table" then return UNAVAILABLE end
  if res.status ~= 200 or res.ok ~= true then return PAIR_ERRORS[res.status] or UNAVAILABLE end
  if type(res.body) ~= "string" or #res.body > 4096 then return INVALID_REPLY end
  local decoded, data = pcall(jarvis.json.decode, res.body)
  if not decoded or type(data) ~= "table" or data.status ~= "paired" or data.error ~= nil then
    return INVALID_REPLY
  end
  local item = {bridge_url = url, station_token = data.station_token, pending = true}
  if not valid_pair(item) then return INVALID_REPLY end
  if type(previous) == "table" and previous.bridge_url ~= url
      and previous.station_token == item.station_token then return INVALID_REPLY end
  -- Persist and read back before confirming. A crash cannot activate an
  -- unconfirmed token, and an unsuccessful claim leaves the old pair intact.
  local saved, verified = pcall(function()
    if not write_binding(item) then return STORAGE_ERROR end
    if send(item, "check") ~= CONNECTED then return "Не удалось подтвердить подключение. " .. RETRY_PAIR end
    item.pending = nil
    if not write_binding(item) then return "Не удалось сохранить привязку на колонке. " .. RETRY_PAIR end
    return CONNECTED
  end)
  if saved and verified == CONNECTED then
    return "Код принят. Дождитесь сообщения о запуске моста в мастере, затем нажмите «Проверить связь»."
  end
  if not write_binding(previous) then return STORAGE_ERROR end
  return saved and verified or STORAGE_ERROR
end

local function panel(req)
  local action = type(req) == "table" and req.action
  if action == "check" or action == "reset" then return {message = post(action)} end
  if action ~= "pair" and action ~= "unpair" then return {message = "Неизвестное действие."} end
  if not jarvis.store then return {message = STORAGE_ERROR} end
  if action == "pair" then
    if VPS and not VPS_HOST then return {message = "Проверьте адрес сервера при сборке плагина."} end
    if req.step == "code" then return {message = pair(req.value)} end
    if VPS then
      local name = VPS_ORIGIN:sub(9)
      return {
        message = "Сверьте адрес сервера в мастере с " .. name .. " перед вводом кода. Новая привязка заменит прежнюю.",
        prompt = {step = "code", type = "password",
          label = #name <= 90 and "Код для " .. name .. " (12 символов)" or "Код сервера (12 символов)"}
      }
    end
    return {
      message = "Введите код, который показывает мост Hermes. Используйте только доверенную домашнюю сеть. Новая привязка заменит прежнюю.",
      prompt = {step = "code", type = "password", label = "Код с компьютера (12 символов)"}
    }
  end
  if binding() == nil then
    return {message = VPS and "Привязки по коду нет." or "Привязки по коду нет. Ручные настройки сохранены."}
  end
  if req.step == "confirm" then
    if req.value ~= "remove" then return {message = "Привязка сохранена."} end
    if not write_binding(nil) then return {message = STORAGE_ERROR} end
    return {message = VPS and "Сервер отвязан." or "Компьютер отвязан. Ручные настройки снова доступны."}
  end
  local target = VPS and "сервер" or "компьютер"
  return {
    message = VPS and "Удалить привязку сервера с колонки?"
      or "Удалить привязку с колонки? Если вы заполнили ручные настройки, они снова будут использоваться.",
    prompt = {step = "confirm", type = "select", label = "Отвязать " .. target .. "?", options = {
      {value = "keep", label = "Оставить привязку"},
      {value = "remove", label = "Отвязать " .. target}
    }}
  }
end

local function chat(req)
  if type(req) ~= "table" then return BAD_INPUT end
  local live = req.live_poll == true
  if req.poll_id ~= nil then
    if not live or req.messages ~= nil or not valid_ticket(req.poll_id) then return BAD_INPUT end
    return post("result", nil, live, req.poll_id)
  end
  local messages = req.messages
  if type(messages) ~= "table" then return BAD_INPUT end
  for i = #messages, 1, -1 do
    local message = messages[i]
    if type(message) == "table" and message.role == "user" then
      local raw = message.content
      if type(raw) ~= "string" then return BAD_INPUT end
      if #raw > 4096 then return ERRORS[413] end
      local text = clean_text(raw)
      if not text or text == "" or not utf8.len(text) then return BAD_INPUT end
      local phrase = jarvis.norm(text)
      if phrase == "готово" or phrase == "проверь ответ" or phrase == "check answer" then
        return post("result", nil, live)
      end
      if phrase == "новый разговор" or phrase == "new conversation" then
        return post("reset")
      end
      return post("turn", text, live)
    end
  end
  return BAD_INPUT
end

return {
  init = function() configure(jarvis.settings) end,
  configure = configure,
  chat = function(req)
    local ok, reply = pcall(chat, req)
    return ok and reply or UNAVAILABLE
  end,
  panel_action = function(req)
    local ok, reply = pcall(panel, req)
    if not ok then reply = {message = STORAGE_ERROR} end
    if not reply.prompt then jarvis.status(reply.message) end
    return reply
  end
}
