-- STEMwerk_System.lua
-- Low-level OS/path/command/temp helpers.
-- Loaded via dofile() from STEMwerk.lua; returns a helper table.

local M = {}

function M.getOS()
    local ros = ""
    if reaper and reaper.GetOS then
        ros = tostring(reaper.GetOS() or "")
    end
    if ros:match("Win") then return "Windows" end
    if ros:match("OSX") or ros:match("macOS") then return "macOS" end
    return "Linux"
end

function M.getArch()
    local arch = ""
    if M.getOS() == "Windows" then
        arch = tostring(os.getenv("PROCESSOR_ARCHITEW6432") or os.getenv("PROCESSOR_ARCHITECTURE") or "")
    else
        local handle = io.popen("uname -m 2>/dev/null", "r")
        if handle then
            arch = tostring(handle:read("*l") or "")
            handle:close()
        end
    end

    arch = arch:lower():gsub("^%s+", ""):gsub("%s+$", "")
    if arch == "amd64" then return "x86_64" end
    if arch == "arm64e" then return "arm64" end
    return arch
end

local SYSTEM_OS = rawget(_G, "OS") or M.getOS()
local SYSTEM_PATH_SEP = rawget(_G, "PATH_SEP")
    or ((package.config and package.config:sub(1, 1)) or (SYSTEM_OS == "Windows" and "\\" or "/"))

local function currentOS()
    return rawget(_G, "OS") or SYSTEM_OS
end

local function currentPathSep()
    return rawget(_G, "PATH_SEP") or SYSTEM_PATH_SEP
end

function M.isAbsolutePath(p)
    if not p or p == "" then return false end
    if p:match("^%a:[/\\]") then return true end -- Windows drive
    if p:sub(1, 1) == "/" then return true end -- POSIX
    return false
end

function M.fileExists(path)
    if not path or path == "" then return false end
    local f = io.open(path, "r")
    if f then f:close(); return true end
    return false
end

function M.quoteArg(s)
    local osName = type(currentOS) == "function" and currentOS() or rawget(_G, "OS")
    if not osName and reaper and reaper.GetOS then
        osName = tostring(reaper.GetOS() or ""):match("Win") and "Windows" or nil
    end
    if not osName and package and package.config then
        osName = package.config:sub(1, 1) == "\\" and "Windows" or "Linux"
    end
    if osName ~= "Windows" then
        s = tostring(s)
        if s:find('"') then
            s = s:gsub('"', '\\"')
        end
        if s:find("%s") then
            return '"' .. s .. '"'
        end
        return s
    end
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

function M.shellQuoteSingle(s)
    return "'" .. tostring(s):gsub("'", "'\"'\"'") .. "'"
end

-- Get home directory (cross-platform)
function M.getHome()
    if currentOS() == "Windows" then
        return os.getenv("USERPROFILE") or "C:\\Users\\Default"
    end
    return os.getenv("HOME") or "/tmp"
end

function M.isFlatpak()
    local id = os.getenv("FLATPAK_ID")
    if id and id ~= "" then return true end
    local container = os.getenv("container")
    if container and container:lower():find("flatpak") then return true end
    return false
end

function M.getFlatpakTempBase()
    if not M.isFlatpak() then return nil end
    local home = os.getenv("HOME") or "/tmp"
    return home .. "/.cache/STEMwerk"
end

-- Get temp directory (cross-platform)
function M.getTempDir()
    if currentOS() == "Windows" then
        return os.getenv("TEMP") or os.getenv("TMP") or "C:\\Temp"
    end
    local flatpakTemp = M.getFlatpakTempBase()
    if flatpakTemp then return flatpakTemp end
    return os.getenv("TMPDIR") or "/tmp"
end

-- The directory test depends on the real host filesystem, not on the OS a
-- caller may be simulating through the OS / PATH_SEP globals.
local HOST_IS_WINDOWS = package.config:sub(1, 1) == "\\"

-- The Windows C runtime cannot open a directory, and opening "<file>\\."
-- succeeds there, so the POSIX "/." probe gives the inverse answer. Renaming a
-- path with a trailing separator onto itself succeeds only for a directory.
-- The rename fails for a directory that may not be renamed (no delete right, in
-- use, drive root). REAPER leaves errno stale after a failed os.rename, so
-- inside REAPER those cases are settled by directory enumeration instead.
local function enumeratesEntries(dir)
    reaper.EnumerateSubdirectories(dir, -1)
    reaper.EnumerateFiles(dir, -1)
    return reaper.EnumerateSubdirectories(dir, 0) ~= nil or reaper.EnumerateFiles(dir, 0) ~= nil
end

local function listedAsSubdirectory(parent, name)
    reaper.EnumerateSubdirectories(parent, -1)
    local index = 0
    while true do
        local entry = reaper.EnumerateSubdirectories(parent, index)
        if not entry then return false end
        if entry:lower() == name:lower() then return true end
        index = index + 1
    end
end

local function windowsDirectoryExists(path)
    local f = io.open(path, "r")
    if f then f:close(); return false end
    local trimmed = path:gsub("[/\\]+$", "")
    local probe = trimmed .. "\\"
    local renamed, _, renameCode = os.rename(probe, probe)
    if renamed then return true end
    if not (reaper and reaper.EnumerateSubdirectories and reaper.EnumerateFiles) then
        return renameCode == 13
    end
    if enumeratesEntries(probe) then return true end
    local isRoot = trimmed == "" or trimmed:match("^%a:$") or trimmed:match("^\\\\[^\\]+\\[^\\]+$")
    if isRoot then
        -- An empty root has no parent to list; opening "X:" reports EACCES.
        local _, _, openCode = io.open(trimmed, "r")
        return openCode == 13
    end
    local parent, name = trimmed:match("^(.*)[/\\]([^/\\]+)$")
    if not parent then parent, name = ".", trimmed end
    return listedAsSubdirectory(parent .. "\\", name)
end

local function directoryExists(path)
    if type(path) ~= "string" or path == "" or path:find("%z") or path:find("[\r\n]") then return false end
    if HOST_IS_WINDOWS then return windowsDirectoryExists(path) end
    local f = io.open(path .. "/.", "r")
    if f then f:close(); return true end
    return false
end

M.directoryExists = directoryExists

-- Existence does not imply write access. Callers that are about to store
-- results use this to fail early with an honest answer.
function M.isWritableDirectory(path)
    if not directoryExists(path) then return false end
    local stamp = (reaper and reaper.time_precise) and reaper.time_precise() or os.clock()
    local probe = path:gsub("[/\\]+$", "") .. (HOST_IS_WINDOWS and "\\" or "/")
        .. ".stemwerk_write_probe_" .. tostring(os.time()) .. "_" .. tostring(math.floor(stamp * 1000000))
    local existing = io.open(probe, "r")
    if existing then existing:close(); return false end
    local f = io.open(probe, "w")
    if not f then return false end
    local written = f:write("probe") ~= nil
    local closed = f:close()
    os.remove(probe)
    return written and closed == true
end

-- Create directory (cross-platform)
function M.makeDir(path)
    if type(path) ~= "string" or path == "" or path:find("%z") or path:find("[\r\n]") then return false end
    if directoryExists(path) then return true end
    if reaper and reaper.RecursiveCreateDirectory then
        local ok, result = pcall(reaper.RecursiveCreateDirectory, path, 0)
        return ok and type(result) == "number" and result > 0 and directoryExists(path)
    end
    if currentOS() == "Windows" then return false end
    os.execute('mkdir -p "' .. path .. '"')
    return directoryExists(path)
end

-- Suppress stderr (cross-platform)
function M.suppressStderr()
    return currentOS() == "Windows" and " 2>nul" or " 2>/dev/null"
end

function M.normalizePath(p)
    if not p then return "" end
    local norm = tostring(p)
    if currentOS() == "Windows" then
        norm = norm:gsub("/", "\\")
        norm = norm:lower()
    else
        norm = norm:gsub("\\", "/")
    end
    return norm
end

function M.pathJoin(a, b)
    if a == "" then return b end
    local last = a:sub(-1)
    if last == "/" or last == "\\" then
        return a .. b
    end
    return a .. currentPathSep() .. b
end

function M.parseExecProcessResult(result)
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

function M.exec_capture(cmd, timeoutMs)
    if type(cmd) ~= "string" or cmd == "" or cmd:find("%z") or cmd:find("[\r\n]") then return -1, "" end
    timeoutMs = timeoutMs or 8000
    if reaper and reaper.ExecProcess then
        if SW_LOG.isWindows() and SW_LOG.commandNeedsWindowsShell(cmd) then
            cmd = SW_LOG.wrapCmdForWindows(cmd)
            if not cmd then return -1, "" end
        end
        local rc, out = M.parseExecProcessResult(reaper.ExecProcess(cmd, timeoutMs))
        out = out or ""
        SW_LOG.logExecResult(cmd, rc, out)
        if out ~= "" then
            return tonumber(rc) or -1, out
        end
        if M.isFlatpak() and currentOS() ~= "Windows" then
            debugLog("exec_capture: ExecProcess empty -> flatpak sandbox file fallback")
            local home = os.getenv("HOME") or ""
            local sep = currentPathSep()
            local cachePath = home .. sep .. ".cache" .. sep .. "stemwerk_exec_out.txt"
            local inner = "mkdir -p $HOME/.cache && " .. cmd .. " > $HOME/.cache/stemwerk_exec_out.txt 2>&1"
            local sandboxCmd = "sh -lc " .. M.shellQuoteSingle(inner)
            local rc2 = M.parseExecProcessResult(reaper.ExecProcess(sandboxCmd, timeoutMs))
            local f = io.open(cachePath, "r")
            local content = ""
            if f then
                content = f:read("*a") or ""
                f:close()
                os.remove(cachePath)
            end
            if content ~= "" then
                SW_LOG.logExecResult(sandboxCmd, rc2, content)
                return tonumber(rc2) or tonumber(rc) or -1, content
            end
            debugLog("exec_capture: sandbox fallback empty -> flatpak-spawn host fallback")
            local hostCmd = "flatpak-spawn --host sh -lc " .. M.shellQuoteSingle(inner)
            local rc3 = M.parseExecProcessResult(reaper.ExecProcess(hostCmd, timeoutMs))
            local f2 = io.open(cachePath, "r")
            local content2 = ""
            if f2 then
                content2 = f2:read("*a") or ""
                f2:close()
                os.remove(cachePath)
            end
            if content2 ~= "" then
                SW_LOG.logExecResult(hostCmd, rc3, content2)
                return tonumber(rc3) or tonumber(rc) or -1, content2
            end
        end
        return tonumber(rc) or -1, out
    end
    if currentOS() == "Windows" then return -1, "" end
    local ok = os.execute(cmd)
    local rc = (ok == true or ok == 0) and 0 or 1
    SW_LOG.logExecResult(cmd, rc, "")
    return rc, ""
end

function M.execProcess(cmd, timeoutMs)
    timeoutMs = timeoutMs or 8000
    local rc, out = M.exec_capture(cmd, timeoutMs)
    return tonumber(rc) or -1, out or ""
end

-- Execute command without showing a window (Windows-specific)
-- On Windows, os.execute() shows a brief CMD flash. This avoids that.
local uniqueTempCounter = 0

function M.uniqueTempPath(prefix, extension)
    uniqueTempCounter = uniqueTempCounter + 1
    local precise = (reaper and reaper.time_precise) and reaper.time_precise() or os.clock() or 0
    return M.getTempDir() .. currentPathSep() .. tostring(prefix or "STEMwerk_")
        .. tostring(os.time()) .. "_" .. tostring(math.floor(precise * 1000000))
        .. "_" .. tostring(math.random(0, 2147483647)) .. "_" .. tostring(uniqueTempCounter)
        .. tostring(extension or "")
end

local BASE64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"

local function base64(value)
    local out = {}
    for i = 1, #value, 3 do
        local a, b, c = value:byte(i, i + 2)
        local n = a * 65536 + (b or 0) * 256 + (c or 0)
        local i1, i2 = math.floor(n / 262144) % 64, math.floor(n / 4096) % 64
        local i3, i4 = math.floor(n / 64) % 64, n % 64
        out[#out + 1] = BASE64:sub(i1 + 1, i1 + 1) .. BASE64:sub(i2 + 1, i2 + 1)
            .. (b and BASE64:sub(i3 + 1, i3 + 1) or "=") .. (c and BASE64:sub(i4 + 1, i4 + 1) or "=")
    end
    return table.concat(out)
end

-- Windows PowerShell 5.1 reads a script without a byte order mark in the ANSI code page.
-- REAPER hands out UTF-8 paths and os.getenv ANSI ones, so one script would hold both:
-- a text with such letters travels as bytes, decoded with the encoding it really has.
local function windowsPsLiteral(value)
    if value == nil then return nil end
    local text = tostring(value)
    if text:find("%z") or text:find("[\r\n]") then return nil end
    if text:find("[\128-\255]") then
        local encoding = (utf8 and utf8.len(text)) and "UTF8" or "Default"
        return "([Text.Encoding]::" .. encoding .. ".GetString([Convert]::FromBase64String('" .. base64(text) .. "')))"
    end
    return "'" .. text:gsub("'", "''") .. "'"
end
M.windowsPsLiteral = windowsPsLiteral

-- Windows reads a .vbs file in the ANSI code page, so letters such as "ö" are written as character codes.
local function windowsVbsLiteral(value)
    if value == nil then return nil end
    local text = tostring(value)
    if text:find("%z") or text:find("[\r\n]") then return nil end
    text = text:gsub('"', '""')
    if text:find("[\128-\255]") and utf8 and utf8.len(text) then
        text = text:gsub("[\194-\244][\128-\191]+", function(letter)
            local code = utf8.codepoint(letter)
            if code < 0x10000 then return '" & ChrW(' .. code .. ') & "' end
            code = code - 0x10000
            return ('" & ChrW(%d) & ChrW(%d) & "'):format(0xD800 + (code >> 10), 0xDC00 + (code & 0x3FF))
        end)
    end
    return '"' .. text .. '"'
end
M.windowsVbsLiteral = windowsVbsLiteral

local function writeLauncherFile(path, content)
    local file = io.open(path, "w")
    if not file then return false end
    local wrote = file:write(content)
    local closed = file:close()
    return wrote ~= nil and closed ~= nil
end

-- The PowerShell lines that start $p with its output copied to two files by .NET, for paths
-- Start-Process cannot redirect to. Every argument is a PowerShell expression.
function M.windowsRedirectedStart(file, arguments, stdoutPath, stderrPath, workingDir)
    return {
        "  $si = New-Object System.Diagnostics.ProcessStartInfo",
        "  $si.FileName = " .. file,
        "  $si.Arguments = " .. arguments .. " -join ' '",
        workingDir and ("  $si.WorkingDirectory = " .. workingDir) or "",
        "  $si.UseShellExecute = $false",
        "  $si.CreateNoWindow = $true",
        "  $si.RedirectStandardOutput = $true",
        "  $si.RedirectStandardError = $true",
        "  $p = [System.Diagnostics.Process]::Start($si)",
        "  $targets = @(" .. stdoutPath .. ", " .. stderrPath .. ") | ForEach-Object { "
            .. "New-Object IO.FileStream($_, 'Create', 'Write', 'ReadWrite', 1) }",
        "  $copies = @($p.StandardOutput.BaseStream.CopyToAsync($targets[0]), "
            .. "$p.StandardError.BaseStream.CopyToAsync($targets[1]))",
    }
end
M.windowsRedirectedEnd = "  $null = [Threading.Tasks.Task]::WaitAll([Threading.Tasks.Task[]]$copies, 5000); "
    .. "$targets | ForEach-Object { $_.Dispose() }"

function M.writeWindowsProcessLauncher(opts)
    if currentOS() ~= "Windows" or type(opts) ~= "table" then return nil, "invalid_launcher_options" end
    local names = {
        "pythonPath", "separatorScript", "inputFile", "outputDir", "model", "device",
        "stdoutFile", "stderrFile", "pidFile", "doneFile", "exitCodeFile", "execLogPath",
        "jobTag", "runId", "jobId", "runDirName", "runStartedUtc", "psPath", "vbsPath",
    }
    for _, name in ipairs(names) do
        if opts[name] == nil or not windowsPsLiteral(opts[name]) then return nil, "invalid_" .. name end
    end
    local optional = { workflowMode = "", workflowSource = "", requestedStage2Model = "", expectedWorkflowAdapter = "" }
    for name in pairs(optional) do
        if opts[name] == nil then opts[name] = optional[name] end
        if not windowsPsLiteral(opts[name]) then return nil, "invalid_" .. name end
    end
    local powershellPath = opts.powershellPath or "powershell.exe"
    local wscriptPath = opts.wscriptPath or "wscript.exe"
    local runIdVariable = opts.runIdVariable or "STEMWERK_RUN_ID"
    local pythonPathCleanup = opts.pythonPathCleanup or "Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue;"
    local processStart = opts.processStart or "Start-Process -FilePath $py -ArgumentList $args"
    if runIdVariable ~= "STEMWERK_RUN_ID"
        or pythonPathCleanup ~= "Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue;"
        or processStart ~= "Start-Process -FilePath $py -ArgumentList $args" then
        return nil, "invalid_launcher_contract"
    end
    local psPathQuoted = M.quoteArg(opts.psPath)
    local vbsPathQuoted = M.quoteArg(opts.vbsPath)
    local powershellQuoted = M.quoteArg(powershellPath)
    local wscriptQuoted = M.quoteArg(wscriptPath)
    if not (psPathQuoted and vbsPathQuoted and powershellQuoted and wscriptQuoted) then return nil, "invalid_launcher_path" end

    local workerValues = {
        "-u", opts.separatorScript, opts.inputFile, opts.outputDir,
        "--model", opts.model, "--device", opts.device,
    }
    for _, entry in ipairs({
        { "workflowMode", "--workflow-mode" },
        { "workflowSource", "--workflow-source" },
        { "requestedStage2Model", "--requested-stage2-model" },
        { "expectedWorkflowAdapter", "--expected-workflow-adapter" },
    }) do
        if opts[entry[1]] ~= "" then
            workerValues[#workerValues + 1] = entry[2]
            workerValues[#workerValues + 1] = opts[entry[1]]
        end
    end
    local workerArgs = {}
    for _, value in ipairs(workerValues) do
        local quoted = M.quoteArg(value)
        local literal = quoted and windowsPsLiteral(quoted)
        if not literal then return nil, "invalid_worker_argument" end
        workerArgs[#workerArgs + 1] = literal
    end

    local lines = {
        "$ErrorActionPreference = 'Stop'",
        "$env:STEMWERK_LOG_PATH = " .. windowsPsLiteral(opts.execLogPath),
        "$env:STEMWERK_JOB_TAG = " .. windowsPsLiteral(opts.jobTag),
        "$env:STEMWERK_PROCESSING_MAY_DOWNLOAD = 'no'",
        "$env:" .. runIdVariable .. " = " .. windowsPsLiteral(opts.runId),
        "$env:STEMWERK_JOB_ID = " .. windowsPsLiteral(opts.jobId),
        "$env:STEMWERK_RUN_DIR_NAME = " .. windowsPsLiteral(opts.runDirName),
        "$env:STEMWERK_RUN_STARTED_UTC = " .. windowsPsLiteral(opts.runStartedUtc),
        pythonPathCleanup,
        "Remove-Item Env:PYTHONHOME -ErrorAction SilentlyContinue",
        "$workerArgs = @(" .. table.concat(workerArgs, ", ") .. ")",
        "$py = " .. windowsPsLiteral(opts.pythonPath),
        "$args = $workerArgs",
        "$exitCode = 1",
        "try {",
    }
    local function append(more)
        for i = 1, #more do lines[#lines + 1] = more[i] end
    end
    -- Start-Process cannot create its redirect files under a folder with [ ]; .NET takes the
    -- paths as they are.
    local bracketed = (opts.outputDir .. opts.stdoutFile .. opts.stderrFile):find("[%[%]]") ~= nil
    append(bracketed and M.windowsRedirectedStart("$py", "$args", windowsPsLiteral(opts.stdoutFile),
        windowsPsLiteral(opts.stderrFile), windowsPsLiteral(opts.outputDir)) or {
        "  $workerStart = @{",
        "    WorkingDirectory = " .. windowsPsLiteral(opts.outputDir),
        "    PassThru = $true",
        "    RedirectStandardOutput = " .. windowsPsLiteral(opts.stdoutFile),
        "    RedirectStandardError = " .. windowsPsLiteral(opts.stderrFile),
        "  }",
        "  if ([System.Environment]::OSVersion.Platform -eq [System.PlatformID]::Win32NT) { $workerStart.WindowStyle = 'Hidden' }",
        "  $p = " .. processStart .. " @workerStart",
    })
    append({
        -- Without an open handle PowerShell cannot read the exit code and a failure reads as 0.
        "  $null = $p.Handle",
        "  Set-Content -LiteralPath " .. windowsPsLiteral(opts.pidFile) .. " -Value $p.Id -Encoding ascii",
        -- A cancel that came before the process id was on disk left this marker.
        "  if (Test-Path -LiteralPath " .. windowsPsLiteral(opts.pidFile .. ".cancel")
            .. ") { & taskkill.exe /PID $p.Id /T /F | Out-Null }",
        "  $p.WaitForExit()",
        bracketed and M.windowsRedirectedEnd or "",
        "  if ($null -ne $p.ExitCode) { $exitCode = [int]$p.ExitCode }",
        "} catch {",
        "  Add-Content -LiteralPath " .. windowsPsLiteral(opts.stderrFile) .. " -Value ($_ | Out-String) -Encoding utf8",
        "}",
        "Set-Content -LiteralPath " .. windowsPsLiteral(opts.exitCodeFile) .. " -Value $exitCode -Encoding ascii",
        "if ($exitCode -eq 0) { Set-Content -LiteralPath " .. windowsPsLiteral(opts.doneFile) .. " -Value 'DONE' -Encoding ascii }",
        "else { Set-Content -LiteralPath " .. windowsPsLiteral(opts.doneFile) .. " -Value 'ERROR' -Encoding ascii }",
    })
    os.remove(opts.pidFile .. ".cancel")
    if not writeLauncherFile(opts.psPath, table.concat(lines, "\n") .. "\n") then return nil, "powershell_write_failed" end

    local psCommand = powershellQuoted .. " -NoProfile -ExecutionPolicy Bypass -File " .. psPathQuoted
    local vbsCommand = windowsVbsLiteral(psCommand)
    if not vbsCommand then return nil, "vbscript_transport_failed" end
    local vbs = table.concat({
        'Set sh = CreateObject("WScript.Shell")',
        "cmd = " .. vbsCommand,
        "sh.Run cmd, 0, " .. (opts.wait and "True" or "False"),
        "",
    }, "\n")
    if not writeLauncherFile(opts.vbsPath, vbs) then return nil, "vbscript_write_failed" end
    return { psPath = opts.psPath, vbsPath = opts.vbsPath, command = wscriptQuoted .. " " .. vbsPathQuoted }
end

-- The Windows launcher writes a process id as soon as Python runs. When there is none after this time, a
-- virus scanner or a Windows setting stopped the launcher and nothing will follow. The run then ends like
-- any other failed run, with its own explanation, instead of waiting for ever.
local WORKER_START_LIMIT_SECONDS = 90

function M.endRunThatNeverStarted(run)
    if currentOS() ~= "Windows" or not run.startTime or not run.pidFile
        or os.time() - run.startTime < WORKER_START_LIMIT_SECONDS then
        return false
    end
    for _, path in ipairs({ run.pidFile, run.doneFile }) do
        local file = io.open(path, "r")
        if file then file:close(); return false end
    end
    local function put(path, mode, text)
        local file = path and io.open(path, mode)
        if file then file:write(text); file:close() end
        return file ~= nil
    end
    put(run.pidFile .. ".cancel", "w", "") -- a launcher that is only very late stops its worker again
    put(run.logFile, "a", "STEMWERK_ERROR_CLASS=worker_never_started\n")
    put(run.exitCodeFile, "w", "-1\n")
    return put(run.doneFile, "w", "ERROR\n")
end

function M.execHidden(cmd)
    cmd = tostring(cmd or "")
    if cmd == "" or cmd:find("%z") or cmd:find("[\r\n]") then return false end
    debugLog("execHidden called")
    debugLog("  Command: " .. cmd:sub(1, 200) .. (cmd:len() > 200 and ".." or ""))
    if currentOS() == "Windows" then
        local directCmd = cmd:gsub("%s+2>nul%s*$", "")
        if reaper and reaper.ExecProcess and not SW_LOG.commandNeedsWindowsShell(directCmd) then
            reaper.ExecProcess(directCmd, 0)
            return true
        end

        local vbsPath = M.uniqueTempPath("STEMwerk_exec_", ".vbs")
        local shellCmd = SW_LOG.wrapCmdForWindows(directCmd)
        local commandLiteral = shellCmd and windowsVbsLiteral(shellCmd)
        if not commandLiteral then return false end
        local vbs = table.concat({
            "On Error Resume Next",
            "Dim sh, p",
            'Set sh = CreateObject("WScript.Shell")',
            "Set p = sh.Exec(" .. commandLiteral .. ")",
            "Do While p.Status = 0",
            "  WScript.Sleep 50",
            "Loop",
            "",
        }, "\n")
        if not writeLauncherFile(vbsPath, vbs) then return false end
        local quotedWscript = M.quoteArg("wscript.exe")
        local quotedVbs = M.quoteArg(vbsPath)
        if not (quotedWscript and quotedVbs) then return false end
        local wscriptCmd = quotedWscript .. " " .. quotedVbs
        if not (reaper and reaper.ExecProcess) then return false end
        reaper.ExecProcess(wscriptCmd, 0)
        os.remove(vbsPath)
        return true
    end
    os.execute(cmd)
    return true
end

return M
