-- Run from the repository root: lua5.4 tests/test_lua.lua
-- No external modules or network. Only the YaJarvis Lua sandbox is exposed.
local origin = "http://192.168.1.50:8080"
local token = ("Test_only-"):rep(4)
local private = "must-never-be-disclosed"
local paired = ("Paired_"):rep(6) .. "-"
local pin = "QH0505AKVWXY"
local paired_url = "http://192.168.20.5:8810"
local calls, statuses, encoded = {}, {}, {}
local response, decoded, throwing
local function safe(s)
  assert(type(s) == "string" and #s > 0)
  for _, forbidden in ipairs({private, token, origin, "Bearer ", "://", "192.168.1.50",
      paired, pin, "192.168.20.5"}) do
    assert(not s:find(forbidden, 1, true), "disclosure in speech or panel")
  end
  return s
end

local function norm(s)
  local out = {}
  for _, c in utf8.codes(s:lower()) do
    if c >= 0x410 and c <= 0x42f then c = c + 32 end
    out[#out + 1] = utf8.char(c)
  end
  return table.concat(out):gsub("%p", " "):gsub("%s+", " "):match("^%s*(.-)%s*$")
end

local function keys(t)
  local n = 0
  for _ in pairs(t) do n = n + 1 end
  return n
end

local jarvis = {
  settings = {},
  status = function(s) statuses[#statuses + 1] = safe(s) end,
  norm = norm,
  random = function(lo, hi)
    if throwing == "random" then error(private) end
    assert(math.type(lo) == "integer" and math.type(hi) == "integer" and lo < hi)
    return hi -- even a repeated draw should yield distinct utterance IDs
  end,
  json = {
    encode = function(t)
      if throwing == "encode" then error(private) end
      encoded[#encoded + 1] = t
      return "mock-wire-body-" .. #encoded
    end,
    decode = function(body)
      if throwing == "decode" or body ~= "mock-response" then error(private) end
      return decoded
    end
  },
  fetch = function(url, opts)
    calls[#calls + 1] = {url = url, opts = opts}
    if throwing == "fetch" then error(origin .. " " .. token .. " " .. private) end
    return response
  end
}
local sandbox = {
  jarvis = jarvis, string = string, table = table, math = math, utf8 = utf8,
  type = type, ipairs = ipairs, tonumber = tonumber, pcall = pcall
}
local plugin = assert(loadfile("main.lua", "t", sandbox))()
local function configure(url, key)
  jarvis.settings = {bridge_url = url, station_token = key}
  plugin.configure(jarvis.settings)
  return statuses[#statuses]
end
local function reply(data, code)
  code = code or 200
  decoded = data
  response = {status = code, ok = code >= 200 and code < 300, body = "mock-response"}
end
local function chat(text)
  return safe(plugin.chat({messages = {{role = "user", content = text}}}))
end
local function action(id)
  return safe(plugin.panel_action({action = id, step = "", value = ""}).message)
end
local function sent(route, ticket)
  local call = assert(calls[#calls])
  assert(call.url == jarvis.settings.bridge_url .. "/v1/" .. route)
  local opts = call.opts
  assert(opts.method == "POST" and type(opts.body) == "string")
  assert(keys(opts.headers) == 2 and opts.headers["Content-Type"] == "application/json")
  assert(opts.headers.Authorization == "Bearer " .. jarvis.settings.station_token)
  assert(opts.timeout_ms == ((route == "turn" or ticket) and 16000 or 6000))
  if route ~= "turn" and not ticket then
    assert(opts.body == "{}")
    return
  end
  assert(opts.body == "mock-wire-body-" .. #encoded)
  local v = encoded[#encoded]
  if ticket then
    assert(route == "result" and keys(v) == 1 and v.request_id == ticket)
    return
  end
  assert(keys(v) == 2 and type(v.text) == "string")
  assert(type(v.request_id) == "string" and #v.request_id >= 16 and #v.request_id <= 80)
  assert(v.request_id:match("^[a-zA-Z0-9_%-]+$"))
  return v
end

plugin.init()
assert(statuses[1]:find("адрес"))
reply({status = "ok"})
for _, bad in ipairs({
  "", false, 123, "http://10.0.0.1", "http://10.0.0.1:0", "http://10.0.0.1:65536",
  "http://10.0.0.1:080", "http://010.0.0.1:80", "http://10.1:80", "http://10.0.256.2:80",
  "http://127.0.0.1:80", "http://localhost:80", "http://[::1]:80", "http://169.254.1.1:80",
  "http://172.15.1.1:80", "http://172.32.1.1:80", "http://192.169.1.1:80", "http://8.8.8.8:80",
  "http://user:pass@10.0.0.1:80", "http://10.0.0.1.example:80", "ftp://10.0.0.1:80",
  " " .. origin, origin .. "\n", origin .. "/", origin .. "/test", origin .. "?a", origin .. "#x"
}) do
  assert(configure(bad, token):find("адрес"))
  action("check")
  chat("Тест")
end
for _, bad in ipairs({false, {}, 123, "", ("a"):rep(31), ("b"):rep(129), token .. "=",
                      token .. "/", token .. "+", token .. " ", token .. "\r\n", token .. "я"}) do
  assert(configure(origin, bad):find("токен"))
  action("reset")
  chat("Готово?")
end
assert(#calls == 0)

for i, url in ipairs({"https://10.0.0.1:443", "http://172.16.255.1:1",
                       "https://172.31.255.255:65535", origin}) do
  configure(url, string.char(64 + i):rep(32))
  assert(action("check"):find("установлена"))
  sent("check")
end
configure(origin, ("b"):rep(128))
assert(action("reset"):find("новый разговор"))
sent("reset")
configure(origin, token)
local before = #calls
action("turn")
action("../check")
safe(plugin.panel_action(false).message)
for _, req in ipairs({false, {}, {messages = 3}, {messages = {{role = "system", content = private}}},
    {messages = {{role = "user", content = private}, {role = "user", content = false}}}}) do
  safe(plugin.chat(req))
end
for _, text in ipairs({"", " \t\r\n", "\255", "a\0b", {}, 123, ("Ж"):rep(2049)}) do chat(text) end
assert(#calls == before)

for _, phrase in ipairs({"Готово?", "ПРОВЕРЬ   ОТВЕТ!", "Check Answer."}) do
  reply({status = "empty"})
  assert(chat(phrase):find("Пока нет"))
  sent("result")
end
for _, phrase in ipairs({"Новый разговор.", "NEW CONVERSATION!"}) do
  reply({status = "ok"})
  assert(chat(phrase):find("новый разговор"))
  sent("reset")
end
reply({status = "pending"}, 202)
assert(chat("Помоги"):find("Готово"))
sent("turn")
assert(chat("Готово?"):find("Готово"))
sent("result")

-- Only hosts that opt into polling receive a ticket. A ticket can belong to
-- a previously started task when the current phrase is a continuation.
local function live(text)
  return plugin.chat({live_poll = true, messages = {{role = "user", content = text}}})
end
local function poll(id)
  return plugin.chat({live_poll = true, poll_id = id})
end
do
  local id = "demo-ticket_1234"
  assert(#id == 16)
  assert(safe(live("Вопрос")):find("Готово")) -- older bridge
  sent("turn")
  reply({status = "pending", request_id = id, text = private}, 202)
  assert(chat("Вопрос"):find("Готово")) -- older core
  sent("turn")
  local function pending(v)
    assert(type(v) == "table" and keys(v) == 2 and v.pending_id == id)
    assert(safe(v.text):find("Готово") and not v.text:find(id, 1, true))
  end
  pending(live("Вопрос"))
  assert(sent("turn").request_id ~= id)
  pending(live("Готово?"))
  sent("result")
  pending(poll(id))
  sent("result", id)
  reply({status = "done", text = "Ответ получен."})
  assert(poll(id) == "Ответ получен.")
  sent("result", id)
  reply({status = "empty"})
  assert(safe(poll(id)):find("Пока нет"))
  reply({status = "done", text = "Служебный " .. id})
  assert(safe(poll(id)):find("прочитать"))
  reply({status = "pending", request_id = id .. "X"}, 202)
  assert(safe(poll(id)):find("прочитать"))
  reply({status = "pending", request_id = id}, 200)
  assert(safe(live("Вопрос")):find("прочитать"))
  reply({status = "pending", request_id = token}, 202)
  assert(safe(live("Вопрос")):find("прочитать"))
  reply({status = "done", text = private}, 202)
  assert(safe(poll(id)):find("прочитать"))
  reply({status = "done", request_id = id .. "X", text = private})
  assert(safe(poll(id)):find("прочитать"))
  reply({status = "done", text = private}, 428)
  assert(safe(poll(id)):find("подтверждение"))
  local n = #calls
  safe(plugin.chat({poll_id = id}))
  safe(plugin.chat({live_poll = "true", poll_id = id}))
  safe(plugin.chat({live_poll = true, poll_id = id, messages = {{role = "user", content = "Вопрос"}}}))
  assert(#calls == n)
  for _, bad in ipairs({false, 1, {}, "", id:sub(2), id .. "/", id .. "я", id .. " ", ("a"):rep(81)}) do
    n = #calls
    safe(poll(bad))
    assert(#calls == n)
    reply({status = "pending", request_id = bad}, 202)
    assert(safe(live("Вопрос")):find("прочитать"))
  end
  id = ("_9-q"):rep(20)
  reply({status = "pending", request_id = id}, 202)
  pending(poll(id))
  sent("result", id)
end
reply({status = "done", text = "Всё хорошо."})
assert(chat("Готово?") == "Всё хорошо.")
sent("result")
local req = {model = private, tools = {{name = private}}, messages = {
  {role = "system", content = private}, {role = "user", content = private},
  {role = "assistant", content = private}, {role = "user", content = 'Когда всё "готово"?'},
  {role = "tool", content = private}
}}
assert(plugin.chat(req) == "Всё хорошо.")
local first = sent("turn")
assert(first.text == req.messages[4].content)
assert(plugin.chat(req) == "Всё хорошо.")
assert(sent("turn").request_id ~= first.request_id)
assert(chat(("я"):rep(2048)) == "Всё хорошо.")
assert(#sent("turn").text == 4096)
assert(chat("Как начать новый разговор?") == "Всё хорошо.")
sent("turn")

for _, code in ipairs({301, 400, 401, 403, 409, 428, 429, 500, 503}) do
  reply({status = "done", text = private}, code)
  local count = #calls
  local message = chat("Тест")
  assert(#calls == count + 1)
  if code == 401 then assert(message:find("токен")) end
  if code == 403 then assert(message:find("инструментов")) end
  if code == 409 then assert(message:find("занят")) end
  if code == 428 then assert(message:find("подтверждение")) end
  assert(action("check") == message)
end
for _, data in ipairs({false, 12, private, {}, {error = private}, {status = "done", text = {}},
    {status = "done", error = private, text = private}, {status = private, text = private},
    {status = "done", text = " "}, {status = "done", text = 123}}) do
  reply(data)
  assert(chat("Вопрос"):find("прочитать"))
end
for _, bad in ipairs({origin, token, "Bearer " .. private, "https://example.org", "\255", "\0",
                       ("я"):rep(1201)}) do
  reply({status = "done", text = bad})
  assert(chat("Вопрос"):find("прочитать"))
end
reply({status = "done", text = ("я"):rep(1200)})
assert(utf8.len(chat("Вопрос")) == 1200)
assert(action("check"):find("прочитать"))
reply({status = "done", text = private})
for _, field in ipairs({"random", "encode", "fetch", "decode"}) do
  throwing = field
  safe(chat("Вопрос"))
end
throwing = nil
response.status = "200"
safe(chat("Вопрос"))
response = {ok = "true", status = 200, body = "mock-response"}
safe(chat("Вопрос"))
response = {ok = true, status = 200, body = {}}
safe(chat("Вопрос"))
response = nil
safe(chat("Вопрос"))

-- A manual-only runtime still works and never submits a code without storage.
local count = #calls
assert(action("pair"):find("хранилище"))
assert(configure("https://10.0.0.4:443", token):find("новый токен"))
assert(action("check"):find("новый токен"))
assert(#calls == count)
configure(origin, token)

-- Model the host's JSON-backed storage with copies, rather than table aliases.
local saved, stamps, reads, writes = {}, {}, 0, 0
local function copy(item)
  if type(item) ~= "table" then return item end
  local result = {}
  for k, v in pairs(item) do result[k] = v end
  return result
end
jarvis.md5 = function(s)
  stamps[s] = stamps[s] or tostring(keys(stamps) + 1)
  return stamps[s]
end
jarvis.store = {
  get = function(key)
    if throwing == "get" then error(private) end
    if key == "binding" then reads = reads + 1 end
    return copy(saved[key])
  end,
  set = function(key, value)
    if throwing == "set" then error(private) end
    if key == "binding" then writes = writes + 1 end
    if throwing ~= "discard" then saved[key] = copy(value) end
  end
}
local function restart()
  plugin = assert(loadfile("main.lua", "t", sandbox))()
  plugin.init()
end
local function panel(id, step, value)
  local result = plugin.panel_action({action = id, step = step or "", value = value or ""})
  safe(result.message)
  if result.prompt then safe(result.prompt.label) end
  return result
end
local function submit(value)
  return panel("pair", "code", value).message
end
local function expect_claim(url, code)
  local call = calls[#calls]
  assert(call.url == url .. "/v1/pair" and call.opts.method == "POST")
  assert(call.opts.timeout_ms > 0 and call.opts.timeout_ms <= 4000)
  assert(keys(call.opts.headers) == 1 and call.opts.headers["Content-Type"] == "application/json")
  assert(call.opts.body == "mock-wire-body-" .. #encoded)
  assert(keys(encoded[#encoded]) == 1 and encoded[#encoded].code == code)
end

restart()
assert(saved.manual_origin.origin == origin)
configure("https://10.0.0.6:443", token)
restart()
assert(chat("Тест"):find("новый токен") and #calls == count)
configure(origin, token)
local initial = panel("pair")
assert(initial.prompt.type == "password" and initial.prompt.step == "code")
assert(not panel("unpair").prompt)
for _, code in ipairs({"", "12345", "QH0505AKVWXY1", "QH0505AKVWXI", "QH0505AKVWXL",
    "QH0505AKVWXO", "QH0505AKVWXU", "DH2000AKVWXY", "ZZZZZZAKVWXY", "QH0505AKVWX!",
    "QH0505AKVWXЯ", (" "):rep(1025) .. pin, {}, 1}) do
  assert(submit(code):find("12"))
end
assert(#calls == count)
reply({error = private}, 403)
for _, vector in ipairs({
  {"000000", "10.0.0.0:8787"}, {"1FZZZZ", "10.255.255.255:8788"},
  {"7G0000", "172.16.0.0:8794"}, {"CGZZZZ", "172.31.255.255:8799"},
  {"HH0000", "192.168.0.0:8804"}, {"ZH1ZZZ", "192.168.255.255:8818"}
}) do
  local code = vector[1] .. "90WABC"
  assert(submit(code):find("не подошёл"))
  expect_claim("http://" .. vector[2], code)
end
for status, fragment in pairs({[400]="12", [403]="не подошёл", [409]="использован",
    [410]="истёк", [429]="много", [302]="не отвечает", [503]="не отвечает"}) do
  reply({error = private}, status)
  assert(submit(" qH05 -05ak-vwxy "):find(fragment))
  expect_claim(paired_url, pin)
end
for _, data in ipairs({false, {}, {status = "ok", station_token = paired},
    {status = "paired", station_token = paired, error = private},
    {status = "paired", station_token = paired .. "Z"},
    {status = "paired", station_token = paired:sub(2)},
    {status = "paired", station_token = paired:sub(2) .. "!"},
    {status = "paired", station_token = 42}}) do
  reply(data)
  assert(submit(pin):find("прочитать"))
end
local claim = {status = "paired", station_token = paired}
reply(claim, 201)
assert(not submit(pin):find("Код принят"))
reply(claim)
for _, field in ipairs({"get", "encode", "fetch", "decode", "set", "discard"}) do
  throwing = field
  count = #calls
  assert(not submit(pin):find("Код принят"))
  assert(#calls <= count + 1 and not saved.binding)
end
throwing = nil

-- Confirm with the newly issued token only after saving and reading it back.
local fetch = jarvis.fetch
local checked, check_code, check_body, stored_after_claim
jarvis.fetch = function(url, opts)
  if url:find("/v1/pair", 1, true) then
    reply(claim)
    stored_after_claim = {reads = reads, writes = writes}
  elseif url:find("/v1/check", 1, true) and stored_after_claim then
    checked = {url = url, opts = opts, item = copy(saved.binding),
               read_back = reads > stored_after_claim.reads and writes > stored_after_claim.writes}
    stored_after_claim = nil
    if check_code == 0 then response = nil else reply(check_body, check_code) end
  end
  return fetch(url, opts)
end
check_code, check_body = 200, {status = "ok"}
count = #calls
local accepted = submit("qh05-05ak vwxy")
assert(accepted:find("Код принят") and accepted:find("Дождитесь") and accepted:find("Проверить связь"))
assert(not accepted:find("Можно говорить"))
assert(#calls == count + 2)
assert(checked.read_back and checked.item.pending)
assert(checked.url == paired_url .. "/v1/check" and checked.opts.body == "{}")
assert(checked.opts.method == "POST" and checked.opts.timeout_ms <= 6000)
assert(checked.opts.headers.Authorization == "Bearer " .. paired)
assert(saved.binding.bridge_url == paired_url and saved.binding.station_token == paired)
assert(keys(saved.binding) == 2 and jarvis.settings.station_token == token)
restart()
reply({status = "done", text = "Есть связь."})
assert(chat("Тест") == "Есть связь.")
assert(calls[#calls].url == paired_url .. "/v1/turn")
assert(calls[#calls].opts.headers.Authorization == "Bearer " .. paired)
reply({status = "done", text = paired})
assert(chat("Тест"):find("прочитать"))
reply({error = private}, 401)
count = #calls
assert(action("check"):find("токен") and #calls == count + 1)
assert(calls[#calls].url == paired_url .. "/v1/check")

-- Failure after a one-shot claim must not replay it or lose the old binding.
claim = {status = "paired", station_token = ("A"):rep(43)}
for _, failure in ipairs({{403, {error = private}}, {202, {status = "ok"}},
                          {200, {status = "no"}}, {200, false}, {0, nil}}) do
  check_code, check_body = failure[1], failure[2]
  count = #calls
  local message = submit("000001AKVWXY")
  assert(message:find("подтвердить") and message:find("remove") and message:find("setup"))
  assert(#calls == count + 2)
  assert(checked.url == "http://10.0.0.1:8787/v1/check")
  assert(checked.opts.headers.Authorization == "Bearer " .. claim.station_token)
  assert(saved.binding.station_token == paired and saved.binding.bridge_url == paired_url)
end
jarvis.fetch = fetch
local good = saved.binding
count = #calls
for _, item in ipairs({false, {}, {bridge_url = origin}, {station_token = paired},
    {bridge_url = "https://10.0.0.1:8787", station_token = paired},
    {bridge_url = paired_url, station_token = paired, pending = true}}) do
  saved.binding = item
  assert(chat("Тест"):find("хранилище"))
end
saved.binding = good
local confirm = panel("unpair").prompt
assert(confirm.type == "select" and confirm.step == "confirm")
assert(confirm.options[1].value == "keep" and confirm.options[2].value == "remove")
assert(not panel("unpair", "confirm", "keep").prompt and saved.binding)
assert(panel("unpair", "other", "remove").prompt and saved.binding)
throwing = "discard"
assert(panel("unpair", "confirm", "remove").message:find("хранилище") and saved.binding)
throwing = nil
assert(panel("unpair", "confirm", "remove").message:find("отвязан"))
assert(saved.binding == nil and #calls == count)
restart()
reply({status = "ok"})
assert(action("check"):find("установлена"))
sent("check")

-- First install with both optional manual fields empty. A paired connection
-- survives VM replacement and is independent of edits to the manual fields.
saved = {}
configure("", "")
restart()
assert(action("check"):find("Подключить по коду"))
jarvis.fetch = function(url, opts)
  if url == paired_url .. "/v1/pair" then
    reply({status = "paired", station_token = paired})
  else
    reply({status = "ok"})
  end
  return fetch(url, opts)
end
assert(submit(pin):find("Код принят"))
restart()
assert(action("check"):find("установлена"))
assert(calls[#calls].url == paired_url .. "/v1/check")
configure(origin, token)
assert(action("reset"):find("новый разговор"))
assert(calls[#calls].url == paired_url .. "/v1/reset")
assert(calls[#calls].opts.headers.Authorization == "Bearer " .. paired)
configure("http://10.0.0.3:8787", token)
assert(panel("unpair", "confirm", "remove").message:find("отвязан"))
count = #calls
assert(action("check"):find("новый токен") and #calls == count)
configure("http://10.0.0.3:8787", ("B"):rep(43))
assert(action("check"):find("установлена"))
sent("check")

-- Build the separate VPS variant entirely in memory. A code that is outside
-- the LAN route space is valid here: all twelve digits are random.
local source_file = assert(io.open("main.lua", "r"))
local template = source_file:read("a")
source_file:close()
local vps = "https://voice.example.org"
local other_vps = vps .. ":8443"
local vps_code = "ZZZZZZAKVWXY"
local function load_vps(url)
  local source, n = template:gsub("local VPS_ORIGIN = nil", function()
    return "local VPS_ORIGIN = " .. string.format("%q", url)
  end)
  assert(n == 1)
  plugin = assert(load(source, "main.lua", "t", sandbox))()
  plugin.init()
end
jarvis.fetch = fetch
saved = {}
count = #calls
for _, bad in ipairs({"", "http://voice.example.org", "https://voice.example.org/",
    "https://user@voice.example.org", "https://192.168.1.1", "https://voice.example.org:443",
    "https://voice.example.org:0", "https://voice.example.org:65536", "https://a..example.org"}) do
  load_vps(bad)
  submit(vps_code)
  action("check")
end
assert(#calls == count)
load_vps(vps)
assert(configure(vps, token):find("Подключить по коду"))
assert(action("check"):find("Подключить по коду"))
assert(chat("Тест"):find("Подключить по коду"))
assert(next(saved) == nil and #calls == count)
local start = panel("pair")
assert(start.prompt.type == "password" and start.prompt.label:find("voice.example.org", 1, true))
assert(submit("ZZZZZZAKVWXO"):find("12") and #calls == count)
throwing = "fetch"
assert(submit(vps_code):find("не отвечает"))
expect_claim(vps, vps_code)
assert(#calls == count + 1 and not saved.binding)
throwing = nil
local function bind_vps(dst, key)
  local before = #calls
  jarvis.fetch = function(url, opts)
    if url == dst .. "/v1/pair" then
      reply({status = "paired", station_token = key, bridge_url = origin})
    else
      reply({status = "ok"})
    end
    return fetch(url, opts)
  end
  assert(submit("zzzz-zzak vwxy"):find("Код принят"))
  jarvis.fetch = fetch
  assert(#calls == before + 2)
  local pair_call, confirm_call = calls[before + 1], calls[before + 2]
  assert(pair_call.url == dst .. "/v1/pair" and not pair_call.opts.headers.Authorization)
  assert(confirm_call.url == dst .. "/v1/check")
  assert(confirm_call.opts.headers.Authorization == "Bearer " .. key)
  assert(saved.binding.bridge_url == dst and saved.binding.station_token == key)
end
bind_vps(vps, paired)
load_vps(vps)
configure(origin, token)
reply({status = "done", text = "Есть связь."})
assert(chat("Тест") == "Есть связь.")
assert(calls[#calls].url == vps .. "/v1/turn")
assert(calls[#calls].opts.headers.Authorization == "Bearer " .. paired)
local vps_ticket = "demo-vps-ticket-01"
reply({status = "pending", request_id = vps_ticket}, 202)
assert(live("Вопрос").pending_id == vps_ticket)
reply({status = "done", text = "Есть ответ."})
assert(poll(vps_ticket) == "Есть ответ.")
assert(calls[#calls].url == vps .. "/v1/result")
assert(calls[#calls].opts.headers.Authorization == "Bearer " .. paired)
assert(keys(encoded[#encoded]) == 1 and encoded[#encoded].request_id == vps_ticket)
reply({status = "done", text = "VOICE.EXAMPLE.ORG"})
assert(chat("Тест"):find("прочитать"))
for _, status in ipairs({301, 429, 500, 502, 503, 504}) do
  before = #calls
  reply({status = "done", text = private}, status)
  assert(chat("Тест"):find("проверьте результат"))
  assert(#calls == before + 1 and calls[#calls].url == vps .. "/v1/turn")
end

-- An updated plugin cannot take the old token to a new host or port. The
-- unchanged LAN plugin also refuses to read a VPS binding.
count = #calls
for _, next_origin in ipairs({other_vps, "https://other.example.org"}) do
  load_vps(next_origin)
  configure(next_origin, paired)
  assert(action("check"):find("хранилище"))
  assert(action("reset"):find("хранилище"))
  assert(chat("Готово?"):find("хранилище"))
  assert(chat("Тест"):find("хранилище"))
end
restart()
assert(action("check"):find("хранилище") and #calls == count)
load_vps(other_vps)
assert(panel("pair").prompt.label:find("voice.example.org:8443", 1, true))
reply({status = "paired", station_token = paired})
assert(submit(vps_code):find("прочитать"))
assert(#calls == count + 1 and saved.binding.bridge_url == vps)
expect_claim(other_vps, vps_code)
bind_vps(other_vps, ("N"):rep(43))
assert(panel("unpair", "confirm", "remove").message:find("Сервер отвязан"))
count = #calls
assert(action("check"):find("Подключить по коду") and #calls == count)
print("OK: YaJarvis Lua offline tests")
