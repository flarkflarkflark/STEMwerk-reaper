-- Exercise the real Setup view, shared STEMwerk UI modules, async probe lifecycle,
-- Auto/CPU/ROCm runtime selection, RX 9070 labelling, and localized theme names.
local root, lang, theme, dark, output, scenario = table.unpack(arg)
local toggleScenario = scenario == "cuda_drum_toggle"
local cudaScenario = scenario == "apply_cuda" or scenario == "apply_cuda_partial" or toggleScenario
local partialScenario = scenario == "apply_partial" or scenario == "apply_cuda_partial"
local provFailScenario = scenario == "apply_provisioning_failed"
local replanScenario = scenario == "apply_replan"
local firstPlanId, revisedPlanId = string.rep("a", 64), string.rep("b", 64)
local retryPlanAttempts = 0
local internal = root .. "/scripts/reaper/_internal/"
local strings = dofile(root .. "/i18n/languages.lua")

SETTINGS = {
    language = lang or "en",
    themePreset = theme or "classic",
    darkMode = (dark or "dark") == "dark",
    visualFX = true,
    tooltips = true,
}
LANG = strings[SETTINGS.language] or strings.en
reaper = {
    GetExtState = function() return "" end,
    SetExtState = function() end,
}

function T(key)
    local active = strings[SETTINGS.language] or strings.en
    if active and active[key] then return active[key] end
    if strings.en and strings.en[key] then return strings.en[key] end
    return (tostring(key):gsub("_", " "))
end

function saveSettings() end

function setLanguage(code)
    SETTINGS.language = code
    LANG = strings[code] or strings.en
    return true
end

dofile(internal .. "STEMwerk_UI.lua")
updateTheme()

local frame, nextFrame = 0, nil
local labels, draws = {}, {}
local red, green, blue, alpha, font, fontBold = 0, 0, 0, 1, 12, false

local function rgbaAttr()
    local hex = string.format("#%02x%02x%02x",
        math.max(0, math.min(255, math.floor((red or 0) * 255 + 0.5))),
        math.max(0, math.min(255, math.floor((green or 0) * 255 + 0.5))),
        math.max(0, math.min(255, math.floor((blue or 0) * 255 + 0.5))))
    local a = math.max(0, math.min(1, tonumber(alpha) or 1))
    if a < 0.995 then
        return string.format('fill="%s" fill-opacity="%.3f"', hex, a), string.format('stroke="%s" stroke-opacity="%.3f"', hex, a)
    end
    return string.format('fill="%s"', hex), string.format('stroke="%s"', hex)
end

local function escapeXml(s)
    return (tostring(s):gsub("&", "&amp;"):gsub("<", "&lt;"):gsub(">", "&gt;"):gsub('"', "&quot;"))
end

gfx = {
    w = 880, h = 640, x = 0, y = 0, texth = 14,
    mouse_x = -10, mouse_y = -10, mouse_wheel = 0, mouse_cap = 0,
    init = function(_, w, h) gfx.w, gfx.h = w, h end,
    getchar = function() return 0 end,
    set = function(r, g, b, a)
        red, green, blue, alpha = r or 0, g or 0, b or 0, a or 1
    end,
    setfont = function(_, _, n, flags)
        font = math.max(8, math.floor((n or 12) + 0.5))
        fontBold = (tonumber(flags) or 0) ~= 0
        gfx.texth = math.floor(font * 1.18 + 0.5)
    end,
    measurestr = function(s)
        local textLen = utf8 and utf8.len and utf8.len(tostring(s)) or #tostring(s)
        local factor = fontBold and 0.62 or 0.58
        return math.floor((textLen or #tostring(s)) * font * factor + 0.5)
    end,
    rect = function(x, y, w, h, filled)
        local fillAttr, strokeAttr = rgbaAttr()
        if filled == 0 then
            draws[#draws + 1] = string.format(
                '<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="none" %s stroke-width="1"/>',
                x, y, w, h, strokeAttr)
        else
            draws[#draws + 1] = string.format(
                '<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" %s/>',
                x, y, w, h, fillAttr)
        end
    end,
    line = function(x1, y1, x2, y2)
        local _, strokeAttr = rgbaAttr()
        draws[#draws + 1] = string.format(
            '<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" %s stroke-width="1.2"/>',
            x1, y1, x2, y2, strokeAttr)
    end,
    circle = function(cx, cy, r, filled)
        local fillAttr, strokeAttr = rgbaAttr()
        if filled == 0 then
            draws[#draws + 1] = string.format(
                '<circle cx="%.1f" cy="%.1f" r="%.1f" fill="none" %s stroke-width="1"/>',
                cx, cy, r, strokeAttr)
        else
            draws[#draws + 1] = string.format(
                '<circle cx="%.1f" cy="%.1f" r="%.1f" %s/>',
                cx, cy, r, fillAttr)
        end
    end,
    drawstr = function(s)
        local str = tostring(s)
        labels[#labels + 1] = { text = str, x = gfx.x, y = gfx.y, size = font }
        local fillAttr = rgbaAttr()
        local weightAttr = fontBold and ' font-weight="bold"' or ''
        draws[#draws + 1] = string.format(
            '<text x="%.1f" y="%.1f" font-family="DejaVu Sans, Arial, sans-serif" font-size="%d"%s %s>%s</text>',
            gfx.x, gfx.y + math.floor(font * 0.88), font, weightAttr, fillAttr, escapeXml(str))
    end,
    update = function() frame = frame + 1 end,
    quit = function() end,
}

local function text(key)
    local active = strings[SETTINGS.language] or strings.en
    local val = assert(active[key] or strings.en[key], "missing translation key: " .. tostring(key))
    return val
end

local function color(key, fallback)
    return (ACTIVE_THEME and ACTIVE_THEME.colors and ACTIVE_THEME.colors[key]) or fallback
end

local ids = {"normal_stems", "drum_separation", "vocals_hq", "vocal_dereverb"}
local registry = { components = {} }
for _, id in ipairs(ids) do
    registry.components[#registry.components + 1] = { id = id, required = (id == "normal_stems") }
end

local hardware = {
    {
        pci = "0000:03:00.0",
        device = "0x7550",
        pci_id = "1002:7550",
        subsystem = "1043:0618",
        family = "Navi 48",
        arch = "gfx1201",
        marketing_name = "AMD Radeon RX 9070",
        label = "RX 9070",
        rocm_qualified = true,
        gfx_override = false,
    },
    {
        pci = "0000:69:00.0",
        device = "0x15bf",
        pci_id = "1002:15bf",
        subsystem = "1002:15bf",
        family = "Phoenix",
        arch = "gfx1103",
        marketing_name = "AMD Radeon 780M Graphics",
        label = "Radeon 780M",
        rocm_qualified = false,
        gfx_override = false,
    },
}
if cudaScenario then
    hardware = {{name="NVIDIA GeForce RTX 3060 Laptop GPU",label="RTX 3060 Laptop",backend="cuda"}}
elseif scenario == "cpu_only" then
    hardware = { hardware[2] }
elseif scenario == "other_navi48" then
    hardware = {
        {
            pci = "0000:03:00.0",
            device = "0x7550",
            pci_id = "1002:7550",
            family = "Navi 48",
        },
    }
end

local estimates = {
    normal_stems = { download_bytes = 475703513, local_bytes = 0, model_bytes = 475703513 },
    drum_separation = { download_bytes = 437655116, local_bytes = 0, model_bytes = 437655116 },
    vocals_hq = { download_bytes = 639333486, local_bytes = 0, model_bytes = 639333486 },
    vocal_dereverb = { download_bytes = 706113609, local_bytes = 0, model_bytes = 706113609 },
}

local dispatched = {}
local pollQueue = {}
local applyScenario = scenario and scenario:match('^apply_')
local applyFinished, observed = false, nil
local function makeView(selectedCsv, backendArg)
    local selList = {}
    for item in tostring(selectedCsv or "normal_stems"):gmatch("[^,]+") do
        selList[#selList + 1] = item
    end
    local dl, loc = 475703513, 0
    local hasDrum, hasHq, hasDr = false, false, false
    for _, cid in ipairs(selList) do
        if cid == "drum_separation" then hasDrum = true end
        if cid == "vocals_hq" then hasHq = true end
        if cid == "vocal_dereverb" then hasDr = true end
    end
    if hasDrum then dl = dl + 437655116 end
    local assets = {}
    if hasHq or hasDr then
        dl = dl + (hasDr and 706113609 or 639333486)
        assets["model_bs_roformer_ep_317_sdr_12.9755.ckpt"] = { state = "missing", source = "download",
            url = "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/model.ckpt" }
    end
    local rocmSupported = (scenario ~= "cpu_only" and scenario ~= "other_navi48")
    local supported = rocmSupported and {"auto", "cpu", "rocm"} or {"auto", "cpu"}
    local rec = rocmSupported and "rocm" or "cpu"
    if cudaScenario then supported, rec = {"auto", "cpu", "cuda"}, "cuda" end
    local mode = backendArg or "auto"
    local eff = (mode == "auto") and rec or mode
    local ready = {}
    for _, cid in ipairs(ids) do
        if scenario == "installed_ready" and (cid == "normal_stems" or cid == "vocals_hq") then
            ready[cid] = { cpu = "ready", rocm = "ready", models_ready = true }
        else
            ready[cid] = {
                cpu = "not_installed",
                rocm = rocmSupported and "not_installed" or "unsupported",
                models_ready = false,
            }
        end
    end
    if cudaScenario then
        for id, row in pairs(ready) do
            row.cuda = id == "drum_separation" and "unsupported" or "not_installed"
            row.backend_map = {cuda = id == "drum_separation" and "cpu" or "cuda"}
        end
    end
    return {
        ok = true,
        plan_id = firstPlanId,
        state = {
            selected = scenario == "installed_ready" and {"normal_stems", "vocals_hq"} or {"normal_stems"},
            ambiguous = {},
        },
        readiness = ready,
        hardware = hardware,
        supported_backends = supported,
        recommended_backend = rec,
        preferred_backend = "auto",
        backend_mode = mode,
        effective_backend = eff,
        runtime_present = (scenario == "installed_ready"),
        estimates = estimates,
        plan = {
            download_bytes = scenario == "installed_ready" and 0 or dl,
            local_bytes = scenario == "installed_ready" and 0 or loc,
            model_bytes = scenario == "installed_ready" and 0 or (dl + loc),
            free_model_bytes = 99435646976,
            assets = assets,
        },
        paths = {
            runtime_base = "/home/flark/.local/share/STEMwerk",
            model_cache = "/home/flark/.local/share/STEMwerk/models",
            log_file = "/home/flark/.local/share/STEMwerk/logs/components.log",
        },
    }
end

local function refreshedView(selection, backend)
    local snapshot = makeView(selection, backend)
    if not applyFinished or scenario == "apply_contradiction" then return snapshot end
    if replanScenario then
        snapshot.plan_id = revisedPlanId
        snapshot.runtime_present = true
        snapshot.operations = {runtime = {normal_stems = {action = "repair", backend = snapshot.effective_backend}}}
        snapshot.storage_estimate = {runtime_needed = true}
        return snapshot
    end
    local eff = snapshot.effective_backend
    snapshot.state = {selected = {}, ambiguous = {}, backend = eff, backend_mode = backend,
                      component_verification = {}}
    snapshot.plan.components = {}
    snapshot.runtime_present = true
    snapshot.plan.download_bytes, snapshot.plan.local_bytes, snapshot.plan.model_bytes = 0, 0, 0
    snapshot.storage_estimate = {runtime_needed = false}
    snapshot.removable_count = 0
    for id in selection:gmatch("[^,]+") do
        local failed = partialScenario and id == "drum_separation"
        snapshot.state.selected[#snapshot.state.selected + 1] = id
        snapshot.plan.components[#snapshot.plan.components + 1] = id
        snapshot.state.component_verification[id] = {status = "ok", backend = eff}
        snapshot.readiness[id] = { [eff] = "ready", models_ready = true }
        if cudaScenario then
            local target = id == "drum_separation" and "cpu" or "cuda"
            snapshot.state.component_verification[id].backend = target
            snapshot.readiness[id] = {cpu="ready",cuda=id == "drum_separation" and "unsupported" or "ready",backend_map={cuda=target},models_ready=true}
        end
        if failed then
            -- Deliberately stale DrumSep badge even after a worker-reported failure.
            snapshot.plan.download_bytes = estimates[id].download_bytes
            snapshot.plan.model_bytes = estimates[id].model_bytes
        end
    end
    if scenario == "apply_stale" then snapshot.plan.download_bytes = 475703513 end
    return snapshot
end

local function allText()
    local out = {}
    for _, item in ipairs(labels) do out[#out + 1] = item.text end
    return table.concat(out, "\n")
end

local function findLabelPos(needle, minX)
    for i = #labels, 1, -1 do
        local item = labels[i]
        if (not minX or item.x >= minX) and item.text == needle then
            return item.x + 8, item.y + 4
        end
    end
    for i = #labels, 1, -1 do
        local item = labels[i]
        if (not minX or item.x >= minX) and item.text:find(needle, 1, true) then
            return item.x + 8, item.y + 4
        end
    end
    error("label not found in rendered frame: " .. tostring(needle) .. "\n--- LABELS ---\n" .. allText())
end

local function stepFrame()
    labels, draws = {}, {}
    nextFrame()
end

local function clickAt(x, y)
    gfx.mouse_x, gfx.mouse_y, gfx.mouse_cap = x, y, 1
    stepFrame()
    gfx.mouse_cap = 0
    stepFrame()
end

local function clickLabel(needle, minX)
    local x, y = findLabelPos(needle, minX)
    clickAt(x, y)
end

local componentModule = dofile(internal .. "STEMwerk_Setup_Components.lua")
local platformFresh = scenario == "platform_fresh"
local platformStarts, bundles = 0, 0
labels, draws = {}, {}
componentModule.open({
    registry = registry,
    internalDir = internal,
    allowed = function() return true end,
    canApply = not platformFresh,
    platformNote = platformFresh and "components_mac_first_install" or nil,
    platformNeedsInstall = function() return platformFresh end,
    legacy = function() platformStarts = platformStarts + 1 end,
    supportBundle = platformFresh and function() bundles = bundles + 1 end or nil,
    text = text,
    reason = function(code) return text("components_" .. code) end,
    size = function(n) return n end,
    color = color,
    defer = function(fn) nextFrame = fn end,
    setLanguageFn = setLanguage,
    saveSettings = saveSettings,
    updateTheme = updateTheme,
    language = function() return SETTINGS.language end,
    cycleLanguage = function()
        setLanguage(({en = "nl", nl = "de", de = "en"})[SETTINGS.language] or "en")
    end,
    theme = getThemePresetLabel,
    cycleTheme = function()
        local presets = {"reaper_native", table.unpack(THEME_PRESET_ORDER)}
        local cur = normalizeThemePreset(SETTINGS.themePreset)
        local idx = 1
        for i, id in ipairs(presets) do if id == cur then idx = i; break end end
        SETTINGS.themePreset = presets[(idx % #presets) + 1]
        updateTheme()
    end,
    toggleAppearance = function()
        SETTINGS.darkMode = not SETTINGS.darkMode
        updateTheme()
    end,
    appearance = function() return text(SETTINGS.darkMode and "components_dark" or "components_light") end,
    confirm = function() return true end,
    chooseSource = function() return "/tmp/mock-plus-models" end,
    onFrame = function(frame) observed = frame end,
    launch = function(action, selection, backend, source, verifyOnly, planId, drumRuntime)
        dispatched[#dispatched + 1] = { action = action, selection = selection, backend = backend, planId = planId,
            drumRuntime = drumRuntime }
        if action == "inspect" then
            -- Simulate multi-tick asynchronous probe (hardware -> runtime -> models -> done)
            pollQueue = {
                { nil, { stage = "hardware_detect" }, false },
                { nil, { stage = "runtime_check" }, false },
                { nil, { stage = "model_check" }, false },
                { makeView(selection, backend), nil, true },
            }
        elseif applyScenario and action == "apply" then
            applyFinished = true
            local workerOk = not (partialScenario or provFailScenario or replanScenario)
            local workerErrs = partialScenario and {drum_separation = "verification_failed"}
                or (provFailScenario and {normal_stems = "runtime_provision_failed"} or {})
            pollQueue = {
                { {ok = workerOk, errors = workerErrs, reason = provFailScenario and "runtime_provision_failed"
                    or (replanScenario and "replan_required" or nil)}, nil, true },
            }
        elseif applyScenario and action == "plan" then
            local result
            if scenario == "apply_refresh_failed" and applyFinished then
                result = {ok = false, reason = "helper_failed"}
            elseif scenario == "apply_refresh_timeout" and applyFinished then
                retryPlanAttempts = retryPlanAttempts + 1
                result = (retryPlanAttempts <= 2) and {ok = false, reason = "probe_timeout"}
                    or refreshedView(selection, backend)
            else
                result = refreshedView(selection, backend)
            end
            pollQueue = {{nil, {stage = "model_check"}, false}, {result, nil, true}}
        elseif toggleScenario and drumRuntime and action == "plan" then
            local snapshot = makeView(selection, backend)
            snapshot.state.selected = {"normal_stems", "drum_separation"}
            snapshot.readiness.drum_separation = {
                cuda = "backend_unverified", cpu = "runtime_unverified",
                backend_map = {cuda = drumRuntime}, models_ready = true,
            }
            snapshot.verify_only = drumRuntime == "cpu"
            snapshot.operations = {runtime = {}}
            if drumRuntime == "cuda" then
                snapshot.operations.runtime.drum_separation = {action = "repair", backend = "cuda"}
            end
            pollQueue = {{ snapshot, nil, true }}
        elseif scenario == "check_first" and action == "plan" then
            local snapshot = makeView(selection, backend)
            snapshot.state.selected, snapshot.runtime_present = {"normal_stems"}, true
            snapshot.plan.download_bytes, snapshot.plan.local_bytes, snapshot.plan.model_bytes = 0, 0, 0
            snapshot.readiness.normal_stems = {cpu = "ready", rocm = "ready", models_ready = true}
            snapshot.readiness.drum_separation = {cpu = "runtime_unverified", rocm = "backend_unverified", models_ready = true}
            snapshot.operations = {runtime = {drum_separation = {action = "repair", backend = "cpu"}}}
            snapshot.check_first = {"drum_separation"}
            snapshot.storage_estimate = {runtime_needed = true, runtime_download_unknown = true, model_storage_delta_bytes = 0,
                cached_wheel_bytes = 0, peak_temp_bytes = 0, free_bytes = 99435646976}
            pollQueue = {{ snapshot, nil, true }}
        elseif scenario == "timeout" and action == "plan" then
            pollQueue = {
                { { ok = false, reason = "probe_timeout" }, nil, true },
            }
        else
            pollQueue = {
                { makeView(selection, backend), nil, true },
            }
        end
        return { action = action }
    end,
    poll = function()
        local item = table.remove(pollQueue, 1)
        if item then return item[1], item[2], item[3] end
        return makeView("normal_stems", "auto"), nil, true
    end,
})

if scenario == "check_first" then
    gfx.w, gfx.h = 1400, 1100 -- the whole plan in view
    for _ = 1, 8 do stepFrame() end
    clickLabel(text("components_drum_separation"))
    for _ = 1, 4 do stepFrame() end
    local function firstWord(key) return text(key):match("^%S+ %S+") end
    local shown = allText()
    assert(shown:find(text("components_act_verify"), 1, true))
    assert(shown:find(firstWord("components_act_check_first"), 1, true))
    assert(shown:find(firstWord("components_plan_if_repair"), 1, true))
    assert(shown:find(text("components_verify_action"), 1, true))
    assert(not shown:find(text("components_act_runtime_repair"), 1, true), "a check is not announced as a repair")
    assert(not shown:find(text("components_plan_unknown"), 1, true), "no unknown download is announced")
    clickLabel(text("components_verify_action"), 700)
    shown = allText()
    assert(shown:find(firstWord("components_confirm_title_repair"), 1, true), shown)
    assert(shown:find(firstWord("components_confirm_consequence"), 1, true), "a possible repair is still consented to")
    clickLabel(text("components_confirm_go"))
    assert(dispatched[#dispatched - 1].action == "apply")
    return
end

if platformFresh then
    assert(#dispatched == 0 and platformStarts == 0)
    local function firstWords(key) return text(key):match("^%S+ %S+ %S+") end
    assert(allText():find(text("components_st_not_installed"), 1, true), "nothing is installed yet")
    assert(not allText():find(text("components_st_unknown"), 1, true))
    assert(allText():find(firstWords("components_mac_first_install"), 1, true))
    assert(not allText():find("Windows", 1, true), "a Mac shows no note about Windows")
    clickLabel(text("components_details"))
    assert(allText():find(firstWords("components_mac_first_install"), 1, true))
    assert(not allText():find(text("components_status_checking"), 1, true), "nothing is being checked")
    clickLabel(text("save_support_bundle"))
    assert(bundles == 1 and platformStarts == 0)
    clickLabel(text("components_install_action"))
    assert(allText():find(text("components_confirm_title_install"), 1, true))
    clickLabel(text("components_confirm_cancel"))
    assert(platformStarts == 0 and #dispatched == 0)
    clickLabel(text("components_install_action"))
    clickLabel(text("components_confirm_go"))
    assert(platformStarts == 1 and #dispatched == 0)
    return
end

-- Frame 1: hardware_detect stage active, never generic "Working..."
assert(allText():find(text("components_stage_hardware_detect"), 1, true), "expected hardware_detect stage")
assert(not allText():find(text("components_progress"), 1, true), "must not show generic Working...")

-- Frame 2: runtime_check stage
stepFrame()
assert(allText():find(text("components_stage_runtime_check"), 1, true), "expected runtime_check stage")

-- Frame 3: model_check stage
stepFrame()
assert(allText():find(text("components_stage_model_check"), 1, true), "expected model_check stage")

-- Frame 4: inspect completed -> truthful idle state, no Working..., no Awaiting check!
stepFrame()
local settled = allText()
assert(not settled:find(text("components_progress"), 1, true), "stale Working... must be cleared")
assert(not settled:find(text("components_unchecked"), 1, true), "must not display Awaiting check after inspect")
assert(not settled:find("[x]", 1, true) and not settled:find("[ ]", 1, true), "must not use textual [x]/[ ] markers")
assert(not settled:find("theme reaper native", 1, true), "must not expose raw theme key")
assert(not settled:find("\nNavi 48", 1, true) and not settled:find("^Navi 48", 1, true), "GPU badge must not say Navi 48")

for _, id in ipairs(ids) do
    local expected = text("components_" .. id)
    assert(settled:find(expected, 1, true), "missing component row: " .. expected)
end

if applyScenario then
    if partialScenario or cudaScenario then
        clickLabel(text("components_drum_separation"))
        stepFrame()
    end
    clickLabel(text("components_install_action"))
    clickLabel(text("components_confirm_go"))
    assert(observed.job == "plan", "worker result must launch reconciliation")
    assert(observed.statusText:find(text(replanScenario and "components_replan_required"
        or ((partialScenario or provFailScenario) and "components_apply_failed" or "components_reconcile_pending")),
        1, true), "worker completion needs a distinct status during refresh")
    stepFrame()
    assert(observed.job == "plan")
    stepFrame()
    if replanScenario then
        assert(observed.job == nil and observed.viewMode == "plan" and not observed.confirm)
        assert(observed.statusKind == "warning" and observed.statusText == text("components_replan_required"))
        assert(observed.actions[1].id == "normal_stems" and observed.actions[1].action == "repair"
            and observed.actions[1].runtime, "the revised plan must show runtime repair")
        local function applyCalls()
            local calls = {}
            for _, item in ipairs(dispatched) do
                if item.action == "apply" then calls[#calls + 1] = item end
            end
            return calls
        end
        assert(#applyCalls() == 1 and applyCalls()[1].planId == firstPlanId)
        clickLabel(text("components_repair_action"))
        assert(observed.confirm and #applyCalls() == 1)
        assert(allText():find(text("components_act_runtime_repair"), 1, true), "confirmation must name runtime repair")
        clickLabel(text("components_confirm_go"))
        assert(#applyCalls() == 2 and applyCalls()[2].planId == revisedPlanId)
    elseif scenario == "apply_success" or (cudaScenario and not partialScenario) then
        assert(observed.statusKind == "ready" and observed.statusText == text("components_applied"))
        if cudaScenario then
            local actions = {}
            for _, item in ipairs(observed.actions) do actions[item.id] = item end
            assert(actions.normal_stems.class == "ready" and actions.drum_separation.class == "ready")
            assert(allText():find("NVIDIA CUDA",1,true), "CUDA radio must not be labelled CPU")
        else
            assert(allText():find(text("components_st_ready"), 1, true))
        end
        assert(allText():find("0.0 MiB", 1, true))
    else
        assert(observed.statusKind ~= "ready" and observed.statusText ~= text("components_applied"))
        if partialScenario then
            assert(observed.statusText:find(text("components_reconcile_partial"), 1, true))
            local actions = {}
            for _, item in ipairs(observed.actions) do actions[item.id] = item end
            assert(actions.drum_separation.class == "verification_failed" and actions.drum_separation.action == "repair")
            assert(actions.normal_stems.class == "ready" and actions.normal_stems.action == "keep")
        elseif provFailScenario then
            assert(observed.statusKind == "error")
            assert(observed.statusText:find(text("components_apply_failed"), 1, true))
            assert(not observed.statusText:find(text("components_reconcile_refresh_timeout"), 1, true))
            assert(not allText():find(text("components_st_ready"), 1, true))
        elseif scenario == "apply_refresh_timeout" then
            assert(observed.statusKind == "warning", "post-apply timeout must not falsely mark provisioning failed")
            assert(observed.statusText:find(text("components_reconcile_refresh_timeout"), 1, true))
            assert(not observed.statusText:find(text("components_reconcile_failed"), 1, true))
            assert(not allText():find(text("components_st_ready"), 1, true), "must not infer readiness from earlier receipt")
            assert(allText():find(text("components_retry"), 1, true), "must offer actionable Retry")
            -- First Retry also times out -> must still preserve provisioning success warning, no apply call.
            local applyCalls = 0
            for _, d in ipairs(dispatched) do if d.action == "apply" then applyCalls = applyCalls + 1 end end
            clickLabel(text("components_retry"))
            stepFrame()
            stepFrame()
            assert(observed.statusKind == "warning")
            assert(observed.statusText:find(text("components_reconcile_refresh_timeout"), 1, true))
            -- Second Retry succeeds -> transitions to ready without calling apply again.
            clickLabel(text("components_retry"))
            stepFrame()
            stepFrame()
            local applyCallsAfter = 0
            for _, d in ipairs(dispatched) do if d.action == "apply" then applyCallsAfter = applyCallsAfter + 1 end end
            assert(applyCallsAfter == applyCalls, "Retry must not reinstall/re-apply")
            assert(observed.statusKind == "ready")
            assert(allText():gsub("\n", " "):find(text("components_st_ready"), 1, true))
        elseif scenario == "apply_refresh_failed" then
            assert(observed.statusKind == "error")
            assert(observed.statusText:find(text("components_reconcile_failed"), 1, true))
            assert(not allText():find(text("components_st_ready"), 1, true))
        else
            assert(observed.statusText:find(text("components_reconcile_unconfirmed"), 1, true))
        end
    end
    return
end

if scenario == "cpu_only" then
    assert(settled:find("Radeon 780M", 1, true), "expected 780M chip")
    assert(not settled:find("RX 9070", 1, true), "CPU-only host has no RX 9070")
elseif scenario == "other_navi48" then
    assert(settled:find("AMD Navi 48", 1, true), "unidentified 0x7550 must say AMD Navi 48, not RX 9070")
    assert(not settled:find("RX 9070", 1, true), "must not generalize 0x7550 to RX 9070")
    assert(not settled:find("\nROCm\n", 1, true), "unqualified Navi 48 must not offer ROCm radio option")
elseif scenario == "installed_ready" then
    assert(settled:gsub("\n", " "):find(text("components_st_ready"), 1, true), "expected Installed · Verified · Ready badge")
elseif toggleScenario then
    -- CUDA DrumSep is an explicit, optional choice: offered only with Drum Separation and the CUDA main runtime.
    local toggle = text("components_drum_runtime_cuda")
    local function lastPlan()
        for i = #dispatched, 1, -1 do
            if dispatched[i].action == "plan" then return dispatched[i] end
        end
    end
    assert(not allText():find(toggle, 1, true), "no CUDA DrumSep choice without Drum Separation")
    clickLabel(text("components_drum_separation"))
    stepFrame()
    assert(allText():find(toggle, 1, true), "the CUDA DrumSep choice must be offered with the CUDA main runtime")
    assert(lastPlan().selection:find("drum_separation", 1, true) and lastPlan().drumRuntime == nil,
        "selecting Drum Separation alone must keep the saved DrumSep runtime")
    clickLabel(toggle)
    stepFrame()
    assert(lastPlan().drumRuntime == "cuda", "turning the choice on must request CUDA DrumSep explicitly")
    -- The compact row has no backend suffix. The plan includes the backend.
    assert(("\n" .. allText() .. "\n"):find("\n" .. text("components_act_runtime_repair") .. "\n", 1, true),
        "the unverified DrumSep row must disclose the planned runtime repair")
    assert(not allText():find(text("components_act_verify"), 1, true))
    clickLabel(toggle)
    stepFrame()
    assert(lastPlan().drumRuntime == "cpu", "turning the choice off must request the CPU DrumSep runtime explicitly")
    assert(allText():find(text("components_act_verify"), 1, true), "verify-only must retain its label")
    assert(not allText():find(text("components_act_runtime_repair"), 1, true))
    clickLabel(text("components_runtime_cpu"), 450)
    stepFrame()
    assert(lastPlan().backend == "cpu" and lastPlan().drumRuntime == nil,
        "no DrumSep runtime request without the CUDA main runtime")
    assert(not allText():find(toggle, 1, true), "the CUDA DrumSep choice is hidden without the CUDA main runtime")
elseif scenario == "timeout" then
    assert(settled:find("RX 9070", 1, true), "expected RX 9070 hardware badge")
    clickLabel(text("components_vocal_dereverb"))
    assert(allText():find(text("components_probe_timeout"), 1, true), "expected localized probe timeout message")
    assert(allText():find(text("components_retry"), 1, true), "expected Retry button on timeout")
    assert(allText():find(text("components_plan_unknown"), 1, true), "stale estimates must fall back to Unknown")
    local attempts = #dispatched
    clickLabel(text("components_install_action"))
    assert(#dispatched == attempts and not allText():find(text("components_confirm_go"), 1, true),
        "a failed plan must not allow confirmation of a stale selection")
else
    assert(settled:find("RX 9070", 1, true), "expected RX 9070 hardware badge")
    assert(settled:find(text("components_idle_ready_install"), 1, true), "expected truthful idle ready-to-install message")
    assert(settled:find(text("components_not_installed"), 1, true), "clean install must report Not installed")
    assert(not settled:find(text("components_installed_ready"), 1, true)
        and not settled:find(text("components_st_ready"), 1, true), "clean install must never claim Installed · Ready")

    if not output or output == "" then
        -- Exercise optional component toggle -> still Not installed (selected to install), no folder needed
        clickLabel(text("components_vocal_dereverb"))
        assert(dispatched[#dispatched].selection == "normal_stems,vocal_dereverb")
        assert(allText():find(text("components_idle_ready_install"), 1, true), "Plus models are downloaded, so no folder is asked for")
        assert(not allText():find(text("components_installed_ready"), 1, true), "selected unverified component must not say Ready")

        -- Exercise explicit runtime choices: CPU -> ROCm -> Auto (right pane of hardware card, x >= 450)
        clickLabel(text("components_runtime_cpu"), 450)
        assert(dispatched[#dispatched].backend == "cpu", "expected CPU backend selection")
        clickLabel(text("components_runtime_rocm"), 450)
        assert(dispatched[#dispatched].backend == "rocm", "expected ROCm backend selection")
        clickLabel(text("components_runtime_auto"), 450)
        assert(dispatched[#dispatched].backend == "auto", "expected Auto backend selection")

        -- Exercise theme cycling and ensure localized theme preset label (never 'theme reaper native')
        local beforeTheme = SETTINGS.themePreset
        clickLabel(text("theme_preset") .. ":")
        assert(SETTINGS.themePreset ~= beforeTheme, "theme preset button must cycle preset")
        assert(not allText():find("theme reaper native", 1, true), "must never show raw theme reaper native")

        -- Exercise required Normal Stem Separation stays locked on
        local countBefore = #dispatched
        clickLabel(text("components_normal_stems"))
        assert(#dispatched == countBefore, "required component must remain locked")
    elseif scenario == "select_plus_preview" then
        clickLabel(text("components_vocal_dereverb"))
    elseif scenario == "diagnostics_preview" then
        clickLabel(text("components_diagnostics"))
    end
end

if output and output ~= "" then
    stepFrame()
    local f = assert(io.open(output, "w"))
    f:write(string.format('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">\n',
        gfx.w, gfx.h, gfx.w, gfx.h))
    f:write(table.concat(draws, "\n"), "\n</svg>\n")
    f:close()
end

print("PASS modular setup: async lifecycle, RX 9070, Auto/CPU/ROCm, STEMwerk UI, and NL/EN/DE i18n")
