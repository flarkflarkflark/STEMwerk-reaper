#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
OUT_DIR="$ROOT_DIR/installer/macos/dist"
SCRIPTS_DIR="$ROOT_DIR/installer/macos/scripts"
BUNDLED_PAYLOAD_ROOT="$ROOT_DIR/scripts/reaper/_bundled/macos/apple-silicon"
PAYLOAD_MANIFEST="$ROOT_DIR/installer/macos/payload-manifest.txt"
PAYLOAD_AUDITOR="$ROOT_DIR/installer/macos/audit_payload.py"
PACKAGE_AUDITOR="$ROOT_DIR/installer/macos/audit_pkg.py"
DISTRIBUTION_FILE="$ROOT_DIR/installer/macos/Distribution.xml"
BRANDING_ASSET="$ROOT_DIR/installer/assets/stemwerk.png"
BRANDING_RENDERER="$ROOT_DIR/installer/macos/render_installer_logo.py"

VERSION="${STEMWERK_VERSION:-}"
PKG_ID="com.flarkaudio.stemwerk"
VARIANT="online"
OUTPUT_SUFFIX=""

usage() {
  cat <<'EOF'
Usage: build_pkg.sh [--variant online|bundled-apple-silicon|offline-bundled-apple-silicon-mps-allmodels]
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --variant)
      [[ $# -ge 2 ]] || {
        usage >&2
        exit 1
      }
      VARIANT="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "ERROR: unknown argument: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

if [[ -z "$VERSION" && -f "$ROOT_DIR/VERSION" ]]; then
  VERSION="$(tr -d '\r\n' < "$ROOT_DIR/VERSION")"
fi
if [[ -z "$VERSION" ]]; then
  echo "ERROR: STEMWERK_VERSION is not set and VERSION could not be read." >&2
  exit 1
fi

case "$VARIANT" in
  online)
    OUTPUT_SUFFIX=""
    ;;
  bundled-apple-silicon)
    OUTPUT_SUFFIX="-bundled-apple-silicon"
    ;;
  offline-bundled-apple-silicon-mps-allmodels)
    OUTPUT_SUFFIX="-offline-bundled-apple-silicon-mps-allmodels"
    ;;
  *)
    echo "ERROR: unsupported variant: $VARIANT" >&2
    usage >&2
    exit 1
    ;;
esac

STAGE="$ROOT_DIR/installer/macos/build/$VARIANT/root"
PAYLOAD_DEST="$STAGE/Users/Shared/STEMwerk-reaper/_bundled/macos/apple-silicon"
OUTPUT_PKG="$OUT_DIR/STEMwerk-$VERSION$OUTPUT_SUFFIX.pkg"
BUILD_DIR="$ROOT_DIR/installer/macos/build/$VARIANT"
COMPONENT_PKG="$BUILD_DIR/STEMwerk-component.pkg"
INSTALLER_RESOURCES="$BUILD_DIR/installer-resources"
BRANDING_RESIZE="$BUILD_DIR/stemwerk-installer-128.png"
PAYLOAD_INVENTORY="$ROOT_DIR/installer/macos/build/$VARIANT/payload-inventory.json"
PACKAGE_AUDIT_REPORT="$ROOT_DIR/installer/macos/build/$VARIANT/final-package-audit.json"
PACKAGE_REPACK_DIR=""

cleanup() {
  rm -f "$BRANDING_RESIZE"
  if [[ -n "$PACKAGE_REPACK_DIR" && -d "$PACKAGE_REPACK_DIR" ]]; then
    rm -rf "$PACKAGE_REPACK_DIR"
  fi
}
trap cleanup EXIT

remove_appledouble_sidecars() {
  find "$1" -name '._*' -delete
}

repack_pkg_without_appledouble() {
  PACKAGE_REPACK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/stemwerk-macos-pkg-repack.XXXXXX")"
  (
    cd "$PACKAGE_REPACK_DIR"
    xar -xf "$COMPONENT_PKG"
  )

  mkbom "$STAGE" "$PACKAGE_REPACK_DIR/Bom"
  (
    cd "$STAGE"
    find . -print | cpio -o --format odc --owner 0:80 2>/dev/null | gzip -c > "$PACKAGE_REPACK_DIR/Payload"
  )

  rm -f "$COMPONENT_PKG"
  (
    cd "$PACKAGE_REPACK_DIR"
    xar --compression none -cf "$COMPONENT_PKG" Bom Payload Scripts PackageInfo
  )
}

rm -rf "$STAGE" "$INSTALLER_RESOURCES"
rm -f "$COMPONENT_PKG" "$BRANDING_RESIZE"
mkdir -p "$OUT_DIR" "$STAGE/Users/Shared/STEMwerk-reaper" "$INSTALLER_RESOURCES"

# Installer.app branding is a product-archive resource, not payload content.
# Derive a compact presentation copy from the canonical repository logo so
# the Installer background is branded without placing a 512px image behind
# the package text. First retain the established sips resize exactly, then
# change only alpha bytes outside a deterministic rounded mask. Both package
# variants use this shared resource path.
sips -Z 128 "$BRANDING_ASSET" --out "$BRANDING_RESIZE" >/dev/null
python3 "$BRANDING_RENDERER" \
  "$BRANDING_RESIZE" \
  "$INSTALLER_RESOURCES/stemwerk.png"
rm -f "$BRANDING_RESIZE"
cp "$INSTALLER_RESOURCES/stemwerk.png" "$INSTALLER_RESOURCES/stemwerk-dark.png"
for language in en nl de; do
  cp -R "$ROOT_DIR/installer/macos/resources/$language.lproj" "$INSTALLER_RESOURCES/"
done

PAYLOAD_ROOT="$STAGE/Users/Shared/STEMwerk-reaper"
awk -F '\t' '
  $0 !~ /^#/ && NF >= 2 { if (seen[$2]++) { print "ERROR: duplicate payload destination: " $2 > "/dev/stderr"; exit 1 } }
' "$PAYLOAD_MANIFEST"
while IFS=$'\t' read -r source destination; do
  [[ -n "$source" && "${source:0:1}" != "#" ]] || continue
  [[ -e "$ROOT_DIR/$source" ]] || {
    echo "ERROR: manifest source is missing: $source" >&2
    exit 1
  }
  mkdir -p "$(dirname "$PAYLOAD_ROOT/$destination")"
  cp -p "$ROOT_DIR/$source" "$PAYLOAD_ROOT/$destination"
done < "$PAYLOAD_MANIFEST"
python3 "$ROOT_DIR/tools/generate_build_info.py" --output "$PAYLOAD_ROOT/BUILD_INFO"

case "$VARIANT" in
  online)
    rm -rf "$STAGE/Users/Shared/STEMwerk-reaper/_bundled/macos/apple-silicon"
    ;;
  bundled-apple-silicon|offline-bundled-apple-silicon-mps-allmodels)
    if [[ -d "$BUNDLED_PAYLOAD_ROOT" ]]; then
      mkdir -p "$(dirname "$PAYLOAD_DEST")"
      rsync -a --delete \
        --exclude='._*' --exclude='*.exe' --exclude='*.dll' \
        --exclude='*.bat' --exclude='*.cmd' --exclude='*.ps1' \
        "$BUNDLED_PAYLOAD_ROOT/" "$PAYLOAD_DEST/"
    else
      mkdir -p "$PAYLOAD_DEST"
      cat > "$PAYLOAD_DEST/.variant-placeholder" <<EOF
variant=$VARIANT
payload_status=missing
EOF
    fi
    ;;
esac

remove_appledouble_sidecars "$STAGE"
python3 "$PAYLOAD_AUDITOR" --root "$PAYLOAD_ROOT" \
  --variant "$VARIANT" --inventory "$PAYLOAD_INVENTORY"

if [[ "${STEMWERK_STAGE_ONLY:-0}" == "1" ]]; then
  echo "Staged and audited: $PAYLOAD_ROOT"
  exit 0
fi

# Ensure pkg scripts are executable
chmod +x "$SCRIPTS_DIR/postinstall" 2>/dev/null || true

pkgbuild \
  --root "$STAGE" \
  --scripts "$SCRIPTS_DIR" \
  --identifier "$PKG_ID" \
  --version "$VERSION" \
  "$COMPONENT_PKG"

repack_pkg_without_appledouble

rm -f "$OUTPUT_PKG"
productbuild \
  --distribution "$DISTRIBUTION_FILE" \
  --resources "$INSTALLER_RESOURCES" \
  --package-path "$BUILD_DIR" \
  "$OUTPUT_PKG"

PYTHONDONTWRITEBYTECODE=1 python3 "$PACKAGE_AUDITOR" \
  --package "$OUTPUT_PKG" \
  --variant "$VARIANT" \
  --expected-identifier "$PKG_ID" \
  --expected-version "$VERSION" \
  --expected-inventory "$PAYLOAD_INVENTORY" \
  --report "$PACKAGE_AUDIT_REPORT"

echo "Built: $OUTPUT_PKG"
