-- STEMwerk_Log.lua
-- Logging helpers and small file utilities for separation runs.
-- Loaded via dofile() from STEMwerk.lua; populates global SW_LOG.

SW_LOG = SW_LOG or {}

function SW_LOG.isWindows()
    return package.config:sub(1, 1) == "\\"
end

function SW_LOG.getTempBase()
    return os.getenv("TEMP") or os.getenv("TMP") or os.getenv("TMPDIR") or (SW_LOG.isWindows() and "C:\\Windows\\Temp" or "/tmp")
end

function SW_LOG.getCacheBase()
    if SW_LOG.isWindows() then return SW_LOG.getTempBase() end
    return os.getenv("XDG_CACHE_HOME") or ((os.getenv("HOME") or "/tmp") .. "/.cache")
end

local sw_scriptDir = debug.getinfo(1, "S").source:match("@?(.*[/\\])") or ""
local sw_system
local function sw_directoryExists(path)
    if package.config:sub(1, 1) ~= "\\" then
        if type(path) ~= "string" or path == "" or path:find("%z") then return false end
        local f = io.open(path .. "/.", "r")
        if f then f:close(); return true end
        return false
    end
    sw_system = sw_system or dofile(sw_scriptDir .. "STEMwerk_System.lua")
    return sw_system.directoryExists(path)
end

function SW_LOG.ensureDir(path)
    if type(path) ~= "string" or path == "" or path:find("%z") or path:find("[\r\n]") then return false end
    if sw_directoryExists(path) then return true end
    if reaper and reaper.RecursiveCreateDirectory then
        local ok, result = pcall(reaper.RecursiveCreateDirectory, path, 0)
        return ok and type(result) == "number" and result > 0 and sw_directoryExists(path)
    end
    if SW_LOG.isWindows() then return false end
    os.execute('mkdir -p "' .. path .. '" 2>/dev/null')
    return sw_directoryExists(path)
end

function SW_LOG.getLogDir()
    if SW_LOG.isWindows() then
        return SW_LOG.getTempBase() .. "\\STEMwerk\\logs"
    end
    return SW_LOG.getCacheBase() .. "/STEMwerk/logs"
end

function SW_LOG.getLogPath()
    local sep = SW_LOG.isWindows() and "\\" or "/"
    return SW_LOG.getLogDir() .. sep .. "stemwerk.log"
end

function SW_LOG.getRunsLogDir()
    local sep = SW_LOG.isWindows() and "\\" or "/"
    return SW_LOG.getLogDir() .. sep .. "runs"
end

-- Directory holding one current-processing state record per run_id (see
-- SW_LOG.writeCurrentProcessingState). Keyed by run_id rather than a single
-- shared pointer file so that two concurrent STEMwerk script instances
-- (independent Lua interpreters, e.g. two toolbar actions run back to back
-- on different projects) each own their own record and never clobber each
-- other's identity; support-bundle diagnostics reads the whole directory
-- rather than trusting a single "latest" file.
function SW_LOG.getCurrentProcessingDir()
    local sep = SW_LOG.isWindows() and "\\" or "/"
    return SW_LOG.getLogDir() .. sep .. "current_processing"
end

local function sw_jsonStringField(value)
    local text = tostring(value or ""):gsub("\\", "\\\\"):gsub('"', '\\"')
    return '"' .. text .. '"'
end

-- Writes/updates this run's current-processing state record (schema,
-- run_id, run_dir_name, started_utc, status), one file per run_id under
-- SW_LOG.getCurrentProcessingDir(). run_id is exact structured identity,
-- never inferred from run_dir_name/timestamps.
--
-- Concurrency: each run_id's file is written only by the one script
-- instance that owns that run_id, so there is never contention between
-- different runs. Within that single owner, status transitions
-- (running -> completed/failed/cancelled) are sequential, not concurrent
-- with themselves. Writes go to a "<run_id>.json.tmp" file first, then
-- os.rename() into place. On POSIX this rename is atomic. On Windows,
-- os.rename() (mapped to C rename(), which behaves like MoveFileEx without
-- MOVEFILE_REPLACE_EXISTING) fails when the destination already exists --
-- i.e. on every transition after the initial "running" write -- so this
-- falls back to os.remove() then os.rename(). That fallback has a narrow
-- non-atomic window where the destination is briefly missing, but since
-- no other process ever writes this run_id's file, nothing can observe a
-- torn read there except this run's own next status write -- a known,
-- documented, accepted limitation (a reader sees "no state" during that
-- window, never a corrupt one). If the rename still fails after that
-- retry, this NEVER falls back to writing/truncating the destination
-- path directly: that would risk leaving a partial/truncated JSON file
-- behind, which is strictly worse than a missing one (a reader could
-- mistake it for a real, if incomplete, record). Instead it fails safe --
-- the old file (already removed) simply stays absent, and no half-written
-- destination is ever produced.
-- Injectable seam for the temp-file open/write/close step below, so tests
-- can simulate an OS-level write/close failure (disk full, permission
-- error, ...) without needing to actually break the filesystem. Production
-- never sets this; it defaults to plain io.open and is exercised exactly
-- like the real path otherwise (same tmpPath, same payload).
SW_LOG._openForWrite = SW_LOG._openForWrite or io.open

function SW_LOG.writeCurrentProcessingState(runContext, status, wallClock, importedCount)
    if not runContext or not runContext.run_id or runContext.run_id == "" then
        return nil
    end
    local dir = SW_LOG.getCurrentProcessingDir()
    SW_LOG.ensureDir(dir)
    local sep = SW_LOG.isWindows() and "\\" or "/"
    local path = dir .. sep .. tostring(runContext.run_id) .. ".json"
    local tmpPath = path .. ".tmp"
    local metrics = ""
    if type(runContext.job_count) == "number" then
        metrics = metrics .. '  "job_count": ' .. tostring(runContext.job_count) .. ',\n'
    end
    if type(wallClock) == "number" and wallClock > 0 and wallClock < math.huge then
        metrics = metrics .. '  "wall_clock_total": ' .. string.format("%.3f", wallClock) .. ',\n'
    end
    if type(importedCount) == "number" and importedCount >= 0 and importedCount % 1 == 0 then
        metrics = metrics .. '  "imported_output_count": ' .. tostring(importedCount) .. ',\n'
    end
    local payload = "{\n"
        .. '  "schema": 1,\n'
        .. '  "run_id": ' .. sw_jsonStringField(runContext.run_id) .. ',\n'
        .. '  "run_dir_name": ' .. sw_jsonStringField(runContext.run_dir_name) .. ',\n'
        .. '  "started_utc": ' .. sw_jsonStringField(runContext.started_utc) .. ',\n'
        .. '  "status": ' .. sw_jsonStringField(status) .. ',\n'
        .. metrics
        .. '  "updated_utc": ' .. sw_jsonStringField(os.date("!%Y-%m-%dT%H:%M:%SZ")) .. '\n'
        .. "}\n"
    local f = SW_LOG._openForWrite(tmpPath, "w")
    if not f then return nil end
    -- The temp write/close sequence must fully succeed before the rename
    -- below is ever attempted: file:write()/file:close() both return a
    -- truthy value on success and nil (+ an error message) on failure --
    -- e.g. a disk-full or permission error surfacing only at close() time,
    -- since writes can be buffered. Ignoring those return values (as
    -- before) risked promoting a short/partial .tmp file via rename.
    local writeOk = f:write(payload)
    local closeOk = f:close()
    if not writeOk or not closeOk then
        os.remove(tmpPath)
        return nil
    end
    -- Belt-and-braces existence check: the temp file must actually be
    -- present on disk (readable) before it is ever promoted -- guards
    -- against the exotic case of a write/close that reported success but
    -- left no file behind.
    local verify = io.open(tmpPath, "rb")
    if not verify then
        return nil
    end
    verify:close()
    local ok = os.rename(tmpPath, path)
    if not ok then
        os.remove(path)
        ok = os.rename(tmpPath, path)
    end
    if not ok then
        -- Never fall back to writing/truncating the destination path
        -- directly: a direct write can be interrupted mid-write (process
        -- killed, disk full, REAPER crash) and leave a PARTIAL/truncated
        -- authoritative JSON file behind, which a reader could mistake
        -- for a real (if incomplete) record. A missing destination file
        -- is a safe, unambiguous "no current state" the reader already
        -- treats as absent; a torn/partial one is not. So on persistent
        -- rename failure this fails safe instead: the old state file (if
        -- any) is left exactly as it was, no half-written destination is
        -- ever produced, and the leftover .tmp file is removed so it
        -- cannot be mistaken for the real record either.
        os.remove(tmpPath)
        return nil
    end
    return path
end

function SW_LOG.logExecResult(cmd, rc, out)
    local logDir = SW_LOG.getLogDir()
    SW_LOG.ensureDir(logDir)
    local logPath = SW_LOG.getLogPath()
    local f = io.open(logPath, "a")
    if f then
        f:write(os.date("[%Y-%m-%d %H:%M:%S] ") .. "CMD: " .. tostring(cmd) .. "\n")
        if rc ~= nil then
            f:write("RC: " .. tostring(rc) .. "\n")
        end
        if out and out ~= "" then
            f:write("OUT:\n" .. tostring(out) .. "\n")
        end
        f:write("\n")
        f:close()
    end
    return logPath
end

local function sw_quoteWindowsCrt(value)
    if value == nil then return nil end
    local s = tostring(value)
    if s:find("%z") or s:find("[\r\n]") then return nil end
    local out = { '"' }
    local slashes = 0
    for i = 1, #s do
        local c = s:sub(i, i)
        if c == "\\" then
            slashes = slashes + 1
        elseif c == '"' then
            out[#out + 1] = string.rep("\\", slashes * 2 + 1) .. '"'
            slashes = 0
        else
            out[#out + 1] = string.rep("\\", slashes) .. c
            slashes = 0
        end
    end
    out[#out + 1] = string.rep("\\", slashes * 2) .. '"'
    return table.concat(out)
end

function SW_LOG.wrapCmdForWindows(cmd)
    if type(cmd) ~= "string" or cmd == "" or cmd:find("%z") or cmd:find("[\r\n]") then return nil end
    local lower = cmd:lower()
    if lower:match("^%s*cmd%.exe") or lower:match("^%s*cmd%s") then
        if lower:find("/c", 1, true) then return cmd end
    end
    local c = cmd
    if not c:match('^%s*"') then
        local lead, exe, rest = c:match("^(%s*)([^%s]+)%s*(.*)$")
        local quotedExe = sw_quoteWindowsCrt(exe)
        if not quotedExe then return nil end
        c = (lead or "") .. quotedExe .. (rest ~= "" and (" " .. rest) or "")
    end
    if not c:find("2>&1", 1, true) then c = c .. " 2>&1" end
    return 'cmd.exe /S /C "' .. c .. '"'
end

function SW_LOG.commandNeedsWindowsShell(cmd)
    local c = tostring(cmd or "")
    local lower = c:lower()
    if lower == "" then return false end
    if lower:match("^%s*cmd%.exe") or lower:match("^%s*cmd%s") then return true end
    if c:find("%ERRORLEVEL%", 1, true) then return true end
    local quoted = false
    local slashes = 0
    for i = 1, #c do
        local char = c:sub(i, i)
        if char == "\\" then
            slashes = slashes + 1
        elseif char == '"' then
            if slashes % 2 == 0 then quoted = not quoted end
            slashes = 0
        else
            if not quoted and (char == ">" or char == "<" or char == "|" or char == "&") then return true end
            slashes = 0
        end
    end
    return false
end

function SW_LOG.writeExitCode(path, code)
    if not path or path == "" then return end
    local f = io.open(path, "w")
    if f then
        f:write(tostring(code or ""))
        f:close()
    end
end

function SW_LOG.readExitCode(path)
    if not path or path == "" then return nil end
    local f = io.open(path, "r")
    if not f then return nil end
    local v = f:read("*l") or ""
    f:close()
    local n = tonumber(v)
    return n or v
end

local function sw_basename(path)
    local p = tostring(path or ""):gsub("[/\\]+$", "")
    return p:match("([^/\\]+)$") or p
end

local function sw_parent(path)
    local p = tostring(path or "")
    p = p:gsub("[/\\]+$", "")
    local parent = p:match("^(.*)[/\\][^/\\]+$")
    if not parent or parent == "" then return "" end
    return parent:gsub("[/\\]+$", "")
end

local function deriveRunAndJobNames(outputDir)
    local dirName = sw_basename(outputDir)
    local parentDirName = sw_basename(sw_parent(outputDir))
    local isJobDir = (dirName == "single")
        or dirName:match("^item_[%w%-_]+$")
        or dirName:match("^track_[%w%-_]+$")

    if dirName:match("^STEMwerk[_%-]") then
        return dirName, "single"
    end
    if isJobDir and parentDirName:match("^STEMwerk[_%-]") then
        return parentDirName, dirName
    end
    if parentDirName:match("^STEMwerk[_%-]") then
        return parentDirName, (dirName ~= "" and dirName or "single")
    end
    return "STEMwerk_unknown", (dirName ~= "" and dirName or "single")
end

local function copyFileIfExists(src, dst)
    local f = io.open(src, "rb")
    if not f then return false end
    local data = f:read("*a")
    f:close()
    if data == nil then return false end
    local out = io.open(dst, "wb")
    if not out then return false end
    out:write(data)
    out:close()
    return true
end

local function ensureParentDirForPath(path)
    local parent = tostring(path or ""):match("^(.*)[/\\]")
    if parent and parent ~= "" then
        SW_LOG.ensureDir(parent)
    end
end

function SW_LOG.writeRunRootArtifact(outputDir, relativePath, content)
    if not outputDir or outputDir == "" or not relativePath or relativePath == "" then
        return nil
    end
    local sep = SW_LOG.isWindows() and "\\" or "/"
    local runId = deriveRunAndJobNames(outputDir)
    if not runId or runId == "" then
        return nil
    end
    local dst = SW_LOG.getRunsLogDir() .. sep .. runId .. sep .. relativePath
    ensureParentDirForPath(dst)
    local out = io.open(dst, "wb")
    if not out then
        return nil
    end
    out:write(tostring(content or ""))
    out:close()
    return dst
end

function SW_LOG.persistRunDiagnostics(outputDir, opts)
    if not outputDir or outputDir == "" then return nil end
    opts = opts or {}
    local sep = SW_LOG.isWindows() and "\\" or "/"
    local runId, jobName = deriveRunAndJobNames(outputDir)
    local runDir = SW_LOG.getRunsLogDir() .. sep .. runId
    local jobDir = runDir .. sep .. jobName
    SW_LOG.ensureDir(jobDir)

    local allowed = opts.files or {
        "timing_events.jsonl",
        "phase_events.jsonl",
        "stdout.txt",
        "separation_log.txt",
        "exit_code.txt",
        "done.txt",
        "benchmark_resource_samples.jsonl",
        "benchmark_resource_summary.json",
        "benchmark_resource_summary.txt",
        "worker_context.json",
        -- Direct Kit's DrumSep helper writes its result at the job's own
        -- top level (<job-root>/drumsep_result.json, no stage2_drumsep
        -- subdirectory -- see probeWorkerJobEvidence's comment in
        -- STEMwerk_Save_Support_Bundle.lua on the real per-flow helper
        -- result path). Kit Split's copy remains nested under
        -- stage2_drumsep, handled separately below.
        "drumsep_result.json",
    }
    for _, name in ipairs(allowed) do
        local src = outputDir .. sep .. name
        local dst = jobDir .. sep .. name
        local ok = copyFileIfExists(src, dst)
        if not ok and opts.logMissing then
            SW_LOG.logExecResult("persistRunDiagnostics: missing " .. tostring(src), nil, "")
        end
    end

    local nestedTextFiles = {
        "stage2_drumsep" .. sep .. "drumsep_helper_stdout.txt",
        "stage2_drumsep" .. sep .. "drumsep_helper_stderr.txt",
        "stage2_drumsep" .. sep .. "drumsep_helper_result.json",
        "stage2_drumsep" .. sep .. "drumsep_result.json",
        "stage2_drumsep" .. sep .. "result.json",
        "stage2_drumsep" .. sep .. "stdout.txt",
        "stage2_drumsep" .. sep .. "stderr.txt",
    }
    for _, rel in ipairs(nestedTextFiles) do
        local src = outputDir .. sep .. rel
        local dst = jobDir .. sep .. rel
        ensureParentDirForPath(dst)
        copyFileIfExists(src, dst)
    end

    return jobDir
end

-- Copy separation_log.txt and stdout.txt from a run's temp output dir to the
-- persistent log directory, overwriting the previous run's copies.
-- Called on every successful run regardless of the keepTempFiles setting.
function SW_LOG.savePersistentRunLogs(outputDir)
    if not outputDir or outputDir == "" then return end
    SW_LOG.persistRunDiagnostics(outputDir)
    local logDir = SW_LOG.getLogDir()
    SW_LOG.ensureDir(logDir)
    local sep = SW_LOG.isWindows() and "\\" or "/"
    for _, name in ipairs({"separation_log.txt", "stdout.txt"}) do
        local src = outputDir .. sep .. name
        local f = io.open(src, "rb")
        if f then
            local data = f:read("*a")
            f:close()
            if data and data ~= "" then
                local dst = logDir .. sep .. name
                local out = io.open(dst, "wb")
                if out then
                    out:write(data)
                    out:close()
                end
            end
        end
    end
end

function SW_LOG.readFileSnippet(path, maxChars)
    maxChars = maxChars or 1200
    if not path or path == "" then return nil end
    local f = io.open(path, "r")
    if not f then return nil end
    local content = f:read("*a") or ""
    f:close()
    if content == "" then return nil end
    if #content > maxChars then
        content = content:sub(1, maxChars) .. "\n...(truncated)..."
    end
    return content
end

local function sw_lower_contains_any(lowerText, patterns)
    for i = 1, #(patterns or {}) do
        if lowerText:find(patterns[i], 1, true) then
            return true
        end
    end
    return false
end

function SW_LOG.classifyModelFailure(logText, stdoutText)
    local joined = tostring(logText or "") .. "\n" .. tostring(stdoutText or "")
    local lower = string.lower(joined)
    if lower == "" then return nil end
    if lower:find("error_reason=drumsep_backend_runtime_limited", 1, true)
        or lower:find("output_validation_reason=audio_separator_mdxc_runtime_primary_secondary_only", 1, true)
        or lower:find("this drumsep backend currently returned only kick and snare", 1, true) then
        return nil
    end

    local timeoutHints = {
        "read timed out",
        "httpsconnectionpool",
        "dl.fbaipublicfiles.com",
        "max retries exceeded",
        "timeouterror",
        "temporary failure in name resolution",
        "name or service not known",
        "certificate verify failed",
    }
    local checksumHints = {
        "invalid checksum",
        "checksum",
    }

    local hasTimeout = sw_lower_contains_any(lower, timeoutHints)
    local hasChecksum = sw_lower_contains_any(lower, checksumHints)
    local hasModelFile = lower:find("%.th", 1) ~= nil
        or lower:find("955717e8%-8726e21a%.th", 1) ~= nil
        or lower:find("f7e0c4bc%-ba3fe64a%.th", 1) ~= nil
        or lower:find("demucs", 1, true) ~= nil
        or lower:find("audio_separator_model_dir", 1, true) ~= nil
    -- Deliberately NOT a bare lower:find("download", 1, true): audio-separator
    -- logs benign, successful lines like "already exists ... skipping download"
    -- on every clean-cache local model load, which made an unrelated later
    -- crash (e.g. a CUDA kernel-support failure, issue #118) get misclassified
    -- as a network/download failure. Only match text that is itself specific
    -- to a failed download attempt.
    local hasDownloadContext = lower:find("dl.fbaipublicfiles.com", 1, true) ~= nil
        or lower:find("https://dl.fbaipublicfiles.com", 1, true) ~= nil
        or lower:find("connectionerror", 1, true) ~= nil

    local function extractFirst(pattern)
        local hit = joined:match(pattern)
        return hit and tostring(hit) or nil
    end
    local modelPath = extractFirst("([^\r\n]*%.th)")
    local modelUrl = extractFirst("(https?://[%w%._%-%/%?=&]+)")

    if lower:find("not found in supported model files", 1, true) and lower:find("model file", 1, true) then
        return {
            error_class = "model_mapping_failed",
            error_hint = "Normal model setup failed internally. Save a Support Bundle and run Setup/Repair before retrying.",
            model_cache_hint = "This is not an internet/DNS/proxy failure. STEMwerk passed an unsupported internal model id to audio-separator.",
            model_path = nil,
            model_url = nil,
            reason = "model_load_failed",
        }
    end
    if hasChecksum and hasModelFile then
        return {
            error_class = "model_checksum_failed",
            error_hint = "Cached model file appears corrupted. Delete/redownload model cache.",
            model_cache_hint = "Delete corrupted/partial files in the STEMwerk models folder and retry.",
            model_path = modelPath,
            model_url = modelUrl,
            reason = "model_cache_corrupt",
        }
    end
    if hasTimeout and (hasDownloadContext or hasModelFile) then
        return {
            error_class = "model_download_timeout",
            error_hint = "Model download timed out. Check network/VPN/firewall or delete partial model cache and retry.",
            model_cache_hint = "Delete corrupted/partial files in the STEMwerk models folder and retry.",
            model_path = modelPath,
            model_url = modelUrl,
            reason = "model_load_failed",
        }
    end
    if hasDownloadContext then
        return {
            error_class = "model_download_failed",
            error_hint = "Model download failed. Check internet/DNS/proxy/VPN/firewall and retry.",
            model_cache_hint = "Delete corrupted/partial files in the STEMwerk models folder and retry.",
            model_path = modelPath,
            model_url = modelUrl,
            reason = "model_load_failed",
        }
    end
    return nil
end

-- Copy all available diagnostic files from a run's temp output dir to the
-- persistent log directory. Intended for incomplete or failed runs.
-- Missing source files are silently skipped.
-- Also writes run_summary.txt summarising the outcome.
-- opts: { reason = string, exitCode = number|string|nil }
function SW_LOG.preserveDiagnosticsForRun(outputDir, opts)
    if not outputDir or outputDir == "" then return end
    SW_LOG.persistRunDiagnostics(outputDir)
    local logDir = SW_LOG.getLogDir()
    SW_LOG.ensureDir(logDir)
    local sep = SW_LOG.isWindows() and "\\" or "/"
    opts = opts or {}
    local reason = tostring(opts.reason or "unknown")

    local diagnosticFiles = {
        "separation_log.txt",
        "stdout.txt",
        "stderr.txt",
        "exit_code.txt",
        "done.txt",
        "output_detection.txt",
    }
    for _, name in ipairs(diagnosticFiles) do
        local src = outputDir .. sep .. name
        local f = io.open(src, "rb")
        if f then
            local fileData = f:read("*a")
            f:close()
            if fileData then
                local dst = logDir .. sep .. name
                local out = io.open(dst, "wb")
                if out then
                    out:write(fileData)
                    out:close()
                end
            end
        end
    end

    local exitCode = opts.exitCode
    if exitCode == nil then
        exitCode = SW_LOG.readExitCode(outputDir .. sep .. "exit_code.txt")
    end
    local doneText = SW_LOG.readFileSnippet(outputDir .. sep .. "done.txt", 1024) or ""
    local runSucceeded = tonumber(exitCode) == 0 and tostring(doneText):find("DONE", 1, true) ~= nil
    local sepText = SW_LOG.readFileSnippet(outputDir .. sep .. "separation_log.txt", 128000) or ""
    local outText = SW_LOG.readFileSnippet(outputDir .. sep .. "stdout.txt", 128000) or ""
    local failure = nil
    if reason == "partial_dks_multi" then
        local lower = tostring(sepText .. "\n" .. outText):lower()
        local dksReason = "partial_dks_multi"
        if lower:find("drumsep_output_count_mismatch", 1, true) then
            dksReason = "drumsep_output_count_mismatch"
        elseif lower:find("error_reason=", 1, true) then
            dksReason = tostring(sepText):match("error_reason=([%w_%-]+)") or dksReason
        end
        failure = {
            error_class = tostring(opts.errorClass or dksReason),
            error_hint = opts.errorClass == "stem_import_failed"
                and "The separation finished, but the stems of these items could not be placed in REAPER. Save this support bundle."
                or "One or more Kit Split stage-2 jobs failed. Save this support bundle and retry with fewer parallel items.",
            model_cache_hint = "",
            reason = reason,
        }
    elseif not runSucceeded then
        failure = SW_LOG.classifyModelFailure(sepText, outText)
    end
    if failure and failure.reason and reason == "no_stems" then
        reason = tostring(failure.reason)
    end
    local lines = {
        "--- STEMwerk Run Summary ---",
        "timestamp: " .. os.date("%Y-%m-%d %H:%M:%S"),
        "reason: " .. reason,
    }
    if failure then
        lines[#lines + 1] = "error_class: " .. tostring(failure.error_class or "unknown")
        lines[#lines + 1] = "error_hint: " .. tostring(failure.error_hint or "")
        lines[#lines + 1] = "model_cache_hint: " .. tostring(failure.model_cache_hint or "")
        if failure.model_url then
            lines[#lines + 1] = "model_url: " .. tostring(failure.model_url)
        end
        if failure.model_path then
            lines[#lines + 1] = "model_path: " .. tostring(failure.model_path)
        end
        SW_LOG.logExecResult(
            "processing_diag",
            nil,
            "STEMWERK_ERROR_CLASS=" .. tostring(failure.error_class or "unknown") .. "\n"
                .. "STEMWERK_ERROR_HINT=" .. tostring(failure.error_hint or "") .. "\n"
                .. "STEMWERK_MODEL_CACHE_HINT=" .. tostring(failure.model_cache_hint or "")
                .. (failure.model_url and ("\nSTEMWERK_MODEL_URL=" .. tostring(failure.model_url)) or "")
                .. (failure.model_path and ("\nSTEMWERK_MODEL_PATH=" .. tostring(failure.model_path)) or "")
        )
    end
    if exitCode ~= nil then
        lines[#lines + 1] = "exit_code: " .. tostring(exitCode)
    end
    if opts.failedJobIndices then
        lines[#lines + 1] = "failed_jobs: " .. tostring(opts.failedJobIndices)
    end
    if opts.expectedOutputs then
        lines[#lines + 1] = "expected_outputs: " .. tostring(opts.expectedOutputs)
    end
    if opts.createdOutputs then
        lines[#lines + 1] = "created_outputs: " .. tostring(opts.createdOutputs)
    end
    local sf = io.open(logDir .. sep .. "run_summary.txt", "wb")
    if sf then
        sf:write(table.concat(lines, "\n") .. "\n")
        sf:close()
    end
end
