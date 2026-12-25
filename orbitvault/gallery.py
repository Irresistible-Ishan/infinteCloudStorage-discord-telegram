from __future__ import annotations

from typing import Any

from .models import EntityInfo, GalleryEntity, PacketRef, PlatformSide


def part_map(packets: dict[str, PacketRef] | None, total: int) -> dict[int, PacketRef]:
    """Choose one packet per part slot for the entity's current total."""
    result: dict[int, PacketRef] = {}
    if not packets or total < 1:
        return result
    for ref in packets.values():
        if ref.total != total or ref.part < 1 or ref.part > total:
            continue
        previous = result.get(ref.part)
        if previous is None or ref.order >= previous.order:
            result[ref.part] = ref
    return result


def merged_infos(tg_side: PlatformSide, dc_side: PlatformSide) -> dict[str, EntityInfo]:
    merged: dict[str, EntityInfo] = {}
    entity_ids = set(tg_side.entities) | set(dc_side.entities)
    for entity_id in entity_ids:
        tg_info = tg_side.entities.get(entity_id)
        dc_info = dc_side.entities.get(entity_id)
        if tg_info is not None and dc_info is not None:
            info = EntityInfo(**vars(tg_info))
            if not info.display_name:
                info.display_name = dc_info.display_name
            if not info.original_size:
                info.original_size = dc_info.original_size
            if not info.kind:
                info.kind = dc_info.kind
            if info.total_parts < 1:
                info.total_parts = dc_info.total_parts
            merged[entity_id] = info
        else:
            merged[entity_id] = EntityInfo(**vars(tg_info or dc_info))
    return merged


def build_gallery(tg_side: PlatformSide, dc_side: PlatformSide) -> tuple[list[GalleryEntity], dict[str, Any]]:
    infos = merged_infos(tg_side, dc_side)
    gallery: list[GalleryEntity] = []
    differences: list[dict[str, Any]] = []
    only_telegram: list[dict[str, str]] = []
    only_discord: list[dict[str, str]] = []
    missing_tg_total = 0
    missing_dc_total = 0
    incomplete_total = 0
    differing_entities = 0

    for entity_id, info in infos.items():
        total = max(1, int(info.total_parts or 1))
        tg_map = part_map(tg_side.packets.get(entity_id), total)
        dc_map = part_map(dc_side.packets.get(entity_id), total)
        tg_parts = len(tg_map)
        dc_parts = len(dc_map)
        union = set(tg_map) | set(dc_map)
        union_parts = len(union)
        missing_tg = sorted(p for p in dc_map if p not in tg_map)
        missing_dc = sorted(p for p in tg_map if p not in dc_map)
        absent_both = [p for p in range(1, total + 1) if p not in union]

        tg_complete = tg_parts >= total
        dc_complete = dc_parts >= total
        can_load = union_parts >= total

        display = info.display_name or f"{info.base}.{info.ext}"
        if tg_parts > 0 and dc_parts == 0:
            only_telegram.append({"entity_id": entity_id, "display_name": display})
        elif dc_parts > 0 and tg_parts == 0:
            only_discord.append({"entity_id": entity_id, "display_name": display})

        missing_tg_total += len(missing_tg)
        missing_dc_total += len(missing_dc)
        if absent_both:
            incomplete_total += 1
        if missing_tg or missing_dc:
            differing_entities += 1
        if missing_tg or missing_dc or absent_both:
            differences.append(
                {
                    "entity_id": entity_id,
                    "display_name": display,
                    "total_parts": total,
                    "tg_parts": tg_parts,
                    "dc_parts": dc_parts,
                    "missing_on_telegram": missing_tg,
                    "missing_on_discord": missing_dc,
                    "unavailable_on_both": absent_both,
                    "only_on_telegram": tg_parts > 0 and dc_parts == 0,
                    "only_on_discord": dc_parts > 0 and tg_parts == 0,
                }
            )

        gallery.append(
            GalleryEntity(
                entity_id=entity_id,
                display_name=display,
                base=info.base,
                ext=info.ext,
                kind=info.kind,
                total_parts=total,
                original_size=info.original_size,
                tg_parts=tg_parts,
                dc_parts=dc_parts,
                tg_complete=tg_complete,
                dc_complete=dc_complete,
                can_load=can_load,
                union_parts=union_parts,
                tg_packet_size=sum(r.size for r in tg_map.values()),
                dc_packet_size=sum(r.size for r in dc_map.values()),
            )
        )

    gallery.sort(key=lambda e: (e.display_name.lower(), e.entity_id))
    resync_allowed = bool(tg_side.ok and dc_side.ok and tg_side.available and dc_side.available)
    report: dict[str, Any] = {
        "tg_ok": bool(tg_side.ok),
        "dc_ok": bool(dc_side.ok),
        "tg_available": bool(tg_side.available),
        "dc_available": bool(dc_side.available),
        "tg_note": tg_side.warning or tg_side.detail,
        "dc_note": dc_side.warning or dc_side.detail,
        "tg_detail": tg_side.detail,
        "dc_detail": dc_side.detail,
        "tg_manifest_loaded": bool(tg_side.manifest_loaded),
        "tg_packets": tg_side.packet_count(),
        "dc_packets": dc_side.packet_count(),
        "resync_allowed": resync_allowed,
        "total_entities": len(gallery),
        "differing_entities": differing_entities,
        "only_telegram_count": len(only_telegram),
        "only_discord_count": len(only_discord),
        "only_telegram": only_telegram,
        "only_discord": only_discord,
        "packets_missing_on_telegram": missing_tg_total,
        "packets_missing_on_discord": missing_dc_total,
        "incomplete_entities": incomplete_total,
        "has_differences": bool(missing_tg_total or missing_dc_total),
        "differences": differences,
    }
    return gallery, report


def plan_resync(
    tg_side: PlatformSide, dc_side: PlatformSide
) -> tuple[list[tuple[EntityInfo, PacketRef]], list[tuple[EntityInfo, PacketRef]]]:
    """Return (to_telegram, to_discord) packet copies needed to equalise both sides."""
    infos = merged_infos(tg_side, dc_side)
    to_telegram: list[tuple[EntityInfo, PacketRef]] = []
    to_discord: list[tuple[EntityInfo, PacketRef]] = []
    for entity_id, info in infos.items():
        total = max(1, int(info.total_parts or 1))
        tg_map = part_map(tg_side.packets.get(entity_id), total)
        dc_map = part_map(dc_side.packets.get(entity_id), total)
        for part in range(1, total + 1):
            if part not in tg_map and part in dc_map:
                to_telegram.append((info, dc_map[part]))
            elif part in tg_map and part not in dc_map:
                to_discord.append((info, tg_map[part]))
    return to_telegram, to_discord
