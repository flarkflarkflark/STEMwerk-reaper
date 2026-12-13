"""Stage K-R3.01: the shared compact hardware display-name formatter.

Presentation only. Canonical device identifiers, the full names used by tooltips,
logs and Support Bundles, and every detection, qualification and scheduling
decision must stay untouched. These tests cover the formatter itself, each UI that
routes a label through it, the identity and tooltip guarantees, and EN/NL/DE parity.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
LUA = shutil.which("lua5.4") or shutil.which("lua")

MAIN = ROOT / "scripts/reaper/STEMwerk.lua"
DEVICES = ROOT / "scripts/reaper/_internal/STEMwerk_Devices.lua"
PROGRESS = ROOT / "scripts/reaper/_internal/STEMwerk_Progress_Render.lua"
SETUP_COMPONENTS = ROOT / "scripts/reaper/_internal/STEMwerk_Setup_Components.lua"
MAIN_CONTEXT = ROOT / "scripts/reaper/_internal/STEMwerk_Main_Context.lua"
LANG_PKG = ROOT / "scripts/reaper/i18n/languages.lua"

FORMATTER = "DEVICE_RUNTIME.formatHardwareDisplayName"

# Names the formatter returns exactly as passed in.
UNKNOWN_NAMES = [
    "Totally Fictional Adapter 123",
    "CPU · Totally Fictional Adapter 123",
    "Some Vendor Widget (TM)",
    "Qualcomm Snapdragon X Elite",
    "USB Processing Device",
    "cuda:0",
    "GPU 0",
]

# Recognized families: the model name is kept, marketing noise is dropped.
COMPACT_CASES = {
    "CPU · AMD Ryzen 7 7840HS w/ Radeon 780M Graphics": "CPU · AMD Ryzen 7 7840HS",
    "CPU · AMD Ryzen 9 7950X 16-Core Processor": "CPU · AMD Ryzen 9 7950X 16-Core Processor",
    "CPU · AMD Athlon Gold 3150GE w/ Radeon Graphics": "CPU · AMD Athlon Gold 3150GE",
    "CPU · Intel(R) Core(TM) Ultra 7 255H with Intel Graphics": "CPU · Intel Core Ultra 7 255H",
    "CPU · Intel(R) Core(TM) i7-10700 CPU @ 3.00GHz": "CPU · Intel Core i7-10700 CPU @ 3.00GHz",
    "CPU · Apple M3 Pro": "CPU · Apple M3 Pro",
    "CPU · Apple M4": "CPU · Apple M4",
    "CPU · NVIDIA Grace CPU with NVIDIA Graphics": "CPU · NVIDIA Grace CPU",
    "CPU · NVIDIA Tegra X1 with NVIDIA Graphics": "CPU · NVIDIA Tegra X1",
    "AMD ROCm · AMD Radeon RX 9070": "AMD ROCm · AMD Radeon RX 9070",
    "GPU · NVIDIA GeForce RTX 4070 Laptop GPU": "GPU · NVIDIA GeForce RTX 4070 Laptop GPU",
    "GPU · AMD Radeon RX 9070 XT": "GPU · AMD Radeon RX 9070 XT",
    "GPU · Apple MPS": "GPU · Apple MPS",
    "AMD Ryzen 7 7840HS w/ Radeon 780M Graphics": "AMD Ryzen 7 7840HS",
    "Intel(R) Core(TM) Ultra 9 285H with Intel Graphics": "Intel Core Ultra 9 285H",
}


def _lua_quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _extract_lua_function(source: str, declaration: str) -> str:
    start = source.index(declaration)
    pos = start
    while True:
        match = re.search(r"\nend(?:\r?\n|\Z)", source[pos:])
        if not match:
            raise ValueError(f"Could not find closing end for {declaration}")
        end_pos = pos + match.end()
        candidate = source[start:end_pos]
        proc = subprocess.run(["luac", "-p", "-"], input=candidate, capture_output=True, text=True)
        if proc.returncode == 0:
            return candidate
        pos = end_pos


def _run_lua(program: str) -> dict[str, str]:
    proc = subprocess.run([LUA, "-"], input=program, capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    rows = {}
    for line in proc.stdout.splitlines():
        if "\t" in line:
            key, value = line.split("\t", 1)
            rows[key] = value
    return rows


pytestmark = pytest.mark.skipif(not LUA, reason="Lua is required for the display-name harnesses")


def test_formatter_is_the_single_display_name_entry_point():
    devices = DEVICES.read_text(encoding="utf-8")
    assert f"function {FORMATTER}(name)" in devices

    # Every display site resolves through the same function.
    main = MAIN.read_text(encoding="utf-8")
    components = SETUP_COMPONENTS.read_text(encoding="utf-8")
    context = MAIN_CONTEXT.read_text(encoding="utf-8")
    progress = PROGRESS.read_text(encoding="utf-8")
    for source in (main, components, context, progress):
        assert FORMATTER in source

    # The device probe formats the UI label, never the canonical name.
    assert "d.uiName = " + FORMATTER + "(d.name)" in devices
    assert "d.fullName = d.name" in devices
    assert "d.fullName = mapped" in devices
    assert FORMATTER + "(sanitizeFriendlyName(dev.fullName or dev.name or dev.id))" in devices

    # STEMwerk.lua cannot add a main-chunk local, so its display sites use one
    # guarded accessor plus inline guards inside functions harnesses run alone.
    assert "\nfunction hardwareDisplayLabel(name)" in main
    for declaration in ("function normalizeUserFacingDeviceLabel(name)", "function resolveResultDeviceName(data)"):
        assert FORMATTER in _extract_lua_function(main, declaration)
    assert "local function cleanDeviceLabel(name)\n        return normalizeUserFacingDeviceLabel(name)" in main
    assert "formatHardwareNameFn = hardwareDisplayLabel," in main

    # The formatter is presentation-only: no identifiers, no translation lookups.
    formatter_body = _extract_lua_function(devices, f"function {FORMATTER}(name)")
    for forbidden in ("T(", "trSafeValue", "trPlural", "SETTINGS.", "reaper."):
        assert forbidden not in formatter_body
    for identifier_field in ("dev.id", "device.device", "marketing_name", "fullName"):
        assert identifier_field not in formatter_body


def test_formatter_compacts_recognized_families_and_returns_unknown_names_intact():
    program = "\n".join([
        f"DEVICE_RUNTIME = dofile({_lua_quote(str(DEVICES))})",
        "for _, name in ipairs({",
        ", ".join(_lua_quote(name) for name in [*COMPACT_CASES, *UNKNOWN_NAMES]),
        "}) do",
        '    print(name .. "\\t" .. DEVICE_RUNTIME.formatHardwareDisplayName(name))',
        "end",
    ])
    rows = _run_lua(program)

    for name, expected in COMPACT_CASES.items():
        assert rows[name] == expected, f"{name} formatted as {rows[name]!r}"
    for name in UNKNOWN_NAMES:
        assert rows[name] == name, f"unrecognized name was rewritten to {rows[name]!r}"

    # Empty and missing names are not invented.
    empty = _run_lua(
        f"DEVICE_RUNTIME = dofile({_lua_quote(str(DEVICES))})\n"
        'print("nil\\t" .. DEVICE_RUNTIME.formatHardwareDisplayName(nil))\n'
        'print("empty\\t" .. DEVICE_RUNTIME.formatHardwareDisplayName(""))'
    )
    assert empty["nil"] == "" and empty["empty"] == ""


def test_display_sites_keep_working_without_the_device_module():
    # Harnesses exercise these functions on their own, so each consumer resolves the
    # formatter through a guarded lookup and falls back to the name unchanged.
    components = SETUP_COMPONENTS.read_text(encoding="utf-8")
    program = "\n".join([
        _extract_lua_function(components, "local function hardwareDisplayLabel(name)"),
        _extract_lua_function(components, "local function deviceDisplayName(device)"),
        'print("guard\\t" .. tostring(type(DEVICE_RUNTIME)))',
        "local device = { label = " + _lua_quote("AMD Ryzen 7 7840HS w/ Radeon 780M Graphics") + " }\n",
        'print("chip\\t" .. deviceDisplayName(device))',
    ])
    rows = _run_lua(program)
    assert rows["guard"] == "nil"
    assert rows["chip"] == "AMD Ryzen 7 7840HS w/ Radeon 780M Graphics"


def test_component_setup_chips_compact_while_tooltips_keep_the_full_name():
    components = SETUP_COMPONENTS.read_text(encoding="utf-8")
    program = "\n".join([
        f"DEVICE_RUNTIME = dofile({_lua_quote(str(DEVICES))})",
        _extract_lua_function(components, "local function hardwareDisplayLabel(name)"),
        _extract_lua_function(components, "local function deviceDisplayName(device)"),
        _extract_lua_function(components, "local function deviceTooltip(device, tr)"),
        "local function tr(key) return key end",
        "local function row(id, label, marketing, family, arch)",
        "    return { device = id, label = label, marketing_name = marketing,",
        '           family = family, arch = arch, pci = "0000:69:00.0", pci_id = "1002:" .. id }',
        "end",
        "local function one_line(text)",
        '    return (text:gsub("\\n", " | "))',
        "end",
        "local rows = {",
        '    row("0x15bf", ' + _lua_quote("AMD Ryzen 7 7840HS w/ Radeon 780M Graphics") + ", "
        + _lua_quote("AMD Ryzen 7 7840HS w/ Radeon 780M Graphics") + ', "Phoenix", "gfx1103"),',
        '    row("0x7550", "RX 9070", "AMD Radeon RX 9070", "Navi 48", "gfx1201"),',
        '    row("0x1234", "Totally Fictional Adapter 123", "Totally Fictional Adapter 123", "", ""),',
        '    row("0x15c0", "Radeon 780M", "AMD Radeon 780M Graphics", "Phoenix", "gfx1103"),',
        "}",
        "for _, dev in ipairs(rows) do",
        '    print(dev.device .. "\\t" .. deviceDisplayName(dev) .. "\\t" .. one_line(deviceTooltip(dev, tr))',
        '        .. "\\t" .. tostring(dev.marketing_name))',
        "end",
    ])
    rows = _run_lua(program)

    expected = {
        # row id: (label passed in, marketing_name, family, chip expected, formatter rewrote the label)
        "0x15bf": ("AMD Ryzen 7 7840HS w/ Radeon 780M Graphics", "AMD Ryzen 7 7840HS w/ Radeon 780M Graphics",
                   "Phoenix", "AMD Ryzen 7 7840HS", True),
        "0x7550": ("RX 9070", "AMD Radeon RX 9070", "Navi 48", "RX 9070", False),
        "0x1234": ("Totally Fictional Adapter 123", "Totally Fictional Adapter 123", "",
                   "Totally Fictional Adapter 123", False),
        "0x15c0": ("Radeon 780M", "AMD Radeon 780M Graphics", "Phoenix", "Radeon 780M", False),
    }
    for row_id, (label_in, marketing, family, chip, rewrote) in expected.items():
        label, tooltip, recorded_marketing = rows[row_id].split("\t")
        assert label == chip, f"chip for {row_id} read {label!r}"
        assert (label != label_in) == rewrote, f"{row_id} chip changed unexpectedly"
        # marketing_name is untouched, so the tooltip still shows the full name.
        assert recorded_marketing == marketing, f"marketing_name for {row_id} read {recorded_marketing!r}"
        title = tooltip.split(" | ")[0]
        assert title == (f"{marketing} ({family})" if family else marketing), (
            f"tooltip title for {row_id} read {title!r}"
        )

    assert "drawHwChip(deviceDisplayName(dev), isQual, deviceTooltip(dev, tr))" in components


def test_progress_window_labels_route_through_the_formatter():
    program = "\n".join([
        "function T(key) return nil end",
        f"DEVICE_RUNTIME = dofile({_lua_quote(str(DEVICES))})",
        f"local UI_PROGRESS = dofile({_lua_quote(str(PROGRESS))})",
        "local function stubSanitize(v)",
        "    local s = tostring(v or '')",
        "    if s:lower() == 'cpu' then return 'CPU' end",
        "    return s",
        "end",
        "local function stubResolve(data) return tostring((data and data.deviceName) or '') end",
        "local cases = {",
        "    { name = 'amd_apu', opts = { stageIdx = 1, stage1Runtime = 'rocm',",
        "        stage1DeviceName = 'AMD Ryzen 7 7840HS w/ Radeon 780M Graphics',",
        "        runtimeSelected = 'rocm', deviceName = 'AMD Ryzen 7 7840HS w/ Radeon 780M Graphics',",
        "        sanitizeMethodFn = stubSanitize, resolveDeviceFn = stubResolve } },",
        "    { name = 'intel_cpu', opts = { stageIdx = 2, stage2Runtime = 'cpu',",
        "        cpuDeviceName = 'Intel(R) Core(TM) Ultra 7 255H with Intel Graphics',",
        "        runtimeSelected = 'cpu', cpuLabel = 'CPU',",
        "        sanitizeMethodFn = stubSanitize, resolveDeviceFn = stubResolve } },",
        "    { name = 'unknown', opts = { stageIdx = 1, stage1Runtime = 'rocm',",
        "        stage1DeviceName = 'Totally Fictional Adapter 123', runtimeSelected = 'rocm',",
        "        sanitizeMethodFn = stubSanitize, resolveDeviceFn = stubResolve } },",
        "    { name = 'pinned_rocm', opts = { stageIdx = 1, stage1Runtime = 'rocm',",
        "        stage1DeviceName = 'AMD Radeon RX 9070', runtimeSelected = 'rocm',",
        "        sanitizeMethodFn = stubSanitize, resolveDeviceFn = stubResolve } },",
        "    { name = 'injected', opts = { stageIdx = 1, stage1Runtime = 'rocm',",
        "        stage1DeviceName = 'AMD Ryzen 7 7840HS w/ Radeon 780M Graphics', runtimeSelected = 'rocm',",
        "        sanitizeMethodFn = stubSanitize, resolveDeviceFn = stubResolve,",
        "        formatHardwareNameFn = function(v) return 'injected:' .. tostring(v or '') end } },",
        "}",
        "for _, c in ipairs(cases) do",
        "    print(c.name .. '\\t' .. UI_PROGRESS.formatProcessingHardwareSummary(c.opts))",
        "end",
    ])
    rows = _run_lua(program)

    assert rows["amd_apu"] == "rocm · AMD Ryzen 7 7840HS"
    assert rows["intel_cpu"] == "CPU · Intel Core Ultra 7 255H"
    assert rows["unknown"] == "rocm · Totally Fictional Adapter 123"
    # Names the existing contract tests pin are unchanged.
    assert rows["pinned_rocm"] == "rocm · AMD Radeon RX 9070"
    # The injected seam is what the production call sites pass, and it receives the
    # device name as resolved from evidence.
    assert rows["injected"] == "rocm · injected:AMD Ryzen 7 7840HS w/ Radeon 780M Graphics"


def test_complete_window_and_result_resolver_report_compact_names_from_full_evidence():
    main = MAIN.read_text(encoding="utf-8")
    program = "\n".join([
        "function T(key) return nil end",
        "function trSafeValue(key, fallback) return fallback end",
        f"DEVICE_RUNTIME = dofile({_lua_quote(str(DEVICES))})",
        _extract_lua_function(main, "function resolveResultDeviceName(data)"),
        "local names = {",
        '    "AMD Ryzen 7 7840HS w/ Radeon 780M Graphics",',
        '    "Intel(R) Core(TM) Ultra 7 255H with Intel Graphics",',
        '    "Apple M3 Pro",',
        '    "Totally Fictional Adapter 123",',
        '    "cpu",',
        '    "cuda:1",',
        "}",
        "for _, name in ipairs(names) do",
        '    print(name .. "\\t" .. resolveResultDeviceName({ deviceName = name }))',
        "end",
    ])
    rows = _run_lua(program)

    assert rows["AMD Ryzen 7 7840HS w/ Radeon 780M Graphics"] == "AMD Ryzen 7 7840HS"
    assert rows["Intel(R) Core(TM) Ultra 7 255H with Intel Graphics"] == "Intel Core Ultra 7 255H"
    assert rows["Apple M3 Pro"] == "Apple M3 Pro"
    assert rows["Totally Fictional Adapter 123"] == "Totally Fictional Adapter 123"
    # Device ids and non-name values return nothing, so an id can never read as a name.
    assert rows["cpu"] == "" and rows["cuda:1"] == ""

    # Reporting is display only: the evidence value itself is never rewritten.
    assert "resolveResultDeviceName({ deviceName = data.cpuDeviceName })" in main
    assert "function parseRuntimeMetadataFromLogFile(" in main


def test_main_normalizer_and_picker_labels_share_the_formatter_and_stay_language_neutral():
    main = MAIN.read_text(encoding="utf-8")
    program = "\n".join([
        f"local LANGS = dofile({_lua_quote(str(LANG_PKG))})",
        "local language = 'en'",
        "function T(key)",
        "    local tbl = LANGS[language] or LANGS.en",
        "    return tbl and tbl[key] or nil",
        "end",
        "function trSafeValue(key, fallback) return fallback end",
        f"DEVICE_RUNTIME = dofile({_lua_quote(str(DEVICES))})",
        _extract_lua_function(main, "local function sanitizeFriendlyName(name)"),
        _extract_lua_function(main, "function normalizeUserFacingDeviceLabel(name)"),
        "local hardware = 'CPU · AMD Ryzen 7 7840HS w/ Radeon 780M Graphics'",
        "for _, lang in ipairs({ 'en', 'nl', 'de' }) do",
        "    language = lang",
        "    print(lang .. '\\t' .. normalizeUserFacingDeviceLabel(hardware))",
        "end",
        'print("shortened\\t" .. normalizeUserFacingDeviceLabel("AMD Radeon RX 9070 XT Graphics"))',
        'print("unknown\\t" .. normalizeUserFacingDeviceLabel("Totally Fictional Adapter 123"))',
    ])
    rows = _run_lua(program)

    compacted = "CPU · AMD Ryzen 7 7840HS"
    assert rows["en"] == compacted and rows["nl"] == compacted and rows["de"] == compacted
    assert rows["shortened"] == "RX 9070 XT"
    assert rows["unknown"] == "Totally Fictional Adapter 123"

    # EN/NL/DE device wording is still present and identical for the same hardware.
    languages = LANG_PKG.read_text(encoding="utf-8")
    for language in ("en", "nl", "de"):
        block = re.search(rf"^\s*{language} = \{{.*?^\s*\}},", languages, re.M | re.S)
        assert block, f"no {language} table in i18n/languages.lua"
        for key in ("footer_device_cpu_label", "footer_device_rocm_label", "device_mps_label"):
            assert key in block.group(0), f"{key} missing from the {language} table"

    context = MAIN_CONTEXT.read_text(encoding="utf-8")
    context_program = "\n".join([
        f"DEVICE_RUNTIME = dofile({_lua_quote(str(DEVICES))})",
        f"local M = dofile({_lua_quote(str(MAIN_CONTEXT))})",
        'print("apu\\t" .. M.autoDeviceLabel("AMD Ryzen 7 7840HS w/ Radeon 780M Graphics"))',
        'print("gpu\\t" .. M.autoDeviceLabel("AMD Radeon RX 9070"))',
        'print("mps\\t" .. M.autoDeviceLabel("Apple MPS"))',
        'print("none\\t" .. M.autoDeviceLabel(nil))',
    ])
    context_rows = _run_lua(context_program)
    assert context_rows["apu"] == "Auto (Ryzen 7 7840HS)"
    assert context_rows["gpu"] == "Auto (RX 9070)"
    assert context_rows["mps"] == "Auto (Apple MPS)"
    assert context_rows["none"] == "Auto"
    assert "local function hardwareDisplayLabel(name)" in context


def test_tooltips_still_show_the_full_name_for_a_compact_label():
    main = MAIN.read_text(encoding="utf-8")

    # The device-column tooltip keeps the canonical full name next to the device id.
    tooltip_block = main.split("-- Include exact device id + full name in tooltip", 1)[1].split(
        "-- Append a short backend hint", 1
    )[0]
    assert 'tostring(device.id) .. " - " .. tostring(device.fullName)' in tooltip_block
    assert FORMATTER not in tooltip_block and "hardwareDisplayLabel" not in tooltip_block
    assert "local labelIsShortened = (label ~= device.fullName)" in main

    # Nothing writes a formatted label back into a canonical field.
    for source in (main, DEVICES.read_text(encoding="utf-8"), SETUP_COMPONENTS.read_text(encoding="utf-8")):
        for field in ("fullName", "marketing_name", "id"):
            assert f"{field} = {FORMATTER}" not in source
            assert f"{field} = hardwareDisplayLabel" not in source

    # Component Setup titles come from marketing_name; only the chip label is compacted.
    components = SETUP_COMPONENTS.read_text(encoding="utf-8")
    title_line = next(
        line for line in _extract_lua_function(components, "local function deviceTooltip(device, tr)").splitlines()
        if "local title =" in line
    )
    assert "device.marketing_name" in title_line and "hardwareDisplayLabel" not in title_line


def test_touched_modules_compile_and_main_chunk_local_ceiling_is_unchanged():
    luac = shutil.which("luac") or shutil.which("luac5.4")
    if not luac:
        pytest.skip("luac unavailable")

    for path in (MAIN, DEVICES, PROGRESS, SETUP_COMPONENTS, MAIN_CONTEXT):
        subprocess.run([luac, "-p", str(path)], check=True)

    listing = subprocess.run([luac, "-p", "-l", "-l", str(MAIN)], capture_output=True, text=True, check=True).stdout
    main_locals = re.search(r"^locals \((\d+)\)", listing, re.M)
    assert main_locals and int(main_locals.group(1)) == 207
    assert not re.search(r"^local hardwareDisplayLabel", MAIN.read_text(encoding="utf-8"), re.M)
