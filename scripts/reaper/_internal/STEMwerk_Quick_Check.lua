-- STEMwerk_Quick_Check.lua: the read-only component check that STEMwerk: Setup runs when it
-- opens ("inspect"), started in the background. Nothing is installed or downloaded.
--
-- Windows only: there the helper writes its own job files and REAPER starts it without a shell.

local M = {}

M.TIMEOUT_S = 180
local START_TIMEOUT_S = 30
local jobs = 0

local function readText(path)
    local file = io.open(path, "rb")
    if not file then return nil end
    local text = file:read("*a")
    file:close()
    return text
end

local function exists(path)
    local file = io.open(path, "rb")
    if not file then return false end
    file:close()
    return true
end

local function now()
    return reaper.time_precise and reaper.time_precise() or os.clock()
end

-- A minimal reader for the helper's JSON result line; nil when it is not valid.
function M.decode(text)
    text = tostring(text or "")
    local pos = 1
    local value
    local escapes = { ['"'] = '"', ["\\"] = "\\", ["/"] = "/", b = "\b", f = "\f", n = "\n", r = "\r", t = "\t" }
    local function peek()
        pos = text:find("[^ \t\r\n]", pos) or (#text + 1)
        return text:sub(pos, pos)
    end
    local function take(expected)
        if peek() ~= expected then error("unexpected input") end
        pos = pos + 1
    end
    local function str()
        take('"')
        local out = {}
        while true do
            local c = text:sub(pos, pos)
            if c == "" then error("unterminated string") end
            pos = pos + 1
            if c == '"' then return table.concat(out) end
            if c == "\\" then
                local e = text:sub(pos, pos)
                pos = pos + 1
                if e == "u" then
                    -- No value read here depends on text outside ASCII.
                    pos = pos + 4
                    c = "?"
                else
                    c = escapes[e] or error("bad escape")
                end
            end
            out[#out + 1] = c
        end
    end
    local function list(close, item)
        pos = pos + 1
        if peek() == close then
            pos = pos + 1
            return
        end
        while true do
            item()
            local d = peek()
            pos = pos + 1
            if d == close then return end
            if d ~= "," then error("comma expected") end
        end
    end
    value = function()
        local c = peek()
        if c == "{" then
            local object = {}
            list("}", function()
                local key = str()
                take(":")
                object[key] = value()
            end)
            return object
        elseif c == "[" then
            local array = {}
            list("]", function() array[#array + 1] = value() end)
            return array
        elseif c == '"' then
            return str()
        end
        for word, result in pairs({ ["true"] = true, ["false"] = false }) do
            if text:sub(pos, pos + #word - 1) == word then
                pos = pos + #word
                return result
            end
        end
        if text:sub(pos, pos + 3) == "null" then
            pos = pos + 4
            return nil
        end
        local number = text:match("^-?%d+%.?%d*[eE]?[+-]?%d*", pos)
        if not number or number == "" then error("unexpected input") end
        pos = pos + #number
        return tonumber(number)
    end
    local ok, result = pcall(value)
    if ok then return result end
end

function M.result(events)
    local result
    for line in tostring(events or ""):gmatch("[^\r\n]+") do
        if line:match("^%s*{") then
            local row = M.decode(line)
            if type(row) == "table" and row.event == "result" then result = row end
        end
    end
    return result
end

local function basePath()
    local saved = tostring(reaper.GetExtState("STEMwerk", "runtimeBase") or ""):gsub("[\\/]+$", "")
    local localAppData = os.getenv("LOCALAPPDATA") or ""
    local default = localAppData ~= "" and (localAppData .. "\\STEMwerk") or nil
    if saved:match("^%a:[\\/]") or saved:match("^\\\\") then
        -- Issue #128: a saved location without a runtime does not hide the one Setup installed.
        local python = "\\.venv\\Scripts\\python.exe"
        if exists(saved .. python) or not (default and exists(default .. python)) then return saved end
    end
    return default
end

local function modelPath(base)
    local folder = os.getenv("AUDIO_SEPARATOR_MODEL_DIR") or ""
    if folder ~= "" then return folder end
    local localAppData = os.getenv("LOCALAPPDATA") or ""
    local saved = localAppData ~= "" and readText(localAppData .. "\\STEMwerk\\state\\model_dir.txt")
    saved = saved and saved:gsub("^\239\187\191", ""):gsub("^%s+", ""):gsub("%s+$", "") or ""
    if saved ~= "" then return saved end
    return base .. "\\models"
end

-- One argument under the Windows C runtime quoting rules.
local function quoted(value)
    value = tostring(value or "")
    if value:find('["%z\r\n]') then return nil end
    return '"' .. value .. (value:match("(\\*)$") or "") .. '"'
end

-- Returns a job, or nil when there is no installation that can be checked.
function M.start(internalDir)
    local base, temp = basePath(), os.getenv("TEMP") or os.getenv("TMP") or ""
    if not base or temp == "" or not reaper.ExecProcess then return nil end
    local python = base .. "\\.venv\\Scripts\\pythonw.exe"
    if not exists(python) then python = base .. "\\.venv\\Scripts\\python.exe" end
    local tool = internalDir .. "stemwerk_component_setup.py"
    if not exists(python) or not exists(tool) then return nil end

    local folder = temp .. "\\STEMwerk-components"
    if reaper.RecursiveCreateDirectory then reaper.RecursiveCreateDirectory(folder, 0) end
    jobs = jobs + 1
    local prefix = folder .. "\\" .. string.format("check-%x-%x-%d", os.time(), math.random(0, 0xffffff), jobs)
    local parts = {}
    for _, value in ipairs({ python, "-I", "-B", tool, "--job-prefix", prefix, "inspect", "--base", base,
        "--models", modelPath(base), "--selected", "", "--backend", "auto" }) do
        local part = quoted(value)
        if not part then return nil end
        parts[#parts + 1] = part
    end
    reaper.ExecProcess(table.concat(parts, " "), -1)
    return { prefix = prefix, startedAt = now() }
end

local function cleanUp(job)
    for _, name in ipairs({ "events", "errors", "done", "pid" }) do os.remove(job.prefix .. "." .. name) end
end

-- Nil while the check runs; afterwards the helper's result (ok = false when it failed).
function M.poll(job)
    if exists(job.prefix .. ".done") then
        local result = M.result(readText(job.prefix .. ".events")) or { ok = false, reason = "helper_failed" }
        cleanUp(job)
        return result
    end
    local elapsed = now() - job.startedAt
    if elapsed > M.TIMEOUT_S or (elapsed > START_TIMEOUT_S and not exists(job.prefix .. ".pid")) then
        M.stop(job)
        return { ok = false, reason = "probe_timeout" }
    end
end

function M.stop(job)
    if not exists(job.prefix .. ".done") then
        local pid = tonumber((readText(job.prefix .. ".pid") or ""):match("%d+"))
        if pid and pid > 1 then reaper.ExecProcess("taskkill /PID " .. math.floor(pid) .. " /T /F", 5000) end
    end
    cleanUp(job)
end

local function contains(list, value)
    for _, item in ipairs(list or {}) do
        if item == value then return true end
    end
    return false
end

-- The backend STEMwerk: Setup would show for this result (saved choice, else recommended).
local function backend(view)
    local supported = view.supported_backends or { "auto", "cpu" }
    local mode = view.backend_mode or view.preferred_backend
    if not (mode and contains(supported, mode)) then mode = "auto" end
    if mode == "auto" then return view.recommended_backend or "cpu" end
    return mode
end

-- True when every installed component is ready, judged as STEMwerk: Setup judges it.
function M.allReady(view, model)
    if type(view) ~= "table" or not view.ok or type(view.readiness) ~= "table" then return false end
    local ids = { "normal_stems" }
    for _, id in ipairs(view.state and view.state.selected or {}) do
        if id ~= "normal_stems" then ids[#ids + 1] = id end
    end
    for _, id in ipairs(ids) do
        if model.componentVerdict(view, id, true, backend(view)).class ~= "ready" then return false end
    end
    return true
end

return M
