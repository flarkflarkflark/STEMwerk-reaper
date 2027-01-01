local M = {}

local C = {}
local PATH_HELPER = nil
local INSTALL_CACHE = nil
local trim

local function getPathHelper()
    if PATH_HELPER then return PATH_HELPER end
    local base = C.script_path or ""
    if base == "" then return nil end
    local ok, helper = pcall(dofile, base .. "_internal/STEMwerk_Path_Helper.lua")
    if ok and type(helper) == "table" then
        PATH_HELPER = helper
        return PATH_HELPER
    end
    return nil
end

local function resolveInstallRoot()
    if INSTALL_CACHE then return INSTALL_CACHE end
    local helper = getPathHelper()
    local script_path = C.script_path or ""
    if helper and script_path ~= "" then
        INSTALL_CACHE = helper.resolveInstallRoot(script_path, { os = C.OS })
    else
        INSTALL_CACHE = {
            ok = true,
            root = script_path,
            scriptsDir = script_path,
            canonical = "",
        }
    end
    return INSTALL_CACHE
end

local function showInstallMismatch(install)
    if type(C.showMessageBox) ~= "function" then return end
    if not install then return end
    local text = ""
    if install.canonicalMismatch and install.canonical ~= "" then
        text = "STEMwerk is not installed in the canonical REAPER Scripts path.\n\n"
            .. "Preferred:\n" .. tostring(install.canonical or "(unknown)") .. "\n\n"
            .. "Current runtime install:\n" .. tostring(install.root or "(unknown)") .. "\n\n"
            .. "Setup continues using the current install location."
    else
        text = "STEMwerk runtime location could not be resolved from script path.\n\n"
            .. "Reinstall STEMwerk and run STEMwerk-SETUP.lua from REAPER."
    end
    C.showMessageBox(
        "STEMwerk Setup",
        text,
        0
    )
end

function M.configure(context)
    if type(context) ~= "table" then
        return
    end
    for k, v in pairs(context) do
        C[k] = v
    end
end

local function debugLog(msg)
    if type(C.debugLog) == "function" then
        C.debugLog(msg)
    end
end

trim = function(s)
    return tostring(s or ""):gsub("^%s+", ""):gsub("%s+$", "")
end

local function isWindowsPlatform()
    return C.OS == "Windows"
end

local function supportsInReaperSetup()
    return C.OS == "Linux" or C.OS == "macOS"
end

local function showWindowsInstallerRequired(detail)
    if type(C.showMessageBox) ~= "function" then return end
    local message = "The STEMwerk runtime is not installed or is incomplete."
    if detail and detail ~= "" then message = message .. "\n\n" .. tostring(detail) end
    message = message .. "\n\nRe-run the STEMwerk installer before processing."
    C.showMessageBox("STEMwerk Setup", message, 0)
end

local function showUnsupportedSetupPlatform()
    if type(C.showMessageBox) ~= "function" then return end
    C.showMessageBox(
        "In-REAPER runtime setup is unavailable because the host platform could not be identified.",
        "STEMwerk Setup",
        0
    )
end

local function logExec(cmd, rc, out)
    if type(C.logExecResult) == "function" then
        C.logExecResult(cmd, rc, out)
    end
end

local function fileExists(path)
    return (type(C.fileExists) == "function" and C.fileExists(path)) or false
end

local function getDepState()
    if type(C.getDepState) == "function" then
        local state = C.getDepState()
        if type(state) == "table" then
            return state
        end
    end
    return nil
end

local function commandQuote(s)
    local q = C.quoteArg
    if type(q) == "function" then
        return q(s)
    end
    return '"' .. tostring(s) .. '"'
end

local function execCommandWithOutput(cmd, timeoutMs)
    local execProcess = C.execProcess
    if type(execProcess) == "function" then
        local rc, out = execProcess(cmd, timeoutMs or 15000)
        return tonumber(rc) or -1, out or ""
    end

    local handle = io.popen(cmd .. " 2>&1")
    if not handle then
        return -1, ""
    end
    local out = handle:read("*a") or ""
    local ok, _, code = handle:close()
    if ok == true then
        return 0, out
    end
    if code ~= nil then
        return tonumber(code) or -1, out
    end
    return -1, out
end

local function commandPathLooksUsable(path)
    return (type(C.isAbsolutePath) ~= "function" or C.isAbsolutePath(path)) and fileExists(path)
end

local function isWindowsFfmpegShimPath(path)
    if not isWindowsPlatform() then return false end
    if not path or path == "" then return false end
    local p = tostring(path):lower()
    return p:find("\\microsoft\\winget\\links\\ffmpeg.exe", 1, true)
        or p:find("\\windowsapps\\ffmpeg", 1, true)
        or p:find("/microsoft/winget/links/ffmpeg.exe", 1, true)
        or p:find("/windowsapps/ffmpeg", 1, true)
end

local function readBootstrapEnvFfmpeg(runtime)
    if not runtime or not runtime.base then return "" end
    local PATH_SEP = C.PATH_SEP or "/"
    local stateDir = runtime.runtimeState or (runtime.base .. PATH_SEP .. "state")
    local stateFile = stateDir .. PATH_SEP .. "bootstrap.env"
    local f = io.open(stateFile, "r")
    if not f then return "" end
    for line in f:lines() do
        local k, v = line:match("^([A-Z0-9_]+)%s*=%s*(.*)$")
        if k == "FFMPEG_PATH" and v and v ~= "" then
            f:close()
            return v:gsub("\r", "")
        end
    end
    f:close()
    return ""
end

local function isWindowsStorePythonPath(path)
    if not isWindowsPlatform() then return false end
    if not path or path == "" then return false end
    local p = tostring(path):lower()
    return p:find("\\microsoft\\windowsapps\\python", 1, true)
        or p:find("/microsoft/windowsapps/python", 1, true)
end

local function isUsableWindowsPythonPath(path)
    if not path or path == "" then return false end
    if isWindowsStorePythonPath(path) then return false end
    local p = tostring(path)
    local lower = p:lower()
    if lower == "python" or lower == "python.exe" then return false end
    if type(C.isAbsolutePath) == "function" and not C.isAbsolutePath(p) then return false end
    return fileExists(p)
end

local function readBootstrapEnvPython(runtime)
    if not runtime or not runtime.base then return "" end
    local PATH_SEP = C.PATH_SEP or "/"
    local stateDir = runtime.runtimeState or (runtime.base .. PATH_SEP .. "state")
    local stateFile = stateDir .. PATH_SEP .. "bootstrap.env"
    local f = io.open(stateFile, "r")
    if not f then return "" end
    local py = ""
    local venv = ""
    for line in f:lines() do
        local k, v = line:match("^([A-Z0-9_]+)%s*=%s*(.*)$")
        if k == "PYTHON_PATH" and v and v ~= "" then
            py = v:gsub("\r", "")
        elseif k == "VENV_PYTHON" and v and v ~= "" then
            venv = v:gsub("\r", "")
        end
    end
    f:close()
    if py ~= "" then return py end
    if venv ~= "" then return venv end
    return ""
end

local function resolveWindowsPythonPath(runtime)
    local caps = M.readCapabilities and M.readCapabilities(true) or nil
    local capPy = caps and caps.kv and caps.kv.PYTHON_PATH or ""
    if isUsableWindowsPythonPath(capPy) then
        return capPy
    end

    local bootstrapPy = readBootstrapEnvPython(runtime)
    if isUsableWindowsPythonPath(bootstrapPy) then
        return bootstrapPy
    end

    if runtime and isUsableWindowsPythonPath(runtime.venvPython) then
        return runtime.venvPython
    end

    local extPath = type(C.getExtStateValue) == "function" and C.getExtStateValue("pythonPath") or nil
    if isUsableWindowsPythonPath(extPath) then
        return extPath
    end

    local rc, out = execCommandWithOutput("where python", 8000)
    if rc ~= 0 then return "" end
    for line in out:gmatch("[^\r\n]+") do
        local p = line:gsub("^%s+", ""):gsub("%s+$", "")
        if isUsableWindowsPythonPath(p) then
            return p
        end
    end
    return ""
end

local function resolveNonWindowsPythonPath(runtime)
    local pythonPath = type(C.getPythonPath) == "function" and C.getPythonPath() or nil
    local canRunPython = C.canRunPython

    if pythonPath and pythonPath ~= "" then
        if type(canRunPython) == "function" then
            if canRunPython(pythonPath) then
                return pythonPath
            end
        elseif canRunCommand(pythonPath, " --version", "Python", 12000) then
            return pythonPath
        end
    end

    if runtime and runtime.venvPython and runtime.venvPython ~= "" then
        if type(canRunPython) == "function" then
            if canRunPython(runtime.venvPython) then
                return runtime.venvPython
            end
        elseif canRunCommand(runtime.venvPython, " --version", "Python", 12000) then
            return runtime.venvPython
        end
    end

    return ""
end

-- A verified STEMwerk runtime is authoritative for interpreter selection as
-- long as it is coherent: Setup/Repair already proved this exact interpreter
-- healthy (VERIFICATION=="ok" in capabilities.env) and the recorded path
-- still exists. A transient live-probe failure (e.g. a single flaky
-- ExecProcess call) must not override that already-proven state -- see
-- issue #110. Mirrors the trust already used by
-- M.verifyDependenciesReadyForProcessing() so the live/interactive verifier
-- and the processing-time resolver agree.
local function resolveVerifiedCapabilitiesPython()
    local caps = M.readCapabilities(isWindowsPlatform())
    if not (caps and caps.kv) then return nil end
    local coherent = caps.kv.VERIFICATION == "ok"
        and (caps.kv.BOOTSTRAP_STATUS == nil or caps.kv.BOOTSTRAP_STATUS == "" or caps.kv.BOOTSTRAP_STATUS == "ok")
    if not coherent then return nil end
    local path = caps.kv.PYTHON_PATH
    if path and path ~= "" and fileExists(path) then
        return path
    end
    return nil
end

local function resolveRuntimeFfmpeg(runtime)
    if not runtime or not runtime.base then return "" end
    local PATH_SEP = C.PATH_SEP or "/"
    local base = runtime.base
    local candidates = {
        base .. PATH_SEP .. "ffmpeg" .. PATH_SEP .. "bin" .. PATH_SEP .. "ffmpeg.exe",
        base .. PATH_SEP .. "ffmpeg" .. PATH_SEP .. "ffmpeg.exe",
        base .. PATH_SEP .. "bin" .. PATH_SEP .. "ffmpeg.exe",
    }
    for _, p in ipairs(candidates) do
        if fileExists(p) and not isWindowsFfmpegShimPath(p) then
            return p
        end
    end
    return ""
end

local function resolveWindowsFfmpegPath(runtime, readOnly)
    local runtimePath = resolveRuntimeFfmpeg(runtime)
    if runtimePath ~= "" then return runtimePath end

    local bootstrapPath = readBootstrapEnvFfmpeg(runtime)
    if bootstrapPath ~= "" and not isWindowsFfmpegShimPath(bootstrapPath) and fileExists(bootstrapPath) then
        return bootstrapPath
    end

    local extPath = type(C.getExtStateValue) == "function" and C.getExtStateValue("ffmpegPath") or nil
    if extPath and isWindowsFfmpegShimPath(extPath) then
        if not readOnly and type(C.setExtStateValue) == "function" then
            C.setExtStateValue("ffmpegPath", "")
        end
        extPath = nil
    end
    if extPath and extPath ~= "" and fileExists(extPath) then
        return extPath
    end
    if isWindowsPlatform() then
        local rc, out = execCommandWithOutput("where ffmpeg", 8000)
        if rc == 0 then
            for line in out:gmatch("[^\r\n]+") do
                local p = line:gsub("^%s+", ""):gsub("%s+$", "")
                if p ~= "" and fileExists(p) and not isWindowsFfmpegShimPath(p) then
                    return p
                end
            end
        end
    end
    return ""
end

local function canRunCommand(path, arg, expectedPattern, timeoutMs)
    if not path or path == "" then return false end
    if type(C.isAbsolutePath) == "function" and C.isAbsolutePath(path) and not fileExists(path) then
        return false
    end

    local cmd = commandQuote(path) .. arg
    local rc, out = execCommandWithOutput(cmd, timeoutMs)
    if rc == 0 then
        if expectedPattern == nil or tostring(out):find(expectedPattern, 1, true) then
            return true
        end
    end

    local out2 = tostring(out or "")
    if expectedPattern == nil then
        return out2 ~= ""
    end
    return (out2 ~= "" and out2:find(expectedPattern, 1, true) ~= nil)
end

local function setDepState(state, detail)
    if type(C.setDepState) == "function" then
        C.setDepState(state, detail)
        return
    end
    local stateObj = getDepState()
    if not stateObj then return end
    stateObj.state = state or "unknown"
    stateObj.detail = detail
    stateObj.updatedAt = os.time()
    stateObj.prompted = stateObj.prompted or false
end

local function bootstrapActive()
    if type(C.getBootstrapActive) == "function" then
        return C.getBootstrapActive() and true or false
    end
    return false
end

local function setBootstrapActive(active)
    if type(C.setBootstrapActive) == "function" then
        C.setBootstrapActive(active and true or false)
    end
end

local function refreshRuntimeState()
    local refresh = C.refreshRuntimeState
    local py
    local sep
    if type(refresh) == "function" then
        py, sep = refresh()
    else
        if type(C.findPython) == "function" then
            py = C.findPython()
        end
        if type(C.findSeparatorScript) == "function" then
            sep = C.findSeparatorScript()
        end
        if type(C.setPythonPath) == "function" then
            C.setPythonPath(py)
        end
        if type(C.setSeparatorScript) == "function" then
            C.setSeparatorScript(sep)
        end
    end
    return py, sep
end

function M.ensureWritableDir(path)
    if type(path) ~= "string" or path == "" or path:find("%z") or path:find("[\r\n]") then return false end

    if C.SW_LOG and C.SW_LOG.ensureDir then
        if not C.SW_LOG.ensureDir(path) then return false end
    else
        local quoted
        if type(C.quoteArg) == "function" then
            quoted = C.quoteArg(path)
            if not quoted then return false end
        else
            quoted = '"' .. tostring(path) .. '"'
        end
        if isWindowsPlatform() then
            if not (reaper and reaper.RecursiveCreateDirectory) then return false end
            local ok, result = pcall(reaper.RecursiveCreateDirectory, path, 0)
            local probe = io.open(path .. (C.PATH_SEP or "\\") .. ".", "r")
            if probe then probe:close() end
            if not ok or type(result) ~= "number" or result <= 0 or not probe then return false end
        elseif supportsInReaperSetup() then
            os.execute("mkdir -p " .. quoted .. " 2>/dev/null")
        else
            return false
        end
    end

    local sep = C.PATH_SEP or "/"
    local f = io.open(path .. sep .. ".stemwerk_write_test", "w")
    if not f then return false end
    f:write("ok")
    f:close()
    os.remove(path .. sep .. ".stemwerk_write_test")
    return true
end

-- Issue #137: a saved runtimeBase that carries another operating system's
-- signature (a macOS ".../Library/Application Support" home path, a Linux
-- ".../.local/share" home path, a Windows drive/UNC path) can never work here.
-- Only these proven signatures are refused; every other path, including ones
-- that merely contain "Application Support", stays honored. The same rule lives
-- in STEMwerk_Setup_Internal.lua (setupForeignRuntimeBaseOrigin); keep them equal.
-- Returns the owning OS name of a proven foreign path, otherwise nil.
function M.foreignRuntimeBaseOrigin(osName, path)
    if osName ~= "Windows" and osName ~= "macOS" and osName ~= "Linux" then return nil end
    local p = tostring(path or "")
    if osName ~= "Windows" and (p:match("^%a:[/\\]") or p:match("^\\\\")) then return "Windows" end
    local slashed = p .. "/"
    if osName ~= "macOS" and slashed:match("^/Users/[^/]+/Library/Application Support/") then return "macOS" end
    if osName ~= "Linux" and slashed:match("^/home/[^/]+/%.local/share/") then return "Linux" end
    return nil
end

local function runtimeBaseText(key, fallback, rejection)
    local text = fallback
    if type(C.T) == "function" then
        local ok, value = pcall(C.T, key)
        if ok and type(value) == "string" and value ~= "" and value ~= key and value ~= key:gsub("_", " ") then
            text = value
        end
    end
    text = text:gsub("<os>", rejection.os):gsub("<origin>", rejection.origin)
    text = text:gsub("<path>", function() return rejection.value end)
    return text
end

-- Diagnostic for a refused saved runtime location (no side effects).
function M.runtimeBaseRejectedText(rejection)
    return runtimeBaseText("rtbase_foreign_body",
        "The saved STEMwerk runtime location belongs to another operating system and cannot be used on <os>:\n\n  <path>\n\nIt looks like a <origin> location. This usually happens when REAPER settings were copied from, or shared with, another computer.",
        rejection)
        .. "\n\n" .. runtimeBaseText("rtbase_runtime_hint",
        "Nothing was changed. Run STEMwerk Setup from REAPER (STEMwerk-SETUP.lua): it can remove the saved location after you confirm.",
        rejection)
end

-- Issue #128: Windows Setup always installs in %LOCALAPPDATA%\STEMwerk. A location saved by an
-- older version can be out of date, or damaged where the user name has a letter such as "ñ".
-- It then holds no runtime while the default one does, so the default one is used.
-- The same rule lives in STEMwerk_Setup_Internal.lua (setupStaleWindowsRuntimeBase); keep them equal.
function M.staleWindowsRuntimeBase(osName, saved, exists)
    local localAppData = os.getenv("LOCALAPPDATA") or ""
    if osName ~= "Windows" or localAppData == "" or tostring(saved or "") == "" then return false end
    local python = "\\.venv\\Scripts\\python.exe"
    return not exists(tostring(saved):gsub("[/\\]+$", "") .. python) and exists(localAppData .. "\\STEMwerk" .. python)
end

function M.getRuntimeBase(readOnly)
    local isAbsolutePath = C.isAbsolutePath
    local getExtStateValue = C.getExtStateValue
    local getHome = C.getHome

    local override = (type(getExtStateValue) == "function") and getExtStateValue("runtimeBase") or nil
    if M.staleWindowsRuntimeBase(C.OS, override, fileExists) then
        debugLog("saved runtimeBase holds no runtime, using the default location: " .. tostring(override))
        override = nil
    end
    local rejected = nil
    local origin = (override ~= nil and override ~= "") and M.foreignRuntimeBaseOrigin(C.OS, override) or nil
    if origin then
        -- Refused, never rewritten: the saved value stays untouched and nothing is
        -- created or persisted for it; the default below is only reported.
        rejected = { value = tostring(override), origin = origin, os = C.OS }
        readOnly = true
        if M.lastRejectedRuntimeBase ~= override then
            M.lastRejectedRuntimeBase = override
            debugLog("runtimeBase override refused (" .. origin .. " location on " .. tostring(C.OS) .. "): " .. tostring(override))
        end
    elseif override ~= nil and type(isAbsolutePath) == "function" and isAbsolutePath(override) then
        return override
    end

    local OS = C.OS
    local PATH_SEP = C.PATH_SEP or "/"
    local home = (type(getHome) == "function" and getHome()) or (os.getenv("HOME") or "/tmp")
    local candidates = {}

    if OS == "Windows" then
        local localAppData = os.getenv("LOCALAPPDATA") or ""
        if localAppData ~= "" then table.insert(candidates, localAppData .. "\\STEMwerk") end
    elseif OS == "macOS" then
        table.insert(candidates, home .. "/Library/Application Support/STEMwerk")
    elseif OS == "Linux" then
        local xdg = os.getenv("XDG_DATA_HOME") or ""
        if xdg ~= "" then table.insert(candidates, xdg .. "/STEMwerk") end
        table.insert(candidates, home .. "/.local/share/STEMwerk")
    end

    for _, base in ipairs(candidates) do
        if readOnly then
            return base, rejected
        elseif M.ensureWritableDir(base) then
            if type(C.setExtStateValue) == "function" then
                C.setExtStateValue("runtimeBase", tostring(base))
            end
            return base
        end
    end

    return candidates[1] or (home .. PATH_SEP .. ".STEMwerk"), rejected
end

function M.getRuntimePaths(readOnly)
    local base, rejectedOverride = M.getRuntimeBase(readOnly)
    local PATH_SEP = C.PATH_SEP or "/"
    local OS = C.OS
    local runtimeRoot = base
    local runtimeState = base .. PATH_SEP .. "state"
    local runtimeLogs = base .. PATH_SEP .. "logs"
    local runtimeCache = base .. PATH_SEP .. "cache"
    local venvDir = base .. PATH_SEP .. ".venv"
    return {
        base = base,
        rejectedOverride = rejectedOverride,
        runtimeRoot = runtimeRoot,
        runtimeBin = base .. PATH_SEP .. "bin",
        runtimePython = base .. PATH_SEP .. "python",
        runtimeFfmpeg = base .. PATH_SEP .. "ffmpeg",
        runtimeState = runtimeState,
        runtimeLogs = runtimeLogs,
        runtimeCache = runtimeCache,
        venvDir = venvDir,
        venvPython = OS == "Windows" and (venvDir .. "\\Scripts\\python.exe")
            or ((OS == "Linux" or OS == "macOS") and (venvDir .. "/bin/python") or ""),
    }
end

function M.getCapabilityPath(readOnly)
    local paths = M.getRuntimePaths(readOnly)
    local PATH_SEP = C.PATH_SEP or "/"
    local stateDir = paths.runtimeState or (paths.runtimeRoot .. PATH_SEP .. "state")
    return stateDir .. PATH_SEP .. "capabilities.env"
end

function M.readCapabilities(readOnly)
    local capPath = M.getCapabilityPath(readOnly)
    local f = io.open(capPath, "r")
    if not f then return nil end
    local raw = f:read("*a") or ""
    f:close()
    if raw == "" then return nil end
    local kv = {}
    for line in raw:gmatch("[^\r\n]+") do
        local k, v = line:match("^([A-Z0-9_]+)=(.*)$")
        if k and v then
            kv[k] = v
        end
    end
    return {
        path = capPath,
        raw = raw,
        kv = kv,
    }
end

function M.getCapabilityPath(readOnly)
    local paths = M.getRuntimePaths(readOnly)
    local PATH_SEP = C.PATH_SEP or "/"
    local stateDir = paths.runtimeState or (paths.runtimeRoot .. PATH_SEP .. "state")
    return stateDir .. PATH_SEP .. "capabilities.env"
end

function M.readCapabilities(readOnly)
    local capPath = M.getCapabilityPath(readOnly)
    local f = io.open(capPath, "r")
    if not f then return nil end
    local raw = f:read("*a") or ""
    f:close()
    if raw == "" then return nil end
    local kv = {}
    for line in raw:gmatch("[^\r\n]+") do
        local k, v = line:match("^([A-Z0-9_]+)=(.*)$")
        if k and v then
            kv[k] = v
        end
    end
    return {
        path = capPath,
        raw = raw,
        kv = kv,
    }
end

function M.resolveCommandPath(cmd)
    if not cmd or cmd == "" then return nil end
    if type(C.isAbsolutePath) == "function" and C.isAbsolutePath(cmd) then
        return cmd
    end

    local execProcess = C.execProcess
    local quoteArg = C.quoteArg
    local q
    if type(quoteArg) == "function" then
        q = quoteArg(cmd)
        if not q then return nil end
    else
        q = '"' .. tostring(cmd) .. '"'
    end
    if C.OS == "Windows" then
        if type(execProcess) == "function" then
            local rc, out = execProcess("where " .. q, 8000)
            if rc == 0 and out then
                for line in out:gmatch("[^\r\n]+") do
                    if line ~= "" then
                        return line
                    end
                end
            end
        end
    else
        if type(execProcess) == "function" then
            local rc, out = execProcess("command -v " .. q, 8000)
            if rc == 0 and out then
                for line in out:gmatch("[^\r\n]+") do
                    local candidate = trim(line)
                    if candidate:match("^/") and fileExists(candidate) then
                        return candidate
                    end
                end
            end
        end
    end
    return nil
end

function M.persistPythonPath(path)
    local isAbsolutePath = C.isAbsolutePath
    local setExtStateValue = C.setExtStateValue
    if type(setExtStateValue) ~= "function" then return end
    if not path or path == "" then return end

    local toStore = path
    local resolved = nil
    if type(isAbsolutePath) == "function" and not isAbsolutePath(toStore) then
        resolved = M.resolveCommandPath(toStore)
        if resolved then
            toStore = resolved
        end
    end

    if not fileExists(toStore) then
        resolved = M.resolveCommandPath(toStore)
        if resolved then
            toStore = resolved
        end
    end

    setExtStateValue("pythonPath", tostring(toStore))
    debugLog("Persisted pythonPath to ExtState: " .. tostring(toStore))
end

function M.canImportAudioSeparator(pythonPath)
    if not pythonPath or pythonPath == "" then return false end
    local cmd = commandQuote(pythonPath) .. " -c " .. commandQuote("import audio_separator; import onnxruntime; from audio_separator.separator import Separator")
    local rc, out = execCommandWithOutput(cmd, 15000)
    if rc == 0 then
        return true
    end
    logExec("audio_separator_import", rc, out or "")
    return false
end

local function canImportModule(pythonPath, moduleName)
    if not pythonPath or pythonPath == "" or not moduleName or moduleName == "" then return false end
    local cmd = commandQuote(pythonPath) .. " -c " .. commandQuote("import " .. moduleName)
    local rc = select(1, execCommandWithOutput(cmd, 15000))
    return tonumber(rc) == 0
end

local function checkDemucsRuntimeCompatibility(pythonPath)
    if not pythonPath or pythonPath == "" then return true, nil end
    local script = [=[
import sys
def core(v):
    return str(v).split("+", 1)[0]
def parse_major_minor(v):
    try:
        p = core(v).split(".")
        return int(p[0]), int(p[1])
    except Exception:
        return 999, 999
try:
    import torch
except Exception as exc:
    print("torch_import_failed:" + str(exc))
    sys.exit(1)
try:
    import torchaudio
except Exception as exc:
    print("torchaudio_missing:" + str(exc))
    sys.exit(4)
t = core(getattr(torch, "__version__", "0.0.0"))
tmj, tmn = parse_major_minor(t)
hip = getattr(getattr(torch, "version", None), "hip", None)
cuda_avail = bool(torch.cuda.is_available())
cuda_count = int(torch.cuda.device_count()) if cuda_avail else 0
names = []
if cuda_avail:
    for i in range(cuda_count):
        try:
            names.append(str(torch.cuda.get_device_name(i)))
        except Exception:
            pass
dev_text = "|".join(names).lower()
allow_rocm7_gfx1201 = (
    (tmj, tmn) == (2, 10)
    and hip is not None
    and cuda_avail
    and cuda_count > 0
    and ("rx 9070" in dev_text or "gfx1201" in dev_text)
)
allow_cuda = False
try:
    sys.path.insert(0, sys.argv[1])
    from stemwerk_component_setup import cuda_stack_available, rocm7_stack_available
    allow_cuda = cuda_stack_available(require_device=False)
    allow_rocm7_gfx1201 = allow_rocm7_gfx1201 or rocm7_stack_available()
except Exception:
    pass
if (tmj > 2 or (tmj == 2 and tmn >= 6)) and not (allow_rocm7_gfx1201 or allow_cuda):
    print("torch_too_new:" + t)
    sys.exit(2)
try:
    import numpy, numba
    @numba.njit
    def _stemwerk_numba_probe(x):
        return x + 1
    if _stemwerk_numba_probe(1) != 2:
        raise RuntimeError("unexpected JIT result")
except Exception as exc:
    print("numpy_numba_probe_failed:" + str(exc))
    sys.exit(3)
print("ok")
]=]
    local tmpPy = os.tmpname()
    if not tmpPy or tmpPy == "" then
        return false, "demucs_runtime_incompatible"
    end
    if (C.OS or "") == "Windows" and not tmpPy:lower():match("%.py$") then
        tmpPy = tmpPy .. ".py"
    end
    local wf = io.open(tmpPy, "w")
    if not wf then
        return false, "demucs_runtime_incompatible"
    end
    wf:write(script)
    wf:close()
    local cmd = commandQuote(pythonPath) .. " " .. commandQuote(tmpPy) .. " " .. commandQuote((C.script_path or "") .. "_internal")
    local rc, out = execCommandWithOutput(cmd, 15000)
    pcall(os.remove, tmpPy)
    local text = trim(out or "")
    if tonumber(rc) == 0 then return true, nil end
    logExec("demucs_runtime_compat_failed", rc or -1, text)
    if text:find("torch_too_new:", 1, true) then
        return false, "torch_too_new_for_demucs"
    end
    if text:find("torchaudio_missing:", 1, true) then
        return false, "torchaudio_missing_for_demucs"
    end
    if text:find("numpy_numba_probe_failed:", 1, true) then
        return false, "numpy_numba_runtime_probe_failed"
    end
    return false, "demucs_runtime_incompatible"
end

function M.safeDofile(path)
    if not path or path == "" then
        return false, "missing"
    end
    if not fileExists(path) then
        return false, "missing"
    end

    local ok, err = xpcall(function()
        dofile(path)
    end, function(e)
        return tostring(e) .. "\n" .. debug.traceback("", 2)
    end)

    if not ok then
        debugLog("Setup dofile failed: " .. tostring(err))
        logExec("setup_dofile_failed", -1, err)
    end
    return ok, err
end

function M.isPythonAvailable(path)
    if not path or path == "" then
        return false
    end
    if type(C.isAbsolutePath) == "function" and C.isAbsolutePath(path) and not fileExists(path) then
        return false
    end

    local canRunPython = C.canRunPython
    if type(canRunPython) == "function" and canRunPython(path) then
        return true
    end
    return canRunCommand(path, " --version", "Python", 12000)
end

function M.runSetup()
    if isWindowsPlatform() then
        showWindowsInstallerRequired("Windows runtime repair is performed by the external installer, not from REAPER.")
        return false
    end
    if not supportsInReaperSetup() then
        showUnsupportedSetupPlatform()
        return false
    end
    local install = resolveInstallRoot()
    if not install.ok then
        showInstallMismatch(install)
        return false
    end

    local scriptsDir = install.scriptsDir or (C.script_path or "")
    if install.canonicalMismatch then
        showInstallMismatch(install)
    end

    local setupScript = scriptsDir .. "_internal/STEMwerk_Setup_Internal.lua"

    if not fileExists(setupScript) then
        setupScript = scriptsDir .. "STEMwerk-SETUP.lua"
    end

    if not fileExists(setupScript) then
        return false
    end

    local ok, err = M.safeDofile(setupScript)
    if not ok and type(C.showMessageBox) == "function" then
        local logPath = C.SW_LOG and C.SW_LOG.getLogPath and C.SW_LOG.getLogPath() or "(unknown)"
        C.showMessageBox(
            "Setup script failed.\n\nSee log:\n" .. tostring(logPath) .. "\n\n" .. tostring(err),
            "STEMwerk Setup",
            0
        )
    end
    return ok
end

function M.verifyRuntimeAfterBootstrap()
    local readOnly = isWindowsPlatform()
    local runtime = M.getRuntimePaths(readOnly)
    local errors = {}
    local pythonPath = resolveVerifiedCapabilitiesPython()
    local pythonVerifiedByCapabilities = pythonPath ~= nil
    if not pythonPath then
        if isWindowsPlatform() then
            pythonPath = resolveWindowsPythonPath(runtime)
        elseif supportsInReaperSetup() then
            pythonPath = resolveNonWindowsPythonPath(runtime)
        else
            return false, { "unsupported_platform" }
        end
    end
    if not readOnly and pythonPath and pythonPath ~= "" and type(C.setPythonPath) == "function" then
        C.setPythonPath(pythonPath)
    end
    local canRunFfmpeg = C.canRunFfmpeg

    -- A path resolved from a coherent, already-verified capabilities.env is
    -- authoritative; re-probing it here would defeat the purpose (the same
    -- flaky live probe that issue #110 is about). Only fresh, unverified
    -- resolutions still go through the live isPythonAvailable() probe.
    local pythonOk = pythonVerifiedByCapabilities or M.isPythonAvailable(pythonPath)
    if not pythonOk then
        errors[#errors + 1] = "python_unavailable"
    end

    if not fileExists(runtime.venvPython) then
        if not (pythonPath and pythonPath ~= "" and fileExists(pythonPath)) then
            errors[#errors + 1] = "venv_missing"
        end
    end

    local ffmpegPath = nil
    local ffmpegOk = false
    if type(canRunFfmpeg) == "function" then
        ffmpegPath = resolveWindowsFfmpegPath(runtime, readOnly)
        if ffmpegPath and ffmpegPath ~= "" then
            ffmpegOk = canRunFfmpeg(ffmpegPath)
        else
            ffmpegOk = canRunFfmpeg()
        end
    end
    if not ffmpegOk and ffmpegPath and ffmpegPath ~= "" then
        ffmpegOk = canRunCommand(ffmpegPath, " -version", "ffmpeg version", 8000)
    end
    if not ffmpegOk then
        errors[#errors + 1] = "ffmpeg_unavailable"
    end

    if pythonOk and not M.canImportAudioSeparator(pythonPath) then
        errors[#errors + 1] = "audio_separator_missing"
    end
    if pythonOk and not canImportModule(pythonPath, "samplerate") then
        errors[#errors + 1] = "samplerate_missing"
    end
    if pythonOk and not canImportModule(pythonPath, "stemwerk_core") then
        errors[#errors + 1] = "stemwerk_core_missing"
    end
    if pythonOk then
        local compatOk, compatErr = checkDemucsRuntimeCompatibility(pythonPath)
        if not compatOk and compatErr then
            errors[#errors + 1] = compatErr
        end
    end

    if #errors > 0 then
        logExec("runtime_verify_failed", -1, table.concat(errors, ","))
    end
    return (#errors == 0), errors
end

local componentReadinessCache = nil
local drumReadinessCache = nil

function M.invalidateComponentReadinessCache()
    componentReadinessCache = nil
    drumReadinessCache = nil
end

local function inspectAssetFile(path, expectedSize, kind)
    if type(path) ~= "string" or path == "" then return "missing" end
    local f = io.open(path, "rb")
    if not f then return "missing" end
    local head = f:read(16) or ""
    local size = f:seek("end") or 0
    f:close()
    if size ~= tonumber(expectedSize) then
        return "corrupt"
    end
    if kind == "zip" then
        if head:sub(1, 4) ~= "PK\3\4" then return "corrupt" end
    elseif kind == "onnx" then
        if #head < 8 or head:sub(1, 4) ~= "\8\7\18\7" then return "corrupt" end
    elseif kind == "yaml" then
        if #head == 0 or not head:match("[%w_:]") then return "corrupt" end
    end
    return "ok"
end

local function extractJsonSection(raw, key)
    local startPos = raw:find('"' .. key .. '"%s*:%s*{')
    if not startPos then return "" end
    local braceStart = raw:find("{", startPos)
    if not braceStart then return "" end
    local depth = 0
    for i = braceStart, #raw do
        local ch = raw:sub(i, i)
        if ch == "{" then depth = depth + 1
        elseif ch == "}" then
            depth = depth - 1
            if depth == 0 then
                return raw:sub(braceStart, i)
            end
        end
    end
    return ""
end

local function drumVerificationBackendOk(drumSection, backendKey)
    local sub = extractJsonSection(drumSection, backendKey)
    if sub == "" then return false end
    return sub:match('"status"%s*:%s*"([^"]+)"') == "ok"
end

local function componentVerificationFailed(raw, cid)
    local compSection = extractJsonSection(raw, "component_verification")
    if compSection == "" then return false end
    local sub = extractJsonSection(compSection, cid)
    if sub == "" then return false end
    return sub:match('"status"%s*:%s*"([^"]+)"') == "failed"
end

local function readEnvKv(path)
    local kv = {}
    local f = io.open(path, "rb")
    if not f then return nil end
    local text = f:read(65536) or ""
    f:close()
    for line in text:gmatch("[^\r\n]+") do
        local k, v = line:match("^([^=]+)=(.*)$")
        if k then kv[k] = v end
    end
    return kv
end

local COMPONENT_ASSET_SPECS = {
    normal_stems = {
        { name = "955717e8-8726e21a.th", size = 84141911, kind = "zip" },
        { name = "htdemucs.yaml", size = 21, kind = "yaml" },
    },
    drum_separation = {
        { name = "aufr33-jarredou_DrumSep_model_mdx23c_ep_141_sdr_10.8059.ckpt", size = 437652699, kind = "zip" },
        { name = "aufr33-jarredou_DrumSep_model_mdx23c_ep_141_sdr_10.8059.yaml", size = 2417, kind = "yaml" },
    },
    vocals_hq = {
        { name = "model_bs_roformer_ep_317_sdr_12.9755.ckpt", size = 639331213, kind = "zip" },
        { name = "model_bs_roformer_ep_317_sdr_12.9755.yaml", size = 2273, kind = "yaml" },
    },
    vocal_dereverb = {
        { name = "model_bs_roformer_ep_317_sdr_12.9755.ckpt", size = 639331213, kind = "zip" },
        { name = "model_bs_roformer_ep_317_sdr_12.9755.yaml", size = 2273, kind = "yaml" },
        { name = "Reverb_HQ_By_FoxJoy.onnx", size = 66780123, kind = "onnx" },
    },
}

function M.getComponentReadiness(component)
    local cid = (component and component ~= "") and component or "normal_stems"
    local isMandatory = (cid == "normal_stems")
    local now = os.time()
    if componentReadinessCache and (now - (componentReadinessCache.at or 0)) <= 1 and componentReadinessCache.byId[cid] then
        return componentReadinessCache.byId[cid]
    end

    local isWin = (C.OS == "Windows")
    local runtime = M.getRuntimePaths(isWin)
    if not runtime or not runtime.runtimeState then
        return { mandatory = isMandatory, selected = isMandatory, installed = false, verified = false, ready = false, reason = "runtime_unavailable" }
    end
    local sep = C.PATH_SEP or package.config:sub(1, 1)
    local runtimeBase = runtime.base or runtime.runtimeBase or (runtime.runtimeState:gsub("[/\\]state$", ""))
    local statePath = runtime.runtimeState .. sep .. "components.json"
    local f = io.open(statePath, "rb")
    local hasComponentsJson = (f ~= nil)
    local raw = ""
    if f then
        raw = f:read(65536) or ""
        f:close()
    end

    local venvRel = isWin and (".venv" .. sep .. "Scripts" .. sep .. "python.exe") or (".venv" .. sep .. "bin" .. sep .. "python")
    local mainPython = runtimeBase .. sep .. venvRel
    local mainPythonOk = fileExists(mainPython)
        or (type(C.getPythonPath) == "function" and (C.getPythonPath() or "") ~= "" and fileExists(C.getPythonPath()))

    local bootstrapEnv = readEnvKv(runtime.runtimeState .. sep .. "bootstrap.env")
    local readyEnv = readEnvKv(runtime.runtimeState .. sep .. "ready_to_go.env")
    local bootstrapOk = true
    if bootstrapEnv then
        if bootstrapEnv.STATUS and bootstrapEnv.STATUS ~= "ok" then
            bootstrapOk = false
        elseif bootstrapEnv.PYTHON_PATH == "" then
            bootstrapOk = false
        end
    end

    -- macOS without components.json retains native/legacy availability while still
    -- verifying Normal Stems runtime presence. Windows keeps that for Normal Stems
    -- only: optional workflows there are checked against their real files below.
    if C.OS ~= "Linux" and not hasComponentsJson and (isMandatory or not isWin) then
        if isMandatory then
            local hasLegacyRuntime = mainPythonOk and bootstrapOk
            return {
                mandatory = true,
                selected = true,
                installed = mainPythonOk,
                verified = hasLegacyRuntime,
                ready = hasLegacyRuntime,
                reason = hasLegacyRuntime and "ready" or (mainPythonOk and "runtime_unverified" or "runtime_missing"),
            }
        end
        return { mandatory = false, selected = true, installed = true, verified = true, ready = true, reason = "platform_legacy" }
    end

    if not hasComponentsJson then
        local hasLegacy = (readyEnv ~= nil) or (bootstrapEnv ~= nil)
        if not hasLegacy then
            return {
                mandatory = isMandatory,
                selected = isMandatory,
                installed = false,
                verified = false,
                ready = false,
                reason = isMandatory and (mainPythonOk and "runtime_unverified" or "runtime_missing") or "components_state_missing",
            }
        end
    end

    local selectedRaw = raw:match('"selected"%s*:%s*%[([^%]]*)%]') or ""
    local selectedMap = { normal_stems = true }
    for entryCid in selectedRaw:gmatch('"([^"]+)"') do
        selectedMap[entryCid] = true
    end

    local envModelDir = os.getenv("AUDIO_SEPARATOR_MODEL_DIR")
    local modelDir = (envModelDir and envModelDir ~= "" and envModelDir)
        or (type(C.getDefaultModelCacheDir) == "function" and C.getDefaultModelCacheDir())
        or (runtimeBase .. sep .. "models")
    local function checkComponentModels(targetCid)
        local specs = COMPONENT_ASSET_SPECS[targetCid] or {}
        for _, spec in ipairs(specs) do
            local st = inspectAssetFile(modelDir .. sep .. spec.name, spec.size, spec.kind)
            if st == "corrupt" then
                return false, "model_corrupt"
            elseif st ~= "ok" then
                return false, "models_missing"
            end
        end
        return true, nil
    end

    local isAppleSilicon = (C.OS == "macOS") and (C.ARCH == "arm64" or C.ARCH == "aarch64")
    local drumSection = extractJsonSection(raw, "drum_verification")
    local drumRocmPy = runtimeBase .. sep .. ".venv-drumsep-rocm" .. sep .. (isWin and "Scripts\\python.exe" or "bin/python")
    local drumCpuPy = runtimeBase .. sep .. ".venv-drumsep" .. sep .. (isWin and "Scripts\\python.exe" or "bin/python")
    local drumCudaPy = runtimeBase .. sep .. ".venv-drumsep-cuda" .. sep .. (isWin and "Scripts\\python.exe" or "bin/python")
    local drumDmlPy = runtimeBase .. sep .. ".venv-drumsep-directml" .. sep .. "Scripts\\python.exe"
    local drumInstalled = (isAppleSilicon and mainPythonOk)
        or fileExists(drumRocmPy) or fileExists(drumCpuPy)
        or ((C.OS == "Linux" or isWin) and fileExists(drumCudaPy))
        or (isWin and fileExists(drumDmlPy))

    local function drumVerified()
        if isAppleSilicon then
            if not mainPythonOk then return false end
            local mpsOk = drumVerificationBackendOk(drumSection, "mps")
            -- Both use the same runtime, and MPS is only verified when the CPU works too.
            local cpuOk = mpsOk or drumVerificationBackendOk(drumSection, "cpu")
            if mpsOk or cpuOk then
                return true, { mps = mpsOk, cpu = cpuOk }
            end
            return false
        end
        if C.OS == "Linux" then
            local helper = (C.script_path or "") .. "_internal/stemwerk_component_setup.py"
            if not fileExists(mainPython) or not fileExists(helper) then return false end
            local cache = os.getenv("AUDIO_SEPARATOR_MODEL_DIR")
            if not cache or cache == "" then cache = modelDir end
            -- A full identity walks the installed metadata. Keep that process
            -- off the normal frame loop and refresh immediately on dispatch.
            if drumReadinessCache and drumReadinessCache.raw == raw
                and drumReadinessCache.cache == cache and drumReadinessCache.python == mainPython
                and now - drumReadinessCache.at < 30 then
                return next(drumReadinessCache.ready) ~= nil, drumReadinessCache.ready
            end
            local args = {mainPython, "-I", "-B", helper, "drum-status", "--base", runtimeBase, "--models", cache}
            for i, arg in ipairs(args) do args[i] = commandQuote(arg) end
            local rc, out = execCommandWithOutput(table.concat(args, " "), 4000)
            local ready = {}
            if rc == 0 then
                for backend in tostring(out or ""):gmatch("%S+") do
                    if backend == "cpu" or backend == "rocm" or backend == "cuda" then
                        ready[backend] = true
                    end
                end
            end
            drumReadinessCache = { raw = raw, cache = cache, python = mainPython, at = now, ready = ready }
            return next(ready) ~= nil, ready
        end
        if isWin and ((drumVerificationBackendOk(drumSection, "directml") and fileExists(drumDmlPy))
                or (drumVerificationBackendOk(drumSection, "cuda") and fileExists(drumCudaPy))) then
            return true
        end
        return (drumVerificationBackendOk(drumSection, "rocm") and fileExists(drumRocmPy))
            or (drumVerificationBackendOk(drumSection, "cpu") and (fileExists(drumCpuPy) or fileExists(drumRocmPy)))
    end

    local function evalComponent(targetCid)
        local mandatoryFlag = (targetCid == "normal_stems")
        local isSelected = (not hasComponentsJson) or (selectedMap[targetCid] == true)
        if hasComponentsJson and not isSelected then
            return { mandatory = mandatoryFlag, selected = false, installed = false, verified = false, ready = false, reason = "component_not_selected" }
        end
        if (C.OS ~= "Linux" or targetCid ~= "drum_separation") and componentVerificationFailed(raw, targetCid) then
            return { mandatory = mandatoryFlag, selected = isSelected, installed = mainPythonOk, verified = false, ready = false, reason = "verification_failed" }
        end
        if targetCid == "normal_stems" then
            if not mainPythonOk then
                return { mandatory = true, selected = true, installed = false, verified = false, ready = false, reason = "runtime_missing" }
            end
            if not bootstrapOk then
                return { mandatory = true, selected = true, installed = true, verified = false, ready = false, reason = "runtime_unverified" }
            end
            local modelsOk, modelReason = checkComponentModels("normal_stems")
            if not modelsOk then
                return { mandatory = true, selected = true, installed = true, verified = false, ready = false, reason = modelReason }
            end
            return { mandatory = true, selected = true, installed = true, verified = true, ready = true, reason = "ready" }
        elseif targetCid == "drum_separation" then
            local modelsOk, modelReason = checkComponentModels("drum_separation")
            if not modelsOk then
                return { mandatory = false, selected = isSelected, installed = drumInstalled, verified = false, ready = false, reason = modelReason }
            end
            if hasComponentsJson then
                local verified, backends = drumVerified()
                if not verified then
                    return { mandatory = false, selected = isSelected, installed = drumInstalled, verified = false, ready = false, reason = "runtime_unverified" }
                end
                return { mandatory = false, selected = isSelected, installed = true, verified = true,
                    ready = true, reason = "ready", backends = backends }
            elseif not drumInstalled then
                return { mandatory = false, selected = isSelected, installed = false, verified = false, ready = false, reason = "runtime_missing" }
            end
            return { mandatory = false, selected = isSelected, installed = true, verified = true, ready = true, reason = "ready" }
        elseif targetCid == "vocals_hq" or targetCid == "vocal_dereverb" then
            local modelsOk, modelReason = checkComponentModels(targetCid)
            if not modelsOk then
                return { mandatory = false, selected = isSelected, installed = mainPythonOk, verified = false, ready = false, reason = modelReason }
            end
            if not mainPythonOk or not bootstrapOk then
                return { mandatory = false, selected = isSelected, installed = mainPythonOk, verified = false, ready = false, reason = mainPythonOk and "runtime_unverified" or "runtime_missing" }
            end
            return { mandatory = false, selected = isSelected, installed = true, verified = true, ready = true, reason = "ready" }
        end
        return { mandatory = false, selected = isSelected, installed = true, verified = true, ready = true, reason = "unknown" }
    end

    if not componentReadinessCache or now - (componentReadinessCache.at or 0) > 1 then
        componentReadinessCache = { at = now, byId = {} }
    end
    local result = evalComponent(cid)
    componentReadinessCache.byId[cid] = result
    return result
end

function M.componentAllowed(component)
    return M.getComponentReadiness(component).ready == true
end

function M.resolveRuntimePythonPath()
    local verified = resolveVerifiedCapabilitiesPython()
    if verified then return verified end
    local runtime = M.getRuntimePaths(isWindowsPlatform())
    if isWindowsPlatform() then
        return resolveWindowsPythonPath(runtime)
    elseif supportsInReaperSetup() then
        return resolveNonWindowsPythonPath(runtime)
    end
    return nil
end

function M.verifyDependenciesReadyForProcessing()
    local windowsReadOnly = isWindowsPlatform()
    if not windowsReadOnly and not supportsInReaperSetup() then
        showUnsupportedSetupPlatform()
        return false
    end
    local state = getDepState()
    if state and state.state == "ok" then
        return true
    end

    local caps = M.readCapabilities(windowsReadOnly)
    if caps and caps.kv and caps.kv.VERIFICATION == "ok" and (caps.kv.BOOTSTRAP_STATUS == "" or caps.kv.BOOTSTRAP_STATUS == "ok") then
        local pyOk = (caps.kv.PYTHON_PATH and caps.kv.PYTHON_PATH ~= "" and fileExists(caps.kv.PYTHON_PATH)) or false
        local ffOk = (caps.kv.FFMPEG_PATH and caps.kv.FFMPEG_PATH ~= "" and fileExists(caps.kv.FFMPEG_PATH)) or false
        if pyOk and ffOk then
            if not windowsReadOnly and type(C.setPythonPath) == "function" then
                C.setPythonPath(caps.kv.PYTHON_PATH)
            end
            if not windowsReadOnly and type(C.setExtStateValue) == "function" then
                C.setExtStateValue("ffmpegPath", caps.kv.FFMPEG_PATH)
            end
            if not windowsReadOnly then setDepState("ok") end
            return true
        end
    end

    local runtime = M.getRuntimePaths(windowsReadOnly)
    local pythonPath
    if windowsReadOnly then
        pythonPath = resolveWindowsPythonPath(runtime)
    else
        pythonPath = resolveNonWindowsPythonPath(runtime)
    end
    if not windowsReadOnly and pythonPath and pythonPath ~= "" and type(C.setPythonPath) == "function" then
        C.setPythonPath(pythonPath)
    end

    local pythonOk = M.isPythonAvailable(pythonPath)
    local ffmpegOk = false
    if type(C.canRunFfmpeg) == "function" then
        local ffmpegPath = resolveWindowsFfmpegPath(runtime, windowsReadOnly)
        if ffmpegPath and ffmpegPath ~= "" then
            ffmpegOk = C.canRunFfmpeg(ffmpegPath)
        else
            ffmpegOk = C.canRunFfmpeg()
        end
        if not ffmpegOk and ffmpegPath and ffmpegPath ~= "" then
            ffmpegOk = canRunCommand(ffmpegPath, " -version", "ffmpeg version", 8000)
        end
    end
    local audioOk = false
    if pythonOk and ffmpegOk then
        audioOk = M.canImportAudioSeparator(pythonPath)
    end
    local runtimeOk = false
    if pythonOk and ffmpegOk and audioOk then
        runtimeOk = select(1, M.verifyRuntimeAfterBootstrap())
    end
    if pythonOk and ffmpegOk and audioOk and runtimeOk then
        if not windowsReadOnly then setDepState("ok") end
        return true
    end

    if not windowsReadOnly then setDepState("failed", "processing_runtime_not_ready") end
    if windowsReadOnly then
        showWindowsInstallerRequired()
    elseif type(C.showMessageBox) == "function" then
        C.showMessageBox(
            "The STEMwerk runtime is not installed or is incomplete.\n\nOpen STEMwerk Setup and run Repair before processing.",
            "STEMwerk Setup",
            0
        )
    end
    logExec("processing_runtime_repair_blocked", -1, "PROCESSING_MAY_DOWNLOAD=no")
    return false
end

function M.ensureDependenciesInteractive()
    if isWindowsPlatform() then
        return M.verifyDependenciesReadyForProcessing()
    end
    if not supportsInReaperSetup() then
        showUnsupportedSetupPlatform()
        return false
    end
    local state = getDepState()
    if not state then return false end

    if state.state == "ok" then
        return true
    end
    if state.state == "running" then
        return false
    end
    local helper = getPathHelper()
    if helper then
        local runtime = M.getRuntimePaths()
        local guardPath = helper.getBootstrapGuardPath(runtime.runtimeState, C.PATH_SEP or "/")
        local guard = helper.readEnvFile(guardPath)
        if guard.STATUS == "failed" then
            setDepState("failed", "bootstrap_guard:" .. tostring(guard.REASON or "failed"))
            if type(C.showMessageBox) == "function" then
                C.showMessageBox(
                    "STEMwerk Setup",
                    "Previous bootstrap failed.\n\nReason: " .. tostring(guard.REASON or "unknown") .. "\n\n"
                        .. "Fix the install and run STEMwerk-SETUP.lua manually in REAPER.",
                    0
                )
            end
            return false
        end
    end

    local caps = M.readCapabilities()
    if caps and caps.kv and caps.kv.VERIFICATION == "ok" and (caps.kv.BOOTSTRAP_STATUS == "" or caps.kv.BOOTSTRAP_STATUS == "ok") then
        local pyOk = (caps.kv.PYTHON_PATH and caps.kv.PYTHON_PATH ~= "" and fileExists(caps.kv.PYTHON_PATH)) or false
        local ffOk = (caps.kv.FFMPEG_PATH and caps.kv.FFMPEG_PATH ~= "" and fileExists(caps.kv.FFMPEG_PATH)) or false
        if pyOk and ffOk then
            if type(C.setPythonPath) == "function" then
                C.setPythonPath(caps.kv.PYTHON_PATH)
            end
            if type(C.setExtStateValue) == "function" then
                C.setExtStateValue("ffmpegPath", caps.kv.FFMPEG_PATH)
            end
            setDepState("ok")
            return true
        end
    end

    local runtime = M.getRuntimePaths()
    local canRunFfmpeg = C.canRunFfmpeg
    local pythonPath
    pythonPath = resolveNonWindowsPythonPath(runtime)
    if pythonPath and pythonPath ~= "" and type(C.setPythonPath) == "function" then
        C.setPythonPath(pythonPath)
    end
    local pythonOk = M.isPythonAvailable(pythonPath)
    local ffmpegOk = false
    if type(canRunFfmpeg) == "function" then
        local ffmpegPath = resolveWindowsFfmpegPath(runtime)
        if ffmpegPath and ffmpegPath ~= "" then
            ffmpegOk = canRunFfmpeg(ffmpegPath)
        else
            ffmpegOk = canRunFfmpeg()
        end
        if not ffmpegOk and ffmpegPath and ffmpegPath ~= "" then
            ffmpegOk = canRunCommand(ffmpegPath, " -version", "ffmpeg version", 8000)
        end
    end
    local audioOk = false
    if pythonOk and ffmpegOk then
        audioOk = M.canImportAudioSeparator(pythonPath)
    end

    local runtimeOk, runtimeErrors = M.verifyRuntimeAfterBootstrap()
    if pythonOk and ffmpegOk and audioOk and runtimeOk then
        setDepState("ok")
        return true
    end

    if state.state == "prompt_declined" or state.state == "failed" then
        return false
    end
    if type(C.showMessageBox) ~= "function" then
        return false
    end

    local missing = {}
    if not pythonOk then missing[#missing + 1] = "Python runtime (invalid path or not executable)" end
    if not ffmpegOk then missing[#missing + 1] = "FFmpeg" end
    if pythonOk and ffmpegOk and (not audioOk) then missing[#missing + 1] = "audio_separator/onnxruntime runtime" end
    if runtimeErrors and #runtimeErrors > 0 then
        local hasSamplerate = false
        local hasCore = false
        for _, err in ipairs(runtimeErrors) do
            if err == "samplerate_missing" then hasSamplerate = true end
            if err == "stemwerk_core_missing" then hasCore = true end
            if err == "torch_too_new_for_demucs" then
                missing[#missing + 1] = "Unsupported Torch runtime detected. STEMwerk requires the pinned Torch stack for Demucs/audio-separator 0.23. Run Repair/Rebuild to restore the supported runtime."
            end
            if err == "torchaudio_missing_for_demucs" then
                missing[#missing + 1] = "Incomplete Torch runtime detected: torchaudio is missing. Run Repair/Rebuild to restore the supported runtime."
            end
            if err == "numpy_numba_runtime_probe_failed" then
                missing[#missing + 1] = "NumPy/Numba runtime compatibility check failed; run Rebuild venv or Repair"
            end
        end
        if hasSamplerate then missing[#missing + 1] = "samplerate runtime" end
        if hasCore then missing[#missing + 1] = "stemwerk_core runtime" end
    end

    local runtime = M.getRuntimePaths()
    if runtime.rejectedOverride then
        -- Issue #137: never offer to create a runtime for a refused saved location.
        if state.prompted then return false end
        state.prompted = true
        setDepState("failed", "runtime_base_rejected")
        logExec("runtime_base_rejected", -1, runtime.rejectedOverride.value)
        C.showMessageBox("STEMwerk Setup", M.runtimeBaseRejectedText(runtime.rejectedOverride), 0)
        return false
    end
    local msg =
        "STEMwerk is missing required runtime components:\n\n- " .. table.concat(missing, "\n- ") ..
        "\n\nSTEMwerk can open setup/repair now and create or repair the runtime at:\n" .. tostring(runtime.base) ..
        "\n\nStart setup now?\n\nYou can also run STEMwerk-SETUP.lua manually from REAPER later."

    if state.prompted then
        return false
    end
    state.prompted = true

    local choice = C.showMessageBox(msg, "STEMwerk Setup", 4)
    if choice ~= 6 then
        setDepState("prompt_declined", "user_declined")
        logExec("bootstrap_prompt_declined", -1, msg)
        return false
    end

    if bootstrapActive() then
        setDepState("running", "bootstrap_already_running")
        return false
    end

    setBootstrapActive(true)
    setDepState("running", "bootstrap_running")
    local bootstrapOk = M.runSetup()
    setBootstrapActive(false)

    -- The component window runs asynchronously. Runtime discovery happens on
    -- the next workflow invocation after the user finishes Setup.
    if bootstrapOk and C.OS == "Linux"
        and fileExists((C.script_path or "") .. "_internal/stemwerk_components.json") then
        setDepState("unknown")
        return false
    end

    if not bootstrapOk then
        setDepState("failed", "setup_failed")
        logExec("bootstrap_failed", -1, "setup_failed")
        return false
    end

    local newPython, newSeparator = refreshRuntimeState()
    if type(C.setPythonPath) == "function" then C.setPythonPath(newPython) end
    if type(C.setSeparatorScript) == "function" then C.setSeparatorScript(newSeparator) end

    if type(C.persistPythonPathFallback) == "function" then
        C.persistPythonPathFallback(newPython)
    else
        M.persistPythonPath(newPython)
    end

    local runtimeOk, errors = M.verifyRuntimeAfterBootstrap()
    if not runtimeOk then
        setDepState("failed", table.concat(errors, ","))
        C.showMessageBox(
            "Automatic setup could not fix everything.\n\n" ..
            "Status: " .. tostring(state.detail or "unknown") .. "\n\n" ..
            "You can rerun repair via:\n  STEMwerk-SETUP.lua\n\n" ..
            "Please check again after that.",
            "STEMwerk Setup",
            0
        )
        return false
    end

    setDepState("ok")
    return true
end

return M
