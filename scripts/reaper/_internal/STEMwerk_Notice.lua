-- STEMwerk_Notice.lua: one small window in STEMwerk style for a message or a question.
--
-- It carries the same controls as the other STEMwerk windows (theme, light/dark,
-- language, FX) and uses the same stored settings. A plain REAPER box is only used
-- when a window cannot be drawn.
--
--   local notice = dofile(internalDir .. "STEMwerk_Notice.lua")
--   local tr = notice.load(internalDir)          -- language and theme
--   notice.open({
--       content = function() return { title = , lines = {}, buttons = { {id=, label=, primary=} }, busy = } end,
--       choose = function(id, window) end,       -- id is nil when the window was closed
--       tick = function(window) end,             -- optional, once per frame
--   })

local M = {}

local EXT = "STEMwerk"
local WIDTH, HEIGHT = 540, 270
local KEY_TAB, KEY_ENTER, KEY_ESC, KEY_SPACE = 9, 13, 27, 32
local KEY_LEFT, KEY_RIGHT = 1818584692, 1919379572

local controls

local function stored(key)
    return tostring(reaper.GetExtState(EXT, key) or "")
end

local function save()
    if not reaper.SetExtState then return end
    reaper.SetExtState(EXT, "darkMode", SETTINGS.darkMode and "1" or "0", true)
    reaper.SetExtState(EXT, "themePreset", tostring(SETTINGS.themePreset or "reaper_native"), true)
    reaper.SetExtState(EXT, "language", tostring(SETTINGS.language or "en"), true)
    reaper.SetExtState(EXT, "visualFX", SETTINGS.visualFX and "1" or "0", true)
    reaper.SetExtState(EXT, "tooltips", SETTINGS.tooltips and "1" or "0", true)
end

-- The language chosen in Windows Setup; nil when there is none.
local function setupLanguage()
    local folder = os.getenv("LOCALAPPDATA") or ""
    local file = folder ~= "" and io.open(folder .. "\\STEMwerk\\state\\setup_language.txt", "rb")
    if not file then return nil end
    local code = (file:read("*a") or ""):lower():match("^%s*(%a%a)%s*$")
    file:close()
    if code == "nl" or code == "de" or code == "en" then return code end
end

-- Loads the shared language and theme modules with the stored settings.
function M.load(internalDir)
    SETTINGS = SETTINGS or { darkMode = true, themePreset = "reaper_native", language = "en",
        visualFX = true, tooltips = true }
    for key, name in pairs({ darkMode = "darkMode", visualFX = "visualFX", tooltips = "tooltips" }) do
        local value = stored(name)
        if value ~= "" then SETTINGS[key] = value == "1" end
    end
    local language = stored("language"):lower()
    if language == "" then
        language = setupLanguage() or ""
        -- Stored, so that STEMwerk itself opens in the same language.
        if language ~= "" and reaper.SetExtState then reaper.SetExtState(EXT, "language", language, true) end
    end
    if language == "nl" or language == "de" or language == "en" then SETTINGS.language = language end
    if stored("themePreset") ~= "" then SETTINGS.themePreset = stored("themePreset") end

    local i18n = dofile(internalDir .. "STEMwerk_I18N.lua")
    T = i18n.T
    saveSettings = save
    function setLanguage(code)
        SETTINGS.language = code
        i18n.setLanguage(code)
        LANG = i18n.LANG()
        save()
    end
    i18n.setLanguage(SETTINGS.language)
    LANG = i18n.LANG()
    M.internalDir = internalDir
    return T
end

local function loadTheme()
    if controls then return end
    GUI = GUI or { uiClickedThisFrame = false }
    STEM_BORDER_COLORS = STEM_BORDER_COLORS
        or { { 255, 100, 100 }, { 100, 200, 255 }, { 150, 100, 255 }, { 100, 255, 150 } }
    dofile(M.internalDir .. "STEMwerk_UI.lua")
    controls = dofile(M.internalDir .. "STEMwerk_UI_Controls.lua")
    SETTINGS.themePreset = normalizeThemePreset(SETTINGS.themePreset)
    updateTheme()
end

function M.canDraw()
    return gfx ~= nil and gfx.init ~= nil and gfx.getchar ~= nil and reaper.defer ~= nil
end

-- The plain REAPER box for hosts without a window: at most two choices.
function M.plain(content)
    local parts = {}
    if (content.title or "") ~= "" then parts[1] = content.title end
    for _, line in ipairs(content.lines or {}) do parts[#parts + 1] = line end
    local text = table.concat(parts, "\n\n")
    local buttons = content.buttons or {}
    local answer = reaper.ShowMessageBox(text, "STEMwerk", #buttons > 1 and 4 or 0)
    if #buttons < 2 then return buttons[1] and buttons[1].id end
    return buttons[answer == 7 and 2 or 1].id
end

local function wrap(text, width)
    local lines, line = {}, ""
    for word in tostring(text or ""):gmatch("%S+") do
        local candidate = line == "" and word or (line .. " " .. word)
        if line ~= "" and gfx.measurestr(candidate) > width then
            lines[#lines + 1] = line
            line = word
        else
            line = candidate
        end
    end
    if line ~= "" then lines[#lines + 1] = line end
    return lines
end

local function textOn(color)
    local light = 0.299 * color[1] + 0.587 * color[2] + 0.114 * color[3]
    if light > 0.6 then return 0.06, 0.06, 0.07 end
    return 1, 1, 1
end

local function presetLabel(id)
    local preset = THEME_PRESETS[id]
    local key = preset and preset.nameKey
    if key and LANG and LANG[key] then return LANG[key] end
    return (preset and preset.label) or (id == "reaper_native" and "REAPER Native") or id
end

local function chooseTheme()
    local presets = { "reaper_native", table.unpack(THEME_PRESET_ORDER) }
    local labels = {}
    for i, id in ipairs(presets) do
        labels[i] = (normalizeThemePreset(SETTINGS.themePreset) == id and "!" or "") .. presetLabel(id)
    end
    gfx.x, gfx.y = gfx.mouse_x, gfx.mouse_y
    local chosen = presets[gfx.showmenu(table.concat(labels, "|"))]
    if chosen then
        SETTINGS.themePreset = chosen
        updateTheme()
        save()
    end
end

function M.open(spec)
    if not M.canDraw() then return nil end
    loadTheme()

    local x, y = 200, 160
    if reaper.my_getViewport then
        local l, t, r, b = reaper.my_getViewport(0, 0, 0, 0, 0, 0, 0, 0, true)
        x, y = l + math.floor((r - l - WIDTH) / 2), t + math.floor((b - t - HEIGHT) / 3)
    end
    gfx.ext_retina = 1
    if gfx.init("STEMwerk", WIDTH, HEIGHT, 0, x, y) == 0 then return nil end
    local scale = math.max(1, tonumber(gfx.ext_retina) or 1)
    local system = tostring(reaper.GetOS and reaper.GetOS() or "")
    -- macOS scales the window itself; Windows and Linux report pixels.
    if scale > 1 and not (system:match("OSX") or system:match("macOS")) then
        gfx.quit()
        gfx.init("STEMwerk", math.floor(WIDTH * scale), math.floor(HEIGHT * scale), 0, x, y)
    end

    local function S(value) return math.floor(value * scale + 0.5) end
    local window = { closed = false }
    local focus, ids, mouseWas, rightWas = 1, "", true, true
    local controlState = { wasMouseDown = true, wasRightMouseDown = true }
    local started = reaper.time_precise and reaper.time_precise() or os.clock()

    local function now()
        return (reaper.time_precise and reaper.time_precise() or os.clock()) - started
    end

    function window.close()
        if window.closed then return end
        window.closed = true
        gfx.quit()
    end

    local function font(size, bold)
        gfx.setfont(1, "Arial", S(size), bold and string.byte("b") or 0)
    end

    local function ink(color, alpha)
        gfx.set(color[1], color[2], color[3], alpha or 1)
    end

    local function centred(text, top)
        gfx.x, gfx.y = math.floor((gfx.w - gfx.measurestr(text)) / 2), top
        gfx.drawstr(text)
    end

    local function background(utility)
        if utility or not (THEME.bgGradientTop and THEME.bgGradientBottom) then
            ink(THEME.bg)
            gfx.rect(0, 0, gfx.w, gfx.h, 1)
            return
        end
        local top, bottom = THEME.bgGradientTop, THEME.bgGradientBottom
        for row = 0, gfx.h - 1, 4 do
            local t = row / math.max(1, gfx.h - 1)
            gfx.set(top[1] + (bottom[1] - top[1]) * t, top[2] + (bottom[2] - top[2]) * t,
                top[3] + (bottom[3] - top[3]) * t, 1)
            gfx.rect(0, row, gfx.w, 4, 1)
        end
        for i = 1, 4 do
            local c = STEM_BORDER_COLORS[i]
            gfx.set(c[1] / 255, c[2] / 255, c[3] / 255, 0.9)
            gfx.rect((i - 1) * gfx.w / 4, 0, gfx.w / 4 + 1, S(3), 1)
        end
    end

    local function brand(top, utility)
        font(24, true)
        local letters = { "S", "T", "E", "M", "w", "e", "r", "k" }
        local total = gfx.measurestr("STEMwerk")
        local left = math.floor((gfx.w - total) / 2)
        for i, letter in ipairs(letters) do
            local offset = gfx.measurestr(("STEMwerk"):sub(1, i - 1))
            local lift = 0
            if SETTINGS.visualFX and not utility then lift = math.sin(now() * 2.6 + i * 0.5) * S(1.5) end
            local c = i <= 4 and STEM_BORDER_COLORS[i]
            if c and not utility then gfx.set(c[1] / 255, c[2] / 255, c[3] / 255, 1) else ink(THEME.text) end
            gfx.x, gfx.y = left + offset, top + lift
            gfx.drawstr(letter)
        end
    end

    local function themePill(mx, my, clicked, rightClicked)
        font(12)
        local label = T("theme_preset") .. ": " .. presetLabel(normalizeThemePreset(SETTINGS.themePreset))
        local px, py, pw, ph = S(10), S(10), gfx.measurestr(label) + S(18), S(22)
        local hover = mx >= px and mx <= px + pw and my >= py and my <= py + ph
        ink(THEME.border, hover and 1 or 0.6)
        gfx.rect(px, py, pw, ph, 0)
        ink(hover and THEME.text or THEME.textDim)
        gfx.x, gfx.y = px + S(9), py + math.floor((ph - gfx.texth) / 2)
        gfx.drawstr(label)
        if hover and clicked then
            chooseTheme()
        elseif hover and rightClicked then
            SETTINGS.darkMode = not SETTINGS.darkMode
            updateTheme()
            save()
        end
    end

    local function buttonRow(buttons, mx, my, clicked)
        font(14, true)
        local height, gap, widths, total = S(34), S(12), {}, 0
        for i, button in ipairs(buttons) do
            widths[i] = math.max(S(140), gfx.measurestr(button.label) + S(36))
            total = total + widths[i] + (i > 1 and gap or 0)
        end
        local left, top, pressed = math.floor((gfx.w - total) / 2), gfx.h - height - S(22), nil
        for i, button in ipairs(buttons) do
            local width = widths[i]
            local hover = mx >= left and mx <= left + width and my >= top and my <= top + height
            local fill = button.primary and (hover and THEME.buttonPrimaryHover or THEME.buttonPrimary)
                or (hover and THEME.buttonHover or THEME.button)
            ink(fill)
            gfx.rect(left, top, width, height, 1)
            if focus == i then
                ink(THEME.text, 0.95)
                gfx.rect(left - S(3), top - S(3), width + S(6), height + S(6), 0)
            end
            gfx.set(textOn(fill))
            gfx.x = left + math.floor((width - gfx.measurestr(button.label)) / 2)
            gfx.y = top + math.floor((height - gfx.texth) / 2)
            gfx.drawstr(button.label)
            if hover and clicked then pressed = button.id end
            left = left + width + gap
        end
        return pressed
    end

    local function tooltip()
        if not (GUI.tooltip and SETTINGS.tooltips ~= false) then return end
        font(12)
        local lines = wrap(GUI.tooltip, gfx.w - S(60))
        local width = 0
        for _, line in ipairs(lines) do width = math.max(width, gfx.measurestr(line)) end
        local height = #lines * (gfx.texth + S(2)) + S(10)
        local left = math.max(S(4), math.min(GUI.tooltipX or 0, gfx.w - width - S(20)))
        local top = math.max(S(4), math.min(GUI.tooltipY or 0, gfx.h - height - S(4)))
        ink(THEME.inputBg)
        gfx.rect(left, top, width + S(16), height, 1)
        ink(THEME.border)
        gfx.rect(left, top, width + S(16), height, 0)
        ink(THEME.text)
        for i, line in ipairs(lines) do
            gfx.x, gfx.y = left + S(8), top + S(5) + (i - 1) * (gfx.texth + S(2))
            gfx.drawstr(line)
        end
    end

    local function choose(id)
        if id == nil then window.close() end
        spec.choose(id, window)
    end

    local function frame()
        if window.closed then return end
        if spec.tick then spec.tick(window) end
        if window.closed then return end

        local char = gfx.getchar()
        if char < 0 or char == KEY_ESC then return choose(nil) end
        local content = spec.content()
        local buttons = content.buttons or {}
        -- A new set of buttons starts on its main one.
        local signature = ""
        for _, button in ipairs(buttons) do signature = signature .. button.id .. "," end
        if signature ~= ids then
            ids, focus = signature, 1
            for i, button in ipairs(buttons) do
                if button.primary then focus = i end
            end
        end

        local mx, my = gfx.mouse_x, gfx.mouse_y
        local down, rightDown = gfx.mouse_cap & 1 == 1, gfx.mouse_cap & 2 == 2
        local clicked, rightClicked = down and not mouseWas, rightDown and not rightWas
        mouseWas, rightWas = down, rightDown
        GUI.tooltip, GUI.uiClickedThisFrame = nil, false

        local utility = isThemeUtilityMode()
        background(utility)
        brand(S(40), utility)

        local width = gfx.w - S(60)
        local top = S(86)
        font(19, true)
        ink(THEME.text)
        for _, line in ipairs(wrap(content.title, width)) do
            centred(line, top)
            top = top + gfx.texth + S(2)
        end
        top = top + S(10)
        font(14)
        ink(THEME.textDim)
        for index, text in ipairs(content.lines or {}) do
            if content.busy and index == #(content.lines or {}) then
                text = text .. ("..."):sub(1, math.floor(now() * 2) % 4)
            end
            for _, line in ipairs(wrap(text, width)) do
                centred(line, top)
                top = top + gfx.texth + S(2)
            end
            top = top + S(6)
        end

        local pressed = buttonRow(buttons, mx, my, clicked)
        themePill(mx, my, clicked, rightClicked)
        controls.drawTopRightControls({
            profile = "help", S = S, w = gfx.w, mx = mx, my = my, mouseDown = down,
            rightMouseDown = rightDown, state = controlState, controlsOpacity = 1,
            themeSize = S(22), themeX = gfx.w - S(34), themeY = S(10), setLanguageFn = setLanguage,
        })
        tooltip()
        gfx.update()

        if #buttons > 0 then
            if char == KEY_TAB or char == KEY_RIGHT then
                local back = char == KEY_TAB and gfx.mouse_cap & 8 == 8
                focus = (focus - 1 + (back and -1 or 1)) % #buttons + 1
            elseif char == KEY_LEFT then
                focus = (focus - 2) % #buttons + 1
            elseif (char == KEY_ENTER or char == KEY_SPACE) and buttons[focus] then
                pressed = buttons[focus].id
            end
        end
        if pressed then choose(pressed) end
        if not window.closed then reaper.defer(frame) end
    end

    frame()
    return window
end

return M
