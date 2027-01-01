-- Load the real Setup source as Windows, start the shared component screen and drive it.
-- Arguments: repo, runtime base, work folder, language, scenario, result fixture.
-- With fixture "-" the started command is really run (the real helper on a real runtime).
local root, base, work, language, scenario, fixture = table.unpack(arg)
local internal = root .. "/scripts/reaper/_internal/"
local sep = package.config:sub(1, 1)

local frame, key = nil, 0
local labels, draws, commands, opened = {}, {}, {}, {}
local color, font, bold = "#000000", 12, false
local alpha, closed = 1, false

local function escape(s)
    return (tostring(s):gsub("&", "&amp;"):gsub("<", "&lt;"):gsub(">", "&gt;"))
end

local function paint(attr)
    return string.format('%s="%s" %s-opacity="%.2f"', attr, color, attr, alpha)
end

gfx = {
    w = 880, h = 640, x = 0, y = 0, texth = 14, mouse_x = -10, mouse_y = -10, mouse_wheel = 0, mouse_cap = 0,
    init = function(_, w, h) if w and w > 0 then gfx.w, gfx.h = w, h end end,
    getchar = function() local k = key; key = 0; return k end,
    set = function(r, g, b, a)
        local function byte(v) return math.max(0, math.min(255, math.floor((v or 0) * 255 + 0.5))) end
        color, alpha = string.format("#%02x%02x%02x", byte(r), byte(g), byte(b)), a or 1
    end,
    setfont = function(_, _, n, flags)
        font, bold = math.max(8, math.floor((n or 12) + 0.5)), (tonumber(flags) or 0) ~= 0
        gfx.texth = math.floor(font * 1.18 + 0.5)
    end,
    measurestr = function(s) return math.floor((utf8.len(tostring(s)) or #s) * font * (bold and 0.58 or 0.52) + 0.5) end,
    rect = function(x, y, w, h, filled)
        draws[#draws + 1] = string.format('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" %s/>', x, y, w, h,
            filled == 0 and ('fill="none" ' .. paint("stroke")) or paint("fill"))
    end,
    line = function(x1, y1, x2, y2)
        draws[#draws + 1] = string.format('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" %s/>', x1, y1, x2, y2,
            paint("stroke"))
    end,
    circle = function(x, y, r, filled)
        draws[#draws + 1] = string.format('<circle cx="%.1f" cy="%.1f" r="%.1f" %s/>', x, y, r,
            filled == 0 and ('fill="none" ' .. paint("stroke")) or paint("fill"))
    end,
    drawstr = function(s)
        labels[#labels + 1] = { text = tostring(s), x = gfx.x, y = gfx.y }
        draws[#draws + 1] = string.format('<text x="%.1f" y="%.1f" font-family="Arial" font-size="%d"%s %s xml:space="preserve">%s</text>',
            gfx.x, gfx.y + font * 0.88, font, bold and ' font-weight="bold"' or "", paint("fill"), escape(s))
    end,
    update = function() end,
    quit = function() closed = true end,
}
setmetatable(gfx, { __index = function() return function() return 0 end end })

local function writeFile(path, content)
    local f = assert(io.open(path, "wb"))
    f:write(content)
    f:close()
end

local clock = 0
reaper = {
    GetOS = function() return "Win64" end,
    GetExtState = function() return "" end,
    SetExtState = function() end,
    HasExtState = function() return false end,
    DeleteExtState = function() end,
    -- The source tree is not the canonical install folder; Setup only informs about that.
    ShowMessageBox = function() return 0 end,
    ShowConsoleMsg = function() end,
    defer = function(fn) frame = fn end,
    time_precise = function() clock = clock + 0.1; return clock end,
    GetResourcePath = function() return work end,
    get_action_context = function() return false, root .. "/scripts/reaper/STEMwerk-SETUP.lua" end,
    RecursiveCreateDirectory = function(path) os.execute('if not exist "' .. path .. '" mkdir "' .. path .. '"') end,
    ExecProcess = function(command, timeout)
        commands[#commands + 1] = command
        if command:find("^explorer%.exe ") or command:find("^taskkill ") then
            opened[#opened + 1] = command
            return "0\n"
        end
        local prefix = command:match('"%-%-job%-prefix" "([^"]+)"') or command:match('%-%-job%-prefix "([^"]+)"')
        if not prefix then return nil end
        if fixture == "-" then
            -- cmd.exe drops one outer pair of quotes.
            os.execute('"' .. command .. '"')
        else
            local f = assert(io.open(fixture, "rb"))
            writeFile(prefix .. ".events", f:read("*a"))
            f:close()
            writeFile(prefix .. ".pid", "4242")
            writeFile(prefix .. ".errors", "")
            writeFile(prefix .. ".done", "0")
        end
        return nil
    end,
}

STEMWERK_SETUP_HEADLESS_TEST = true
assert(loadfile(internal .. "STEMwerk_Setup_Internal.lua"))()
SETTINGS.language = language
setLanguage(language)

local runtime = {
    base = base,
    venvDir = base .. sep .. ".venv",
    venvPython = base .. sep .. ".venv" .. sep .. "Scripts" .. sep .. "python.exe",
    runtimeState = base .. sep .. "state",
    runtimeLogs = base .. sep .. "logs",
}

local function step()
    labels, draws = {}, {}
    local fn = frame
    frame = nil
    if fn then fn() end
end

startModularComponentSetup(runtime, root .. "/scripts/reaper/audio_separator_process.py")
for _ = 1, 4 do if frame then step() end end

local function text()
    local out = {}
    for _, item in ipairs(labels) do out[#out + 1] = item.text end
    return table.concat(out, "\n")
end

local function click(needle)
    for i = #labels, 1, -1 do
        if labels[i].text == needle then
            gfx.mouse_x, gfx.mouse_y, gfx.mouse_cap = labels[i].x + 4, labels[i].y + 4, 1
            step()
            gfx.mouse_cap, gfx.mouse_x, gfx.mouse_y = 0, -10, -10
            step()
            return true
        end
    end
    return false
end

local svg = string.format('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d">\n', gfx.w, gfx.h)
    .. table.concat(draws, "\n") .. "\n</svg>\n"
writeFile(work .. sep .. "screen.svg", svg)

local function report(name, value)
    for line in (tostring(value) .. "\n"):gmatch("(.-)\n") do print(name .. "\t" .. line) end
end
report("SCREEN", text())
report("TITLE_INSTALL_BUTTON", tostring(text():find(T("components_installer_action"), 1, true) ~= nil))

if scenario == "enter" then
    key = 13
    step()
    report("CLOSED_BY_ENTER", tostring(closed or frame == nil))
elseif scenario == "open_installer" then
    assert(click(T("components_installer_action")), "installer button not clickable")
    report("AFTER", text())
elseif scenario == "toggle" then
    assert(click(T("components_vocals_hq")), "component row not clickable")
    report("AFTER", text())
end
for _, command in ipairs(commands) do report("COMMAND", command) end
