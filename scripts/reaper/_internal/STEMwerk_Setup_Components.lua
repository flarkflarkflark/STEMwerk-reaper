-- Component setup view built on STEMwerk's authoritative shared UI modules
-- (STEMwerk_UI, STEMwerk_UI_Draw, STEMwerk_UI_Controls, STEMwerk_UI_Backgrounds).
local M = {}

local DEFAULT_STEM_COLORS = {
    {255, 100, 100}, -- Vocals / Normal
    {100, 200, 255}, -- Drums / Drum Separation
    {150, 100, 255}, -- Bass / Vocals HQ
    {100, 255, 150}, -- Other / Vocal De-Reverb
}

local LOGO_LETTERS = {"S", "T", "E", "M", "w", "e", "r", "k"}

local function contains(list, value)
    for _, item in ipairs(list or {}) do
        if item == value then return true end
    end
    return false
end

local function formatSize(bytes, tr)
    if type(bytes) ~= "number" then return tr("components_unknown") end
    if bytes >= 1073741824 * 2 then
        return string.format("%.1f GiB", bytes / 1073741824)
    end
    return string.format("%.1f MiB", bytes / 1048576)
end

local function scriptDir()
    local info = debug and debug.getinfo and debug.getinfo(1, "S")
    local src = info and info.source or ""
    return src:match("@?(.*[/\\])") or ""
end

local function mixColor(a, b, t)
    return {
        a[1] + (b[1] - a[1]) * t,
        a[2] + (b[2] - a[2]) * t,
        a[3] + (b[3] - a[3]) * t,
    }
end

local function ensureSharedGlobals()
    if type(STEM_BORDER_COLORS) ~= "table" then
        STEM_BORDER_COLORS = {
            {255, 100, 100},
            {100, 200, 255},
            {150, 100, 255},
            {100, 255, 150},
        }
    end
    if type(GUI) ~= "table" then
        GUI = { uiClickedThisFrame = false, wasMouseDown = false }
    end
    if type(_G.isThemeLightMode) ~= "function" then
        _G.isThemeLightMode = function()
            local mode = ACTIVE_THEME and ACTIVE_THEME.meta and ACTIVE_THEME.meta.mode
            if mode == "light" then return true end
            if mode == "dark" then return false end
            return not (SETTINGS and SETTINGS.darkMode)
        end
    end
end

local function buildSurfacePrimitives(S)
    local function getActiveColors()
        return (ACTIVE_THEME and ACTIVE_THEME.colors) or {}
    end
    local function getActiveStyle()
        return (ACTIVE_THEME and ACTIVE_THEME.style) or {}
    end
    local function getStyleNum(key, fallback)
        local v = getActiveStyle()[key]
        return type(v) == "number" and v or fallback
    end
    local function getThemeRadius(scaleFn, fallback, maxRadius)
        local r = getStyleNum("cornerRadius", fallback or 0) or 0
        if scaleFn then r = scaleFn(r) end
        r = math.max(0, math.floor(r + 0.5))
        if maxRadius then r = math.min(r, maxRadius) end
        return r
    end
    local function getThemeBorderWeight(scaleFn, fallback)
        local w = getStyleNum("borderWeight", fallback or 1) or 1
        if scaleFn then w = scaleFn(w) end
        return math.max(1, math.floor(w + 0.5))
    end
    local function getThemeGlossStrength(fallback)
        local v = getStyleNum("glossStrength", fallback or 1) or 1
        return math.max(0, math.min(1.5, v))
    end
    local function getTooltipPalette()
        local c = getActiveColors()
        if SETTINGS and SETTINGS.darkMode then
            return c.tooltipBg or {0.14, 0.14, 0.17},
                   c.tooltipBorder or {0.55, 0.55, 0.60},
                   c.tooltipText or {0.96, 0.96, 0.98}, 0.985
        end
        return c.tooltipBg or {0.95, 0.95, 0.97},
               c.tooltipBorder or {0.42, 0.42, 0.46},
               c.tooltipText or {0.10, 0.10, 0.12}, 0.995
    end
    local function getLightElevationProfile(role)
        if not isThemeLightMode() then return nil end
        local profiles = {
            tooltip = { shadow = 1.95, rim = 0.23, highlight = 0.16, bevel = 0.14 },
            card = { shadow = 1.55, rim = 0.18, highlight = 0.11, bevel = 0.11 },
            button = { shadow = 1.34, rim = 0.16, highlight = 0.10, bevel = 0.13 },
            ["default"] = { shadow = 1.08, rim = 0.07, highlight = 0.04, bevel = 0.06 },
        }
        local src = profiles[tostring(role or "")] or profiles["default"]
        local p = { shadow = src.shadow, rim = src.rim, highlight = src.highlight, bevel = src.bevel }
        local presetId = ACTIVE_THEME and ACTIVE_THEME.meta and ACTIVE_THEME.meta.presetId or "classic"
        if presetId == "mono" then
            p.shadow, p.rim, p.highlight, p.bevel = p.shadow * 0.78, p.rim * 0.72, p.highlight * 0.70, p.bevel * 0.75
        end
        return p
    end
    local function getShadowColor()
        local c = getActiveColors()
        local accent = c.accent or (THEME and THEME.accent) or {0.35, 0.65, 0.95}
        local muted = c.iconMuted or c.textMuted or (THEME and THEME.textHint) or {0.45, 0.45, 0.50}
        if isThemeLightMode() then
            return mixColor({0.22, 0.20, 0.18}, accent, 0.12)
        end
        return mixColor({0.00, 0.00, 0.00}, mixColor(muted, accent, 0.25), 0.75)
    end
    local function drawRoundedFill(x, y, w, h, radius)
        w, h = math.floor(w or 0), math.floor(h or 0)
        if w <= 0 or h <= 0 then return end
        radius = math.max(0, math.min(radius or 0, math.floor(math.min(w, h) / 2)))
        if radius <= 0 or type(gfx.line) ~= "function" then
            gfx.rect(x, y, w, h, 1)
            return
        end
        for i = 0, h - 1 do
            local inset = 0
            if i < radius then
                inset = radius - math.sqrt(math.max(0, radius * radius - (radius - i) * (radius - i)))
            elseif i > h - 1 - radius then
                local di = i - (h - 1 - radius)
                inset = radius - math.sqrt(math.max(0, radius * radius - di * di))
            end
            gfx.line(x + inset, y + i, x + w - inset, y + i)
        end
    end
    local function drawThemeShadow(x, y, w, h, radius, alphaMult, role)
        if type(isThemeUtilityMode) == "function" and isThemeUtilityMode() then return end
        local shadowStrength = getStyleNum("shadowStrength", 0) or 0
        if shadowStrength <= 0.001 or w <= 0 or h <= 0 then return end
        local profile = getLightElevationProfile(role)
        local roleMult = (profile and profile.shadow) or 1
        local sc = getShadowColor()
        local passes = math.max(1, math.min(4, math.floor(1 + shadowStrength * 18)))
        local offset = math.max(1, math.floor(1 + shadowStrength * 10))
        local baseAlpha = math.max(0.015, shadowStrength * 0.22) * (alphaMult or 1) * roleMult
        for i = passes, 1, -1 do
            gfx.set(sc[1], sc[2], sc[3], baseAlpha * (i / passes) * 0.7)
            drawRoundedFill(x + offset, y + offset + math.floor(i / 2), w, h, radius)
        end
    end
    local function drawLightSurfaceFinish(ix, iy, iw, ih, ir, role, alphaMult)
        if type(isThemeUtilityMode) == "function" and isThemeUtilityMode() then return end
        local profile = getLightElevationProfile(role)
        if not profile or iw <= 2 or ih <= 2 then return end
        local a = alphaMult or 1
        gfx.set(1, 1, 1, math.min(0.22, profile.rim) * a)
        drawRoundedFill(ix, iy, iw, 1, math.min(ir, 1))
        local topLines = math.max(1, math.min(3, math.floor(ih * 0.14)))
        for i = 1, topLines do
            local t = 1 - ((i - 1) / math.max(1, topLines - 1))
            gfx.set(1, 1, 1, math.min(0.18, profile.highlight * t) * a)
            drawRoundedFill(ix, iy + i, iw, 1, math.max(0, math.min(ir, i + 1)))
        end
        local bevelLines = math.max(1, math.min(3, math.floor(ih * 0.16)))
        for i = 0, bevelLines - 1 do
            local t = i / math.max(1, bevelLines - 1)
            gfx.set(0, 0, 0, math.min(0.14, profile.bevel * (0.55 + 0.45 * t)) * a)
            drawRoundedFill(ix, iy + ih - 1 - i, iw, 1, math.max(0, math.min(ir, ih - 1 - i)))
        end
    end
    local function drawThemeSurfaceBox(x, y, w, h, fillColor, borderColor, fillAlpha, borderAlpha, radius, borderWeight, shadowAlpha, shadowRole)
        if w <= 0 or h <= 0 then return end
        radius = math.max(0, math.min(radius or 0, math.floor(math.min(w, h) / 2)))
        borderWeight = math.max(1, math.floor(borderWeight or 1))
        drawThemeShadow(x, y, w, h, radius, shadowAlpha or 1, shadowRole)
        gfx.set(borderColor[1], borderColor[2], borderColor[3], borderAlpha or 1)
        drawRoundedFill(x, y, w, h, radius)
        local ix, iy, iw, ih = x + borderWeight, y + borderWeight, w - borderWeight * 2, h - borderWeight * 2
        if iw > 0 and ih > 0 then
            gfx.set(fillColor[1], fillColor[2], fillColor[3], fillAlpha or 1)
            local ir = math.max(0, radius - borderWeight)
            drawRoundedFill(ix, iy, iw, ih, ir)
            drawLightSurfaceFinish(ix, iy, iw, ih, ir, shadowRole, fillAlpha or 1)
        end
    end
    local function drawGlossyRect(x, y, w, h, baseR, baseG, baseB, baseA)
        baseA = baseA or 1
        local borderWeight = getThemeBorderWeight(nil, 1)
        local radius = getThemeRadius(nil, 0, math.floor(math.min(w, h) / 2))
        local gloss = getThemeGlossStrength(1)
        local borderCol = (THEME and THEME.border) or {0.5, 0.5, 0.5}
        drawThemeShadow(x, y, w, h, radius, 0.7, "button")
        gfx.set(borderCol[1], borderCol[2], borderCol[3], baseA)
        drawRoundedFill(x, y, w, h, radius)
        local ix, iy, iw, ih = x + borderWeight, y + borderWeight, w - borderWeight * 2, h - borderWeight * 2
        local ir = math.max(0, radius - borderWeight)
        if iw <= 0 or ih <= 0 then return end
        gfx.set(baseR, baseG, baseB, baseA)
        drawRoundedFill(ix, iy, iw, ih, ir)
        local utility = type(isThemeUtilityMode) == "function" and isThemeUtilityMode()
        if not utility then
            local hiR, hiG, hiB = math.min(1, baseR + 0.3), math.min(1, baseG + 0.3), math.min(1, baseB + 0.3)
            local highlightH = math.max(1, math.floor(ih * 0.42))
            for i = 0, highlightH - 1 do
                local t = 1 - (i / math.max(1, highlightH - 1))
                gfx.set(hiR, hiG, hiB, 0.25 * t * baseA * gloss)
                drawRoundedFill(ix, iy + i, iw, 1, math.max(0, math.min(ir, i)))
            end
            local shR, shG, shB = baseR * 0.6, baseG * 0.6, baseB * 0.6
            local shadowH = math.max(1, math.floor(ih * 0.35))
            for i = 0, shadowH - 1 do
                local t = i / math.max(1, shadowH - 1)
                gfx.set(shR, shG, shB, 0.18 * t * baseA * gloss)
                drawRoundedFill(ix, iy + (ih - 1 - i), iw, 1, math.max(0, math.min(ir, ih - 1 - i)))
            end
        end
    end
    local function drawGlossyPill(x, y, w, h, baseR, baseG, baseB, baseA)
        baseA = baseA or 1
        local borderWeight = getThemeBorderWeight(nil, 1)
        local radius = getThemeRadius(nil, h / 2, math.floor(h / 2))
        local gloss = getThemeGlossStrength(1)
        local borderCol = (THEME and THEME.border) or {0.5, 0.5, 0.5}
        drawThemeShadow(x, y, w, h, radius, 0.9, "button")
        gfx.set(borderCol[1], borderCol[2], borderCol[3], baseA)
        drawRoundedFill(x, y, w, h, radius)
        local ix, iy, iw, ih = x + borderWeight, y + borderWeight, w - borderWeight * 2, h - borderWeight * 2
        local ir = math.max(0, radius - borderWeight)
        if iw <= 0 or ih <= 0 then return true end
        gfx.set(baseR, baseG, baseB, baseA)
        drawRoundedFill(ix, iy, iw, ih, ir)
        local utility = type(isThemeUtilityMode) == "function" and isThemeUtilityMode()
        if not utility then
            local hiR, hiG, hiB = math.min(1, baseR + 0.3), math.min(1, baseG + 0.3), math.min(1, baseB + 0.3)
            local highlightH = math.max(1, math.floor(ih * 0.42))
            for i = 0, highlightH - 1 do
                local t = 1 - (i / math.max(1, highlightH - 1))
                gfx.set(hiR, hiG, hiB, 0.25 * t * baseA * gloss)
                drawRoundedFill(ix, iy + i, iw, 1, math.max(0, math.min(ir, i)))
            end
            local shR, shG, shB = baseR * 0.6, baseG * 0.6, baseB * 0.6
            local shadowH = math.max(1, math.floor(ih * 0.35))
            for i = 0, shadowH - 1 do
                local t = i / math.max(1, shadowH - 1)
                gfx.set(shR, shG, shB, 0.18 * t * baseA * gloss)
                drawRoundedFill(ix, iy + (ih - 1 - i), iw, 1, math.max(0, math.min(ir, ih - 1 - i)))
            end
        end
        return true
    end

    return {
        S = S,
        getTooltipPalette = getTooltipPalette,
        getThemeRadius = getThemeRadius,
        getThemeBorderWeight = getThemeBorderWeight,
        drawRoundedFill = drawRoundedFill,
        drawThemeSurfaceBox = drawThemeSurfaceBox,
        drawGlossyPill = drawGlossyPill,
        drawGlossyRect = drawGlossyRect,
    }
end

-- Stage K-R3.01: display labels go through the one shared hardware display-name
-- formatter. Guarded so this module also works when it is exercised on its own.
local function hardwareDisplayLabel(name)
    if type(DEVICE_RUNTIME) == "table" and type(DEVICE_RUNTIME.formatHardwareDisplayName) == "function" then
        return DEVICE_RUNTIME.formatHardwareDisplayName(name)
    end
    return tostring(name or "")
end

local function deviceDisplayName(device)
    if device.vendor == "apple" then
        return tostring(device.name or "Apple Silicon MPS")
    end
    if device.label and device.label ~= "" then
        return hardwareDisplayLabel(tostring(device.label))
    end
    local id = tostring(device.device or ""):lower()
    if id == "0x7550" then
        local simd = tonumber(device.simd_count)
        if simd == 112 then return "RX 9070" end
        if simd == 128 then return "RX 9070 XT" end
        if simd == 96 then return "RX 9070 GRE" end
        if device.family and device.family ~= "" then
            return hardwareDisplayLabel("AMD " .. tostring(device.family))
        end
        return hardwareDisplayLabel("AMD 0x7550")
    end
    if id == "0x15bf" then return hardwareDisplayLabel("Radeon 780M") end
    return hardwareDisplayLabel("AMD " .. tostring(device.device or ""))
end

-- The card that Setup's ROCm runtime uses: the qualified RX 9070, or another AMD card with a working runtime.
local function usesRocm(device)
    return device.rocm_supported == true or (device.rocm_qualified == true and not device.gfx_override)
end

local function deviceTooltip(device, tr)
    if device.vendor == "apple" then
        return tostring(device.name or "Apple Silicon MPS") .. " (Metal / MPS)"
    end
    if device.backend == "cuda" then
        return tr("components_backend_cuda_device_tooltip"):format(tostring(device.name or device.label), tostring(device.compute_capability or "?"))
    end
    local lines = {}
    local title = device.marketing_name and tostring(device.marketing_name) or deviceDisplayName(device)
    if device.family and device.family ~= "" and not title:find(tostring(device.family), 1, true) then
        title = title .. " (" .. tostring(device.family) .. ")"
    end
    lines[#lines + 1] = title
    local pciLine = "PCI " .. tostring(device.pci or "?")
    if device.pci_id and device.pci_id ~= "" then
        pciLine = pciLine .. " · ID " .. tostring(device.pci_id)
    elseif device.device then
        pciLine = pciLine .. " · ID " .. tostring(device.device)
    end
    if device.subsystem and device.subsystem ~= "" then
        pciLine = pciLine .. " · Subsys " .. tostring(device.subsystem)
    end
    if device.arch and device.arch ~= "" then
        pciLine = pciLine .. " · " .. tostring(device.arch)
    end
    lines[#lines + 1] = pciLine
    if device.rocm_supported == true and device.rocm_qualified ~= true then
        lines[#lines + 1] = tr("components_rocm_supported_note")
    elseif device.gfx_override then
        lines[#lines + 1] = tr("components_gfx_override_note")
    elseif device.rocm_qualified == true then
        lines[#lines + 1] = tr("components_rocm_qualified_note")
    elseif tostring(device.device or ""):lower() == "0x15bf" then
        lines[#lines + 1] = tr("components_igpu_note")
    end
    return table.concat(lines, "\n")
end

function M.open(ctx)
    ensureSharedGlobals()
    local tr = ctx.text
    _G.T = _G.T or tr

    local baseDir = ctx.internalDir or scriptDir()
    local paths = dofile(baseDir .. "STEMwerk_Path_Helper.lua")
    local function setupTitle()
        return paths.versionedTitle("STEMwerk " .. tr("components_title"), ctx.version)
    end
    local model = dofile(baseDir .. "STEMwerk_Setup_Model.lua")
    local uiDraw = dofile(baseDir .. "STEMwerk_UI_Draw.lua")
    local uiControls = ctx.uiControls or dofile(baseDir .. "STEMwerk_UI_Controls.lua")
    local okBg, uiBackgrounds = pcall(dofile, baseDir .. "STEMwerk_UI_Backgrounds.lua")

    -- Geometry uses its own proportional scale. ctx.size is the user's FONT scale
    -- helper (it also clamps to a 10px minimum, which is wrong for spacing), so only
    -- its ratio is used here and spacing/fonts follow the live window scale.
    local userScale = 1.0
    if ctx.size then
        local probe = tonumber(ctx.size(100))
        if probe and probe > 0 then userScale = probe / 100 end
    end
    local uiScale = 1.0
    local function S(v)
        return math.max(1, math.floor(v * uiScale + 0.5))
    end
    local surf = buildSurfacePrimitives(S)
    uiDraw.configure(surf)
    local FONT = model.FONT

    local ids, selected = {}, {}
    for _, entry in ipairs(ctx.registry.components) do
        if ctx.allowed(entry) then
            ids[#ids + 1] = entry.id
            selected[entry.id] = entry.required and true or false
        end
    end

    local view, job, activeProgress, lastOutcome, confirmState
    local reportedWheelUses = 0
    local planCurrent = false
    local viewFromLastSession = false
    local applyOperation
    local sessionProvisionedOk = false
    local failedReadiness = {}
    local source = ctx.initialSource
    -- Windows: REAPER only reads the installation; the external installer changes it.
    local external = not ctx.canApply and ctx.openInstaller ~= nil
    local inspects = ctx.canApply or external
    local platformNote = ctx.platformNote or "components_platform_note"
    local details = ids[1] or "normal_stems"
    local viewMode = "plan" -- plan | component | diagnostics
    local backendMode = inspects and "auto" or "cpu"
    -- nil keeps the saved DrumSep runtime choice; "cpu" or "cuda" is an explicit choice in this session.
    local drumRuntime = nil
    local lastClosePrimary = false
    local focus, scroll, pageScroll = 1, 0, 0
    local panelMax, pageMax = 0, 0
    local panelScrollState = { dragging = false, dragOffset = 0 }
    local pageScrollState = { dragging = false, dragOffset = 0 }
    local scrollbarActive = false
    local stickLog, logSeen, lastProgressKey = true, 0, nil
    local buttons = {}
    local currentClip = nil
    local wasDown, wasRightDown = false, false
    local lastWheel = gfx.mouse_wheel or 0
    local topControlsState = { wasMouseDown = false, wasRightMouseDown = false, controlsOpacity = 1.0 }
    local openedAt = (os and os.clock and os.clock()) or 0
    local closed = false
    local activity = model.newLog(400)
    local windowTitle = nil
    local minW, minH = model.minimumClient(#ids)

    local function textHeight(fallbackFont)
        local th = tonumber(gfx.texth)
        if th and th > 0 then return th end
        return math.floor((fallbackFont or 12) * 1.25 + 0.5)
    end

    local function setFont(size, bold, family)
        local flags = bold and string.byte("b") or 0
        gfx.setfont(1, family or "Arial", size, flags)
    end

    local function measure(s)
        return (gfx.measurestr(s))
    end

    -- Readable text colour for an arbitrary background (WCAG relative luminance).
    local function luminance(r, g, b)
        local function lin(c) return c <= 0.03928 and c / 12.92 or ((c + 0.055) / 1.055) ^ 2.4 end
        return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)
    end
    local function textOn(r, g, b)
        local l = luminance(r, g, b)
        local whiteContrast = 1.05 / (l + 0.05)
        local blackContrast = (l + 0.05) / 0.0575
        if whiteContrast >= blackContrast then return {1, 1, 1}, true end
        return {0.04, 0.05, 0.06}, false
    end

    local function tone(name)
        local light = isThemeLightMode()
        local dark = {
            ok = {0.32, 0.84, 0.50}, caution = {0.96, 0.74, 0.26}, bad = {1.00, 0.45, 0.45},
            neutral = {0.58, 0.72, 0.92}, muted = {0.62, 0.64, 0.68},
        }
        local lightPal = {
            ok = {0.06, 0.48, 0.20}, caution = {0.62, 0.38, 0.00}, bad = {0.74, 0.08, 0.08},
            neutral = {0.16, 0.34, 0.62}, muted = {0.38, 0.40, 0.44},
        }
        return (light and lightPal or dark)[name] or (light and lightPal.muted or dark.muted)
    end

    local function requested()
        local result = {}
        for _, id in ipairs(ids) do
            if selected[id] then result[#result + 1] = id end
        end
        return table.concat(result, ",")
    end

    local function supportedBackends()
        if not inspects then return {"cpu"} end
        if view and type(view.supported_backends) == "table" and #view.supported_backends > 0 then
            return view.supported_backends
        end
        local hasQualifiedRocm = false
        for _, dev in ipairs(view and view.hardware or {}) do
            if usesRocm(dev) then
                hasQualifiedRocm = true
                break
            end
        end
        if hasQualifiedRocm then
            return {"auto", "cpu", "rocm"}
        end
        return {"auto", "cpu"}
    end

    local function recommendedBackend()
        if view and view.recommended_backend then
            return view.recommended_backend
        end
        local list = supportedBackends()
        if contains(list, "rocm") then return "rocm" end
        if contains(list, "mps") then return "mps" end
        return "cpu"
    end

    local function effectiveBackend()
        if backendMode == "auto" then
            return recommendedBackend()
        end
        return backendMode
    end

    local function qualifiedGpuLabel()
        for _, dev in ipairs(view and view.hardware or {}) do
            if usesRocm(dev) then
                return deviceDisplayName(dev)
            end
        end
        return nil
    end

    local function backendDisplayName(code)
        if code == "auto" then return tr("components_runtime_auto") end
        if code == "rocm" then return tr("components_runtime_rocm") end
        if code == "directml" then return tr("components_runtime_directml") end
        if code == "cuda" then return tr("components_backend_cuda_label") end
        if code == "mps" then return tr("components_runtime_mps") or "Apple MPS" end
        return tr("components_runtime_cpu")
    end

    local function componentName(id)
        return tr("components_" .. id)
    end

    local function sizeOrUnknown(bytes)
        if type(bytes) ~= "number" then return tr("components_plan_unknown") end
        return formatSize(bytes, tr)
    end

    -- True when the only runtime work in the plan is a repair that runs solely
    -- after a failed check, so its size is not something to expect.
    local function runtimeOnlyIfNeeded()
        local runtime = view and view.operations and view.operations.runtime
        if type(runtime) ~= "table" or next(runtime) == nil then return false end
        for id in pairs(runtime) do
            if not contains(view.check_first, id) then return false end
        end
        return true
    end

    local function planRowValue(row)
        if not row.known and tostring(row.id):find("runtime", 1, true) and runtimeOnlyIfNeeded() then
            return tr("components_plan_if_repair"), true
        end
        return sizeOrUnknown(row.value), row.known
    end

    -- Planned per-component actions for the CURRENT selection (presentation of the
    -- existing plan; selection and installation state stay separate).
    local function plannedAction(id, verdict)
        local operations = planCurrent and view and view.operations
        local runtime = operations and operations.runtime and operations.runtime[id]
        if operations and contains(operations.remove_components, id) then
            return { id = id, action = "remove", class = verdict.class }
        elseif selected[id] and runtime and contains(view.check_first, id) then
            return { id = id, action = "verify", class = verdict.class, runtime = runtime, checkFirst = true }
        elseif selected[id] and runtime then
            return { id = id, action = runtime.action, class = verdict.class, runtime = runtime }
        elseif verdict.action then
            return { id = id, action = verdict.action, class = verdict.class }
        end
    end

    local function plannedActions()
        local list = {}
        for _, id in ipairs(ids) do
            local verdict = model.componentVerdict(view, id, selected[id] and true or false, effectiveBackend())
            local item = plannedAction(id, verdict)
            if item then list[#list + 1] = item end
        end
        return list
    end

    -- A heading reused in mid-sentence is lower-cased, except in German, where
    -- these are nouns and keep their capital.
    local function inSentence(label)
        if tostring(SETTINGS and SETTINGS.language or ""):sub(1, 2) == "de" then return label end
        return label:lower()
    end

    local function plannedActionLabel(item, compact)
        if item.checkFirst then
            return tr(compact and "components_act_verify" or "components_act_check_first")
        end
        if item.runtime then
            local label = tr("components_act_runtime_" .. item.action)
            if compact then return label end
            return label .. " · " .. backendDisplayName(item.runtime.backend)
        end
        return tr(model.ACTION_KEY[item.action])
    end

    local function hasChanges(actions)
        for _, item in ipairs(actions) do
            if item.action ~= "keep" and item.action ~= "unsupported" then return true end
        end
        return false
    end

    -- Stage text for status lines and the Activity log (no byte counters, no
    -- synthetic percentages). The helper's own stage names stay visible; the
    -- coarser phase name is shown on the Current bar.
    local STAGE_KEY = {
        hardware_detect = "components_stage_hardware_detect", runtime_check = "components_stage_runtime_check",
        model_check = "components_stage_model_check", model_import = "components_stage_model_import",
        model_download = "components_stage_model_download", runtime_install = "components_stage_runtime_install",
        verify = "components_stage_verify", resolve = "components_phase_resolving",
        finalize = "components_phase_finalizing",
    }
    local function phaseText(prog)
        local st = model.progressState(prog)
        local stage = prog and prog.stage or "hardware_detect"
        local text = tr(STAGE_KEY[stage] or "components_stage_runtime_check")
        if stage == "runtime_install" then
            local stageBackend = (prog and prog.backend)
                or (st.component and model.componentBackend(view, st.component, effectiveBackend()))
                or effectiveBackend()
            text = text .. " (" .. backendDisplayName(stageBackend) .. ")"
        end
        if st.component then text = text .. " · " .. componentName(st.component) end
        if prog and prog.stepLabel and prog.stepLabel ~= "" then
            text = text .. " · " .. tostring(prog.stepLabel)
        end
        return text, st
    end

    local function counterText(st)
        if not st or not st.counter then return tr("components_progress_unknown") end
        if st.counter.kind == "steps" then
            return string.format(tr("components_step_counter"), st.counter.current, st.counter.total)
        end
        return formatSize(st.counter.current, tr) .. " / " .. formatSize(st.counter.total, tr)
    end

    local function logDetail(detail)
        if type(detail) ~= "string" or detail == "" then return end
        for rawLine in (detail .. "\n"):gmatch("(.-)\n") do
            local line = rawLine:gsub("%s+$", "")
            model.logPush(activity, "detail", line)
        end
    end

    local function outcomeText(outcome)
        local note = outcome.note and (" " .. tr(outcome.note)) or ""
        if outcome.errors then
            local failed = {}
            for _, id in ipairs(ids) do
                if outcome.errors[id] then
                    local msg = componentName(id) .. ": " .. ctx.reason(outcome.errors[id])
                    local detail = outcome.details and outcome.details[id]
                    if type(detail) == "string" and detail ~= "" then
                        msg = msg .. " [" .. detail .. "]"
                    end
                    failed[#failed + 1] = msg
                end
            end
            if #failed > 0 then
                return tr(outcome.key) .. " " .. tr("components_outcome_failed_components")
                    .. " — " .. table.concat(failed, " · ") .. note
            end
        end
        local label = outcome.key and tr(outcome.key) or ctx.reason(outcome.reason)
        if outcome.key and outcome.reason then label = label .. " " .. ctx.reason(outcome.reason) end
        if outcome.source then label = label .. " (" .. outcome.source .. ")" end
        return label .. note
    end

    local function refreshedApplyIsVerified(result, operation)
        local plan, state = result.plan, result.state
        if operation.verifyOnly then
            local receipt = state and (state.component_verification or {}).drum_separation
            return result.effective_backend == operation.backend
                and receipt and receipt.status == "ok" and receipt.backend == model.componentBackend(result, "drum_separation", operation.backend)
                and model.componentVerdict(result, "drum_separation", true, operation.backend).class == "ready"
        end
        if not plan or not state or result.effective_backend ~= operation.backend
            or state.backend ~= operation.backend or state.backend_mode ~= operation.mode
            or plan.download_bytes ~= 0 or plan.local_bytes ~= 0 or plan.model_bytes ~= 0
            or result.removable_count ~= 0
            or not result.storage_estimate or result.storage_estimate.runtime_needed ~= false then
            return false
        end
        if #(state.selected or {}) ~= #operation.components or #(plan.components or {}) ~= #operation.components then
            return false
        end
        for _, id in ipairs(operation.components) do
            local receipt = (state.component_verification or {})[id]
            if not contains(state.selected, id) or not contains(plan.components, id)
                or not receipt or receipt.status ~= "ok" or receipt.backend ~= model.componentBackend(result, id, operation.backend)
                or model.componentVerdict(result, id, true, operation.backend).class ~= "ready" then
                return false
            end
        end
        return true
    end

    local function retainFailedReadiness(result)
        for id, failures in pairs(failedReadiness) do
            local row = result.readiness and result.readiness[id]
            if row then
                row.apply_failures = {}
                for backend, reason in pairs(failures) do
                    local target = row.backend_map and row.backend_map[backend] or backend
                    row.apply_failures[target] = reason
                end
            end
        end
    end

    local function finishReconciliation(result)
        local operation = applyOperation
        applyOperation = nil
        if operation.workerSucceeded then
            if result and result.ok and refreshedApplyIsVerified(result, operation) then
                sessionProvisionedOk = false
                for _, id in ipairs(operation.components) do
                    if failedReadiness[id] then failedReadiness[id][operation.backend] = nil end
                end
                lastOutcome = {kind = "ready", key = "components_applied"}
            elseif result and result.ok then
                sessionProvisionedOk = false
                lastOutcome = {kind = "warning", key = "components_reconcile_unconfirmed"}
            elseif result and result.reason == "probe_timeout" then
                lastOutcome = {
                    kind = "warning",
                    key = "components_reconcile_refresh_timeout",
                    reason = result.reason,
                    retryable = true,
                }
            else
                lastOutcome = {
                    kind = "error",
                    key = "components_reconcile_failed",
                    reason = result and result.reason,
                    retryable = true,
                }
            end
        elseif operation.replanRequired then
            if not (result and result.ok) then lastOutcome.note = "components_reconcile_refresh_unavailable" end
        elseif result and result.ok then
            retainFailedReadiness(result)
            for _, id in ipairs(operation.components) do
                if model.componentVerdict(result, id, true, operation.backend).class == "ready" then
                    lastOutcome.key = "components_reconcile_partial"
                    break
                end
            end
        else
            lastOutcome.note = "components_reconcile_refresh_unavailable"
        end
        if operation.workerSucceeded and result and result.ok then retainFailedReadiness(result) end
        model.logPush(activity, lastOutcome.kind == "ready" and "ok" or
            (lastOutcome.kind == "error" and "error" or "info"), outcomeText(lastOutcome))
        if result and not result.ok then logDetail(result.detail) end
    end

    local function launch(action, clearOutcome, confirmed)
        if job then return end
        if external and ctx.platformNeedsInstall and ctx.platformNeedsInstall() then
            lastOutcome = { kind = "warning", key = "components_external_not_installed" }
            return
        end
        local verifyOnly = confirmed and confirmed.verifyOnly
        if clearOutcome then lastOutcome = nil end
        activeProgress = { stage = "hardware_detect" }
        planCurrent = false
        lastProgressKey = nil
        if action == "apply" then
            sessionProvisionedOk = false
            applyOperation = {mode = backendMode, backend = effectiveBackend(), components = {}, verifyOnly = verifyOnly}
            for _, id in ipairs(ids) do
                if selected[id] then table.insert(applyOperation.components, id) end
            end
            reportedWheelUses = 0
            model.logStartRun(activity, tr("components_activity_run") .. ": " .. action
                .. " [" .. requested() .. "] · " .. backendDisplayName(effectiveBackend()))
        end
        -- The check gets the folder too, so the plan shows which files come from it.
        local folder = source
        if confirmed then folder = confirmed.source end
        job = ctx.launch(action, requested(), backendMode, folder, verifyOnly,
            confirmed and confirmed.planId, effectiveBackend() == "cuda" and drumRuntime or nil)
        if not job then
            activeProgress = nil
            if action == "plan" and applyOperation then
                finishReconciliation({ok = false, reason = "helper_failed"})
                return
            end
            if action == "apply" then applyOperation = nil end
            lastOutcome = {
                kind = "error",
                key = "components_helper_missing",
            }
            model.logPush(activity, "error", outcomeText(lastOutcome))
        end
    end

    local function clearStatusAfterUserChange()
        if lastOutcome and lastOutcome.kind ~= "error" and not lastOutcome.retryable then lastOutcome = nil end
    end

    -- A chosen folder changes where files come from, so the plan is rebuilt. An empty
    -- choice forgets the folder.
    local function useSource(chosen)
        if not chosen then return end
        source = chosen ~= "" and chosen or nil
        clearStatusAfterUserChange()
        lastOutcome = source and { kind = "info", key = "components_source_chosen", source = source } or nil
        launch(view and "plan" or "inspect", false)
    end

    local function computeIdleMessage()
        if not inspects then
            return tr(platformNote), "info"
        end
        if not view then
            return tr("components_stage_hardware_detect"), "info"
        end
        local plan = view.plan or {}
        local eff = effectiveBackend()
        local allReady = true
        for _, id in ipairs(ids) do
            if selected[id] then
                local verdict = model.componentVerdict(view, id, true, eff)
                if verdict.class ~= "ready" then
                    allReady = false
                    break
                end
            end
        end
        local removableCount = tonumber(view.removable_count or 0) or 0
        if allReady and removableCount == 0 then
            return tr("components_idle_all_ready"), "ready"
        end
        if external then
            return tr("components_external_changes"), "warning"
        end
        if view.verify_only then
            return tr("components_idle_verify_only"), "idle"
        end
        if not view.runtime_present then
            return tr("components_idle_ready_install"), "idle"
        end
        return tr("components_idle_changes_ready"), "idle"
    end

    local function selectFromView()
        for _, id in ipairs(ids) do
            selected[id] = contains(view.state and view.state.selected, id) or (id == "normal_stems")
        end
        local supported = supportedBackends()
        local pref = view.backend_mode or view.preferred_backend
        if pref and contains(supported, pref) then
            backendMode = pref
        elseif not contains(supported, backendMode) then
            backendMode = supported[1] or "cpu"
        end
    end

    local function poll()
        if not job then return end
        local result, progress, done = ctx.poll(job)
        local wheelUses = progress and progress.wheelReuse
        if job.action == "apply" and wheelUses and wheelUses > reportedWheelUses then
            model.logPush(activity, "info", string.format(tr("components_activity_wheels_reused"),
                wheelUses - reportedWheelUses))
            reportedWheelUses = wheelUses
        end
        if not done then
            activeProgress = progress or activeProgress or { stage = "hardware_detect" }
            if job.action == "apply" and activeProgress then
                local text = phaseText(activeProgress)
                if text ~= lastProgressKey then
                    lastProgressKey = text
                    model.logPush(activity, "info", text)
                end
            end
            return
        end
        local action = job.action
        job = nil
        activeProgress = nil
        -- What the last session saw does not outlive a check that failed.
        if viewFromLastSession and not (result and result.ok) then view = nil end
        viewFromLastSession = false

        if action == "apply" then
            applyOperation.workerSucceeded = result and result.ok == true
            sessionProvisionedOk = applyOperation.workerSucceeded
            -- The previous plan predates the worker. Keep hardware and intent while
            -- the new plan establishes which components can actually be used.
            if view then view.readiness = nil end
            if applyOperation.workerSucceeded then
                lastOutcome = {kind = "info", key = "components_reconcile_pending"}
                model.logPush(activity, "info", outcomeText(lastOutcome))
            elseif result and result.reason == "replan_required" then
                applyOperation.replanRequired = true
                lastOutcome = {kind = "warning", key = "components_replan_required"}
                viewMode, scroll = "plan", 0
                model.logPush(activity, "info", outcomeText(lastOutcome))
            else
                local errors = result and type(result.errors) == "table" and result.errors or nil
                local details = result and type(result.details) == "table" and result.details or nil
                for id, reason in pairs(errors or {}) do
                    failedReadiness[id] = failedReadiness[id] or {}
                    failedReadiness[id][applyOperation.backend] = reason
                end
                lastOutcome = {
                    kind = "error",
                    key = "components_apply_failed",
                    errors = errors,
                    details = details,
                    reason = result and result.reason or nil,
                    detail = result and result.detail or nil,
                }
                if details then
                    for _, id in ipairs(ids) do
                        if type(details[id]) == "string" and details[id] ~= "" then
                            logDetail(componentName(id) .. ": " .. details[id])
                        end
                    end
                end
                logDetail(lastOutcome.detail)
            end
            launch("plan", false)
        elseif result and result.ok then
            view = result
            planCurrent = true
            if applyOperation then finishReconciliation(result) else sessionProvisionedOk = false; retainFailedReadiness(result) end
            local supported = supportedBackends()
            if action == "inspect" then
                drumRuntime = nil
                selectFromView()
            elseif not contains(supported, backendMode) then
                backendMode = supported[1] or "cpu"
            end
            if lastOutcome and lastOutcome.fromProbeError then
                lastOutcome = nil
            end
        elseif applyOperation then
            finishReconciliation(result)
        else
            local errCode = result and result.reason or "helper_failed"
            if sessionProvisionedOk and errCode == "probe_timeout" then
                lastOutcome = {
                    kind = "warning",
                    fromProbeError = true,
                    key = "components_reconcile_refresh_timeout",
                    reason = errCode,
                    retryable = true,
                    detail = result and result.detail or nil,
                }
            else
                lastOutcome = {
                    kind = "error",
                    fromProbeError = true,
                    reason = errCode,
                    retryable = true,
                    detail = result and result.detail or nil,
                }
            end
            model.logPush(activity, lastOutcome.kind == "error" and "error" or "info", outcomeText(lastOutcome))
            logDetail(lastOutcome.detail)
        end
    end

    local function close()
        if job and job.action == "apply" then return end
        if job and ctx.cancelJob then
            ctx.cancelJob(job)
            job = nil
        end
        closed = true
        if reaper and reaper.SetExtState then
            reaper.SetExtState("STEMwerk", "COMPONENTS_REFRESH", tostring(os.time()) .. ":" .. tostring(math.random(100000)), false)
        end
        if gfx and gfx.quit then gfx.quit() end
    end

    local function sortedKey(list)
        local copy = {}
        for _, item in ipairs(list or {}) do
            copy[#copy + 1] = tostring(item)
        end
        table.sort(copy)
        return table.concat(copy, ",")
    end

    local function hasUnsavedChanges()
        if not view or not view.state then return false end
        local currentSelected = {}
        for _, id in ipairs(ids) do
            if selected[id] then currentSelected[#currentSelected + 1] = id end
        end
        if sortedKey(currentSelected) ~= sortedKey(view.state.selected) then
            return true
        end
        local savedMode = view.state.backend_mode
        if type(savedMode) == "string" and savedMode ~= "" then
            if backendMode ~= savedMode then
                return true
            end
        end
        local savedBackend = view.state.backend
        if type(savedBackend) == "string" and savedBackend ~= "" then
            if effectiveBackend() ~= savedBackend then
                return true
            end
        end
        if drumRuntime ~= nil then
            local savedDrum = view.state.drum_runtime or "cpu"
            if drumRuntime ~= savedDrum then
                return true
            end
        end
        return false
    end

    local function classifyPendingOperations()
        local actions = plannedActions()
        local hasInstall, hasRepair, hasVerify, hasRemove = false, false, false, false
        for _, item in ipairs(actions) do
            if item.action == "install" or item.action == "install_models" then hasInstall = true end
            if item.action == "repair" then hasRepair = true end
            if item.action == "verify" then hasVerify = true end
            if item.action == "remove" then hasRemove = true end
        end
        local ops = view and view.operations
        if type(ops) == "table" then
            if type(ops.models) == "table" and next(ops.models) ~= nil then
                hasInstall = true
            end
            if type(ops.runtime) == "table" then
                for id, rop in pairs(ops.runtime) do
                    if contains(view.check_first, id) then
                        hasVerify = true
                    elseif type(rop) == "table" then
                        if rop.action == "repair" then hasRepair = true
                        elseif rop.action == "install" then hasInstall = true end
                    end
                end
            end
            if type(ops.remove_components) == "table" and #ops.remove_components > 0 then hasRemove = true end
            if type(ops.remove_assets) == "table" and #ops.remove_assets > 0 then hasRemove = true end
        end
        if view and view.verify_only == true then hasVerify = true end
        local hasPlanOps = hasInstall or hasRepair or hasVerify or hasRemove
        local unsaved = hasUnsavedChanges()
        return {
            hasInstall = hasInstall,
            hasRepair = hasRepair,
            hasVerify = hasVerify,
            hasRemove = hasRemove,
            hasPlanOps = hasPlanOps,
            unsaved = unsaved,
            selectionOnly = unsaved and not hasPlanOps,
            hasAnyPending = hasPlanOps or unsaved,
        }
    end

    local function computePrimaryAction()
        local pending = classifyPendingOperations()
        local allReady = planCurrent and (not job) and (not pending.hasAnyPending)
        if allReady then
            return {
                mode = "close",
                label = tr("close"),
                pending = pending,
            }
        end
        local labelKey = "components_apply_changes"
        if pending.hasVerify and not pending.hasInstall and not pending.hasRepair and not pending.hasRemove then
            labelKey = view.verify_only and "components_verify_only" or "components_verify_action"
        elseif pending.hasInstall and not pending.hasRepair and not pending.hasVerify and not pending.hasRemove then
            labelKey = "components_install_action"
        elseif pending.hasRepair and not pending.hasInstall and not pending.hasVerify and not pending.hasRemove then
            labelKey = "components_repair_action"
        elseif pending.hasPlanOps then
            labelKey = "components_apply"
        end
        return {
            mode = "apply",
            label = tr(labelKey),
            pending = pending,
        }
    end

    -- Builds the integrated confirmation from the actual plan; nothing starts here.
    local function apply()
        if not planCurrent or job or not ctx.canApply or confirmState then return end
        local actions = plannedActions()
        local pending = classifyPendingOperations()
        local hasInstall, hasRepair, removals = pending.hasInstall, pending.hasRepair, {}
        local lines = {}
        for _, item in ipairs(actions) do
            if item.action == "remove" then removals[#removals + 1] = componentName(item.id) end
            if item.action ~= "keep" and item.action ~= "unsupported" then
                lines[#lines + 1] = { name = componentName(item.id), action = plannedActionLabel(item) }
            end
        end
        local titleKey = "components_confirm_title_apply"
        if hasInstall and not hasRepair and #removals == 0 then
            titleKey = "components_confirm_title_install"
        elseif hasRepair and not hasInstall and #removals == 0 then
            titleKey = "components_confirm_title_repair"
        end
        if pending.hasVerify and not hasInstall and not hasRepair and #removals == 0 then
            titleKey = "components_confirm_title_repair"
        end
        if view.verify_only then titleKey = "components_confirm_title_verify" end
        local consequenceKey = "components_confirm_consequence"
        if pending.selectionOnly then
            consequenceKey = "components_confirm_consequence_selection"
        elseif view.verify_only then
            consequenceKey = "components_confirm_consequence_verify"
        end
        confirmState = {
            verifyOnly = view.verify_only == true,
            planId = view.plan_id,
            title = tr(titleKey),
            consequence = tr(consequenceKey),
            selectionOnly = pending.selectionOnly,
            lines = lines,
            removals = removals,
            backend = backendDisplayName(effectiveBackend()),
            source = ((view.plan and view.plan.local_bytes or 0) > 0) and source or nil,
            downloadSources = model.downloadSources(view),
            rows = model.planRows(view),
        }
        focus = 1
    end

    local function confirmCancel()
        if not confirmState then return end
        confirmState = nil
        lastOutcome = { kind = "cancelled", key = "components_cancelled" }
        model.logPush(activity, "info", tr("components_cancelled"))
    end

    local function confirmStart()
        if not confirmState then return end
        local confirmed = confirmState
        confirmState = nil
        if confirmed.platformInstall then
            close()
            ctx.legacy()
            return
        end
        viewMode = "diagnostics"
        stickLog = true
        launch("apply", true, confirmed)
    end

    local function registerTarget(id, x, y, w, h, action, rightAction, tooltip)
        local idx = #buttons + 1
        buttons[idx] = {
            id = id, x = x, y = y, w = w, h = h,
            action = action, rightAction = rightAction, tooltip = tooltip,
            clip = currentClip,
        }
        return idx
    end

    local function setHoverTooltip(x, y, w, h, text)
        if not text or text == "" then return end
        if SETTINGS and SETTINGS.tooltips == false then return end
        if confirmState then return end
        local mx, my = gfx.mouse_x or -1, gfx.mouse_y or -1
        if currentClip and (my < currentClip.top or my > currentClip.bot) then return end
        if mx >= x and mx <= x + w and my >= y and my <= y + h then
            GUI.tooltip = text
            GUI.tooltipX = mx + S(10)
            GUI.tooltipY = my + S(15)
        end
    end

    local function drawSectionHeader(label, x, y, w, tooltip)
        local col = ctx.color("textSecondary", (THEME and THEME.textDim) or {0.72, 0.72, 0.76})
        setFont(S(FONT.caption), true)
        gfx.set(col[1], col[2], col[3], 1)
        gfx.x, gfx.y = x, y
        gfx.drawstr(label)
        if tooltip then setHoverTooltip(x, y, w, S(FONT.caption + 4), tooltip) end
    end

    local function drawStemBorderBar(x, y, w, thickness)
        if type(isThemeUtilityMode) == "function" and isThemeUtilityMode() then return end
        if type(gfx.line) ~= "function" then return end
        thickness = thickness or S(3)
        for i = 0, w - 1 do
            local idx = math.min(4, math.max(1, math.floor(i / math.max(1, w) * 4) + 1))
            local c = STEM_BORDER_COLORS[idx] or DEFAULT_STEM_COLORS[idx]
            gfx.set(c[1] / 255, c[2] / 255, c[3] / 255, 0.9)
            gfx.line(x + i, y, x + i, y + thickness - 1)
        end
    end

    local function drawHeaderBranding(w, topY)
        local utility = type(isThemeUtilityMode) == "function" and isThemeUtilityMode()
        local y = topY

        local logoFont = S(FONT.logo)
        setFont(logoFont, true)
        if utility then
            local full = "STEMwerk"
            local fw = measure(full)
            local tc = ctx.color("textPrimary", (THEME and THEME.text) or {0.9, 0.9, 0.9})
            gfx.set(tc[1], tc[2], tc[3], 1)
            gfx.x, gfx.y = math.floor((w - fw) / 2), y
            gfx.drawstr(full)
        else
            local full = "STEMwerk"
            local offsets = { 0 }
            for i = 1, #LOGO_LETTERS do
                offsets[i + 1] = measure(full:sub(1, i))
            end
            local totalW = offsets[#LOGO_LETTERS + 1] + (#LOGO_LETTERS - 1) * S(1)
            local baseX = math.floor((w - totalW) / 2)
            local fxOn = SETTINGS and SETTINGS.visualFX ~= false
            local nowClock = (os and os.clock and os.clock()) or 0
            local amp = fxOn and math.max(1, math.floor(logoFont * 0.05 + 0.5)) or 0
            local tc = ctx.color("textPrimary", (THEME and THEME.text) or {0.95, 0.95, 0.97})
            for i, ch in ipairs(LOGO_LETTERS) do
                local yOff = amp > 0 and (math.sin((nowClock - openedAt) * 2.6 + i * 0.5) * amp) or 0
                if i <= 4 then
                    local c = STEM_BORDER_COLORS[i] or DEFAULT_STEM_COLORS[i]
                    gfx.set(c[1] / 255, c[2] / 255, c[3] / 255, 1)
                else
                    gfx.set(tc[1], tc[2], tc[3], 0.95)
                end
                gfx.x, gfx.y = baseX + offsets[i] + (i - 1) * S(1), y + yOff
                gfx.drawstr(ch)
            end
        end
        y = y + S(FONT.logo + 2)
        local sub = paths.versionedTitle(tr("components_title"), ctx.version)
        setFont(S(FONT.small), false)
        local subW = measure(sub)
        local subCol = ctx.color("textSecondary", (THEME and THEME.textDim) or {0.7, 0.7, 0.75})
        gfx.set(subCol[1], subCol[2], subCol[3], 0.98)
        gfx.x, gfx.y = math.floor((w - subW) / 2), y
        gfx.drawstr(sub)
        return y + S(FONT.small + 4)
    end

    local function drawFocusRing(x, y, w, h)
        local accent = ctx.color("accent", (THEME and THEME.accent) or {0.35, 0.60, 0.90})
        gfx.set(accent[1], accent[2], accent[3], 0.95)
        gfx.rect(x - 1, y - 1, w + 2, h + 2, 0)
        gfx.rect(x - 2, y - 2, w + 4, h + 4, 0)
    end

    -- Status markers use distinct SHAPES in addition to colour.
    local function drawMarker(kind, cx, cy, r, col)
        gfx.set(col[1], col[2], col[3], 1)
        local hasCircle = type(gfx.circle) == "function"
        if kind == "dot" then
            if hasCircle then gfx.circle(cx, cy, r, 1, 1) else gfx.rect(cx - r, cy - r, r * 2, r * 2, 1) end
        elseif kind == "ring" or kind == "ring_dot" then
            if hasCircle then
                gfx.circle(cx, cy, r, 0, 1)
                gfx.circle(cx, cy, r - 1, 0, 1)
                if kind == "ring_dot" then gfx.circle(cx, cy, math.max(1, math.floor(r / 2)), 1, 1) end
            else
                gfx.rect(cx - r, cy - r, r * 2, r * 2, 0)
            end
        elseif kind == "square" then
            gfx.rect(cx - r, cy - r, r * 2, r * 2, 1)
        elseif kind == "cross" then
            if type(gfx.line) == "function" then
                for d = -1, 1 do
                    gfx.line(cx - r + d, cy - r, cx + r + d, cy + r)
                    gfx.line(cx - r + d, cy + r, cx + r + d, cy - r)
                end
            else
                gfx.rect(cx - r, cy - r, r * 2, r * 2, 1)
            end
        elseif kind == "dash" then
            gfx.rect(cx - r, cy - 1, r * 2, math.max(2, math.floor(r / 2)), 1)
        else
            setFont(S(FONT.small), true)
            local qw = measure("?")
            gfx.x, gfx.y = cx - math.floor(qw / 2), cy - math.floor(textHeight(FONT.small) / 2)
            gfx.drawstr("?")
        end
    end

    local function labelOn(baseR, baseG, baseB, hover, label, x, y, w, h, bold, fontKey)
        local fitted, tw, usedFont = uiDraw.fitTextToBox(label, w - S(14), S(FONT[fontKey or "small"]), S(11))
        setFont(usedFont, bold)
        tw = measure(fitted)
        local tx = x + math.max(S(4), math.floor((w - tw) / 2))
        local ty = y + math.floor((h - textHeight(usedFont)) / 2)
        local col, white = textOn(baseR, baseG, baseB)
        local utility = type(isThemeUtilityMode) == "function" and isThemeUtilityMode()
        if white and not utility then
            gfx.set(0, 0, 0, 0.45)
            gfx.x, gfx.y = tx + 1, ty + 1
            gfx.drawstr(fitted)
        end
        gfx.set(col[1], col[2], col[3], 1)
        gfx.x, gfx.y = tx, ty
        gfx.drawstr(fitted)
    end

    local function drawComponentToggle(rowIdx, id, label, caption, isSelected, mandatory, x, y, w, h, isFocused, tooltip)
        local mx, my = gfx.mouse_x or -1, gfx.mouse_y or -1
        local hover = (not confirmState) and mx >= x and mx <= x + w and my >= y and my <= y + h
        local utility = type(isThemeUtilityMode) == "function" and isThemeUtilityMode()
        local stemCol = STEM_BORDER_COLORS[((rowIdx - 1) % 4) + 1] or DEFAULT_STEM_COLORS[((rowIdx - 1) % 4) + 1]

        local baseR, baseG, baseB
        local card = ctx.color("cardBg", {0.18, 0.18, 0.20})
        if isSelected then
            local mult = hover and 1.1 or 1.0
            local primary = (THEME and THEME.buttonPrimary) or {0.22, 0.48, 0.32}
            if utility then
                baseR, baseG, baseB = math.min(1, primary[1] * mult), math.min(1, primary[2] * mult), math.min(1, primary[3] * mult)
            else
                -- Muted tint of the stem colour over the card so text keeps contrast.
                local raw = { stemCol[1] / 255, stemCol[2] / 255, stemCol[3] / 255 }
                local k = isThemeLightMode() and 0.30 or 0.34
                baseR = math.min(1, (card[1] * (1 - k) + raw[1] * k) * mult)
                baseG = math.min(1, (card[2] * (1 - k) + raw[2] * k) * mult)
                baseB = math.min(1, (card[3] * (1 - k) + raw[3] * k) * mult)
            end
        else
            local mult = hover and (isThemeLightMode() and 1.04 or 1.25) or 1.0
            baseR, baseG, baseB = math.min(1, card[1] * mult), math.min(1, card[2] * mult), math.min(1, card[3] * mult)
        end

        surf.drawGlossyRect(x, y, w, h, baseR, baseG, baseB, 1)
        if isSelected and not utility then
            gfx.set(stemCol[1] / 255, stemCol[2] / 255, stemCol[3] / 255, 0.95)
            gfx.rect(x, y, w, h, 0)
        end
        if isFocused then drawFocusRing(x, y, w, h) end

        local boxSize = S(18)
        local boxX = x + S(10)
        local boxY = y + math.floor((h - boxSize) / 2)
        local chkFill = isSelected and {stemCol[1] / 255, stemCol[2] / 255, stemCol[3] / 255}
            or ctx.color("checkboxBg", {0.12, 0.12, 0.14})
        if isSelected and utility then chkFill = ctx.color("checkboxCheckedBg", {0.28, 0.48, 0.30}) end
        local chkBorder = ctx.color("border", {0.52, 0.52, 0.56})
        surf.drawThemeSurfaceBox(boxX, boxY, boxSize, boxSize, chkFill, chkBorder, 1, 1, utility and 0 or S(3), 1, 0, "button")
        if isSelected then
            local cc = textOn(chkFill[1], chkFill[2], chkFill[3])
            gfx.set(cc[1], cc[2], cc[3], 1)
            if type(gfx.line) == "function" then
                local x1, y1 = boxX + math.floor(boxSize * 0.22), boxY + math.floor(boxSize * 0.54)
                local x2, y2 = boxX + math.floor(boxSize * 0.44), boxY + math.floor(boxSize * 0.76)
                local x3, y3 = boxX + math.floor(boxSize * 0.80), boxY + math.floor(boxSize * 0.26)
                for d = -1, 1 do
                    gfx.line(x1, y1 + d, x2, y2 + d)
                    gfx.line(x2, y2 + d, x3, y3 + d)
                end
            else
                gfx.rect(boxX + S(4), boxY + S(4), boxSize - S(8), boxSize - S(8), 1)
            end
        end
        if mandatory and type(gfx.line) == "function" then
            -- Lock bar: required component cannot be deselected.
            local lc = ctx.color("border", {0.52, 0.52, 0.56})
            gfx.set(lc[1], lc[2], lc[3], 1)
            gfx.rect(boxX + S(5), boxY + boxSize + 2, boxSize - S(10), 2, 1)
        end

        local textLeft = boxX + boxSize + S(10)
        local availW = math.max(S(40), w - (textLeft - x) - S(8))
        local labelFont, captionFont = math.max(12, S(FONT.body)), math.max(11, S(FONT.caption))
        setFont(labelFont, true)
        local fittedLabel, _, fittedSize = uiDraw.fitTextToBox(label, availW, labelFont, 12)
        labelFont = fittedSize
        setFont(labelFont, true)
        local labelH = textHeight(labelFont)
        setFont(captionFont, false)
        local fittedCap, _, fittedCaptionSize = uiDraw.fitTextToBox(caption, availW, captionFont, 11)
        captionFont = fittedCaptionSize
        setFont(captionFont, false)
        local ty = y + math.floor((h - labelH - textHeight(captionFont)) / 2)
        local tc = textOn(baseR, baseG, baseB)
        setFont(labelFont, true)
        gfx.set(tc[1], tc[2], tc[3], 1)
        gfx.x, gfx.y = textLeft, ty
        gfx.drawstr(fittedLabel)
        setFont(captionFont, false)
        gfx.set(tc[1], tc[2], tc[3], 0.86)
        gfx.x, gfx.y = textLeft, ty + labelH
        gfx.drawstr(fittedCap)

        setHoverTooltip(x, y, w, h, tooltip)
    end

    local function drawPillControl(id, label, x, y, w, h, role, isFocused, action, rightAction, tooltip, disabled)
        local mx, my = gfx.mouse_x or -1, gfx.mouse_y or -1
        local hover = (not disabled) and (not confirmState) and mx >= x and mx <= x + w and my >= y and my <= y + h
        local utility = type(isThemeUtilityMode) == "function" and isThemeUtilityMode()
        local baseR, baseG, baseB
        if role == "primary" then
            local col = hover
                and ctx.color("buttonPrimaryHoverBg", (THEME and THEME.buttonPrimaryHover) or {0.30, 0.60, 0.40})
                or ctx.color("buttonPrimaryBg", (THEME and THEME.buttonPrimary) or {0.22, 0.50, 0.32})
            baseR, baseG, baseB = col[1], col[2], col[3]
        elseif role == "close" then
            if utility then
                local col = hover
                    and ctx.color("buttonHoverBg", (THEME and THEME.buttonHover) or {0.26, 0.26, 0.26})
                    or ctx.color("buttonBg", (THEME and THEME.button) or {0.18, 0.18, 0.18})
                baseR, baseG, baseB = col[1], col[2], col[3]
            else
                baseR, baseG, baseB = hover and 0.80 or 0.62, hover and 0.26 or 0.18, hover and 0.26 or 0.18
            end
        elseif role == "attention" then
            local acc = ctx.color("accent", (THEME and THEME.accent) or {0.82, 0.52, 0.20})
            local mult = hover and 1.12 or 0.96
            baseR, baseG, baseB = math.min(1, acc[1] * mult), math.min(1, acc[2] * mult), math.min(1, acc[3] * mult)
        else
            local col = hover
                and ctx.color("buttonHoverBg", (THEME and THEME.buttonHover) or {0.30, 0.48, 0.76})
                or ctx.color("buttonBg", (THEME and THEME.button) or {0.22, 0.40, 0.68})
            baseR, baseG, baseB = col[1], col[2], col[3]
        end
        if disabled then
            local card = ctx.color("cardBg", {0.2, 0.2, 0.22})
            baseR, baseG, baseB = card[1], card[2], card[3]
        end

        surf.drawGlossyPill(x, y, w, h, baseR, baseG, baseB, disabled and 0.7 or 1)
        if isFocused and not disabled then drawFocusRing(x, y, w, h) end
        if disabled then
            local mc = ctx.color("textMuted", {0.55, 0.55, 0.58})
            local fitted, tw, usedFont = uiDraw.fitTextToBox(label, w - S(14), S(FONT.small), S(11))
            setFont(usedFont, false)
            gfx.set(mc[1], mc[2], mc[3], 1)
            gfx.x = x + math.floor((w - tw) / 2)
            gfx.y = y + math.floor((h - textHeight(usedFont)) / 2)
            gfx.drawstr(fitted)
        else
            labelOn(baseR, baseG, baseB, hover, label, x, y, w, h, role == "primary" or role == "close", "small")
        end

        registerTarget(id, x, y, w, h, (not disabled) and action or nil, rightAction, tooltip)
        setHoverTooltip(x, y, w, h, tooltip)
    end

    local function drawRadioOption(id, label, active, x, y, w, h, isFocused, action, tooltip)
        local mx, my = gfx.mouse_x or -1, gfx.mouse_y or -1
        local hover = (not confirmState) and mx >= x and mx <= x + w and my >= y and my <= y + h
        local utility = type(isThemeUtilityMode) == "function" and isThemeUtilityMode()
        local acc = ctx.color("accent", (THEME and THEME.accent) or {0.35, 0.62, 0.90})
        local card = ctx.color("cardBg", {0.22, 0.22, 0.25})
        local baseR, baseG, baseB
        if active then
            local mult = hover and 1.1 or 1.0
            local src = utility and ctx.color("buttonPrimaryBg", (THEME and THEME.buttonPrimary) or acc) or acc
            baseR, baseG, baseB = math.min(1, src[1] * mult), math.min(1, src[2] * mult), math.min(1, src[3] * mult)
        else
            local mult = hover and (isThemeLightMode() and 1.05 or 1.3) or 1.0
            baseR, baseG, baseB = math.min(1, card[1] * mult), math.min(1, card[2] * mult), math.min(1, card[3] * mult)
        end

        surf.drawGlossyRect(x, y, w, h, baseR, baseG, baseB, 1)
        if active and not utility then
            gfx.set(math.min(1, baseR * 0.55 + 0.45), math.min(1, baseG * 0.55 + 0.45), math.min(1, baseB * 0.55 + 0.45), 0.95)
            gfx.rect(x, y, w, h, 0)
        end
        if isFocused then drawFocusRing(x, y, w, h) end
        labelOn(baseR, baseG, baseB, hover, label, x, y, w, h, active, "small")

        registerTarget(id, x, y, w, h, action, nil, tooltip)
        setHoverTooltip(x, y, w, h, tooltip)
    end

    local function backendStateText(row, backend)
        if not row then return tr("components_status_checking") end
        local cls = model.backendClass(row, backend)
        if cls == "ready" then
            local legacy = row.dependency_status and row.dependency_status[backend]
            if legacy == "legacy_julius_0.2.7" then
                return tr("components_ready") .. " · " .. tr("components_legacy_julius_ready")
            end
            return tr("components_ready")
        end
        if cls == "not_installed" then return tr("components_not_installed"):lower() end
        if cls == "models_missing" then return tr("components_st_models_missing") end
        if cls == "models_invalid" then return tr("components_st_models_invalid") end
        if cls == "verification_failed" then return tr("components_st_verify_failed") end
        if cls == "unverified" then return tr("components_runtime_unverified") end
        if cls == "unsupported" then return tr("components_unsupported") end
        return tr("components_st_unknown")
    end

    -- Content document renderer (wrapping, hard-breaking, windowed drawing).
    local function renderDoc(doc, x, top, w, viewTop, viewBot, scrollY)
        local y = top - scrollY
        for _, item in ipairs(doc) do
            if item.gap then
                y = y + S(item.gap)
            elseif item.kv then
                local fpx = S(item.font or FONT.body)
                local indent = item.indent and S(item.indent) or 0
                local lineHeight = math.floor(fpx * 1.35 + 0.5)
                local valueBold = item.valueBold ~= false
                setFont(fpx, valueBold)
                local valueWidth = math.min(math.floor(w * 0.45), measure(item.value))
                local valueLines = model.wrapText(item.value, math.max(S(1), valueWidth), measure)
                setFont(fpx, false)
                local labelLines = model.wrapText(item.label, math.max(S(1), w - indent - valueWidth - S(14)), measure)
                for i = 1, math.max(#labelLines, #valueLines) do
                    if y >= viewTop and y + lineHeight <= viewBot then
                        if labelLines[i] then
                            local col = item.labelColor or {0.7, 0.7, 0.74}
                            setFont(fpx, false)
                            gfx.set(col[1], col[2], col[3], 1)
                            gfx.x, gfx.y = x + indent, y
                            gfx.drawstr(labelLines[i])
                        end
                        if valueLines[i] then
                            local col = item.valueColor or {1, 1, 1}
                            setFont(fpx, valueBold)
                            gfx.set(col[1], col[2], col[3], 1)
                            gfx.x, gfx.y = x + w - measure(valueLines[i]), y
                            gfx.drawstr(valueLines[i])
                        end
                    end
                    y = y + lineHeight
                end
            else
                local fpx = S(item.font or FONT.body)
                setFont(fpx, item.bold, item.mono and "Courier New" or nil)
                local indent = item.indent and S(item.indent) or 0
                local lines = model.wrapText(item.text, w - indent, measure)
                local lh = math.floor(fpx * 1.35 + 0.5)
                for _, ln in ipairs(lines) do
                    if y >= viewTop and y + lh <= viewBot then
                        local col = item.color or {1, 1, 1}
                        setFont(fpx, item.bold, item.mono and "Courier New" or nil)
                        gfx.set(col[1], col[2], col[3], col[4] or 1)
                        gfx.x, gfx.y = x + indent, y
                        gfx.drawstr(ln)
                    end
                    y = y + lh
                end
            end
        end
        return y - (top - scrollY)
    end

    local function planDocument(fg, muted)
        local doc = {}
        local actions = plannedActions()
        doc[#doc + 1] = { text = tr("components_plan_actions"), font = FONT.body, bold = true, color = fg }
        if not planCurrent then
            local key = not inspects and platformNote
                or (job and "components_status_checking" or "components_plan_unavailable")
            doc[#doc + 1] = { text = tr(key), color = muted }
            return doc
        end
        local anyAction = false
        for _, item in ipairs(actions) do
            if item.action ~= "keep" and item.action ~= "unsupported" then
                anyAction = true
                local toneName = (item.action == "remove") and "caution" or "neutral"
                if item.class == "models_invalid" or item.class == "verification_failed" then toneName = "bad" end
                doc[#doc + 1] = { kv = true, label = componentName(item.id), value = plannedActionLabel(item),
                    labelColor = fg, valueColor = tone(toneName), indent = 6 }
            end
        end
        if not anyAction then
            doc[#doc + 1] = { text = tr("components_plan_nothing"), color = muted, indent = 6 }
        end
        local reuse = {}
        for _, item in ipairs(actions) do
            if item.action == "keep" then reuse[#reuse + 1] = componentName(item.id) end
        end
        for _, item in ipairs(actions) do
            if item.action == "unsupported" then
                doc[#doc + 1] = { kv = true, label = componentName(item.id), value = tr("components_act_unsupported"),
                    labelColor = fg, valueColor = tone("muted"), indent = 6 }
            end
        end
        if #reuse > 0 then
            doc[#doc + 1] = { gap = 4 }
            doc[#doc + 1] = { text = tr("components_plan_reuse") .. ": " .. table.concat(reuse, ", "), color = muted }
        end

        local groups = { acquire = {}, reuse = {}, storage = {}, temp = {}, space = {} }
        for _, row in ipairs(model.planRows(view)) do
            local list = groups[row.group]
            list[#list + 1] = row
        end
        local anyUnknown = false
        local function emitGroup(title, key)
            local rows = groups[key]
            if #rows == 0 then return end
            doc[#doc + 1] = { gap = 6 }
            doc[#doc + 1] = { text = title, font = FONT.body, bold = true, color = fg }
            for _, row in ipairs(rows) do
                local value, known = planRowValue(row)
                if not known then anyUnknown = true end
                doc[#doc + 1] = {
                    kv = true, label = tr("components_plan_" .. row.id), value = value,
                    labelColor = muted, valueColor = known and fg or tone("caution"), indent = 6,
                }
            end
        end
        emitGroup(tr("components_plan_acquire"), "acquire")
        emitGroup(tr("components_plan_reuse"), "reuse")
        emitGroup(tr("components_plan_storage"), "storage")
        emitGroup(tr("components_plan_temp"), "temp")
        emitGroup(tr("components_free"), "space")
        doc[#doc + 1] = { gap = 6 }
        if anyUnknown then
            doc[#doc + 1] = { text = tr("components_plan_unknown_note"), font = FONT.caption, color = muted }
        end
        local est = view.storage_estimate
        if est and ((tonumber(est.cached_wheel_bytes) or 0) > 0 or est.runtime_needed) then
            doc[#doc + 1] = { text = tr("components_plan_wheel_note"), font = FONT.caption, color = muted }
        end
        local plan = view.plan or {}
        local assets = {}
        for name in pairs(plan.assets or {}) do assets[#assets + 1] = name end
        table.sort(assets)
        local runtimes = {}
        for name in pairs(plan.runtimes or {}) do runtimes[#runtimes + 1] = name end
        table.sort(runtimes)
        if #assets > 0 or #runtimes > 0 then
            doc[#doc + 1] = { gap = 6 }
            doc[#doc + 1] = { text = tr("components_plan_dependencies"), font = FONT.body, bold = true, color = fg }
        end
        for _, name in ipairs(runtimes) do
            local key = name == "drum" and "components_plan_runtime_drum" or "components_plan_runtime_main"
            doc[#doc + 1] = { text = tr(key), font = FONT.small, color = muted, indent = 6 }
        end
        for _, name in ipairs(assets) do
            local asset = plan.assets[name]
            local key = asset.state == "ok" and "components_plan_asset_reuse"
                or ({bundled = "components_plan_asset_bundled", ["local"] = "components_source_folder",
                     download = "components_source_download"})[asset.source] or "components_plan_unknown"
            local owners = {}
            for _, owner in ipairs(asset.owners or {}) do owners[#owners + 1] = componentName(owner) end
            doc[#doc + 1] = { kv = true, label = name .. " · " .. table.concat(owners, ", "), value = tr(key),
                labelColor = muted, valueColor = fg, indent = 6 }
        end
        if external then
            doc[#doc + 1] = { gap = 6 }
            doc[#doc + 1] = { text = tr("components_platform_note"), font = FONT.caption, color = muted }
        end
        return doc
    end

    local function componentDocument(id, fg, muted, faint)
        local doc = {}
        local isPlusComp = (id == "vocals_hq" or id == "vocal_dereverb")
        local policyTag = tr("components_source_download")
        doc[#doc + 1] = { text = componentName(id) .. "  ·  " .. policyTag, font = FONT.title, bold = true, color = fg }
        doc[#doc + 1] = { text = tr("components_" .. id .. "_description"), color = fg }
        doc[#doc + 1] = { gap = 3 }
        doc[#doc + 1] = { text = tr("components_uses") .. ": " .. tr("components_" .. id .. "_uses"), color = muted }
        doc[#doc + 1] = { text = tr("components_benefits") .. ": " .. tr("components_" .. id .. "_benefits"), color = muted }
        doc[#doc + 1] = { text = tr("components_limits") .. ": " .. tr("components_" .. id .. "_limits"), color = muted }
        if isPlusComp then
            doc[#doc + 1] = { text = tr("components_" .. id .. "_credit"), font = FONT.caption, color = muted }
        end
        local est = view and view.estimates and view.estimates[id]
        local row = view and view.readiness and view.readiness[id]
        doc[#doc + 1] = { gap = 5 }
        if est then
            doc[#doc + 1] = { kv = true, label = tr("components_download"), value = sizeOrUnknown(est.download_bytes),
                labelColor = faint, valueColor = fg, font = FONT.small }
            doc[#doc + 1] = { kv = true, label = tr("components_local_bytes"), value = sizeOrUnknown(est.local_bytes or 0),
                labelColor = faint, valueColor = fg, font = FONT.small }
            doc[#doc + 1] = { kv = true, label = tr("components_storage"), value = sizeOrUnknown(est.model_bytes),
                labelColor = faint, valueColor = fg, font = FONT.small }
            if isPlusComp and not external then
                doc[#doc + 1] = { kv = true, label = tr("components_source"), value = source or tr("components_source_online"),
                    labelColor = faint, valueColor = fg, font = FONT.small }
            end
        end
        if row then
            local verdict = model.componentVerdict(view, id, selected[id] and true or false, effectiveBackend())
            local cls = model.CLASS[verdict.class] or model.CLASS.unknown
            doc[#doc + 1] = { kv = true, label = tr("components_installed_label"), value = tr(cls.key),
                labelColor = faint, valueColor = tone(cls.tone), font = FONT.small }
            if row.models_total then
                doc[#doc + 1] = { kv = true, label = tr("components_models_verified"),
                    value = tostring(row.models_verified or 0) .. " / " .. tostring(row.models_total),
                    labelColor = faint, valueColor = fg, font = FONT.small }
            end
            local runtimeDetails = row.runtime_details or {}
            local cpuLine = backendStateText(row, "cpu")
            if runtimeDetails.cpu then cpuLine = cpuLine .. " (" .. tostring(runtimeDetails.cpu) .. ")" end
            doc[#doc + 1] = { kv = true, label = "CPU", value = cpuLine, labelColor = faint, valueColor = fg, font = FONT.small }
            if contains(supportedBackends(), "directml") then
                local dmlLine = backendStateText(row, "directml")
                if runtimeDetails.directml then dmlLine = dmlLine .. " (" .. tostring(runtimeDetails.directml) .. ")" end
                doc[#doc + 1] = { kv = true, label = "DirectML", value = dmlLine, labelColor = faint, valueColor = fg, font = FONT.small }
            end
            if contains(supportedBackends(), "cuda") then
                local cudaLine = backendStateText(row, "cuda")
                if runtimeDetails.cuda then cudaLine = cudaLine .. " (" .. tostring(runtimeDetails.cuda) .. ")" end
                doc[#doc + 1] = { kv = true, label = tr("components_backend_cuda_label"), value = cudaLine, labelColor = faint, valueColor = fg, font = FONT.small }
            end
            if contains(supportedBackends(), "rocm") then
                local gpuLine = backendStateText(row, "rocm")
                if runtimeDetails.rocm then gpuLine = gpuLine .. " (" .. tostring(runtimeDetails.rocm) .. ")" end
                doc[#doc + 1] = { kv = true, label = "ROCm", value = gpuLine, labelColor = faint, valueColor = fg, font = FONT.small }
            end
            if contains(supportedBackends(), "mps") then
                local mpsLine = backendStateText(row, "mps")
                if runtimeDetails.mps then mpsLine = mpsLine .. " (" .. tostring(runtimeDetails.mps) .. ")" end
                doc[#doc + 1] = { kv = true, label = tr("components_runtime_mps") or "Apple MPS", value = mpsLine, labelColor = faint, valueColor = fg, font = FONT.small }
            end
            if type(row.invalid) == "table" and #row.invalid > 0 then
                doc[#doc + 1] = { text = tr("components_st_models_invalid") .. ": " .. table.concat(row.invalid, ", "),
                    font = FONT.small, color = tone("bad") }
            end
            if type(row.missing) == "table" and #row.missing > 0 then
                doc[#doc + 1] = { text = tr("components_st_models_missing") .. ": " .. table.concat(row.missing, ", "),
                    font = FONT.small, color = tone("caution") }
            end
        else
            -- Without a check of its own the screen says what will happen, not that it is still checking.
            doc[#doc + 1] = { text = tr(inspects and "components_status_checking" or platformNote), color = muted, font = FONT.small }
        end
        return doc
    end

    local function diagnosticsDocument(fg, muted, faint)
        local doc = {}
        doc[#doc + 1] = { text = tr("components_diagnostics_title"), font = FONT.body, bold = true, color = fg }
        doc[#doc + 1] = { text = "CPU · host processor", font = FONT.small, color = muted }
        for _, dev in ipairs(view and view.hardware or {}) do
            doc[#doc + 1] = { text = (deviceTooltip(dev, tr):gsub("\n", "   |   ")), font = FONT.small, color = muted }
        end
        local paths = (view and view.paths) or {}
        local rtBase = paths.runtime_base or ctx.runtimeBase or ""
        local mCache = paths.model_cache or ctx.modelCacheDir or ""
        local wcRoot = paths.wheelcache or ""
        local wc = view and view.wheelcache
        local wcBytes = wc and tonumber(wc.cached_bytes) or 0
        local wcStatus = wc and wc.estimate_status or nil
        local logPath = paths.log_file or (rtBase ~= "" and (rtBase .. "/logs/components.log") or "")
        if rtBase ~= "" then doc[#doc + 1] = { text = "Runtime: " .. tostring(rtBase), font = FONT.small, color = faint } end
        if mCache ~= "" then doc[#doc + 1] = { text = "Models: " .. tostring(mCache), font = FONT.small, color = faint } end
        if wcRoot ~= "" then
            local wcSummaryText = (wcStatus == "unknown") and tr("components_plan_unknown") or formatSize(wcBytes, tr)
            if wc and wc.integrity_verified == false and wcStatus ~= "empty" and wcStatus ~= "unknown" then
                wcSummaryText = wcSummaryText .. " · " .. tr("components_wheelcache_estimated")
            end
            doc[#doc + 1] = { text = "Wheelcache: " .. tostring(wcRoot) .. " (" .. wcSummaryText .. ")",
                font = FONT.small, color = faint }
        end
        if logPath ~= "" then doc[#doc + 1] = { text = "Log: " .. tostring(logPath), font = FONT.small, color = faint } end
        doc[#doc + 1] = { text = tr("components_details_log_hint"), font = FONT.caption, color = muted }
        doc[#doc + 1] = { gap = 8 }
        doc[#doc + 1] = { text = tr("components_activity_title"), font = FONT.body, bold = true, color = fg }
        if #activity.lines == 0 then
            doc[#doc + 1] = { text = tr("components_activity_empty"), font = FONT.small, color = muted }
        end
        for _, line in ipairs(activity.lines) do
            local col, bold = muted, false
            if line.kind == "error" then col, bold = tone("bad"), true
            elseif line.kind == "ok" then col, bold = tone("ok"), true
            elseif line.kind == "run" then col, bold = ctx.color("accent", {0.4, 0.6, 0.9}), true
            elseif line.kind == "info" then col = fg end
            local text = line.text
            if (line.repeats or 1) > 1 then text = text .. "  ×" .. tostring(line.repeats) end
            doc[#doc + 1] = { text = text, font = FONT.mono, mono = true, color = col, bold = bold,
                indent = (line.kind == "detail") and 10 or 0 }
        end
        return doc
    end

    -- Opaque cover painted over scrolled content under the fixed header/bottom bars.
    local function paintBackdrop(y0, y1, w, h, utility, appBg)
        local height = y1 - y0
        if height <= 0 then return end
        if utility then
            gfx.set(appBg[1], appBg[2], appBg[3], 1)
            gfx.rect(0, y0, w, height, 1)
            return
        end
        local topCol = ctx.color("bgGradientTop", (THEME and THEME.bgGradientTop) or appBg)
        local botCol = ctx.color("bgGradientBottom", (THEME and THEME.bgGradientBottom) or appBg)
        local bands = math.max(1, math.ceil(height / S(12)))
        local bandH = math.ceil(height / bands)
        for b = 0, bands - 1 do
            local yy = y0 + b * bandH
            local t = math.max(0, math.min(1, yy / math.max(1, h)))
            local c = mixColor(topCol, botCol, t)
            gfx.set(c[1], c[2], c[3], 1)
            gfx.rect(0, yy, w, bandH + 1, 1)
        end
        local veil = isThemeLightMode() and {1, 1, 1, 0.42} or {0, 0, 0, 0.36}
        if okBg and SETTINGS and SETTINGS.visualFX ~= false then
            gfx.set(veil[1], veil[2], veil[3], veil[4])
            gfx.rect(0, y0, w, height, 1)
        end
    end

    local function drawConfirmation(w, h, fg, muted, faint, cardBg, border, panelBg)
        -- Dim everything behind; the dialog owns all input while it is open.
        gfx.set(0, 0, 0, isThemeLightMode() and 0.38 or 0.58)
        gfx.rect(0, 0, w, h, 1)
        buttons = {}
        currentClip = nil
        local dw = math.min(w - S(40), S(640))
        local pad = S(18)
        local innerW = dw - pad * 2

        local doc = {}
        doc[#doc + 1] = { text = confirmState.title, font = FONT.title, bold = true, color = fg }
        doc[#doc + 1] = { gap = 4 }
        doc[#doc + 1] = { text = tr("components_confirm_affects"), font = FONT.small, bold = true, color = muted }
        if #confirmState.lines == 0 and #confirmState.removals == 0 then
            doc[#doc + 1] = { text = tr("components_plan_nothing"), color = fg, indent = 6 }
        end
        for _, line in ipairs(confirmState.lines) do
            doc[#doc + 1] = { kv = true, label = line.name, value = line.action, labelColor = fg,
                valueColor = tone("neutral"), indent = 6 }
        end
        if confirmState.backend then
            doc[#doc + 1] = { kv = true, label = tr("components_confirm_backend"), value = confirmState.backend,
                labelColor = muted, valueColor = fg, font = FONT.small }
        end
        if confirmState.source then
            doc[#doc + 1] = { text = tr("components_confirm_source") .. ": " .. tostring(confirmState.source),
                font = FONT.small, color = muted }
        end
        if #(confirmState.downloadSources or {}) > 0 then
            doc[#doc + 1] = { text = tr("components_download_from") .. ": " .. table.concat(confirmState.downloadSources, ", "),
                font = FONT.small, color = muted }
        end
        for _, row in ipairs(confirmState.rows) do
            if row.group == "acquire" then
                local value, known = planRowValue(row)
                doc[#doc + 1] = { kv = true, label = tr("components_plan_" .. row.id), value = value,
                    labelColor = muted, valueColor = known and fg or tone("caution"), font = FONT.small }
            end
        end
        if #confirmState.removals > 0 then
            doc[#doc + 1] = { text = tr("components_confirm_remove_note") .. " " .. table.concat(confirmState.removals, ", "),
                font = FONT.small, color = tone("caution") }
        end
        doc[#doc + 1] = { gap = 4 }
        doc[#doc + 1] = { text = confirmState.consequence or tr("components_confirm_consequence"), font = FONT.small, color = fg }

        -- Measure first so the dialog is as tall as its content (clamped to window).
        local contentH = renderDoc(doc, -10000, -10000, innerW, 10000, 10001, 0)
        local btnH = S(36)
        local dh = math.min(h - S(30), contentH + pad * 2 + btnH + S(14))
        local dx = math.floor((w - dw) / 2)
        local dy = math.floor((h - dh) / 2)
        surf.drawThemeSurfaceBox(dx, dy, dw, dh, panelBg, border, 1, 1, S(8), 2, 1, "card")
        renderDoc(doc, dx + pad, dy + pad, innerW, dy + pad, dy + dh - pad - btnH - S(8), 0)

        local bw = math.floor((innerW - S(12)) / 2)
        local by = dy + dh - pad - btnH + S(6)
        drawPillControl("confirm_cancel", tr("components_confirm_cancel"), dx + pad, by, bw, btnH - S(6), "secondary",
            focus == 1, confirmCancel, nil, tr("components_confirm_cancel"))
        drawPillControl("confirm_go", tr("components_confirm_go"), dx + pad + bw + S(12), by, bw, btnH - S(6), "primary",
            focus == 2, confirmStart, nil, tr("components_confirm_go"))
    end

    local lastWindowW, lastWindowH
    local function tick()
        local ch = gfx.getchar()
        if ch < 0 then
            if not job or job.action ~= "apply" then
                close()
                return
            end
            -- Native close can already have removed the client area. Keep the
            -- owned worker and its controller alive until Apply completes.
            gfx.init(windowTitle or setupTitle(), lastWindowW or 1040, lastWindowH or 780)
        end
        if ch == 27 then
            if confirmState then confirmCancel() else close() end
        end
        if closed then return end

        poll()

        -- Live title follows the language immediately.
        local wantedTitle = setupTitle()
        if wantedTitle ~= windowTitle then
            local firstTitle = windowTitle == nil
            windowTitle = wantedTitle
            if not firstTitle then
                local dockState = (type(gfx.dock) == "function") and gfx.dock(-1) or 0
                gfx.init(wantedTitle, gfx.w, gfx.h, tonumber(dockState) or 0)
            end
        end

        GUI.uiClickedThisFrame = false
        GUI.tooltip = nil

        local w, h = gfx.w or 1040, gfx.h or 780
        lastWindowW, lastWindowH = w, h
        uiScale = model.windowScale(w / userScale, h / userScale, #ids) * userScale
        local mx, my = gfx.mouse_x or -1, gfx.mouse_y or -1
        local mouseDown = (gfx.mouse_cap & 1) == 1
        local rightDown = (gfx.mouse_cap & 2) == 2
        local utility = type(isThemeUtilityMode) == "function" and isThemeUtilityMode()
        local locked = confirmState ~= nil
        local ctrlMouseDown = mouseDown and not locked
        local ctrlRightDown = rightDown and not locked

        -- 1. Window background.
        local appBg = ctx.color("appBg", (THEME and THEME.bg) or {0.16, 0.16, 0.18})
        if utility then
            gfx.set(appBg[1], appBg[2], appBg[3], 1)
            gfx.rect(0, 0, w, h, 1)
        else
            local topCol = ctx.color("bgGradientTop", (THEME and THEME.bgGradientTop) or appBg)
            local botCol = ctx.color("bgGradientBottom", (THEME and THEME.bgGradientBottom) or appBg)
            local bands = 24
            local bandH = math.ceil(h / bands)
            for b = 0, bands - 1 do
                local t = b / math.max(1, bands - 1)
                local c = mixColor(topCol, botCol, t)
                gfx.set(c[1], c[2], c[3], 1)
                gfx.rect(0, b * bandH, w, bandH + 1, 1)
            end
            if okBg and type(uiBackgrounds) == "table" and SETTINGS and SETTINGS.visualFX ~= false and type(gfx.circle) == "function" then
                local normStemCols = {}
                for i = 1, 4 do
                    local sc = STEM_BORDER_COLORS[i] or DEFAULT_STEM_COLORS[i]
                    normStemCols[i] = {sc[1] / 255, sc[2] / 255, sc[3] / 255}
                end
                uiBackgrounds.drawWelcomeBackground({
                    w = w, h = h, contentY = S(48), contentH = h - S(96), textOffsetY = 0,
                    stemColors = normStemCols, PS = S, helpStartTime = openedAt, SETTINGS = SETTINGS,
                })
                local veil = isThemeLightMode() and {1, 1, 1, 0.42} or {0, 0, 0, 0.36}
                gfx.set(veil[1], veil[2], veil[3], veil[4])
                gfx.rect(0, 0, w, h, 1)
            end
            drawStemBorderBar(0, 0, w, S(3))
        end

        buttons = {}
        currentClip = nil
        local pad = S(14)
        local contentW = w - pad * 2

        local fg = ctx.color("textPrimary", (THEME and THEME.text) or {0.92, 0.92, 0.95})
        local muted = ctx.color("textSecondary", (THEME and THEME.textDim) or {0.70, 0.70, 0.74})
        local faint = ctx.color("textMuted", (THEME and THEME.textHint) or {0.52, 0.52, 0.56})
        local cardBg = ctx.color("cardBg", (THEME and THEME.inputBg) or {0.12, 0.12, 0.14})
        local panelBg = ctx.color("panelBg", (THEME and THEME.bg) or {0.16, 0.17, 0.19})
        local border = ctx.color("border", (THEME and THEME.border) or {0.46, 0.46, 0.50})
        local cardRadius = surf.getThemeRadius(S, 6)
        local borderW = surf.getThemeBorderWeight(nil, 1)

        -- Fixed bands: header on top; status + actions + footer at the bottom.
        local geometry = model.GEOMETRY
        local headerH = S(geometry.header)
        local needsExpandedStatus = lastOutcome and (lastOutcome.kind == "error" or lastOutcome.retryable
            or lastOutcome.key == "components_replan_required")
        if not job and not needsExpandedStatus then
            local message = lastOutcome and outcomeText(lastOutcome) or computeIdleMessage()
            setFont(S(FONT.body), true)
            needsExpandedStatus = #model.wrapText(message, contentW - S(28), measure) > 1
        end
        local statusH = S(job and geometry.statusActive
            or (needsExpandedStatus and geometry.statusError or geometry.status))
        local btnRowH = S(geometry.actions)
        local recBackend = recommendedBackend()
        local gpuShort = qualifiedGpuLabel()
        local recText = backendDisplayName(recBackend) .. (recBackend == "rocm" and gpuShort and (" (" .. gpuShort .. ")") or "")
        local effBackend = effectiveBackend()
        local curText = backendMode == "auto"
            and (tr("components_runtime_auto") .. " → " .. backendDisplayName(effBackend))
            or backendDisplayName(backendMode)
        local plan = (planCurrent and view.plan) or {}
        local est = (planCurrent and view.storage_estimate) or {}
        local selCount = 0
        for _, id in ipairs(ids) do
            if selected[id] then selCount = selCount + 1 end
        end
        local acquire = sizeOrUnknown(tonumber(plan.download_bytes))
        local showRuntime = est.runtime_needed and not runtimeOnlyIfNeeded()
        if showRuntime then
            acquire = acquire .. " + " .. tr("components_plan_download_runtime") .. ": "
                .. sizeOrUnknown(est.runtime_download_unknown and nil or tonumber(est.runtime_download_bytes))
        end
        local row1Left = tr("components_current_selection") .. ": " .. tostring(selCount) .. "/" .. tostring(#ids) ..
            " · " .. tr("components_backend") .. ": " .. curText
        local row1Right = tr("components_plan_acquire") .. ": " .. acquire
        local row2Left = tr("components_recommended") .. ": " .. recText
        local row2Right = tr("components_plan_storage") .. ": " .. sizeOrUnknown(tonumber(est.model_storage_delta_bytes or plan.model_bytes))
        if showRuntime then
            row2Right = row2Right .. " (+ " .. tr("components_plan_installed_runtime") .. ": " .. tr("components_plan_unknown") .. ")"
        end

        local footerFont = math.max(12, S(FONT.small))
        setFont(footerFont, false)
        local footer1 = uiDraw.measureFooterRow(row1Left, row1Right, contentW, S(12))
        local footer2 = uiDraw.measureFooterRow(row2Left, row2Right, contentW, S(12))
        local footer2Scrolled = uiDraw.measureFooterRow(tr("components_min_size_note"), row2Right, contentW, S(12))
        local footerH = math.max(S(geometry.footer),
            footer1.height + math.max(footer2.height, footer2Scrolled.height) + S(10))
        local bottomH = statusH + btnRowH + S(9) + footerH
        local midTop, midBot = headerH, h - bottomH
        local clip = { top = midTop, bot = midBot }

        -- 2. Scrollable middle page (hardware card, component rows, Details/Plan/Activity).
        scrollbarActive = false
        local wheel = gfx.mouse_wheel or 0
        local wheelDelta = wheel - lastWheel
        lastWheel = wheel
        local cursor = midTop + S(4) - pageScroll
        currentClip = clip

        local hwCardH = S(geometry.hardware)
        local hwY0 = cursor
        surf.drawThemeSurfaceBox(pad, hwY0, contentW, hwCardH, cardBg, border, 0.94, 0.85, cardRadius, borderW, 0.65, "card")
        local leftPaneW = inspects and math.floor(contentW * 0.58) or (contentW - S(20))
        local hwX = pad + S(12)
        local hwY = hwY0 + S(7)
        drawSectionHeader(tr("components_hardware") .. ":", hwX, hwY, leftPaneW, tr("components_tooltip_hardware"))

        local chipX = hwX
        local chipY = hwY + S(FONT.caption + 5)
        local chipH = S(24)
        local function drawHwChip(chipLabel, qualified, chipTip)
            setFont(S(FONT.small), qualified)
            local font = S(FONT.small)
            local remaining = hwX + leftPaneW - S(6) - chipX
            if remaining <= S(12) then return end
            local fitted, tw, usedFont = uiDraw.fitTextToBox(chipLabel, remaining - S(10), font, 11)
            setFont(usedFont, qualified)
            local cw = math.min(remaining, math.max(tw, measure(fitted)) + S(10))
            local fill = qualified and mixColor(cardBg, {0.20, 0.62, 0.36}, 0.28) or panelBg
            local bcol = qualified and tone("ok") or border
            surf.drawThemeSurfaceBox(chipX, chipY, cw, chipH, fill, bcol, 0.95, 0.9, utility and 0 or S(4), 1, 0, "button")
            gfx.set(fg[1], fg[2], fg[3], 1)
            gfx.x = chipX + S(5)
            gfx.y = chipY + math.floor((chipH - textHeight(usedFont)) / 2)
            gfx.drawstr(fitted)
            setHoverTooltip(chipX, chipY, cw, chipH, chipTip)
            chipX = chipX + cw + S(6)
        end

        drawHwChip("CPU", false, tr("components_hardware_cpu"))
        for _, dev in ipairs(view and view.hardware or {}) do
            -- Windows names the backend per card, and only one of them is used.
            local isQual = usesRocm(dev) or dev.cuda_qualified == true
                or ((dev.backend == "directml" or dev.backend == "cuda") and dev.backend == view.recommended_backend)
            drawHwChip(deviceDisplayName(dev), isQual, deviceTooltip(dev, tr))
        end

        if inspects then
            local rtX = pad + leftPaneW + S(14)
            local rtW = contentW - leftPaneW - S(26)
            drawSectionHeader(tr("components_section_runtime"), rtX, hwY, rtW, tr("components_tooltip_runtime_section"))
            local modes = supportedBackends()
            local gap = S(6)
            local optW = math.floor((rtW - gap * (#modes - 1)) / #modes)
            local optY = hwY + S(FONT.caption + 5)
            local optH = S(28)
            for idx, mode in ipairs(modes) do
                local ox = rtX + (idx - 1) * (optW + gap)
                local optLabel, optTip
                if mode == "auto" then
                    optLabel = tr("components_runtime_auto")
                    optTip = tr("components_tooltip_runtime_auto") .. "\n" .. tr("components_recommended") .. ": " .. recText
                elseif mode == "cuda" then
                    optLabel = tr("components_backend_cuda_label")
                    optTip = tr("components_backend_cuda_tooltip")
                    for _, dev in ipairs(view and view.hardware or {}) do
                        if dev.cuda_qualified then
                            optTip = deviceTooltip(dev, tr)
                            break
                        end
                    end
                elseif mode == "directml" then
                    optLabel = tr("components_runtime_directml")
                    optTip = tr("components_tooltip_runtime_directml")
                elseif mode == "rocm" then
                    optLabel = tr("components_runtime_rocm")
                    optTip = tr("components_tooltip_runtime_rocm")
                    for _, dev in ipairs(view and view.hardware or {}) do
                        if usesRocm(dev) then
                            optTip = optTip .. "\n\n" .. deviceTooltip(dev, tr)
                            break
                        end
                    end
                elseif mode == "mps" then
                    optLabel = tr("components_runtime_mps") or "Apple MPS"
                    optTip = tr("components_tooltip_runtime_mps") or "Use Apple Silicon GPU acceleration (Metal / MPS)."
                    for _, dev in ipairs(view and view.hardware or {}) do
                        if dev.vendor == "apple" and dev.mps_available == true then
                            optTip = optTip .. "\n\n" .. deviceTooltip(dev, tr)
                            break
                        end
                    end
                else
                    optLabel = tr("components_runtime_cpu")
                    optTip = tr("components_tooltip_runtime_cpu")
                end
                local nextFocus = #buttons + 1
                drawRadioOption("runtime_" .. mode, optLabel, backendMode == mode, ox, optY, optW, optH,
                    focus == nextFocus, function()
                        if not job and backendMode ~= mode then
                            backendMode = mode
                            clearStatusAfterUserChange()
                            launch("plan", false)
                        end
                    end, optTip)
            end
        end

        cursor = cursor + hwCardH + S(6)

        -- Component rows: selection (left), installation state (middle), Details (right).
        local toggleW = math.floor(contentW * 0.31)
        local detailsBtnW = S(73)
        local statusX = pad + toggleW + S(8)
        local statusW = contentW - toggleW - detailsBtnW - S(18)
        local detailsBtnX = pad + contentW - detailsBtnW

        drawSectionHeader(tr("components_section_list"), pad, cursor, toggleW, nil)
        drawSectionHeader(tr("components_section_status"), statusX, cursor, statusW, nil)
        cursor = cursor + S(geometry.section)

        local rowGap = S(geometry.rowGap)
        for rowIdx, id in ipairs(ids) do
            local mandatory = id == "normal_stems"
            local rowState = view and view.readiness and view.readiness[id]
            local isSel = selected[id] and true or false
            local policy = tr("components_source_download")
            local caption = (mandatory and tr("components_required") or tr("components_optional"))
                .. " · " .. (isSel and tr("components_sel_on") or tr("components_sel_off"))
            local toggleTip = (mandatory and tr("components_tooltip_toggle_required") or tr("components_tooltip_toggle_optional"))
                .. "\n" .. policy
            if external then toggleTip = tr("components_platform_note") end
            local verdict = model.componentVerdict(view, id, isSel, effectiveBackend())
            if not inspects and ctx.platformNeedsInstall and ctx.platformNeedsInstall() then
                verdict = { class = "not_installed" }
            end
            local cls = model.CLASS[verdict.class] or model.CLASS.unknown
            local verdictText = tr(cls.key)
            local item = planCurrent and plannedAction(id, verdict)
            local chipText = item and plannedActionLabel(item, true) or nil
            local textX = statusX + S(23)
            local captionFont = math.max(11, S(FONT.caption))
            local titleFont = math.max(12, S(FONT.body))

            setFont(captionFont, true)
            local chipW = chipText and math.min(measure(chipText) + S(13), math.floor(statusW * 0.39)) or 0
            local chipX2 = statusX + statusW - chipW - S(6)
            local textW = math.max(S(20), chipX2 - textX - (chipText and S(7) or 0))
            setFont(titleFont, true)
            local titles = model.wrapText(verdictText, textW, measure)
            local titleLineH = textHeight(titleFont)

            local subStatus
            if rowState then
                local parts = { "CPU: " .. backendStateText(rowState, "cpu") }
                if contains(supportedBackends(), "directml") then
                    parts[#parts + 1] = "DirectML: " .. backendStateText(rowState, "directml")
                end
                if contains(supportedBackends(), "cuda") then
                    parts[#parts + 1] = backendDisplayName("cuda") .. ": " .. backendStateText(rowState, "cuda")
                end
                if contains(supportedBackends(), "rocm") then
                    parts[#parts + 1] = "ROCm: " .. backendStateText(rowState, "rocm")
                end
                if contains(supportedBackends(), "mps") then
                    parts[#parts + 1] = (tr("components_runtime_mps") or "Apple MPS") .. ": " .. backendStateText(rowState, "mps")
                end
                local est = view and view.estimates and view.estimates[id]
                if rowState.models_ready then
                    parts[#parts + 1] = tr("components_models_verified")
                elseif est and (est.local_bytes or 0) > 0 then
                    parts[#parts + 1] = formatSize(est.local_bytes, tr) .. " " .. inSentence(tr("components_local_bytes"))
                elseif est and (est.download_bytes or 0) > 0 then
                    parts[#parts + 1] = formatSize(est.download_bytes, tr) .. " " .. inSentence(tr("components_download"))
                end
                -- Name what blocks the component here: the Details page needs scrolling to show it.
                local reason = verdict.class == "unverified" and rowState.runtime_details
                    and rowState.runtime_details[model.componentBackend(view, id, effectiveBackend())]
                if reason and (reason:find("^component_") or reason == "runtime_check_timeout") then
                    parts[#parts + 1] = reason
                end
                subStatus = table.concat(parts, " · ")
            elseif job then
                subStatus = tr("components_status_checking")
            end
            setFont(captionFont, false)
            local subtitles = subStatus and model.wrapText(subStatus, textW, measure) or {}
            local subLineH = textHeight(captionFont)
            local textH = #titles * titleLineH + #subtitles * subLineH
            -- The planned action wraps inside its box; German ones do not fit on one line.
            setFont(captionFont, true)
            local chipLines = chipText and model.wrapText(chipText, chipW - S(8), measure) or {}
            local chipH = math.max(S(21), #chipLines * subLineH + S(6))
            local rowH = math.max(S(geometry.row), textH + S(8), titleLineH + subLineH + S(6),
                chipText and (chipH + S(6)) or 0)
            drawComponentToggle(rowIdx, id, componentName(id), caption, isSel, mandatory,
                pad, cursor, toggleW, rowH, focus == (#buttons + 1), toggleTip)
            registerTarget("component_" .. id, pad, cursor, toggleW, rowH, function()
                if not mandatory and not job and ctx.canApply then
                    selected[id] = not selected[id]
                    clearStatusAfterUserChange()
                    viewMode = "plan"
                    scroll = 0
                    launch("plan", false)
                else
                    details, viewMode, scroll = id, "component", 0
                end
            end, nil, toggleTip)

            surf.drawThemeSurfaceBox(statusX, cursor, statusW, rowH, cardBg, border, 0.88, 0.72,
                utility and 0 or S(4), 1, 0, "card")
            local ty = cursor + math.floor((rowH - textH) / 2)
            drawMarker(cls.marker, statusX + S(12), ty + math.floor(titleLineH / 2), S(5), tone(cls.tone))
            setFont(titleFont, true)
            gfx.set(fg[1], fg[2], fg[3], 1)
            for _, line in ipairs(titles) do
                gfx.x, gfx.y = textX, ty
                gfx.drawstr(line)
                ty = ty + titleLineH
            end
            setFont(captionFont, false)
            gfx.set(muted[1], muted[2], muted[3], 1)
            for _, line in ipairs(subtitles) do
                gfx.x, gfx.y = textX, ty
                gfx.drawstr(line)
                ty = ty + subLineH
            end

            if chipText then
                local chipY2 = cursor + math.floor((rowH - chipH) / 2)
                local actTone = tone((item.action == "remove") and "caution"
                    or ((verdict.class == "models_invalid" or verdict.class == "verification_failed") and "bad" or "neutral"))
                if item.action == "keep" or item.action == "unsupported" then actTone = tone("muted") end
                surf.drawThemeSurfaceBox(chipX2, chipY2, chipW, chipH, panelBg, actTone, 0.95, 1,
                    utility and 0 or S(4), 1, 0, "button")
                setFont(captionFont, true)
                gfx.set(fg[1], fg[2], fg[3], 1)
                local chipTextY = chipY2 + math.floor((chipH - #chipLines * subLineH) / 2)
                for _, line in ipairs(chipLines) do
                    gfx.x = chipX2 + math.floor((chipW - measure(line)) / 2)
                    gfx.y = chipTextY
                    gfx.drawstr(line)
                    chipTextY = chipTextY + subLineH
                end
            end
            setHoverTooltip(statusX, cursor, statusW, rowH,
                table.concat({verdictText, subStatus or "", chipText or ""}, "\n"))

            local detailActive = viewMode == "component" and (details == id)
            local detailFocusIdx = #buttons + 1
            drawRadioOption("details_" .. id, tr("components_details"), detailActive,
                detailsBtnX, cursor + math.floor((rowH - S(27)) / 2), detailsBtnW, S(27), focus == detailFocusIdx, function()
                    if viewMode == "component" and details == id then
                        viewMode = "plan"
                    else
                        details, viewMode = id, "component"
                    end
                    scroll = 0
                end, tr("components_tooltip_details"))

            cursor = cursor + rowH + rowGap

            -- CUDA DrumSep is an optional runtime: an explicit choice, offered only with the CUDA main runtime.
            if id == "drum_separation" and ctx.canApply and isSel and effectiveBackend() == "cuda"
                and contains(supportedBackends(), "cuda") then
                local choice = drumRuntime or (view and view.drum_runtime) or "cpu"
                local optH = S(27)
                drawRadioOption("drum_runtime_cuda", tr("components_drum_runtime_cuda"), choice == "cuda",
                    statusX, cursor, statusW, optH, focus == (#buttons + 1), function()
                        if not job then
                            drumRuntime = (choice == "cuda") and "cpu" or "cuda"
                            clearStatusAfterUserChange()
                            viewMode = "plan"
                            scroll = 0
                            launch("plan", false)
                        end
                    end, tr("components_tooltip_drum_runtime_cuda"))
                cursor = cursor + optH + rowGap
            end
        end

        -- The document uses the remaining height, with page fallback on very short clients.
        local panelTop = cursor + S(2)
        local naturalPanelTop = panelTop + pageScroll
        local remaining = midBot - naturalPanelTop - S(8)
        local panelH = math.max(S(model.GEOMETRY.detailsMin), remaining)
        local pageContentBottom = naturalPanelTop + panelH
        pageMax = math.max(0, math.floor(pageContentBottom + S(8) - midBot))
        -- Tabs
        local tabH = S(27)
        local tabs = {
            { id = "plan", label = tr("components_plan_title") },
            { id = "component", label = tr("components_details") .. ": " .. componentName(details) },
            { id = "diagnostics", label = tr("components_diagnostics") },
        }
        local tabW = math.floor((contentW - S(12)) / 3)
        for i, tab in ipairs(tabs) do
            local tx = pad + (i - 1) * (tabW + S(6))
            drawRadioOption("tab_" .. tab.id, tab.label, viewMode == tab.id, tx, panelTop, tabW, tabH,
                focus == (#buttons + 1), function()
                    viewMode = tab.id
                    scroll = 0
                    if tab.id == "diagnostics" then stickLog = true end
                end, nil)
        end
        local boxTop = panelTop + tabH + S(4)
        local boxH = panelH - tabH - S(4)
        surf.drawThemeSurfaceBox(pad, boxTop, contentW, boxH, cardBg, border, 0.92, 0.80, cardRadius, borderW, 0.6, "card")
        local innerX = pad + S(14)
        local innerW = contentW - S(34)
        local viewTop = boxTop + S(8)
        local viewBot = math.max(viewTop + 1, math.min(boxTop + boxH - S(8), midBot - S(4)))

        local doc
        if viewMode == "diagnostics" then
            doc = diagnosticsDocument(fg, muted, faint)
        elseif viewMode == "component" and details then
            doc = componentDocument(details, fg, muted, faint)
        else
            doc = planDocument(fg, muted)
        end
        local totalH = renderDoc(doc, innerX, viewTop, innerW, -100000, -99999, 0)
        local visibleH = viewBot - viewTop
        panelMax = math.max(0, totalH - visibleH)
        if viewMode == "diagnostics" and #activity.lines ~= logSeen then
            logSeen = #activity.lines
            if stickLog then scroll = panelMax end
        end

        local overPanel = mx >= pad and mx <= pad + contentW and my >= boxTop and my < midBot and my <= boxTop + boxH
        local prevPanelScroll = scroll
        -- Keyboard scrolling: Up/Down line, PageUp/PageDown viewport, Home/End. It goes to the region under the
        -- pointer (outer page when the pointer is on the page outside the panel, otherwise the inner panel when
        -- it overflows, else the page). Never while the confirmation overlay or a lock owns input; only
        -- scrolling keys are consumed (Tab/Enter/Space/Escape keep their meaning).
        local keyRegion
        if not confirmState and not locked then
            local onPageOnly = my >= midTop and my <= midBot and not (overPanel and panelMax > 0)
            if pageMax > 0 and onPageOnly then keyRegion = "page"
            elseif panelMax > 0 then keyRegion = "panel"
            elseif pageMax > 0 then keyRegion = "page" end
        end
        if keyRegion == "panel" then
            local keyScroll = uiDraw.keyboardScroll(ch, scroll, panelMax, S(24), math.max(S(24), math.floor(visibleH * 0.85)))
            if keyScroll then scroll = keyScroll end
        end
        local panelGeom, panelActive
        scroll, panelGeom, panelActive = uiDraw.handleVerticalScrollbar({
            state = panelScrollState,
            scroll = scroll,
            maxScroll = (visibleH > S(16)) and panelMax or 0,
            pageStep = math.max(S(24), math.floor(visibleH * 0.85)),
            wheelHover = overPanel and not pageScrollState.dragging,
            wheelDelta = (wheelDelta ~= 0) and ((wheelDelta > 0 and -1 or 1) * S(34)) or 0,
            track = { x = pad + contentW - S(10), y = viewTop, w = S(5), h = visibleH },
            hitPadX = S(6),
            thumbMinH = S(18),
            contentRatio = visibleH / math.max(1, totalH),
            mx = mx,
            my = my,
            mouseDown = mouseDown,
            wasMouseDown = wasDown,
            locked = locked,
        })
        if panelActive then scrollbarActive = true end
        if viewMode == "diagnostics" and (scroll ~= prevPanelScroll or (overPanel and wheelDelta ~= 0)) then
            stickLog = scroll >= panelMax
        end

        renderDoc(doc, innerX, viewTop, innerW, viewTop, viewBot, scroll)
        if panelGeom then
            local acc = ctx.color("accent", {0.4, 0.6, 0.9})
            uiDraw.drawVerticalScrollbar(panelGeom, border, acc, 0.45, 0.90)
        end

        -- 3. Cover scrolled overflow, then draw fixed bands on top.
        currentClip = nil
        if pageMax > 0 or pageScroll > 0 then
            paintBackdrop(0, midTop, w, h, utility, appBg)
            paintBackdrop(midBot, h, w, h, utility, appBg)
            if not utility then drawStemBorderBar(0, 0, w, S(3)) end
        end
        local trackH = math.max(1, midBot - midTop)
        if keyRegion == "page" then
            local keyScroll = uiDraw.keyboardScroll(ch, pageScroll, pageMax, S(24), math.max(S(24), math.floor(trackH * 0.85)))
            if keyScroll then pageScroll = keyScroll end
        end
        local overMid = my >= midTop and my <= midBot and not (overPanel and panelMax > 0) and not panelScrollState.dragging
        local pageGeom, pageActive
        pageScroll, pageGeom, pageActive = uiDraw.handleVerticalScrollbar({
            state = pageScrollState,
            scroll = pageScroll,
            maxScroll = pageMax,
            pageStep = math.max(S(24), math.floor(trackH * 0.85)),
            wheelHover = overMid,
            wheelDelta = (wheelDelta ~= 0) and ((wheelDelta > 0 and -1 or 1) * S(34)) or 0,
            track = { x = w - S(7), y = midTop, w = S(5), h = trackH },
            hitPadX = S(6),
            thumbMinH = S(24),
            contentRatio = trackH / math.max(1, trackH + pageMax),
            mx = mx,
            my = my,
            mouseDown = mouseDown,
            wasMouseDown = wasDown,
            locked = locked,
        })
        if pageActive then scrollbarActive = true end
        if pageGeom then
            local acc = ctx.color("accent", {0.4, 0.6, 0.9})
            uiDraw.drawVerticalScrollbar(pageGeom, border, acc, 0.45, 0.90)
        end

        -- Header: branding, theme preset, shared top-right controls.
        drawHeaderBranding(w, S(6))
        local themeBtnLabel = tr("theme_preset") .. ": " .. tostring(ctx.theme())
        setFont(S(FONT.small), false)
        local themeBtnW = math.min(S(230), math.max(S(140), measure(themeBtnLabel) + S(30)))
        drawPillControl("theme_preset", themeBtnLabel, pad, S(8), themeBtnW, S(26), "secondary",
            focus == (#buttons + 1), ctx.cycleTheme, ctx.toggleAppearance, tr("components_tooltip_theme_preset"))

        local topControlHovered = false
        if uiControls and type(uiControls.drawTopRightControls) == "function" then
            local themeSize = math.max(S(18), math.floor(S(24) * 0.9 + 0.5))
            local ucCtx = {
                profile = "help",
                S = S,
                w = w,
                mx = mx, my = my,
                mouseDown = ctrlMouseDown,
                rightMouseDown = ctrlRightDown,
                state = topControlsState,
                controlsOpacity = 1.0,
                themeX = w - themeSize - S(12),
                themeY = S(8),
                themeSize = themeSize,
                setLanguageFn = ctx.setLanguageFn or function() ctx.cycleLanguage() end,
            }
            uiControls.drawTopRightControls(ucCtx)
            topControlHovered = GUI.uiClickedThisFrame and true or false
            if ucCtx.tooltipText and ucCtx.tooltipText ~= "" and not (SETTINGS and SETTINGS.tooltips == false) and not locked then
                GUI.tooltip = ucCtx.tooltipText
                GUI.tooltipX = ucCtx.tooltipX or (mx + S(10))
                GUI.tooltipY = ucCtx.tooltipY or (my + S(15))
            end
        end

        -- 4. Status strip: phase headline, detail line, separate overall/current bars.
        local statusY = midBot + S(2)
        local statusText, statusKind, detailText
        local progState
        if job then
            statusText, progState = phaseText(activeProgress)
            statusKind = "active"
            detailText = (job.action == "apply") and tr("components_overall_running") or nil
            if applyOperation and job.action == "plan" then statusText = outcomeText(lastOutcome) end
        elseif lastOutcome then
            statusText = outcomeText(lastOutcome)
            statusKind = lastOutcome.kind
            if lastOutcome.kind == "error" then
                detailText = tr("components_recovery_hint")
            elseif lastOutcome.retryable then
                detailText = tr("components_reconcile_timeout_hint")
            end
        else
            statusText, statusKind = computeIdleMessage()
        end

        local statusBorder = border
        if statusKind == "error" then statusBorder = tone("bad")
        elseif statusKind == "warning" then statusBorder = tone("caution")
        elseif statusKind == "ready" then statusBorder = tone("ok")
        elseif statusKind == "active" then statusBorder = ctx.color("accent", {0.36, 0.62, 0.92})
        elseif statusKind == "cancelled" then statusBorder = tone("neutral") end
        surf.drawThemeSurfaceBox(pad, statusY, contentW, statusH - S(4), panelBg, statusBorder, 0.96, 1,
            utility and 0 or S(4), 2, 0, "card")

        local textX = pad + S(14)
        local textW = contentW - S(28)
        local bold = (statusKind == "error" or statusKind == "ready" or statusKind == "active"
            or (lastOutcome and lastOutcome.retryable))
        local stCol = fg
        local lines = model.wrapText(statusText, textW, function(s) setFont(S(FONT.body), bold); return measure(s) end)
        local lineY = statusY + S(4)
        local maxLines = (not job and needsExpandedStatus) and 2 or 1
        for i = 1, math.min(#lines, maxLines) do
            local ln = lines[i]
            if i == maxLines and #lines > maxLines then
                ln = uiDraw.fitTextToBox(ln .. " …", textW, S(FONT.body), S(FONT.body))
            end
            setFont(S(FONT.body), bold)
            gfx.set(stCol[1], stCol[2], stCol[3], 1)
            gfx.x, gfx.y = textX, lineY
            gfx.drawstr(ln)
            lineY = lineY + math.floor(S(FONT.body) * 1.3)
        end
        if detailText and not job and #lines < 2 then
            local fitted = uiDraw.fitTextToBox(detailText, textW, S(FONT.small), S(11))
            setFont(S(FONT.small), false)
            gfx.set(muted[1], muted[2], muted[3], 1)
            gfx.x, gfx.y = textX, lineY
            gfx.drawstr(fitted)
        end
        if job then
            local barY = statusY + S(6) + math.floor(S(FONT.body) * 1.3) + S(2)
            local labelW = S(8)
            local half = math.floor((textW - S(16)) / 2)
            local acc = ctx.color("accent", {0.36, 0.64, 0.92})
            local nowC = (os and os.clock and os.clock()) or 0
            local function bar(x, label, fraction, caption)
                setFont(S(FONT.caption), true)
                gfx.set(muted[1], muted[2], muted[3], 1)
                gfx.x, gfx.y = x, barY
                gfx.drawstr(label .. (caption and (" · " .. caption) or ""))
                local by = barY + textHeight(FONT.caption) + S(2)
                local bh = S(7)
                gfx.set(border[1], border[2], border[3], 0.40)
                gfx.rect(x, by, half, bh, 1)
                gfx.set(acc[1], acc[2], acc[3], 0.95)
                if fraction then
                    gfx.rect(x, by, math.max(S(4), math.floor(half * fraction)), bh, 1)
                else
                    local segW = math.max(S(40), math.floor(half * 0.24))
                    local pos = ((nowC - openedAt) * 0.85) % 1.0
                    gfx.rect(x + math.floor((half - segW) * pos), by, segW, bh, 1)
                end
            end
            bar(textX, tr("components_overall_label"), nil, nil)
            bar(textX + half + S(16),
                tr("components_current_label") .. ": " .. tr(model.PHASE_KEY[progState and progState.phase or "preparing"]),
                progState and progState.fraction or nil, counterText(progState))
        end
        setHoverTooltip(pad, statusY, contentW, statusH - S(4), (statusText .. (detailText and ("\n" .. detailText) or "")))

        -- 5. Action row.
        local btnRowY = statusY + statusH
        local applyRunning = job and job.action == "apply"
        local primaryBtnIdx = nil
        if ctx.canApply then
            local primary = computePrimaryAction()
            local isClosePrimary = (primary.mode == "close")
            setFont(math.max(11, S(FONT.small)), true)
            local gap = S(6)
            local nUtil = ctx.supportBundle and 3 or 2
            local rightLabel = primary.label
            local rightW = math.max(S(125), measure(rightLabel) + S(24))
            local leftCloseW = isClosePrimary and 0 or math.max(S(75), measure(tr("close")) + S(20))
            local midAvail = contentW - rightW - leftCloseW - gap * (nUtil + (isClosePrimary and 0 or 1))
            if not isClosePrimary then
                drawPillControl("close", tr("close"), pad, btnRowY, leftCloseW, btnRowH, "close",
                    focus == (#buttons + 1), close, nil, applyRunning and tr("components_running_no_close") or tr("close"), applyRunning)
            end

            setFont(math.max(11, S(FONT.small)), false)
            local sourceW = measure(tr("components_source")) + S(18)
            local refreshW = math.max(measure(tr("components_refresh")), measure(tr("components_retry"))) + S(18)
            local bundleW = ctx.supportBundle and (measure(tr("save_support_bundle")) + S(18)) or 0
            local required = sourceW + refreshW + bundleW
            local fit = math.min(1, midAvail / math.max(1, required))
            local extra = math.max(0, math.floor((midAvail - required) / nUtil))
            sourceW = math.floor(sourceW * fit) + extra
            refreshW = math.floor(refreshW * fit) + extra
            bundleW = math.floor(bundleW * fit) + extra
            local utilStartX = isClosePrimary and pad or (pad + leftCloseW + gap)
            local ux = utilStartX

            drawPillControl("source", tr("components_source"), ux, btnRowY, sourceW, btnRowH,
                "secondary", focus == (#buttons + 1), function()
                    useSource(ctx.chooseSource(source, false))
                end, function()
                    useSource(ctx.chooseSource(source, true))
                end, tr("components_tooltip_source") .. (source and ("\n" .. source) or ""), job ~= nil)
            ux = ux + sourceW + gap

            local isRetryState = lastOutcome and (lastOutcome.kind == "error" or lastOutcome.retryable)
            local refreshLabel = isRetryState and tr("components_retry") or tr("components_refresh")
            drawPillControl("refresh", refreshLabel, ux, btnRowY, refreshW, btnRowH,
                isRetryState and "attention" or "secondary", focus == (#buttons + 1), function()
                    launch(view and "plan" or "inspect", true)
                end, nil, tr("components_tooltip_refresh"), job ~= nil)
            ux = ux + refreshW + gap

            if ctx.supportBundle then
                drawPillControl("support_bundle", tr("save_support_bundle"), ux, btnRowY, bundleW, btnRowH, "secondary",
                    focus == (#buttons + 1), function()
                        ctx.supportBundle()
                    end, nil, tr("save_support_bundle_tooltip") .. "\n" .. tr("components_support_bundle_note"),
                    applyRunning)
            end

            primaryBtnIdx = #buttons + 1
            if isClosePrimary then
                drawPillControl("close", tr("close"), pad + contentW - rightW, btnRowY, rightW, btnRowH,
                    "primary", focus == primaryBtnIdx, close, nil, tr("close"), false)
                if not confirmState and not lastClosePrimary then
                    focus = primaryBtnIdx
                end
            else
                drawPillControl("apply", rightLabel, pad + contentW - rightW, btnRowY, rightW, btnRowH,
                    "primary", focus == primaryBtnIdx, apply, nil,
                    tr("components_tooltip_apply") .. "\n" .. tr("components_hint"), job ~= nil or not planCurrent)
            end
            lastClosePrimary = isClosePrimary
        elseif external then
            -- Same action row. All ready: green Close keeps the default focus; otherwise
            -- the installer is the primary action.
            local pending = classifyPendingOperations()
            local allReady = planCurrent and not job and not pending.hasPlanOps
                and select(2, computeIdleMessage()) == "ready"
            local gap = S(6)
            setFont(math.max(11, S(FONT.small)), false)
            local refreshW = math.max(measure(tr("components_refresh")), measure(tr("components_retry"))) + S(24)
            local bundleW = ctx.supportBundle and (measure(tr("save_support_bundle")) + S(24)) or 0
            setFont(math.max(11, S(FONT.small)), true)
            local installW = math.max(S(150), measure(tr("components_installer_action")) + S(28))
            local closeW = math.max(S(allReady and 125 or 75), measure(tr("close")) + S(20))
            local function installer(x, role)
                drawPillControl("installer", tr("components_installer_action"), x, btnRowY, installW, btnRowH, role,
                    focus == (#buttons + 1), function()
                        local opened = ctx.openInstaller()
                        lastOutcome = { kind = "info", key = opened == "installer"
                            and "components_installer_opened" or "components_installer_download" }
                        model.logPush(activity, "info", outcomeText(lastOutcome))
                    end, nil, tr("components_tooltip_installer"))
            end
            local ux = pad
            if not allReady then
                drawPillControl("close", tr("close"), ux, btnRowY, closeW, btnRowH, "close",
                    focus == (#buttons + 1), close, nil, tr("close"), false)
                ux = ux + closeW + gap
            end
            local isRetryState = lastOutcome and lastOutcome.kind == "error"
            drawPillControl("refresh", isRetryState and tr("components_retry") or tr("components_refresh"),
                ux, btnRowY, refreshW, btnRowH, isRetryState and "attention" or "secondary",
                focus == (#buttons + 1), function() launch(view and "plan" or "inspect", true) end,
                nil, tr("components_tooltip_refresh"), job ~= nil)
            ux = ux + refreshW + gap
            if ctx.supportBundle then
                drawPillControl("support_bundle", tr("save_support_bundle"), ux, btnRowY, bundleW, btnRowH, "secondary",
                    focus == (#buttons + 1), function() ctx.supportBundle() end, nil,
                    tr("save_support_bundle_tooltip") .. "\n" .. tr("components_support_bundle_note"))
                ux = ux + bundleW + gap
            end
            if allReady then
                installer(ux, "secondary")
                primaryBtnIdx = #buttons + 1
                drawPillControl("close", tr("close"), pad + contentW - closeW, btnRowY, closeW, btnRowH,
                    "primary", focus == primaryBtnIdx, close, nil, tr("close"), false)
                if not lastClosePrimary then focus = primaryBtnIdx end
            else
                primaryBtnIdx = #buttons + 1
                installer(pad + contentW - installW, "primary")
                -- Leaving the all-ready state must not leave Enter on a button that moved.
                if lastClosePrimary then focus = primaryBtnIdx end
            end
            lastClosePrimary = allReady
        else
            drawPillControl("close", tr("close"), pad, btnRowY, S(120), btnRowH, "close",
                focus == (#buttons + 1), close, nil, tr("close"))
            if ctx.supportBundle then
                drawPillControl("support_bundle", tr("save_support_bundle"), pad + S(132), btnRowY, S(200), btnRowH, "secondary",
                    focus == (#buttons + 1), function() ctx.supportBundle() end, nil,
                    tr("save_support_bundle_tooltip") .. "\n" .. tr("components_support_bundle_note"))
            end
            local legacyW = S(280)
            local fresh = ctx.platformNeedsInstall and ctx.platformNeedsInstall()
            local legacyLabel = tr(fresh and "components_install_action" or "components_existing_setup")
            drawPillControl("legacy", legacyLabel, pad + contentW - legacyW, btnRowY, legacyW, btnRowH,
                "primary", focus == (#buttons + 1), function()
                    if ctx.platformNeedsInstall and ctx.platformNeedsInstall() then
                        confirmState = {
                            title = tr("components_confirm_title_install"),
                            lines = {{name = componentName("normal_stems"), action = tr("components_act_install")}},
                            removals = {}, rows = {}, platformInstall = true,
                        }
                        focus = 1
                    else
                        close()
                        ctx.legacy()
                    end
                end, nil, legacyLabel)
        end

        -- 6. Footer (two lines, readable sizes). Acquisition and installed storage
        --    are reported separately; unknown values stay Unknown.
        local footerY = h - footerH
        gfx.set(cardBg[1], cardBg[2], cardBg[3], 1)
        gfx.rect(0, footerY, w, footerH, 1)
        gfx.set(border[1], border[2], border[3], 0.80)
        gfx.rect(0, footerY, w, footerH, 0)

        setFont(footerFont, false)
        gfx.set(fg[1], fg[2], fg[3], 1)
        uiDraw.drawFooterRow(footer1, pad, footerY + S(4), contentW)
        uiDraw.drawFooterRow(pageMax > S(6) and footer2Scrolled or footer2,
            pad, footerY + S(4) + footer1.height + S(2), contentW)

        -- 7. Confirmation overlay owns input while open.
        if confirmState then
            drawConfirmation(w, h, fg, muted, faint, cardBg, border, panelBg)
        end

        -- 8. Keyboard & mouse dispatch (clipped targets are unreachable).
        if #buttons > 0 then
            focus = ((focus - 1) % #buttons) + 1
        end
        if ch == 9 and #buttons > 0 then
            local step = (gfx.mouse_cap & 8) == 8 and -1 or 1
            focus = ((focus - 1 + step) % #buttons) + 1
            local target = buttons[focus]
            if target.clip then
                if target.y < target.clip.top then
                    pageScroll = math.max(0, pageScroll + target.y - target.clip.top)
                elseif target.y + target.h > target.clip.bot then
                    pageScroll = math.min(pageMax, pageScroll + target.y + target.h - target.clip.bot)
                end
            end
        elseif (ch == 13 or ch == 32) and buttons[focus] and buttons[focus].action then
            buttons[focus].action()
        end

        local function hit(b)
            if mx < b.x or mx > b.x + b.w or my < b.y or my > b.y + b.h then return false end
            if b.clip and (my < b.clip.top or my > b.clip.bot) then return false end
            return true
        end
        if mouseDown and not wasDown and not topControlHovered and not scrollbarActive then
            for index, b in ipairs(buttons) do
                if hit(b) then
                    focus = index
                    if b.action then b.action() end
                    break
                end
            end
        elseif rightDown and not wasRightDown and not topControlHovered then
            for index, b in ipairs(buttons) do
                if b.rightAction and hit(b) then
                    focus = index
                    b.rightAction()
                    break
                end
            end
        end
        wasDown = mouseDown
        wasRightDown = rightDown

        -- Observability hook for deterministic GUI assertions (no behavioural effect).
        if ctx.onFrame then
            local actionsNow = plannedActions()
            ctx.onFrame({
                w = w, h = h, scale = uiScale, midTop = midTop, midBot = midBot,
                pageScroll = pageScroll, pageMax = pageMax, panelScroll = scroll, panelMax = panelMax,
                documentTop = viewTop, documentBottom = viewBot, targets = buttons,
                viewMode = viewMode, details = details, confirm = confirmState ~= nil,
                statusKind = statusKind, statusText = statusText, detailText = detailText,
                job = job and job.action or nil, progress = progState,
                title = windowTitle, minW = minW, minH = minH, actions = actionsNow,
                focus = focus, selected = requested(), backend = backendMode,
                activity = #activity.lines,
            })
        end

        -- 9. Styled tooltip above all controls.
        if scrollbarActive then GUI.tooltip = nil end
        if GUI.tooltip and GUI.tooltip ~= "" then
            uiDraw.drawTooltip()
        end

        if not closed then
            gfx.update()
            ctx.defer(tick)
        end
    end

    local defaultW = math.floor(model.GEOMETRY.defaultW * userScale + 0.5)
    local defaultH = math.floor(model.GEOMETRY.defaultH * userScale + 0.5)
    windowTitle = setupTitle()
    gfx.init(windowTitle, defaultW, defaultH)
    if inspects then
        launch("inspect", true)
        -- Shown while the check runs. Without a current plan nothing can be changed with it.
        view = job and ctx.lastView and ctx.lastView() or nil
        if view then
            viewFromLastSession = true
            selectFromView()
        end
    end
    tick()
end

return M
