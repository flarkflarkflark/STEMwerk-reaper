-- Real-filesystem harness for STEMwerk's directory helpers.
-- Usage: lua run_directory_detection_headless.lua <cases-file>
-- Each input line is "<operation>\t<path>"; each output line is true or false.
local repoRoot = arg[0]:gsub("\\", "/"):match("^(.*)/tests/support/[^/]+$") or "."
local internal = repoRoot .. "/scripts/reaper/_internal/"
local isWindows = package.config:sub(1, 1) == "\\"

-- REAPER is not present: provide the one API makeDir needs, on the real disk.
reaper = {
    GetOS = function() return isWindows and "Win64" or "Other" end,
    RecursiveCreateDirectory = function(path)
        local ok = isWindows
            and os.execute('mkdir "' .. path:gsub("/", "\\") .. '" >nul 2>&1')
            or os.execute('mkdir -p "' .. path .. '" >/dev/null 2>&1')
        return ok and 1 or 0
    end,
}

-- STEMWERK_TEST_REAPER_ERRNO reproduces two REAPER behaviours on the real disk:
-- a failed os.rename reports a stale errno, and directories can be enumerated.
if os.getenv("STEMWERK_TEST_REAPER_ERRNO") == "1" then
    local realRename = os.rename
    os.rename = function(a, b)
        local ok, message = realRename(a, b)
        if ok then return ok end
        return nil, message, 13
    end
    local function list(dir, flags)
        local names, pipe = {}, io.popen('dir /b /a' .. flags .. ' "' .. dir:gsub("/", "\\") .. '" 2>nul')
        for line in pipe:lines() do names[#names + 1] = line end
        pipe:close()
        return names
    end
    reaper.EnumerateSubdirectories = function(dir, index) return list(dir, ":d")[index + 1] end
    reaper.EnumerateFiles = function(dir, index) return list(dir, ":-d")[index + 1] end
end

local system = dofile(internal .. "STEMwerk_System.lua")
dofile(internal .. "STEMwerk_Log.lua")

local setupSource = assert(io.open(internal .. "STEMwerk_Setup_Internal.lua", "rb")):read("*a")
local body = assert(setupSource:match("(function setupDirectoryExists%(path%).-\r?\nend)\r?\n"))
local env = setmetatable({
    RAW_SCRIPT_DIR = internal,
    pathExists = function(path) return os.rename(path, path) == true end,
    setupPosixFilesystemCapture = function(_, path)
        return os.execute('[ -d "' .. path .. '" ]') and 0 or 1, "directory"
    end,
}, { __index = _G })
assert(load(body, "setupDirectoryExists", "t", env))()

local operations = {
    exists = system.directoryExists,
    writable = system.isWritableDirectory,
    make = system.makeDir,
    log_make = SW_LOG.ensureDir,
    setup_exists = env.setupDirectoryExists,
}

for line in io.lines(arg[1]) do
    local operation, path = line:match("^([%w_]+)\t(.*)$")
    print(tostring(assert(operations[operation], operation)(path) == true))
end
