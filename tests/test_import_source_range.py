"""An item that reaches past its source file must be separated and imported.

RC4, 30 December 2026: a Kit Split item needed 38.900747 s of its file, the
file ended after 38.802381 s, and all six finished stems were refused by the
import. The extraction, both importers, the batch and the undo blocks run from
the real scripts with the real ffmpeg; only REAPER and the model are simulated.
"""
import shutil
import subprocess
import wave
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "tests/lua/import_source_range_harness.lua"
LUA = shutil.which("lua5.4") or shutil.which("lua") or shutil.which("lua5.3")
RATE = 44100

pytestmark = pytest.mark.skipif(not (LUA and shutil.which("ffmpeg")), reason="lua or ffmpeg unavailable")


def _noise(path, seconds, rate=RATE, seed=1):
    data = (np.random.default_rng(seed).standard_normal((round(seconds * rate), 2)) * 6000).clip(-32000, 32000)
    with wave.open(str(path), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(data.astype("<i2").tobytes())
    return path


def _convert(source, target):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(source), str(target)], check=True)
    return target


def _cut(source, offset, seconds, target):
    """The plain extraction of 2.4.0.0-RC4."""
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(source), "-ss", f"{offset:.6f}", "-t",
                    f"{seconds:.6f}", "-ar", "44100", "-ac", "2", "-c:a", "pcm_f32le", str(target)], check=True)
    return target


def _samples(path):
    raw = Path(path).read_bytes()
    start = raw.index(b"data") + 8
    return np.frombuffer(raw[start:start + (len(raw) - start) // 8 * 8], "<f4").reshape(-1, 2)


def _lua(tmp_path, body, **values):
    head = [f'TMP = "{tmp_path}"', f'loadfile("{HARNESS}")("{ROOT}")']
    head += [f"{key} = {value!r}" if not isinstance(value, Path) else f'{key} = "{value}"' for key, value in values.items()]
    driver = tmp_path / "driver.lua"
    driver.write_text("\n".join(head) + "\n" + body, encoding="utf-8")
    result = subprocess.run([LUA, str(driver)], capture_output=True, text=True, timeout=120, cwd=tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not list(tmp_path.glob("**/*.range*")), "temporary file left behind"
    return result.stdout


ITEM = """
P.tracks[1] = newTrack("Track 2")
local item = addItem(P.tracks[1], { path = SRC, source = LENGTH, offs = OFFS, len = LEN, rate = RATE_, loop = LOOP,
    type = TYPE, pitch = PITCH, pos = 5 })
"""


def _extract(tmp_path, src, length, offs, seconds, loop=0, rate=1.0, kind="WAVE", pitch=0.0, call="single"):
    out = tmp_path / "input.wav"
    args = "item, OUT" + (", 5, 5 + LEN" if call == "item" else "")
    text = _lua(tmp_path, ITEM + f"local ok, err = RENDER.{call}({args})\n"
                "print(ok and 'ok' or tostring(err))\nfor _, l in ipairs(LOG) do print(l) end\n",
                SRC=src, LENGTH=length, OFFS=offs, LEN=seconds / rate, RATE_=rate, LOOP=loop, TYPE=kind,
                PITCH=pitch, OUT=out)
    return (_samples(out) if out.exists() else None), text


# ---------------------------------------------------------------- the report


KIT_IMPORT = ITEM + """
local before = snapshot()
assert(RENDER.single(item, TMP .. "/input.wav"))
local stems = separate(TMP .. "/input.wav", TMP, KIT)
progressState.workflowSource = "dks_extract"
"""
REPORT = dict(OFFS=183.970945, LEN=17.507, RATE_=38.900747 / 17.507, TYPE="WAVE", PITCH=0.0)


@pytest.mark.parametrize("loop", [0, 1])
def test_the_reported_item_is_imported_completely(tmp_path, loop):
    """Fails on RC4 with 0 of 6 stems and 'restore stem item state failed'."""
    length = 183.970945 + 1711185 / RATE
    src = _noise(tmp_path / "song.wav", length)
    _lua(tmp_path, KIT_IMPORT + """
local count = createStemTracksForSelection(stems, 5, LEN, P.tracks[1], nil, true)
assert(count == 6, "imported " .. tostring(count) .. " of 6; " .. tostring(logged("stem_import_failed")))
assert(#P.tracks == 7)
for i = 2, 7 do
    local stem = P.tracks[i].items[1]
    local take = stem.takes[1]
    assert(stem.v.D_POSITION == 5 and stem.v.D_LENGTH == LEN, "position or length changed")
    assert(take.v.D_PLAYRATE == RATE_ and take.v.D_STARTOFFS == 0 and take.v.D_PITCH == 0)
    assert(math.abs(take.source.length - LEN * RATE_) <= 1.5 / 44100, "stem does not cover the item")
end
""", SRC=src, LENGTH=length, LOOP=loop, **REPORT)
    got = _samples(tmp_path / "input.wav")
    whole = _samples(_cut(src, 0, length, tmp_path / "whole.wav"))
    real = _samples(_cut(src, 183.970945, 38.900747, tmp_path / "plain.wav"))
    assert len(got) == round(38.900747 * RATE) and len(real) < len(got) - 4000
    assert np.array_equal(got[:len(real)], real), "the audio of the file changed"
    rest = got[len(real):]
    if loop:
        assert np.array_equal(rest, whole[:len(rest)])
    else:
        assert not rest.any()


# ---------------------------------------------------------------- extraction


@pytest.mark.parametrize("suffix,kind,rate", [("wav", "WAVE", 44100), ("wav", "WAVE", 48000), ("flac", "FLAC", 44100),
                                              ("mp3", "MP3", 44100), ("ogg", "VORBIS", 44100)])
def test_audio_inside_the_file_stays_bit_identical(tmp_path, suffix, kind, rate):
    src = _noise(tmp_path / "a.wav", 10, rate)
    if suffix != "wav":
        src = _convert(src, tmp_path / f"a.{suffix}")
    for loop in (0, 1):
        got, text = _extract(tmp_path, src, 10.0, 2.123456, 5.5, loop=loop, kind=kind)
        assert np.array_equal(got, _samples(_cut(src, 2.123456, 5.5, tmp_path / "plain.wav")))
        assert "source_range" not in text


@pytest.mark.parametrize("call", ["single", "item"])
@pytest.mark.parametrize("playrate", [1.0, 2.0, 0.5])
def test_silence_after_and_before_the_file_when_loop_source_is_off(tmp_path, call, playrate):
    src = _noise(tmp_path / "a.wav", 4)
    whole = _samples(_cut(src, 0, 4, tmp_path / "whole.wav"))
    got, text = _extract(tmp_path, src, 4.0, 3.0, 2.5, rate=playrate, call=call)
    assert len(got) == round(2.5 * RATE)
    assert np.array_equal(got[:RATE], whole[3 * RATE:]) and not got[RATE:].any()
    assert "reason=silence" in text
    got, _ = _extract(tmp_path, src, 4.0, -0.5, 5.0, rate=playrate, call=call)
    lead = RATE // 2
    assert len(got) == 5 * RATE and not got[:lead].any() and not got[lead + 4 * RATE:].any()
    assert np.array_equal(got[lead:lead + 4 * RATE], whole), "the audio moved in time"


@pytest.mark.parametrize("offset,seconds", [(3.0, 2.5), (0.0, 13.0), (1.25, 9.0), (9.5, 3.0), (-0.5, 5.0)])
def test_the_source_repeats_when_loop_source_is_on(tmp_path, offset, seconds):
    src = _noise(tmp_path / "a.wav", 4)
    whole = _samples(_cut(src, 0, 4, tmp_path / "whole.wav"))
    got, text = _extract(tmp_path, src, 4.0, offset, seconds, loop=1)
    index = (np.arange(round(seconds * RATE)) + round(offset * RATE)) % len(whole)
    assert np.array_equal(got, whole[index])
    assert "reason=loop" in text


def test_a_loop_of_fractional_samples_does_not_drift(tmp_path):
    length = 0.3000113  # 13230.498 samples
    src = _noise(tmp_path / "a.wav", length)
    got, _ = _extract(tmp_path, src, length, 0.0, 60.0, loop=1)
    whole = _samples(_cut(src, 0, 1, tmp_path / "whole.wav"))
    assert len(got) == 60 * RATE
    start = round(199 * length * RATE)
    assert np.array_equal(got[start:start + 9000], whole[:9000]), "the last repeat is out of time"


def test_a_small_difference_in_the_reported_length_of_an_mp3_is_completed(tmp_path):
    src = _convert(_noise(tmp_path / "a.wav", 10), tmp_path / "a.mp3")
    got, text = _extract(tmp_path, src, 10.098366, 6.0, 4.098366, rate=2.222, kind="MP3")
    assert len(got) == round(4.098366 * RATE) and "source_range_completed" in text


def _damaged(tmp_path, kind):
    src = _convert(_noise(tmp_path / "a.wav", 10), tmp_path / f"a.{kind}")
    raw = src.read_bytes()
    middle = len(raw) // 2
    src.write_bytes(raw[:middle] + bytes(3000) + raw[middle + 3000:])
    return src


def _truncated(tmp_path, kind):
    src = _convert(_noise(tmp_path / "a.wav", 10), tmp_path / f"a.{kind}")
    src.write_bytes(src.read_bytes()[:src.stat().st_size // 2])
    return src


@pytest.mark.parametrize("make", [_damaged, _truncated])
@pytest.mark.parametrize("kind,name", [("mp3", "MP3"), ("flac", "FLAC")])
@pytest.mark.parametrize("loop", [0, 1])
@pytest.mark.parametrize("seconds", [8.0, 8.05])
def test_a_decoding_problem_is_never_filled_up(tmp_path, make, kind, name, loop, seconds):
    src = make(tmp_path, kind)
    plain = _samples(_cut(src, 2.0, seconds, tmp_path / "plain.wav"))
    got, text = _extract(tmp_path, src, 10.0, 2.0, seconds, loop=loop, rate=2.0, kind=name)
    assert np.array_equal(got, plain), "missing audio was replaced"
    assert "source_range_not_completed" in text and "source_range_completed" not in text
    assert "source_decode_error" in text or "source_incomplete" in text


def test_a_short_exact_source_is_not_filled_up(tmp_path):
    """REAPER knows the length of a WAV, so 0.1 s too little is a fault."""
    src = _noise(tmp_path / "a.wav", 9.9)
    got, text = _extract(tmp_path, src, 10.0, 6.0, 4.0, rate=2.0)
    assert len(got) == round(3.9 * RATE) and "source_incomplete" in text


# ------------------------------------------------------------------ importers


PAST = dict(LENGTH=4.0, OFFS=3.0, LEN=1.25, RATE_=2.0, TYPE="WAVE", PITCH=-3.0)


@pytest.mark.parametrize("loop", [0, 1])
@pytest.mark.parametrize("names", ["KIT", "MIX"])
@pytest.mark.parametrize("folder", ["true", "false"])
def test_new_tracks_and_undo(tmp_path, loop, names, folder):
    _lua(tmp_path, KIT_IMPORT.replace("KIT)", names + ")") + f"""
SETTINGS.createFolder = {folder}
local count = createStemTracks(item, stems, 5, LEN)
assert(count == #{names}, tostring(count))
local extra = SETTINGS.createFolder and 1 or 0
assert(#P.tracks == 1 + extra + #{names})
local take = P.tracks[#P.tracks].items[1].takes[1]
assert(take.v.D_PLAYRATE == 2 and take.v.D_PITCH == -3)
assert(P.depth == 0 and #P.undo == 1 and P.undo[1].before == before and P.undo[1].after == snapshot())
""", SRC=_noise(tmp_path / "a.wav", 4), LOOP=loop, **PAST)


@pytest.mark.parametrize("call,takes", [("replaceInPlace(item, stems, 5, LEN)", 1),
                                        ("replaceInPlacePartial(item, stems, 5.5, 5 + LEN)", 2)])
def test_in_place_and_undo(tmp_path, call, takes):
    body = KIT_IMPORT
    if takes == 2:
        body = body.replace("RENDER.single(item, TMP .. \"/input.wav\")", "RENDER.item(item, TMP .. \"/input.wav\", 5.5, 5 + LEN)")
    _lua(tmp_path, body + f"""
local count, new = WORKFLOW.{call}
assert(count == 6 and #new.takes == 6, tostring(count))
assert(#P.tracks == 1 and #P.tracks[1].items == {takes})
for _, take in ipairs(new.takes) do assert(take.v.D_PLAYRATE == 2 and take.v.D_PITCH == -3) end
assert(P.depth == 0 and #P.undo == 1 and P.undo[1].before == before)
""", SRC=_noise(tmp_path / "a.wav", 4), LOOP=1, **PAST)


def test_de_reverb_state(tmp_path):
    _lua(tmp_path, KIT_IMPORT + """
local fidelity = buildDereverbFidelity(item, 5, LEN)
local target = reaper.AddMediaItemToTrack(P.tracks[1])
local take = reaper.AddTakeToMediaItem(target)
take.source = reaper.PCM_Source_CreateFromFile(stems.kick)
fidelity.applyItem(target, take)
assert(take.v.D_PLAYRATE == 2 and take.v.D_PITCH == -3)
""", SRC=_noise(tmp_path / "a.wav", 4), LOOP=0, **PAST)


# ---------------------------------------------------------------------- batch


BATCH = """
P.tracks[1] = newTrack("Track 2")
local specs = { { pos = 0, offs = 3, len = 1.25, rate = 2 }, { pos = 10, offs = 0, len = 4, rate = 1 } }
local kit = SOURCE ~= ""
local names = kit and KIT or MIX
multiTrackQueue = { jobs = {}, isDrumKitWorkflow = kit, workflowMode = kit and "drumkit" or "", workflowSource = SOURCE }
SETTINGS.createNewTracks = NEW_TRACKS
for i, spec in ipairs(specs) do
    spec.path, spec.source, spec.loop = SRC, 4, 0
    local item = addItem(P.tracks[1], spec)
    local dir = TMP .. "/item_" .. i
    os.execute("mkdir '" .. dir .. "'")
    assert(RENDER.single(item, dir .. "/input.wav"))
    separate(CUT == i and SHORT or dir .. "/input.wav", dir, names)
    multiTrackQueue.jobs[i] = { index = i, track = P.tracks[1], sourceItem = item, sourceItems = { item }, perItem = true,
        trackDir = dir, trackName = "Track 2", workflowMode = multiTrackQueue.workflowMode, workflowSource = SOURCE, audioDuration = spec.len, exitCodeFile = EXIT }
end
if CUT == 3 then for i = 1, 2 do separate(SHORT, TMP .. "/item_" .. i, names) end end
itemPos, itemLen = 0, 14
local before = snapshot()
_sep.processAllStemsResult()
assert(P.depth == 0 and #P.undo == 1 and P.undo[1].before == before, "undo is not one balanced step")
"""


@pytest.mark.parametrize("source", ["dks_extract", "dks_direct", ""])
@pytest.mark.parametrize("new_tracks", ["true", "false"])
def test_a_batch_imports_every_item(tmp_path, source, new_tracks):
    src = _noise(tmp_path / "a.wav", 4)
    _lua(tmp_path, BATCH.replace("NEW_TRACKS", new_tracks) + """
local per = #names
assert(#MESSAGES == 0 and #RESULTS == 1, MESSAGES[1] and MESSAGES[1].text)
assert(RESULTS[1].resultStatus == (kit and "success" or nil) and RESULTS[1].stemsCreated == 2 * per)
assert(not DIAGNOSTICS)
""", SRC=src, SHORT=src, SOURCE=source, CUT=0, EXIT=0)


def test_a_failed_import_in_a_batch_is_not_called_a_failed_separation(tmp_path):
    src = _noise(tmp_path / "a.wav", 4)
    _lua(tmp_path, BATCH.replace("NEW_TRACKS", "true") + """
assert(RESULTS[1].resultStatus == "partial" and RESULTS[1].failedJobIndices == "1" and RESULTS[1].stemsCreated == 6)
assert(#P.tracks == 7, "tracks of the failed import were left behind")
assert(#DIAGNOSTICS == 1 and DIAGNOSTICS[1].errorClass == "stem_import_failed", DIAGNOSTICS[1].errorClass)
""", SRC=src, SHORT=src, SOURCE="dks_extract", CUT=1, EXIT=0)


@pytest.mark.parametrize("source", ["dks_extract", ""])
@pytest.mark.parametrize("exit_code,title,text", [
    (0, "STEMwerk", "fidelity_import_failed"), (1, "Separation Failed", "No stems were created")])
def test_nothing_imported_names_the_real_cause(tmp_path, source, exit_code, title, text):
    src = _noise(tmp_path / "a.wav", 4)
    short = _noise(tmp_path / "short.wav", 0.7)
    _lua(tmp_path, BATCH.replace("NEW_TRACKS", "true") + f"""
assert(#RESULTS == 0 and #MESSAGES == 1 and MESSAGES[1].title == "{title}", MESSAGES[1] and MESSAGES[1].title)
assert(MESSAGES[1].text:find("{text}", 1, true), MESSAGES[1].text)
assert(snapshot() == before, "the project changed")
""", SRC=src, SHORT=short, SOURCE=source, CUT=3, EXIT=exit_code)


def test_the_support_log_names_the_failed_import():
    log = (ROOT / "scripts/reaper/_internal/STEMwerk_Log.lua").read_text(encoding="utf-8")
    hint = log[log.index('if reason == "partial_dks_multi"'):]
    assert hint.index('opts.errorClass == "stem_import_failed"') < hint.index("could not be placed in REAPER")
    assert "One or more Kit Split stage-2 jobs failed" in hint
