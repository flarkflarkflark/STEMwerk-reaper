-- @description STEMwerk: Setup (internal)
-- @author flarkAUDIO <flarkaudio@pm.me>
-- @version 2.4.0.1
-- @changelog
--   2026-03-15: Added live Linux setup status window and stricter post-bootstrap verification.
-- @link Repository https://github.com/flarkflarkflark/STEMwerk
--
-- TODO(v2.2.2.3+):
-- - Expand language support beyond EN/NL/DE.
-- - Target additional languages: Chinese, Russian, Spanish, French, Portuguese,
--   Korean, Italian, Finnish, Vietnamese.
-- - Make STEMwerk Setup window multilingual.
-- - Add/use setup language selector.
-- - Persist selected setup language via ExtState("STEMwerk", "language").
-- - Keep main UI, setup UI, support-bundle/status messages, and first-run flow
--   on the same language setting.
-- - Use EN as default/fallback when unset or unknown.

pcall(dofile, (debug.getinfo(1, "S").source:match("@?(.*[/\\])") or "") .. "STEMwerk_Windows_Names.lua")  -- first: paths with "ö" or "ñ"

local EXT_SECTION = "STEMwerk"
local BOOTSTRAP_GUARD_STALE_SECONDS = 600
local BOOTSTRAP_GUARD_STARTUP_GRACE_SECONDS = 8

local function msgBox(title, text, type)
    return reaper.ShowMessageBox(tostring(text), tostring(title), type or 0)
end

local function openActionList()
    if reaper and reaper.Main_OnCommand then
        reaper.Main_OnCommand(40605, 0)
        return true
    end
    msgBox(
        "STEMwerk Setup",
        "Open the REAPER Action List via: Actions -> Show action list",
        0
    )
    return false
end

local function getOS()
    local ros = ""
    if reaper and reaper.GetOS then
        ros = tostring(reaper.GetOS() or "")
    end
    if ros:match("Win") then return "Windows" end
    if ros:match("OSX") or ros:match("macOS") then return "macOS" end
    return "Linux"
end

local OS = getOS()
local PATH_SEP = OS == "Windows" and "\\" or "/"

-- Forward-declare shared helpers before any setup action closures use them.
-- Lua resolves locals lexically at function definition time; without these,
-- early functions such as runSupportBundleAction can accidentally resolve a
-- helper as a global and crash later (for example: global 'fileExists').
local fileExists
local pathExists
local ensureDir
local quoteArg
local execProcess
local trim

local function setupPlatformLabel()
    if OS == "Windows" then return "Windows" end
    if OS == "macOS" then return "macOS" end
    return "Linux"
end

local function getScriptDir()
    local info = debug.getinfo(1, "S")
    return (info and info.source and info.source:match("@?(.*[/\\])")) or ""
end

local RAW_SCRIPT_DIR = getScriptDir()
-- Setup runs in its own ReaScript process, so it cannot rely on STEMwerk.lua
-- having populated an architecture global first.  Resolve the host fact via
-- the existing shared system helper; isIntelMacDksUnsupported() remains the
-- single product-policy predicate used by every Setup UI/dispatch surface.
do
    if OS == "macOS" and tostring(MAC_ARCH or "") == "" then
        local systemOk, systemModule = pcall(dofile, RAW_SCRIPT_DIR .. "STEMwerk_System.lua")
        if systemOk and type(systemModule) == "table" and type(systemModule.getArch) == "function" then
            local archOk, detectedArch = pcall(systemModule.getArch)
            if archOk then
                MAC_ARCH = tostring(detectedArch or "")
            end
        end
    end
end
local PATH_HELPER = nil
local linuxEnvPrefix
local appendLogLine
local helperOk, helperMod = pcall(dofile, RAW_SCRIPT_DIR .. "STEMwerk_Path_Helper.lua")
if helperOk and type(helperMod) == "table" then
    PATH_HELPER = helperMod
end
local INSTALL = PATH_HELPER and PATH_HELPER.resolveInstallRoot(RAW_SCRIPT_DIR, { os = OS }) or {
    ok = true,
    root = RAW_SCRIPT_DIR,
    actual = RAW_SCRIPT_DIR,
    scriptsDir = RAW_SCRIPT_DIR,
    canonicalMismatch = false,
    canonical = "",
}

local SETUP_VERSION = PATH_HELPER and PATH_HELPER.resolveVersion(RAW_SCRIPT_DIR) or ""

local function setupWindowTitle(platformLabel)
    local title = "STEMwerk Setup"
    if platformLabel and platformLabel ~= "" then
        title = title .. " [" .. tostring(platformLabel) .. "]"
    end
    if SETUP_VERSION ~= "" then
        title = title .. " (v" .. SETUP_VERSION .. ")"
    end
    return title
end

local function warnInstallMismatch()
    if not INSTALL.ok then
        return
    end
    if not INSTALL.canonicalMismatch or INSTALL.canonical == "" then
        return
    end
    msgBox(
        "STEMwerk Setup",
        "STEMwerk is not installed in the canonical REAPER Scripts path.\n\n"
            .. "Preferred:\n" .. tostring(INSTALL.canonical or "(unknown)") .. "\n\n"
            .. "Current runtime install:\n" .. tostring(INSTALL.root or RAW_SCRIPT_DIR) .. "\n\n"
            .. "Setup uses this actual location for bootstrap resolution.",
        0
    )
end

if not INSTALL.ok then
    msgBox(
        "STEMwerk Setup",
        "STEMwerk runtime location could not be resolved.\n\nReinstall STEMwerk and run STEMwerk-SETUP.lua from REAPER.",
        0
    )
    return
end

local INSTALL_ROOT = INSTALL.root or RAW_SCRIPT_DIR
local SCRIPT_DIR = INSTALL.scriptsDir or RAW_SCRIPT_DIR
warnInstallMismatch()

local function resolveSetupScriptsDir()
    if SCRIPT_DIR and SCRIPT_DIR ~= "" then
        return SCRIPT_DIR
    end
    local info = debug.getinfo(1, "S")
    local source = (info and info.source) or ""
    local currentPath = source:match("^@(.*)$") or source:match("^(.*)$") or ""
    local currentDir = currentPath:match("^(.*[/\\])") or ""
    if currentDir == "" then
        local _, actionPath = reaper.get_action_context()
        currentDir = (actionPath and actionPath:match("^(.*[/\\])")) or ""
    end
    local setupDir = currentDir
    if setupDir:match("[/\\]_internal[/\\]$") then
        setupDir = setupDir:gsub("[/\\]_internal[/\\]$", PATH_SEP)
    end
    return setupDir
end

local function normalizePlatformPath(path, preserveTrailing)
    local value = tostring(path or "")
    if value == "" then return "" end
    if OS == "Windows" and PATH_HELPER and PATH_HELPER.normalizeWindowsPath then
        return PATH_HELPER.normalizeWindowsPath(value, { preserveTrailing = preserveTrailing == true })
    end
    if preserveTrailing then
        return value
    end
    return value:gsub(OS == "Windows" and "[/\\]+$" or "/+$", "")
end

local function launchMainStemwerkScript()
    local scriptsDir = resolveSetupScriptsDir()
    local mainScript = tostring(scriptsDir or "") .. "STEMwerk.lua"
    local exists = false
    do
        local f = io.open(mainScript, "r")
        if f then
            f:close()
            exists = true
        end
    end
    if not exists then
        msgBox(
            "STEMwerk Setup",
            "Could not find main script:\n\n" .. tostring(mainScript) .. "\n\nRun STEMwerk.lua manually from the REAPER Action List.",
            0
        )
        return false
    end
    local ok, err = pcall(dofile, mainScript)
    if not ok then
        msgBox(
            "STEMwerk Setup",
            "Could not open STEMwerk.lua automatically.\n\nError:\n" .. tostring(err) .. "\n\nRun STEMwerk.lua manually from the REAPER Action List.",
            0
        )
        return false
    end
    return true
end

local function runSupportBundleAction(embedded)
    local scriptsDir = resolveSetupScriptsDir()
    local supportScript = tostring(scriptsDir or "") .. "STEMwerk_Save_Support_Bundle.lua"
    if not fileExists(supportScript) then
        msgBox(
            "STEMwerk Setup",
            "Missing support bundle script:\n\n" .. tostring(supportScript) .. "\n\nReinstall STEMwerk.",
            0
        )
        return false
    end
    local action, loadError = loadfile(supportScript)
    local ok, err
    if action then
        ok, err = pcall(action, embedded)
    else
        err = loadError
    end
    if not ok then
        msgBox(
            "STEMwerk Setup",
            "Could not create the STEMwerk support bundle.\n\nError:\n" .. tostring(err),
            0
        )
        return false
    end
    return true
end

local function runSetFfmpegPathAction()
    local scriptsDir = resolveSetupScriptsDir()
    local ffmpegScript = tostring(scriptsDir or "") .. "STEMwerk_Set_FFmpegPath.lua"
    if not fileExists(ffmpegScript) then
        msgBox(
            "STEMwerk Setup",
            "Missing FFmpeg path script:\n\n" .. tostring(ffmpegScript) .. "\n\nReinstall STEMwerk.",
            0
        )
        return false
    end
    local ok, err = pcall(dofile, ffmpegScript)
    if not ok then
        msgBox(
            "STEMwerk Setup",
            "Could not open FFmpeg path setup.\n\nError:\n" .. tostring(err),
            0
        )
        return false
    end
    return true
end

function quoteWindowsArg(s)
    if s == nil then return nil end
    s = tostring(s)
    if s:find("%z") or s:find("[\r\n]") then return nil end
    local quote = s == "" or s:find("%s") or s:find('["&%%%^%(%)!;,=\'$`<>|]')
        or s:find("\\$") or s:find("[\128-\255]")
    if not quote then return s end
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

quoteArg = function(s)
    if OS == "Windows" then return quoteWindowsArg(s) end
    s = tostring(s)
    if s:find('"') then
        s = s:gsub('"', '\\"')
    end
    if s:find("%s") then
        return '"' .. s .. '"'
    end
    return s
end

local function parseExecProcessResult(result)
    if type(result) ~= "string" then
        return nil, ""
    end
    local firstLine, rest = result:match("^([^\r\n]*)\r?\n?(.*)$")
    local rc = tonumber(firstLine)
    if rc == nil then
        return nil, result
    end
    return rc, rest or ""
end

local function exec(cmd, timeoutMs)
    timeoutMs = timeoutMs or 1200000
    if reaper and reaper.ExecProcess then
        local rc, out = parseExecProcessResult(reaper.ExecProcess(cmd, timeoutMs))
        return tonumber(rc) or -1, out or ""
    end
    local ok = os.execute(cmd)
    return (ok == true or ok == 0) and 0 or 1, ""
end

-- POSIX execution boundary for Optional Models, Setup launch and desktop opening.
-- Only constant programs are accepted by callers. Values cross both ExecProcess's
-- quote grouping and a real shell as inert data; printf decodes octal exactly once.
function setupPosixArgvCommand(script, args)
    if type(args) ~= "table" or #args == 0 then return nil end
    local parts = {}
    for _, value in ipairs(args) do
        if type(value) ~= "string" or value:find("%z") then return nil end
        if value == "" then
            parts[#parts + 1] = '""'
        elseif not value:find("[^A-Za-z0-9_./:=+, %-]") then
            parts[#parts + 1] = value:find(" ", 1, true) and ('"' .. value .. '"') or value
        else
            local encoded = value:gsub(".", function(c) return string.format("\\0%03o", c:byte()) end)
            parts[#parts + 1] = setupDeleteExecArg(encoded)
        end
    end
    -- Rotate each decoded argument to the tail; the sentinel retains trailing LF.
    local decoder = 'n=$#; while [ "$n" -gt 0 ]; do p=$(printf "%bX" "$1"); p=${p%X}; shift; set -- "$@" "$p"; n=$((n-1)); done; '
    local program = setupDeleteExecArg(decoder .. script)
    if not program then return nil end
    return "/bin/sh -c " .. program .. " sh " .. table.concat(parts, " ")
end

function setupPosixCapture(command, timeoutMs)
    if type(command) ~= "string" or command == "" or command:find("%z") then return -1, "" end
    if reaper and reaper.ExecProcess then
        local ok, result = pcall(reaper.ExecProcess, command, timeoutMs or 5000)
        if not ok then return -1, "" end
        local rc, out = parseExecProcessResult(result)
        return rc or -1, out
    end
    -- Choose this backend only when the native API is absent, never after dispatch.
    local ok, h = pcall(io.popen, command .. ' 2>&1; r=$?; printf "\\nSTEMWERK_POSIX_RC=%s\\n" "$r"')
    if not ok or not h then return -1, "" end
    local readOk, content = pcall(h.read, h, "*a")
    local closeOk, status = pcall(h.close, h)
    if not readOk or not closeOk then return -1, "" end
    local out, rc = (content or ""):match("^(.*)\nSTEMWERK_POSIX_RC=(%d+)\n$")
    if not rc or (status ~= true and tonumber(rc) == 0) then return -1, out or "" end
    return tonumber(rc), out
end

function setupPosixLaunch(command, timeoutMs)
    local rc, out = setupPosixCapture(command, timeoutMs)
    return rc == 0 and out == "launched", rc
end

-- Start a long-running worker in the background and record its pid.
-- reaper.ExecProcess on Linux does NOT run a shell: it only splits the command
-- line on spaces and quotes, so "... </dev/null >log 2>&1 & echo $! > pid" reaches
-- the worker as plain arguments, the worker runs in the foreground and
-- ExecProcess waits for it (and terminates it when the timeout runs out, 20 s for
-- the old callers). The shell operators therefore live inside ONE constant
-- script handed to /bin/sh -c; the log, the pid file and the worker argv are
-- positional arguments ($1, $2, then "$@"), so no path is ever re-parsed by a
-- shell. workerArgv is a table of literal arguments (program first); every
-- element travels through setupPosixArgvCommand, byte-exact on both ExecProcess
-- and a real shell. Returns at once (the script ends right after the "&") and
-- the worker keeps running. appendLog selects ">>" instead of ">".
-- nil = an argument cannot be transported (refuse before any dispatch).
function setupBackgroundCommand(workerArgv, logFile, pidFile, appendLog)
    local redirect = appendLog and ">>" or ">"
    local argv = { logFile, pidFile }
    for _, value in ipairs(workerArgv or {}) do
        argv[#argv + 1] = value
    end
    return setupPosixArgvCommand('l=$1; p=$2; shift 2; "$@" </dev/null ' .. redirect .. '"$l" 2>&1 & echo $! > "$p"', argv)
end

local function execCapture(cmd, timeoutMs)
    local rc, out = exec(cmd, timeoutMs or 20000)
    out = out or ""
    if out ~= "" then
        return rc, out
    end
    if OS ~= "Windows" then
        local h = io.popen(cmd .. " 2>&1")
        if h then
            local content = h:read("*a") or ""
            local ok, _, code = h:close()
            if ok == true then
                rc = 0
            elseif type(code) == "number" then
                rc = code
            end
            return rc, content
        end
    end
    return rc, out
end

execProcess = function(cmd, timeoutMs)
    return execCapture(cmd, timeoutMs or 20000)
end

local function probeOutputHasUsefulDevices(out)
    if not out or out == "" then return false end
    if out:find("STEMWERK_CUDA_DEVICE\t", 1, true) then return true end
    if out:find("STEMWERK_DML_DEVICE\t", 1, true) then return true end
    if out:find("STEMWERK_MPS_DEVICE\t", 1, true) then return true end
    if out:find("STEMWERK_SELECTED_DEVICE\tcuda:", 1, true) then return true end
    if out:find("STEMWERK_SELECTED_DEVICE\tdirectml", 1, true) then return true end
    if out:find("STEMWERK_SELECTED_DEVICE\tmps", 1, true) then return true end
    if out:match('"cuda_available"%s*:%s*true') then return true end
    if out:match('"cuda_count"%s*:%s*[1-9]%d*') then return true end
    if out:match('"directml_possible"%s*:%s*true') then return true end
    if out:match('"mps_available"%s*:%s*true') then return true end
    return false
end

local function directRuntimeDeviceProbe(pythonPath)
    if not pythonPath or pythonPath == "" or not fileExists(pythonPath) then
        return nil, nil
    end

    local py = "exec(\"\\nimport json, importlib.util\\nenv = {}\\ntry:\\n    import torch\\n    env['torch'] = getattr(torch, '__version__', '')\\n    env['cuda_available'] = bool(torch.cuda.is_available())\\n    env['cuda_count'] = int(torch.cuda.device_count()) if env['cuda_available'] else 0\\n    env['cuda_names'] = [torch.cuda.get_device_name(i) for i in range(env['cuda_count'])] if env['cuda_available'] else []\\n    try:\\n        env['mps_available'] = bool(getattr(torch.backends, 'mps', None) is not None and torch.backends.mps.is_available())\\n    except Exception:\\n        env['mps_available'] = False\\nexcept Exception as e:\\n    env['torch_error'] = str(e)\\n    env['cuda_available'] = False\\n    env['cuda_count'] = 0\\n    env['cuda_names'] = []\\n    env['mps_available'] = False\\nenv['directml_possible'] = importlib.util.find_spec('torch_directml') is not None\\nprint('STEMWERK_ENV_JSON ' + json.dumps(env, ensure_ascii=False))\\nfor i, n in enumerate(env.get('cuda_names', [])):\\n    print(f'STEMWERK_CUDA_DEVICE\\\\tcuda:{i}\\\\t{n}')\\nif env.get('mps_available'):\\n    print('STEMWERK_MPS_DEVICE\\\\tmps\\\\tApple MPS')\\nif env.get('directml_possible'):\\n    try:\\n        import torch_directml\\n        c = torch_directml.device_count()\\n        for i in range(c):\\n            print(f'STEMWERK_DML_DEVICE\\\\tdirectml:{i}\\\\tDirectML GPU {i}')\\n        if c == 1:\\n            print('STEMWERK_DML_ALIAS\\\\tdirectml\\\\tdirectml:0')\\n    except Exception:\\n        pass\\n\")"

    local prefix = linuxEnvPrefix()
    local quotedPython = quoteArg(pythonPath)
    local quotedPy = quoteArg(py)
    if not (quotedPython and quotedPy) then return nil, nil end
    local cmd = prefix .. quoteArg(pythonPath) .. " -B -c " .. quoteArg(py)
    local rc, out = execCapture(cmd, 30000)
    out = out or ""
    if out ~= "" then
        return out, rc
    end
    return nil, rc
end

fileExists = function(path)
    if not path or path == "" then return false end
    local f = io.open(path, "r")
    if f then f:close(); return true end
    return false
end

pathExists = function(path)
    if not path or path == "" then return false end
    local ok = os.rename(path, path)
    if ok then return true end
    local f = io.open(path, "r")
    if f then
        f:close()
        return true
    end
    return false
end

ensureDir = function(path)
    if type(path) ~= "string" or path == "" or path:find("%z") then return false end
    if OS == "Windows" and path:find("[\r\n]") then return false end
    if setupDirectoryExists(path) then return true end
    if OS == "Windows" then
        if not (reaper and reaper.RecursiveCreateDirectory) then return false end
        local ok, result = pcall(reaper.RecursiveCreateDirectory, path, 0)
        return ok and type(result) == "number" and result > 0 and setupDirectoryExists(path)
    end
    if reaper and reaper.RecursiveCreateDirectory then
        local ok, result = pcall(reaper.RecursiveCreateDirectory, path, 0)
        -- REAPER returns a positive integer on success, zero on failure (not a boolean).
        return ok and type(result) == "number" and result > 0 and setupDirectoryExists(path)
    end
    local rc, out = setupPosixFilesystemCapture(
        'case "$1" in /*) ;; *) set -- "./$1";; esac; mkdir -p -- "$1" && [ -d "$1" ] && printf directory', path, 5000)
    return rc == 0 and out == "directory" and setupDirectoryExists(path)
end

local function ensureWritableDir(path)
    if not ensureDir(path) then return false end
    if OS == "Windows" then
        local f = io.open(path .. PATH_SEP .. ".stemwerk_write_test", "w")
        if not f then return false end
        local wrote, closed = f:write("ok"), f:close()
        local removed = os.remove(path .. PATH_SEP .. ".stemwerk_write_test")
        return wrote ~= nil and closed ~= nil and removed ~= nil
    end
    -- mkdir is exclusive for this probe: never open an existing file or symlink.
    local probe = path .. PATH_SEP .. ".stemwerk_write_test_" .. tostring({}):gsub("[^%w]", "")
    local rc, out = setupPosixFilesystemCapture(
        'case "$1" in /*) ;; *) set -- "./$1";; esac; mkdir -- "$1" && printf created', probe, 5000)
    if rc ~= 0 or out ~= "created" then return false end
    local testPath = probe .. PATH_SEP .. "write"
    local f = io.open(testPath, "w")
    if not f then os.remove(probe); return false end
    local wrote = f:write("ok")
    local closed = f:close()
    local removed = os.remove(testPath)
    local removedDir = os.remove(probe)
    return wrote ~= nil and closed ~= nil and removed ~= nil and removedDir ~= nil
end

-- Filesystem-only execution contract. Select the backend before dispatch, never retry
-- an empty/failed/ambiguous acknowledgement. The shell program is constant at each call;
-- paths are positional data. ExecProcess and a shell have different argument grammars.
-- Globals avoid adding active locals to the Setup application chunk.
function setupPosixFilesystemCapture(script, path, timeoutMs)
    if OS == "Windows" or type(path) ~= "string" or path == "" or path:find("%z") then return -1, "" end
    local pathArg = setupDeleteExecArg(path)
    if reaper and reaper.ExecProcess then
        if not pathArg then
            -- Transport otherwise unrepresentable bytes as ASCII octal data. The
            -- constant decoder preserves trailing newlines using a final sentinel.
            local encoded = path:gsub(".", function(c) return string.format("\\0%03o", c:byte()) end)
            pathArg = setupDeleteExecArg(encoded)
            script = 'p=$(printf "%bX" "$1"); p=${p%X}; set -- "$p"; ' .. script
        end
        local scriptArg = setupDeleteExecArg(script)
        if not pathArg or not scriptArg then return -1, "" end
        local ok, result = pcall(reaper.ExecProcess, "/bin/sh -c " .. scriptArg .. " sh " .. pathArg, timeoutMs or 5000)
        if not ok then return -1, "" end
        local rc, out = parseExecProcessResult(result)
        return rc or -1, out
    end
    -- API-absent/headless fallback only; native REAPER always keeps its timeout
    -- and descriptor contract. Never re-dispatch after an ExecProcess result.
    local function shellArg(value) return "'" .. value:gsub("'", "'\\''") .. "'" end
    local command = "/bin/sh -c " .. shellArg(script) .. " sh " .. shellArg(path)
        .. ' 2>&1; r=$?; printf "\\nSTEMWERK_FS_RC=%s\\n" "$r"'
    local ok, h = pcall(io.popen, command)
    if not ok or not h then return -1, "" end
    local readOk, content = pcall(h.read, h, "*a")
    local closeOk, status = pcall(h.close, h)
    if not readOk or not closeOk then return -1, "" end
    -- LuaJIT's pclose does not expose child exit status; require our own trailer.
    local out, rc = (content or ""):match("^(.*)\nSTEMWERK_FS_RC=(%d+)\n$")
    if not rc or (status ~= true and tonumber(rc) == 0) then return -1, out or "" end
    return tonumber(rc), out
end

function setupDirectoryExists(path)
    if type(path) ~= "string" or path == "" or path:find("%z") then return false end
    -- The "/." postcondition below is inverted on a Windows host.
    if package.config:sub(1, 1) == "\\" then
        return dofile(RAW_SCRIPT_DIR .. "STEMwerk_System.lua").directoryExists(path)
    end
    -- A /.-suffix can be opened only through a directory, never a regular file.
    -- This read-only postcondition needs neither a shell nor a probe write.
    local f = io.open(path .. "/.", "r")
    if f then f:close(); return true end
    -- Read permission is not needed to use a writable/searchable directory.
    -- A failed open is not evidence that an existing object is a regular file.
    if not pathExists(path) then return false end
    local rc, out = setupPosixFilesystemCapture('[ -d "$1" ] && printf directory', path, 4000)
    return rc == 0 and out == "directory"
end


function setupDirectoryCreationFailed(path)
    local text = setupText("setup_directory_creation_failed",
        "Could not create or use the required directory:\n\n<path>\n\nCheck the path and write permissions. Setup stopped.")
    msgBox("STEMwerk Setup", (text:gsub("<path>", function() return tostring(path or "") end)), 16)
    return false
end

function setupPrepareRuntimeDirectories(runtime)
    for _, path in ipairs({runtime.runtimeState, runtime.runtimeLogs}) do
        if not ensureDir(path) then return setupDirectoryCreationFailed(path) end
    end
    return true
end

local function getHome()
    if OS == "Windows" then
        return os.getenv("USERPROFILE") or "C:\\Users\\Default"
    end
    local home = os.getenv("HOME") or "/tmp"
    if home:sub(1, 1) ~= "/" then return home end
    -- Normalize only redundant POSIX HOME spelling, never targets or symlinks.
    -- Leave parent traversal intact so the worker and deletion guards refuse it.
    local parts = {}
    for part in home:gmatch("[^/]+") do
        if part == ".." then return home end
        if part ~= "." then parts[#parts + 1] = part end
    end
    -- Exactly two leading separators have implementation-defined POSIX semantics.
    local prefix = home:sub(1, 2) == "//" and home:sub(3, 3) ~= "/" and "//" or "/"
    return prefix .. table.concat(parts, "/")
end

-- Issue #137: a saved runtimeBase that carries another operating system's
-- signature (a macOS ".../Library/Application Support" home path, a Linux
-- ".../.local/share" home path, a Windows drive/UNC path) can never work here.
-- Only these proven signatures are refused; every other path, including ones
-- that merely contain "Application Support", stays honored. The same rule lives
-- in STEMwerk_Runtime_Setup.lua (M.foreignRuntimeBaseOrigin); keep them equal.
-- Returns the owning OS name of a proven foreign path, otherwise nil.
function setupForeignRuntimeBaseOrigin(osName, path)
    if osName ~= "Windows" and osName ~= "macOS" and osName ~= "Linux" then return nil end
    local p = tostring(path or "")
    if osName ~= "Windows" and (p:match("^%a:[/\\]") or p:match("^\\\\")) then return "Windows" end
    local slashed = p .. "/"
    if osName ~= "macOS" and slashed:match("^/Users/[^/]+/Library/Application Support/") then return "macOS" end
    if osName ~= "Linux" and slashed:match("^/home/[^/]+/%.local/share/") then return "Linux" end
    return nil
end

-- Issue #128: Windows Setup always installs in %LOCALAPPDATA%\STEMwerk. A location saved by an
-- older version can be out of date, or damaged where the user name has a letter such as "ñ".
-- It then holds no runtime while the default one does, so the default one is used.
-- The same rule lives in STEMwerk_Runtime_Setup.lua (M.staleWindowsRuntimeBase); keep them equal.
function setupStaleWindowsRuntimeBase(osName, saved, exists)
    local localAppData = os.getenv("LOCALAPPDATA") or ""
    if osName ~= "Windows" or localAppData == "" or tostring(saved or "") == "" then return false end
    local python = "\\.venv\\Scripts\\python.exe"
    return not exists(tostring(saved):gsub("[/\\]+$", "") .. python) and exists(localAppData .. "\\STEMwerk" .. python)
end

-- Text of the consent dialog shown when the saved runtime location is refused.
function setupRuntimeBaseRejectionPrompt(runtime)
    local rejection = runtime.rejectedOverride
    local function fill(text)
        return (text:gsub("<os>", rejection.os):gsub("<origin>", rejection.origin)
            :gsub("<path>", function() return rejection.value end)
            :gsub("<default>", function() return runtime.base end))
    end
    return fill(setupText("rtbase_foreign_body",
        "The saved STEMwerk runtime location belongs to another operating system and cannot be used on <os>:\n\n  <path>\n\nIt looks like a <origin> location. This usually happens when REAPER settings were copied from, or shared with, another computer."))
        .. "\n\n" .. fill(setupText("rtbase_reset_question",
        "Remove the saved location and use the default location for this computer instead?\n\n  <default>\n\nYes: the saved setting is removed and Setup continues.\nNo: nothing is changed and Setup closes."))
end

local function getRuntimeBase(readOnly)
    local override = reaper and reaper.GetExtState and reaper.GetExtState(EXT_SECTION, "runtimeBase") or ""
    if setupStaleWindowsRuntimeBase(OS, override, function(path)
        local file = io.open(path, "rb")
        if file then file:close() end
        return file ~= nil
    end) then override = "" end
    local rejected = nil
    if override ~= "" then
        local origin = setupForeignRuntimeBaseOrigin(OS, override)
        if not origin then
            local base = normalizePlatformPath(override, false)
            if base == "" or base:find("%z") or (OS ~= "Windows" and pathExists(base) and not setupDirectoryExists(base)) then
                return base, nil, false
            end
            return base
        end
        -- Refused, never rewritten: the saved value is left untouched. The default
        -- below is only reported (no directory is created); the caller decides.
        rejected = { value = override, origin = origin, os = OS }
    end
    local home = getHome()
    local candidates = {}
    if OS == "Windows" then
        local localAppData = os.getenv("LOCALAPPDATA") or ""
        if localAppData ~= "" then
            table.insert(candidates, localAppData .. "\\STEMwerk")
        end
    elseif OS == "macOS" then
        table.insert(candidates, home .. "/Library/Application Support/STEMwerk")
    else
        local xdg = os.getenv("XDG_DATA_HOME") or ""
        if xdg ~= "" then
            table.insert(candidates, xdg .. "/STEMwerk")
        end
        table.insert(candidates, home .. "/.local/share/STEMwerk")
    end
    if rejected then
        return (normalizePlatformPath(candidates[1] or (home .. PATH_SEP .. ".STEMwerk"), false)), rejected
    end
    for _, base in ipairs(candidates) do
        base = normalizePlatformPath(base, false)
        if (readOnly and setupDirectoryExists(base)) or (not readOnly and ensureWritableDir(base)) then
            return base
        end
    end
    local fallback = normalizePlatformPath(candidates[1] or (home .. PATH_SEP .. ".STEMwerk"), false)
    if readOnly then return fallback end
    return fallback, nil, false
end

local function getRuntimePaths(readOnly)
    local rawBase, rejectedOverride, directoryWritable = getRuntimeBase(readOnly)
    local base = normalizePlatformPath(rawBase, false)
    local runtimeRoot = base
    local runtimeState = base .. PATH_SEP .. "state"
    local runtimeLogs = base .. PATH_SEP .. "logs"
    local runtimeCache = base .. PATH_SEP .. "cache"
    local venvDir = base .. PATH_SEP .. ".venv"
    return {
        base = base,
        rejectedOverride = rejectedOverride,
        directoryWritable = directoryWritable,
        runtimeRoot = runtimeRoot,
        runtimeState = runtimeState,
        runtimeLogs = runtimeLogs,
        runtimeCache = runtimeCache,
        venvDir = venvDir,
        venvPython = OS == "Windows" and (venvDir .. "\\Scripts\\python.exe") or (venvDir .. "/bin/python"),
    }
end

if STEMWERK_SETUP_HEADLESS_TEST and type(STEMWERK_SETUP_TEST_HOOKS) == "table" then
    STEMWERK_SETUP_TEST_HOOKS.getRuntimePaths = getRuntimePaths
end

local function getModelCacheDir()
    local home = getHome()
    if OS == "Windows" then
        local localAppData = os.getenv("LOCALAPPDATA") or ""
        if localAppData == "" then localAppData = home .. "\\AppData\\Local" end
        -- A model folder chosen in Windows Setup is recorded here. Lua never deletes models on Windows.
        local f = io.open(localAppData .. "\\STEMwerk\\state\\model_dir.txt", "rb")
        if f then
            local saved = (f:read(4096) or ""):gsub("^\239\187\191", ""):gsub("^%s+", ""):gsub("%s+$", "")
            f:close()
            if saved ~= "" then return normalizePlatformPath(saved, false) end
        end
        return normalizePlatformPath(localAppData .. "\\STEMwerk\\models", false)
    elseif OS == "macOS" then
        return home .. "/Library/Application Support/STEMwerk/models"
    else
        local xdg = os.getenv("XDG_DATA_HOME") or ""
        if xdg ~= "" then
            return xdg .. "/STEMwerk/models"
        end
        return home .. "/.local/share/STEMwerk/models"
    end
end

local setExt
local getExt

I18N = dofile(RAW_SCRIPT_DIR .. "STEMwerk_I18N.lua")
T = I18N.T
UI_CONTROLS = dofile(RAW_SCRIPT_DIR .. "STEMwerk_UI_Controls.lua")
dofile(RAW_SCRIPT_DIR .. "STEMwerk_UI.lua")

SETTINGS = SETTINGS or {
    darkMode = true,
    themePreset = "reaper_native",
    language = "en",
    visualFX = true,
    tooltips = true,
}

GUI = GUI or {
    uiClickedThisFrame = false,
}

local function runtimeLooksPresent(runtime)
    if not runtime or not runtime.base or runtime.base == "" then return false end
    local stateFile = runtime.runtimeState .. PATH_SEP .. "bootstrap.env"
    local capFile = runtime.runtimeState .. PATH_SEP .. "capabilities.env"
    local modelDir = getModelCacheDir()
    if fileExists(runtime.venvPython)
        or pathExists(runtime.venvDir)
        or fileExists(stateFile)
        or fileExists(capFile)
        or pathExists(modelDir) then
        return true
    end
    -- Cached ExtState is supporting evidence only, never authoritative on
    -- its own: a stale pythonPath surviving a real uninstall must not
    -- masquerade as an existing runtime, so it counts only when the
    -- cached file still actually exists. ffmpegPath is excluded from
    -- runtime-presence evidence entirely (existing or not): it is
    -- frequently just a system-wide FFmpeg location found by
    -- resolveUnixFfmpegFallback(), not a STEMwerk-specific artifact, so
    -- even a valid cached ffmpegPath proves nothing about whether
    -- STEMwerk's own runtime was ever installed.
    local cachedPythonPath = getExt("pythonPath")
    if cachedPythonPath ~= "" and fileExists(cachedPythonPath) then
        return true
    end
    return false
end

local function parseStateFile(path)
    local data = {}
    local f = io.open(path, "r")
    if not f then return data end
    for line in f:lines() do
        local key, value = line:match("^([A-Z0-9_]+)%s*=%s*(.*)$")
        if key and value then
            data[key] = value:gsub("^%s+", ""):gsub("%s+$", ""):gsub("\r", "")
        end
    end
    f:close()
    return data
end

setExt = function(key, value)
    if reaper and reaper.SetExtState then
        reaper.SetExtState(EXT_SECTION, key, tostring(value), true)
    end
end

getExt = function(key)
    if reaper and reaper.GetExtState then
        return tostring(reaper.GetExtState(EXT_SECTION, key) or "")
    end
    return ""
end

function loadSetupUiSettings()
    local darkMode = getExt("darkMode")
    if darkMode ~= "" then
        SETTINGS.darkMode = (darkMode == "1")
    end
    local themePreset = getExt("themePreset")
    if themePreset ~= "" then
        SETTINGS.themePreset = normalizeThemePreset(themePreset)
    else
        SETTINGS.themePreset = normalizeThemePreset(SETTINGS.themePreset)
    end
    local language = tostring(getExt("language") or ""):gsub("^%s+", ""):gsub("%s+$", ""):lower()
    if language == "nl" or language == "de" or language == "en" then
        SETTINGS.language = language
    end
    local visualFX = getExt("visualFX")
    if visualFX ~= "" then
        SETTINGS.visualFX = (visualFX == "1")
    end
    local tooltips = getExt("tooltips")
    if tooltips ~= "" then
        SETTINGS.tooltips = (tooltips == "1")
    end
end

saveSettings = function()
    if not reaper or not reaper.SetExtState then
        return
    end
    reaper.SetExtState(EXT_SECTION, "darkMode", SETTINGS.darkMode and "1" or "0", true)
    reaper.SetExtState(EXT_SECTION, "themePreset", tostring(SETTINGS.themePreset or "reaper_native"), true)
    reaper.SetExtState(EXT_SECTION, "language", tostring(SETTINGS.language or "en"), true)
    reaper.SetExtState(EXT_SECTION, "visualFX", SETTINGS.visualFX and "1" or "0", true)
    reaper.SetExtState(EXT_SECTION, "tooltips", SETTINGS.tooltips and "1" or "0", true)
end

function setLanguage(code)
    local lang = tostring(code or "en"):lower()
    if lang ~= "nl" and lang ~= "de" then
        lang = "en"
    end
    SETTINGS.language = lang
    I18N.setLanguage(lang)
    if type(I18N.LANG) == "function" then
        LANG = I18N.LANG()
    end
    saveSettings()
    return true
end

loadSetupUiSettings()
setLanguage(SETTINGS.language)
updateTheme()

trim = function(s)
    if s == nil then return "" end
    local t = tostring(s)
    t = t:gsub("^%s+", "")
    t = t:gsub("%s+$", "")
    return t
end

local function humanizeToken(token)
    local value = trim(token)
    if value == "" then return "" end
    value = value:gsub("_", " ")
    value = value:gsub("%s+", " ")
    value = value:gsub("^%l", string.upper)
    return value
end

local function prettySetupStatus(status)
    local lower = trim(status):lower()
    if lower == "" then return "Unknown" end
    if lower == "ok" then return "Completed" end
    if lower == "running" then return "Running" end
    if lower == "missing_python" then return "Missing Python" end
    if lower == "missing_ffmpeg" then return "Missing FFmpeg" end
    if lower == "deps_failed" then return "Dependency setup failed" end
    if lower == "venv_failed" then return "Virtual environment setup failed" end
    if lower == "pip_failed" then return "Pip setup failed" end
    if lower == "disabled" then return "Disabled" end
    if lower == "failed" then return "Failed" end
    return humanizeToken(status)
end

local function prettySetupReason(reason)
    if not reason or reason == "" then return "" end
    local parts = {}
    local seen = {}
    for raw in tostring(reason):gmatch("[^;]+") do
        local part = trim(raw)
        local lower = part:lower()
        if lower == "python_install_failed" then
            part = "Python install failed"
        elseif lower == "python_not_found" then
            part = "No supported Python found"
        elseif lower == "python_unsupported" or lower == "unsupported_python_version" then
            part = "System Python is unsupported. STEMwerk will use its managed Python runtime for Repair/Rebuild."
        elseif lower == "managed_python_unavailable" then
            part = "STEMwerk could not install its managed Python runtime. Install Python 3.10, 3.11, or 3.12 manually, then run Repair/Rebuild."
        elseif lower == "venv_create_failed" then
            part = "Could not create Python virtual environment"
        elseif lower == "venv_create_failed_missing_ensurepip" or lower == "python_venv_module_missing" then
            part = "Could not create Python virtual environment because Python venv/ensurepip is missing. STEMwerk could not use or install a managed Python runtime. Install python3.12-venv or use the STEMwerk Linux/macOS package with managed runtime, then run Repair/Rebuild."
        elseif lower == "pip_upgrade_failed" then
            part = "Could not upgrade pip/setuptools/wheel"
        elseif lower == "ffmpeg_install_failed" then
            part = "FFmpeg install failed"
        elseif lower == "ffmpeg_path_missing" then
            part = "FFmpeg path is missing"
        elseif lower == "ffmpeg_executable_missing" then
            part = "ffmpeg.exe is missing"
        elseif lower == "ffprobe_executable_missing" then
            part = "ffprobe.exe is missing"
        elseif lower == "ffmpeg_validation_failed" then
            part = "FFmpeg executable validation failed"
        elseif lower == "ffprobe_validation_failed" then
            part = "ffprobe executable validation failed"
        elseif lower == "ffmpeg_not_found" then
            part = "STEMwerk could not find FFmpeg"
        elseif lower == "ffmpeg_not_executable" then
            part = "FFmpeg was found but is not executable"
        elseif lower == "ffmpeg_dependency_failed" then
            part = "FFmpeg could not start because a required macOS library is unavailable"
        elseif lower == "ffmpeg_identity_mismatch" then
            part = "The selected FFmpeg executable did not identify itself as FFmpeg"
        elseif lower == "ffprobe_not_found" then
            part = "FFprobe is missing next to FFmpeg"
        elseif lower == "ffprobe_not_executable" then
            part = "FFprobe was found but is not executable"
        elseif lower == "ffprobe_dependency_failed" then
            part = "FFprobe could not start because a required macOS library is unavailable"
        elseif lower == "ffprobe_identity_mismatch" then
            part = "The selected FFprobe executable did not identify itself as FFprobe"
        elseif lower == "ffmpeg_constructor_failed" then
            part = "FFmpeg failed while the core model downloader was being initialized"
        elseif lower == "core_model_cache_incomplete_after_prefetch" then
            part = "Core model download finished, but the model cache is incomplete"
        elseif lower == "bundled_payload_incomplete_or_corrupt" then
            part = "The bundled macOS recovery payload is incomplete or corrupt"
        elseif lower == "ffmpeg_shim_path" then
            part = "Windows shim FFmpeg path detected (install a real ffmpeg.exe)"
        elseif lower == "stemwerk_core_bundle_incomplete" then
            part = "Bundled stemwerk-core package is incomplete"
        elseif lower == "stemwerk_core_install_failed" then
            part = "stemwerk-core install failed"
        elseif lower == "stemwerk_core_missing" or lower == "stemwerk_core_missing_after_setup" then
            part = "stemwerk-core is missing after setup"
        elseif lower == "audio_separator_install_failed" then
            part = "audio-separator install failed"
        elseif lower == "runtime_policy_mismatch_requires_rebuild" then
            part = "Existing runtime uses a different dependency policy; use Rebuild venv to replace it"
        elseif lower == "runtime_broken_requires_rebuild" then
            part = "Existing runtime is incomplete; use Rebuild venv to replace it"
        elseif lower == "samplerate_reinstall_failed" then
            part = "samplerate repair failed on Apple Silicon"
        elseif lower == "samplerate_arch_mismatch_requires_runtime_rebuild" then
            part = "samplerate runtime architecture mismatch on Apple Silicon; delete runtime and rebuild venv"
        elseif lower == "apple_silicon_requires_bundled_payload" then
            part = "STEMwerk could not repair the runtime because the bundled recovery payload is incomplete or corrupt. Reinstall the full macOS Apple Silicon installer from https://github.com/flarkflarkflark/STEMwerk-reaper/releases/latest, or remove the folder '_bundled' inside the STEMwerk-reaper scripts folder and run Repair again with an internet connection (STEMwerk will then download the required packages automatically)."
        elseif lower == "install_plan_unresolvable" or lower == "online_fallback_failed" then
            part = "STEMwerk could not prepare the runtime repair without changing your system, so nothing was modified. Check your internet connection and run Repair again, or download the full macOS Apple Silicon installer from https://github.com/flarkflarkflark/STEMwerk-reaper/releases/latest"
        elseif lower == "macos_arch_mismatch" then
            part = "STEMwerk detected a package with the wrong CPU architecture in the runtime. Run Rebuild venv once; if this persists, download the current installer from https://github.com/flarkflarkflark/STEMwerk-reaper/releases/latest"
        elseif lower == "macos_version_unsupported" then
            part = "This macOS version is not supported for the STEMwerk runtime on this Mac (macOS 12 or later is required on Apple Silicon, macOS 11 or later on Intel). Upgrade macOS, then run Repair again."
        elseif lower == "managed_diffq_wheel_missing" then
            part = "Managed dependency wheel missing for diffq on Linux Python 3.12. Repair/Rebuild could not complete."
        elseif lower == "missing_diffq_or_build_tools" then
            part = "Backend dependency build failed because no C compiler was found. Install clang/gcc/build tools, then run Repair/Rebuild again."
        elseif lower == "audio_separator_deps_missing" then
            part = "audio-separator runtime dependencies are missing"
        elseif lower == "samplerate_reinstall_failed" then
            part = "samplerate repair failed on Apple Silicon (forced reinstall did not complete)"
        elseif lower == "samplerate_arch_mismatch_requires_runtime_rebuild" then
            part = "samplerate runtime architecture mismatch on Apple Silicon; delete runtime and rebuild venv"
        elseif lower == "audio_separator_torch_unavailable" then
            part = "audio-separator install failed: PyTorch is unavailable for this macOS/Python/architecture combination"
        elseif lower == "audio_separator_torch_unavailable_macos_intel" then
            part = "audio-separator install failed: PyTorch is unavailable for this Intel macOS/Python combination (use the official STEMwerk runtime package or a supported macOS/Python combination)"
        elseif lower == "audio_runtime_deps_install_failed" then
            part = "Audio runtime dependencies install failed"
        elseif lower == "julius_install_failed" then
            part = "julius dependency install failed"
        elseif lower == "onnxruntime_install_failed" then
            part = "ONNX Runtime install failed"
        elseif lower == "onnxruntime_missing_after_setup" then
            part = "ONNX Runtime is missing after setup"
        elseif lower == "audio_separator_runtime_check_failed" then
            part = "audio-separator runtime verification failed"
        elseif lower == "audio_separator_missing_after_setup" then
            part = "audio-separator is missing after setup"
        elseif lower == "core_model_download_failed" then
            part = "Core model download/cache failed during setup. Check network, FFmpeg, and model cache permissions."
        elseif lower == "torch_pin_repair_failed" then
            part = "macOS Torch pin repair failed; run Rebuild venv/Repair to install the pinned torch stack"
        elseif lower == "torch_pin_assert_failed" then
            part = "Unsupported Torch runtime detected. STEMwerk requires the pinned Torch stack for Demucs/audio-separator 0.23. Run Repair/Rebuild to restore the supported runtime."
        elseif lower == "torch_too_new_for_demucs" or lower == "torch_runtime_unsupported" then
            part = "Unsupported Torch runtime detected. STEMwerk requires the pinned Torch stack for Demucs/audio-separator 0.23. Run Repair/Rebuild to restore the supported runtime."
        elseif lower == "torchaudio_missing_for_demucs" then
            part = "Incomplete Torch runtime detected: torchaudio is missing. Run Repair/Rebuild to restore the supported runtime."
        elseif lower == "torchaudio_version_mismatch" then
            part = "Incompatible Torch runtime detected: torch and torchaudio versions do not match. Run Repair/Rebuild to restore the supported runtime."
        elseif lower == "backend_runtime_install_failed" then
            part = "GPU backend runtime install failed; CPU fallback used"
        elseif lower == "backend_runtime_verify_failed" then
            part = "GPU backend runtime verification failed; CPU fallback used"
        elseif lower == "backend_install_failed" then
            part = "Backend install failed; CPU fallback used"
        elseif lower == "backend_force_cpu" then
            part = "CPU fallback forced"
        elseif lower == "bootstrap_timeout" then
            part = "Bootstrap timed out"
        elseif lower == "bootstrap_process_exited" then
            part = "Bootstrap process exited unexpectedly"
        elseif lower == "launch_failed" then
            part = "Bootstrap launch failed"
        elseif lower == "missing_bootstrap" then
            part = "Bootstrap script is missing"
        elseif lower == "windows_installer_only" then
            part = "On Windows, setup is handled by the installer"
        elseif lower == "postbootstrap_failed" then
            part = "Post-bootstrap reporting step failed"
        elseif lower == "runtime_write_test_failed" then
            part = "Runtime directory write test failed"
        elseif lower == "execution_policy_restricted" then
            part = "PowerShell execution policy is restrictive for script execution"
        elseif lower == "unsupported_mac_intel" then
            part = "Kit Split and Direct Kit are not enabled on Intel Mac in this release. Stem Split on the CPU remains available."
        end
        local key = part:lower()
        if key ~= "" and not seen[key] then
            seen[key] = true
            parts[#parts + 1] = part
        end
    end
    return table.concat(parts, "; ")
end

-- Windows has no Repair/Rebuild venv button in this REAPER Setup menu
-- (install/repair is owned by the external STEMwerk installer). The shared
-- prettySetupReason()/prettyCheckError() reason text is correct as-is for
-- Linux/macOS (where those actions genuinely exist) and is deliberately left
-- untouched for them; this wrapper only rewrites the small set of "Run
-- Repair/Rebuild..." phrasings, in place, for Windows rendering, so a
-- Windows user is never pointed at a button that is not there. Everything
-- below is local to this one function (not the main chunk) to avoid adding
-- to the file's top-level local-variable budget.
-- Global (not local): pure text transform, headlessly testable for the same
-- reason as resolveLinuxDrumsepGpuCapability / buildSetupMenuChoices.
function windowsSafeReasonText(text)
    if not text or text == "" then return text end
    local function plainReplace(s, find, repl)
        local out, start = {}, 1
        while true do
            local from, to = s:find(find, start, true)
            if not from then
                out[#out + 1] = s:sub(start)
                break
            end
            out[#out + 1] = s:sub(start, from - 1)
            out[#out + 1] = repl
            start = to + 1
        end
        return table.concat(out)
    end
    -- Ordered from most to least specific so a longer phrase is rewritten
    -- before any shorter substring of it would otherwise match.
    local replacements = {
        { "Run Repair/Rebuild to restore the supported runtime.", "Re-run the STEMwerk installer to restore the supported runtime." },
        { "run Rebuild venv/Repair to install the pinned torch stack", "re-run the STEMwerk installer to install the pinned torch stack" },
        { "run Rebuild venv/Repair", "re-run the STEMwerk installer" },
        { "Repair/Rebuild could not complete.", "could not complete. Re-run the STEMwerk installer." },
        { "then run Repair/Rebuild again.", "then re-run the STEMwerk installer." },
        { "then run Repair/Rebuild.", "then re-run the STEMwerk installer." },
        { "for Repair/Rebuild.", "for the next STEMwerk installer run." },
        { "use Rebuild venv to replace it", "re-run the STEMwerk installer to replace it" },
        { "run Repair again with an internet connection", "re-run the STEMwerk installer with an internet connection" },
        { "run Repair again, or download the full macOS Apple Silicon installer", "re-run the STEMwerk installer, or download the current installer" },
        { "Run Rebuild venv once; if this persists, download the current installer", "Re-run the STEMwerk installer; if this persists, download the current installer" },
        { "then run Repair again.", "then re-run the STEMwerk installer." },
    }
    for _, pair in ipairs(replacements) do
        text = plainReplace(text, pair[1], pair[2])
    end
    return text
end

local function prettyFfmpegCheckDetail(ffmpegOk, ffmpegPath, ffmpegReason)
    if ffmpegOk then
        local path = trim(ffmpegPath)
        return path ~= "" and path or "FFmpeg and FFprobe validated"
    end
    local rawReason = trim(ffmpegReason)
    local friendlyReason = prettySetupReason(rawReason)
    if friendlyReason ~= "" and friendlyReason:lower() ~= rawReason:lower() then
        return friendlyReason
    end
    return "FFmpeg and FFprobe could not be validated"
end

-- Pure production row-builder exposed for the existing headless Setup tests.
-- The Check-only UI and its test seam therefore execute the same mapping.
function buildFfmpegCheckRow(verification, ffmpegPath)
    verification = verification or {}
    return {
        label = "FFmpeg + ffprobe",
        ok = verification.ffmpegOk == true,
        detail = prettyFfmpegCheckDetail(
            verification.ffmpegOk == true,
            ffmpegPath,
            verification.ffmpegReason
        ),
    }
end

local function prettyCheckError(err)
    local lower = trim(err):lower()
    if lower == "" then return "" end
    if lower == "python_missing" then return "Python path is missing" end
    if lower == "python_unsupported" then return "System Python is unsupported. STEMwerk will use its managed Python runtime for Repair/Rebuild." end
    if lower == "python_unusable" then return "Python executable is unusable" end
    if lower == "ffmpeg_missing" then return "FFmpeg path is missing" end
    if lower == "ffmpeg_unusable" then return "FFmpeg executable is unusable" end
    if lower == "runtime_incomplete" then return "Runtime is incomplete (Python path intentionally withheld until verification passes)" end
    if lower == "audio_separator_missing" then return "audio-separator runtime is missing" end
    if lower == "stemwerk_core_missing" then return "stemwerk-core package is missing" end
    if lower == "torch_runtime_probe_failed" then return "Torch runtime was not re-verified during this Check; current runtime status is not proven by this invocation." end
    if lower == "torch_import_failed" then return "Torch failed to import during this Check. STEMwerk requires the pinned Torch stack for Demucs/audio-separator 0.23. Run Repair/Rebuild to restore the supported runtime." end
    if lower == "torch_too_new_for_demucs" or lower == "torch_runtime_unsupported" then
        return "Unsupported Torch runtime detected. STEMwerk requires the pinned Torch stack for Demucs/audio-separator 0.23. Run Repair/Rebuild to restore the supported runtime."
    end
    if lower == "torchaudio_missing_for_demucs" then
        return "Incomplete Torch runtime detected: torchaudio is missing. Run Repair/Rebuild to restore the supported runtime."
    end
    if lower == "torchaudio_version_mismatch" then
        return "Incompatible Torch runtime detected: torch and torchaudio versions do not match. Run Repair/Rebuild to restore the supported runtime."
    end
    if lower == "numpy_numba_runtime_probe_failed" then return "NumPy/Numba runtime compatibility check failed; run Rebuild venv/Repair" end
    if lower == "macos_demucs_runtime_incompatible" then return "macOS Demucs/audio-separator runtime check failed; run Rebuild venv/Repair" end
    return humanizeToken(err)
end

local function formatCheckErrors(errors)
    local out = {}
    local seen = {}
    for _, e in ipairs(errors or {}) do
        local label = prettyCheckError(e)
        local key = label:lower()
        if key ~= "" and not seen[key] then
            seen[key] = true
            out[#out + 1] = label
        end
    end
    if #out == 0 then
        return "none"
    end
    return table.concat(out, ", ")
end

-- A Check-only verdict is "not proven" (rather than a genuine current
-- failure) only when the SOLE unresolved condition is that the Torch
-- runtime probe itself could not complete this invocation
-- (torch_runtime_probe_failed as checkPinnedTorchRuntime's seeded DEFAULT,
-- never overwritten by a parsed RUNTIME_DRIFT_REASON= line -- see there).
-- Any other adjusted error present alongside it means a real current
-- failure exists, so the whole verdict must still read (and recommend
-- Repair) as a genuine failure.
local function isNotProvenOnlyErrorSet(errors)
    if not errors or #errors == 0 then return false end
    for _, e in ipairs(errors) do
        if e ~= "torch_runtime_probe_failed" then return false end
    end
    return true
end

local function extractLastLogLine(logLines)
    for i = #(logLines or {}), 1, -1 do
        local line = trim(logLines[i] or "")
        if line ~= "" then
            line = line:gsub("^STEMWERK_STATUS%s+detail=", "")
            line = line:gsub("^STEMWERK_STATUS%s+", "")
            if line ~= "" then
                return line
            end
        end
    end
    return ""
end

local function prettyBackendReason(reason)
    if not reason or reason == "" then return "" end
    local parts = {}
    local seen = {}
    for raw in tostring(reason):gmatch("[^;]+") do
        local part = trim(raw)
        local lower = part:lower()
        if lower == "device_probe_failed" then
            part = "No compatible GPU detected; using CPU"
        elseif lower == "backend_install_failed" then
            part = "Backend install failed; using CPU"
        elseif lower == "backend_force_cpu" then
            part = "CPU fallback forced"
        elseif lower == "python_unsupported" or lower == "unsupported_python_version" then
            part = "Unsupported Python version (need 3.10-3.12)"
        elseif lower == "python_not_found" then
            part = "No supported Python found (need 3.10-3.12)"
        elseif lower == "audio_separator_install_failed" then
            part = "audio-separator install failed"
        elseif lower == "managed_diffq_wheel_missing" then
            part = "Managed dependency wheel missing for diffq on Linux Python 3.12"
        elseif lower == "audio_separator_missing" or lower == "audio_separator_missing_after_setup" then
            part = "audio-separator runtime is missing"
        elseif lower == "bootstrap_cuda_confirmed" then
            part = "CUDA runtime confirmed by installer"
        elseif lower == "bootstrap_directml_confirmed" then
            part = "DirectML runtime confirmed by installer"
        elseif lower == "mps_unavailable" then
            part = "CPU fallback: MPS unavailable"
        end
        local key = part:lower()
        if key ~= "" and not seen[key] then
            seen[key] = true
            parts[#parts + 1] = part
        end
    end
    return table.concat(parts, "; ")
end

local function stalePythonBackendReason(reason)
    local lower = trim(reason):lower()
    return lower == "python_missing" or lower == "python_not_found" or lower == "python_unsupported" or lower == "unsupported_python_version"
end

local function knownRuntimeFailureState(state)
    state = state or {}
    local status = trim(state.STATUS or ""):lower()
    local reason = trim(state.STATUS_REASON or ""):lower()
    if status == "deps_failed" or status == "venv_failed" then
        return true
    end
    return reason == "audio_separator_install_failed"
        or reason == "samplerate_reinstall_failed"
        or reason == "samplerate_arch_mismatch_requires_runtime_rebuild"
        or reason == "runtime_verify_failed"
        or reason == "runtime_python_split_brain"
        or reason == "onnxruntime_install_failed"
        or reason == "torch_pin_assert_failed"
        or reason == "torch_pin_repair_failed"
        or reason == "runtime_policy_mismatch_requires_rebuild"
        or reason == "runtime_broken_requires_rebuild"
end

local function runtimePolicyRequiresRebuild(state)
    state = state or {}
    local reason = trim(state.STATUS_REASON or ""):lower()
    local policyStatus = trim(state.MACOS_RUNTIME_POLICY_STATUS or ""):lower()
    return reason == "runtime_policy_mismatch_requires_rebuild"
        or reason == "runtime_broken_requires_rebuild"
        or policyStatus == "mismatch"
        or policyStatus == "broken"
end

local function hasPythonDiagnosticPath(state)
    state = state or {}
    return trim(state.MANAGED_PYTHON_PATH or "") ~= ""
        or trim(state.VENV_PYTHON_PATH or "") ~= ""
        or trim(state.VENV_PYTHON or "") ~= ""
        or trim(state.DETECTED_PYTHON_PATH or "") ~= ""
end

local function prettyBackendNote(note)
    local value = trim(note)
    if value == "" then return "" end
    local lower = value:lower()
    if lower == "non_official_rocm_distro" then
        return "ROCm was enabled on a non-official Linux distro. This can work, but it is outside AMD's officially supported distro list."
    end
    local text = value:gsub("_", " ")
    text = text:gsub("%s+", " ")
    text = text:gsub("^%l", string.upper)
    return text
end

local function formatStepStatus(state)
    local stepIndex = trim(state.STEP_INDEX or "")
    local stepTotal = trim(state.STEP_TOTAL or "")
    local stepLabel = trim(state.STEP_LABEL or "")
    if stepIndex == "" and stepTotal == "" and stepLabel == "" then return "" end

    local prefix = ""
    if stepIndex ~= "" and stepTotal ~= "" then
        prefix = "Step " .. stepIndex .. "/" .. stepTotal
    elseif stepIndex ~= "" then
        prefix = "Step " .. stepIndex
    end

    if prefix ~= "" and stepLabel ~= "" then
        return prefix .. ": " .. stepLabel
    end
    if prefix ~= "" then return prefix end
    return stepLabel
end

local function stripQuotes(s)
    s = trim(s)
    if s == "" then return "" end
    return (s:match('^"(.*)"$') or s:match("^'(.*)'$") or s):gsub("^%s*", ""):gsub("%s*$", "")
end

local function isAbsolutePath(path)
    if OS == "Windows" then
        return path:match("^[A-Za-z]:[\\/]") ~= nil
    end
    return path:match("^/") ~= nil
end

local function resolvePath(raw)
    local value = stripQuotes(raw)
    if value == "" then return "" end
    if isAbsolutePath(value) then return normalizePlatformPath(value, false) end
    if value:find("[/\\]") then
        return normalizePlatformPath(getScriptDir() .. value, false)
    end
    return value
end

linuxEnvPrefix = function()
    if OS ~= "Linux" then return "" end
    -- PYTHONDONTWRITEBYTECODE keeps these check-only probes from writing
    -- __pycache__ into the shipped source tree.
    return "env -u HIP_VISIBLE_DEVICES -u HSA_OVERRIDE_GFX_VERSION -u ROCR_VISIBLE_DEVICES -u CUDA_VISIBLE_DEVICES PYTHONDONTWRITEBYTECODE=1 "
end

local function runCommandWithProbe(path, suffix, expectPattern, timeoutMs)
    if not path or path == "" then return false end
    if not fileExists(path) then return false end

    local quotedPath = quoteArg(path)
    if not quotedPath then return false end
    local cmd = quotedPath .. suffix
    if OS ~= "Linux" then
        local rc, out = exec(cmd, timeoutMs or 12000)
        if rc == 0 then
            return true
        end
        if OS == "Windows" then
            return expectPattern ~= nil and tostring(out or ""):find(expectPattern, 1, true) ~= nil
        end

        local h = io.popen(cmd .. " 2>&1")
        if not h then return false end
        local output = h:read("*a") or ""
        local ok, _, code = h:close()
        local combined = (out or "") .. "\n" .. output
        if expectPattern and combined:find(expectPattern, 1, true) then
            return true
        end
        if expectPattern == nil and ((ok == true) or (code == 0) or combined ~= "") then
            return true
        end
        return false
    end

    local h = io.popen(cmd .. " 2>&1")
    if not h then return false end
    local output = h:read("*a") or ""
    local ok, _, code = h:close()
    local combined = (out or "") .. "\n" .. output
    if expectPattern and combined:find(expectPattern, 1, true) then
        return true
    end
    if expectPattern == nil and ((ok == true) or (code == 0) or combined ~= "") then
        return true
    end
    return false
end

local function canRunPython(path)
    path = resolvePath(path)
    if not runCommandWithProbe(path, " --version", "Python", 15000) then
        return false
    end
    if OS == "Linux" or OS == "macOS" then
        local cmd = quoteArg(path) .. " -B -c " .. quoteArg("import sys; print('{}.{}.{}'.format(sys.version_info[0], sys.version_info[1], sys.version_info[2]))")
        local rc, out = execProcess(cmd, 12000)
        local major, minor = tostring(out or ""):match("(%d+)%.(%d+)")
        if tonumber(rc) ~= 0 or not major or not minor then
            return false
        end
        major = tonumber(major) or 0
        minor = tonumber(minor) or 0
        return major == 3 and minor >= 10 and minor <= 12
    end
    return true
end

local function canRunFfmpegPair(path, requirePair)
    path = resolvePath(path)
    if path == "" then return false, "ffmpeg_path_missing", "" end
    if not fileExists(path) then return false, "ffmpeg_executable_missing", "" end
    if not runCommandWithProbe(path, " -version", "ffmpeg version", 8000) then
        return false, "ffmpeg_validation_failed", ""
    end
    if requirePair == false then return true, "ffmpeg_valid", "" end
    local parent = path:match("^(.*)[/\\][^/\\]+$") or ""
    local ffprobePath = parent ~= ""
        and (parent .. PATH_SEP .. (OS == "Windows" and "ffprobe.exe" or "ffprobe"))
        or ""
    if ffprobePath == "" or not fileExists(ffprobePath) then
        return false, "ffprobe_executable_missing", ""
    end
    if not runCommandWithProbe(ffprobePath, " -version", "ffprobe version", 8000) then
        return false, "ffprobe_validation_failed", ""
    end
    return true, "ffmpeg_pair_valid", ffprobePath
end

local function pythonVersionText(path)
    path = resolvePath(path)
    if path == "" or not fileExists(path) then return "" end
    local quotedPath = quoteArg(path)
    local quotedScript = quoteArg("import platform; print(platform.python_version())")
    if not (quotedPath and quotedScript) then return "" end
    local cmd = quoteArg(path) .. " -B -c " .. quoteArg("import platform; print(platform.python_version())")
    local rc, out = execProcess(cmd, 12000)
    if tonumber(rc) ~= 0 then return "" end
    return trim((out or ""):match("([0-9]+%.[0-9]+%.[0-9]+)") or (out or ""):match("([0-9]+%.[0-9]+)") or "")
end

-- Declared as a plain global function (not `local function`), matching
-- buildCheckOnlyVerdict/buildLinuxFinalRows/buildCheckOnlyFinalMessage
-- elsewhere in this file: this makes it reachable by the headless
-- behavioral test harness (tests/support/run_setup_linux_not_proven_headless.lua),
-- which dofile()s this script and can only see globals afterward. No
-- functional change.
function checkPinnedTorchRuntime(path)
    path = resolvePath(path)
    local result = {
        ok = false,
        torchVersion = "",
        torchaudioVersion = "",
        torchSupported = "no",
        torchaudioPresent = "no",
        driftDetected = "yes",
        driftReason = "torch_runtime_probe_failed",
        error = "torch_runtime_unsupported",
    }
    if path == "" or not fileExists(path) then
        result.driftReason = "python_missing"
        return result
    end
    local script = [=[exec('\nimport sys\n\ndef core(ver):\n    return str(ver).split("+", 1)[0]\n\ndef parse_major_minor(ver):\n    try:\n        parts = core(ver).split(".")\n        return int(parts[0]), int(parts[1])\n    except Exception:\n        return 999, 999\n\ntry:\n    import torch\n    torch_ver = core(getattr(torch, "__version__", ""))\nexcept Exception as exc:\n    print("TORCH_VERSION=")\n    print("TORCHAUDIO_VERSION=")\n    print("TORCH_SUPPORTED=no")\n    print("TORCHAUDIO_PRESENT=no")\n    print("RUNTIME_DRIFT_DETECTED=yes")\n    print("RUNTIME_DRIFT_REASON=torch_import_failed")\n    sys.exit(1)\n\ntry:\n    import torchaudio\n    torchaudio_ver = core(getattr(torchaudio, "__version__", ""))\n    torchaudio_present = "yes"\nexcept Exception:\n    torchaudio_ver = "missing"\n    torchaudio_present = "no"\n\ntry:\n    import numpy, numba\n    @numba.njit\n    def _stemwerk_numba_probe(x):\n        return x + 1\n    numpy_numba_ok = _stemwerk_numba_probe(1) == 2\nexcept Exception:\n    numpy_numba_ok = False\n\nmajor, minor = parse_major_minor(torch_ver)\ntorch_supported = (major, minor) < (2, 6)\nallow_rocm7_gfx1201 = False\nif not torch_supported:\n    try:\n        hip = getattr(getattr(torch, "version", None), "hip", None)\n        cuda_available = bool(torch.cuda.is_available())\n        cuda_count = int(torch.cuda.device_count()) if cuda_available else 0\n        names = []\n        if cuda_available:\n            for i in range(cuda_count):\n                try:\n                    names.append(str(torch.cuda.get_device_name(i)))\n                except Exception:\n                    pass\n        dev_text = "|".join(names).lower()\n        allow_rocm7_gfx1201 = (\n            (major, minor) == (2, 10)\n            and hip is not None\n            and cuda_available\n            and cuda_count > 0\n            and ("rx 9070" in dev_text or "gfx1201" in dev_text)\n        )\n    except Exception:\n        allow_rocm7_gfx1201 = False\nallow_cuda = False\ntry:\n    sys.path.insert(0, sys.argv[1])\n    from stemwerk_component_setup import cuda_stack_available, rocm7_stack_available\n    allow_cuda = cuda_stack_available(require_device=False)\n    allow_rocm7_gfx1201 = allow_rocm7_gfx1201 or rocm7_stack_available()\nexcept Exception:\n    pass\nif allow_rocm7_gfx1201 or allow_cuda:\n    torch_supported = True\nreason = ""\nif not torch_supported:\n    reason = "torch_too_new_for_demucs"\nelif torchaudio_present != "yes":\n    reason = "torchaudio_missing_for_demucs"\nelif torchaudio_ver != torch_ver:\n    reason = "torchaudio_version_mismatch"\nelif not numpy_numba_ok:\n    reason = "numpy_numba_runtime_probe_failed"\n\nprint("TORCH_VERSION=" + str(torch_ver))\nprint("TORCHAUDIO_VERSION=" + str(torchaudio_ver))\nprint("TORCH_SUPPORTED=" + ("yes" if torch_supported else "no"))\nprint("TORCHAUDIO_PRESENT=" + torchaudio_present)\nprint("RUNTIME_DRIFT_DETECTED=" + ("yes" if reason else "no"))\nprint("RUNTIME_DRIFT_REASON=" + reason)\nsys.exit(0 if not reason else 1)\n')]=]
    local quotedPath = quoteArg(path)
    local quotedScript = quoteArg(script)
    if not (quotedPath and quotedScript) then
        result.driftReason = "python_path_invalid"
        result.error = "torch_runtime_probe_failed"
        return result
    end
    local cmd = quoteArg(path) .. " -B -c " .. quoteArg(script) .. " " .. quoteArg(RAW_SCRIPT_DIR)
    local rc, out = execProcess(cmd, 15000)
    local text = tostring(out or "")
    for line in text:gmatch("[^\r\n]+") do
        local k, v = line:match("^([A-Z0-9_]+)=(.*)$")
        if k == "TORCH_VERSION" then result.torchVersion = trim(v)
        elseif k == "TORCHAUDIO_VERSION" then result.torchaudioVersion = trim(v)
        elseif k == "TORCH_SUPPORTED" then result.torchSupported = trim(v)
        elseif k == "TORCHAUDIO_PRESENT" then result.torchaudioPresent = trim(v)
        elseif k == "RUNTIME_DRIFT_DETECTED" then result.driftDetected = trim(v)
        elseif k == "RUNTIME_DRIFT_REASON" then result.driftReason = trim(v)
        end
    end
    result.ok = tonumber(rc) == 0 and result.driftDetected == "no"
    if result.driftReason == "torchaudio_missing_for_demucs" then
        result.error = "torchaudio_missing_for_demucs"
    elseif result.driftReason == "torchaudio_version_mismatch" then
        result.error = "torchaudio_version_mismatch"
    elseif result.driftReason == "torch_too_new_for_demucs" then
        result.error = "torch_too_new_for_demucs"
    elseif result.driftReason == "numpy_numba_runtime_probe_failed" then
        result.error = "numpy_numba_runtime_probe_failed"
    elseif result.driftReason == "torch_import_failed" then
        -- The probe DID complete here -- Python ran and `import torch`
        -- explicitly raised, which is a genuine current negative result, not
        -- an incomplete probe. Must not be folded into the
        -- torch_runtime_probe_failed (not-proven) bucket below.
        result.error = "torch_import_failed"
    elseif result.driftReason == "torch_runtime_probe_failed" then
        -- driftReason is still the seeded DEFAULT from above: the subprocess
        -- timed out, crashed, or produced output with no parseable
        -- RUNTIME_DRIFT_REASON= line, so the loop above never overwrote it.
        -- The probe did not complete -- this is "not proven", not a genuine
        -- detected failure.
        result.error = "torch_runtime_probe_failed"
    elseif result.ok then
        result.error = nil
    end
    return result
end

local function resolveUnixFfmpegFallback()
    for _, candidate in ipairs({
        getExt("ffmpegPath"),
        "/opt/homebrew/bin/ffmpeg",
        "/usr/local/bin/ffmpeg",
        "/opt/local/bin/ffmpeg",
        "/opt/homebrew/opt/ffmpeg/bin/ffmpeg",
        "/usr/local/opt/ffmpeg/bin/ffmpeg",
        "/usr/bin/ffmpeg",
        "/snap/bin/ffmpeg",
    }) do
        local resolved = resolvePath(candidate)
        if resolved ~= "" and fileExists(resolved) then
            return resolved
        end
    end
    return ""
end

local function canImportAudioSeparator(path)
    path = resolvePath(path)
    if not path or path == "" then return false end
    if not fileExists(path) then return false end
    local quotedPath = quoteArg(path)
    local quotedFullProbe = quoteArg("import audio_separator; import onnxruntime; from audio_separator.separator import Separator")
    local quotedLightProbe = quoteArg("import audio_separator; import onnxruntime")
    if not (quotedPath and quotedFullProbe and quotedLightProbe) then return false end
    local fullCmd = quoteArg(path) .. " -B -c " .. quoteArg("import audio_separator; import onnxruntime; from audio_separator.separator import Separator")
    if OS == "macOS" then
        local rc = select(1, exec(fullCmd, 15000))
        if rc == 0 then
            return true
        end
        local lightCmd = quoteArg(path) .. " -B -c " .. quoteArg("import audio_separator; import onnxruntime")
        local rc2 = select(1, exec(lightCmd, 15000))
        return rc2 == 0
    end
    if OS ~= "Linux" then
        local rc = select(1, exec(fullCmd, 15000))
        return rc == 0
    end
    local h = io.popen(fullCmd .. " 2>&1")
    if not h then return false end
    h:read("*a")
    local ok, _, code = h:close()
    -- Success requires subprocess exit code 0. Stray stderr/stdout text on a
    -- non-zero exit (e.g. a partial traceback) must NOT be treated as success.
    return ok == true or code == 0
end

local function canImportStemwerkCore(path)
    path = resolvePath(path)
    if not path or path == "" then return false end
    if not fileExists(path) then return false end
    local quotedPath = quoteArg(path)
    local quotedProbe = quoteArg("import stemwerk_core")
    if not (quotedPath and quotedProbe) then return false end
    local cmd = quoteArg(path) .. " -B -c " .. quoteArg("import stemwerk_core")
    if OS ~= "Linux" then
        local rc = select(1, exec(cmd, 15000))
        return rc == 0
    end
    local h = io.popen(cmd .. " 2>&1")
    if not h then return false end
    h:read("*a")
    local ok, _, code = h:close()
    -- Success requires subprocess exit code 0. Stray stderr/stdout text on a
    -- non-zero exit must NOT be treated as success.
    return ok == true or code == 0
end

local function readTail(path, maxLines)
    local lines = {}
    local max = maxLines or 20
    local f = io.open(path, "r")
    if not f then return lines end
    for line in f:lines() do
        if #lines >= max then
            table.remove(lines, 1)
        end
        lines[#lines + 1] = trim(line)
    end
    f:close()
    return lines
end

-- Return at most maxCodepoints without ever ending inside a valid UTF-8
-- sequence. Invalid input bytes are treated as single units so existing log
-- or path text remains displayable without making this helper throw.
function setupUtf8SafePrefix(text, maxCodepoints)
    local s = tostring(text or "")
    local limit = math.max(0, math.floor(tonumber(maxCodepoints) or 0))
    local byteIndex, byteEnd, count = 1, 0, 0
    while byteIndex <= #s and count < limit do
        local first = s:byte(byteIndex) or 0
        local sequenceBytes = 1
        if first >= 0xC2 and first <= 0xDF then
            sequenceBytes = 2
        elseif first >= 0xE0 and first <= 0xEF then
            sequenceBytes = 3
        elseif first >= 0xF0 and first <= 0xF4 then
            sequenceBytes = 4
        end
        if byteIndex + sequenceBytes - 1 > #s then
            sequenceBytes = 1
        else
            for offset = 1, sequenceBytes - 1 do
                local continuation = s:byte(byteIndex + offset) or 0
                if continuation < 0x80 or continuation > 0xBF then
                    sequenceBytes = 1
                    break
                end
            end
        end
        byteEnd = byteIndex + sequenceBytes - 1
        byteIndex = byteEnd + 1
        count = count + 1
    end
    return s:sub(1, byteEnd), byteEnd, byteIndex <= #s
end

local function wrapLine(line, maxLen, withOffsets)
    local firstChunk, _, hasMore = setupUtf8SafePrefix(line, maxLen)
    if not hasMore then
        if withOffsets then
            return { { text = line, charStart = 1, charEnd = #line } }
        end
        return { line }
    end
    local out = {}
    local s = line
    local charStart = 1
    local function append(text, first, last)
        if withOffsets then
            out[#out + 1] = { text = text, charStart = first, charEnd = last }
        else
            out[#out + 1] = text
        end
    end
    while true do
        local chunk, chunkBytes, chunkHasMore = setupUtf8SafePrefix(s, maxLen)
        if not chunkHasMore then break end
        -- Split at the last whitespace without classifying the following word
        -- as ASCII `%w`; translated words may begin with a multibyte letter.
        local cut = chunk:match("^(.*)%s+[^%s]*$")
        if cut and #cut > 0 then
            append(cut, charStart, charStart + #cut - 1)
            s = s:sub(#cut + 1)
            local leading = s:match("^(%s+)") or ""
            s = s:sub(#leading + 1)
            charStart = charStart + #cut + #leading
        else
            append(chunk, charStart, charStart + #chunk - 1)
            s = s:sub(chunkBytes + 1)
            charStart = charStart + chunkBytes
        end
    end
    if s ~= "" then append(s, charStart, charStart + #s - 1) end
    return out
end

local function setLinuxLogLineColor(line)
    if not line then
        gfx.set(0.08, 0.08, 0.08, 1)
        return
    end
    if line:match("^STAGE:") then
        gfx.set(0.92, 0.45, 0.10, 1)
    elseif line:match("^STEP%s+1/%d+:") then
        gfx.set(1.0, 100 / 255, 100 / 255, 1)
    elseif line:match("^STEP%s+2/%d+:") then
        gfx.set(100 / 255, 200 / 255, 1.0, 1)
    elseif line:match("^STEP%s+3/%d+:") then
        gfx.set(150 / 255, 100 / 255, 1.0, 1)
    elseif line:match("^STEP%s+4/%d+:") then
        gfx.set(100 / 255, 1.0, 100 / 255, 1)
    elseif line:match("^STEP%s+%d+/%d+:") then
        gfx.set(0.40, 0.78, 1.0, 1)
    elseif line:match("^=+$") or line:match("^- rocminfo:") or line:match("^- rocm%-smi:") then
        gfx.set(0.50, 0.50, 0.50, 1)
    else
        gfx.set(0.82, 0.84, 0.87, 1)
    end
end

local function drawStemwerkTitleWindows(y, fontSize)
    local x = 18
    local letters = { "S", "T", "E", "M" }
    local colors = {
        { 255, 100, 100 },
        { 100, 200, 255 },
        { 150, 100, 255 },
        { 100, 255, 150 },
    }
    gfx.setfont(1, "Arial", fontSize)
    local xPos = x
    for i = 1, #letters do
        local c = colors[i]
        gfx.set(c[1] / 255, c[2] / 255, c[3] / 255, 1)
        gfx.x = xPos
        gfx.y = y
        gfx.drawstr(letters[i])
        xPos = xPos + gfx.measurestr(letters[i])
    end
    gfx.set(1, 1, 1, 1)
    gfx.x = xPos
    gfx.y = y
    gfx.drawstr("werk Setup [Windows]")
end

local function drawStemwerkInline(x, y, fontSize, prefix, suffix)
    local letters = { "S", "T", "E", "M" }
    local colors = {
        { 255, 100, 100 },
        { 100, 200, 255 },
        { 150, 100, 255 },
        { 100, 255, 150 },
    }
    gfx.setfont(1, "Arial", fontSize)
    gfx.set(1, 1, 1, 1)
    gfx.x = x
    gfx.y = y
    if prefix and prefix ~= "" then
        gfx.drawstr(prefix)
        x = x + gfx.measurestr(prefix)
    end
    for i = 1, #letters do
        local c = colors[i]
        gfx.set(c[1] / 255, c[2] / 255, c[3] / 255, 1)
        gfx.x = x
        gfx.y = y
        gfx.drawstr(letters[i])
        x = x + gfx.measurestr(letters[i])
    end
    gfx.set(1, 1, 1, 1)
    if suffix and suffix ~= "" then
        gfx.x = x
        gfx.y = y
        gfx.drawstr(suffix)
    end
end

local function probeRuntimeDevices(pythonPath, separatorScript)
    if not pythonPath or pythonPath == "" or not fileExists(pythonPath) then
        return nil, nil, "python_missing"
    end
    if not separatorScript or separatorScript == "" or not fileExists(separatorScript) then
        return nil, nil, "separator_missing"
    end

    if not (quoteArg(pythonPath) and quoteArg(separatorScript)) then
        return nil, nil, "device_probe_command_invalid"
    end
    local prefix = linuxEnvPrefix()
    local cmd1 = prefix .. quoteArg(pythonPath) .. " -B -u " .. quoteArg(separatorScript) .. " --list-devices-machine"
    local rc1, out1 = execCapture(cmd1, 30000)
    if probeOutputHasUsefulDevices(out1) then
        return out1, rc1, nil
    end

    local cmd2 = prefix .. quoteArg(pythonPath) .. " -B -u " .. quoteArg(separatorScript) .. " --list-devices"
    local rc2, out2 = execCapture(cmd2, 30000)
    if probeOutputHasUsefulDevices(out2) then
        return out2, rc2, nil
    end

    local out3, rc3 = directRuntimeDeviceProbe(pythonPath)
    if out3 and out3 ~= "" then
        return out3, rc3, nil
    end
    return nil, rc2 or rc1, "device_probe_failed"
end

local function extractEnvJson(deviceOut)
    if not deviceOut then return nil end
    for line in deviceOut:gmatch("[^\r\n]+") do
        if line:match("^STEMWERK_ENV_JSON%s+") then
            return line:gsub("^STEMWERK_ENV_JSON%s+", "")
        end
    end
    return nil
end

function firstNonEmpty(...)
    local args = { ... }
    for i = 1, #args do
        local v = trim(args[i] or "")
        if v ~= "" then
            return v
        end
    end
    return ""
end

local function envJsonValue(envJson, key)
    if not envJson or envJson == "" then return "" end
    local s = envJson:match('"' .. key .. '"%s*:%s*"(.-)"')
    if s ~= nil then return s end
    if envJson:match('"' .. key .. '"%s*:%s*true') then return "true" end
    if envJson:match('"' .. key .. '"%s*:%s*false') then return "false" end
    local n = envJson:match('"' .. key .. '"%s*:%s*([%d%.%-]+)')
    if n ~= nil then return n end
    local null = envJson:match('"' .. key .. '"%s*:%s*(null)')
    if null ~= nil then return "null" end
    return ""
end

local function collectDeviceNames(deviceOut)
    if not deviceOut then return "" end
    local names = {}
    for line in deviceOut:gmatch("[^\r\n]+") do
        if line:match("^STEMWERK_DEVICE\t") then
            local _, name = line:match("^STEMWERK_DEVICE\t([^\t]*)\t([^\t]*)")
            if name and name ~= "" then
                names[#names + 1] = name
            end
        elseif line:match("^STEMWERK_CUDA_DEVICE\t") then
            local _, name = line:match("^STEMWERK_CUDA_DEVICE\t([^\t]*)\t(.*)$")
            if name and name ~= "" then
                names[#names + 1] = name
            end
        elseif line:match("^STEMWERK_DML_DEVICE\t") then
            local _, name = line:match("^STEMWERK_DML_DEVICE\t([^\t]*)\t(.*)$")
            if name and name ~= "" then
                names[#names + 1] = name
            end
        elseif line:match("^STEMWERK_MPS_DEVICE\t") then
            local _, name = line:match("^STEMWERK_MPS_DEVICE\t([^\t]*)\t(.*)$")
            if name and name ~= "" then
                names[#names + 1] = name
            end
        end
    end
    return table.concat(names, ", ")
end

local function detectBackendFromProbe(deviceOut, envJson)
    local cudaAvail = envJson and envJson:find('"cuda_available"%s*:%s*true') ~= nil
    local cudaCount = envJson and tonumber(envJson:match('"cuda_count"%s*:%s*(%d+)')) or 0
    local hasCuda = deviceOut and (
        deviceOut:find("cuda:")
        or deviceOut:find("STEMWERK_CUDA_DEVICE")
        or deviceOut:find("STEMWERK_TORCH_GPU")
        or deviceOut:find("STEMWERK_SELECTED_DEVICE\tcuda:")
    ) or false
    local hasMps = deviceOut and (deviceOut:find("STEMWERK_MPS_DEVICE") or deviceOut:find("\tmps\t")) or false
    local directmlPossible = envJson and envJson:find('"directml_possible"%s*:%s*true') ~= nil
    local hasDirectml = deviceOut and (
        deviceOut:find("directml")
        or deviceOut:find("STEMWERK_DML_DEVICE")
        or deviceOut:find("STEMWERK_SELECTED_DEVICE\tdirectml")
    ) or false
    local backend = "cpu"
    local reason = ""

    if not hasCuda and cudaAvail and cudaCount > 0 then
        hasCuda = true
    end

    if OS == "macOS" then
        if hasMps then
            backend = "metal"
        else
            reason = "mps_unavailable"
        end
    elseif OS == "Windows" then
        if hasCuda then
            backend = "cuda"
        elseif hasDirectml then
            backend = "directml"
        else
            reason = "no_gpu_detected"
        end
    else
        local hipPresent = envJson
            and envJson:find('"torch_hip"%s*:%s*[^n]')
            and not envJson:find('"torch_hip"%s*:%s*null')
            and not envJson:find('"torch_hip"%s*:%s*""')
        local cudaAvail = envJson and envJson:find('"cuda_available"%s*:%s*true') ~= nil
        local cudaCount = envJson and tonumber(envJson:match('"cuda_count"%s*:%s*(%d+)')) or 0
        local rocmHost = envJson and envJson:find('"rocm_path_exists"%s*:%s*true') ~= nil
        local rocmOk = hipPresent and cudaAvail and cudaCount > 0

        if rocmOk then
            backend = "rocm"
        elseif hasCuda then
            backend = "cuda"
        else
            if rocmHost then
                reason = "rocm_probe_failed"
            else
                reason = "no_gpu_detected"
            end
        end
    end

    if backend == "cpu" and envJson then
        if reason == "" then
            if OS == "Linux" and envJson:find('"cuda_available"%s*:%s*false') then
                reason = "cuda_unavailable"
            elseif OS == "macOS" and envJson:find('"mps_available"%s*:%s*false') then
                reason = "mps_unavailable"
            elseif OS == "Windows" and directmlPossible == false then
                reason = "directml_unavailable"
            end
        end
    end

    return backend, reason
end

local function profileForBackend(backend)
    backend = backend or "cpu"
    if OS == "Windows" then
        return "windows-" .. backend
    elseif OS == "macOS" then
        return "mac-" .. backend
    end
    return "linux-" .. backend
end

-- os.rename() maps to the C runtime rename(), which on Windows (unlike
-- POSIX) fails whenever the destination already exists -- so a plain
-- os.rename(tmpPath, path) only ever succeeds on the very first write and
-- fails silently-but-truthfully-reported on every write after that, once a
-- destination file exists (e.g. capabilities.env, which is often already
-- present because an earlier PowerShell/Setup run created it). This helper
-- makes replacing an existing destination safe on Windows without ever
-- deleting the last known-good file before the new one is proven in place:
-- it moves any existing destination aside first, then moves the new file
-- into place, and restores the original destination if that final move
-- fails instead of leaving neither file present.
local function replaceFileWindowsSafe(tmpPath, destPath)
    local backupPath = destPath .. ".bak"
    local destExists = fileExists(destPath)

    if destExists then
        pcall(os.remove, backupPath)
        local backedUp, backupErr = os.rename(destPath, backupPath)
        if not backedUp then
            pcall(os.remove, tmpPath)
            return false, "backup_failed:" .. tostring(backupErr)
        end
    end

    local moved, moveErr = os.rename(tmpPath, destPath)
    if moved then
        if destExists then
            pcall(os.remove, backupPath)
        end
        return true
    end

    pcall(os.remove, tmpPath)
    if destExists then
        local restored = os.rename(backupPath, destPath)
        if not restored then
            return false, "replace_failed_and_restore_failed:" .. tostring(moveErr)
        end
    end
    return false, "replace_failed:" .. tostring(moveErr)
end

local function writeCapabilities(path, data, deviceOut)
    local tmpPath = tostring(path) .. ".tmp"
    local f = io.open(tmpPath, "w")
    if not f then return false end
    f:write("CAP_VERSION=1\n")
    f:write("PROFILE=" .. tostring(data.profile or "") .. "\n")
    f:write("BACKEND=" .. tostring(data.backend or "") .. "\n")
    f:write("BACKEND_REASON=" .. tostring(data.backendReason or "") .. "\n")
    if data.backendNote and data.backendNote ~= "" then
        f:write("BACKEND_NOTE=" .. tostring(data.backendNote) .. "\n")
    end
    f:write("SUPPORTED_PYTHON_FOUND=" .. tostring(data.supportedPythonFound or "") .. "\n")
    f:write("DETECTED_PYTHON_VERSION=" .. tostring(data.detectedPythonVersion or "") .. "\n")
    f:write("SUPPORTED_PYTHON_RANGE=" .. tostring(data.supportedPythonRange or "") .. "\n")
    f:write("MANAGED_PYTHON_ENABLED=" .. tostring(data.managedPythonEnabled or "") .. "\n")
    f:write("MANAGED_PYTHON_STATUS=" .. tostring(data.managedPythonStatus or "") .. "\n")
    f:write("MANAGED_PYTHON_VERSION=" .. tostring(data.managedPythonVersion or "") .. "\n")
    f:write("MANAGED_PYTHON_RELEASE=" .. tostring(data.managedPythonRelease or "") .. "\n")
    f:write("MANAGED_PYTHON_PLATFORM=" .. tostring(data.managedPythonPlatform or "") .. "\n")
    f:write("MANAGED_PYTHON_ARCH=" .. tostring(data.managedPythonArch or "") .. "\n")
    f:write("MANAGED_PYTHON_URL=" .. tostring(data.managedPythonUrl or "") .. "\n")
    f:write("MANAGED_PYTHON_SHA256_OK=" .. tostring(data.managedPythonSha256Ok or "") .. "\n")
    f:write("MANAGED_PYTHON_PATH=" .. tostring(data.managedPythonPath or "") .. "\n")
    f:write("MANAGED_PYTHON_REPLACED=" .. tostring(data.managedPythonReplaced or "") .. "\n")
    f:write("MANAGED_PYTHON_ROLLBACK=" .. tostring(data.managedPythonRollback or "") .. "\n")
    f:write("SYSTEM_PYTHON_PATH=" .. tostring(data.systemPythonPath or "") .. "\n")
    f:write("SYSTEM_PYTHON_VERSION=" .. tostring(data.systemPythonVersion or "") .. "\n")
    f:write("SYSTEM_PYTHON_USED=" .. tostring(data.systemPythonUsed or "") .. "\n")
    f:write("VENV_PYTHON_PATH=" .. tostring(data.venvPythonPath or "") .. "\n")
    f:write("PYTHON_PATH=" .. tostring(data.pythonPath or "") .. "\n")
    f:write("FFMPEG_PATH=" .. tostring(data.ffmpegPath or "") .. "\n")
    f:write("RUNTIME_BASE=" .. tostring(data.runtimeBase or "") .. "\n")
    f:write("STATUS=" .. tostring(data.status or "") .. "\n")
    f:write("BOOTSTRAP_STATUS=" .. tostring(data.bootstrapStatus or "") .. "\n")
    f:write("BOOTSTRAP_REASON=" .. tostring(data.bootstrapReason or "") .. "\n")
    f:write("VERIFICATION=" .. tostring(data.verification or "") .. "\n")
    f:write("AUDIO_SEPARATOR=" .. tostring(data.audioSeparator or "") .. "\n")
    f:write("AUDIO_SEPARATOR_IMPORT=" .. tostring(data.audioSeparatorImport or "") .. "\n")
    f:write("AUDIO_SEPARATOR_DEPS_COMPLETE=" .. tostring(data.audioSeparatorDepsComplete or "") .. "\n")
    f:write("BACKEND_DEPS_COMPLETE=" .. tostring(data.backendDepsComplete or "") .. "\n")
    f:write("BACKEND_DEPS_REASON=" .. tostring(data.backendDepsReason or "") .. "\n")
    f:write("BUILD_TOOLS_MISSING=" .. tostring(data.buildToolsMissing or "") .. "\n")
    f:write("STEMWERK_CORE=" .. tostring(data.stemwerkCore or "") .. "\n")
    f:write("TORCH_VERSION=" .. tostring(data.torchVersion or "") .. "\n")
    f:write("TORCHAUDIO_VERSION=" .. tostring(data.torchaudioVersion or "") .. "\n")
    f:write("TORCHVISION_VERSION=" .. tostring(data.torchvisionVersion or "") .. "\n")
    f:write("NUMPY_VERSION=" .. tostring(data.numpyVersion or "") .. "\n")
    f:write("NUMBA_VERSION=" .. tostring(data.numbaVersion or "") .. "\n")
    f:write("LLVMLITE_VERSION=" .. tostring(data.llvmliteVersion or "") .. "\n")
    f:write("AUDIO_SEPARATOR_VERSION=" .. tostring(data.audioSeparatorVersion or "") .. "\n")
    f:write("ONNXRUNTIME_VERSION=" .. tostring(data.onnxruntimeVersion or "") .. "\n")
    f:write("SAMPLERATE_VERSION=" .. tostring(data.samplerateVersion or "") .. "\n")
    f:write("SAMPLERATE_MODULE_PATH=" .. tostring(data.samplerateModulePath or "") .. "\n")
    f:write("SAMPLERATE_DYLIB_PATH=" .. tostring(data.samplerateDylibPath or "") .. "\n")
    f:write("SAMPLERATE_DYLIB_ARCH=" .. tostring(data.samplerateDylibArch or "") .. "\n")
    f:write("SAMPLERATE_PLATFORM_MACHINE=" .. tostring(data.sampleratePlatformMachine or "") .. "\n")
    f:write("SAMPLERATE_SYSCONFIG_PLATFORM=" .. tostring(data.samplerateSysconfigPlatform or "") .. "\n")
    f:write("SAMPLERATE_ARCH_MATCH=" .. tostring(data.samplerateArchMatch or "") .. "\n")
    f:write("SAMPLERATE_REPAIR_ATTEMPTED=" .. tostring(data.samplerateRepairAttempted or "") .. "\n")
    f:write("TORCH_SUPPORTED=" .. tostring(data.torchSupported or "") .. "\n")
    f:write("TORCHAUDIO_PRESENT=" .. tostring(data.torchaudioPresent or "") .. "\n")
    f:write("RUNTIME_DRIFT_DETECTED=" .. tostring(data.runtimeDriftDetected or "") .. "\n")
    f:write("RUNTIME_DRIFT_REASON=" .. tostring(data.runtimeDriftReason or "") .. "\n")
    f:write("RUNTIME_DRIFT_DETAIL=" .. tostring(data.runtimeDriftDetail or "") .. "\n")
    f:write("RUNTIME_VERIFY_DETAIL=" .. tostring(data.runtimeVerifyDetail or "") .. "\n")
    f:write("TORCH_RUNTIME_POLICY=" .. tostring(data.torchRuntimePolicy or "") .. "\n")
    f:write("CUDA_AVAILABLE=" .. tostring(data.cudaAvailable or "") .. "\n")
    f:write("CUDA_COUNT=" .. tostring(data.cudaCount or "") .. "\n")
    f:write("TORCH_HIP=" .. tostring(data.torchHip or "") .. "\n")
    f:write("SELECTED_TORCH_INDEX=" .. tostring(data.selectedTorchIndex or "") .. "\n")
    f:write("SELECTED_TORCH_STACK=" .. tostring(data.selectedTorchStack or "") .. "\n")
    f:write("ROCM_DETECTED_DEVICES=" .. tostring(data.rocmDetectedDevices or "") .. "\n")
    f:write("ROCM_SELECTED_DEVICE=" .. tostring(data.rocmSelectedDevice or "") .. "\n")
    f:write("ROCM_FALLBACK_REASON=" .. tostring(data.rocmFallbackReason or "") .. "\n")
    f:write("DRUMSEP_STATUS=" .. tostring(data.drumsepStatus or "") .. "\n")
    f:write("DKS_SUPPORTED=" .. tostring(data.dksSupported or "") .. "\n")
    f:write("NORMAL_STEMS_SUPPORTED=" .. tostring(data.normalStemsSupported or "") .. "\n")
    f:write("DEVICE_NAMES=" .. tostring(data.deviceNames or "") .. "\n")
    if data.envJson and data.envJson ~= "" then
        f:write("ENV_JSON=" .. tostring(data.envJson) .. "\n")
    end
    if deviceOut and deviceOut ~= "" then
        f:write("DEVICES_OUTPUT_BEGIN\n")
        f:write(deviceOut)
        if deviceOut:sub(-1) ~= "\n" then
            f:write("\n")
        end
        f:write("DEVICES_OUTPUT_END\n")
    end
    local flushOk, flushErr = f:flush()
    local closeOk, closeErr = f:close()
    if not flushOk or not closeOk then
        pcall(os.remove, tmpPath)
        return false, "write_failed:" .. tostring(flushErr or closeErr)
    end
    return replaceFileWindowsSafe(tmpPath, path)
end

function readReadyState(runtime)
    if not runtime or not runtime.runtimeState or runtime.runtimeState == "" then
        return {}
    end
    return parseStateFile(runtime.runtimeState .. PATH_SEP .. "ready_to_go.env")
end

-- Ready-state currentness classifier ----------------------------------------
-- ready_to_go.env is written by the platform bootstrap scripts (not by this
-- reader) as a snapshot of whatever readiness/preflight run happened to run
-- last. READY_TO_GO_LAST_CHECK_UTC records WHEN that snapshot was produced,
-- but nothing in the file today proves it was produced BY the Setup
-- invocation currently reading it -- there is no invocation/generation id.
-- Age is therefore not identity: a five-second-old ready_to_go.env is
-- exactly as unlinked to "this Check" as a five-month-old one. Every ordinary
-- Setup/Check/Repair read of ready_to_go.env must go through this single
-- classifier so there is exactly one freshness/currentness policy, and it
-- must never report "current_for_this_invocation" -- that value is reserved
-- for a future round that adds real invocation-linkage to the bootstrap
-- writers (out of scope here; writers are not touched by this fix). The
-- possible currentness values are the plain strings "cached", "historical",
-- "invalid" and (reserved, never produced here) "current_for_this_invocation"
-- -- not named locals, to stay within this file's top-level local budget.
function classifyReadyState(readyState)
    readyState = readyState or {}
    local status = trim(readyState.READY_TO_GO_STATUS or "")
    local detail = trim(readyState.READY_TO_GO_DETAIL or "")
    local lastCheckUtc = trim(readyState.READY_TO_GO_LAST_CHECK_UTC or "")
    if status == "" then
        return {
            currentness = "invalid",
            status = "",
            detail = detail,
            lastCheckUtc = lastCheckUtc,
        }
    end
    return {
        -- A timestamp is provenance/display information only (see module
        -- comment above) -- its presence upgrades "historical" (status with
        -- no dating at all) to "cached" (status we can at least date), never
        -- to "current_for_this_invocation".
        currentness = (lastCheckUtc ~= "") and "cached" or "historical",
        status = status,
        detail = detail,
        lastCheckUtc = lastCheckUtc,
    }
end

-- Formats a classifyReadyState() result as a single human-readable line for
-- Copy Summary / support-bundle text, always labelled as cached/historical
-- provenance -- never phrased as a current fact.
function formatCachedReadyStateLine(classified)
    classified = classified or {}
    if classified.currentness == "invalid" then
        return "Previous readiness check: none recorded"
    end
    local label = (classified.currentness == "cached") and "cached" or "historical, no timestamp"
    local when = (classified.lastCheckUtc ~= "") and (" at " .. classified.lastCheckUtc) or ""
    local detail = (classified.detail ~= "") and (" (" .. classified.detail .. ")") or ""
    return "Previous readiness check (" .. label .. when .. "): " .. classified.status .. detail
end

local function copyStateTable(input)
    local out = {}
    for k, v in pairs(input or {}) do
        out[k] = v
    end
    return out
end

local function readyStateIndicatesHealthyRuntime(readyState, capState)
    readyState = readyState or {}
    capState = capState or {}
    local readyStatus = trim(readyState.READY_TO_GO_STATUS or "")
    local mainRuntimeStatus = trim(readyState.MAIN_RUNTIME_STATUS or "")
    local drumsepRuntimeStatus = trim(readyState.DRUMSEP_READY_RUNTIME_STATUS or "")
    local drumsepModelStatus = trim(readyState.DRUMSEP_READY_MODEL_STATUS or "")
    local audioSeparator = trim(capState.AUDIO_SEPARATOR or "")
    local stemwerkCore = trim(capState.STEMWERK_CORE or "")
    local capVerification = trim(capState.VERIFICATION or "")
    return readyStatus == "ok"
        and mainRuntimeStatus == "ok"
        and (drumsepRuntimeStatus == "" or drumsepRuntimeStatus == "ok" or drumsepRuntimeStatus == "skipped")
        and (drumsepModelStatus == "" or drumsepModelStatus == "ok" or drumsepModelStatus == "skipped")
        and (audioSeparator == "" or audioSeparator == "ok")
        and (stemwerkCore == "" or stemwerkCore == "ok")
        and (capVerification == "" or capVerification == "ok")
end

local function resolveVerifyOnlyPythonPath(runtime, state, capState)
    local candidates = {
        capState.VENV_PYTHON_PATH or "",
        capState.PYTHON_PATH or "",
        state.VENV_PYTHON_PATH or "",
        state.VENV_PYTHON or "",
        state.PYTHON_PATH or "",
        (runtime and runtime.venvPython) or "",
    }
    for _, candidate in ipairs(candidates) do
        local resolved = resolvePath(candidate)
        if resolved ~= "" and fileExists(resolved) and canRunPython(resolved) then
            return resolved
        end
    end
    return ""
end

local function resolveVerifyOnlyFfmpegPath(state, capState)
    local candidates = {
        getExt("ffmpegPath"),
        capState.FFMPEG_PATH or "",
        state.FFMPEG_PATH or "",
        resolveUnixFfmpegFallback(),
    }
    for _, candidate in ipairs(candidates) do
        local resolved = resolvePath(candidate)
        local pairOk = resolved ~= "" and canRunFfmpegPair(resolved)
        if pairOk then
            return resolved
        end
    end
    return ""
end

local function buildVerifyOnlyState(runtime, state, capState, readyState)
    local out = copyStateTable(state or {})
    local readyHealthy = readyStateIndicatesHealthyRuntime(readyState, capState)
    local pythonPath = resolveVerifyOnlyPythonPath(runtime, out, capState or {})
    if pythonPath ~= "" then
        out.PYTHON_PATH = pythonPath
    end
    local venvPython = resolvePath(firstNonEmpty(
        capState.VENV_PYTHON_PATH,
        out.VENV_PYTHON_PATH,
        out.VENV_PYTHON,
        runtime and runtime.venvPython or ""
    ))
    if venvPython ~= "" and fileExists(venvPython) and canRunPython(venvPython) then
        out.VENV_PYTHON = venvPython
        out.VENV_PYTHON_PATH = venvPython
        if OS == "macOS" then
            out.PYTHON_PATH = venvPython
        end
    end
    local ffmpegPath = resolveVerifyOnlyFfmpegPath(out, capState or {})
    if ffmpegPath ~= "" then
        out.FFMPEG_PATH = ffmpegPath
    end
    local staleFailedVerification = (
        readyHealthy
        and trim(out.STATUS or "") == "ok"
        and trim(capState.BOOTSTRAP_STATUS or "") ~= "failed"
        and trim(capState.VERIFICATION or "") == "failed"
    )
    if staleFailedVerification and trim(out.RUNTIME_VERIFY_DETAIL or "") ~= "" then
        out.RUNTIME_VERIFY_DETAIL = "not_checked"
    end
    return out, readyHealthy, staleFailedVerification
end

-- Hardware-level fact, independent of any runtime/profile/backend state:
-- Intel macOS never supports Drum Kit Split. Mirrors intelMacDksPolicyBlocked()
-- in the main STEMwerk.lua processing GUI, which already correctly hides
-- Direct Kit/Kit Split controls there -- Setup runs as its own separate
-- REAPER script/process and cannot call that function directly, so this is
-- the one Setup-side definition every Setup UI surface below reuses, rather
-- than each re-deriving (or forgetting to derive) the same OS/MAC_ARCH fact.
function isIntelMacDksUnsupported()
    return OS == "macOS" and MAC_ARCH == "x86_64"
end

function resolveDrumsepPolicyState(readyState, profile, backend)
    readyState = readyState or {}
    local drumsepStatus = trim(readyState.DRUMSEP_STATUS or "")
    local dksSupported = trim(readyState.DKS_SUPPORTED or "")
    local normalStemsSupported = trim(readyState.NORMAL_STEMS_SUPPORTED or "")
    local readyDetail = trim(readyState.READY_TO_GO_DETAIL or "")
    local runtimeStatus = trim(readyState.DRUMSEP_READY_RUNTIME_STATUS or "")
    local modelStatus = trim(readyState.DRUMSEP_READY_MODEL_STATUS or "")
    local mainRuntimeStatus = trim(readyState.MAIN_RUNTIME_STATUS or "")

    if drumsepStatus == "" and isIntelMacDksUnsupported()
        and profile == "mac-cpu"
        and backend == "cpu"
        and (readyDetail == "unsupported_mac_intel" or runtimeStatus == "skipped" or modelStatus == "skipped")
    then
        drumsepStatus = "unsupported_mac_intel"
    end
    if drumsepStatus == "" then
        if runtimeStatus == "ok" and modelStatus == "ok" then
            drumsepStatus = "ready"
        elseif runtimeStatus == "skipped" or modelStatus == "skipped" then
            drumsepStatus = "skipped"
        else
            drumsepStatus = "missing"
        end
    end

    if dksSupported == "" then
        dksSupported = drumsepStatus == "unsupported_mac_intel" and "false" or "true"
    end
    if normalStemsSupported == "" then
        if mainRuntimeStatus == "ok" or trim(readyState.READY_TO_GO_STATUS or "") == "ok" then
            normalStemsSupported = "true"
        else
            normalStemsSupported = "false"
        end
    end
    return drumsepStatus, dksSupported, normalStemsSupported
end

local function updateBootstrapEnv(path, kv)
    if not path or path == "" or type(kv) ~= "table" then return false end
    local lines = {}
    local seen = {}
    local f = io.open(path, "r")
    if f then
        for line in f:lines() do
            local key = line:match("^([A-Z0-9_]+)=")
            if key and kv[key] ~= nil then
                lines[#lines + 1] = key .. "=" .. tostring(kv[key])
                seen[key] = true
            else
                lines[#lines + 1] = line
            end
        end
        f:close()
    end
    for k, v in pairs(kv) do
        if not seen[k] then
            lines[#lines + 1] = k .. "=" .. tostring(v)
        end
    end
    local out = io.open(path, "w")
    if not out then return false end
    for _, line in ipairs(lines) do
        out:write(line .. "\n")
    end
    out:close()
    return true
end

local readBootstrapPid
local writeBootstrapGuard
local isProcessAlive
local safePerformPostBootstrap

local function psSingleQuote(value)
    local quoted = tostring(value or "")
    quoted = quoted:gsub("'", "''")
    return "'" .. quoted .. "'"
end

local function readBootstrapGuard(path)
    if not PATH_HELPER or not path or path == "" then
        return {}
    end
    local ok, data = pcall(PATH_HELPER.readEnvFile, path)
    if ok and type(data) == "table" then
        return data
    end
    return {}
end

local function inspectBootstrapGuard(guardPath, pidFile)
    local guard = readBootstrapGuard(guardPath)
    if guard.STATUS ~= "running" then
        return "idle", guard, nil, false
    end

    local pid = readBootstrapPid(pidFile)
    if not pid and guard.PID and guard.PID ~= "" then
        pid = tonumber(guard.PID) or tonumber(trim(guard.PID))
    end
    local pidAlive = pid and isProcessAlive(pid) or false
    if pid and pidAlive then
        return "running", guard, pid, true
    end
    if pid and not pidAlive then
        return "stale", guard, pid, false
    end

    local updatedAt = tonumber(guard.UPDATED_AT) or 0
    local age = updatedAt > 0 and (os.time() - updatedAt) or (BOOTSTRAP_GUARD_STALE_SECONDS + 1)
    if age <= BOOTSTRAP_GUARD_STARTUP_GRACE_SECONDS then
        return "starting", guard, pid, false
    end

    return "stale", guard, pid, false
end

local function isBootstrapBusy(guardPath, pidFile)
    local state, guard, pid = inspectBootstrapGuard(guardPath, pidFile)
    if state == "running" or state == "starting" then
        return true, tostring(guard.SCRIPT_PATH or ""), pid
    end
    if state == "stale" then
        return false, tostring(guard.SCRIPT_PATH or ""), pid, "stale"
    end
    return false, "", nil, "idle"
end

local function recoverStaleBootstrapGuard(guardPath, pidFile)
    local state, guard = inspectBootstrapGuard(guardPath, pidFile)
    if state ~= "stale" then
        return false
    end
    writeBootstrapGuard(
        guardPath,
        "failed",
        "stale_bootstrap_run",
        tostring(guard.SCRIPT_PATH or "")
    )
    return true
end

local function isWindowsProcessAlive(pid)
    if type(pid) ~= "number" and type(pid) ~= "string" then return false end
    if type(pid) == "string" and not pid:match("^[1-9]%d*$") then return false end
    local numericPid = tonumber(pid)
    if not numericPid or numericPid <= 0 or numericPid == math.huge or numericPid ~= math.floor(numericPid) then return false end
    local pidText = tostring(numericPid)
    local filter = quoteArg("PID eq " .. pidText)
    if not filter then return false end
    local cmd = "tasklist /FI " .. filter .. " /NH /FO CSV 2>nul"
    local h = io.popen(cmd)
    if not h then
        return false
    end
    local output = h:read("*a") or ""
    h:close()
    return output:find("," .. tostring(pid) .. ",", 1, true) ~= nil
        or output:find(',"' .. tostring(pid) .. '",', 1, true) ~= nil
end

isProcessAlive = function(pid)
    if OS == "Windows" then
        return isWindowsProcessAlive(pid)
    end
    local ok = os.execute("kill -0 " .. tostring(pid) .. " >/dev/null 2>&1")
    return (ok == true or ok == 0)
end

readBootstrapPid = function(pidFile)
    local f = io.open(pidFile, "r")
    if not f then
        return nil
    end
    local pidText = trim(f:read("*a") or "")
    f:close()
    local pid = tonumber(pidText)
    if pid then
        return pid
    end
    return nil
end

writeBootstrapGuard = function(guardPath, status, reason, scriptPath, pid)
    if not PATH_HELPER then return end
    PATH_HELPER.writeEnvFile(guardPath, {
        STATUS = status,
        REASON = reason,
        SCRIPT_PATH = scriptPath or "",
        UPDATED_AT = os.time(),
        PID = pid and tostring(pid) or "",
    })
end

local function showStatusWindow(stateFile, logFile, finalMessage)
    if not gfx then
        if finalMessage then
            msgBox("STEMwerk Setup", finalMessage, finalMessage:find("failed") and 16 or 0)
        end
        return
    end

    local state = parseStateFile(stateFile)
    local msg = finalMessage
    if not msg or msg == "" then
        local tail = readTail(logFile, 24)
        local lastLogLine = extractLastLogLine(tail)
        local lines = {
            "Setup status: " .. prettySetupStatus(state.STATUS or "unknown"),
        }
        if state.STATUS_REASON and state.STATUS_REASON ~= "" then
            lines[#lines + 1] = "Reason: " .. tostring(prettySetupReason(state.STATUS_REASON))
        end
        if lastLogLine ~= "" then
            lines[#lines + 1] = "Last log line: " .. tostring(lastLogLine)
        end
        if state.PYTHON_PATH or state.VENV_PYTHON then
            lines[#lines + 1] = "Python: " .. tostring(state.PYTHON_PATH or state.VENV_PYTHON or "")
        end
        if state.FFMPEG_PATH then
            lines[#lines + 1] = "FFmpeg: " .. tostring(state.FFMPEG_PATH or "")
        end
        lines[#lines + 1] = "Log: " .. tostring(logFile or "")
        msg = table.concat(lines, "\n")
    end
    msgBox("STEMwerk Setup", msg, (tostring(msg):find("failed") and 16) or 0)
end

local function waitForBootstrapState(stateFile, logFile, runtimeState)
    local pidFile = runtimeState .. PATH_SEP .. "bootstrap.pid"
    local started = os.time()
    local status
    local done = false
    while not done do
        status = parseStateFile(stateFile)
        if status.STATUS == "ok" or status.STATUS == "missing_python" or status.STATUS == "missing_ffmpeg" or status.STATUS == "deps_failed" or status.STATUS == "venv_failed" then
            done = true
            break
        end
        local pid = readBootstrapPid(pidFile)
        if pid then
            local ok = isProcessAlive(pid)
            if not ok then
                done = true
                break
            end
        end
        if os.time() - started > 1800 then
            done = true
            break
        end
        os.execute("sleep 0.2")
    end
    status = parseStateFile(stateFile)
    local final = (status.STATUS == "ok") or (status.STATUS == nil and status.PYTHON_PATH ~= nil and status.FFMPEG_PATH ~= nil)
    showStatusWindow(stateFile, logFile, final and "Bootstrap completed." or "Bootstrap failed.")
    return final, status
end

local function runBootstrap(runtime)
    local stateFile = runtime.runtimeState .. PATH_SEP .. "bootstrap.env"
    local logFile = runtime.runtimeLogs .. PATH_SEP .. "bootstrap.log"
    if not setupPrepareRuntimeDirectories(runtime) then
        return false, stateFile, logFile, { STATUS = "error", ERROR = "directory_creation_failed" }
    end

    if OS == "Windows" then
        return false, stateFile, logFile, {
            STATUS = "disabled",
            STATUS_REASON = "windows_installer_only",
        }
    end

    local scriptPath = PATH_HELPER.getBootstrapScriptPath(INSTALL_ROOT, OS, PATH_SEP)
    local cmd
    if OS == "macOS" then
        cmd = '/bin/sh ' .. quoteArg(scriptPath)
            .. " --runtime-base " .. quoteArg(runtime.base)
            .. " --state-file " .. quoteArg(stateFile)
            .. " --log-file " .. quoteArg(logFile)
    else
        cmd = '/bin/sh ' .. quoteArg(scriptPath)
            .. " --runtime-base " .. quoteArg(runtime.base)
            .. " --state-file " .. quoteArg(stateFile)
            .. " --log-file " .. quoteArg(logFile)
    end

    local guardPath = PATH_HELPER.getBootstrapGuardPath(runtime.runtimeState, PATH_SEP)
    if not fileExists(scriptPath) then
        PATH_HELPER.writeEnvFile(guardPath, {
            STATUS = "failed",
            REASON = "missing_bootstrap",
            SCRIPT_PATH = scriptPath,
            UPDATED_AT = os.time(),
        })
        msgBox("STEMwerk Setup", "Bootstrap script missing:\n\n" .. tostring(scriptPath), 0)
        return false, stateFile, logFile
    end

    PATH_HELPER.writeEnvFile(guardPath, {
        STATUS = "running",
        REASON = "launching",
        SCRIPT_PATH = scriptPath,
        UPDATED_AT = os.time(),
    })

    if OS == "Linux" then
        local pidFile = runtime.runtimeState .. PATH_SEP .. "bootstrap.pid"
        local background = cmd .. " </dev/null >" .. quoteArg(logFile) .. " 2>&1 & echo $! > " .. quoteArg(pidFile)
        local launchRc = select(1, exec(background, 1800000))
        if launchRc ~= 0 then
            PATH_HELPER.writeEnvFile(guardPath, {
                STATUS = "failed",
                REASON = "launch_failed",
                SCRIPT_PATH = scriptPath,
                UPDATED_AT = os.time(),
            })
            return false, stateFile, logFile
        end
        local final, status = waitForBootstrapState(stateFile, logFile, runtime.runtimeState)
        PATH_HELPER.writeEnvFile(guardPath, {
            STATUS = final and "ok" or "failed",
            REASON = final and "completed" or "bootstrap_failed",
            SCRIPT_PATH = scriptPath,
            UPDATED_AT = os.time(),
        })
        return final, stateFile, logFile, status
    end

    local rc = select(1, exec(cmd, 1800000))
    if rc == 0 then
        local state = parseStateFile(stateFile)
        PATH_HELPER.writeEnvFile(guardPath, {
            STATUS = "ok",
            REASON = "completed",
            SCRIPT_PATH = scriptPath,
            UPDATED_AT = os.time(),
        })
        return true, stateFile, logFile, state
    end
    PATH_HELPER.writeEnvFile(guardPath, {
        STATUS = "failed",
        REASON = "launch_failed",
        SCRIPT_PATH = scriptPath,
        UPDATED_AT = os.time(),
    })
    return false, stateFile, logFile, parseStateFile(stateFile)
end

local function launchWindowsBootstrap(runtime, stateFile, logFile, scriptPath)
    return false
end

local WINDOWS_SETUP = nil

local function windowsDrawStatus(state, logLines, pidAlive, pid)
    local w, h = gfx.w, gfx.h
    local lastLogLine = extractLastLogLine(logLines or {})
    gfx.set(0, 0, 0, 1)
    gfx.rect(0, 0, w, h, 1)
    gfx.set(1, 1, 1, 1)

    local y = 16
    drawStemwerkTitleWindows(y, 26)
    y = y + 30

    gfx.setfont(1, "Arial", 18)
    gfx.x = 18
    gfx.y = y
    gfx.drawstr("Windows bootstrap in progress")
    y = y + 24
    gfx.setfont(1, "Arial", 18)
    gfx.x = 18
    gfx.y = y
    gfx.drawstr("Phase: " .. ((state.STATUS == "running" or state.STATUS == "" or not state.STATUS) and "Bootstrapping" or "Finalizing"))
    y = y + 22

    local statusLine = "Status: " .. tostring(prettySetupStatus(state.STATUS or "running"))
    gfx.x = 18
    gfx.y = y
    gfx.drawstr(statusLine)
    y = y + 20
    if state.STATUS_REASON and state.STATUS_REASON ~= "" then
        gfx.x = 18
        gfx.y = y
        gfx.drawstr("Reason: " .. tostring(windowsSafeReasonText(prettySetupReason(state.STATUS_REASON))))
        y = y + 20
    end
    if lastLogLine ~= "" then
        gfx.x = 18
        gfx.y = y
        gfx.drawstr("Last log: " .. tostring(lastLogLine))
        y = y + 20
    end

    gfx.x = 18
    gfx.y = y
    gfx.drawstr("Python: " .. tostring(state.PYTHON_PATH or state.VENV_PYTHON or ""))
    y = y + 20
    gfx.x = 18
    gfx.y = y
    gfx.drawstr("FFmpeg: " .. tostring(state.FFMPEG_PATH or ""))
    y = y + 20
    gfx.x = 18
    gfx.y = y
    gfx.drawstr("PID: " .. tostring(pid or "") .. " (alive: " .. tostring(pidAlive) .. ")")
    y = y + 20
    gfx.x = 18
    gfx.y = y
    gfx.drawstr("Log: " .. tostring(WINDOWS_SETUP.logFile))
    y = y + 20
    gfx.x = 18
    gfx.y = y
    gfx.drawstr("Recent log lines (newest last):")
    y = y + 20

    gfx.setfont(1, "Courier New", 16)
    for _, line in ipairs(logLines) do
        local wrapped = wrapLine(line, 120)
        for _, wl in ipairs(wrapped) do
            gfx.x = 18
            gfx.y = y
            gfx.drawstr(wl)
            y = y + 18
        end
    end
end

local function drawWindowsFinal(finalLines, finalSuccess)
    local w, h = gfx.w, gfx.h
    gfx.set(0, 0, 0, 1)
    gfx.rect(0, 0, w, h, 1)
    gfx.set(1, 1, 1, 1)

    local y = 18
    drawStemwerkTitleWindows(y, 26)
    y = y + 30
    gfx.setfont(1, "Arial Bold", 28)
    gfx.x = 18
    gfx.y = y
    if finalSuccess then
        gfx.set(0.2, 0.9, 0.2, 1)
        local headline = "Setup complete — run STEMwerk.lua from the REAPER Action List"
        local wrapped = wrapLine(headline, 90)
        for _, wl in ipairs(wrapped) do
            gfx.drawstr(wl)
            y = y + 26
            gfx.x = 18
            gfx.y = y
        end
        y = y - 26
    else
        gfx.set(1.0, 0.4, 0.1, 1)
        gfx.drawstr("Setup was not completely successful.")
    end
    gfx.set(1, 1, 1, 1)
    y = y + 34

    gfx.setfont(1, "Arial", 18)
    local startIdx = 1
    if finalSuccess and finalLines and finalLines[1] == "Setup complete — run STEMwerk.lua from the REAPER Action List" then
        startIdx = 2
    elseif (not finalSuccess) and finalLines and finalLines[1] == "Setup was not completely successful." then
        startIdx = 2
    end
    for i = startIdx, #(finalLines or {}) do
        local line = finalLines[i]
        local wrapped = wrapLine(line, 120)
        for _, wl in ipairs(wrapped) do
            gfx.x = 18
            gfx.y = y
            gfx.drawstr(wl)
            y = y + 18
        end
    end

    gfx.setfont(1, "Arial", 14)
    gfx.x = 18
    gfx.y = h - 28
    gfx.drawstr("Press Esc or close this window to continue.")

    if WINDOWS_SETUP and finalSuccess then
        local btnW = 200
        local btnH = 26
        local btnY = h - 64
        WINDOWS_SETUP.buttons = {
            { label = "Open Action List", x = 18, y = btnY, w = btnW, h = btnH, action = "open_action_list" },
        }
        gfx.setfont(1, "Arial", 13)
        for _, b in ipairs(WINDOWS_SETUP.buttons) do
            drawButton(b.label, b.x, b.y, b.w, b.h)
        end
    end
end

local function finalizeWindowsSetup(result)
    if not WINDOWS_SETUP or not result then return end
    WINDOWS_SETUP.finalized = true
    local finalMessage = (type(result) == "table" and type(result.finalMessage) == "table") and result.finalMessage or {
        "Setup was not completely successful.",
        "Reason: invalid result payload."
    }
    WINDOWS_SETUP.finalMessage = finalMessage
    WINDOWS_SETUP.finalSuccess = result.success == true
    WINDOWS_SETUP.summaryText = table.concat(finalMessage, "\n")
    writeBootstrapGuard(
        WINDOWS_SETUP.guardPath,
        WINDOWS_SETUP.finalSuccess and "ok" or "failed",
        WINDOWS_SETUP.finalSuccess and "completed" or "bootstrap_failed",
        WINDOWS_SETUP.bootstrapScript,
        readBootstrapPid(WINDOWS_SETUP.pidFile)
    )
end

local function windowsSetupTick()
    if not WINDOWS_SETUP or not gfx then return end

    local optionalRuntimeMode = WINDOWS_SETUP.mode == "drumsep-runtime"
        or WINDOWS_SETUP.mode == "drumsep-cuda-runtime"
        or WINDOWS_SETUP.mode == "drumsep-rocm-runtime"
        or WINDOWS_SETUP.mode == "drumsep-directml-runtime"
    local function buildOptionalRuntimeResult(localState)
        localState = type(localState) == "table" and localState or {}
        local isCuda = WINDOWS_SETUP.mode == "drumsep-cuda-runtime"
        local isRocm = WINDOWS_SETUP.mode == "drumsep-rocm-runtime"
        local isDirectml = WINDOWS_SETUP.mode == "drumsep-directml-runtime"
        local runtimeLabel = "Kit Split runtime"
        if isCuda then
            runtimeLabel = "Kit Split CUDA runtime"
        elseif isRocm then
            runtimeLabel = "Kit Split ROCm runtime"
        elseif isDirectml then
            runtimeLabel = "Kit Split DirectML runtime"
        end
        local modelStatus = trim(localState.DRUMSEP_CUDA_MODEL_STATUS or localState.DRUMSEP_DIRECTML_MODEL_STATUS or localState.DRUMSEP_ROCM_MODEL_STATUS or localState.DRUMSEP_MODEL_STATUS or "")
        local runtimePython = trim(localState.DRUMSEP_CUDA_PYTHON or localState.DRUMSEP_DIRECTML_PYTHON or localState.DRUMSEP_ROCM_PYTHON or localState.DRUMSEP_PYTHON or localState.PYTHON_PATH or "")
        local modelFile = trim(localState.DRUMSEP_CUDA_MODEL_FILE or localState.DRUMSEP_DIRECTML_MODEL_FILE or localState.DRUMSEP_ROCM_MODEL_FILE or localState.DRUMSEP_MODEL_FILE or "")
        local modelYaml = trim(localState.DRUMSEP_CUDA_MODEL_YAML or localState.DRUMSEP_DIRECTML_MODEL_YAML or localState.DRUMSEP_ROCM_MODEL_YAML or localState.DRUMSEP_MODEL_YAML or "")
        local status = trim(localState.STATUS or localState.DRUMSEP_CUDA_RUNTIME_STATUS or localState.DRUMSEP_DIRECTML_RUNTIME_STATUS or localState.DRUMSEP_ROCM_RUNTIME_STATUS or localState.DRUMSEP_RUNTIME_STATUS or "")
        local reason = trim(localState.STATUS_REASON or localState.DRUMSEP_CUDA_RUNTIME_DETAIL or localState.DRUMSEP_DIRECTML_RUNTIME_DETAIL or localState.DRUMSEP_ROCM_RUNTIME_DETAIL or localState.DRUMSEP_RUNTIME_DETAIL or "")
        if status == "ok" then
            return {
                success = true,
                finalMessage = {
                    runtimeLabel .. " is ready.",
                    "Python: " .. (runtimePython ~= "" and runtimePython or "(unknown)"),
                    "Model status: " .. (modelStatus ~= "" and modelStatus or "ok"),
                    "Model file: " .. (modelFile ~= "" and modelFile or "(unknown)"),
                    "Model YAML: " .. (modelYaml ~= "" and modelYaml or "(unknown)"),
                    "Log: " .. tostring(WINDOWS_SETUP.logFile or ""),
                }
            }
        end
        local displayReason = reason ~= "" and reason or (status ~= "" and status or "install_failed")
        return {
            success = false,
            finalMessage = {
                runtimeLabel .. " could not be installed.",
                "Reason: " .. tostring(displayReason),
                "Python: " .. (runtimePython ~= "" and runtimePython or "(missing)"),
                "Model status: " .. (modelStatus ~= "" and modelStatus or "missing"),
                "Model file: " .. (modelFile ~= "" and modelFile or "(missing)"),
                "Model YAML: " .. (modelYaml ~= "" and modelYaml or "(missing)"),
                "Check internet connection and run Support Bundle if this persists.",
                "Log: " .. tostring(WINDOWS_SETUP.logFile or ""),
            }
        }
    end

    local state = parseStateFile(WINDOWS_SETUP.stateFile)
    local logLines = readTail(WINDOWS_SETUP.logFile, 32)
    local pid = readBootstrapPid(WINDOWS_SETUP.pidFile)
    local pidAlive = false
    if pid then
        pidAlive = isWindowsProcessAlive(pid)
    end

    if not WINDOWS_SETUP.finalized then
        local status = state.STATUS or ""
        local elapsed = os.time() - (WINDOWS_SETUP.startedAt or os.time())
        if status ~= "" and status ~= "running" then
            local result
            if optionalRuntimeMode then
                result = buildOptionalRuntimeResult(state)
            else
                result = safePerformPostBootstrap(WINDOWS_SETUP.runtime, WINDOWS_SETUP.stateFile, WINDOWS_SETUP.logFile, status == "ok", state, WINDOWS_SETUP.separatorScript)
            end
            finalizeWindowsSetup(result)
        elseif status == "launch_failed" then
            local result
            if optionalRuntimeMode then
                result = buildOptionalRuntimeResult(state)
            else
                result = safePerformPostBootstrap(WINDOWS_SETUP.runtime, WINDOWS_SETUP.stateFile, WINDOWS_SETUP.logFile, false, state, WINDOWS_SETUP.separatorScript)
            end
            finalizeWindowsSetup(result)
        elseif pid == nil and (status == "" or status == "running") and elapsed >= 5 then
            local result
            if optionalRuntimeMode then
                if state.STATUS == "" or state.STATUS == nil then
                    state.STATUS = "launch_failed"
                    state.STATUS_REASON = "bootstrap_pid_missing"
                end
                result = buildOptionalRuntimeResult(state)
            else
                result = safePerformPostBootstrap(WINDOWS_SETUP.runtime, WINDOWS_SETUP.stateFile, WINDOWS_SETUP.logFile, false, state, WINDOWS_SETUP.separatorScript)
            end
            finalizeWindowsSetup(result)
        elseif pid ~= nil and not pidAlive and (status == "" or status == "running") and elapsed >= 5 then
            local stateDead = parseStateFile(WINDOWS_SETUP.stateFile)
            if stateDead.STATUS == "" or stateDead.STATUS == nil then
                stateDead.STATUS = "pid_dead"
                stateDead.STATUS_REASON = "bootstrap_process_exited"
            end
            local result
            if optionalRuntimeMode then
                result = buildOptionalRuntimeResult(stateDead)
            else
                result = safePerformPostBootstrap(WINDOWS_SETUP.runtime, WINDOWS_SETUP.stateFile, WINDOWS_SETUP.logFile, false, stateDead, WINDOWS_SETUP.separatorScript)
            end
            finalizeWindowsSetup(result)
        elseif elapsed >= 1800 then
            local stateTimeout = parseStateFile(WINDOWS_SETUP.stateFile)
            if stateTimeout.STATUS == "" or stateTimeout.STATUS == nil then
                stateTimeout.STATUS = "timeout"
                stateTimeout.STATUS_REASON = "bootstrap_timeout"
            end
            local result
            if optionalRuntimeMode then
                result = buildOptionalRuntimeResult(stateTimeout)
            else
                result = safePerformPostBootstrap(WINDOWS_SETUP.runtime, WINDOWS_SETUP.stateFile, WINDOWS_SETUP.logFile, false, stateTimeout, WINDOWS_SETUP.separatorScript)
            end
            finalizeWindowsSetup(result)
        end
    end

    if WINDOWS_SETUP.finalized then
        drawWindowsFinal(WINDOWS_SETUP.finalMessage, WINDOWS_SETUP.finalSuccess)
    else
        windowsDrawStatus(state, logLines, pidAlive, pid)
    end

    gfx.update()
    if WINDOWS_SETUP and WINDOWS_SETUP.finalized and WINDOWS_SETUP.buttons then
        local cap = gfx.mouse_cap
        local last = WINDOWS_SETUP.lastMouseCap or 0
        local clicked = (cap & 1) == 1 and (last & 1) == 0
        WINDOWS_SETUP.lastMouseCap = cap
        if clicked then
            for _, b in ipairs(WINDOWS_SETUP.buttons) do
                if isMouseIn(b.x, b.y, b.w, b.h) then
                    if b.action == "open_action_list" then
                        openActionList()
                    end
                    break
                end
            end
        end
    end
    local key = gfx.getchar()
    if key == 27 or key == -1 then
        if not WINDOWS_SETUP.finalized then
            writeBootstrapGuard(WINDOWS_SETUP.guardPath, "failed", "user_closed", WINDOWS_SETUP.bootstrapScript)
            if WINDOWS_SETUP.summaryText == "" then
                local result
                if optionalRuntimeMode then
                    local stateClosed = parseStateFile(WINDOWS_SETUP.stateFile)
                    if stateClosed.STATUS == "" or stateClosed.STATUS == nil then
                        stateClosed.STATUS = "failed"
                        stateClosed.STATUS_REASON = "user_closed"
                    end
                    result = buildOptionalRuntimeResult(stateClosed)
                else
                    result = safePerformPostBootstrap(
                        WINDOWS_SETUP.runtime,
                        WINDOWS_SETUP.stateFile,
                        WINDOWS_SETUP.logFile,
                        false,
                        parseStateFile(WINDOWS_SETUP.stateFile),
                        WINDOWS_SETUP.separatorScript
                    )
                end
                finalizeWindowsSetup(result)
            end
        end
        gfx.quit()
        WINDOWS_SETUP = nil
        return
    end

    reaper.defer(windowsSetupTick)
end

-- Finding 7 (2.3.1.1 adversarial review): global (not local) so the real
-- fail-closed guard below -- and the real production dispatch that decides
-- when to call this function at all -- can be exercised executably by a
-- headless test, instead of only proven by reading the source. No second,
-- test-only dispatch implementation exists anywhere: a test calls this
-- exact function.
function startWindowsSetup(runtime, separatorScript, mode, reuseWindow)
    -- Fail-closed defense in depth: normal Windows install/repair/uninstall
    -- is owned by the external STEMwerk .exe installer, never by this
    -- in-REAPER Setup UI. The choices list this function is dispatched from
    -- no longer offers any action that reaches here on Windows, but if it is
    -- ever still reached -- a stale ExtState value, a direct call, or some
    -- other internal dispatch route -- refuse to mutate anything and point
    -- the user at the real installer instead.
    if OS == "Windows" then
        msgBox(
            "STEMwerk Setup",
            "Windows install, repair, and uninstall are handled by the STEMwerk installer, not by this in-REAPER Setup menu.\n\n"
                .. "Nothing was changed.\n\n"
                .. "Download and run the current STEMwerk-Setup.exe (or the bundled variant) from the STEMwerk-reaper releases page. "
                .. "Use Check only or Save Support Bundle here for read-only diagnostics.",
            0
        )
        return false
    end
    mode = tostring(mode or "repair")
    local isDrumsepRuntime = mode == "drumsep-runtime"
    local isDrumsepCudaRuntime = mode == "drumsep-cuda-runtime"
    local isDrumsepRocmRuntime = mode == "drumsep-rocm-runtime"
    local isDrumsepDirectmlRuntime = mode == "drumsep-directml-runtime"
    local isReadyToGoVerify = mode == "ready-to-go-verify"
    local stateFile = runtime.runtimeState .. PATH_SEP .. ((isDrumsepRuntime and "drumsep_runtime.env") or (isDrumsepCudaRuntime and "drumsep_runtime_cuda.env") or (isDrumsepRocmRuntime and "drumsep_runtime_rocm.env") or (isDrumsepDirectmlRuntime and "drumsep_runtime_directml.env") or (isReadyToGoVerify and "ready_to_go.env") or "bootstrap.env")
    local logFile = runtime.runtimeLogs .. PATH_SEP .. ((isDrumsepRuntime and "drumsep_install.log") or (isDrumsepCudaRuntime and "drumsep_cuda_install.log") or (isDrumsepRocmRuntime and "drumsep_rocm_install.log") or (isDrumsepDirectmlRuntime and "drumsep_directml_install.log") or (isReadyToGoVerify and "ready_to_go_verify.log") or "bootstrap.log")
    local pidFile = runtime.runtimeState .. PATH_SEP .. ((isDrumsepRuntime and "drumsep_runtime.pid") or (isDrumsepCudaRuntime and "drumsep_cuda_runtime.pid") or (isDrumsepRocmRuntime and "drumsep_rocm_runtime.pid") or (isDrumsepDirectmlRuntime and "drumsep_directml_runtime.pid") or (isReadyToGoVerify and "ready_to_go_verify.pid") or "bootstrap.pid")
    local scriptPath = PATH_HELPER.getBootstrapScriptPath(INSTALL_ROOT, OS, PATH_SEP)
    local guardPath = PATH_HELPER.getBootstrapGuardPath(runtime.runtimeState, PATH_SEP)
    if not setupPrepareRuntimeDirectories(runtime) then return false end

    local busy, scriptInUse = isBootstrapBusy(guardPath, pidFile)
    if busy then
        msgBox(
            "STEMwerk Setup",
            "Another setup task is already running.\n\nScript: " .. tostring(scriptInUse or "") .. "\n\nWait for it to finish and try again.",
            0
        )
        return false
    end
    recoverStaleBootstrapGuard(guardPath, pidFile)

    if not fileExists(scriptPath) then
        msgBox("STEMwerk Setup", "Bootstrap script missing:\n\n" .. tostring(scriptPath), 16)
        return false
    end

    local launchMode = (isDrumsepRuntime or isDrumsepCudaRuntime or isDrumsepRocmRuntime or isDrumsepDirectmlRuntime or isReadyToGoVerify) and mode or "repair"
    local powershellPath = os.getenv("SystemRoot")
    if powershellPath and powershellPath ~= "" then
        powershellPath = powershellPath .. "\\System32\\WindowsPowerShell\\v1.0\\powershell.exe"
    else
        powershellPath = "powershell.exe"
    end
    for _, value in ipairs({ powershellPath, scriptPath, runtime.base, stateFile, logFile, pidFile, launchMode }) do
        if not quoteArg(value) then
            msgBox("STEMwerk Setup", "Could not launch Windows setup task: an argument contains an invalid control character.", 16)
            return false
        end
    end
    local cmd = quoteArg(powershellPath)
        .. " -NoProfile -ExecutionPolicy Bypass -Command "
        .. quoteArg(
            "$p = Start-Process -FilePath " .. psSingleQuote(powershellPath)
            .. " -ArgumentList @("
            .. psSingleQuote(quoteArg("-NoProfile")) .. ","
            .. psSingleQuote(quoteArg("-ExecutionPolicy")) .. ","
            .. psSingleQuote(quoteArg("Bypass")) .. ","
            .. psSingleQuote(quoteArg("-File")) .. ","
            .. psSingleQuote(quoteArg(scriptPath)) .. ","
            .. psSingleQuote(quoteArg("-RuntimeBase")) .. ","
            .. psSingleQuote(quoteArg(runtime.base)) .. ","
            .. psSingleQuote(quoteArg("-StateFile")) .. ","
            .. psSingleQuote(quoteArg(stateFile)) .. ","
            .. psSingleQuote(quoteArg("-LogFile")) .. ","
            .. psSingleQuote(quoteArg(logFile)) .. ","
            .. psSingleQuote(quoteArg("-Mode")) .. ","
            .. psSingleQuote(quoteArg(launchMode))
            .. ") -WindowStyle Hidden -PassThru; "
            .. "[System.IO.File]::WriteAllText(" .. psSingleQuote(pidFile) .. ", [string]$p.Id, [System.Text.Encoding]::ASCII)"
        )

    PATH_HELPER.writeEnvFile(stateFile, {
        STATUS = "running",
        STATUS_REASON = "launching",
    })
    writeBootstrapGuard(guardPath, "running", "launching", scriptPath)

    local rc = select(1, exec(cmd, 1800000))
    if rc ~= 0 then
        PATH_HELPER.writeEnvFile(stateFile, {
            STATUS = "launch_failed",
            STATUS_REASON = "launch_failed",
        })
        writeBootstrapGuard(guardPath, "failed", "launch_failed", scriptPath)
        msgBox("STEMwerk Setup", "Could not launch Windows setup task.\n\nScript:\n" .. tostring(scriptPath), 16)
        return false
    end

    if not reuseWindow then
        gfx.init(setupWindowTitle("Windows"), 900, 620, 0, 140, 100)
    end
    WINDOWS_SETUP = {
        runtime = runtime,
        separatorScript = separatorScript,
        stateFile = stateFile,
        logFile = logFile,
        pidFile = pidFile,
        guardPath = guardPath,
        bootstrapScript = scriptPath,
        startedAt = os.time(),
        finalized = false,
        finalSuccess = false,
        summaryText = "",
        mode = launchMode,
    }
    reaper.defer(windowsSetupTick)
    return true
end

local function verifyRuntimePaths(state, publishExtState)
    state = state or {}
    if publishExtState == nil then publishExtState = true end
    local pythonCandidate = state.PYTHON_PATH or ""
    if OS == "macOS" then
        local venvCandidate = trim(state.VENV_PYTHON_PATH or state.VENV_PYTHON or "")
        if venvCandidate ~= "" then
            pythonCandidate = venvCandidate
        end
    end
    local resolvedFfmpegPath = resolvePath(state.FFMPEG_PATH or "")
    if OS ~= "Windows" and (resolvedFfmpegPath == "" or not fileExists(resolvedFfmpegPath) or not canRunFfmpegPair(resolvedFfmpegPath, false)) then
        local autoFfmpegPath = resolveUnixFfmpegFallback()
        if autoFfmpegPath ~= "" then
            resolvedFfmpegPath = resolvePath(autoFfmpegPath)
        end
    end
    local resolved = {
        pythonPath = resolvePath(pythonCandidate ~= "" and pythonCandidate or state.VENV_PYTHON or ""),
        ffmpegPath = resolvedFfmpegPath,
    }
    local errors = {}
    local pythonOk = false
    local ffmpegOk = false
    local ffmpegReason = ""
    local ffprobePath = ""
    local audioOk = false
    local torchRuntime = {
        ok = false,
        torchVersion = "",
        torchaudioVersion = "",
        torchSupported = "unknown",
        torchaudioPresent = "unknown",
        driftDetected = "unknown",
        driftReason = "",
    }
    local detectedPythonVersion = trim(state.DETECTED_PYTHON_VERSION or "")
    local supportedPythonFound = trim(state.SUPPORTED_PYTHON_FOUND or "")
    local supportedPythonRange = trim(state.SUPPORTED_PYTHON_RANGE or "")
    if supportedPythonRange == "" and (OS == "Linux" or OS == "macOS") then
        supportedPythonRange = "3.10-3.12"
    end

    if resolved.pythonPath == "" then
        if trim(state.STATUS_REASON or "") == "python_unsupported" then
            errors[#errors + 1] = "python_unsupported"
        elseif knownRuntimeFailureState(state) and hasPythonDiagnosticPath(state) then
            errors[#errors + 1] = "runtime_incomplete"
        else
            errors[#errors + 1] = "python_missing"
        end
    else
        detectedPythonVersion = detectedPythonVersion ~= "" and detectedPythonVersion or pythonVersionText(resolved.pythonPath)
        if canRunPython(resolved.pythonPath) then
            pythonOk = true
            supportedPythonFound = supportedPythonFound ~= "" and supportedPythonFound or "yes"
            if publishExtState then setExt("pythonPath", resolved.pythonPath) end
        else
            if (OS == "Linux" or OS == "macOS") and detectedPythonVersion ~= "" then
                errors[#errors + 1] = "python_unsupported"
                supportedPythonFound = "no"
            else
                errors[#errors + 1] = "python_unusable"
            end
        end
    end
    if supportedPythonFound == "" then
        supportedPythonFound = pythonOk and "yes" or "no"
    end

    if resolved.ffmpegPath == "" then
        errors[#errors + 1] = "ffmpeg_missing"
    else
        local pairOk, pairReason, resolvedFfprobe = canRunFfmpegPair(resolved.ffmpegPath)
        if pairOk then
            ffmpegOk = true
            ffprobePath = resolvedFfprobe
            if publishExtState then setExt("ffmpegPath", resolved.ffmpegPath) end
        else
            ffmpegReason = pairReason ~= "" and pairReason or "ffmpeg_unusable"
            errors[#errors + 1] = ffmpegReason
        end
    end

    if pythonOk and ffmpegOk and not canImportAudioSeparator(resolved.pythonPath) then
        errors[#errors + 1] = "audio_separator_missing"
        audioOk = false
    else
        audioOk = pythonOk and ffmpegOk
    end

    if pythonOk and ffmpegOk and not canImportStemwerkCore(resolved.pythonPath) then
        errors[#errors + 1] = "stemwerk_core_missing"
    end
    if pythonOk then
        torchRuntime = checkPinnedTorchRuntime(resolved.pythonPath)
        if not torchRuntime.ok and torchRuntime.error then
            errors[#errors + 1] = torchRuntime.error
        end
    end

    return {
        pythonPath = resolved.pythonPath,
        ffmpegPath = resolved.ffmpegPath,
        ffprobePath = ffprobePath,
        pythonOk = pythonOk,
        ffmpegOk = ffmpegOk,
        ffmpegReason = ffmpegReason,
        audioOk = audioOk,
        detectedPythonVersion = detectedPythonVersion,
        supportedPythonFound = supportedPythonFound,
        supportedPythonRange = supportedPythonRange,
        torchVersion = torchRuntime.torchVersion,
        torchaudioVersion = torchRuntime.torchaudioVersion,
        torchSupported = torchRuntime.torchSupported,
        torchaudioPresent = torchRuntime.torchaudioPresent,
        runtimeDriftDetected = torchRuntime.driftDetected,
        runtimeDriftReason = torchRuntime.driftReason,
        errors = errors,
    }
end

local function performPostBootstrap(runtime, stateFile, logFile, bootstrapSuccess, bootstrapState, separatorScript, publish)
    if publish == nil then publish = true end
    local state = {}
    if type(bootstrapState) == "table" then
        for k, v in pairs(bootstrapState) do
            state[k] = v
        end
    end
    local latestState = parseStateFile(stateFile)
    if type(latestState) == "table" then
        for k, v in pairs(latestState) do
            if v ~= nil and v ~= "" then
                state[k] = v
            end
        end
    end

    if (not state.PYTHON_PATH or state.PYTHON_PATH == "") and (not state.VENV_PYTHON or state.VENV_PYTHON == "") then
        local extPythonPath = getExt("pythonPath")
        if extPythonPath ~= "" then
            state.PYTHON_PATH = extPythonPath
        end
    end
    if OS == "macOS" then
        local venvPython = resolvePath(state.VENV_PYTHON or "")
        if venvPython ~= "" and fileExists(venvPython) and canRunPython(venvPython) then
            state.PYTHON_PATH = venvPython
            -- Check-only (publish=false) verifies current truth without
            -- persisting it: keep the in-memory resolution for verification
            -- but never write it back to bootstrap.env.
            if publish then
                updateBootstrapEnv(stateFile, { PYTHON_PATH = venvPython })
            end
        end
    end
    if not state.FFMPEG_PATH or state.FFMPEG_PATH == "" then
        local extFfmpegPath = getExt("ffmpegPath")
        if extFfmpegPath ~= "" then
            state.FFMPEG_PATH = extFfmpegPath
        end
        if (not state.FFMPEG_PATH or state.FFMPEG_PATH == "") and OS ~= "Windows" then
            local autoFfmpegPath = resolveUnixFfmpegFallback()
            if autoFfmpegPath ~= "" then
                state.FFMPEG_PATH = autoFfmpegPath
            end
        end
    end

    -- Check-only (publish=false) must not create, replace, normalize or clear
    -- runtime-path ExtState. These writes are Setup/install publication only;
    -- verifyRuntimePaths() below is likewise told not to publish so the
    -- verify path stays fully non-mutating (see also verifyExistingSetup).
    if publish then
        if state.PYTHON_PATH and state.PYTHON_PATH ~= "" then
            setExt("pythonPath", state.PYTHON_PATH)
        elseif state.VENV_PYTHON and state.VENV_PYTHON ~= "" then
            setExt("pythonPath", state.VENV_PYTHON)
        end
        if state.FFMPEG_PATH and state.FFMPEG_PATH ~= "" then
            setExt("ffmpegPath", state.FFMPEG_PATH)
        end
    end

    local verification = verifyRuntimePaths(state, publish)
    local errors = verification.errors
    local verifiedRuntimeOk = verification.pythonOk and verification.ffmpegOk and #errors == 0
    local function hasBootstrapRuntimeVerificationPass()
        if not fileExists(logFile) then return false end
        local f = io.open(logFile, "r")
        if not f then return false end
        local text = f:read("*a") or ""
        f:close()
        local pinnedRuntimeOk = text:find("Pinned runtime assertion passed", 1, true) ~= nil
            or text:find("Pinned torch assertion passed", 1, true) ~= nil
        return text:find("Runtime verification passed.", 1, true) ~= nil
            and pinnedRuntimeOk
    end
    local authoritativeBootstrapVerified = (
        trim(state.STATUS or "") == "ok"
        and hasBootstrapRuntimeVerificationPass()
    )
    local currentBootstrapFailureReason = trim(state.STATUS_REASON or "")
    local windowsFfmpegVerificationFailed = OS == "Windows"
        and (trim(state.STATUS or "") == "missing_ffmpeg"
            or currentBootstrapFailureReason == "ffmpeg_install_failed")
    local windowsTorchaudioVerificationFailed = false
    if OS == "Windows" then
        for _, verificationError in ipairs(errors or {}) do
            if verificationError == "torchaudio_missing_for_demucs"
                or verificationError == "torchaudio_version_mismatch" then
                windowsTorchaudioVerificationFailed = true
            elseif verificationError == "ffmpeg_missing"
                or verificationError == "ffmpeg_unusable"
                or verificationError == "ffmpeg_executable_missing"
                or verificationError == "ffmpeg_validation_failed"
                or verificationError == "ffprobe_executable_missing"
                or verificationError == "ffprobe_validation_failed" then
                windowsFfmpegVerificationFailed = true
            end
        end
    end
    local authoritativeRuntimeVerified = authoritativeBootstrapVerified
        and not windowsTorchaudioVerificationFailed
        and not windowsFfmpegVerificationFailed
    local runtimePolicyBlocked = runtimePolicyRequiresRebuild(state)
    local effectiveBootstrapSuccess = (not runtimePolicyBlocked)
        and (bootstrapSuccess or verifiedRuntimeOk or authoritativeRuntimeVerified)

    if verifiedRuntimeOk and not runtimePolicyBlocked then
        -- Only the publishing (Setup/install) path actually normalizes stored
        -- bootstrap state. Check-only resolves the same status in memory for
        -- this report and writes nothing back, so it must not claim otherwise.
        local normalizationNote = publish
            and "INFO: post-bootstrap verification succeeded; normalizing stale bootstrap state to ok"
            or "INFO: post-bootstrap verification succeeded; reporting runtime as ok (check-only, stored state left unchanged)"
        if appendLogLine then
            appendLogLine(logFile, normalizationNote)
        else
            local lf = io.open(logFile, "a")
            if lf then
                lf:write(normalizationNote .. "\n")
                lf:close()
            end
        end
        state.STATUS = "ok"
        state.STATUS_REASON = ""
        state.RUNTIME_VERIFY_DETAIL = "ok"
    end
    if authoritativeRuntimeVerified and not runtimePolicyBlocked then
        state.STATUS = "ok"
        state.STATUS_REASON = ""
        state.RUNTIME_VERIFY_DETAIL = "ok"
    end
    if windowsFfmpegVerificationFailed then
        state.STATUS = "missing_ffmpeg"
        state.STATUS_REASON = currentBootstrapFailureReason ~= ""
            and currentBootstrapFailureReason or "ffmpeg_validation_failed"
        state.RUNTIME_VERIFY_DETAIL = state.STATUS_REASON
    end

    local finalMessage = {}
    local failureClass = nil

    local deviceOut, probeRc, probeErr = probeRuntimeDevices(verification.pythonPath, separatorScript)
    local envJson = extractEnvJson(deviceOut or "")
    local deviceNames = collectDeviceNames(deviceOut or "")
    if OS == "Linux" then
        local torchVer = envJsonValue(envJson, "torch")
        local hipVer = envJsonValue(envJson, "torch_hip")
        local cudaAvail = envJsonValue(envJson, "cuda_available")
        local cudaCount = envJsonValue(envJson, "cuda_count")
        local lf = io.open(logFile, "a")
        if lf then
            lf:write(
                "CAP_PROBE torch=" .. tostring(torchVer)
                .. " hip=" .. tostring(hipVer)
                .. " cuda_available=" .. tostring(cudaAvail)
                .. " cuda_count=" .. tostring(cudaCount)
                .. " devices=" .. tostring(deviceNames)
                .. "\n"
            )
            lf:close()
        end
    end
    local backend, backendReason = detectBackendFromProbe(deviceOut, envJson)
    local function hasError(key)
        for _, e in ipairs(errors or {}) do
            if e == key then return true end
        end
        return false
    end
    if probeErr and probeErr ~= "" then
        backendReason = probeErr
    end
    if OS == "Windows" and verifiedRuntimeOk and (probeErr == "device_probe_failed" or deviceOut == nil or deviceOut == "") then
        local bootstrapBackend = trim(state.BACKEND or "")
        local bootstrapProfile = trim(state.PROFILE or "")
        if bootstrapBackend == "cuda" and bootstrapProfile == "windows-cuda" then
            backend = "cuda"
            backendReason = "bootstrap_cuda_confirmed"
        elseif bootstrapBackend == "directml" and bootstrapProfile == "windows-directml" then
            backend = "directml"
            backendReason = "bootstrap_directml_confirmed"
        end
    end
    if OS == "Windows" and backend == "cpu" and verifiedRuntimeOk then
        local bootstrapBackend = trim(state.BACKEND or "")
        local bootstrapProfile = trim(state.PROFILE or "")
        local envCudaAvail = envJsonValue(envJson, "cuda_available") == "true"
        local envCudaCount = tonumber(envJsonValue(envJson, "cuda_count")) or 0
        local sawCudaRuntime = envCudaAvail or envCudaCount > 0
            or (deviceOut and (deviceOut:find("STEMWERK_TORCH_GPU\tcuda:") or deviceOut:find("STEMWERK_SELECTED_DEVICE\tcuda:")))
        local sawDirectMlRuntime = deviceOut and (
            deviceOut:find("STEMWERK_DEVICE\tdirectml")
            or deviceOut:find("STEMWERK_DML_DEVICE\tdirectml")
            or deviceOut:find("STEMWERK_SELECTED_DEVICE\tdirectml")
        )
        if bootstrapBackend == "cuda" and sawCudaRuntime then
            backend = "cuda"
            backendReason = "bootstrap_cuda_confirmed"
        elseif bootstrapBackend == "directml" and sawDirectMlRuntime and bootstrapProfile == "windows-directml" then
            backend = "directml"
            backendReason = "bootstrap_directml_confirmed"
        end
    end
    if hasError("audio_separator_missing") and trim(state.STATUS_REASON or "") == "audio_separator_install_failed" then
        backendReason = "audio_separator_install_failed"
    elseif hasError("audio_separator_missing") and stalePythonBackendReason(backendReason) and verification.pythonOk then
        backendReason = "audio_separator_missing"
    elseif stalePythonBackendReason(backendReason) and verification.pythonOk then
        backendReason = ""
    end
    if state.BACKEND_REASON and state.BACKEND_REASON ~= "" then
        local priorBackend = trim(state.BACKEND or "")
        local sameBackend = (priorBackend == "") or (priorBackend == backend)
        if stalePythonBackendReason(state.BACKEND_REASON) and verification.pythonOk then
            -- Ignore stale Python discovery failures once managed/venv Python verifies.
        elseif backend == "cpu" or sameBackend then
            if backendReason ~= "" then
                backendReason = backendReason .. "; " .. state.BACKEND_REASON
            else
                backendReason = state.BACKEND_REASON
            end
        end
    end
    if knownRuntimeFailureState(state) and hasPythonDiagnosticPath(state) then
        local cleaned = {}
        for raw in tostring(backendReason or ""):gmatch("[^;]+") do
            local part = trim(raw)
            if part ~= "" and not stalePythonBackendReason(part) then
                cleaned[#cleaned + 1] = part
            end
        end
        backendReason = table.concat(cleaned, "; ")
        if backendReason == "" then
            local statusReason = trim(state.STATUS_REASON or "")
            local savedReason = trim(state.BACKEND_REASON or "")
            if statusReason ~= "" and not stalePythonBackendReason(statusReason) then
                backendReason = statusReason
            elseif savedReason ~= "" and not stalePythonBackendReason(savedReason) then
                backendReason = savedReason
            else
                backendReason = "runtime_incomplete"
            end
        end
    end
    local backendReasonLabel = prettyBackendReason(backendReason)
    local backendNote = state.BACKEND_NOTE and tostring(state.BACKEND_NOTE) or ""
    local backendNoteLabel = prettyBackendNote(backendNote)
    local profile = profileForBackend(backend)

    local venvExists = runtime and runtime.venvPython and fileExists(runtime.venvPython)
    local audioStatus = "ok"
    local coreStatus = "ok"
    if not verification.pythonOk or not venvExists then
        audioStatus = venvExists and "not_checked" or "no_runtime"
        coreStatus = venvExists and "not_checked" or "no_runtime"
    else
        audioStatus = hasError("audio_separator_missing") and "missing" or "ok"
        coreStatus = hasError("stemwerk_core_missing") and "missing" or "ok"
    end
    local verificationSuccess = ((effectiveBootstrapSuccess and (state.STATUS == "ok" or state.STATUS == nil) and (#errors == 0 or authoritativeRuntimeVerified))
        or (OS == "macOS"
            and MAC_ARCH == "x86_64"
            and profile == "mac-cpu"
            and backend == "cpu"
            and trim(state.STATUS or "") == "ok"
            and verification.pythonOk
            and verification.ffmpegOk
            and #errors == 0
            and (trim(backendReason or "") == "" or trim(backendReason or "") == "mps_unavailable"))
        or (OS == "macOS"
            and MAC_ARCH == "x86_64"
            and profile == "mac-cpu"
            and backend == "cpu"
            and effectiveBootstrapSuccess
            and trim(state.STATUS or "") == "ok"
            and trim(state.STATUS_REASON or "") == ""
            and trim(state.AUDIO_SEPARATOR_IMPORT or "") == "ok"
            and trim(state.AUDIO_SEPARATOR_DEPS_COMPLETE or "") == "yes"
            and trim(state.BACKEND_DEPS_COMPLETE or "") ~= "no"
            and trim(verification.pythonPath or "") ~= ""
            and trim(verification.ffmpegPath or "") ~= ""
            and (trim(backendReason or "") == "" or trim(backendReason or "") == "mps_unavailable"))
        or (OS == "Linux"
            and profile == "linux-cpu"
            and backend == "cpu"
            and effectiveBootstrapSuccess
            and trim(state.STATUS or "") == "ok"
            and trim(state.STATUS_REASON or "") == ""
            and trim(state.AUDIO_SEPARATOR_IMPORT or "") == "ok"
            and trim(state.AUDIO_SEPARATOR_DEPS_COMPLETE or "") == "yes"
            and trim(state.BACKEND_DEPS_COMPLETE or "") ~= "no"
            and trim(verification.pythonPath or "") ~= ""
            and trim(verification.ffmpegPath or "") ~= ""
            and (trim(backendReason or "") == "" or trim(backendReason or "") == "no_gpu_detected")))
    local verificationStatus = verificationSuccess and "ok" or "failed"
    local runtimeDriftDetected = verification.runtimeDriftDetected
    local runtimeDriftReason = verification.runtimeDriftReason
    local windowsTorchaudioContractFailed = OS == "Windows"
        and (runtimeDriftReason == "torchaudio_missing_for_demucs"
            or runtimeDriftReason == "torchaudio_version_mismatch")
    authoritativeRuntimeVerified = authoritativeRuntimeVerified
        and not windowsTorchaudioContractFailed
    if windowsTorchaudioContractFailed then
        state.STATUS = "repair_required"
        state.STATUS_REASON = runtimeDriftReason
        state.RUNTIME_VERIFY_DETAIL = runtimeDriftReason
    end
    if verificationSuccess or authoritativeRuntimeVerified then
        runtimeDriftDetected = "no"
        runtimeDriftReason = ""
    end
    local resolvedTorchVersion = trim(verification.torchVersion or "")
    if resolvedTorchVersion == "" then
        resolvedTorchVersion = trim(envJsonValue(envJson, "torch_version"))
    end
    if resolvedTorchVersion == "" then
        resolvedTorchVersion = trim(envJsonValue(envJson, "torch"))
    end
    local resolvedTorchaudioVersion = trim(verification.torchaudioVersion or "")
    if resolvedTorchaudioVersion == "" then
        resolvedTorchaudioVersion = trim(envJsonValue(envJson, "torchaudio_version"))
    end
    local resolvedTorchvisionVersion = firstNonEmpty(state.TORCHVISION_VERSION, envJsonValue(envJson, "torchvision_version"))
    local resolvedNumpyVersion = firstNonEmpty(state.NUMPY_VERSION, envJsonValue(envJson, "numpy_version"))
    local resolvedNumbaVersion = firstNonEmpty(state.NUMBA_VERSION, envJsonValue(envJson, "numba_version"))
    local resolvedLlvmLiteVersion = firstNonEmpty(state.LLVMLITE_VERSION, envJsonValue(envJson, "llvmlite_version"))
    local resolvedAudioSeparatorVersion = firstNonEmpty(state.AUDIO_SEPARATOR_VERSION, envJsonValue(envJson, "audio_separator_version"))
    local resolvedOnnxRuntimeVersion = firstNonEmpty(state.ONNXRUNTIME_VERSION, envJsonValue(envJson, "onnxruntime_version"))
    local resolvedSamplerateVersion = firstNonEmpty(state.SAMPLERATE_VERSION, envJsonValue(envJson, "samplerate_version"))
    local resolvedSamplerateModulePath = firstNonEmpty(state.SAMPLERATE_MODULE_PATH, envJsonValue(envJson, "samplerate_module"))
    local resolvedSamplerateDylibPath = firstNonEmpty(state.SAMPLERATE_DYLIB_PATH, envJsonValue(envJson, "samplerate_dylib"))
    local resolvedSamplerateDylibArch = firstNonEmpty(state.SAMPLERATE_DYLIB_ARCH, envJsonValue(envJson, "samplerate_dylib_file"))
    local resolvedSampleratePlatformMachine = firstNonEmpty(state.SAMPLERATE_PLATFORM_MACHINE, envJsonValue(envJson, "platform_machine"))
    local resolvedSamplerateSysconfigPlatform = firstNonEmpty(state.SAMPLERATE_SYSCONFIG_PLATFORM, envJsonValue(envJson, "sysconfig_platform"))
    local resolvedSamplerateArchMatch = firstNonEmpty(state.SAMPLERATE_ARCH_MATCH, envJsonValue(envJson, "samplerate_arch_match"))
    local resolvedSamplerateRepairAttempted = firstNonEmpty(state.SAMPLERATE_REPAIR_ATTEMPTED, envJsonValue(envJson, "samplerate_repair_attempted"))
    local resolvedCudaAvailable = firstNonEmpty(state.CUDA_AVAILABLE, envJsonValue(envJson, "cuda_available"))
    local resolvedCudaCount = firstNonEmpty(state.CUDA_COUNT, envJsonValue(envJson, "cuda_count"))
    local resolvedTorchHip = firstNonEmpty(state.TORCH_HIP, envJsonValue(envJson, "torch_hip"))
    local resolvedRuntimeVerifyDetail = trim(state.RUNTIME_VERIFY_DETAIL or "")
    if verificationSuccess or authoritativeRuntimeVerified then
        resolvedRuntimeVerifyDetail = "ok"
    elseif resolvedRuntimeVerifyDetail == "" then
        resolvedRuntimeVerifyDetail = trim(state.STATUS_REASON or "")
    end
    local bootstrapReason = (verificationSuccess or authoritativeRuntimeVerified) and "" or (state.STATUS_REASON or "")
    local resolvedTorchSupported = trim(verification.torchSupported or "")
    local resolvedTorchaudioPresent = trim(verification.torchaudioPresent or "")
    if verificationSuccess or authoritativeRuntimeVerified then
        if resolvedTorchSupported == "" or resolvedTorchSupported == "no" then
            resolvedTorchSupported = "yes"
        end
        if resolvedTorchaudioPresent == "" or resolvedTorchaudioPresent == "no" then
            resolvedTorchaudioPresent = "yes"
        end
    end
    local backendDepsReason = state.BACKEND_DEPS_REASON or ""
    if verificationSuccess and trim(state.BACKEND_DEPS_COMPLETE or "") == "yes" then
        backendDepsReason = ""
    end
    local readyState = readReadyState(runtime)
    local drumsepStatus, dksSupported, normalStemsSupported = resolveDrumsepPolicyState(readyState, profile, backend)

    local capPath = runtime.runtimeState .. PATH_SEP .. "capabilities.env"
    if publish then
    -- Creating the state directory is publication, not verification: a
    -- Check-only run must not mkdir it on an otherwise clean machine.
    local wroteCaps, capsErr = false, "directory_creation_failed"
    if ensureDir(runtime.runtimeState) then
    wroteCaps, capsErr = writeCapabilities(capPath, {
        profile = profile,
        backend = backend,
        backendReason = backendReason,
        backendNote = backendNote,
        supportedPythonFound = verification.supportedPythonFound,
        detectedPythonVersion = verification.detectedPythonVersion,
        supportedPythonRange = verification.supportedPythonRange,
        managedPythonEnabled = state.MANAGED_PYTHON_ENABLED or "",
        managedPythonStatus = state.MANAGED_PYTHON_STATUS or "",
        managedPythonVersion = state.MANAGED_PYTHON_VERSION or "",
        managedPythonRelease = state.MANAGED_PYTHON_RELEASE or "",
        managedPythonPlatform = state.MANAGED_PYTHON_PLATFORM or "",
        managedPythonArch = state.MANAGED_PYTHON_ARCH or "",
        managedPythonUrl = state.MANAGED_PYTHON_URL or "",
        managedPythonSha256Ok = state.MANAGED_PYTHON_SHA256_OK or "",
        managedPythonPath = state.MANAGED_PYTHON_PATH or "",
        managedPythonReplaced = state.MANAGED_PYTHON_REPLACED or "",
        managedPythonRollback = state.MANAGED_PYTHON_ROLLBACK or "",
        audioSeparatorImport = state.AUDIO_SEPARATOR_IMPORT or "",
        audioSeparatorDepsComplete = state.AUDIO_SEPARATOR_DEPS_COMPLETE or "",
        backendDepsComplete = state.BACKEND_DEPS_COMPLETE or "",
        backendDepsReason = backendDepsReason,
        buildToolsMissing = state.BUILD_TOOLS_MISSING or "",
        systemPythonPath = state.SYSTEM_PYTHON_PATH or "",
        systemPythonVersion = state.SYSTEM_PYTHON_VERSION or "",
        systemPythonUsed = state.SYSTEM_PYTHON_USED or "",
        venvPythonPath = state.VENV_PYTHON_PATH or state.VENV_PYTHON or "",
        torchVersion = resolvedTorchVersion,
        torchaudioVersion = resolvedTorchaudioVersion,
        torchvisionVersion = resolvedTorchvisionVersion,
        numpyVersion = resolvedNumpyVersion,
        numbaVersion = resolvedNumbaVersion,
        llvmliteVersion = resolvedLlvmLiteVersion,
        audioSeparatorVersion = resolvedAudioSeparatorVersion,
        onnxruntimeVersion = resolvedOnnxRuntimeVersion,
        samplerateVersion = resolvedSamplerateVersion,
        samplerateModulePath = resolvedSamplerateModulePath,
        samplerateDylibPath = resolvedSamplerateDylibPath,
        samplerateDylibArch = resolvedSamplerateDylibArch,
        sampleratePlatformMachine = resolvedSampleratePlatformMachine,
        samplerateSysconfigPlatform = resolvedSamplerateSysconfigPlatform,
        samplerateArchMatch = resolvedSamplerateArchMatch,
        samplerateRepairAttempted = resolvedSamplerateRepairAttempted,
        torchSupported = resolvedTorchSupported,
        torchaudioPresent = resolvedTorchaudioPresent,
        runtimeDriftDetected = runtimeDriftDetected,
        runtimeDriftReason = runtimeDriftReason,
        runtimeDriftDetail = (verificationSuccess or authoritativeRuntimeVerified) and "" or runtimeDriftReason,
        runtimeVerifyDetail = resolvedRuntimeVerifyDetail,
        pythonPath = verification.pythonPath,
        ffmpegPath = verification.ffmpegPath,
        runtimeBase = runtime.base,
        status = (verificationSuccess or authoritativeRuntimeVerified) and "ok" or (state.STATUS or ""),
        bootstrapStatus = state.STATUS or "",
        bootstrapReason = bootstrapReason,
        verification = (verificationSuccess or authoritativeRuntimeVerified) and "ok" or verificationStatus,
        audioSeparator = (verificationSuccess or authoritativeRuntimeVerified) and "ok" or audioStatus,
        stemwerkCore = (verificationSuccess or authoritativeRuntimeVerified) and "ok" or coreStatus,
        deviceNames = deviceNames,
        torchRuntimePolicy = state.TORCH_RUNTIME_POLICY or "",
        cudaAvailable = resolvedCudaAvailable,
        cudaCount = resolvedCudaCount,
        torchHip = resolvedTorchHip,
        selectedTorchIndex = state.SELECTED_TORCH_INDEX or "",
        selectedTorchStack = state.SELECTED_TORCH_STACK or "",
        rocmDetectedDevices = state.ROCM_DETECTED_DEVICES or "",
        rocmSelectedDevice = state.ROCM_SELECTED_DEVICE or "",
        rocmFallbackReason = state.ROCM_FALLBACK_REASON or "",
        drumsepStatus = drumsepStatus,
        dksSupported = dksSupported,
        normalStemsSupported = normalStemsSupported,
        envJson = envJson,
    }, deviceOut)
    end
    if not wroteCaps then
        local lf = io.open(logFile, "a")
        if lf then
            lf:write("WARN: failed to write capabilities file: " .. tostring(capPath) .. " reason=" .. tostring(capsErr) .. "\n")
            lf:close()
        end
    end
    local syncKv = {
        PROFILE = profile or "",
        BACKEND = backend or "",
        BACKEND_REASON = backendReason or "",
        BACKEND_NOTE = backendNote or "",
        STEMWERK_SETUP_VERSION = SETUP_VERSION or "",
    }
    if verificationStatus == "ok" or authoritativeRuntimeVerified then
        syncKv.STATUS = "ok"
        syncKv.STATUS_REASON = ""
        syncKv.RUNTIME_VERIFY_DETAIL = "ok"
    end
    local synced = updateBootstrapEnv(stateFile, syncKv)
    if not synced then
        local lf = io.open(logFile, "a")
        if lf then
            lf:write("WARN: failed to sync bootstrap.env with capability profile/backend\n")
            lf:close()
        end
    end
    end -- publish

    if ((effectiveBootstrapSuccess and (state.STATUS == "ok" or state.STATUS == nil) and (#errors == 0 or authoritativeRuntimeVerified))
        or (OS == "macOS"
            and MAC_ARCH == "x86_64"
            and profile == "mac-cpu"
            and backend == "cpu"
            and trim(state.STATUS or "") == "ok"
            and verification.pythonOk
            and verification.ffmpegOk
            and #errors == 0
            and (trim(backendReason or "") == "" or trim(backendReason or "") == "mps_unavailable"))
        or (OS == "macOS"
            and MAC_ARCH == "x86_64"
            and profile == "mac-cpu"
            and backend == "cpu"
            and effectiveBootstrapSuccess
            and trim(state.STATUS or "") == "ok"
            and trim(state.STATUS_REASON or "") == ""
            and trim(state.AUDIO_SEPARATOR_IMPORT or "") == "ok"
            and trim(state.AUDIO_SEPARATOR_DEPS_COMPLETE or "") == "yes"
            and trim(state.BACKEND_DEPS_COMPLETE or "") ~= "no"
            and trim(verification.pythonPath or "") ~= ""
            and trim(verification.ffmpegPath or "") ~= ""
            and (trim(backendReason or "") == "" or trim(backendReason or "") == "mps_unavailable"))
        or (OS == "Linux"
            and profile == "linux-cpu"
            and backend == "cpu"
            and effectiveBootstrapSuccess
            and trim(state.STATUS or "") == "ok"
            and trim(state.STATUS_REASON or "") == ""
            and trim(state.AUDIO_SEPARATOR_IMPORT or "") == "ok"
            and trim(state.AUDIO_SEPARATOR_DEPS_COMPLETE or "") == "yes"
            and trim(state.BACKEND_DEPS_COMPLETE or "") ~= "no"
            and trim(verification.pythonPath or "") ~= ""
            and trim(verification.ffmpegPath or "") ~= ""
            and (trim(backendReason or "") == "" or trim(backendReason or "") == "no_gpu_detected"))) then
        finalMessage[#finalMessage + 1] = "Setup complete — run STEMwerk.lua from the REAPER Action List"
        if OS == "macOS" and MAC_ARCH == "x86_64" and profile == "mac-cpu" and backend == "cpu" then
            finalMessage[#finalMessage + 1] = "Setup completed using Intel macOS CPU fallback."
            finalMessage[#finalMessage + 1] = "MPS is unavailable on Intel Macs; CPU processing is expected."
            finalMessage[#finalMessage + 1] = "Kit Split and Direct Kit are not enabled on Intel Macs in this release."
        end
        finalMessage[#finalMessage + 1] = ""
        finalMessage[#finalMessage + 1] = "Python path: " .. tostring(verification.pythonPath)
        finalMessage[#finalMessage + 1] = "FFmpeg path: " .. tostring(verification.ffmpegPath)
        finalMessage[#finalMessage + 1] = "Profile: " .. tostring(profile)
        finalMessage[#finalMessage + 1] = "Backend: " .. tostring(backend)
        if backendReasonLabel and backendReasonLabel ~= "" then
            finalMessage[#finalMessage + 1] = "Backend reason: " .. tostring(backendReasonLabel)
        end
        if backendNoteLabel ~= "" then
            finalMessage[#finalMessage + 1] = "Note: " .. tostring(backendNoteLabel)
        end
        if deviceNames and deviceNames ~= "" then
            finalMessage[#finalMessage + 1] = "Devices: " .. tostring(deviceNames)
        end
        finalMessage[#finalMessage + 1] = "Capabilities: " .. tostring(capPath)
        finalMessage[#finalMessage + 1] = "Log: " .. tostring(logFile)
        finalMessage[#finalMessage + 1] = ""
        return { success = true, finalMessage = finalMessage }
    end

    if state.STATUS and state.STATUS ~= "ok" then
        failureClass = "bootstrap_failed"
    else
        failureClass = "verification_failed"
    end

    finalMessage[#finalMessage + 1] = "Setup was not completely successful."
    finalMessage[#finalMessage + 1] = ""
    finalMessage[#finalMessage + 1] = "Status: " .. tostring(prettySetupStatus(state.STATUS or "unknown"))
    if state.STATUS_REASON and state.STATUS_REASON ~= "" then
        local reasonText = prettySetupReason(state.STATUS_REASON)
        if OS == "Windows" then reasonText = windowsSafeReasonText(reasonText) end
        finalMessage[#finalMessage + 1] = "Reason: " .. tostring(reasonText)
    end
    finalMessage[#finalMessage + 1] = "Failure: " .. failureClass
    local checksText = formatCheckErrors(errors)
    if OS == "Windows" then checksText = windowsSafeReasonText(checksText) end
    finalMessage[#finalMessage + 1] = "Checks: " .. checksText
    if hasError("python_unsupported") or trim(state.STATUS_REASON or "") == "python_unsupported" then
        local detected = trim(verification.detectedPythonVersion or state.DETECTED_PYTHON_VERSION or "")
        finalMessage[#finalMessage + 1] = ""
        local pythonUnsupportedText
        if detected ~= "" then
            pythonUnsupportedText = "System Python " .. detected .. " is unsupported. STEMwerk will use its managed Python runtime for Repair/Rebuild."
        else
            pythonUnsupportedText = "System Python is unsupported. STEMwerk will use its managed Python runtime for Repair/Rebuild."
        end
        if OS == "Windows" then pythonUnsupportedText = windowsSafeReasonText(pythonUnsupportedText) end
        finalMessage[#finalMessage + 1] = pythonUnsupportedText
    end
    if trim(state.STATUS_REASON or "") ~= "core_model_download_failed" and (hasError("torch_too_new_for_demucs") or hasError("torch_runtime_unsupported")) then
        local torchVersion = trim(verification.torchVersion or "")
        finalMessage[#finalMessage + 1] = ""
        local torchTooNewText = "Unsupported Torch runtime detected: torch "
            .. (torchVersion ~= "" and torchVersion or "unknown")
            .. ". STEMwerk requires the pinned Torch stack for Demucs/audio-separator 0.23. Run Repair/Rebuild to restore the supported runtime."
        if OS == "Windows" then torchTooNewText = windowsSafeReasonText(torchTooNewText) end
        finalMessage[#finalMessage + 1] = torchTooNewText
    end
    if hasError("torchaudio_missing_for_demucs") then
        finalMessage[#finalMessage + 1] = ""
        local torchaudioMissingText = "Incomplete Torch runtime detected: torchaudio is missing. Run Repair/Rebuild to restore the supported runtime."
        if OS == "Windows" then torchaudioMissingText = windowsSafeReasonText(torchaudioMissingText) end
        finalMessage[#finalMessage + 1] = torchaudioMissingText
    end
    if OS == "macOS" and (hasError("ffmpeg_missing") or hasError("ffmpeg_unusable") or trim(state.STATUS or "") == "missing_ffmpeg") then
        finalMessage[#finalMessage + 1] = ""
        finalMessage[#finalMessage + 1] = "Missing FFmpeg"
        finalMessage[#finalMessage + 1] = "STEMwerk could not find FFmpeg."
        finalMessage[#finalMessage + 1] = ""
        finalMessage[#finalMessage + 1] = "Install FFmpeg with Homebrew:"
        finalMessage[#finalMessage + 1] = "  brew install ffmpeg"
        finalMessage[#finalMessage + 1] = "Already installed? Use Set FFmpeg Path."
    end
    finalMessage[#finalMessage + 1] = ""
    finalMessage[#finalMessage + 1] = "Python path: " .. tostring(verification.pythonPath)
    finalMessage[#finalMessage + 1] = "FFmpeg path: " .. tostring(verification.ffmpegPath)
    finalMessage[#finalMessage + 1] = "Profile: " .. tostring(profile)
    finalMessage[#finalMessage + 1] = "Backend: " .. tostring(backend)
    if backendReasonLabel and backendReasonLabel ~= "" then
        finalMessage[#finalMessage + 1] = "Backend reason: " .. tostring(backendReasonLabel)
    end
    if backendNoteLabel ~= "" then
        finalMessage[#finalMessage + 1] = "Note: " .. tostring(backendNoteLabel)
    end
    if deviceNames and deviceNames ~= "" then
        finalMessage[#finalMessage + 1] = "Devices: " .. tostring(deviceNames)
    end
    finalMessage[#finalMessage + 1] = "Capabilities: " .. tostring(capPath)
    finalMessage[#finalMessage + 1] = "Log: " .. tostring(logFile)
    finalMessage[#finalMessage + 1] = ""
    finalMessage[#finalMessage + 1] = "You can run setup again or fix paths manually."
    return { success = false, finalMessage = finalMessage }
end

safePerformPostBootstrap = function(runtime, stateFile, logFile, bootstrapSuccess, bootstrapState, separatorScript, publish)
    local ok, result = pcall(performPostBootstrap, runtime, stateFile, logFile, bootstrapSuccess, bootstrapState, separatorScript, publish)
    if ok and type(result) == "table" then
        return result
    end
    local state = type(bootstrapState) == "table" and bootstrapState or parseStateFile(stateFile)
    if type(state) ~= "table" then
        state = {}
    end
    local lf = io.open(logFile, "a")
    if lf then
        lf:write("WARN: performPostBootstrap failed, falling back to hard fail path.\n")
        if not ok and type(result) == "string" then
            lf:write("WARN: " .. tostring(result) .. "\n")
        end
        lf:close()
    end
    return {
        success = false,
        finalMessage = {
            "Setup was not completely successful.",
            "",
            "Status: " .. tostring(prettySetupStatus(state.STATUS or "unknown")),
            "Reason: " .. tostring(prettySetupReason("postbootstrap_failed")),
            "",
            "An internal setup reporting step failed.",
            "Please run STEMwerk-SETUP.lua again.",
        },
    }
end

appendLogLine = function(logFile, line)
    if not logFile or logFile == "" then return end
    local lf = io.open(logFile, "a")
    if not lf then return end
    lf:write(tostring(line or "") .. "\n")
    lf:close()
end

local function runPipInstall(pythonPath, package, logFile)
    if not pythonPath or pythonPath == "" or not package or package == "" then return false end
    local quotedPython = quoteArg(pythonPath)
    if not quotedPython then return false end
    local cmd = quoteArg(pythonPath) .. " -m pip install " .. package
    if logFile and logFile ~= "" then
        local quotedLog = quoteArg(logFile)
        if not quotedLog then return false end
        cmd = cmd .. " >> " .. quoteArg(logFile) .. " 2>&1"
    end
    local rc = select(1, exec(cmd, 180000))
    return rc == 0
end

local function isWindowsFfmpegShimPath(path)
    if not path or path == "" then return false end
    local p = tostring(path):lower()
    -- WindowsApps App Execution Alias stubs are non-functional without a
    -- Store install and can prompt the Store when invoked directly, so they
    -- stay rejected by path alone. WinGet's per-executable "Links" shims are
    -- ordinary, directly runnable files -- whether one actually works is
    -- decided by the real `-version` probe in canRunFfmpegPair, not by where
    -- it lives on disk.
    return p:find("\\windowsapps\\ffmpeg", 1, true)
        or p:find("/windowsapps/ffmpeg", 1, true)
end

local function summarizeInstallerState(state)
    local lines = {}
    if state and next(state) ~= nil then
        lines[#lines + 1] = "Installer status: " .. tostring(prettySetupStatus(state.STATUS or "unknown"))
        if state.STATUS_REASON and state.STATUS_REASON ~= "" then
            lines[#lines + 1] = "Installer reason: " .. tostring(windowsSafeReasonText(prettySetupReason(state.STATUS_REASON)))
        end
        if state.PYTHON_PATH and state.PYTHON_PATH ~= "" then
            lines[#lines + 1] = "Python: " .. tostring(state.PYTHON_PATH)
        end
        if state.FFMPEG_PATH and state.FFMPEG_PATH ~= "" and not isWindowsFfmpegShimPath(state.FFMPEG_PATH) then
            lines[#lines + 1] = "FFmpeg: " .. tostring(state.FFMPEG_PATH)
        end
    else
        lines[#lines + 1] = "Installer state not found. Please run the STEMwerk Setup Installer again."
    end
    return lines
end

local function isWindowsStorePythonPath(path)
    if not path or path == "" then return false end
    local p = tostring(path):lower()
    return p:find("\\microsoft\\windowsapps\\python", 1, true)
        or p:find("/microsoft/windowsapps/python", 1, true)
end

local function findWindowsPythonFallback()
    local h = io.popen("where python 2>nul")
    if not h then return "" end
    local out = h:read("*a") or ""
    h:close()
    for line in out:gmatch("[^\r\n]+") do
        local p = trim(line)
        if p ~= "" and fileExists(p) and not isWindowsStorePythonPath(p) then
            return p
        end
    end
    return ""
end

local function findWindowsRuntimeFfmpeg(runtime)
    local candidates = {
        runtime.base .. "\\ffmpeg\\bin\\ffmpeg.exe",
        runtime.base .. "\\ffmpeg\\ffmpeg.exe",
        runtime.base .. "\\bin\\ffmpeg.exe",
    }
    for _, p in ipairs(candidates) do
        if fileExists(p) then
            return p
        end
    end
    return ""
end

local function findWindowsFfmpegFallback(runtime)
    local runtimePath = findWindowsRuntimeFfmpeg(runtime)
    if runtimePath ~= "" then
        return runtimePath
    end
    local h = io.popen("where ffmpeg 2>nul")
    if not h then return "" end
    local out = h:read("*a") or ""
    h:close()
    for line in out:gmatch("[^\r\n]+") do
        local p = trim(line)
        if p ~= "" and fileExists(p) and not isWindowsFfmpegShimPath(p) then
            return p
        end
    end
    return ""
end
local function isValidFfmpegPath(path)
    if path == "" or not fileExists(path) or isWindowsFfmpegShimPath(path) then return false end
    return canRunFfmpegPair(path)
end

local WINDOWS_VERIFY = nil

local function drawWindowsVerify()
    if not WINDOWS_VERIFY or not gfx then return end
    local w, h = gfx.w, gfx.h
    gfx.set(0, 0, 0, 1)
    gfx.rect(0, 0, w, h, 1)
    gfx.set(1, 1, 1, 1)

    local y = 16
    drawStemwerkTitleWindows(y, 24)
    y = y + 30

    gfx.setfont(1, "Arial", 18)
    gfx.x = 18
    gfx.y = y
    if WINDOWS_VERIFY.finalized and WINDOWS_VERIFY.finalSuccess then
        gfx.set(0.2, 0.9, 0.2, 1)
    else
        gfx.set(1, 1, 1, 1)
    end
    gfx.drawstr(WINDOWS_VERIFY.title or "Verifying runtime...")
    gfx.set(1, 1, 1, 1)
    y = y + 24

    gfx.setfont(1, "Arial", 16)
    for _, line in ipairs(WINDOWS_VERIFY.statusLines or {}) do
        local wrapped = wrapLine(line, 120)
        for _, wl in ipairs(wrapped) do
            gfx.x = 18
            gfx.y = y
            gfx.drawstr(wl)
            y = y + 18
        end
    end

    if WINDOWS_VERIFY.finalized then
        gfx.setfont(1, "Arial", 14)
        gfx.x = 18
        gfx.y = h - 28
        gfx.drawstr("Press Esc or close this window to continue.")
    end
end

local function finalizeWindowsVerify(success, lines)
    if not WINDOWS_VERIFY then return end
    local runtime = WINDOWS_VERIFY.runtime
    local separatorScript = WINDOWS_VERIFY.separatorScript
    local stateFile = runtime.runtimeState .. PATH_SEP .. "bootstrap.env"
    local logFile = runtime.runtimeLogs .. PATH_SEP .. "bootstrap.log"
    local finalLines = lines or WINDOWS_VERIFY.statusLines or {}
    if success and finalLines[1] == "Setup complete — run STEMwerk.lua from the REAPER Action List" then
        table.remove(finalLines, 1)
    end
    WINDOWS_VERIFY = nil
    reaper.defer(function()
        showDeferredFinalWindow(runtime, stateFile, logFile, finalLines, success == true, separatorScript, true)
    end)
end

local function windowsVerifyTick()
    if not WINDOWS_VERIFY or not gfx then return end

    drawWindowsVerify()
    gfx.update()

    local key = gfx.getchar()
    if key == 27 or key == -1 then
        gfx.quit()
        WINDOWS_VERIFY = nil
        return
    end

    if WINDOWS_VERIFY.finalized then
        reaper.defer(windowsVerifyTick)
        return
    end

    -- First frame drawn; begin stepwise checks on subsequent ticks
    local step = WINDOWS_VERIFY.step or 0
    if step == 0 then
        WINDOWS_VERIFY.step = 1
        reaper.defer(windowsVerifyTick)
        return
    end

    local runtime = WINDOWS_VERIFY.runtime
    local stateFile = runtime.runtimeState .. PATH_SEP .. "bootstrap.env"
    local logFile = runtime.runtimeLogs .. PATH_SEP .. "bootstrap.log"

    if step == 1 then
        WINDOWS_VERIFY.statusLines = { "Reading installer state..." }
        WINDOWS_VERIFY.state = parseStateFile(stateFile)
        WINDOWS_VERIFY.hasState = (WINDOWS_VERIFY.state and next(WINDOWS_VERIFY.state) ~= nil)
        WINDOWS_VERIFY.step = 2
        reaper.defer(windowsVerifyTick)
        return
    end

    if step == 2 then
        WINDOWS_VERIFY.statusLines = { "Resolving Python path..." }
        local state = WINDOWS_VERIFY.state or {}
        local pythonPath = resolvePath((state.PYTHON_PATH and state.PYTHON_PATH ~= "" and state.PYTHON_PATH)
            or (state.VENV_PYTHON and state.VENV_PYTHON ~= "" and state.VENV_PYTHON)
            or runtime.venvPython)
        if pythonPath == "" or isWindowsStorePythonPath(pythonPath) then
            pythonPath = resolvePath(findWindowsPythonFallback())
        end
        WINDOWS_VERIFY.pythonPath = pythonPath
        WINDOWS_VERIFY.step = 3
        reaper.defer(windowsVerifyTick)
        return
    end

    if step == 3 then
        WINDOWS_VERIFY.statusLines = { "Resolving FFmpeg path..." }
        local state = WINDOWS_VERIFY.state or {}
        local ffmpegPath = ""
        local shimFound = ""

        -- 1) local runtime FFmpeg
        ffmpegPath = resolvePath(findWindowsRuntimeFfmpeg(runtime))
        if not isValidFfmpegPath(ffmpegPath) then
            ffmpegPath = ""
        end

        -- 2) explicit/current user override (ExtState) -- a deliberate user
        -- choice outranks stale persisted bootstrap state. Check only
        -- verifies current truth; it never writes ExtState/bootstrap.env.
        local extPath = resolvePath(getExt("ffmpegPath"))
        if extPath ~= "" and isWindowsFfmpegShimPath(extPath) then
            shimFound = extPath
            extPath = ""
        end
        if ffmpegPath == "" and isValidFfmpegPath(extPath) then
            ffmpegPath = extPath
        end

        -- 3) persisted/bootstrap.env FFMPEG_PATH -- candidate/evidence only,
        -- still re-validated live above via isValidFfmpegPath.
        local statePath = resolvePath(state.FFMPEG_PATH or "")
        if statePath ~= "" and isWindowsFfmpegShimPath(statePath) then
            if shimFound == "" then shimFound = statePath end
            statePath = ""
            state.FFMPEG_PATH = ""
        end
        if ffmpegPath == "" and isValidFfmpegPath(statePath) then
            ffmpegPath = statePath
        end

        -- 4) PATH fallback (non-shim only)
        if ffmpegPath == "" then
            ffmpegPath = resolvePath(findWindowsFfmpegFallback(runtime))
            if ffmpegPath ~= "" and isWindowsFfmpegShimPath(ffmpegPath) then
                if shimFound == "" then shimFound = ffmpegPath end
                ffmpegPath = ""
            end
        end

        if shimFound ~= "" then
            WINDOWS_VERIFY.ffmpegShim = shimFound
        end
        if ffmpegPath == "" and shimFound ~= "" then
            state.STATUS = "missing_ffmpeg"
            state.STATUS_REASON = "ffmpeg_shim_path"
        end

        WINDOWS_VERIFY.ffmpegPath = ffmpegPath
        WINDOWS_VERIFY.step = 4
        reaper.defer(windowsVerifyTick)
        return
    end

    if step == 4 then
        WINDOWS_VERIFY.statusLines = { "Checking Python..." }
        local pythonOk = WINDOWS_VERIFY.pythonPath ~= "" and fileExists(WINDOWS_VERIFY.pythonPath)
            and canRunPython(WINDOWS_VERIFY.pythonPath)
        WINDOWS_VERIFY.pythonOk = pythonOk
        WINDOWS_VERIFY.step = 5
        reaper.defer(windowsVerifyTick)
        return
    end

    if step == 5 then
        WINDOWS_VERIFY.statusLines = { "Checking FFmpeg and ffprobe..." }
        local ffmpegOk, ffmpegReason, ffprobePath = canRunFfmpegPair(WINDOWS_VERIFY.ffmpegPath)
        WINDOWS_VERIFY.ffmpegOk = ffmpegOk
        WINDOWS_VERIFY.ffmpegReason = ffmpegReason
        WINDOWS_VERIFY.ffprobePath = ffprobePath
        WINDOWS_VERIFY.step = 6
        reaper.defer(windowsVerifyTick)
        return
    end

    if step == 6 then
        WINDOWS_VERIFY.statusLines = { "Checking stemwerk-core..." }
        local coreOk = false
        if WINDOWS_VERIFY.pythonOk then
            coreOk = canImportStemwerkCore(WINDOWS_VERIFY.pythonPath)
        end
        WINDOWS_VERIFY.coreOk = coreOk
        WINDOWS_VERIFY.step = 7
        reaper.defer(windowsVerifyTick)
        return
    end

    if step == 7 then
        WINDOWS_VERIFY.statusLines = { "Checking audio-separator..." }
        local sepOk = false
        if WINDOWS_VERIFY.pythonOk then
            sepOk = canImportAudioSeparator(WINDOWS_VERIFY.pythonPath)
        end
        WINDOWS_VERIFY.sepOk = sepOk
        WINDOWS_VERIFY.step = 8
        reaper.defer(windowsVerifyTick)
        return
    end

    if step == 8 then
        local state = WINDOWS_VERIFY.state or {}
        local lines = {}
        local ok = WINDOWS_VERIFY.pythonOk and WINDOWS_VERIFY.ffmpegOk and WINDOWS_VERIFY.coreOk and WINDOWS_VERIFY.sepOk
        local metadataComplete = WINDOWS_VERIFY.hasState and state.INSTALLER == "1"
        if ok then
            state.STATUS = "ok"
            state.STATUS_REASON = ""
            state.PYTHON_PATH = WINDOWS_VERIFY.pythonPath
            state.FFMPEG_PATH = WINDOWS_VERIFY.ffmpegPath
            state.FFPROBE_PATH = WINDOWS_VERIFY.ffprobePath
            -- Check only verifies current truth; it never persists it.
            local result = safePerformPostBootstrap(runtime, stateFile, logFile, true, state, WINDOWS_VERIFY.separatorScript, false)
            if not metadataComplete then
                result.finalMessage[#result.finalMessage + 1] = ""
                result.finalMessage[#result.finalMessage + 1] = "Note: Installer metadata was incomplete, but runtime checks passed."
            end
            finalizeWindowsVerify(true, result.finalMessage)
            return
        end

        lines[#lines + 1] = "STEMwerk runtime is not ready yet."
        lines[#lines + 1] = ""
        for _, line in ipairs(summarizeInstallerState(state)) do
            lines[#lines + 1] = line
        end
        if WINDOWS_VERIFY.ffmpegShim and WINDOWS_VERIFY.ffmpegShim ~= "" then
            lines[#lines + 1] = ""
            lines[#lines + 1] = "Detected unsupported Windows FFmpeg shim:"
            lines[#lines + 1] = "  " .. tostring(WINDOWS_VERIFY.ffmpegShim)
        end
        if not WINDOWS_VERIFY.ffmpegOk and WINDOWS_VERIFY.ffmpegReason and WINDOWS_VERIFY.ffmpegReason ~= "" then
            state.STATUS = "missing_ffmpeg"
            state.STATUS_REASON = state.STATUS_REASON ~= "" and state.STATUS_REASON or WINDOWS_VERIFY.ffmpegReason
        end
        lines[#lines + 1] = ""
        if not WINDOWS_VERIFY.pythonOk then
            lines[#lines + 1] = "Python runtime is missing or unusable. Please run the STEMwerk Setup Installer again."
            lines[#lines + 1] = "Manual/test ZIP installs require a working Python 3.11 (64-bit) runtime."
        elseif not WINDOWS_VERIFY.ffmpegOk then
            lines[#lines + 1] = "FFmpeg is missing."
            lines[#lines + 1] = "Install FFmpeg or re-run the installer, then re-run setup."
            if WINDOWS_VERIFY.ffmpegShim and WINDOWS_VERIFY.ffmpegShim ~= "" then
                lines[#lines + 1] = "Windows shim paths (WinGet/WindowsApps) are not supported."
            end
        elseif not WINDOWS_VERIFY.coreOk or not WINDOWS_VERIFY.sepOk then
            lines[#lines + 1] = "Dependencies are incomplete."
            lines[#lines + 1] = "Re-run the installer to repair the runtime."
        else
            lines[#lines + 1] = "Repair could not complete."
            lines[#lines + 1] = "Re-run the installer or check the log for details."
        end
        lines[#lines + 1] = ""
        lines[#lines + 1] = "Log: " .. tostring(logFile)
        finalizeWindowsVerify(false, lines)
        return
    end
end

local function windowsVerifyStart(runtime, separatorScript, reuseWindow)
    if not setupPrepareRuntimeDirectories(runtime) then return false end
    if not reuseWindow then
        gfx.init(setupWindowTitle("Windows"), 900, 620, 0, 140, 100)
    end
    WINDOWS_VERIFY = {
        runtime = runtime,
        separatorScript = separatorScript,
        step = 0,
        statusLines = { "Starting verification..." },
        title = "Verifying runtime...",
        finalized = false,
        finalSuccess = false,
    }
    reaper.defer(windowsVerifyTick)
end

local function windowsVerifyRepair(runtime, separatorScript)
    windowsVerifyStart(runtime, separatorScript)
end

local LINUX_SETUP = nil
-- Finding 2 (2.3.1.1 second adversarial review): invocation-local evidence
-- from the most recent live device/capability probe (probeRuntimeDevices)
-- that actually ran in THIS running script process -- never read from or
-- written to disk, so a fresh REAPER trigger of the Setup action (which
-- re-executes this entire file via dofile()) always resets it to nil.
-- Persisted capabilities.env/ready_to_go.env/bootstrap.env prove only what
-- some earlier run once observed, never what this invocation has actually
-- verified -- see verifyExistingSetup (the only writer) and
-- startExistingRuntimeSetupMenu (the only reader, which merges it into the
-- state table passed to buildSetupMenuChoices/resolveLinuxDrumsepGpuCapability
-- as CURRENT_PROBE_* fields) below.
local CURRENT_LINUX_PROBE = nil
if STEMWERK_SETUP_HEADLESS_TEST and type(STEMWERK_SETUP_TEST_HOOKS) == "table" then
    STEMWERK_SETUP_TEST_HOOKS.getCurrentLinuxProbe = function()
        if not CURRENT_LINUX_PROBE then return nil end
        local copy = {}
        for k, v in pairs(CURRENT_LINUX_PROBE) do copy[k] = v end
        return copy
    end
end
local SETUP_MENU = nil
local SETUP_MENU_DEFAULT_W = 1260
local SETUP_MENU_DEFAULT_H = 904
if type(STEMWERK_SETUP_TEST_HOOKS) == "table" then
    STEMWERK_SETUP_TEST_HOOKS.getSetupMenu = function() return SETUP_MENU end
end
local LINUX_SETUP_FONT_SCALE_KEY = "linuxSetupFontScale"
local LINUX_SETUP_FONT_SCALE_DEFAULT = 1.0
local LINUX_SETUP_FONT_SCALE_MIN = 0.7
local LINUX_SETUP_FONT_SCALE_MAX = 3.0
local LINUX_SETUP_FONT_SCALE_STEP = 0.1

local function clamp(value, minValue, maxValue)
    if value < minValue then return minValue end
    if value > maxValue then return maxValue end
    return value
end

local function getLinuxSetupFontScale()
    local raw = tonumber(getExt(LINUX_SETUP_FONT_SCALE_KEY) or "")
    if not raw then return LINUX_SETUP_FONT_SCALE_DEFAULT end
    return clamp(raw, LINUX_SETUP_FONT_SCALE_MIN, LINUX_SETUP_FONT_SCALE_MAX)
end

local function saveLinuxSetupFontScale(scale)
    setExt(LINUX_SETUP_FONT_SCALE_KEY, string.format("%.2f", clamp(scale, LINUX_SETUP_FONT_SCALE_MIN, LINUX_SETUP_FONT_SCALE_MAX)))
end

local function linuxFontSize(baseSize)
    local scale = (LINUX_SETUP and LINUX_SETUP.fontScale)
        or (SETUP_MENU and SETUP_MENU.fontScale)
        or getLinuxSetupFontScale()
    return math.max(10, math.floor((baseSize * scale) + 0.5))
end

local function linuxWrapWidth(baseWidth)
    local scale = (LINUX_SETUP and LINUX_SETUP.fontScale)
        or (SETUP_MENU and SETUP_MENU.fontScale)
        or getLinuxSetupFontScale()
    return math.max(48, math.floor((baseWidth / scale) + 0.5))
end

local function linuxInfoWrapCharsForColumn(colW)
    local labelW = math.max(90, math.floor(colW * 0.22))
    local valueW = math.max(72, colW - labelW - 8)
    local charW = math.max(6, linuxFontSize(13) * 0.56)
    return math.max(18, math.floor(valueW / charW))
end

local function linuxLineHeight(baseHeight)
    local scale = (LINUX_SETUP and LINUX_SETUP.fontScale)
        or (SETUP_MENU and SETUP_MENU.fontScale)
        or getLinuxSetupFontScale()
    return math.max(12, math.floor((baseHeight * scale) + 0.5))
end

local function adjustLinuxSetupFontScale(delta)
    local target = LINUX_SETUP or SETUP_MENU
    if not target then return end
    local nextScale = clamp((target.fontScale or 1.0) + delta, LINUX_SETUP_FONT_SCALE_MIN, LINUX_SETUP_FONT_SCALE_MAX)
    if math.abs(nextScale - (target.fontScale or 1.0)) < 0.001 then return end
    target.fontScale = nextScale
    saveLinuxSetupFontScale(nextScale)
end

local function resetLinuxSetupFontScale()
    local target = LINUX_SETUP or SETUP_MENU
    if not target then return end
    target.fontScale = LINUX_SETUP_FONT_SCALE_DEFAULT
    saveLinuxSetupFontScale(LINUX_SETUP_FONT_SCALE_DEFAULT)
end

local function linuxPidAlive(pidFile)
    local f = io.open(pidFile, "r")
    if not f then return false, nil end
    local pidText = trim(f:read("*a") or "")
    local pid = tonumber(pidText)
    f:close()
    if not pid then return false, nil end
    local ok = os.execute("kill -0 " .. pid .. " >/dev/null 2>&1")
    return (ok == true or ok == 0), pid
end

local function captureLinuxWindowGeometry()
    if not (gfx and gfx.dock) then return nil end
    local dockState, wx, wy, ww, wh = gfx.dock(-1, 0, 0, 0, 0)
    if type(wx) ~= "number" or type(wy) ~= "number" or type(ww) ~= "number" or type(wh) ~= "number" then
        return nil
    end
    if ww <= 0 or wh <= 0 then
        return nil
    end
    return {
        dockState = dockState or 0,
        x = math.floor(wx),
        y = math.floor(wy),
        w = math.floor(ww),
        h = math.floor(wh),
    }
end

function enforceSetupWindowMinimum(state)
    if not (gfx and gfx.dock) then return end
    local dockState, wx, wy, ww, wh = gfx.dock(-1, 0, 0, 0, 0)
    if type(ww) ~= "number" or type(wh) ~= "number" then return end
    local needW = ww < 1120
    local needH = wh < 760
    if not (needW or needH) then
        if state then state.windowSizeClamped = false end
        return
    end
    local targetW = needW and 1120 or ww
    local targetH = needH and 760 or wh
    gfx.dock(dockState or 0, wx or 0, wy or 0, targetW, targetH)
    if state then state.windowSizeClamped = true end
end

local function restoreLinuxWindowGeometry()
    if not (LINUX_SETUP and LINUX_SETUP.windowGeometry and gfx and gfx.dock) then return end
    if LINUX_SETUP.geometryRestored then return end
    local g = LINUX_SETUP.windowGeometry
    gfx.dock(g.dockState or 0, g.x or 0, g.y or 0, g.w or 0, g.h or 0)
    LINUX_SETUP.geometryRestored = true
end

local function tryExec(cmd)
    local ok = os.execute(cmd)
    return ok == true or ok == 0
end

local function copyToClipboard(text)
    if reaper and reaper.CF_SetClipboard then
        reaper.CF_SetClipboard(text or "")
        return true
    end
    if OS == "macOS" then
        local tmp = os.tmpname()
        local f = io.open(tmp, "w")
        if f then
            f:write(text or "")
            f:close()
        end
        local ok = tryExec("pbcopy < " .. quoteArg(tmp) .. " 2>/dev/null")
        os.remove(tmp)
        return ok
    end
    if OS == "Linux" then
        local tmp = os.tmpname()
        local f = io.open(tmp, "w")
        if f then
            f:write(text or "")
            f:close()
        end
        local ok = tryExec("wl-copy < " .. quoteArg(tmp) .. " 2>/dev/null")
        if not ok then
            ok = tryExec("xclip -selection clipboard < " .. quoteArg(tmp) .. " 2>/dev/null")
        end
        os.remove(tmp)
        return ok
    end
    return false
end

local function openPath(path)
    -- Refuse invalid input before ANY dispatch, native API included: a NUL byte
    -- cannot cross execve, and a missing path can only produce a broken launch.
    if type(path) ~= "string" or path == "" or path:find("%z") then return false end
    -- Supported targets are existing local files/directories and http(s) URLs.
    if not path:find("^https?://") and not pathExists(path) then return false end
    -- The SWS native opener gets the path exactly once, verbatim. Its outcome is
    -- never second-guessed by a shell fallback, not even when it reports failure
    -- or throws: the desktop application may already have been launched.
    if reaper and reaper.CF_ShellExecute then
        pcall(reaper.CF_ShellExecute, path)
        return true
    end
    if OS == "Windows" and reaper and reaper.ExecProcess and not path:find('["\r\n]') then
        reaper.ExecProcess('explorer.exe "' .. path .. '"', -1)
        return true
    end
    local opener = (OS == "macOS") and "/usr/bin/open" or (OS == "Linux") and "xdg-open" or nil
    if not opener then return false end
    -- One literal positional argument, launched detached. The "launched"
    -- acknowledgement only proves the wrapper ran, never that the desktop
    -- application finished; a failed/ambiguous dispatch is never retried.
    return setupPosixLaunch(setupPosixArgvCommand(
        '"$1" "$2" </dev/null >/dev/null 2>&1 & printf launched', { opener, path }), 5000)
end

function openCapabilitiesPath(path)
    if type(path) ~= "string" or path == "" or path:find("%z") then
        msgBox("STEMwerk Setup", "Capabilities path is empty.", 0)
        return false
    end
    -- POSIX filenames may legitimately start or end with whitespace; keep them
    -- literal. Windows keeps its historical trim.
    local capPath = (OS == "Windows") and trim(path) or path
    if not fileExists(capPath) then
        msgBox("STEMwerk Setup", "Capabilities file not found:\n\n" .. tostring(capPath), 0)
        return false
    end
    if OS == "macOS" then
        if setupPosixLaunch(setupPosixArgvCommand('"$1" -R "$2" </dev/null >/dev/null 2>&1 & printf launched', { "/usr/bin/open", capPath }), 5000) then
            return true
        end
        local capDir = capPath:match("^(.*)[/\\][^/\\]+$") or ""
        if capDir ~= "" and setupPosixLaunch(setupPosixArgvCommand('"$1" "$2" </dev/null >/dev/null 2>&1 & printf launched', { "/usr/bin/open", capDir }), 5000) then
            return true
        end
        if reaper and reaper.CF_ShellExecute then
            pcall(reaper.CF_ShellExecute, capPath)
            return true
        end
        msgBox("STEMwerk Setup", "Could not open/reveal capabilities file:\n\n" .. tostring(capPath), 0)
        return false
    end
    return openPath(capPath)
end

local function isWindowsPythonAliasPath(path)
    local p = trim(path):lower()
    return p == "python" or p == "python.exe" or p == "py" or p == "py.exe"
end

local function setupResolveWindowsPython(runtime, state, capState)
    local capPython = resolvePath(capState and capState.PYTHON_PATH or "")
    local statePython = resolvePath((state and (state.PYTHON_PATH or state.VENV_PYTHON)) or "")
    local extPythonRaw = trim(getExt("pythonPath") or "")
    local extPython = resolvePath(extPythonRaw)

    local function usablePath(p)
        if p == "" then return false end
        if not isAbsolutePath(p) then return false end
        if isWindowsStorePythonPath(p) then return false end
        return fileExists(p)
    end

    local extValid = usablePath(extPython) and (not isWindowsPythonAliasPath(extPythonRaw))
    if extValid then
        return extPython, "ExtState"
    end
    if usablePath(capPython) then
        return capPython, "capabilities.env"
    end
    if usablePath(statePython) then
        return statePython, "bootstrap.env"
    end
    local runtimePython = resolvePath(runtime and runtime.venvPython or "")
    if usablePath(runtimePython) then
        return runtimePython, "runtime venv"
    end
    return extPython ~= "" and extPython or statePython, "unresolved"
end

-- Declared as a plain global function (not `local function`), matching
-- buildCheckOnlyVerdict/buildLinuxFinalRows/buildCheckOnlyFinalMessage
-- above: this makes it reachable by the headless behavioral test harness
-- (tests/support/run_setup_final_rows_headless.lua), which dofile()s this
-- script and can only see globals afterward. No functional change.
function buildWindowsSetupOverview(runtime, setupVersion, lastSetupVersion)
    local stateFile = runtime.runtimeState .. PATH_SEP .. "bootstrap.env"
    local capFile = runtime.runtimeState .. PATH_SEP .. "capabilities.env"
    local readyFile = runtime.runtimeState .. PATH_SEP .. "ready_to_go.env"
    local state = fileExists(stateFile) and parseStateFile(stateFile) or {}
    local capState = fileExists(capFile) and parseStateFile(capFile) or {}
    local readyState = fileExists(readyFile) and parseStateFile(readyFile) or {}
    local extPythonRaw = trim(getExt("pythonPath") or "")
    local extFfmpeg = trim(getExt("ffmpegPath") or "")
    local profile = trim(capState.PROFILE or state.PROFILE or "")
    local backend = trim(capState.BACKEND or state.BACKEND or "")
    local verification = trim(capState.VERIFICATION or "")
    local status = trim(state.STATUS or "")
    local reason = trim(state.STATUS_REASON or "")
    local capabilityBootstrapStatus = trim(capState.BOOTSTRAP_STATUS or "")
    local staleFailedVerification = (
        status == "ok"
        and (capabilityBootstrapStatus == "" or capabilityBootstrapStatus == "ok")
        and verification == "failed"
    )
    if staleFailedVerification then
        verification = ""
    end
    local ffmpeg = trim(resolvePath(capState.FFMPEG_PATH or state.FFMPEG_PATH or extFfmpeg))
    local python, pythonSource = setupResolveWindowsPython(runtime, state, capState)
    local readyHealthy = (
        trim(readyState.READY_TO_GO_STATUS or "") == "ok"
        and trim(readyState.MAIN_RUNTIME_STATUS or "") == "ok"
        and trim(capState.AUDIO_SEPARATOR or "") == "ok"
        and trim(capState.STEMWERK_CORE or "") == "ok"
    )
    -- Without same-run identity linking bootstrap.env/ready_to_go.env/
    -- bootstrap.log to this specific run, neither a cached readyHealthy
    -- snapshot nor an append-only bootstrap.log's historical "Bootstrap
    -- complete" line may rewrite the CURRENT bootstrap.env STATUS (running,
    -- deps_failed, guard_failed, etc) to ok -- that was exactly the
    -- release-blocking false positive this closes. status/reason above
    -- (read directly from the current bootstrap.env) are authoritative and
    -- are no longer overridden here; a running state stays running, a
    -- failed state stays failed with its exact current reason.
    if verification == "" and readyHealthy then
        verification = "ok"
    end
    local needsRepair = false

    if status ~= "" and status ~= "ok" then needsRepair = true end
    if verification ~= "" and verification ~= "ok" then needsRepair = true end
    if trim(capState.AUDIO_SEPARATOR or "") == "missing" then needsRepair = true end
    if trim(capState.STEMWERK_CORE or "") == "missing" then needsRepair = true end
    -- ready_to_go.env is always a CACHED snapshot here (this overview does no
    -- live probe of its own -- see classifyReadyState). A stale/old
    -- READY_TO_GO_STATUS of anything other than "ok" (e.g. a broken reading
    -- from months ago) must not, by itself, force needsRepair when every
    -- other current-ish signal above (status/verification/deps/paths) is
    -- healthy -- that was exactly the false-positive "needs Repair" bug.
    if python == "" or (not isAbsolutePath(python)) or (not fileExists(python)) then needsRepair = true end
    if ffmpeg == "" or (not fileExists(ffmpeg)) then needsRepair = true end

    local deps = {
        audio_separator = trim(capState.AUDIO_SEPARATOR or ""),
        stemwerk_core = trim(capState.STEMWERK_CORE or ""),
        samplerate = trim(capState.SAMPLERATE or state.SAMPLERATE or ""),
        julius = trim(capState.JULIUS or state.JULIUS or ""),
    }
    for k, v in pairs(deps) do
        if v == "" or v == "not_checked" then deps[k] = "not checked" end
    end

    return {
        runtimeBase = runtime.base or "",
        modelDir = getModelCacheDir(),
        setupStatus = (status ~= "" and status or "unknown"),
        setupReason = reason,
        profile = (profile ~= "" and profile or "unknown"),
        backend = (backend ~= "" and backend or "unknown"),
        pythonPath = python or "",
        pythonSource = pythonSource or "unknown",
        extPython = extPythonRaw ~= "" and extPythonRaw or "(empty)",
        ffmpegPath = ffmpeg ~= "" and ffmpeg or "unknown",
        verification = verification ~= "" and verification or "not checked",
        readyToGoStatus = trim(readyState.READY_TO_GO_STATUS or "") ~= "" and trim(readyState.READY_TO_GO_STATUS or "") or "unknown",
        readyToGoDetail = trim(readyState.READY_TO_GO_DETAIL or ""),
        -- Explicit provenance for readyToGoStatus/readyToGoDetail above: this
        -- overview never performs a live readiness probe, so ready_to_go.env
        -- can only ever be "cached"/"historical"/"invalid" here, never
        -- current. Callers must use readyToGoCurrentness to decide whether
        -- readyToGoStatus may be shown as a current fact (it may not).
        readyToGoCurrentness = classifyReadyState(readyState).currentness,
        readyToGoCachedAt = trim(readyState.READY_TO_GO_LAST_CHECK_UTC or ""),
        deps = deps,
        updateDetected = lastSetupVersion ~= "" and setupVersion ~= "" and lastSetupVersion ~= setupVersion,
        needsRepair = needsRepair,
    }
end

local function drawButton(label, x, y, w, h, style)
    local bg = setupThemeColor("buttonBg", { 0.2, 0.2, 0.2 })
    local border = setupThemeColor("border", { 1, 1, 1 })
    local text = setupThemeColor("buttonText", { 1, 1, 1 })
    if style == "primary" then
        bg = setupThemeColor("buttonPrimaryBg", { 0.96, 0.48, 0.10 })
        border = setupThemeColor("accent", { 1, 0.78, 0.40 })
    end
    gfx.set(bg[1], bg[2], bg[3], 1)
    gfx.rect(x, y, w, h, 1)
    gfx.set(border[1], border[2], border[3], 1)
    gfx.rect(x, y, w, h, 0)
    gfx.setfont(1, "Arial", linuxFontSize(13))
    gfx.set(text[1], text[2], text[3], 1)
    gfx.x = x + 8
    gfx.y = y + math.max(2, math.floor((h - linuxLineHeight(13)) / 2))
    gfx.drawstr(label)
end

local function isMouseIn(x, y, w, h)
    return gfx.mouse_x >= x and gfx.mouse_x <= (x + w) and gfx.mouse_y >= y and gfx.mouse_y <= (y + h)
end

local function drawLinuxPanel(x, y, w, h, bg, border)
    gfx.set(bg[1], bg[2], bg[3], bg[4] or 1)
    gfx.rect(x, y, w, h, 1)
    gfx.set(border[1], border[2], border[3], border[4] or 1)
    gfx.rect(x, y, w, h, 0)
end

local buildLinuxLogDisplayLines
local drawLinuxScrollbar

local function linuxValueColor(kind, isSuccess)
    if kind == "python_path" then
        return { 1.0, 100 / 255, 100 / 255, 1 }
    elseif kind == "ffmpeg_path" then
        return { 100 / 255, 200 / 255, 1.0, 1 }
    elseif kind == "cap_path" then
        return { 150 / 255, 100 / 255, 1.0, 1 }
    elseif kind == "log_path" then
        return { 100 / 255, 1.0, 150 / 255, 1 }
    elseif kind == "status_ok" then
        return { 0.25, 0.95, 0.35, 1 }
    elseif kind == "status_fail" then
        return { 1.0, 0.45, 0.15, 1 }
    elseif kind == "note" then
        return { 0.96, 0.76, 0.45, 1 }
    elseif kind == "muted" then
        return { 0.72, 0.74, 0.78, 1 }
    elseif isSuccess then
        return { 0.96, 0.96, 0.97, 1 }
    end
    return { 0.92, 0.92, 0.94, 1 }
end

local function resolveLinuxPythonPath(state)
    for _, candidate in ipairs({
        state.PYTHON_PATH or "",
        state.VENV_PYTHON or "",
        (LINUX_SETUP and LINUX_SETUP.runtime and LINUX_SETUP.runtime.venvPython) or "",
    }) do
        local resolved = resolvePath(candidate)
        if resolved ~= "" and (fileExists(resolved) or resolved:match("/%.venv/bin/python$")) then
            return resolved
        end
    end
    return ""
end

local function resolveLinuxFfmpegPath(state)
    if OS == "macOS" then
        local unixPath = resolveVerifyOnlyFfmpegPath(state or {}, {})
        if unixPath ~= "" then
            return unixPath
        end
    end
    for _, candidate in ipairs({
        state.FFMPEG_PATH or "",
        getExt("ffmpegPath"),
        "/usr/bin/ffmpeg",
        "/usr/local/bin/ffmpeg",
        "/opt/local/bin/ffmpeg",
        "/snap/bin/ffmpeg",
    }) do
        local resolved = resolvePath(candidate)
        if resolved ~= "" and fileExists(resolved) then
            return resolved
        end
    end
    return ""
end

local function measureLinuxInfoRows(rows, wrapWidth)
    local total = 0
    for _, row in ipairs(rows or {}) do
        local wrapped = wrapLine(tostring(row.value or ""), wrapWidth)
        local rowLines = math.max(1, #wrapped)
        if row.maxLines and row.maxLines > 0 then
            rowLines = math.min(rowLines, row.maxLines)
        end
        total = total + rowLines
    end
    return total
end

local function drawLinuxInfoRows(x, y, w, rows, wrapWidth, rowGap, successMode)
    gfx.setfont(1, "Arial Bold", linuxFontSize(13))
    local longestLabelW = 0
    for _, row in ipairs(rows or {}) do
        local lw = gfx.measurestr((row.label or "") .. ":")
        if lw > longestLabelW then longestLabelW = lw end
    end
    local labelW = math.max(100, math.min(math.floor(w * 0.42), math.floor(longestLabelW + 16)))
    local valueX = x + labelW
    local lineH = linuxLineHeight(18)
    rowGap = rowGap or linuxLineHeight(4)
    wrapWidth = wrapWidth or linuxWrapWidth(90)

    for _, row in ipairs(rows or {}) do
        local wrapped = wrapLine(tostring(row.value or ""), wrapWidth)
        if row.maxLines and row.maxLines > 0 and #wrapped > row.maxLines then
            local clipped = {}
            for i = 1, row.maxLines do
                clipped[i] = wrapped[i]
            end
            clipped[row.maxLines] = tostring(clipped[row.maxLines] or "") .. " ..."
            wrapped = clipped
        end
        gfx.setfont(1, "Arial Bold", linuxFontSize(13))
        gfx.set(0.72, 0.74, 0.78, 1)
        gfx.x = x
        gfx.y = y
        gfx.drawstr((row.label or "") .. ":")

        gfx.setfont(1, "Arial", linuxFontSize(13))
        local color = linuxValueColor(row.kind, successMode)
        gfx.set(color[1], color[2], color[3], color[4] or 1)
        for idx, line in ipairs(wrapped) do
            gfx.x = valueX
            gfx.y = y
            gfx.drawstr(line)
            if idx < #wrapped then
                y = y + lineH
            end
        end
        y = y + lineH + rowGap
    end
    return y
end

local function splitLinuxInfoRows(rows, leftLabels)
    local left = {}
    local right = {}
    local labelSet = {}
    for _, label in ipairs(leftLabels or {}) do
        labelSet[tostring(label)] = true
    end
    for _, row in ipairs(rows or {}) do
        local key = tostring(row.label or "")
        if labelSet[key] then
            left[#left + 1] = row
        else
            right[#right + 1] = row
        end
    end
    if #left == 0 and #right > 0 then
        left[#left + 1] = right[1]
        table.remove(right, 1)
    end
    return left, right
end

local function normalizeLinuxUiState(state, pidAlive)
    local out = {}
    for k, v in pairs(state or {}) do
        out[k] = v
    end
    if pidAlive and trim(out.STATUS or "") == "ok" then
        out.STATUS = "running"
    end
    return out
end

local function buildLinuxStatusRows(state, pidAlive, pid, lastLogLine)
    local rows = {}
    local stepLine = formatStepStatus(state)
    local note = prettyBackendNote(state.BACKEND_NOTE or "")

    rows[#rows + 1] = {
        label = "Phase",
        value = ((state.STATUS == "running" or state.STATUS == "" or not state.STATUS) and "Bootstrapping" or "Finalizing"),
        kind = "muted",
    }
    rows[#rows + 1] = {
        label = "Status",
        value = prettySetupStatus(state.STATUS or "running") .. ((LINUX_SETUP and LINUX_SETUP.spinner) and (" [" .. LINUX_SETUP.spinner .. "]") or ""),
        kind = (trim(state.STATUS or "") == "ok") and "status_ok" or "muted",
    }
    if trim(state.STATUS_REASON or "") ~= "" then
        rows[#rows + 1] = { label = "Reason", value = prettySetupReason(state.STATUS_REASON), kind = "muted", maxLines = 2 }
    end
    if stepLine ~= "" then
        rows[#rows + 1] = { label = "Step", value = stepLine:gsub("^Step%s*", ""), kind = "muted" }
    end
    if trim(state.PROFILE or "") ~= "" then
        rows[#rows + 1] = { label = "Profile", value = tostring(state.PROFILE), kind = "muted" }
    end
    if trim(state.BACKEND or "") ~= "" then
        rows[#rows + 1] = { label = "Backend", value = tostring(state.BACKEND), kind = "muted" }
    end
    rows[#rows + 1] = { label = "Python", value = resolveLinuxPythonPath(state), kind = "python_path" }
    rows[#rows + 1] = { label = "FFmpeg", value = resolveLinuxFfmpegPath(state), kind = "ffmpeg_path" }
    if trim(lastLogLine or "") ~= "" then
        rows[#rows + 1] = { label = "Last Log", value = tostring(lastLogLine), kind = "muted", maxLines = 1 }
    end
    rows[#rows + 1] = { label = "PID", value = tostring(pid or "") .. " (alive: " .. tostring(pidAlive) .. ")", kind = "muted" }
    rows[#rows + 1] = { label = "Log", value = tostring(LINUX_SETUP and LINUX_SETUP.logFile or ""), kind = "log_path" }
    if note ~= "" then
        rows[#rows + 1] = { label = "Note", value = note, kind = "note", maxLines = 2 }
    end
    return rows
end

-- Resolved Check-only verdict, built ONCE after all live probes and
-- reconciliation (reconcileCheckVerification) are complete. This is the
-- ONLY source buildLinuxFinalRows (and the verify-only Copy Summary text)
-- may use for Python/backend/device display and verifiedRuntimeOk once a
-- Check-only run has produced one: it must never be rebuilt independently
-- from stale bootstrap.env/capabilities.env state, which can disagree with
-- the live result (a previous run's python_missing/backend=cpu, etc).
-- Lower-authority stale evidence is preserved as provenance text only --
-- it never feeds verifiedRuntimeOk or the displayed values.
function buildCheckOnlyVerdict(verification, checkProbe, backend, backendReasonLabel, backendNoteLabel, deviceNames, capState, state)
    verification = verification or {}
    checkProbe = checkProbe or {}
    capState = capState or {}
    state = state or {}
    local verdict = {
        isCheckOnly = true,
        verifiedRuntimeOk = checkProbe.verifiedRuntimeOk == true,
        pythonPath = trim(verification.pythonPath or ""),
        pythonOk = verification.pythonOk == true,
        ffmpegPath = trim(verification.ffmpegPath or ""),
        ffmpegOk = verification.ffmpegOk == true,
        backend = trim(backend or ""),
        backendReason = trim(backendReasonLabel or ""),
        backendNote = trim(backendNoteLabel or ""),
        deviceNames = trim(deviceNames or ""),
        adjustedErrors = checkProbe.adjustedErrors or {},
        staleProvenance = {},
    }
    -- notProvenOnly: true only when the current verdict is not verified ok
    -- AND the sole reason is that the Torch runtime probe itself could not
    -- complete this invocation (never a genuine detected drift/failure). See
    -- isNotProvenOnlyErrorSet above. Consumers (buildLinuxFinalRows,
    -- buildCheckOnlyFinalMessage) use this to avoid presenting an incomplete
    -- verification as if it were a genuine current failure.
    verdict.notProvenOnly = (not verdict.verifiedRuntimeOk) and isNotProvenOnlyErrorSet(verdict.adjustedErrors)
    -- Record (never apply) conflicts between stale recorded state and the
    -- resolved current verdict, only when the current verdict is healthy --
    -- a stale failure sitting alongside a genuinely current failure isn't a
    -- "conflict", it's just more of the same current problem.
    if verdict.verifiedRuntimeOk then
        local staleReason = trim(state.STATUS_REASON or "")
        if staleReason ~= "" and stalePythonBackendReason(staleReason) then
            verdict.staleProvenance[#verdict.staleProvenance + 1] =
                "stale bootstrap state reported " .. staleReason .. ", ignored because the current Python probe succeeded"
        end
        local staleBackend = trim(capState.BACKEND or state.BACKEND or "")
        if staleBackend ~= "" and staleBackend:lower() ~= verdict.backend:lower() then
            verdict.staleProvenance[#verdict.staleProvenance + 1] =
                "stale capabilities reported backend=" .. staleBackend .. ", ignored because the current probe reported backend=" .. verdict.backend
        end
        if checkProbe.usedCachedReadyStateFallback then
            verdict.staleProvenance[#verdict.staleProvenance + 1] =
                "macOS cached ready_to_go/capabilities state also reported healthy; noted for context only, it was not used to decide the current Runtime result above"
        end
    end
    return verdict
end

-- Small, pure, headlessly-testable three-state presentation mapping. This is
-- the ONLY place that decides ok/failed/not_proven for a Linux Setup final
-- result -- both the drawn window (buildLinuxFinalRows/linuxDrawFinal) and
-- Copy Summary (buildCheckOnlyFinalMessage) render from its output rather
-- than each re-deriving their own true/false split, so they cannot disagree.
--
-- `runtimeState` reflects the Torch runtime probe alone (ok/not_proven/failed
-- from `verdict`) and is NEVER widened by an unrelated basic-check failure --
-- a not-proven runtime stays not_proven even when, say, FFmpeg is missing
-- (see the MIXED-state tests). `overallState`/`state`/`headline` fold in
-- `allBasicChecksOk` too: a not-proven-only *overall* result additionally
-- requires every basic file/dir check to have passed, because a genuine
-- unrelated failure must never be hidden behind "verification was
-- incomplete". `allBasicChecksOk` may be omitted (nil) by callers that only
-- care about `runtimeState` and have no basic-checks list of their own --
-- nil is treated as "no unrelated failure known", never as a false one.
function deriveLinuxFinalPresentation(finalSuccess, allBasicChecksOk, verdict)
    verdict = verdict or {}
    local isCheckOnly = verdict.isCheckOnly == true

    local runtimeState
    if isCheckOnly then
        if verdict.verifiedRuntimeOk then
            runtimeState = "ok"
        elseif verdict.notProvenOnly == true then
            runtimeState = "not_proven"
        else
            runtimeState = "failed"
        end
    else
        runtimeState = finalSuccess and "ok" or "failed"
    end

    -- runtimeKind mirrors runtimeState into the linuxValueColor "kind" vocabulary
    -- (status_ok/note/status_fail) already used by buildLinuxFinalRows's Backend/
    -- Reason rows, so any other Runtime-specific rendering (e.g. the step legend's
    -- "1. Runtime" segment) can share the exact same not_proven-safe color mapping
    -- instead of re-deriving its own.
    local runtimeKind
    if runtimeState == "ok" then
        runtimeKind = "status_ok"
    elseif runtimeState == "not_proven" then
        runtimeKind = "note"
    else
        runtimeKind = "status_fail"
    end

    if finalSuccess then
        return { state = "ok", headline = "Setup complete.", runtimeState = runtimeState, runtimeKind = runtimeKind, overallState = "ok" }
    end

    local notProvenOnly = allBasicChecksOk ~= false and verdict.notProvenOnly == true
    if notProvenOnly then
        return { state = "not_proven", headline = "Setup verification was incomplete.", runtimeState = runtimeState, runtimeKind = runtimeKind, overallState = "not_proven" }
    end

    return { state = "failed", headline = "Setup was not completely successful.", runtimeState = runtimeState, runtimeKind = runtimeKind, overallState = "failed" }
end

-- `verdict`, when supplied (the resolved Check-only verdict above), is the
-- ONLY source for Python/backend/device rows -- capState/state are only
-- consulted as a fallback for callers (Repair/bootstrap) that have not
-- produced a resolved verdict of their own.
function buildLinuxFinalRows(state, capState, runtime, logFile, finalSuccess, verdict)
    local rows = {}
    local pythonPath, ffmpegPath, profile, backend, backendReason, backendNote, deviceNames, verifiedRuntimeOk

    if verdict and verdict.isCheckOnly then
        pythonPath = verdict.pythonPath
        ffmpegPath = verdict.ffmpegPath
        profile = trim(capState.PROFILE or state.PROFILE or "")
        backend = verdict.backend
        backendReason = prettyBackendReason(verdict.backendReason)
        backendNote = prettyBackendNote(verdict.backendNote)
        deviceNames = verdict.deviceNames
        verifiedRuntimeOk = verdict.verifiedRuntimeOk
    else
        pythonPath = trim(capState.PYTHON_PATH or state.PYTHON_PATH or resolveLinuxPythonPath(state))
        ffmpegPath = trim(capState.FFMPEG_PATH or state.FFMPEG_PATH or resolveLinuxFfmpegPath(state))
        profile = trim(capState.PROFILE or state.PROFILE or "")
        backend = trim(capState.BACKEND or state.BACKEND or "")
        backendReason = prettyBackendReason(capState.BACKEND_REASON or state.BACKEND_REASON or "")
        backendNote = prettyBackendNote(capState.BACKEND_NOTE or state.BACKEND_NOTE or "")
        deviceNames = trim(capState.DEVICE_NAMES or "")
        verifiedRuntimeOk = finalSuccess
    end

    -- Backend/Reason rows below are Runtime-specific: their color must track
    -- the Torch runtime's OWN state (deriveLinuxFinalPresentation's
    -- runtimeState), not the overall finalSuccess flag -- otherwise a
    -- not-proven-only Check (nothing found broken, verification just
    -- incomplete) would render with the same red kind as a genuine current
    -- failure. allBasicChecksOk is intentionally omitted (nil) here: an
    -- unrelated basic-check failure must not repaint the Runtime rows
    -- themselves, only the overall headline (see MIXED-state tests).
    local presentation = deriveLinuxFinalPresentation(finalSuccess, nil, verdict)
    local runtimeKind
    if presentation.runtimeState == "ok" then
        runtimeKind = "status_ok"
    elseif presentation.runtimeState == "not_proven" then
        runtimeKind = "note"
    else
        runtimeKind = "status_fail"
    end

    rows[#rows + 1] = { label = "Python", value = pythonPath, kind = "python_path" }
    rows[#rows + 1] = { label = "FFmpeg", value = ffmpegPath, kind = "ffmpeg_path" }
    if profile ~= "" then
        rows[#rows + 1] = { label = "Profile", value = profile, kind = "muted" }
    end
    if backend ~= "" then
        rows[#rows + 1] = { label = "Backend", value = backend, kind = runtimeKind }
    end
    if not (verdict and verdict.isCheckOnly) and trim(state.STATUS_REASON or "") ~= "" then
        rows[#rows + 1] = { label = "Reason", value = prettySetupReason(state.STATUS_REASON), kind = "muted", maxLines = 2 }
    end
    -- A Check-only current failure must be visible here too, not only in
    -- Copy Summary (buildCheckOnlyFinalMessage) -- otherwise the visible
    -- window can show all-[not colored red]-looking rows while the concrete
    -- current reason only exists in the copyable text.
    if verdict and verdict.isCheckOnly and not verifiedRuntimeOk then
        local reasonText = formatCheckErrors(verdict.adjustedErrors)
        if reasonText ~= "" and reasonText ~= "none" then
            -- A not-proven-only reason (the Torch probe itself could not
            -- complete, nothing was actually found broken) must not render
            -- with the same red "status_fail" kind as a genuine current
            -- failure -- that would visually claim a failure that was never
            -- established. Same runtimeKind as the Backend row above, so the
            -- two never disagree.
            rows[#rows + 1] = { label = "Reason", value = reasonText, kind = runtimeKind, maxLines = 3 }
        end
    end
    if backendReason ~= "" then
        rows[#rows + 1] = { label = "Backend reason", value = backendReason, kind = "muted", maxLines = 2 }
    end
    if backendNote ~= "" then
        rows[#rows + 1] = { label = "Note", value = backendNote, kind = "note", maxLines = 2 }
    end
    if deviceNames ~= "" then
        rows[#rows + 1] = { label = "Devices", value = deviceNames, kind = "muted", maxLines = 1 }
    end
    rows[#rows + 1] = { label = "Capabilities", value = tostring((runtime and runtime.runtimeState or "") .. PATH_SEP .. "capabilities.env"), kind = "cap_path", maxLines = 1 }
    rows[#rows + 1] = { label = "Log", value = tostring(logFile or ""), kind = "log_path", maxLines = 1 }
    if verdict and verdict.isCheckOnly and verdict.staleProvenance and #verdict.staleProvenance > 0 then
        rows[#rows + 1] = { label = "Historical", value = table.concat(verdict.staleProvenance, " | "), kind = "muted", maxLines = 3 }
    end
    return rows
end

-- Finding 3 (2.3.1.1 adversarial review): shared with labelHistoricalCheckOnlyLogLines
-- below so drawLinuxLogPanel can reliably detect and peel this exact marker
-- line off the scrollable buffer. Declared as a global function (not a
-- top-level local) for the same headless-testability reason as
-- labelHistoricalCheckOnlyLogLines/linuxLogPanelDefaultScrollToTop, and to
-- avoid spending another slot of this file's 200-local-per-scope budget.
function historicalCheckOnlyLogMarkerText()
    return "--- Previous bootstrap/repair log (historical; not from this Check) ---"
end

-- Pure split, headlessly testable: if logLines[1] is the historical-provenance
-- marker, peel it off and return it separately from the remaining body lines;
-- otherwise return no banner and the original lines untouched. This lets the
-- marker be rendered as a fixed, always-visible banner instead of living
-- inside the scrollable console body, so the console can safely default to
-- showing its actual current end-lines (bottom) without ever scrolling the
-- provenance notice out of view.
function splitHistoricalLogBanner(logLines)
    if not logLines or logLines[1] ~= historicalCheckOnlyLogMarkerText() then
        return nil, logLines or {}
    end
    local body = {}
    for i = 2, #logLines do
        body[#body + 1] = logLines[i]
    end
    return logLines[1], body
end

local function drawLinuxLogPanel(logX, logY, logW, logH, logLines, footerText)
    drawLinuxPanel(logX, logY, logW, logH, { 0.06, 0.06, 0.07, 1 }, { 0.22, 0.22, 0.24, 1 })

    local logHeaderY = logY + 12
    gfx.setfont(1, "Arial Bold", linuxFontSize(14))
    gfx.set(1, 1, 1, 1)
    gfx.x = logX + 14
    gfx.y = logHeaderY
    gfx.drawstr("Console output")

    local logInnerPad = 14
    local scrollbarW = 24
    local logBodyY = logHeaderY + 22
    local footerH = 28
    local wrapWidth = linuxWrapWidth(132)

    local bannerText, bodyLogLines = splitHistoricalLogBanner(logLines)
    if bannerText then
        local bannerLineH = linuxLineHeight(11)
        gfx.setfont(1, "Arial Bold", linuxFontSize(11))
        gfx.set(0.95, 0.78, 0.30, 1)
        local by = logBodyY
        for _, bl in ipairs(wrapLine(bannerText, wrapWidth)) do
            gfx.x = logX + logInnerPad
            gfx.y = by
            gfx.drawstr(bl)
            by = by + bannerLineH
        end
        gfx.set(0.30, 0.30, 0.33, 1)
        gfx.line(logX + 1, by, logX + logW - 2, by)
        gfx.set(1, 1, 1, 1)
        logBodyY = by + 6
    end

    local availableBodyH = logH - (logBodyY - logY) - footerH - logInnerPad
    local logBodyH = math.max(80, availableBodyH)
    local logTextX = logX + logInnerPad
    local logTextY = logBodyY
    local logTextW = math.max(120, logW - (logInnerPad * 2) - scrollbarW - 8)
    local logLineH = linuxLineHeight(14)
    local displayLines = buildLinuxLogDisplayLines(bodyLogLines, wrapWidth)
    local visibleLines = math.max(1, math.floor(logBodyH / logLineH))
    local totalLines = #displayLines
    syncLinuxLogScroll(displayLines, visibleLines)
    local startIdx = math.max(1, totalLines - visibleLines - (LINUX_SETUP.logScroll or 0) + 1)
    local endIdx = math.min(totalLines, startIdx + visibleLines - 1)

    LINUX_SETUP.logRect = { x = logTextX, y = logTextY, w = logTextW, h = logBodyH }
    LINUX_SETUP.scrollbarRect = { x = logX + logW - logInnerPad - scrollbarW, y = logBodyY, w = scrollbarW, h = logBodyH }
    LINUX_SETUP.visibleLogLines = visibleLines
    LINUX_SETUP.totalLogLines = totalLines

    gfx.setfont(1, "Courier New", linuxFontSize(12))
    local drawY = logTextY
    for i = startIdx, endIdx do
        local item = displayLines[i]
        setLinuxLogLineColor(item and item.source or "")
        gfx.x = logTextX
        gfx.y = drawY
        gfx.drawstr(item and item.text or "")
        drawY = drawY + logLineH
    end

    drawLinuxScrollbar(LINUX_SETUP.scrollbarRect, totalLines, visibleLines)
    local footerY = logY + logH - footerH
    gfx.set(0.30, 0.30, 0.33, 1)
    gfx.line(logX + 1, footerY - 1, logX + logW - 2, footerY - 1)
    gfx.set(0.11, 0.11, 0.12, 1)
    gfx.rect(logX + 1, footerY, logW - 2, footerH, 1)
    gfx.set(0.24, 0.24, 0.26, 1)
    gfx.rect(logX + 1, footerY, logW - 2, footerH, 0)
    gfx.set(0.70, 0.70, 0.72, 1)
    gfx.setfont(1, "Arial", linuxFontSize(11))
    gfx.x = logX + 14
    gfx.y = footerY + math.max(4, math.floor((footerH - linuxFontSize(11)) / 2) - 1)
    gfx.drawstr(footerText or "Console wheel scrolls. Wheel outside console zooms text. Use +/- or 0 for text size.")
    gfx.set(1, 1, 1, 1)
end

local function drawIntroActionButton(label, x, y, w, h, accent, hovered, primary)
    local fill = primary and { accent[1], accent[2], accent[3], hovered and 0.95 or 0.82 } or { 0.16, 0.16, 0.18, hovered and 1 or 0.92 }
    local border = primary and { accent[1], accent[2], accent[3], 1 } or { 0.34, 0.34, 0.38, 1 }
    gfx.set(fill[1], fill[2], fill[3], fill[4])
    gfx.rect(x, y, w, h, 1)
    gfx.set(border[1], border[2], border[3], border[4])
    gfx.rect(x, y, w, h, 0)
    gfx.set(1, 1, 1, 1)
    gfx.setfont(1, primary and "Arial Bold" or "Arial", linuxFontSize(13))
    local tw = gfx.measurestr(label)
    gfx.x = x + math.floor((w - tw) / 2)
    gfx.y = y + math.max(4, math.floor((h - linuxFontSize(13)) / 2) - 1)
    gfx.drawstr(label)
end

local function showStyledIntroDialog(runtime)
    local runtimeBase = tostring(runtime and runtime.base or "")
    local intro =
        "Run this setup once in REAPER before using STEMwerk.lua.\n\n"
        .. "STEMwerk will check and repair components if needed:\n\n"
        .. "- Python runtime\n"
        .. "- FFmpeg\n"
        .. "- STEMwerk venv in:\n  " .. runtimeBase .. "\n\n"
        .. "Continue?"
    return msgBox("STEMwerk Setup", intro, 4) == 6
end

buildLinuxLogDisplayLines = function(logLines, wrapWidth)
    local out = {}
    logLines = logLines or {}
    for sourceIndex, line in ipairs(logLines) do
        local wrapped = wrapLine(line, wrapWidth, true)
        for segmentIndex, segment in ipairs(wrapped) do
            local before, after = {}, {}
            for distance = 1, 4 do
                before[distance] = logLines[sourceIndex - distance]
                after[distance] = logLines[sourceIndex + distance]
            end
            out[#out + 1] = {
                text = segment.text,
                source = line,
                sourceIndex = sourceIndex,
                segmentIndex = segmentIndex,
                segmentCount = #wrapped,
                charStart = segment.charStart,
                charEnd = segment.charEnd,
                sourceBefore = before,
                sourceAfter = after,
            }
        end
    end
    return out
end

if STEMWERK_SETUP_HEADLESS_TEST and type(STEMWERK_SETUP_TEST_HOOKS) == "table" then
    STEMWERK_SETUP_TEST_HOOKS.buildLinuxLogDisplayLines = buildLinuxLogDisplayLines
end

local function copyLogContext(values)
    local copy = {}
    for i = 1, 4 do copy[i] = values and values[i] or nil end
    return copy
end

local function captureLinuxLogAnchor(displayLines, displayIndex)
    local item = displayLines and displayLines[displayIndex]
    if not item then return nil end
    local occurrence, reverseOccurrence = 0, 0
    for _, candidate in ipairs(displayLines) do
        if candidate.segmentIndex == 1 and candidate.source == item.source then
            if candidate.sourceIndex <= item.sourceIndex then occurrence = occurrence + 1 end
            if candidate.sourceIndex >= item.sourceIndex then reverseOccurrence = reverseOccurrence + 1 end
        end
    end
    return {
        source = item.source,
        charStart = item.charStart or 1,
        occurrence = occurrence,
        reverseOccurrence = reverseOccurrence,
        sourceBefore = copyLogContext(item.sourceBefore),
        sourceAfter = copyLogContext(item.sourceAfter),
    }
end

local function findLinuxLogAnchor(displayLines, anchor)
    if not anchor then return nil end
    local candidates = {}
    local occurrence = 0
    for index, item in ipairs(displayLines or {}) do
        if item.segmentIndex == 1 and item.source == anchor.source then
            occurrence = occurrence + 1
            candidates[#candidates + 1] = { index = index, item = item, occurrence = occurrence }
        end
    end
    local totalMatches = #candidates
    local best, bestScore
    for _, candidate in ipairs(candidates) do
        local score = 0
        for distance = 1, 4 do
            local weight = 5 - distance
            if anchor.sourceBefore[distance] ~= nil
                and anchor.sourceBefore[distance] == candidate.item.sourceBefore[distance] then
                score = score + weight
            end
            if anchor.sourceAfter[distance] ~= nil
                and anchor.sourceAfter[distance] == candidate.item.sourceAfter[distance] then
                score = score + weight
            end
        end
        if candidate.occurrence == anchor.occurrence then score = score + 1 end
        if (totalMatches - candidate.occurrence + 1) == anchor.reverseOccurrence then score = score + 1 end
        if bestScore == nil or score > bestScore then
            best, bestScore = candidate, score
        end
    end
    if not best then return nil end

    local nearestIndex, nearestDistance
    for index, item in ipairs(displayLines) do
        if item.sourceIndex == best.item.sourceIndex then
            if anchor.charStart >= (item.charStart or 1) and anchor.charStart <= (item.charEnd or 0) then
                return index
            end
            local distance = math.abs((item.charStart or 1) - anchor.charStart)
            if nearestDistance == nil or distance < nearestDistance then
                nearestIndex, nearestDistance = index, distance
            end
        end
    end
    return nearestIndex
end

-- The first visible source line and wrapped character position are the
-- stable anchor; numeric distance-from-bottom is only the scrollbar value.
function syncLinuxLogScroll(displayLines, visibleLines, target)
    target = target or LINUX_SETUP
    if not target then return 0 end
    local totalLines = #(displayLines or {})
    local maxScroll = math.max(0, totalLines - visibleLines)
    if target.followTail then
        target.logScroll = 0
        target.logAnchor = nil
    elseif target.logAnchor then
        local anchorIndex = findLinuxLogAnchor(displayLines, target.logAnchor)
        if anchorIndex then
            target.logScroll = totalLines - visibleLines - anchorIndex + 1
        else
            target.logScroll = maxScroll
        end
    end
    target.logScroll = clamp(target.logScroll or 0, 0, maxScroll)
    target.lastDisplayLines = displayLines
    target.lastVisibleLines = visibleLines
    if not target.followTail then
        local firstVisible = math.max(1, totalLines - visibleLines - target.logScroll + 1)
        target.logAnchor = captureLinuxLogAnchor(displayLines, firstVisible)
    end
    return maxScroll
end

-- Finding 5 (2.3.1.1 first adversarial review): the single shared helper for
-- every manual scroll-position mutation -- wheel, scrollbar drag, and
-- keyboard all route through this, so followTail can never drift out of
-- sync with a site that moves the scroll position by hand. A deliberate
-- scroll away from the bottom stops auto-following new log output (see
-- linuxSetupTick's followTail check); landing back at (or very near) the
-- Global (not local) and target-parameterized for the same headless-
-- testability reason as syncLinuxLogScroll above.
function setLinuxLogScrollManual(newScroll, totalLines, visibleLines, target)
    target = target or LINUX_SETUP
    if not target then return end
    local maxScroll = math.max(0, totalLines - visibleLines)
    target.logScroll = clamp(newScroll, 0, maxScroll)
    target.followTail = target.logScroll <= 2
    if target.followTail then
        target.logAnchor = nil
    elseif target.lastDisplayLines and #target.lastDisplayLines == totalLines then
        local firstVisible = math.max(1, totalLines - visibleLines - target.logScroll + 1)
        target.logAnchor = captureLinuxLogAnchor(target.lastDisplayLines, firstVisible)
    else
        target.logAnchor = nil
    end
end

function adjustLinuxLogScroll(delta, totalLines, visibleLines, target)
    target = target or LINUX_SETUP
    if not target then return end
    setLinuxLogScrollManual((target.logScroll or 0) + delta, totalLines, visibleLines, target)
end

-- Keyboard line/page steps are deliberate: after one, a view that left the exact bottom must stop live-follow
-- (setLinuxLogScrollManual's "within 2 lines of the bottom" tolerance is meant for the wheel and would silently snap a
-- 1-line Up back to the tail). Keeps the same anchor behaviour as a manual scroll away from the tail.
function leaveLinuxLiveFollowAfterKey(totalLines, visibleLines, target)
    target = target or LINUX_SETUP
    if not target or not target.followTail or (target.logScroll or 0) <= 0 then return end
    target.followTail = false
    if target.lastDisplayLines and #target.lastDisplayLines == totalLines then
        local firstVisible = math.max(1, totalLines - visibleLines - target.logScroll + 1)
        target.logAnchor = captureLinuxLogAnchor(target.lastDisplayLines, firstVisible)
    end
end

drawLinuxScrollbar = function(rect, totalLines, visibleLines)
    if not rect then return end
    local x, y, w, h = rect.x, rect.y, rect.w, rect.h
    gfx.set(0.10, 0.10, 0.10, 1)
    gfx.rect(x, y, w, h, 1)
    gfx.set(0.35, 0.35, 0.35, 1)
    gfx.rect(x, y, w, h, 0)

    if totalLines <= 0 or visibleLines >= totalLines then
        gfx.set(0.22, 0.22, 0.22, 1)
        gfx.rect(x + 2, y + 2, w - 4, h - 4, 1)
        return
    end

    local maxScroll = math.max(1, totalLines - visibleLines)
    local thumbH = math.max(20, math.floor((visibleLines / totalLines) * h))
    local travel = math.max(1, h - thumbH)
    local scrollRatio = (LINUX_SETUP and LINUX_SETUP.logScroll or 0) / maxScroll
    local thumbY = y + math.floor((1 - scrollRatio) * travel)
    gfx.set(0.34, 0.34, 0.34, 1)
    gfx.rect(x + 2, thumbY + 2, w - 4, math.max(8, thumbH - 4), 1)
end

local function defaultSetupStepTotal()
    return isIntelMacDksUnsupported() and 4 or 5
end

local function linuxCurrentStep(state)
    local idx = tonumber(trim(state.STEP_INDEX or ""))
    local total = tonumber(trim(state.STEP_TOTAL or ""))
    if not total or total < 1 then
        total = defaultSetupStepTotal()
    end
    if idx and idx >= 1 and idx <= total then
        if LINUX_SETUP and LINUX_SETUP.lastStepIndex and idx < LINUX_SETUP.lastStepIndex then
            return LINUX_SETUP.lastStepIndex
        end
        if LINUX_SETUP then
            LINUX_SETUP.lastStepIndex = idx
        end
        return idx
    end
    if trim(state.STATUS or "") == "ok" then
        if LINUX_SETUP then
            LINUX_SETUP.lastStepIndex = total
        end
        return total
    end
    if LINUX_SETUP and LINUX_SETUP.lastStepIndex and LINUX_SETUP.lastStepIndex >= 1 then
        return LINUX_SETUP.lastStepIndex
    end
    return 1
end

local function linuxActiveStepFill(state, logLines)
    if trim(state.STATUS or "") == "ok" then
        if LINUX_SETUP then
            LINUX_SETUP.stepFillByIndex = LINUX_SETUP.stepFillByIndex or {}
            LINUX_SETUP.stepFillByIndex[4] = 1
        end
        return 1
    end
    local stepIndex = linuxCurrentStep(state)
    local stepFillByIndex = nil
    local cachedFill = 0.08
    if LINUX_SETUP then
        LINUX_SETUP.stepFillByIndex = LINUX_SETUP.stepFillByIndex or {}
        stepFillByIndex = LINUX_SETUP.stepFillByIndex
        cachedFill = tonumber(stepFillByIndex[stepIndex] or 0.08) or 0.08
        for s = 1, stepIndex - 1 do
            stepFillByIndex[s] = 1
        end
    end
    for i = #logLines, 1, -1 do
        local line = tostring(logLines[i] or "")
        local pct = tonumber(line:match("(%d+)%%"))
        if pct and pct >= 0 and pct <= 100 then
            local fill = math.max(cachedFill, clamp(pct / 100, 0.08, 1.0))
            if stepFillByIndex then
                stepFillByIndex[stepIndex] = fill
            end
            return fill
        end
        local current, total = line:match("([%d%.]+)%s*/%s*([%d%.]+)%s*GB")
        current = tonumber(current)
        total = tonumber(total)
        if current and total and total > 0 then
            local fill = math.max(cachedFill, clamp(current / total, 0.08, 1.0))
            if stepFillByIndex then
                stepFillByIndex[stepIndex] = fill
            end
            return fill
        end
    end
    local creepFill = clamp(cachedFill + 0.006, 0.08, 0.92)
    if stepFillByIndex then
        stepFillByIndex[stepIndex] = creepFill
    end
    return creepFill
end

local function linuxProgressPercent(state, logLines)
    if trim(state.STATUS or "") == "ok" then
        if LINUX_SETUP then
            LINUX_SETUP.lastProgressPct = 100
        end
        return 100, 1
    end
    local idx = linuxCurrentStep(state)
    local activeFill = linuxActiveStepFill(state, logLines or {})
    local total = tonumber(trim(state.STEP_TOTAL or ""))
    if not total or total < 1 then
        total = defaultSetupStepTotal()
    end
    local segment = 100 / total
    local completed = (idx - 1) * segment
    local pct = completed + (activeFill * segment)
    if LINUX_SETUP then
        local prev = tonumber(LINUX_SETUP.lastProgressPct or 0) or 0
        pct = math.max(prev, pct)
        LINUX_SETUP.lastProgressPct = pct
    end
    return math.floor(pct + 0.5), activeFill
end

local function linuxStageColor(stepIndex)
    local colors = {
        { 255, 100, 100 },
        { 100, 200, 255 },
        { 150, 100, 255 },
        { 100, 255, 100 },
        { 255, 196, 80 },
    }
    local c = colors[tonumber(stepIndex or 0) or 0] or colors[4]
    return c[1] / 255, c[2] / 255, c[3] / 255
end

local function setupUiLabel()
    return setupPlatformLabel()
end

function setupThemeColor(key, fallback)
    local colors = ACTIVE_THEME and ACTIVE_THEME.colors or nil
    local value = colors and colors[key]
    if type(value) == "table" then
        return value
    end
    return fallback
end

function setupText(key, fallback)
    local value = T and T(key)
    local keyText = tostring(key or "")
    local humanized = keyText:gsub("_", " ")
    if value ~= nil then
        value = tostring(value)
        if value ~= "" and value ~= keyText and value ~= humanized then
            return value
        end
    end
    return tostring(fallback or keyText)
end

function setupChoiceLabel(choiceId)
    local key = ({
        ["verify"] = "setup_choice_verify_label",
        ["repair"] = "setup_choice_repair_label",
        ["rebuild-venv"] = "setup_choice_rebuild_venv_label",
        ["support-bundle"] = "setup_choice_support_bundle_label",
        ["open-logs"] = "setup_choice_open_logs_label",
        ["open-runtime"] = "setup_choice_open_runtime_label",
        ["drumsep-runtime"] = "setup_choice_drumsep_runtime_label",
        ["drumsep-rocm-runtime"] = "setup_choice_drumsep_rocm_runtime_label",
        ["drumsep-cuda-runtime"] = "setup_choice_drumsep_cuda_runtime_label",
        ["drumsep-directml-runtime"] = "setup_choice_drumsep_directml_runtime_label",
        ["optional-models"] = "setup_choice_optional_models_label",
        ["delete-models"] = "setup_choice_delete_models_label",
        ["delete-runtime"] = "setup_choice_delete_runtime_label",
        ["task-status"] = "setup_task_status_label",
        ["cancel"] = "setup_choice_cancel_label",
    })[tostring(choiceId or "")]
    return key and setupText(key, tostring(choiceId or "")) or tostring(choiceId or "")
end

function setupChoiceSubtitle(choiceId)
    local key = ({
        ["verify"] = "setup_choice_verify_sub",
        ["repair"] = "setup_choice_repair_sub",
        ["rebuild-venv"] = "setup_choice_rebuild_venv_sub",
        ["support-bundle"] = "setup_choice_support_bundle_sub",
        ["open-logs"] = "setup_choice_open_logs_sub",
        ["open-runtime"] = "setup_choice_open_runtime_sub",
        ["drumsep-runtime"] = "setup_choice_drumsep_runtime_sub",
        ["drumsep-rocm-runtime"] = "setup_choice_drumsep_rocm_runtime_sub",
        ["drumsep-cuda-runtime"] = "setup_choice_drumsep_cuda_runtime_sub",
        ["drumsep-directml-runtime"] = "setup_choice_drumsep_directml_runtime_sub",
        ["optional-models"] = "setup_choice_optional_models_sub",
        ["delete-models"] = "setup_choice_delete_models_sub",
        ["delete-runtime"] = "setup_choice_delete_runtime_sub",
        ["task-status"] = "setup_task_status_sub",
        ["cancel"] = "setup_choice_cancel_sub",
    })[tostring(choiceId or "")]
    return key and setupText(key, "") or ""
end

function setupSummaryLabel(choiceId, fallback)
    local key = ({
        ["verify"] = "setup_summary_check_only",
        ["repair"] = "setup_summary_repair",
        ["rebuild-venv"] = "setup_summary_rebuild_venv",
        ["support-bundle"] = "setup_summary_save_bundle",
        ["open-logs"] = "setup_summary_open_logs",
        ["open-runtime"] = "setup_summary_open_runtime",
        ["drumsep-runtime"] = "setup_summary_drumkit_cpu",
        ["drumsep-rocm-runtime"] = "setup_summary_drumkit_rocm",
        ["drumsep-cuda-runtime"] = "setup_summary_drumkit_cuda",
        ["drumsep-directml-runtime"] = "setup_summary_drumkit_dml",
        ["optional-models"] = "setup_summary_optional_models",
        ["delete-models"] = "setup_summary_delete_models",
        ["delete-runtime"] = "setup_summary_delete_runtime",
        ["task-status"] = "setup_task_status_label",
        ["cancel"] = "setup_summary_cancel",
    })[tostring(choiceId or "")]
    return key and setupText(key, fallback or tostring(choiceId or "")) or tostring(fallback or choiceId or "")
end

function refreshSetupMenuChoiceLabels(menu)
    for _, choice in ipairs((menu and menu.choices) or {}) do
        -- Linux only (choice.linuxGpuCapability is nil everywhere else,
        -- including macOS, which keeps the unchanged generic label below):
        -- describe the actually-detected route instead of a generic name.
        -- "unknown" (not yet probed) falls through to the same neutral
        -- generic label as macOS -- never claim a backend without evidence.
        if choice.id == "drumsep-runtime" and choice.linuxGpuCapability == "cpu" then
            choice.label = setupText("setup_choice_drumsep_runtime_cpu_label", "Kit Split CPU runtime")
            choice.sub = setupText("setup_choice_drumsep_runtime_cpu_sub", "Install/repair optional Kit Split runtime (CPU)")
        elseif choice.id == "drumsep-runtime" and choice.linuxGpuCapability == "cuda" then
            choice.label = setupText("setup_choice_drumsep_runtime_cuda_label", "Kit Split CUDA GPU runtime")
            choice.sub = setupText("setup_choice_drumsep_runtime_cuda_sub", "Install/repair optional Kit Split runtime (NVIDIA CUDA GPU)")
        else
            choice.label = setupChoiceLabel(choice.id)
            choice.sub = setupChoiceSubtitle(choice.id)
        end
    end
end

-- Global (not local) and pure/side-effect-free so the exact step labels,
-- colors, and which steps may ever render as active/completed are
-- independently, headlessly testable -- same rationale as
-- buildSetupMenuChoices above. Intel macOS has no Drum Kit runtime phase, so
-- its legend has four rows. Apple Silicon and Linux retain the five-step DKS
-- capable presentation.
function linuxStepLegendModel(intelMacUnsupported)
    intelMacUnsupported = intelMacUnsupported and true or false
    local labels = {
        "1. Runtime",
        "2. Python + venv",
        "3. STEMwerk runtime",
        "4. FFmpeg",
        "5. Kit Split runtime",
    }
    local colors = {
        { 255, 100, 100 },
        { 100, 200, 255 },
        { 150, 100, 255 },
        { 100, 255, 100 },
        { 255, 196, 80 },
    }
    local forceNeutral = { false, false, false, false, false }
    if intelMacUnsupported then
        labels[5] = nil
        colors[5] = nil
        forceNeutral[5] = nil
    end
    return labels, colors, forceNeutral
end

local function drawLinuxStepLegend(x, y, w, state, logLines, runtimeColor)
    local labels, colors, forceNeutral = linuxStepLegendModel(isIntelMacDksUnsupported())
    -- Step 1 ("Runtime") is the only step with a resolved pass/fail/not_proven
    -- state once a Check-only final result exists (deriveLinuxFinalPresentation).
    -- Unlike steps 2-5 (pure setup progress), it must never render the fixed
    -- palette's failure red for a not_proven runtime. runtimeColor (0-1 floats,
    -- e.g. from linuxValueColor(presentation.runtimeKind)) is only passed by the
    -- FINAL window; the in-progress view (linuxDrawStatus) omits it and keeps the
    -- pure progress palette, since ok/failed/not_proven isn't resolved yet there.
    if runtimeColor then
        colors[1] = { runtimeColor[1] * 255, runtimeColor[2] * 255, runtimeColor[3] * 255 }
    end
    local total = tonumber(trim(state.STEP_TOTAL or ""))
    if not total or total < 1 then
        total = defaultSetupStepTotal()
    end
    local currentStep = linuxCurrentStep(state)
    local done = trim(state.STATUS or "") == "ok"
    local gap = 14
    local colW = math.floor((w - gap * (total - 1)) / total)
    local trackH = math.max(10, linuxLineHeight(10))

    for i = 1, total do
        local colX = x + ((i - 1) * (colW + gap))
        local c = colors[i]
        local isCompleted = (not forceNeutral[i]) and (done or i < currentStep)
        local isActive = (not forceNeutral[i]) and (not done) and i == currentStep
        if isCompleted or isActive then
            gfx.set(c[1] / 255, c[2] / 255, c[3] / 255, 1)
            gfx.setfont(1, "Arial Bold", linuxFontSize(13))
        else
            gfx.set(0.42, 0.42, 0.42, 1)
            gfx.setfont(1, "Arial", linuxFontSize(13))
        end
        gfx.x = colX
        gfx.y = y
        gfx.drawstr(labels[i])

        local trackY = y + linuxLineHeight(20)
        gfx.set(0.20, 0.20, 0.22, 1)
        gfx.rect(colX, trackY, colW, trackH, 1)
        if isCompleted then
            gfx.set(c[1] / 255, c[2] / 255, c[3] / 255, 1)
            gfx.rect(colX, trackY, colW, trackH, 1)
            gfx.set(c[1] / 255, c[2] / 255, c[3] / 255, 1)
            gfx.rect(colX, trackY, colW, trackH, 0)
        elseif isActive then
            gfx.set(0.20, 0.20, 0.22, 1)
            gfx.rect(colX, trackY, colW, trackH, 1)
            gfx.set(c[1] / 255, c[2] / 255, c[3] / 255, 1)
            gfx.rect(colX, trackY, colW, trackH, 0)
        else
            gfx.set(0.34, 0.34, 0.36, 1)
            gfx.rect(colX, trackY, colW, trackH, 0)
        end
    end
end

function linuxDrawStatus(state, logLines, pidAlive, pid)
    local uiState = normalizeLinuxUiState(state, pidAlive)
    local lastLogLine = extractLastLogLine(logLines or {})
    local w, h = gfx.w, gfx.h
    gfx.set(0.03, 0.03, 0.04, 1)
    gfx.rect(0, 0, w, h, 1)
    gfx.set(0.97, 0.55, 0.05, 1)
    gfx.rect(0, 0, w, math.max(8, linuxLineHeight(8)), 1)

    local outerPad = 18
    local gap = 16
    local infoX = outerPad
    local infoY = 22
    local infoW = w - (outerPad * 2)
    local infoIntroLines = {
        "Setup is running. Keep this window open.",
        "Progress and logs update in real time.",
    }
    local infoRows = buildLinuxStatusRows(uiState, pidAlive, pid, lastLogLine)
    local leftRows, rightRows = splitLinuxInfoRows(infoRows, {
        "Phase", "Status", "Step", "Profile", "Backend", "Python", "FFmpeg"
    })
    local infoColGap = math.max(10, linuxLineHeight(10))
    local infoContentW = infoW - 28
    local infoColW = math.floor((infoContentW - infoColGap) / 2)
    local leftWrap = linuxInfoWrapCharsForColumn(infoColW)
    local rightWrap = linuxInfoWrapCharsForColumn(infoColW)
    local infoHeaderH = linuxLineHeight(24)
    local infoBodyLineH = linuxLineHeight(18)
    local infoRowGap = linuxLineHeight(3)
    local infoRowsLeftH = (measureLinuxInfoRows(leftRows, leftWrap) * infoBodyLineH) + (#leftRows * infoRowGap)
    local infoRowsRightH = (measureLinuxInfoRows(rightRows, rightWrap) * infoBodyLineH) + (#rightRows * infoRowGap)
    local infoRowsH = math.max(infoRowsLeftH, infoRowsRightH)
    local progressH = math.max(18, linuxLineHeight(18))
    local legendGap = linuxLineHeight(14)
    local contentBottomY = (infoY + 14) + linuxLineHeight(28) + linuxLineHeight(22) + (#infoIntroLines * infoBodyLineH) + linuxLineHeight(6) + infoRowsH
    local legendY = contentBottomY + legendGap
    local progressY = legendY + linuxLineHeight(36)
    local infoH = (progressY + progressH + 14) - infoY
    local logX = outerPad
    local logY = infoY + infoH + gap
    local logW = infoW
    local logH = math.max(160, h - logY - outerPad)

    drawLinuxPanel(infoX, infoY, infoW, infoH, { 0.08, 0.08, 0.09, 1 }, { 0.26, 0.26, 0.28, 1 })

    local y = infoY + 14
    drawStemwerkInline(infoX + 14, y, linuxFontSize(22), "", "werk Setup [" .. setupUiLabel() .. "]")
    y = y + linuxLineHeight(28)

    gfx.setfont(1, "Arial Bold", linuxFontSize(14))
    gfx.set(1, 1, 1, 1)
    gfx.x = infoX + 14
    gfx.y = y
    gfx.drawstr("Installing")
    y = y + linuxLineHeight(22)

    gfx.setfont(1, "Arial", linuxFontSize(13))
    gfx.set(0.82, 0.85, 0.90, 1)
    for _, line in ipairs(infoIntroLines) do
        gfx.x = infoX + 14
        gfx.y = y
        gfx.drawstr(line)
        y = y + infoBodyLineH
    end

    y = y + linuxLineHeight(6)
    local rowTopY = y
    drawLinuxInfoRows(infoX + 14, rowTopY, infoColW, leftRows, leftWrap, infoRowGap, false)
    drawLinuxInfoRows(infoX + 14 + infoColW + infoColGap, rowTopY, infoColW, rightRows, rightWrap, infoRowGap, false)

    drawLinuxStepLegend(infoX + 14, legendY, infoW - 28, uiState, logLines)

    local progressX = infoX + 14
    local progressW = infoW - 28
    local progressPct = linuxProgressPercent(uiState, logLines)
    local pr, pg, pb = linuxStageColor(linuxCurrentStep(uiState))
    gfx.set(0.18, 0.18, 0.19, 1)
    gfx.rect(progressX, progressY, progressW, progressH, 1)
    gfx.set(0.32, 0.32, 0.34, 1)
    gfx.rect(progressX, progressY, progressW, progressH, 0)
    gfx.set(pr, pg, pb, 1)
    gfx.rect(progressX, progressY, math.floor(progressW * (progressPct / 100)), progressH, 1)
    drawLinuxLogPanel(logX, logY, logW, logH, logLines, "Console wheel scrolls. Ctrl+wheel outside console zooms text. Use +/- or 0 for text size.")
end

-- Windows also reaches this shared final window (finalizeWindowsVerify ->
-- showDeferredFinalWindow), but Windows repair is owned by the external
-- installer, so in-REAPER Repair/Rebuild venv are offered on Linux/macOS only.
function linuxFinalOffersInReaperRepair()
    return OS ~= "Windows"
end

function linuxDrawFinal(finalLines, finalSuccess, state, logLines, pid)
    local w, h = gfx.w, gfx.h
    gfx.set(0.03, 0.03, 0.04, 1)
    gfx.rect(0, 0, w, h, 1)
    gfx.set(0.97, 0.55, 0.05, 1)
    gfx.rect(0, 0, w, math.max(8, linuxLineHeight(8)), 1)

    local outerPad = 18
    local gap = 16
    local infoX = outerPad
    local infoY = 22
    local infoW = w - (outerPad * 2)
    local btnGap = 12
    local actionH = linuxLineHeight(104)
    local minActionH = linuxLineHeight(84)
    local minLogH = math.max(96, linuxLineHeight(92))
    local capState = parseStateFile((LINUX_SETUP and LINUX_SETUP.capFile) or "")
    local checkVerdict = LINUX_SETUP and LINUX_SETUP.checkVerdict
    -- Single source of truth for how this window presents ok/failed/
    -- not_proven -- see deriveLinuxFinalPresentation. linuxDrawFinal (gfx-only,
    -- not headlessly testable) must only ever RENDER this mapping's fields,
    -- never recompute its own binary success/failure logic.
    local presentation = deriveLinuxFinalPresentation(finalSuccess, checkVerdict and checkVerdict.allBasicChecksOk, checkVerdict)
    local infoRows = buildLinuxFinalRows(state or {}, capState, LINUX_SETUP and LINUX_SETUP.runtime, LINUX_SETUP and LINUX_SETUP.logFile, finalSuccess, checkVerdict)
    local leftRows, rightRows = splitLinuxInfoRows(infoRows, {
        "Python", "FFmpeg", "Profile", "Backend"
    })
    local infoColGap = math.max(10, linuxLineHeight(10))
    local infoContentW = infoW - 28
    local infoColW = math.floor((infoContentW - infoColGap) / 2)
    local leftWrap = linuxInfoWrapCharsForColumn(infoColW)
    local rightWrap = linuxInfoWrapCharsForColumn(infoColW)
    local infoLineH = linuxLineHeight(18)
    local infoRowGap = linuxLineHeight(2)
    local infoRowsLeftH = (measureLinuxInfoRows(leftRows, leftWrap) * infoLineH) + (#leftRows * infoRowGap)
    local infoRowsRightH = (measureLinuxInfoRows(rightRows, rightWrap) * infoLineH) + (#rightRows * infoRowGap)
    local infoRowsH = math.max(infoRowsLeftH, infoRowsRightH)
    local progressH = math.max(18, linuxLineHeight(18))
    local legendGap = linuxLineHeight(14)
    local contentBottomY = (infoY + 14) + linuxLineHeight(28) + linuxLineHeight(26) + linuxLineHeight(30) + infoRowsH
    local legendY = contentBottomY + legendGap
    local progressY = legendY + linuxLineHeight(36)
    local infoHCalculated = (progressY + progressH + 14) - infoY
    local maxInfoH = h - outerPad - actionH - gap - infoY - gap - minLogH
    if maxInfoH < 140 then
        actionH = minActionH
        maxInfoH = h - outerPad - actionH - gap - infoY - gap - minLogH
    end
    local infoH = math.min(infoHCalculated, math.max(140, maxInfoH))
    local footerY = h - outerPad - actionH
    local logX = outerPad
    local logY = infoY + infoH + gap
    local logW = infoW
    local logH = math.max(40, footerY - gap - logY)

    drawLinuxPanel(infoX, infoY, infoW, infoH, { 0.08, 0.08, 0.09, 1 }, { 0.26, 0.26, 0.28, 1 })
    drawLinuxPanel(outerPad, footerY, infoW, actionH, { 0.08, 0.08, 0.09, 1 }, { 0.26, 0.26, 0.28, 1 })

    local y = infoY + 14
    drawStemwerkInline(infoX + 14, y, linuxFontSize(22), "", "werk Setup [" .. setupUiLabel() .. "]")
    y = y + linuxLineHeight(28)
    gfx.setfont(1, "Arial", linuxFontSize(16))
    gfx.set(0.92, 0.92, 0.94, 1)
    gfx.x = infoX + 14
    gfx.y = y
    gfx.drawstr(setupUiLabel() .. " live setup UI active")
    y = y + linuxLineHeight(26)
    gfx.setfont(1, "Arial Bold", linuxFontSize(20))
    if presentation.overallState == "ok" then
        gfx.set(0.20, 0.92, 0.28, 1)
    elseif presentation.overallState == "not_proven" then
        -- Existing semantic "note"/warning color (see linuxValueColor's
        -- "note" kind) -- not a genuine failure claim, but not success either.
        gfx.set(0.96, 0.76, 0.45, 1)
    else
        gfx.set(1.0, 0.42, 0.12, 1)
    end
    gfx.x = infoX + 14
    gfx.y = y
    gfx.drawstr(presentation.headline)
    y = y + linuxLineHeight(30)
    local rowTopY = y
    drawLinuxInfoRows(infoX + 14, rowTopY, infoColW, leftRows, leftWrap, infoRowGap, finalSuccess)
    drawLinuxInfoRows(infoX + 14 + infoColW + infoColGap, rowTopY, infoColW, rightRows, rightWrap, infoRowGap, finalSuccess)

    local finalState = {}
    for k, v in pairs(state or {}) do
        finalState[k] = v
    end
    if finalSuccess then
        finalState.STATUS = "ok"
        finalState.STEP_INDEX = trim(finalState.STEP_TOTAL or "") ~= "" and tostring(finalState.STEP_TOTAL) or tostring(defaultSetupStepTotal())
    end

    -- Runtime step segment must reflect the same runtimeKind used for the
    -- Backend/Reason rows above (linuxValueColor's status_ok/note/status_fail),
    -- not the step legend's fixed progress palette -- see drawLinuxStepLegend.
    drawLinuxStepLegend(infoX + 14, legendY, infoW - 28, finalState, logLines or {}, linuxValueColor(presentation.runtimeKind))

    local progressX = infoX + 14
    local progressW = infoW - 28
    local progressPct = finalSuccess and 100 or select(1, linuxProgressPercent(finalState, logLines or {}))
    local pr, pg, pb = linuxStageColor(linuxCurrentStep(finalState))
    gfx.set(0.18, 0.18, 0.19, 1)
    gfx.rect(progressX, progressY, progressW, progressH, 1)
    gfx.set(0.32, 0.32, 0.34, 1)
    gfx.rect(progressX, progressY, progressW, progressH, 0)
    gfx.set(pr, pg, pb, 1)
    gfx.rect(progressX, progressY, math.floor(progressW * (progressPct / 100)), progressH, 1)

    drawLinuxLogPanel(logX, logY, logW, logH, logLines or {}, "")

    -- Repair/Rebuild venv/Set FFmpeg Path are a genuine-failure-only
    -- recommendation: a not_proven result (nothing found broken, verification
    -- just incomplete) must not imply anything needs fixing (see "no Repair
    -- implication" requirement).
    local actionButtons = {}
    if presentation.state == "failed" then
        if linuxFinalOffersInReaperRepair() then
            actionButtons[#actionButtons + 1] = { label = "Repair", action = "repair", style = "primary" }
            actionButtons[#actionButtons + 1] = { label = "Rebuild venv", action = "rebuild_venv" }
        end
        actionButtons[#actionButtons + 1] = { label = "Set FFmpeg Path...", action = "set_ffmpeg_path" }
    else
        -- On Apple Silicon only Stem Split is there now; the other components are one click away.
        local more = OS == "macOS" and (MAC_ARCH == "arm64" or MAC_ARCH == "aarch64")
        if more then
            actionButtons[#actionButtons + 1] = { label = T("notice_show_components"), action = "components", style = "primary" }
        end
        actionButtons[#actionButtons + 1] = { label = "Open STEMwerk", action = "open_stemwerk", style = not more and "primary" or nil }
    end
    actionButtons[#actionButtons + 1] = { label = "Open Log", action = "open_log" }
    actionButtons[#actionButtons + 1] = { label = "Open Capabilities", action = "open_cap" }
    actionButtons[#actionButtons + 1] = { label = "Save Support Bundle", action = "save_support_bundle" }
    actionButtons[#actionButtons + 1] = { label = "Open Action List", action = "open_action_list" }
    if OS ~= "macOS" then  -- two rows there, so that the last one stays clear of the help text
        actionButtons[#actionButtons + 1] = { label = "Open REAPER Help", action = "open_help" }
    end
    actionButtons[#actionButtons + 1] = { label = "Copy Summary", action = "copy_summary" }
    actionButtons[#actionButtons + 1] = { label = "Copy Log Path", action = "copy_log" }
    if OS ~= "macOS" then
        actionButtons[#actionButtons + 1] = { label = "Copy Capabilities", action = "copy_cap" }
    end
    local buttonAreaW = infoW - 28
    local buttonStartX = outerPad + 14
    local preferredCols = 4
    if buttonAreaW < 980 then preferredCols = 3 end
    if buttonAreaW < 760 then preferredCols = 2 end
    local footerTextH = linuxLineHeight(18)
    local footerTextY = footerY + actionH - footerTextH - 8
    local buttonsTop = footerY + 10
    local buttonsBottom = footerTextY - 6
    local rowGap = 8
    local minBtnH = math.max(18, linuxLineHeight(18))

    local function computeFooterGrid(cols)
        local rows = math.ceil(#actionButtons / cols)
        local btnW = math.floor((buttonAreaW - (btnGap * (cols - 1))) / cols)
        local availH = math.max(0, buttonsBottom - buttonsTop)
        local btnH = math.floor((availH - (rowGap * (rows - 1))) / rows)
        return cols, rows, btnW, btnH
    end

    local cols, rows, btnW, btnH = computeFooterGrid(preferredCols)
    while btnH < minBtnH and cols < 4 do
        cols = cols + 1
        cols, rows, btnW, btnH = computeFooterGrid(cols)
    end
    btnH = math.max(16, btnH)

    if LINUX_SETUP then
        LINUX_SETUP.buttons = {}
        for i, b in ipairs(actionButtons) do
            local row = math.floor((i - 1) / cols)
            local col = (i - 1) % cols
            local bx = buttonStartX + (col * (btnW + btnGap))
            local by = buttonsTop + (row * (btnH + rowGap))
            LINUX_SETUP.buttons[#LINUX_SETUP.buttons + 1] = {
                label = b.label,
                x = bx,
                y = by,
                w = btnW,
                h = btnH,
                action = b.action,
                style = b.style,
            }
        end
        gfx.setfont(1, "Arial", linuxFontSize(13))
        for _, b in ipairs(LINUX_SETUP.buttons) do
            drawButton(b.label, b.x, b.y, b.w, b.h, b.style)
        end
    end

    gfx.setfont(1, "Arial", linuxFontSize(12))
    gfx.set(0.70, 0.70, 0.72, 1)
    local helpText = "Console wheel: scroll. Ctrl+wheel or +/-/0: text zoom."
    gfx.x = outerPad + 14
    gfx.y = footerTextY
    gfx.drawstr(helpText)

    local footerText = string.format("Esc/close to continue.  Text %.0f%%", ((LINUX_SETUP and LINUX_SETUP.fontScale) or 1.0) * 100)
    local footerW = gfx.measurestr(footerText)
    gfx.x = outerPad + infoW - 14 - footerW
    gfx.y = footerTextY
    gfx.drawstr(footerText)
end

-- bootstrap.log is append-only and never truncated/rewritten (see
-- STEMwerk_Bootstrap_Linux.sh) -- for an ordinary Check (verifyExistingSetup)
-- no bootstrap process runs at all, so the tail read by linuxSetupTick below
-- can still be entirely leftover content from a genuinely old repair/rebuild
-- run (e.g. "Mode: repair", "Successfully installed pip-...") with nothing
-- distinguishing it from live current-invocation output. isCheckOnly is true
-- only for the Check-only final window (LINUX_SETUP.checkVerdict is only
-- ever set by verifyExistingSetup's showDeferredFinalWindow call), where
-- every line in the tail is therefore historical by construction. This never
-- deletes/truncates/rewrites the log file itself -- only the in-memory lines
-- handed to the console renderer gain a leading provenance marker. Declared
-- as a plain global function for the same headless-testability reason as
-- buildCheckOnlyVerdict/buildLinuxFinalRows/buildCheckOnlyFinalMessage above.
function labelHistoricalCheckOnlyLogLines(logLines, isCheckOnly)
    if not isCheckOnly or not logLines or #logLines == 0 then
        return logLines or {}
    end
    local out = { historicalCheckOnlyLogMarkerText() }
    for _, line in ipairs(logLines) do
        out[#out + 1] = line
    end
    return out
end

-- Finding 6 (2.3.1.1 adversarial review): pure decision, headlessly testable
-- for the same reason as linuxLogPanelDefaultScrollToTop /
-- resolveLinuxDrumsepGpuCapability above -- should the new 2.3.1.1
-- completion-follow/autoscroll behavior (the running-phase pull-to-bottom
-- and the deferred completion scroll reset, both inside linuxSetupTick
-- below) actually apply on this OS? linuxSetupTick/LINUX_SETUP is shared
-- code with no OS gate on startLinuxSetup itself -- it is used for both
-- Linux and macOS Setup windows, and on Windows only as the Check-only
-- final window (finalizeWindowsVerify -> showDeferredFinalWindow; see
-- linuxFinalOffersInReaperRepair). This behavior has no
-- macOS counterpart before 2.3.1.1, so it must stay Linux-only; macOS keeps
-- its exact pre-2.3.1.1 scroll contract. Both actual gate sites below call
-- this exact function (not a reimplementation of the same condition).
function linuxConsoleAutoscrollAppliesOnThisOS()
    return OS == "Linux"
end

-- Finding 4 (2.3.1.1 second adversarial review): pure decision, headlessly
-- testable for the same reason as linuxConsoleAutoscrollAppliesOnThisOS
-- above -- should the historical-provenance marker/banner (Finding 3) and
-- the in-memory "Current Check result" section (Finding 5) apply on this
-- OS? True only for Linux; macOS shares linuxSetupTick/LINUX_SETUP but
-- never had either of those before 2.3.1.1 and must not gain them now.
-- Windows never reaches this shared code at all (its own separate
-- WINDOWS_SETUP/windowsSetupTick).
function linuxHistoricalBannerAppliesOnThisOS()
    return OS == "Linux"
end

-- Finding 5 (2.3.1.1 second adversarial review): verifyExistingSetup never
-- writes a Check's own output to bootstrap.log (an ordinary Check never runs
-- a bootstrap process at all), so a console that opens at the bottom (see
-- Finding 3) would otherwise only ever show whatever the last HISTORICAL
-- repair/bootstrap run happened to leave there. This builds a compact,
-- in-memory-only section presenting the ACTUAL result of the Check that
-- just ran, using ONLY that Check's own already-computed, already-tested
-- evidence (overallState from deriveLinuxFinalPresentation, backend from
-- buildCheckOnlyVerdict) -- never any persisted/historical status. Never
-- written to bootstrap.log or any other file, and never changes product
-- state; it exists purely as extra in-memory lines appended to what
-- linuxSetupTick hands the console renderer. Optional fields (Reason/
-- Profile/Backend) are omitted entirely when empty, never filled in as a
-- misleading "OK". Pure and global for the same headless-testability
-- reason as the other decision functions above.
function buildCurrentLinuxCheckResultLines(overallState, verdict, profile)
    verdict = verdict or {}
    local lines = { setupText("current_check_result_title", "--- Current Check result ---") }

    local statusLabel
    if overallState == "ok" then
        statusLabel = setupText("current_check_status_ok", "OK")
    elseif overallState == "not_proven" then
        statusLabel = setupText("current_check_status_not_proven", "NOT PROVEN")
    else
        statusLabel = setupText("current_check_status_failed", "FAILED")
    end
    lines[#lines + 1] = setupText("current_check_status_label", "Status: ") .. statusLabel

    local profileText = trim(profile or "")
    if profileText ~= "" then
        lines[#lines + 1] = setupText("current_check_profile_label", "Profile: ") .. profileText
    end

    local backendText = trim(verdict.backend or "")
    if backendText ~= "" then
        lines[#lines + 1] = setupText("current_check_backend_label", "Backend: ") .. backendText
    end

    if overallState ~= "ok" then
        local reasonText = trim(verdict.backendReason or "")
        if reasonText == "" and verdict.adjustedErrors and #verdict.adjustedErrors > 0 then
            reasonText = tostring(verdict.adjustedErrors[1])
        end
        if reasonText ~= "" then
            lines[#lines + 1] = setupText("current_check_reason_label", "Reason: ") .. reasonText
        end
    end

    return lines
end

function linuxSetupTick()
    if not LINUX_SETUP then return end
    if not gfx then return end

    -- Console autoscroll (2.3.1.1): the completion transition below can
    -- restore/resize the window on the very same tick it flips `finalized`
    -- (see restoreLinuxWindowGeometry), so the log panel's layout metrics
    -- (visibleLogLines etc.) aren't trustworthy yet on that exact tick.
    -- Consuming the pending reset here, at the very top of the *next* tick,
    -- guarantees the jump-to-bottom is computed after that layout has
    -- actually settled, per a full deferred UI frame.
    --
    -- Finding 6 (2.3.1.1 adversarial review): linuxSetupTick/LINUX_SETUP is
    -- shared code, used for both Linux and macOS Setup windows (there is no
    -- OS gate on startLinuxSetup itself). This completion-follow transition
    -- is new 2.3.1.1 behavior with no macOS counterpart before this release,
    -- so it is gated to Linux only here -- macOS keeps its exact pre-2.3.1.1
    -- scroll contract (no auto-snap on completion). The flag itself is still
    -- armed unconditionally at both finalize sites below (harmless on
    -- macOS, where it is simply never consumed) rather than also gating
    -- those sites, to keep this fix to the one place that actually produces
    -- an OS-visible effect.
    if linuxConsoleAutoscrollAppliesOnThisOS() and LINUX_SETUP.pendingFinalScrollReset then
        LINUX_SETUP.logScroll = 0
        LINUX_SETUP.followTail = true
        LINUX_SETUP.pendingFinalScrollReset = false
    end

    if LINUX_SETUP.launchPending and LINUX_SETUP.launchCmd then
        -- One bounded dispatch on both POSIX platforms: the command is a
        -- constant /bin/sh wrapper with positional arguments, so the native API
        -- needs no shell and an ambiguous result is never retried.
        setupPosixCapture(LINUX_SETUP.launchCmd, 20000)
        LINUX_SETUP.launchPending = false
    end

    enforceSetupWindowMinimum(LINUX_SETUP)

    local state = parseStateFile(LINUX_SETUP.stateFile)
    -- Finding 4 (2.3.1.1 second adversarial review): the historical-
    -- provenance marker/banner (and, by construction, splitHistoricalLogBanner's
    -- peeling of it in drawLinuxLogPanel) is Linux-only new-in-2.3.1.1 UI --
    -- linuxSetupTick/LINUX_SETUP is shared with macOS (see
    -- linuxConsoleAutoscrollAppliesOnThisOS above for the same reasoning
    -- applied to the completion-follow feature), and macOS never had this
    -- marker before this release. Passing isCheckOnly=false unconditionally
    -- on non-Linux OSes means labelHistoricalCheckOnlyLogLines's own,
    -- already-tested contract leaves the lines completely untouched there,
    -- restoring macOS to its exact pre-2.3.1.1 Check-only console content.
    local isLinuxCheckOnly = linuxHistoricalBannerAppliesOnThisOS() and LINUX_SETUP.checkVerdict ~= nil
    local logLines = labelHistoricalCheckOnlyLogLines(readTail(LINUX_SETUP.logFile, 400), isLinuxCheckOnly)
    if isLinuxCheckOnly then
        -- Finding 5: append the actual current Check's own result as a
        -- compact in-memory section after the historical content -- never
        -- written to bootstrap.log, never changes product state. Linux-only
        -- for the same reason as the historical marker above.
        local presentation = deriveLinuxFinalPresentation(LINUX_SETUP.finalSuccess, LINUX_SETUP.checkVerdict.allBasicChecksOk, LINUX_SETUP.checkVerdict)
        local currentCheckLines = buildCurrentLinuxCheckResultLines(
            presentation.overallState, LINUX_SETUP.checkVerdict, profileForBackend(LINUX_SETUP.checkVerdict.backend))
        for _, line in ipairs(currentCheckLines) do
            logLines[#logLines + 1] = line
        end
    end
    local pidAlive, pid = linuxPidAlive(LINUX_SETUP.pidFile)
    if pidAlive then
        LINUX_SETUP.pidSeen = true
    end

    local spinner = { "|", "/", "-", "\\" }
    local idx = (LINUX_SETUP.spinnerIndex or 1)
    LINUX_SETUP.spinner = spinner[idx]
    LINUX_SETUP.spinnerIndex = (idx % #spinner) + 1
    local wheel = gfx.mouse_wheel or 0
    local lastWheel = LINUX_SETUP.lastMouseWheel or 0
    if wheel ~= lastWheel then
        local wheelStep = (wheel > lastWheel) and 3 or -3
        if LINUX_SETUP.logRect and isMouseIn(LINUX_SETUP.logRect.x, LINUX_SETUP.logRect.y, LINUX_SETUP.logRect.w, LINUX_SETUP.logRect.h) then
            -- adjustLinuxLogScroll -> setLinuxLogScrollManual already updates
            -- followTail: manual scroll always wins, and only keeps
            -- auto-following the tail if this action left the view at (or
            -- very near) the bottom.
            adjustLinuxLogScroll(wheelStep, LINUX_SETUP.totalLogLines or 0, LINUX_SETUP.visibleLogLines or 1)
        else
            local ctrlHeld = ((gfx.mouse_cap or 0) & 4) == 4
            if ctrlHeld then
                if wheel > lastWheel then
                    adjustLinuxSetupFontScale(LINUX_SETUP_FONT_SCALE_STEP)
                else
                    adjustLinuxSetupFontScale(-LINUX_SETUP_FONT_SCALE_STEP)
                end
            end
        end
        LINUX_SETUP.lastMouseWheel = wheel
    end

    if not LINUX_SETUP.finalized then
        local status = state.STATUS or ""
        if not pidAlive and status ~= "" and status ~= "running" then
            local result = safePerformPostBootstrap(LINUX_SETUP.runtime, LINUX_SETUP.stateFile, LINUX_SETUP.logFile, status == "ok", state, LINUX_SETUP.separatorScript)
            LINUX_SETUP.finalized = true
            LINUX_SETUP.pendingFinalScrollReset = true
            LINUX_SETUP.finalMessage = result.finalMessage
            LINUX_SETUP.finalSuccess = result.success
            LINUX_SETUP.summaryText = table.concat(result.finalMessage or {}, "\n")
        elseif not pidAlive and (status == "" or status == "running") then
            local elapsed = os.time() - (LINUX_SETUP.startedAt or os.time())
            if LINUX_SETUP.pidSeen or elapsed >= 5 then
                local result = safePerformPostBootstrap(LINUX_SETUP.runtime, LINUX_SETUP.stateFile, LINUX_SETUP.logFile, status == "ok", state, LINUX_SETUP.separatorScript)
                LINUX_SETUP.finalized = true
                LINUX_SETUP.pendingFinalScrollReset = true
                LINUX_SETUP.finalMessage = result.finalMessage
                LINUX_SETUP.finalSuccess = result.success
                LINUX_SETUP.summaryText = table.concat(result.finalMessage or {}, "\n")
            end
        end
    end

    if LINUX_SETUP.finalized then
        restoreLinuxWindowGeometry()
        linuxDrawFinal(LINUX_SETUP.finalMessage, LINUX_SETUP.finalSuccess, state, logLines, pid)
        -- Repair never downloads optional models; it only re-verifies them (P3b)
        -- and points a damaged one at Setup > Optional models. Once per run.
        if LINUX_SETUP.finalSuccess and LINUX_SETUP.mode == "repair"
            and not LINUX_SETUP.optionalModelsReverified and OptionalModels
            and not fileExists(RAW_SCRIPT_DIR .. "stemwerk_components.json") then
            LINUX_SETUP.optionalModelsReverified = true
            pcall(OptionalModels.reverifyAfterRepair, LINUX_SETUP.runtime)
        end
        if LINUX_SETUP.finalSuccess
            and not LINUX_SETUP.postActionRefreshQueued
            and (LINUX_SETUP.mode == "repair" or LINUX_SETUP.mode == "rebuild-venv") then
            LINUX_SETUP.postActionRefreshQueued = true
            local runtime = LINUX_SETUP.runtime
            local separatorScript = LINUX_SETUP.separatorScript
            local refreshStateFile = runtime.runtimeState .. PATH_SEP .. "bootstrap.env"
            local refreshCapFile = runtime.runtimeState .. PATH_SEP .. "capabilities.env"
            local attempts = 0
            local function reopenWithFreshState()
                attempts = attempts + 1
                local freshState = parseStateFile(refreshStateFile)
                local freshCaps = parseStateFile(refreshCapFile)
                local stateReady = fileExists(refreshStateFile) and next(freshState) ~= nil
                local ffmpegReady = trim(freshState.FFMPEG_PATH or freshCaps.FFMPEG_PATH or resolveLinuxFfmpegPath(freshState)) ~= ""
                if (stateReady and ffmpegReady) or attempts >= 12 then
                    if gfx then gfx.quit() end
                    LINUX_SETUP = nil
                    verifyExistingSetup(runtime, separatorScript)
                    return
                end
                reaper.defer(reopenWithFreshState)
            end
            reaper.defer(reopenWithFreshState)
            return
        end
    else
        -- While running, only auto-follow new log output if the user was
        -- already at (or hasn't scrolled away from) the bottom; a deliberate
        -- scroll-up during a running operation must not be overridden here.
        -- Finding 6: Linux-only, same reasoning as the completion transition
        -- above -- this active pull-to-bottom is new 2.3.1.1 behavior with
        -- no macOS counterpart before this release.
        if linuxConsoleAutoscrollAppliesOnThisOS() and LINUX_SETUP.followTail then
            LINUX_SETUP.logScroll = 0
        end
        linuxDrawStatus(state, logLines, pidAlive, pid)
    end

    gfx.update()
    local prevCap = (LINUX_SETUP and LINUX_SETUP.lastMouseCap) or 0
    local curCap = gfx.mouse_cap or 0
    local mouseDownNow = (curCap & 1) == 1
    local wasMouseDown = (prevCap & 1) == 1
    local mouseClicked = mouseDownNow and not wasMouseDown
    if LINUX_SETUP then
        LINUX_SETUP.lastMouseCap = curCap
    end

    local function updateLinuxLogScrollbar()
        if not (LINUX_SETUP and LINUX_SETUP.scrollbarRect) then return false end
        local mx, my = tonumber(gfx.mouse_x), tonumber(gfx.mouse_y)
        if not (mx and my) then
            LINUX_SETUP.logScrollDrag = nil
            return false
        end
        local rect = LINUX_SETUP.scrollbarRect
        local total = LINUX_SETUP.totalLogLines or 0
        local visible = LINUX_SETUP.visibleLogLines or 1
        local maxScroll = math.max(0, total - visible)
        if maxScroll <= 0 then
            LINUX_SETUP.logScrollDrag = nil
            return false
        end
        local thumbH = math.max(20, math.floor((visible / math.max(1, total)) * rect.h))
        local travel = math.max(1, rect.h - thumbH)
        local curScroll = clamp(LINUX_SETUP.logScroll or 0, 0, maxScroll)
        local thumbY = rect.y + math.floor((1 - (curScroll / math.max(1, maxScroll))) * travel)
        local overTrack = isMouseIn(rect.x - 4, rect.y, rect.w + 8, rect.h)
        local handled = false
        if mouseClicked and overTrack then
            handled = true
            if my >= thumbY and my <= thumbY + thumbH then
                LINUX_SETUP.logScrollDrag = { dragging = true, offset = my - thumbY }
            else
                local step = math.max(1, visible - 1)
                local dir = (my < (thumbY + thumbH / 2)) and 1 or -1
                setLinuxLogScrollManual(curScroll + dir * step, total, visible)
            end
        end
        if LINUX_SETUP.logScrollDrag and LINUX_SETUP.logScrollDrag.dragging then
            if mouseDownNow then
                handled = true
                local rel = my - rect.y - (LINUX_SETUP.logScrollDrag.offset or 0)
                local pos = clamp(rel, 0, travel)
                local ratio = pos / travel
                setLinuxLogScrollManual(math.floor((1 - ratio) * maxScroll + 0.5), total, visible)
            else
                LINUX_SETUP.logScrollDrag = nil
            end
        end
        return handled
    end

    local scrollbarHandled = updateLinuxLogScrollbar()

    if LINUX_SETUP and LINUX_SETUP.finalized and LINUX_SETUP.buttons and not scrollbarHandled then
        if mouseClicked then
            for _, b in ipairs(LINUX_SETUP.buttons) do
                if isMouseIn(b.x, b.y, b.w, b.h) then
                    if b.action == "copy_summary" then
                        copyToClipboard(LINUX_SETUP.summaryText or "")
                    elseif b.action == "copy_log" then
                        copyToClipboard(LINUX_SETUP.logFile or "")
                    elseif b.action == "copy_cap" then
                        copyToClipboard(LINUX_SETUP.capFile or "")
                    elseif b.action == "open_log" then
                        openPath(LINUX_SETUP.logFile)
                    elseif b.action == "open_cap" then
                        openCapabilitiesPath(LINUX_SETUP.capFile)
                    elseif b.action == "open_action_list" then
                        openActionList()
                    elseif b.action == "open_help" then
                        openPath(LINUX_SETUP.helpFile)
                    elseif b.action == "save_support_bundle" then
                        gfx.quit()
                        LINUX_SETUP = nil
                        reaper.defer(function()
                            runSupportBundleAction()
                        end)
                        return
                    elseif b.action == "set_ffmpeg_path" then
                        gfx.quit()
                        LINUX_SETUP = nil
                        reaper.defer(function()
                            runSetFfmpegPathAction()
                        end)
                        return
                    elseif (b.action == "repair" or b.action == "rebuild_venv") and OS == "Windows" then
                        -- Windows reaches this shared window via finalizeWindowsVerify; repair
                        -- belongs to the external installer, so use its fail-closed guard and
                        -- never fall through to startLinuxSetup (which clears state files).
                        startWindowsSetup(LINUX_SETUP.runtime, LINUX_SETUP.separatorScript, "repair", true)
                    elseif b.action == "repair" then
                        local runtime = LINUX_SETUP.runtime
                        local separatorScript = LINUX_SETUP.separatorScript or (SCRIPT_DIR .. "audio_separator_process.py")
                        gfx.quit()
                        LINUX_SETUP = nil
                        startLinuxSetup(runtime, separatorScript, "repair")
                        return
                    elseif b.action == "rebuild_venv" then
                        local runtime = LINUX_SETUP.runtime
                        local separatorScript = LINUX_SETUP.separatorScript or (SCRIPT_DIR .. "audio_separator_process.py")
                        gfx.quit()
                        LINUX_SETUP = nil
                        startLinuxSetup(runtime, separatorScript, "rebuild-venv")
                        return
                    elseif b.action == "components" then
                        local runtime = LINUX_SETUP.runtime
                        local separatorScript = LINUX_SETUP.separatorScript or (SCRIPT_DIR .. "audio_separator_process.py")
                        gfx.quit()
                        LINUX_SETUP = nil
                        reaper.defer(function() startModularComponentSetup(runtime, separatorScript) end)
                        return
                    elseif b.action == "open_stemwerk" then
                        gfx.quit()
                        LINUX_SETUP = nil
                        reaper.defer(function()
                            launchMainStemwerkScript()
                        end)
                        return
                    end
                    break
                end
            end
        end
    end
    local key = gfx.getchar()
    if key == 43 or key == 61 then
        adjustLinuxSetupFontScale(LINUX_SETUP_FONT_SCALE_STEP)
    elseif key == 45 or key == 95 then
        adjustLinuxSetupFontScale(-LINUX_SETUP_FONT_SCALE_STEP)
    elseif key == 48 then
        resetLinuxSetupFontScale()
    elseif key == 30064 then
        -- Up: one line further back in the buffer
        adjustLinuxLogScroll(1, LINUX_SETUP and LINUX_SETUP.totalLogLines or 0, LINUX_SETUP and LINUX_SETUP.visibleLogLines or 1)
        leaveLinuxLiveFollowAfterKey(LINUX_SETUP and LINUX_SETUP.totalLogLines or 0, LINUX_SETUP and LINUX_SETUP.visibleLogLines or 1)
    elseif key == 1685026670 then
        -- Down: one line back toward the bottom
        adjustLinuxLogScroll(-1, LINUX_SETUP and LINUX_SETUP.totalLogLines or 0, LINUX_SETUP and LINUX_SETUP.visibleLogLines or 1)
        leaveLinuxLiveFollowAfterKey(LINUX_SETUP and LINUX_SETUP.totalLogLines or 0, LINUX_SETUP and LINUX_SETUP.visibleLogLines or 1)
    elseif key == 1885828464 then
        -- Page Up: a full page (visibleLogLines) further back in the buffer.
        adjustLinuxLogScroll(LINUX_SETUP and (LINUX_SETUP.visibleLogLines or 5) or 5, LINUX_SETUP and LINUX_SETUP.totalLogLines or 0, LINUX_SETUP and LINUX_SETUP.visibleLogLines or 1)
        leaveLinuxLiveFollowAfterKey(LINUX_SETUP and LINUX_SETUP.totalLogLines or 0, LINUX_SETUP and LINUX_SETUP.visibleLogLines or 1)
    elseif key == 1885824110 then
        -- Page Down: a full page back toward the bottom.
        adjustLinuxLogScroll(-(LINUX_SETUP and (LINUX_SETUP.visibleLogLines or 5) or 5), LINUX_SETUP and LINUX_SETUP.totalLogLines or 0, LINUX_SETUP and LINUX_SETUP.visibleLogLines or 1)
        leaveLinuxLiveFollowAfterKey(LINUX_SETUP and LINUX_SETUP.totalLogLines or 0, LINUX_SETUP and LINUX_SETUP.visibleLogLines or 1)
    elseif key == 1752132965 then
        -- Home: jump to the oldest (top) end of the buffer.
        if LINUX_SETUP then
            setLinuxLogScrollManual(math.huge, LINUX_SETUP.totalLogLines or 0, LINUX_SETUP.visibleLogLines or 1)
        end
    elseif key == 6647396 then
        -- End: explicitly return to the bottom and resume live-follow.
        if LINUX_SETUP then
            setLinuxLogScrollManual(0, LINUX_SETUP.totalLogLines or 0, LINUX_SETUP.visibleLogLines or 1)
        end
    end
    if key == -1 or (LINUX_SETUP.finalized and key == 27) then
        gfx.quit()
        LINUX_SETUP = nil
        return
    end
    reaper.defer(linuxSetupTick)
end

do

local function appendSetupLog(runtime, line, replace)
    if not runtime or not runtime.runtimeLogs then return end
    if not ensureDir(runtime.runtimeLogs) then return false end
    local logFile = runtime.runtimeLogs .. PATH_SEP .. "bootstrap.log"
    local mode = replace and "w" or "a"
    local f = io.open(logFile, mode)
    if not f then return end
    f:write(tostring(line or "") .. "\n")
    f:close()
end

local function removeDirRecursive(path)
    if type(path) ~= "string" or path == "" or OS == "Windows" then
        return false, "unsupported_or_empty_path", -1, ""
    end
    path = path:gsub("/+$", "")
    if not setupDeleteExecArg(path) or path:sub(1, 1) ~= "/" or path == "/"
        or (path .. "/"):find("/%.%.?/") then
        return false, "invalid_path", -1, ""
    end
    local rc, out = setupPosixFilesystemCapture(
        'if [ -L "$1" ] || [ ! -d "$1" ]; then exit 2; fi; '
        .. 'rm -rf -- "$1" && [ ! -e "$1" ] && [ ! -L "$1" ] && printf removed', path, 120000)
    if rc == 0 and out == "removed" and not pathExists(path) then
        return true, nil, rc, out
    end
    return false, "rm_failed_or_unverified", rc, out
end

local function normalizePathForSafety(path)
    local p = (OS ~= "Windows" and type(path) == "string" and path:sub(1, 1) == "/") and path or resolvePath(path or "")
    if p == "" then return "" end
    if OS == "Windows" then p = p:gsub("\\", "/") end
    local prefix = ""
    local rest = p
    if rest:match("^//%?/UNC/") then
        prefix = "//?/UNC/"
        rest = rest:sub(#prefix + 1)
    elseif rest:match("^//%?/") then
        prefix = "//?/"
        rest = rest:sub(#prefix + 1)
    elseif rest:match("^//") then
        prefix = "//"
        rest = rest:sub(3)
    end
    rest = rest:gsub("/+", "/")
    p = prefix .. rest
    p = p:gsub("/+$", "")
    return p
end

function stemwerkSetupCanonicalOutputToPath(out)
    local text = tostring(out or "")
    if text == "" then return nil, "canonical_empty" end
    -- pwd emits one line. Strip only its terminator, never literal path whitespace.
    local line = text:gsub("\r?\n$", "")
    if line == "" then return nil, "canonical_empty" end
    if line:find("[\r\n]") then return nil, "canonical_multiline_output" end
    -- A physical POSIX pwd result is absolute and contains no dot segments.
    -- Never reinterpret malformed output relative to the script installation.
    if OS ~= "Windows" and (line:sub(1, 1) ~= "/" or (line .. "/"):find("/%.%.?/")) then
        return nil, "canonical_not_absolute_or_physical"
    end
    local canon = normalizePathForSafety(line)
    if canon == "" then
        return nil, "canonical_empty"
    end
    if not isAbsolutePath(canon) then
        return nil, "canonical_not_absolute"
    end
    local lower = line:lower()
    if lower:find("terminate called", 1, true)
        or lower:find("traceback", 1, true)
        or lower:find("error", 1, true) then
        local existingDirectory = OS ~= "Windows" and type(setupDirectoryExists) == "function"
            and setupDirectoryExists(canon)
        if not existingDirectory then
            return nil, "canonical_error_output"
        end
    end
    return canon, nil
end

local function canonicalizeDir(path)
    if type(path) ~= "string" or path:find("%z") then return nil, "invalid_path" end
    local raw = (OS ~= "Windows" and path:sub(1, 1) == "/") and normalizePlatformPath(path, false) or resolvePath(path or "")
    if raw == "" then return nil, "empty_path" end
    if not pathExists(raw) then return nil, "path_missing" end
    if OS == "Windows" then
        local canon = normalizePathForSafety(raw)
        if canon == "" then return nil, "canonical_empty" end
        if not isAbsolutePath(canon) then
            return nil, "canonical_not_absolute"
        end
        return canon, nil
    end
    if raw:find("%z") or raw:find("[\r\n]") then
        return nil, "canonical_invalid_path"
    end
    local rc, out = setupPosixFilesystemCapture(
        'case "$1" in /*) ;; *) set -- "./$1";; esac; cd -P -- "$1" 2>/dev/null && pwd -P', raw, 4000)
    if rc ~= 0 then return nil, "canonical_resolution_failed" end
    return stemwerkSetupCanonicalOutputToPath(out)
end

local function canonicalizeParentAndJoin(path)
    local raw = resolvePath(path or "")
    if raw == "" then return nil, "empty_path" end
    local norm = normalizePathForSafety(raw)
    local parent = norm:match("^(.*)/[^/]+$") or ""
    local leaf = norm:match("([^/]+)$") or ""
    if parent == "" or leaf == "" then
        return nil, "invalid_path"
    end
    local canonParent, err = canonicalizeDir(parent)
    if not canonParent then
        return nil, err or "canonical_parent_failed"
    end
    return canonParent .. "/" .. leaf, nil
end

local function startsWithPath(path, prefix)
    path = normalizePathForSafety(path)
    prefix = normalizePathForSafety(prefix)
    if path == "" or prefix == "" then return false end
    return path == prefix or path:sub(1, #prefix + 1) == (prefix .. "/")
end

local function getCanonicalReaperResourcePath()
    local rp = PATH_HELPER and PATH_HELPER.getReaperResourcePath and PATH_HELPER.getReaperResourcePath(OS, PATH_SEP) or ""
    if type(rp) ~= "string" or rp == "" then return nil, "canonical_resource_unavailable" end
    return canonicalizeDir(rp)
end

local function getCanonicalScriptsInstallPath()
    local canonical = PATH_HELPER and PATH_HELPER.getCanonicalInstallRoot and PATH_HELPER.getCanonicalInstallRoot(OS, PATH_SEP) or ""
    -- An unavailable lookup is not proof that the protected location is absent.
    if canonical == "" then return nil, "canonical_scripts_unavailable" end
    if type(canonical) ~= "string" then return nil, "canonical_scripts_invalid" end
    local rp
    if OS ~= "Windows" and PATH_HELPER and PATH_HELPER.joinPath and PATH_HELPER.getReaperResourcePath then
        rp = PATH_HELPER.getReaperResourcePath(OS, PATH_SEP)
        if type(rp) == "string" and rp:find("\\", 1, true)
            and canonical == PATH_HELPER.joinPath(PATH_SEP, rp, "Scripts", "STEMwerk-reaper") then
            -- The shared join treats backslashes as Windows separators. Preserve
            -- literal POSIX bytes for this known canonical layout, locally only.
            canonical = rp:gsub("/+$", "") .. "/Scripts/STEMwerk-reaper"
        end
    end
    if pathExists(canonical) then return canonicalizeDir(canonical) end
    if OS ~= "Windows" and rp ~= nil then
        if type(rp) ~= "string" or rp == "" then return nil, "canonical_scripts_unavailable" end
        local scriptsDir = rp:gsub("/+$", "") .. "/Scripts"
        local expected = scriptsDir .. "/STEMwerk-reaper"
        if normalizePathForSafety(canonical) == normalizePathForSafety(expected) and not pathExists(scriptsDir) then
            local canonRp, err = canonicalizeDir(rp)
            if not canonRp then return nil, err or "canonical_scripts_failed" end
            local protected = canonRp:gsub("/+$", "") .. "/Scripts/STEMwerk-reaper"
            return normalizePathForSafety(protected), nil
        end
    end
    -- A genuinely absent leaf is safe to protect via its physical existing
    -- parent. Failure to resolve that parent is never treated as absence.
    return canonicalizeParentAndJoin(canonical)
end

local function validateCanonicalDeleteTarget(targetPath, expectedPath, label, allowMissingTarget)
    local targetCanon, targetErr
    if allowMissingTarget and not pathExists(targetPath) then
        targetCanon, targetErr = canonicalizeParentAndJoin(targetPath)
    else
        targetCanon, targetErr = canonicalizeDir(targetPath)
    end
    if not targetCanon then
        return false, targetErr or "target_canonical_failed", nil, nil
    end
    local expectedCanon, expectedErr = canonicalizeParentAndJoin(expectedPath)
    if not expectedCanon then
        return false, expectedErr or "expected_canonical_failed", targetCanon, nil
    end
    if targetCanon ~= expectedCanon then
        return false, "target_mismatch", targetCanon, expectedCanon
    end
    local homeCanon = canonicalizeDir(getHome())
    if not homeCanon then return false, "canonical_home_failed", targetCanon, expectedCanon end
    if homeCanon and targetCanon == homeCanon then
        return false, "forbidden_home_path", targetCanon, expectedCanon
    end
    local resourceCanon = getCanonicalReaperResourcePath()
    if not resourceCanon then return false, "canonical_resource_failed", targetCanon, expectedCanon end
    if resourceCanon and (targetCanon == resourceCanon or startsWithPath(targetCanon, resourceCanon)) then
        return false, "forbidden_resource_path", targetCanon, expectedCanon
    end
    local scriptsCanon, scriptsErr = getCanonicalScriptsInstallPath()
    if not scriptsCanon or scriptsErr then return false, "canonical_scripts_failed", targetCanon, expectedCanon end
    if scriptsCanon and (targetCanon == scriptsCanon or startsWithPath(targetCanon, scriptsCanon)) then
        return false, "forbidden_scripts_path", targetCanon, expectedCanon
    end
    if targetCanon == "/" then
        return false, "root_path", targetCanon, expectedCanon
    end
    return true, nil, targetCanon, expectedCanon
end

local function uniqueTrashPath(trashRoot, prefix)
    if not trashRoot or trashRoot == "" then return nil, "missing_trash_root" end
    local stamp = os.date("%Y%m%d-%H%M%S")
    for index = 0, 99 do
        local suffix = (index == 0) and stamp or (stamp .. "-" .. tostring(index))
        local candidate = trashRoot .. PATH_SEP .. prefix .. "-" .. suffix
        if not pathExists(candidate) then
            return candidate, nil
        end
    end
    return nil, "trash_target_collision"
end

-- H3 (Linux and macOS): Delete models / Delete runtime move the folder into a STEMwerk-owned
-- trash folder in Lua (os.rename) and delete that trash in the background. reaper.ExecProcess
-- runs no shell on either platform (see setupBackgroundCommand), and on macOS it does not
-- search PATH either (a bare program name returns -999 and never starts). The old
-- "rm -rf <trash> >/dev/null 2>&1 &" therefore ran rm in the FOREGROUND with the operators as
-- extra operands and ExecProcess terminated it after 1 s on Linux (a big trash folder stayed
-- half deleted), and on macOS rm never started at all (everything stayed behind). The launch
-- below uses the ABSOLUTE /bin/sh with a constant script; the trash path, the audit log and
-- the label are positional parameters, so no caller string is ever part of the script text.
-- These are global functions on purpose: this file is at the 200-local limit.

-- One argument for reaper.ExecProcess: it groups on double OR single quotes and processes no
-- escapes, so the quote kind used must not occur in the text. nil = cannot be passed safely.
function setupDeleteExecArg(text)
    text = tostring(text or "")
    if text == "" then return nil end
    for i = 1, #text do
        local b = text:byte(i)
        if b < 32 or b == 127 then return nil end
    end
    if not text:find('"', 1, true) then return '"' .. text .. '"' end
    if not text:find("'", 1, true) then return "'" .. text .. "'" end
    return nil
end

-- /bin/sh -c '<constant script>' sh <trash> <audit log> <label>. The script re-checks the
-- trash name and that it is a plain directory (no symlink) at the moment it runs, deletes it
-- in a detached background job and appends the real end of the deletion to the audit log.
function setupTrashDeleteCommand(trashPath, auditPath, label, evidenceHome, workerPython, workerCode)
    local pathArg = setupDeleteExecArg(trashPath)
    local auditArg = setupDeleteExecArg(auditPath)
    local labelArg = setupDeleteExecArg(label)
    if not pathArg or not auditArg or not labelArg then return nil end
    local script =
        't=$1; a=$2; k=$3; '
        .. 'case "$t" in */state/model-trash/models-*|*/.stemwerk-runtime-trash/runtime-*) ;; *) exit 2;; esac; '
        .. 'if [ ! -d "$t" ] || [ -L "$t" ]; then exit 3; fi; '
        .. '( rm -rf -- "$t"; r=$?; '
        .. 'printf "%s Delete-%s background cleanup finished rc=%s\\n" "$(date "+%Y-%m-%d %H:%M:%S")" "$k" "$r" >> "$a" ) '
        .. '</dev/null >/dev/null 2>&1 &'
    if evidenceHome then
        local homeArg = setupDeleteExecArg(evidenceHome)
        local pythonArg, codeArg = setupDeleteExecArg(workerPython), setupDeleteExecArg(workerCode)
        if homeArg and pythonArg and codeArg then
            -- Optional evidence is confined to a freshly allocated HOME diagnostic directory.
            -- The H3 guards and its single rm primitive are unchanged. Parameters stay positional.
            script = 't=$1; a=$2; k=$3; d=$4; '
                .. 'case "$t" in */state/model-trash/models-*|*/.stemwerk-runtime-trash/runtime-*) ;; *) exit 2;; esac; '
                .. 'if [ ! -d "$t" ] || [ -L "$t" ]; then exit 3; fi; '
                .. '( i=$(ls -di -- "$t" 2>/dev/null); i=${i#"${i%%[![:space:]]*}"}; i=${i%% *}; '
                .. 'if [ -n "$d" ]; then printf "U1B-CLEANUP\\n%s\\n%s\\n%s\\n" "$d" "$k" "$t" > "$d/start-tmp"; mv -- "$d/start-tmp" "$d/running"; fi; '
                .. 'rm -rf -- "$t"; r=$?; gone=0; if [ ! -e "$t" ] && [ ! -L "$t" ]; then gone=1; fi; '
                .. 'if [ -n "$d" ]; then printf "U1B-CLEANUP\\n%s\\n%s\\n%s\\n%s\\n%s\\n%s\\n" "$d" "$k" "$t" "$i" "$r" "$gone" > "$d/tmp"; mv -- "$d/tmp" "$d/result"; fi; '
                .. 'printf "%s Delete-%s background cleanup finished rc=%s\\n" "$(date "+%Y-%m-%d %H:%M:%S")" "$k" "$r" >> "$a" ) '
                .. '</dev/null >/dev/null 2>&1 & if [ -n "$d" ]; then printf "U1B-JOB\\n%s\\n" "$d"; fi'
            -- The Python keeper propagates this guarded shell's acknowledgement unchanged.
            -- Its inherited lock protects the detached writer; cleanup is never signalled.
            return [=[/bin/sh -c 'exec "$5" -I -S -B -c "$6" "$4" cleanup "$1" "$2" "$3" "$7"' sh ]=]
                .. pathArg .. " " .. auditArg .. " " .. labelArg .. " " .. homeArg .. " " .. pythonArg .. " " .. codeArg .. " " .. setupDeleteExecArg(script)
        end
    end
    return "/bin/sh -c '" .. script .. "' sh " .. pathArg .. " " .. auditArg .. " " .. labelArg
end

-- Preserve the legacy acknowledgement/rc returns; the third result is the evidence-based
-- outcome. A nonzero ExecProcess acknowledgement does not prove that its child never ran.
function setupStartTrashDelete(kind, trashPath, task, context)
    local cmd = setupTrashDeleteCommand(trashPath, getHome() .. "/.stemwerk_setup_delete.log", kind)
    if not cmd then return false, -1, "not_started" end
    if not task and SETUP_MENU and SetupOperations then
        task = SetupOperations.newCleanup({kind=kind, path=trashPath}, context or setupLeftoverTrashContext())
    end
    if task then
        cmd = setupTrashDeleteCommand(trashPath, getHome() .. "/.stemwerk_setup_delete.log", kind, getHome(),
            task.owner.workerPython or SetupOperations.python(task.owner.menu.runtime), SetupOperations.workerCode())
    end
    if task then task.dispatchAttempted = true end
    local callOk, rc, out = pcall(exec, cmd, 10000)
    if not callOk then rc, out = -1, "" end
    local outcome = rc == 0 and "started" or "unknown"
    if task then SetupOperations.launched(task, rc == 0, outcome, out) end
    return rc == 0, rc, outcome
end

-- true = symlink, false = not a symlink, nil = could not be decided (callers refuse).
-- Absolute /bin/sh, constant script, the path is a positional parameter (a bare "test" would
-- never start on macOS).
function setupPathIsSymlink(path)
    local arg = setupDeleteExecArg(path)
    if not arg then return nil end
    local rc = exec("/bin/sh -c 'if [ -L \"$1\" ]; then exit 0; fi; exit 1' sh " .. arg, 5000)
    if rc == 0 then return true end
    if rc == 1 then return false end
    return nil
end

-- Guard in front of every Linux trash delete. kind: "models" | "runtime"; sourceDir: the
-- folder about to be moved into the trash; trashPath: where it will be moved (and then
-- deleted). Pure string checks first, the one filesystem check (a symlink at the top level
-- of sourceDir) last. Returns true, or false plus a reason code. Nothing is created or moved.
function setupDeleteGuard(kind, sourceDir, trashPath, runtime)
    local function norm(path)
        local p = tostring(path or ""):gsub("/+", "/")
        if #p > 1 then p = p:gsub("/$", "") end
        return p
    end
    local function overlap(a, b)
        return a == b or a:sub(1, #b + 1) == (b .. "/") or b:sub(1, #a + 1) == (a .. "/")
    end
    if kind ~= "models" and kind ~= "runtime" then return false, "bad_kind" end
    if type(trashPath) ~= "string" or trashPath == "" or type(sourceDir) ~= "string" or sourceDir == "" then
        return false, "empty_path"
    end
    for _, text in ipairs({ trashPath, sourceDir }) do
        for i = 1, #text do
            local b = text:byte(i)
            if b < 32 or b == 127 then return false, "control_character" end
        end
        if text:find('"', 1, true) and text:find("'", 1, true) then return false, "unquotable_path" end
    end
    if setupForeignRuntimeBaseOrigin(OS, trashPath) or setupForeignRuntimeBaseOrigin(OS, sourceDir) then
        return false, "foreign_os_path"
    end
    local target = norm(trashPath)
    if target:sub(1, 1) ~= "/" or (target .. "/"):find("/%.%.?/") then return false, "not_absolute" end
    if target == "/" then return false, "root_path" end
    local home = norm(getHome())
    if home ~= "" and (target == home or (overlap(target, home) and #target < #home)) then
        return false, "home_path"
    end
    local resource = PATH_HELPER and PATH_HELPER.getReaperResourcePath and PATH_HELPER.getReaperResourcePath(OS, PATH_SEP) or ""
    if resource == "" and reaper and reaper.GetResourcePath then resource = reaper.GetResourcePath() or "" end
    resource = norm(resource)
    if resource ~= "" and overlap(target, resource) then return false, "resource_path" end
    if runtime and runtime.rejectedOverride then return false, "runtime_base_rejected" end
    -- the STEMwerk-owned folder: the runtime base (runtime) / the folder that owns the model cache (models)
    local ownedBase
    if kind == "runtime" then
        ownedBase = norm((getRuntimeBase()))
    else
        ownedBase = norm(getModelCacheDir()):match("^(.*)/[^/]+$") or ""
    end
    if ownedBase:match("[^/]+$") ~= "STEMwerk" then return false, "not_stemwerk_base" end
    local trashParent, leaf = target:match("^(.*)/([^/]+)$")
    local pattern = "^" .. kind .. "%-%d%d%d%d%d%d%d%d%-%d%d%d%d%d%d"
    if not leaf or not (leaf:match(pattern .. "$") or leaf:match(pattern .. "%-%d+$")) then
        return false, "bad_trash_name"
    end
    local expectedParent
    if kind == "runtime" then
        expectedParent = (ownedBase:match("^(.*)/[^/]+$") or "") .. "/.stemwerk-runtime-trash"
    else
        expectedParent = ownedBase .. "/state/model-trash"
    end
    if trashParent ~= expectedParent then return false, "outside_owned_parent" end
    if norm(sourceDir) ~= ((kind == "runtime") and ownedBase or (ownedBase .. "/models")) then
        return false, "source_mismatch"
    end
    local link = setupPathIsSymlink(sourceDir)
    if link == nil then return false, "symlink_check_failed" end
    if link then return false, "source_is_symlink" end
    return true
end

-- Text of one of the delete messages with <path> / <trash> / <reason> filled in.
function setupDeleteText(key, fallback, values)
    local text = setupText(key, fallback)
    for name, value in pairs(values or {}) do
        text = text:gsub("<" .. name .. ">", function() return tostring(value) end)
    end
    return text
end

local function dirIsEmpty(path)
    if type(path) ~= "string" then return nil end
    path = path:gsub("/+$", "")
    local rc, out = setupPosixFilesystemCapture(
        'case "$1" in /*) ;; *) set -- "./$1";; esac; [ -d "$1" ] && [ ! -L "$1" ] && '
        .. 'find "$1" -mindepth 1 -print -quit && printf "\\ninspected"', path, 4000)
    if rc ~= 0 or not out:match("\ninspected$") then return nil end
    return out == "\ninspected"
end

local function estimateDirSize(path)
    local rc, out = setupPosixFilesystemCapture(
        'case "$1" in /*) ;; *) set -- "./$1";; esac; du -sh -- "$1"', path, 6000)
    if rc ~= 0 then return "unknown" end
    local first = trim((out or ""):match("^(%S+)") or "")
    return first ~= "" and first or "unknown"
end

local function appendDeleteAudit(line)
    local auditPath = getHome() .. "/.stemwerk_setup_delete.log"
    local f = io.open(auditPath, "a")
    if not f then return end
    local ok, err = pcall(function()
        f:write(os.date("%Y-%m-%d %H:%M:%S") .. " " .. tostring(line or "") .. "\n")
    end)
    pcall(function() f:close() end)
    if not ok then
        error(err, 0)
    end
end

local function getModelsDeleteContext(runtime)
    local modelDir = resolvePath(getModelCacheDir())
    local baseDir = resolvePath((runtime and runtime.base) or getRuntimeBase())
    local modelNorm = normalizePathForSafety(modelDir)
    local baseNorm = normalizePathForSafety(baseDir)
    local homeNorm = normalizePathForSafety(getHome())
    local expectedSuffix = "/STEMwerk/models"
    local insideBase = (baseNorm ~= "") and (modelNorm == (baseNorm .. "/models") or modelNorm:sub(1, #baseNorm + 1) == (baseNorm .. "/"))
    local safeSuffix = modelNorm:sub(-#expectedSuffix) == expectedSuffix
    local unsafe = modelNorm == "" or modelNorm == "/" or modelNorm == baseNorm or modelNorm == homeNorm
    local canonOk, canonReason, targetCanon, expectedCanon = validateCanonicalDeleteTarget(modelDir, getModelCacheDir(), "models")
    return {
        modelDir = modelDir,
        baseDir = baseDir,
        unsafe = unsafe,
        safeSuffix = safeSuffix,
        insideBase = insideBase,
        canonOk = canonOk,
        canonReason = canonReason,
        targetCanon = targetCanon,
        expectedCanon = expectedCanon,
    }
end

local function deleteDownloadedModels(runtime, opts)
    opts = opts or {}

    local function fail(text, code)
        if not opts.noDialogs then
            msgBox("STEMwerk Setup", text, code or 16)
        end
        return false, text
    end

    local function info(text)
        if not opts.noDialogs then
            msgBox("STEMwerk Setup", text, 0)
        end
        return true, text
    end

    if OS == "Windows" then
        return fail("Delete models is currently available only on Linux/macOS in this setup flow.", 0)
    end

    local ctx = getModelsDeleteContext(runtime)
    local modelDir = ctx.modelDir
    local baseDir = ctx.baseDir
    local unsafe = ctx.unsafe
    local safeSuffix = ctx.safeSuffix
    local insideBase = ctx.insideBase
    local canonOk = ctx.canonOk

    appendSetupLog(runtime, "Delete-models selected", false)
    appendSetupLog(runtime, "Delete-models path: " .. tostring(modelDir), false)
    appendDeleteAudit("Delete-models selected path=" .. tostring(modelDir))

    if not pathExists(modelDir) then
        appendSetupLog(runtime, "Delete-models: directory does not exist", false)
        return info(
            "Model cache directory does not exist.\n\nPath: " .. tostring(modelDir) .. "\n\nNothing was deleted."
        )
    end

    if unsafe or not safeSuffix or not insideBase or not canonOk then
        appendSetupLog(runtime, "Delete-models blocked by safety checks", false)
        appendDeleteAudit("Delete-models blocked reason=" .. tostring(ctx.canonReason or "path_safety"))
        return fail(
            "Safety check blocked model deletion.\n\n"
                .. "Resolved path: " .. tostring(modelDir) .. "\n"
                .. "Expected under: " .. tostring(baseDir) .. "/models\n"
                .. "Canonical target: " .. tostring(ctx.targetCanon or "(unresolved)") .. "\n"
                .. "Canonical expected: " .. tostring(ctx.expectedCanon or "(unresolved)") .. "\n\n"
                .. "Nothing was deleted.",
            16
        )
    end

    local sizeText = opts.noDialogs and setupText("setup_unknown_plain", "unknown") or estimateDirSize(modelDir)
    local empty = dirIsEmpty(modelDir)
    if empty == nil then
        return fail(setupDeleteText("setup_delete_trash_refused",
            "Safety check blocked the deletion.\n\nTarget: <path>\nReason: <reason>\n\nNothing was deleted.",
            { path = modelDir, reason = "directory_inspection_failed" }), 16)
    end
    appendSetupLog(runtime, "Delete-models exists: yes", false)
    appendSetupLog(runtime, "Delete-models empty: " .. tostring(empty), false)
    appendSetupLog(runtime, "Delete-models estimated size: " .. tostring(sizeText), false)
    if empty then
        return info("Model cache is already empty.\n\nPath: " .. tostring(modelDir) .. "\n\nNothing was deleted.")
    end

    if not opts.skipConfirm then
        local confirm1 =
            "Delete downloaded STEMwerk models?\n\n"
            .. "Path: " .. tostring(modelDir) .. "\n"
            .. "Estimated size: " .. tostring(sizeText) .. "\n\n"
            .. "This cannot be undone.\n"
            .. "The models will need to be downloaded again later."
        if msgBox("STEMwerk Setup", confirm1, 4) ~= 6 then
            appendSetupLog(runtime, "Delete-models cancelled at first confirmation", false)
            return false, "Delete models cancelled."
        end

        local confirm2 =
            "Final confirmation:\n\n"
            .. "Delete downloaded STEMwerk models now?\n"
            .. "Path: " .. tostring(modelDir) .. "\n\n"
            .. "STEMwerk setup will reopen with live progress after deletion."
        if msgBox("STEMwerk Setup", confirm2, 4) ~= 6 then
            appendSetupLog(runtime, "Delete-models cancelled at second confirmation", false)
            return false, "Delete models cancelled."
        end
    end

    local trashRoot = (runtime and runtime.runtimeState or (baseDir .. PATH_SEP .. "state")) .. PATH_SEP .. "model-trash"
    local trashPath, trashErr = uniqueTrashPath(trashRoot, "models")
    if not trashPath then
        appendSetupLog(runtime, "Delete-models aborted: unable to allocate trash path (" .. tostring(trashErr) .. ")", false)
        appendDeleteAudit("Delete-models aborted trash reason=" .. tostring(trashErr))
        return fail("Unable to allocate a safe trash destination for models.\n\nNothing was deleted.", 16)
    end
    local guardOk, guardReason = setupDeleteGuard("models", modelDir, trashPath, runtime)
    if not guardOk then
        appendSetupLog(runtime, "Delete-models refused by the delete guard: " .. tostring(guardReason), false)
        appendDeleteAudit("Delete-models refused by the delete guard reason=" .. tostring(guardReason) .. " trash=" .. tostring(trashPath))
        return fail(setupDeleteText("setup_delete_trash_refused",
            "Safety check blocked the deletion.\n\nTarget: <path>\nReason: <reason>\n\nNothing was deleted.",
            { path = modelDir, reason = guardReason }), 16)
    end
    if not ensureDir(trashRoot) then
        return fail(setupDeleteText("setup_directory_creation_failed",
            "Could not create or use the required directory:\n\n<path>\n\nCheck the path and write permissions. Setup stopped.",
            { path = trashRoot }), 16)
    end

    local moved = os.rename(modelDir, trashPath)
    if moved then
        appendSetupLog(runtime, "Delete-models moved to trash path: " .. tostring(trashPath), false)
        appendDeleteAudit("Delete-models moved to trash path=" .. tostring(trashPath))
        if not ensureDir(modelDir) then
            appendDeleteAudit("Delete-models: replacement cache directory could not be created")
        end
        -- ExecProcess runs no shell and (macOS) no PATH search: the background delete goes
        -- through the absolute /bin/sh (see setupTrashDeleteCommand). Never say "deleted"
        -- while it is still running.
        local started, startRc, launchOutcome = setupStartTrashDelete("models", trashPath, nil, opts.context)
        if not started then
            if launchOutcome ~= "not_started" then
                appendDeleteAudit("Delete-models background launch outcome unknown rc=" .. tostring(startRc) .. " trash=" .. tostring(trashPath))
                return info(setupDeleteText("setup_leftover_trash_uncertain", "Cleanup launch outcome uncertain: <unknown>",
                    { started = 0, count = 1, unknown = trashPath, not_started = "-", not_attempted = "-" }))
            end
            appendSetupLog(runtime, "Delete-models background cleanup could NOT be started (rc=" .. tostring(startRc) .. "); trash left at " .. tostring(trashPath), false)
            appendDeleteAudit("Delete-models background cleanup could not be started rc=" .. tostring(startRc) .. " trash=" .. tostring(trashPath))
            return info(setupDeleteText("setup_delete_bg_failed",
                "The files were taken out of use, but STEMwerk could not start the background deletion.\n\nThe old files are still on disk and use space:\n<trash>\n\nThis folder can be deleted manually when it is no longer needed.",
                { trash = trashPath }))
        end
        appendSetupLog(runtime, "Delete-models background cleanup started", false)
        appendDeleteAudit("Delete-models background cleanup started")
        return info(setupDeleteText("setup_delete_models_bg_done",
            "Downloaded models were removed from STEMwerk.\n\nPath: <path>\n\nThe old files are still being deleted in the background. The disk space is freed when that has finished.",
            { path = modelDir }))
    end

    appendSetupLog(runtime, "Delete-models move to trash failed; aborting safely", false)
    appendDeleteAudit("Delete-models move to trash failed; no direct delete fallback")
    return fail(
        "Failed to move downloaded model cache to a safe trash location.\n\nPath: " .. tostring(modelDir) .. "\n\nNothing was deleted.",
        16
    )
end

local function getRuntimeDeleteContext(runtime)
    local runtimeDir = resolvePath((runtime and runtime.base) or getRuntimeBase())
    local runtimeNorm = normalizePathForSafety(runtimeDir)
    local expectedNorm = normalizePathForSafety(getRuntimeBase())
    local homeNorm = normalizePathForSafety(getHome())
    local safeSuffix = runtimeNorm:sub(-9) == "/STEMwerk"
    local unsafe = runtimeNorm == "" or runtimeNorm == "/" or runtimeNorm == homeNorm
    local matchesExpected = (runtimeNorm ~= "" and expectedNorm ~= "") and PATH_HELPER.pathEquals(runtimeNorm, expectedNorm, OS)
    local canonOk, canonReason, targetCanon, expectedCanon = validateCanonicalDeleteTarget(runtimeDir, getRuntimeBase(), "runtime")
    return {
        runtimeDir = runtimeDir,
        runtimeNorm = runtimeNorm,
        expectedNorm = expectedNorm,
        unsafe = unsafe,
        safeSuffix = safeSuffix,
        matchesExpected = matchesExpected,
        canonOk = canonOk,
        canonReason = canonReason,
        targetCanon = targetCanon,
        expectedCanon = expectedCanon,
    }
end

local function deleteRuntimeBase(runtime, opts)
    opts = opts or {}

    local function fail(text, code)
        if not opts.noDialogs then
            msgBox("STEMwerk Setup", text, code or 16)
        end
        return false, text
    end

    local function info(text)
        if not opts.noDialogs then
            msgBox("STEMwerk Setup", text, 0)
        end
        return true, text
    end

    if OS == "Windows" then
        return fail("Delete runtime is currently available only on Linux/macOS in this setup flow.", 0)
    end

    local ctx = getRuntimeDeleteContext(runtime)
    local runtimeDir = ctx.runtimeDir
    local runtimeNorm = ctx.runtimeNorm
    local expectedNorm = ctx.expectedNorm
    local safeSuffix = ctx.safeSuffix
    local unsafe = ctx.unsafe
    local matchesExpected = ctx.matchesExpected
    local canonOk = ctx.canonOk

    appendSetupLog(runtime, "Delete-runtime selected", false)
    appendSetupLog(runtime, "Delete-runtime path: " .. tostring(runtimeDir), false)
    appendDeleteAudit("Delete-runtime selected path=" .. tostring(runtimeDir))

    if not pathExists(runtimeDir) then
        appendSetupLog(runtime, "Delete-runtime: directory does not exist", false)
        appendDeleteAudit("Delete-runtime directory missing")
        return info("Runtime directory does not exist.\n\nPath: " .. tostring(runtimeDir) .. "\n\nNothing was deleted.")
    end

    if unsafe or not safeSuffix or not matchesExpected or not canonOk then
        appendSetupLog(runtime, "Delete-runtime blocked by safety checks", false)
        appendDeleteAudit("Delete-runtime blocked reason=" .. tostring(ctx.canonReason or "path_safety"))
        return fail(
            "Safety check blocked runtime deletion.\n\n"
                .. "Resolved path: " .. tostring(runtimeDir) .. "\n"
                .. "Expected runtime: " .. tostring(expectedNorm) .. "\n"
                .. "Canonical target: " .. tostring(ctx.targetCanon or "(unresolved)") .. "\n"
                .. "Canonical expected: " .. tostring(ctx.expectedCanon or "(unresolved)") .. "\n\n"
                .. "Nothing was deleted.",
            16
        )
    end

    local sizeText = opts.noDialogs and setupText("setup_unknown_plain", "unknown") or estimateDirSize(runtimeDir)
    local empty = dirIsEmpty(runtimeDir)
    if empty == nil then
        return fail(setupDeleteText("setup_delete_trash_refused",
            "Safety check blocked the deletion.\n\nTarget: <path>\nReason: <reason>\n\nNothing was deleted.",
            { path = runtimeDir, reason = "directory_inspection_failed" }), 16)
    end
    appendSetupLog(runtime, "Delete-runtime exists: yes", false)
    appendSetupLog(runtime, "Delete-runtime empty: " .. tostring(empty), false)
    appendSetupLog(runtime, "Delete-runtime estimated size: " .. tostring(sizeText), false)
    appendDeleteAudit("Delete-runtime exists=yes empty=" .. tostring(empty) .. " size=" .. tostring(sizeText))
    if empty then
        return info("Runtime directory is already empty.\n\nPath: " .. tostring(runtimeDir) .. "\n\nNothing was deleted.")
    end

    if not opts.skipConfirm then
        local confirm1 =
            "Delete runtime - Full reset (venv, state, logs, models)?\n\n"
            .. "Path: " .. tostring(runtimeDir) .. "\n"
            .. "Estimated size: " .. tostring(sizeText) .. "\n\n"
            .. "This deletes runtime, .venv, state, logs, and downloaded models.\n"
            .. "This cannot be undone."
        if msgBox("STEMwerk Setup", confirm1, 4) ~= 6 then
            appendSetupLog(runtime, "Delete-runtime cancelled at first confirmation", false)
            appendDeleteAudit("Delete-runtime cancelled at first confirmation")
            return false, "Delete runtime cancelled."
        end

        local confirm2 =
            "Final confirmation:\n\n"
            .. "Delete runtime - Full reset now?\n"
            .. "Path: " .. tostring(runtimeDir) .. "\n\n"
            .. "STEMwerk setup will reopen with live progress after deletion."
        if msgBox("STEMwerk Setup", confirm2, 4) ~= 6 then
            appendSetupLog(runtime, "Delete-runtime cancelled at second confirmation", false)
            appendDeleteAudit("Delete-runtime cancelled at second confirmation")
            return false, "Delete runtime cancelled."
        end
    end

    local parent = runtimeNorm:match("^(.*)/[^/]+$") or ""
    if parent == "" or parent == "/" then
        appendSetupLog(runtime, "Delete-runtime aborted: unsafe parent", false)
        appendDeleteAudit("Delete-runtime aborted: unsafe parent")
        return fail("Runtime deletion aborted due to unsafe parent path.\n\nNothing was deleted.", 16)
    end

    local trashRoot = parent .. "/.stemwerk-runtime-trash"
    local trashPath, trashErr = uniqueTrashPath(trashRoot, "runtime")
    if not trashPath then
        appendDeleteAudit("Delete-runtime aborted trash reason=" .. tostring(trashErr))
        return fail("Unable to allocate a safe trash destination for runtime.\n\nNothing was deleted.", 16)
    end
    local guardOk, guardReason = setupDeleteGuard("runtime", runtimeDir, trashPath, runtime)
    if not guardOk then
        appendSetupLog(runtime, "Delete-runtime refused by the delete guard: " .. tostring(guardReason), false)
        appendDeleteAudit("Delete-runtime refused by the delete guard reason=" .. tostring(guardReason) .. " trash=" .. tostring(trashPath))
        return fail(setupDeleteText("setup_delete_trash_refused",
            "Safety check blocked the deletion.\n\nTarget: <path>\nReason: <reason>\n\nNothing was deleted.",
            { path = runtimeDir, reason = guardReason }), 16)
    end
    if not ensureDir(trashRoot) then
        return fail(setupDeleteText("setup_directory_creation_failed",
            "Could not create or use the required directory:\n\n<path>\n\nCheck the path and write permissions. Setup stopped.",
            { path = trashRoot }), 16)
    end

    if opts.context and SetupOperations then
        opts.context.workerPython = SetupOperations.captureMovedPython(runtime, runtimeDir, trashPath)
    end
    local moved = os.rename(runtimeDir, trashPath)
    if moved then
        appendDeleteAudit("Delete-runtime moved to trash path=" .. tostring(trashPath))
        -- see deleteDownloadedModels: no shell and no PATH search in ExecProcess, never claim
        -- "deleted" while it runs
        local started, startRc, launchOutcome = setupStartTrashDelete("runtime", trashPath, nil, opts.context)
        if not started then
            if launchOutcome ~= "not_started" then
                appendDeleteAudit("Delete-runtime background launch outcome unknown rc=" .. tostring(startRc) .. " trash=" .. tostring(trashPath))
                return info(setupDeleteText("setup_leftover_trash_uncertain", "Cleanup launch outcome uncertain: <unknown>",
                    { started = 0, count = 1, unknown = trashPath, not_started = "-", not_attempted = "-" }))
            end
            appendDeleteAudit("Delete-runtime background cleanup could not be started rc=" .. tostring(startRc) .. " trash=" .. tostring(trashPath))
            return info(setupDeleteText("setup_delete_bg_failed",
                "The files were taken out of use, but STEMwerk could not start the background deletion.\n\nThe old files are still on disk and use space:\n<trash>\n\nThis folder can be deleted manually when it is no longer needed.",
                { trash = trashPath }))
        end
        appendDeleteAudit("Delete-runtime background cleanup started")
        return info(setupDeleteText("setup_delete_runtime_bg_done",
            "Runtime was removed from STEMwerk.\n\nPath: <path>\n\nThe old files are still being deleted in the background. The disk space is freed when that has finished.\n\nSTEMwerk setup will now reopen with live progress.",
            { path = runtimeDir }))
    end

    appendDeleteAudit("Delete-runtime move to trash failed; no direct delete fallback")
    return fail("Failed to move runtime directory to a safe trash location.\n\nPath: " .. tostring(runtimeDir) .. "\n\nNothing was deleted.", 16)
end

if STEMWERK_SETUP_HEADLESS_TEST and type(STEMWERK_SETUP_TEST_HOOKS) == "table" then
    STEMWERK_SETUP_TEST_HOOKS.deleteDownloadedModels = deleteDownloadedModels
    STEMWERK_SETUP_TEST_HOOKS.deleteRuntimeBase = deleteRuntimeBase
end

-- H3b: leftover trash of the released delete defect. Delete models / Delete runtime of v2.3.1.x
-- moved the old folder into a STEMwerk trash folder and then lost the 'rm' (Linux: cut off after
-- 1 s, macOS: never started). Those folders are not used by anything and can hold many GB.
-- At Setup start (Linux and macOS) they are DETECTED and ONE consent question is asked; nothing is
-- ever removed without a Yes. Only the exact shapes the delete flows create qualify:
--   <STEMwerk>/state/model-trash/models-YYYYMMDD-HHMMSS[-N]      (kind models)
--   <parent of STEMwerk>/.stemwerk-runtime-trash/runtime-YYYYMMDD-HHMMSS[-N]   (kind runtime)
-- Every candidate must pass setupDeleteGuard (the H3 guard, including the H2 rejected-runtime-base
-- rule) and the cleanup reuses setupStartTrashDelete (the H3 guarded background launch, whose
-- script re-checks name shape, plain directory and no symlink when it runs). Discovery is one
-- non-recursive listing per trash parent; the interactive du runs in a read-only worker.
-- Consent lifecycle (v2): a No is remembered for the exact set (path + directory identity); a Yes
-- authorizes only the targets validated at that moment and is NEVER stored. A cleanup that is still
-- running (a live H3 job process for that folder) is not offered again and never launched twice; a
-- folder that is still there with no live job (launch failed, rm failed, job killed, REAPER or the
-- machine restarted) simply counts as a fresh leftover and is offered again at the next Setup start.
-- Global functions on purpose: this file is at the 200-local limit.

function setupLeftoverTrashNorm(path)
    local p = tostring(path or ""):gsub("/+", "/")
    if #p > 1 then p = p:gsub("/$", "") end
    return p
end

-- The two trash parents and the live source the delete guard expects for each kind.
function setupLeftoverTrashLocations(runtime)
    if OS ~= "Linux" and OS ~= "macOS" then return nil, "unsupported_os" end
    if type(runtime) ~= "table" or runtime.rejectedOverride then return nil, "runtime_base_rejected" end
    local base, rejected = getRuntimeBase()
    if rejected then return nil, "runtime_base_rejected" end
    local modelsOwned = setupLeftoverTrashNorm(getModelCacheDir()):match("^(.*)/[^/]+$") or ""
    local runtimeOwned = setupLeftoverTrashNorm(base)
    local runtimeParent = runtimeOwned:match("^(.*)/[^/]+$") or ""
    local locations = {}
    if modelsOwned ~= "" then
        locations[#locations + 1] = { kind = "models", parent = modelsOwned .. "/state/model-trash", source = modelsOwned .. "/models" }
    end
    if runtimeParent ~= "" then
        locations[#locations + 1] = { kind = "runtime", parent = runtimeParent .. "/.stemwerk-runtime-trash", source = runtimeOwned }
    end
    return locations
end

-- The eligible leftovers, sorted by path: { kind, path, inode }. Also returns the rejected
-- candidates { path, reason } (diagnostics). The shell only PROPOSES names (constant script,
-- positional parameters, one directory level, no symlink, no control character); Lua and the H3
-- guard decide. Never deletes, never recurses.
function setupLeftoverTrashDiscover(runtime)
    local locations, why = setupLeftoverTrashLocations(runtime)
    local found, rejected, seen = {}, {}, {}
    if not locations then return found, rejected, why end
    local script =
        'd=$1; p=$2; if [ ! -d "$d" ] || [ -L "$d" ]; then exit 0; fi; '
        .. 'for f in "$d"/"$p"-*; do case "$f" in *[[:cntrl:]]*) continue;; esac; '
        .. 'if [ -d "$f" ] && [ ! -L "$f" ]; then QUOTING_STYLE=literal ls -di -- "$f" 2>/dev/null; fi; done; exit 0'
    for _, loc in ipairs(locations) do
        local parentArg = setupDeleteExecArg(loc.parent)
        local kindArg = setupDeleteExecArg(loc.kind)
        if parentArg and kindArg then
            local rc, out = exec("/bin/sh -c '" .. script .. "' sh " .. parentArg .. " " .. kindArg, 5000)
            if rc == 0 then
                for line in tostring(out or ""):gmatch("[^\r\n]+") do
                    local inode, path = line:match("^%s*(%d+) (/.+)$")
                    if inode and path and path:sub(1, #loc.parent + 1) == (loc.parent .. "/") and not seen[path] then
                        seen[path] = true
                        local ok, reason = setupDeleteGuard(loc.kind, loc.source, path, runtime)
                        if ok and not pathExists(path) then ok, reason = false, "missing" end
                        if ok then
                            found[#found + 1] = { kind = loc.kind, path = path, inode = inode }
                        else
                            rejected[#rejected + 1] = { path = path, reason = reason }
                        end
                    end
                end
            end
        end
    end
    table.sort(found, function(a, b) return a.path < b.path end)
    return found, rejected
end

-- Combined disk usage in KB, or nil ("unknown") unless the measurement is COMPLETE and EXACT: du must exit 0
-- (a partly unreadable tree exits non-zero with a plausible smaller total), and its output must be exactly one
-- well-formed line per folder of the set, nothing else. One bounded du (constant script, paths as positional
-- parameters); the answer is matched against the known paths and never trusted for anything else.
function setupLeftoverTrashMeasureKb(set)
    if #set == 0 then return 0 end
    local args = {}
    for i, item in ipairs(set) do
        args[i] = setupDeleteExecArg(item.path)
        if not args[i] then return nil end
    end
    local rc, out = exec("/bin/sh -c 'du -sk -- \"$@\" 2>/dev/null' sh " .. table.concat(args, " "), 6000)
    if rc ~= 0 then return nil end
    return setupLeftoverTrashParseKb(set, out)
end

function setupLeftoverTrashParseKb(set, out)
    local sizes, lines = {}, 0
    for line in tostring(out or ""):gmatch("[^\r\n]+") do
        local kb, path = line:match("^(%d+)%s+(/.+)$")
        if not kb or sizes[path] then return nil end
        sizes[path] = setupLeftoverTrashInteger(kb)
        if not sizes[path] then return nil end
        lines = lines + 1
    end
    if lines ~= #set then return nil end
    local total = 0
    for _, item in ipairs(set) do
        if not sizes[item.path] then return nil end
        total = total + sizes[item.path]
        if total > 9007199254740990 then return nil end
    end
    return total
end

function setupLeftoverTrashFormatKb(kb)
    if kb < 1024 then return string.format("%.0f KB", kb) end
    if kb < 1024 * 1024 then return string.format("%.1f MB", kb / 1024) end
    return string.format("%.1f GB", kb / (1024 * 1024))
end

-- Stable id of one trash folder for the refusal memory: its path AND its directory identity (inode), so a folder
-- recreated at the same path is a different folder. The inode does not change while a folder is being emptied,
-- so ordinary size changes never re-ask. Two small modular hashes (no bit library needed); a collision could
-- only suppress a question, never cause a deletion.
function setupLeftoverTrashId(item)
    local text = tostring(item.path) .. "\n" .. tostring(item.inode)
    local a, b = 5381, 52711
    for i = 1, #text do
        local c = text:byte(i)
        a = (a * 33 + c) % 4294967291
        b = (b * 131 + c + i) % 4294967279
    end
    return string.format("%08x%08x", a, b)
end

-- true when every folder (identity) of the set was part of a set the user already REFUSED. Only refusals are
-- remembered; a Yes is never stored.
function setupLeftoverTrashIsRefused(set)
    local stored = getExt("leftoverTrashRefused")
    if stored == "" or #set == 0 then return false end
    local known = {}
    for id in stored:gmatch("[0-9a-f]+") do known[id] = true end
    for _, item in ipairs(set) do
        if not known[setupLeftoverTrashId(item)] then return false end
    end
    return true
end

function setupLeftoverTrashRememberRefusal(set)
    local ids = {}
    for i, item in ipairs(set) do ids[i] = setupLeftoverTrashId(item) end
    table.sort(ids)
    setExt("leftoverTrashRefused", table.concat(ids, ","))
end

function setupLeftoverTrashSameSet(a, b)
    if #a ~= #b then return false end
    for i = 1, #a do
        if a[i].path ~= b[i].path or a[i].kind ~= b[i].kind or a[i].inode ~= b[i].inode then return false end
    end
    return true
end

function setupLeftoverTrashFolderList(items)
    local parents, seen = {}, {}
    for _, item in ipairs(items) do
        local path = type(item) == "table" and item.path or item
        local parent = path:match("^(.*)/[^/]+$") or path
        if not seen[parent] then
            seen[parent] = true
            parents[#parents + 1] = parent
        end
    end
    return table.concat(parents, "\n")
end

-- Which folders of the set are being removed RIGHT NOW by an H3 background job? Evidence = a live process list
-- (ps, absolute /bin/sh, constant script): the job's wrapper subshell (its command line carries the H3 script and
-- `sh <folder> <audit log> <label>`) or its `rm -rf -- <folder>`. Returns { [path] = true }, or nil when it cannot
-- be decided (ps failed / empty answer) - callers then neither ask nor launch (fail closed). The H3 audit line
-- `finished rc=N` is deliberately not used for this: it names no folder and is shared with the other H3 deletes.
function setupLeftoverTrashActive(set)
    local rc, out = exec("/bin/sh -c 'ps -A -o args= 2>/dev/null' sh", 8000)
    out = tostring(out or "")
    if rc ~= 0 or not out:find("%S") then return nil end
    local audit = getHome() .. "/.stemwerk_setup_delete.log"
    local active = {}
    for raw in out:gmatch("[^\r\n]+") do
        local line = raw:gsub("^%s+", "")
        for _, item in ipairs(set) do
            local tail = "rm -rf -- " .. item.path
            local isRm = line == tail or (line:sub(-#tail - 1) == (" " .. tail)) or (line:sub(-#tail - 1) == ("/" .. tail))
            local isJob = line:find("background cleanup finished", 1, true) and line:find(" sh " .. item.path .. " " .. audit .. " ", 1, true)
            if isRm or isJob then active[item.path] = true end
        end
    end
    return active
end

-- The folders that may be offered or cleaned right now: the validated set minus the ones a live job is already
-- removing. Returns pending, activeCount, set - or nil, reason when the job state cannot be decided. Without any
-- leftover nothing but the listings runs.
function setupLeftoverTrashPending(runtime)
    local set = setupLeftoverTrashDiscover(runtime)
    if #set == 0 then return {}, 0, set end
    local active = setupLeftoverTrashActive(set)
    if not active then return nil, "job_state_unknown" end
    local pending, activeCount = {}, 0
    for _, item in ipairs(set) do
        if active[item.path] then activeCount = activeCount + 1 else pending[#pending + 1] = item end
    end
    return pending, activeCount, set
end

-- Capture once, before measurement or dispatch. false denotes the pre-window caller.
function setupLeftoverTrashContext(context)
    return context or { menu = SETUP_MENU or false }
end

function setupLeftoverTrashOwnsUi(context)
    local m = context.menu
    if not m then return not SETUP_MENU end
    return SETUP_MENU == m and not m.closed
end

function setupLeftoverTrashCanReport(context)
    if not setupLeftoverTrashOwnsUi(context) then return false end
    local m = context.menu
    return not m or not m.confirmModal or m.confirmModal == context.resultModal
end

function setupLeftoverTrashReport(text, isError, context)
    context = setupLeftoverTrashContext(context)
    if not setupLeftoverTrashCanReport(context) then return false end
    local m = context.menu
    if m and setupOpenConfirmModal then
        local opened = setupOpenConfirmModal(m, {
            id = "leftover-trash-result",
            kind = "leftover-trash-info",
            title = "STEMwerk Setup",
            body = text,
            onCancel = context.onDismiss,
            replaceModal = m.confirmModal == context.resultModal,
            buttons = { { id = "close", label = setupText("close", "Close"), role = "cancel" } },
        })
        if not opened then error("could not open leftover-trash-result modal", 0) end
        context.resultModal = m.confirmModal
        return true
    end
    msgBox("STEMwerk Setup", text, isError and 16 or 0)
    return true
end

function setupLeftoverTrashReportSafe(text, isError, context)
    context = setupLeftoverTrashContext(context)
    local logOk = true
    for attempt = 1, 2 do
        if not setupLeftoverTrashCanReport(context) then break end
        local ok, result = pcall(setupLeftoverTrashReport, text, isError, context)
        if ok and result ~= false then return true end
        logOk = pcall(function() appendDeleteAudit("Leftover-trash presentation failed: " .. tostring(result)) end) and logOk
    end
    -- Diagnostics retain the action outcome even when its window has gone away.
    logOk = pcall(function() appendDeleteAudit("Leftover-trash result: " .. tostring(text)) end) and logOk
    if setupLeftoverTrashCanReport(context) and context.menu then
        local m = context.menu
        if m.confirmModal == context.resultModal then m.confirmModal = nil end
        local suffix = logOk and "" or " (audit log unavailable)"
        m.noticeText = tostring(text or "Cleanup status could not be displayed.") .. suffix
        m.noticeUntil = os.time() + 8
    end
    return false
end

-- Both values live in REAPER's shared, nonpersistent ExtState, not in one Lua VM.
-- Issuance has no yield/ExecProcess between reading and publishing the serial. A restart
-- clears the serial and lease together and destroys the callbacks that could own them.
-- This does not provide a cross-process lock or remove H3b's check/launch race.
function setupLeftoverTrashInteger(raw)
    if type(raw) ~= "string" or not raw:match("^%d+$") then return nil end
    local n = tonumber(raw)
    if not n or n < 0 or n > 9007199254740990 or n % 1 ~= 0 then return nil end
    if string.format("%.0f", n) ~= raw then return nil end
    return n
end

function setupLeftoverTrashParseLease(raw)
    local serial, since = tostring(raw or ""):match("^v4:(%d+):(%d+)$")
    serial, since = setupLeftoverTrashInteger(serial), setupLeftoverTrashInteger(since)
    if not serial or serial == 0 or not since then return nil end
    return { raw = raw, serial = serial, since = since }
end

function setupLeftoverTrashLeaseFresh(lease)
    local now = os.time()
    return lease and type(now) == "number" and now == now and math.abs(now - lease.since) < 600
end

function setupLeftoverTrashAcquireLease()
    if not (reaper and reaper.GetExtState and reaper.SetExtState) then return nil end
    local raw = reaper.GetExtState(EXT_SECTION, "leftoverTrashBusy") or ""
    local previous = setupLeftoverTrashParseLease(raw)
    local legacy = setupLeftoverTrashInteger(raw)
    if setupLeftoverTrashLeaseFresh(previous or (legacy and { since = legacy })) then return nil end
    local sequence = reaper.GetExtState(EXT_SECTION, "leftoverTrashLeaseSerial") or ""
    local serial = sequence == "" and 0 or setupLeftoverTrashInteger(sequence)
    if not serial or serial >= 9007199254740990 then return nil end
    local now = os.time()
    if type(now) ~= "number" or now ~= now or now < 0 or now % 1 ~= 0 or now > 9007199254740990 then return nil end
    local nextSerial = string.format("%.0f", serial + 1)
    reaper.SetExtState(EXT_SECTION, "leftoverTrashLeaseSerial", nextSerial, false)
    if reaper.GetExtState(EXT_SECTION, "leftoverTrashLeaseSerial") ~= nextSerial then return nil end
    local lease = { serial = serial + 1, since = now, raw = "v4:" .. nextSerial .. ":" .. string.format("%.0f", now) }
    reaper.SetExtState(EXT_SECTION, "leftoverTrashBusy", lease.raw, false)
    if reaper.GetExtState(EXT_SECTION, "leftoverTrashBusy") ~= lease.raw then return nil end
    return lease
end

function setupLeftoverTrashReleaseLease(lease, requireFresh)
    local ok, released = pcall(function()
        if not lease or not setupLeftoverTrashParseLease(lease.raw) then return false end
        if requireFresh and not setupLeftoverTrashLeaseFresh(lease) then return false end
        if reaper.GetExtState(EXT_SECTION, "leftoverTrashBusy") ~= lease.raw then return false end
        reaper.SetExtState(EXT_SECTION, "leftoverTrashBusy", "", false)
        return reaper.GetExtState(EXT_SECTION, "leftoverTrashBusy") == ""
    end)
    return ok and released == true
end

function setupLeftoverTrashMayLaunch(lease)
    local ok, allowed = pcall(function()
        return setupLeftoverTrashLeaseFresh(lease) and reaper.GetExtState(EXT_SECTION, "leftoverTrashBusy") == ""
    end)
    return ok and allowed == true
end

-- Four disjoint categories; acknowledged launch is never reported as completed deletion.
function setupLeftoverTrashOutcomeText(p, fallbackOnly)
    local key, fallback, outcome, vars
    if #p.unknown > 0 or #p.notAttempted > 0 then
        key, outcome = "setup_leftover_trash_uncertain", "unknown"
        fallback = "The background cleanup was confirmed started for <started> of <count> folders.\n\nConfirmed not started:\n<not_started>\n\nLaunch outcome uncertain (may still be running in the background):\n<unknown>\n\nNot attempted:\n<not_attempted>\n\nSTEMwerk does not retry automatically. It checks running jobs and remaining folders the next time Setup starts."
        vars = { started = p.started, count = p.count,
            not_started = #p.notStarted > 0 and table.concat(p.notStarted, "\n") or "-",
            unknown = #p.unknown > 0 and table.concat(p.unknown, "\n") or "-",
            not_attempted = #p.notAttempted > 0 and table.concat(p.notAttempted, "\n") or "-" }
    elseif #p.notStarted == 0 then
        key, outcome = "setup_leftover_trash_started", "started"
        fallback = "The background cleanup was started.\n\nFolders: <count>\n\nThe disk space is freed when it has finished."
        vars = { count = p.started }
    else
        key, outcome = "setup_leftover_trash_partial", p.started > 0 and "partial" or "failed"
        fallback = "The background cleanup could be started for <started> of <count> folders.\n\nNot started (still on disk and using space):\n<folders>\n\nSTEMwerk does not retry automatically. It asks again the next time Setup starts if these folders are still there. They can also be removed manually."
        vars = { started = p.started, count = p.count, folders = table.concat(p.notStarted, "\n") }
    end
    if fallbackOnly then
        return (fallback:gsub("<([%w_]+)>", function(k) return tostring(vars[k] or "-") end)), outcome
    end
    return setupDeleteText(key, fallback, vars), outcome
end

-- Consent granted: revalidate the EXACT consented set, then launch the H3 guarded background
-- delete once per folder. A changed, missing or newly unsafe folder fails closed: nothing is
-- launched and nothing is substituted. Returns "started" | "partial" | "failed" | "unknown" | "changed".
function setupLeftoverTrashCleanup(runtime, consented, context, mayLaunch)
    context = setupLeftoverTrashContext(context)
    local okPending, current = pcall(function() return setupLeftoverTrashPending(runtime) end)
    if not okPending then
        pcall(function() appendDeleteAudit("Leftover-trash check failed: " .. tostring(current)) end)
        current = nil
    end
    local okSame, same = false, false
    if current and #consented > 0 then
        okSame, same = pcall(function() return setupLeftoverTrashSameSet(consented, current) end)
        if not okSame then
            pcall(function() appendDeleteAudit("Leftover-trash check failed: " .. tostring(same)) end)
            same = false
        end
    end
    if not current or #consented == 0 or not same then
        pcall(function() appendDeleteAudit("Leftover-trash cleanup refused: the set changed (or its job state could not be verified) after consent; nothing was removed") end)
        setupLeftoverTrashReportSafe(setupText("setup_leftover_trash_changed",
            "The leftover folders changed or could not be verified after you were asked, so nothing was removed.\n\nIf leftover folders are still there, STEMwerk asks again the next time Setup starts."), true, context)
        return "changed"
    end
    local progress = { started = 0, count = #current, notStarted = {}, unknown = {}, notAttempted = {} }
    context.progress = progress
    local notStarted, unknown, notAttempted = progress.notStarted, progress.unknown, progress.notAttempted
    for idx, item in ipairs(current) do
        pcall(function() appendDeleteAudit("Leftover-trash cleanup requested kind=" .. item.kind .. " path=" .. item.path) end)
        if mayLaunch and not mayLaunch() then
            for rest = idx, #current do notAttempted[#notAttempted + 1] = current[rest].path end
            break
        end
        local task = SetupOperations and SetupOperations.newCleanup(item, context)
        local callOk, ok, rc, launchOutcome = pcall(function() return setupStartTrashDelete(item.kind, item.path, task) end)
        if task and not task.dispatchAttempted then
            SetupOperations.launched(task, callOk and ok, callOk and launchOutcome or "unknown")
        end
        local confirmedStarted = callOk and ok == true and (launchOutcome == nil or launchOutcome == "started")
        local confirmedNotStarted = callOk and ok == false and launchOutcome == "not_started"
        if not confirmedStarted and not confirmedNotStarted then
            pcall(function() appendDeleteAudit("Leftover-trash launch outcome unknown: " .. tostring(callOk and rc or ok) .. " path=" .. item.path) end)
            unknown[#unknown + 1] = item.path
            for rest = idx + 1, #current do
                notAttempted[#notAttempted + 1] = current[rest].path
            end
            break
        elseif ok then
            progress.started = progress.started + 1
            pcall(function() appendDeleteAudit("Leftover-trash background cleanup started path=" .. item.path) end)
        else
            notStarted[#notStarted + 1] = item.path
            pcall(function() appendDeleteAudit("Leftover-trash background cleanup could not be started rc=" .. tostring(rc) .. " path=" .. item.path) end)
        end
    end
    local text, outcome = setupLeftoverTrashOutcomeText(progress)
    setupLeftoverTrashReportSafe(text, outcome ~= "started", context)
    return outcome
end

-- The question itself (consent, then the guarded cleanup). Only called with a non-empty set of pending folders that
-- the user has not refused. A No is remembered; a Yes authorizes only what the cleanup re-validates now and is
-- never stored (a failed or partial cleanup is therefore offered again at the next Setup start).
function setupLeftoverTrashAsk(runtime, set, lease, measured)
    local context = measured and measured.context or setupLeftoverTrashContext()
    local kb
    if measured then kb = measured.kb else kb = setupLeftoverTrashMeasureKb(set) end
    local size = kb and setupLeftoverTrashFormatKb(kb)
        or setupText("setup_leftover_trash_size_unknown", "unknown (could not be measured quickly)")
    local body = setupDeleteText("setup_leftover_trash_prompt",
        "STEMwerk found leftover folders from interrupted Delete models or Delete runtime actions of an older version.\n\nFolders: <count>\nDisk space used: <size>\n\nLocation:\n<folders>\n\nSTEMwerk does not use these folders. Removing them is optional and only frees disk space. Nothing is removed unless you answer Yes.\n\nRemove them now? The removal runs in the background.",
        { count = #set, size = size, folders = setupLeftoverTrashFolderList(set) })
    appendDeleteAudit("Leftover-trash offered count=" .. #set .. " size_kb=" .. tostring(kb or "unknown"))
    local function reportChanged(detail)
        local text = setupText("setup_leftover_trash_changed",
            "The leftover folders changed or could not be verified after you were asked, so nothing was removed.\n\nIf leftover folders are still there, STEMwerk asks again the next time Setup starts.")
        if detail then text = text .. "\n\nCleanup check failed: " .. tostring(detail) end
        setupLeftoverTrashReportSafe(text, true, context)
    end
    local function acceptLeftoverTrash()
        if not setupLeftoverTrashOwnsUi(context) or not setupLeftoverTrashReleaseLease(lease, true) then
            pcall(function() appendDeleteAudit("Leftover-trash cleanup refused: busy lease expired, replaced, or could not be released; nothing was removed") end)
            reportChanged()
            return "changed"
        end
        appendDeleteAudit("Leftover-trash cleanup consent given count=" .. #set)
        return setupLeftoverTrashCleanup(runtime, set, context, function()
            return setupLeftoverTrashOwnsUi(context) and setupLeftoverTrashMayLaunch(lease)
        end)
    end
    local function declineLeftoverTrash()
        setupLeftoverTrashReleaseLease(lease, false)
        -- Saving No does not depend on successful release or on optional diagnostics.
        setupLeftoverTrashRememberRefusal(set)
        pcall(function() appendDeleteAudit("Leftover-trash cleanup declined count=" .. #set) end)
        return "declined"
    end
    local function acceptSafe()
        local ok, result = pcall(acceptLeftoverTrash)
        if ok then return result end
        pcall(function() appendDeleteAudit("Leftover-trash check failed: " .. tostring(result)) end)
        if context.progress then
            -- Preserve established outcomes even if translation/presentation itself failed.
            local text = setupLeftoverTrashOutcomeText(context.progress, true)
            setupLeftoverTrashReportSafe(text .. "\n\nCleanup check failed: " .. tostring(result), true, context)
        else
            reportChanged(result)
        end
        return "error"
    end
    if context.menu and setupLeftoverTrashOwnsUi(context) and setupOpenConfirmModal then
        local opened = setupOpenConfirmModal(context.menu, {
            id = "leftover-trash", kind = "leftover-trash", title = "STEMwerk Setup", body = body,
            buttons = {
                { id = "yes", label = setupText("yes", "Yes"), role = "confirm" },
                { id = "no", label = setupText("no", "No"), role = "cancel" },
            },
            onConfirm = acceptSafe,
            onCancel = function()
                local ok, err = pcall(declineLeftoverTrash)
                if not ok then
                    local logOk = pcall(function() appendDeleteAudit("Leftover-trash check failed: " .. tostring(err)) end)
                    if setupLeftoverTrashCanReport(context) then
                        local suffix = logOk and "" or " (audit log unavailable)"
                        context.menu.noticeText = "Could not save refusal: " .. tostring(err) .. suffix
                        context.menu.noticeUntil = os.time() + 8
                    end
                end
            end,
        })
        if opened then return "modal" end
        setupLeftoverTrashReleaseLease(lease, false)
        return "busy"
    end
    if not setupLeftoverTrashOwnsUi(context) then return "busy" end
    local answer = msgBox("STEMwerk Setup", body, 4)
    if answer == 6 then return acceptSafe() end
    return declineLeftoverTrash()
end

function setupLeftoverTrashOfferInner(runtime, options)
    local set, activeCount, inventory = setupLeftoverTrashPending(runtime)
    if not set then
        appendDeleteAudit("Leftover-trash job state could not be determined (" .. tostring(activeCount) .. "): no question, nothing launched")
        return "unknown"
    end
    if #set == 0 then
        if activeCount > 0 then
            if SETUP_MENU and SetupOperations then
                SetupOperations.observeActive(SETUP_MENU, inventory)
            end
            appendDeleteAudit("Leftover-trash cleanup is still running for " .. activeCount .. " folder(s): no question, no second job")
            return "active"
        end
        return "none"
    end
    if setupLeftoverTrashIsRefused(set) then return "refused" end
    local lease = setupLeftoverTrashAcquireLease()
    if not lease then return "busy" end
    if SETUP_MENU and SetupOperations then
        local ok, outcome = pcall(SetupOperations.measure, runtime, set, lease, inventory)
        if not ok or outcome ~= "measuring" then setupLeftoverTrashReleaseLease(lease, false) end
        if not ok then error(outcome, 0) end
        return outcome
    end
    local measured = options and options.skipMeasurement and { context = setupLeftoverTrashContext() } or nil
    local ok, outcome = pcall(setupLeftoverTrashAsk, runtime, set, lease, measured)
    if outcome ~= "modal" then setupLeftoverTrashReleaseLease(lease, false) end
    if not ok then error(outcome, 0) end
    return outcome
end

-- Setup start (Linux and macOS): the single entry point. Existing-runtime menus use
-- U1b asynchronous measurement; pre-window first-run consent deliberately skips measurement. No leftovers means no ownership writes or prompt. Failures never retry cleanup.
function setupLeftoverTrashOffer(runtime, options)
    if OS ~= "Linux" and OS ~= "macOS" then return "unsupported" end
    local ok, result = pcall(setupLeftoverTrashOfferInner, runtime, options)
    if not ok then
        pcall(function() appendDeleteAudit("Leftover-trash check failed: " .. tostring(result)) end)
        return "error"
    end
    return result
end

-- U1b: task observation is part of the owned menu tick, never another defer chain.
-- Diagnostic directories are allocated atomically by mktemp under HOME. They carry
-- no consent; keeping them after close is safe, and late writers cannot find a new owner.
do
SetupOperations = {}
    local O = SetupOperations

function O.python(runtime)
    local path = runtime and (runtime.venvPython or (runtime.base and runtime.base .. "/.venv/bin/python")) or ""
    return fileExists(path) and path or ""
end

-- Runtime deletion moves its interpreter too. Resolve the base executable before
-- that move; an unavailable interpreter leaves the legacy guarded launch intact.
function O.captureMovedPython(runtime, source, destination)
    local candidate = O.python(runtime)
    if candidate == "" then return "" end
    local arg = setupDeleteExecArg(candidate)
    local code = setupDeleteExecArg("import os,sys;print(os.path.realpath(sys._base_executable))")
    local ok, rc, out = pcall(exec, arg .. " -I -S -B -c " .. code, 1000)
    local resolved = ok and rc == 0 and tostring(out):match("^(/[^\r\n]+)\n?$")
    if resolved and setupDeleteExecArg(resolved) then candidate = resolved end
    if candidate:sub(1, #source + 1) == source .. "/" then
        return destination .. candidate:sub(#source + 1)
    end
    return candidate
end

function O.workerSource()
    return [==[
# Embedded in Setup_Internal.lua; executed by the existing runtime's isolated Python.
import errno
import fcntl
import json
import math
import os
import re
import secrets
import select
import signal
import stat
import subprocess
import sys
import time

WORK_SECONDS = 6.0
GROUP_SECONDS = 8.0
CLEANUP_RETENTION = 600.0
STEP = 0.05
VERSION = 2
PREFIX = ".stemwerk-setup-"
FILES = {
    "measure": {"owner", "lock", "tmp", "sizes", "result"},
    "cleanup": {"owner", "lock", "start-tmp", "running", "tmp", "result"},
}
NOFOLLOW = os.O_NOFOLLOW
DIRECTORY = os.O_DIRECTORY
def terminate_measurement_group(group, sig):
    if os.getpgrp() != group or os.getsid(0) != group:
        raise RuntimeError("measurement group is not owned by this caller")
    os.killpg(group, sig)


home, mode = sys.argv[1:3]
if mode not in FILES or not os.path.isabs(home) or os.path.normpath(home) != home or home in ("/", "//"):
    raise SystemExit(1)
# Native Linux ExecProcess closes stdin. Reserve missing stdio before any internal
# descriptor can occupy 0..2 and later be overwritten by daemon redirection.
for fd in (0, 1, 2):
    try:
        os.fstat(fd)
    except OSError as exc:
        if exc.errno != errno.EBADF:
            raise
        null = os.open(os.devnull, os.O_RDWR)
        try:
            if null == fd:
                os.set_inheritable(fd, True)
            else:
                os.dup2(null, fd)
        finally:
            if null != fd:
                os.close(null)
homefd = os.open(home, os.O_RDONLY | DIRECTORY | NOFOLLOW)


def regular(fd, name):
    s = os.stat(name, dir_fd=fd, follow_symlinks=False)
    return stat.S_ISREG(s.st_mode) and s.st_uid == os.getuid() and s.st_nlink == 1


def reclaim(name, minimum_age):
    # A durable retired name binds directory identity even if a crash removes owner/lock.
    retired = re.fullmatch(r"\.stemwerk-setup-retired\.(measure|cleanup)\.([0-9a-f]+)\.([0-9a-f]+)\.([0-9a-f]+)\.([0-9a-f]{16})", name)
    normal = re.fullmatch(r"\.stemwerk-setup-(measure|cleanup)\.([0-9a-f]{16})", name)
    if not retired and not normal:
        return False
    d = lock = None
    try:
        d = os.open(name, os.O_RDONLY | DIRECTORY | NOFOLLOW, dir_fd=homefd)
        ident = os.fstat(d)
        if ident.st_uid != os.getuid() or stat.S_IMODE(ident.st_mode) != 0o700:
            return False
        kind = (retired or normal).group(1)
        if retired:
            expected = tuple(int(retired.group(i), 16) for i in (2, 3, 4))
            if expected != (ident.st_dev, ident.st_ino, ident.st_uid):
                return False
        else:
            if not regular(d, "owner") or not regular(d, "lock"):
                return False
        if "lock" in os.listdir(d):
            if not regular(d, "lock"):
                return False
            lock = os.open("lock", os.O_RDWR | NOFOLLOW, dir_fd=d)
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not retired:
            f = os.open("owner", os.O_RDONLY | NOFOLLOW, dir_fd=d)
            try:
                owner = json.loads(os.read(f, 4097))
            finally:
                os.close(f)
            if owner.get("version") != VERSION or owner.get("dir") != home + "/" + name or owner.get("kind") != kind or owner.get("uid") != os.getuid():
                return False
            created = owner.get("created")
            expires = owner.get("expires")
            if not isinstance(created, (int, float)) or not math.isfinite(created) or created <= 0:
                return False
            if not isinstance(expires, (int, float)) or not math.isfinite(expires) or expires <= 0:
                return False
            if minimum_age > 0 and time.monotonic() < expires:
                return False
        names = os.listdir(d)
        if not set(names).issubset(FILES[kind]) or not all(regular(d, n) for n in names):
            return False
        current = os.stat(name, dir_fd=homefd, follow_symlinks=False)
        if (current.st_dev, current.st_ino) != (ident.st_dev, ident.st_ino):
            return False
        if not retired:
            tombstone = ".stemwerk-setup-retired.%s.%x.%x.%x.%s" % (kind, ident.st_dev, ident.st_ino, ident.st_uid, normal.group(2))
            try:
                os.stat(tombstone, dir_fd=homefd, follow_symlinks=False)
                return False  # Never overwrite pre-existing or ambiguous retirement state.
            except FileNotFoundError:
                pass
            os.rename(name, tombstone, src_dir_fd=homefd, dst_dir_fd=homefd)
            name = tombstone
        # Only fixed regular diagnostic files; lock goes last. No recursive deletion.
        for n in sorted(FILES[kind] - {"lock"}) + ["lock"]:
            if n in names:
                try:
                    os.unlink(n, dir_fd=d)
                except FileNotFoundError:
                    pass  # Another collector can only retire the same fixed files.
        current = os.stat(name, dir_fd=homefd, follow_symlinks=False)
        if (current.st_dev, current.st_ino) != (ident.st_dev, ident.st_ino):
            return False
        os.rmdir(name, dir_fd=homefd)
        return True
    except (OSError, ValueError, TypeError, KeyError):
        return False
    finally:
        if lock is not None:
            os.close(lock)
        if d is not None:
            os.close(d)


# Restart recovery never adopts results. An inherited flock protects every live writer.
retired = 0
for entry in os.scandir(homefd):
    if entry.name.startswith(PREFIX):
        age = GROUP_SECONDS if entry.name.startswith(PREFIX + "measure.") else CLEANUP_RETENTION
        if reclaim(entry.name, age):
            retired += 1
            if retired >= 32:
                break

readpipe, writepipe = os.pipe()
pid = os.fork()
if pid:
    os.close(writepipe)
    os.close(homefd)
    deadline = time.monotonic() + (0.8 if mode == "measure" else 9.0)
    data = b""
    while b"\n" not in data and len(data) <= 65536:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([readpipe], [], [], remaining)[0]:
            raise SystemExit(1)
        chunk = os.read(readpipe, 65537 - len(data))
        if not chunk:
            raise SystemExit(1)
        data += chunk
    ack = json.loads(data)
    sys.stdout.write(ack[1])
    raise SystemExit(ack[0] if 0 <= ack[0] <= 255 else 1)

# Detached ownership is kernel-enforced: a private session/process group, never an external PID lookup.
os.close(readpipe)
os.setsid()
group = os.getpgrp()
null = os.open(os.devnull, os.O_RDWR)
for fd in (0, 1, 2):
    os.dup2(null, fd)
os.close(null)
started = time.monotonic()




def until(deadline):
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(STEP, remaining))


def notify(rc, text):
    try:
        os.write(writepipe, (json.dumps([rc, text]) + "\n").encode())
    except OSError:
        pass  # The UI may be gone; this never authorizes or retries an action.
    os.close(writepipe)


def retire_when_unlocked(deadline, minimum_age):
    until(deadline)
    for _ in range(40):
        if reclaim(name, minimum_age) or not os.path.exists(dirpath):
            return
        time.sleep(STEP)


# Arm the group bound before allocating artifacts or launching any descendant.
if mode == "measure":
    watchdog = os.fork()
    if watchdog == 0:
        os.close(writepipe)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        try:
            until(started + WORK_SECONDS)
            terminate_measurement_group(group, signal.SIGTERM)
            until(started + GROUP_SECONDS)
        finally:
            terminate_measurement_group(group, signal.SIGKILL)
            os._exit(1)

created_here = False
dfd = lockfd = None
try:
    for attempt in range(16):
        name = PREFIX + mode + "." + secrets.token_hex(8)
        try:
            os.mkdir(name, 0o700, dir_fd=homefd)
            created_here = True
            break
        except FileExistsError:
            continue
    else:
        raise SystemExit(1)
    dirpath = home + "/" + name
    dfd = os.open(name, os.O_RDONLY | DIRECTORY | NOFOLLOW, dir_fd=homefd)
    lockfd = os.open("lock", os.O_RDWR | os.O_CREAT | os.O_EXCL | NOFOLLOW, 0o600, dir_fd=dfd)
    fcntl.flock(lockfd, fcntl.LOCK_EX)
    f = os.open("owner", os.O_WRONLY | os.O_CREAT | os.O_EXCL | NOFOLLOW, 0o600, dir_fd=dfd)
    try:
        payload = json.dumps(dict(version=VERSION, dir=dirpath, kind=mode, uid=os.getuid(), created=time.time(), group=group, expires=started + (GROUP_SECONDS if mode == "measure" else CLEANUP_RETENTION))).encode()
        if os.write(f, payload) != len(payload):
            raise OSError("short artifact-owner write")
    finally:
        os.close(f)
except BaseException:
    # Only this invocation's just-created construction files; no writer has started.
    try:
        if created_here:
            if dfd is not None:
                for item in FILES[mode]:
                    try:
                        if regular(dfd, item):
                            os.unlink(item, dir_fd=dfd)
                    except FileNotFoundError:
                        pass
            os.rmdir(name, dir_fd=homefd)
    except OSError:
        pass  # Filesystem failures cannot justify broader deletion.
    raise

if mode == "measure":
    # Reaper termination cannot remove the deadline. The watchdog is itself a member
    # of the group it signals: while it lives, that group id cannot belong to anyone else.
    try:
        janitor = os.fork()
    except BaseException:
        os.close(lockfd)
        reclaim(name, 0)
        notify(1, "")
        os._exit(1)
    if janitor == 0:
        os.close(writepipe)
        os.close(lockfd)
        os.close(dfd)
        os.setsid()
        try:
            retire_when_unlocked(started + GROUP_SECONDS + STEP, 0)
        finally:
            os._exit(0)
    notify(0, dirpath + "\n")
    try:
        p1, p2, *targets = sys.argv[3:]
        # Same nonrecursive inventory and recursive du as v1, inside the bounded group.
        script = ('p1=$1; p2=$2; shift 2; inventory() { printf "INVENTORY\\n"; '
                  'for f in "$p1"/models-* "$p2"/runtime-*; do '
                  'case "$f" in *[[:cntrl:]]*) continue;; esac; '
                  'if [ -d "$f" ] && [ ! -L "$f" ]; then QUOTING_STYLE=literal ls -di -- "$f" 2>/dev/null; fi; '
                  'done; printf "END\\n"; }; inventory; '
                  'du -sk -- "$@" > sizes 2>/dev/null; r=$?; printf "SIZE\\n%s\\n" "$r"; '
                  'cat sizes; printf "END\\n"; inventory')
        os.fchdir(dfd)
        with open("tmp", "w") as out:
            out.write("U1B-MEASURE\n" + dirpath + "\n")
            out.flush()
            subprocess.run(["/bin/sh", "-c", script, "sh", p1, p2, *targets], stdout=out, stderr=subprocess.DEVNULL, pass_fds=(lockfd,), check=False)
        os.rename("tmp", "result", src_dir_fd=dfd, dst_dir_fd=dfd)
    finally:
        os._exit(0)  # Watchdog owns residual descendants; janitor owns ephemeral artifacts.

# Cleanup is never timed out or signalled. Only its diagnostic directory is retained.
try:
    target, audit, kind, script = sys.argv[3:]
    proc = subprocess.Popen(["/bin/sh", "-c", script, "sh", target, audit, kind, dirpath], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, pass_fds=(lockfd,))
    output, _ = proc.communicate()
    notify(proc.returncode, output.decode("utf-8", errors="replace"))
except BaseException:
    try:
        notify(1, "")
    except OSError:
        pass
finally:
    os.close(lockfd)
    os.close(dfd)
# The shell's detached deletion subshell inherits the lock. Never retire active evidence.
while True:
    try:
        probe = os.open(dirpath + "/lock", os.O_RDWR | NOFOLLOW)
        try:
            fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        finally:
            os.close(probe)
    except BlockingIOError:
        time.sleep(STEP)
    except OSError:
        os._exit(0)
retire_when_unlocked(time.monotonic() + CLEANUP_RETENTION, 0)
os._exit(0)
]==]
end

function O.workerCode()
    -- Encode the readable constant only to cross ExecProcess's quote-only argv parser.
    local hex = O.workerSource():gsub(".", function(c) return string.format("%02x", c:byte()) end)
    return 'exec(bytes.fromhex("' .. hex .. '")) # STEMWERK_SETUP_WORKER_V2'
end

function O.now()
    if reaper and reaper.time_precise then return reaper.time_precise() end
    return os.time()
end

function O.owns(task)
    return not task.abandoned and setupLeftoverTrashOwnsUi(task.owner)
end

function O.newTask(kind, context)
    local m = context.menu
    if not m or not setupLeftoverTrashOwnsUi(context) then return nil end
    m.setupTasks = m.setupTasks or {}
    -- Bound per-frame observation work and retained UI state.
    if #m.setupTasks >= 32 then return nil end
    local task = { identity = {}, kind = kind, owner = context, state = "pending", startedAt = O.now() }
    task.id = tostring(m.generation) .. ":" .. tostring(#m.setupTasks + 1)
    m.setupTasks[#m.setupTasks + 1] = task
    return task
end

function O.read(path)
    local f = io.open(path, "rb")
    if not f then return nil end
    local ok, text = pcall(function() return f:read(65537) end)
    pcall(function() f:close() end)
    if not ok or not text or #text > 65536 then return false end
    return text
end

function O.cancel(task)
    if task.kind ~= "measure" or task.settled then return end
    task.settled, task.state = true, "cancelled"
    setupLeftoverTrashReleaseLease(task.lease, false)
end

function O.invalidate(m)
    for _, task in ipairs(m.setupTasks or {}) do
        O.cancel(task)
        task.abandoned = true
    end
end

function O.inventory(text, expected)
    local found = {}
    for line in text:gmatch("[^\n]+") do
        local inode, path = line:match("^%s*(%d+) (/.+)$")
        if not inode then return false end
        local parent, leaf = path:match("^(.*)/([^/]+)$")
        local kind = parent and parent:match("/state/model%-trash$") and "models"
            or parent and parent:match("/%.stemwerk%-runtime%-trash$") and "runtime"
        if kind then
            local pattern = "^" .. kind .. "%-%d%d%d%d%d%d%d%d%-%d%d%d%d%d%d"
            if leaf:match(pattern .. "$") or leaf:match(pattern .. "%-%d+$") then
                found[#found + 1] = { path = path, kind = kind, inode = inode }
            end
        end
    end
    table.sort(found, function(a,b) return a.path < b.path end)
    return setupLeftoverTrashSameSet(expected, found)
end

function O.measureResult(task, text)
    if type(text) ~= "string" then return nil, false end
    local id, before, rc, sizes, after = text:match("^U1B%-MEASURE\n([^\n]+)\nINVENTORY\n(.-)END\nSIZE\n(%d+)\n(.-)END\nINVENTORY\n(.-)END\n$")
    if not id or id ~= task.dir then return nil, false end
    if not O.inventory(before, task.inventory) or not O.inventory(after, task.inventory) then return nil, true end
    if rc ~= "0" then return nil, false end
    return setupLeftoverTrashParseKb(task.set, sizes), false
end

function O.finishMeasure(task, text, timedOut)
    if task.settled or not O.owns(task) then return end
    task.settled = true -- consume before formatting, modal callbacks, or any possible reentry
    local kb, changed = O.measureResult(task, text)
    local m = task.owner.menu
    -- An unrelated modal on the same menu cannot be replaced by this result.
    if m.confirmModal ~= task.modal then
        task.state = "cancelled"
        setupLeftoverTrashReleaseLease(task.lease, false)
        return
    end
    m.confirmModal = nil
    if changed then
        task.state = "failed"
        setupLeftoverTrashReleaseLease(task.lease, false)
        setupLeftoverTrashReportSafe(setupText("setup_leftover_trash_changed", "The leftover folders changed; nothing was removed."), true, task.owner)
        return
    end
    task.state = timedOut and "outcome_unknown" or "awaiting_consent"
    local ok, result = pcall(setupLeftoverTrashAsk, task.runtime, task.set, task.lease, { kb = kb, context = task.owner })
    if ok and result == "modal" and O.owns(task) and m.confirmModal and m.confirmModal.id == "leftover-trash" then
        m.confirmModal.measurementTask = task
        if task.missingPython then
            m.confirmModal.body = m.confirmModal.body .. "\n\n" .. setupText("setup_task_python_unavailable", "Runtime Python is unavailable, so the size could not be measured. No cleanup has been started.")
        end
    end
    if not ok or result ~= "modal" then
        setupLeftoverTrashReleaseLease(task.lease, false)
        task.state = "failed"
        pcall(function() appendDeleteAudit("Measurement consent presentation failed: " .. tostring(result)) end)
        setupLeftoverTrashReportSafe(setupText("setup_task_outcome_unknown", "Outcome unknown. No automatic retry."), true, task.owner)
    end
end

function O.measure(runtime, set, lease, inventory)
    local context = setupLeftoverTrashContext()
    local task = O.newTask("measure", context)
    if not task then return "busy" end
    task.set, task.inventory, task.runtime, task.lease = {}, {}, runtime, lease
    -- Freeze each identity; neither caller mutation nor display state changes the request.
    for _, item in ipairs(set) do task.set[#task.set+1] = {path=item.path, kind=item.kind, inode=item.inode} end
    for _, item in ipairs(inventory or set) do task.inventory[#task.inventory+1] = {path=item.path, kind=item.kind, inode=item.inode} end
    task.deadline = O.now() + 6
    local locations = setupLeftoverTrashLocations(runtime)
    local args = { setupDeleteExecArg(getHome()), setupDeleteExecArg(locations[1].parent), setupDeleteExecArg(locations[2].parent) }
    for _, item in ipairs(task.set) do args[#args+1] = setupDeleteExecArg(item.path) end
    if #args ~= 3 + #set then O.cancel(task); return "error" end
    -- The existing runtime provides portable POSIX process groups and inherited locks.
    -- Code is constant; validated paths remain argv. No new production module is installed.
    local pythonArg, codeArg = setupDeleteExecArg(O.python(runtime)), setupDeleteExecArg(O.workerCode())
    if not codeArg then O.cancel(task); return "error" end
    task.state = "measuring"
    local opened = setupOpenConfirmModal(context.menu, {
        id = "leftover-trash-measure", kind = "leftover-trash-measure", title = "STEMwerk Setup",
        body = setupText("setup_task_measuring", "Measuring leftover folders… No files are changed. The read-only worker has a time limit. Cancel discards its result."),
        buttons = {{ id = "cancel", label = setupText("cancel", "Cancel"), role = "cancel" }},
        onCancel = function() O.cancel(task) end,
    })
    if not opened then O.cancel(task); return "busy" end
    task.modal = context.menu.confirmModal
    if not pythonArg then
        task.missingPython = true
        O.finishMeasure(task, false, true)
        return "measuring"
    end
    local ok, rc, out = pcall(exec, pythonArg .. " -I -S -B -c " .. codeArg .. " " .. args[1] .. " measure " .. table.concat(args, " ", 2), 1000)
    local dir = ok and rc == 0 and tostring(out):match("^([^\n]+)\n?$")
    local prefix = getHome() .. "/.stemwerk-setup-measure."
    if dir and dir:sub(1,#prefix) == prefix and dir:sub(#prefix+1):match("^%w+$") then
        task.dir = dir
    else
        O.finishMeasure(task, false, true)
    end
    return "measuring"
end

function O.newCleanup(item, context)
    local task = O.newTask("cleanup", context)
    if not task then return nil end
    task.path, task.targetKind, task.inode = item.path, item.kind, item.inode
    task.deadline = O.now() + 600
    local m = context.menu
    for _, choice in ipairs(m.choices) do if choice.id == "task-status" then return task end end
    table.insert(m.choices, #m.choices, {id="task-status", accent={0.22,0.62,0.70}})
    return task
end

function O.observeActive(m, set)
    local context = setupLeftoverTrashContext()
    if context.menu ~= m then return end
    for _, item in ipairs(set or {}) do
        local task = O.newCleanup(item, context)
        if task then
            task.kind, task.state, task.settled = "cleanup_observation", "running", true
        end
    end
    O.showStatus(m)
end

function O.launched(task, acknowledged, outcome, out)
    if not task or task.settled then return end
    task.launchOutcome = outcome
    task.state = outcome == "started" and acknowledged == true and "dispatch_confirmed"
        or outcome == "not_started" and "failed" or "outcome_unknown"
    local dir = tostring(out or ""):match("^U1B%-JOB\n([^\n]+)\n$")
    local prefix = getHome() .. "/.stemwerk-setup-cleanup."
    if dir and dir:sub(1,#prefix) == prefix and dir:sub(#prefix+1):match("^%w+$") then task.dir = dir end
    if outcome == "not_started" then task.settled = true end
end

function O.pollCleanup(task)
    if O.now() >= task.deadline then
        task.settled, task.state = true, "outcome_unknown"
        return
    end
    if not task.dir then
        task.settled, task.state = true, "outcome_unknown"
        return
    end
    local text = O.read(task.dir .. "/result")
    if text == nil then
        local running = O.read(task.dir .. "/running")
        if not O.owns(task) then return end
        if running == "U1B-CLEANUP\n" .. task.dir .. "\n" .. task.targetKind .. "\n" .. task.path .. "\n" then
            -- A job-specific start record establishes that work began; it does not
            -- prove current process liveness. Keep dispatch confirmed without live evidence.
            task.observedStart = true
        elseif running ~= nil then
            task.settled, task.state = true, "outcome_unknown"
        end
        return
    end
    local id, kind, path, inode, rc, removed
    if type(text) == "string" then
        id, kind, path, inode, rc, removed = text:match(
            "^U1B%-CLEANUP\n([^\n]+)\n([^\n]+)\n([^\n]+)\n(%d+)\n(%d+)\n([01])\n$")
    end
    if not O.owns(task) then return end
    task.settled = true
    if not id or id ~= task.dir or kind ~= task.targetKind or path ~= task.path or (task.inode and inode ~= task.inode) then
        task.state = "outcome_unknown"
    elseif rc == "0" and removed == "1" then
        task.state = "completed_successfully"
    else
        task.state = "failed"
    end
end

function O.statusText(m)
    local lines = {setupText("setup_task_cleanup_note", "Dispatched cleanup cannot be cancelled here. No operation is retried automatically.")}
    for _, task in ipairs(m.setupTasks or {}) do
        if (task.kind == "cleanup" or task.kind == "cleanup_observation") and O.owns(task) then
            local activity = not task.settled and task.state == "dispatch_confirmed" and (" " .. ({"|", "/", "-", "\\"})[math.floor(O.now()*4)%4+1]) or ""
            lines[#lines+1] = "\n" .. task.path .. "\n" .. setupText("setup_task_" .. task.state, task.state) .. activity
        end
    end
    return table.concat(lines, "\n")
end

function O.showStatus(m)
    if SETUP_MENU ~= m or m.closed then return false end
    local opened = setupOpenConfirmModal(m, {
        id="setup-task-status", title="STEMwerk Setup", body=O.statusText(m),
        buttons={{id="close",label=setupText("close","Close"),role="cancel"}},
    })
    if opened then m.taskStatusModal = m.confirmModal end
    return opened
end

function O.present(m)
    if m.closed or SETUP_MENU ~= m then return end
    if m.taskStatusModal and m.confirmModal == m.taskStatusModal then
        m.taskStatusModal.body = O.statusText(m)
    end
    for _, task in ipairs(m.setupTasks or {}) do
        if task.kind == "measure" and not task.settled and m.confirmModal == task.modal then
            task.modal.body = setupText("setup_task_measuring", "Measuring leftover folders… No files are changed. The read-only worker has a time limit. Cancel discards its result.")
                .. " " .. ({"|", "/", "-", "\\"})[math.floor(O.now()*4)%4+1]
        elseif task.kind == "cleanup" and O.owns(task) then
            local context = task.owner
            if context.resultModal and m.confirmModal == context.resultModal then
                context.statusBase = context.statusBase or context.resultModal.body
                context.resultModal.body = context.statusBase .. "\n\n" .. O.statusText(m)
            end
        end
    end
end

function O.poll(m)
    if m.closed or SETUP_MENU ~= m or m.pollingSetupTasks then return end
    m.pollingSetupTasks = true
    local tasks = m.setupTasks or {}
    for _ = 1, math.min(4, #tasks) do
        m.setupTaskCursor = (m.setupTaskCursor or 0) % #tasks + 1
        local task = tasks[m.setupTaskCursor]
        if O.owns(task) and not task.settled then
            local ok, err = pcall(function()
                if task.kind == "measure" then
                    -- Deadline takes precedence over even a late, valid record.
                    if O.now() >= task.deadline then O.finishMeasure(task)
                    else
                        local text = task.dir and O.read(task.dir .. "/result")
                        if text ~= nil then O.finishMeasure(task, text, false) end
                    end
                elseif O.pollCleanup then O.pollCleanup(task) end
            end)
            if not ok then
                task.settled, task.state = true, "outcome_unknown"
                if task.kind == "measure" then
                    setupLeftoverTrashReleaseLease(task.lease, false)
                    if m.confirmModal == task.modal then m.confirmModal = nil end
                end
                pcall(function() appendDeleteAudit("Setup task observation failed: " .. tostring(err)) end)
            end
        end
    end
    pcall(O.present, m)
    m.pollingSetupTasks = false
end
end

local function clearTransientSetupState(runtime)
    local stateFile = runtime.runtimeState .. PATH_SEP .. "bootstrap.env"
    local pidFile = runtime.runtimeState .. PATH_SEP .. "bootstrap.pid"
    local capFile = runtime.runtimeState .. PATH_SEP .. "capabilities.env"
    local guardPath = PATH_HELPER.getBootstrapGuardPath(runtime.runtimeState, PATH_SEP)
    os.remove(stateFile)
    os.remove(capFile)
    os.remove(pidFile)
    if guardPath and guardPath ~= "" then
        os.remove(guardPath)
    end
end

-- Pure decision, headlessly testable for the same reason as
-- deriveLinuxFinalPresentation: should the final window's log panel open
-- showing the TOP of the buffer (oldest lines first) instead of the bottom
-- (most recent, the panel's normal default)?
--
-- Linux Check-only windows open at the current result at the bottom. macOS
-- keeps its pre-2.3.1.1 contract: Check-only opens at the top, while live
-- setup still opens at the bottom. Windows uses a separate setup window and
-- must not inherit either branch through this shared helper.
function linuxLogPanelDefaultScrollToTop(checkVerdict)
    return OS == "macOS" and checkVerdict ~= nil
end

-- Verify-only path: fast file-existence checks only, no subprocess, no package import,
-- no io.popen. Opens the existing LINUX_SETUP window in pre-finalized mode so REAPER
-- never blocks. Heavy imports (torch, audio_separator) are intentionally skipped.
showDeferredFinalWindow = function(runtime, stateFile, logFile, finalMessage, finalSuccess, separatorScript, reuseWindow, checkVerdict)
    if not gfx then
        msgBox("STEMwerk Setup", table.concat(finalMessage or {}, "\n"), finalSuccess and 0 or 16)
        return
    end

    local pidFile = runtime.runtimeState .. PATH_SEP .. "bootstrap.pid"
    local capFile = runtime.runtimeState .. PATH_SEP .. "capabilities.env"
    if not reuseWindow then
        gfx.init(setupWindowTitle(setupUiLabel()), SETUP_MENU_DEFAULT_W, SETUP_MENU_DEFAULT_H, 0, 120, 80)
    end
    LINUX_SETUP = {
        runtime         = runtime,
        mode            = "final",
        separatorScript = separatorScript,
        stateFile       = stateFile,
        logFile         = logFile,
        pidFile         = pidFile,
        capFile         = capFile,
        helpFile        = (OS == "Linux") and (RAW_SCRIPT_DIR .. "STEMwerk_Linux_Setup_Guide.txt")
                          or "https://www.reaper.fm/userguide.php",
        launchCmd       = nil,
        launchPending   = false,
        spinnerIndex    = 1,
        finalized       = true,
        finalMessage    = finalMessage,
        finalSuccess    = finalSuccess == true,
        summaryText     = table.concat(finalMessage or {}, "\n"),
        checkVerdict    = checkVerdict,
        pidSeen         = false,
        startedAt       = os.time(),
        lastMouseCap    = 0,
        lastMouseWheel  = gfx.mouse_wheel or 0,
        fontScale       = getLinuxSetupFontScale(),
        -- math.huge clamps to the top on the first panel draw. The helper
        -- preserves the platform-specific Check-only initial position.
        logScroll       = linuxLogPanelDefaultScrollToTop(checkVerdict) and math.huge or 0,
        stepFillByIndex = {},
        lastStepIndex   = 4,
        lastProgressPct = 100,
        geometryRestored = false,
        windowGeometry  = captureLinuxWindowGeometry(),
    }
    reaper.defer(linuxSetupTick)
end

function reconcileCheckVerification(state, capState, readyState, verification, envJson, deviceNames, backend, backendReason, logFile)
    local adjustedErrors = {}
    for _, e in ipairs(verification.errors or {}) do
        adjustedErrors[#adjustedErrors + 1] = e
    end
    local function removeError(errKey)
        local kept = {}
        for _, e in ipairs(adjustedErrors) do
            if e ~= errKey then kept[#kept + 1] = e end
        end
        adjustedErrors = kept
    end
    local function hasError(errKey)
        for _, e in ipairs(adjustedErrors) do
            if e == errKey then return true end
        end
        return false
    end
    local function parseMajorMinor(ver)
        local maj, min = tostring(ver or ""):match("^(%d+)%.(%d+)")
        if not maj or not min then return nil, nil end
        return tonumber(maj), tonumber(min)
    end
    local function torchVersionPinnedCompatible(ver)
        local maj, min = parseMajorMinor(ver)
        if not maj or not min then return false end
        if maj < 2 then return true end
        if maj > 2 then return false end
        return min < 6
    end
    local function hasBootstrapRuntimeVerificationPass(path)
        if not path or path == "" or not fileExists(path) then return false end
        local f = io.open(path, "r")
        if not f then return false end
        local text = f:read("*a") or ""
        f:close()
        local pinnedRuntimeOk = text:find("Pinned runtime assertion passed", 1, true) ~= nil
            or text:find("Pinned torch assertion passed", 1, true) ~= nil
        return text:find("Runtime verification passed.", 1, true) ~= nil
            and pinnedRuntimeOk
    end
    local envTorchVersion = firstNonEmpty(envJsonValue(envJson, "torch_version"), envJsonValue(envJson, "torch"))
    local envTorchaudioVersion = firstNonEmpty(envJsonValue(envJson, "torchaudio_version"))
    local envTorchHip = firstNonEmpty(envJsonValue(envJson, "torch_hip"))
    local envCudaAvail = firstNonEmpty(envJsonValue(envJson, "cuda_available"))
    local envCudaCount = tonumber(firstNonEmpty(envJsonValue(envJson, "cuda_count"))) or 0
    local rocmPolicy = firstNonEmpty(state.TORCH_RUNTIME_POLICY)
    -- The installer writes this policy only after it has checked that the card works.
    local gpuSeen = tostring(deviceNames or "") ~= ""
    local canAcceptRocm7Torch210 = (
        backend == "rocm"
        and rocmPolicy == "rocm_gfx1201_allow_2_10_rocm7"
        and envTorchVersion:match("^2%.10%.")
        and envTorchaudioVersion:match("^2%.10%.")
        and envTorchHip ~= "" and envTorchHip ~= "null"
        and envCudaAvail == "true"
        and envCudaCount > 0
        and gpuSeen
    )
    if canAcceptRocm7Torch210 then
        removeError("torch_too_new_for_demucs")
        removeError("torch_runtime_unsupported")
        removeError("torch_runtime_probe_failed")
        removeError("torchaudio_missing_for_demucs")
    end
    local torchVersion = firstNonEmpty(verification.torchVersion, envTorchVersion)
    local torchaudioVersion = firstNonEmpty(verification.torchaudioVersion, envTorchaudioVersion)
    local bootstrapVerified = (
        trim(state.STATUS or "") == "ok"
        and hasBootstrapRuntimeVerificationPass(logFile)
    )
    local readyHealthy = readyStateIndicatesHealthyRuntime(readyState, capState)
    local mpsInformational = (
        trim(backendReason or "") == ""
        or trim(backendReason or "") == "mps_unavailable"
    )
    local hasHardImportFailures = (
        hasError("audio_separator_missing")
        or hasError("stemwerk_core_missing")
        or hasError("python_missing")
        or hasError("python_unusable")
        or hasError("python_unsupported")
        or hasError("ffmpeg_missing")
        or hasError("ffmpeg_unusable")
    )
    local canAcceptMacIntelCpuFallback = (
        OS == "macOS"
        and MAC_ARCH == "x86_64"
        and backend == "cpu"
        and mpsInformational
        and verification.pythonOk
        and verification.ffmpegOk
        and not hasHardImportFailures
        and torchVersionPinnedCompatible(torchVersion)
        and torchaudioVersion ~= ""
    )
    local canAcceptMacReadyHealthyState = (
        OS == "macOS"
        and readyHealthy
        and trim(capState.BOOTSTRAP_STATUS or "") ~= "failed"
        and verification.pythonOk
        and verification.ffmpegOk
        and not hasHardImportFailures
        and (
            trim(capState.VERIFICATION or "") == "ok"
            or trim(capState.STATUS or "") == "ok"
        )
    )
    if canAcceptMacIntelCpuFallback or bootstrapVerified then
        removeError("torch_too_new_for_demucs")
        removeError("torch_runtime_unsupported")
        removeError("torch_runtime_probe_failed")
        if torchaudioVersion ~= "" then
            removeError("torchaudio_missing_for_demucs")
        end
    end
    -- canAcceptMacReadyHealthyState is NOT applied to adjustedErrors: without
    -- same-invocation identity between the cached ready_to_go/capabilities
    -- snapshot and this current probe, cached "healthy" evidence may never
    -- remove, suppress, or downgrade a current negative probe result (e.g.
    -- torch_runtime_probe_failed). It is retained only below as disclosure
    -- provenance via usedCachedReadyStateFallback.
    local verifiedRuntimeOk = verification.pythonOk and verification.ffmpegOk and #adjustedErrors == 0
    local result = {
        adjustedErrors = adjustedErrors,
        verifiedRuntimeOk = verifiedRuntimeOk,
        runtimeDriftDetected = verifiedRuntimeOk and "no" or verification.runtimeDriftDetected,
        runtimeDriftReason = verifiedRuntimeOk and "" or verification.runtimeDriftReason,
        -- Disclosure only -- cached ready_to_go/capabilities looking healthy
        -- is surfaced as historical/cached provenance here, but (per the
        -- comment above) it never removes a current negative probe result,
        -- so this can never silently fold into an ordinary "current probe
        -- succeeded" verdict.
        usedCachedReadyStateFallback = canAcceptMacReadyHealthyState == true,
    }
    result.torchVersion = firstNonEmpty(torchVersion, envJsonValue(envJson, "torch_version"), envJsonValue(envJson, "torch"))
    result.torchaudioVersion = firstNonEmpty(torchaudioVersion, envJsonValue(envJson, "torchaudio_version"))
    result.torchvisionVersion = firstNonEmpty(state.TORCHVISION_VERSION, envJsonValue(envJson, "torchvision_version"))
    result.numpyVersion = firstNonEmpty(state.NUMPY_VERSION, envJsonValue(envJson, "numpy_version"))
    result.numbaVersion = firstNonEmpty(state.NUMBA_VERSION, envJsonValue(envJson, "numba_version"))
    result.llvmliteVersion = firstNonEmpty(state.LLVMLITE_VERSION, envJsonValue(envJson, "llvmlite_version"))
    result.audioSeparatorVersion = firstNonEmpty(state.AUDIO_SEPARATOR_VERSION, envJsonValue(envJson, "audio_separator_version"))
    result.onnxruntimeVersion = firstNonEmpty(state.ONNXRUNTIME_VERSION, envJsonValue(envJson, "onnxruntime_version"))
    result.cudaAvailable = firstNonEmpty(state.CUDA_AVAILABLE, envJsonValue(envJson, "cuda_available"))
    result.cudaCount = firstNonEmpty(state.CUDA_COUNT, envJsonValue(envJson, "cuda_count"))
    result.torchHip = firstNonEmpty(state.TORCH_HIP, envJsonValue(envJson, "torch_hip"))
    result.torchSupported = trim(verification.torchSupported or "")
    result.torchaudioPresent = trim(verification.torchaudioPresent or "")
    if verifiedRuntimeOk then
        if result.torchSupported == "" or result.torchSupported == "no" then
            result.torchSupported = "yes"
        end
        if result.torchaudioPresent == "" or result.torchaudioPresent == "no" then
            result.torchaudioPresent = "yes"
        end
    end
    result.runtimeVerifyDetail = trim(state.RUNTIME_VERIFY_DETAIL or "")
    if verifiedRuntimeOk then
        result.runtimeVerifyDetail = "ok"
    elseif result.runtimeVerifyDetail == "" then
        -- A current failure's exact reason must survive here too -- cached
        -- ready-state health (canAcceptMacReadyHealthyState) must never
        -- replace it with a vague "not_checked".
        result.runtimeVerifyDetail = table.concat(adjustedErrors, ";")
    end
    return result
end

-- Builds the verify-only final message (the same text used for both the
-- final-window display and Copy Summary -- there is only one text, so they
-- can never disagree). When the run is not fully OK, every reason
-- contributing to that -- including adjusted/current-evidence failures that
-- the 5 basic file/dir checks below don't capture on their own (e.g. an
-- unsupported Torch runtime with every file/path check still [OK]) -- must
-- be visible here. A bare "one or more checks failed" with only [OK] rows
-- underneath it is exactly the bug this closes.
function buildCheckOnlyFinalMessage(checks, allOk, verdict, backend, drumsepStatus, dksSupported, normalStemsSupported, readyClassification)
    verdict = verdict or {}
    local finalMessage = {}
    local allBasicChecksOk = true
    for _, c in ipairs(checks or {}) do
        if not c.ok then allBasicChecksOk = false end
    end
    -- A Check-only run where every basic file/dir check passed and the ONLY
    -- unresolved condition is that the Torch runtime probe itself could not
    -- complete (verdict.notProvenOnly) is truthfully different from a
    -- genuine current failure: nothing was actually found broken,
    -- verification was simply incomplete. Claiming "one or more checks
    -- failed" / recommending Repair for that case is exactly the
    -- false-failure-claim this closes -- see isNotProvenOnlyErrorSet.
    -- deriveLinuxFinalPresentation is the same shared mapping the visible
    -- final window (buildLinuxFinalRows/linuxDrawFinal) renders from, so
    -- this text and the drawn UI can never disagree.
    local presentation = deriveLinuxFinalPresentation(allOk, allBasicChecksOk, verdict)
    if presentation.state == "ok" then
        finalMessage[#finalMessage + 1] = "Verify only: runtime checks passed."
        finalMessage[#finalMessage + 1] = "No files or settings were changed."
    elseif presentation.state == "not_proven" then
        finalMessage[#finalMessage + 1] = "Verify only: setup verification was incomplete."
        finalMessage[#finalMessage + 1] = "Torch runtime could not be re-verified during this Check."
    else
        finalMessage[#finalMessage + 1] = "Verify only: one or more checks failed."
        finalMessage[#finalMessage + 1] = "Run Repair / rerun setup to fix the installation."
    end
    finalMessage[#finalMessage + 1] = ""
    for _, c in ipairs(checks or {}) do
        finalMessage[#finalMessage + 1] = (c.ok and "[OK]  " or "[--]  ") .. c.label .. ": " .. tostring(c.detail)
    end
    if not allOk then
        local reasonText = formatCheckErrors(verdict.adjustedErrors)
        if reasonText ~= "none" then
            finalMessage[#finalMessage + 1] = "[--]  Runtime checks: " .. reasonText
        end
    end
    finalMessage[#finalMessage + 1] = ""
    finalMessage[#finalMessage + 1] = "Detected backend: " .. tostring(backend)
    -- drumsepStatus/dksSupported/normalStemsSupported come from
    -- resolveDrumsepPolicyState, which (in this Check-only flow) has no live
    -- DrumSep/model probe of its own and falls back to the cached
    -- ready_to_go.env snapshot. The gating VALUES are unchanged (Repair/menu
    -- behavior is out of scope for this fix); only the label below is new,
    -- so a Check never reads as if it just re-verified DrumSep/models.
    finalMessage[#finalMessage + 1] = "DrumSep: " .. tostring(drumsepStatus) .. " (from cached readiness state, not re-verified by this Check)"
    finalMessage[#finalMessage + 1] = "DKS supported: " .. tostring(dksSupported)
    finalMessage[#finalMessage + 1] = "Stem Split supported: " .. tostring(normalStemsSupported)
    if verdict.isCheckOnly and verdict.staleProvenance and #verdict.staleProvenance > 0 then
        finalMessage[#finalMessage + 1] = ""
        finalMessage[#finalMessage + 1] = "Historical/stale (not used for the result above):"
        for _, note in ipairs(verdict.staleProvenance) do
            finalMessage[#finalMessage + 1] = "  - " .. tostring(note)
        end
    end
    if readyClassification and readyClassification.currentness ~= "invalid" then
        finalMessage[#finalMessage + 1] = ""
        finalMessage[#finalMessage + 1] = formatCachedReadyStateLine(readyClassification)
        finalMessage[#finalMessage + 1] = "(cached/historical readiness above is not current -- it is not used to decide the Runtime result above)"
    end
    return finalMessage
end

function validatedCurrentLinuxProbe(deviceOut, probeErr, envJson, backend, profile)
    if not deviceOut or trim(deviceOut) == "" then return nil end
    if probeErr and trim(probeErr) ~= "" then return nil end
    if not envJson or trim(envJson) == "" then return nil end

    local candidate = {
        ok = "true",
        backend = trim(backend or ""),
        profile = trim(profile or ""),
        cudaAvailable = trim(envJsonValue(envJson, "cuda_available")),
        cudaCount = trim(envJsonValue(envJson, "cuda_count")),
        torchHip = trim(envJsonValue(envJson, "torch_hip")),
    }
    local cudaCount = tonumber(candidate.cudaCount)
    local hipVersion = candidate.torchHip:match("^%d+%.%d+") ~= nil
    local hipAbsent = candidate.torchHip == "" or candidate.torchHip == "null"

    if candidate.profile ~= "linux-" .. candidate.backend then return nil end
    if candidate.cudaAvailable ~= "true" and candidate.cudaAvailable ~= "false" then return nil end
    if not cudaCount or cudaCount < 0 or cudaCount % 1 ~= 0 then return nil end
    if candidate.backend == "rocm" then
        if not hipVersion or candidate.cudaAvailable ~= "true" or cudaCount < 1 then return nil end
    elseif candidate.backend == "cuda" then
        if not hipAbsent or candidate.cudaAvailable ~= "true" or cudaCount < 1 then return nil end
    elseif candidate.backend == "cpu" then
        if not hipAbsent or candidate.cudaAvailable ~= "false" or cudaCount ~= 0 then return nil end
    else
        return nil
    end
    return candidate
end

verifyExistingSetup = function(runtime, separatorScript)
    local stateFile = runtime.runtimeState .. PATH_SEP .. "bootstrap.env"
    local logFile = runtime.runtimeLogs .. PATH_SEP .. "bootstrap.log"
    local pidFile = runtime.runtimeState .. PATH_SEP .. "bootstrap.pid"
    local capFile = runtime.runtimeState .. PATH_SEP .. "capabilities.env"
    local state = parseStateFile(stateFile)
    local capState = parseStateFile(capFile)
    local readyState = readReadyState(runtime)
    local effectiveState = buildVerifyOnlyState(runtime, state, capState, readyState)
    local pythonPath = trim(resolvePath(effectiveState.PYTHON_PATH or effectiveState.VENV_PYTHON or capState.PYTHON_PATH or resolveLinuxPythonPath(effectiveState)))
    local ffmpegPath = trim(resolvePath(effectiveState.FFMPEG_PATH or capState.FFMPEG_PATH or resolveLinuxFfmpegPath(effectiveState)))
    local verification = verifyRuntimePaths(effectiveState, false)
    if OS == "Linux" then
        CURRENT_LINUX_PROBE = nil
    end
    local function runDeviceProbe()
        if STEMWERK_SETUP_HEADLESS_TEST and type(STEMWERK_SETUP_TEST_HOOKS) == "table"
            and type(STEMWERK_SETUP_TEST_HOOKS.probeRuntimeDevices) == "function" then
            return STEMWERK_SETUP_TEST_HOOKS.probeRuntimeDevices(verification.pythonPath, separatorScript)
        end
        return probeRuntimeDevices(verification.pythonPath, separatorScript)
    end
    local probeCallOk, deviceOut, _, probeErr = pcall(runDeviceProbe)
    if not probeCallOk then
        probeErr = "device_probe_exception:" .. tostring(deviceOut)
        deviceOut = nil
    end
    local envJson = extractEnvJson(deviceOut or "")
    local deviceNames = collectDeviceNames(deviceOut or "")
    local backend, backendReason = detectBackendFromProbe(deviceOut, envJson)
    if probeErr and probeErr ~= "" then
        backendReason = probeErr
    end
    local profile = profileForBackend(backend)

    -- Publish current evidence only after the complete probe result has been
    -- validated as one coherent Linux CPU/CUDA/ROCm observation. The old
    -- evidence was cleared before the call above, so failure, exception, or
    -- partial output leaves the invocation fail-neutral.
    if OS == "Linux" then
        local validatedProbe = validatedCurrentLinuxProbe(deviceOut, probeErr, envJson, backend, profile)
        if validatedProbe then
            CURRENT_LINUX_PROBE = validatedProbe
        end
    end

    local checkProbe = reconcileCheckVerification(effectiveState, capState, readyState, verification, envJson, deviceNames, backend, backendReason, logFile)
    local verifiedRuntimeOk = checkProbe.verifiedRuntimeOk
    if verifiedRuntimeOk then
        state.STATUS = "ok"
        state.STATUS_REASON = ""
        state.RUNTIME_VERIFY_DETAIL = "ok"
    end
    local stateStatus = state.STATUS or ""
    local stateOk = fileExists(stateFile) and state and next(state) ~= nil
        and (stateStatus == "ok" or stateStatus == "")

    local checks = {
        { label = "bootstrap.env",       ok = stateOk,
          detail = fileExists(stateFile) and ("Status: " .. tostring(stateStatus ~= "" and stateStatus or "ok")) or "Not found" },
        { label = "capabilities.env",    ok = fileExists(capFile),
          detail = fileExists(capFile) and capFile or "Not found" },
        { label = "Python path",         ok = pythonPath ~= "" and fileExists(pythonPath),
          detail = pythonPath ~= "" and pythonPath or "Not set in bootstrap.env" },
        buildFfmpegCheckRow(verification, ffmpegPath),
        { label = "Virtual environment", ok = pathExists(runtime.venvDir),
          detail = pathExists(runtime.venvDir) and runtime.venvDir or ("Not found: " .. tostring(runtime.venvDir)) },
    }
    local allBasicChecksOk = true
    for _, c in ipairs(checks) do
        if not c.ok then allBasicChecksOk = false end
    end

    local drumsepStatus, dksSupported, normalStemsSupported = resolveDrumsepPolicyState(readyState, profile, backend)
    local allOk = allBasicChecksOk and verifiedRuntimeOk

    -- Resolved Check-only verdict: built once, after every live probe and
    -- reconciliation above is complete. Both the final-window rows
    -- (buildLinuxFinalRows, via LINUX_SETUP.checkVerdict) and the Copy
    -- Summary text (buildCheckOnlyFinalMessage, right below) are driven from
    -- this SAME object, so they cannot disagree with each other or with the
    -- live result.
    local checkVerdict = buildCheckOnlyVerdict(verification, checkProbe, backend, backendReason, nil, deviceNames, capState, state)
    -- Stashed so linuxDrawFinal (which only has LINUX_SETUP.checkVerdict, not
    -- the local `checks` list above) can still gate the not-proven-only
    -- OVERALL presentation on it via deriveLinuxFinalPresentation -- an
    -- unrelated basic-check failure (e.g. missing FFmpeg) must still force
    -- the overall headline/Repair guidance to failed even when the Torch
    -- probe itself was merely not proven (see the MIXED-state tests).
    checkVerdict.allBasicChecksOk = allBasicChecksOk

    local readyClassification = classifyReadyState(readyState)
    local finalMessage = buildCheckOnlyFinalMessage(checks, allOk, checkVerdict, backend, drumsepStatus, dksSupported, normalStemsSupported, readyClassification)

    showDeferredFinalWindow(runtime, stateFile, logFile, finalMessage, allOk, separatorScript, nil, checkVerdict)
end

-- (showExistingRuntimeSetupMenu removed: replaced by non-blocking startExistingRuntimeSetupMenu below)

startLinuxSetup = function(runtime, separatorScript, mode)
    mode = tostring(mode or "repair")
    if mode ~= "repair" and mode ~= "rebuild-venv" and mode ~= "drumsep-runtime" and mode ~= "drumsep-rocm-runtime" and mode ~= "ready-to-go-verify" then
        mode = "repair"
    end
    -- Defense in depth: Drum Kit Split is unsupported on Intel macOS even if
    -- this mode is somehow dispatched directly (bypassing the Setup action
    -- screen, which already omits the choice -- see buildSetupMenuChoices).
    -- Fail/return cleanly before touching any state file, log, or process;
    -- never attempt to create or repair a DrumSep runtime here.
    if (mode == "drumsep-runtime" or mode == "drumsep-rocm-runtime") and isIntelMacDksUnsupported() then
        -- Reuse the same localized keys the main STEMwerk.lua GUI already
        -- uses for this identical policy (showIntelMacDksPolicyBlock) instead
        -- of a separate English-only message: setupText() resolves through
        -- the same STEMwerk_I18N.lua/languages.lua dictionary, so EN/NL/DE
        -- all come from the existing translations, not a new Setup-only copy.
        local title = setupText("drumsep_intel_mac_unsupported_title", "Kit Split unavailable on Intel Mac")
        local body = setupText(
            "drumsep_intel_mac_unsupported_body",
            "Kit Split and Direct Kit are not available on Intel Mac in this release. Stem Split on the CPU, including the six-stem model, remains available."
        )
        msgBox(title, body, 0)
        return
    end
    local isDrumsepRuntime = mode == "drumsep-runtime"
    local isDrumsepRocmRuntime = mode == "drumsep-rocm-runtime"
    local stateFile = runtime.runtimeState .. PATH_SEP .. ((isDrumsepRuntime and "drumsep_runtime.env") or (isDrumsepRocmRuntime and "drumsep_runtime_rocm.env") or "bootstrap.env")
    local logFile = runtime.runtimeLogs .. PATH_SEP .. ((isDrumsepRuntime and "drumsep_install.log") or (isDrumsepRocmRuntime and "drumsep_rocm_install.log") or "bootstrap.log")
    local pidFile = runtime.runtimeState .. PATH_SEP .. ((isDrumsepRuntime and "drumsep_runtime.pid") or (isDrumsepRocmRuntime and "drumsep_rocm_runtime.pid") or "bootstrap.pid")
    local capFile = runtime.runtimeState .. PATH_SEP .. "capabilities.env"
    local guardPath = PATH_HELPER.getBootstrapGuardPath(runtime.runtimeState, PATH_SEP)
    if not setupPrepareRuntimeDirectories(runtime) then return false end

    clearTransientSetupState(runtime)
    if mode == "drumsep-runtime" then
        appendSetupLog(runtime, "Kit Split runtime setup started (" .. setupUiLabel() .. ")", true)
        appendSetupLog(runtime, "Mode: drumsep-runtime", false)
        appendSetupLog(runtime, "Target runtime: " .. tostring(runtime.base .. PATH_SEP .. ".venv-drumsep"), false)
        appendSetupLog(runtime, "Keeping main runtime unchanged: " .. tostring(runtime.venvDir), false)
    elseif mode == "drumsep-rocm-runtime" then
        appendSetupLog(runtime, "Kit Split ROCm runtime setup started (" .. setupUiLabel() .. ")", true)
        appendSetupLog(runtime, "Mode: drumsep-rocm-runtime", false)
        appendSetupLog(runtime, "Target runtime: " .. tostring(runtime.base .. PATH_SEP .. ".venv-drumsep-rocm"), false)
        appendSetupLog(runtime, "Keeping main runtime unchanged: " .. tostring(runtime.venvDir), false)
    elseif mode == "ready-to-go-verify" then
        appendSetupLog(runtime, "Ready-to-go verify started (" .. setupUiLabel() .. ")", true)
        appendSetupLog(runtime, "Mode: ready-to-go-verify", false)
        appendSetupLog(runtime, "Non-destructive: verify cached models/runtimes and write ready_to_go.env only", false)
        appendSetupLog(runtime, "Keeping main runtime unchanged: " .. tostring(runtime.venvDir), false)
    elseif mode == "rebuild-venv" then
        appendSetupLog(runtime, "Setup run started (" .. setupUiLabel() .. ")", true)
        appendSetupLog(runtime, "Mode: rebuild-venv", false)
        appendSetupLog(runtime, "Keeping downloaded models: " .. getModelCacheDir(), false)
        appendSetupLog(runtime, "Removing virtual environment: " .. runtime.venvDir, false)
        local expectedVenv = resolvePath((runtime and runtime.base or getRuntimeBase()) .. PATH_SEP .. ".venv")
        local venvOk, venvReason, venvCanon, expectedVenvCanon = validateCanonicalDeleteTarget(runtime.venvDir, expectedVenv, "venv", true)
        if not venvOk then
            appendSetupLog(runtime, "Rebuild-venv blocked: " .. tostring(venvReason), false)
            appendDeleteAudit("Rebuild-venv blocked reason=" .. tostring(venvReason) .. " target=" .. tostring(venvCanon) .. " expected=" .. tostring(expectedVenvCanon))
            local verifyMsg = ""
            if tostring(venvReason or ""):match("^canonical_") then
                verifyMsg = "Could not verify runtime path safety. Rebuild was blocked.\n\n"
            end
            msgBox(
                "STEMwerk Setup",
                "Safety check blocked virtual environment rebuild.\n\n"
                    .. verifyMsg
                    .. "Target: " .. tostring(runtime.venvDir) .. "\n"
                    .. "Reason: " .. tostring(venvReason or "path_safety") .. "\n"
                    .. "Canonical target: " .. tostring(venvCanon or "(unresolved)") .. "\n"
                    .. "Canonical expected: " .. tostring(expectedVenvCanon or "(unresolved)") .. "\n\n"
                    .. "Nothing was deleted.",
                16
            )
            return
        end
        local venvExistsBefore = pathExists(runtime.venvDir)
        appendSetupLog(runtime, "Rebuild-venv target exists before delete: " .. tostring(venvExistsBefore), false)
        appendSetupLog(runtime, "Rebuild-venv canonical target: " .. tostring(venvCanon or "(unresolved)"), false)
        appendSetupLog(runtime, "Rebuild-venv canonical expected: " .. tostring(expectedVenvCanon or "(unresolved)"), false)
        if venvExistsBefore then
            local okRemove, removeReason, removeRc, removeOut = removeDirRecursive(runtime.venvDir)
            if not okRemove then
                appendSetupLog(
                    runtime,
                    "Rebuild-venv delete failed: reason=" .. tostring(removeReason) .. " rc=" .. tostring(removeRc),
                    false
                )
                if removeOut and removeOut ~= "" then
                    appendSetupLog(runtime, "Rebuild-venv delete output: " .. tostring(removeOut), false)
                end
                appendDeleteAudit(
                    "Rebuild-venv delete failed path=" .. tostring(runtime.venvDir)
                        .. " reason=" .. tostring(removeReason)
                        .. " rc=" .. tostring(removeRc)
                )
                msgBox(
                    "STEMwerk Setup",
                    "Could not remove the virtual environment.\n\n"
                        .. "Target: " .. tostring(runtime.venvDir) .. "\n"
                        .. "Reason: " .. tostring(removeReason or "delete_failed") .. "\n\n"
                        .. "Close REAPER and try again, or remove this folder manually.\n\n"
                        .. "Log: " .. tostring(logFile),
                    16
                )
                return
            end
        end
        if pathExists(runtime.venvDir) then
            appendSetupLog(runtime, "Rebuild-venv delete failed: target still exists after delete attempt", false)
            appendDeleteAudit("Rebuild-venv delete failed path still exists=" .. tostring(runtime.venvDir))
            msgBox(
                "STEMwerk Setup",
                "Could not remove the virtual environment.\n\n"
                    .. "Target: " .. tostring(runtime.venvDir) .. "\n\n"
                    .. "Close REAPER and try again, or remove this folder manually.\n\n"
                    .. "Log: " .. tostring(logFile),
                16
            )
            return
        end
    else
        appendSetupLog(runtime, "Setup run started (" .. setupUiLabel() .. ")", true)
        appendSetupLog(runtime, "Mode: repair", false)
        appendSetupLog(runtime, "Keeping downloaded models: " .. getModelCacheDir(), false)
    end
    local sf = io.open(stateFile, "w")
    if sf then
        sf:write("STATUS=running\n")
        sf:write("STATUS_REASON=\n")
        sf:write("MODE=" .. tostring(mode) .. "\n")
        sf:close()
    end

    local scriptPath = PATH_HELPER.getBootstrapScriptPath(INSTALL_ROOT, OS, PATH_SEP)
    local launcherPath = PATH_HELPER.getBootstrapLauncherPath(INSTALL_ROOT, OS, PATH_SEP)
    if not fileExists(scriptPath) then
        PATH_HELPER.writeEnvFile(guardPath, {
            STATUS = "failed",
            REASON = "missing_bootstrap",
            SCRIPT_PATH = scriptPath,
            UPDATED_AT = os.time(),
        })
        msgBox("STEMwerk Setup", "Bootstrap script missing:\n\n" .. tostring(scriptPath), 0)
        return
    end

    -- Linux-only environment prefix as literal argv tokens (empty elsewhere).
    local envArgs = {}
    for token in linuxEnvPrefix():gmatch("%S+") do
        envArgs[#envArgs + 1] = token
    end
    local cmd
    if fileExists(launcherPath) then
        local argv = {}
        for _, token in ipairs(envArgs) do argv[#argv + 1] = token end
        for _, token in ipairs({ "/bin/sh", launcherPath,
                "--runtime-base", runtime.base, "--state-file", stateFile, "--log-file", logFile,
                "--mode", mode, "--pid-file", pidFile, "--bootstrap-script", scriptPath }) do
            argv[#argv + 1] = token
        end
        cmd = setupPosixArgvCommand('exec "$@"', argv)
    else
        local worker = {}
        for _, token in ipairs(envArgs) do worker[#worker + 1] = token end
        for _, token in ipairs({ "/bin/sh", scriptPath,
                "--runtime-base", runtime.base, "--state-file", stateFile, "--log-file", logFile,
                "--mode", mode }) do
            worker[#worker + 1] = token
        end
        -- reaper.ExecProcess has no shell: the redirects and the pid capture need the wrapper
        cmd = setupBackgroundCommand(worker, logFile, pidFile, false)
    end
    if not cmd then
        PATH_HELPER.writeEnvFile(guardPath, {
            STATUS = "failed",
            REASON = "launch_encoding",
            SCRIPT_PATH = scriptPath,
            UPDATED_AT = os.time(),
        })
        msgBox("STEMwerk Setup", "Could not start the setup worker for this path:\n\n" .. tostring(runtime.base), 0)
        return
    end

    PATH_HELPER.writeEnvFile(guardPath, {
        STATUS = "running",
        REASON = "launching",
        SCRIPT_PATH = scriptPath,
        UPDATED_AT = os.time(),
    })
    local launchPending = (OS == "macOS")
    if not launchPending then
        setupPosixCapture(cmd, 20000)
    end
    gfx.init(setupWindowTitle(setupUiLabel()), SETUP_MENU_DEFAULT_W, SETUP_MENU_DEFAULT_H, 0, 120, 80)
    LINUX_SETUP = {
        runtime = runtime,
        mode = mode,
        separatorScript = separatorScript,
        stateFile = stateFile,
        logFile = logFile,
        pidFile = pidFile,
        capFile = capFile,
        helpFile = (OS == "Linux") and (RAW_SCRIPT_DIR .. "STEMwerk_Linux_Setup_Guide.txt")
            or "https://www.reaper.fm/userguide.php",
        launchCmd = launchPending and cmd or nil,
        launchPending = launchPending,
        spinnerIndex = 1,
        finalized = false,
        finalMessage = nil,
        pidSeen = false,
        startedAt = os.time(),
        finalSuccess = false,
        summaryText = "",
        lastMouseCap = 0,
        lastMouseWheel = gfx.mouse_wheel or 0,
        fontScale = getLinuxSetupFontScale(),
        logScroll = 0,
        followTail = true,
        pendingFinalScrollReset = false,
        stepFillByIndex = {},
        lastStepIndex = 1,
        lastProgressPct = 0,
        geometryRestored = false,
        windowGeometry = captureLinuxWindowGeometry(),
    }
    reaper.defer(linuxSetupTick)
end

-- Reusable in-window confirmation / information modal for SETUP_MENU (U1a).
-- Scoped in an anonymous closure so the main chunk adds zero locals (200-local LuaJIT limit).
(function()
    local MODAL_KEYS = {
        TAB = 9,
        ENTER = 13,
        ESC = 27,
        SPACE = 32,
        UP = 30064,
        DOWN = 1685026670,
        LEFT = 1818584692,
        RIGHT = 1919379572,
    }

    local function modalDefaultFocusIndex(buttons)
        if type(buttons) ~= "table" or #buttons == 0 then
            return 1
        end
        for i = #buttons, 1, -1 do
            if buttons[i].role == "cancel" then
                return i
            end
        end
        return #buttons
    end

    local function wrapModalTextByWidth(text, maxPixelW, fontName, fontSize)
        local lines = {}
        local raw = tostring(text or "")
        gfx.setfont(1, fontName or "Arial", fontSize or linuxFontSize(12))
        local limit = math.max(80, math.floor(tonumber(maxPixelW) or 80))

        local function pushTokenBroken(token)
            local chunk = ""
            local idx = 1
            local len = #token
            while idx <= len do
                local b = token:byte(idx) or 0
                local charLen = 1
                if b >= 0xF0 then charLen = 4
                elseif b >= 0xE0 then charLen = 3
                elseif b >= 0xC0 then charLen = 2 end
                local ch = token:sub(idx, math.min(len, idx + charLen - 1))
                local candidate = chunk .. ch
                if chunk ~= "" and gfx.measurestr(candidate) > limit then
                    lines[#lines + 1] = chunk
                    chunk = ch
                else
                    chunk = candidate
                end
                idx = idx + charLen
            end
            return chunk
        end

        for paragraph in (raw .. "\n"):gmatch("(.-)\n") do
            if paragraph == "" then
                lines[#lines + 1] = ""
            else
                local current = ""
                for word in paragraph:gmatch("%S+") do
                    local candidate = (current == "") and word or (current .. " " .. word)
                    if gfx.measurestr(candidate) <= limit then
                        current = candidate
                    else
                        if current ~= "" then
                            lines[#lines + 1] = current
                        end
                        if gfx.measurestr(word) <= limit then
                            current = word
                        else
                            current = pushTokenBroken(word)
                        end
                    end
                end
                if current ~= "" then
                    lines[#lines + 1] = current
                end
            end
        end
        if #lines == 0 then
            lines[1] = ""
        end
        return lines
    end

    local menuTickCore = nil
    local dispatchedMenu = nil
    local dispatchedToken = nil
    local nextMenuGeneration = 0

    function setupRegisterMenuTickCore(fn)
        menuTickCore = fn
    end

    function setupNextMenuGeneration()
        nextMenuGeneration = nextMenuGeneration + 1
        return nextMenuGeneration
    end

    function setupInvalidateMenu(m)
        if not m then
            return
        end
        if SetupOperations then SetupOperations.invalidate(m) end
        m.closed = true
        m.activeToken = nil
        m.inTick = false
        if SETUP_MENU == m then
            SETUP_MENU = nil
        end
    end

    function setupScheduleMenuTick(m)
        if not m or m.closed or SETUP_MENU ~= m then
            return false
        end
        if m.inModalCallback and not m.skipNextMenuDefer then
            return false
        end
        if m.activeToken ~= nil then
            return false
        end
        local token = (m.nextToken or 0) + 1
        m.nextToken = token
        m.activeToken = token
        local invoked = false
        local function ownedMenuTick()
            if invoked then
                return
            end
            invoked = true
            if not m or m.closed or SETUP_MENU ~= m or m.activeToken ~= token or m.inTick then
                return
            end
            dispatchedMenu = m
            dispatchedToken = token
            local ok, err = pcall(menuTickCore)
            dispatchedMenu = nil
            dispatchedToken = nil
            m.inTick = false
            if not ok then
                error(err, 0)
            end
        end
        m.tickFn = ownedMenuTick
        existingRuntimeSetupMenuTick = ownedMenuTick
        reaper.defer(existingRuntimeSetupMenuTick)
        return true
    end

    function setupEnterOwnedMenuTick()
        local m = dispatchedMenu
        local token = dispatchedToken
        dispatchedMenu = nil
        dispatchedToken = nil
        if not m or m.closed or SETUP_MENU ~= m or token == nil or m.activeToken ~= token or m.inTick then
            return nil
        end
        m.activeToken = nil
        m.inTick = true
        return m, token
    end

    local function queryConfirmKeyState()
        if not (gfx and type(gfx.getchar) == "function") then
            return false, false
        end
        local okE, rawE = pcall(gfx.getchar, MODAL_KEYS.ENTER)
        local okS, rawS = pcall(gfx.getchar, MODAL_KEYS.SPACE)
        if not okE or not okS or type(rawE) ~= "number" or type(rawS) ~= "number" then
            return false, false
        end
        if rawE < 0 or rawS < 0 then
            return false, false
        end
        local anyDown = (rawE > 0) or (rawS > 0)
        local bothReleased = (rawE == 0) and (rawS == 0)
        return anyDown, bothReleased
    end

    local function isConfirmKeyDown()
        local anyDown = queryConfirmKeyState()
        return anyDown
    end

    function setupOpenConfirmModal(m, spec)
        m = m or SETUP_MENU
        if not m or m.closed or type(spec) ~= "table" then
            return false
        end
        if m.confirmModal and not m.confirmModal.resolved and not spec.replaceModal then
            return false
        end
        local buttons = spec.buttons
        if type(buttons) ~= "table" or #buttons == 0 then
            buttons = {
                { id = "yes", label = setupText("yes", "Yes"), role = "confirm" },
                { id = "no", label = setupText("no", "No"), role = "cancel" },
            }
        end
        local defaultFocus = spec.defaultFocus or modalDefaultFocusIndex(buttons)
        if defaultFocus < 1 or defaultFocus > #buttons then
            defaultFocus = modalDefaultFocusIndex(buttons)
        end
        local mouseNow = ((gfx and gfx.mouse_cap or 0) & 1) == 1
        local chNow = m.lastKey or 0
        local keyNowDown = isConfirmKeyDown()
        local fromConfirmKey = (spec.waitKeyRelease == true) or keyNowDown or (chNow == MODAL_KEYS.ENTER or chNow == MODAL_KEYS.SPACE)
        m.confirmModal = {
            id = spec.id or spec.kind or "confirm",
            kind = spec.kind or spec.id or "confirm",
            step = spec.step or 1,
            modelId = spec.modelId,
            runtimeDir = spec.runtimeDir,
            sizeText = spec.sizeText,
            title = tostring(spec.title or "STEMwerk Setup"),
            body = tostring(spec.body or ""),
            buttons = buttons,
            defaultFocus = defaultFocus,
            focusedIndex = defaultFocus,
            scroll = 0,
            resolved = false,
            outcome = nil,
            waitMouseRelease = (spec.waitMouseRelease == true) or mouseNow or (m.mouseWasDown == true),
            waitKeyRelease = fromConfirmKey and true or false,
            onConfirm = spec.onConfirm,
            onCancel = spec.onCancel,
        }
        m.modalMouseWasDown = mouseNow
        m.modalKeyWasDown = fromConfirmKey and true or false
        return true
    end

    function setupRenderConfirmModal(m, modal, geom, theme)
        local panelX, panelY, panelW, panelH = geom.panelX, geom.panelY, geom.panelW, geom.panelH
        local bodyX, bodyY, bodyW = geom.bodyX, geom.bodyY, geom.bodyW

        gfx.set(0, 0, 0, 0.62)
        gfx.rect(panelX, panelY, panelW, panelH, 1)

        local mw = math.min(panelW - 16, math.max(math.min(panelW - 16, 460), math.floor(bodyW * 0.76)))
        mw = math.max(240, mw)
        local padX = math.max(12, linuxLineHeight(14))
        local padTop = math.max(12, linuxLineHeight(12))
        local padBottom = math.max(12, linuxLineHeight(12))
        local innerW = math.max(160, mw - (padX * 2))

        local titleFontSize = linuxFontSize(15)
        local titleLineH = linuxLineHeight(20)
        local bodyFontSize = linuxFontSize(12)
        local bodyLineH = linuxLineHeight(16)
        local titleLines = wrapModalTextByWidth(modal.title, innerW, "Arial Bold", titleFontSize)
        local bodyLines = wrapModalTextByWidth(modal.body, innerW, "Arial", bodyFontSize)

        local btnFontSize = linuxFontSize(13)
        local bH = math.max(28, linuxLineHeight(28))
        local bGap = math.max(10, linuxLineHeight(10))
        gfx.setfont(1, "Arial", btnFontSize)
        local btnWidths = {}
        local totalBtnW = 0
        local maxBtnW = math.max(96, linuxLineHeight(88))
        for i, btn in ipairs(modal.buttons) do
            local label = tostring(btn.label or "")
            local measured = gfx.measurestr(label) + math.max(24, linuxLineHeight(20))
            local bw = math.max(maxBtnW, measured)
            btnWidths[i] = bw
            totalBtnW = totalBtnW + bw
        end
        if #modal.buttons > 1 then
            totalBtnW = totalBtnW + bGap * (#modal.buttons - 1)
        end
        if totalBtnW > innerW and #modal.buttons > 0 then
            local perW = math.max(60, math.floor((innerW - bGap * math.max(0, #modal.buttons - 1)) / #modal.buttons))
            totalBtnW = 0
            for i = 1, #modal.buttons do
                btnWidths[i] = perW
                totalBtnW = totalBtnW + perW
            end
            if #modal.buttons > 1 then
                totalBtnW = totalBtnW + bGap * (#modal.buttons - 1)
            end
        end

        local titleBlockH = (#titleLines * titleLineH) + math.max(8, linuxLineHeight(8))
        local btnAreaH = math.max(12, linuxLineHeight(12)) + bH
        local maxModalH = math.max(180, panelH - 16)
        local maxBodyH = math.max(bodyLineH * 2, maxModalH - padTop - padBottom - titleBlockH - btnAreaH)
        local maxVisibleLines = math.max(1, math.floor(maxBodyH / bodyLineH))
        local visibleCount = math.min(#bodyLines, maxVisibleLines)
        local needScroll = (#bodyLines > maxVisibleLines)
        local maxScroll = math.max(0, #bodyLines - maxVisibleLines)
        modal.scroll = math.max(0, math.min(maxScroll, tonumber(modal.scroll) or 0))
        modal.maxScroll = maxScroll

        local desiredH = padTop + titleBlockH + (visibleCount * bodyLineH) + btnAreaH + padBottom
        local mh = math.max(math.min(maxModalH, 200), math.min(maxModalH, desiredH))
        local mx = panelX + math.floor((panelW - mw) / 2)
        local my = panelY + math.max(8, math.floor((panelH - mh) / 2))

        local cardBg = theme.cardBg or { 0.12, 0.12, 0.13 }
        local panelBorder = theme.accent or theme.border or { 0.30, 0.30, 0.32 }
        local titleColor = theme.textPrimary or { 0.95, 0.95, 0.96 }
        local bodyColor = theme.textSecondary or { 0.84, 0.86, 0.90 }
        local accentColor = theme.accent or { 0.90, 0.63, 0.00 }

        drawLinuxPanel(mx, my, mw, mh, { cardBg[1], cardBg[2], cardBg[3], 1 }, { panelBorder[1], panelBorder[2], panelBorder[3], 1 })
        gfx.set(accentColor[1], accentColor[2], accentColor[3], 1)
        gfx.rect(mx, my, mw, math.max(4, linuxLineHeight(4)), 1)

        local tx = mx + padX
        local ty = my + padTop
        gfx.setfont(1, "Arial Bold", titleFontSize)
        gfx.set(titleColor[1], titleColor[2], titleColor[3], 1)
        for _, line in ipairs(titleLines) do
            gfx.x = tx
            gfx.y = ty
            gfx.drawstr(line)
            ty = ty + titleLineH
        end
        ty = ty + math.max(6, linuxLineHeight(6))

        gfx.setfont(1, "Arial", bodyFontSize)
        gfx.set(bodyColor[1], bodyColor[2], bodyColor[3], 1)
        local firstLine = 1 + modal.scroll
        local lastLine = math.min(#bodyLines, firstLine + visibleCount - 1)
        for lineIndex = firstLine, lastLine do
            gfx.x = tx
            gfx.y = ty
            gfx.drawstr(bodyLines[lineIndex])
            ty = ty + bodyLineH
        end
        if needScroll then
            gfx.setfont(1, "Arial", linuxFontSize(10))
            gfx.set(bodyColor[1], bodyColor[2], bodyColor[3], 0.75)
            gfx.x = tx
            gfx.y = my + mh - padBottom - bH - linuxLineHeight(12)
            gfx.drawstr(string.format("[%d-%d / %d]", firstLine, lastLine, #bodyLines))
        end

        local by = my + mh - bH - padBottom
        local curX = mx + mw - padX - totalBtnW
        local btnRects = {}
        for i, btn in ipairs(modal.buttons) do
            local bw = btnWidths[i]
            local isFocused = (modal.focusedIndex == i)
            local isHovered = isMouseIn(curX, by, bw, bH)
            drawButton(btn.label, curX, by, bw, bH, isFocused and "primary" or nil)
            if isFocused or isHovered then
                local ring = isFocused and accentColor or { 0.85, 0.85, 0.88 }
                gfx.set(ring[1], ring[2], ring[3], 1)
                gfx.rect(curX - 1, by - 1, bw + 2, bH + 2, 0)
                if isFocused then
                    gfx.rect(curX - 2, by - 2, bw + 4, bH + 4, 0)
                end
            end
            btnRects[i] = {
                x = curX,
                y = by,
                w = bw,
                h = bH,
                id = btn.id,
                role = btn.role,
                label = btn.label,
            }
            curX = curX + bw + bGap
        end

        modal.rendered = {
            mx = mx,
            my = my,
            mw = mw,
            mh = mh,
            innerW = innerW,
            bodyFontSize = bodyFontSize,
            titleLines = titleLines,
            bodyLines = bodyLines,
            visibleCount = visibleCount,
            needScroll = needScroll,
            buttons = btnRects,
        }
        return btnRects
    end

    local function invokeModalCallback(m, modal, reason, callback)
        if not callback then
            return
        end
        m.inModalCallback = true
        local ok, err = pcall(callback, modal, reason)
        m.inModalCallback = false
        if not ok then
            local logOk = pcall(function() appendDeleteAudit("Modal callback failed (" .. tostring(modal and modal.id or "unknown") .. "): " .. tostring(err)) end)
            if SETUP_MENU == m and not m.closed and reason ~= "window-close" then
                local suffix = logOk and "" or " (audit log unavailable)"
                m.noticeText = "Action failed: " .. tostring(err) .. suffix
                m.noticeUntil = os.time() + 8
            end
        end
    end

    local function dispatchModalOutcome(m, modal, reason, callback)
        if modal.resolved then
            m.confirmModal = nil
            return reason == "window-close" and "closed" or "handled"
        end
        modal.resolved = true
        modal.outcome = reason
        m.confirmModal = nil
        local mouseDown = ((gfx and gfx.mouse_cap or 0) & 1) == 1
        m.mouseWasDown = mouseDown
        m.modalMouseWasDown = mouseDown
        if reason == "window-close" then
            setupInvalidateMenu(m)
            invokeModalCallback(m, modal, reason, callback)
            if gfx and gfx.quit then gfx.quit() end
            return "closed"
        end
        invokeModalCallback(m, modal, reason, callback)
        return "handled"
    end

    function setupHandleConfirmModalInput(m, modal, ch, btnRects)
        if not modal or modal.resolved then
            m.confirmModal = nil
            return "handled"
        end
        m.lastKey = ch

        -- Window close NEVER implies Yes: always runs cancel/refusal path cleanly and shuts down window.
        if ch < 0 then
            return dispatchModalOutcome(m, modal, "window-close", modal.onCancel)
        end

        -- Escape ALWAYS cancels, even if waitKeyRelease is set or confirm button was focused.
        if ch == MODAL_KEYS.ESC then
            return dispatchModalOutcome(m, modal, "escape", modal.onCancel)
        end

        local mouseDown = ((gfx and gfx.mouse_cap or 0) & 1) == 1
        if not mouseDown then
            modal.waitMouseRelease = false
        end
        local lastModalMouse = m.modalMouseWasDown or false
        m.modalMouseWasDown = mouseDown

        -- R1: an empty character queue (ch == 0) is NOT proof of physical key release while Enter/Space
        -- remains held down (gfx.getchar(13) > 0 or gfx.getchar(32) > 0), and non-zero navigation keys
        -- (Tab / arrows) must never clear waitKeyRelease either. Invalid/non-numeric/negative key-state
        -- queries fail closed (not treated as confirmed release).
        local isConfirmChar = (ch == MODAL_KEYS.ENTER or ch == MODAL_KEYS.SPACE)
        local keyPhysicallyDown, bothKeysReleased = queryConfirmKeyState()
        local confirmKeyDown = isConfirmChar or keyPhysicallyDown
        if not confirmKeyDown and ch == 0 and bothKeysReleased then
            modal.waitKeyRelease = false
        end
        local lastModalKey = m.modalKeyWasDown or false
        m.modalKeyWasDown = confirmKeyDown

        local numButtons = #(modal.buttons or {})
        if numButtons > 1 and not modal.waitKeyRelease then
            if ch == MODAL_KEYS.TAB then
                local shiftHeld = ((gfx and gfx.mouse_cap or 0) & 8) == 8
                if shiftHeld then
                    modal.focusedIndex = ((modal.focusedIndex - 2) % numButtons) + 1
                else
                    modal.focusedIndex = (modal.focusedIndex % numButtons) + 1
                end
            elseif ch == MODAL_KEYS.LEFT then
                modal.focusedIndex = math.max(1, modal.focusedIndex - 1)
            elseif ch == MODAL_KEYS.RIGHT then
                modal.focusedIndex = math.min(numButtons, modal.focusedIndex + 1)
            end
        end

        -- Scrollable long body text inside modal
        if (modal.maxScroll or 0) > 0 then
            if ch == MODAL_KEYS.UP then
                modal.scroll = math.max(0, (modal.scroll or 0) - 1)
            elseif ch == MODAL_KEYS.DOWN then
                modal.scroll = math.min(modal.maxScroll, (modal.scroll or 0) + 1)
            end
        end

        local activatedBtn = nil
        if isConfirmChar and not modal.waitKeyRelease and not lastModalKey then
            activatedBtn = modal.buttons[modal.focusedIndex]
        elseif mouseDown and not lastModalMouse and not modal.waitMouseRelease and btnRects then
            for i, rect in ipairs(btnRects) do
                if isMouseIn(rect.x, rect.y, rect.w, rect.h) then
                    modal.focusedIndex = i
                    activatedBtn = modal.buttons[i]
                    break
                end
            end
        end

        if activatedBtn then
            if activatedBtn.role == "confirm" then
                return dispatchModalOutcome(m, modal, activatedBtn.id or "yes", modal.onConfirm)
            else
                return dispatchModalOutcome(m, modal, activatedBtn.id or "no", modal.onCancel)
            end
        end
        return "continue"
    end
end)()

-- Deferred tick for the existing-runtime setup mode selection menu.
-- Draws the window, handles input, and dispatches to verifyExistingSetup /
-- startLinuxSetup / cancel. Never blocks the REAPER UI thread.
function existingRuntimeSetupMenuTick()
    local m = setupEnterOwnedMenuTick()
    if not m then return end
    local inputModal, ch = m.confirmModal, gfx.getchar()
    local inputHandled = false
    m.lastKey = ch
    if inputModal and inputModal.measurementTask and not inputModal.firstVisible and (ch == 27 or ch < 0) then
        local task = inputModal.measurementTask
        inputModal.onCancel = function()
            task.state = "cancelled"
            setupLeftoverTrashReleaseLease(task.lease, false)
        end
        local status = setupHandleConfirmModalInput(m, inputModal, ch, nil)
        if status == "closed" or m.closed or SETUP_MENU ~= m then return end
        inputHandled = true
    end
    if not inputHandled and inputModal and inputModal.kind == "leftover-trash-measure" then
        -- Visible measuring controls own this event. Unrendered controls are not armed;
        -- window close/Escape still withdraw the read-only request immediately.
        if inputModal.rendered or ch == 27 or ch < 0 then
            local status = setupHandleConfirmModalInput(m, inputModal, ch, inputModal.rendered and inputModal.rendered.buttons)
            if status == "closed" or m.closed or SETUP_MENU ~= m then return end
        end
        inputHandled = true
    end
    if SetupOperations then SetupOperations.poll(m) end
    if m.closed or SETUP_MENU ~= m then return end
    refreshSetupMenuChoiceLabels(m)
    enforceSetupWindowMinimum(m)
    local w, h = gfx.w, gfx.h

    local outerPad = math.max(10, math.floor(w * 0.02))
    local panelX = outerPad
    local panelY = math.max(12, math.floor(h * 0.03))
    local panelW = w - outerPad * 2
    local panelH = h - panelY - outerPad
    local bodyPad = math.max(10, linuxLineHeight(10))
    local bodyX = panelX + bodyPad
    local bodyY = panelY + bodyPad
    local bodyW = panelW - (bodyPad * 2)
    local choices = m.choices
    local modal = m.confirmModal

    local function cappedWrap(text, charWidth, maxLines)
        local lines = wrapLine(tostring(text or ""), math.max(8, charWidth or 8))
        if maxLines and #lines > maxLines then
            local out = {}
            for i = 1, maxLines do out[i] = lines[i] end
            out[maxLines] = out[maxLines] .. " ..."
            return out
        end
        return lines
    end

    local function ellipsizeToWidth(text, maxWidth, fontName, fontSize, fontFlags)
        local raw = tostring(text or "")
        local width = math.max(24, tonumber(maxWidth) or 24)
        gfx.setfont(1, fontName or "Arial", fontSize or linuxFontSize(11), fontFlags or 0)
        if gfx.measurestr(raw) <= width then
            return raw
        end
        local ellipsis = "..."
        local trimmed = raw
        while #trimmed > 1 do
            local codepointStart = #trimmed
            while codepointStart > 1 do
                local byte = trimmed:byte(codepointStart) or 0
                if byte < 0x80 or byte > 0xBF then break end
                codepointStart = codepointStart - 1
            end
            trimmed = trimmed:sub(1, codepointStart - 1)
            local candidate = trimmed .. ellipsis
            if gfx.measurestr(candidate) <= width then
                return candidate
            end
        end
        return ellipsis
    end

    local function compactModeSummaryLabel(choice)
        local id = tostring(choice and choice.id or "")
        if id == "verify" then return setupSummaryLabel(id, "Check only") end
        if id == "repair" then return setupSummaryLabel(id, "Repair") end
        if id == "rebuild-venv" then return setupSummaryLabel(id, "Rebuild venv") end
        if id == "support-bundle" then return setupSummaryLabel(id, "Save bundle") end
        if id == "open-logs" then return setupSummaryLabel(id, "Open logs") end
        if id == "open-runtime" then return setupSummaryLabel(id, "Open runtime") end
        if id == "drumsep-runtime" then
            -- macOS (linuxGpuCapability nil): unchanged "Kit Split CPU".
            -- Linux: reflect what capabilities.env actually evidences;
            -- "unknown" gets the neutral generic label, never a guess.
            local cap = choice and choice.linuxGpuCapability
            if cap == "cuda" then return setupText("setup_summary_drumkit_cuda", "Kit Split CUDA") end
            if cap == "cpu" then return setupText("setup_summary_drumkit_cpu", "Kit Split CPU") end
            if cap == "unknown" then return setupText("setup_summary_drumkit_generic", "Kit Split") end
            return setupSummaryLabel(id, "Kit Split CPU")
        end
        if id == "drumsep-rocm-runtime" then return setupSummaryLabel(id, "Kit Split ROCm") end
        if id == "drumsep-cuda-runtime" then return setupSummaryLabel(id, "Kit Split CUDA") end
        if id == "drumsep-directml-runtime" then return setupSummaryLabel(id, "Kit Split DML") end
        if id == "optional-models" then return setupSummaryLabel(id, "Models") end
        if id == "delete-models" then return setupSummaryLabel(id, "Delete models") end
        if id == "delete-runtime" then return setupSummaryLabel(id, "Delete runtime") end
        if id == "cancel" then return setupSummaryLabel(id, "Cancel") end
        return tostring(choice and choice.label or ""):gsub("%.%.%.$", "")
    end

    -- Zoom controls: Ctrl+wheel, +/- and 0 use shared persisted scale helpers.
    local wheel = gfx.mouse_wheel or 0
    local lastWheel = m.lastMouseWheel or 0
    if wheel ~= lastWheel then
        if modal then
            if (modal.maxScroll or 0) > 0 then
                local delta = (wheel > lastWheel) and -1 or 1
                modal.scroll = math.max(0, math.min(modal.maxScroll, (modal.scroll or 0) + delta))
            end
        else
            local ctrlHeld = ((gfx.mouse_cap or 0) & 4) == 4
            if ctrlHeld then
                if wheel > lastWheel then
                    adjustLinuxSetupFontScale(LINUX_SETUP_FONT_SCALE_STEP)
                else
                    adjustLinuxSetupFontScale(-LINUX_SETUP_FONT_SCALE_STEP)
                end
            end
        end
        m.lastMouseWheel = wheel
    end

    -- Background
    local themeAppBg = setupThemeColor("appBg", { 0.03, 0.03, 0.04 })
    local themeAccent = setupThemeColor("accent", { 0.97, 0.55, 0.05 })
    local themePanelBg = setupThemeColor("panelBg", { 0.08, 0.08, 0.09 })
    local themeCardBg = setupThemeColor("cardBg", { 0.06, 0.06, 0.07 })
    local themeBorder = setupThemeColor("border", { 0.26, 0.26, 0.29 })
    local themeText = setupThemeColor("textPrimary", { 0.92, 0.92, 0.94 })
    local themeTextSecondary = setupThemeColor("textSecondary", { 0.55, 0.57, 0.62 })
    local themeTextMuted = setupThemeColor("textMuted", { 0.40, 0.42, 0.46 })
    local themeTooltipBg = setupThemeColor("tooltipBg", { 0.14, 0.14, 0.15 })
    local themeTooltipBorder = setupThemeColor("tooltipBorder", { 0.26, 0.26, 0.30 })
    local themeTooltipText = setupThemeColor("tooltipText", { 0.85, 0.87, 0.90 })
    local themeButtonBg = setupThemeColor("buttonBg", { 0.16, 0.16, 0.17 })
    local themeButtonHover = setupThemeColor("buttonHoverBg", { 0.24, 0.24, 0.26 })
    gfx.set(themeAppBg[1], themeAppBg[2], themeAppBg[3], 1)
    gfx.rect(0, 0, w, h, 1)
    gfx.set(themeAccent[1], themeAccent[2], themeAccent[3], 1)
    gfx.rect(0, 0, w, math.max(8, linuxLineHeight(8)), 1)
    drawLinuxPanel(panelX, panelY, panelW, panelH, { themePanelBg[1], themePanelBg[2], themePanelBg[3], 1 }, { themeBorder[1], themeBorder[2], themeBorder[3], 1 })

    local scale = m.fontScale or 1.0
    local compact = (w < 760 or h < 460 or scale >= 1.8)
    local tiny = (w < 560 or h < 360)
    local showSubs = not compact

    local cols = (scale >= 2.2 and bodyW >= 900) and 4 or 3
    -- Keep the established three-column action grid at high text zoom. The
    -- window minimum still leaves useful card widths, while dropping to two
    -- columns would turn the Intel nine-action screen into five tall rows and
    -- collide with the footer. Card titles are width-capped below instead.
    if bodyW < 700 then cols = 2 end
    if bodyW < 420 then cols = 1 end

    local btnGapX = math.max(8, math.floor(linuxLineHeight(compact and 5 or 8)))
    local btnGapY = math.max(8, math.floor(linuxLineHeight(compact and 5 or 8)))

    local function buildButtonLayout(colCount, withSubs)
        local btnW = math.floor((bodyW - btnGapX * (colCount - 1)) / colCount)
        local titleByChoice = {}
        local subByChoice = {}
        local labelH = linuxLineHeight(16)
        local subH = linuxLineHeight(12)
        local titleMaxLines = 1
        local subMaxLines = 1
        local titleChars = math.max(8, math.floor((btnW - 24) / math.max(6, linuxFontSize(14) * 0.56)))
        local titleCap = withSubs and 2 or 1
        for i, c in ipairs(choices) do
            local titleLines = cappedWrap(c.label, titleChars, titleCap)
            for lineIndex, line in ipairs(titleLines) do
                titleLines[lineIndex] = ellipsizeToWidth(line, btnW - 24, "Arial Bold", linuxFontSize(14), 0)
            end
            titleByChoice[i] = titleLines
            titleMaxLines = math.max(titleMaxLines, #titleLines)
        end
        if withSubs then
            local subChars = math.max(8, math.floor((btnW - 24) / math.max(6, linuxFontSize(10) * 0.56)))
            local subCap = (scale >= 2.4) and 1 or 2
            for i, c in ipairs(choices) do
                local lines = cappedWrap(c.sub, subChars, subCap)
                for lineIndex, line in ipairs(lines) do
                    lines[lineIndex] = ellipsizeToWidth(line, btnW - 24, "Arial", linuxFontSize(10), 0)
                end
                subByChoice[i] = lines
                subMaxLines = math.max(subMaxLines, #lines)
            end
        else
            for i = 1, #choices do subByChoice[i] = {} end
        end

        local topPad = math.max(10, linuxLineHeight(compact and 5 or 9))
        local bottomPad = math.max(10, linuxLineHeight(compact and 5 or 9))
        local innerGap = withSubs and math.max(4, linuxLineHeight(4)) or 0
        local labelBlockH = titleMaxLines * labelH
        local subtitleBlock = withSubs and (subMaxLines * subH) or 0
        local btnH = math.max(58, topPad + labelBlockH + innerGap + subtitleBlock + bottomPad)
        local rows = math.ceil(#choices / colCount)
        local btnBlockH = rows * btnH + (rows - 1) * btnGapY
        local btnY = panelY + panelH - btnBlockH - math.max(10, linuxLineHeight(10))
        return {
            cols = colCount,
            gridX = bodyX + math.floor((bodyW - ((btnW * colCount) + (btnGapX * (colCount - 1)))) / 2),
            btnW = btnW,
            btnH = btnH,
            btnY = btnY,
            labelH = labelH,
            labelBlockH = labelBlockH,
            subH = subH,
            innerGap = innerGap,
            subtitleBlock = subtitleBlock,
            titleByChoice = titleByChoice,
            subByChoice = subByChoice,
        }
    end

    local footerText = string.format(setupText("setup_footer_zoom", "Ctrl+wheel zooms text. Use +/- or 0 for text size. Esc = cancel.  Text %.0f%%"), scale * 100)
    if compact then
        footerText = string.format(setupText("setup_footer_zoom_compact", "Ctrl+wheel / +/- / 0. Esc = cancel.  Text %.0f%%"), scale * 100)
    end
    gfx.setfont(1, "Arial", linuxFontSize(11))
    local footerChars = math.max(16, math.floor(bodyW / math.max(6, linuxFontSize(11) * 0.56)))
    local footerLines = cappedWrap(footerText, footerChars, compact and 1 or 2)
    local footerLineH = linuxLineHeight(14)
    local footerH = #footerLines * footerLineH
    local footerBottomPad = math.max(8, linuxLineHeight(8))
    local footerY = panelY + panelH - footerBottomPad - footerH
    local tooltipTextH = linuxLineHeight(14)
    local tooltipBoxH = tooltipTextH + 4
    local tooltipY = footerY - math.max(6, linuxLineHeight(6)) - tooltipBoxH
    local layout = buildButtonLayout(cols, showSubs)
    local rows = math.ceil(#choices / layout.cols)
    local btnBlockH = (rows * layout.btnH) + ((rows - 1) * btnGapY)
    local minButtonGap = math.max(8, linuxLineHeight(8))
    layout.btnY = tooltipY - minButtonGap - btnBlockH
    local infoBottom = layout.btnY - minButtonGap

    local topColGap = math.max(12, linuxLineHeight(10))
    local utilityState = m.utilityControlsState or {}
    local utilityGap = math.max(8, linuxLineHeight(8))
    local utilitySize = math.max(linuxLineHeight(18), 18)
    local utilityY = panelY + math.max(8, linuxLineHeight(6))
    GUI.uiClickedThisFrame = false
    UI_CONTROLS.drawUtilityControls({
        S = function(v) return math.max(1, math.floor((v * scale) + 0.5)) end,
        w = w - panelX,
        mx = gfx.mouse_x,
        my = gfx.mouse_y,
        mouseDown = (not modal) and ((gfx.mouse_cap & 1) == 1),
        rightMouseDown = (not modal) and ((gfx.mouse_cap & 2) == 2),
        state = utilityState,
        iconScale = 0.66,
        themeSize = utilitySize,
        themeY = utilityY,
        setLanguageFn = setLanguage,
    })
    m.utilityControlsState = utilityState
    local utilityBottom = utilityY + utilitySize
    local summaryMinW = linuxLineHeight(176)
    local summaryMaxW = math.min(linuxLineHeight(220), math.floor(bodyW * 0.34))
    local summaryW = math.max(summaryMinW, math.floor(bodyW * 0.29))
    summaryW = math.min(summaryW, summaryMaxW)
    local minLeftColW = compact
        and math.max(linuxLineHeight(120), math.floor(bodyW * 0.40))
        or math.max(linuxLineHeight(240), math.floor(bodyW * 0.52))
    local maxSummaryFromBody = math.max(linuxLineHeight(132), bodyW - minLeftColW - topColGap)
    if scale >= 1.4 then
        summaryW = math.max(summaryW, math.floor(bodyW * (compact and 0.58 or 0.44)))
    end
    summaryW = math.min(summaryW, maxSummaryFromBody)
    local leftColW = bodyW - summaryW - topColGap
    if leftColW < minLeftColW then
        leftColW = minLeftColW
        summaryW = bodyW - leftColW - topColGap
    end
    if summaryW < linuxLineHeight(132) then
        summaryW = linuxLineHeight(132)
        leftColW = bodyW - summaryW - topColGap
    end
    local summaryX = bodyX + leftColW + topColGap
    local summaryY = utilityBottom + utilityGap
    local summaryInnerW = summaryW - 24
    local summaryChars = math.max(12, math.floor(summaryInnerW / math.max(6, linuxFontSize(10) * 0.54)))

    -- Info content is drawn only when it fits; this prevents overlap in tiny windows.
    local y = bodyY
    local titleText = "werk Setup [" .. setupUiLabel() .. "]"
    gfx.setfont(1, "Arial", linuxFontSize(22))
    titleText = ellipsizeToWidth(titleText, leftColW - gfx.measurestr("STEM"), "Arial Bold", linuxFontSize(22), 0)
    drawStemwerkInline(bodyX, y, linuxFontSize(22), "", titleText)
    y = y + linuxLineHeight(30)

    gfx.setfont(1, "Arial Bold", linuxFontSize(14))
    gfx.set(themeText[1], themeText[2], themeText[3], 1)
    gfx.x = bodyX
    gfx.y = y
    gfx.drawstr(ellipsizeToWidth(setupText("setup_existing_runtime_found", "Existing runtime found. Choose what to do:"), leftColW, "Arial Bold", linuxFontSize(14), 0))
    y = y + linuxLineHeight(26)

    -- Environment details card: Runtime/Models/Setup script/Recorded setup
    -- version are grouped into one bordered info block so they read as a
    -- single related unit instead of three separate floating pieces. Same
    -- data sources, same wrap/ellipsis helpers, same row order as before --
    -- only the container and shared left inset are new.
    if not tiny then
        local groupPad = math.max(10, linuxLineHeight(10))
        local rowGap = math.max(6, linuxLineHeight(6))
        local groupInnerW = leftColW - (groupPad * 2)
        local rowH = linuxLineHeight(16)

        gfx.setfont(1, "Arial", linuxFontSize(12))
        local runtimeLabel = setupText("setup_runtime_label", "Runtime:")
        local modelLabel = setupText("setup_models_label", "Models: ")

        -- Version info block
        local cv = m.currentVersion or ""
        local lv = m.lastSetupVersion or ""
        local showVersionRows = (cv ~= "" or lv ~= "")
        local scriptLabel = setupText("setup_script_label", "Setup script") .. ":"
        local recordedLabel = setupText("setup_last_run_label", "Recorded setup version") .. ":"

        -- All four rows share one value column so the block reads as an
        -- aligned table rather than four independently-indented lines.
        local labelW = math.max(gfx.measurestr(runtimeLabel), gfx.measurestr(modelLabel))
        if showVersionRows then
            labelW = math.max(labelW, gfx.measurestr(scriptLabel), gfx.measurestr(recordedLabel))
        end
        local valueX = labelW + 8
        local valueW = math.max(20, groupInnerW - valueX)

        local runtimeValue = ellipsizeToWidth(tostring(m.runtime.base), valueW, "Courier New", linuxFontSize(12), 0)
        local modelValue = ellipsizeToWidth(tostring(m.modelDir), valueW, "Arial", linuxFontSize(12), 0)

        local scriptValue, recordedValue
        if showVersionRows then
            scriptValue = "v" .. (cv ~= "" and cv or "?")
            if lv ~= "" then
                recordedValue = "v" .. lv
            else
                recordedValue = setupText("setup_unknown", "(unknown)")
            end
        end

        local rowCount = showVersionRows and 4 or 2
        local groupContentH = (rowH * rowCount) + (rowGap * (rowCount - 1))
        local groupH = groupContentH + (groupPad * 2)

        if y + groupH <= infoBottom then
            drawLinuxPanel(bodyX, y, leftColW, groupH, { themeCardBg[1], themeCardBg[2], themeCardBg[3], 1 }, { themeBorder[1], themeBorder[2], themeBorder[3], 1 })

            local rowX = bodyX + groupPad
            local rowY = y + groupPad

            gfx.setfont(1, "Arial", linuxFontSize(12))
            gfx.set(themeTextSecondary[1], themeTextSecondary[2], themeTextSecondary[3], 1)
            gfx.x = rowX
            gfx.y = rowY
            gfx.drawstr(runtimeLabel)
            gfx.setfont(1, "Courier New", linuxFontSize(12))
            gfx.set(themeText[1], themeText[2], themeText[3], 1)
            gfx.x = rowX + valueX
            gfx.y = rowY
            gfx.drawstr(runtimeValue)
            rowY = rowY + rowH + rowGap

            gfx.setfont(1, "Arial", linuxFontSize(12))
            gfx.set(themeTextSecondary[1], themeTextSecondary[2], themeTextSecondary[3], 1)
            gfx.x = rowX
            gfx.y = rowY
            gfx.drawstr(modelLabel)
            gfx.set(themeText[1], themeText[2], themeText[3], 1)
            gfx.x = rowX + valueX
            gfx.y = rowY
            gfx.drawstr(modelValue)
            rowY = rowY + rowH

            if showVersionRows then
                rowY = rowY + rowGap
                gfx.setfont(1, "Arial", linuxFontSize(12))
                gfx.set(themeTextSecondary[1], themeTextSecondary[2], themeTextSecondary[3], 1)
                gfx.x = rowX
                gfx.y = rowY
                gfx.drawstr(scriptLabel)
                gfx.set(themeText[1], themeText[2], themeText[3], 1)
                gfx.x = rowX + valueX
                gfx.y = rowY
                gfx.drawstr(scriptValue)
                rowY = rowY + rowH + rowGap

                gfx.setfont(1, "Arial", linuxFontSize(12))
                gfx.set(themeTextSecondary[1], themeTextSecondary[2], themeTextSecondary[3], 1)
                gfx.x = rowX
                gfx.y = rowY
                gfx.drawstr(recordedLabel)
                gfx.set(themeText[1], themeText[2], themeText[3], 1)
                gfx.x = rowX + valueX
                gfx.y = rowY
                gfx.drawstr(recordedValue)
            end

            y = y + groupH + 10
        end
    end

    if OS == "Windows" and m.windowsOverview then
        local o = m.windowsOverview
        local statusLine = "Last setup: " .. tostring(prettySetupStatus(o.setupStatus))
        if trim(o.setupReason or "") ~= "" then
            statusLine = statusLine .. " (" .. tostring(windowsSafeReasonText(prettySetupReason(o.setupReason))) .. ")"
        end
        local rows = {
            "Profile/backend: " .. tostring(o.profile) .. " / " .. tostring(o.backend),
            "Python: " .. tostring(o.pythonPath) .. " [" .. tostring(o.pythonSource) .. "]",
            "FFmpeg: " .. tostring(o.ffmpegPath),
            "Verification: " .. tostring(o.verification),
            "audio_separator: " .. tostring(o.deps.audio_separator),
            "stemwerk_core: " .. tostring(o.deps.stemwerk_core),
            "samplerate: " .. tostring(o.deps.samplerate),
            "julius: " .. tostring(o.deps.julius),
        }
        if y + linuxLineHeight(16) <= infoBottom then
            gfx.setfont(1, "Arial", linuxFontSize(12))
            gfx.set(o.needsRepair and 0.97 or 0.55, o.needsRepair and 0.80 or 0.57, o.needsRepair and 0.15 or 0.62, 1)
            gfx.x = bodyX
            gfx.y = y
            gfx.drawstr(ellipsizeToWidth(statusLine, leftColW, "Arial", linuxFontSize(12), 0))
            y = y + linuxLineHeight(16)
        end
        local rowChars = math.max(18, math.floor((leftColW - 20) / math.max(6, linuxFontSize(11) * 0.56)))
        gfx.setfont(1, "Arial", linuxFontSize(11))
        gfx.set(themeTextSecondary[1], themeTextSecondary[2], themeTextSecondary[3], 1)
        for _, line in ipairs(rows) do
            local wrapped = cappedWrap(line, rowChars, 2)
            for _, wl in ipairs(wrapped) do
                if y + linuxLineHeight(14) > infoBottom then break end
                gfx.x = bodyX
                gfx.y = y
                gfx.drawstr(wl)
                y = y + linuxLineHeight(14)
            end
            if y + linuxLineHeight(14) > infoBottom then break end
        end
    end

    -- 2.3.1.1: a single, non-duplicate, non-alarmist update notice. A newer
    -- Setup script than what was last recorded does not by itself mean
    -- Repair is required -- Check only can already prove the runtime is
    -- fully healthy and policy-compliant, so this must never assert "Repair
    -- recommended" unconditionally. It only ever advises: run Check only
    -- first, then Repair only if Check reports something is actually
    -- needed. (See the models-kept notice below, and the "Models are kept"
    -- headline in the buttons themselves, for the models guarantee.)
    if not compact and OS ~= "Windows" and y + linuxLineHeight(18) <= infoBottom then
        gfx.setfont(1, "Arial", linuxFontSize(12))
        gfx.set(0.38, 0.72, 0.46, 1)
        gfx.x = bodyX
        gfx.y = y
        gfx.drawstr(ellipsizeToWidth(setupText("setup_models_kept_notice", "Models are kept in Check only, Repair, and Rebuild venv."), leftColW, "Arial", linuxFontSize(12), 0))
        y = y + linuxLineHeight(18)
    end

    if not compact and OS ~= "Windows" and y + linuxLineHeight(18) <= infoBottom then
        gfx.setfont(1, "Arial", linuxFontSize(12))
        gfx.set(0.90, 0.52, 0.24, 1)
        gfx.x = bodyX
        gfx.y = y
        gfx.drawstr(ellipsizeToWidth(setupText("setup_destructive_actions_notice", "Delete models... and Delete runtime... are destructive advanced actions."), leftColW, "Arial", linuxFontSize(12), 0))
        y = y + linuxLineHeight(18)
    end

    if y + linuxLineHeight(18) <= infoBottom then
        gfx.setfont(1, "Arial Bold", linuxFontSize(13))
        if m.updateDetected then
            gfx.set(0.97, 0.80, 0.15, 1)
            gfx.x = bodyX
            gfx.y = y
            -- Windows has no Repair/Rebuild venv button (install/repair is
            -- owned by the external installer), so it must never point at a
            -- hidden action -- a dedicated key, not a repurposed shared one.
            if OS == "Windows" then
                gfx.drawstr(ellipsizeToWidth(setupText("setup_update_detected_choose_action_windows", "Setup script updated - run Check only; re-run the STEMwerk installer if it reports changes are needed."), leftColW, "Arial Bold", linuxFontSize(13), 0))
            else
                gfx.drawstr(ellipsizeToWidth(setupText("setup_update_detected_choose_action", "Setup script updated since last run - run Check only first; Repair only if it reports changes are needed."), leftColW, "Arial Bold", linuxFontSize(13), 0))
            end
        else
            gfx.set(0.20, 0.92, 0.28, 1)
            gfx.x = bodyX
            gfx.y = y
            gfx.drawstr(ellipsizeToWidth(setupText("setup_existing_runtime_choose_action", "Existing runtime detected - choose an action below"), leftColW, "Arial Bold", linuxFontSize(13), 0))
        end
        y = y + linuxLineHeight(22)
    end

    -- True two-column header: runtime/status info on the left, compact Modes legend on the right.
    local midPanelY = summaryY
    local perItem = linuxLineHeight(14)
    local cv = m.currentVersion or ""
    local lv = m.lastSetupVersion or ""
    local verRow = ""
    if cv ~= "" then
        verRow = setupText("setup_script_short_label", "Script") .. " v" .. cv
        if lv ~= "" then
            verRow = verRow .. "  |  " .. setupText("setup_last_setup_short_label", "Last setup") .. " v" .. lv
            if m.updateDetected then verRow = verRow .. "  <- " .. setupText("setup_update_short", "update") end
        end
    end
    local hasVerRow = verRow ~= ""
    local showVerRow = hasVerRow and not compact
    local legendCols = 1
    if scale >= 2.2 then
        legendCols = 4
    elseif scale >= 1.4 then
        legendCols = 2
    end
    legendCols = math.max(1, math.min(legendCols, #choices))
    local legendColGap = math.max(8, linuxLineHeight(compact and 5 or 6))
    local legendCellW = math.floor((summaryInnerW - (legendColGap * (legendCols - 1))) / legendCols)
    local legendLineH = linuxLineHeight(compact and 11 or 12)
    local legendTextW = math.max(24, legendCellW - 10)
    local summaryRows = {}
    local legendMaxLines = 1
    for i, c in ipairs(choices) do
        local summaryLabel = compactModeSummaryLabel(c)
        local summaryChars = math.max(4, math.floor(legendTextW / math.max(6, linuxFontSize(10) * 0.54)))
        local summaryLines = cappedWrap(summaryLabel, summaryChars, compact and 2 or 1)
        for lineIndex, line in ipairs(summaryLines) do
            summaryLines[lineIndex] = ellipsizeToWidth(line, legendTextW, "Arial", linuxFontSize(10), 0)
        end
        summaryRows[#summaryRows + 1] = {
            accent = c.accent,
            lines = summaryLines,
        }
        legendMaxLines = math.max(legendMaxLines, #summaryLines)
    end
    local headerGap = math.max(8, linuxLineHeight(compact and 4 or 8))
    perItem = math.max(perItem, legendMaxLines * legendLineH)
    local legendGridRows = math.ceil(#summaryRows / legendCols)
    local legendPad = compact and 6 or 10
    local legendHeaderH = linuxLineHeight(compact and 14 or 16)
    local contentH = legendPad + legendHeaderH
        + (showVerRow and linuxLineHeight(14) or 0)
        + (legendGridRows * perItem)
        + legendPad
    local midPanelH = contentH
    if midPanelH >= linuxLineHeight(40) then
        drawLinuxPanel(summaryX, midPanelY, summaryW, midPanelH, { themeCardBg[1], themeCardBg[2], themeCardBg[3], 1 }, { themeBorder[1], themeBorder[2], themeBorder[3], 1 })

        local iy = midPanelY + legendPad
        gfx.setfont(1, "Arial Bold", linuxFontSize(12))
        gfx.set(themeText[1], themeText[2], themeText[3], 1)
        gfx.x = summaryX + 12
        gfx.y = iy
        gfx.drawstr(setupText("setup_modes_title", "Modes"))
        iy = iy + legendHeaderH

        if showVerRow and iy + linuxLineHeight(14) <= midPanelY + midPanelH - legendPad then
            gfx.setfont(1, "Arial", linuxFontSize(10))
            if m.updateDetected then
                gfx.set(0.97, 0.80, 0.15, 1)
            else
                gfx.set(themeTextSecondary[1], themeTextSecondary[2], themeTextSecondary[3], 1)
            end
            gfx.x = summaryX + 12
            gfx.y = iy
            gfx.drawstr(ellipsizeToWidth(verRow, summaryInnerW, "Arial", linuxFontSize(10), 0))
            iy = iy + linuxLineHeight(14)
        end

        for i = 1, #summaryRows do
            local row = summaryRows[i]
            local gridRow = math.floor((i - 1) / legendCols)
            local gridCol = (i - 1) % legendCols
            local itemX = summaryX + 12 + gridCol * (legendCellW + legendColGap)
            local itemY = iy + gridRow * perItem
            local itemTextH = #row.lines * legendLineH
            local textY = itemY + math.max(0, math.floor((perItem - itemTextH) / 2))
            gfx.set(row.accent[1], row.accent[2], row.accent[3], 1)
            gfx.rect(itemX, itemY + math.max(1, math.floor((perItem - math.max(7, linuxLineHeight(7))) / 2)), 5, math.max(7, linuxLineHeight(7)), 1)
            gfx.setfont(1, "Arial", linuxFontSize(10))
            gfx.set(themeText[1], themeText[2], themeText[3], 1)
            for _, line in ipairs(row.lines) do
                gfx.x = itemX + 10
                gfx.y = textY
                gfx.drawstr(line)
                textY = textY + legendLineH
            end
        end
    end

    local headerBottom = math.max(y, midPanelY + midPanelH)
    -- The Optional models card makes the grid ten cards or more (nine on Intel
    -- macOS before). If the grid's rows no longer fit below the header (small
    -- window at high text zoom), go from three to four columns: fewer rows.
    if layout.cols == 3 and #choices > 9 and bodyW >= 900 and layout.btnY < headerBottom + headerGap then
        layout = buildButtonLayout(4, showSubs)
        local fewerRows = math.ceil(#choices / layout.cols)
        layout.btnY = tooltipY - minButtonGap - ((fewerRows * layout.btnH) + ((fewerRows - 1) * btnGapY))
    end
    -- Retain the footer-derived lower anchor as the available-space limit,
    -- then distribute the flexible space around the action grid instead of
    -- leaving one large void above it. A little less than half stays above
    -- the cards, keeping them related to the status content while preserving
    -- a clear footer region at the default and larger window sizes.
    layout.btnY = math.max(layout.btnY, headerBottom + headerGap)
    do
        local minimumActionY = headerBottom + headerGap
        local flexibleSpace = math.max(0, layout.btnY - minimumActionY)
        layout.btnY = math.max(minimumActionY,
            math.min(layout.btnY, minimumActionY + math.floor(flexibleSpace * 0.42)))
    end

    local hoveredChoice = nil
    local chosen = nil
    for i, c in ipairs(choices) do
        local row = math.floor((i - 1) / layout.cols)
        local col = (i - 1) % layout.cols
        local bx = layout.gridX + col * (layout.btnW + btnGapX)
        local by = layout.btnY + row * (layout.btnH + btnGapY)
        local hot = (not modal) and isMouseIn(bx, by, layout.btnW, layout.btnH)
        if hot then hoveredChoice = c end

        local acc = c.accent
        local topH = math.max(5, linuxLineHeight(5))
        gfx.set(themeButtonBg[1], themeButtonBg[2], themeButtonBg[3], 1)
        gfx.rect(bx, by, layout.btnW, layout.btnH, 1)
        gfx.set(themeBorder[1], themeBorder[2], themeBorder[3], 1)
        gfx.rect(bx, by, layout.btnW, layout.btnH, 0)
        gfx.set(acc[1], acc[2], acc[3], hot and 1.0 or 0.72)
        gfx.rect(bx, by, layout.btnW, topH, 1)
        if hot then
            gfx.set(themeButtonHover[1], themeButtonHover[2], themeButtonHover[3], 0.90)
            gfx.rect(bx + 1, by + topH + 1, layout.btnW - 2, layout.btnH - topH - 2, 1)
        end

        local titleLines = layout.titleByChoice[i] or { c.label }
        local subLines = layout.subByChoice[i] or {}
        local contentH = layout.labelBlockH + ((layout.subtitleBlock > 0) and (layout.innerGap + layout.subtitleBlock) or 0)
        local contentY = by + math.max(6, math.floor((layout.btnH - contentH) / 2))

        gfx.setfont(1, "Arial Bold", linuxFontSize(14))
        gfx.set(themeText[1], themeText[2], themeText[3], 1)
        local titleY = contentY
        for _, line in ipairs(titleLines) do
            local lw = gfx.measurestr(line)
            gfx.x = bx + math.floor((layout.btnW - lw) / 2)
            gfx.y = titleY
            gfx.drawstr(line)
            titleY = titleY + layout.labelH
        end

        if #subLines > 0 then
            gfx.setfont(1, "Arial", linuxFontSize(10))
            gfx.set(themeTextSecondary[1], themeTextSecondary[2], themeTextSecondary[3], hot and 1.0 or 0.92)
            local subY = contentY + layout.labelBlockH + layout.innerGap
            for _, line in ipairs(subLines) do
                local sw = gfx.measurestr(line)
                gfx.x = bx + math.floor((layout.btnW - sw) / 2)
                gfx.y = subY
                gfx.drawstr(line)
                subY = subY + layout.subH
            end
        end
    end

    -- Optional tooltip line for hovered action (extra user info)
    if hoveredChoice then
        local tip = hoveredChoice.label .. ": " .. hoveredChoice.sub
        gfx.setfont(1, "Arial", linuxFontSize(11))
        local tipChars = math.max(14, math.floor(bodyW / math.max(6, linuxFontSize(11) * 0.56)))
        local tipLines = cappedWrap(tip, tipChars, 1)
        local tipY = tooltipY + math.max(1, math.floor((tooltipBoxH - tooltipTextH) / 2))
        if tooltipY >= bodyY then
            gfx.set(themeTooltipBg[1], themeTooltipBg[2], themeTooltipBg[3], 0.98)
            gfx.rect(bodyX, tooltipY, bodyW, tooltipBoxH, 1)
            gfx.set(themeTooltipBorder[1], themeTooltipBorder[2], themeTooltipBorder[3], 1)
            gfx.rect(bodyX, tooltipY, bodyW, tooltipBoxH, 0)
            gfx.set(themeTooltipText[1], themeTooltipText[2], themeTooltipText[3], 1)
            gfx.x = bodyX + 6
            gfx.y = tipY
            gfx.drawstr(tipLines[1] or "")
        end
    end

    gfx.setfont(1, "Arial", linuxFontSize(11))
    gfx.set(themeTextMuted[1], themeTextMuted[2], themeTextMuted[3], 1)
    local footerLineY = footerY
    for _, line in ipairs(footerLines) do
        gfx.x = bodyX
        gfx.y = footerLineY
        gfx.drawstr(line)
        footerLineY = footerLineY + footerLineH
    end

    if m.noticeText and m.noticeText ~= "" then
        local showNotice = (not m.noticeUntil) or (os.time() <= m.noticeUntil)
        if showNotice then
            local noticeChars = math.max(16, math.floor(bodyW / math.max(6, linuxFontSize(11) * 0.56)))
            local noticeLines = cappedWrap(m.noticeText, noticeChars, 2)
            local noticeH = (#noticeLines * linuxLineHeight(14)) + 6
            local noticeY = layout.btnY - noticeH - math.max(6, linuxLineHeight(6))
            if noticeY >= bodyY then
                gfx.set(0.13, 0.18, 0.14, 0.96)
                gfx.rect(bodyX, noticeY, bodyW, noticeH, 1)
                gfx.set(0.22, 0.34, 0.24, 1)
                gfx.rect(bodyX, noticeY, bodyW, noticeH, 0)
                gfx.set(0.82, 0.95, 0.84, 1)
                gfx.setfont(1, "Arial", linuxFontSize(11))
                local ny = noticeY + 3
                for _, line in ipairs(noticeLines) do
                    gfx.x = bodyX + 6
                    gfx.y = ny
                    gfx.drawstr(line)
                    ny = ny + linuxLineHeight(14)
                end
            end
        else
            m.noticeText = nil
            m.noticeUntil = nil
        end
    end

    local modalBtnRects = nil
    if modal then
        modalBtnRects = setupRenderConfirmModal(m, modal, {
            panelX = panelX,
            panelY = panelY,
            panelW = panelW,
            panelH = panelH,
            bodyX = bodyX,
            bodyY = bodyY,
            bodyW = bodyW,
        }, {
            cardBg = { 0.12, 0.12, 0.13 },
            border = themeBorder,
            accent = themeAccent,
            textPrimary = themeText,
            textSecondary = { 0.84, 0.86, 0.90 },
        })
    end

    local function executeConfirmedDelete(confirmedModal)
        local context = setupLeftoverTrashContext()
        local ok, msg
        if confirmedModal.kind == "models" then
            ok, msg = deleteDownloadedModels(m.runtime, { skipConfirm = true, noDialogs = true, context = context })
        else
            ok, msg = deleteRuntimeBase(m.runtime, { skipConfirm = true, noDialogs = true, context = context })
        end
        m.confirmModal = nil
        if SETUP_MENU ~= m or m.closed then return end
        if confirmedModal.kind == "runtime" and ok then
            context.onDismiss = function(_, reason)
                if reason == "window-close" or not setupLeftoverTrashOwnsUi(context) then return end
                gfx.quit()
                setupInvalidateMenu(m)
                verifyExistingSetup(m.runtime, m.separatorScript)
            end
        end
        setupLeftoverTrashReportSafe(tostring(msg or "Delete action failed."), not ok, context)
        m.mouseWasDown = true
        m.skipNextMenuDefer = true
        setupScheduleMenuTick(m)
        return
    end

    local function openDeleteModal(kind, step, runtimeDir, sizeText, waitKeyRelease)
        local isRuntime = (kind == "runtime")
        local title
        local bodyLines = {
            setupText("setup_path_label", "Path:") .. " " .. tostring(runtimeDir or ""),
            setupText("setup_estimated_size_label", "Estimated size:") .. " " .. tostring(sizeText or setupText("setup_unknown_plain", "unknown")),
            "",
        }
        if step == 1 then
            title = isRuntime and setupText("setup_delete_runtime_title", "Delete runtime - Full reset?") or setupText("setup_delete_models_title", "Delete downloaded models?")
            if isRuntime then
                bodyLines[#bodyLines + 1] = setupText("setup_delete_runtime_warn_1", "This deletes runtime, .venv, state, logs, and downloaded models.")
                bodyLines[#bodyLines + 1] = setupText("setup_delete_runtime_warn_2", "This cannot be undone.")
            else
                bodyLines[#bodyLines + 1] = setupText("setup_delete_models_warn_1", "This deletes only the downloaded model cache.")
                bodyLines[#bodyLines + 1] = setupText("setup_delete_models_warn_2", "Models will be downloaded again when needed.")
            end
        else
            title = setupText("setup_final_confirmation", "Final confirmation")
            if isRuntime then
                bodyLines[#bodyLines + 1] = setupText("setup_delete_runtime_now", "Delete runtime - Full reset now?")
            else
                bodyLines[#bodyLines + 1] = setupText("setup_delete_models_now", "Delete downloaded models now?")
            end
            bodyLines[#bodyLines + 1] = setupText("setup_delete_reopen_notice", "Setup will reopen with live progress after deletion.")
        end
        local confirmLabel = (step == 1) and setupText("yes", "Yes") or setupText("setup_delete_button_label", "Delete")
        setupOpenConfirmModal(m, {
            id = "delete-" .. tostring(kind),
            kind = kind,
            step = step,
            runtimeDir = runtimeDir,
            sizeText = sizeText,
            title = title,
            body = table.concat(bodyLines, "\n"),
            waitKeyRelease = waitKeyRelease,
            buttons = {
                { id = (step == 1) and "yes" or "delete", label = confirmLabel, role = "confirm" },
                { id = "cancel", label = setupText("cancel", "Cancel"), role = "cancel" },
            },
            onConfirm = function(activeModal, reason)
                if step == 1 then
                    local keyActivated = ((m.lastKey or 0) == 13 or (m.lastKey or 0) == 32)
                    openDeleteModal(kind, 2, runtimeDir, sizeText, keyActivated)
                else
                    executeConfirmedDelete(activeModal)
                end
            end,
        })
    end

    if modal or inputModal then
        -- A poll-created successor renders this frame but cannot inherit its predecessor's event.
        local status
        local inputArmed = not modal or not modal.measurementTask or modal.firstVisible
        if modal and not inputArmed then
            modal.waitKeyRelease, modal.waitMouseRelease = true, true
        end
        if not inputHandled and modal == inputModal and inputArmed then
            status = setupHandleConfirmModalInput(m, modal, ch, modalBtnRects)
        end
        if status == "closed" or m.closed or SETUP_MENU ~= m then
            return
        end
        if m.skipNextMenuDefer then
            m.skipNextMenuDefer = nil
            return
        end
        gfx.update()
        if modal and m.confirmModal == modal then modal.firstVisible = true end
        setupScheduleMenuTick(m)
        return
    end

    if ch == 43 or ch == 61 then
        adjustLinuxSetupFontScale(LINUX_SETUP_FONT_SCALE_STEP)
    elseif ch == 45 or ch == 95 then
        adjustLinuxSetupFontScale(-LINUX_SETUP_FONT_SCALE_STEP)
    elseif ch == 48 then
        resetLinuxSetupFontScale()
    elseif ch < 0 or ch == 27 then
        chosen = "cancel"
    end

    if not chosen then
        local mouseDown = (gfx.mouse_cap & 1) == 1
        if mouseDown and not m.mouseWasDown then
            for i, c in ipairs(choices) do
                local row = math.floor((i - 1) / layout.cols)
                local col = (i - 1) % layout.cols
                local bx = layout.gridX + col * (layout.btnW + btnGapX)
                local by = layout.btnY + row * (layout.btnH + btnGapY)
                if isMouseIn(bx, by, layout.btnW, layout.btnH) then
                    chosen = c.id
                    break
                end
            end
        end
        m.mouseWasDown = mouseDown
    end

    gfx.update()

    if chosen == "task-status" then
        SetupOperations.showStatus(m)
        setupScheduleMenuTick(m)
        return
    end

    if chosen == "open-logs" then
        openPath(m.runtime.runtimeLogs)
        setupScheduleMenuTick(m)
        return
    end

    if chosen == "open-runtime" then
        openPath(m.runtime.base)
        setupScheduleMenuTick(m)
        return
    end

    if chosen == "delete-runtime" then
        local ctx = getRuntimeDeleteContext(m.runtime)
        openDeleteModal("runtime", 1, ctx.runtimeDir, setupText("setup_unknown_plain", "unknown"), false)
        setupScheduleMenuTick(m)
        return
    end

    if chosen == "delete-models" then
        local ctx = getModelsDeleteContext(m.runtime)
        openDeleteModal("models", 1, ctx.modelDir, setupText("setup_unknown_plain", "unknown"), false)
        setupScheduleMenuTick(m)
        return
    end

    if chosen then
        local runtime = m.runtime
        local separatorScript = m.separatorScript
        if chosen ~= "optional-models" or OS == "Windows" then
            setupInvalidateMenu(m)
        end
        if chosen == "verify" then
            if OS == "Windows" then
                windowsVerifyStart(runtime, separatorScript, true)
            else
                gfx.quit()
                verifyExistingSetup(runtime, separatorScript)
            end
        elseif chosen == "repair" or chosen == "rebuild-venv" or chosen == "drumsep-runtime" or chosen == "drumsep-cuda-runtime" or chosen == "drumsep-rocm-runtime" or chosen == "drumsep-directml-runtime" then
            if OS == "Windows" then
                startWindowsSetup(runtime, separatorScript, chosen, true)
            else
                gfx.quit()
                startLinuxSetup(runtime, separatorScript, chosen)
            end
        elseif chosen == "support-bundle" then
            gfx.quit()
            reaper.defer(function()
                runSupportBundleAction()
            end)
        elseif chosen == "optional-models" and OS ~= "Windows" then
            OptionalModels.runFlow(runtime, separatorScript)
            if SETUP_MENU == m and not m.closed then
                setupScheduleMenuTick(m)
            end
            return
        elseif chosen == "cancel" then
            gfx.quit()
        end
        return
    end

    setupScheduleMenuTick(m)
end
setupRegisterMenuTickCore(existingRuntimeSetupMenuTick)

-- Linux Drum Kit Split labeling (2.3.1.1): "drumsep-runtime" always installs
-- via the same generic torch wheel (see install_drumsep_runtime in
-- STEMwerk_Bootstrap_Linux.sh) -- it never selects a backend itself. That
-- wheel uses CUDA automatically when the machine has it, and behaves as
-- CPU-only otherwise; "drumsep-rocm-runtime" is the separate, explicit ROCm
-- install path. So the right *label* for the "drumsep-runtime" choice
-- depends on what capabilities.env already recorded about this machine from
-- the last Check/Setup run -- this function only reads that existing,
-- read-only evidence, it never probes hardware itself and changes no
-- backend selection or runtime packages.
--
-- Finding 4 (2.3.1.1 first adversarial review): fail-neutral capability-state
-- interpretation. The original bug treated ANY non-empty, non-"null"
-- TORCH_HIP as ROCm proof, with no cross-check against CUDA_AVAILABLE/
-- CUDA_COUNT at all -- "false", "0", or other garbage in TORCH_HIP would
-- have been wrongly accepted. detectBackendFromProbe (above) combines the
-- same raw torch-probe evidence into a single classification using a strict
-- rule (ROCm requires a genuine HIP version string AND cuda_available==
-- "true" AND cuda_count>0, since ROCm-enabled torch also exposes GPUs via
-- the CUDA API -- see docs/ROCm.md); that rule is reused here (via the
-- shared schema checks below) instead of re-deriving a second, independent
-- classification that could drift from it.
--
-- Finding 2 (2.3.1.1 second adversarial review): the first-round fix still
-- trusted persisted capabilities.env as its PRIMARY source of truth (gated
-- only on CAP_VERSION/PROFILE/a same-invocation STATUS=="ok" check) -- but
-- none of those prove a probe actually ran during THIS Setup invocation;
-- capabilities.env, ready_to_go.env, and a stale-but-"ok" STATUS can all
-- persist untouched for weeks. A GPU claim may now only ever come from
-- state.CURRENT_PROBE_* -- invocation-local evidence populated exclusively
-- by verifyExistingSetup's live probeRuntimeDevices() call in this same
-- running process (see CURRENT_LINUX_PROBE above), never read from disk.
-- No clock/age threshold is used as a substitute: state.CURRENT_PROBE_OK
-- being exactly "true" is the only "a probe just happened" signal, and it
-- can never survive past this invocation (a fresh dofile() resets it).
--
-- Persisted capabilities.env is still consulted, but demoted to a pure
-- consistency cross-check, never a primary source: if it exists and its own
-- BACKEND actively contradicts the current-invocation probe's backend, the
-- whole result is treated as unreliable (neutral) rather than picking one.
--
-- Global (not local): pure decision, headlessly testable for the same
-- reason as deriveLinuxFinalPresentation / linuxLogPanelDefaultScrollToTop.
function resolveLinuxDrumsepGpuCapability(runtime, state)
    if not runtime or not runtime.runtimeState then return "unknown" end
    if not state then return "unknown" end

    if trim(state.CURRENT_PROBE_OK or "") ~= "true" then return "unknown" end

    local profile = trim(state.CURRENT_PROBE_PROFILE or "")
    if not profile:match("^linux%-") then return "unknown" end

    local backend = trim(state.CURRENT_PROBE_BACKEND or "")
    local cudaAvailable = trim(state.CURRENT_PROBE_CUDA_AVAILABLE or "")
    local torchHip = trim(state.CURRENT_PROBE_TORCH_HIP or "")
    local cudaCount = tonumber(trim(state.CURRENT_PROBE_CUDA_COUNT or "")) or 0
    local cudaAvailableValid = (cudaAvailable == "true" or cudaAvailable == "false")
    local rocmEvidence = (torchHip ~= "" and torchHip ~= "null" and torchHip:match("^%d+%.%d+") ~= nil)

    if backend ~= "cpu" and backend ~= "cuda" and backend ~= "rocm" then
        return "unknown"
    end

    -- Persisted capabilities.env may only SUPPORT this current-invocation
    -- evidence, never replace it: a contradicting persisted BACKEND means
    -- the two disagree and neither can be trusted alone.
    local capFile = runtime.runtimeState .. PATH_SEP .. "capabilities.env"
    if fileExists(capFile) then
        local capState = parseStateFile(capFile)
        local persistedBackend = trim(capState.BACKEND or "")
        if persistedBackend ~= "" and persistedBackend ~= backend then
            return "unknown"
        end
    end

    if backend == "rocm" then
        if rocmEvidence and cudaAvailableValid and cudaAvailable == "true" and cudaCount > 0 then
            return "rocm"
        end
        return "unknown"
    end

    if backend == "cuda" then
        if rocmEvidence then return "unknown" end
        if cudaAvailableValid and cudaAvailable == "true" then
            return "cuda"
        end
        return "unknown"
    end

    -- backend == "cpu"
    if rocmEvidence then return "unknown" end
    if cudaAvailableValid and cudaAvailable == "true" then return "unknown" end
    if cudaAvailableValid and cudaAvailable == "false" then
        return "cpu"
    end
    return "unknown"
end

-- ===========================================================================
-- Optional models (P3b, Linux + macOS only).
--
-- The Setup menu's "Optional models" card lists every model the catalog flags
-- as optional (asked of the shared provisioner, stemwerk_model_provision.py,
-- never hard-coded here), shows its credit, size, source host and state, and
-- installs one only after an explicit Yes in a consent dialog. The installer is
-- the provisioner CLI, started by the bootstrap's `install-model` mode with
-- `--consent <model id>`: this UI never downloads or hashes anything itself and
-- has no path that skips the consent question. Repair never installs: it only
-- re-verifies (reverifyAfterRepair). A failed or declined model never affects
-- the runtime: it has its own state/pid files and never touches bootstrap.env,
-- capabilities.env or the bootstrap guard.
--
-- Intel Macs are offered the De-Reverb model with a "CPU only, slow" note. That
-- is a hardware fact of its own (isIntelMacCpuOnly): isIntelMacDksUnsupported()
-- is the Drum Kit runtime policy and must never gate a model here.
--
-- Everything is a field of the single global table OptionalModels (pure
-- helpers stay headlessly testable; no new top-level locals).
-- ===========================================================================
-- The do-block keeps the helper locals out of the (full, 200-slot) main chunk.
do
OptionalModels = {}
local OM = OptionalModels

OM.MODE = "install-model"
OM.STATE_NAME = "optional_model_install.env"
OM.PID_NAME = "optional_model_install.pid"
OM.LOG_NAME = "optional_models.log"
OM.RUN_MARKER = "=== optional model install started"

function OM.isIntelMacCpuOnly()
    return OS == "macOS" and tostring(MAC_ARCH or "") == "x86_64"
end

-- Exit code -> outcome. Mirrors the provisioner's contract (report 22 v2 table).
-- 0/10 are success; every other code has its own message so the user can tell
-- network, integrity, quarantine, space and filesystem problems apart.
OM.OUTCOMES = {
    [0]   = { name = "installed",                  kind = "success",   key = "optmodel_result_installed" },
    [10]  = { name = "already_installed",          kind = "success",   key = "optmodel_result_already_installed" },
    [20]  = { name = "declined_no_consent",        kind = "declined",  key = "optmodel_result_declined" },
    [21]  = { name = "blocked_processing_context", kind = "blocked",   key = "optmodel_result_blocked" },
    [30]  = { name = "network_error",              kind = "failure",   key = "optmodel_result_network" },
    [31]  = { name = "verification_failed",        kind = "failure",   key = "optmodel_result_integrity" },
    [32]  = { name = "quarantined",                kind = "failure",   key = "optmodel_result_quarantined" },
    [33]  = { name = "insufficient_space",         kind = "failure",   key = "optmodel_result_space" },
    [34]  = { name = "io_error",                   kind = "failure",   key = "optmodel_result_io" },
    [130] = { name = "interrupted",                kind = "cancelled", key = "optmodel_result_cancelled" },
}
OM.UNEXPECTED = { name = "error", kind = "failure", key = "optmodel_result_error" }
-- No terminal state, no result line and no sign of life: the worker is gone or hung.
-- Deliberately NOT worded as "nothing was installed" (it may well still be running).
OM.VANISHED = { name = "vanished", kind = "failure", key = "optmodel_result_vanished" }
OM.LAUNCH_TIMEOUT_MS = 10000   -- the launch wrapper returns at once; this only bounds a broken launch
OM.QUIET_GRACE_S = 30          -- a dead worker is only declared lost after this long without log activity

function OM.outcomeForExit(code)
    code = tonumber(code)
    return (code and OM.OUTCOMES[code]) or OM.UNEXPECTED
end

-- "<token>" substitution. The implementation lives in the i18n module, which owns the localized
-- text; this is the same single fill the stage preflight uses, so the two call sites cannot drift.
function OM.fill(template, tokens)
    return I18N.fill(template, tokens)
end

function OM.text(key, tokens)
    return OM.fill(setupText(key, key), tokens)
end

function OM.formatSize(bytes)
    local mb = math.floor((tonumber(bytes) or 0) / 1048576 + 0.5)
    if mb < 1 then mb = 1 end
    return tostring(mb) .. " MB"
end

-- --- minimal JSON reader (the provisioner prints one ASCII JSON object per line)
local function utf8Char(cp)
    if cp < 0x80 then return string.char(cp) end
    if cp < 0x800 then return string.char(0xC0 + math.floor(cp / 64), 0x80 + cp % 64) end
    if cp < 0x10000 then
        return string.char(0xE0 + math.floor(cp / 4096), 0x80 + math.floor(cp / 64) % 64, 0x80 + cp % 64)
    end
    return string.char(0xF0 + math.floor(cp / 262144), 0x80 + math.floor(cp / 4096) % 64,
        0x80 + math.floor(cp / 64) % 64, 0x80 + cp % 64)
end

function OM.decodeJson(text)
    text = tostring(text or "")
    local pos = 1
    local parseValue
    local escapes = { ['"'] = '"', ["\\"] = "\\", ["/"] = "/", b = "\b", f = "\f", n = "\n", r = "\r", t = "\t" }

    local function skip()
        pos = text:find("[^ \t\r\n]", pos) or (#text + 1)
    end

    local function parseString()
        local out = {}
        pos = pos + 1
        while true do
            local c = text:sub(pos, pos)
            if c == "" then error("unterminated string") end
            if c == '"' then
                pos = pos + 1
                return table.concat(out)
            end
            if c == "\\" then
                local e = text:sub(pos + 1, pos + 1)
                if e == "u" then
                    local hex = text:sub(pos + 2, pos + 5)
                    if not hex:match("^%x%x%x%x$") then error("bad unicode escape") end
                    local cp = tonumber(hex, 16)
                    pos = pos + 6
                    if cp >= 0xD800 and cp <= 0xDBFF and text:sub(pos, pos + 1) == "\\u" then
                        local low = tonumber(text:sub(pos + 2, pos + 5), 16)
                        if low and low >= 0xDC00 and low <= 0xDFFF then
                            cp = 0x10000 + (cp - 0xD800) * 1024 + (low - 0xDC00)
                            pos = pos + 6
                        end
                    end
                    out[#out + 1] = utf8Char(cp)
                elseif escapes[e] then
                    out[#out + 1] = escapes[e]
                    pos = pos + 2
                else
                    error("bad escape")
                end
            else
                out[#out + 1] = c
                pos = pos + 1
            end
        end
    end

    parseValue = function()
        skip()
        local c = text:sub(pos, pos)
        if c == "{" then
            local obj = {}
            pos = pos + 1
            skip()
            if text:sub(pos, pos) == "}" then pos = pos + 1 return obj end
            while true do
                skip()
                if text:sub(pos, pos) ~= '"' then error("object key expected") end
                local key = parseString()
                skip()
                if text:sub(pos, pos) ~= ":" then error("colon expected") end
                pos = pos + 1
                obj[key] = parseValue()
                skip()
                local d = text:sub(pos, pos)
                pos = pos + 1
                if d == "}" then return obj end
                if d ~= "," then error("comma expected") end
            end
        elseif c == "[" then
            local arr = {}
            pos = pos + 1
            skip()
            if text:sub(pos, pos) == "]" then pos = pos + 1 return arr end
            while true do
                arr[#arr + 1] = parseValue()
                skip()
                local d = text:sub(pos, pos)
                pos = pos + 1
                if d == "]" then return arr end
                if d ~= "," then error("comma expected") end
            end
        elseif c == '"' then
            return parseString()
        elseif text:sub(pos, pos + 3) == "true" then
            pos = pos + 4
            return true
        elseif text:sub(pos, pos + 4) == "false" then
            pos = pos + 5
            return false
        elseif text:sub(pos, pos + 3) == "null" then
            pos = pos + 4
            return nil
        end
        local num = text:match("^-?%d+%.?%d*[eE]?[+-]?%d*", pos)
        if not num or num == "" then error("unexpected character") end
        pos = pos + #num
        return tonumber(num)
    end

    local ok, value = pcall(parseValue)
    if not ok then return nil end
    return value
end

-- JSON-lines text -> list of decoded objects (anything that is not a JSON object
-- line, e.g. the provisioner's one-line stderr summary, is ignored).
function OM.parseLines(text)
    local events = {}
    for line in tostring(text or ""):gmatch("[^\r\n]+") do
        if line:match("^%s*{") then
            local decoded = OM.decodeJson(line)
            if type(decoded) == "table" then events[#events + 1] = decoded end
        end
    end
    return events
end

function OM.lastResult(events)
    for i = #events, 1, -1 do
        if events[i].event == "result" then return events[i] end
    end
    return nil
end

-- --- talking to the provisioner (read-only modes only; never `install` from Lua)
function OM.provisionerPath()
    return RAW_SCRIPT_DIR .. "stemwerk_model_provision.py"
end

function OM.readOnlyCommand(runtime, mode)
    local python = "python3"
    if runtime and runtime.venvPython and fileExists(runtime.venvPython) then
        python = runtime.venvPython
    end
    -- Literal positional argv: the venv python path and the provisioner path
    -- are data, never re-parsed by a shell, on every platform. nil = the
    -- command cannot be transported (refuse before any dispatch).
    return setupPosixArgvCommand('exec "$@"',
        { "env", "PYTHONDONTWRITEBYTECODE=1", python, "-I", "-B", OM.provisionerPath(), mode })
end

function OM.runReadOnly(runtime, mode)
    if mode ~= "list" and mode ~= "status" then return {}, nil end
    local cmd = OM.readOnlyCommand(runtime, mode)
    if not cmd then return {}, nil end
    -- One bounded dispatch, no shell fallback after an empty/failed/ambiguous
    -- result: a nonzero exit is a failure even when the output parses.
    local rc, out = setupPosixCapture(cmd, 60000)
    if rc ~= 0 then return {}, nil end
    local events = OM.parseLines(out)
    return events, OM.lastResult(events)
end

-- One row per optional model: catalog facts from `list`, live state from `status`.
function OM.query(runtime)
    local listEvents, listResult = OM.runReadOnly(runtime, "list")
    if not listResult or listResult.status ~= "ok" then
        return { ok = false, reason = "list_failed" }
    end
    local statusEvents, statusResult = OM.runReadOnly(runtime, "status")
    if not statusResult or statusResult.status ~= "ok" then
        return { ok = false, reason = "status_failed" }
    end
    local live = {}
    for _, e in ipairs(statusEvents) do
        if e.event == "model" and e.model then live[e.model] = e end
    end
    local rows = {}
    for _, e in ipairs(listEvents) do
        if e.event == "model_info" and e.model then
            local st = live[e.model]
            local sources = type(e.sources) == "table" and e.sources or {}
            rows[#rows + 1] = {
                id = tostring(e.model),
                name = tostring(e.display_name or e.model),
                credit = tostring(e.credit or ""),
                bytes = tonumber(e.disk_bytes) or 0,
                host = tostring(sources[1] or ""),
                state = st and tostring(st.state or "") or "",
                dir = st and tostring(st.models_dir or "") or "",
            }
        end
    end
    return { ok = true, rows = rows }
end

function OM.statusWord(state)
    if state == "installed" then return OM.text("optmodel_status_installed") end
    if state == "invalid" then return OM.text("optmodel_status_damaged") end
    return OM.text("optmodel_status_not_installed")
end

function OM.rowTokens(row)
    return {
        name = row.name, credit = row.credit, size = OM.formatSize(row.bytes), host = row.host,
        dir = row.dir, status = OM.statusWord(row.state),
        note = OM.isIntelMacCpuOnly() and ("\n\n" .. OM.text("optmodel_cpu_only_note")) or "",
    }
end

function OM.detailsText(row)
    return OM.text("optmodel_details_body", OM.rowTokens(row))
end

function OM.consentTitle(row)
    return OM.text("optmodel_consent_title", OM.rowTokens(row))
end

function OM.consentText(row)
    return OM.text(row.state == "invalid" and "optmodel_consent_reinstall_body" or "optmodel_consent_body", OM.rowTokens(row))
end

-- --- activity log (own file: never bootstrap.log, never replaced)
function OM.logPath(runtime)
    return runtime.runtimeLogs .. PATH_SEP .. OM.LOG_NAME
end

function OM.appendLog(runtime, line)
    if not ensureDir(runtime.runtimeLogs) then return false end
    local f = io.open(OM.logPath(runtime), "a")
    if not f then return end
    f:write(tostring(line or "") .. "\n")
    f:close()
end

function OM.reopenMenu(runtime, separatorScript)
    if startExistingRuntimeSetupMenu then
        startExistingRuntimeSetupMenu(runtime, separatorScript)
    end
end

-- Where Setup goes on once a model flow is over: the continuation of the first-run
-- flow when there is one, otherwise back to the menu (the card's behaviour).
function OM.after(runtime, separatorScript, cont)
    if cont then
        cont()
    else
        OM.reopenMenu(runtime, separatorScript)
    end
end

-- The ONE consent question, shared by the card and the first-run flow: a plain
-- Yes/No box (type 4) naming model, size and source host. Only an explicit Yes
-- (6) is consent; No, a closed box or anything else changes nothing and only
-- appends a log line.
function OM.askConsent(runtime, row, origin)
    local answer = msgBox(OM.consentTitle(row), OM.consentText(row), 4)
    if answer == 6 then return true end
    OM.appendLog(runtime, "Optional model " .. row.id .. ": not installed (declined in the " .. origin .. " consent dialog); nothing was downloaded")
    return false
end

-- Card flow inside an open Setup window (U1a / F4): steps through catalog rows
-- via the reusable in-window modal without destroying or recreating gfx.
function OM.runMenuModal(runtime, separatorScript, query, index)
    if not SETUP_MENU then return end
    if not query.ok then
        OM.appendLog(runtime, "Optional models: model tool unavailable (" .. tostring(query.reason) .. ")")
        setupOpenConfirmModal(SETUP_MENU, {
            id = "optional-model-unavailable",
            kind = "optional-model-info",
            title = OM.text("optmodel_title"),
            body = OM.text("optmodel_unavailable_body", { log = OM.logPath(runtime) }),
            buttons = { { id = "close", label = setupText("close", "Close"), role = "cancel" } },
        })
        return
    end
    if #query.rows == 0 then
        setupOpenConfirmModal(SETUP_MENU, {
            id = "optional-model-none",
            kind = "optional-model-info",
            title = OM.text("optmodel_title"),
            body = OM.text("optmodel_none_body"),
            buttons = { { id = "close", label = setupText("close", "Close"), role = "cancel" } },
        })
        return
    end
    if index > #query.rows then return end
    local row = query.rows[index]
    if row.state == "installed" then
        setupOpenConfirmModal(SETUP_MENU, {
            id = "optional-model-details",
            kind = "optional-model-info",
            modelId = row.id,
            title = OM.text("optmodel_title"),
            body = OM.detailsText(row),
            buttons = { { id = "close", label = setupText("close", "Close"), role = "cancel" } },
            onCancel = function(_, reason)
                if reason ~= "window-close" then
                    OM.runMenuModal(runtime, separatorScript, query, index + 1)
                end
            end,
        })
        return
    end
    setupOpenConfirmModal(SETUP_MENU, {
        id = "optional-model-consent",
        kind = "optional-model",
        modelId = row.id,
        title = OM.consentTitle(row),
        body = OM.consentText(row),
        buttons = {
            { id = "yes", label = setupText("yes", "Yes"), role = "confirm" },
            { id = "no", label = setupText("no", "No"), role = "cancel" },
        },
        onConfirm = function()
            local pidFile = runtime.runtimeState .. PATH_SEP .. OM.PID_NAME
            local logFile = OM.logPath(runtime)
            if linuxPidAlive(pidFile) then
                setupOpenConfirmModal(SETUP_MENU, {
                    id = "optional-model-busy",
                    kind = "optional-model-info",
                    title = OM.text("optmodel_title"),
                    body = OM.text("optmodel_busy_body"),
                    buttons = { { id = "close", label = setupText("close", "Close"), role = "cancel" } },
                })
                return
            end
            local scriptPath = PATH_HELPER.getBootstrapScriptPath(INSTALL_ROOT, OS, PATH_SEP)
            if not fileExists(scriptPath) then
                OM.appendLog(runtime, "Optional model install not started: bootstrap script missing: " .. tostring(scriptPath))
                setupOpenConfirmModal(SETUP_MENU, {
                    id = "optional-model-unavailable",
                    kind = "optional-model-info",
                    title = OM.text("optmodel_title"),
                    body = OM.text("optmodel_unavailable_body", { log = logFile }),
                    buttons = { { id = "close", label = setupText("close", "Close"), role = "cancel" } },
                })
                return
            end
            if setupInvalidateMenu then
                setupInvalidateMenu(SETUP_MENU)
            else
                SETUP_MENU = nil
            end
            if gfx and gfx.quit then gfx.quit() end
            OM.startInstall(runtime, separatorScript, row, row.id)
        end,
        onCancel = function(_, reason)
            OM.appendLog(runtime, "Optional model " .. row.id .. ": not installed (declined in the card consent dialog); nothing was downloaded")
            if reason ~= "window-close" then
                OM.runMenuModal(runtime, separatorScript, query, index + 1)
            end
        end,
    })
end

-- The card's click handler. When a Setup menu window is open (U1a / F4), uses
-- in-window modals without closing/recreating gfx; when called without a menu
-- window (direct headless tests), preserves standalone dialogs.
function OM.runFlow(runtime, separatorScript)
    if OS == "Windows" then return end -- install/repair on Windows belongs to the installer
    local title = OM.text("optmodel_title")
    local query = OM.query(runtime)
    if SETUP_MENU then
        OM.runMenuModal(runtime, separatorScript, query, 1)
        return
    end
    if not query.ok then
        OM.appendLog(runtime, "Optional models: model tool unavailable (" .. tostring(query.reason) .. ")")
        msgBox(title, OM.text("optmodel_unavailable_body", { log = OM.logPath(runtime) }), 16)
        OM.reopenMenu(runtime, separatorScript)
        return
    end
    if #query.rows == 0 then
        msgBox(title, OM.text("optmodel_none_body"), 0)
        OM.reopenMenu(runtime, separatorScript)
        return
    end
    for _, row in ipairs(query.rows) do
        if row.state == "installed" then
            msgBox(title, OM.detailsText(row), 0)
        else
            if OM.askConsent(runtime, row, "card") then
                OM.startInstall(runtime, separatorScript, row, row.id)
                return
            end
        end
    end
    OM.reopenMenu(runtime, separatorScript)
end

-- First run: once the runtime is ready, one consent box per optional model that is
-- not installed, in catalog order (default: nothing is installed). A Yes goes through
-- exactly the card's road (askConsent -> startInstall -> bootstrap --consent ->
-- provisioner); No or a closed box changes nothing and the next model is asked. When
-- all are answered (and any started install is over) `cont` continues Setup.
function OM.firstRunStep(runtime, separatorScript, rows, index, cont)
    while index <= #rows do
        local row = rows[index]
        if OM.askConsent(runtime, row, "first-run") then
            local nextIndex = index + 1
            OM.startInstall(runtime, separatorScript, row, row.id, function()
                OM.firstRunStep(runtime, separatorScript, rows, nextIndex, cont)
            end)
            return
        end
        index = index + 1
    end
    cont()
end

function OM.firstRunFlow(runtime, separatorScript, cont)
    if OS == "Windows" then return cont() end
    local query = OM.query(runtime)
    if not query.ok then
        OM.appendLog(runtime, "Optional models: first-run offer skipped (model tool unavailable: " .. tostring(query.reason) .. "); nothing was downloaded")
        return cont()
    end
    local pending = {}
    for _, row in ipairs(query.rows) do
        if row.state ~= "installed" then pending[#pending + 1] = row end
    end
    OM.firstRunStep(runtime, separatorScript, pending, 1, cont)
end

-- Entry point of the first-setup hook: runs the first-run offer and guarantees that
-- Setup continues exactly once, even if the offer fails unexpectedly.
function OM.continueAfterSetup(runtime, separatorScript, cont)
    local continued = false
    local function goOn()
        if continued then return end
        continued = true
        cont()
    end
    if not pcall(OM.firstRunFlow, runtime, separatorScript, goOn) then goOn() end
end

-- Starts the background install. `consent` is the model id, handed over only by
-- runFlow after an explicit Yes; the provisioner re-checks it and refuses
-- otherwise (exit 20).
function OM.startInstall(runtime, separatorScript, row, consent, cont)
    local id = tostring(row and row.id or "")
    if not id:match("^[%w_%-]+$") or tostring(consent or "") ~= id then
        OM.appendLog(runtime, "Optional model install refused: no valid consent for '" .. id .. "'; nothing was downloaded")
        OM.after(runtime, separatorScript, cont)
        return false
    end
    local stateFile = runtime.runtimeState .. PATH_SEP .. OM.STATE_NAME
    local pidFile = runtime.runtimeState .. PATH_SEP .. OM.PID_NAME
    local logFile = OM.logPath(runtime)
    if not setupPrepareRuntimeDirectories(runtime) then
        OM.after(runtime, separatorScript, cont)
        return false
    end

    if linuxPidAlive(pidFile) then
        msgBox(OM.text("optmodel_title"), OM.text("optmodel_busy_body"), 0)
        OM.after(runtime, separatorScript, cont)
        return false
    end
    local scriptPath = PATH_HELPER.getBootstrapScriptPath(INSTALL_ROOT, OS, PATH_SEP)
    if not fileExists(scriptPath) then
        OM.appendLog(runtime, "Optional model install not started: bootstrap script missing: " .. tostring(scriptPath))
        msgBox(OM.text("optmodel_title"), OM.text("optmodel_unavailable_body", { log = logFile }), 16)
        OM.after(runtime, separatorScript, cont)
        return false
    end

    os.remove(pidFile)
    local sf = io.open(stateFile, "w")
    if sf then
        sf:write("STATUS=running\nSTATUS_REASON=\nMODE=" .. OM.MODE .. "\nOPTIONAL_MODEL_ID=" .. id .. "\n")
        sf:close()
    end
    OM.appendLog(runtime, OM.RUN_MARKER .. " " .. tostring(os.time()) .. " model=" .. id .. " ===")

    -- Direct (launcher-less) form: the model id and the consent travel as explicit
    -- positional arguments, so the launcher need not know them. The worker is
    -- started through setupBackgroundCommand (reaper.ExecProcess has no shell,
    -- see there): it returns at once, the worker keeps running and its pid lands
    -- in the pid file. Every path travels byte-exact, however unusual it is.
    local cmd = setupBackgroundCommand({
        "/bin/sh", scriptPath,
        "--runtime-base", runtime.base,
        "--state-file", stateFile,
        "--log-file", logFile,
        "--mode", OM.MODE,
        "--model", id,
        "--consent", consent,
    }, logFile, pidFile, true)
    if not cmd then
        OM.appendLog(runtime, "Optional model install not started: the launch arguments cannot be transported for: " .. tostring(runtime.base))
        msgBox(OM.text("optmodel_title"), OM.text("optmodel_unavailable_body", { log = logFile }), 16)
        OM.after(runtime, separatorScript, cont)
        return false
    end

    local launchPending = (OS == "macOS")
    local launchRc = nil
    if not launchPending then
        launchRc = setupPosixCapture(cmd, OM.LAUNCH_TIMEOUT_MS)
        if launchRc ~= 0 then
            OM.appendLog(runtime, "Optional model " .. id .. ": launch returned " .. tostring(launchRc))
        end
    end
    gfx.init(OM.text("optmodel_progress_title", { name = row.name }), 560, 220, 0, 160, 120)
    OPTIONAL_MODEL_INSTALL = {
        runtime = runtime, separatorScript = separatorScript, row = row,
        stateFile = stateFile, pidFile = pidFile, logFile = logFile,
        launchCmd = cmd, launchPending = launchPending, launchRc = launchRc,
        startedAt = os.time(), pidSeen = false, finished = false, cont = cont,
        lastLogSize = nil, lastActivity = nil,
    }
    reaper.defer(OM.tick)
    return true
end

-- Last progress event of THIS run (text after the final run marker).
function OM.progressPercent(logText)
    logText = tostring(logText or "")
    local last = 1
    while true do
        local s, e = logText:find(OM.RUN_MARKER, last, true)
        if not s then break end
        last = e + 1
    end
    local percent = 0
    for line in logText:sub(last):gmatch("[^\r\n]+") do
        if line:find('"event": "progress"', 1, true) then
            local bytes = tonumber(line:match('"bytes":%s*(%d+)'))
            local total = tonumber(line:match('"total":%s*(%d+)'))
            if bytes and total and total > 0 then
                percent = math.max(0, math.min(100, math.floor(bytes * 100 / total)))
            end
        end
    end
    return percent
end

function OM.resultEventFromLog(logText)
    logText = tostring(logText or "")
    local last = 1
    while true do
        local s, e = logText:find(OM.RUN_MARKER, last, true)
        if not s then break end
        last = e + 1
    end
    return OM.lastResult(OM.parseLines(logText:sub(last)))
end

function OM.readFileText(path)
    local f = io.open(path, "r")
    if not f then return "" end
    local content = f:read("*a") or ""
    f:close()
    return content
end

function OM.resultText(outcome, row, resultEvent, logFile)
    local tokens = { name = row and row.name or "", log = logFile or "", dir = row and row.dir or "" }
    local quarantined = resultEvent and resultEvent.quarantined
    if type(quarantined) == "table" and quarantined[1] and quarantined[1].to then
        tokens.file = tostring(quarantined[1].to):match("([^/\\]+)$") or tostring(quarantined[1].to)
    else
        tokens.file = "?"
    end
    tokens.need = resultEvent and resultEvent.needed_bytes and OM.formatSize(resultEvent.needed_bytes) or "?"
    tokens.free = resultEvent and resultEvent.free_bytes and OM.formatSize(resultEvent.free_bytes) or "?"
    local key = outcome.key
    if outcome.name == "network_error" and resultEvent and resultEvent.reason == "certificate_error" then
        key = "optmodel_result_certificate"
    end
    local body = OM.text(key, tokens)
    if outcome.kind ~= "success" then
        body = body .. "\n\n" .. OM.text("optmodel_result_footer", tokens)
    end
    return body
end

function OM.finish(state, reasonCrashed)
    local s = OPTIONAL_MODEL_INSTALL
    OPTIONAL_MODEL_INSTALL = nil
    if gfx and gfx.quit then gfx.quit() end
    local code = tonumber(state and state.OPTIONAL_MODEL_EXIT or "")
    local outcome = OM.outcomeForExit(code)
    if reasonCrashed and code == nil then outcome = OM.VANISHED end
    local resultEvent = OM.resultEventFromLog(OM.readFileText(s.logFile))
    OM.appendLog(s.runtime, "Optional model " .. tostring(s.row.id) .. ": finished with exit code " .. tostring(code or "none")
        .. " (" .. outcome.name .. ")" .. (reasonCrashed and " [no result was reported]" or ""))
    local mbType = (outcome.kind == "success") and 0 or 48
    msgBox(OM.text("optmodel_title"), OM.resultText(outcome, s.row, resultEvent, s.logFile), mbType)
    -- Non-fatal by construction: whatever happened, Setup goes on.
    OM.after(s.runtime, s.separatorScript, s.cont)
end

function OM.tick()
    local s = OPTIONAL_MODEL_INSTALL
    if not s then return end
    if s.launchPending then
        -- Deferred macOS launch: the same bounded positional-argv dispatch as
        -- the immediate path, exactly once, with its outcome logged.
        local launchRc = setupPosixCapture(s.launchCmd, OM.LAUNCH_TIMEOUT_MS)
        if launchRc ~= 0 then
            OM.appendLog(s.runtime, "Optional model " .. tostring(s.row.id) .. ": launch returned " .. tostring(launchRc))
        end
        s.launchPending = false
    end
    local state = parseStateFile(s.stateFile)
    local alive = linuxPidAlive(s.pidFile)
    if alive then s.pidSeen = true end
    local status = state.STATUS or ""
    -- 1) the bootstrap's own terminal state is the verdict
    if status == "ok" or status == "failed" then
        return OM.finish(state, false)
    end
    local logText = OM.readFileText(s.logFile)
    -- 2) the provisioner's result line of THIS run is the next-best truth: it also covers a
    --    wrapper shell that died before it could write the state file (state stays "running")
    local resultEvent = OM.resultEventFromLog(logText)
    if resultEvent and tonumber(resultEvent.exit_code) ~= nil then
        return OM.finish({ OPTIONAL_MODEL_EXIT = tostring(resultEvent.exit_code) }, false)
    end
    -- 3) no verdict yet: bytes still flowing (log growth) means the worker is working,
    --    whatever its pid says; only a dead worker that has also been silent for
    --    OM.QUIET_GRACE_S (and has no terminal state or result) is reported as lost
    if s.lastLogSize ~= #logText then
        if s.lastLogSize ~= nil then s.lastActivity = os.time() end
        s.lastLogSize = #logText
    end
    local quietFor = os.time() - math.max(s.lastActivity or 0, s.startedAt)
    if not alive and quietFor >= OM.QUIET_GRACE_S and (s.pidSeen or (os.time() - s.startedAt) >= 5) then
        return OM.finish({}, true)
    end

    local percent = OM.progressPercent(logText)
    local w, h = gfx.w or 560, gfx.h or 220
    gfx.set(0.06, 0.06, 0.07, 1)
    gfx.rect(0, 0, w, h, 1)
    gfx.set(0.92, 0.92, 0.94, 1)
    gfx.setfont(1, "Arial", 18)
    gfx.x, gfx.y = 20, 20
    gfx.drawstr(OM.text("optmodel_progress_title", { name = s.row.name }))
    gfx.setfont(1, "Arial", 14)
    gfx.x, gfx.y = 20, 60
    gfx.drawstr(percent > 0 and OM.text("optmodel_progress_line", { pct = percent }) or OM.text("optmodel_progress_wait"))
    gfx.set(0.2, 0.2, 0.22, 1)
    gfx.rect(20, 100, w - 40, 16, 1)
    gfx.set(0.22, 0.62, 0.70, 1)
    gfx.rect(20, 100, math.floor((w - 40) * percent / 100), 16, 1)
    gfx.set(0.6, 0.6, 0.64, 1)
    gfx.x, gfx.y = 20, 140
    gfx.drawstr(OM.text("optmodel_progress_hint"))
    gfx.update()
    if gfx.getchar() == -1 then
        -- Closing the window only stops watching; the install keeps going in the background.
        OPTIONAL_MODEL_INSTALL = nil
        OM.appendLog(s.runtime, "Optional model progress window closed; the install continues in the background")
        OM.after(s.runtime, s.separatorScript, s.cont)
        return
    end
    reaper.defer(OM.tick)
end

-- Repair never downloads an optional model. After a successful Repair this only
-- re-verifies what is installed (provisioner `status`, read-only) and, for a
-- damaged model, says so and points at the card. Returns the list of damaged ids.
function OM.reverifyAfterRepair(runtime)
    if OS == "Windows" then return {} end
    local query = OM.query(runtime)
    local damaged = {}
    if not query.ok then
        appendSetupLog(runtime, "Optional models: could not re-verify (model tool unavailable)", false)
        return damaged
    end
    for _, row in ipairs(query.rows) do
        if row.state == "installed" then
            appendSetupLog(runtime, "Optional model " .. row.id .. ": installed, verified", false)
        elseif row.state == "invalid" then
            damaged[#damaged + 1] = row
            appendSetupLog(runtime, "Optional model " .. row.id .. ": DAMAGED; Repair does not download optional models; reinstall it from Setup > Optional models", false)
        else
            appendSetupLog(runtime, "Optional model " .. row.id .. ": not installed (optional)", false)
        end
    end
    for _, row in ipairs(damaged) do
        msgBox(OM.text("optmodel_repair_damaged_title"), OM.text("optmodel_repair_damaged_body", OM.rowTokens(row)), 48)
    end
    return damaged
end
end -- do (OptionalModels)

-- Global (not local) and side-effect-free (no gfx, no ExtState, no file
-- writes) specifically so the exact production policy -- what buttons this
-- OS/machine is allowed to see -- is independently, headlessly testable.
-- On Windows, install/repair/uninstall is owned by the external STEMwerk
-- .exe installer, so this in-REAPER Setup menu must only ever offer
-- read-only actions there (Check only, Save Support Bundle, Open logs
-- folder, Open runtime folder, Cancel); every mutating action below
-- (Repair, Rebuild venv, DrumSep runtime installs, Delete models/runtime)
-- stays gated to OS ~= "Windows".
function buildSetupMenuChoices(runtime, state)
    local choices = {
        { id = "verify", accent = { 0.22, 0.70, 0.50 } },
        { id = "support-bundle", accent = { 0.26, 0.60, 0.88 } },
        { id = "open-logs", accent = { 0.35, 0.56, 0.82 } },
        { id = "open-runtime", accent = { 0.35, 0.56, 0.82 } },
    }
    if OS ~= "Windows" then
        choices[#choices + 1] = { id = "repair", accent = { 0.92, 0.55, 0.10 } }
        choices[#choices + 1] = { id = "rebuild-venv", accent = { 0.45, 0.52, 0.90 } }
        local machineCapability = (OS == "Linux") and resolveLinuxDrumsepGpuCapability(runtime, state) or nil
        -- "drumsep-runtime" itself only ever installs the generic CPU/CUDA
        -- torch wheel (see resolveLinuxDrumsepGpuCapability above), never
        -- ROCm -- so on ROCm-capable hardware it must still be labeled CPU;
        -- ROCm gets its own separate "drumsep-rocm-runtime" choice below.
        local drumsepRuntimeLabelCapability = machineCapability
        if drumsepRuntimeLabelCapability == "rocm" then
            drumsepRuntimeLabelCapability = "cpu"
        end
        -- Drum Kit Split is unsupported on Intel macOS (Apple Silicon macOS
        -- and all Linux architectures are unaffected): do not offer an
        -- install/repair action for a runtime that can never be used here.
        if not isIntelMacDksUnsupported() then
            choices[#choices + 1] = { id = "drumsep-runtime", accent = { 0.22, 0.62, 0.70 }, linuxGpuCapability = drumsepRuntimeLabelCapability }
        end
        if OS == "Linux" and machineCapability == "rocm" then
            choices[#choices + 1] = { id = "drumsep-rocm-runtime", accent = { 0.16, 0.56, 0.78 } }
        end
        -- Legacy Linux payloads retain the model menu. Modular payloads route
        -- optional assets through the component policy.
        if OS == "Linux" and not fileExists(RAW_SCRIPT_DIR .. "stemwerk_components.json") then
            choices[#choices + 1] = { id = "optional-models", accent = { 0.62, 0.48, 0.90 } }
        end
        choices[#choices + 1] = { id = "delete-models", accent = { 0.88, 0.28, 0.28 } }
        choices[#choices + 1] = { id = "delete-runtime", accent = { 0.82, 0.22, 0.22 } }
    end
    choices[#choices + 1] = { id = "cancel", accent = { 0.38, 0.38, 0.42 } }
    return choices
end

do
    local function readComponentText(path, tail)
        local file = io.open(path, "rb")
        if not file then return nil end
        if tail then
            local size = file:seek("end") or 0
            file:seek("set", math.max(0, size - tail))
        end
        local content = file:read("*a")
        file:close()
        return content
    end

    function startModularComponentSetup(runtime, separatorScript)
        local function componentFileSize(path)
            local file = io.open(path, "rb")
            if not file then return 0 end
            local size = file:seek("end") or 0
            file:close()
            return size
        end
        -- ExecProcess can transport one printable argv token, without escapes.
        -- Redirecting the wrapper subshell to "$d/guard" detaches ExecProcess pipes
        -- (preserving U1c) and binds /proc/$!/fd/1 to "$d/guard" for owned-PID checks.
        local componentLaunch = [=[tool=$1; base=$2; shift 2; python="$base/python/bin/python3"; [ -x "$python" ] || python="${tool%/*}/../_bundled/macos/apple-silicon/python/bin/python3"; if [ ! -x "$python" ]; then python=$(command -v python3) || exit 1; fi; umask 077; d=$(mktemp -d "${TMPDIR:-/tmp}/stemwerk-components.XXXXXXXX") || exit 1; ( STEMWERK_COMPONENT_WHEEL_USAGE="$d/wheel-usage" "$python" -I -B "$tool" "$@" > "$d/events" 2> "$d/errors"; printf "%s\n" "$?" > "$d/done" ) </dev/null > "$d/guard" 2>&1 & printf "%s\n" "$!" > "$d/pid"; printf "%s\n" "$d"]=]
        local componentTerminateOwned = [=[pid=$1; dir=$2; [ -n "$pid" ] && [ -n "$dir" ] && [ ! -e "$dir/done" ] || exit 0; if [ -d /proc ]; then [ "$(readlink "/proc/$pid/fd/1" 2>/dev/null)" = "$dir/guard" ] || exit 0; fi; pkill -TERM -P "$pid" 2>/dev/null || true; kill -TERM "$pid" 2>/dev/null || true]=]

        local registry = OptionalModels.decodeJson(readComponentText(RAW_SCRIPT_DIR .. "stemwerk_components.json"))
        local path = RAW_SCRIPT_DIR .. "STEMwerk_Setup_Components.lua"
        local tool = RAW_SCRIPT_DIR .. "stemwerk_component_setup.py"

        -- Windows has no POSIX shell: the helper writes its own job files and REAPER
        -- only runs its read-only actions. The external installer makes every change.
        local windowsHost = OS == "Windows"
        local windowsJobs = 0
        local function jobFile(job, name)
            if job.prefix then return job.prefix .. "." .. name end
            return job.dir .. "/" .. name
        end
        -- One argument under the Windows C runtime quoting rules.
        local function windowsArg(value)
            value = tostring(value or "")
            if value:find('["%z\r\n]') then return nil end
            return '"' .. value .. (value:match("(\\*)$") or "") .. '"'
        end
        local function windowsPython()
            local candidate = runtime and runtime.venvPython or ""
            if candidate == "" or not fileExists(candidate) then return nil end
            -- python.exe opens a console window when REAPER starts it; pythonw.exe does not.
            local windowless = candidate:gsub("python%.exe$", "pythonw.exe")
            if fileExists(windowless) then return windowless end
            return candidate
        end
        local function launchWindows(action, helperArgs)
            if action ~= "inspect" and action ~= "plan" then return nil end
            local python, temp = windowsPython(), os.getenv("TEMP") or os.getenv("TMP") or ""
            if not python or temp == "" then return nil end
            local folder = temp .. "\\STEMwerk-components"
            if reaper.RecursiveCreateDirectory then reaper.RecursiveCreateDirectory(folder, 0) end
            windowsJobs = windowsJobs + 1
            local prefix = folder .. "\\" .. string.format("%x-%x-%d", os.time(), math.random(0, 0xffffff), windowsJobs)
            local parts = {windowsArg(python), "-I", "-B", windowsArg(tool), "--job-prefix", windowsArg(prefix)}
            for _, value in ipairs(helperArgs) do
                local quoted = windowsArg(value)
                if not quoted then return nil end
                parts[#parts + 1] = quoted
            end
            reaper.ExecProcess(table.concat(parts, " "), -1)
            return prefix
        end
        -- The installer keeps a copy of itself; without one (for example a ReaPack
        -- install) the download page is the way to get it.
        local function openWindowsInstaller()
            local localAppData = os.getenv("LOCALAPPDATA") or ""
            local saved = localAppData ~= "" and (localAppData .. "\\STEMwerk\\installer\\STEMwerk-Setup.exe") or ""
            local target, result = "https://github.com/flarkflarkflark/STEMwerk-reaper/releases/latest", "download"
            if saved ~= "" and fileExists(saved) then target, result = saved, "installer" end
            if reaper.CF_ShellExecute then
                reaper.CF_ShellExecute(target)
            else
                reaper.ExecProcess('explorer.exe "' .. target .. '"', -1)
            end
            return result
        end
        if not registry or registry.schema ~= 1 or not fileExists(tool) or not fileExists(path) then
            msgBox("STEMwerk", T("components_generic_error"), 0)
            return
        end
        local okPathInput, pathInput = pcall(dofile, RAW_SCRIPT_DIR .. "STEMwerk_UI_PathInput.lua")
        local M = dofile(path)
        local allowedReasons = {
            local_source_required = true, local_source_invalid = true, insufficient_space = true,
            operation_in_progress = true, verification_failed = true, runtime_provision_failed = true,
            backend_unverified = true, probe_timeout = true, apply_timeout = true,
            apply_interrupted = true, helper_failed = true, wheelcache_offline_miss = true, model_download_offline = true,
            model_asset_missing = true, model_source_unavailable = true, model_download_invalid = true,
            model_certificate_invalid = true, ffmpeg_missing = true, macos_version_unsupported = true,
            gpu_check_failed = true,
        }
        local function reason(code)
            local raw = tostring(code or "")
            local baseCode = raw:match("^([^:]+)") or raw
            if raw == "model_load_failed" or raw == "model_integrity_failed" or raw == "model_missing"
                or raw == "pip_check_failed" or raw == "verify_failed" or raw == "python_missing"
                or raw == "runtime_changed" or raw == "drum_runtime_missing" then
                return T("components_verification_failed") .. " (" .. raw .. ")"
            end
            if baseCode == "package_install_failed" or baseCode == "cpu_torch_install_failed"
                or baseCode == "rocm_torch_install_failed" or baseCode == "pip_upgrade_failed"
                or baseCode == "venv_create_failed" or baseCode == "wheelcache_sdist_unsupported" then
                return T("components_runtime_provision_failed") .. " (" .. raw .. ")"
            end
            if baseCode == "wheelcache_offline_miss" then
                return T("components_wheelcache_offline_miss")
            end
            if baseCode == "model_asset_missing" then
                -- The code carries the model registry identity and the asset file (`model_asset_missing:
                -- <model>:<file>`, the stage preflight's machine-readable reason). Only the presentation is
                -- localized: the key value holds tokens, filled with the code's own parts. A bare code has
                -- no parts, so the plain copy stands. The i18n platform rule picks the copy, so this mapping
                -- and the stage preflight show the same line on the same platform: on Windows the copy names
                -- the installer, because Repair does not exist inside REAPER there.
                local key = I18N.platformKey("components_model_asset_missing", OS)
                local model, file = raw:match("^[^:]+:([^:]+):(.+)$")
                if model then
                    return OptionalModels.text(key, { model = model, file = file })
                end
                return T(key)
            end
            return T(allowedReasons[baseCode] and ("components_" .. baseCode) or "components_generic_error")
        end
        local function componentNow()
            if reaper and type(reaper.time_precise) == "function" then
                return reaper.time_precise()
            end
            return os.clock()
        end
        local function cleanupComponentJob(job, terminate)
            if job and job.prefix then
                if terminate and not fileExists(jobFile(job, "done")) then
                    local pid = tonumber(trim(readComponentText(jobFile(job, "pid")) or ""))
                    if pid and pid > 1 then
                        reaper.ExecProcess("taskkill /PID " .. math.floor(pid) .. " /T /F", 5000)
                    end
                end
                for _, name in ipairs({"events", "errors", "done", "pid"}) do
                    os.remove(jobFile(job, name))
                end
                return
            end
            if not job or not job.dir then return end
            if terminate and job.pid and job.pid > 1 then
                local killCmd = setupPosixArgvCommand(componentTerminateOwned, { tostring(job.pid), tostring(job.dir) })
                if killCmd then setupPosixCapture(killCmd, 2000) end
            end
            for _, file in ipairs({"events", "errors", "done", "pid", "guard", "wheel-usage"}) do
                os.remove(job.dir .. "/" .. file)
            end
            os.remove(job.dir)
        end
        local function componentPidAlive(pid, dir)
            if not pid or pid <= 1 then return false end
            if dir and fileExists(dir .. "/done") then return false end
            if OS == "Linux" then
                if not fileExists("/proc/" .. tostring(pid) .. "/stat") then return false end
                if not dir then return true end
                local checkCmd = setupPosixArgvCommand(
                    '[ "$(readlink "/proc/$1/fd/1" 2>/dev/null)" = "$2/guard" ] && printf alive',
                    { tostring(pid), tostring(dir) }
                )
                if not checkCmd then return false end
                local rc, out = setupPosixCapture(checkCmd, 1500)
                return rc == 0 and trim(out) == "alive"
            end
            local checkCmd = setupPosixArgvCommand('kill -0 "$1" 2>/dev/null && printf alive', { tostring(pid) })
            if not checkCmd then return false end
            local rc, out = setupPosixCapture(checkCmd, 1500)
            return rc == 0 and trim(out) == "alive"
        end
        -- The result of the last check is shown at once when the window opens, while a new check runs.
        -- It only counts while the installation it describes is unchanged.
        local lastViewPath = runtime and runtime.runtimeState and (runtime.runtimeState .. PATH_SEP .. "component_view.json")
        local function installationMark()
            local sum = 5381
            for _, name in ipairs({ "components.json", "bootstrap.env", "installer_result.env" }) do
                local content = readComponentText(runtime.runtimeState .. PATH_SEP .. name) or ""
                for i = 1, #content do sum = (sum * 33 + content:byte(i)) % 4294967296 end
                sum = (sum * 33 + #content) % 4294967296
            end
            return string.format("STEMWERK_COMPONENT_VIEW=1 %s %08x", tostring(SETUP_VERSION), sum)
        end
        local function saveLastView(eventsRaw)
            local line
            for candidate in tostring(eventsRaw or ""):gmatch("[^\r\n]+") do
                if candidate:find('"event": "result"', 1, true) then line = candidate end
            end
            local file = line and lastViewPath and io.open(lastViewPath, "wb")
            if not file then return end
            file:write(installationMark(), "\n", line, "\n")
            file:close()
        end
        local function readLastView()
            local mark, line = tostring(lastViewPath and readComponentText(lastViewPath) or ""):match("^([^\n]+)\n([^\n]+)\n$")
            if not mark or mark ~= installationMark() then return nil end
            local ok, result = pcall(function() return OptionalModels.lastResult(OptionalModels.parseLines(line .. "\n")) end)
            return ok and type(result) == "table" and result.ok == true and result or nil
        end
        local function summarizeProgress(events, action, job)
            local previous = job and job.progress
            local summary = previous and { stage = previous.stage, component = previous.component,
                backend = previous.backend, model = previous.model } or {}
            for i = 1, #events do
                local ev = events[i]
                if ev.event == "stage" then
                    summary.stage = ev.stage
                    summary.component = ev.component
                    summary.backend = ev.backend
                    summary.model = ev.model
                    summary.bytes, summary.total = nil, nil
                elseif ev.event == "model" then
                    summary.stage = summary.stage or "model_download"
                    summary.component = ev.component or summary.component
                    summary.model = ev.model or summary.model
                elseif ev.event == "runtime" then
                    summary.stage = "runtime_install"
                    summary.bytes, summary.total = nil, nil
                    summary.component = ev.component or summary.component
                    summary.backend = ev.backend or summary.backend
                elseif ev.event == "progress" then
                    summary.bytes, summary.total = tonumber(ev.bytes), tonumber(ev.total)
                    summary.component = ev.component or summary.component
                    summary.model = ev.model or summary.model
                end
            end
            if action == "apply" and summary.stage == "runtime_install" and runtime and runtime.runtimeState then
                local stateName = summary.component == "drum_separation" and "components-drum.env" or "bootstrap.env"
                local statePath = runtime.runtimeState .. PATH_SEP .. stateName
                local record = readComponentText(statePath)
                local fresh = not job or record ~= job.stateAtLaunch[stateName]
                local st = fresh and parseStateFile(statePath) or {}
                local stepCur = tonumber(st.STEP_INDEX or st.STEP_CURRENT or st.DRUMSEP_STEP_INDEX or "")
                local stepTot = tonumber(st.STEP_TOTAL or st.DRUMSEP_STEP_TOTAL or "")
                if stepCur and stepTot and stepCur >= 1 and stepCur <= stepTot then
                    summary.stepCurrent = stepCur
                    summary.stepTotal = stepTot
                    summary.stepLabel = st.STEP_LABEL or st.DRUMSEP_STEP_LABEL
                end
            end
            return next(summary) and summary or nil
        end
        -- A cold model cache is hashed during the check; Windows gets more room for it.
        local PROBE_TIMEOUT_S = windowsHost and 120 or 45
        local WINDOWS_START_TIMEOUT_S = 30
        local DEAD_QUIET_GRACE_S = 2.0
        local function launch(action, selected, backend, source, verifyOnly, planId, drumRuntime)
            local cache = os.getenv("AUDIO_SEPARATOR_MODEL_DIR")
            if not cache or cache == "" then cache = getModelCacheDir() end
            local args = {tool, runtime.base, action, "--base", runtime.base, "--models", cache,
                "--selected", selected, "--backend", backend or "auto", "--progress-events"}
            -- Only an explicit DrumSep runtime choice is passed; otherwise the saved choice applies.
            if (action == "plan" or action == "apply") and (drumRuntime == "cpu" or drumRuntime == "cuda") then
                args[#args + 1] = "--drum-runtime"
                args[#args + 1] = drumRuntime
            end
            if action == "apply" then
                if type(planId) ~= "string" or #planId ~= 64 or not planId:match("^[0-9a-f]+$") then return nil end
                args[#args + 1] = "--consent"
                args[#args + 1] = "--plan-id"
                args[#args + 1] = planId
                if verifyOnly then args[#args + 1] = "--verify-only" end
            end
            if source and (action == "inspect" or action == "plan" or action == "apply") then
                args[#args + 1] = "--local-source"
                args[#args + 1] = source
            end
            local stateAtLaunch = {}
            if action == "apply" then
                for _, name in ipairs({"bootstrap.env", "components-drum.env"}) do
                    stateAtLaunch[name] = readComponentText(runtime.runtimeState .. PATH_SEP .. name)
                end
            end
            local dir, prefix
            if windowsHost then
                -- args[1] and args[2] are the POSIX wrapper's own operands.
                prefix = launchWindows(action, {table.unpack(args, 3)})
                if not prefix then return nil end
            else
                local command = setupPosixArgvCommand(componentLaunch, args)
                if not command then return nil end
                local rc, output = setupPosixCapture(command, 5000)
                dir = trim(output)
                if rc ~= 0 or not dir:match("^/[^%c]*/stemwerk%-components%.%w+$") then return nil end
            end
            local nowTs = componentNow()
            return {
                action = action,
                stateAtLaunch = stateAtLaunch,
                dir = dir,
                prefix = prefix,
                pid = dir and tonumber(trim(readComponentText(dir .. "/pid") or "")) or nil,
                startedAt = nowTs,
                lastActivityAt = nowTs,
                lastAliveCheckAt = nowTs,
                deadSince = nil,
                lastEventsSize = 0,
                lastLogSize = 0,
            }
        end
        local function poll(job)
            local nowTs = componentNow()
            if not job.pid then
                job.pid = tonumber(trim(readComponentText(jobFile(job, "pid")) or ""))
            end
            local done = readComponentText(jobFile(job, "done"))
            local eventsSize = componentFileSize(jobFile(job, "events"))
            local eventsRaw = readComponentText(jobFile(job, "events"), 65536) or ""
            local events = OptionalModels.parseLines(eventsRaw)
            local summary = summarizeProgress(events, job.action, job)
            job.progress = summary
            if job.action == "apply" then
                local usage = readComponentText(jobFile(job, "wheel-usage")) or ""
                local wheels = 0
                for count in usage:gmatch("(%d+)\n") do wheels = wheels + tonumber(count) end
                if wheels > 0 then
                    summary = summary or {}
                    summary.wheelReuse = wheels
                end
            end
            if eventsSize ~= job.lastEventsSize then
                job.lastEventsSize = eventsSize
                job.lastActivityAt = nowTs
                job.deadSince = nil
            end
            if job.action == "apply" and runtime and runtime.runtimeLogs then
                local logSize = componentFileSize(runtime.runtimeLogs .. PATH_SEP .. "components.log")
                if logSize ~= job.lastLogSize then
                    job.lastLogSize = logSize
                    job.lastActivityAt = nowTs
                    job.deadSince = nil
                end
            end
            if done then
                local exitCode = tonumber(trim(done))
                local errTail = trim(readComponentText(jobFile(job, "errors"), 4096) or "")
                local result = OptionalModels.lastResult(events)
                cleanupComponentJob(job, false)
                if not result then
                    result = {
                        ok = false,
                        reason = job.action == "apply" and "runtime_provision_failed" or "helper_failed",
                        exit_code = exitCode,
                    }
                end
                if not result.ok and errTail ~= "" then
                    result.detail = errTail
                end
                if result.ok and job.action == "inspect" then saveLastView(eventsRaw) end
                return result, summary, true
            end
            -- Bounded watchdog applies only to local read-only probes (inspect/plan).
            -- Live apply installations (multi-GB downloads / ROCm wheel extraction) are
            -- never killed on wall-clock duration while the owned subprocess is alive.
            if job.action ~= "apply" and (nowTs - job.startedAt) > PROBE_TIMEOUT_S then
                local errTail = trim(readComponentText(jobFile(job, "errors"), 4096) or "")
                cleanupComponentJob(job, true)
                return { ok = false, reason = "probe_timeout", detail = errTail }, nil, true
            end
            if job.prefix and not job.pid and (nowTs - job.startedAt) > WINDOWS_START_TIMEOUT_S then
                cleanupComponentJob(job, false)
                return { ok = false, reason = "helper_failed" }, nil, true
            end
            if job.pid and (nowTs - (job.lastAliveCheckAt or 0)) >= 1.5 then
                job.lastAliveCheckAt = nowTs
                -- On Windows the done file and the timeout decide; a tasklist call would stall the UI.
                if job.prefix or componentPidAlive(job.pid, job.dir) then
                    job.deadSince = nil
                else
                    local lateDone = readComponentText(jobFile(job, "done"))
                    if not lateDone then
                        job.deadSince = job.deadSince or nowTs
                        if (nowTs - job.deadSince) >= DEAD_QUIET_GRACE_S then
                            local errTail = trim(readComponentText(jobFile(job, "errors"), 4096) or "")
                            cleanupComponentJob(job, false)
                            local code = job.action == "apply" and "apply_interrupted" or "helper_failed"
                            return { ok = false, reason = code, detail = errTail }, nil, true
                        end
                    end
                end
            end
            return nil, summary, false
        end
        -- Component Setup itself runs on Python: its own, the one in the bundled package, or that of the system.
        -- A new Mac may have none: /usr/bin/python3 only offers Apple's developer tools then. The macOS
        -- installation script needs no Python and brings its own, so it installs Stem Split first there.
        local macReady = OS == "macOS"
        if macReady then
            local probe = setupPosixArgvCommand([=[[ -x "$1/python/bin/python3" ] || [ -x "${2%/*}/../_bundled/macos/apple-silicon/python/bin/python3" ] && exit 0; p=$(command -v python3) || exit 1; [ "$p" != /usr/bin/python3 ] || xcode-select -p >/dev/null 2>&1]=], { runtime.base, tool })
            macReady = probe ~= nil and (setupPosixCapture(probe, 5000)) == 0
        end
        M.open({
            registry = registry,
            version = SETUP_VERSION,
            internalDir = RAW_SCRIPT_DIR,
            runtimeBase = runtime and runtime.base or "",
            modelCacheDir = getModelCacheDir(),
            allowed = function(entry)
                return OS == "Linux" or windowsHost or entry.required or
                    (macReady and (MAC_ARCH == "arm64" or MAC_ARCH == "aarch64"))
            end,
            text = T, reason = reason, size = linuxFontSize, color = setupThemeColor,
            brand = drawStemwerkInline, button = drawButton, defer = reaper.defer,
            uiControls = UI_CONTROLS, setLanguageFn = setLanguage,
            saveSettings = saveSettings, updateTheme = updateTheme,
            language = function() return SETTINGS.language end,
            cycleLanguage = function()
                setLanguage(({en = "nl", nl = "de", de = "en"})[SETTINGS.language] or "en")
            end,
            theme = function()
                return getThemePresetLabel()
            end,
            cycleTheme = function()
                if _G.FORCE_THEME_PRESET then return end
                local presets = {"reaper_native", table.unpack(THEME_PRESET_ORDER)}
                local labels = {}
                for i, id in ipairs(presets) do
                    local p = THEME_PRESETS[id]
                    local lbl = p and p.nameKey and T(p.nameKey) or (p and p.label) or id
                    local humanized = p and p.nameKey and p.nameKey:gsub("_", " ") or ""
                    if lbl == "" or lbl == (p and p.nameKey) or lbl == humanized then
                        lbl = (p and p.label) or id
                    end
                    labels[i] = (normalizeThemePreset(SETTINGS.themePreset) == id and "!" or "") .. lbl
                end
                if gfx and type(gfx.showmenu) == "function" then
                    gfx.x, gfx.y = gfx.mouse_x, gfx.mouse_y
                    local chosen = gfx.showmenu(table.concat(labels, "|"))
                    if presets[chosen] then
                        SETTINGS.themePreset = presets[chosen]
                        updateTheme()
                        saveSettings()
                    end
                else
                    local cur = normalizeThemePreset(SETTINGS.themePreset)
                    local idx = 1
                    for i, id in ipairs(presets) do
                        if id == cur then idx = i; break end
                    end
                    SETTINGS.themePreset = presets[(idx % #presets) + 1]
                    updateTheme()
                    saveSettings()
                end
            end,
            appearance = function() return T(SETTINGS.darkMode and "components_dark" or "components_light") end,
            toggleAppearance = function()
                SETTINGS.darkMode = not SETTINGS.darkMode
                updateTheme()
                saveSettings()
            end,
            canApply = (OS == "Linux") or macReady, launch = launch, poll = poll,
            platformNote = OS == "macOS" and "components_mac_first_install" or nil,
            lastView = windowsHost and readLastView or nil,
            initialSource = (function()
                local saved = trim(getExt and getExt("lastLocalModelSource") or "")
                if saved ~= "" and isDirectory and isDirectory(saved) then return saved end
                return nil
            end)(),
            cancelJob = function(job)
                if job and job.action ~= "apply" then
                    cleanupComponentJob(job, true)
                end
            end,
            -- Confirmation is integrated into the Setup window (no external Yes/No box).
            supportBundle = function() runSupportBundleAction(true) end,
            chooseSource = function(currentPath, manualOnly)
                local seed = (currentPath and currentPath ~= "") and currentPath or trim(getExt and getExt("lastLocalModelSource") or "")
                if not manualOnly and okPathInput and type(pathInput) == "table" and type(pathInput.hasBrowse) == "function" and pathInput.hasBrowse() then
                    local browsed = pathInput.browseForFolder(seed or "")
                    if browsed and browsed ~= "" and browsed:sub(1, 1) == "/" then
                        if setExt then setExt("lastLocalModelSource", browsed, true) end
                        return browsed
                    end
                    return nil
                end
                if not reaper.GetUserInputs then return nil end
                local ok, value = reaper.GetUserInputs(T("components_source"), 1, T("components_source_path"), seed or "")
                value = ok and trim(value) or ""
                if ok and value == "" then
                    if setExt then setExt("lastLocalModelSource", "", true) end
                    return ""
                end
                if value:sub(1, 1) == "/" then
                    if setExt then setExt("lastLocalModelSource", value, true) end
                    return value
                end
                return nil
            end,
            platformNeedsInstall = function()
                if windowsHost then return windowsPython() == nil end
                -- Models, settings or logs that stayed behind are not an installation.
                if OS == "macOS" then return not fileExists(runtime.venvPython) end
                return not runtimeLooksPresent(runtime)
            end,
            openInstaller = windowsHost and openWindowsInstaller or nil,
            legacy = function()
                if OS ~= "macOS" and runtimeLooksPresent(runtime) then
                    startExistingRuntimeSetupMenu(runtime, separatorScript)
                else
                    startLinuxSetup(runtime, separatorScript, "repair")
                end
            end,
        })
    end
end

do
    function startExistingRuntimeSetupMenu(runtime, separatorScript)
        local stateFileForVer = runtime.runtimeState .. PATH_SEP .. "bootstrap.env"
        local storedState = fileExists(stateFileForVer) and parseStateFile(stateFileForVer) or {}
        -- Finding 2: merge in this invocation's own live probe evidence, if
        -- one has actually run in this same process (see CURRENT_LINUX_PROBE
        -- above) -- never persisted, so this is nil on a freshly (re-)opened
        -- Setup window until a real Check/probe completes.
        local currentProbe = CURRENT_LINUX_PROBE
        CURRENT_LINUX_PROBE = nil
        if currentProbe then
            storedState.CURRENT_PROBE_OK = currentProbe.ok
            storedState.CURRENT_PROBE_BACKEND = currentProbe.backend
            storedState.CURRENT_PROBE_PROFILE = currentProbe.profile
            storedState.CURRENT_PROBE_CUDA_AVAILABLE = currentProbe.cudaAvailable
            storedState.CURRENT_PROBE_CUDA_COUNT = currentProbe.cudaCount
            storedState.CURRENT_PROBE_TORCH_HIP = currentProbe.torchHip
        end
        local lastSetupVersion = trim(storedState.STEMWERK_SETUP_VERSION or "")
        local currentVersion = SETUP_VERSION or ""
        local updateDetected = (lastSetupVersion ~= "" and lastSetupVersion ~= currentVersion)

        local windowsOverview = nil
        if OS == "Windows" then
            windowsOverview = buildWindowsSetupOverview(runtime, currentVersion, lastSetupVersion)
        end

        local choices = buildSetupMenuChoices(runtime, storedState)
        refreshSetupMenuChoiceLabels({ choices = choices })

        if SETUP_MENU and setupInvalidateMenu then
            setupInvalidateMenu(SETUP_MENU)
        end

        SETUP_MENU = {
            generation      = setupNextMenuGeneration and setupNextMenuGeneration() or 1,
            closed          = false,
            activeToken     = nil,
            nextToken       = 0,
            inTick          = false,
            runtime         = runtime,
            separatorScript = separatorScript,
            modelDir        = getModelCacheDir(),
            mouseWasDown    = false,
            lastMouseWheel  = gfx.mouse_wheel or 0,
            fontScale       = math.max(getLinuxSetupFontScale(), LINUX_SETUP_FONT_SCALE_DEFAULT),
            currentVersion  = currentVersion,
            lastSetupVersion = lastSetupVersion,
            updateDetected  = updateDetected,
            windowsOverview = windowsOverview,
            choices = choices,
        }
        gfx.init(setupWindowTitle(setupUiLabel()), SETUP_MENU_DEFAULT_W, SETUP_MENU_DEFAULT_H, 0, 120, 80)
        setupScheduleMenuTick(SETUP_MENU)
        return choices
    end

    function shouldSkipMacBootstrap(runtime)
        if OS ~= "macOS" then return false end
        if not PATH_HELPER then return false end
        local guardPath = PATH_HELPER.getBootstrapGuardPath(runtime.runtimeState, PATH_SEP)
        if not guardPath or guardPath == "" or not fileExists(guardPath) then return false end
        local guard = readBootstrapGuard(guardPath)
        if tostring(guard.STATUS or "") ~= "ok" or tostring(guard.REASON or "") ~= "completed" then
            return false
        end
        local stateFile = runtime.runtimeState .. PATH_SEP .. "bootstrap.env"
        if not fileExists(stateFile) then return false end
        local state = parseStateFile(stateFile)
        if not state or next(state) == nil then return false end
        if state.RUNTIME_BASE and state.RUNTIME_BASE ~= "" and runtime.base and runtime.base ~= "" then
            if not PATH_HELPER.pathEquals(state.RUNTIME_BASE, runtime.base, OS) then return false end
        end
        local verification = verifyRuntimePaths(state)
        local ok = verification and verification.pythonOk and verification.ffmpegOk and #(verification.errors or {}) == 0
        if not ok then return false end
        local logFile = runtime.runtimeLogs .. PATH_SEP .. "bootstrap.log"
        return true, stateFile, logFile, state
    end

    function showSkippedMacBootstrapFinalWindow(runtime, separatorScript)
        local skip, stateFile, logFile, state = shouldSkipMacBootstrap(runtime)
        if not skip then
            return false
        end
        local result = safePerformPostBootstrap(runtime, stateFile, logFile, true, state, separatorScript)
        showDeferredFinalWindow(runtime, stateFile, logFile, result.finalMessage, result.success, separatorScript)
        return true
    end

    function finishBootstrapAndShow(runtime, separatorScript)
        local bootstrapSuccess, stateFile, logFile, bootstrapState = runBootstrap(runtime)
        local result = safePerformPostBootstrap(runtime, stateFile, logFile, bootstrapSuccess, bootstrapState, separatorScript)
        if OS == "Windows" then
            showStatusWindow(stateFile, logFile, table.concat(result.finalMessage, "\n"))
        else
            showDeferredFinalWindow(runtime, stateFile, logFile, result.finalMessage, result.success, separatorScript)
        end
    end

    -- Test seam: when a headless test harness dofile()s this script to
    -- reach the pure/global helper functions defined above (e.g. to test
    -- buildCheckOnlyVerdict/buildLinuxFinalRows directly), it sets this
    -- global first to skip the real auto-invoking setup flow below. This
    -- flag is never set during real REAPER usage, so normal behavior is
    -- unchanged.
    if STEMWERK_SETUP_HEADLESS_TEST then
        return
    end


    local runtime = getRuntimePaths(OS == "Linux" or OS == "macOS")
    if runtime.rejectedOverride then
        -- Issue #137: the saved runtime location belongs to another OS. Nothing is
        -- created, installed or re-saved. The saved value is only removed after an
        -- explicit Yes; any other answer leaves every setting exactly as it was.
        if msgBox("STEMwerk Setup", setupRuntimeBaseRejectionPrompt(runtime), 4) ~= 6 then return end
        if not (reaper and reaper.DeleteExtState) then return end
        reaper.DeleteExtState(EXT_SECTION, "runtimeBase", true)
        runtime = getRuntimePaths(OS == "Linux" or OS == "macOS")
        if runtime.rejectedOverride then return end
    end
    if runtime.directoryWritable == false then
        setupDirectoryCreationFailed(runtime.base)
        return
    end
    if OS ~= "macOS" then
        setExt("runtimeBase", runtime.base)
    end
    local separatorScript = SCRIPT_DIR .. "audio_separator_process.py"
    if OS ~= "macOS" and fileExists(separatorScript) then
        setExt("separatorScript", separatorScript)
    end

    if OS == "Linux" or OS == "macOS" or OS == "Windows" then
        startModularComponentSetup(runtime, separatorScript)
        return
    end
    finishBootstrapAndShow(runtime, separatorScript)
end

end
