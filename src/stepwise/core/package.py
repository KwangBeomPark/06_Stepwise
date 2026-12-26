"""Package serialization and atomic file I/O for .swm (Stepwise Macro) archives.

Section 6.1 specifications:
- .swm is a zip package containing macro.json and images/
- Never bundles business data files
- Uses atomic write (temp file -> os.replace) to prevent file corruption
"""

from __future__ import annotations

import json
import os
import tempfile
import zipfile
from collections.abc import Callable, Mapping

from stepwise.core.errors import MacroSyntaxError
from stepwise.core.migration import migrate_macro_data
from stepwise.core.models import Macro
from stepwise.core.schema import validate_macro_dict


def _safe_extract_zip(zf: zipfile.ZipFile, target_dir: str) -> None:
    """Extract zip members into target_dir while preventing Zip Slip path traversal."""
    root = os.path.realpath(target_dir)
    for member in zf.infolist():
        member_name = member.filename
        if os.path.isabs(member_name) or member_name.startswith(("/", "\\")):
            raise MacroSyntaxError(f"Unsafe archive entry path: '{member_name}'")
        dest_path = os.path.realpath(os.path.join(root, member_name))
        if dest_path != root and not dest_path.startswith(root + os.sep):
            raise MacroSyntaxError(f"Archive entry escapes target directory: '{member_name}'")
    zf.extractall(target_dir)


def load_package(swm_path: str, extract_dir: str | None = None) -> tuple[Macro, str]:
    """Load a .swm package file, extract images to a directory, and return Macro and unpack directory."""
    if not os.path.exists(swm_path):
        raise FileNotFoundError(f"Macro package not found: {swm_path}")

    # If already a raw directory or JSON file
    if os.path.isdir(swm_path):
        json_path = os.path.join(swm_path, "macro.json")
        with open(json_path, encoding="utf-8") as f:
            data = json.load(f)
        validate_macro_dict(data)
        migrated = migrate_macro_data(data)
        return Macro.from_dict(migrated), swm_path

    if swm_path.lower().endswith(".json"):
        with open(swm_path, encoding="utf-8") as f:
            data = json.load(f)
        validate_macro_dict(data)
        migrated = migrate_macro_data(data)
        return Macro.from_dict(migrated), os.path.dirname(os.path.abspath(swm_path))

    # Standard .swm (ZIP archive)
    target_dir = extract_dir or tempfile.mkdtemp(prefix="stepwise_pkg_")
    with zipfile.ZipFile(swm_path, "r") as zf:
        _safe_extract_zip(zf, target_dir)

    json_path = os.path.join(target_dir, "macro.json")
    if not os.path.exists(json_path):
        raise ValueError(f"Corrupt .swm package: missing macro.json in {swm_path}")

    with open(json_path, encoding="utf-8") as f:
        data = json.load(f)

    validate_macro_dict(data)
    migrated = migrate_macro_data(data)
    return Macro.from_dict(migrated), target_dir


def _save_json_package(
    macro: Macro,
    json_path: str,
    image_files: Mapping[str, str | bytes] | None = None,
) -> None:
    """Save Macro as atomic UTF-8 JSON and mirror any referenced image assets safely."""
    macro_dir = os.path.dirname(os.path.abspath(json_path))
    os.makedirs(macro_dir, exist_ok=True)
    real_root = os.path.realpath(macro_dir)

    macro_dict = macro.to_dict()
    validate_macro_dict(macro_dict)
    json_bytes = json.dumps(macro_dict, indent=2, ensure_ascii=False).encode("utf-8")

    if image_files:
        for img_name, img_data in image_files.items():
            norm_name = img_name.replace("\\", "/").lstrip("/")
            entry_name = (
                norm_name if norm_name.startswith("images/") else f"images/{norm_name}"
            )
            dest_path = os.path.realpath(os.path.join(real_root, entry_name))
            if dest_path != real_root and not dest_path.startswith(real_root + os.sep):
                raise MacroSyntaxError(f"Unsafe image asset path: '{img_name}'")
            payload: bytes | None = None
            if isinstance(img_data, bytes):
                payload = img_data
            elif isinstance(img_data, str) and os.path.exists(img_data):
                if os.path.realpath(img_data) == dest_path:
                    continue
                with open(img_data, "rb") as src_f:
                    payload = src_f.read()
            if payload is None:
                continue
            if os.path.isfile(dest_path):
                try:
                    with open(dest_path, "rb") as existing_f:
                        if existing_f.read() == payload:
                            continue
                except OSError:
                    pass
            os.makedirs(os.path.dirname(dest_path), exist_ok=True)
            img_fd, temp_img = tempfile.mkstemp(
                dir=os.path.dirname(dest_path), prefix="stepwise_img_", suffix=".tmp"
            )
            try:
                with os.fdopen(img_fd, "wb") as out_f:
                    out_f.write(payload)
                os.replace(temp_img, dest_path)
            finally:
                if os.path.exists(temp_img):
                    try:
                        os.remove(temp_img)
                    except OSError:
                        pass

    fd, temp_json = tempfile.mkstemp(dir=macro_dir, prefix="stepwise_tmp_", suffix=".json")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(json_bytes)
        os.replace(temp_json, json_path)
    finally:
        if os.path.exists(temp_json):
            try:
                os.remove(temp_json)
            except OSError:
                pass


def save_package(
    macro: Macro,
    swm_path: str,
    image_files: Mapping[str, str | bytes] | None = None,
) -> None:
    """Save Macro to a .swm zip package (or atomic UTF-8 JSON for .json paths)."""
    if swm_path.lower().endswith(".json"):
        _save_json_package(macro, swm_path, image_files=image_files)
        return

    macro_dir = os.path.dirname(os.path.abspath(swm_path))
    os.makedirs(macro_dir, exist_ok=True)

    # Use a temporary file in the same directory for atomic replace across filesystem boundaries
    fd, temp_zip = tempfile.mkstemp(dir=macro_dir, prefix="stepwise_tmp_", suffix=".swm")
    os.close(fd)

    try:
        macro_dict = macro.to_dict()
        validate_macro_dict(macro_dict)
        json_bytes = json.dumps(macro_dict, indent=2, ensure_ascii=False).encode("utf-8")

        with zipfile.ZipFile(temp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            # 1. Write macro.json
            zf.writestr("macro.json", json_bytes)

            # 2. Write images
            if image_files:
                for img_name, img_data in image_files.items():
                    norm_name = img_name.replace("\\", "/").lstrip("/")
                    # Normalize bare names under images/ for backward compatibility
                    entry_name = (
                        norm_name if norm_name.startswith("images/") else f"images/{norm_name}"
                    )
                    if isinstance(img_data, bytes):
                        zf.writestr(entry_name, img_data)
                    elif isinstance(img_data, str) and os.path.exists(img_data):
                        zf.write(img_data, arcname=entry_name)

        # Atomic replacement
        os.replace(temp_zip, swm_path)
    finally:
        if os.path.exists(temp_zip):
            try:
                os.remove(temp_zip)
            except OSError:
                pass


def collect_extracted_assets(extract_dir: str) -> dict[str, bytes]:
    """Read all non-macro.json files recursively inside an extracted package directory."""
    assets: dict[str, bytes] = {}
    root = os.path.abspath(extract_dir)
    for dirpath, _dirnames, filenames in os.walk(root):
        for fname in filenames:
            full_path = os.path.join(dirpath, fname)
            rel = os.path.relpath(full_path, root).replace("\\", "/")
            if rel == "macro.json":
                continue
            with open(full_path, "rb") as f:
                assets[rel] = f.read()
    return assets


def repack_swm_with_updated_macro(
    src_swm: str,
    dst_swm: str,
    transform_fn: Callable[[Macro], None],
) -> Macro:
    """Copy a .swm archive to dst_swm atomically while updating only macro.json.

    Preserves every non-macro.json entry path verbatim (including nested subdirs
    and legacy bare filenames) so no image assets can ever be lost on rename/duplicate.
    """
    with tempfile.TemporaryDirectory(prefix="stepwise_repack_") as tmp_dir:
        macro, extract_dir = load_package(src_swm, extract_dir=tmp_dir)
        transform_fn(macro)
        macro_dict = macro.to_dict()
        validate_macro_dict(macro_dict)
        json_bytes = json.dumps(macro_dict, indent=2, ensure_ascii=False).encode("utf-8")

        dst_dir = os.path.dirname(os.path.abspath(dst_swm))
        os.makedirs(dst_dir, exist_ok=True)
        fd, temp_zip = tempfile.mkstemp(dir=dst_dir, prefix="stepwise_repack_", suffix=".swm")
        os.close(fd)
        try:
            assets = collect_extracted_assets(extract_dir)
            with zipfile.ZipFile(temp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("macro.json", json_bytes)
                for rel_path, content in assets.items():
                    zf.writestr(rel_path, content)
            os.replace(temp_zip, dst_swm)
        finally:
            if os.path.exists(temp_zip):
                try:
                    os.remove(temp_zip)
                except OSError:
                    pass
        return macro
