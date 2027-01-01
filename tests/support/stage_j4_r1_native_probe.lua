-- Run this probe in private REAPER 7.84 via the Stage J native launcher.
local R = reaper
local dir = assert(os.getenv("J4_OUT"))
local script = assert(os.getenv("J4_SOURCE")) .. "/STEMwerk.lua"
assert(R.GetAppVersion():match("^7%.84/") and R.GetResourcePath() == os.getenv("J4_PROFILE"))
assert(R.CountTracks(0) == 0)

local report = assert(io.open(dir .. "/gui.tsv", "w"))
local function log(...)
    local fields = {...}
    for i, value in ipairs(fields) do fields[i] = tostring(value):gsub("[\r\n\t]", " ") end
    report:write(table.concat(fields, "\t"), "\n")
    report:flush()
end

local function finish(status)
    local f = assert(io.open(dir .. "/done", "w"))
    f:write(status .. "\n")
    f:close()
end

local f = assert(io.open(script, "r"))
local code = f:read("*a")
f:close()
local count
code, count = code:gsub("\nmain%(%)[\r\n]*$", [[
;(function(tracePill, traceSurface)
drawGlossyPill = function(x, y, w, h, ...)
    J4R1_RECT("pill", x, y, w, h)
    return tracePill(x, y, w, h, ...)
end
drawThemeSurfaceBox = function(x, y, w, h, face, ...)
    J4R1_RECT("surface", x, y, w, h, face)
    return traceSurface(x, y, w, h, face, ...)
end
end)(drawGlossyPill, drawThemeSurfaceBox)
J4R1 = {
    settings = SETTINGS, setLanguage = setLanguage, save = saveSettings,
    openMain = function() showStemSelectionDialog() end, progress = progressState,
    processingTitle = getProcessingWindowTitle,
    useMinimumMain = function()
        GUI.applyLiveGeometry = function() return GUI.minW, GUI.minH, 20, 20 end
        return GUI.minW, GUI.minH
    end,
}
]])
assert(count == 1)
local capture, pill, surface, drawn, rects
J4R1_RECT = function(kind, x, y, w, h, face)
    if not capture then return end
    local box = {x = x, y = y, w = w, h = h, face = face}
    if kind == "pill" then pill = box else surface = box end
end
local nativeDraw, nativeRect, nativeQuit = gfx.drawstr, gfx.rect, gfx.quit
local quitCount = 0
gfx.drawstr = function(value, ...)
    if capture and type(value) == "string" then
        local w, h = gfx.measurestr(value)
        drawn[value] = {x = gfx.x, y = gfx.y, w = w, h = h, rgb = {gfx.r, gfx.g, gfx.b},
            pill = pill, surface = surface}
    end
    return nativeDraw(value, ...)
end
gfx.rect = function(x, y, w, h, filled)
    if capture then rects[#rects + 1] = {x = x, y = y, w = w, h = h, filled = filled, alpha = gfx.a} end
    return nativeRect(x, y, w, h, filled)
end
gfx.quit = function(...)
    quitCount = quitCount + 1
    return nativeQuit(...)
end
local chunk, compileError = load(code, "@" .. script)
if not chunk then log("error", compileError); finish("fail"); return end
local loaded, loadError = xpcall(chunk, debug.traceback)
if not loaded then log("error", loadError); finish("fail"); return end
log("host", R.GetAppVersion(), _VERSION)

R.InsertTrackAtIndex(0, false)
local track = R.GetTrack(0, 0)
local item = R.AddMediaItemToTrack(track)
local take = R.AddTakeToMediaItem(item)
R.SetMediaItemTake_Source(take, assert(R.PCM_Source_CreateFromFile(dir .. "/input.wav")))
R.SetMediaItemInfo_Value(item, "D_LENGTH", 0.25)
R.SetMediaItemSelected(item, true)

local function theme(preset, dark, locale)
    J4R1.settings.themePreset = preset
    J4R1.settings.darkMode = dark
    J4R1.settings.visualFX = false
    J4R1.setLanguage(locale)
    updateTheme()
    J4R1.save()
end

local function pause(seconds)
    local start = R.time_precise()
    repeat coroutine.yield() until R.time_precise() >= start + seconds
end

local function request(kind, name, body)
    local path = dir .. "/" .. kind .. "." .. name .. ".request"
    local entry = assert(io.open(path, "w"))
    entry:write(body or "")
    entry:close()
    local start = R.time_precise()
    while true do
        coroutine.yield()
        assert(R.time_precise() - start < 6, "request timed out: " .. name)
        local pending = io.open(path)
        if not pending then return end
        pending:close()
    end
end

local function startCapture()
    drawn, rects, pill, surface, capture = {}, {}, nil, nil, true
end

local function bounds(inner, outer)
    return inner.x - outer.x, outer.x + outer.w - inner.x - inner.w,
        inner.y - outer.y, outer.y + outer.h - inner.y - inner.h
end

local function rgb(color)
    return string.format("%.6f,%.6f,%.6f", color[1], color[2], color[3])
end

local function luminance(color)
    local function linear(v)
        return v <= 0.04045 and v / 12.92 or ((v + 0.055) / 1.055) ^ 2.4
    end
    return 0.2126 * linear(color[1]) + 0.7152 * linear(color[2]) + 0.0722 * linear(color[3])
end

local function contrast(fg, bg)
    local a, b = luminance(fg), luminance(bg)
    return (math.max(a, b) + 0.05) / (math.min(a, b) + 0.05)
end

local visualPass = true
local minimumW, minimumH = J4R1.useMinimumMain()
local function checkMain(locale, preset, dark)
    theme(preset, dark, locale)
    J4R1.openMain()
    pause(0.24)
    startCapture()
    pause(0.30)
    capture = false
    assert(gfx.w == minimumW and gfx.h == minimumH)
    local text = assert(drawn[T("close_stemwerk")], "missing localized close label")
    local button = assert(text.pill, "missing Close button drawing")
    local left, right, top, bottom = bounds(text, button)
    assert(button.x < gfx.w / 2 and button.y > gfx.h * 0.8)
    local ok = left >= 8 and right >= 8 and top >= 0 and bottom >= 0
    visualPass = visualPass and ok
    local name = "main-" .. locale
    log("main", locale, gfx.w, gfx.h, T("close_stemwerk"), ok,
        button.x, button.y, button.w, button.h, text.x, text.y, text.w, text.h,
        left, right, top, bottom)
    request("shot", name)
    local priorQuit = quitCount
    -- Click inside the left padding, which tests the actual button hit box.
    request("click", name, string.format("%d %d", math.floor(button.x + 4), math.floor(button.y + button.h / 2)))
    pause(0.24)
    assert(quitCount == priorQuit + 1 and R.IsMediaItemSelected(item), "Close action or selection changed")
end

local function progress(preset, dark, name, record, expected)
    theme(preset, dark, "en")
    local state = J4R1.progress
    state.plusRun = {workflowMode = "vocals_hq", title = "Vocals HQ", device = "auto",
        entries = DEREVERB_WORKFLOW.plusStemSet("vocals_hq", T)}
    state.running, state.windowOpen = true, true
    state.startTime = os.time() - 32
    state._runtimeSelected, state._backendRuntime, state._deviceName = "rocm", "rocm", "AMD Radeon RX 9070"
    local rawPct = tonumber(record:match("PROGRESS:(%d+):"))
    local stage = record:match("PROGRESS:%d+:(.+)")
    if expected == "old_fixture" then
        state.rawPercent, state.percent, state.rawStage, state.stage = rawPct, rawPct, stage, stage
        assert(state.counter == nil)
    else
        state.stdoutFile = dir .. "/worker-" .. name .. ".log"
        local worker = assert(io.open(state.stdoutFile, "w"))
        worker:write(record, "\n")
        worker:close()
        WORKFLOW.updateProgressFromFile()
        assert(state.rawPercent == rawPct and state.rawStage == stage)
        if expected == "known" then
            assert(state.counter.count == 52 and state.counter.total == 104)
        else
            assert(state.counter == nil and state.counterEta == nil)
        end
    end

    gfx.init(J4R1.processingTitle(), 680, 500, 0, 20, 20)
    local rendering = true
    local function renderFrame()
        if not rendering then return end
        drawProgressWindow()
        R.defer(renderFrame)
    end
    renderFrame()
    pause(0.18)
    startCapture()
    drawProgressWindow()
    capture = false
    local badge = assert(drawn["ViperX RoFormer"], "missing model identity")
    local face = assert(badge.surface and badge.surface.face, "missing model badge surface")
    local score = contrast(badge.rgb, face)
    visualPass = visualPass and score >= 4.5
    assert(drawn["AMD ROCm · AMD Radeon RX 9070"], "hardware footer lost its observed identity")

    -- The progress rail is the wide opaque rectangle immediately followed by
    -- a same-size outline. Match its rendered fill by its vertical insets.
    local rail, fillStart, fillEnd
    for i = 1, #rects - 1 do
        local a, b = rects[i], rects[i + 1]
        if a.w > gfx.w * 0.7 and a.h >= 20 and a.h < 45 and a.filled == 1
            and b.x == a.x and b.y == a.y and b.w == a.w and b.h == a.h and b.filled == 0 then
            rail = a
            for j = i + 2, #rects do
                local box = rects[j]
                if box.filled == 1 and box.x >= a.x and box.x + box.w <= a.x + a.w
                    and ((expected == "known" and box.y == a.y + 1 and box.h == a.h - 2 and box.alpha == 1)
                        or (expected ~= "known" and box.y == a.y + 2 and box.h == a.h - 4 and box.alpha < 1)) then
                    fillStart = math.min(fillStart or box.x, box.x)
                    fillEnd = math.max(fillEnd or box.x + box.w, box.x + box.w)
                end
            end
            break
        end
    end
    assert(rail and fillStart and fillEnd, "no matching progress rail or rendered fill")
    local ratio = (fillEnd - fillStart) / rail.w
    local expectedLabel = expected == "known" and "Stage 50%" or "…"
    local label = assert(drawn[expectedLabel], "missing stage indicator " .. expectedLabel)
    assert(label.x >= rail.x and label.x + label.w <= rail.x + rail.w)
    if expected == "known" then
        assert(math.abs(ratio - 0.5) < 0.008 and fillStart - rail.x <= 1)
    else
        assert(math.abs(ratio - 0.18) < 0.008 and drawn["Stage 50%"] == nil)
    end
    local countText = false
    for text in pairs(drawn) do if text:find("52/104 chunks processed", 1, true) then countText = true end end
    assert(countText == (expected ~= "unknown"))
    log("processing", name, expected, state.rawPercent, expectedLabel, ratio, score,
        rgb(badge.rgb), rgb(face), "AMD ROCm · AMD Radeon RX 9070", countText,
        rail.x, rail.y, rail.w, rail.h, fillStart, fillEnd)
    request("shot", name)
    rendering = false
    gfx.quit()
    pause(0.10)
end

local flow = coroutine.create(function()
    checkMain("en", "classic", true)
    checkMain("nl", "reaper_native", false)
    checkMain("de", "reaper_native", true)
    local baseline = io.open(dir .. "/baseline-visual", "r")
    if baseline then
        baseline:close()
        progress("reaper_native", true, "processing-original-fixture",
            "PROGRESS:50:Stage 1/1 - Vocals HQ: ViperX chunks 52/104", "old_fixture")
    end
    progress("reaper_native", true, "processing-dark-known",
        "PROGRESS:54:Vocals HQ: ViperX chunks 52/104", "known")
    progress("reaper_native", false, "processing-light-unknown",
        "PROGRESS:15:Vocals HQ: separating vocals and instrumental on ROCM", "unknown")
    log("visual", visualPass)
    assert(visualPass or baseline, "Close label bounds or model badge contrast failed")
    finish("pass")
end)
local function tick()
    local ok, err = coroutine.resume(flow)
    if not ok then log("error", debug.traceback(flow, err)); finish("fail"); return end
    if coroutine.status(flow) ~= "dead" then R.defer(tick) end
end
R.defer(tick)
