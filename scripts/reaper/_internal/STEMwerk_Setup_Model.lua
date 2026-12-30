-- Pure (gfx-free) presentation model for the Linux/macOS component Setup window.
--
-- Everything here derives from the data the existing Stage I3 helper already
-- reports (inspect/plan views, progress events, apply results). Nothing in this
-- module probes the host, touches the filesystem or invents measurements: a value
-- that the helper cannot supply is reported as nil and rendered as "Unknown".
local M = {}

-- ---------------------------------------------------------------------------
-- Geometry / scaling
-- ---------------------------------------------------------------------------

-- Base client geometry, before measured text reflows individual rows.
M.GEOMETRY = {
    header = 51, hardware = 50, section = 18, row = 35, rowGap = 3,
    detailsMin = 106, status = 27, statusActive = 64, statusError = 51,
    actions = 30, footer = 38, gaps = 26,
    minW = 800, defaultW = 870, defaultH = 600, minScale = 0.82, maxScale = 1.55,
}

function M.minimumClient(componentCount)
    local g = M.GEOMETRY
    local rows = math.max(1, tonumber(componentCount) or 4)
    local h = g.header + g.hardware + g.section + rows * (g.row + g.rowGap)
        + g.detailsMin + g.status + g.actions + g.footer + g.gaps
    return g.minW, h
end

function M.windowScale(w, h, componentCount)
    local baseW, baseH = M.minimumClient(componentCount)
    local g = M.GEOMETRY
    local fit = math.min((tonumber(w) or baseW) / baseW, (tonumber(h) or baseH) / baseH)
    if fit > 1 then fit = 1 + (fit - 1) * 0.8 end
    return math.max(g.minScale, math.min(g.maxScale, fit))
end

-- Base font sizes (px at scale 1.0). Secondary text no longer drops below 12.
M.FONT = { caption = 12, small = 13, body = 14, strong = 14, title = 16, logo = 26, mono = 13 }

-- ---------------------------------------------------------------------------
-- Selection / readiness semantics (selection != installation != verification)
-- ---------------------------------------------------------------------------

local function contains(list, value)
    for _, item in ipairs(list or {}) do
        if item == value then return true end
    end
    return false
end
M.contains = contains

-- Distinct classes. `severity` drives colour AND marker shape so states remain
-- distinguishable without relying on colour alone.
M.CLASS = {
    ready              = { key = "components_st_ready",            marker = "dot",      tone = "ok" },
    unverified         = { key = "components_st_unverified",       marker = "ring_dot", tone = "caution" },
    not_installed      = { key = "components_st_not_installed",    marker = "ring",     tone = "neutral" },
    models_missing     = { key = "components_st_models_missing",   marker = "square",   tone = "caution" },
    models_invalid     = { key = "components_st_models_invalid",   marker = "cross",    tone = "bad" },
    verification_failed = { key = "components_st_verify_failed",   marker = "cross",    tone = "bad" },
    unsupported        = { key = "components_st_unsupported",      marker = "dash",     tone = "muted" },
    legacy             = { key = "components_legacy",              marker = "square",   tone = "caution" },
    assets_available   = { key = "components_st_assets_available", marker = "ring_dot", tone = "neutral" },
    unknown            = { key = "components_st_unknown",          marker = "question", tone = "muted" },
}

-- A CUDA main profile retains the existing CPU-only managed drum auxiliary.
function M.componentBackend(view, id, backend)
    local row = view and view.readiness and view.readiness[id]
    return row and row.backend_map and row.backend_map[backend] or backend
end

-- State of one component on one backend, from the helper's readiness row.
function M.backendClass(row, backend)
    if type(row) ~= "table" then return "unknown" end
    local code = row[backend]
    if code == nil then return "unknown" end
    if row.apply_failures and row.apply_failures[backend] and
        (code == "ready" or code == "runtime_unverified" or code == "backend_unverified") then
        return "verification_failed"
    end
    if code == "ready" then return "ready" end
    if code == "unsupported" then return "unsupported" end
    if code == "not_installed" then return "not_installed" end
    if code == "models_missing" then
        if type(row.invalid) == "table" and #row.invalid > 0 then return "models_invalid" end
        return "models_missing"
    end
    if code == "runtime_unverified" or code == "backend_unverified" then
        local failed = row.verification_failed
        if failed == true or failed == backend then return "verification_failed" end
        return "unverified"
    end
    return "unknown"
end

-- Overall verdict of a component for the effective backend, plus the separate
-- "queued action" implied by the user's selection.
function M.componentVerdict(view, id, isSelected, backend)
    if type(view) ~= "table" or type(view.readiness) ~= "table" or not view.readiness[id] then
        return { class = "unknown", action = nil, installed = nil }
    end
    local row = view.readiness[id]
    if contains(view.state and view.state.ambiguous, id) then
        -- Selecting it is the confirmation. Work that follows from it belongs in the plan.
        local pending = M.backendClass(row, M.componentBackend(view, id, backend))
        local action = isSelected and ({ not_installed = "install", models_missing = "install_models",
            models_invalid = "repair", verification_failed = "repair" })[pending] or nil
        return { class = "legacy", action = action, installed = true }
    end
    backend = M.componentBackend(view, id, backend)
    local cls = M.backendClass(row, backend)
    local wasInstalled = contains(view.state and view.state.selected, id)
    if id ~= "normal_stems" and not wasInstalled and (cls == "ready" or cls == "unverified") then
        -- Shared runtime/model resources can exist before this component has
        -- itself been installed and verified through an explicit selection.
        if row.models_ready then
            cls = "assets_available"
        elseif type(row.invalid) == "table" and #row.invalid > 0 then
            cls = "models_invalid"
        elseif (tonumber(row.models_verified) or 0) == 0 then
            cls = "not_installed"
        else
            cls = "models_missing"
        end
    end
    local action
    if id ~= "normal_stems" and wasInstalled and not isSelected then
        action = "remove"
    elseif isSelected then
        if cls == "ready" then action = "keep"
        elseif cls == "not_installed" then action = "install"
        elseif cls == "models_missing" then action = "install_models"
        elseif cls == "verification_failed" and id == "drum_separation" and view.verify_only then action = "verify"
        elseif cls == "models_invalid" or cls == "verification_failed" then action = "repair"
        elseif cls == "unverified" or cls == "assets_available" then action = "verify"
        elseif cls == "unsupported" then action = "unsupported"
        else action = nil end
    end
    return {
        class = cls, action = action, installed = (id == "normal_stems" or wasInstalled)
            and (cls == "ready" or cls == "unverified" or cls == "models_missing"
                or cls == "models_invalid" or cls == "verification_failed"),
        row = row,
    }
end

M.ACTION_KEY = {
    install = "components_act_install", install_models = "components_act_models",
    repair = "components_act_repair", verify = "components_act_verify",
    remove = "components_act_remove", keep = "components_act_keep",
    unsupported = "components_act_unsupported",
}

-- ---------------------------------------------------------------------------
-- Plan / estimate presentation (acquisition vs installed storage kept apart)
-- ---------------------------------------------------------------------------

-- Where the pending downloads come from, as short names a person recognises.
function M.downloadSources(view)
    local seen, sources = {}, {}
    local assets = type(view) == "table" and type(view.plan) == "table" and view.plan.assets
    if type(assets) ~= "table" then return sources end
    for _, asset in pairs(assets) do
        if asset.state ~= "ok" and asset.source == "download" then
            local url = tostring(asset.url or (type(asset.urls) == "table" and asset.urls[1]) or "")
            local host, owner = url:match("^https?://([^/]+)/([^/]*)")
            if host == "github.com" or host == "raw.githubusercontent.com" then
                host = "github.com/" .. owner
            end
            if host and not seen[host] then
                seen[host] = true
                sources[#sources + 1] = host
            end
        end
    end
    table.sort(sources)
    return sources
end

-- Returns an ordered list of {id, value, known, estimate, group}. `value` is a
-- byte count or nil (Unknown). Values come verbatim from view.storage_estimate
-- and view.plan; a runtime figure the helper marks unknown stays unknown.
function M.planRows(view)
    local rows = {}
    if type(view) ~= "table" then return rows end
    local plan = view.plan or {}
    local est = view.storage_estimate
    local function add(id, value, group, estimate)
        rows[#rows + 1] = { id = id, value = value, known = type(value) == "number",
            estimate = estimate and true or false, group = group }
    end
    add("download_models", tonumber(plan.download_bytes), "acquire")
    if (tonumber(plan.local_bytes) or 0) > 0 then
        add("local_models", tonumber(plan.local_bytes), "acquire")
    end
    if type(est) == "table" then
        if est.runtime_needed then
            add("download_runtime", (not est.runtime_download_unknown) and tonumber(est.runtime_download_bytes) or nil, "acquire")
        end
        add("wheels_cached", tonumber(est.cached_wheel_bytes), "reuse",
            est.cached_wheel_bytes_estimated == true or est.cached_wheel_integrity_verified == false)
        add("installed_models", tonumber(est.model_storage_delta_bytes), "storage")
        if est.runtime_needed then add("installed_runtime", nil, "storage") end
        if view.verify_only then
            add("verification_scratch", tonumber(est.verification_scratch_bytes), "temp")
        else
            add("peak_models", tonumber(est.peak_temp_bytes), "temp")
        end
        if est.runtime_needed then add("peak_runtime", nil, "temp") end
        add("free", tonumber(est.free_bytes), "space")
    else
        add("installed_models", tonumber(plan.model_bytes), "storage")
        add("free", tonumber(plan.free_model_bytes), "space")
    end
    return rows
end

-- ---------------------------------------------------------------------------
-- Progress model (real phases, trustworthy counters only)
-- ---------------------------------------------------------------------------

M.PHASE = {
    hardware_detect = "preparing", runtime_check = "preparing", model_check = "preparing",
    model_import = "acquiring_local", model_download = "acquiring",
    runtime_install = "installing", verify = "verifying",
    resolve = "resolving", finalize = "finalizing",
}
M.PHASE_KEY = {
    preparing = "components_phase_preparing", acquiring = "components_phase_acquiring",
    acquiring_local = "components_phase_importing", installing = "components_phase_installing",
    verifying = "components_phase_verifying", resolving = "components_phase_resolving",
    finalizing = "components_phase_finalizing",
}

-- prog: summary produced by the Setup controller from helper events.
-- Returns {phase, component, determinate, fraction, counter = {kind,current,total}|nil}.
-- A fraction exists ONLY for a byte total or a step counter; it is capped below 1
-- because the helper's final result event, not any counter, ends the job.
function M.progressState(prog)
    local st = { phase = "preparing", determinate = false }
    if type(prog) ~= "table" then return st end
    st.phase = M.PHASE[prog.stage] or "preparing"
    st.component = prog.component
    st.stepLabel = prog.stepLabel
    local bytes, total = tonumber(prog.bytes), tonumber(prog.total)
    local cur, tot = tonumber(prog.stepCurrent), tonumber(prog.stepTotal)
    if bytes and total and bytes >= 0 and total > 0
        and (st.phase == "acquiring" or st.phase == "acquiring_local") then
        st.determinate = true
        st.fraction = math.min(0.99, math.max(0, bytes / total))
        st.counter = { kind = "bytes", current = bytes, total = total }
    elseif cur and tot and cur >= 1 and cur <= tot and st.phase == "installing" then
        st.determinate = true
        st.fraction = math.min(0.99, math.max(0, (cur - 1) / tot))
        st.counter = { kind = "steps", current = cur, total = tot }
    end
    return st
end

-- Append-only activity log with consecutive de-duplication.
function M.newLog(limit)
    return { lines = {}, limit = limit or 400, runs = 0 }
end

function M.logPush(log, kind, text)
    text = tostring(text or "")
    if text == "" then return false end
    local last = log.lines[#log.lines]
    if last and last.kind == kind and last.text == text and last.run == log.runs then
        last.repeats = (last.repeats or 1) + 1
        return false
    end
    log.lines[#log.lines + 1] = { kind = kind, text = text, run = log.runs }
    while #log.lines > log.limit do table.remove(log.lines, 1) end
    return true
end

function M.logStartRun(log, text)
    log.runs = log.runs + 1
    M.logPush(log, "run", text)
end

-- Greedy word wrap with a hard break for tokens wider than `maxW` (long paths,
-- pip lines). `measure(s)` returns the pixel width of s. UTF-8 safe.
function M.wrapText(text, maxW, measure)
    local out = {}
    local function utf8Chars(s)
        local chars = {}
        for ch in tostring(s):gmatch("[%z\1-\127\194-\244][\128-\191]*") do chars[#chars + 1] = ch end
        return chars
    end
    for paragraph in (tostring(text or "") .. "\n"):gmatch("(.-)\n") do
        local line = ""
        local function flush()
            if line ~= "" then out[#out + 1] = line end
            line = ""
        end
        if paragraph:match("^%s*$") then
            out[#out + 1] = ""
        else
            for word in paragraph:gmatch("%S+") do
                local candidate = line == "" and word or (line .. " " .. word)
                if measure(candidate) <= maxW then
                    line = candidate
                elseif measure(word) <= maxW then
                    flush(); line = word
                else
                    flush()
                    for _, ch in ipairs(utf8Chars(word)) do
                        if line ~= "" and measure(line .. ch) > maxW then flush() end
                        line = line .. ch
                    end
                end
            end
            flush()
        end
    end
    return out
end

return M
