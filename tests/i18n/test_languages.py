#!/usr/bin/env python3
"""
I18n Language File Tests
Tests the completeness and consistency of STEMwerk language translations.
"""

import re
from pathlib import Path


def parse_lua_language_file(file_path):
    """Parse the Lua language file and extract all language blocks with their keys."""
    with open(file_path, 'r', encoding='utf-8') as f:
        content = f.read()
    
    # Find the LANGUAGES table
    languages_match = re.search(r'LANGUAGES\s*=\s*\{(.+)\}', content, re.DOTALL)
    if not languages_match:
        return {}
    
    languages_content = languages_match.group(1)
    
    # Extract each language block (en, nl, de, es)
    # Match language code followed by = { ... },
    language_pattern = r'(\w+)\s*=\s*\{((?:[^{}]|\{[^}]*\})*)\}'
    languages = {}
    
    for match in re.finditer(language_pattern, languages_content):
        lang_code = match.group(1)
        lang_content = match.group(2)
        
        # Extract all keys from this language
        key_pattern = r'(\w+)\s*='
        keys = set(re.findall(key_pattern, lang_content))
        languages[lang_code] = keys
    
    return languages


def extract_language_block(file_path, lang_code):
    content = Path(file_path).read_text(encoding="utf-8")
    match = re.search(rf"\b{re.escape(lang_code)}\s*=\s*\{{(.*?)\n\s*\}}", content, re.DOTALL)
    return match.group(1) if match else ""


def extract_string_value(block, key):
    match = re.search(rf"^\s*{re.escape(key)}\s*=\s*\"([^\"]*)\"", block, re.MULTILINE)
    return match.group(1) if match else None


def test_all_languages_present():
    """Test that all expected languages are present in the file."""
    file_path = Path(__file__).parent.parent.parent / 'i18n' / 'languages.lua'
    
    if not file_path.exists():
        print(f"✗ Language file not found: {file_path}")
        return False
    
    languages = parse_lua_language_file(file_path)
    expected_languages = {'en', 'nl', 'de', 'es'}
    
    if set(languages.keys()) >= expected_languages:
        print(f"✓ All expected languages present: {expected_languages}")
        return True
    else:
        missing = expected_languages - set(languages.keys())
        print(f"✗ Missing languages: {missing}")
        return False


def test_language_completeness():
    """Test that all languages have the same keys as English."""
    file_path = Path(__file__).parent.parent.parent / 'i18n' / 'languages.lua'
    languages = parse_lua_language_file(file_path)
    
    if 'en' not in languages:
        print("✗ English reference language not found")
        return False
    
    en_keys = languages['en']
    print(f"✓ English has {len(en_keys)} keys")
    
    all_complete = True
    for lang, keys in languages.items():
        if lang == 'en':
            continue
        
        missing = en_keys - keys
        extra = keys - en_keys
        
        if missing:
            print(f"✗ {lang.upper()} missing keys: {sorted(missing)}")
            all_complete = False
        elif extra:
            print(f"⚠ {lang.upper()} has extra keys: {sorted(extra)}")
        else:
            print(f"✓ {lang.upper()} complete ({len(keys)} keys)")
    
    return all_complete


def test_critical_keys_present():
    """Test that all critical UI keys are present in all languages."""
    critical_keys = {
        # Stem names
        'vocals', 'drums', 'bass', 'other', 'guitar', 'piano',
        # Presets
        'karaoke', 'all_stems', 'instrumental',
        # UI states
        'processing', 'cancelled',
        # Help and options
        'help', 'new_tracks', 'in_place', 'parallel', 'sequential'
    }
    
    file_path = Path(__file__).parent.parent.parent / 'i18n' / 'languages.lua'
    languages = parse_lua_language_file(file_path)
    
    all_present = True
    for lang, keys in languages.items():
        missing = critical_keys - keys
        if missing:
            print(f"✗ {lang.upper()} missing critical keys: {sorted(missing)}")
            all_present = False
        else:
            print(f"✓ {lang.upper()} has all critical keys")
    
    return all_present


def test_language_coverage():
    """Generate a coverage report showing translation completeness."""
    file_path = Path(__file__).parent.parent.parent / 'i18n' / 'languages.lua'
    languages = parse_lua_language_file(file_path)
    
    if 'en' not in languages:
        print("✗ Cannot generate coverage report without English reference")
        return False
    
    en_keys = languages['en']
    total_keys = len(en_keys)
    
    print("\n=== Language Coverage Report ===")
    print(f"{'Language':<10} {'Keys':<10} {'Coverage':<10} {'Status'}")
    print("-" * 45)
    
    for lang in sorted(languages.keys()):
        keys = languages[lang]
        key_count = len(keys)
        coverage = (key_count / total_keys * 100) if total_keys > 0 else 0
        status = "✓ Complete" if key_count >= total_keys else "✗ Incomplete"
        print(f"{lang.upper():<10} {key_count:<10} {coverage:>6.1f}%    {status}")
    
    return True


def test_progress_ui_labels_are_present_in_shipped_and_canonical_i18n():
    expected = {
        "en": {
            "progress_stage_processing": "Processing",
            "progress_stage_loading_model": "Loading model",
            "progress_stage_loading_ai_model": "Loading model",
            "progress_stage_starting_separation": "Starting separation",
            "progress_stage_writing_stems": "Writing stems",
            "progress_stage_complete": "Complete",
            "progress_cancel_button": "Cancel",
            "progress_cancel_tooltip": "Cancel separation",
            "progress_cancelled_status": "Cancelled",
            "tooltip_cancel_processing": "Cancel separation",
        },
        "nl": {
            "progress_stage_processing": "Verwerken",
            "progress_stage_loading_model": "Model laden",
            "progress_stage_loading_ai_model": "Model laden",
            "progress_stage_starting_separation": "Separatie starten",
            "progress_stage_writing_stems": "Stems schrijven",
            "progress_stage_complete": "Voltooid",
            "progress_cancel_button": "Annuleren",
            "progress_cancel_tooltip": "Scheiding annuleren",
            "progress_cancelled_status": "Geannuleerd",
            "tooltip_cancel_processing": "Scheiding annuleren",
        },
        "de": {
            "progress_stage_processing": "Verarbeiten",
            "progress_stage_loading_model": "Modell laden",
            "progress_stage_loading_ai_model": "Modell laden",
            "progress_stage_starting_separation": "Trennung starten",
            "progress_stage_writing_stems": "Stems schreiben",
            "progress_stage_complete": "Abgeschlossen",
            "progress_cancel_button": "Abbrechen",
            "progress_cancel_tooltip": "Trennung abbrechen",
            "progress_cancelled_status": "Abgebrochen",
            "tooltip_cancel_processing": "Trennung abbrechen",
        },
        "es": {
            "progress_stage_processing": "Procesando",
            "progress_stage_loading_model": "Cargando modelo",
            "progress_stage_loading_ai_model": "Cargando modelo",
            "progress_stage_starting_separation": "Iniciando separación",
            "progress_stage_writing_stems": "Escribiendo pistas separadas",
            "progress_stage_complete": "Completado",
            "progress_cancel_button": "Cancelar",
            "progress_cancel_tooltip": "Cancelar separación",
            "progress_cancelled_status": "Cancelado",
            "tooltip_cancel_processing": "Cancelar separación",
        },
    }
    files = [
        Path(__file__).parent.parent.parent / "i18n" / "languages.lua",
        Path(__file__).parent.parent.parent / "scripts" / "reaper" / "i18n" / "languages.lua",
    ]

    for file_path in files:
        for lang_code, expected_values in expected.items():
            block = extract_language_block(file_path, lang_code)
            assert block, f"Missing language block {lang_code!r} in {file_path}"
            for key, value in expected_values.items():
                assert extract_string_value(block, key) == value, (
                    f"{file_path} {lang_code}.{key} drifted from expected progress UI label"
                )


def test_language_tooltip_includes_right_click_hint_in_all_locales():
    # Semantic contract per locale: the tooltip must communicate both that it
    # changes the language and that right-click toggles tooltips. Exact
    # phrasing may evolve, so we assert on the localized vocabulary for each
    # concept rather than pinning a single frozen sentence.
    expected_semantics = {
        "en": {"language_change": "language", "right_click": "right-click"},
        "nl": {"language_change": "taal", "right_click": "rechtsklik"},
        "de": {"language_change": "sprache", "right_click": "rechtsklick"},
        "es": {"language_change": "idioma", "right_click": "botón derecho"},
    }
    files = [
        Path(__file__).parent.parent.parent / "i18n" / "languages.lua",
        Path(__file__).parent.parent.parent / "scripts" / "reaper" / "i18n" / "languages.lua",
    ]
    keys = ("tooltip_lang", "tooltip_change_language")

    for file_path in files:
        for lang_code, markers in expected_semantics.items():
            block = extract_language_block(file_path, lang_code)
            assert block, f"Missing language block {lang_code!r} in {file_path}"
            for key in keys:
                value = extract_string_value(block, key)
                assert value, f"{file_path} {lang_code}.{key} is missing"
                lowered = value.lower()
                assert markers["language_change"] in lowered, (
                    f"{file_path} {lang_code}.{key} missing language-change hint: {value!r}"
                )
                assert markers["right_click"] in lowered, (
                    f"{file_path} {lang_code}.{key} missing right-click hint: {value!r}"
                )


def test_german_edks_copy_uses_correct_zuerst_spelling():
    # Regression guard: the German word "zuerst" (first) was previously
    # shipped as the invalid spelling "züerst" in the Kit Split / EDKS copy.
    files = [
        Path(__file__).parent.parent.parent / "i18n" / "languages.lua",
        Path(__file__).parent.parent.parent / "scripts" / "reaper" / "i18n" / "languages.lua",
    ]
    keys = ("tooltip_preset_edks", "edks_planned_message", "help_step3_detail", "help_6stem_desc")

    for file_path in files:
        block = extract_language_block(file_path, "de")
        assert block, f"Missing language block 'de' in {file_path}"
        assert "züerst" not in block, f"{file_path} de block contains invalid spelling 'züerst'"
        for key in keys:
            value = extract_string_value(block, key)
            assert value, f"{file_path} de.{key} is missing"
            assert "zuerst" in value, f"{file_path} de.{key} missing correct spelling 'zuerst': {value!r}"


def test_spanish_ui_uses_expected_music_production_terms():
    root = Path(__file__).parent.parent.parent
    files = [
        root / "i18n" / "languages.lua",
        root / "scripts" / "reaper" / "i18n" / "languages.lua",
    ]
    expected = {
        "presets": "Ajustes predefinidos:",
        "workflow_drumkit_label": "Kit Directo",
        "workflow_drumkit_short_label": "Kit Directo",
        "workflow_edks_label": "División del Kit",
        "workflow_edks_short_label": "División del Kit",
        "stems": "pistas",
        "drum_stems_label": "Pistas de batería:",
        "model": "Modelo:",
        "drum_mode": "Modo:",
        "vocals": "Voces",
        "drums": "Batería",
        "bass": "Bajo",
        "other": "Otros",
        "guitar": "Guitarra",
        "piano": "Piano",
        "tooltip_stem_vocals": "Selecciona solo la pista de la voz.",
        "tooltip_stem_drums": "Selecciona solo la pista de la batería.",
        "tooltip_stem_bass": "Selecciona solo la pista del bajo.",
        "tooltip_stem_other": "Selecciona solo la pista de otros.",
        "tooltip_stem_guitar": "Selecciona solo la pista de guitarra.",
        "tooltip_stem_piano": "Selecciona solo la pista de piano.",
        "tooltip_stem_drumkit_kick": "Bombo [1]",
        "tooltip_stem_drumkit_snare": "Caja [2]",
        "tooltip_stem_drumkit_toms": "Toms [3]",
        "tooltip_stem_drumkit_hihat": "Charles",
        "tooltip_stem_drumkit_ride": "Platillo [5]",
        "tooltip_stem_drumkit_crash": "Plato [6]",
        "model_fast_desc": "htdemucs - El modelo más rápido, buena calidad (4 pistas)",
        "model_quality_desc": "htdemucs_ft - La mejor calidad, más lento (4 pistas)",
        "model_6stem_desc": "htdemucs_6s - Añade separación entre guitarra y piano.",
        "model_expanded_drumkit_desc": "Modelo expandido de batería para una división más detallada. [S]",
        "model_label_fast": "Rápido",
        "model_label_quality": "Calidad",
        "model_label_6stem": "6 pistas",
        "model_label_expanded": "Expandido",
        "tooltip_section_presets": "Opciones rápidas para los conjuntos de pistas habituales.",
        "tooltip_section_stems": "Elige qué pistas se van a crear.",
        "tooltip_preset_all": "Selecciona todas las pistas disponibles.",
        "tooltip_preset_drumkit": "Para pistas que solo contienen batería o muestras. Divide la señal de batería directamente en partes del kit.",
        "device_auto_label": "Automático",
        "device_cpu_label": "UPC",
        "backend_label": "Motor interno",
        "device_auto_desc": "Elige automáticamente el mejor procesamiento disponible. En Apple Silicon, Automático usa Apple MPS para las pistas normales.",
        "device_cpu_desc": "Fuerza el procesamiento por UPC (alternativa compatible; kit de batería suele ser mucho más lento en UPC).",
        "footer_device_cpu_label": "UPC",
        "tooltip_section_model": "Selecciona el modo y los detalles del grupo de pistas.",
        "tooltip_section_drum_mode": "Elige entre Kit Directo y División del Kit.",
        "new_track": "Pista nueva",
        "new_tracks": "Pistas nuevas",
        "in_place": "En el mismo lugar",
        "tooltip_new_tracks": "Crea pistas independientes para cada pista separada",
        "tooltip_in_place": "Sustituir el original por las pistas separadas como tomas.",
        "tooltip_section_grouping": "Elige si los elementos seleccionados tendrán grupos de salida independientes o compartirán un grupo por pista de origen.",
        "grouping_per_item": "Por unidad",
        "grouping_per_source_track": "Por pista",
        "tooltip_grouping_per_item": "Por unidad: crea un grupo de salida independiente para cada unidad seleccionada.",
        "tooltip_grouping_per_source_track": "Por pista de origen: reutiliza un grupo de salida por pista de origen, de modo que varios elementos de la misma pista de origen compartan las pistas separadas.",
        "tooltip_section_storage": "Elige dónde se guardarán los archivos creados.",
        "browse": "Seleccionar carpeta",
        "path_browse_folder_hint": "Buscar una carpeta personalizada de pistas separadas.",
        "path_not_set": "sin definir",
        "path_rightclick_manual_hint": "Pulsa con el botón derecho: escribe o pega la ruta manualmente.",
        "tooltip_section_after": "Acciones opcionales que se pueden aplicar tras el procesamiento.",
        "create_folder": "Carpeta",
        "tooltip_create_folder": "Agrupar las pistas separadas en una carpeta de pistas.",
        "mute_original": "Silenciar original",
        "tooltip_mute_original": "Silenciar los elementos originales tras la separación.",
        "delete_original": "Eliminar el original",
        "tooltip_delete_original": "Eliminar los elementos originales tras la separación.",
        "delete_track": "Eliminar pista",
        "tooltip_delete_track": "Eliminar las pistas originales tras la separación.",
        "mute_track": "Silenciar pista",
        "tooltip_mute_track": "Silenciar las pistas originales tras la separación.",
        "close": "Cerrar",
        "tooltip_close": "Cerrar STEMwerk (ESC)",
        "process_action": "Procesar",
        "tooltip_change_language": "Cambiar idioma. Pulsa con el botón derecho: activar/desactivar las sugerencias.",
        "tooltip_theme": "Cambiar entre modo oscuro y modo claro",
        "tooltip_ui_mode": "Cambiar al modo visual de la interfaz de usuario",
        "tooltip_switch_visual_ui": "Cambiar al modo visual de la interfaz de usuario",
        "select_audio": "Selecciona el audio en REAPER",
        "select_audio_tooltip": "Inicio. Selecciona pistas, elementos multimedia o un intervalo de tiempo.",
        "tooltip_footer_selected": "Muestra cuántos elementos seleccionados y pistas de origen se van a procesar.",
        "tooltip_footer_location": "Muestra el plan actual de agrupación y almacenamiento de la salida.",
        "tooltip_footer_output": "Muestra cuántas salidas de grupos de pistas se crearán a partir de la selección actual.",
        "help_tooltip": "Abrir ayuda",
        "logo_tooltip": "Centro de ayuda de STEMwerk",
        "tooltip_logo_help": "Centro de ayuda de STEMwerk",
        "help_native_title": "Centro de ayuda de STEMwerk",
        "help_native_subtitle": "Configuración, pistas y flujo de trabajo",
        "help_native_models": "Modo",
        "help_stems": "Pistas",
        "help_native_presets": "Ajustes predefinidos:",
        "help_native_key_toggle_stems": "Activar pistas (1-6 en 6 pistas)",
        "help_native_4stem": "4 pistas",
        "help_native_6stem": "6 pistas (htdemucs_6s)",
        "help_native_6stem_adds": "Se añaden al conjunto de 4 pistas.",
        "help_native_direct_kit_label": "Kit Directo",
        "help_native_kit_split_label": "División del Kit",
        "help_native_direct_kit_desc": "Bombo directo, Caja/Redoblante, Toms, Charles, Platillo y Plato",
        "help_native_kit_split_desc": "Primero la batería, luego Bombo, Caja/Redoblante, Toms, Charles, Platillo y Plato",
        "help_native_method_cpu_desc": "Alternativa compatible, normalmente más lenta para Kit de batería",
        "help_native_method_gpu_desc": "Mucho más rápida para Kit de batería cuando es compatible",
        "help_native_grouping_note": "La agrupación decide si los elementos seleccionados tienen sus propios grupos de salida o comparten uno por pista de origen.",
        "help_native_selection_priority": "Los elementos y las pistas tienen prioridad.",
        "help_native_temp_io": "WAV de entrada y pistas de salida.",
        "help_native_ui_mode_native_desc": "Interfaz nativa predeterminada",
        "help_native_ui_mode_visual_desc": "Interfaz visual animada de flarkAUDIO",
        "help_native_welcome_sub": "Utilidad de separación de pistas para REAPER.",
        "help_native_drums_desc": "Aísla para la toma de muestras, la práctica o el análisis del ritmo.",
        "help_native_about_4stem": "4 pistas: Voces, Batería, Bajo, Otros",
        "help_native_about_6stem": "6 pistas: añade Guitarra y Piano",
        "help_native_about_models": "Modos: Rápido / Calidad / Expandido",
        "help_native_about_output": "En nuevas pistas o en el lugar",
        "help_native_about_parallel": "El modo paralelo ejecuta varias tareas cuando es seguro",
        "help_native_about_limits": "La UPC y la GPU se limitan de forma conservadora",
        "progress_stage_processing": "Procesando",
        "progress_stage_starting_separation": "Iniciando separación",
        "tooltip_cancel_processing": "Cancelar separación",
    }
    for file_path in files:
        block = extract_language_block(file_path, "es")
        assert block, f"Missing language block 'es' in {file_path}"
        for key, value in expected.items():
            assert extract_string_value(block, key) == value, (
                f"{file_path} es.{key} drifted from expected Spanish UI term"
            )


def test_language_selector_cycles_and_validators_include_spanish():
    root = Path(__file__).parent.parent.parent
    main = (root / "scripts" / "reaper" / "STEMwerk.lua").read_text(encoding="utf-8")
    controls = (root / "scripts" / "reaper" / "_internal" / "STEMwerk_UI_Controls.lua").read_text(encoding="utf-8")
    settings = (root / "scripts" / "reaper" / "_internal" / "STEMwerk_Settings.lua").read_text(encoding="utf-8")
    setup = (root / "scripts" / "reaper" / "_internal" / "STEMwerk_Setup_Internal.lua").read_text(encoding="utf-8")
    helpers = (root / "scripts" / "reaper" / "_internal" / "STEMwerk_Helpers.lua").read_text(encoding="utf-8")

    assert '{"en", "nl", "de"}' not in main
    assert main.count('{"en", "nl", "de", "es"}') == 4
    assert '{"en", "nl", "de"}' not in controls
    assert controls.count('{"en", "nl", "de", "es"}') == 1
    assert 'if v:find("es", 1, true) == 1 then return "es" end' in settings
    assert 'if lang:find("es", 1, true) == 1 then return "es" end' in helpers
    assert 'language == "nl" or language == "de" or language == "es" or language == "en"' in setup
    assert 'lang ~= "nl" and lang ~= "de" and lang ~= "es"' in setup


def test_color_mode_button_labels_use_ctrl_prefix():
    helper = (
        Path(__file__).parent.parent.parent
        / "scripts"
        / "reaper"
        / "_internal"
        / "STEMwerk_Helpers.lua"
    ).read_text(encoding="utf-8")
    for label in ("Ctrl T+M", "Ctrl -T", "Ctrl -M", "Ctrl+apagado"):
        assert f'return "{label}"' in helper, f"color mode label {label!r} changed"
    assert 'return "Clr ' not in helper, "legacy Clr color-mode labels must be gone"


def test_spanish_main_ui_header_and_drum_labels_are_fixed():
    root = Path(__file__).parent.parent.parent
    main = (root / "scripts" / "reaper" / "STEMwerk.lua").read_text(encoding="utf-8")
    helper = (
        root / "scripts" / "reaper" / "_internal" / "STEMwerk_Helpers.lua"
    ).read_text(encoding="utf-8")

    assert 'local modelHeaderKey = "model"' in main
    assert 'local modelHeaderTipKey = "tooltip_section_model"' in main
    assert 'drumModeActive and "drum_mode"' not in main
    for label in (
        "Bombo (1)",
        "Caja (2)",
        "Tom (3)",
        "Charles (4)",
        "Platillo (5)",
        "Plato (6)",
    ):
        assert f'label = "{label}"' in main, f"missing Spanish drum stem label {label!r}"
    assert 'if lang == "es" then return "Temporal" end' in helper
    assert 'if lang == "es" then return "Personalizado" end' in helper
    assert 'if lang == "es" then return "Seleccionar carpeta" end' in helper


def test_spanish_main_ui_columns_and_device_labels_fit():
    root = Path(__file__).parent.parent.parent
    main = (root / "scripts" / "reaper" / "STEMwerk.lua").read_text(encoding="utf-8")

    # Spanish headers/buttons get a wider first column so the ellipsis ".." is
    # not needed for "Ajustes predefinidos:" or "División del Kit (X)".
    assert '(HELPERS.getUiLanguageCode() == "es") and S(112) or S(64)' in main
    assert '(HELPERS.getUiLanguageCode() == "es") and S(76) or S(62)' in main
    # Widening the presets column must not stretch the stems column/buttons.
    assert 'drawRadio(col2X, stemY, stem.selected, label, nil, stemsW' in main
    assert 'drawToggleButton(col2X, stemY, stemsW, btnH' in main
    # Drum Kit workflows label the third model button "Expandido".
    assert 'and trSafe("model_label_expanded", "Expanded")' in main
    # Auto/CPU device buttons and their tooltips are localized (Auto / UPC).
    assert 'trSafeValue("device_auto_label", (dev and dev.name) or "Auto")' in main
    assert 'trSafeValue("device_cpu_label", (dev and dev.name) or "CPU")' in main
    assert 'local function localizedBackendTypeLabel(dev)' in main
    # Help center hardcoded English labels are routed through the language table.
    assert 'tr("help_native_direct_kit_label", "Direct Kit")' in main
    assert 'tr("help_native_kit_split_label", "Kit Split")' in main
    assert 'tr("device_auto_label", "Auto")' in main
    assert 'tr("device_cpu_label", "CPU")' in main
    assert 'addLine(l, "  K / I   Karaoke / Instrumental")' not in main
    assert 'addLine(l, "  Fast        "' not in main
    assert 'addLine(l, "  Direct Kit  "' not in main


def main():
    """Run all i18n tests."""
    print("Testing STEMwerk Language Files\n")
    
    tests = [
        ("All languages present", test_all_languages_present),
        ("Language completeness", test_language_completeness),
        ("Critical keys present", test_critical_keys_present),
        ("Coverage report", test_language_coverage),
    ]
    
    results = []
    for name, test_func in tests:
        print(f"\n--- {name} ---")
        try:
            result = test_func()
            results.append(result)
        except Exception as e:
            print(f"✗ Test failed with error: {e}")
            results.append(False)
    
    print("\n" + "=" * 50)
    passed = sum(results)
    total = len(results)
    print(f"Results: {passed}/{total} tests passed")
    
    return 0 if all(results) else 1


if __name__ == '__main__':
    exit(main())
