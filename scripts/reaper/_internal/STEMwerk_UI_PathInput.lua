-- STEMwerk_UI_PathInput.lua
-- Reusable path / text-input helpers: keyboard handling, clipboard, folder picker.
-- No rendering — rendering lives in the calling context (STEMwerk.lua).
-- Loaded once at startup; safe to use from any REAPER Lua context.

local M = {}

local function _isWindows()
    return reaper.GetOS and reaper.GetOS():match("Win") ~= nil
end

local function _trim(s)
    return (tostring(s or ""):gsub("^%s+", ""):gsub("%s+$", ""))
end

-- ── Folders ──────────────────────────────────────────────────────────────────

local HOST_IS_WINDOWS = package.config:sub(1, 1) == "\\"
local system

local function _system()
    if not system then
        local here = debug.getinfo(1, "S").source:match("^@(.*[/\\])") or ""
        system = dofile(here .. "STEMwerk_System.lua")
    end
    return system
end

function M.isFullPath(path)
    path = tostring(path or "")
    if path:find("%c") then return false end
    if not HOST_IS_WINDOWS then return path:sub(1, 1) == "/" end
    return path:match("^%a:[/\\]") ~= nil or path:match("^[/\\][/\\][^/\\]+[/\\][^/\\]+") ~= nil
end

-- A folder that STEMwerk can use as it stands: a full path that exists.
function M.isUsableFolder(path)
    return M.isFullPath(path) and _system().directoryExists(path) == true
end

-- A typed folder may still have to be made.
function M.acceptTypedFolder(path)
    if not M.isFullPath(path) then return false end
    if M.isUsableFolder(path) then return true end
    _system().makeDir(path)
    return M.isUsableFolder(path)
end

-- A path as it is usually copied: on one line, without surrounding quotes.
function M.cleanPathText(text)
    local value = _trim((tostring(text or ""):gsub("[\r\n]+", "")))
    local inner = value:match('^"(.*)"$') or value:match("^'(.*)'$")
    return inner and _trim(inner) or value
end

-- ── Clipboard ────────────────────────────────────────────────────────────────
-- SWS when it is there, otherwise the system clipboard. Copy and cut need SWS.

function M.hasClipboard()
    return type(reaper.CF_GetClipboard) == "function"
        and type(reaper.CF_SetClipboard) == "function"
end

local ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"

local function _base64Decode(text)
    local out, bits, count = {}, 0, 0
    for c in text:gmatch("[A-Za-z0-9+/]") do
        bits = (bits * 64 + ALPHABET:find(c, 1, true) - 1) % 16777216
        count = count + 6
        if count >= 8 then
            count = count - 8
            out[#out + 1] = string.char(math.floor(bits / 2 ^ count) % 256)
        end
    end
    return table.concat(out)
end

local LINUX_CLIPBOARD_TOOLS = {
    { "wl-paste", " --no-newline" },
    { "xclip", " -selection clipboard -o" },
    { "xsel", " --clipboard --output" },
}
local clipboardCommands, clipboardBroken

local function _fileExists(path)
    local f = io.open(path, "rb")
    if f then f:close() return true end
    return false
end

local function _systemClipboardCommands()
    if clipboardCommands then return clipboardCommands end
    clipboardCommands = {}
    local os_name = reaper.GetOS and reaper.GetOS() or ""
    if os_name:match("OSX") or os_name:match("macOS") then
        if _fileExists("/usr/bin/pbpaste") then
            -- Without a UTF-8 locale pbpaste garbles names with accents.
            clipboardCommands[1] = "/usr/bin/env LC_CTYPE=UTF-8 /usr/bin/pbpaste"
        end
    else
        for _, tool in ipairs(LINUX_CLIPBOARD_TOOLS) do
            for _, dir in ipairs({ "/usr/bin/", "/usr/local/bin/", "/bin/" }) do
                if _fileExists(dir .. tool[1]) then
                    clipboardCommands[#clipboardCommands + 1] = dir .. tool[1] .. tool[2]
                    break
                end
            end
        end
    end
    return clipboardCommands
end

function M.canPaste()
    if M.hasClipboard() then return true end
    if clipboardBroken or type(reaper.ExecProcess) ~= "function" then return false end
    return _isWindows() or #_systemClipboardCommands() > 0
end

local _powershell -- defined with the folder picker below

local function _systemClip()
    if not M.canPaste() then return nil end
    if _isWindows() then
        local out = _powershell(table.concat({
            "try {",
            "  $t = [string](Get-Clipboard -Raw);",
            "  [Console]::Out.WriteLine('STEMWERK_CLIP=' + [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($t)))",
            "} catch { [Console]::Out.WriteLine('STEMWERK_FAILED') }",
        }, " "), 10000)
        if not out then clipboardBroken = true return nil end
        local encoded = out:match("STEMWERK_CLIP=([A-Za-z0-9+/=]*)")
        return encoded and _base64Decode(encoded) or nil
    end
    for _, command in ipairs(_systemClipboardCommands()) do
        local out = reaper.ExecProcess(command, 5000)
        if type(out) == "string" then
            local code, text = out:match("^(%-?%d+)\n(.*)$")
            if code == "0" then return text end
        end
    end
    return nil
end

local function _getClip()
    local value
    if M.hasClipboard() then
        value = reaper.CF_GetClipboard("")
        value = type(value) == "string" and value or ""
    else
        value = _systemClip()
    end
    return value and M.cleanPathText(value) or nil
end

local function _setClip(text)
    if M.hasClipboard() then
        reaper.CF_SetClipboard(tostring(text or ""))
        return true
    end
    return false
end

-- ── Folder picker (js_ReaScriptAPI, or PowerShell on Windows) ────────────────

local function _utf16Le(value)
    local out = {}
    local i = 1
    while i <= #value do
        local a = value:byte(i)
        local cp, count
        if a < 0x80 then
            cp, count = a, 1
        elseif a >= 0xC2 and a <= 0xDF then
            cp, count = a - 0xC0, 2
        elseif a >= 0xE0 and a <= 0xEF then
            cp, count = a - 0xE0, 3
        elseif a >= 0xF0 and a <= 0xF4 then
            cp, count = a - 0xF0, 4
        else
            return nil
        end
        if i + count - 1 > #value then return nil end
        for j = 2, count do
            local b = value:byte(i + j - 1)
            if not b or b < 0x80 or b > 0xBF then return nil end
            cp = cp * 0x40 + (b - 0x80)
        end
        if (count == 2 and cp < 0x80) or (count == 3 and cp < 0x800)
            or (count == 4 and cp < 0x10000) or cp > 0x10FFFF
            or (cp >= 0xD800 and cp <= 0xDFFF) then return nil end
        if cp <= 0xFFFF then
            out[#out + 1] = string.char(cp % 256, math.floor(cp / 256))
        else
            cp = cp - 0x10000
            local high = 0xD800 + math.floor(cp / 0x400)
            local low = 0xDC00 + (cp % 0x400)
            out[#out + 1] = string.char(high % 256, math.floor(high / 256), low % 256, math.floor(low / 256))
        end
        i = i + count
    end
    return table.concat(out)
end

local function _base64(value)
    local alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
    local out = {}
    for i = 1, #value, 3 do
        local a, b, c = value:byte(i, i + 2)
        local n = a * 65536 + (b or 0) * 256 + (c or 0)
        local i1 = math.floor(n / 262144) % 64
        local i2 = math.floor(n / 4096) % 64
        local i3 = math.floor(n / 64) % 64
        local i4 = n % 64
        out[#out + 1] = alphabet:sub(i1 + 1, i1 + 1) .. alphabet:sub(i2 + 1, i2 + 1)
            .. (b and alphabet:sub(i3 + 1, i3 + 1) or "=")
            .. (c and alphabet:sub(i4 + 1, i4 + 1) or "=")
    end
    return table.concat(out)
end

-- Runs a script and returns its output, or nil when it did not run. Callers
-- read only their own marked line: the output also carries error texts.
_powershell = function(script, timeout)
    local utf16 = _utf16Le("$ProgressPreference = 'SilentlyContinue'; $ErrorActionPreference = 'Stop';"
        .. " [Console]::OutputEncoding = [System.Text.Encoding]::UTF8; " .. script)
    if not utf16 then return nil end
    local out = reaper.ExecProcess("powershell -NoProfile -STA -EncodedCommand " .. _base64(utf16), timeout)
    if type(out) ~= "string" or out == "" then return nil end
    return out
end

local function _browseForFolderWindowsFallback(start)
    if start:find("%z") or start:find("[\r\n]") then return nil, "failed" end
    local escStart = start:gsub("'", "''")
    local out = _powershell(table.concat({
        "try {",
        "  [void][Reflection.Assembly]::LoadWithPartialName('System.Windows.Forms');",
        "  $dlg = New-Object System.Windows.Forms.FolderBrowserDialog;",
        "  $dlg.Description = 'Select folder';",
        "  $dlg.ShowNewFolderButton = $true;",
        "  if ('" .. escStart .. "' -ne '') { $dlg.SelectedPath = '" .. escStart .. "' };",
        "  if ($dlg.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {",
        "    [Console]::Out.WriteLine('STEMWERK_PICKED=' + $dlg.SelectedPath)",
        "  } else { [Console]::Out.WriteLine('STEMWERK_CANCELLED') }",
        "} catch { [Console]::Out.WriteLine('STEMWERK_FAILED') }",
    }, " "), 120000)
    for line in tostring(out or ""):gmatch("[^\r\n]+") do
        local picked = line:match("^STEMWERK_PICKED=(.+)$")
        if picked then return picked end
        if line == "STEMWERK_CANCELLED" then return nil, "cancelled" end
    end
    return nil, "failed"
end

function M.hasBrowse()
    if type(reaper.JS_Dialog_BrowseForFolder) == "function" then
        return true
    end
    if _isWindows() and type(reaper.ExecProcess) == "function" then
        return true
    end
    return false
end

-- Opens a native OS folder picker. Returns the chosen folder, or nil and
-- "cancelled" or "failed". Only an existing full path is ever returned.
function M.browseForFolder(initialPath)
    if not M.hasBrowse() then return nil, "failed" end
    local start = tostring(initialPath or "")
    if start:find("%c") then start = "" end
    if start == "" and type(reaper.GetProjectPath) == "function" then
        start = reaper.GetProjectPath("") or ""
    end

    local picked, why
    if type(reaper.JS_Dialog_BrowseForFolder) == "function" then
        local status, path = reaper.JS_Dialog_BrowseForFolder("Select folder", start)
        if status == 1 or status == true then picked = path
        elseif status == 0 or status == false then why = "cancelled" end
    else
        picked, why = _browseForFolderWindowsFallback(_trim(start))
    end
    if picked and M.isUsableFolder(picked) then return picked end
    return nil, why or "failed"
end

-- ── Input state ───────────────────────────────────────────────────────────────

-- Creates a new input state. Cursor starts at end of the initial value.
function M.newState(initialValue)
    local v = tostring(initialValue or "")
    return { value = v, cursor = #v, allSelected = false }
end

-- ── Key handling ──────────────────────────────────────────────────────────────

-- Processes one raw key code from gfx.getchar() into the input state.
-- Returns true when the state was modified (caller should redraw).
function M.handleKey(state, char)
    if not state or not char or char <= 0 then return false end
    local v      = state.value or ""
    local cursor = math.max(0, math.min(state.cursor or #v, #v))

    -- ── All-selected mode ──────────────────────────────────────────────────
    if state.allSelected then
        if char == 1 then                                        -- Ctrl+A: no-op
            return false
        elseif char == 3 then                                    -- Ctrl+C: copy
            _setClip(v); return false
        elseif char == 24 then                                   -- Ctrl+X: cut
            _setClip(v)
            state.value = ""; state.cursor = 0; state.allSelected = false
            return true
        elseif char == 22 then                                   -- Ctrl+V: paste replaces all
            local clip = _getClip()
            if clip ~= nil then
                state.value = clip; state.cursor = #clip; state.allSelected = false
                return true
            end
            return false
        elseif char == 8 or char == 127 or char == 6579564 then -- Backspace / Delete
            state.value = ""; state.cursor = 0; state.allSelected = false
            return true
        elseif char >= 32 and char <= 126 then                   -- Printable: replace all
            state.value = string.char(char); state.cursor = 1; state.allSelected = false
            return true
        end
        return false
    end

    -- ── Normal mode ────────────────────────────────────────────────────────
    if char == 1 then                                            -- Ctrl+A
        if #v > 0 then state.allSelected = true; return true end
        return false
    elseif char == 3 then                                        -- Ctrl+C: copy
        _setClip(v); return false
    elseif char == 24 then                                       -- Ctrl+X: cut whole value
        _setClip(v)
        state.value = ""; state.cursor = 0; return true
    elseif char == 22 then                                       -- Ctrl+V: paste at cursor
        local clip = _getClip()
        if clip ~= nil then
            state.value  = v:sub(1, cursor) .. clip .. v:sub(cursor + 1)
            state.cursor = cursor + #clip
            return true
        end
        return false
    elseif char == 8 then                                        -- Backspace
        if cursor > 0 then
            state.value  = v:sub(1, cursor - 1) .. v:sub(cursor + 1)
            state.cursor = cursor - 1
            return true
        end
        return false
    elseif char == 127 or char == 6579564 then                   -- Delete (forward)
        if cursor < #v then
            state.value = v:sub(1, cursor) .. v:sub(cursor + 2)
            return true
        end
        return false
    elseif char >= 32 and char <= 126 then                       -- Printable char
        state.value  = v:sub(1, cursor) .. string.char(char) .. v:sub(cursor + 1)
        state.cursor = cursor + 1
        return true
    end
    return false
end

-- ── Display helper ────────────────────────────────────────────────────────────

-- Compute the display string and cursor pixel offset for rendering.
--   state:      path input state table
--   availableW: pixel width available for text (not including any side padding)
--   measureFn:  function(str) -> pixel width (pass gfx.measurestr, font must be set)
-- Returns: displayStr, cursorPx (relative to text start), isAllSelected
function M.getDisplayInfo(state, availableW, measureFn)
    local v      = state.value or ""
    local cursor = math.max(0, math.min(state.cursor or #v, #v))

    if state.allSelected then
        local display = v
        while #display > 0 and measureFn(display) > availableW do
            display = display:sub(2)
        end
        if display ~= v then display = "..." .. display end
        return display, measureFn(display), true
    end

    local before  = v:sub(1, cursor)
    local after   = v:sub(cursor + 1)
    local beforeW = measureFn(before)

    if beforeW <= availableW then
        -- Cursor fits; trim right side if text overflows.
        local display = v
        while #display > cursor and measureFn(display) > availableW do
            display = display:sub(1, -2)
        end
        local suffix = (#display < #v) and "..." or ""
        return display .. suffix, beforeW, false
    else
        -- Cursor past right edge; scroll left until cursor is visible.
        local sb = before
        while #sb > 0 and measureFn("..." .. sb) > availableW do
            sb = sb:sub(2)
        end
        local prefix  = (#sb < #before) and "..." or ""
        local dbefore = prefix .. sb
        local dbW     = measureFn(dbefore)
        local dafter  = after
        while #dafter > 0 and measureFn(dbefore .. dafter) > availableW do
            dafter = dafter:sub(1, -2)
        end
        local dsuffix = (#dafter < #after) and "..." or ""
        return dbefore .. dafter .. dsuffix, dbW, false
    end
end

return M
