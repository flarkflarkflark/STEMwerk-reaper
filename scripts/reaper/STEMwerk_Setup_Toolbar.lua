-- @description STEMwerk - Setup Toolbar Actions
-- @author flarkAUDIO <flarkaudio@pm.me>
-- @version 2.4.0.1
-- @changelog
--   Adds/refreshes STEMwerk scripts in the Action List and offers the STEMwerk toolbar.
--   One question in a STEMwerk window, then a component check in the background.
--   Registers the dedicated "Stemwerk: Explode Takes (In Place)" quick action.
--   Buttons for Kit Split, Direct Kit, Vocals HQ and Vocals De-Reverb; an existing STEMwerk toolbar gets them after a question.
-- @link Repository https://github.com/flarkflarkflark/STEMwerk

pcall(dofile, (debug.getinfo(1, "S").source:match("@?(.*[/\\])") or "") .. "_internal/STEMwerk_Windows_Names.lua")  -- first: paths with "ö" or "ñ"

local function msgBox(title, text, type)
    return reaper.ShowMessageBox(tostring(text), tostring(title), type or 0)
end

local function isDebugEnabled()
    if not (reaper and reaper.GetExtState) then return false end
    local a = tostring(reaper.GetExtState("STEMwerk", "debugMode") or "")
    local b = tostring(reaper.GetExtState("STEMwerk", "debug") or "")
    return a == "1" or b == "1"
end

local function debugConsole(text)
    if not (isDebugEnabled() and reaper and reaper.ShowConsoleMsg) then return end
    reaper.ShowConsoleMsg("[STEMwerk Toolbar Setup] " .. tostring(text or "") .. "\n")
end

local function getScriptDir()
    local info = debug.getinfo(1, "S")
    return (info and info.source and info.source:match("@?(.*[/\\])")) or ""
end

local function getPathSep()
    local osName = reaper and reaper.GetOS and tostring(reaper.GetOS() or "") or ""
    if osName:match("Win") then return "\\" end
    return "/"
end

local function joinPath(...)
    local sep = getPathSep()
    local parts = {...}
    for i = 1, #parts do
        local part = tostring(parts[i] or "")
        if i > 1 then
            part = part:gsub("^[/\\]+", "")
        end
        if i < #parts then
            part = part:gsub("[/\\]+$", "")
        end
        parts[i] = part
    end
    return table.concat(parts, sep)
end

local function fileExists(path)
    if not path or path == "" then return false end
    local f = io.open(path, "rb")
    if f then
        f:close()
        return true
    end
    return false
end

local function copyFile(src, dst)
    local inFile = io.open(src, "rb")
    if not inFile then return false, "unable to open source: " .. tostring(src) end
    local data = inFile:read("*all")
    inFile:close()
    local outFile = io.open(dst, "wb")
    if not outFile then return false, "unable to open destination: " .. tostring(dst) end
    outFile:write(data)
    outFile:close()
    return true
end

local function ensureDir(path)
    if reaper and reaper.RecursiveCreateDirectory then
        reaper.RecursiveCreateDirectory(path, 0)
        return true
    end
    return false
end

local function readFile(path)
    local f = io.open(path, "rb")
    if not f then return nil end
    local data = f:read("*all")
    f:close()
    return data
end

local function writeFile(path, data)
    local f = io.open(path, "wb")
    if not f then return false end
    f:write(data)
    f:close()
    return true
end

local function splitLines(text)
    local lines = {}
    local normalized = tostring(text or ""):gsub("\r\n", "\n")
    if normalized == "" then return lines end
    if normalized:sub(-1) ~= "\n" then normalized = normalized .. "\n" end
    for line in normalized:gmatch("([^\n]*)\n") do
        lines[#lines + 1] = line
    end
    return lines
end

local function joinLines(lines)
    if #lines == 0 then return "" end
    return table.concat(lines, "\n") .. "\n"
end

local function trim(s)
    return tostring(s or ""):match("^%s*(.-)%s*$")
end

local function normalizeNamedCommandId(commandId)
    local value = trim(commandId)
    if value == "" then return "" end
    if value:sub(1, 1) ~= "_" then
        value = "_" .. value
    end
    return value
end

local function pad2(n)
    n = tonumber(n) or 0
    if n < 10 then return "0" .. tostring(n) end
    return tostring(n)
end

local function makeTimestamp()
    local now = os.date("*t")
    return string.format(
        "%04d%s%s-%s%s%s",
        tonumber(now.year) or 0,
        pad2(now.month),
        pad2(now.day),
        pad2(now.hour),
        pad2(now.min),
        pad2(now.sec)
    )
end

local scriptDir = getScriptDir()
local pathSep = getPathSep()
local toolbarAssetDir = joinPath(scriptDir, "assets", "toolbar_icons")

local scriptFiles = {
    "STEMwerk.lua",
    "STEMwerk-SETUP.lua",
    "STEMwerk_Save_Support_Bundle.lua",
    "STEMwerk_Drum_Kit_Split.lua",
    "STEMwerk_Direct_Kit.lua",
    "STEMwerk_Vocals_HQ.lua",
    "STEMwerk_De-Reverb.lua",
    "STEMwerk_Explode_Takes.lua",
    "STEMwerk_Karaoke.lua",
    "STEMwerk_Vocals_Only.lua",
    "STEMwerk_Drums_Only.lua",
    "STEMwerk_Bass_Only.lua",
    "STEMwerk_All_Stems.lua",
}

-- One strip per screen scale: 100% in toolbar_icons, 150% and 200% in its subfolders.
local iconScales = {
    { size = "90x30", folder = "" },
    { size = "135x45", folder = "150" },
    { size = "180x60", folder = "200" },
}

local iconNames = {
    "main", "setup", "karaoke", "vocals_only", "drums_only", "bass_only", "all_stems",
    "kit_split", "direct_kit", "vocals_hq", "vocals_dereverb", "explode_takes",
}
local iconAliases = { all_stems = "toolbar_6stem.png" }

local toolbarEntries = {
    {script = "STEMwerk-SETUP.lua", label = "Setup", icon = "stemwerk_setup.png"},
    {script = "STEMwerk.lua", label = "STEMwerk", icon = "stemwerk_main.png"},
    {separator = true},
    {script = "STEMwerk_All_Stems.lua", label = "All Stems", icon = "stemwerk_all_stems.png"},
    {script = "STEMwerk_Vocals_Only.lua", label = "Vocals Only", icon = "stemwerk_vocals_only.png"},
    {script = "STEMwerk_Drums_Only.lua", label = "Drums Only", icon = "stemwerk_drums_only.png"},
    {script = "STEMwerk_Bass_Only.lua", label = "Bass Only", icon = "stemwerk_bass_only.png"},
    {script = "STEMwerk_Karaoke.lua", label = "Karaoke", icon = "stemwerk_karaoke.png"},
    {separator = true},
    {script = "STEMwerk_Drum_Kit_Split.lua", label = "Kit Split", icon = "stemwerk_kit_split.png", component = true},
    {script = "STEMwerk_Direct_Kit.lua", label = "Direct Kit", icon = "stemwerk_direct_kit.png", component = true},
    {script = "STEMwerk_Vocals_HQ.lua", label = "Vocals HQ", icon = "stemwerk_vocals_hq.png", component = true},
    {script = "STEMwerk_De-Reverb.lua", label = "Vocals De-Reverb", icon = "stemwerk_vocals_dereverb.png", component = true},
    {separator = true, component = true},
    {script = "STEMwerk_Explode_Takes.lua", label = "Explode Takes", icon = "stemwerk_explode_takes.png"},
}

-- An Intel Mac only runs Stem Split, so the four component buttons are left out there.
if tostring(reaper and reaper.GetOS and reaper.GetOS() or ""):match("^OSX") then
    for index = #toolbarEntries, 1, -1 do
        if toolbarEntries[index].component then table.remove(toolbarEntries, index) end
    end
end

local function registerScripts()
    local resolved = {}
    if not (reaper and reaper.AddRemoveReaScript) then
        return false, "AddRemoveReaScript API unavailable.", resolved
    end

    for index, name in ipairs(scriptFiles) do
        local path = scriptDir .. name
        local commandId = reaper.AddRemoveReaScript(true, 0, path, index == #scriptFiles)
        if not commandId or commandId <= 0 then
            return false, "Failed to register script: " .. tostring(name), resolved
        end

        local named = reaper.ReverseNamedCommandLookup and reaper.ReverseNamedCommandLookup(commandId) or ""
        named = normalizeNamedCommandId(named)
        if not named or named == "" then
            return false, "Failed to resolve named command ID for: " .. tostring(name), resolved
        end

        resolved[name] = {
            commandId = commandId,
            namedId = named,
        }
    end

    return true, nil, resolved
end

local function buildToolbarSectionLines(sectionName, actionMap)
    local lines = {sectionName}
    local itemIndex = 0
    for _, entry in ipairs(toolbarEntries) do
        if entry.separator then
            lines[#lines + 1] = "item_" .. tostring(itemIndex) .. "=-1"
        else
            local resolved = actionMap[entry.script]
            if not resolved or not resolved.namedId or resolved.namedId == "" then
                return nil, "Missing action ID for " .. tostring(entry.script)
            end
            lines[#lines + 1] = "icon_" .. tostring(itemIndex) .. "=" .. entry.icon
            lines[#lines + 1] = "item_" .. tostring(itemIndex) .. "=" .. resolved.namedId .. " STEMwerk: " .. entry.label
        end
        itemIndex = itemIndex + 1
    end
    lines[#lines + 1] = "title=STEMwerk"
    lines[#lines + 1] = ""
    return lines
end

local function parseIniSections(lines)
    local sections = {}
    local current
    for i, line in ipairs(lines) do
        if line:match("^%[.+%]$") then
            if current then
                current.last = i - 1
                sections[#sections + 1] = current
            end
            current = {
                name = line,
                first = i,
                last = #lines,
            }
        end
    end
    if current then
        current.last = #lines
        sections[#sections + 1] = current
    end
    return sections
end

local function findStemwerkToolbar(sections, lines)
    for _, section in ipairs(sections) do
        if section.name:match("^%[Floating toolbar %d+%]$") then
            for i = section.first + 1, section.last do
                if trim(lines[i]) == "title=STEMwerk" then
                    return section
                end
            end
        end
    end
    return nil
end

local function collectUsedToolbarSlots(sections)
    local used = {}
    for _, section in ipairs(sections) do
        local slot = section.name:match("^%[Floating toolbar (%d+)%]$")
        if slot then used[tonumber(slot)] = true end
    end
    return used
end

local function findFreeToolbarSlot(sections, maxSlot)
    local used = collectUsedToolbarSlots(sections)
    for slot = 1, maxSlot do
        if not used[slot] then return slot end
    end
    return nil
end

local function backupMenuFile(menuPath)
    local data = readFile(menuPath)
    if not data then
        -- A fresh REAPER profile has no reaper-menu.ini yet: nothing exists
        -- to back up, so this is not a failure -- writeStemwerkToolbar will
        -- create the file for the first time via writeFile()'s normal
        -- create-on-write behavior.
        return true, nil
    end
    local backupPath = menuPath .. ".STEMwerk-backup-" .. makeTimestamp()
    if not writeFile(backupPath, data) then
        return false, "Unable to write backup: " .. tostring(backupPath)
    end
    return true, backupPath
end

local function appendSection(lines, replacementLines)
    local out = {}
    for i = 1, #lines do
        out[#out + 1] = lines[i]
    end
    if #out > 0 and trim(out[#out]) ~= "" then
        out[#out + 1] = ""
    end
    for _, line in ipairs(replacementLines) do
        out[#out + 1] = line
    end
    return out
end

-- The component buttons that an existing STEMwerk toolbar does not have yet, as lines for its end.
local function missingButtonLines(section, lines, actionMap)
    local present, nextIndex = {}, 0
    for i = section.first + 1, section.last do
        local index, id = lines[i]:match("^item_(%d+)=(%S+)")
        if index then
            present[id] = true
            nextIndex = math.max(nextIndex, tonumber(index) + 1)
        end
    end
    local added = {}
    for _, entry in ipairs(toolbarEntries) do
        local resolved = entry.component and entry.script and actionMap[entry.script]
        if resolved and not present[resolved.namedId] then
            if #added == 0 then
                added[1] = "item_" .. tostring(nextIndex) .. "=-1"
                nextIndex = nextIndex + 1
            end
            added[#added + 1] = "icon_" .. tostring(nextIndex) .. "=" .. entry.icon
            added[#added + 1] = "item_" .. tostring(nextIndex) .. "=" .. resolved.namedId .. " STEMwerk: " .. entry.label
            nextIndex = nextIndex + 1
        end
    end
    return added
end

local function buildToolbarWritePlan(actionMap)
    local resourcePath = reaper and reaper.GetResourcePath and reaper.GetResourcePath() or ""
    if resourcePath == "" then
        return false, "REAPER resource path is unavailable."
    end

    local menuPath = joinPath(resourcePath, "reaper-menu.ini")
    -- A fresh REAPER profile has no reaper-menu.ini yet (issue #121): treat
    -- a missing file the same as an empty one rather than failing outright.
    -- splitLines("") / parseIniSections({}) / appendSection() already
    -- handle an empty ini correctly, and writeFile() creates the file on
    -- first write regardless of whether it existed before.
    local menuData = readFile(menuPath) or ""

    local lines = splitLines(menuData)
    local sections = parseIniSections(lines)
    local existing = findStemwerkToolbar(sections, lines)
    local slot = existing and tonumber(existing.name:match("^%[Floating toolbar (%d+)%]$")) or findFreeToolbarSlot(sections, 16)
    if not slot then
        return false, "No free floating toolbar slot found in range 1-16."
    end

    local sectionName = "[Floating toolbar " .. tostring(slot) .. "]"
    local sectionLines, sectionErr = buildToolbarSectionLines(sectionName, actionMap)
    if not sectionLines then
        return false, sectionErr
    end

    return true, {
        menuPath = menuPath,
        lines = lines,
        sections = sections,
        existing = existing,
        slot = slot,
        sectionName = sectionName,
        sectionLines = sectionLines,
        missingButtons = existing and missingButtonLines(existing, lines, actionMap) or {},
    }
end

-- Adds the missing buttons at the end of the user's own STEMwerk toolbar; nothing else changes.
local function writeMissingButtons(plan)
    local backupOk, backupInfo = backupMenuFile(plan.menuPath)
    if not backupOk then return false, backupInfo end
    local last = plan.existing.first
    for i = plan.existing.first + 1, plan.existing.last do
        if trim(plan.lines[i]) ~= "" then last = i end
    end
    local out = {}
    for i, line in ipairs(plan.lines) do
        out[#out + 1] = line
        if i == last then
            for _, added in ipairs(plan.missingButtons) do out[#out + 1] = added end
        end
    end
    if not writeFile(plan.menuPath, joinLines(out)) then
        return false, "failed to write " .. tostring(plan.menuPath)
    end
    return true, "backup: " .. tostring(backupInfo)
end

-- Adds the toolbar in a free slot; never over an existing STEMwerk toolbar.
local function writeStemwerkToolbar(plan)
    if plan.existing then return false, "a STEMwerk toolbar already exists" end

    local backupOk, backupInfo = backupMenuFile(plan.menuPath)
    if not backupOk then
        return false, backupInfo
    end

    if not writeFile(plan.menuPath, joinLines(appendSection(plan.lines, plan.sectionLines))) then
        return false, "failed to write " .. tostring(plan.menuPath)
    end

    return true, backupInfo and ("backup: " .. backupInfo) or "no reaper-menu.ini existed yet"
end

-- REAPER's "Toolbar: Open/close toolbar N" actions for the floating toolbars.
local function toolbarCommand(slot)
    if slot <= 8 then return 41678 + slot end
    return 41927 + slot
end

local function installToolbarIcons()
    local resourcePath = reaper and reaper.GetResourcePath and reaper.GetResourcePath() or ""
    if resourcePath == "" then
        return false, "REAPER resource path is unavailable."
    end

    local toolbarRoot = joinPath(resourcePath, "Data", "toolbar_icons")
    local installed, missing = {}, {}
    for _, scale in ipairs(iconScales) do
        local target = scale.folder == "" and toolbarRoot or joinPath(toolbarRoot, scale.folder)
        ensureDir(target)
        for _, name in ipairs(iconNames) do
            local source = joinPath(toolbarAssetDir, "strips_" .. scale.size, "stemwerk_" .. name .. "_" .. scale.size .. ".png")
            if not fileExists(source) then
                missing[#missing + 1] = source
            else
                for _, fileName in ipairs({ "stemwerk_" .. name .. ".png", iconAliases[name] }) do
                    local ok, err = copyFile(source, joinPath(target, fileName))
                    if not ok then return false, err end
                    installed[#installed + 1] = fileName
                end
            end
        end
    end

    if #missing > 0 then
        return false, "Missing toolbar icon strip(s):\n" .. table.concat(missing, "\n")
    end
    return true, toolbarRoot, installed
end

-- The actions are always registered first.
local scriptsOk, scriptsErr, actionMap = registerScripts()
if not scriptsOk then
    msgBox(
        "STEMwerk Toolbar Setup",
        "Setup failed: " .. tostring(scriptsErr) ..
        "\n\nOpen Actions -> ReaScript and reload the STEMwerk scripts, then run this setup again.",
        0
    )
    return
end

local plan
local iconsOk, iconsInfo = installToolbarIcons()
if iconsOk then
    debugConsole("toolbar icons installed to " .. tostring(iconsInfo))
    local planOk, planInfo = buildToolbarWritePlan(actionMap)
    if planOk then
        plan = planInfo
        debugConsole("toolbar slot " .. tostring(plan.slot) .. " in " .. plan.menuPath ..
            (plan.existing and " (already there)" or ""))
    else
        debugConsole("no toolbar: " .. tostring(planInfo))
    end
else
    debugConsole("toolbar icons not installed: " .. tostring(iconsInfo))
end

local internalDir = scriptDir .. "_internal" .. pathSep
local notice = dofile(internalDir .. "STEMwerk_Notice.lua")
local tr = notice.load(internalDir)
local quickCheck = dofile(internalDir .. "STEMwerk_Quick_Check.lua")

local hasToolbar = plan ~= nil and plan.existing ~= nil
local BUTTONS_ASKED = "toolbar_new_buttons_asked"
local state = (plan and not plan.existing) and "question" or "checking"
if hasToolbar and #plan.missingButtons > 0 and reaper.GetExtState("STEMwerk", BUTTONS_ASKED) ~= "1" then
    state = "buttons"
end
local restartNeeded, buttonsAdded, addFailed, job = false, false, false, nil

-- Asked once: who says no, or removes a button later, is not asked again.
local function answerButtons(add)
    if reaper.SetExtState then reaper.SetExtState("STEMwerk", BUTTONS_ASKED, "1", true) end
    if not add then return end
    local ok, info = writeMissingButtons(plan)
    debugConsole("toolbar buttons: " .. tostring(info))
    addFailed, buttonsAdded = not ok, ok
end

local function addToolbar()
    local ok, info = writeStemwerkToolbar(plan)
    debugConsole("toolbar: " .. tostring(info))
    if not ok then
        addFailed = true
        return
    end
    hasToolbar = true
    -- REAPER reads a toolbar it has not shown yet when it opens it. A slot that is
    -- already open keeps what it had until REAPER starts again.
    local command = toolbarCommand(plan.slot)
    if reaper.GetToggleCommandState and reaper.Main_OnCommand and reaper.GetToggleCommandState(command) ~= 1 then
        reaper.Main_OnCommand(command, 0)
    else
        restartNeeded = true
    end
end

local function actionName()
    local command = actionMap["STEMwerk.lua"].commandId
    local name = reaper.kbd_getTextFromCmd and reaper.SectionFromUniqueID
        and reaper.kbd_getTextFromCmd(command, reaper.SectionFromUniqueID(0))
    return (name and name ~= "") and name or "Script: STEMwerk.lua"
end

local function hintLines()
    local lines = {}
    if addFailed then lines[#lines + 1] = tr("notice_toolbar_failed") end
    if restartNeeded then lines[#lines + 1] = tr("notice_toolbar_restart") end
    if buttonsAdded then lines[#lines + 1] = tr("notice_buttons_restart") end
    lines[#lines + 1] = hasToolbar and tr("notice_ready_icon")
        or string.format(tr("notice_ready_action"), actionName())
    return lines
end

local function openComponents()
    if reaper.Main_OnCommand then reaper.Main_OnCommand(actionMap["STEMwerk-SETUP.lua"].commandId, 0) end
end

local function content()
    if state == "question" then
        return { title = tr("notice_toolbar_question"), lines = {}, buttons = {
            { id = "add", label = tr("notice_toolbar_add"), primary = true },
            { id = "later", label = tr("notice_not_now") } } }
    end
    if state == "buttons" then
        return { title = tr("notice_buttons_question"), lines = { tr("notice_buttons_explain") }, buttons = {
            { id = "add", label = tr("notice_buttons_add"), primary = true },
            { id = "later", label = tr("notice_not_now") } } }
    end
    if state == "checking" then
        -- The window already carries the name; no second headline here.
        return { title = "", lines = { tr("notice_checking") }, buttons = {}, busy = true }
    end
    -- "unchecked": no background check on this system, so nothing is claimed about it.
    return { title = state == "ready" and tr("notice_ready_title") or "", lines = hintLines(), buttons = {
        { id = "close", label = tr("notice_close"), primary = true },
        { id = "components", label = tr("notice_show_components") } } }
end

-- Linux and macOS: only whether Setup ever installed something. Setup itself checks the rest.
local function runtimeInstalled(osName)
    local home = os.getenv("HOME") or ""
    local xdg = os.getenv("XDG_DATA_HOME") or ""
    local base = tostring(reaper.GetExtState("STEMwerk", "runtimeBase") or "")
    if base:sub(1, 1) ~= "/" then
        local mac = osName:match("OSX") or osName:match("macOS")  -- REAPER calls Linux "Other"
        base = mac and (home .. "/Library/Application Support/STEMwerk")
            or ((xdg ~= "" and xdg or (home .. "/.local/share")) .. "/STEMwerk")
    end
    return fileExists(base .. "/.venv/bin/python")
end

local function startCheck(window)
    state = "checking"
    local osName = tostring(reaper.GetOS and reaper.GetOS() or "")
    if not osName:match("^Win") then
        if runtimeInstalled(osName) then
            state = "unchecked"
        else
            window.close()
            openComponents()
        end
        return
    end
    job = quickCheck.start(internalDir)
    if not job then
        debugConsole("component check: nothing installed to check")
        window.close()
        openComponents()
    end
end

local started = false
local function tick(window)
    if state ~= "checking" then return end
    if not started then
        started = true
        startCheck(window)
        return
    end
    if not job then return end
    local result = quickCheck.poll(job)
    if not result then return end
    job = nil
    if quickCheck.allReady(result, dofile(internalDir .. "STEMwerk_Setup_Model.lua")) then
        state = "ready"
    else
        debugConsole("component check: " .. tostring(result.reason or "a component is not ready"))
        window.close()
        openComponents()
    end
end

local function choose(id, window)
    if state == "question" then
        if id == nil then return end
        if id == "add" then addToolbar() end
        state = "checking"
        return
    end
    if state == "buttons" then
        if id == nil then return end
        answerButtons(id == "add")
        state = "checking"
        return
    end
    if job then
        quickCheck.stop(job)
        job = nil
    end
    window.close()
    if id == "components" then openComponents() end
end

if not notice.open({ content = content, choose = choose, tick = tick }) then
    -- No window can be drawn: the question and the result as plain REAPER boxes.
    if state == "question" and notice.plain(content()) == "add" then addToolbar() end
    if state == "buttons" then answerButtons(notice.plain(content()) == "add") end
    if hasToolbar or addFailed then
        notice.plain({ title = "", lines = hintLines(), buttons = { { id = "close" } } })
    end
end
