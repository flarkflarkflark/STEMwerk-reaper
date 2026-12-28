-- STEMwerk_Windows_Names.lua
-- Windows user names with letters such as "ö" or "ñ" (issues #128 and #134).
--
-- os.getenv answers in the ANSI code page of Windows, while REAPER gives its own paths in UTF-8.
-- REAPER starts a program whose command is all UTF-8 or all ANSI correctly; a command that holds both
-- arrives garbled (measured with REAPER 7.81 and the user name "Jörg Muñoz" on 28 December 2026).
--
-- Every STEMwerk script loads this file first. It makes the answers of os.getenv UTF-8, and repairs
-- ANSI paths that are still in REAPER's settings or in a command. Each ReaScript has its own Lua state,
-- so other scripts keep the functions they had. On other systems it does nothing.

if STEMWERK_WINDOWS_NAMES then return STEMWERK_WINDOWS_NAMES end
local M = { path = function(value) return value end, raw = os.getenv }
STEMWERK_WINDOWS_NAMES = M
if not (reaper and reaper.GetOS and tostring(reaper.GetOS()):find("Win", 1, true)) then return M end

local SECTION, STORED = "STEMwerk", "windowsNames"
local NAMES = { "USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP" }
local getenv, getExt = os.getenv, reaper.GetExtState
local exec = reaper.ExecProcess

local function isAnsi(value) return value:find("[\128-\255]") ~= nil and not utf8.len(value) end
-- "?" stands for a letter that the code page does not have. No Windows path holds a real one.
local function isDamaged(value) return isAnsi(value) or value:find("?", 1, true) ~= nil end

local function startsWith(value, prefix)
    return #prefix > 0 and value:sub(1, #prefix):lower() == prefix:lower()
end

-- REAPER's own folder is %APPDATA%\REAPER, unless REAPER is a portable installation.
local function profileFromReaper(ansi)
    local resource = reaper.GetResourcePath and tostring(reaper.GetResourcePath() or "") or ""
    local profile = resource:match("^(.*)\\[Aa]pp[Dd]ata\\[Rr]oaming\\[^\\]+$")
    local known = ansi:match("^[^\128-\255?]*")
    if profile and utf8.len(profile) and #known > 3 and startsWith(profile, known) then return profile end
end

-- For a portable REAPER: Windows itself answers, in letters that survive every code page.
local function askWindows()
    local raw = {}
    for i, name in ipairs(NAMES) do raw[i] = getenv(name) or "" end
    local key = table.concat(raw, "|"):gsub(".", function(c) return ("%02x"):format(c:byte()) end)
    local stored = getExt and getExt(SECTION, STORED) or ""
    if stored:match("^[^:]*") ~= key and exec then
        local script = "[Text.Encoding]::UTF8.GetBytes((@('" .. table.concat(NAMES, "','")
            .. "')|%{[Environment]::GetEnvironmentVariable($_)}) -join '|')|%{$_.ToString('x2')}"
        local out = tostring(exec('powershell.exe -NoProfile -NonInteractive -Command "(' .. script .. ") -join ''\"", 15000) or "")
        local answer = out:match("^0\r?\n%s*(%x+)%s*$")
        if not answer then return {} end
        stored = key .. ":" .. answer
        if reaper.SetExtState then reaper.SetExtState(SECTION, STORED, stored, true) end
    end
    local text = (stored:match(":(%x+)$") or ""):gsub("%x%x", function(byte) return string.char(tonumber(byte, 16)) end)
    local values, i = {}, 0
    for value in (text .. "|"):gmatch("([^|]*)|") do
        i = i + 1
        if NAMES[i] and value ~= "" and utf8.len(value) then values[NAMES[i]] = value end
    end
    return values
end

local ansiProfile = getenv("USERPROFILE") or ""
local profile = isDamaged(ansiProfile) and profileFromReaper(ansiProfile) or nil
local asked

local function answerOf(name)
    asked = asked or askWindows()
    return asked[name]
end

local function throughProfile(value)
    if not isDamaged(ansiProfile) or not startsWith(value, ansiProfile) then return nil end
    local good = profile or answerOf("USERPROFILE")
    local rest = value:sub(#ansiProfile + 1)
    return good and not isDamaged(rest) and good .. rest or nil
end

-- A path from anywhere, in UTF-8 when it is known; otherwise unchanged.
function M.path(value)
    if type(value) ~= "string" or not isDamaged(value) then return value end
    return throughProfile(value) or value
end

function os.getenv(name)
    local value = getenv(name)
    if type(value) ~= "string" or not isDamaged(value) then return value end
    if name == "HOMEPATH" then
        local full = M.path((getenv("HOMEDRIVE") or "") .. value)
        return utf8.len(full) and full:gsub("^%a:", "") or value
    end
    for _, known in ipairs(NAMES) do
        if known == name then return throughProfile(value) or answerOf(name) or value end
    end
    return M.path(value)
end

if getExt then
    reaper.GetExtState = function(section, key) return M.path(getExt(section, key)) end
end

if exec then
    reaper.ExecProcess = function(command, ...)
        if type(command) == "string" and isAnsi(command) and isAnsi(ansiProfile) then
            local good = profile or answerOf("USERPROFILE")
            if good then
                local plain = ansiProfile:gsub("%p", "%%%0")
                command = command:gsub(plain, (good:gsub("%%", "%%%%")))
            end
        end
        return exec(command, ...)
    end
end

return M
