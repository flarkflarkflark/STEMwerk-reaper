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


def test_the_notes_follow_a_change_of_language_in_the_result_window(tmp_path):
    """26 December 2026: the window switched to Dutch and German, the red warning stayed English."""
    _run(tmp_path, _helpers_prelude(tmp_path, project_file="") + """
local language = "en"
function T(key) return language .. ":" .. key end
local out = HELPERS.finalizeStemFiles(stems(), "Lead", "Verse", STEMS)
local lines = HELPERS.takeStorageNoteLines()
lines[2] = HELPERS.noteLine("fidelity_track_fx")
lines[3] = HELPERS.noteLine("stem_storage_move_failed_note", "a.wav")
lines[4] = "something else"
for _, next_language in ipairs({"nl", "de", "en"}) do
    language = next_language
    HELPERS.translateNoteLines(lines)
    assert(lines[1] == language .. ":stem_storage_unsaved_note", lines[1])
    assert(HELPERS.isStorageNotice(lines[1]) and not HELPERS.isStorageNotice(lines[2]))
    assert(lines[2] == language .. ":fidelity_track_fx", lines[2])
    assert(lines[3] == language .. ":stem_storage_move_failed_note a.wav", lines[3])
    assert(lines[4] == "something else")
end
""")
    main = (ROOT / "scripts/reaper/STEMwerk.lua").read_text(encoding="utf-8")
    build = main[main.index("function buildResultMessageLines()"):]
    assert build.index("HELPERS.translateNoteLines(data.fidelityNotes)") < build.index("ipairs(data.fidelityNotes")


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


# ---------------------------------------------------------------------------
# The question is only answered by one of its two buttons
# ---------------------------------------------------------------------------

def _prompt_driver(tmp_path, action):
    return _main_prelude(tmp_path) + f"""
local ext = {{ stemFileDestination = "temp" }}
methods.GetExtState = function(_, key) return ext[key] or "" end
methods.SetExtState = function(_, key, value) ext[key] = value end
SETTINGS.stemFileDestination = "temp"
local drawn, keys = {{}}, {{}}
gfx.w, gfx.h, gfx.x, gfx.y, gfx.texth, gfx.mouse_x, gfx.mouse_y = 840, 600, 0, 0, 12, -100, -100
gfx.measurestr = function(s) return #tostring(s or "") * 6, 12 end
gfx.drawstr = function(s) drawn[#drawn + 1] = {{ text = tostring(s), x = gfx.x, y = gfx.y }} end
gfx.getchar = function() return table.remove(keys, 1) or 0 end
local function open()
    GUI.modal, GUI.modalWasMouseDown = HELPERS.storagePromptModal(), false
    return GUI.modal
end
assert(open(), "no question")
local result = drawMainDialogModalOverlay()
local function button(word)
    for i = #drawn, 1, -1 do
        if drawn[i].text:lower():find(word, 1, true) and #drawn[i].text < 30 then return drawn[i] end
    end
    error("button not drawn: " .. word)
end
local action = "{action}"
if action == "esc" then
    keys[1] = 27
    result = drawMainDialogModalOverlay()
elseif action == "close" then
    keys[1] = -1
    result = drawMainDialogModalOverlay()
    assert(result == "close", tostring(result))
elseif action == "enter" or action == "outside" then
    if action == "enter" then keys[1] = 13
    else
        gfx.mouse_x, gfx.mouse_y, gfx.mouse_cap = 2, 2, 1
        drawMainDialogModalOverlay()
        gfx.mouse_cap = 0
    end
    drawMainDialogModalOverlay()
    assert(GUI.modal, action .. " closed the question")
else
    local target = button(action)
    gfx.mouse_x, gfx.mouse_y, gfx.mouse_cap = target.x + 30, target.y + 3, 1
    drawMainDialogModalOverlay()
    gfx.mouse_cap = 0
    drawMainDialogModalOverlay()
end
if action == "esc" or action == "close" then
    assert(GUI.modal == nil, "question still open")
    assert(ext.stemStorageChoiceMade == nil, "dismissing counted as an answer")
    assert(ext.stemFileDestination == "temp" and SETTINGS.stemFileDestination == "temp", "choice changed")
    assert(open(), "not asked again")
elseif action == "switch" or action == "keep" then
    local expected = action == "switch" and "project_media" or "temp"
    assert(ext.stemStorageChoiceMade == "1", "click not remembered")
    assert(ext.stemFileDestination == expected, ext.stemFileDestination)
    assert(open() == nil, "asked again after an answer")
end
"""


@pytest.mark.parametrize("action", ["esc", "close", "enter", "outside", "switch", "keep"])
def test_only_a_button_click_answers_the_storage_question(tmp_path, action):
    _run(tmp_path, _prompt_driver(tmp_path, action))


# ---------------------------------------------------------------------------
# File names lose a real audio extension, and nothing else
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("source,base", [
    ("mix.wav", "mix"), ("Mix.WAV", "Mix"), ("song.flac", "song"), ("a.b.mp3", "a.b"),
    ("Track 1.5", "Track 1.5"), ("Verse v2.final", "Verse v2.final"), ("mix.wavy", "mix.wavy"),
    (".wav", ".wav"),
])
def test_only_audio_extensions_are_removed_from_names(tmp_path, source, base):
    _run(tmp_path, _helpers_prelude(tmp_path) + f"""
local names = HELPERS.buildStemOutputNames("Lead", "{source}", "Kick")
assert(names.takeName == "Kick - {base}" and names.fileName == "{base} - Kick", names.takeName)
reaper.GetMediaItem_Track = function() return "track" end
reaper.GetSetMediaTrackInfo_String = function() return true, "Lead" end
reaper.GetActiveTake = function() return "take" end
reaper.GetSetMediaItemTakeInfo_String = function() return true, "{source}" end
local _, sourceName = HELPERS.stemSourceNames("item")
assert(HELPERS.buildStemOutputNames("Lead", sourceName, "Kick").takeName == "Kick - {base}", sourceName)
""")


@pytest.mark.parametrize("track,item,expected", [
    ("Track 2", "Media 2b", "Droge zang - Track 2 - Media 2b"),
    ("mix", "mix", "Droge zang - mix"),
    ("mix.wav", "mix.wav", "Droge zang - mix"),  # REAPER names a new track after the file
    ("Vocals - Track 1 - mix", "Vocals - mix", "Droge zang - Vocals - Track 1 - mix"),  # processed again
    ("Vocals - Track 1 - mix", "Vocals - other", "Droge zang - Vocals - Track 1 - mix - Vocals - other"),
])
def test_the_stem_comes_first_in_track_names(tmp_path, track, item, expected):
    _run(tmp_path, _helpers_prelude(tmp_path) + f"""
local names = HELPERS.buildStemOutputNames("{track}", "{item}", "Droge zang")
assert(names.trackName == "{expected}", names.trackName)
""")


def test_take_labels_are_written_and_read_in_the_same_order():
    main = MAIN.read_text(encoding="utf-8")
    label = "Take 2/4: Drums - Track - 01"
    patterns = re.findall(r'takeName:match\("(\^Take[^"]+)"\)', main)
    assert len(patterns) == 2
    script = "".join(f'print(("{label}"):match("{pattern}"))\n' for pattern in patterns)
    out = subprocess.run([LUA, "-"], input=script, capture_output=True, text=True, check=True).stdout
    assert out.splitlines() == ["Drums", "Track - 01"]
    workflow = (MAIN.parent / "_internal/STEMwerk_Workflow.lua").read_text(encoding="utf-8")
    assert '"Take %d/%d: %s - %s", i, #entries, entry.stem.name, baseName' in workflow


def test_stem_files_are_named_like_the_items_and_never_overwrite(tmp_path):
    _run(tmp_path, _helpers_prelude(tmp_path) + """
write(PROJECT .. "/mix - Vocals.wav", "older take")
local out = HELPERS.finalizeStemFiles(stems(), "Lead", "mix.wav", STEMS)
assert(out.vocals == PROJECT .. "/mix - Vocals_2.wav", out.vocals)
assert(out.drums == PROJECT .. "/mix - Drums.wav", out.drums)
assert(read(PROJECT .. "/mix - Vocals.wav") == "older take")
""")


def test_item_names_from_the_main_script_keep_dotted_names(tmp_path):
    _run(tmp_path, _main_prelude(tmp_path) + """
assert(normalizeItemName("Track 1.5") == "Track 1.5", normalizeItemName("Track 1.5"))
assert(normalizeItemName("mix.wav") == "mix", normalizeItemName("mix.wav"))
""")


def test_no_name_is_cut_at_just_any_dot():
    for path in (MAIN, HELPERS):
        assert '%.[^.]*$' not in path.read_text(encoding="utf-8"), path.name


def test_storage_notices_stand_out_in_the_result_window(tmp_path):
    _run(tmp_path, _main_prelude(tmp_path, project_file="") + """
updateTheme()
SETTINGS.stemFileDestination = "project_media"
HELPERS.relocateStems({}, {}, "Lead", "Verse")
local notices = HELPERS.takeStorageNoteLines()
assert(#notices == 1)
buildResultMessageLines = function() return { "4 stem tracks created.", "Time: 0:10", notices[1] } end
local colour, drawn = {}, {}
gfx.set = function(r, g, b) colour = { r, g, b } end
gfx.texth, gfx.x, gfx.y, gfx.mouse_wheel = 12, 0, 0, 0
gfx.measurestr = function(s) return #tostring(s or "") * 6, 12 end
gfx.drawstr = function(s) drawn[#drawn + 1] = { text = tostring(s), y = gfx.y, colour = colour } end
renderResultMessageBox({ w = 800, h = 600, PS = function(v) return v end, mouseDown = false })
local function find(word)
    for i, row in ipairs(drawn) do if row.text:find(word, 1, true) then return row, i end end
    error("not drawn: " .. word)
end
local stats = find("Time: 0:10")
local notice = find("unsaved")
assert(stats.colour[1] == THEME.text[1] and stats.colour[2] == THEME.text[2], "statistics recoloured")
assert(notice.colour[1] > 2 * notice.colour[2], "notice not in the warning colour")
assert(notice.y - stats.y >= 2 * 13, "no room above the notice: " .. (notice.y - stats.y))
""")


def test_the_text_before_processing_is_its_own():
    blocks = _language_blocks()
    opening = {"en": "new stems", "nl": "Nieuwe stems", "de": "Neue Stems"}
    for language, block in blocks.items():
        assert opening[language] in _value(block, "stem_storage_unsaved_before"), language
        _value(block, "stem_storage_unsaved_short")
