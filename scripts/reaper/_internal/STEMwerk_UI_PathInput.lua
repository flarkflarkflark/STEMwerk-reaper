-- STEMwerk_UI_PathInput.lua
-- Reusable path / text-input helpers: keyboard handling, clipboard, folder picker.
-- No rendering — rendering lives in the calling context (STEMwerk.lua).
-- Loaded once at startup; safe to use from any REAPER Lua context.

local M = {}

-- ── Clipboard (SWS extension) ─────────────────────────────────────────────────

function M.hasClipboard()
    return type(reaper.CF_GetClipboard) == "function"
        and type(reaper.CF_SetClipboard) == "function"
end

local function _getClip()
    if M.hasClipboard() then
        local v = reaper.CF_GetClipboard("")
        return type(v) == "string" and v or ""
    end
    return nil  -- unavailable
end

local function _setClip(text)
    if M.hasClipboard() then
        reaper.CF_SetClipboard(tostring(text or ""))
        return true
    end
    return false
end

-- ── Folder picker (js_ReaScriptAPI) ──────────────────────────────────────────

local function _isWindows()
    return reaper.GetOS and reaper.GetOS():match("Win") ~= nil
end

local function _trim(s)
    return (tostring(s or ""):gsub("^%s+", ""):gsub("%s+$", ""))
end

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

local function _browseForFolderWindowsFallback(initialPath)
    if not _isWindows() or type(reaper.ExecProcess) ~= "function" then
        return nil
    end

    local start = _trim(initialPath)
    if start:find("%z") or start:find("[\r\n]") then return nil end
    local escStart = start:gsub("'", "''")
    local ps = table.concat({
        "[void][Reflection.Assembly]::LoadWithPartialName('System.Windows.Forms');",
        "$dlg = New-Object System.Windows.Forms.FolderBrowserDialog;",
        "$dlg.Description = 'Select folder';",
        "$dlg.ShowNewFolderButton = $true;",
        "if ('" .. escStart .. "' -ne '') { $dlg.SelectedPath = '" .. escStart .. "' };",
        "if ($dlg.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {",
        "  [Console]::OutputEncoding = [System.Text.Encoding]::UTF8;",
        "  Write-Output $dlg.SelectedPath",
        "}"
    }, " ")
    local utf16 = _utf16Le(ps)
    if not utf16 then return nil end
    local cmd = "powershell -NoProfile -STA -EncodedCommand " .. _base64(utf16)
    local out = reaper.ExecProcess(cmd, 120000)
    if type(out) ~= "string" or out == "" then
        return nil
    end

    local picked = nil
    for line in out:gmatch("[^\r\n]+") do
        local t = _trim(line)
        if t ~= "" and not t:match("^%d+$") then
            picked = t
        end
    end
    if picked and picked ~= "" then
        return picked
    end
    return nil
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

-- Opens a native OS folder picker. Returns the selected folder path on success,
-- nil on cancel or when js_ReaScriptAPI is unavailable.
function M.browseForFolder(initialPath)
    if not M.hasBrowse() then return nil end
    local start = tostring(initialPath or "")
    if start == "" and type(reaper.GetProjectPath) == "function" then
        start = reaper.GetProjectPath("") or ""
    end

    if type(reaper.JS_Dialog_BrowseForFolder) == "function" then
        local ok, path = reaper.JS_Dialog_BrowseForFolder("Select folder", start)
        if ok and ok ~= 0 and type(path) == "string" and path ~= "" then
            return path
        end
    elseif _isWindows() then
        local picked = _browseForFolderWindowsFallback(start)
        if picked and picked ~= "" then
            return picked
        end
    end
    return nil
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
