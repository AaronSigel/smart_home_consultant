#!/usr/bin/env python3
"""
Скрипт генерации data/devices.json из документов базы знаний (Zigbee2MQTT .md и Z-Wave catalog).
Запуск из корня проекта: python backend/build_devices_json.py
Либо: cd backend && python build_devices_json.py (по умолчанию data_dir=../data).
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path


def _infer_category(description: str, exposes: str) -> str:
    """Выводит категорию устройства по описанию и Exposes."""
    text = (description or "") + " " + (exposes or "")
    text_lower = text.lower()
    if "thermostat" in text_lower or "climate" in text_lower:
        return "thermostat"
    if "light" in text_lower or "lamp" in text_lower or "bulb" in text_lower or "led" in text_lower:
        return "light"
    if "switch" in text_lower or "plug" in text_lower or "outlet" in text_lower:
        return "switch"
    if "sensor" in text_lower or "motion" in text_lower or "temperature" in text_lower:
        return "sensor"
    if "hub" in text_lower or "bridge" in text_lower or "coordinator" in text_lower:
        return "hub"
    return "Device"


def _parse_zigbee_device_md(path: Path, origin: str | None) -> dict | None:
    """Парсит Zigbee2MQTT device .md (devices/*.html.md). Возвращает dict для Device или None."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return None
    if "---" not in text:
        return None
    _, rest = text.split("---", 1)
    blocks = [b.strip() for b in rest.split("\n\n")]
    if len(blocks) < 4:
        return None
    vendor, model, description, exposes = "", "", "", ""
    for i, block in enumerate(blocks):
        if block == "Vendor" and i + 1 < len(blocks):
            vendor = blocks[i + 1].split("\n")[0].strip()
        elif block == "Model" and i + 1 < len(blocks):
            model = blocks[i + 1].split("\n")[0].strip()
        elif block == "Description" and i + 1 < len(blocks):
            description = blocks[i + 1].split("\n")[0].strip()
        elif block == "Exposes" and i + 1 < len(blocks):
            exposes = blocks[i + 1].split("\n")[0].strip()
    if not model:
        title_match = re.search(r"^#\s*(.+?)\s+control via MQTT", text)
        if title_match:
            parts = title_match.group(1).strip().split()
            model = parts[-1] if parts else ""
    if not vendor and model and " " in model:
        vendor = model.rsplit(" ", 1)[0]
    if not vendor:
        vendor = "Unknown"
    if not model:
        model = path.stem.replace(".html", "")
    features = []
    if exposes:
        m = re.search(r"\(([^)]+)\)", exposes)
        if m:
            features = [x.strip() for x in m.group(1).split(",")]
        else:
            features = [x.strip() for x in re.split(r"[,.]", exposes) if x.strip()][:10]
    device_id = f"zigbee_{vendor}_{model}".replace(" ", "_").replace("/", "-")
    category = _infer_category(description, exposes)
    source_ref = origin or str(path)
    return {
        "device_id": device_id,
        "vendor": vendor,
        "model": model,
        "category": category,
        "protocol": "Zigbee",
        "ecosystem": "Zigbee2MQTT",
        "hub_required": True,
        "hub_list": ["Zigbee coordinator"],
        "connectivity": "Zigbee",
        "power": None,
        "features": features[:15],
        "constraints": [],
        "source_refs": [source_ref],
        "price": None,
    }


def _parse_zwave_md(path: Path) -> dict | None:
    """Парсит Z-Wave catalog .md (Fields: manufacturer, label, description)."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return None
    manufacturer = ""
    label = ""
    description = ""
    in_fields = False
    for line in text.splitlines():
        line = line.strip()
        if line == "## Fields":
            in_fields = True
            continue
        if in_fields and line.startswith("##"):
            break
        if in_fields and line.startswith("- "):
            part = line[2:].strip()
            if part.startswith("manufacturer:"):
                manufacturer = part.split(":", 1)[1].strip()
            elif part.startswith("label:"):
                label = part.split(":", 1)[1].strip()
            elif part.startswith("description:"):
                description = part.split(":", 1)[1].strip()
    if not label:
        title_match = re.match(r"^#\s*(.+?)\s*—", text)
        if title_match:
            t = title_match.group(1).strip()
            if " — " in t:
                manufacturer, label = t.split(" — ", 1)
                manufacturer = manufacturer.strip()
                label = label.strip()
            else:
                label = t
    if not manufacturer:
        manufacturer = "Unknown"
    if not label:
        label = path.stem
    device_id = f"zwave_{manufacturer}_{label}".replace(" ", "_").replace("/", "-")[:80]
    category = _infer_category(description, "")
    return {
        "device_id": device_id,
        "vendor": manufacturer,
        "model": label,
        "category": category,
        "protocol": "Z-Wave",
        "ecosystem": "Z-Wave",
        "hub_required": True,
        "hub_list": ["Z-Wave controller"],
        "connectivity": "Z-Wave",
        "power": None,
        "features": [description] if description else [],
        "constraints": [],
        "source_refs": [str(path)],
        "price": None,
    }


def _load_metadata_origins(kb_dir: Path) -> dict[str, str]:
    """Загружает из metadata.jsonl маппинг saved_path -> origin URL."""
    meta_path = kb_dir / "metadata.jsonl"
    if not meta_path.exists():
        return {}
    out = {}
    for line in meta_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            saved = obj.get("saved_path") or obj.get("source_ref")
            origin = obj.get("origin")
            if saved and origin:
                out[saved] = origin
                out[saved.replace("\\", "/")] = origin
        except Exception:
            continue
    return out


def collect_devices(data_dir: Path) -> list[dict]:
    """Собирает список устройств из data/kb (Zigbee + Z-Wave)."""
    kb_dir = data_dir / "kb"
    if not kb_dir.exists():
        return []
    origins = _load_metadata_origins(kb_dir)
    devices: list[dict] = []
    seen_ids: set[str] = set()

    # Zigbee: docs/.../devices/*.html.md
    docs_dir = kb_dir / "docs" / "www.zigbee2mqtt.io" / "devices"
    if docs_dir.exists():
        for path in sorted(docs_dir.glob("*.html.md")):
            rel = path.relative_to(kb_dir).as_posix()
            origin = origins.get(rel) or origins.get("docs/www.zigbee2mqtt.io/devices/" + path.name)
            if not origin:
                for k, v in origins.items():
                    if path.name in k:
                        origin = v
                        break
            d = _parse_zigbee_device_md(path, origin)
            if d and d["device_id"] not in seen_ids:
                seen_ids.add(d["device_id"])
                devices.append(d)

    # Z-Wave: catalogs/zwave/**/*.md
    catalogs = kb_dir / "catalogs" / "zwave"
    if catalogs.exists():
        for path in sorted(catalogs.rglob("*.md")):
            if path.name == "metadata.jsonl":
                continue
            d = _parse_zwave_md(path)
            if d and d["device_id"] not in seen_ids:
                seen_ids.add(d["device_id"])
                devices.append(d)

    return devices


def main() -> None:
    data_dir = Path(__file__).resolve().parent.parent / "data"
    if len(sys.argv) > 1:
        data_dir = Path(sys.argv[1]).resolve()
    kb_dir = data_dir / "kb"
    if not kb_dir.exists():
        print("Папка data/kb не найдена.", file=sys.stderr)
        sys.exit(1)
    devices = collect_devices(data_dir)
    out_path = data_dir / "devices.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(devices, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Записано {len(devices)} устройств в {out_path}")


if __name__ == "__main__":
    main()
