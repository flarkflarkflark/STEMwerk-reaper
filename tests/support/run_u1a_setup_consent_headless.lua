-- Headless behavioural and event-sequence test suite for U1a:
-- In-window Setup Consent UI / F4 + Delete Models/Runtime + H3b Leftover Trash.
-- Drives the REAL production script (STEMwerk_Setup_Internal.lua) under Linux,
-- macOS (arm64 + Intel x86_64), and Windows mocks using both Lua and LuaJIT.

local function assertf(cond, msg)
    if not cond then error(msg, 2) end
end

local function contains(haystack, needle)
    return tostring(haystack):find(needle, 1, true) ~= nil
end

local function scriptDir()
    local info = debug.getinfo(1, "S")
    local source = (info and info.source) or ""
    local path = source:match("^@(.*)$") or source
    return path:match("^(.*)[/\\][^/\\]+$") or "."
end

local REPO_ROOT = os.getenv("U1A_REPO_ROOT") or (scriptDir() .. "/../..")
local TMP = assert(os.getenv("U1A_TMP"), "U1A_TMP")
local EXEC_MODEL = assert(os.getenv("U1A_EXECPROC"), "U1A_EXECPROC")
local PYTHON = assert(os.getenv("U1A_PYTHON"), "U1A_PYTHON")
local function readAll(path)
    local f = io.open(path, "rb")
    if not f then return "" end
    local c = f:read("*a")
    f:close()
    return c
end

local realExecute = os.execute
local realGetenv = os.getenv
local function q(s) return "'" .. (tostring(s):gsub("'", "'\\''")) .. "'" end

local LIST_OUT = readAll(assert(os.getenv("U1A_LIST_OUT"), "U1A_LIST_OUT"))
local STATUS_MISSING = readAll(assert(os.getenv("U1A_STATUS_MISSING"), "U1A_STATUS_MISSING"))
local STATUS_INSTALLED = STATUS_MISSING:gsub('"state"%s*:%s*"[^"]+"', '"state": "installed"'):gsub('"present"%s*:%s*false', '"present": true')

local function writeFile(path, content)
    local f = assert(io.open(path, "wb"))
    f:write(content)
    f:close()
end

local function sh(cmd)
    local h = io.popen(cmd .. " 2>&1")
    local out = h:read("*a")
    h:close()
    return out
end

local function exists(path)
    return sh("test -e " .. q(path) .. " && echo Y || echo N"):match("^Y") ~= nil
end

local function waitFor(pred, secs)
    local t = 0
    while t < secs do
        if pred() then return true end
        realExecute("sleep 0.15")
        t = t + 0.15
    end
    return pred()
end

local counter = 0
local function sandbox(label)
    counter = counter + 1
    local dir = TMP .. "/" .. label .. "-" .. counter
    realExecute("/bin/rm -rf " .. q(dir) .. " && mkdir -p " .. q(dir))
    return dir
end

-- Stage a clean copy of scripts/reaper without vendored core
local INSTALL = sandbox("install")
assertf(realExecute("cp -R " .. q(REPO_ROOT .. "/scripts/reaper/.") .. " " .. q(INSTALL) .. " && /bin/rm -rf " .. q(INSTALL .. "/vendor")),
    "failed to stage scripts/reaper")
local TARGET = INSTALL .. "/_internal/STEMwerk_Setup_Internal.lua"

local envMap = {}
do
    local safe = TMP .. "/default-home"
    realExecute("mkdir -p " .. q(safe .. "/home") .. " " .. q(safe .. "/xdg"))
    envMap.HOME, envMap.XDG_DATA_HOME = safe .. "/home", safe .. "/xdg"
end
os.getenv = function(name)
    local v = envMap[name]
    if v == false then return nil end
    if v ~= nil then return v end
    return realGetenv(name)
end

local world
local EXT = { values = {}, persist = {}, writes = 0 }

local function resetExt()
    EXT = { values = {}, persist = {}, writes = 0 }
end

local function modelExec(platform, cmd, timeout)
    local p = io.popen("EXECPROC_PLATFORM=" .. platform .. " " .. q(PYTHON) .. " -I " .. q(EXEC_MODEL) .. " " .. tostring(timeout) .. " " .. q(cmd) .. " 2>&1")
    local out = p:read("*a")
    p:close()
    return out
end

local function mkHome(label, withRuntime)
    local root = sandbox(label)
    local home = root .. "/home"
    local xdg = root .. "/xdg"
    local base = xdg .. "/STEMwerk"
    local models = base .. "/models"
    local state = base .. "/.runtime_state"
    local logs = base .. "/logs"
    realExecute("mkdir -p " .. q(home) .. " " .. q(base .. "/.venv/bin") .. " " .. q(models) .. " " .. q(state) .. " " .. q(logs) .. " " .. q(root .. "/resource/Scripts/STEMwerk"))
    envMap.HOME = home
    envMap.XDG_DATA_HOME = xdg
    if withRuntime ~= false then
        writeFile(base .. "/.venv/bin/python", "#!/bin/sh\ncase \"$*\" in *STEMWERK_SETUP_WORKER_V2*) exec \"${U1A_PYTHON:-${H3B_PYTHON:-$H3_PYTHON}}\" \"$@\";; esac\nexit 0\n")
        realExecute("chmod 755 " .. q(base .. "/.venv/bin/python"))
        writeFile(logs .. "/audio_separator_process.py", "# stub")
        writeFile(models .. "/model_a.onnx", "weights")
        writeFile(state .. "/bootstrap.env", "STATUS=ok\nPYTHON_PATH=" .. base .. "/.venv/bin/python\n")
        writeFile(state .. "/capabilities.env", "FINAL_VERDICT=ready\nMACHINE_CAPABILITY=cpu\n")
    else
        realExecute("/bin/rm -rf " .. q(base))
    end
    return {
        root = root, home = home, xdg = xdg, base = base, models = models, state = state, logs = logs,
        audit = home .. "/.stemwerk_setup_delete.log", resource = root .. "/resource",
    }
end

-- Drive the real owned callback until U1b measurement leaves its pending modal.
-- This is a test-only wait: production never sleeps or polls in a loop.
local function awaitSetupMeasurement(instance)
    local e = instance or _G
    for _ = 1, 250 do
        local m = e.STEMWERK_SETUP_TEST_HOOKS.getSetupMenu()
        if not m or not m.confirmModal then return end
        if m.confirmModal.id ~= "leftover-trash-measure" then
            -- Legacy consent scenarios await an actionable question: let the real owned
            -- callback observe physical release after the successor's first visible frame.
            if m.confirmModal.measurementTask then
                local fn = m.tickFn
                for i, queued in ipairs(world.deferred) do
                    if queued == fn then table.remove(world.deferred, i); break end
                end
                world.nextKey = 0; e.gfx.mouse_cap = 0
                fn()
            end
            return
        end
        realExecute("sleep 0.02")
        local fn = m.tickFn
        for i, queued in ipairs(world.deferred) do
            if queued == fn then table.remove(world.deferred, i); break end
        end
        world.nextKey = 0; e.gfx.mouse_cap = 0
        fn()
    end
    error("measurement did not settle")
end

local function offerAndAwait(runtime, instance)
    local e = instance or _G
    local outcome = e.setupLeftoverTrashOffer(runtime)
    if outcome == "measuring" then awaitSetupMeasurement(e); return "modal" end
    return outcome
end

local function installStubs(reportedOS, opts)
    opts = opts or {}
    local platform = tostring(reportedOS):find("OSX") and "macos" or (tostring(reportedOS):find("Win") and "windows" or "linux")
    world = {
        boxes = {},
        execs = {},
        deferred = {},
        events = {},
        gfxInit = 0,
        gfxQuit = 0,
        gfxTitles = {},
        draws = {},
        lastKey = 0,
        nextKey = 0,
        keyQueue = {},
        heldKeys = {},
        lastMouseCap = 0,
        lastWheel = 0,
        listOut = opts.listOut or LIST_OUT,
        statusOut = opts.statusOut or STATUS_MISSING,
        resource = opts.resource or (TMP .. "/res-" .. counter),
    }
    OPTIONAL_MODEL_INSTALL = nil
    OptionalModels = nil
    LINUX_SETUP = nil
    MAC_ARCH = opts.macArch or "arm64"
    STEMWERK_SETUP_HEADLESS_TEST = (not opts.entry) or nil
    STEMWERK_SETUP_TEST_HOOKS = {}

    reaper = {
        ShowMessageBox = function(text, title, kind)
            if kind == 0 and contains(text, "canonical REAPER Scripts path") then return 1 end
            world.boxes[#world.boxes + 1] = { title = title, text = text, type = kind }
            world.events[#world.events + 1] = "msgBox:" .. tostring(kind) .. ":" .. tostring(title)
            if opts.answer then return opts.answer(world.boxes[#world.boxes], #world.boxes) end
            return (kind == 4) and 7 or 1
        end,
        GetOS = function() return reportedOS end,
        GetExtState = function(_, k) return EXT.values[k] or "" end,
        SetExtState = function(_, k, v, p)
            EXT.writes = EXT.writes + 1
            EXT.values[k] = v
            EXT.persist[k] = p and true or false
        end,
        HasExtState = function(_, k) return EXT.values[k] ~= nil end,
        DeleteExtState = function(_, k)
            EXT.writes = EXT.writes + 1
            EXT.values[k] = nil
            EXT.persist[k] = nil
        end,
        ShowConsoleMsg = function() end,
        defer = function(fn)
            world.deferred[#world.deferred + 1] = fn
            world.events[#world.events + 1] = "defer"
        end,
        GetResourcePath = function() return world.resource end,
        get_action_context = function() return "", "" end,
        ExecProcess = function(cmd, timeout)
            world.execs[#world.execs + 1] = cmd
            if opts.execOverride then
                local over = opts.execOverride(cmd, timeout)
                if over ~= nil then return over end
            end
            if contains(cmd, "stemwerk_model_provision.py") then
                if contains(cmd, " status") then return "0\n" .. world.statusOut end
                if contains(cmd, " list") then return "0\n" .. world.listOut end
            end
            if platform == "windows" then return "0\n" end
            return modelExec(platform, cmd, timeout)
        end,
    }

    local winW = opts.winW or 1260
    local winH = opts.winH or 904
    local activeFont = { name = "Arial", size = 12 }
    gfx = {
        x = 0, y = 0, w = winW, h = winH, texth = 14,
        mouse_x = 0, mouse_y = 0, mouse_cap = 0, mouse_wheel = 0,
        init = function(title, w, h)
            world.gfxInit = world.gfxInit + 1
            world.gfxTitles[#world.gfxTitles + 1] = title
            gfx.w = w or gfx.w
            gfx.h = h or gfx.h
            world.events[#world.events + 1] = "gfx.init:" .. tostring(title)
        end,
        quit = function()
            world.gfxQuit = world.gfxQuit + 1
            world.events[#world.events + 1] = "gfx.quit"
        end,
        update = function() end,
        set = function() end,
        rect = function() end,
        line = function() end,
        circle = function() end,
        roundrect = function() end,
        dock = function(mode, wx, wy, ww, wh)
            if mode and mode ~= -1 then
                if ww and ww > 0 then gfx.w = ww end
                if wh and wh > 0 then gfx.h = wh end
            end
            return 0, 120, 80, gfx.w, gfx.h
        end,
        setfont = function(_, name, size)
            activeFont.name = name or "Arial"
            activeFont.size = tonumber(size) or 12
            gfx.texth = math.max(8, activeFont.size)
        end,
        measurestr = function(s)
            local str = tostring(s or "")
            local mult = math.max(5, math.floor((activeFont.size or 12) * 0.56))
            return #str * mult
        end,
        drawstr = function(s)
            world.draws[#world.draws + 1] = { text = tostring(s or ""), x = gfx.x, y = gfx.y, size = activeFont.size }
        end,
        getchar = function(code)
            if code and code ~= 0 then
                return world.heldKeys[code] and 1 or 0
            end
            if #world.keyQueue > 0 then
                return table.remove(world.keyQueue, 1)
            end
            local k = world.nextKey or 0
            world.nextKey = 0
            return k
        end,
    }
    SETTINGS = nil
    assertf(pcall(dofile, TARGET), "dofile TARGET failed")
    if opts.entry then awaitSetupMeasurement() end
    if setLanguage and opts.lang then setLanguage(opts.lang) end
    if not opts.entry then
        world.boxes, world.execs, world.deferred, world.events = {}, {}, {}, {}
    end
end

local function menu()
    return STEMWERK_SETUP_TEST_HOOKS and STEMWERK_SETUP_TEST_HOOKS.getSetupMenu and STEMWERK_SETUP_TEST_HOOKS.getSetupMenu() or nil
end

local function runTick(key, mouseCap, mx, my, wheel)
    world.draws = {}
    world.nextKey = key or 0
    gfx.mouse_cap = mouseCap or 0
    if mx then gfx.mouse_x = mx end
    if my then gfx.mouse_y = my end
    if wheel ~= nil then gfx.mouse_wheel = wheel end
    local beforeDefer = #world.deferred
    existingRuntimeSetupMenuTick()
    return #world.deferred - beforeDefer
end

local function findDrawn(needle, minSize)
    for _, d in ipairs(world.draws) do
        if d.text == needle and (not minSize or (d.size or 0) >= minSize) then return d end
    end
    for _, d in ipairs(world.draws) do
        if d.text == needle then return d end
    end
    for _, d in ipairs(world.draws) do
        if contains(d.text, needle) and (not minSize or (d.size or 0) >= minSize) then return d end
    end
    for _, d in ipairs(world.draws) do
        if contains(d.text, needle) then return d end
    end
    return nil
end

local function findChoiceRect(choiceLabel)
    -- Render once with idle tick and locate drawn choice label center
    runTick(0, 0, 0, 0)
    local d = findDrawn(choiceLabel, 12)
    assertf(d ~= nil, "card label not drawn: " .. tostring(choiceLabel))
    return d.x + 5, d.y + 5
end

local function clickCard(choiceLabel)
    local x, y = findChoiceRect(choiceLabel)
    runTick(0, 1, x, y)
    runTick(0, 0, 0, 0)
end

local function modalBtn(btnId)
    local m = menu()
    assertf(m ~= nil and m.confirmModal ~= nil, "expected modal to find button: " .. tostring(btnId))
    if not m.confirmModal.rendered then runTick(0, gfx.mouse_cap, gfx.mouse_x, gfx.mouse_y) end
    for _, b in ipairs(m.confirmModal.rendered.buttons or {}) do
        if b.id == btnId then return b end
    end
    error("modal button not found: " .. tostring(btnId))
end

local function runtimeObj(h)
    return {
        base = h.base,
        runtimeBase = h.base,
        venvPython = h.base .. "/.venv/bin/python",
        runtimeLogs = h.logs,
        runtimeState = h.state,
    }
end

local function openMenu(reportedOS, opts)
    opts = opts or {}
    resetExt()
    local h = opts.home or mkHome(opts.label or "menu", true)
    opts.resource = h.resource
    installStubs(reportedOS, opts)
    local rt = runtimeObj(h)
    if opts.useStart ~= false then
        startExistingRuntimeSetupMenu(rt, h.logs .. "/audio_separator_process.py")
    end
    return h, rt
end

-- ===========================================================================
-- 1..12 UI and Input Tests
-- ===========================================================================

local function test01_openingConsentKeepsGfxWindow()
    local h = openMenu("Other", { label = "u1a-01" })
    local initBefore, quitBefore = world.gfxInit, world.gfxQuit
    clickCard(setupText("setup_choice_optional_models_label", "Optional models"))
    local m = menu()
    assertf(m ~= nil and m.confirmModal ~= nil and m.confirmModal.id == "optional-model-consent", "optional model modal opened")
    assertf(world.gfxInit == initBefore and world.gfxQuit == quitBefore, "gfx window not destroyed or recreated")
    print("PASS u1a-01-opening-consent-keeps-gfx-window")
end

local function test02_underlyingMenuDisabledWhileModalActive()
    local h = openMenu("Other", { label = "u1a-02" })
    local verifyX, verifyY = findChoiceRect(setupText("setup_choice_verify_label", "Check only"))
    clickCard(setupText("setup_choice_delete_models_label", "Delete models..."))
    local m = menu()
    assertf(m.confirmModal ~= nil and m.confirmModal.kind == "models", "delete models modal active")
    local scaleBefore = m.fontScale
    -- Try clicking underlying verify card, zoom +, -, 0, and Ctrl+wheel while modal active
    runTick(0, 1, verifyX, verifyY)
    runTick(43, 0, verifyX, verifyY) -- '+'
    runTick(45, 0, verifyX, verifyY) -- '-'
    runTick(48, 0, verifyX, verifyY) -- '0'
    runTick(0, 4, verifyX, verifyY, 120) -- Ctrl+wheel
    assertf(menu() == m and m.confirmModal ~= nil and m.confirmModal.kind == "models", "verify did not fire behind modal")
    assertf(m.fontScale == scaleBefore, "zoom controls ignored behind modal")
    assertf(world.gfxQuit == 0, "menu never exited behind modal")
    print("PASS u1a-02-underlying-menu-disabled-while-modal-active")
end

local function test03_defaultFocusIsNoOrCancel()
    local h = openMenu("Other", { label = "u1a-03" })
    clickCard(setupText("setup_choice_delete_models_label", "Delete models..."))
    local m = menu()
    assertf(m.confirmModal.buttons[m.confirmModal.focusedIndex].role == "cancel", "delete-models step 1 default focus is cancel")
    runTick(9, 0) -- Tab to Yes
    assertf(m.confirmModal.buttons[m.confirmModal.focusedIndex].role == "confirm", "focus moved to Yes")
    runTick(13, 0) -- Enter advances to step 2
    assertf(m.confirmModal ~= nil and m.confirmModal.step == 2, "step 2 opened")
    assertf(m.confirmModal.buttons[m.confirmModal.focusedIndex].role == "cancel", "step 2 resets default focus to Cancel")
    runTick(27, 0) -- Escape cancels step 2

    clickCard(setupText("setup_choice_optional_models_label", "Optional models"))
    assertf(menu().confirmModal.buttons[menu().confirmModal.focusedIndex].id == "no", "optional-model default focus is No")
    runTick(27, 0)
    print("PASS u1a-03-default-focus-is-no-or-cancel")
end

local function test04_enterWithDefaultFocusDeclines()
    local h = openMenu("Other", { label = "u1a-04" })
    clickCard(setupText("setup_choice_optional_models_label", "Optional models"))
    local execsBefore = #world.execs
    runTick(13, 0) -- Enter on default No
    assertf(menu() ~= nil and menu().confirmModal == nil, "modal declined and closed")
    assertf(#world.execs == execsBefore and OPTIONAL_MODEL_INSTALL == nil, "nothing launched")
    assertf(contains(readAll(h.logs .. "/optional_models.log"), "declined in the card consent dialog"), "decline logged")
    print("PASS u1a-04-enter-with-default-focus-declines")
end

local function test05_explicitFocusChangeThenEnterAccepts()
    local h = openMenu("Other", { label = "u1a-05" })
    clickCard(setupText("setup_choice_optional_models_label", "Optional models"))
    local m = menu()
    runTick(1818584692, 0) -- Left arrow -> Yes (button 1)
    assertf(m.confirmModal.buttons[m.confirmModal.focusedIndex].id == "yes", "Left arrow focused Yes")
    runTick(1919379572, 0) -- Right arrow -> back to No (button 2)
    assertf(m.confirmModal.buttons[m.confirmModal.focusedIndex].id == "no", "Right arrow focused No")
    runTick(9, 0) -- Tab toggles back to Yes
    assertf(m.confirmModal.buttons[m.confirmModal.focusedIndex].id == "yes", "Tab focused Yes")
    -- Stage dummy bootstrap so OM.startInstall succeeds
    writeFile(INSTALL .. "/STEMwerk_Bootstrap_Linux.sh", "#!/bin/sh\necho ok\n")
    runTick(13, 0) -- Enter confirms Yes
    assertf(OPTIONAL_MODEL_INSTALL ~= nil, "explicit focus change + Enter accepted and started install")
    OPTIONAL_MODEL_INSTALL = nil
    print("PASS u1a-05-explicit-focus-change-followed-by-enter-accepts")
end

local function test06_escapeDeclines()
    local h = openMenu("Other", { label = "u1a-06" })
    clickCard(setupText("setup_choice_optional_models_label", "Optional models"))
    runTick(9, 0) -- move focus to Yes!
    assertf(menu().confirmModal.buttons[menu().confirmModal.focusedIndex].id == "yes", "focus on Yes")
    runTick(27, 0) -- Escape must STILL decline even when Yes is focused!
    assertf(menu() ~= nil and menu().confirmModal == nil and OPTIONAL_MODEL_INSTALL == nil, "Esc declined even with Yes focused")
    print("PASS u1a-06-escape-declines")
end

local function test07_mouseYesAndNoSingleOutcome()
    local h = openMenu("Other", { label = "u1a-07" })
    clickCard(setupText("setup_choice_optional_models_label", "Optional models"))
    local bNo = modalBtn("no")
    runTick(0, 1, bNo.x + 3, bNo.y + 3)
    runTick(0, 0, 0, 0)
    assertf(menu().confirmModal == nil and OPTIONAL_MODEL_INSTALL == nil, "mouse No declined once")

    -- Reopen and click Yes
    writeFile(INSTALL .. "/STEMwerk_Bootstrap_Linux.sh", "#!/bin/sh\necho ok\n")
    clickCard(setupText("setup_choice_optional_models_label", "Optional models"))
    local bYes = modalBtn("yes")
    runTick(0, 1, bYes.x + 3, bYes.y + 3)
    assertf(OPTIONAL_MODEL_INSTALL ~= nil, "mouse Yes accepted once")
    OPTIONAL_MODEL_INSTALL = nil
    print("PASS u1a-07-mouse-yes-and-no-single-outcome")
end

local function test08_heldMouseAndHeldKeyCannotRetrigger()
    local h = openMenu("Other", { label = "u1a-08" })
    -- Held mouse button across Delete Models step 1 -> step 2 positioned right over Delete button!
    clickCard(setupText("setup_choice_delete_models_label", "Delete models..."))
    local bYes = modalBtn("yes")
    runTick(0, 1, bYes.x + 3, bYes.y + 3) -- advance to step 2 while mouse still held (cap=1)
    assertf(menu().confirmModal.step == 2, "step 2 open")
    local bDel = modalBtn("delete")
    runTick(0, 1, bDel.x + 3, bDel.y + 3) -- SAME held mouse button moved onto Delete -> must NOT trigger!
    assertf(menu().confirmModal ~= nil and menu().confirmModal.step == 2 and #world.boxes == 0,
        "held mouse button cannot click through step 1 into step 2 Delete")
    runTick(0, 0, 0, 0) -- release mouse
    -- Now test held Enter from step 1 into step 2 (after focusing Yes)
    runTick(27, 0)
    clickCard(setupText("setup_choice_delete_models_label", "Delete models..."))
    runTick(9, 0) -- focus Yes
    runTick(13, 0) -- Enter confirms step 1 -> step 2 opens with waitKeyRelease=true & Cancel focused
    assertf(menu().confirmModal.step == 2, "step 2 opened via Enter")
    runTick(13, 0) -- Held Enter without release tick -> ignored!
    assertf(menu().confirmModal ~= nil and menu().confirmModal.step == 2, "held Enter cannot immediately trigger step 2")
    runTick(0, 0) -- release key
    -- Held mouse on confirming Delete Models must not click menu card behind modal
    local delX, delY = findChoiceRect(setupText("setup_choice_delete_runtime_label", "Delete runtime..."))
    local bCancel = modalBtn("cancel")
    runTick(0, 1, bCancel.x + 2, bCancel.y + 2)
    runTick(0, 1, delX, delY)
    assertf(menu().confirmModal == nil, "held mouse after cancel does not click underlying card")
    print("PASS u1a-08-held-mouse-and-held-key-cannot-retrigger")
end

local function test09_windowCloseNeverConfirms()
    local h = openMenu("Other", { label = "u1a-09" })
    -- Move focus onto Yes first, then close the Setup window (-1)
    clickCard(setupText("setup_choice_optional_models_label", "Optional models"))
    runTick(9, 0)
    local execsBefore = #world.execs
    local addedDefers = runTick(-1, 0)
    assertf(addedDefers == 0 and world.gfxQuit >= 1 and menu() == nil, "window close ends loop cleanly")
    assertf(#world.execs == execsBefore and OPTIONAL_MODEL_INSTALL == nil, "window close never confirms install")
    assertf(contains(readAll(h.logs .. "/optional_models.log"), "declined in the card consent dialog"), "window close logged decline")
    print("PASS u1a-09-window-close-never-confirms")
end

local function test10_modalDismissalRestoresMenuNavigation()
    local h = openMenu("Other", { label = "u1a-10" })
    clickCard(setupText("setup_choice_optional_models_label", "Optional models"))
    runTick(27, 0)
    assertf(menu().confirmModal == nil, "dismissed via Esc")
    local openX, openY = findChoiceRect(setupText("setup_choice_open_logs_label", "Open logs"))
    local scaleBefore = menu().fontScale
    runTick(43, 0) -- '+' now zooms font again
    assertf(menu().fontScale > scaleBefore, "font zoom restored after modal dismissal")
    runTick(0, 1, openX, openY) -- menu buttons clickable again
    assertf(#world.execs >= 1, "menu button responsive after dismissal")
    runTick(27, 0) -- Esc now cancels menu cleanly
    assertf(menu() == nil and world.gfxQuit == 1, "Esc closes menu cleanly after modal dismissal")
    print("PASS u1a-10-modal-dismissal-restores-menu-navigation")
end

local function test11_repeatedDefersCannotDispatchTwice()
    local launches = 0
    local h = openMenu("Other", {
        label = "u1a-11",
        execOverride = function(cmd)
            if contains(cmd, "install-model") then
                launches = launches + 1
                return "0\n"
            end
        end,
    })
    writeFile(INSTALL .. "/STEMwerk_Bootstrap_Linux.sh", "#!/bin/sh\necho ok\n")
    clickCard(setupText("setup_choice_optional_models_label", "Optional models"))
    -- Try opening a second modal while first is already active (reentrancy guard)
    local reentrantOpened = setupOpenConfirmModal(menu(), { id = "dup", title = "Dup", body = "Dup" })
    assertf(reentrantOpened == false and menu().confirmModal.id == "optional-model-consent", "reentrant modal rejected")
    local mRef = menu()
    local modalRef = mRef.confirmModal
    local bYes = modalBtn("yes")
    -- Two consecutive clicks / ticks must dispatch only once
    runTick(0, 1, bYes.x + 2, bYes.y + 2)
    runTick(13, 0) -- Setup menu is already closed, extra tick is a no-op
    -- Re-inject resolved modal artificially onto mRef to test modal.resolved idempotency guard
    mRef.confirmModal = modalRef
    setupHandleConfirmModalInput(mRef, modalRef, 13, modalRef.rendered and modalRef.rendered.buttons)
    setupHandleConfirmModalInput(mRef, modalRef, 0, modalRef.rendered and modalRef.rendered.buttons)
    assertf(launches == 1, "repeated events/defers dispatch at most once, got " .. tostring(launches))
    OPTIONAL_MODEL_INSTALL = nil
    print("PASS u1a-11-repeated-defers-cannot-dispatch-twice")
end

local function test12_longLocalizedTextFitsLayout()
    for _, cfg in ipairs({
        { lang = "en", w = 1260, h = 904, expectW = 1260, expectH = 904, scale = 1.0 },
        { lang = "nl", w = 1260, h = 904, expectW = 1260, expectH = 904, scale = 1.5 },
        { lang = "de", w = 1260, h = 904, expectW = 1260, expectH = 904, scale = 1.5 },
        { lang = "nl", w = 1120, h = 760, expectW = 1120, expectH = 760, scale = 1.5 },
        { lang = "de", w = 1120, h = 760, expectW = 1120, expectH = 760, scale = 3.0 },
        { lang = "nl", w = 720, h = 480, expectW = 1120, expectH = 760, scale = 1.0 },
        { lang = "de", w = 680, h = 440, expectW = 1120, expectH = 760, scale = 1.2 },
    }) do
        local h = openMenu("Other", { label = "u1a-12-" .. cfg.lang, lang = cfg.lang, winW = cfg.w, winH = cfg.h })
        -- Set gfx.w / gfx.h after openMenu (since startExistingRuntimeSetupMenu calls gfx.init with default dimensions)
        gfx.w, gfx.h = cfg.w, cfg.h
        menu().fontScale = cfg.scale
        -- Put a huge long unspaced path in modelDir so wrapping must hard-break long tokens too
        local longBody = setupText("optmodel_consent_body", "")
        if longBody == "" then
            longBody = OptionalModels.text("optmodel_consent_body", {
                name = "DeReverb HQ", credit = "FoxJoy", size = "72 MB",
                host = "https://github.com/nomadkaraoke/python-audio-separator",
                dir = "/very/long/path/with_unspaced_segment_" .. string.rep("x", 90) .. "/STEMwerk/models",
                status = "Not installed", note = "\n\n" .. OptionalModels.text("optmodel_cpu_only_note"),
            })
        else
            longBody = OptionalModels.consentText({
                id = "dereverb", name = "DeReverb HQ", credit = "FoxJoy", bytes = 72000000,
                host = "github.com", dir = "/home/user/" .. string.rep("subdir_", 14) .. "models",
                state = "not_installed",
            })
        end
        setupOpenConfirmModal(menu(), {
            id = "layout-check",
            title = OptionalModels.consentTitle({ name = "DeReverb HQ" }),
            body = longBody,
            buttons = {
                { id = "yes", label = setupText("yes", "Yes"), role = "confirm" },
                { id = "no", label = setupText("no", "No"), role = "cancel" },
            },
        })
        runTick(0, 0)
        assertf(gfx.w == cfg.expectW and gfx.h == cfg.expectH,
            string.format("%s window size expected %dx%d after minimum floor enforcement, got %dx%d",
                cfg.lang, cfg.expectW, cfg.expectH, gfx.w, gfx.h))
        local r = menu().confirmModal.rendered
        assertf(r.mx >= 0 and r.my >= 0 and (r.mx + r.mw) <= gfx.w and (r.my + r.mh) <= gfx.h,
            cfg.lang .. " modal out of window bounds")
        gfx.setfont(1, "Arial", r.bodyFontSize or math.floor(12 * cfg.scale + 0.5))
        for _, line in ipairs(r.bodyLines) do
            assertf(gfx.measurestr(line) <= r.innerW + 2,
                cfg.lang .. " wrapped line exceeds innerW (" .. gfx.measurestr(line) .. " > " .. r.innerW .. "): " .. line)
        end
        for _, b in ipairs(r.buttons) do
            assertf(b.x >= r.mx and (b.x + b.w) <= (r.mx + r.mw) and b.y >= r.my and (b.y + b.h) <= (r.my + r.mh),
                cfg.lang .. " button outside modal bounds")
        end
    end
    print("PASS u1a-12-long-localized-text-fits-layout-en-nl-de")
end

-- ===========================================================================
-- 13..17 F4 Optional Model Consent Lifecycle Tests
-- ===========================================================================

local function test13_f4OptionalModelAcceptLifecycle()
    local h = openMenu("Other", { label = "u1a-13" })
    writeFile(INSTALL .. "/STEMwerk_Bootstrap_Linux.sh", "#!/bin/sh\necho ok\n")
    clickCard(setupText("setup_choice_optional_models_label", "Optional models"))
    assertf(world.gfxQuit == 0 and world.gfxInit == 1, "no pre-consent gfx destruction")
    local bYes = modalBtn("yes")
    runTick(0, 1, bYes.x + 2, bYes.y + 2)
    assertf(OPTIONAL_MODEL_INSTALL ~= nil, "install state started after consent")
    local cmd = world.execs[#world.execs] or ""
    assertf(contains(cmd, "install-model") and contains(cmd, "--consent"), "guarded install launched")
    -- Simulate worker completion writing exit_code=0 -> OM.finish reopens usable menu
    writeFile(h.state .. "/optional_model_install.env", "STATUS=ok\nOPTIONAL_MODEL_EXIT=0\n")
    OPTIONAL_MODEL_INSTALL.finishTickCalled = true
    OptionalModels.tick()
    assertf(OPTIONAL_MODEL_INSTALL == nil and menu() ~= nil, "Setup menu reopens usable after install finishes")
    print("TRACE f4-accept " .. table.concat(world.events, " -> "))
    print("PASS u1a-13-f4-optional-model-accept-lifecycle")
end

local function test14_f4DeclineAndEscapeLeaveSetupUsable()
    local h = openMenu("OSX64", { label = "u1a-14", macArch = "x86_64" })
    -- Ensure Intel CPU-only note is included and menu survives decline + Esc
    clickCard(setupText("setup_choice_optional_models_label", "Optional models"))
    assertf(contains(menu().confirmModal.body, OptionalModels.text("optmodel_cpu_only_note")), "Intel note present")
    assertf(world.gfxQuit == 0, "no gfx.quit on opening card")
    runTick(27, 0) -- Escape
    assertf(menu() ~= nil and menu().confirmModal == nil and world.gfxQuit == 0 and world.gfxInit == 1,
        "menu survives Esc with zero gfx recreation")
    -- Installed row -> shows details Close modal -> stays usable
    world.statusOut = STATUS_INSTALLED
    clickCard(setupText("setup_choice_optional_models_label", "Optional models"))
    assertf(menu().confirmModal.id == "optional-model-details", "installed details modal shown")
    local bClose = modalBtn("close")
    runTick(0, 1, bClose.x + 2, bClose.y + 2)
    assertf(menu() ~= nil and menu().confirmModal == nil and world.gfxQuit == 0, "menu usable after Close")
    print("TRACE f4-decline-esc " .. table.concat(world.events, " -> "))
    print("PASS u1a-14-f4-decline-and-escape-leave-setup-usable")
end

local function test15_f4LaunchFailureLeavesSetupUsable()
    -- Case (a): pre-launch bootstrap missing keeps SETUP_MENU open with unavailable modal!
    local h = openMenu("Other", { label = "u1a-15a" })
    realExecute("/bin/rm -f " .. q(INSTALL .. "/STEMwerk_Bootstrap_Linux.sh"))
    clickCard(setupText("setup_choice_optional_models_label", "Optional models"))
    local bYes = modalBtn("yes")
    runTick(0, 1, bYes.x + 2, bYes.y + 2)
    runTick(0, 0)
    assertf(menu() ~= nil and menu().confirmModal ~= nil and menu().confirmModal.id == "optional-model-unavailable",
        "missing script keeps Setup window alive with in-window error modal")
    local bClose = modalBtn("close")
    runTick(0, 1, bClose.x + 2, bClose.y + 2)
    assertf(menu() ~= nil and menu().confirmModal == nil and world.gfxQuit == 0, "Setup still open and usable")

    -- Case (b): exec launch fails non-zero -> real OptionalModels.tick() detects vanished worker and reopens Setup menu usable
    writeFile(INSTALL .. "/STEMwerk_Bootstrap_Linux.sh", "#!/bin/sh\necho ok\n")
    local h2 = openMenu("Other", {
        label = "u1a-15b",
        execOverride = function(cmd) if contains(cmd, "install-model") then return "127\nsh: missing\n" end end,
    })
    clickCard(setupText("setup_choice_optional_models_label", "Optional models"))
    local bYes2 = modalBtn("yes")
    world.deferred = {}
    runTick(0, 1, bYes2.x + 2, bYes2.y + 2)
    assertf(OPTIONAL_MODEL_INSTALL ~= nil and #world.deferred == 1 and world.deferred[1] == OptionalModels.tick,
        "entered progress watcher with single OM.tick defer")
    OPTIONAL_MODEL_INSTALL.startedAt = os.time() - 60
    OPTIONAL_MODEL_INSTALL.lastActivity = os.time() - 60
    world.deferred = {}
    OptionalModels.tick() -- first tick arms finishTickCalled
    if OPTIONAL_MODEL_INSTALL ~= nil then
        world.deferred = {}
        OptionalModels.tick() -- second tick runs OM.finish(OM.VANISHED) -> OM.reopenMenu
    end
    assertf(OPTIONAL_MODEL_INSTALL == nil and menu() ~= nil and menu().confirmModal == nil,
        "Setup window reopened usable after vanished launch failure via real OptionalModels.tick")
    assertf(#world.deferred == 1 and world.deferred[1] == existingRuntimeSetupMenuTick,
        "reopened Setup menu has exactly one active defer loop")
    print("PASS u1a-15-f4-launch-failure-leaves-setup-usable")
end

local function test16_f4LaterConsentWorksAfterDismissal()
    local h = openMenu("Other", { label = "u1a-16" })
    writeFile(INSTALL .. "/STEMwerk_Bootstrap_Linux.sh", "#!/bin/sh\necho ok\n")
    clickCard(setupText("setup_choice_optional_models_label", "Optional models"))
    runTick(27, 0) -- Esc
    clickCard(setupText("setup_choice_optional_models_label", "Optional models"))
    assertf(menu().confirmModal ~= nil and menu().confirmModal.id == "optional-model-consent", "reopened consent works")
    assertf(menu().confirmModal.buttons[menu().confirmModal.focusedIndex].id == "no", "default focus reset to No")
    local bYes = modalBtn("yes")
    runTick(0, 1, bYes.x + 2, bYes.y + 2)
    assertf(OPTIONAL_MODEL_INSTALL ~= nil, "later consent launches install")
    OPTIONAL_MODEL_INSTALL = nil
    print("PASS u1a-16-f4-later-consent-works-after-dismissal")
end

local function test17_f4RepairDoesNotDownloadOptionalModels()
    local h, rt = openMenu("Other", { label = "u1a-17" })
    local damaged = OptionalModels.reverifyAfterRepair(rt)
    assertf(#damaged == 0, "no false damaged")
    for _, cmd in ipairs(world.execs) do
        assertf(not contains(cmd, "--consent") and not contains(cmd, "install-model"), "repair reverify never installs")
    end
    print("PASS u1a-17-f4-repair-does-not-download-optional-models")
end

-- ===========================================================================
-- 18..27 Cleanup Consent & Safety Contracts
-- ===========================================================================

local function mkTrash(h, kind, stamp)
    local parent = (kind == "models") and (h.base .. "/state/model-trash") or (h.xdg .. "/.stemwerk-runtime-trash")
    local prefix = (kind == "models") and "models-" or "runtime-"
    local path = parent .. "/" .. prefix .. stamp
    realExecute("mkdir -p " .. q(path .. "/sub"))
    writeFile(path .. "/sub/f.bin", "payload")
    return path
end

local function test18_noDestructiveOpWithoutConsent()
    local h = openMenu("Other", { label = "u1a-18" })
    local trash = mkTrash(h, "models", "20260101-101010")
    offerAndAwait(runtimeObj(h))
    runTick(9, 0) -- move focus to Yes, do NOT confirm
    runTick(27, 0) -- Esc
    assertf(exists(trash) and exists(h.models .. "/model_a.onnx"), "leftovers & models untouched after Esc")
    clickCard(setupText("setup_choice_delete_models_label", "Delete models..."))
    runTick(13, 0) -- Enter on Cancel
    clickCard(setupText("setup_choice_delete_runtime_label", "Delete runtime..."))
    runTick(-1, 0) -- Window close
    assertf(exists(h.base) and exists(h.models .. "/model_a.onnx"), "runtime & models intact on window close")
    for _, cmd in ipairs(world.execs) do
        assertf(not contains(cmd, "rm -rf --"), "zero destructive commands run without explicit consent")
    end
    print("PASS u1a-18-cleanup-never-runs-without-explicit-consent")
end

local function test19_deleteModelsAndRuntimeRetainH3Safety()
    -- Symlink model dir must be refused even after Yes -> Delete
    local h = mkHome("u1a-19-sym", true)
    local realTarget = h.root .. "/real_outside"
    realExecute("mkdir -p " .. q(realTarget) .. " && rm -rf " .. q(h.models) .. " && ln -s " .. q(realTarget) .. " " .. q(h.models))
    openMenu("Other", { label = "u1a-19", home = h })
    clickCard(setupText("setup_choice_delete_models_label", "Delete models..."))
    local bYes = modalBtn("yes")
    runTick(0, 1, bYes.x + 2, bYes.y + 2)
    assertf(menu().confirmModal.step == 2, "step 2 reached")
    runTick(0, 0)
    local bDel = modalBtn("delete")
    runTick(0, 1, bDel.x + 2, bDel.y + 2)
    local msg = menu().confirmModal and menu().confirmModal.body or ""
    assertf(#world.boxes == 0 and contains(msg, "Nothing was deleted"), "H3 guard refused symlink target: " .. msg)
    assertf(exists(realTarget), "outside model target untouched")

    -- Symlink runtime dir must also be refused by Delete Runtime guard after Yes -> Delete
    local h2 = mkHome("u1a-19-rt-sym", true)
    local rtTarget = h2.root .. "/real_rt_outside"
    realExecute("mkdir -p " .. q(rtTarget .. "/.venv/bin") .. " && cp " .. q(h2.logs .. "/audio_separator_process.py") .. " " .. q(rtTarget .. "/tmp_sep.py") .. " && rm -rf " .. q(h2.base) .. " && ln -s " .. q(rtTarget) .. " " .. q(h2.base))
    openMenu("Other", { label = "u1a-19b", home = h2 })
    clickCard(setupText("setup_choice_delete_runtime_label", "Delete runtime..."))
    local bYes2 = modalBtn("yes")
    runTick(0, 1, bYes2.x + 2, bYes2.y + 2)
    assertf(menu().confirmModal.step == 2, "runtime step 2 reached")
    runTick(0, 0)
    local bDel2 = modalBtn("delete")
    runTick(0, 1, bDel2.x + 2, bDel2.y + 2)
    assertf(contains(menu().confirmModal and menu().confirmModal.body or "", "Nothing was deleted"), "H3 guard refused symlink runtime: " .. tostring(menu().noticeText))
    assertf(exists(rtTarget .. "/.venv/bin"), "outside runtime target untouched")
    print("PASS u1a-19-delete-models-and-runtime-retain-h3-safety")
end

local function test20_h3bNoLeftoversBaseline()
    local h = mkHome("u1a-20", true)
    resetExt()
    installStubs("Other", { entry = true, home = h, resource = h.resource })
    assertf(menu() ~= nil and menu().confirmModal == nil and #world.boxes == 0, "no leftovers: zero modals, zero boxes")
    assertf(EXT.values.leftoverTrashBusy == nil and EXT.values.leftoverTrashRefused == nil, "no H3b extstate touched")
    print("PASS u1a-20-h3b-no-leftovers-preserves-baseline")
end

local function test21_h3bNoPersistsRefusedSet()
    local h = mkHome("u1a-21", true)
    local trash = mkTrash(h, "models", "20260202-020202")
    resetExt()
    installStubs("Other", { entry = true, home = h, resource = h.resource })
    assertf(menu().confirmModal and menu().confirmModal.id == "leftover-trash", "modal offered")
    local bNo = modalBtn("no")
    runTick(0, 1, bNo.x + 2, bNo.y + 2)
    assertf((EXT.values.leftoverTrashBusy or "") == "", "busy lease released on No")
    assertf(EXT.values.leftoverTrashRefused ~= nil and EXT.persist.leftoverTrashRefused == true, "refused set persisted")
    assertf(exists(trash), "trash untouched")
    installStubs("Other", { entry = true, home = h, resource = h.resource })
    assertf(menu().confirmModal == nil, "restart suppresses same refused set")
    print("PASS u1a-21-h3b-no-persists-refused-set")
end

local function test22_h3bYesUsesGuardedLauncher()
    local h = mkHome("u1a-22", true)
    local trash = mkTrash(h, "runtime", "20260303-030303")
    resetExt()
    installStubs("Other", { entry = true, home = h, resource = h.resource })
    local bYes = modalBtn("yes")
    runTick(0, 1, bYes.x + 2, bYes.y + 2)
    assertf((EXT.values.leftoverTrashBusy or "") == "" and EXT.values.leftoverTrashRefused == nil, "Yes releases busy and never stores refused")
    assertf(menu().confirmModal and menu().confirmModal.id == "leftover-trash-result", "in-window result shown")
    assertf(waitFor(function() return not exists(trash) end, 15), "guarded background launch deleted trash")
    assertf(exists(h.base .. "/.venv/bin/python"), "live runtime untouched")
    print("TRACE h3b-yes " .. table.concat(world.events, " -> "))
    print("PASS u1a-22-h3b-yes-uses-guarded-launcher")
end

local function test23_h3bChangedTargetSetFailsClosed()
    local h = mkHome("u1a-23", true)
    local trash1 = mkTrash(h, "models", "20260404-040404")
    resetExt()
    installStubs("Other", { entry = true, home = h, resource = h.resource })
    assertf(menu().confirmModal and menu().confirmModal.id == "leftover-trash", "modal open")
    -- Mutate disk while modal is waiting: add another trash folder!
    local trash2 = mkTrash(h, "models", "20260404-040405")
    local bYes = modalBtn("yes")
    runTick(0, 1, bYes.x + 2, bYes.y + 2)
    assertf(exists(trash1) and exists(trash2), "changed set failed closed: nothing removed")
    assertf(menu().confirmModal and menu().confirmModal.id == "leftover-trash-result", "changed notice shown")
    assertf(contains(menu().confirmModal.body, "changed") or contains(menu().confirmModal.body, "veranderd"), "changed text explained")
    assertf(EXT.values.leftoverTrashRefused == nil, "changed fails without storing refusal")
    print("PASS u1a-23-h3b-changed-target-set-fails-closed")
end

local function test24_unsafeTargetAndRejectedOverrideEffective()
    local h = mkHome("u1a-24", true)
    mkTrash(h, "models", "20260505-050505")
    resetExt()
    EXT.values.runtimeBase = "C:\\STEMwerk"
    installStubs("Other", {
        entry = true, home = h, resource = h.resource,
        answer = function() return 7 end, -- refuse clearing H2 override
    })
    assertf(#world.boxes == 1 and contains(world.boxes[1].text, "another operating system"), "H2 prompt only")
    assertf(menu() == nil, "Setup aborted on rejectedOverride before menu or trash scan")
    print("PASS u1a-24-unsafe-target-and-rejected-override-effective")
end

local function test25_failedCleanupEligibleForFreshConsent()
    local h = mkHome("u1a-25", true)
    local trash = mkTrash(h, "models", "20260606-060606")
    resetExt()
    installStubs("Other", {
        entry = true, home = h, resource = h.resource,
        execOverride = function(cmd) if contains(cmd, "rm -rf --") then return "127\nfail\n" end end,
    })
    local bYes = modalBtn("yes")
    runTick(0, 1, bYes.x + 2, bYes.y + 2)
    assertf(exists(trash) and EXT.values.leftoverTrashRefused == nil, "failed cleanup stays and is NOT marked refused")
    -- Fresh Setup start asks again!
    installStubs("Other", { entry = true, home = h, resource = h.resource })
    assertf(menu().confirmModal and menu().confirmModal.id == "leftover-trash", "fresh consent offered after earlier failure")
    print("PASS u1a-25-failed-cleanup-eligible-for-fresh-consent")
end

local function test26_activeCleanupCannotBeRelaunchedByUi()
    local h = mkHome("u1a-26", true)
    local trash = mkTrash(h, "runtime", "20260707-070707")
    local rmCount = 0
    local rt = runtimeObj(h)
    resetExt()
    installStubs("Other", {
        entry = true, home = h, resource = h.resource,
        execOverride = function(cmd)
            if contains(cmd, "rm -rf --") then
                rmCount = rmCount + 1
                return "0\n" -- mock active command without actually removing yet
            end
            if contains(cmd, "ps -A -o args=") and rmCount > 0 then
                return "0\nrm -rf -- " .. trash .. "\n"
            end
        end,
    })
    local bYes = modalBtn("yes")
    runTick(0, 1, bYes.x + 2, bYes.y + 2)
    assertf(rmCount == 1, "first Yes launched once")
    -- Simulate repeated ticks and even fresh offer check while active
    runTick(13, 0)
    assertf(menu().confirmModal == nil, "Close dismissed result")
    assertf(offerAndAwait(rt) == "active", "active cleanup blocks re-offer")
    assertf(rmCount == 1, "no second launch while active")
    print("PASS u1a-26-active-cleanup-cannot-be-relaunched-by-ui")
end

local function test27_singleTerminalOutcomeAndCrossPlatform()
    -- Check Windows shares identical reusable modal core semantics (even when invoked on SETUP_MENU)
    local hW = openMenu("Win64", { label = "u1a-27-win" })
    assertf(#menu().choices == 5, "Windows choice policy preserved")
    local winConfirmed, winCancelled = 0, 0
    setupOpenConfirmModal(menu(), {
        id = "win-check",
        title = "Confirm",
        body = "Test cross-platform modal core",
        onConfirm = function() winConfirmed = winConfirmed + 1 end,
        onCancel = function() winCancelled = winCancelled + 1 end,
    })
    assertf(menu().confirmModal.buttons[menu().confirmModal.focusedIndex].id == "no", "Windows default focus No")
    runTick(13, 0) -- Enter on default No -> 1 cancel outcome, 0 confirm
    assertf(winCancelled == 1 and winConfirmed == 0 and menu().confirmModal == nil, "Windows Enter default declines once")

    -- Check macOS modal single terminal outcome
    local hM = openMenu("OSX64", { label = "u1a-27-mac", macArch = "arm64" })
    clickCard(setupText("setup_choice_optional_models_label", "Optional models"))
    local bNo = modalBtn("no")
    runTick(0, 1, bNo.x + 2, bNo.y + 2)
    runTick(13, 0) -- menu won't confirm after closed
    assertf(OPTIONAL_MODEL_INSTALL == nil and world.gfxQuit == 0, "macOS decline single terminal outcome")
    print("PASS u1a-27-single-terminal-outcome-and-cross-platform-semantics")
end

-- ===========================================================================
-- 28..30 U1a v2 Regressions: R1 (Held Key / Repeat), R2 (Single Menu Loop),
-- and R3 (Deferred Callback Exception Containment)
-- ===========================================================================

local function countMenuDefers()
    local n = 0
    for _, fn in ipairs(world.deferred) do
        if fn == existingRuntimeSetupMenuTick then n = n + 1 end
    end
    return n
end

local function consumeMenuDeferTick()
    assertf(#world.deferred == 1 and world.deferred[1] == existingRuntimeSetupMenuTick,
        "expected exactly 1 pending menu defer tick before consumption, got " .. tostring(#world.deferred))
    local fn = table.remove(world.deferred, 1)
    fn()
end

local function test28_r1HeldKeyAndRepeatSafety()
    local function sendKeyFrame(code, down)
        if down ~= nil and code ~= 0 then
            world.heldKeys[code] = down
        end
        if code ~= 0 and down ~= false then
            world.keyQueue[#world.keyQueue + 1] = code
        end
        gfx.mouse_cap = 0
        existingRuntimeSetupMenuTick()
    end

    -- (a) Held Enter across Delete Models stage 1 -> stage 2 + empty queue frame + Tab + repeat Enter must NOT delete
    local h = openMenu("Other", { label = "u1a-28-enter" })
    h.state = h.base .. "/state"
    realExecute("mkdir -p " .. q(h.state))
    menu().runtime.runtimeState = h.state
    clickCard(setupText("setup_choice_delete_models_label", "Delete models..."))
    sendKeyFrame(9, true)   -- Tab focuses Yes in step 1
    sendKeyFrame(9, false)
    sendKeyFrame(13, true)  -- Enter held down: confirms step 1 and opens step 2
    assertf(menu().confirmModal ~= nil and menu().confirmModal.step == 2, "step 2 opened")
    assertf(menu().confirmModal.buttons[menu().confirmModal.focusedIndex].id == "cancel", "step 2 default focus is Cancel")
    assertf(menu().confirmModal.waitKeyRelease == true, "step 2 starts with waitKeyRelease=true")
    sendKeyFrame(0)         -- Empty character queue while physical Enter (gfx.getchar(13)==1) remains held!
    assertf(gfx.getchar(13) == 1 and menu().confirmModal.waitKeyRelease == true,
        "empty character queue must NOT clear waitKeyRelease while physical Enter is held")
    sendKeyFrame(9, true)   -- Tab pressed while Enter is still held down
    sendKeyFrame(9, false)
    assertf(menu().confirmModal.buttons[menu().confirmModal.focusedIndex].id == "cancel",
        "focus must remain on Cancel while opening confirm key is still held")
    sendKeyFrame(13)        -- Auto-repeat Enter while Enter is still held
    sendKeyFrame(0)
    sendKeyFrame(13)        -- Second auto-repeat Enter after another empty queue frame
    assertf(menu().confirmModal ~= nil and menu().confirmModal.step == 2 and #world.boxes == 0,
        "held Enter + Tab + repeat must never confirm or dismiss step 2")
    assertf(exists(h.models .. "/model_a.onnx"), "models untouched while Enter remains held")

    -- Now physically release Enter, observe idle frame, navigate to Delete, and press a fresh Enter -> deletes once
    world.heldKeys[13] = false
    sendKeyFrame(0)
    assertf(menu().confirmModal.waitKeyRelease == false, "waitKeyRelease clears after physical release + empty queue")
    sendKeyFrame(9, true)
    sendKeyFrame(9, false)
    assertf(menu().confirmModal.buttons[menu().confirmModal.focusedIndex].id == "delete", "Tab focuses Delete after release")
    sendKeyFrame(13, true)
    world.heldKeys[13] = false
    assertf(menu().confirmModal and menu().confirmModal.id == "leftover-trash-result" and #world.boxes == 0 and not exists(h.models .. "/model_a.onnx"),
        "distinct fresh Enter after physical release confirms stage 2 Delete")

    -- (b) Held Space (32) across Delete Runtime stage 1 -> stage 2 + empty queue + Left arrow + repeat Space must NOT delete or cancel
    local h2 = openMenu("Other", { label = "u1a-28-space" })
    clickCard(setupText("setup_choice_delete_runtime_label", "Delete runtime..."))
    sendKeyFrame(1818584692, true) -- Left arrow focuses Yes in step 1
    sendKeyFrame(1818584692, false)
    sendKeyFrame(32, true)         -- Space held down: confirms step 1 and opens step 2
    assertf(menu().confirmModal ~= nil and menu().confirmModal.step == 2 and menu().confirmModal.waitKeyRelease == true,
        "step 2 opened via Space with waitKeyRelease=true")
    sendKeyFrame(0)                -- Empty queue while Space is still physically held
    assertf(gfx.getchar(32) == 1 and menu().confirmModal.waitKeyRelease == true,
        "empty queue must NOT clear waitKeyRelease while Space is held")
    sendKeyFrame(32)               -- Auto-repeat Space without navigation -> must NOT cancel step 2
    sendKeyFrame(1818584692, true) -- Left arrow while Space is held -> must NOT move focus to Delete
    sendKeyFrame(1818584692, false)
    sendKeyFrame(32)               -- Auto-repeat Space -> must NOT confirm Delete
    assertf(menu().confirmModal ~= nil and menu().confirmModal.step == 2 and exists(h2.base),
        "held Space cannot confirm or cancel step 2")
    -- Escape while Space is held still cancels immediately and safely
    sendKeyFrame(27, true)
    world.heldKeys[32] = false
    world.heldKeys[27] = false
    assertf(menu() ~= nil and menu().confirmModal == nil and exists(h2.base),
        "Escape during step 2 cancels cleanly even while Space was held")
    print("PASS u1a-28-r1-held-key-and-repeat-safety")
end

local function test29_r2SingleMenuLoopOwnership()
    -- (a) Worker becomes active between consent modal preflight check and OM.startInstall re-check
    local h = openMenu("Other", { label = "u1a-29-pid-race" })
    writeFile(INSTALL .. "/STEMwerk_Bootstrap_Linux.sh", "#!/bin/sh\ncase \"$*\" in *STEMWERK_SETUP_WORKER_V2*) exec \"${U1A_PYTHON:-${H3B_PYTHON:-$H3_PYTHON}}\" \"$@\";; esac\nexit 0\n")
    clickCard(setupText("setup_choice_optional_models_label", "Optional models"))
    local bYes = modalBtn("yes")
    local oldOpen, oldExecute = io.open, os.execute
    local pidReads = 0
    io.open = function(path, mode)
        if path == h.state .. "/optional_model_install.pid" and mode == "r" then
            pidReads = pidReads + 1
            if pidReads == 1 then return nil end
            return { read = function() return "424242" end, close = function() end }
        end
        return oldOpen(path, mode)
    end
    os.execute = function(cmd)
        if contains(cmd, "kill -0 424242") then return true end
        return oldExecute(cmd)
    end
    world.deferred = {}
    runTick(0, 1, bYes.x + 2, bYes.y + 2)
    io.open, os.execute = oldOpen, oldExecute
    assertf(pidReads == 2 and menu() ~= nil and OPTIONAL_MODEL_INSTALL == nil, "concurrent active worker rejected launch")
    assertf(countMenuDefers() == 1 and #world.deferred == 1,
        "R2: exactly 1 menu defer chain after rejected startInstall, got " .. tostring(#world.deferred))
    gfx.mouse_cap = 0
    for step = 1, 4 do
        consumeMenuDeferTick()
        assertf(countMenuDefers() == 1 and #world.deferred == 1,
            "R2: single menu defer chain preserved on tick " .. tostring(step))
    end

    -- (b) Bootstrap script disappears between consent modal preflight check and OM.startInstall re-check
    clickCard(setupText("setup_choice_optional_models_label", "Optional models"))
    local bYes2 = modalBtn("yes")
    local scriptChecks = 0
    local scriptPath = INSTALL .. "/STEMwerk_Bootstrap_Linux.sh"
    io.open = function(path, mode)
        if path == scriptPath and mode == "r" then
            scriptChecks = scriptChecks + 1
            if scriptChecks >= 2 then return nil end
        end
        return oldOpen(path, mode)
    end
    world.deferred = {}
    runTick(0, 1, bYes2.x + 2, bYes2.y + 2)
    io.open = oldOpen
    assertf(scriptChecks == 2 and menu() ~= nil and OPTIONAL_MODEL_INSTALL == nil, "missing bootstrap race rejected launch")
    assertf(countMenuDefers() == 1 and #world.deferred == 1,
        "R2: exactly 1 menu defer chain after bootstrap race rejection, got " .. tostring(#world.deferred))
    gfx.mouse_cap = 0
    for step = 1, 3 do
        consumeMenuDeferTick()
        assertf(countMenuDefers() == 1 and #world.deferred == 1,
            "R2: single menu defer chain preserved after bootstrap race on tick " .. tostring(step))
    end

    -- (c) Subsequent optional-model consent in the reopened menu still works and dispatches exactly once
    local installLaunches = 0
    local origExec = reaper.ExecProcess
    reaper.ExecProcess = function(cmd, timeout)
        if contains(cmd, "install-model") then installLaunches = installLaunches + 1 end
        return origExec(cmd, timeout)
    end
    clickCard(setupText("setup_choice_optional_models_label", "Optional models"))
    local bYes3 = modalBtn("yes")
    world.deferred = {}
    runTick(0, 1, bYes3.x + 2, bYes3.y + 2)
    reaper.ExecProcess = origExec
    assertf(installLaunches == 1 and OPTIONAL_MODEL_INSTALL ~= nil and menu() == nil,
        "subsequent consent transitions cleanly into install progress")
    assertf(countMenuDefers() == 0 and #world.deferred == 1 and world.deferred[1] == OptionalModels.tick,
        "only OptionalModels.tick is scheduled during active install")
    OPTIONAL_MODEL_INSTALL = nil
    print("PASS u1a-29-r2-single-menu-loop-ownership")
end

local function test30_r3DeferredCallbackExceptionContainment()
    -- (a) Exception before any launch (setupLeftoverTrashPending throws inside deferred Yes callback)
    local h, rt = openMenu("Other", { label = "u1a-30-pre" })
    local trash = mkTrash(h, "models", "20260808-010101")
    assertf(offerAndAwait(rt) == "modal", "leftover trash modal opened")
    runTick(0, 0)
    local bYes = modalBtn("yes")
    local origPending = setupLeftoverTrashPending
    setupLeftoverTrashPending = function() error("simulated pending revalidation failure") end
    world.deferred = {}
    local ok, err = pcall(runTick, 0, 1, bYes.x + 2, bYes.y + 2)
    setupLeftoverTrashPending = origPending
    assertf(ok == true, "R3: exception before launch must be contained: " .. tostring(err))
    assertf(countMenuDefers() == 1 and #world.deferred == 1, "R3: single menu loop stays alive after callback error")
    assertf((EXT.values.leftoverTrashBusy or "") == "", "R3: leftoverTrashBusy released on error")
    assertf(EXT.values.leftoverTrashRefused == nil, "R3: failed Yes never records refusal")
    assertf(exists(trash), "R3: trash folder untouched on pre-launch error")
    assertf(menu().confirmModal ~= nil and menu().confirmModal.id == "leftover-trash-result",
        "R3: truthful in-window failure report shown")
    assertf(contains(readAll(h.audit), "Leftover-trash check failed"), "R3: failure logged to delete audit")
    -- Dismiss result modal and verify menu continues ticking with 1 chain
    gfx.mouse_cap = 0
    local bClose = modalBtn("close")
    world.deferred = {}
    runTick(0, 1, bClose.x + 2, bClose.y + 2)
    gfx.mouse_cap = 0
    consumeMenuDeferTick()
    assertf(menu() ~= nil and menu().confirmModal == nil and countMenuDefers() == 1,
        "R3: menu stays responsive after dismissing error report")

    -- (b) Exception after partial launch (folder 1 launched, folder 2 throws in setupStartTrashDelete)
    local h2, rt2 = openMenu("Other", { label = "u1a-30-partial" })
    local t1 = mkTrash(h2, "models", "20260808-020201")
    local t2 = mkTrash(h2, "models", "20260808-020202")
    assertf(offerAndAwait(rt2) == "modal", "leftover modal opened for 2 folders")
    runTick(0, 0)
    local bYes2 = modalBtn("yes")
    local origStart = setupStartTrashDelete
    local startCalls = 0
    setupStartTrashDelete = function(kind, path)
        startCalls = startCalls + 1
        if startCalls == 1 then
            return true, 0
        end
        error("simulated ExecProcess crash on second folder")
    end
    world.deferred = {}
    local ok2, err2 = pcall(runTick, 0, 1, bYes2.x + 2, bYes2.y + 2)
    setupStartTrashDelete = origStart
    assertf(ok2 == true, "R3: partial-launch exception contained: " .. tostring(err2))
    assertf(startCalls == 2, "R3: no automatic retry after second folder threw")
    assertf(countMenuDefers() == 1 and #world.deferred == 1, "R3: single menu loop survives partial-launch exception")
    assertf((EXT.values.leftoverTrashBusy or "") == "" and EXT.values.leftoverTrashRefused == nil,
        "R3: busy released and refusal not stored on partial error")
    assertf(menu().confirmModal ~= nil and menu().confirmModal.id == "leftover-trash-result",
        "R3: partial result modal shown")
    assertf(contains(menu().confirmModal.body, "1 of 2") and contains(menu().confirmModal.body, t2),
        "R3: partial report truthfully states 1 of 2 started and names unstarted folder: " .. tostring(menu().confirmModal.body))

    -- (c) Exception during onCancel (declineLeftoverTrash throws) + generic modal callback exception
    local h3, rt3 = openMenu("Other", { label = "u1a-30-cancel" })
    mkTrash(h3, "models", "20260808-030303")
    assertf(offerAndAwait(rt3) == "modal", "leftover modal opened")
    runTick(0, 0)
    local bNo = modalBtn("no")
    local origRemember = setupLeftoverTrashRememberRefusal
    setupLeftoverTrashRememberRefusal = function() error("simulated ExtState write error on No") end
    world.deferred = {}
    local ok3, err3 = pcall(runTick, 0, 1, bNo.x + 2, bNo.y + 2)
    setupLeftoverTrashRememberRefusal = origRemember
    assertf(ok3 == true and countMenuDefers() == 1 and (EXT.values.leftoverTrashBusy or "") == "",
        "R3: onCancel exception contained and busy flag released: " .. tostring(err3))

    -- Generic custom modal throwing inside onConfirm is also contained by invokeModalCallback
    setupOpenConfirmModal(menu(), {
        id = "custom-throw",
        title = "Custom",
        body = "Test generic callback containment",
        onConfirm = function() error("custom callback boom") end,
    })
    runTick(9, 0) -- focus Yes
    world.deferred = {}
    local ok4, err4 = pcall(runTick, 13, 0)
    assertf(ok4 == true and countMenuDefers() == 1 and contains(menu().noticeText or "", "custom callback boom"),
        "R3: generic modal callback error contained and surfaced in noticeText: " .. tostring(err4))
    print("PASS u1a-30-r3-deferred-callback-exception-containment")
end

-- ===========================================================================
-- 31..33 U1a v3: Generation-Bound Ownership, Truthful Outcomes & Safe Recovery
-- ===========================================================================

local function test31_v3R1GenerationBoundMenuOwnership()
    local function freshMenu(label)
        local h, rt = openMenu("Other", { label = label })
        h.state = h.base .. "/state"
        rt.runtimeState = h.state
        realExecute("mkdir -p " .. q(h.state))
        return h, rt
    end

    local function drainMenuFrames(frames)
        gfx.mouse_cap = 0
        for step = 1, frames do
            local fn = table.remove(world.deferred, 1)
            assertf(fn ~= nil, "expected pending callback on frame " .. tostring(step))
            fn()
        end
        return #world.deferred
    end

    -- (a) Stale callback executes after a replacement menu is created; multiple stale callbacks queued (S1)
    do
        local _, rt = freshMenu("u1a-31-s1")
        local first = menu()
        assertf(#world.deferred == 1, "one initial tick")
        local stale1 = world.deferred[1]
        OptionalModels.reopenMenu(rt, "fake.py")
        local second = menu()
        assertf(second ~= first and second.generation ~= first.generation and #world.deferred == 2,
            "one stale and one replacement callback in FIFO queue")

        -- Execute stale1 directly from front of queue: must do zero draws, zero getchar consumption, zero scheduling
        world.draws = {}
        local getcharCalls = 0
        local origGetchar = gfx.getchar
        gfx.getchar = function(...)
            getcharCalls = getcharCalls + 1
            return origGetchar(...)
        end
        local poppedStale = table.remove(world.deferred, 1)
        assertf(poppedStale == stale1, "popped stale1 first")
        poppedStale()
        gfx.getchar = origGetchar
        assertf(#world.draws == 0 and getcharCalls == 0, "stale callback must not render or consume input")
        assertf(#world.deferred == 1 and menu() == second, "stale callback did not schedule or replace second menu")

        -- Run 5 consecutive frames on the surviving queue: must remain exactly 1 owned callback
        assertf(drainMenuFrames(5) == 1, "single live menu chain persists across 5 frames")

        -- Repeat replacement twice more while old callbacks are still in the FIFO queue
        local stale2 = world.deferred[1]
        OptionalModels.reopenMenu(rt, "fake.py")
        local stale3 = world.deferred[2]
        OptionalModels.reopenMenu(rt, "fake.py")
        local fourth = menu()
        assertf(#world.deferred == 3 and fourth.generation > second.generation, "two stale + one live callback queued")
        -- Drain all 3 queued callbacks + 4 more frames: only fourth survives with 1 chain!
        assertf(drainMenuFrames(7) == 1 and menu() == fourth,
            "multiple queued stale callbacks drain as no-ops leaving 1 live chain, got " .. tostring(#world.deferred))
        -- Calling stale1/stale2/stale3 again directly is also a complete no-op
        local before = #world.deferred
        stale1()
        stale2()
        stale3()
        assertf(#world.deferred == before, "re-invoking old callbacks is a no-op")
    end

    -- (b) Menu is closed and reopened before an old queued callback executes
    do
        local _, rt = freshMenu("u1a-31-close-reopen")
        local first = menu()
        assertf(drainMenuFrames(1) == 1, "frame 1 queues next tick for first menu")
        local oldCb = world.deferred[1]
        -- Close/invalidate first menu while oldCb is still sitting in the defer queue, then reopen a new menu
        setupInvalidateMenu(first)
        if gfx and gfx.quit then gfx.quit() end
        assertf(menu() == nil and first.closed == true, "first menu closed and invalidated")
        startExistingRuntimeSetupMenu(rt, "fake.py")
        local reopened = menu()
        assertf(reopened ~= nil and reopened ~= first and #world.deferred == 2,
            "defer queue holds [oldCb, reopenedCb]")
        world.draws = {}
        local poppedOld = table.remove(world.deferred, 1)
        assertf(poppedOld == oldCb, "popped oldCb from closed menu")
        poppedOld()
        assertf(#world.draws == 0 and #world.deferred == 1 and menu() == reopened,
            "old callback from closed menu cannot attach to reopened menu")
        assertf(drainMenuFrames(4) == 1, "reopened menu continues with 1 chain")
    end

    -- (c) Reentrant modal callback attempting to replace menu or schedule duplicate ticks
    do
        local _, rt = freshMenu("u1a-31-reentrant")
        local first = menu()
        local reentrantReplaced = nil
        setupOpenConfirmModal(first, {
            id = "reentrant-replace",
            title = "Reentrant",
            body = "Test reentrant menu replacement and duplicate schedule attempt",
            onConfirm = function()
                -- Attempt duplicate schedule on current menu, then replace menu reentrantly, then attempt schedule again
                setupScheduleMenuTick(first)
                OptionalModels.reopenMenu(rt, "fake.py")
                reentrantReplaced = menu()
                setupScheduleMenuTick(first)
                setupScheduleMenuTick(reentrantReplaced)
            end,
        })
        assertf(drainMenuFrames(1) == 1, "render frame")
        world.nextKey = 9
        assertf(drainMenuFrames(1) == 1, "focus Yes")
        world.nextKey = 13
        assertf(drainMenuFrames(1) == 1, "confirm modal with reentrant replacement")
        assertf(first.closed == true and menu() == reentrantReplaced and #world.deferred == 1,
            "reentrant modal callback leaves exactly 1 live menu chain on replacement menu")
        assertf(drainMenuFrames(4) == 1, "replacement menu stable across 4 subsequent frames")
    end

    -- (d) Repeated optional-model launch failures followed by successful installation transition and return (L1)
    do
        local failLaunch = true
        local launches = 0
        local h, _ = openMenu("Other", {
            label = "u1a-31-cycles",
            execOverride = function(cmd)
                if contains(cmd, "install-model") then
                    launches = launches + 1
                    return failLaunch and "127\nfailed" or "0\n"
                end
            end,
        })
        h.state = h.base .. "/state"
        menu().runtime.runtimeState = h.state
        realExecute("mkdir -p " .. q(h.state))
        writeFile(INSTALL .. "/STEMwerk_Bootstrap_Linux.sh", "#!/bin/sh\ncase \"$*\" in *STEMWERK_SETUP_WORKER_V2*) exec \"${U1A_PYTHON:-${H3B_PYTHON:-$H3_PYTHON}}\" \"$@\";; esac\nexit 0\n")

        local function stepFrame(key, cap, x, y)
            world.nextKey = key or 0
            gfx.mouse_cap = cap or 0
            gfx.mouse_x = x or 0
            gfx.mouse_y = y or 0
            world.draws = {}
            assertf(#world.deferred == 1, "exactly one owner before frame, got " .. tostring(#world.deferred))
            local fn = table.remove(world.deferred, 1)
            fn()
            return #world.deferred
        end

        for cycle = 1, 3 do
            assertf(stepFrame() == 1, "menu frame")
            local label = setupText("setup_choice_optional_models_label", "Optional models")
            local d = findDrawn(label, 12)
            assertf(d ~= nil, "Optional models card drawn")
            assertf(stepFrame(0, 1, d.x + 2, d.y + 2) == 1, "click Optional models card")
            assertf(stepFrame() == 1, "render consent modal")
            local m = menu()
            local modal = m.confirmModal
            local bYes = modal.rendered.buttons[1]
            failLaunch = (cycle < 3)
            assertf(stepFrame(0, 1, bYes.x + 2, bYes.y + 2) == 1 and OPTIONAL_MODEL_INSTALL ~= nil and menu() == nil,
                "handover to OptionalModels.tick watcher")
            assertf(m.closed == true and launches == cycle, "menu invalidated and launched once")
            if failLaunch then
                OPTIONAL_MODEL_INSTALL.startedAt = os.time() - 60
                OPTIONAL_MODEL_INSTALL.lastActivity = os.time() - 60
            else
                writeFile(h.state .. "/optional_model_install.env", "STATUS=ok\nOPTIONAL_MODEL_EXIT=0\n")
            end
            assertf(stepFrame() == 1 and menu() ~= nil and OPTIONAL_MODEL_INSTALL == nil,
                "watcher returned to single live menu owner")
            for _ = 1, 3 do
                assertf(stepFrame() == 1, "stable single menu owner after cycle " .. tostring(cycle))
            end
        end
        assertf(stepFrame(-1) == 0 and menu() == nil, "closing window leaves zero queued callbacks")
    end

    print("PASS u1a-31-v3-r1-generation-bound-menu-ownership")
end

local function test32_v3R2TruthfulCleanupOutcomes()
    local function freshTrashMenu(label, count, lang)
        local h, rt = openMenu("Other", { label = label, lang = lang or "en" })
        h.state = h.base .. "/state"
        rt.runtimeState = h.state
        realExecute("mkdir -p " .. q(h.state))
        local paths = {}
        for i = 1, count do
            paths[i] = mkTrash(h, "models", string.format("20260909-01%04d", i))
        end
        assertf(offerAndAwait(rt) == "modal", "leftover trash modal opened")
        runTick(0, 0)
        return h, rt, paths
    end

    local function clickYesModal()
        local bYes = modalBtn("yes")
        world.deferred = {}
        local ok, err = pcall(runTick, 0, 1, bYes.x + 2, bYes.y + 2)
        assertf(ok and #world.deferred == 1 and menu() ~= nil, "Yes callback contained with 1 menu chain: " .. tostring(err))
        return menu().confirmModal
    end

    -- (a) Exception before any launch attempt (pending & same-set revalidation errors -> changed, trees intact)
    for _, faultPoint in ipairs({ "pending", "same-set" }) do
        local _, _, paths = freshTrashMenu("u1a-32-pre-" .. faultPoint, 2)
        local origPending, origSame = setupLeftoverTrashPending, setupLeftoverTrashSameSet
        if faultPoint == "pending" then
            setupLeftoverTrashPending = function() error("pending revalidation fault") end
        else
            setupLeftoverTrashSameSet = function() error("same-set revalidation fault") end
        end
        local resModal = clickYesModal()
        setupLeftoverTrashPending, setupLeftoverTrashSameSet = origPending, origSame
        assertf(exists(paths[1]) and exists(paths[2]), "pre-launch fault leaves all folders intact")
        assertf(resModal ~= nil and contains(resModal.body, "nothing was removed"),
            "pre-launch fault truthfully states nothing was removed: " .. tostring(resModal and resModal.body))
    end

    -- (b) Confirmed launch rejection (launcher returns false, 127 without throwing -> Not started)
    do
        local _, rt, paths = freshTrashMenu("u1a-32-confirmed-not-started", 2)
        local origStart = setupStartTrashDelete
        local calls = 0
        setupStartTrashDelete = function(kind, path)
            calls = calls + 1
            if calls == 1 then return origStart(kind, path) end
            return false, 127, "not_started"
        end
        local resModal = clickYesModal()
        setupStartTrashDelete = origStart
        assertf(calls == 2 and waitFor(function() return not exists(paths[1]) end, 5) and exists(paths[2]),
            "folder 1 deleted, folder 2 confirmed not started")
        assertf(resModal ~= nil and contains(resModal.body, "1 of 2") and contains(resModal.body, "Not started") and contains(resModal.body, paths[2]),
            "confirmed non-zero rc reported as Not started: " .. tostring(resModal and resModal.body))
        assertf(not contains(resModal.body, "Launch outcome uncertain"),
            "confirmed non-zero rc is not reported as uncertain")
        -- Fresh H3b discovery on next Setup run finds only remaining folder paths[2]
        runTick(0, 0)
        local bClose = modalBtn("close")
        runTick(0, 1, bClose.x + 2, bClose.y + 2)
        runTick(0, 0)
        local rem = setupLeftoverTrashPending(rt)
        assertf(type(rem) == "table" and #rem == 1 and rem[1].path == paths[2],
            "fresh discovery finds only remaining folder paths[2]")
        assertf(offerAndAwait(rt) == "modal", "remaining unstarted folder offered freshly on next run")
        assertf(contains(menu().confirmModal.body, "Folders: 1"),
            "fresh offer prompt reflects 1 remaining folder: " .. tostring(menu().confirmModal.body))
    end

    -- (c) Exception inside launcher BEFORE side effect on 1st target (started=0 -> uncertain, never Not started or unchanged)
    do
        local _, _, paths = freshTrashMenu("u1a-32-exc-first-before", 2)
        local origStart = setupStartTrashDelete
        local calls = 0
        setupStartTrashDelete = function()
            calls = calls + 1
            error("launcher threw before exec")
        end
        local resModal = clickYesModal()
        setupStartTrashDelete = origStart
        assertf(calls == 1 and exists(paths[1]) and exists(paths[2]),
            "stopped immediately on first launcher exception; second folder never attempted")
        local body = resModal and resModal.body or ""
        assertf(contains(body, "0 of 2") and contains(body, "Launch outcome uncertain") and contains(body, paths[1]) and contains(body, paths[2]),
            "uncertain report names 0 of 2, uncertain target 1, and unattempted target 2: " .. body)
        assertf(not contains(body, "Not started (still on disk") and not contains(body, "nothing was removed"),
            "never claims Not started or nothing was removed on launcher exception: " .. body)
    end

    -- (d) Process starts, THEN launcher raises (S2: both started=0 on 1st target and started=1 before 2nd target, plus 3rd unattempted target)
    for _, afterEarlier in ipairs({ false, true }) do
        local count = afterEarlier and 3 or 1
        local _, rt, paths = freshTrashMenu("u1a-32-s2-" .. tostring(afterEarlier), count)
        local origStart = setupStartTrashDelete
        local calls = 0
        setupStartTrashDelete = function(kind, path)
            calls = calls + 1
            local ok, rc = origStart(kind, path)
            assertf(ok, "real guarded delete started for " .. tostring(path))
            if (not afterEarlier and calls == 1) or (afterEarlier and calls == 2) then
                error("exception AFTER real guarded launch")
            end
            return ok, rc
        end
        local resModal = clickYesModal()
        setupStartTrashDelete = origStart
        local uncertainTarget = afterEarlier and paths[2] or paths[1]
        assertf(waitFor(function() return not exists(uncertainTarget) end, 5), "uncertain target was actually removed in background")
        if afterEarlier then
            assertf(waitFor(function() return not exists(paths[1]) end, 5), "first confirmed target removed")
            assertf(calls == 2 and exists(paths[3]), "third target was not attempted and remains intact on disk")
        else
            assertf(calls == 1, "only 1 launch call")
        end
        local body = resModal and resModal.body or ""
        local expectedRatio = afterEarlier and "1 of 3" or "0 of 1"
        assertf(contains(body, expectedRatio) and contains(body, "Launch outcome uncertain") and contains(body, uncertainTarget),
            "S2 fixed: truthful uncertain report for " .. expectedRatio .. ": " .. body)
        if afterEarlier then
            assertf(contains(body, paths[3]), "third unattempted target listed under remaining: " .. body)
        end
        assertf(not contains(body, "Not started (still on disk") and not contains(body, "nothing was removed") and not contains(body, "has been removed"),
            "S2 fixed: no false Not started, unchanged, or completion claim: " .. body)
        assertf((EXT.values.leftoverTrashBusy or "") == "" and EXT.values.leftoverTrashRefused == nil,
            "busy lease released and Yes never persisted")
        -- Verify no automatic retry on subsequent frames
        gfx.mouse_cap = 0
        for _ = 1, 4 do
            local fn = table.remove(world.deferred, 1)
            fn()
        end
        assertf(#world.deferred == 1 and calls == (afterEarlier and 2 or 1), "no automatic retry across subsequent frames")
        -- Verify fresh H3b discovery on next run
        local bClose = modalBtn("close")
        runTick(0, 1, bClose.x + 2, bClose.y + 2)
        runTick(0, 0)
        local rem = setupLeftoverTrashPending(rt)
        local nextOffer = offerAndAwait(rt)
        if afterEarlier then
            assertf(type(rem) == "table" and #rem == 1 and rem[1].path == paths[3],
                "fresh H3b discovery finds only remaining unattempted folder paths[3]")
            assertf(nextOffer == "modal" and contains(menu().confirmModal.body, "Folders: 1"),
                "fresh H3b discovery offers 1 remaining unattempted folder")
        else
            assertf(type(rem) == "table" and #rem == 0 and nextOffer == "none",
                "fresh H3b discovery sees folder already cleaned up")
        end
    end

    -- (e) Localization parity for setup_leftover_trash_uncertain in NL and DE
    for _, langSpec in ipairs({
        { code = "nl", marker = "Startstatus onzeker" },
        { code = "de", marker = "Startstatus ungewiss" },
    }) do
        local _, _, paths = freshTrashMenu("u1a-32-lang-" .. langSpec.code, 1, langSpec.code)
        local origStart = setupStartTrashDelete
        setupStartTrashDelete = function() error("localized uncertain launch error") end
        local resModal = clickYesModal()
        setupStartTrashDelete = origStart
        local body = resModal and resModal.body or ""
        assertf(contains(body, langSpec.marker) and contains(body, paths[1]),
            "localized uncertain outcome message missing marker for " .. langSpec.code .. ": " .. body)
    end
    setLanguage("en")

    print("PASS u1a-32-v3-r2-truthful-cleanup-outcomes")
end

local function test33_v3R3DiagnosticContainmentAndLeaseOwnership()
    local function freshTrashMenu(label)
        local h, rt = openMenu("Other", { label = label })
        h.state = h.base .. "/state"
        rt.runtimeState = h.state
        realExecute("mkdir -p " .. q(h.state))
        local t = mkTrash(h, "models", "20261010-010101")
        assertf(offerAndAwait(rt) == "modal", "leftover trash modal opened")
        runTick(0, 0)
        return h, rt, t
    end

    -- (a) Reporting exception after confirmed launch (S3 / F2): must NOT rewrite outcome to "nothing was removed"
    do
        local _, _, t = freshTrashMenu("u1a-33-s3")
        local bYes = modalBtn("yes")
        local origReport = setupLeftoverTrashReport
        local reportCalls = 0
        setupLeftoverTrashReport = function(text, isError, context)
            reportCalls = reportCalls + 1
            if reportCalls == 1 then
                error("first result rendering failed")
            end
            return origReport(text, isError, context)
        end
        world.deferred = {}
        local ok, err = pcall(runTick, 0, 1, bYes.x + 2, bYes.y + 2)
        setupLeftoverTrashReport = origReport
        assertf(ok and reportCalls == 2 and #world.deferred == 1, "S3 report error contained and retried once: " .. tostring(err))
        assertf(waitFor(function() return not exists(t) end, 5), "target cleaned up by background job")
        local body = menu().confirmModal and menu().confirmModal.body or ""
        assertf(contains(body, "background cleanup was started") and not contains(body, "nothing was removed"),
            "S3 fixed: reporting retry preserved truthful started text and never claimed nothing was removed: " .. body)
    end

    -- (b) Primary audit logger throws (S4 / F4) AND fallback reporting also throws
    do
        local h, _, t = freshTrashMenu("u1a-33-s4-both-throw")
        local bYes = modalBtn("yes")
        local origOpen = io.open
        local origReport = setupLeftoverTrashReport
        io.open = function(path, mode)
            if path == h.audit and mode == "a" then
                return {
                    write = function() error("audit write exception") end,
                    close = function() end,
                }
            end
            return origOpen(path, mode)
        end
        setupLeftoverTrashReport = function()
            error("report modal rendering also failed")
        end
        world.deferred = {}
        local ok, err = pcall(runTick, 0, 1, bYes.x + 2, bYes.y + 2)
        io.open = origOpen
        setupLeftoverTrashReport = origReport
        assertf(ok and #world.deferred == 1 and menu() ~= nil,
            "S4 fixed: combined logger + reporter exceptions contained with 1 surviving menu chain: " .. tostring(err))
        assertf(menu().confirmModal == nil, "no stale confirmModal left behind when reporting fails")
        assertf(exists(t), "trash untouched when pre-launch audit failed")
        assertf(contains(menu().noticeText or "", "audit write exception") and contains(menu().noticeText or "", "audit log unavailable"),
            "noticeText preserves original error and notes audit log unavailable without claiming diagnostics were recorded: "
            .. tostring(menu().noticeText))
    end

    -- (c) Cancellation/refusal error when audit logger ALSO throws
    do
        local h, _, t = freshTrashMenu("u1a-33-cancel-both-throw")
        local origRemember = setupLeftoverTrashRememberRefusal
        local origOpen = io.open
        setupLeftoverTrashRememberRefusal = function() error("refusal write fault") end
        io.open = function(path, mode)
            if path == h.audit and mode == "a" then
                return {
                    write = function() error("audit write fault on cancel") end,
                    close = function() end,
                }
            end
            return origOpen(path, mode)
        end
        world.deferred = {}
        local ok, err = pcall(runTick, 27, 0)
        setupLeftoverTrashRememberRefusal = origRemember
        io.open = origOpen
        assertf(ok and #world.deferred == 1 and menu() ~= nil and menu().confirmModal == nil and exists(t),
            "cancellation + audit failure contained with 1 menu chain: " .. tostring(err))
        assertf(EXT.values.leftoverTrashRefused == nil and (EXT.values.leftoverTrashBusy or "") == "",
            "failed refusal not stored and busy lease released")
        assertf(contains(menu().noticeText or "", "Could not save refusal") and contains(menu().noticeText or "", "audit log unavailable"),
            "user informed of failed refusal and unavailable audit log: " .. tostring(menu().noticeText))
    end

    -- (d) Exception after a modal callback changes menu ownership (replaces or closes menu then raises)
    do
        local _, rt = openMenu("Other", { label = "u1a-33-ownership-throw" })
        local first = menu()
        local second = nil
        setupOpenConfirmModal(first, {
            id = "replace-then-throw",
            title = "Replace then throw",
            body = "Replaces SETUP_MENU and then throws",
            onConfirm = function()
                OptionalModels.reopenMenu(rt, "fake.py")
                second = menu()
                error("error after menu replacement")
            end,
        })
        runTick(9, 0) -- focus Yes
        world.deferred = {}
        local ok, err = pcall(runTick, 13, 0)
        assertf(ok and first.closed == true and menu() == second and #world.deferred == 1,
            "exception after menu replacement contained; replacement menu has sole owned tick: " .. tostring(err))
        assertf(second.noticeText == nil, "old menu error does not corrupt replacement menu noticeText")
    end

    -- (e) Per-question busy-lease ownership (S5 / F5): expired invocation A finishing late must NOT clear B's newer lease
    do
        local function loadIsolatedInstance(h)
            local env = setmetatable({}, { __index = _G })
            env._G = env
            env.STEMWERK_SETUP_TEST_HOOKS = {}
            env.STEMWERK_SETUP_HEADLESS_TEST = true
            env.reaper = {}
            for k, v in pairs(reaper) do env.reaper[k] = v end
            env.gfx = {}
            for k, v in pairs(gfx) do env.gfx[k] = v end
            env.gfx.init = function() end
            env.gfx.quit = function() end
            env.reaper.defer = function() end
            local chunk
            if setfenv then
                chunk = assert(loadfile(TARGET))
                setfenv(chunk, env)
            else
                chunk = assert(loadfile(TARGET, "t", env))
            end
            chunk()
            env.startExistingRuntimeSetupMenu(runtimeObj(h), "fake.py")
            return env
        end

        local h, rt, t1 = freshTrashMenu("u1a-33-s5")
        local aMenu = menu()
        local aModal = aMenu.confirmModal
        local origTime = os.time
        local t0 = origTime()
        local aLease = EXT.values.leftoverTrashBusy
        assertf(setupLeftoverTrashParseLease(aLease).since == t0, "A holds initial lease")

        -- Advance clock past 600s lease expiry; instance B opens consent and acquires a newer lease
        os.time = function() return t0 + 601 end
        local bInst = loadIsolatedInstance(h)
        assertf(offerAndAwait(rt, bInst) == "modal", "B acquires newer lease after A expiry")
        local bLease = EXT.values.leftoverTrashBusy
        assertf(setupLeftoverTrashParseLease(bLease).since == t0 + 601 and setupLeftoverTrashParseLease(bLease).serial ~= setupLeftoverTrashParseLease(aLease).serial, "B lease is distinct from A lease")

        -- Now A's expired modal resolves with Yes: A must NOT clear B's lease and must NOT launch delete!
        aModal.focusedIndex = 1
        setupHandleConfirmModalInput(aMenu, aModal, 13, {})
        assertf(EXT.values.leftoverTrashBusy == bLease,
            "S5 fixed: expired A did NOT clear B's active lease, got " .. tostring(EXT.values.leftoverTrashBusy))
        assertf(exists(t1), "expired A did not launch cleanup while B owned the lease")

        -- Instance C attempting to offer while B is still pending must be blocked as "busy"!
        local cInst = loadIsolatedInstance(h)
        assertf(offerAndAwait(rt, cInst) == "busy",
            "S5 fixed: C is blocked by B's surviving lease")

        -- When B itself declines (Esc), B owns bLease so B cleanly releases leftoverTrashBusy
        local bMenu = bInst.STEMWERK_SETUP_TEST_HOOKS.getSetupMenu()
        bInst.setupHandleConfirmModalInput(bMenu, bMenu.confirmModal, 27, {})
        os.time = origTime
        assertf(EXT.values.leftoverTrashBusy == "", "B released its own lease on completion")
    end

    -- (f) Invalid physical key-status query (nil, non-numeric, negative) fails closed (K7)
    for _, mode in ipairs({ "nil", "nonnumeric", "negative" }) do
        local h = openMenu("Other", { label = "u1a-33-k7-" .. mode })
        h.state = h.base .. "/state"
        menu().runtime.runtimeState = h.state
        realExecute("mkdir -p " .. q(h.state))
        clickCard(setupText("setup_choice_delete_models_label", "Delete models..."))
        local held = {}
        local qk = {}
        local origGetchar = gfx.getchar
        gfx.getchar = function(code)
            if code and code ~= 0 then
                return held[code] and 1 or 0
            end
            return table.remove(qk, 1) or 0
        end
        local function kTick(ch)
            if ch and ch ~= 0 then qk[#qk + 1] = ch end
            existingRuntimeSetupMenuTick()
        end
        kTick(9)  -- Tab to Yes in Stage 1 (with Enter/Space released)
        held[13] = true
        kTick(13) -- Confirm Stage 1 with Enter held -> Stage 2 opens with waitKeyRelease = true
        assertf(menu().confirmModal and menu().confirmModal.step == 2 and menu().confirmModal.waitKeyRelease == true,
            "Stage 2 opened with waitKeyRelease=true")
        -- Fault-inject invalid physical key-status results on gfx.getchar(13) / gfx.getchar(32)
        gfx.getchar = function(code)
            if code and code ~= 0 then
                if mode == "nil" then return nil
                elseif mode == "negative" then return -1
                else return "unsupported" end
            end
            return table.remove(qk, 1) or 0
        end
        kTick(0)  -- Empty char queue frame while physical key status is invalid
        kTick(9)  -- Attempt Tab to Delete
        kTick(13) -- Attempt Enter to confirm Stage 2
        gfx.getchar = origGetchar
        assertf(menu().confirmModal ~= nil and menu().confirmModal.step == 2 and menu().confirmModal.waitKeyRelease == true,
            "K7 fixed: invalid physical key status (" .. mode .. ") failed closed and kept waitKeyRelease=true")
        assertf(#world.boxes == 0 and exists(h.models .. "/model_a.onnx"),
            "K7 fixed: models were not deleted under invalid key status (" .. mode .. ")")
    end

    print("PASS u1a-33-v3-r3-diagnostic-containment-and-lease-ownership")
end

test01_openingConsentKeepsGfxWindow()
test02_underlyingMenuDisabledWhileModalActive()
test03_defaultFocusIsNoOrCancel()
test04_enterWithDefaultFocusDeclines()
test05_explicitFocusChangeThenEnterAccepts()
test06_escapeDeclines()
test07_mouseYesAndNoSingleOutcome()
test08_heldMouseAndHeldKeyCannotRetrigger()
test09_windowCloseNeverConfirms()
test10_modalDismissalRestoresMenuNavigation()
test11_repeatedDefersCannotDispatchTwice()
test12_longLocalizedTextFitsLayout()
test13_f4OptionalModelAcceptLifecycle()
test14_f4DeclineAndEscapeLeaveSetupUsable()
test15_f4LaunchFailureLeavesSetupUsable()
test16_f4LaterConsentWorksAfterDismissal()
test17_f4RepairDoesNotDownloadOptionalModels()
test18_noDestructiveOpWithoutConsent()
test19_deleteModelsAndRuntimeRetainH3Safety()
test20_h3bNoLeftoversBaseline()
test21_h3bNoPersistsRefusedSet()
test22_h3bYesUsesGuardedLauncher()
test23_h3bChangedTargetSetFailsClosed()
test24_unsafeTargetAndRejectedOverrideEffective()
test25_failedCleanupEligibleForFreshConsent()
test26_activeCleanupCannotBeRelaunchedByUi()
test27_singleTerminalOutcomeAndCrossPlatform()
test28_r1HeldKeyAndRepeatSafety()
test29_r2SingleMenuLoopOwnership()
test30_r3DeferredCallbackExceptionContainment()
test31_v3R1GenerationBoundMenuOwnership()
test32_v3R2TruthfulCleanupOutcomes()
test33_v3R3DiagnosticContainmentAndLeaseOwnership()

print("ALL PASS run_u1a_setup_consent_headless")
