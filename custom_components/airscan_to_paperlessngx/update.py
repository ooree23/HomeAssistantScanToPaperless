from __future__ import annotations

import json
import os
from typing import Any

from homeassistant.components.update import UpdateEntity, UpdateEntityFeature
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import AirScanConfigEntry, ScanToPaperlessRuntime, signal_state_updated
from .const import (
    CONF_AUTO_INSTALL_SENTENCES,
    CONF_AUTO_INSTALL_SENTENCES_DEFAULT_VALUE,
    DOMAIN,
)
from .services.custom_sentences_installer import (
    SentenceFileStatus,
    async_get_sentences_status,
    async_install_sentences,
)


async def async_setup_entry(
        hass: HomeAssistant,
        entry: AirScanConfigEntry,
        async_add_entities: AddEntitiesCallback,
) -> None:
    """Configure les entités update de config par langue pour les sentences Assist."""
    auto_install = bool(
        entry.data.get(
            CONF_AUTO_INSTALL_SENTENCES,
            CONF_AUTO_INSTALL_SENTENCES_DEFAULT_VALUE,
        )
    )
    if not auto_install:
        return

    runtime = entry.runtime_data
    statuses_by_lang = await async_get_sentences_status(
        hass, auto_install_enabled=auto_install
    )

    async_add_entities(
        AssistSentencesUpdateEntity(
            hass=hass,
            entry=entry,
            runtime=runtime,
            lang=lang,
            initial_statuses=statuses,
            auto_install_enabled=auto_install,
        )
        for lang, statuses in sorted(statuses_by_lang.items())
    )


def _load_sentence_reason_translations(
        hass: HomeAssistant, lang: str | None
) -> dict[str, str]:
    """Charge les traductions des notes depuis translations/<lang>.json avec repli sur en.json."""
    translations_dir = hass.config.path("custom_components", DOMAIN, "translations")
    candidates: list[str] = []

    if lang:
        normalized = lang.lower().replace("_", "-")
        candidates.append(normalized)
        if "-" in normalized:
            candidates.append(normalized.split("-", 1)[0])

    if "en" not in candidates:
        candidates.append("en")

    for code in candidates:
        file_path = os.path.join(translations_dir, f"{code}.json")
        if not os.path.isfile(file_path):
            continue
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            notes_map = data.get("custom_sentences", {}).get("notes")
            if isinstance(notes_map, dict):
                return {str(k): str(v) for k, v in notes_map.items()}
        except (OSError, json.JSONDecodeError):
            continue

    return {}


class AssistSentencesUpdateEntity(UpdateEntity):
    """Entité update de config suivant l'état des sentences Assist pour une langue."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_has_entity_name = True
    _attr_supported_features = UpdateEntityFeature.INSTALL
    _attr_translation_key = "sentences_assist"

    def __init__(
            self,
            hass: HomeAssistant,
            entry: AirScanConfigEntry,
            runtime: ScanToPaperlessRuntime,
            lang: str,
            initial_statuses: list[SentenceFileStatus],
            auto_install_enabled: bool,
    ) -> None:
        """Initialise l'entité update pour la langue donnée."""
        self.hass = hass
        self._entry = entry
        self._runtime = runtime
        self._lang = lang
        self._statuses: list[SentenceFileStatus] = initial_statuses
        self._auto_install_enabled = auto_install_enabled
        self._attr_unique_id = f"{entry.entry_id}_sentences_update_{lang}"
        self._attr_device_info = runtime.get_device_info()

    async def async_added_to_hass(self) -> None:
        """Abonne l'entité aux changements d'état du runtime."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_state_updated(self._runtime.entry_id),
                self._handle_runtime_update,
            )
        )
        await self._refresh_statuses()

    @property
    def translation_placeholders(self) -> dict[str, str]:
        """Expose le code langue pour le nom traduit."""
        return {"lang": self._lang}

    @callback
    def _handle_runtime_update(self) -> None:
        """Rafraîchit l'état quand le runtime signale un changement."""
        self.hass.async_create_task(self._refresh_statuses())

    def _translate_reason(self, reason: str | None) -> str | None:
        """Traduit une clé de raison depuis translations/<lang>.json."""
        if not reason:
            return None
        translations = _load_sentence_reason_translations(
            self.hass, self.hass.config.language
        )
        return translations.get(reason, reason)

    async def _refresh_statuses(self) -> None:
        """Recharge les hashes et statuts des fichiers pour cette langue."""
        self._auto_install_enabled = bool(
            self._entry.data.get(
                CONF_AUTO_INSTALL_SENTENCES,
                CONF_AUTO_INSTALL_SENTENCES_DEFAULT_VALUE,
            )
        )
        by_lang = await async_get_sentences_status(
            self.hass, auto_install_enabled=self._auto_install_enabled
        )
        self._statuses = by_lang.get(self._lang, [])
        self._attr_device_info = self._runtime.get_device_info()
        self.async_write_ha_state()

    @property
    def auto_update(self) -> bool:
        """Reflète la valeur de l'option auto_install_sentences."""
        return self._auto_install_enabled

    @property
    def entity_picture(self) -> str | None:
        """Désactive l'image associée à l'entité update."""
        return None

    @property
    def release_summary(self) -> str | None:
        """Affiche les notes traduites et le nouveau YAML dans la popup de mise à jour."""
        if not self._statuses:
            return None

        sections: list[str] = []
        for st in self._statuses:
            parts: list[str] = [f"**{st.file_name}**"]

            translated = self._translate_reason(st.reason) if st.has_diff else None
            if translated:
                parts.append(f"> ⚠️ {translated}")

            if st.new_content:
                content = st.new_content
                if len(content) > 1024:
                    content = f"{content[:1024]}\n# ... (contenu tronqué)"
                parts.append(f"```yaml\n{content}\n```")

            if len(parts) > 1:
                sections.append("\n\n".join(parts))

        return "\n\n---\n\n".join(sections) if sections else None

    @property
    def title(self) -> str | None:
        """Retourne le chemin du fichier de sentences comme titre."""
        if not self._statuses:
            return None
        if len(self._statuses) == 1:
            return self._statuses[0].file_path
        return ", ".join(s.file_path for s in self._statuses)

    @property
    def installed_version(self) -> str | None:
        """Retourne le hash actuel (ou 'aucun' si absent)."""
        if not self._statuses:
            return None
        if len(self._statuses) == 1:
            return self._statuses[0].current_hash or "aucun"
        parts = [
            f"{s.file_name}:{(s.current_hash[:8] if s.current_hash else 'aucun')}"
            for s in self._statuses
        ]
        return ", ".join(parts)

    @property
    def latest_version(self) -> str | None:
        """Retourne le hash du nouveau fichier YAML."""
        if not self._statuses:
            return None
        if len(self._statuses) == 1:
            return self._statuses[0].new_hash
        parts = [f"{s.file_name}:{s.new_hash[:8]}" for s in self._statuses]
        return ", ".join(parts)

    @property
    def supported_features(self) -> UpdateEntityFeature:
        """Active INSTALL uniquement si une différence nécessite une mise à jour."""
        has_pending_diff = any(s.has_diff for s in self._statuses)
        if has_pending_diff:
            return UpdateEntityFeature.INSTALL
        return UpdateEntityFeature(0)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose current_hash, new_hash, written_at et notes (raison si ON)."""
        if not self._statuses:
            return {
                "current_hash": "aucun",
                "new_hash": None,
                "written_at": None,
                "notes": None,
            }

        if len(self._statuses) == 1:
            st = self._statuses[0]
            current_hash: Any = st.current_hash if st.current_hash else "aucun"
            new_hash: Any = st.new_hash
            written_at: Any = st.written_at
            notes: str | None = st.reason if st.has_diff else None
        else:
            current_hash = {
                s.file_name: (s.current_hash if s.current_hash else "aucun")
                for s in self._statuses
            }
            new_hash = {s.file_name: s.new_hash for s in self._statuses}
            written_at = {s.file_name: s.written_at for s in self._statuses}
            reasons = [
                f"{s.file_name}: {s.reason}"
                for s in self._statuses
                if s.has_diff and s.reason
            ]
            notes = "; ".join(reasons) if reasons else None

        return {
            "current_hash": current_hash,
            "new_hash": new_hash,
            "written_at": written_at,
            "notes": notes,
        }

    async def async_install(
            self, version: str | None, backup: bool, **kwargs: Any
    ) -> None:
        """Applique la mise à jour pour cette langue sans bloquer la boucle."""
        self._attr_in_progress = True
        self.async_write_ha_state()
        try:
            needs_restart = await async_install_sentences(
                self.hass,
                target_lang=self._lang,
                force_overwrite=True,
            )
            self.hass.data.setdefault(self._entry.domain, {}).setdefault("global", {})[
                "needs_restart"
            ] = needs_restart
            await self._refresh_statuses()
        finally:
            self._attr_in_progress = False
            self.async_write_ha_state()