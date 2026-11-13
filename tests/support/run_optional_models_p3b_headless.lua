-- Headless behavioural tests for the P3b "Optional models" Setup flow
-- (Linux + macOS) in STEMwerk_Setup_Internal.lua.
--
-- Drives the REAL production script (dofile, like the other
-- tests/support/run_*_headless.lua harnesses) and the real OptionalModels
-- table. Only the outside world is stubbed: reaper.ShowMessageBox (records the
-- dialogs and answers from a queue), reaper.ExecProcess / os.execute (record
-- every command; `list` / `status` answer with real provisioner output captured
-- by the pytest wrapper), gfx, reaper.defer. Nothing is ever downloaded and no
-- command is really run.
--
-- Environment (set by tests/test_p3b_setup_optional_models.py):
--   P3B_LIST_OUT / P3B_STATUS_MISSING / P3B_STATUS_INVALID: files holding the
--   real `stemwerk_model_provision.py list|status` JSON lines.

local SEP = package.config:sub(1, 1)

local function assertf(condition, message)
    if not condition then
        error(message, 2)
    end
end

local function scriptDir()
    local info = debug.getinfo(1, "S")
    local source = (info and info.source) or ""
    local path = source:match("^@(.*)$") or source
    return path:match("^(.*)[/\\][^/\\]+$") or "."
end

local REPO_ROOT = scriptDir() .. "/../.."

local function readAll(path)
    local f = assert(io.open(path, "r"))
    local content = f:read("*a")
    f:close()
    return content
end

local LIST_OUT = readAll(assert(os.getenv("P3B_LIST_OUT")))
local STATUS_MISSING = readAll(assert(os.getenv("P3B_STATUS_MISSING")))
local STATUS_INVALID = readAll(assert(os.getenv("P3B_STATUS_INVALID")))
local STATUS_INSTALLED = STATUS_MISSING:gsub('"state": "not_installed"', '"state": "installed"')
STATUS_INSTALLED = STATUS_INSTALLED:gsub('"state": "missing"', '"state": "ok"')

local tmpCounter = 0
local function mkTempDir(suffix)
    tmpCounter = tmpCounter + 1
    local base = os.getenv("TMPDIR") or "/tmp"
    local dir = base .. "/stemwerk-p3b-" .. tostring(suffix) .. "-" .. tostring(os.time()) .. "-" .. tostring(tmpCounter)
        .. "-" .. tostring(math.random(1, 999999))
    os.execute("mkdir -p '" .. dir .. "'")
    return dir
end

local function writeFile(path, content)
    local f = assert(io.open(path, "w"))
    f:write(content)
    f:close()
end

local function fileExistsPlain(path)
    local f = io.open(path, "r")
    if f then f:close() return true end
    return false
end

local realExecute = os.execute

-- Setup resolves its bootstrap scripts relative to its own install root, so the
-- production tree (minus the big vendored core, which Setup never reads) is copied
-- once into a temp "install" and loaded from there: same files, installed layout.
local INSTALL_DIR = mkTempDir("install")
assertf(realExecute("cp -R '" .. REPO_ROOT .. "/scripts/reaper/.' '" .. INSTALL_DIR .. "' && rm -rf '" .. INSTALL_DIR .. "/vendor'"),
    "could not stage the install copy")
local TARGET = INSTALL_DIR .. "/_internal/STEMwerk_Setup_Internal.lua"

-- --- world state recorded by the stubs --------------------------------------
local world

local function newWorld()
    world = {
        boxes = {},          -- { title, text, type }
        answers = {},        -- queue of ShowMessageBox answers (default 7 = No)
        execs = {},          -- every reaper.ExecProcess command
        execTimeouts = {},   -- the timeout each ExecProcess call was given (same index as execs)
        shells = {},         -- every os.execute command
        deferred = {},       -- reaper.defer callbacks
        menuReopened = 0,
        statusOut = STATUS_MISSING,
        listOut = LIST_OUT,
        gfxInit = 0,
        gfxQuit = 0,
        pidAlive = false,
    }
end

local function installStubs(reportedOS, macArch, lang)
    newWorld()
    OPTIONAL_MODEL_INSTALL = nil
    OptionalModels = nil
    STEMWERK_SETUP_HEADLESS_TEST = true
    STEMWERK_SETUP_TEST_HOOKS = {}
    MAC_ARCH = macArch
    reaper = {
        ShowMessageBox = function(text, title, kind)
            world.boxes[#world.boxes + 1] = { title = title, text = text, type = kind }
            if #world.answers > 0 then
                return table.remove(world.answers, 1)
            end
            return 7
        end,
        GetOS = function() return reportedOS end,
        GetExtState = function() return "" end,
        SetExtState = function() end,
        HasExtState = function() return false end,
        DeleteExtState = function() end,
        ShowConsoleMsg = function() end,
        defer = function(fn) world.deferred[#world.deferred + 1] = fn end,
        GetResourcePath = function() return "/tmp" end,
        get_action_context = function() return "", "" end,
        ExecProcess = function(cmd, _timeout)
            world.execs[#world.execs + 1] = cmd
            world.execTimeouts[#world.execs] = _timeout
            local mode = cmd:match("stemwerk_model_provision%.py%s+(%a+)%s*$")
            if mode == "list" then return "0\n" .. world.listOut end
            if mode == "status" then return "0\n" .. world.statusOut end
            return "0\n"
        end,
    }
    gfx = {
        init = function() world.gfxInit = world.gfxInit + 1 end,
        quit = function() world.gfxQuit = world.gfxQuit + 1 end,
        update = function() end,
        set = function() end,
        rect = function() end,
        setfont = function() end,
        drawstr = function() end,
        measurestr = function(s) return #tostring(s) * 7 end,
        getchar = function() return 0 end,
        mouse_wheel = 0, mouse_cap = 0, mouse_x = 0, mouse_y = 0, x = 0, y = 0,
        w = 560, h = 220,
    }
    os.execute = function(cmd)
        world.shells[#world.shells + 1] = tostring(cmd)
        if tostring(cmd):find("kill %-0") then
            return world.pidAlive and true or false
        end
        if tostring(cmd):find("^mkdir") or tostring(cmd):find("^rm ") then
            return realExecute(cmd)
        end
        return true
    end
    local ok, err = pcall(dofile, TARGET)
    assertf(ok, "failed to load " .. TARGET .. " for GetOS()=" .. tostring(reportedOS) .. ": " .. tostring(err))
    assertf(type(OptionalModels) == "table", "OptionalModels was not exposed")
    -- Loading the script from a worktree shows one unrelated "non-canonical install
    -- location" notice and may run helper commands; none of that is under test.
    world.boxes, world.execs, world.shells, world.deferred, world.execTimeouts = {}, {}, {}, {}, {}
    -- the language is process-global state: every scenario starts in English unless it asks otherwise
    setLanguage(lang or "en")
    startExistingRuntimeSetupMenu = function()
        world.menuReopened = world.menuReopened + 1
    end
end

local function mkRuntime(label)
    local base = mkTempDir(label)
    local runtime = {
        base = base,
        runtimeState = base .. "/state",
        runtimeLogs = base .. "/logs",
        venvDir = base .. "/.venv",
        venvPython = base .. "/.venv/bin/python",
    }
    realExecute("mkdir -p '" .. runtime.runtimeState .. "' '" .. runtime.runtimeLogs .. "'")
    return runtime
end

local function buildChoices(runtime)
    local choices = buildSetupMenuChoices(runtime, {})
    refreshSetupMenuChoiceLabels({ choices = choices })
    return choices
end

local function idsOf(choices)
    local ids = {}
    for _, c in ipairs(choices) do ids[#ids + 1] = c.id end
    return ids
end

local function findChoice(choices, id)
    for _, c in ipairs(choices) do
        if c.id == id then return c end
    end
    return nil
end

local function contains(haystack, needle)
    return tostring(haystack):find(needle, 1, true) ~= nil
end

local function countContaining(list, needle)
    local n = 0
    for _, item in ipairs(list) do
        if contains(item, needle) then n = n + 1 end
    end
    return n
end

local function launchedInstallCommands()
    local out = {}
    for _, cmd in ipairs(world.execs) do
        if contains(cmd, "install-model") then out[#out + 1] = cmd end
    end
    for _, cmd in ipairs(world.shells) do
        if contains(cmd, "install-model") then out[#out + 1] = cmd end
    end
    return out
end

local function anyProvisionerInstall()
    for _, list in ipairs({ world.execs, world.shells }) do
        for _, cmd in ipairs(list) do
            if contains(cmd, "stemwerk_model_provision.py") and cmd:find("%sinstall%s") then return true end
            if contains(cmd, "--consent") then return true end
        end
    end
    return false
end

-- Runs the card's click handler once with the given answers to the dialogs.
local function runCard(runtime, answers, statusOut)
    world.answers = answers or {}
    if statusOut then world.statusOut = statusOut end
    OptionalModels.runFlow(runtime, "/fixture/audio_separator_process.py")
end

-- ===========================================================================
-- 1) The card: present on Linux and both macOS architectures, absent on Windows
-- ===========================================================================
local function testCardPresentOnLinux()
    installStubs("Other", nil)
    local choices = buildChoices(mkRuntime("linux-card"))
    local card = findChoice(choices, "optional-models")
    assertf(card ~= nil, "Linux must offer the Optional models card: " .. table.concat(idsOf(choices), ","))
    assertf(card.label == setupText("setup_choice_optional_models_label", "?") and card.label ~= "?"
        and card.label ~= "setup_choice_optional_models_label", "card label must come from the real choices model")
    assertf(card.sub == setupText("setup_choice_optional_models_sub", "?") and card.sub ~= "?", "card subtitle must be set")
    assertf(setupSummaryLabel("optional-models", "?") ~= "?", "the card needs a Modes-legend label")
    print("PASS card-present-on-linux")
end

local function testCardPresentOnMacArm()
    installStubs("OSX64", "arm64")
    local choices = buildChoices(mkRuntime("mac-arm-card"))
    assertf(findChoice(choices, "optional-models") ~= nil, "Apple Silicon must offer the Optional models card")
    assertf(findChoice(choices, "drumsep-runtime") ~= nil, "Apple Silicon keeps the Drum Kit runtime card")
    print("PASS card-present-on-macos-apple-silicon")
end

local function testCardPresentOnMacIntelAndNotGatedByDksPolicy()
    installStubs("OSX64", "x86_64")
    local choices = buildChoices(mkRuntime("mac-intel-card"))
    assertf(isIntelMacDksUnsupported() == true, "fixture: Intel macOS is the DKS-unsupported case")
    assertf(findChoice(choices, "drumsep-runtime") == nil, "Intel macOS still hides the Drum Kit runtime")
    assertf(findChoice(choices, "optional-models") ~= nil,
        "the Intel-Mac Drum Kit policy must NOT gate the Optional models card: " .. table.concat(idsOf(choices), ","))
    assertf(OptionalModels.isIntelMacCpuOnly() == true, "Intel macOS is CPU-only for models")
    print("PASS card-present-on-macos-intel-not-gated-by-dks-policy")
end

local function testCardAbsentAndFlowInertOnWindows()
    installStubs("Win64", nil)
    local runtime = mkRuntime("win-card")
    local choices = buildChoices(runtime)
    assertf(findChoice(choices, "optional-models") == nil, "Windows must not show the card (the installer owns model installs)")
    assertf(#choices == 5, "Windows menu stays the five read-only choices, got " .. #choices)
    local boxesBefore, execsBefore = #world.boxes, #world.execs
    OptionalModels.runFlow(runtime, "/fixture/x.py")
    assertf(#world.boxes == boxesBefore and #world.execs == execsBefore, "runFlow must be a no-op on Windows")
    assertf(#OptionalModels.reverifyAfterRepair(runtime) == 0 and #world.execs == execsBefore, "Windows repair re-verify is a no-op")
    print("PASS card-absent-and-flow-inert-on-windows")
end

-- ===========================================================================
-- 2) Card content (catalog-driven) and the Intel CPU-only indication
-- ===========================================================================
local function firstConsentBox()
    for _, box in ipairs(world.boxes) do
        if box.type == 4 then return box end
    end
    return nil
end

local function testConsentDialogNamesModelSourceSizeCreditAndFolder()
    installStubs("Other", nil)
    local runtime = mkRuntime("consent-content")
    runCard(runtime, { 7 })
    local box = firstConsentBox()
    assertf(box ~= nil, "a not-installed model must trigger a Yes/No consent dialog (type 4)")
    assertf(contains(box.text, "De-Reverb (Reverb HQ By FoxJoy)"), "consent must name the model (from the catalog): " .. box.text)
    assertf(contains(box.text, "github.com"), "consent must name the source host: " .. box.text)
    assertf(contains(box.text, "64 MB"), "consent must state the size: " .. box.text)
    assertf(contains(box.text, "Ultimate Vocal Remover project; FoxJoy"), "consent must carry the credit line: " .. box.text)
    assertf(contains(box.text, "Nothing is downloaded unless you answer Yes"), "consent must say nothing happens without Yes: " .. box.text)
    assertf(not contains(box.text, "<"), "no unfilled <token> may reach the user: " .. box.text)
    assertf(contains(box.text, "Not installed"), "the status is shown: " .. box.text)
    print("PASS consent-dialog-names-model-source-size-credit-folder")
end

local function slowNoteText()
    return OptionalModels.text("optmodel_cpu_only_note")
end

local function testIntelConsentCarriesTheCpuOnlySlowIndication()
    installStubs("OSX64", "x86_64")
    runCard(mkRuntime("intel-slow"), { 7 })
    local box = firstConsentBox()
    assertf(box ~= nil, "Intel Macs are offered the model")
    assertf(contains(box.text, slowNoteText()) and contains(box.text, "CPU only, slow"),
        "Intel consent must say CPU only / slow: " .. box.text)
    -- installed model: the details dialog repeats it
    installStubs("OSX64", "x86_64")
    runCard(mkRuntime("intel-slow-installed"), {}, STATUS_INSTALLED)
    assertf(contains(world.boxes[1].text, slowNoteText()), "Intel details for an installed model keep the CPU-only note: " .. world.boxes[1].text)
    print("PASS intel-consent-carries-cpu-only-slow-indication")
end

local function testNoSlowIndicationOffIntel()
    for _, case in ipairs({ { "Other", nil, "linux" }, { "OSX64", "arm64", "arm64" } }) do
        installStubs(case[1], case[2])
        runCard(mkRuntime("noslow-" .. case[3]), { 7 })
        local box = firstConsentBox()
        assertf(box ~= nil and not contains(box.text, slowNoteText()),
            case[3] .. " must not claim CPU-only/slow: " .. tostring(box and box.text))
    end
    print("PASS no-slow-indication-on-linux-and-apple-silicon")
end

local function testInstalledModelShowsDetailsAndOffersNoInstall()
    installStubs("Other", nil)
    local runtime = mkRuntime("installed")
    runCard(runtime, {}, STATUS_INSTALLED)
    assertf(#world.boxes == 1 and world.boxes[1].type == 0, "installed: one informational box, no question")
    assertf(contains(world.boxes[1].text, "Installed and verified"), world.boxes[1].text)
    assertf(firstConsentBox() == nil and #launchedInstallCommands() == 0 and not anyProvisionerInstall(), "no install offered")
    assertf(world.menuReopened == 1, "the menu comes back")
    print("PASS installed-model-shows-details-and-offers-no-install")
end

local function testDamagedModelOffersReinstallConsent()
    installStubs("Other", nil)
    runCard(mkRuntime("damaged"), { 7 }, STATUS_INVALID)
    local box = firstConsentBox()
    assertf(box ~= nil and contains(box.text, "damaged or incomplete") and contains(box.text, "is not deleted"),
        "a damaged model gets the reinstall consent (old file is kept): " .. tostring(box and box.text))
    print("PASS damaged-model-offers-reinstall-consent-and-says-file-is-kept")
end

local function testToolUnavailableIsReportedAndNonFatal()
    installStubs("Other", nil)
    world.listOut = "Traceback (most recent call last): boom\n"
    local runtime = mkRuntime("unavailable")
    runCard(runtime, {})
    assertf(#world.boxes == 1 and contains(world.boxes[1].text, "could not run its model tool"), "clear message: " .. tostring(world.boxes[1] and world.boxes[1].text))
    assertf(world.menuReopened == 1 and #launchedInstallCommands() == 0, "Setup goes on; nothing launched")
    print("PASS model-tool-unavailable-is-reported-and-non-fatal")
end

-- ===========================================================================
-- 3) Consent gate
-- ===========================================================================
local function testDecliningChangesNothing()
    for _, answer in ipairs({ 7, 0, 2 }) do -- No, closed dialog, other
        installStubs("Other", nil)
        local runtime = mkRuntime("decline-" .. answer)
        runCard(runtime, { answer })
        assertf(#launchedInstallCommands() == 0 and not anyProvisionerInstall(), "answer " .. answer .. ": nothing may be launched")
        assertf(#world.shells == 0 or countContaining(world.shells, "bootstrap") == 0, "answer " .. answer .. ": no bootstrap shell-out")
        assertf(OPTIONAL_MODEL_INSTALL == nil, "no install in flight")
        assertf(not fileExistsPlain(runtime.runtimeState .. "/optional_model_install.env"), "no install state written")
        assertf(not fileExistsPlain(runtime.runtimeState .. "/optional_model_install.pid"), "no pid written")
        local log = readAll(runtime.runtimeLogs .. "/optional_models.log")
        assertf(contains(log, "declined") and contains(log, "nothing was downloaded"), "the decline is logged: " .. log)
        assertf(world.menuReopened == 1, "back to the Setup menu")
    end
    print("PASS declining-the-consent-changes-nothing-and-logs-nothing-downloaded")
end

local function testYesLaunchesWithExplicitConsentOnLinux()
    installStubs("Other", nil)
    local runtime = mkRuntime("yes-linux")
    runCard(runtime, { 6 })
    local cmds = launchedInstallCommands()
    assertf(#cmds == 1, "exactly one install launch, got " .. #cmds)
    local cmd = cmds[1]
    assertf(contains(cmd, "--mode install-model --model dereverb --consent dereverb"), "explicit model + consent arguments: " .. cmd)
    assertf(contains(cmd, "STEMwerk_Bootstrap_Linux.sh") and not contains(cmd, "drumsep"), "the Linux bootstrap, nothing Drum-Kit: " .. cmd)
    assertf(OPTIONAL_MODEL_INSTALL ~= nil and OPTIONAL_MODEL_INSTALL.row.id == "dereverb", "an install is in flight")
    local state = readAll(runtime.runtimeState .. "/optional_model_install.env")
    assertf(contains(state, "STATUS=running") and contains(state, "MODE=install-model"), "own state file: " .. state)
    assertf(not fileExistsPlain(runtime.runtimeState .. "/bootstrap.env"), "the runtime state is never touched")
    assertf(not fileExistsPlain(runtime.runtimeState .. "/capabilities.env"), "capabilities are never touched")
    print("PASS yes-launches-install-model-with-explicit-consent-linux")
end

local function testYesOnMacosDefersTheLaunchToTheFirstTick()
    installStubs("OSX64", "arm64")
    local runtime = mkRuntime("yes-mac")
    runCard(runtime, { 6 })
    assertf(#world.execs == 2 and countContaining(world.execs, "install-model") == 0,
        "macOS: nothing launched before the first tick (only list/status ran)")
    OptionalModels.tick()
    local cmds = launchedInstallCommands()
    assertf(#cmds == 1 and contains(cmds[1], "STEMwerk_Bootstrap_macOS.sh")
        and contains(cmds[1], "--model dereverb --consent dereverb"), "macOS launch on the first tick: " .. tostring(cmds[1]))
    print("PASS yes-launches-install-model-on-macos-first-tick")
end

local function testStartInstallRefusesWithoutMatchingConsent()
    installStubs("Other", nil)
    local runtime = mkRuntime("no-consent")
    local row = { id = "dereverb", name = "x", bytes = 1, host = "h", state = "not_installed", dir = "d" }
    for _, consent in ipairs({ "", "other", "vocals_hq" }) do
        assertf(OptionalModels.startInstall(runtime, "/x.py", row, consent) == false, "consent '" .. consent .. "' must be refused")
    end
    assertf(OptionalModels.startInstall(runtime, "/x.py", row, nil) == false, "nil consent must be refused")
    assertf(#launchedInstallCommands() == 0 and OPTIONAL_MODEL_INSTALL == nil, "nothing launched")
    assertf(OptionalModels.startInstall(runtime, "/x.py", { id = "../evil", name = "x" }, "../evil") == false, "bad ids are refused")
    print("PASS start-install-refuses-without-matching-consent")
end

local function testSecondInstallWhileOneRunsIsRefused()
    installStubs("Other", nil)
    local runtime = mkRuntime("busy")
    writeFile(runtime.runtimeState .. "/optional_model_install.pid", "12345\n")
    world.pidAlive = true
    runCard(runtime, { 6 })
    assertf(#launchedInstallCommands() == 0, "no second installer may start (the provisioner has no lock)")
    assertf(contains(world.boxes[#world.boxes].text, "already running"), "tell the user: " .. world.boxes[#world.boxes].text)
    print("PASS second-install-while-one-runs-is-refused")
end

-- ===========================================================================
-- 4) Exit-code mapping
-- ===========================================================================
local EXPECTED = {
    [0] = { kind = "success", needle = "downloaded, verified and installed" },
    [10] = { kind = "success", needle = "already installed and verified" },
    [20] = { kind = "declined", needle = "No consent was given" },
    [21] = { kind = "blocked", needle = "not allowed in this context" },
    [30] = { kind = "failure", needle = "The download failed" },
    [31] = { kind = "failure", needle = "integrity check" },
    [32] = { kind = "failure", needle = "moved aside" },
    [33] = { kind = "failure", needle = "not enough free disk space" },
    [34] = { kind = "failure", needle = "could not write to the models folder" },
    [130] = { kind = "cancelled", needle = "cancelled" },
}

local function finishWithExit(code, resultJson)
    installStubs("Other", nil)
    local runtime = mkRuntime("exit-" .. tostring(code))
    runCard(runtime, { 6 })
    assertf(OPTIONAL_MODEL_INSTALL ~= nil, "an install must be in flight")
    local state = "STATUS=" .. ((code == 0 or code == 10) and "ok" or "failed") .. "\nOPTIONAL_MODEL_ID=dereverb\n"
    if code then state = state .. "OPTIONAL_MODEL_EXIT=" .. tostring(code) .. "\n" end
    writeFile(runtime.runtimeState .. "/optional_model_install.env", state)
    if resultJson then
        local f = io.open(runtime.runtimeLogs .. "/optional_models.log", "a")
        f:write(resultJson .. "\n")
        f:close()
    end
    world.boxes = {}
    OptionalModels.tick()
    assertf(OPTIONAL_MODEL_INSTALL == nil, "the install is finished")
    assertf(#world.boxes == 1, "one final message, got " .. #world.boxes)
    assertf(world.menuReopened == 1, "non-fatal: Setup continues with the menu (exit " .. tostring(code) .. ")")
    return world.boxes[1], runtime
end

local function testEveryExitCodeHasItsOwnClearMessage()
    local seen = {}
    for code, expected in pairs(EXPECTED) do
        local box = finishWithExit(code)
        assertf(contains(box.text, expected.needle), "exit " .. code .. ": expected '" .. expected.needle .. "' in: " .. box.text)
        assertf(not contains(box.text, "<"), "exit " .. code .. ": unfilled token: " .. box.text)
        assertf((box.type == 0) == (expected.kind == "success"), "exit " .. code .. ": success is informational, everything else is a warning")
        assertf(OptionalModels.outcomeForExit(code).kind == expected.kind, "exit " .. code .. " kind")
        local body = box.text:gsub("\n\nYour STEMwerk installation is not affected.*$", "")
        assertf(seen[body] == nil, "exit " .. code .. " must not share its message with exit " .. tostring(seen[body]))
        seen[body] = code
    end
    print("PASS every-exit-code-has-its-own-clear-message")
end

local function testFailuresReassureAndPointAtTheLog()
    for _, code in ipairs({ 30, 31, 32, 33, 34, 130 }) do
        local box, runtime = finishWithExit(code)
        assertf(contains(box.text, "Your STEMwerk installation is not affected") and contains(box.text, runtime.runtimeLogs .. "/optional_models.log"),
            "exit " .. code .. ": must say Setup is unaffected and give the log path: " .. box.text)
    end
    print("PASS failures-reassure-and-point-at-the-log")
end

local function testUnexpectedAndMissingExitCodesAreHandled()
    for _, code in ipairs({ 1, 2, 3, 99 }) do
        local box = finishWithExit(code)
        assertf(contains(box.text, "unexpected problem"), "exit " .. code .. ": generic failure message: " .. box.text)
    end
    -- the process vanished without writing a result
    installStubs("Other", nil)
    local runtime = mkRuntime("vanished")
    runCard(runtime, { 6 })
    OPTIONAL_MODEL_INSTALL.startedAt = os.time() - 60
    world.boxes = {}
    OptionalModels.tick()
    assertf(#world.boxes == 1 and contains(world.boxes[1].text, "lost track of the installation") and world.menuReopened == 1, "a vanished process is a handled failure")
    print("PASS unexpected-and-missing-exit-codes-are-handled")
end


-- ===========================================================================
-- 4b) F2: how the worker is launched, and who decides the verdict
-- ===========================================================================
-- reaper.ExecProcess has NO shell on Linux: it splits the line on spaces and quotes
-- (double and single quotes group, nothing is escaped or expanded). Emulated here.
local function execProcessTokens(cmd)
    local tokens, i, n = {}, 1, #cmd
    while i <= n do
        while i <= n and cmd:sub(i, i):find("%s") do i = i + 1 end
        if i > n then break end
        local tok = ""
        while i <= n and not cmd:sub(i, i):find("%s") do
            local c = cmd:sub(i, i)
            if c == '"' or c == "'" then
                local j = cmd:find(c, i + 1, true)
                assertf(j ~= nil, "unterminated quote in: " .. cmd)
                tok = tok .. cmd:sub(i + 1, j - 1)
                i = j + 1
            else
                tok = tok .. c
                i = i + 1
            end
        end
        tokens[#tokens + 1] = tok
    end
    return tokens
end

local function testTheWorkerIsLaunchedThroughAShellWrapperAndNeverBlocksTheUi()
    installStubs("Other", nil)
    local runtime = mkRuntime("launch-shape")
    runCard(runtime, { 6 })
    local cmds = launchedInstallCommands()
    assertf(#cmds == 1, "one launch")
    local argv = execProcessTokens(cmds[1])
    -- /bin/sh -c '<script>' sh <log> <pid> <worker command line>
    assertf(argv[1] == "/bin/sh" and argv[2] == "-c" and argv[4] == "sh", "wrapped in /bin/sh -c: " .. cmds[1])
    local script = argv[3]
    assertf(contains(script, "</dev/null") and contains(script, '>>"$l"') and contains(script, "2>&1")
        and contains(script, "&") and contains(script, 'echo $! > "$p"') and contains(script, '"$@"'),
        "the script detaches the worker (stdin/stdout/stderr redirected, backgrounded, pid captured): " .. tostring(script))
    assertf(argv[5] == runtime.runtimeLogs .. "/optional_models.log" and argv[6] == runtime.runtimeState .. "/optional_model_install.pid",
        "log and pid file are positional arguments: " .. tostring(argv[5]) .. " | " .. tostring(argv[6]))
    assertf(argv[7] == "/bin/sh" and contains(argv[8], "STEMwerk_Bootstrap_Linux.sh"), "the worker command follows: " .. tostring(argv[7]) .. " " .. tostring(argv[8]))
    -- no shell operator may reach the worker as a loose argument (ExecProcess would pass it on literally)
    for i = 1, #argv do
        if i ~= 3 then
            assertf(not argv[i]:find("[<>|&;]") and not argv[i]:find("$", 1, true),
                "shell syntax outside the -c script (argument " .. i .. "): " .. argv[i])
        end
    end
    local timeout = nil
    for idx, cmd in ipairs(world.execs) do if cmd == cmds[1] then timeout = world.execTimeouts[idx] end end
    assertf(type(timeout) == "number" and timeout > 0 and timeout <= 10000,
        "the launch never waits long for the worker (it returns at once): timeout " .. tostring(timeout))
    print("PASS worker-is-launched-through-a-shell-wrapper-and-never-blocks-the-ui")
end

local function appendLog(runtime, text)
    local f = io.open(runtime.runtimeLogs .. "/optional_models.log", "a")
    f:write(text .. "\n")
    f:close()
end

local function ownPid()
    local f = io.open("/proc/self/stat", "r")
    local pid = f and f:read("*l"):match("^(%d+)") or "1"
    if f then f:close() end
    return pid
end

local function testASlowInstallIsNeverReportedAsFailedWhileBytesFlow()
    installStubs("Other", nil)
    local runtime = mkRuntime("slow-install")
    runCard(runtime, { 6 })
    -- the wrapper shell is gone (its pid file never says alive) and the state file still says "running",
    -- exactly what the first live run left behind; the provisioner keeps logging progress
    world.boxes = {}
    OptionalModels.tick()                                    -- first observation of the log
    OPTIONAL_MODEL_INSTALL.startedAt = os.time() - 120       -- the install has been running for a long while
    for step = 1, 3 do
        appendLog(runtime, '{"bytes": ' .. (step * 1000) .. ', "event": "progress", "file": "f", "total": 66780123}')
        OptionalModels.tick()
        assertf(OPTIONAL_MODEL_INSTALL ~= nil and #world.boxes == 0, "step " .. step .. ": still working, no message while bytes flow")
    end
    assertf(contains(readAll(runtime.runtimeState .. "/optional_model_install.env"), "STATUS=running"), "fixture: state file never resolved")
    -- the provisioner's result line decides, even though the state file was never written
    appendLog(runtime, '{"display_name": "De-Reverb", "event": "result", "exit_code": 0, "status": "installed"}')
    OptionalModels.tick()
    assertf(OPTIONAL_MODEL_INSTALL == nil and #world.boxes == 1 and contains(world.boxes[1].text, "downloaded, verified and installed")
        and world.boxes[1].type == 0 and world.menuReopened == 1, "success comes from the result line: " .. tostring(world.boxes[1] and world.boxes[1].text))
    print("PASS slow-install-is-never-reported-as-failed-while-bytes-flow")
end

local function testAFailureResultLineIsReportedWithItsOwnMessage()
    installStubs("Other", nil)
    local runtime = mkRuntime("result-line-failure")
    runCard(runtime, { 6 })
    appendLog(runtime, '{"event": "result", "exit_code": 30, "status": "network_error"}')
    world.boxes = {}
    OptionalModels.tick()
    assertf(OPTIONAL_MODEL_INSTALL == nil and #world.boxes == 1 and contains(world.boxes[1].text, "The download failed"), "exit 30 from the result line")
    print("PASS failure-result-line-is-reported-with-its-own-message")
end

local function testAQuietButLiveWorkerIsNotDeclaredLost()
    installStubs("Other", nil)
    local runtime = mkRuntime("quiet-alive")
    runCard(runtime, { 6 })
    writeFile(runtime.runtimeState .. "/optional_model_install.pid", ownPid() .. "\n")
    world.pidAlive = true
    OPTIONAL_MODEL_INSTALL.startedAt = os.time() - 600
    world.boxes = {}
    OptionalModels.tick()
    assertf(OPTIONAL_MODEL_INSTALL ~= nil and #world.boxes == 0, "a live worker is never declared lost, however quiet")
    print("PASS quiet-but-live-worker-is-not-declared-lost")
end

local function testALostWorkerGetsATruthfulMessage()
    installStubs("Other", nil)
    local runtime = mkRuntime("lost-worker")
    runCard(runtime, { 6 })
    OPTIONAL_MODEL_INSTALL.startedAt = os.time() - 5
    world.boxes = {}
    OptionalModels.tick()
    assertf(OPTIONAL_MODEL_INSTALL ~= nil and #world.boxes == 0, "a dead worker is not declared lost before the grace period")
    OPTIONAL_MODEL_INSTALL.startedAt = os.time() - 120
    OptionalModels.tick()
    assertf(OPTIONAL_MODEL_INSTALL == nil and #world.boxes == 1 and world.menuReopened == 1, "after the grace period: one message, Setup goes on")
    local text = world.boxes[1].text
    assertf(contains(text, "lost track of the installation") and contains(text, "may still be running"), "truthful wording: " .. text)
    assertf(not contains(text, "Nothing was installed"), "it must not claim that nothing was installed: " .. text)
    assertf(contains(text, runtime.runtimeLogs .. "/optional_models.log"), "log path given")
    assertf(contains(readAll(runtime.runtimeLogs .. "/optional_models.log"), "(vanished) [no result was reported]"), "logged")
    print("PASS lost-worker-gets-a-truthful-message")
end

local function testTheStartLinuxSetupFallbackUsesTheSameWrapper()
    local f = io.open(TARGET, "r")
    local src = f:read("*a")
    f:close()
    assertf(src:find("cmd = setupBackgroundCommand(worker, logFile, pidFile, false)", 1, true), "the launcher-less Linux fallback goes through the wrapper")
    assertf(not src:find('.. " </dev/null >" .. quoteArg(logFile) .. " 2>&1 & echo $! > " .. quoteArg(pidFile)\n    end', 1, true),
        "no bare shell-operator launch is left in the Linux branch")
    print("PASS launcher-less-linux-fallback-uses-the-same-wrapper")
end

local function testQuarantineAndSpaceMessagesUseTheResultDetails()
    local box = finishWithExit(32,
        '{"event": "result", "exit_code": 32, "quarantined": [{"file": "m.onnx", "from": "/a/m.onnx", "to": "/a/m.onnx.invalid-20261112T010203Z"}], "status": "quarantined"}')
    assertf(contains(box.text, "m.onnx.invalid-20261112T010203Z"), "the quarantine name is shown: " .. box.text)
    box = finishWithExit(33, '{"event": "result", "exit_code": 33, "needed_bytes": 66780123, "free_bytes": 10485760, "status": "insufficient_space"}')
    assertf(contains(box.text, "64 MB needed") and contains(box.text, "10 MB free"), "needed/free are shown: " .. box.text)
    print("PASS quarantine-and-space-messages-use-the-result-details")
end

local function testProgressIsReadFromThisRunOnly()
    installStubs("Other", nil)
    local old = '=== optional model install started 1 model=dereverb ===\n{"bytes": 100, "event": "progress", "file": "f", "total": 100}\n'
    local new = '=== optional model install started 2 model=dereverb ===\n{"bytes": 25, "event": "progress", "file": "f", "total": 100}\n'
    assertf(OptionalModels.progressPercent(old .. new) == 25, "only the current run counts")
    assertf(OptionalModels.progressPercent(old .. '=== optional model install started 2 model=dereverb ===\n') == 0, "a new run starts at 0")
    assertf(OptionalModels.progressPercent("") == 0, "empty log")
    print("PASS progress-is-read-from-this-run-only")
end

-- ===========================================================================
-- 5) Repair never downloads
-- ===========================================================================
local function testRepairOnlyReverifiesAndNeverDownloads()
    installStubs("Other", nil)
    local runtime = mkRuntime("repair")
    -- installed: verified, silent
    world.statusOut = STATUS_INSTALLED
    local damaged = OptionalModels.reverifyAfterRepair(runtime)
    assertf(#damaged == 0 and #world.boxes == 0, "an installed model is verified silently")
    for _, cmd in ipairs(world.execs) do
        assertf(cmd:find("%s(list)%s*$") or cmd:find("%s(status)%s*$"), "repair may only run read-only modes, ran: " .. cmd)
    end
    assertf(not anyProvisionerInstall() and #launchedInstallCommands() == 0
        and countContaining(world.shells, "Bootstrap") == 0, "no install, no consent, no bootstrap")
    -- damaged: reported and pointed at the card, still no download
    installStubs("Other", nil)
    runtime = mkRuntime("repair-damaged")
    world.statusOut = STATUS_INVALID
    damaged = OptionalModels.reverifyAfterRepair(runtime)
    assertf(#damaged == 1 and damaged[1].id == "dereverb", "the damaged model is reported")
    assertf(#world.boxes == 1 and contains(world.boxes[1].text, "Repair does not download optional models")
        and contains(world.boxes[1].text, "Optional models"), "points at the card: " .. world.boxes[1].text)
    assertf(world.boxes[1].type ~= 4, "it is a notice, not a question that could start a download")
    assertf(not anyProvisionerInstall() and #launchedInstallCommands() == 0 and OPTIONAL_MODEL_INSTALL == nil, "still no download")
    local log = readAll(runtime.runtimeLogs .. "/bootstrap.log")
    assertf(contains(log, "DAMAGED") and contains(log, "does not download"), "logged: " .. log)
    -- not installed: nothing to verify, no nagging, no download
    installStubs("Other", nil)
    runtime = mkRuntime("repair-missing")
    damaged = OptionalModels.reverifyAfterRepair(runtime)
    assertf(#damaged == 0 and #world.boxes == 0 and not anyProvisionerInstall(), "a not-installed optional model is left alone")
    print("PASS repair-only-reverifies-and-never-downloads")
end

-- ===========================================================================
-- 6) i18n: EN / NL / DE
-- ===========================================================================
local NEW_KEYS = {
    "setup_choice_optional_models_label", "setup_choice_optional_models_sub", "setup_summary_optional_models",
    "optmodel_title", "optmodel_status_installed", "optmodel_status_not_installed", "optmodel_status_damaged",
    "optmodel_cpu_only_note", "optmodel_details_body", "optmodel_consent_title", "optmodel_consent_body",
    "optmodel_consent_reinstall_body", "optmodel_none_body", "optmodel_unavailable_body", "optmodel_busy_body",
    "optmodel_progress_title", "optmodel_progress_line", "optmodel_progress_wait", "optmodel_progress_hint",
    "optmodel_result_installed", "optmodel_result_already_installed", "optmodel_result_declined", "optmodel_result_blocked",
    "optmodel_result_network", "optmodel_result_integrity", "optmodel_result_quarantined", "optmodel_result_space",
    "optmodel_result_io", "optmodel_result_cancelled", "optmodel_result_error", "optmodel_result_footer",
    "optmodel_repair_damaged_title", "optmodel_repair_damaged_body", "optmodel_first_run_note",
}

local function testEveryNewStringResolvesInEnNlDe()
    local texts = {}
    for _, lang in ipairs({ "en", "nl", "de" }) do
        installStubs("Other", nil, lang)
        texts[lang] = {}
        for _, key in ipairs(NEW_KEYS) do
            local value = setupText(key, key)
            assertf(value ~= key, lang .. ": key " .. key .. " did not resolve")
            texts[lang][key] = value
        end
    end
    for _, key in ipairs(NEW_KEYS) do
        assertf(texts.nl[key] ~= texts.en[key] or key:find("summary") ~= nil, "nl: " .. key .. " must be translated, not copied from EN")
        assertf(texts.de[key] ~= texts.en[key] or key:find("summary") ~= nil, "de: " .. key .. " must be translated, not copied from EN")
    end
    -- the real flow speaks the selected language
    installStubs("Other", nil, "nl")
    runCard(mkRuntime("nl-flow"), { 7 })
    assertf(contains(firstConsentBox().text, "Download ongeveer 64 MB van github.com"), "NL consent: " .. firstConsentBox().text)
    installStubs("Other", nil, "de")
    runCard(mkRuntime("de-flow"), { 7 })
    assertf(contains(firstConsentBox().text, "Etwa 64 MB von github.com herunterladen"), "DE consent: " .. firstConsentBox().text)
    installStubs("OSX64", "x86_64", "de")
    runCard(mkRuntime("de-intel"), { 7 })
    assertf(contains(firstConsentBox().text, OptionalModels.text("optmodel_cpu_only_note")) and contains(firstConsentBox().text, "Nur CPU"), "DE Intel note")
    print("PASS every-new-string-resolves-in-en-nl-de-and-the-flow-speaks-them")
end

local function testNoTokenSurvivesFormatting()
    installStubs("Other", nil)
    local row = { id = "m", name = "N", credit = "C", bytes = 70000000, host = "h.example", state = "invalid", dir = "/d" }
    for _, key in ipairs({ "optmodel_details_body", "optmodel_consent_body", "optmodel_consent_reinstall_body", "optmodel_repair_damaged_body" }) do
        local text = OptionalModels.text(key, OptionalModels.rowTokens(row))
        assertf(not text:find("<%w+>"), key .. " leaves a token: " .. text)
    end
    print("PASS no-token-survives-formatting")
end

-- ===========================================================================
-- 7) JSON reader (real provisioner output)
-- ===========================================================================
local function testJsonReaderAgainstRealProvisionerOutput()
    installStubs("Other", nil)
    local events = OptionalModels.parseLines(LIST_OUT)
    assertf(#events == 2 and events[1].event == "model_info" and events[1].model == "dereverb", "list parses")
    assertf(events[1].disk_bytes == 66780123 and events[1].sources[1] == "github.com" and events[1].default_selected == false, "typed fields")
    local result = OptionalModels.lastResult(events)
    assertf(result and result.status == "ok" and result.exit_code == 0, "result line")
    local decoded = OptionalModels.decodeJson('{"s": "a\\u00f1b\\ud83d\\ude00\\n\\"q\\"", "n": -1.5e2, "t": true, "f": false, "z": null, "a": [1, [2], {"k": "v"}]}')
    assertf(decoded.s == "a\195\177b\240\159\152\128\n\"q\"" and decoded.n == -150 and decoded.t == true and decoded.f == false and decoded.z == nil
        and decoded.a[2][1] == 2 and decoded.a[3].k == "v", "escapes, numbers and nesting")
    assertf(OptionalModels.decodeJson("{broken") == nil and OptionalModels.decodeJson("") == nil, "garbage decodes to nil, never raises")
    print("PASS json-reader-handles-real-provisioner-output")
end

-- ===========================================================================
-- 8) Drum Kit flow untouched
-- ===========================================================================
local function testDrumsepModesAndCardsAreUnchanged()
    installStubs("Other", nil)
    local runtime = mkRuntime("choices")
    local ids = idsOf(buildChoices(runtime))
    local rest = {}
    for _, id in ipairs(ids) do
        if id ~= "optional-models" then rest[#rest + 1] = id end
    end
    assertf(table.concat(rest, ",") == "verify,support-bundle,open-logs,open-runtime,repair,rebuild-venv,drumsep-runtime,delete-models,delete-runtime,cancel",
        "Linux choices minus the new card are exactly the old list: " .. table.concat(rest, ","))
    -- the model flow must never reach the runtime installer
    installStubs("Other", nil)
    runCard(mkRuntime("model-flow"), { 6 })
    assertf(countContaining(world.execs, "drumsep") == 0 and countContaining(world.execs, "--mode repair") == 0, "no Drum Kit / repair launch from the model flow")
    print("PASS drumsep-cards-and-modes-unchanged-and-unreachable-from-the-model-flow")
end

-- ===========================================================================
-- 9) Card edge paths: no optional model at all; model absent from `status`
-- ===========================================================================
local RESULT_ONLY = '{"event": "result", "exit_code": 0, "mode": "list", "models": [], "status": "ok"}\n'

local function testCardWithZeroOptionalModelsSaysSoAndGoesBack()
    installStubs("Other", nil)
    world.listOut = RESULT_ONLY
    local runtime = mkRuntime("zero-models")
    runCard(runtime, {})
    assertf(#world.boxes == 1 and world.boxes[1].type == 0, "one informational box, no question")
    assertf(world.boxes[1].text == OptionalModels.text("optmodel_none_body"), "the 'none' message: " .. world.boxes[1].text)
    assertf(world.menuReopened == 1 and #launchedInstallCommands() == 0 and not anyProvisionerInstall(), "back to the menu, nothing launched")
    print("PASS card-with-zero-optional-models-says-so-and-goes-back")
end

local function testModelMissingFromStatusIsOfferedAsNotInstalled()
    installStubs("Other", nil)
    world.statusOut = '{"event": "result", "exit_code": 0, "mode": "status", "models": [], "status": "ok"}\n'
    runCard(mkRuntime("absent-from-status"), { 7 })
    local box = firstConsentBox()
    assertf(box ~= nil and contains(box.text, "Not installed"), "a listed model with no status row is shown as not installed: " .. tostring(box and box.text))
    assertf(#launchedInstallCommands() == 0, "No installs nothing")
    installStubs("Other", nil)
    world.statusOut = '{"event": "result", "exit_code": 0, "mode": "status", "models": [], "status": "ok"}\n'
    runCard(mkRuntime("absent-from-status-yes"), { 6 })
    assertf(#launchedInstallCommands() == 1, "Yes installs it through the normal road")
    print("PASS model-missing-from-status-is-offered-as-not-installed")
end

-- ===========================================================================
-- 10) First run: one consent box per optional model, default No
-- ===========================================================================
-- A second, made-up catalog entry: the flow is catalog-driven, so it must ask per model.
local function withSecondModel()
    local function dup(text, ...)
        local out = {}
        for line in text:gmatch("[^\n]+") do
            out[#out + 1] = line
            if line:find('"event": "model_info"', 1, true) or line:find('"event": "model"', 1, true) then
                local copy = line:gsub('"model": "dereverb"', '"model": "second_model"')
                copy = copy:gsub('"display_name": "[^"]*"', '"display_name": "Second Model (test)"')
                out[#out + 1] = copy
            end
        end
        return table.concat(out, "\n") .. "\n"
    end
    world.listOut = dup(world.listOut)
    world.statusOut = dup(world.statusOut)
end

-- sorted listing of everything under a directory (a decline must add only its log line)
local function treeOf(dir)
    local pipe = assert(io.popen("find '" .. dir .. "' | sort"))
    local out = pipe:read("*a")
    pipe:close()
    return out
end

local function runFirstRun(runtime, answers)
    world.answers = answers or {}
    local calls = { n = 0 }
    OptionalModels.firstRunFlow(runtime, "/fixture/audio_separator_process.py", function() calls.n = calls.n + 1 end)
    return calls
end

local function questionBoxes()
    local out = {}
    for _, box in ipairs(world.boxes) do
        if box.type == 4 then out[#out + 1] = box end
    end
    return out
end

local function testFirstRunAsksTheSamePlainYesNoBoxAsTheCard()
    installStubs("Other", nil)
    local runtime = mkRuntime("fr-same-box")
    runCard(runtime, { 7 })
    local cardBox = firstConsentBox()
    installStubs("Other", nil)
    local calls = runFirstRun(runtime, { 7 })
    local qs = questionBoxes()
    assertf(#qs == 1 and #world.boxes == 1, "exactly one box, a Yes/No question (type 4), got " .. #world.boxes)
    assertf(qs[1].title == cardBox.title and qs[1].text == cardBox.text, "same title and text as the card's consent dialog")
    assertf(contains(qs[1].text, "De-Reverb (Reverb HQ By FoxJoy)") and contains(qs[1].text, "64 MB") and contains(qs[1].text, "github.com"),
        "names model, size and source host: " .. qs[1].text)
    assertf(calls.n == 1, "Setup continues exactly once")
    print("PASS first-run-asks-the-same-plain-yes-no-box-as-the-card")
end

local function testFirstRunDefaultIsNoAndTouchesNothing()
    for _, answer in ipairs({ 7, 0, 2 }) do -- No, closed box, anything else
        installStubs("Other", nil)
        local runtime = mkRuntime("fr-decline-" .. answer)
        local before = treeOf(runtime.base)
        local calls = runFirstRun(runtime, { answer })
        local after = treeOf(runtime.base)
        local logLine = runtime.runtimeLogs .. "/optional_models.log\n"
        local at = after:find(logLine, 1, true)
        assertf(at and after:sub(1, at - 1) .. after:sub(at + #logLine) == before,
            "answer " .. answer .. ": the ONLY change on disk is the log line; before:\n" .. before .. "after:\n" .. after)
        assertf(#launchedInstallCommands() == 0 and not anyProvisionerInstall(), "answer " .. answer .. ": nothing launched")
        assertf(countContaining(world.shells, "bootstrap") == 0 and countContaining(world.shells, "Bootstrap") == 0, "answer " .. answer .. ": no bootstrap shell-out")
        assertf(OPTIONAL_MODEL_INSTALL == nil, "no install in flight")
        assertf(not fileExistsPlain(runtime.runtimeState .. "/optional_model_install.env"), "no install state written")
        assertf(not fileExistsPlain(runtime.runtimeState .. "/optional_model_install.pid"), "no pid written")
        assertf(not fileExistsPlain(runtime.runtimeState .. "/bootstrap.env"), "the runtime state is not touched")
        local log = readAll(runtime.runtimeLogs .. "/optional_models.log")
        assertf(contains(log, "declined in the first-run consent dialog") and contains(log, "nothing was downloaded"), "the decline is logged: " .. log)
        assertf(calls.n == 1, "first run continues exactly once after a No")
        assertf(world.menuReopened == 0, "the first-run flow continues; it does not open the menu")
        assertf(world.gfxInit == 0, "no progress window")
    end
    -- unanswered default of the stub is No (7) as well
    installStubs("Other", nil)
    local calls = runFirstRun(mkRuntime("fr-default"), {})
    assertf(#launchedInstallCommands() == 0 and calls.n == 1, "an unanswered box is a No")
    print("PASS first-run-default-is-no-and-the-decline-touches-nothing")
end

local function testFirstRunYesUsesTheCardsInstallRoad()
    installStubs("Other", nil)
    local runtime = mkRuntime("fr-yes")
    runCard(runtime, { 6 })
    local cardCmds = launchedInstallCommands()
    assertf(#cardCmds == 1, "fixture: the card launches once")
    installStubs("Other", nil)
    local calls = runFirstRun(runtime, { 6 })
    local cmds = launchedInstallCommands()
    assertf(#cmds == 1 and cmds[1] == cardCmds[1], "identical bootstrap command to the card's Yes:\n" .. tostring(cmds[1]) .. "\n" .. tostring(cardCmds[1]))
    assertf(contains(cmds[1], "--mode install-model --model dereverb --consent dereverb"), "explicit model + consent: " .. cmds[1])
    assertf(OPTIONAL_MODEL_INSTALL ~= nil and OPTIONAL_MODEL_INSTALL.row.id == "dereverb", "an install is in flight")
    assertf(calls.n == 0, "first run waits for the install before it continues")
    assertf(readAll(runtime.runtimeState .. "/optional_model_install.env"):find("MODE=install-model", 1, true), "own state file")
    -- finishes -> Setup continues, the menu is NOT reopened
    writeFile(runtime.runtimeState .. "/optional_model_install.env", "STATUS=ok\nOPTIONAL_MODEL_ID=dereverb\nOPTIONAL_MODEL_EXIT=0\n")
    world.boxes = {}
    OptionalModels.tick()
    assertf(#world.boxes == 1 and world.boxes[1].type == 0, "the result is shown")
    assertf(calls.n == 1 and world.menuReopened == 0, "first run continues once, without the menu")
    print("PASS first-run-yes-uses-the-cards-install-road-and-then-continues")
end

local function testFirstRunFailedInstallIsNonFatal()
    for _, code in ipairs({ 30, 31, 20, 130 }) do
        installStubs("Other", nil)
        local runtime = mkRuntime("fr-fail-" .. code)
        local calls = runFirstRun(runtime, { 6 })
        writeFile(runtime.runtimeState .. "/optional_model_install.env", "STATUS=failed\nOPTIONAL_MODEL_ID=dereverb\nOPTIONAL_MODEL_EXIT=" .. code .. "\n")
        world.boxes = {}
        OptionalModels.tick()
        assertf(#world.boxes == 1 and world.boxes[1].type == 48, "exit " .. code .. ": a warning, not a crash")
        assertf(calls.n == 1 and world.menuReopened == 0, "exit " .. code .. ": first run still continues")
    end
    -- closing the progress window only stops watching; first run continues
    installStubs("Other", nil)
    local calls = runFirstRun(mkRuntime("fr-close"), { 6 })
    gfx.getchar = function() return -1 end
    OptionalModels.tick()
    assertf(calls.n == 1 and OPTIONAL_MODEL_INSTALL == nil, "closing the progress window continues first run")
    -- a refused start (an install already runs) also continues
    installStubs("Other", nil)
    local runtime = mkRuntime("fr-busy")
    writeFile(runtime.runtimeState .. "/optional_model_install.pid", "12345\n")
    world.pidAlive = true
    calls = runFirstRun(runtime, { 6 })
    assertf(#launchedInstallCommands() == 0 and calls.n == 1, "a refused start continues first run")
    print("PASS first-run-failed-install-is-non-fatal-and-continues")
end

local function testFirstRunAsksOneBoxPerModelInCatalogOrder()
    -- No, then Yes: the second model is installed, the first is not
    installStubs("Other", nil)
    withSecondModel()
    local runtime = mkRuntime("fr-two-no-yes")
    local calls = runFirstRun(runtime, { 7, 6 })
    local qs = questionBoxes()
    assertf(#qs == 2, "one box per model, got " .. #qs)
    assertf(contains(qs[1].text, "De-Reverb (Reverb HQ By FoxJoy)") and contains(qs[2].text, "Second Model (test)"), "catalog order")
    local cmds = launchedInstallCommands()
    assertf(#cmds == 1 and contains(cmds[1], "--model second_model --consent second_model") and not contains(cmds[1], "dereverb"),
        "only the model that got a Yes is installed, with its own consent: " .. tostring(cmds[1]))
    assertf(calls.n == 0, "waits for that install")
    -- Yes, then (after the install) the next model's box, then done
    installStubs("Other", nil)
    withSecondModel()
    runtime = mkRuntime("fr-two-yes-no")
    calls = runFirstRun(runtime, { 6, 7 })
    assertf(#questionBoxes() == 1 and #launchedInstallCommands() == 1 and calls.n == 0, "the second box waits for the first install")
    writeFile(runtime.runtimeState .. "/optional_model_install.env", "STATUS=ok\nOPTIONAL_MODEL_ID=dereverb\nOPTIONAL_MODEL_EXIT=0\n")
    OptionalModels.tick()
    qs = questionBoxes()
    assertf(#qs == 2 and contains(qs[2].text, "Second Model (test)"), "after the first install, the next model is asked")
    assertf(#launchedInstallCommands() == 1 and calls.n == 1 and world.menuReopened == 0, "No leaves it alone; first run continues once")
    print("PASS first-run-asks-one-box-per-model-in-catalog-order")
end

local function testFirstRunSkipsInstalledAsksDamagedAndToleratesAMissingTool()
    installStubs("Other", nil)
    world.statusOut = STATUS_INSTALLED
    local calls = runFirstRun(mkRuntime("fr-installed"), {})
    assertf(#world.boxes == 0 and calls.n == 1 and #launchedInstallCommands() == 0, "an installed model is not asked about")
    installStubs("Other", nil)
    world.statusOut = STATUS_INVALID
    calls = runFirstRun(mkRuntime("fr-damaged"), { 7 })
    assertf(#questionBoxes() == 1 and contains(questionBoxes()[1].text, "damaged or incomplete") and calls.n == 1, "a damaged model is offered the reinstall")
    installStubs("Other", nil)
    world.listOut = "Traceback (most recent call last): boom\n"
    local runtime = mkRuntime("fr-no-tool")
    calls = runFirstRun(runtime, {})
    assertf(#world.boxes == 0 and calls.n == 1 and #launchedInstallCommands() == 0, "a missing model tool never blocks first run")
    assertf(contains(readAll(runtime.runtimeLogs .. "/optional_models.log"), "first-run offer skipped"), "and it is logged")
    installStubs("Win64", nil)
    calls = runFirstRun(mkRuntime("fr-windows"), { 6 })
    assertf(#world.boxes == 0 and #world.execs == 0 and calls.n == 1, "Windows: inert, continues")
    print("PASS first-run-skips-installed-asks-damaged-and-tolerates-a-missing-tool")
end

local function testFirstRunOfferHookAlwaysContinuesExactlyOnce()
    installStubs("Other", nil)
    local runtime = mkRuntime("fr-hook")
    local n = 0
    OptionalModels.firstRunFlow = function() error("boom") end
    OptionalModels.continueAfterSetup(runtime, "/x.py", function() n = n + 1 end)
    assertf(n == 1, "an unexpected error in the offer must not strand Setup")
    installStubs("Other", nil)
    n = 0
    world.answers = { 7 }
    OptionalModels.continueAfterSetup(runtime, "/x.py", function() n = n + 1 end)
    assertf(n == 1 and #questionBoxes() == 1, "normal path continues once")
    print("PASS first-run-offer-hook-always-continues-exactly-once")
end

testCardPresentOnLinux()
testCardPresentOnMacArm()
testCardPresentOnMacIntelAndNotGatedByDksPolicy()
testCardAbsentAndFlowInertOnWindows()
testConsentDialogNamesModelSourceSizeCreditAndFolder()
testIntelConsentCarriesTheCpuOnlySlowIndication()
testNoSlowIndicationOffIntel()
testInstalledModelShowsDetailsAndOffersNoInstall()
testDamagedModelOffersReinstallConsent()
testToolUnavailableIsReportedAndNonFatal()
testDecliningChangesNothing()
testYesLaunchesWithExplicitConsentOnLinux()
testYesOnMacosDefersTheLaunchToTheFirstTick()
testStartInstallRefusesWithoutMatchingConsent()
testSecondInstallWhileOneRunsIsRefused()
testEveryExitCodeHasItsOwnClearMessage()
testFailuresReassureAndPointAtTheLog()
testUnexpectedAndMissingExitCodesAreHandled()
testQuarantineAndSpaceMessagesUseTheResultDetails()
testProgressIsReadFromThisRunOnly()
testTheWorkerIsLaunchedThroughAShellWrapperAndNeverBlocksTheUi()
testASlowInstallIsNeverReportedAsFailedWhileBytesFlow()
testAFailureResultLineIsReportedWithItsOwnMessage()
testAQuietButLiveWorkerIsNotDeclaredLost()
testALostWorkerGetsATruthfulMessage()
testTheStartLinuxSetupFallbackUsesTheSameWrapper()
testRepairOnlyReverifiesAndNeverDownloads()
testEveryNewStringResolvesInEnNlDe()
testNoTokenSurvivesFormatting()
testJsonReaderAgainstRealProvisionerOutput()
testDrumsepModesAndCardsAreUnchanged()
testCardWithZeroOptionalModelsSaysSoAndGoesBack()
testModelMissingFromStatusIsOfferedAsNotInstalled()
testFirstRunAsksTheSamePlainYesNoBoxAsTheCard()
testFirstRunDefaultIsNoAndTouchesNothing()
testFirstRunYesUsesTheCardsInstallRoad()
testFirstRunFailedInstallIsNonFatal()
testFirstRunAsksOneBoxPerModelInCatalogOrder()
testFirstRunSkipsInstalledAsksDamagedAndToleratesAMissingTool()
testFirstRunOfferHookAlwaysContinuesExactlyOnce()

realExecute("rm -rf '" .. INSTALL_DIR .. "'")
print("ALL PASS run_optional_models_p3b_headless")
