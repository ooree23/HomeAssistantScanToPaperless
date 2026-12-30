from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import logging
import os
import shutil
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from ..const import DOMAIN, STORAGE_VERSION

import asyncio

_INSTALL_LOCKS: dict[str, asyncio.Lock] = {}

# by Aurélien Tomassini - ooree23
# Tools : installer les custom_sentences

_LOGGER = logging.getLogger(__name__)

@dataclass(frozen=True)
class SentenceFileStatus:
    """État d'un fichier YAML de sentences pour une langue."""

    lang: str
    file_name: str
    file_path: str
    current_hash: str | None
    new_hash: str
    installed_hash: str | None
    written_at: str | None
    has_diff: bool
    reason: str | None
    new_content: str | None = None


def _get_file_hash(filename: str) -> str | None:
    """Calcule le hash MD5 d'un fichier en normalisant les fins de ligne."""
    hash_md5 = hashlib.md5()
    try:
        with open(filename, "r", encoding="utf-8", newline=None) as f:
            for line in f:
                hash_md5.update(line.encode("utf-8"))
        return hash_md5.hexdigest()
    except FileNotFoundError:
        return None


def _get_sentence_store(hass: HomeAssistant) -> Store[dict[str, Any]]:
    """Retourne le Store dédié au suivi des hashes et dates des sentences."""
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}_sentences")


def _compute_file_reason(
        *,
        auto_install_enabled: bool,
        dest_hash: str | None,
        new_hash: str,
        installed_hash: str | None,
) -> tuple[bool, str | None]:
    """Détermine si le fichier diffère et la raison ('notes') associée."""
    has_diff = dest_hash != new_hash
    if not has_diff:
        return False, None

    if not auto_install_enabled:
        return True, "auto_update_disabled"

    if dest_hash is not None and (
            installed_hash is None or dest_hash != installed_hash
    ):
        return True, "custom_modification_detected"

    return True, None


def _inspect_languages_sync(
        source_root: str,
        dest_root: str,
        saved_records: dict[str, dict[str, Any]],
        auto_install_enabled: bool,
) -> dict[str, list[SentenceFileStatus]]:
    """Calcule l'état de tous les fichiers YAML par langue."""
    result: dict[str, list[SentenceFileStatus]] = {}
    if not os.path.isdir(source_root):
        return result

    for lang_dir in sorted(os.listdir(source_root)):
        source_lang_path = os.path.join(source_root, lang_dir)
        if not os.path.isdir(source_lang_path):
            continue

        dest_lang_path = os.path.join(dest_root, lang_dir)
        lang_statuses: list[SentenceFileStatus] = []

        for file_name in sorted(os.listdir(source_lang_path)):
            if not file_name.endswith(".yaml"):
                continue

            rel_key = f"{lang_dir}/{file_name}"
            source_file = os.path.join(source_lang_path, file_name)
            dest_file = os.path.join(dest_lang_path, file_name)

            new_hash = _get_file_hash(source_file)
            if new_hash is None:
                continue

            current_hash = _get_file_hash(dest_file)
            record = saved_records.get(rel_key, {})
            installed_hash = record.get("installed_hash")
            written_at: str | None = record.get("written_at")
            if written_at is None and os.path.isfile(dest_file):
                mtime = os.path.getmtime(dest_file)
                written_at = datetime.fromtimestamp(mtime, tz=timezone.utc).isoformat()

            has_diff, reason = _compute_file_reason(
                auto_install_enabled=auto_install_enabled,
                dest_hash=current_hash,
                new_hash=new_hash,
                installed_hash=installed_hash,
            )

            new_content: str | None = None
            if has_diff:
                try:
                    with open(source_file, "r", encoding="utf-8") as f:
                        new_content = f.read()
                except OSError:
                    new_content = None

            lang_statuses.append(
                SentenceFileStatus(
                    lang=lang_dir,
                    file_name=file_name,
                    file_path=dest_file,
                    current_hash=current_hash,
                    new_hash=new_hash,
                    installed_hash=installed_hash,
                    written_at=written_at,
                    has_diff=has_diff,
                    reason=reason,
                    new_content=new_content,
                )
            )

        result[lang_dir] = lang_statuses

    return result


def _install_sentences_sync(
        source_root: str,
        dest_root: str,
        saved_records: dict[str, dict[str, Any]],
        target_lang: str | None = None,
        force_overwrite: bool = False,
) -> tuple[bool, dict[str, dict[str, Any]]]:
    """Copie/met à jour les fichiers absents ou non modifiés par l'utilisateur."""
    changes_made = False
    updated_records: dict[str, dict[str, Any]] = {
        k: dict(v) for k, v in saved_records.items()
    }
    now_iso = datetime.now(timezone.utc).isoformat()

    for lang_dir in sorted(os.listdir(source_root)):
        if target_lang is not None and lang_dir != target_lang:
            continue

        source_lang_path = os.path.join(source_root, lang_dir)
        if not os.path.isdir(source_lang_path):
            continue

        dest_lang_path = os.path.join(dest_root, lang_dir)
        os.makedirs(dest_lang_path, exist_ok=True)

        for file_name in sorted(os.listdir(source_lang_path)):
            if not file_name.endswith(".yaml"):
                continue

            rel_key = f"{lang_dir}/{file_name}"
            source_file = os.path.join(source_lang_path, file_name)
            dest_file = os.path.join(dest_lang_path, file_name)

            source_hash = _get_file_hash(source_file)
            if source_hash is None:
                continue

            dest_hash = _get_file_hash(dest_file)
            prev_record = updated_records.get(rel_key, {})
            installed_hash = prev_record.get("installed_hash")
            prev_written_at = prev_record.get("written_at")

            can_overwrite = (
                    force_overwrite
                    or dest_hash is None
                    or (installed_hash is not None and dest_hash == installed_hash)
            )

            if not can_overwrite:
                _LOGGER.info(
                    "Conservation des modifications utilisateur sur %s",
                    dest_file,
                )
                continue

            if dest_hash != source_hash:
                shutil.copy2(source_file, dest_file)
                _LOGGER.info("Mise à jour phrase Assist : %s", dest_file)
                changes_made = True
                updated_records[rel_key] = {
                    "installed_hash": source_hash,
                    "written_at": now_iso,
                }
            else:
                _LOGGER.debug("Hashes identiques pour %s, aucune copie nécessaire.", dest_file)
                updated_records[rel_key] = {
                    "installed_hash": source_hash,
                    "written_at": prev_written_at,
                }

    return changes_made, updated_records


def _uninstall_sentences_sync(
        source_root: str,
        dest_root: str,
        saved_records: dict[str, dict[str, Any]],
) -> tuple[bool, dict[str, dict[str, Any]]]:
    """Supprime uniquement les fichiers encore identiques au dernier hash installé."""
    removed_any_file = False
    remaining_records: dict[str, dict[str, Any]] = {
        k: dict(v) for k, v in saved_records.items()
    }

    for lang_dir in sorted(os.listdir(source_root)):
        source_lang_path = os.path.join(source_root, lang_dir)
        if not os.path.isdir(source_lang_path):
            continue

        dest_lang_path = os.path.join(dest_root, lang_dir)
        if not os.path.isdir(dest_lang_path):
            continue

        for file_name in sorted(os.listdir(source_lang_path)):
            if not file_name.endswith(".yaml"):
                continue

            rel_key = f"{lang_dir}/{file_name}"
            dest_file = os.path.join(dest_lang_path, file_name)
            record = remaining_records.get(rel_key, {})
            installed_hash = record.get("installed_hash")

            if not os.path.isfile(dest_file):
                remaining_records.pop(rel_key, None)
                continue

            dest_hash = _get_file_hash(dest_file)
            if installed_hash is not None and dest_hash == installed_hash:
                os.remove(dest_file)
                _LOGGER.info("Suppression du fichier de sentences non modifié : %s", dest_file)
                remaining_records.pop(rel_key, None)
                removed_any_file = True
            else:
                _LOGGER.info(
                    "Fichier de sentences conservé car modifié par l'utilisateur : %s",
                    dest_file,
                )

    return removed_any_file, remaining_records


async def async_get_sentences_status(
        hass: HomeAssistant,
        *,
        auto_install_enabled: bool,
) -> dict[str, list[SentenceFileStatus]]:
    """Retourne l'état des fichiers de sentences regroupé par langue."""
    source_root = hass.config.path("custom_components", DOMAIN, "custom_sentences")
    dest_root = hass.config.path("custom_sentences")
    store = _get_sentence_store(hass)
    data = await store.async_load() or {}
    saved_records: dict[str, dict[str, Any]] = dict(data.get("files", {}))

    return await hass.async_add_executor_job(
        _inspect_languages_sync,
        source_root,
        dest_root,
        saved_records,
        auto_install_enabled,
    )

def _reload_conversation_sync(hass: HomeAssistant) -> bool:
    """Recharge les phrases Assist de façon synchrone (comme dans OLD)."""
    try:
        hass.services.call("conversation", "reload", blocking=True)
        _LOGGER.info("Les phrases Assist ont été rechargées avec succès.")
        return True
    except Exception as e:
        _LOGGER.warning(
            "Impossible de rafraîchir automatiquement les phrases Assist (%s). Redémarrage nécessaire.",
            e,
        )
        return False

async def async_install_sentences(
        hass: HomeAssistant,
        *,
        target_lang: str | None = None,
        force_overwrite: bool = False,
) -> bool:
    """Installe/met à jour les sentences et retourne True si un redémarrage est requis."""
    source_root = hass.config.path("custom_components", DOMAIN, "custom_sentences")
    dest_root = hass.config.path("custom_sentences")
    if not os.path.exists(source_root):
        _LOGGER.warning("Dossier source des sentences introuvable : %s", source_root)
        return False

    store = _get_sentence_store(hass)
    data = await store.async_load() or {}
    saved_records: dict[str, dict[str, Any]] = dict(data.get("files", {}))

    changes_made, updated_records = await hass.async_add_executor_job(
        _install_sentences_sync,
        source_root,
        dest_root,
        saved_records,
        target_lang,
        force_overwrite,
    )

    if updated_records != saved_records:
        await store.async_save({"files": updated_records})

    if not changes_made:
        _LOGGER.info("Pas de mise à jour nécessaire des phrases Assist")
        return False

    return not await hass.async_add_executor_job(_reload_conversation_sync, hass)


async def async_uninstall_sentences(hass: HomeAssistant) -> bool:
    """Supprime uniquement les fichiers de sentences non modifiés."""
    source_root = hass.config.path("custom_components", DOMAIN, "custom_sentences")
    dest_root = hass.config.path("custom_sentences")
    if not os.path.exists(source_root) or not os.path.exists(dest_root):
        return False

    store = _get_sentence_store(hass)
    data = await store.async_load() or {}
    saved_records: dict[str, dict[str, Any]] = dict(data.get("files", {}))

    removed_any_file, remaining_records = await hass.async_add_executor_job(
        _uninstall_sentences_sync,
        source_root,
        dest_root,
        saved_records,
    )

    if remaining_records != saved_records:
        await store.async_save({"files": remaining_records})

    if removed_any_file:
        await hass.async_add_executor_job(_reload_conversation_sync, hass)

    return removed_any_file