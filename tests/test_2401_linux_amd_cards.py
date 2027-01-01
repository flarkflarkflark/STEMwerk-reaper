"""STEMwerk 2.4.0.1: every graphics card that our PyTorch supports is used on Linux.

Component Setup of 2.4.0.0 offered ROCm for the RX 9070 only, and CUDA for the RTX 3060 Laptop
only. Every other card got a CPU-only plan, and Repair replaced its working PyTorch.
"""
import contextlib
import io
import json
from pathlib import Path
import sys
import types

import pytest

ROOT = Path(__file__).resolve().parents[1]
INTERNAL = ROOT / "scripts/reaper/_internal"
BOOT = ROOT / "scripts/reaper/STEMwerk_Bootstrap_Linux.sh"
VENDOR = ROOT / "scripts/reaper/vendor/stemwerk-core/src"
sys.path.insert(0, str(INTERNAL))
import stemwerk_component_setup as setup  # noqa: E402


def card(arch, **extra):
    return {"device": "0x73bf", "arch": arch, **extra}


RX9070 = card("gfx1201", device="0x7550", simd_count=112, marketing_name="AMD Radeon RX 9070")
RX9070XT = card("gfx1201", device="0x7550", simd_count=128, marketing_name="AMD Radeon RX 9070 XT")
IGPU = card("gfx1103", device="0x15bf")

HOSTS = [
    # cards, user's override, runtime, backend
    ([RX9070], "", "rocm7", "rocm"),
    ([IGPU, RX9070], "", "rocm7", "rocm"),
    ([RX9070], "12.0.1", "rocm7", "rocm"),
    ([RX9070], "10.3.0", None, "cpu"),
    ([RX9070XT], "", "rocm7", "rocm"),
    ([card("gfx1200")], "", "rocm7", "rocm"),                 # RX 9060
    ([card("gfx1100")], "", "rocm7", "rocm"),                 # RX 7900
    ([card("gfx1101")], "", "rocm7", "rocm"),                 # RX 7800, RX 7700
    ([card("gfx1102")], "", "rocm7", "rocm"),                 # RX 7600
    ([card("gfx1030")], "", "rocm7", "rocm"),                 # RX 6800, RX 6900
    ([card("gfx1031")], "", "rocm7", "rocm"),                 # RX 6700, run as gfx1030 by STEMwerk
    ([card("gfx1032")], "", "rocm7", "rocm"),                 # RX 6600
    ([card("gfx1034")], "", "rocm7", "rocm"),                 # RX 6500
    ([card("gfx1032"), card("gfx1036")], "", "rocm7", "rocm"),   # with the graphics of a Ryzen 7000
    ([card("gfx1032"), card("gfx90c")], "", None, "cpu"),     # the override would reach another generation
    ([card("gfx1036")], "", None, "cpu"),
    ([card("gfx1032")], "10.3.0", "rocm7", "rocm"),
    ([card("gfx1101")], "11.0.0", "rocm7", "rocm"),
    ([card("gfx1100")], "10.3.0", None, "cpu"),               # another generation
    ([card("gfx900")], "", "legacy", "rocm"),                 # Vega: Stem Split only
    ([card("gfx1010")], "", None, "cpu"),                     # RX 5000: no kernels in any PyTorch we use
    ([IGPU], "", None, "cpu"),
    ([IGPU], "11.0.0", None, "cpu"),
    ([{"device": "0x73bf"}], "", None, "cpu"),
    ([], "", None, "cpu"),
]


@pytest.mark.parametrize("cards,override,runtime,backend", HOSTS)
def test_setup_offers_rocm_for_every_card_its_pytorch_can_use(cards, override, runtime, backend):
    environ = {"HSA_OVERRIDE_GFX_VERSION": override} if override else {}
    cards = [{**row, "gfx_override": bool(override)} for row in cards]
    assert setup.rocm_runtime_for_host(cards, environ) == runtime
    assert setup.resolve_backend("auto", "Linux", cards, environ) == backend
    assert ("rocm" in setup.supported_backends_for_host("Linux", cards, environ)) is (backend == "rocm")


NVIDIA = {"name": "NVIDIA GeForce RTX 3060", "compute_capability": "8.6"}


def test_nvidia_card_keeps_its_place_next_to_another_amd_card():
    for other in ([card("gfx1030")], [card("gfx900")], [RX9070XT]):
        assert setup.resolve_backend("auto", "Linux", [*other, NVIDIA], {}) == "cuda"
        assert setup.drum_runtime_preference({"drum_runtime": "cuda"}, "saved", "Linux", [*other, NVIDIA]) == "cuda"
    assert setup.resolve_backend("auto", "Linux", [RX9070, NVIDIA], {}) == "rocm"


@pytest.mark.parametrize("name,capability,backend", [
    ("NVIDIA GeForce RTX 3060 Laptop GPU", "8.6", "cuda"), ("NVIDIA GeForce RTX 3060", "8.6", "cuda"),
    ("NVIDIA GeForce GTX 1660 SUPER", "7.5", "cuda"), ("NVIDIA GeForce RTX 2070", "7.5", "cuda"),
    ("NVIDIA GeForce RTX 4070", "8.9", "cuda"), ("NVIDIA GeForce RTX 5070", "12.0", "cuda"),
    ("NVIDIA GeForce GTX 1060 6GB", "6.1", "cuda"), ("NVIDIA GeForce GTX 980", "5.2", "cuda"),
    ("NVIDIA GeForce GTX 780", "3.5", "cpu"), ("NVIDIA A100 MIG 1g.5gb", "8.0", "cpu"),
    ("NVIDIA GeForce RTX 3060", "", "cpu"),
])
def test_every_nvidia_card_the_pytorch_supports_gets_cuda(name, capability, backend):
    """2.4.0.0 accepted one NVIDIA card on Linux: the laptop it was tested on."""
    assert setup.resolve_backend("auto", "Linux", [{"name": name, "compute_capability": capability}], {}) == backend


def test_nvidia_card_reports_its_memory(monkeypatch):
    monkeypatch.setattr(setup.platform, "system", lambda: "Linux")
    monkeypatch.setattr(setup.platform, "release", lambda: "arch")
    monkeypatch.setattr(setup.subprocess, "run", lambda *a, **k: types.SimpleNamespace(
        stdout="NVIDIA GeForce RTX 3060, 8.6, 12288\nNVIDIA GeForce GTX 1650, 7.5, 4096\n"))
    large, small = setup.detected_cuda()
    assert large["cuda_qualified"] and large["plus_qualified"] and large["vram_bytes"] == 12 * 1024 ** 3
    assert small["cuda_qualified"] and not small["plus_qualified"]


def test_verification_runs_the_card_the_way_processing_does():
    assert setup.rocm_verification_override([card("gfx1031")], {}) == "10.3.0"
    assert setup.rocm_verification_override([card("gfx1032"), card("gfx1036")], {}) == "10.3.0"
    assert setup.rocm_verification_override([card("gfx1030"), card("gfx1036")], {}) == ""
    assert setup.rocm_verification_override([card("gfx1032")], {"HSA_OVERRIDE_GFX_VERSION": "10.3.0"}) == "10.3.0"


def plan(components):
    return setup.resolve(components, "Linux", "x86_64")


def rows(cards, monkeypatch, *, drum_runtime=None):
    monkeypatch.delenv("HSA_OVERRIDE_GFX_VERSION", raising=False)
    wanted = plan(["drum_separation", "vocals_hq", "vocal_dereverb"])
    for asset in wanted["assets"].values():
        asset["state"] = "ok"
    probes = {"main": {"cpu": True, "rocm": True, "cuda": True}, "viperx": {"cpu": True}, "foxjoy": {"cpu": True}}
    if drum_runtime is None:
        drum_runtime = setup.drum_runtime_preference({}, "saved", "Linux", cards)
    return setup.readiness(wanted, probes, None, cards, drum_runtime=drum_runtime), drum_runtime


GB = 1024 ** 3


@pytest.mark.parametrize("cards,backend,plus", [
    ([card("gfx1101", vram_bytes=16 * GB)], "rocm", True),
    ([card("gfx1032", vram_bytes=8 * GB)], "rocm", True),
    ([card("gfx1034", vram_bytes=4 * GB)], "rocm", False),
    ([card("gfx1101")], "rocm", False),
    ([{**NVIDIA, "plus_qualified": True}], "cuda", True),
    ([{**NVIDIA, "plus_qualified": False}], "cuda", False),
])
def test_plus_models_use_the_card_when_it_has_the_memory(monkeypatch, cards, backend, plus):
    result, _ = rows(cards, monkeypatch)
    assert result["normal_stems"][backend] == "ready"
    for cid in ("vocals_hq", "vocal_dereverb"):
        assert setup.component_backend(result, cid, backend) == (backend if plus else "cpu")
        assert (result[cid][backend] == "unsupported") is not plus
        assert result[cid]["cpu"] == "ready"


def test_card_without_kit_split_build_plans_kit_split_on_the_cpu(monkeypatch):
    result, preference = rows([card("gfx900")], monkeypatch)
    assert setup.drum_target("rocm", preference) == "cpu"
    assert setup.component_backend(result, "drum_separation", "rocm") == "cpu"
    assert result["drum_separation"]["rocm"] == "unsupported"


def test_rx9070_readiness_keeps_every_component_on_the_card(monkeypatch):
    result, preference = rows([RX9070], monkeypatch)
    assert preference == "cpu"
    assert all("rocm" not in row["backend_map"] for row in result.values())
    assert all(row["rocm"] != "unsupported" for row in result.values())


@pytest.mark.parametrize("cards,expected", [
    ([RX9070], None), ([RX9070XT], ("rocm7", "")), ([card("gfx1032")], ("rocm7", "10.3.0")),
    ([card("gfx900")], ("legacy", "")),
])
def test_bootstrap_is_told_which_rocm_runtime_to_install(tmp_path, monkeypatch, cards, expected):
    monkeypatch.delenv("HSA_OVERRIDE_GFX_VERSION", raising=False)
    monkeypatch.setattr(setup, "detected_amd", lambda: cards)
    seen = {}

    def run(args, env, **_):
        seen.update(args=args, env=env)
        return types.SimpleNamespace(returncode=0, stdout="")

    monkeypatch.setattr(setup.subprocess, "run", run)
    setup._bootstrap_process(tmp_path, tmp_path / "models", "component-main", "rocm")
    if expected is None:
        assert "--rocm-runtime" not in seen["args"] and "STEMWERK_ROCM_VERIFY_GFX" not in seen["env"]
    else:
        assert seen["args"][-2:] == ["--rocm-runtime", expected[0]]
        assert seen["env"]["STEMWERK_ROCM_VERIFY_GFX"] == expected[1]


def adapter(name, arch, integrated=False, memory=16):
    return types.SimpleNamespace(name=name, gcnArchName=arch, total_memory=memory * GB, is_integrated=integrated)


def run_main_probe(monkeypatch, version, hip, adapters, arches):
    monkeypatch.delenv("HSA_OVERRIDE_GFX_VERSION", raising=False)
    torch = types.ModuleType("torch")
    torch.__version__ = version
    torch.version = types.SimpleNamespace(hip=hip, cuda=None)
    torch.cuda = types.SimpleNamespace(is_available=lambda: bool(adapters), device_count=lambda: len(adapters),
                                       get_device_properties=lambda i: adapters[i], get_arch_list=lambda: arches)
    groups = {name: {"ok": True, "errors": []} for name in ("demucs", "roformer", "foxjoy")}
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setattr(setup, "evaluate_main_runtime_dependencies",
                        lambda **_: {"ok": True, "errors": [], "component_dependencies": groups})
    monkeypatch.setattr(setup, "cuda_stack_available", lambda **_: False)
    monkeypatch.setattr(sys, "argv", ["probe", str(VENDOR), str(INTERNAL)])
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        exec(compile(setup.MAIN_PROBE, "MAIN_PROBE", "exec"), {})
    return json.loads(out.getvalue())


NEW_ARCHES = ["gfx900", "gfx1030", "gfx1100", "gfx1101", "gfx1102", "gfx1200", "gfx1201"]
OLD_ARCHES = ["gfx900", "gfx906", "gfx908", "gfx90a", "gfx942", "gfx1030", "gfx1100"]


@pytest.mark.parametrize("version,hip,adapters,arches,stems,plus", [
    ("2.5.1+rocm6.1", "6.1.40091-a8dbc0c19", [adapter("AMD Radeon RX 6800 XT", "gfx1030")], OLD_ARCHES, True, False),
    ("2.5.1+rocm6.2", "6.2.41133-dd7f95766", [adapter("AMD Radeon RX 7900 XTX", "gfx1100")], OLD_ARCHES, True, False),
    ("2.5.1+rocm6.1", "6.1.40091-a8dbc0c19", [adapter("AMD Radeon RX 6700 XT", "gfx1031")], OLD_ARCHES, True, False),
    ("2.5.1+rocm6.1", "6.1.40091-a8dbc0c19", [adapter("AMD Radeon RX 7800 XT", "gfx1101")], OLD_ARCHES, False, False),
    ("2.5.1+rocm6.1", "6.1.40091-a8dbc0c19", [adapter("AMD Radeon 780M", "gfx1100", True)], OLD_ARCHES, False, False),
    ("2.5.1+rocm6.1", "6.1.40091-a8dbc0c19", [], OLD_ARCHES, False, False),
    ("2.10.0+rocm7.0", "7.0.51831", [adapter("AMD Radeon RX 7800 XT", "gfx1101")], NEW_ARCHES, True, True),
    ("2.10.0+rocm7.0", "7.0.51831", [adapter("AMD Radeon RX 9060 XT", "gfx1200", memory=8)], NEW_ARCHES, True, True),
    ("2.10.0+rocm7.0", "7.0.51831", [adapter("AMD Radeon RX 6500 XT", "gfx1034", memory=4)], NEW_ARCHES, True, False),
    ("2.10.0+rocm7.0", "7.0.51831", [adapter("AMD Radeon RX 6700 XT", "gfx1031", memory=12)], NEW_ARCHES, True, True),
    ("2.10.0+rocm7.0", "7.0.51831", [adapter("AMD Radeon RX 5700 XT", "gfx1010")], NEW_ARCHES, False, False),
    ("2.10.0+rocm7.0", "7.0.51831", [adapter("AMD Radeon RX 9070", "gfx1201")], ["gfx1201"], True, True),
])
def test_installed_runtime_is_recognised_for_its_card(monkeypatch, version, hip, adapters, arches, stems, plus):
    result = run_main_probe(monkeypatch, version, hip, adapters, arches)
    assert result["main"] == {"cpu": True, "rocm": stems, "cuda": False}
    assert result["viperx"]["rocm"] is plus and result["foxjoy"]["rocm"] is plus
    assert result["viperx"]["cpu"] is True


def test_working_2313_runtime_is_not_replaced(tmp_path, monkeypatch):
    """The plan for an RX 6800 with the 2.3.1.3 runtime has no runtime work for Stem Split."""
    monkeypatch.delenv("HSA_OVERRIDE_GFX_VERSION", raising=False)
    probes = run_main_probe(monkeypatch, "2.5.1+rocm6.1", "6.1.40091-a8dbc0c19",
                            [adapter("AMD Radeon RX 6800 XT", "gfx1030")], OLD_ARCHES)
    cards = [card("gfx1030")]
    wanted = plan(["normal_stems"])
    for asset in wanted["assets"].values():
        asset.update(state="ok")
    backend = setup.resolve_backend("auto", "Linux", cards, {})
    ready = setup.readiness(wanted, probes, tmp_path, cards, cache=tmp_path)
    state = {"selected": ["normal_stems"], "owned": []}
    operations = setup.planned_operations(tmp_path, wanted, wanted, state, backend, probes, ready, verify_only=False)
    assert backend == "rocm" and operations["runtime"] == {}


def test_bootstrap_installs_the_2313_pytorch_for_vega():
    script = BOOT.read_text(encoding="utf-8")
    start = script.index('if [ "${COMPONENT_BACKEND}" = "rocm" ] && [ "${ROCM_RUNTIME}" = "legacy" ]; then')
    block = script[start:script.index("for idx in ${IDX_LIST}", start)]
    import subprocess

    def indexes(runtime, system):
        code = f'COMPONENT_BACKEND=rocm; ROCM_RUNTIME="{runtime}"; ROCM_MM="{system}"\n{block}\necho "$IDX_LIST"'
        done = subprocess.run(["bash", "-euc", code], capture_output=True, text=True, check=True)
        return [item.rsplit("/", 1)[1] for item in done.stdout.split()]

    assert indexes("legacy", "") == indexes("legacy", "7.2") == ["rocm6.1", "rocm6.2"]
    assert indexes("legacy", "6.2") == ["rocm6.2", "rocm6.1"]
    assert indexes("", "7.2") == indexes("rocm7", "7.2") == ["rocm7.0"]


def test_setup_window_marks_the_card_and_every_language_explains_it():
    window = (INTERNAL / "STEMwerk_Setup_Components.lua").read_text(encoding="utf-8")
    assert "rocm_supported == true" in window
    texts = (ROOT / "scripts/reaper/i18n/languages.lua").read_text(encoding="utf-8")
    assert texts.count("components_rocm_supported_note = ") == texts.count("components_rocm_qualified_note = ")


def test_private_copies_inside_setuptools_are_not_duplicate_packages(tmp_path):
    """The triton of PyTorch 2.5.1+rocm imports setuptools, which adds its own copies to sys.path."""
    import importlib.metadata as md

    def dist(folder, name):
        info = tmp_path / folder / f"{name}-1.0.dist-info"
        info.mkdir(parents=True)
        (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n", encoding="utf-8")
        return md.Distribution.at(info)

    installed = [dist("site-packages", "packaging"), dist("site-packages/setuptools/_vendor", "packaging")]
    check = dict(scope="audio_separator", check_imports=False)
    report = setup.evaluate_main_runtime_dependencies(distributions=installed, **check)
    assert not [error for error in report["errors"] if "duplicate" in error]
    installed.append(dist("other", "packaging"))
    report = setup.evaluate_main_runtime_dependencies(distributions=installed, **check)
    assert "duplicate_distribution:packaging" in report["errors"]


def test_lua_and_python_agree_on_the_cards_that_need_an_override():
    import re

    devices = setup.device_policy()
    source = (ROOT / "scripts/reaper/STEMwerk.lua").read_text(encoding="utf-8")
    for name, expected in (("needsOverride", devices.RDNA2_AS_GFX1030), ("rdna2", devices.RDNA2_ARCHES)):
        body = re.search(r"local " + name + r" = \{(.*?)\}", source, re.S).group(1)
        assert set(re.findall(r"gfx\w+", body)) == expected


def test_worker_recognises_the_card_under_both_names():
    """The list in REAPER is made without the override, the worker runs with it."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("worker_2401", ROOT / "scripts/reaper/audio_separator_process.py")
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    worker._require_core()

    def identity(arch):
        return worker._plus_adapter_identity(types.SimpleNamespace(
            name="AMD Radeon RX 6700 XT", gcnArchName=arch, uuid="GPU-1", pci_domain_id=0, pci_bus_id=3, pci_device_id=0))
    assert identity("gfx1031") == identity("gfx1030") != identity("gfx1101")


def test_gpu_check_refuses_wrong_numbers(monkeypatch):
    torch = pytest.importorskip("torch")
    devices = setup.device_policy()
    assert devices.check_gpu_math("cpu") is None
    original, calls = torch.nn.LSTM.forward, []

    def wrong_on_the_second_run(self, *args, **kwargs):
        calls.append(1)
        out, state = original(self, *args, **kwargs)
        return out * (1.02 if len(calls) == 2 else 1), state
    monkeypatch.setattr(torch.nn.LSTM, "forward", wrong_on_the_second_run)
    assert devices.check_gpu_math("cpu").startswith("lstm: the GPU result differs")


def test_failed_gpu_check_has_its_own_message(tmp_path, monkeypatch):
    (tmp_path / "state").mkdir()
    (tmp_path / "state/bootstrap.env").write_text("STATUS_REASON=gpu_check_failed\n", encoding="utf-8")
    monkeypatch.setattr(setup, "detected_amd", lambda: [card("gfx1101")])
    monkeypatch.setattr(setup.subprocess, "run", lambda *a, **k: types.SimpleNamespace(returncode=1, stdout=""))
    with pytest.raises(ValueError, match="gpu_check_failed"):
        setup._bootstrap_process(tmp_path, tmp_path / "models", "component-main", "rocm")
    texts = (ROOT / "scripts/reaper/i18n/languages.lua").read_text(encoding="utf-8")
    assert texts.count("components_gpu_check_failed = ") == 3
    assert "gpu_check_failed = true" in (INTERNAL / "STEMwerk_Setup_Internal.lua").read_text(encoding="utf-8")


GTX1060 = {"name": "NVIDIA GeForce GTX 1060 6GB", "compute_capability": "6.1"}


@pytest.mark.parametrize("cards,profile", [
    ([GTX1060], "linux-nvidia-cu126"), ([NVIDIA], "linux-nvidia-cu128"), ([GTX1060, NVIDIA], "linux-nvidia-cu128"),
])
def test_gtx_900_and_10_get_the_cuda_126_pytorch(tmp_path, monkeypatch, cards, profile):
    """PyTorch 2.10 for CUDA 12.8 has no kernels for these cards; the one for CUDA 12.6 has."""
    assert setup.cuda_profile_for_host(cards)["id"] == profile
    monkeypatch.setattr(setup, "detected_cuda", lambda: cards)
    seen = []
    monkeypatch.setattr(setup.subprocess, "run",
                        lambda args, **_: seen.extend(args) or types.SimpleNamespace(returncode=0, stdout=""))
    setup._bootstrap_process(tmp_path, tmp_path / "models", "component-main", "cuda")
    assert ("--cuda-profile" in seen) is profile.endswith("cu126")


def test_both_cuda_profiles_differ_only_in_their_cuda_version():
    old, new = setup.CUDA_PROFILE_CU126, setup.CUDA_PROFILE
    assert {name for name in new if old[name] != new[name]} == {
        "id", "torch", "torchaudio", "torchvision", "cuda", "index_url", "compute_majors"}
    builds = setup.device_policy().LINUX_CUDA_BUILDS
    assert builds == {profile["torch"]: profile["cuda"] for profile in (old, new)}
    locks = {slug: setup.wheel_cache.load_runtime_lock(slug, "cp312", "linux_x86_64") for slug in ("cu126", "cu128")}
    names = {slug: sorted(entry["name"] for entry in lock.values()) for slug, lock in locks.items()}
    assert names["cu126"] == names["cu128"] and len(set(names["cu126"])) == len(names["cu126"])
    versions = {entry["name"]: entry["version"] for entry in locks["cu126"].values()}
    assert all(versions[name] == old[name] for name in ("torch", "torchaudio", "torchvision"))


@pytest.mark.parametrize("torch_version,cuda,arches,capability,expected", [
    ("2.10.0+cu126", "12.6", ["sm_50", "sm_60", "sm_86"], (6, 1), 1),
    ("2.10.0+cu126", "12.6", ["sm_50", "sm_60", "sm_86"], (5, 2), 1),
    ("2.10.0+cu126", "12.6", ["sm_50", "sm_60", "sm_86"], (8, 6), 1),
    ("2.10.0+cu126", "12.6", ["sm_50", "sm_60", "sm_86"], (12, 0), 0),
    ("2.10.0+cu128", "12.8", ["sm_70", "sm_86", "sm_120"], (6, 1), 0),
    ("2.10.0+cu126", "12.8", ["sm_60"], (6, 1), None),
])
def test_installed_cuda_build_is_used_only_for_its_cards(monkeypatch, torch_version, cuda, arches, capability, expected):
    props = types.SimpleNamespace(name="NVIDIA", major=capability[0], minor=capability[1], total_memory=6 * GB,
                                  uuid="12345678-1234-1234-1234-123456789abc")
    torch = types.ModuleType("torch")
    torch.__version__, torch.version = torch_version, types.SimpleNamespace(cuda=cuda, hip=None)
    torch.cuda = types.SimpleNamespace(is_available=lambda: True, init=lambda: None, device_count=lambda: 1,
                                       get_device_properties=lambda _: props, get_arch_list=lambda: arches)
    monkeypatch.setitem(sys.modules, "torch", torch)
    devices = setup.device_policy()
    if expected is None:
        with pytest.raises(ValueError, match="requires PyTorch"):
            devices.discover_cuda_devices()
    else:
        assert len(devices.discover_cuda_devices()) == expected
