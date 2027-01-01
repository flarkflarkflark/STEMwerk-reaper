"""LI-03.3 reconciliation audits: Setup layout (P2-1) and Apply callers (P2-6)."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHIPPED = (".lua", ".sh", ".iss", ".ps1", ".bat", ".cmd", ".command", ".py")
COMPONENTS = ROOT / "scripts/reaper/_internal/STEMwerk_Setup_Components.lua"
SETUP_INTERNAL = ROOT / "scripts/reaper/_internal/STEMwerk_Setup_Internal.lua"
SETUP_PY = ROOT / "scripts/reaper/_internal/stemwerk_component_setup.py"


def test_expanded_status_height_bounds_the_page_and_panel_scrollbars():
    """The two-line status feeds bottomH; both AMD scrollbars derive from midBot."""
    text = COMPONENTS.read_text(encoding="utf-8")
    assert "local needsExpandedStatus = lastOutcome and" in text
    assert "or (needsExpandedStatus and geometry.statusError or geometry.status)" in text
    assert "local bottomH = statusH + btnRowH + S(9) + footerH" in text
    assert "local midTop, midBot = headerH, h - bottomH" in text
    assert "pageMax = math.max(0, math.floor(pageContentBottom + S(8) - midBot))" in text
    assert "math.min(boxTop + boxH - S(8), midBot - S(4))" in text
    assert "local trackH = math.max(1, midBot - midTop)" in text
    assert text.count("uiDraw.handleVerticalScrollbar({") >= 2
    assert "local statusY = midBot + S(2)" in text
    assert "local maxLines = (not job and needsExpandedStatus) and 2 or 1" in text


def test_every_component_apply_launch_carries_a_validated_plan_id():
    """No shipped caller can start Apply without a plan id; the CLI refuses it too."""
    launchers = []
    for path in sorted(ROOT.glob("scripts/**/*")) + sorted(ROOT.glob("installer/**/*")):
        if path.suffix not in SHIPPED or path == SETUP_PY or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "stemwerk_component_setup" in text and re.search(r"""['"]apply['"]""", text):
            launchers.append(path)
    windows_installer = ROOT / "installer/windows/STEMwerk_Installer_Windows.ps1"
    assert launchers == [SETUP_INTERNAL, windows_installer]
    installer = windows_installer.read_text(encoding="utf-8")
    gate = "if ([string]$plan.plan_id -notmatch '^[0-9a-f]{64}$')"
    assert installer.index(gate) < installer.index('"--plan-id", [string]$plan.plan_id')
    text = SETUP_INTERNAL.read_text(encoding="utf-8")
    gate = 'if type(planId) ~= "string" or #planId ~= 64 or not planId:match("^[0-9a-f]+$") then return nil end'
    apply_block = text.split('if action == "apply" then', 1)[1]
    assert apply_block.index(gate) < apply_block.index('args[#args + 1] = "--plan-id"')
    py = SETUP_PY.read_text(encoding="utf-8")
    assert 'if not recovery and not re.fullmatch(r"[0-9a-f]{64}", args.plan_id or ""):' in py
    assert 'raise ReplanRequired("missing_plan_authorization")' in py
