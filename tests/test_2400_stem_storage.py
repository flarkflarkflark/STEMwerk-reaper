"""2.4.0.0: where generated stem files are kept, and that they are never lost."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REAPER_DIR = ROOT / "scripts" / "reaper"
HELPERS = REAPER_DIR / "_internal" / "STEMwerk_Helpers.lua"
MAIN = REAPER_DIR / "STEMwerk.lua"
LUA = shutil.which("lua") or shutil.which("lua5.4") or shutil.which("lua5.3")

pytestmark = pytest.mark.skipif(not LUA, reason="lua unavailable")


def _lua_str(value):
    return "[==[" + str(value).replace("\\", "/") + "]==]"


def _run(tmp_path, body):
    driver = tmp_path / "driver.lua"
    driver.write_text(body, encoding="utf-8")
    result = subprocess.run([LUA, str(driver)], capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


# ---------------------------------------------------------------------------
# The file operations and the storage choice, on the real helper module
# ---------------------------------------------------------------------------

def _helpers_prelude(tmp_path, project_file="song.rpp"):
    project = tmp_path / "project"
    run = tmp_path / "STEMwerk_run"
    custom = tmp_path / "custom"
    for folder in (project, run, custom):
        folder.mkdir(exist_ok=True)
    for name in ("vocals", "drums", "extra"):
        (run / f"{name}.wav").write_bytes(name.encode() * 1000)
    projfn = str(project / project_file).replace("\\", "/") if project_file else ""
    return f"""
local ext = {{}}
reaper = {{
    EnumProjects = function(i) if i == -1 or i == 0 then return "proj", {_lua_str(projfn)} end end,
    -- An unsaved project reports REAPER's default recording folder.
    GetProjectPathEx = function() return {_lua_str(project)} end,
    GetExtState = function(_, key) return ext[key] or "" end,
    SetExtState = function(_, key, value) ext[key] = value end,
}}
EXT_SECTION, PATH_SEP, OS = "STEMwerk", "/", "Linux"
SETTINGS = {{ language = "en", stemFileDestination = "project_media", customStemDir = "" }}
STEMS = {{ {{ name = "Vocals" }}, {{ name = "Drums" }} }}
SW_LOG = {{ logExecResult = function() end }}
debugLog = function() end
T = function(key) return key end
HELPERS = {{}}
dofile({_lua_str(HELPERS)})
HELPERS.configure({{ makeDir = function() end }})
local PROJECT, RUN, CUSTOM = {_lua_str(project)}, {_lua_str(run)}, {_lua_str(custom)}
local function read(path) local f = io.open(path, "rb") if not f then return nil end
    local d = f:read("*a") f:close() return d end
local function write(path, data) local f = assert(io.open(path, "wb")) f:write(data) f:close() end
local function stems() return {{ vocals = RUN .. "/vocals.wav", drums = RUN .. "/drums.wav" }} end
"""


def test_copy_and_move_never_overwrite(tmp_path):
    _run(tmp_path, _helpers_prelude(tmp_path) + """
local src, dst = RUN .. "/vocals.wav", PROJECT .. "/kept.wav"
write(dst, "already here")
assert(HELPERS.copyFile(src, dst) == false, "copy overwrote")
assert(read(dst) == "already here")
-- POSIX rename replaces an existing file; the move must not get that far.
os.rename = function(a, b) write(b, read(a)) os.remove(a) return true end
assert(HELPERS.moveFile(src, dst) == false, "move overwrote")
assert(read(dst) == "already here" and read(src), "source or target changed")
""")


@pytest.mark.parametrize("fault", ["write", "close", "truncate"])
def test_incomplete_copy_keeps_the_original(tmp_path, fault):
    _run(tmp_path, _helpers_prelude(tmp_path) + f"""
local FAULT = "{fault}"
local realOpen = io.open
io.open = function(path, mode)
    local handle, err = realOpen(path, mode)
    if not handle or mode ~= "wb" then return handle, err end
    return {{
        write = function(_, chunk)
            if FAULT == "write" then return nil, "No space left on device" end
            if FAULT == "truncate" then chunk = chunk:sub(1, #chunk // 2) end
            handle:write(chunk)
            return true
        end,
        close = function()
            handle:close()
            if FAULT == "close" then return nil, "No space left on device" end
            return true
        end,
    }}
end
os.rename = function() return nil, "cross-device link" end
local src, dst = RUN .. "/vocals.wav", PROJECT .. "/copy.wav"
assert(HELPERS.moveFile(src, dst) == false, "reported success")
io.open = realOpen
assert(read(src) == ("vocals"):rep(1000), "original lost")
assert(read(dst) == nil, "partial copy left behind")
""")


def test_move_across_drives_verifies_then_removes(tmp_path):
    _run(tmp_path, _helpers_prelude(tmp_path) + """
os.rename = function() return nil, "cross-device link" end
assert(HELPERS.moveFile(RUN .. "/vocals.wav", PROJECT .. "/moved.wav") == true)
assert(read(PROJECT .. "/moved.wav") == ("vocals"):rep(1000))
assert(read(RUN .. "/vocals.wav") == nil)
""")


def test_saved_project_takes_the_stems_without_overwriting(tmp_path):
    _run(tmp_path, _helpers_prelude(tmp_path) + """
write(PROJECT .. "/Verse - Vocals.wav", "older take")
local out = HELPERS.finalizeStemFiles(stems(), "Lead", "Verse", STEMS)
assert(out.vocals == PROJECT .. "/Verse - Vocals_2.wav", out.vocals)
assert(out.drums == PROJECT .. "/Verse - Drums.wav", out.drums)
assert(read(PROJECT .. "/Verse - Vocals.wav") == "older take")
assert(read(out.vocals) == ("vocals"):rep(1000))
assert(#HELPERS.takeStorageNoteLines() == 0)
""")


def test_unsaved_project_stays_in_temp_and_says_so(tmp_path):
    _run(tmp_path, _helpers_prelude(tmp_path, project_file="") + """
assert(HELPERS.getProjectMediaDir() == nil, "unsaved project offered a folder")
local out = HELPERS.finalizeStemFiles(stems(), "Lead", "Verse", STEMS)
assert(out.vocals == RUN .. "/vocals.wav" and out.drums == RUN .. "/drums.wav")
assert(read(PROJECT .. "/Verse - Vocals.wav") == nil)
local lines = HELPERS.takeStorageNoteLines()
assert(#lines == 1 and lines[1] == "stem_storage_unsaved_note", tostring(lines[1]))
assert(#HELPERS.takeStorageNoteLines() == 0, "note repeated")
""")


def test_custom_folder_works_without_a_saved_project(tmp_path):
    _run(tmp_path, _helpers_prelude(tmp_path, project_file="") + """
SETTINGS.stemFileDestination, SETTINGS.customStemDir = "custom", CUSTOM
local out = HELPERS.finalizeStemFiles(stems(), "Lead", "Verse", STEMS)
assert(out.vocals == CUSTOM .. "/Verse - Vocals.wav", out.vocals)
assert(#HELPERS.takeStorageNoteLines() == 0)
""")


def test_failed_move_points_at_the_existing_file_and_says_so(tmp_path):
    _run(tmp_path, _helpers_prelude(tmp_path) + """
SETTINGS.stemFileDestination, SETTINGS.customStemDir = "custom", CUSTOM .. "/no/such/folder"
local out = HELPERS.finalizeStemFiles(stems(), "Lead", "Verse", STEMS)
assert(out.vocals == RUN .. "/vocals.wav" and read(out.vocals), "item would point nowhere")
local lines = HELPERS.takeStorageNoteLines()
assert(#lines == 1 and lines[1]:find("stem_storage_move_failed_note", 1, true), tostring(lines[1]))
""")


def test_outputs_outside_the_stem_set_are_not_dropped(tmp_path):
    _run(tmp_path, _helpers_prelude(tmp_path) + """
local input = stems()
input.extra = RUN .. "/extra.wav"
local out = HELPERS.finalizeStemFiles(input, "Lead", "Verse", STEMS)
assert(out.extra == RUN .. "/extra.wav", tostring(out.extra))
""")


@pytest.mark.parametrize("answer", ["switch", "keep"])
def test_a_stored_temp_choice_is_asked_about_once(tmp_path, answer):
    _run(tmp_path, _helpers_prelude(tmp_path) + f"""
ext.stemFileDestination, SETTINGS.stemFileDestination = "temp", "temp"
local modal = HELPERS.storagePromptModal()
assert(modal, "no question")
assert(SETTINGS.stemFileDestination == "temp", "changed before the answer")
if "{answer}" == "switch" then modal.onSubmit() else modal.onCancel() end
local expected = "{answer}" == "switch" and "project_media" or "temp"
assert(SETTINGS.stemFileDestination == expected, SETTINGS.stemFileDestination)
assert(ext.stemFileDestination == expected, "answer not stored")
SETTINGS.stemFileDestination = "temp"
ext.stemFileDestination = "temp"
assert(HELPERS.storagePromptModal() == nil, "asked twice")
""")


@pytest.mark.parametrize("stored", ["", "project_media", "custom"])
def test_no_question_without_a_stored_temp_choice(tmp_path, stored):
    _run(tmp_path, _helpers_prelude(tmp_path) + f"""
ext.stemFileDestination = "{stored}"
SETTINGS.stemFileDestination = "{stored or 'project_media'}"
assert(HELPERS.storagePromptModal() == nil)
""")


def test_no_question_in_a_toolbar_quick_action(tmp_path):
    _run(tmp_path, _helpers_prelude(tmp_path) + """
ext.stemFileDestination, SETTINGS.stemFileDestination = "temp", "temp"
HELPERS.suppressStoragePrompt = true
assert(HELPERS.storagePromptModal() == nil)
assert(ext.stemStorageChoiceMade == nil, "a skipped question counted as answered")
""")


def test_main_window_asks_and_quick_actions_do_not():
    source = MAIN.read_text(encoding="utf-8")
    dialog = source[source.index("\nshowStemSelectionDialog = function()"):]
    dialog = dialog[:dialog.index("\nend\n")]
    assert "HELPERS.storagePromptModal()" in dialog
    main = source[source.index("\nmain = function()"):]
    assert re.search(r"HELPERS\.suppressStoragePrompt = quickRunRequested", main)


# ---------------------------------------------------------------------------
# Vocals HQ and De-Reverb in the real completion handler
# ---------------------------------------------------------------------------

def _main_prelude(tmp_path, project_file="song.rpp"):
    project = tmp_path / "project"
    run = tmp_path / "STEMwerk_run"
    custom = tmp_path / "custom"
    for folder in (project, run, custom):
        folder.mkdir(exist_ok=True)
    for name in ("dry", "reverb", "vocals", "instrumental"):
        (run / f"{name}.wav").write_bytes(name.encode() * 1000)
    projfn = str(project / project_file).replace("\\", "/") if project_file else ""
    return f"""
local PROJECT, RUN, CUSTOM = {_lua_str(project)}, {_lua_str(run)}, {_lua_str(custom)}
local tracks = {{}}
local source = {{ __item = true }}
local methods = {{
    GetExtState = function() return "" end,
    EnumProjects = function(i) if i == -1 or i == 0 then return "proj", {_lua_str(projfn)} end end,
    GetProjectPathEx = function() return PROJECT end,
    InsertTrackAtIndex = function(i) table.insert(tracks, i + 1, {{ __track = true, items = {{}} }}) end,
    GetTrack = function(_, i) return tracks[i + 1] end,
    CountTracks = function() return #tracks end,
    GetSetMediaTrackInfo_String = function(track, _, name, set) if set then track.name = name end
        return true, track.name or "Lead" end,
    AddMediaItemToTrack = function(track) local item = {{ __item = true }} table.insert(track.items, item) return item end,
    AddTakeToMediaItem = function(item) item.take = {{}} return item.take end,
    PCM_Source_CreateFromFile = function(path) return {{ path = path }} end,
    SetMediaItemTake_Source = function(take, src) take.source = src end,
    GetMediaItemTake_Source = function(take) return take.source end,
    GetMediaSourceFileName = function(src) return src.path end,
    GetMediaSourceLength = function() return 5, false end,
    GetMediaSourceSampleRate = function() return 44100 end,
    GetMediaSourceNumChannels = function() return 2 end,
    GetMediaItemInfo_Value = function(_, key) if key == "D_LENGTH" then return 5 end return 0 end,
    SetMediaItemInfo_Value = function() return true end,
    ValidatePtr = function(p) return type(p) == "table" and (p.__item or p.__track) or false end,
    ValidatePtr2 = function(_, p) return type(p) == "table" and (p.__item or p.__track) or false end,
    ColorToNative = function() return 0 end,
    GetMousePosition = function() return 0, 0 end,
    GetScreenWidth = function() return 1920 end,
    GetScreenHeight = function() return 1080 end,
}}
reaper = setmetatable({{}}, {{ __index = function(_, k) return methods[k] or function() return nil end end }})
gfx = setmetatable({{ mouse_cap = 0, w = 640, h = 480 }}, {{ __index = function() return function() return 0 end end }})
local path = {_lua_str(MAIN)}
local handle = assert(io.open(path, "r"))
local text = handle:read("*a") handle:close()
assert(load((text:gsub("%s*main%(%)%s*$", "\\n")), "@" .. path))()
SW_LOG.logExecResult = function() end
local messages = {{}}
showMessage = function(title, body) messages[#messages + 1] = tostring(body) end
local result
showResultWindow = function(_, data) result = data end
buildPlusFidelity = function() return {{}} end
WORKFLOW.finishPlusRun = function() end
local function paths()
    local out = {{}}
    for _, track in ipairs(tracks) do
        for _, item in ipairs(track.items) do out[#out + 1] = item.take.source.path end
    end
    table.sort(out)
    return table.concat(out, "|")
end
local function read(p) local f = io.open(p, "rb") if not f then return nil end
    local d = f:read("*a") f:close() return d end
local function gate(ids, plus)
    local output = "OK:"
    for _, id in ipairs(ids) do
        local file = RUN .. "/" .. id .. ".wav"
        output = output .. #file .. ":" .. file
    end
    local ok, reason, stems = DEREVERB_IMPORT.gateDereverbImport({{
        outputDir = RUN, stdoutFile = RUN .. "/stdout", exitCodeFile = RUN .. "/exit", doneFile = RUN .. "/done",
        inputFile = RUN .. "/input.wav", runId = "run", pythonPath = "python", validatorScript = "v.py",
        quoteArg = function(x) return x end, execProcess = function() return 0, output end,
        plusRun = plus,
    }})
    assert(ok, reason)
    return stems
end
local function plusRun()
    local entries = {{ {{ id = "vocals", name = "Vocals", selected = true, color = {{ 1, 2, 3 }} }},
        {{ id = "instrumental", name = "Instrumental", selected = true, color = {{ 1, 2, 3 }} }} }}
    return {{ workflowMode = "vocals_hq", title = "Vocals HQ", entries = entries, selectedCount = 2,
        sourceItem = source, itemPos = 0, itemLen = 5 }}
end
SETTINGS.createNewTracks = true
SETTINGS.language = "en"
"""


def test_a_new_profile_keeps_stems_with_the_project(tmp_path):
    _run(tmp_path, _main_prelude(tmp_path) + """
assert(SETTINGS.stemFileDestination == "project_media", SETTINGS.stemFileDestination)
""")


def test_an_unsaved_project_does_not_block_processing(tmp_path):
    _run(tmp_path, _main_prelude(tmp_path, project_file="") + """
SETTINGS.stemFileDestination = "project_media"
isModelAvailableInCurrentMode = function() return true end
assert(canStartProcessingFromDialog() == true)
""")


@pytest.mark.parametrize("destination", ["project_media", "custom"])
def test_dereverb_follows_the_storage_choice(tmp_path, destination):
    _run(tmp_path, _main_prelude(tmp_path) + f"""
SETTINGS.stemFileDestination, SETTINGS.customStemDir = "{destination}", CUSTOM
local folder = "{destination}" == "custom" and CUSTOM or PROJECT
selectedItem = source
setWorkflowContextForRun({{ workflowMode = "dereverb", workflowSource = "normal" }})
local ok, count = processStemsResult(gate({{ "dry", "reverb" }}))
assert(ok == true and count == 2, tostring(count))
assert(paths():find(folder, 1, true) and not paths():find(RUN, 1, true), paths())
for _, track in ipairs(tracks) do assert(read(track.items[1].take.source.path), "missing file") end
""")


@pytest.mark.parametrize("destination", ["project_media", "custom", "temp"])
def test_vocals_hq_follows_the_storage_choice(tmp_path, destination):
    _run(tmp_path, _main_prelude(tmp_path) + f"""
SETTINGS.stemFileDestination, SETTINGS.customStemDir = "{destination}", CUSTOM
local folder = ({{ project_media = PROJECT, custom = CUSTOM, temp = RUN }})["{destination}"]
local run = plusRun()
setWorkflowContextForRun(run)
local ok, count = processStemsResult(gate({{ "vocals", "instrumental" }},
    {{ workflowMode = "vocals_hq", entries = run.entries }}))
assert(ok == true and count == 2, tostring(count) .. " " .. table.concat(messages, "/"))
local seen = 0
for _, track in ipairs(tracks) do
    local p = track.items[1].take.source.path
    assert(p:sub(1, #folder) == folder, p)
    assert(read(p), "missing file " .. p)
    seen = seen + 1
end
assert(seen == 2)
""")


def test_vocals_hq_in_an_unsaved_project_reports_temp(tmp_path):
    _run(tmp_path, _main_prelude(tmp_path, project_file="") + """
SETTINGS.stemFileDestination = "project_media"
local run = plusRun()
setWorkflowContextForRun(run)
local ok = processStemsResult(gate({ "vocals", "instrumental" }, { workflowMode = "vocals_hq", entries = run.entries }))
assert(ok == true)
assert(paths():find(RUN, 1, true), paths())
local notes = table.concat(result and result.fidelityNotes or {}, " ")
-- Without a language table T() spells out the key; the texts have their own test.
assert(notes:find("unsaved", 1, true), "no notice: " .. notes)
""")


def test_plus_controls_offer_the_storage_choice(tmp_path):
    context = _lua_str(REAPER_DIR / "_internal" / "STEMwerk_Main_Context.lua")
    workflow = _lua_str(REAPER_DIR / "_internal" / "STEMwerk_Dereverb_Workflow.lua")
    _run(tmp_path, f"""
local M, W = dofile({context}), dofile({workflow})
for _, id in ipairs({{ "vocals_hq", "vocal_dereverb" }}) do
    assert(M.controls(id, M.UI_ADVANCED).storage == true, id)
    for _, choice in ipairs({{ "temp", "project_media", "custom" }}) do
        local eff = M.effectiveSettings({{ stemFileDestination = choice, createNewTracks = true }}, id)
        assert(eff.stemFileDestination == choice, id .. " " .. choice)
        assert(W.plusSettingsContract(eff), id .. " refused " .. choice)
    end
end
""")


# ---------------------------------------------------------------------------
# Texts
# ---------------------------------------------------------------------------

def _language_blocks():
    text = (ROOT / "i18n" / "languages.lua").read_text(encoding="utf-8")
    blocks = re.split(r"\n    (?:nl|de) = \{\n", text)
    assert len(blocks) == 3
    return dict(zip(("en", "nl", "de"), blocks))


def _value(block, key):
    found = re.search(r"^\s+" + key + r" = \"((?:[^\"\\]|\\.)*)\",$", block, re.M)
    assert found, key
    return found.group(1)


def test_texts_are_translated_and_no_longer_promise_temp():
    blocks = _language_blocks()
    unsafe = {"en": "safe to delete", "nl": "kun je verwijderen zodra", "de": "gelöscht werden, sobald"}
    for language, block in blocks.items():
        for key in ("stem_storage_unsaved_note", "stem_storage_move_failed_note", "stem_storage_prompt_title",
                    "stem_storage_prompt_body", "stem_storage_prompt_switch", "stem_storage_prompt_keep"):
            _value(block, key)
        assert unsafe[language] not in _value(block, "help_reaper_temp_body")
        assert "Temp" not in _value(block, "main_plus_output_fixed")
        assert "plus_requires_temp_storage" not in block


def test_temp_tooltip_warns(tmp_path):
    body = _helpers_prelude(tmp_path) + """
for _, language in ipairs({ "en", "nl", "de" }) do
    SETTINGS.language = language
    print(HELPERS.getStemFilesTempTooltip())
end
"""
    lines = _run(tmp_path, body).strip().splitlines()
    assert len(lines) == 3
    for line, word in zip(lines, ("Warning", "Let op", "Achtung")):
        assert word in line, line
